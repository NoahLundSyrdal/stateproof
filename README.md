# StateProof

**Would your agent refund $70 instead of $35?** Crash-test your worker before you deploy. StateProof interrupts it mid-request, restarts it and checks what the simulated payment service actually saved. Run the demo on macOS or Linux with Python 3.10+. It works offline after cloning.

```sh
git clone --depth 1 https://github.com/NoahLundSyrdal/stateproof.git
cd stateproof
python3 -m stateproof_kit checkout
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

## Try it locally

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

## Test your own agent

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
