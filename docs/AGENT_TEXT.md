# What reaches the model after resume?

**OpenClaw saved the complete Python header, then dropped its indentation when sending it back to the model.** The JSON reply shown to the caller had already lost the same characters. The distinction matters for software assembling code from multiple turns.

We sent the same scripted reply to local CLIs, exited normally, resumed by ID and inspected the next generation request. For T3 Code we also restarted its server and checked the thread view. No hosted inference, production conversations, tool execution or injected crashes were involved. The experiments test the clients, not the quality of the underlying models.

## The Python example

| Stage | OpenClaw 2026.12.22 text, shown with escapes |
|---|---|
| Local model response | `"def total(price):\n    "` |
| Stored assistant message | `"def total(price):\n    "` |
| Agent CLI JSON payload | `"def total(price):"` |
| Prior assistant message in the resumed request | `"def total(price):"` |

We appended the same suffix, `"amount = price + 1\n    return amount"`, in a separate local Python syntax check. The original and saved strings produced valid code. The JSON and replayed strings produced an unexpected indent. The test did not ask a model to generate the suffix or edit any file.

A Makefile header, `"build:\n\t"`, became `"build:"`. The one-line Python control stayed unchanged. See the [direct database comparison](../results/openclaw-stored.json), [first run](../results/openclaw-prefix.json) and [two independent Python repeats](../results/openclaw-python-repeat.json).

OpenClaw's [replay change #217874](https://github.com/openclaw/openclaw/pull/217874) intentionally trims trailing whitespace to stop blank lines accumulating. The consequence for code fragments is reproducible. This finding does not establish a new defect or lost storage. For exact continuations, keep the source file or a byte-preserving artifact and verify it separately from the rendered chat.

## Eight common cases

The test replies include ordinary code, a literal HTML comment, an indented body, a joined emoji, a final newline, Markdown with a terminal newline, a trailing space and internal CRLF. Each client received one of each. The first score compares the provider response with the CLI reply. The second compares that CLI reply with the previous assistant turn the model received on resume.

| Client | Provider → CLI exact | CLI → next request exact |
|---|---:|---:|
| [Codex CLI 0.180.0](../results/codex-text.json) | 8/8 | 8/8 |
| [OpenCode 1.19.6](../results/opencode-text.json) | 8/8 | 8/8 |
| [OpenClaw 2026.12.22](../results/openclaw-text.json) | 5/8 | 8/8 |
| [T3 Code 0.1.18 with Codex](../results/t3-text.json) | 8/8 | 8/8 |

The three OpenClaw differences were the two terminal newlines and the trailing space. [Codex](../results/codex-prefix.json) and [OpenCode](../results/opencode-prefix.json) also preserved all three separate code fragments above. These small, selected examples are regression checks. They do not measure production error rates. Each standalone trial had a fresh home directory. The first standalone runs used fixed provider IDs within each isolated session. The follow-up code fragments used fresh IDs.

## T3 Code and the test server

With distinct provider IDs, every T3 thread showed the correct assistant text immediately, after other threads ran, and after the T3 server restarted. In an [earlier compatibility run](../results/t3-reused-ids.json) the stub reused response and assistant message IDs across eight threads. All eight replies appeared immediately. When we checked all eight again before restart, only the most recent thread still showed its assistant reply. The follow-up model requests retained the original replies in all eight cases.

That run changed both kinds of ID together. It does not isolate which ID caused the behavior. It resembles [closed issue #871](https://github.com/pingdotgg/t3code/issues/871). We have no evidence that normal Codex traffic produces this condition. The default fixture now assigns distinct IDs.

## Reproduction

Run from the StateProof checkout on macOS with Python 3.12+ and the pinned CLIs above. We used Node 24.24.0 for OpenClaw. Supply absolute paths to the executables and OpenClaw entry point. T3 uses the Codex executable on PATH and a disposable local provider. The model name in the test is a routing label.

```sh
python3 -m scripts.agent_text codex "$CODEX" --out codex.json
python3 -m scripts.agent_text opencode "$OPENCODE" --out opencode.json
python3 -m scripts.agent_text openclaw "$NODE" "$OPENCLAW_MJS" --out openclaw.json
python3 -m scripts.agent_text openclaw "$NODE" "$OPENCLAW_MJS" --case python --case make --case python-control --out headers.json
python3 -m scripts.t3_text "$T3" "$CODEX" --out t3.json
```

The standalone harness exits 1 for any exact-text mismatch and records raw strings in JSON. The OpenClaw storage check reads only the disposable test agent's SQLite transcript and assumes the tested version's schema. T3's optional `--reuse-ids` flag reproduces the synthetic compatibility check. [Standalone harness](../scripts/agent_text.py) · [T3 harness](../scripts/t3_text.py)
