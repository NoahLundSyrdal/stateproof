# Crash-test an existing command

For hardcoded URLs in supported Python and Node clients, [discover calls and test restarts offline](WATCH_AUTO.md).

For other configurable HTTP services, use [Watch with `--api`](WATCH_HTTP.md). No provider adapter is required.

Run StateProof from the directory where you normally start your agent. Pick a noninteractive task that finishes on its own. No imports, worker adapter or configuration file are required.

For payments and emails, use [the local Stripe and Resend simulators](WATCH_API.md) to check committed API writes without changing supported agents.

**Use a test account and disposable services.** StateProof makes two project copies. The command can run three times, incur model charges and repeat external actions. A copy is not a sandbox. Absolute paths, credentials stored in project files, external databases and network calls can still reach real systems. Use relative project paths and trusted commands.

## See a duplicate in under a minute

From a [StateProof checkout](https://github.com/NoahLundSyrdal/stateproof) with Python 3.10+ on macOS or Linux, run these commands in a virtual environment.

```sh
python3 -m pip install --no-deps .
cd examples/watch
stateproof watch --ci -- python3 agent.py
```

The [offline ticket worker](../examples/watch/agent.py) queues a reply, then saves a status file. A normal run succeeds. A restart can schedule two replies even though the final ticket status looks correct. The first test **should exit 1**. Open `stateproof-report/index.html` to see the interruption and the difference.

```text
Duplicate output in outbox.txt. Found two exact copies of the clean result.
```

Run the same check with the worker's existing resume command. It checks for a queued reply before writing. This time the test should exit 0.

```sh
stateproof watch --after outbox.txt --resume 'python3 agent.py --resume' -- python3 agent.py
```

## Use your own command

Replace everything after `--` with your normal command, including its arguments. Activate the environment containing your dependencies first. If the result is deterministic, the defaults compare project files byte for byte.

```sh
stateproof watch -- python3 agent.py "Create the release notes"
stateproof watch -- node agent.js --ticket 42
```

For generated code or other variable results, use an existing test command as the judge. StateProof runs it once after the clean job and once after recovery. Both must exit zero. Pick a test that fails on the unfinished task.

```sh
stateproof watch --verify 'python3 -m pytest -q tests/test_export.py' -- python3 agent.py "Implement CSV export"
```

| If you need to… | Add before `--` |
|---|---|
| Interrupt after a specific checkpoint | `--after checkpoint.json` requires a new or modified regular file. A missed trigger fails. |
| Ignore timestamps or noisy logs | `--expect result.csv` compares that file only. Repeat for more files. Each must be new or changed on the clean run. |
| Check an agent that only prints a deterministic answer | `--stdout` compares the clean command's nonempty stdout with the restarted command's stdout. |
| Use the agent's resume mode | `--resume 'python3 agent.py --resume'` runs in the interrupted copy. |
| Supply a test setting | `--env MY_TEST_API_KEY` passes a named variable from your shell. Repeat for additional names. |
| Give each process more time | `--timeout 300` sets the limit in seconds. The default is 120. |
| Inspect command output | `--verbose` shows potentially sensitive output. Captured stdout stays private with `--stdout`. |
| Gate a deployment | `--ci` saves HTML, JSON and JUnit in `stateproof-report/`. Require exit 0 before deploying. |

The options `--expect`, `--verify` and `--stdout` replace the default comparison of all files. Combine them to require all selected checks. A verifier alone can check a task that produces no files. Commands run directly with stdin closed. StateProof splits quoted resume and verification commands into arguments without evaluating shell syntax.

## What a pass means

1. StateProof copies the current directory twice. It runs the clean command in one copy and records the changed, added and removed regular files.
2. In the other copy, it starts the same command. It sends SIGKILL to the process group when it observes a write to a nonempty output or a deletion from the clean run's list. If it sees neither, it interrupts at 60% of the clean runtime. The report records which trigger fired. With `--after` the timer fallback is disabled. Polling can miss short-lived changes.
3. StateProof restarts the command in that same interrupted copy, preserving its files and temporary home. It checks the final result and removes both copies. An unsuccessful control, missed kill, timeout, missing evidence or mismatch exits 1. Setup and usage errors exit 2.

A pass covers one interruption and the selected results. A timed kill can occur before useful work starts. A difference can come from ordinary variation. Equal files cannot prove that a payment or message happened once, and a printed success message can hide a failed task. Use [the instrumented checks](READINESS.md) for independent tool receipts, lost replies, rate limits and concurrent recovery. A hosted URL alone cannot restart the remote worker.

## Workspace and privacy

Allow space for two copies. StateProof skips `.git`, `.venv`, `venv`, `.env`, `.env.*`, Python cache directories and `stateproof-report`. Use an activated environment instead of calling `.venv/bin/python` inside the copy. Internal relative symlinks are preserved. Absolute links and links that leave the copy are unsupported. The comparison covers regular file contents, excluding permissions, link metadata, empty directories and files outside the project.

Each trial gets its own temporary `HOME` and `TMPDIR`. Commands inherit `PATH`, `LANG`, `LC_ALL`, `TZ` and explicitly named variables. Python bytecode writes are disabled. The reports include filenames, outcomes and timings. They omit command arguments, file contents, stdout and environment values. Review filenames before sharing a report.
