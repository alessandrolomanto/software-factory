"""`factory start --kubernetes`: each task as a Job, its board rows in and its result out (factory/kube.py).

`Cluster` stands in for kubectl. Its pods run the real `factory pod` on a board of their own; only the
`factory run` inside is replaced, by a function that leaves that board as a finished run would.
"""

import json
import os
import signal

import pytest

from factory import cli, contracts, kube, worker
from factory.db import now, open_db

from conftest import git
from test_worker import Clock, Halted, _args, _plans, _sha, _task, board, provider_keys  # noqa: F401

TEMPLATE = """\
apiVersion: batch/v1
kind: Job
metadata: {name: factory, labels: {team: x}}
spec:
  template:
    spec:
      containers:
        - name: task
          image: factory
          env: [{name: KEEP, value: "1"}]
"""


class Cluster:
    """The Jobs and pods behind the kubectl calls the launcher makes; an unmodelled call fails loudly."""

    def __init__(self, tmp_path, monkeypatch, clock, run, seconds=30.0):
        self.tmp, self.mp, self.clock, self.run, self.seconds = tmp_path, monkeypatch, clock, run, seconds
        self.jobs, self.pods, self.created, self.calls = {}, {}, [], []
        self.down = ""

    def kubectl(self, *args, stdin=None):
        self.calls.append(args)
        if self.down:
            raise kube.KubeError(self.down)
        match args:
            case ("create", "-f", "-"):
                if self.no_create:
                    raise kube.KubeError("kubectl create: exceeded quota")
                job = json.loads(stdin)
                name = job["metadata"]["name"]
                if name in self.jobs:
                    raise kube.KubeError(f'kubectl create: jobs.batch "{name}" AlreadyExists')
                job["metadata"]["uid"] = f"uid-{len(self.created)}"
                job["ends_at"] = self.clock.t + self.seconds
                self.jobs[name] = job
                self.created.append(job)
                return ""
            case ("get", "job", name, "-o", "json"):
                return json.dumps(self.jobs[name])
            case ("get", "jobs", "-l", label, "-o", "json"):
                key, value = label.split("=")
                for job in self.jobs.values():
                    self._advance(job)
                return json.dumps({"items": [j for j in self.jobs.values() if j["metadata"]["labels"][key] == value]})
            case ("get", "pods", "-l", label, "-o", "json"):
                return json.dumps({"items": self.pods.get(label.split("=")[1], [])})
            case ("annotate", "job", name, "--overwrite", mark):
                key, value = mark.split("=")
                self.jobs[name]["metadata"]["annotations"][key] = value
                return ""
            case ("delete", "job", name):
                del self.jobs[name]
                return ""
        raise AssertionError(f"unmodelled kubectl call {args}")

    def _advance(self, job):
        if "status" in job or self.clock.t < job["ends_at"]:
            return
        container = job["spec"]["template"]["spec"]["containers"][0]
        code, message = self._pod(container, len(self.pods))
        job["status"] = {"conditions": [{"type": "Failed", "status": "True", "reason": "BackoffLimitExceeded"} if code
                                        else {"type": "Complete", "status": "True"}]}
        self.pods[job["metadata"]["uid"]] = [{
            "metadata": {"creationTimestamp": "2026-01-01T00:00:00Z"},
            "status": {"containerStatuses": [{"state": {"terminated": {"exitCode": code, "message": message}}}]}}]

    def _pod(self, container, number):
        """`factory pod` with the container's arguments, in a home of its own."""
        home, message = self.tmp / f"pod-{number}", self.tmp / f"message-{number}"
        with self.mp.context() as m:
            m.setenv("FACTORY_HOME", str(home))
            for var in container["env"]:
                m.setenv(var["name"], var["value"])
            m.setattr(kube, "MESSAGE", message)
            m.setattr(cli, "cmd_run", lambda a: self.run(a, open_db(home)))
            code = cli.main(["pod", *container["args"]])
        assert message.stat().st_size <= 4096
        return code, message.read_text()


def opens_pr(a, db):
    """A run that builds the task and opens its PR."""
    run = db.start_run(a.target, "build", 1, model="openrouter:z-ai/glm-5.3")
    db.progress(a.target, run, "", 5, 1000, 100, cost_usd=0.5)
    db.finish_run(run, "committed", "a long report")
    stacks = db.deps(db.contract(a.target))[0]
    db.update(a.target, status="pr_open", pr_url=f"https://github.test/pr/{a.target}", candidate_sha="c" * 40,
              branch=f"factory/{a.target}", stacked_on=",".join(stacks) or None)
    return 0


def fails(a, db):
    db.finish_run(db.start_run(a.target, "build", 1), "failed")
    db.update(a.target, status="failed", note="gates failed: unit_tests")
    return 1


@pytest.fixture
def start(repo, home, board, tmp_path, monkeypatch):  # noqa: F811
    """start(run, …) runs the worker on a fresh Cluster (or the one given) and returns the cluster. `tick` is
    called with the cluster between the worker's checks; it may raise Halted to stop the worker."""
    template = tmp_path / "job.yaml"
    template.write_text(TEMPLATE)

    def go(run=opens_pr, cluster=None, tick=None, no_create=False, **over):
        clock = Clock()
        cluster = cluster or Cluster(tmp_path, monkeypatch, clock, run)
        cluster.clock, cluster.run, cluster.no_create = clock, run, no_create
        clock.on_sleep = lambda _: tick and tick(cluster)
        monkeypatch.setattr(kube.Launcher, "_kubectl", lambda _, *args, stdin=None: cluster.kubectl(*args, stdin=stdin))
        launcher = kube.Launcher(template, open_db(home), home, clock=clock.time)
        try:
            cluster.exit = worker.run(repo, home, _args(budget=100.0, **over), launch=launcher,
                                      clock=clock.time, sleep=clock.sleep)
        except Halted:
            cluster.exit = "halted"
        return cluster
    return go


def halt_at(when):
    def tick(cluster):
        if cluster.clock.t >= when:
            raise Halted
    return tick


def test_every_task_runs_as_a_job_and_its_result_reaches_the_board(repo, board, start, capsys):  # noqa: F811
    _plans(repo, alpha=_task("a-t01") + _task("a-t02", deps=["a-t01"]), beta=_task("b-t01"))
    cluster = start(model="ollama:m")

    assert cluster.exit == 0
    assert [j["metadata"]["name"] for j in cluster.created] == ["factory-a-t01", "factory-b-t01", "factory-a-t02"]
    job = cluster.created[0]
    pod = job["spec"]["template"]
    container = pod["spec"]["containers"][0]
    assert container["args"][0] == "a-t01" and container["args"][container["args"].index("--model") + 1] == "ollama:m"
    assert [e["name"] for e in container["env"]] == ["KEEP", kube.SEED_VAR]
    assert job["metadata"]["labels"]["team"] == "x" and pod["metadata"]["labels"][kube.TASK] == "a-t01"
    assert job["spec"]["backoffLimit"] == 0 and pod["spec"]["restartPolicy"] == "Never"

    for tid in ("a-t01", "a-t02", "b-t01"):
        row = board.task(tid)
        assert (row["status"], row["pr_url"], row["cost_usd"]) == ("pr_open", f"https://github.test/pr/{tid}", 0.5)
        run, = board.conn.execute("SELECT * FROM runs WHERE task_id=?", (tid,)).fetchall()
        assert (run["role"], run["outcome"], run["tokens_in"], run["cost_usd"]) == ("build", "committed", 1000, 0.5)
    assert board.task("a-t02")["stacked_on"] == "a-t01"         # the pod knew its dependency's open PR
    assert board.spent_today() == 1.5                           # so --budget counts what the pods spent
    assert "done  a-t02: pr_open" in capsys.readouterr().out


def test_a_failed_task_keeps_its_reason_and_is_not_restarted_today(repo, board, start):  # noqa: F811
    _plans(repo, alpha=_task("a-t01"))
    cluster = start(fails)
    assert len(cluster.created) == 1
    assert (board.task("a-t01")["status"], board.task("a-t01")["note"]) == ("failed", "gates failed: unit_tests")


@pytest.mark.parametrize("ending, reason", [
    ({"containerStatuses": [{"state": {"terminated": {"exitCode": 137, "reason": "OOMKilled"}}}]},
     "OOMKilled; exit code 137"),
    ({"initContainerStatuses": [{"state": {"terminated": {"exitCode": 0}}},
                                {"state": {"terminated": {"exitCode": 128, "message": "fatal: could not clone"}}}],
      "containerStatuses": [{"state": {"waiting": {"reason": "PodInitializing"}}}]},
     "exit code 128; fatal: could not clone"),
    ({"reason": "Evicted"}, "Evicted"),
])
def test_a_pod_that_ends_without_a_result_fails_its_task_once(repo, board, start, monkeypatch, ending, reason):  # noqa: F811
    _plans(repo, alpha=_task("a-t01"))
    monkeypatch.setattr(Cluster, "_pod", lambda *a: (1, ""))
    real = Cluster._advance

    def advance(self, job):
        real(self, job)
        for pod in self.pods.get(job["metadata"]["uid"], []):
            pod["status"] = ending
    monkeypatch.setattr(Cluster, "_advance", advance)
    cluster = start()
    assert len(cluster.created) == 1
    row = board.task("a-t01")
    assert row["status"] == "failed" and row["note"].startswith("Job factory-a-t01: ") and reason in row["note"]


def test_a_deleted_job_fails_its_task(repo, board, start):  # noqa: F811
    _plans(repo, alpha=_task("a-t01"))
    cluster = start(tick=lambda c: c.jobs.clear() if c.clock.t >= 15 else None)
    assert len(cluster.created) == 1
    assert board.task("a-t01")["status"] == "failed" and "deleted" in board.task("a-t01")["note"]


def test_a_stopped_worker_leaves_its_jobs_and_the_next_one_collects_them(repo, board, start, capsys):  # noqa: F811
    _plans(repo, alpha=_task("a-t01"))
    cluster = start(tick=halt_at(10))
    assert cluster.exit == "halted" and board.task("a-t01")["status"] == "queued"

    start(cluster=cluster)
    assert len(cluster.created) == 1                            # found, not started twice
    assert board.task("a-t01")["status"] == "pr_open" and "found  a-t01" in capsys.readouterr().out


def test_sigterm_leaves_the_jobs_running(repo, board, start):  # noqa: F811
    _plans(repo, alpha=_task("a-t01"))
    cluster = start(tick=lambda c: os.kill(os.getpid(), signal.SIGTERM) if c.clock.t >= 10 else None)
    assert cluster.exit == 1 and "factory-a-t01" in cluster.jobs
    assert not any(c[0] == "delete" for c in cluster.calls)


def test_a_collected_job_is_replaced_when_its_task_runs_again(repo, board, start):  # noqa: F811
    _plans(repo, alpha=_task("a-t01"))
    cluster = start(fails)
    board.conn.execute("UPDATE runs SET started_at='2020-01-01T00:00:00+00:00'")
    board.update("a-t01", claim_failed_at=None)                 # as if it had failed on another day
    start(cluster=cluster)
    assert len(cluster.created) == 2 and board.task("a-t01")["status"] == "pr_open"


def test_an_outage_ends_no_task(repo, board, start, capsys):  # noqa: F811
    _plans(repo, alpha=_task("a-t01"))

    def tick(c):
        c.down = "kubectl get: connection refused" if 15 <= c.clock.t < 60 else ""
    cluster = start(tick=tick)
    assert len(cluster.created) == 1 and board.task("a-t01")["status"] == "pr_open"
    assert capsys.readouterr().out.count("can't list the Jobs") == 1        # said once, not at every check


def test_a_job_that_cannot_be_created_is_tried_again(repo, board, start, capsys):  # noqa: F811
    _plans(repo, alpha=_task("a-t01"))

    def tick(c):
        c.no_create = c.clock.t < 50
        halt_at(200)(c)
    cluster = start(tick=tick, until_idle=False, poll=20.0, no_create=True)
    assert len(cluster.created) == 1 and board.task("a-t01")["status"] == "pr_open"
    assert "can't start a-t01, trying again after the next poll: kubectl create: exceeded quota" in capsys.readouterr().out


def test_the_trunk_moves_while_jobs_run(repo, board, start, capsys, tmp_path):  # noqa: F811
    """Local children hold a checkout update back; Jobs have their own clones, so they don't."""
    _plans(repo, alpha=_task("a-t01"))

    def push():
        other = tmp_path / "other"
        git(tmp_path, "clone", "-q", git(repo, "remote", "get-url", "origin"), str(other))
        (other / "new.txt").write_text("x")
        git(other, "add", "-A")
        git(other, "commit", "-q", "-m", "someone merged")
        git(other, "push", "-q", "origin", "HEAD:main")
    pushed = []
    cluster = start(poll=10.0, tick=lambda c: pushed or c.clock.t < 5 or pushed.append(push()))
    out = capsys.readouterr().out
    assert out.index("updated main") < out.index("done  a-t01") and len(cluster.created) == 1


def test_a_rework_gets_its_findings_and_hands_back_what_it_addressed(repo, board, start, monkeypatch):  # noqa: F811
    """Without the review watermark coming back, the next refresh would ask for the same rework again."""
    _plans(repo, alpha=_task("a-t01"))
    board.sync(contracts.load_all(repo))
    hold = board.start_run("a-t01", "land", 1)
    board.finish_run(hold, "hold", "The lander's findings")
    board.update("a-t01", status="changes_requested", pr_url="https://github.test/pr/1", candidate_sha=_sha(repo),
                 branch="factory/a-t01", base_ref="main", trunk="main", reviews_addressed=7, land_hold=hold)
    monkeypatch.setattr(worker, "_refresh_board", lambda root, db: db.sync(contracts.load_all(root)))   # no GitHub here
    seen = []

    def rework(a, db):
        row = db.task(a.target)
        report, = db.conn.execute("SELECT report FROM runs WHERE id=?", (row["land_hold"],)).fetchone()
        seen.append((row["status"], row["reviews_addressed"], report))
        db.finish_run(db.start_run(a.target, "human_review", 1), "committed")
        db.update(a.target, status="pr_open", reviews_addressed=9, land_hold=None, candidate_sha="d" * 40)
        return 0
    start(rework)
    assert seen == [("changes_requested", 7, "The lander's findings")]
    row = board.task("a-t01")
    assert (row["status"], row["reviews_addressed"], row["land_hold"]) == ("pr_open", 9, None)
    roles = [r["role"] for r in board.conn.execute("SELECT role FROM runs ORDER BY id")]
    assert roles == ["land", "human_review"]                    # the hold the pod was given isn't added again


def test_a_result_always_fits_the_termination_message(tmp_path):
    db = open_db(tmp_path)
    db.conn.execute("INSERT INTO tasks (id, plan, contract, status, updated_at) VALUES ('t','p','{}','queued',?)", (now(),))
    for i in range(300):
        db.finish_run(db.start_run("t", "build", i, model=os.urandom(20).hex()), "committed")
    db.update("t", status="failed", note=os.urandom(5000).hex())
    text = kube.result(db, "t", 0)
    assert len(text) <= 4096 and kube._unpack(text)["row"]["status"] == "failed"


def test_job_names_are_valid_and_differ():
    names = [kube._name("factory", t) for t in ("a-t01", "A-t01", "a_t01", "a.t01", "x" * 80, "x" * 81)]
    assert names[0] == "factory-a-t01" and len(set(names)) == len(names)
    assert all(len(n) <= 52 and n == n.lower() and "_" not in n for n in names)


def test_a_bad_template_or_a_missing_kubectl_is_refused(repo, home, board, tmp_path, monkeypatch, capsys):  # noqa: F811
    template = tmp_path / "job.yaml"
    template.write_text("kind: Pod\nmetadata: {name: x}\n")
    assert cli.main(["start", "--budget", "1", "--kubernetes", str(template)]) == 1
    assert "Job template" in capsys.readouterr().err
    template.write_text(TEMPLATE)
    monkeypatch.setattr(kube.Launcher, "_kubectl", lambda *a, **k: (_ for _ in ()).throw(kube.KubeError("kubectl get: no")))
    assert cli.main(["start", "--budget", "1", "--kubernetes", str(template)]) == 1
    assert not (home / "worker.json").exists()


def test_factory_pod_needs_its_seed(repo, home, board, monkeypatch, capsys):  # noqa: F811
    monkeypatch.delenv(kube.SEED_VAR, raising=False)
    assert cli.main(["pod", "a-t01"]) == 2 and "FACTORY_SEED" in capsys.readouterr().err
