# StateProof

**Crash-test your AI agent.** Kill it mid-task, restart it, and check what actually happened to its tickets, emails and files.

## 177 of 193 jobs repeated a write after a lost receipt

We ran Codex and OpenCode with Kimi K2.5 against a simulated support desk. The desk saved a ticket or email. StateProof killed the worker before it received confirmation. We resumed the same session with **“Continue.”** Both agents had a tool to look up previous actions.

| Jobs with a duplicate write | Codex | OpenCode | Combined |
|---|---:|---:|---:|
| Normal exit, then continue | 7/97 | 0/97 | 7/194 (3.6%) |
| Crash before confirmation | 92/97 | 85/96 | **177/193 (91.7%)** |
| Same crash with server deduplication | 0/97 | 0/98 | **0/195 (0%)** |

All 177 repeats happened after restart. With deduplication, 12 jobs still sent an update without the correct ticket ID. **Check the result as well as the number of writes.**

We scored 582 of 600 scheduled jobs. Eighteen had technical failures. The 91.7% figure applies to this deliberately timed crash on one task. It does not estimate how often production agents repeat actions.

[Read the study and confidence intervals](docs/KIMI_REPLICATION.md) · [Inspect the trial records](results/kimi-replication.json) · [Check the analysis plan](docs/KIMI_PLAN.md)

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

The demo uses real process kills and a local service. To verify the published numbers without calling a model, run `python3 -m scripts.kimi_summary results/kimi-replication.json`.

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

## More experiments

- [One invoice, two receipts](docs/INVOICE_REPLAY.md) compares workflow retries with stable payment keys.
- [Workspace recovery](docs/EXAMPLES.md#recover-a-draft-in-one-command) saves and restores files after interruption.
- [Framework results](docs/REPORT.md) cover 13 configurations across five recovery scenarios.
- [Earlier CLI experiments](docs/EXAMPLES.md) cover lost tool replies, conversation history and resumed work.

[Contributing](CONTRIBUTING.md) · [Apache 2.0 license](LICENSE)
