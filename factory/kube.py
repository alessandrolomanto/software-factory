"""Run each task as a Kubernetes Job: `factory start --kubernetes TEMPLATE`.

The worker stays the only scheduler and its board the only shared state. For each task, `Launcher` fills in
the Job template and creates it with `kubectl`; the pod runs `factory pod TASK`, on a board of its own:

- in:  $FACTORY_SEED carries the board's rows for the task and its dependencies, so the pod can stack, resolve
       and rework exactly as a local child would;
- out: the pod's termination message carries the task's row and its runs, which the launcher writes to the board.

Pods never talk to each other or to the board. Claims on GitHub keep other boards away, as for any other run.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import io
import json
import re
import subprocess
import time
import zlib
from pathlib import Path

import yaml

from . import claims
from .db import DB, now
from .scheduler import say

SEED_VAR = "FACTORY_SEED"
MESSAGE = Path("/dev/termination-log")       # Kubernetes keeps at most 4096 bytes of it
MESSAGE_LIMIT = 4096
INTERVAL = 10.0                              # one `kubectl get jobs` for every Job, at most this often
BOARD, TASK, COLLECTED = "factory.dev/board", "factory.dev/task", "factory.dev/collected"

# What a run changes on its task's row. The rest is the contract, or belongs to the process running it.
ROW = ("status", "branch", "base_ref", "base_sha", "candidate_sha", "pr_url", "trunk", "stacked_on", "attempts",
       "note", "reviews_addressed", "land_hold", "land_holds", "land_fixes")
RUN = ("role", "attempt", "model", "flow", "step", "candidate", "started_at", "ended_at", "outcome", "sha", "steps",
       "tokens_in", "tokens_out", "cost_usd", "refused", "prompt_version")


class KubeError(RuntimeError):
    pass


def _pack(data) -> str:
    return base64.b64encode(zlib.compress(json.dumps(data, separators=(",", ":")).encode(), 9)).decode()


def _unpack(text: str):
    return json.loads(zlib.decompress(base64.b64decode(text, validate=True)))


# ---------------------------------------------------------------- the pod's side

def seed(db: DB, task_id: str) -> str:
    """The rows a pod needs to run this task: its own, its dependencies', and the lander's hold on it."""
    rows, todo = {}, [task_id]
    while todo:
        row = db.task(tid := todo.pop())
        if row is None or tid in rows:
            continue
        rows[tid] = {k: row[k] for k in ("id", "plan", "contract", *ROW)}
        todo += db.contract(tid).depends_on
    hold = db.conn.execute("SELECT id, task_id, role, attempt, started_at, outcome, report FROM runs WHERE id=?",
                           (rows[task_id]["land_hold"],)).fetchone()
    return _pack({"tasks": list(rows.values()), "hold": dict(hold) if hold else None})


def plant(db: DB, text: str) -> int:
    """Load a seed into the pod's empty board. Returns the newest run id, so `result` reports only later runs."""
    data = _unpack(text)
    for table, row in [("tasks", {**r, "updated_at": now()}) for r in data["tasks"]] + \
            ([("runs", data["hold"])] if data["hold"] else []):
        db.conn.execute(f"INSERT OR REPLACE INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                        tuple(row.values()))
    db.conn.commit()
    return data["hold"]["id"] if data["hold"] else 0


def result(db: DB, task_id: str, after: int) -> str:
    """The task's row and the pod's runs, within the size Kubernetes keeps. The reports stay in the pod's log."""
    row = {k: db.task(task_id)[k] for k in ROW}
    runs = [[r[k] for k in RUN] for r in
            db.conn.execute("SELECT * FROM runs WHERE task_id=? AND id>? ORDER BY id", (task_id, after))]
    note = row["note"] or ""
    for size, kept in ((2000, runs), (300, runs), (300, [])):
        row["note"] = (note if len(note) <= size else note[:size] + "…") or None
        text = _pack({"row": row, "runs": kept})
        if len(text) <= MESSAGE_LIMIT:
            break
    return text


# ---------------------------------------------------------------- the worker's side

def _name(prefix: str, task_id: str) -> str:
    """A Job name for the task: readable, a valid label value, and different for every task id."""
    slug = re.sub(r"[^a-z0-9]+", "-", task_id.lower()).strip("-")
    name = f"{prefix}-{slug}"
    if slug == task_id and len(name) <= 52:
        return name
    return f"{name[:43].rstrip('-')}-{hashlib.sha256(task_id.encode()).hexdigest()[:8]}"


def finished(job: dict) -> str | None:
    """None while the Job runs, else why it ended ('' when it succeeded)."""
    for c in job.get("status", {}).get("conditions") or []:
        if c.get("status") == "True" and c.get("type") in ("Complete", "Failed"):
            return "" if c["type"] == "Complete" else c.get("message") or c.get("reason") or "it failed"
    return None


class Job:
    """One task's Job, with the parts of subprocess.Popen the worker uses."""

    remote = True          # the task runs from its own clone: the worker's checkout may move meanwhile

    def __init__(self, launcher: Launcher, task_id: str, name: str):
        self.launcher, self.task_id, self.name = launcher, task_id, name
        self.seen_from = launcher.clock()
        self.returncode: int | None = None
        self.stderr = io.StringIO()

    def poll(self) -> int | None:
        if self.returncode is None:
            self.returncode = self.launcher.check(self)
        return self.returncode

    def terminate(self) -> None:
        """Nothing: a stopped or restarted worker leaves its Jobs running and finds them again."""

    def wait(self, timeout: float | None = None) -> int | None:
        return self.returncode


class Launcher:
    """launch(task_id, args) for worker.run, creating one Job per task."""

    def __init__(self, template: Path, db: DB, home: Path, clock=time.monotonic):
        try:
            self.template = yaml.safe_load(Path(template).read_text())
            self.prefix = self.template["metadata"]["name"]
            usable = self.template["kind"] == "Job" and self.template["spec"]["template"]["spec"]["containers"]
        except (OSError, yaml.YAMLError, KeyError, TypeError) as e:
            raise KubeError(f"can't use {template} as a Job template: {type(e).__name__}: {e}") from None
        if not usable:
            raise KubeError(f"can't use {template} as a Job template: it needs kind Job and a container")
        self.db, self.clock = db, clock
        self.board = claims.board_id(home)
        self.jobs: dict[str, dict] = {}
        self.asked_at = self.listed_at = float("-inf")       # the last attempt to list the Jobs, and the last success
        self.complaint = ""

    def __call__(self, task_id: str, args: list[str]) -> Job:
        name = _name(self.prefix, task_id)
        manifest = json.dumps(self._manifest(name, task_id, args))
        job = Job(self, task_id, name)
        try:
            try:
                self._kubectl("create", "-f", "-", stdin=manifest)
            except KubeError as e:
                if "AlreadyExists" not in str(e):
                    raise
                old = json.loads(self._kubectl("get", "job", name, "-o", "json"))["metadata"]
                if (old.get("labels") or {}).get(BOARD) != self.board:
                    raise KubeError(f"Job {name} belongs to another board") from None
                if COLLECTED not in (old.get("annotations") or {}):
                    return job                              # still running, or its result is still to be read
                self._kubectl("delete", "job", name)
                self._kubectl("create", "-f", "-", stdin=manifest)
        except (KubeError, ValueError, KeyError) as e:
            say(f"can't start {task_id}, trying again after the next poll: {e}")
            job.returncode = 75                             # the worker's "not now": it doesn't count as a failure
            job.stderr = io.StringIO(str(e))
        self.jobs.pop(name, None)                           # what was listed is the Job this one replaces
        return job

    def running(self) -> dict[str, Job]:
        """The Jobs an earlier worker of this board started and never collected."""
        items = json.loads(self._kubectl("get", "jobs", "-l", f"{BOARD}={self.board}", "-o", "json"))["items"]
        found = {}
        for meta in (item["metadata"] for item in items):
            notes = meta.get("annotations") or {}
            if COLLECTED not in notes and self.db.task(notes.get(TASK, "")) is not None:
                found[notes[TASK]] = Job(self, notes[TASK], meta["name"])
                say(f"found  {notes[TASK]}: Job {meta['name']} from before this worker started")
        return found

    def check(self, job: Job) -> int | None:
        """None while the Job runs; once it ends, its result goes on the board and its exit code comes back."""
        self._list()
        found = self.jobs.get(job.name)
        if found is None:
            if self.listed_at <= job.seen_from:
                return None                                 # not listed since it was created
            self._fail(job, "it was deleted before its result was read")
            return 1
        why = finished(found)
        if why is None:
            return None
        try:
            code = self._collect(job, found["metadata"]["uid"], why)
            self._kubectl("annotate", "job", job.name, "--overwrite", f"{COLLECTED}=true")
        except KubeError as e:
            say(f"{job.task_id}: {e}")
            return None
        return code

    def _collect(self, job: Job, uid: str, why: str) -> int:
        pods = json.loads(self._kubectl("get", "pods", "-l", f"batch.kubernetes.io/controller-uid={uid}",
                                        "-o", "json"))["items"]
        pod = max(pods, key=lambda p: p["metadata"]["creationTimestamp"], default={})
        # The task's container, unless an init container (a failed clone, say) kept it from starting.
        containers = [c for kind in ("initContainerStatuses", "containerStatuses")
                      for c in pod.get("status", {}).get(kind) or []]
        states = [c["state"]["terminated"] for c in containers if "terminated" in c.get("state", {})]
        ended = next((t for t in states if t["exitCode"]), states[-1] if states else {})
        message = ended.get("message") or ""
        try:
            data = _unpack(message)
        except (ValueError, zlib.error):
            detail = [why or "it ended without a result", ended.get("reason") or pod.get("status", {}).get("reason"),
                      f"exit code {ended['exitCode']}" if "exitCode" in ended else None, message[-1500:].strip()]
            self._fail(job, "; ".join(dict.fromkeys(d for d in detail if d)))
            return 1
        if ended["exitCode"] == 75:                         # another board holds the claim
            self.db.update(job.task_id, note=data["row"]["note"])
            return 75
        self._record(job.task_id, data)
        return 0 if data["row"]["status"] == "pr_open" else 1

    def _record(self, task_id: str, data: dict) -> None:
        marks = ", ".join("?" * (len(RUN) + 1))
        for run in data["runs"]:
            self.db.conn.execute(f"INSERT INTO runs (task_id, {', '.join(RUN)}) VALUES ({marks})", (task_id, *run))
        self.db.conn.execute("UPDATE tasks SET cost_usd=(SELECT SUM(cost_usd) FROM runs WHERE task_id=?) WHERE id=?",
                             (task_id, task_id))
        if self.db.task(task_id)["status"] in ("merged", "abandoned"):
            self.db.conn.commit()                           # someone settled its PR while the pod was ending
        else:
            failed = {"claim_failed_at": now()} if data["row"]["status"] == "failed" else {}   # retried tomorrow
            self.db.update(task_id, claim=None, progress=None, **{k: data["row"][k] for k in ROW}, **failed)

    def _fail(self, job: Job, why: str) -> None:
        """A Job without a result. The time of failure keeps the worker from retrying it before tomorrow."""
        if self.db.task(job.task_id)["status"] not in ("merged", "abandoned"):
            self.db.update(job.task_id, status="failed", progress=None, claim_failed_at=now(),
                           note=f"Job {job.name}: {why}")

    def _manifest(self, name: str, task_id: str, args: list[str]) -> dict:
        job = copy.deepcopy(self.template)
        pod = job["spec"]["template"]
        labels = {BOARD: self.board, TASK: task_id if re.fullmatch(r"[A-Za-z0-9]([\w.-]{0,61}[A-Za-z0-9])?", task_id)
                  else name}
        for meta in (job["metadata"], pod.setdefault("metadata", {})):
            meta["labels"] = {**(meta.get("labels") or {}), **labels}
        job["metadata"]["name"] = name
        job["metadata"]["annotations"] = {**(job["metadata"].get("annotations") or {}), TASK: task_id}
        job["spec"].setdefault("backoffLimit", 0)           # the worker decides about retries
        pod["spec"].setdefault("restartPolicy", "Never")
        container = pod["spec"]["containers"][0]
        container["args"] = [task_id, *args]
        container["env"] = [*(container.get("env") or []), {"name": SEED_VAR, "value": seed(self.db, task_id)}]
        return job

    def _list(self) -> None:
        """Every Job of this board in one call, at most every INTERVAL. An outage keeps the last list."""
        asked = self.clock()
        if asked - self.asked_at < INTERVAL:
            return
        self.asked_at = asked
        try:
            items = json.loads(self._kubectl("get", "jobs", "-l", f"{BOARD}={self.board}", "-o", "json"))["items"]
        except (KubeError, ValueError) as e:
            if str(e) != self.complaint:
                say(f"can't list the Jobs, trying again: {e}")
            self.complaint = str(e)
            return
        self.jobs, self.listed_at, self.complaint = {j["metadata"]["name"]: j for j in items}, asked, ""

    def _kubectl(self, *args: str, stdin: str | None = None) -> str:
        try:
            p = subprocess.run(["kubectl", *args], input=stdin, capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as e:
            raise KubeError(f"kubectl {args[0]}: {e}") from None
        if p.returncode:
            raise KubeError(f"kubectl {args[0]}: {p.stderr.strip() or f'exit {p.returncode}'}")
        return p.stdout
