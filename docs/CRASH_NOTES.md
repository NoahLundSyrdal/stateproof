# Codex printed “completed.” After restart, the same call said “aborted.”

A local notebook tool appended one entry, synced it to disk and returned a unique receipt. Codex CLI 0.180.0 printed a successful `item.completed` event containing that receipt. StateProof stopped the disposable CLI process group immediately, then resumed the same session by ID and asked only for status.

**The resumed request to the model contained `aborted` for the call. The notebook still had its entry.** This occurred in 15/15 trials across three batches at this specific boundary. OpenCode 1.19.6 retained the receipt in 5/5 comparable trials.

## What the model received

Five fresh sessions per cell in the matched comparison.

| Stop point | Entries on disk per trial | Codex | OpenCode |
|---|---:|---|---|
| Before append | 0 | 5 aborted | 5 interrupted |
| After sync, before tool reply | 1 | 5 aborted | 5 interrupted |
| Immediately after CLI printed receipt | 1 | 5 aborted | 5 receipts |
| After model endpoint received receipt, before it replied | 1 | 5 receipts | 5 receipts |
| Clean exit | 1 | 5 receipts | 5 receipts |

[Codex traces](../results/codex-notes.json) · [OpenCode traces](../results/opencode-notes.json)

The loopback model fixture requested one tool call in the original turn. It requested no tools on resume. No entry disappeared or was appended twice in any of the 65 scored trials. An application that treats “aborted” as proof that nothing happened could repeat a completed action. We did not observe an automatic retry or test a live model's retry decisions.

## Where the accounts diverge

In [five additional Codex trials](../results/codex-note-log.json), StateProof found the receipt in the session log before resume every time. In [ten follow-up trials](../results/codex-note-events.json), we recorded the matching event types before starting the second process.

- At CLI success, all five logs contained a function call and a completion event with the receipt. None yet contained the matching `function_call_output`. All five resumed as aborted.
- At the later stop point, all five logs also contained the matching `function_call_output`. All five resumed with the receipt.

Compare `printed`, `matching_log_events`, `observed`, `receipts` and `after` for the first trial in that last file. This isolates a timing window. It does not establish the internal cause or a production failure rate.

[Codex issue #29773](https://github.com/openai/codex/issues/29773) describes missing function outputs. [Issue #67418](https://github.com/openai/codex/issues/67418) concerns durability after a machine failure. We found no exact match for an acknowledged MCP receipt still present in the log but replaced with “aborted” in the next model request. Public searches cannot establish priority.

## Reproduce

From a StateProof checkout on macOS with Python 3.12+ and the specified CLI binaries, run the following. Use absolute paths to the native binaries. We tested on Apple silicon with a scripted local model endpoint. No hosted credentials are needed.

```sh
python3 -m scripts.crash_notes codex "$CODEX" --phase reported --phase received --out codex-check.json
python3 -m scripts.crash_notes opencode "$OPENCODE" --phase reported --phase received --out opencode-check.json
```

Omit both phase options to run all five conditions. The [harness](../scripts/crash_notes.py) creates a fresh home, temporary project and local MCP tool for every trial. Its disposable Codex configuration preapproves only the synthetic append tool. The harness sends SIGKILL to its own process group at the selected boundary. It polls the CLI's JSON output for the receipt, so timing can vary by machine. It exits 1 if a printed receipt is missing on resume or the notebook changes during recovery.

An initial OpenCode pre-append test stopped before the session ID was available. We required the ID to be printed before stopping at the two tool barriers, then reran the pre-append batch. That setup failure is excluded from the table.

## Recovery advice

Treat interrupted writes as having an unknown outcome. Check the receiving service for a receipt before retrying and use the same operation ID for retries. A regression test for the CLI should check that a completed receipt survives resume or that an unresolved outcome is explicitly marked uncertain.
