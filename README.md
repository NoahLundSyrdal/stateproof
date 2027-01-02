# StateProof

**Crash-test your AI agent before you deploy it.** An order goes through, but the agent crashes before it gets the receipt. Will it place a second order, skip the confirmation email, or finish the job exactly once?

StateProof runs your command normally, kills a second run after a simulated API write, then restarts it. It compares what the two runs saved. A worker can exit successfully and still fail the test.

[**Build a test for your agent**](https://noahlundsyrdal.github.io/stateproof/#test) · [See a failed report](https://noahlundsyrdal.github.io/stateproof/reports/duplicate/) · [Replay the LibreDesk case study](https://noahlundsyrdal.github.io/stateproof/libredesk/)

## Test your own agent

From your project directory, activate your agent’s environment. Choose a **trusted, noninteractive task** that finishes on its own and makes an HTTP write. Use synthetic inputs and leave out secrets. Replace everything after `--` with your usual Python or Node command.

```sh
curl -fsSLO https://noahlundsyrdal.github.io/stateproof/stateproof.pyz &&
python3 stateproof.pyz watch --auto --ci -- python3 agent.py
```

For Node, use `node agent.js` after `--`. No agent edits or pip install required. The first line downloads the [standalone runner](scripts/build_quickstart.py) into your project. Run just the second line next time.

**Open `stateproof-report/index.html`** for the timeline. A repeated write can look like this.

```text
Simulated commits: 1 clean, 2 with restart.
Repeated https://orders.invalid POST route 2 after restart (matches clean write #1).
```

- **If a write repeats**, persist one key per approved action and reuse it on retries. If the real service honors that key, model it with `--dedupe-header Idempotency-Key` before `--`. [Compare the passing report](https://noahlundsyrdal.github.io/stateproof/reports/deduplicated/).
- **If a step goes missing**, save unfinished work durably. Use `--resume 'python3 agent.py --resume'` before `--` if your agent has a separate recovery command.
- **If the clean run stops early**, try `python3 stateproof.pyz watch --discover -- python3 agent.py`. For model calls or specific API responses, [provide a response file](docs/WATCH_AUTO.md#try-it-offline). Mark inference POSTs with `"effect": false` so the crash hits the business action.

### What this tests

The portable runner needs Python 3.10+ on macOS with `sandbox-exec` or Linux with `libseccomp`, including for Node agents. Offline mode handles Python urllib, Requests, HTTPX and Node 18+ built-in fetch, including hardcoded URLs. It blocks network access and uses synthetic replies. It can still access local files.

The test covers the paths your agent actually runs. A duplicate in the simulator tells you to check the real service’s retry behavior. A pass cannot certify production behavior. A hosted URL alone cannot be restarted. [See compatibility and limits](docs/WATCH_AUTO.md#compatibility-and-limits).

### Prefer an installed CLI?

Use a virtual environment with Git installed.

```sh
python3 -m pip install --no-deps git+https://github.com/NoahLundSyrdal/stateproof.git
stateproof watch --auto --ci -- python3 agent.py
```

No agent handy? Run `python3 stateproof.pyz` or `stateproof quickstart` for the built-in lost-email demo. It needs no model key or live service.

## Make it a deployment check

Use the same `watch --auto --ci` command in CI and require exit 0. The report directory also contains `report.json` and `junit.xml`. A failed control or missed crash also returns nonzero. Check the timeline before attributing a failure to your agent.

| If your workflow uses… | Start here |
|---|---|
| Files or generated artifacts | [Compare outputs or run your existing tests](docs/WATCH.md) |
| Stripe or Resend SDKs | [Simulate payments and emails](docs/WATCH_API.md) |
| Other runtimes with configurable API URLs | [Use a local HTTP service](docs/WATCH_HTTP.md) |
| Custom tools, approvals or multiple workers | [Test eight recovery scenarios](docs/READINESS.md) |
| A runtime adapter | [Run conformance checks in GitHub Actions](docs/ACTION.md) |

These modes have different isolation guarantees. Use test credentials and disposable services.

## Case study · LibreDesk restarted. Ten tickets stayed unanswered.

In a separate full-server test, we interrupted ten support conversations across three crashes. All ten uninterrupted controls finished. None of the interrupted conversations resumed on their own during the 30- or 315-second observation windows. The restarted server handled a fresh ticket.

[![LibreDesk support inbox with an $8 refund and no chat reply](docs/libredesk-preview.png)](https://noahlundsyrdal.github.io/stateproof/libredesk/)

When the customer followed up, the assistant issued a duplicate refund in [7 of 9 deliberately stale lookups](https://noahlundsyrdal.github.io/stateproof/libredesk/#stale), [0 of 9 current lookups](https://noahlundsyrdal.github.io/stateproof/libredesk/#current) and [0 of 8 direct Stripe sandbox checks](https://noahlundsyrdal.github.io/stateproof/libredesk/#stripe). These tests used one deployment with GPT-6.2 Sol and synthetic customers. No money moved.

[Replay four conversations](https://noahlundsyrdal.github.io/stateproof/libredesk/) · [Study and fixes](docs/LIBREDESK.md) · [Audit the evidence](results/libredesk/)

## Further reading

[More examples and studies](docs/GUIDE.md) · [OpenCode refund tests](docs/RESTART.md) · [Codex and OpenCode comparison](docs/KIMI_REPLICATION.md) · [Framework results](docs/REPORT.md) · [Contributing](CONTRIBUTING.md) · [Apache 2.0](LICENSE)
