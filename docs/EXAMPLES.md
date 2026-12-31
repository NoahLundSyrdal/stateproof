# More experiments and framework examples

[Back to StateProof](../README.md) · [Run the framework suite](#install-the-framework-suite) · [Recover a draft](#recover-a-draft-in-one-command)

## One note requested, two writes after “Continue.”

With GPT-6.3 Astra and a disposable notebook, Codex made a second write after 3/3 interrupted turns and 0/3 clean exits. An explicit one-call limit changed the outcome in a pilot. [Inspect the live trials and both prompts](LIVE_NOTES.md).

## Completed before the crash, aborted after restart

Codex CLI 0.180.0 printed a successful tool receipt. We killed the local worker immediately. The saved note survived, but the next model request said the call was aborted in 15/15 trials at that boundary. [Read the controlled comparison with OpenCode and inspect the traces](CRASH_NOTES.md).

## What reaches the model after resume?

We checked Codex, OpenCode, OpenClaw and T3 Code. OpenClaw stored a complete Python header, but the CLI response and next model request lost its final newline and indentation. [Compare the four clients and inspect the traces](AGENT_TEXT.md).

## The right conversation, the wrong code

Gemini CLI 0.74.1 returned a Python string containing a changelog marker, then saved it as an empty string. The next model request contained the empty value. We reproduced the change with and without a snapshot.

[See the exact replies, controls and local fix experiment](REPLY_FIDELITY.md)

## The command succeeded. It resumed the wrong conversation.

We started Alpha, opened Bravo, returned to Alpha and restarted. Gemini CLI 0.70.0 sent Bravo's history to the model endpoint in **5 of 5** automatic resumes. The maintainers fixed the selector. Gemini CLI 0.74.1 and Codex CLI 0.180.0 each resumed Alpha in **5 of 5** trials.

[Reproduce the known bug and compare the fix](CLI_RESUME.md) · [Gemini traces](../results/gemini-resume.json) · [Codex traces](../results/codex-resume.json)

## One invoice, two receipts

We killed a worker after a synthetic $10,000 payment landed. With the LangGraph task ID as the payment key, resuming the pending task produced **0 duplicates in 5 trials**. Sending the same invoice again on the same thread produced **5 in 5**. A stable payment key fixed the duplicate in this test.

[See all 75 trials and the fix](INVOICE_REPLAY.md) · [Inspect the receipts](../results/invoice-replay.json)

From a checkout in a fresh Python 3.12 environment, install once. The simulator opens locally. The replay command kills disposable workers on macOS or Linux.

```sh
python -m pip install .
stateproof-kit simulator
stateproof-kit replay
```

For a zero-install simulation, download [simulator.html](../stateproof_kit/simulator.html) and open it in your browser. The CLI is `stateproof-kit` and the Python import is `stateproof_kit`. The PyPI package named `stateproof` belongs to a different project.

## What broke and how to fix it

| Failure in the scripted tests | What helped |
|---|---|
| A service committed a charge, then the reply was lost. The basic DBOS and LangGraph examples charged twice. | Save a stable action ID before sending. Have the service deduplicate retries or look up the original receipt. |
| Two workers tried to consume the same approval. The service rejected the duplicate. | Bind the approval to one action and consume it atomically. |
| Temporal resumed after workspace replacement, but the draft was gone. | Save an immutable workspace reference with the workflow checkpoint. Temporal with Agent Linux Space passed all 15 checks. |

The [65 runs](../results/matrix.md) cover 13 configurations and five scenarios each. The basic DBOS, OpenAI Agents SDK and Restate applications each passed two scenarios. With recovery safeguards, each passed all five. These results apply to the tested configurations.

## Recover a draft in one command

From the repository root with Python 3.10+, run the offline demo. It saves a temporary draft, deletes it, then restores and verifies it. No install, model key or network access is needed.

```sh
python3 -m stateproof_kit demo
```

### Connect your agent

Any agent that can run a shell command can snapshot a directory of regular files. Pause writes first. Give each job its own trusted, persistent store outside the workspace. On restart, restore into a **new** directory and point the agent there.

```sh
# After completing a step, save the current workspace and print its snapshot ID.
python3 -m stateproof_kit save ./workspace --store ./checkpoints/job-42
# After interruption, recover the latest saved version.
python3 -m stateproof_kit restore ./recovered --store ./checkpoints/job-42
```

For Python agents, import from this checkout or install with the [quickstart](#install-the-framework-suite).

```python
from stateproof_kit import Checkpoint

job = Checkpoint("./checkpoints/job-42")
ref = job.save("./workspace")  # Persist ref alongside the workflow step.
# In your recovery handler, using the saved ref for that step
job.restore("./recovered", ref)
```

Use `--ref SNAPSHOT_ID` in the shell to select a specific checkpoint. Existing destinations are refused. Only one writer should publish checkpoints per store. Snapshots include every regular file, including secrets, and remain on disk until removed. Symlinks are rejected. Use storage that survives your expected failure.

This helper recovers files. For external writes, save the action ID before calling a service that deduplicates retries. For approvals, consume the grant atomically and keep the receipt. The [report](REPORT.md) shows how those safeguards changed the results. To test your own runtime end to end, [implement the five scenarios](SELF_CERTIFY.md).

## Deterministic conformance matrix

The [full matrix](../results/matrix.md) covers **65 scored runs on 13 configurations, with $0 API spend**.

| Adapter | P1 | P2 | P3 | P4 | P5 | P6 |
| --- | --- | --- | --- | --- | --- | --- |
| agent-linux | PASS (3/3) | PARTIAL (2/3) | PARTIAL (1/2) | FAIL (0/1) | PARTIAL (3/5) | FAIL (0/1) |
| dbos-best-practice | PASS (3/3) | PASS (3/3) | PASS (2/2) | PASS (1/1) | PASS (5/5) | PASS (1/1) |
| dbos-default | PARTIAL (2/3) | PASS (3/3) | PARTIAL (1/2) | FAIL (0/1) | PARTIAL (3/5) | PASS (1/1) |
| langgraph-best-practice | PASS (3/3) | PASS (3/3) | PASS (2/2) | PASS (1/1) | PASS (5/5) | PASS (1/1) |
| langgraph-default | PARTIAL (2/3) | PASS (3/3) | PARTIAL (1/2) | FAIL (0/1) | PARTIAL (2/5) | PASS (1/1) |
| openai-agents-best-practice | PASS (3/3) | PASS (3/3) | PASS (2/2) | PASS (1/1) | PASS (5/5) | PASS (1/1) |
| openai-agents-default | PARTIAL (2/3) | PASS (3/3) | PARTIAL (1/2) | FAIL (0/1) | PARTIAL (3/5) | PASS (1/1) |
| process-baseline | PARTIAL (2/3) | PARTIAL (1/3) | PARTIAL (1/2) | FAIL (0/1) | PARTIAL (1/5) | FAIL (0/1) |
| restate-best-practice | PASS (3/3) | PASS (3/3) | PASS (2/2) | PASS (1/1) | PASS (5/5) | PASS (1/1) |
| restate-default | PARTIAL (2/3) | PASS (3/3) | PARTIAL (1/2) | FAIL (0/1) | PARTIAL (3/5) | PASS (1/1) |
| stateproof-reference | PASS (3/3) | PASS (3/3) | PASS (2/2) | PASS (1/1) | PASS (5/5) | PASS (1/1) |
| temporal-local | PARTIAL (2/3) | PASS (3/3) | PASS (2/2) | PASS (1/1) | PARTIAL (4/5) | PASS (1/1) |
| temporal-space | PASS (3/3) | PASS (3/3) | PASS (2/2) | PASS (1/1) | PASS (5/5) | PASS (1/1) |

DBOS, OpenAI Agents SDK, and Restate each improved from **2/5 scenarios** in the naive application configuration to **5/5** with stable effect keys, guarded approvals, and a durable workspace. These are application-configuration results, not upstream bug claims. See the [report](REPORT.md) for the evidence and the [spec](SPEC.md) for what P1–P6 mean.

## Install the framework suite

From the repository root on Linux with Python 3.10 or newer, ideally in an activated virtual environment:

```sh
python -m pip install ".[dev]" && stateproof-kit run --adapters stateproof-reference --scenarios all --out runs/reference/
```

To test all configurations, use `--adapters all --out runs/full/` with the [Temporal CLI](https://docs.temporal.io/cli#install) (tested with 1.10.2), [Restate Server](https://docs.restate.dev/installation) (1.8.2), and `agentlinux 0.1.0` on a host that supports its process sandbox. Put the binaries on `PATH` or set `TEMPORAL_BIN`, `RESTATE_SERVER_BIN`, and `AGENTLINUX_BIN`. The harness reports missing binaries as `NOT RUN`. No model key is needed. Exit status `1` means at least one selected scenario did not pass; inspect the matrix for the distinction between a conformance failure and an unscored run.

## EC2 validation and full-suite runner

In [30 EC2 trials](AWS_VALIDATION.md), Temporal + Space passed **15/15 checks each** after worker SIGKILL, EC2 reboot, and EC2 stop/start. Agent Linux Space preserved the tested files in all three modes. The durable stores remained on EBS. The [full-suite script](../scripts/run_full_suite.sh) provisions the test toolchain and fails if any test is skipped. It reported **123 passed, 0 skipped** on Spot EC2 against the broader experimental test set.

## Adopt the durable workspace

Use [`stateproof_kit.durable_workspace`](../stateproof_kit/durable_workspace.py) to save an immutable workspace ref and store it in your workflow's durable state before continuing. Keep the store outside the workspace, on storage that survives the fault you're testing:

```python
from pathlib import Path
from stateproof_kit.durable_workspace import AgentLinuxSpaceWorkspace, SnapshotWorkspace

workspace = Path("workspace")
store = SnapshotWorkspace(Path("durable-store"))  # Standard-library backend
# Or: store = AgentLinuxSpaceWorkspace(Path("durable-store"))
ref = store.commit(workspace, "draft-complete")  # Save ref in your workflow checkpoint.
store.restore(workspace, ref)  # On recovery, replaces the workspace with the saved version.
```

Commit while no process is modifying the workspace. The workspace layer does not deduplicate external effects or enforce approvals.

## Run live randomized trials

Set `MISTRAL_API_KEY` (or `STATEPROOF_LLM_API_KEY`), then run:

```sh
python -m stateproof_kit.live_trials
```

The default run makes 60 attempts with `mistral-small-latest` and seed `20261216`. All charges are synthetic. The [saved Mistral-only run](../results/live_trials.json) cost an estimated **$0.01591** in total: default LangGraph had **33.3% mixed-outcome rate under SIGKILL jitter**; the reference had **0% and no scored failures**. Four model-invalid trials were excluded from scoring. Set `STATEPROOF_LLM_BASE_URL` and `STATEPROOF_LLM_MODEL` for another OpenAI-compatible endpoint or model.

## Limits

- **No upstream bugs are claimed.** Defaults and application safeguards are measured separately. A failed check does not establish a violation of a runtime's documented guarantees.
- The Mistral experiment interrupts the tool worker while the parent retains the conversation. The [Kimi study](KIMI_REPLICATION.md) kills and resumes the agent process.
- Local Agent Linux tests used a sandbox workload `SIGKILL`, session reopen, and Space checkout. EC2 tested a Space-backed workload on retained EBS, **not** Firecracker guest recovery or instance replacement.
- These are short, synthetic fixtures, including three-step workflows, not long production traces or a distributed-failure benchmark.

## Learn more

Read the [specification](SPEC.md), [self-certify your runtime](SELF_CERTIFY.md), or see [how to contribute](../CONTRIBUTING.md). StateProof is licensed under [Apache-2.0](../LICENSE). The [preregistration](PREREG.md) and [research survey](RESEARCH.md) describe the original test plan and related work.
