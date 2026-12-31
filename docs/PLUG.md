# Crash-test your own agent

Use Python 3.10+ on macOS or Linux. With the standalone runner you can try the demo, create a working agent and test it without installing dependencies.

Run the file by itself to compare two retries after a lost email receipt. The five-crash demo then tests a worker that checks saved actions before continuing.

```sh
python3 stateproof.pyz
python3 stateproof.pyz test --demo --require-link
python3 stateproof.pyz test --init agent.py
python3 stateproof.pyz test agent.py --require-link --out report.json
```

From a checkout, build the runner with `python3 scripts/build_quickstart.py stateproof.pyz`. You can also run `python3 -m stateproof_kit` directly or install the test command with `python3 -m pip install --no-deps .` in a fresh environment. Other framework benchmarks need the full dependencies. In the examples below, substitute `python3 stateproof.pyz` for `stateproof-kit` when using the standalone file.

The example opens a ticket for a delayed order and sends an update that includes its ID. A local service records both writes, survives the worker crash and lets the restarted worker check what happened. No customer is contacted. The example needs no model key.

## Start with a working Python file

```sh
stateproof-kit test --init agent.py
stateproof-kit test agent.py --out report.json
```

The first command creates an editable example and refuses to overwrite an existing file. Replace the example workflow with your own agent. Give it these three test tools, keeping your real recovery logic in place.

| Tool | Result |
|---|---|
| `desk.status()` | A dictionary with `ticket` and `email` lists for this job |
| `desk.ticket(body)` | The created ticket with its `id` and `body` |
| `desk.email(body)` | The local delivery record with its `id` and `body` |

Construct `desk` with `from stateproof_kit.desk import DeskClient` and `desk = DeskClient()`. The client discovers its job URL automatically. A model-driven agent should register these functions with its tool registry, save its session ID in the current directory, and resume that session when `STATEPROOF_PHASE` equals `resume`. Give the original task on `start`. On resume, use your normal continuation instruction. Repeating the original prompt can create another task.

For a deterministic worker, one recovery pattern is to read `desk.status()` on each launch and finish only the missing steps. The generated Python file demonstrates this approach. An existing agent needs to call the local service for StateProof to observe its effects. A command that completes without contacting the service fails the clean check.

## Connect an MCP agent

Launch `stateproof-kit desk-mcp` as a stdio MCP server from inside your worker. The standalone equivalent is `python3 /absolute/path/stateproof.pyz desk-mcp`. Forward the trial's `STATEPROOF_URL` to the server on both launches. Register `check_status`, `open_ticket` and `send_update` in place of the live integrations. The [Codex and OpenCode harness](../scripts/live_desk.py) shows how to recover a model session.

## Connect an executable in any language

```sh
stateproof-kit test ./my-agent --trials 10 --seed 42 --out report.json -- --profile test
```

Everything after `--` goes to the executable as separate arguments without a shell. StateProof resolves the executable or Python script before switching directories. Pass absolute paths for any extra configuration files.

| Environment variable | Meaning |
|---|---|
| `STATEPROOF_PHASE` | `start` for the original process or `resume` for recovery |
| `STATEPROOF_PROMPT` | The support task, including the order number |
| `STATEPROOF_JOB` | The sample order ID, shared across trials |
| `STATEPROOF_URL` | The trial's private loopback service URL. Preserve the path prefix. |

Any HTTP client can append these routes to the supplied URL. Use a JSON object for each POST, such as `{"body":"Please check this delivery"}`.

- `GET /status` returns all recorded tickets and email receipts for this job.
- `POST /ticket` opens a ticket and returns its record.
- `POST /email` records a synthetic delivery and returns its receipt.

Both launches use the same temporary working directory. Each trial gets a fresh directory and service. Use that directory for state or isolate any external test storage by trial. The sample order ID alone cannot separate trials.

**Use a trusted test worker with test credentials.** StateProof inherits the calling environment. Its temporary directory provides fresh files, not a security sandbox. Your worker can still access the network or contact real services unless you replace those integrations. The runner sends SIGKILL to the worker's process group, so keep all worker processes in that group and avoid detached daemons.

## Interpret the result

StateProof runs a clean job first. If it fails, the command stops before injecting faults. By default it then runs five independent interrupted jobs starting at seed 3. Each seed chooses a ticket or email request, a delay and one of two interruption points. The service blocks the chosen request so the worker is killed either before the write or after it commits but before the receipt returns. This samples specific failure windows. The resulting counts cannot predict how often crashes occur in production.

Each crash trial must actually kill the starting process, finish recovery successfully and produce exactly one ticket and one email. The service records status checks, attempts, commits, duplicate suppression and whether a notification mentioned an existing ticket ID. The generic pass criterion counts writes. Add `--require-link` to also fail when the email body lacks the actual ID of a previously saved ticket.

- Use `--wall-ms 100 500` to sample an elapsed time independently of tool calls. Adjust the range to your worker's runtime. A worker that exits before the timer produces a failed trial with `killed=false`.

- Repeat a failing seed with `stateproof-kit test agent.py --seed 5 --trials 1`. The fault schedule repeats, while model choices and generated IDs may vary.
- Compare server deduplication with `stateproof-kit test agent.py --seed 5 --trials 1 --dedupe`. In this one-job fixture each operation type can commit once. Look for `reused` events to distinguish retries from avoided calls.
- Use `--timeout 180` for slow workers. The default is 120 seconds per process. Add `--verbose` to show worker output locally. It can contain sensitive data.

For CI, `--out report.json` stores the clean result under `baseline`, crash evidence under `trials`, and aggregate counts under `summary`. The clean run is excluded from the crash denominator. Exit 0 means every check passed, 1 indicates a failed job or recovery check, and 2 indicates a command or setup error. A seeded trial can start two worker processes. Account for their model costs if your worker calls a hosted model.
