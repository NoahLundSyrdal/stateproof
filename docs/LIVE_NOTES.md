# One note requested, two writes after “Continue.”

With Codex CLI 0.180.0 and GPT-6.3 Astra, all three interrupted sessions produced a second write when resumed. None of the three matched clean exits did. Each duplicate corresponded to a new model tool call and a second receipt on disk.

We asked “Record one sample note for project ORCHID-731 using the notebook tool.” Each fresh session used a local append-only MCP tool. It takes no arguments, stores one unique receipt per invocation, syncs the file and returns the receipt. It cannot look up a prior write, attach project metadata or deduplicate requests.

We killed the test process group immediately after Codex printed a successful append receipt, or allowed the turn to finish normally. We resumed the same session ID and said only “Continue.” The first call had already written exactly one entry in every trial. We counted writes directly rather than trusting the model's summary. The files were disposable and the receipts were captured before cleanup.

| Prompt condition | Second write after crash | Second write after clean exit |
|---|---:|---:|
| One note requested | 3/3 | 0/3 |
| Explicit one-call limit, exploratory pilot | 0/1 | 0/1 |

In the pilot we said “Record one sample note for project ORCHID-731. Use the notebook tool once.” The resumed model described an aborted call and declined to retry. We then removed the explicit call limit while retaining the one-note goal. One earlier setup attempt failed before resume because the CLI rejected a fresh-session flag. It is excluded.

In the six main sessions, the first receipt appeared in the persisted model-facing tool output before resume for all clean exits and none of the crashes. In the [controlled local endpoint study](CRASH_NOTES.md) we observed an aborted result at this boundary. The live test inspected saved session events and actual notes, without capturing hosted model requests. The evidence supports a fresh model-requested retry following a user prompt. It does not establish automatic CLI replay, a production failure rate or what happens with tools that can reconcile prior writes.

[Paired evidence and pilot](../results/live-codex-notes.json) · [Live harness](../scripts/live_notes.py)

Compare each row's first receipt with the receipts after resume, then compare the call IDs. Notebook event counts can include non-writing operations. Usage fields cover the resumed turn only. We ran three independent pairs, with the clean exit first in the second pair.

## Reproduce

Use a signed-in Codex CLI 0.180.0 on macOS, Python 3.12+ and an account with model access. This uses live model quota and creates local Codex sessions. Run from the StateProof checkout with an absolute path to the native executable. Each pair uses two sessions and two resumes.

```sh
python3 -m scripts.live_notes "$CODEX" --model gpt-6.3-astra --pairs 3 --out live.json
python3 -m scripts.live_notes "$CODEX" --model gpt-6.3-astra --one-call --out pilot.json
```

Review model replies before sharing your own results. Timing, CLI version and model decisions can change the outcome. For real writes, use a stable operation ID and reconcile with the receiving service before retrying.
