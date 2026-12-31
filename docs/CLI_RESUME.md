# The command succeeded. It resumed the wrong conversation.

We started a long-running task in **Alpha**, opened a side task in **Bravo**, then returned to Alpha by ID. After restarting the CLI, we asked for the latest conversation. Which history reached the model?

| Published CLI | Command | Correct history |
|---|---|---:|
| Gemini CLI 0.70.0 | `gemini --resume latest` | 0/5 |
| Gemini CLI 0.70.0 | `gemini --resume <alpha-id>` | 5/5 |
| Gemini CLI 0.74.1 | `gemini --resume latest` | 5/5 |
| Gemini CLI 0.74.1 | `gemini --resume <alpha-id>` | 5/5 |
| Codex CLI 0.180.0 | `codex exec resume --last` | 5/5 |

Every scored command exited successfully. Gemini CLI 0.70.0 picked Bravo on every automatic resume. Its model request contained Bravo's marker and neither of Alpha's. An exit-code check alone would have missed all five failures.

The Gemini maintainers [documented and fixed this behavior in PR #30389](https://github.com/google-gemini/gemini-cli/pull/30389). We chose this case from that PR, reproduced the old behavior and verified the correction in a later release. The old selector sorted by conversation start time. The fix prioritizes last activity. We did not identify the first release containing the fix.

**Practical takeaway:** When a job must continue a particular conversation, save its session ID with your job state. Resume by that ID and verify the expected context before continuing.

## What StateProof checked

1. Use fresh temporary home and project directories per trial. Run unmodified npm releases in separate processes. A loopback server gives scripted responses. No paid model or user chat history is needed.
2. Start Alpha with `ALPHA-617`, start Bravo with `BRAVO-982`, then resume Alpha explicitly and send `RETURN-334`. Check both the returned IDs and the markers in the outbound conversation.
3. Save the CLI's on-disk chat files with StateProof's `Checkpoint`. Restore them to their original path from that snapshot before asking the CLI to continue. Leave other local state, including Codex's index, in place. Gemini's explicit-ID check restores the same chat snapshot again.
4. Count success only when the CLI selects Alpha's ID and its generation request contains both Alpha markers and no Bravo marker. Inspect the JSON below to compare each selected ID and marker set with the expected values.

These are normal exits and restarts on one machine. This case tests conversation selection after restoring files. It does not measure crash durability, model intelligence or production failure rates. The Codex check is a comparison on this one workflow. The two CLIs have different storage and selection implementations.

[Download the offline trial viewer](resume.html) · [Gemini traces](../results/gemini-resume.json) · [Codex traces](../results/codex-resume.json) · [Gemini harness](../scripts/gemini_resume.py) · [Codex harness](../scripts/codex_resume.py)

## Run it yourself

From the repository root, use Python 3.12+, Node 22 and npm. We ran on Apple silicon with Node 22.22.3 and Python 3.14.5. The downloads require network access. The model endpoints run locally.

```sh
packages=$(mktemp -d)
for version in 0.70.0 0.74.1; do
  mkdir "$packages/$version"
  npm pack --ignore-scripts --silent --pack-destination "$packages" "@google/gemini-cli@$version"
  tar -xzf "$packages/google-gemini-cli-$version.tgz" -C "$packages/$version"
done
python3 -m scripts.gemini_resume "$packages" --repeats 5 --out gemini-check.json
```

The combined Gemini check writes the report and exits **1** when any selection is wrong. Pass a directory containing just the 0.74.1 subdirectory to test the corrected release alone. Setup or protocol errors raise exceptions and do not count as wrong selections.

For Codex, supply a path to the 0.180.0 binary. The following installs a temporary local copy.

```sh
tools=$(mktemp -d)
npm install --prefix "$tools" --ignore-scripts @openai/codex@0.180.0
python3 -m scripts.codex_resume "$tools/node_modules/.bin/codex" --repeats 5 --out codex-check.json
```
