# land-handoffs-t09 — two-board live verification

**Status: BLOCKED — the required two-board, one-day live acceptance run was not performed.** This entry records only evidence available in the builder sandbox; it is not a claim that the operational acceptance criteria passed.

## What changed

- Added this session entry only. No factory code, tests, configuration or other documentation changed, and no live watcher was started.
- The plan designates t09 as a manual run requiring network access and paid model calls. This builder has no network access, GitHub/model credentials, or pair of supplied `FACTORY_HOME`s, so it cannot perform that run.

## Locally available evidence

The checkout's already-fetched `refs/factory/land` namespace has **one board ref and five task refs**. These records predate this task attempt and do not establish a new t09 run.

| Board | Host | Latest recorded start | Latest recorded stop | Duration in that record | Stop reason |
|---|---|---|---|---|---|
| `3243dcf734f5` | `ghost` | 2026-12-28 21:07:21 UTC | 2026-12-28 21:07:31 UTC | 10 seconds | `PipelineError` during a leased push for `security-review-t06` |
| Second board | No local board ref, `FACTORY_HOME`, or run output available | — | — | Not established | — |

The board ref is `refs/factory/land/boards/3243dcf734f5` at commit `10af4c7c1238bbd4ec175a656d41fb1b070ec861`. It describes a watching instance with a 40-second poll and trunk `dev` at `d867401e59260d25337bf46c2ce61884ded9e13c`, with no recorded trunk checks. Its last check was 2026-12-28 21:07:31 UTC. This latest record is not evidence that either board ran for one day.

### Needs-you cases visible in the task refs

- **`land-handoffs-t09`, PR [#219](https://github.com/PaddyMc/software-factory/pull/219), `failed`.** At 2026-12-28 16:27:17 UTC, task ref commit `b53cd853c264082323a9d8d7704e83495d5face6` recorded: “Its last factory run failed: gave up after 3 builds: The previous attempt produced no changes, so the lander's findings are still unaddressed. Address them on the PR's branch.” The next step was: “Read `factory show land-handoffs-t09`, then run `factory run land-handoffs-t09`.”
- **`tag-gate-t02`, PR [#239](https://github.com/PaddyMc/software-factory/pull/239), `no_checks`.** At 2026-12-28 16:18:06 UTC, task ref commit `b830ed4c4ff781550ca4fbc58159f89ab2e160cc` recorded: “No CI checks have appeared on e86fde8c6a17 in 16 minutes, and land.require_checks is on.” The next step was: “Make CI run on pull requests into dev, or re-run CI on #239.”

No second-board needs-you case is available. Terminal output, either board's `factory status`, `factory web`, the PR land comments and labels, and label removal after recovery were not captured. Their agreement and the one-pass label-removal requirement therefore remain unverified.

### Counts and disagreements

The following are values in the one board's fetched shared records, **not `factory show` counts collected for a qualifying run**:

| Task | PR | Fixes | Held heads | Verdict-less reviews | Refusal count |
|---|---:|---:|---:|---:|---:|
| `external-evals-t04` | #238 | 0 | 0 | 0 | None |
| `land-handoffs-t09` | #219 | 2 | 2 | 0 | None |
| `security-review-t05` | #227 | 1 | 0 | 0 | None |
| `security-review-t06` | #242 | 0 | 0 | 0 | None |
| `tag-gate-t02` | #239 | 0 | 0 | 0 | None |

The second board's counts and both boards' `factory show` output are unavailable. Consequently, the requirement that neither board exceed `land.max_fixes` (default **2**) was not established, even though no fetched value exceeds that default. Cross-board disagreement could not be assessed with only one board record.

`GIT_TERMINAL_PROMPT=0 git ls-remote origin 'refs/factory/land/*'` could not resolve GitHub. Current remote acceptance of the pushes and the required one-board-ref-per-instance/one-task-ref-per-open-PR inventory were not verified. A maintainer with network access, credentials and two real boards must run both watchers for at least one day and replace this blocked record with the observed results before t09 can be called complete.

## Files

- `docs/sessions/2026-12-29-land-handoffs-t09.md` — this blocked-run record.

## Commands run

- `git config --get remote.origin.url` — **PASS** (exit 0); origin is `git@github.com:PaddyMc/software-factory.git`.
- `git for-each-ref --format='%(refname)' refs/factory/land` and `git show <land-ref>:record.json` for each ref — **PASS** (exit 0); found the one board ref and five task refs documented above.
- `GIT_TERMINAL_PROMPT=0 GIT_SSH_COMMAND='ssh -o BatchMode=yes -o ConnectTimeout=5' git ls-remote origin 'refs/factory/land/*'` — **FAILED** (exit 128); DNS could not resolve `github.com`.
- `ls docs/sessions | grep -q 'land-handoffs-t09'` — **PASS** (exit 0).
- `UV_OFFLINE=1 uv run pytest -q` — **PASS** (exit 0; 1141 passed in 626.76 seconds).
- `git diff --check` — **PASS** (exit 0).
