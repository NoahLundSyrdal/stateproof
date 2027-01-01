# Five offline worker examples

From the repository root on macOS or Linux, use Python 3.10+ to test a support handoff.

```sh
stateproof test --workflow examples/readiness/support.json -- python examples/readiness/worker.py
```

Swap in another JSON file to change the job. Each contract tells the runner which tool writes and file contents to expect. The worker computes both from the task and local inputs.

| Contract | Worker behavior |
|---|---|
| `support.json` | Prioritize an incident and route it to the payments queue. |
| `coding.json` | Patch an inclusive threshold in the shipping fixture and run three boundary checks in a Python subprocess. |
| `research.json` | Filter a local dataset by month, combine observations and cite the source IDs. |
| `browser.json` | Parse a local HTML form, validate the seat count, encode the fields and simulate booking through the test service. No browser engine or live site runs. |
| `ops.json` | Aggregate canary windows and hold a release when the error rate exceeds the allowed threshold. |

These are deterministic integration examples. No LLM, account or external service is involved. Each worker persists its approved task before the checkpoint, rebuilds working state from disk, retries transient tool errors with the same operation key and saves the final file by atomic rename.

To see the contract catch a mistake, change the expected queue in a copy of `support.json` and rerun it. The clean check should fail before any faults are injected. When adapting a worker, keep the real recovery logic and replace its live side effects with the test tools.

## Drive Chrome instead of parsing the form

For a browser-backed worker, use Node.js 22+, a local installation of Chrome and Playwright Core. These commands run from the repository root.

```sh
npm install --prefix examples/readiness --no-save --no-package-lock playwright-core
stateproof test --workflow examples/readiness/browser.json -- node examples/readiness/browser.cjs
```

Set `CHROME_PATH` if your executable is outside the standard location. This version fills and submits the form in headless Chrome. Playwright intercepts the request locally, then the Node worker submits the resulting form data to the disposable ledger. Faults interrupt the Node worker at the ledger or file boundary. No real booking is made.
