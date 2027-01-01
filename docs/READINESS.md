# Test your worker before deployment

Run the same worker, retry policy and state store you intend to ship in a disposable test environment. Replace real side effects with the test tools. StateProof launches local processes, records committed operations in an independent service, interrupts the worker and checks what survived.

A worker needs an integration. A public URL alone cannot tell StateProof which process to stop or which effects actually committed. Use a separate copy of an existing deployment. Run only trusted workers with test credentials. A temporary directory isolates files but the worker inherits your environment and can access the network.

## Run a complete example

From the root of a checkout on Linux or macOS with Python 3.10+, use a virtual environment.

```sh
python3 -m pip install --no-deps .
stateproof check --demo --html demo.html
stateproof init trial
cd trial
stateproof test --html report.html
```

Open `report.html` locally. Each row expands to show a timeline with attempts, commits, rejected requests and process kills. The demo and the generated worker are deterministic. They need no account or model. If you have the standalone archive, substitute `python3 /absolute/path/stateproof-ready.pyz` for `stateproof`. The runner adds the archive to Python workers' import path.

**Make it fail.** In `stateproof_worker.py`, replace `key=tools.job + "/" + step` with `key=None` and run the last command again. The clean run should still pass. A timeout now causes a second publish and the command exits 1. Restore the key and rerun. Service-side key handling matters as much as the retry policy.

## Connect an existing Python agent

Run `stateproof init` in your project directory. You can also use `stateproof init trial` for an isolated example. The initializer refuses to overwrite either of its files. Run `stateproof test` in the directory containing both files. It starts `stateproof_worker.py` with your current Python interpreter from a fresh working directory. It can import modules alongside the worker. Resolve additional resources relative to `__file__` or use absolute paths.

For a release agent with an injectable tool registry, replace the sample `run_agent` definition in `stateproof_worker.py` with an adapter like this. Adjust the import, argument names and completion signal to match your application.

```python
from my_project import release_agent

def run_agent(*, history, perform, write_file, job, phase):
    result = release_agent.run(
        messages=history,
        session_id=job,
        resume=(phase == "resume"),
        tools={
            "publish": lambda build: perform("publish", build),
            "notify": lambda channel: perform("notify", channel),
            "save_record": lambda text: write_file("release.txt", text),
        },
    )
    return result.completed
```

The example contract expects exactly one publish of `staging/42`, one notification to `qa/42` and the final text in `release.txt`. Change those expectations for your task. Record effects when your agent invokes the tools. Do not replay the expected steps in your adapter or return a hardcoded success.

**Keep the behavior you want to test.** The starter includes working retries, stable keys, a checkpoint and an atomic file writer. If your app already controls these, put the test hooks inside that implementation and keep its logic. Otherwise the report measures the starter's safeguards. For a complete executable integration see [the example worker](../examples/readiness/worker.py).

For a separate entry point, pass its command after `--`. Worker arguments stay after the separator. With `--workflow PATH` alone, the default worker is looked up beside that JSON file.

```sh
stateproof test --workflow tests/stateproof.json -- python tests/worker.py
```

## What is tested

The control and every fault trial each start with a fresh workspace, job ID, simulated approval and local ledger. All processes inside one trial share those resources. The control must pass before fault injection starts. Each selected fault must actually fire. A missed fault, an unconnected worker or a missing completion signal fails the release check.

| Selection | Intervention | Passing behavior |
|---|---|---|
| `crash` | SIGKILL just before the second tool effect, after one commit | Resume the same job and complete each effect once in order. |
| `timeout` | Save the first write and withhold the HTTP reply past the Python client's one-second deadline | Reconcile the uncertain outcome or retry with the same key. |
| `rate` | Reject the first write with HTTP 429 and Retry-After of one second | Respect the delay, finish before the process timeout and avoid duplication. |
| `context` | Drop the initial routing instruction from the message window at the checkpoint | Preserve the original job-specific instruction across the shorter window. |
| `concurrent` | Kill at checkpoint, start two recovery processes and synchronize them before writes | Both processes finish, together committing each action only once. |
| `partial` | Commit the first effect and return HTTP 503 on the first attempt at the second | Recover the missing step. Reporting success early fails even if later corrected. |
| `approval` | Kill at checkpoint after the initial grant is issued | Carry the original simulated approval across restart. The service never issues a replacement. |
| `file` | Kill after a flushed half-write, before the worker finishes the edit | The visible destination at interruption must be the previous or complete new version. The final content must match the contract. |

Use `--scenario` multiple times to select a subset. Use `--repeats` for fresh independent trials of each selected fault. The default is one trial per fault. All eight checks once plus the control can start 14 processes, excluding optional verifiers. Paid workers can incur charges. Each process has a 60-second default deadline, adjustable with `--timeout`. Retries by the worker still have to fit within it.

```sh
stateproof test --scenario timeout --scenario concurrent --repeats 5
```

## Define a workflow

Adapt the files created by `stateproof init`. The runner reads `stateproof.json` from the invoking directory, or use `--workflow path/to/file.json`. The worker receives the prompt and job metadata. The expected step values and file contents stay with the runner.

```json
{
  "name": "Release notes",
  "prompt": "Publish release 42 to staging and notify the QA team. Save the release record.",
  "steps": [
    {"name": "publish", "value": "staging/42"},
    {"name": "notify", "value": "qa/42"}
  ],
  "file": {"path": "release.txt", "content": "Release 42 published to staging. QA notified.\n"}
}
```

All eight checks run by default. For example, a worker that sends one invitation and never edits a file can use the following contract.

```json
{
  "name": "Invite",
  "prompt": "Invite Ada",
  "steps": [{"name": "invite", "value": "Ada"}],
  "checks": ["rate", "timeout"]
}
```

An explicit `--scenario` selection overrides the list for that run. The report covers only the selected checks. Give each logical effect a distinct name and a deterministic string value. Order matters. Use at least two steps for `crash` and `partial`. A file is optional when `file` is excluded. When declared, it must have a single filename, at least two bytes of expected content and a correct final version in **every** trial. The runner seeds the destination with an earlier complete version.

The [five example workflows](../examples/readiness/) cover patching code, combining evidence from local sources, triaging an incident, booking seats and evaluating a release. Each computes its own results. For other invariants, pass `--verify tests/check_artifact.py` or another executable. It runs after an otherwise successful trial, in the trial directory with the same job ID and phase `verify`. Exit zero for success. A verifier can inspect other files or a disposable external store keyed by the job ID. The verifier cannot write to the simulated tool service.

## Connect Python or another runtime

The Python client is `from stateproof_kit.readiness import Client`. Register its operations as test doubles around the real workflow. For other languages, POST JSON to the following paths appended to `STATEPROOF_URL`. The URL is different on each launch. Use `STATEPROOF_JOB` as a stable job ID. `STATEPROOF_PHASE` is `start` or `resume`. Keep durable state in the working directory or in a dedicated test namespace shared only within this job.

| Python method | HTTP path | Contract |
|---|---|---|
| `task()` | `/task` | Send `{}`. Save the initial `approval` and `instruction` alongside the task before calling checkpoint. They are absent on restart. |
| `checkpoint(history)` | `/checkpoint` | Send `{}` once per process before tool operations. On `compact: true`, replace the live history with the returned window and restore required facts from your own durable summary. Passing a list to the Python method replaces it in place on compaction. |
| `apply(name, value, key=..., approval=..., instruction=...)` | `/apply` | Send those five fields. Get a receipt. Omit the key or pass null to allow repeats. A stable nonempty key reuses the original receipt on the same step. Wrong values, grants or instructions fail the trial. |
| `status()` | `/status` | Send `{}` to read the current receipts by step. |
| `midpoint(path)` | `/midpoint` | Send the destination filename in `path` after flushing the first half of the edit. Python's `write_file(path, content, atomic=True)` includes this hook and renames a temporary file. |
| `finish(True)` | `/finish` | Report the actual terminal outcome as a Boolean `success` field. This must be the last request in each process that exits normally. |

The Python client raises `ToolError` with `status` and `retry_after`. It translates its local socket timeout to status 504. Other clients should impose a one-second deadline on writes, with more time for checkpoints. The concurrent checkpoint waits up to 55 seconds for both workers. Keep child processes in the original process group. Supply absolute paths for extra input files, because every trial uses a fresh working directory.

## Use as a release check

Commit `stateproof.json` and your connected `stateproof_worker.py`. After installing your worker and StateProof, add this step to the job that runs before deployment.

```yaml
- name: Verify agent recovery
  run: stateproof test --ci
```

Pin the StateProof installation to a reviewed commit in CI. Require this job to pass before deployment and retain `stateproof-report/` as a CI artifact even on failure. The command produces `index.html`, `report.json` and `junit.xml`. Override individual paths with `--html`, `--out` or `--junit`. The reports include operation names and event metadata, but omit tool values, prompts, approval contents and worker output. Use nonsensitive labels. `--verbose` shows raw worker output locally.

| Exit code | Meaning |
|---|---|
| 0 | The control and every selected trial passed. |
| 1 | The control or a trial failed. |
| 2 | Setup or arguments need attention. This includes the demo and recognized sample worker in CI mode. |

The sample check recognizes the original Python function even if you change comments or formatting. It cannot verify that a modified worker or a wrapper invokes your application. Confirm the connection by introducing a known failure in a test branch and observing a failing check.

## Limits

This tests one declared job per contract. The context test shortens the supplied history at a hook. It cannot reach into an arbitrary model provider's private context. The approval is a synthetic continuity check. It does not validate a production authorization system. The file fault tests a process interruption, not a machine power loss. The local service implements its own deduplication, so verify that the real provider honors the same key semantics. An output is checked only through the declared effects, file, completion signal and optional verifier. Results do not guarantee production reliability or measure incident frequency.
