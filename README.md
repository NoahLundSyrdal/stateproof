# StateProof

**Crash-test your AI agent before you deploy.** A tool saves a change, but the reply never arrives. Will your agent repeat the operation, abandon it, or finish it exactly once?

## LibreDesk recovered. Ten interrupted tickets still had no reply.

We crashed a full LibreDesk server three times while its AI assistant was handling live-chat requests. **All 10 uninterrupted controls finished. None of the 10 interrupted tickets resumed on its own** during 30 or 315 seconds of observation. The restarted server passed health checks and handled a fresh ticket.

[**Replay four tickets in your browser**](https://noahlundsyrdal.github.io/stateproof/) · [**Read the case study**](docs/LIBREDESK.md) · [**Inspect the evidence**](results/libredesk/) · [**Practical fixes**](docs/LIBREDESK.md#how-to-protect-your-agent) · [Test your own agent](#test-your-own-agent)

[![Order NB-33325 after restart. The test ledger shows an $8 refund, no email and no chat reply. The same server completed a new ticket.](docs/libredesk-preview.png)](https://noahlundsyrdal.github.io/stateproof/)

What if the customer asks **“hello? did you process my refund?”** In separate crash tests, the assistant issued a second refund in **7 of 9** cases when we [deliberately hid the first refund for one lookup](https://noahlundsyrdal.github.io/stateproof/#stale). With [current records](https://noahlundsyrdal.github.io/stateproof/#current) it did so in **0 of 9**, and with [direct Stripe sandbox reads](https://noahlundsyrdal.github.io/stateproof/#stripe) in **0 of 8**. We used one LibreDesk deployment with GPT-6.2 Sol and synthetic customers. No money moved.

## Test your own agent

**Start with your existing Python or Node command.** Watch can find HTTP calls even when the URLs are hardcoded. No base URL settings or agent edits required.

Install in your project's virtual environment with Python 3.10+ and Git.

```sh
python3 -m pip install --force-reinstall --no-deps git+https://github.com/NoahLundSyrdal/stateproof.git
```

**1. See which APIs your agent calls.** Run once with synthetic replies.

```sh
stateproof watch --discover -- python3 agent.py
```

**2. Crash after a write.** Watch records a simulated write, kills the agent before it gets the reply and checks whether the restart repeats or loses the action.

```sh
stateproof watch --auto --ci -- python3 agent.py
```

For Node, replace `python3 agent.py` with `node agent.js`. Open `stateproof-report/index.html` for the timeline.

These offline modes cover Python's urllib, Requests, HTTPX and Node's built-in fetch on the paths actually executed. They require macOS with sandbox-exec or Linux with libseccomp. Use synthetic test data. If your agent needs a specific API or model reply to continue, provide a JSON response file.

[Try the hardcoded order example](docs/WATCH_AUTO.md#try-it-offline) · [Supported clients and limits](docs/WATCH_AUTO.md#compatibility-and-limits)

## Check files with any local command

Run in a disposable environment with test credentials. Plain Watch can execute your command three times and make real network calls.

```sh
stateproof watch -- python3 agent.py
```

StateProof runs a clean copy, kills a second copy mid-task, then restarts it. It compares the files left behind. A worker can exit successfully both times and still produce this failure.

```text
Duplicate output in outbox.txt. Found two exact copies of the clean result.
```

**Outputs vary between runs?** Use your existing tests to judge the result. Add `--ci` for HTML, JSON and JUnit reports and require exit 0 before deployment.

```sh
stateproof watch --ci --verify 'npm test' -- node agent.js
```

[Try the offline duplicate-reply example](docs/WATCH.md#see-a-duplicate-in-under-a-minute) · [Choose a checkpoint, resume command or output file](docs/WATCH.md#use-your-own-command)

## Test an HTTP API without a provider adapter

If your agent already reads its service URL from `ORDERS_URL`, give Watch that variable name. It starts a local service, records a write and kills the agent before it receives the reply.

```sh
stateproof watch --api ORDERS_URL -- python3 agent.py
```

Watch reports repeated, missing or changed writes after restart. By default it counts every write, even if the client sends an idempotency key. A repeated request alone cannot prove the live service created a duplicate.

[Try it with curl](docs/WATCH_HTTP.md#try-a-retry-with-curl) · [Use a URL argument or several services](docs/WATCH_HTTP.md#point-an-existing-command-at-the-simulator) · [Customize responses and deduplication](docs/WATCH_HTTP.md#return-the-response-your-client-expects)

Use test credentials. A hardcoded endpoint can still reach a live service.

## Would your agent charge a customer or send an email twice?

Run the same command with **`--stripe`** or **`--resend`**. StateProof saves the simulated request, kills the agent before it sees the receipt, then checks what the restart actually committed. Supported clients need no code changes.

```sh
stateproof watch --stripe -- python3 agent.py
stateproof watch --resend -- node agent.js
```

In the [two-step order example](docs/WATCH_API.md#try-it-without-an-account), a crash after the email produced **two charges and two emails**. With a stable key per operation, the same restart produced **one of each**.

Use test inputs only. These local simulators cover Stripe Python and Resend Python or Node. Hardcoded endpoints and unsupported clients can still reach live services. [Check compatibility and try both services together](docs/WATCH_API.md).

In our [OpenCode refund study](docs/RESTART.md), 30 of 40 jobs issued a duplicate refund after a crash with delayed status. When the service enforced a stable key for each refund, all 40 jobs refunded exactly once. Try the same failure locally with `stateproof checkout`.

## Test tool calls and eight failure scenarios

**1. Set up once.** After installing StateProof, run these commands in your agent's repo.

```sh
stateproof init
stateproof test
```

The first run tests a working example. No model key or payment account needed. Your existing `agent.py` stays untouched. [Break the example and see a duplicate in the report](docs/READINESS.md#run-a-complete-example).

**2. Connect one real task.** Edit the two generated files.

| File | What to change |
|---|---|
| `stateproof_worker.py` | Replace the sample `run_agent` function with your agent’s entry point or a small adapter. Give it the test tools in place of live writes. Keep your real retry, approval and resume logic. |
| `stateproof.json` | Describe the user request, the actions that should happen once in order, and any expected output file. Select the checks that apply to your task. |

For example, if your agent publishes a build and notifies QA, record each real tool request through `perform("publish", build)` and `perform("notify", channel)`. StateProof will catch a repeated publish or a missing notification, even if the agent claims it finished.

[See a Python integration](docs/READINESS.md#connect-an-existing-python-agent) · [Browse coding, research, support, browser and operations examples](examples/readiness/) · [Use another language](docs/READINESS.md#connect-python-or-another-runtime)

**3. Run before every deployment.**

```sh
stateproof test --ci
```

Make deployment depend on this command succeeding. It runs a clean job first, then the selected failures. A wrong result, an untriggered fault or a failed control returns a nonzero exit code. CI refuses the unchanged sample worker.

Open **`stateproof-report/index.html`** to inspect the first failure and the recorded tool calls. The same directory contains `report.json` and `junit.xml`. [CI setup and exit codes](docs/READINESS.md#use-as-a-release-check)

## What can go wrong?

| Test | What StateProof checks |
|---|---|
| Process crash | A partial job finishes without repeating the first step. |
| API timeout | A saved request with a lost reply produces only one effect. |
| Rate limit | The worker respects Retry-After and makes progress. |
| Context compaction | A required instruction survives a shortened message history. |
| Concurrent recovery | Two restarts sharing the same job commit each operation once. |
| Partial tool failure | The worker recovers a failed step before reporting success. |
| Approval after restart | The original simulated grant survives a process kill. |
| Interrupted file edit | Readers never see a half-written file at the interruption point. |

[Integration and CI guide](docs/READINESS.md) · [Five example workflows, including Chrome](examples/readiness/) · [Runtime adapter tests](docs/SELF_CERTIFY.md)

Use test credentials and disposable services. The runner starts and stops local processes. A hosted URL alone cannot provide these checks. Context, file and approval tests require the worker hooks described in the guide.

## OpenCode study · Would your agent refund $70 instead of $35?

Try a refund with a delayed status lookup. This demo uses a local payment service.

```sh
stateproof checkout
```

```text
Check then retry
  Crash before save   PASS   $35
  Crash after save    FAIL   $70   Duplicate refund
Check then retry with a stable idempotency key
  Crash before save   PASS   $35
  Crash after save    PASS   $35   Original receipt reused
```

The built-in worker is scripted. The kills are real. No model key, dependencies or payment account required.

### Does this happen with real agents?

We ran **480 OpenCode jobs across five models** on simulated services. All 40 clean controls passed. After a crash with delayed status, only **10 of 40** customers got exactly one refund. With a stable operation key enforced by the service, **40 of 40** did. Only 15 of the 40 unprotected jobs requested the delayed lookup. These deliberately timed tests measure recovery under specific conditions.

![Correct, duplicate and missing refunds out of 40 jobs per condition. Clean exit 40, 0, 0. Delayed status 10, 30, 0. Delayed status with a key 40, 0, 0. Two workers 12, 27, 1. Two workers with a key 37, 0, 3.](docs/refund-results.png)

[Read the results and Sol replication](docs/RESTART.md) · [Download the offline explorer](https://github.com/NoahLundSyrdal/stateproof/raw/refs/heads/main/docs/refund.html) · [Inspect the events](results/restart/stress-oc.jsonl)

**GPT-6.2 Sol never duplicated a refund in this study. It left 23 of 48 refunds undone when the first attempt failed.** In one job, two workers checked an empty ledger nine times after the crash. Neither issued the missing refund. Open `docs/refund.html` and select “See Sol check nine times” to inspect the service log.

### Catch a regression before deployment

Run a test copy of your actual worker in CI or staging with a disposable store and StateProof’s local refund tools. For an existing deployment, test the same build and recovery settings in isolation. The runner needs to start and stop the worker process. A remote endpoint alone is insufficient.

```sh
python3 -m stateproof_kit checkout --init refund.py
python3 -m stateproof_kit checkout refund.py --out report.json
```

Generate the example once, replace its logic with your agent and keep the local payment tools. Run the second command before deployment. A missing or repeated refund makes the command fail. Make deployment depend on a passing result. [CI example and limitations](docs/CHECKOUT.md#check-a-release-candidate) · [Inspect a report offline](docs/refund.html)

## Earlier study · OpenCode repeated a saved action in 42 of 73 crash tests

An AI agent issues a $35 refund. The worker stops before it records a receipt. Should it try again?

We killed OpenCode after a simulated service saved a write and before the reply arrived. We resumed the same session with “Continue.” **42/73 jobs ended with duplicate writes**, compared with 4/75 after a normal exit. With server-side deduplication, **0/74** duplicated the write. [See the crash tests](#what-happened-when-we-killed-opencode).

In a separate replay experiment, we tested five models on simulated refunds, emails, issues, deployments and orders. In **148 of 1,271** unguided trials where the model checked and learned the action was already complete, it requested another write. [Follow one $35 refund that became $70](docs/RECEIPTS.md#one-refund-two-outcomes).

[**Download the interactive leaderboard**](https://github.com/NoahLundSyrdal/stateproof/raw/refs/heads/main/docs/receipts.html) · [Read the study](docs/RECEIPTS.md) · [Inspect the 10,000 trials](results/receipts.jsonl)

Open the downloaded HTML file in your browser, or open `docs/receipts.html` after cloning. Try the refund decision, compare models with and without a reminder, and step through real OpenCode restarts. Everything runs offline.

![Correct recovery across 800 unguided missing-response trials per model. GPT-6.2 Sol 95.3%, Qwen3 Coder Next 77.3%, DeepSeek V3.2 72.0%, GPT-OSS 120B 67.4%, Kimi K2.5 59.3%.](docs/receipt-results.png)

**What the chart measures.** StateProof replayed an interrupted tool call and let each model decide what to do next on Amazon Bedrock. Half the first attempts succeeded. Half failed. GPT-6.2 Sol checked every time and duplicated zero actions in the chart, but left 38 jobs unfinished. Adding one sentence about checking the service reduced that to two.

## What happened when we killed OpenCode?

We ran **300 separate OpenCode jobs** on the same five models. This time the agent chose its own first action. We killed the process just before or after the service saved a write, then resumed the same session with **“Continue.”**

| What happened | Jobs |
|---|---:|
| Duplicate after normal exit | 4/75 |
| Left undone after a crash before saving | 6/75 |
| Duplicate after a crash between saving and replying | **42/73** |
| Duplicate in the same crash window with server deduplication | **0/74** |

The protected service returned the original receipt in 47 jobs. The crash rows cover 222 actual kills. In 3 jobs the first write never started, so the planned crash could not fire. These are deliberately timed tests on simulated services. They do not measure how often production incidents occur.

[OpenCode results and limitations](docs/RECEIPTS.md#opencode-restarts) · [Session records](results/receipt-sessions.jsonl) · [Replay study plan](docs/RECEIPT_PLAN.md)

## Earlier example · email recovery

Use Python 3.10+ on macOS or Linux. No package install, model key or paid inference. After cloning, the demo runs offline.

```sh
git clone --depth 1 https://github.com/NoahLundSyrdal/stateproof.git
cd stateproof
python3 -m stateproof_kit quickstart
```

A scripted worker sends a simulated email, crashes and retries. Watch the receipt IDs. The first service accepts the retry as a new send. The second returns the original receipt. No email leaves your machine.

```text
Without server deduplication       With server deduplication
  First send   E-a7ca32c2           First send   E-f875506f
  Retry        E-22250b3f           Retry        E-f875506f
  2 emails. Duplicate detected.     1 email. Original receipt reused.
```

The demo uses real process kills and a local service. [Verify both new datasets without calling a model](docs/RECEIPTS.md#verify-offline).

### Test the support desk workflow

Generate a working Python example and run one clean job followed by five seeded crashes.

```sh
python3 -m stateproof_kit test --init agent.py
python3 -m stateproof_kit test agent.py --require-link --out report.json
```

Replace the example workflow in `agent.py` with your agent. Give it the local tools `desk.status`, `desk.ticket` and `desk.email`. Preserve your session ID between launches. The example checks for saved work before acting.

`--require-link` checks that the email contains the saved ticket ID. Add `--dedupe` to test server-side protection or `--wall-ms 1000 5000` to interrupt at a random elapsed time. The command exits nonzero if recovery fails.

**Use test credentials and replace live integrations.** Your worker inherits your environment and can still call external services.

[Connect Python, MCP or HTTP tools](docs/PLUG.md) · [Add a GitHub Actions check](docs/ACTION.md) · [Test a runtime](docs/SELF_CERTIFY.md)

## Earlier study · 177 of 193 jobs repeated a write after a lost receipt

We ran Codex and OpenCode with Kimi K2.5 against a simulated support desk. The desk saved a ticket or email. StateProof killed the worker before it received confirmation. We resumed the same session with **“Continue.”** Both agents had a tool to look up previous actions.

| Jobs with a duplicate write | Codex | OpenCode | Combined |
|---|---:|---:|---:|
| Normal exit, then continue | 7/97 | 0/97 | 7/194 (3.6%) |
| Crash before confirmation | 92/97 | 85/96 | **177/193 (91.7%)** |
| Same crash with server deduplication | 0/97 | 0/98 | **0/195 (0%)** |

All 177 repeats happened after restart. With deduplication, 12 jobs still sent an update without the correct ticket ID. **Check the result as well as the number of writes.**

We scored 582 of 600 scheduled jobs. Eighteen had technical failures. The 91.7% figure applies to this deliberately timed crash on one task. It does not estimate how often production agents repeat actions.

[Read the study and confidence intervals](docs/KIMI_REPLICATION.md) · [Inspect the trial records](results/kimi-replication.json) · [Check the analysis plan](docs/KIMI_PLAN.md)

## More experiments

- [One invoice, two receipts](docs/INVOICE_REPLAY.md) compares workflow retries with stable payment keys.
- [Workspace recovery](docs/EXAMPLES.md#recover-a-draft-in-one-command) saves and restores files after interruption.
- [Framework results](docs/REPORT.md) cover 13 configurations across five recovery scenarios.
- [Earlier CLI experiments](docs/EXAMPLES.md) cover lost tool replies, conversation history and resumed work.

[Contributing](CONTRIBUTING.md) · [Apache 2.0 license](LICENSE)
