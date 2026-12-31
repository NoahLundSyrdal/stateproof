# The right conversation, the wrong code

Gemini CLI 0.74.1 returned this line in its JSON response.

```python
marker = "<!-- next-release -->"
```

The same session's saved assistant turn and the next model request both contained this instead.

```python
marker = ""
```

The CLI exited successfully and reopened the correct session. The string changed **when the reply was recorded**, before any snapshot or restart. We observed a change in conversation history. We did not observe edits to project files.

## Same test, two published CLIs

Each cell counts fresh sessions where the prior assistant text reached the next model request unchanged. We used four repetitions per case and agent.

| Assistant reply | Gemini CLI 0.74.1 | Codex CLI 0.180.0 |
|---|---:|---:|
| Ordinary Python assignment | 4/4 | 4/4 |
| HTML comment inside a Python string | 0/4 | 4/4 |
| Indented Python function body | 0/4 | 4/4 |
| Woman technologist emoji inside a string | 0/4 | 4/4 |

These are deliberately chosen inputs that isolate three changes in text. They share a likely cause. The counts do not estimate the frequency in ordinary sessions.

For the Python body, we prepended `def total(price):` and a newline to each reply. Python accepted the original and raised `IndentationError` for the resumed Gemini text. The first line lost four spaces. The next line retained them.

For the emoji, the original was U+1F469 U+200D U+1F4BB. The middle joiner disappeared, changing the string from 👩‍💻 to 👩💻.

## What we measured

The [test](../scripts/reply_fidelity.py) starts an unmodified CLI in an empty project with its own home directory. A local server supplies a fixed answer. We require an exact match between that answer and the CLI's JSON output. We then read the saved assistant turn, start another CLI process with the same session ID and capture the previous assistant text in the outbound generation request. The reply to that request is irrelevant to the comparison.

Odd repeats resume directly. Even repeats use StateProof to save and restore the session files first. The results matched in both paths. No tools, hosted model inference, cancellations or injected crashes were involved. Every scored process completed successfully. These are transcript checks, not a comparison of model quality.

[Gemini traces](../results/gemini-fidelity.json) · [Codex traces](../results/codex-fidelity.json)

## Why it happens

The upstream code [cleans text to decide whether a stream contains a visible reply](https://github.com/google-gemini/gemini-cli/blob/65067659da4db7a7f354379b7aa118b3cf2b749a/packages/core/src/core/geminiChat.ts#L1797-L1812). Later, [the recorder receives that cleaned value](https://github.com/google-gemini/gemini-cli/blob/65067659da4db7a7f354379b7aa118b3cf2b749a/packages/core/src/core/geminiChat.ts#L1900-L1905). The [original review](https://github.com/google-gemini/gemini-cli/pull/28566#discussion_r3686325524) discusses intentionally filtering empty responses. The issue here is how that processing changes the stored contents of a successful, nonempty answer.

A search of public issues, pull requests and the related review found no exact report of this persistence behavior. The code path was still present in the linked main revision. This does not establish priority or rule out a pending fix.

## Local experiment

In a separate copy of the 0.74.1 package we changed the recorder's content argument from `responseText` to `rawResponseText` for accepted replies. We left stream validation intact. All eight checks passed, one direct and one restored run per case. This isolates the likely cause. The experiment is not an upstream release or a production patch. Other message types and rendering behavior need review.

[Local experiment traces](../results/gemini-fidelity-local.json)

## Reproduce

Use a checkout with Python 3.12+, Node 22 and npm. We used Python 3.14.5 on macOS. Package installation needs network access. The model server runs on loopback.

```sh
tools=$(mktemp -d)
npm pack --ignore-scripts --silent --pack-destination "$tools" @google/gemini-cli@0.74.1
tar -xzf "$tools/google-gemini-cli-0.74.1.tgz" -C "$tools"
python3 -m scripts.reply_fidelity gemini "$tools/package/bundle/gemini.js" --repeats 4 --out gemini.json
```

The Gemini command writes the evidence and exits 1 for changed replies. To compare Codex, use the path to a Codex CLI 0.180.0 executable.

```sh
python3 -m scripts.reply_fidelity codex /path/to/codex --repeats 4 --out codex.json
```

A complete report has 16 rows per unmodified CLI. Compare `output`, `stored` and `replayed`. A null checkpoint means the CLI resumed directly.
