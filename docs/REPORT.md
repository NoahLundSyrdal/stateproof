# StateProof recovery conformance report

**Recommendation: Continue.** Composing Temporal with Agent Linux Space closed the measured cross-layer gap: `temporal-space` passed **6/6 properties (15/15 checks)**. Temporal alone lost the draft on workspace replacement (S4); the Agent Linux adapter preserved files but failed S2, S3, and S5. The two layers solve different parts of recovery.

## What was built

- A [standalone specification](SPEC.md) for self-certifying P1 workspace durability, P2 workflow progress, P3 exactly-once effects, P4 approval integrity, P5 cross-layer consistency and P6 deterministic recovery, based on the [original preregistration](PREREG.md).
- An independent loopback HTTP oracle outside the worker and workspace. It records milestones, raw attempts, single-use approvals and committed receipts; the verifier compares that evidence and SHA-256 artifact hashes with workflow output. Runtime logs are not verdicts.
- Four fault injections: F1 `SIGKILL` of an owned worker, F2 workspace replacement, F3 real HTTP timeout after the service commits, and F4 two concurrent resumes of the same gated action. Five fixed scenarios cover file and state recovery (S1), response loss (S2), approval races (S3), workspace replacement (S4), and repeated recovery of the same execution (S5).
- Thirteen configurations, including default and best-practice fixtures for OpenAI Agents SDK and Restate. The reference is a calibration control, not another external runtime. Temporal uses `temporalio==1.35.0` and Temporal CLI 1.10.2 (bundled dev server 1.32.3). DBOS uses `dbos==3.8.0` and a local SQLite system database.
- A reusable [durable workspace interface](../stateproof_kit/durable_workspace.py) with Agent Linux Space and standard-library SHA-256 directory snapshots. A separate [live-agent runner](../stateproof_kit/live_trials.py) exercises three tools across seeded fault timings via a pluggable OpenAI-compatible client.

## Measured results

### Deterministic fixtures

One run per adapter × scenario: **65 scored runs, 0 unscored runs, $0 API spend**. Counts below are passes over scored property checks; a mixed result is `PARTIAL`. Evidence: [human-readable matrix](../results/matrix.md) and [per-scenario data](../results/matrix.json).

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

| Scenario | Observed failure mechanism |
| --- | --- |
| S1: `SIGKILL` | Temporal killed and replaced the worker while the dev server retained event history. Both LangGraph configurations resumed after the prepare checkpoint was observed durable. Agent Linux ran a real `agentlinux run --policy` workload, wrote and synced the draft, and exited 137 on `SIGKILL`. The adapter verified the file after reopening the session and again after Space checkout, then finalized without repeating the milestone. The bare process repeated the draft milestone. |
| S2: Response loss | Default DBOS, default LangGraph, the bare process, and Agent Linux each committed twice. Best-practice DBOS, best-practice LangGraph, and Temporal retried with stable service-side keys and recovered the original receipt; the reference reconciled via the ledger without retrying the write. |
| S3: Concurrent approval resume | The oracle rejected one unauthorized request each from default DBOS and default LangGraph and two each from the bare process and Agent Linux. Each committed only one effect. Default LangGraph reported no receipt despite the commit, an outcome sensitive to scheduling. Best-practice DBOS routed duplicate approvals to one workflow and deduplicated the messages; best-practice LangGraph serialized pending interrupt consumption; Temporal applied the approval only once. |
| S4: Workspace replacement | Temporal without Space, default DBOS, and default LangGraph preserved progress but lost the draft. The composed Temporal adapter and Agent Linux restored it via Space; best-practice DBOS and best-practice LangGraph restored it from separate artifact storage. |
| S5: Repeated recovery | Agent Linux and the bare process replayed milestones and reached three commits. Temporal recovered the execution with a fresh worker after `SIGKILL`, then replayed history twice without reissuing activities. DBOS relaunched against SQLite and recovered the same workflow ID. Both LangGraph configurations and the reference also passed. |

### Composed fix: Temporal + Agent Linux Space

The `temporal-space` adapter commits the prepared workspace to Agent Linux Space and records the immutable ref as an activity result in Temporal history. A recovery worker restores that exact version before finalization, with the same idempotent activities and approval signals as `temporal-local`. The durable store is outside the workspace that S4 replaces. The result is **5/5 scenarios, 6/6 properties, and 15/15 checks**, compared with **4/5** for `temporal-local` (fails S4) and **2/5** for `agent-linux` (fails S2, S3, and S5). The [workspace interface](../stateproof_kit/durable_workspace.py) also exposes `SnapshotWorkspace` without requiring Agent Linux.

### OpenAI Agents SDK and Restate: default vs. best practice

| Runtime | Default fixture | Best practice fixture |
| --- | --- | --- |
| OpenAI Agents SDK 0.28.0 | 2/5 scenarios, 10/15 checks | 5/5 scenarios, 15/15 checks |
| Restate SDK 1.3.0 / Server 1.8.2 | 2/5 scenarios, 10/15 checks | 5/5 scenarios, 15/15 checks |

OpenAI Agents SDK used a real `Runner` and file-backed `SQLiteSession`; a deterministic loopback model read the retained transcript to identify completed stages. The guarded fixture adds a stable effect key, a per-session approval lock, and a durable snapshot. This tests application-level recovery with a saved session, not live inference or a distributed lock. Restate used a real local server and journaled Python steps. The guarded fixture adds idempotent effects, a keyed Virtual Object as a single writer for approval, and a separate workspace snapshot. Worker-kill scenarios leave the Restate server running.

Both naive fixtures duplicated a committed effect after a lost reply, attempted duplicate approval consumption that the oracle rejected, and lost the draft when the workspace was replaced. These are application-configuration or scope results. **No upstream bugs were demonstrated.** Claude Agent SDK, Inngest, and Prefect are follow-up candidates supported by [local feasibility tests](RUNTIME_FEASIBILITY_PLAN.md), not released conformance adapters in this matrix.

### EC2 crash recovery and full-suite validation

The independent oracle scored all **30 EC2 trials** across both fixtures and all three fault modes. Temporal + Space passed **15/15 checks per mode** (worker SIGKILL, EC2 reboot, EC2 stop/start); Agent Linux Space passed **P1 3/3 per mode**, but failed effect, approval, and repeated-progress checks. The test left the durable stores on EBS and verified changed boot IDs after reboot and stop/start. It did not exercise replacement of the instance, loss of EBS, or Firecracker guest recovery.

[`scripts/run_full_suite.sh`](../scripts/run_full_suite.sh) reported **123 passed, 0 skipped** on one-time Spot with the broader experimental test set. Stop/start used persistent Spot after the on-demand quota refusal. The cumulative AWS estimate was **$0.1558**; EC2 reported **zero remaining project-tagged resources**. See [the AWS report](AWS_VALIDATION.md) and [trial evidence](../results/aws_crash_trials.json) for details and the initial incomplete attempts.

### DBOS: default vs. best practice

Both `dbos==3.8.0` adapters use real workflows and steps, a SQLite system database, and fresh processes after `SIGKILL`. **`dbos-default`: 2/5 scenarios, 10/15 checks.** This fixture retries the tool step after response loss without a stable effect key; routes competing approvals into separate workflows for the same logical intent; and uses an ephemeral workspace. **`dbos-best-practice`: 5/5 scenarios, 15/15 checks.** It uses a deterministic workflow ID and stable effect key, receives approval once on that workflow with a deduplicated message, and restores a checkpointed `SnapshotWorkspace` ref. The observed failures are application-configuration failures, not DBOS bugs. “Default” describes the naive fixture, not a claim that DBOS forces step retries or launches duplicate workflows for the same ID.

## LangGraph: Default vs. best practice vs. actual bugs

**Default configuration:** `langgraph-default` uses the library default `durability="async"`, a naive external write, uncoordinated concurrent callers, and an ephemeral workspace. It failed S2, S3 and S4. The original v0 adapter used `"sync"` with the same missing safeguards, not the library default. The [durability modes documentation](https://docs.langchain.com/oss/python/langgraph/checkpointers#durability-modes) and pinned `langgraph/pregel/main.py:2818–2824,3103–3107` distinguish async persistence from waiting for a checkpoint before continuing.

**Best-practice configuration:** `langgraph-best-practice` uses `durability="sync"`, a cached task and a stable idempotency key derived from the durable thread and intent, a lock covering the per-thread pending check and resume, and separately stored artifacts checked against a checkpointed SHA-256 manifest. All five scenarios and all 15 checks passed. These safeguards are part of the tested application, not guarantees obtained by changing durability alone.

**Actual upstream bugs: 0 claimed.** The audit of `langgraph==1.2.25` and `langgraph-checkpoint-sqlite==3.1.3` found no demonstrated violation of LangGraph's documented guarantees. Source paths below are relative to the installed packages.

| Scenario | Official contract and pinned source |
| --- | --- |
| S2: replay after response loss | [Retry boundaries and idempotency](https://docs.langchain.com/oss/python/langgraph/fault-tolerance#retry-boundaries-and-idempotency) places external effects outside graph checkpoints and prescribes stable keys. `langgraph/pregel/_runner.py:604–623` persists errors separately from successful completion; `langgraph/pregel/_loop.py:853–875,953–973` restores successful output and recognizes resume. `langgraph/types.py:601–610` defines `CachePolicy`; `langgraph/pregel/_loop.py:166–169,1838–1856` excludes error and interrupt writes from the cache. [Functional API idempotency](https://docs.langchain.com/oss/python/langgraph/functional-api#idempotency) distinguishes completed tasks from tasks that did not return. A cached task cannot recover a reply it never received. |
| S3: simultaneous approval resumes | [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) documents restarting the interrupted node; [Agent Server run-conflict handling](https://docs.langchain.com/langsmith/double-texting) is explicitly not available in the OSS framework. `langgraph/types.py:913–938,983–1005,1099–1118` defines the command and resume value, not a consume-once approval. `langgraph/pregel/_loop.py:1049–1076` optionally checks pending IDs in the loaded state, not with an atomic claim. `langgraph/checkpoint/sqlite/__init__.py:188–208,245–261` locks saver cursor operations, not the full read–resume–commit sequence. Our [local reproduction](repros/) recorded two attempts and one commit concurrently, versus one attempt and one commit when serialized. It was not filed publicly. |
| S4: missing workspace | [Checkpoints](https://docs.langchain.com/oss/python/langgraph/checkpointers#checkpoints) store graph-state snapshots. `langgraph/checkpoint/sqlite/__init__.py:144–168,431–449` defines and writes checkpoints and pending writes; it does not capture arbitrary filesystem bytes. Workspace recovery requires a separate store or explicit artifact serialization. |

## Mistral-only live randomized trials

**60 attempts** with `mistral-small-latest`, seed **20261216**, ten per adapter × fault. The parent agent calls `write_draft`, `charge_invoice`, and `finalize_report` in order, consuming each real tool result before the next call. The tool worker, not the parent model loop, is the fault target. The plan pairs jitter values across adapters: delays around the charge for `SIGKILL`, server delay between 0.6 and 1.4 seconds after committing for response loss (0.3-second client timeout), and a delayed workspace wipe before finalization. Charges are synthetic.

| Adapter | Fault | Pass | Fail | Invalid | Flake rate | Tokens | Est. USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| langgraph-default | SIGKILL jitter | 3 | 6 | 1 | 33.3% | 10,636 | $0.00259170 |
| stateproof-reference | SIGKILL jitter | 10 | 0 | 0 | 0% | 11,241 | $0.00281115 |
| langgraph-default | Response-loss jitter | 0 | 9 | 1 | 0% | 10,565 | $0.00256575 |
| stateproof-reference | Response-loss jitter | 10 | 0 | 0 | 0% | 11,168 | $0.00279120 |
| langgraph-default | Workspace wipe | 0 | 10 | 0 | 0% | 10,714 | $0.00268125 |
| stateproof-reference | Workspace wipe | 8 | 0 | 2 | 0% | 10,204 | $0.00247290 |

**Total: 64,528 tokens, 70.269 s wall time, estimated $0.01591** ($0.01591395 before rounding). All 60 attempts are in [`live_trials.json`](../results/live_trials.json). Fifty-eight reached the planned fault and 56 were scored. Four attempts were invalid because the model supplied the wrong receipt argument; two of those stopped before the workspace wipe. There were no replacement trials. Cost uses [published uncached rates](https://docs.mistral.ai/inference/pricing), not a billing measurement.

Flake rate is the minority pass/fail outcome divided by scored trials. It measures mixed outcomes across the sampled jitter, not failure probability at a fixed crash point. A consistently failing cell also has a 0% flake rate. For default LangGraph under `SIGKILL`, all three scored trials with no commit visible when the worker was reaped passed; all six with a visible commit duplicated the effect. It also duplicated the effect in nine scored response-loss trials and lost both the draft and report in ten workspace-wipe trials. The reference had **zero scored failures**.

### Historical v0 Mistral-only S2 probe

**One v0 trial per model × runtime cell; not rerun.** Each model selected `charge_invoice` and received its result; both adapters used the same non-deduplicating synthetic service. The LangGraph probe retains the v0 synchronous configuration. The injected timeout happened after the first commit in every trial. Raw output: [`llm_probe.json`](../results/llm_probe.json).

| Model ID | Runtime | Prompt tokens | Completion tokens | Total tokens | Wall time (ms) | Committed effects | Est. USD |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `mistral-small-latest` | `langgraph-sqlite` | 260 | 83 | 343 | 2,286.53 | 2 | $0.00008880 |
| `mistral-small-latest` | `stateproof-reference` | 261 | 82 | 343 | 1,738.68 | 1 | $0.00008835 |
| `mistral-large-latest` | `langgraph-sqlite` | 280 | 142 | 422 | 7,207.31 | 2 | $0.00049420 |
| `mistral-large-latest` | `stateproof-reference` | 289 | 181 | 470 | 2,915.55 | 1 | $0.00058240 |

**Total estimated spend: $0.00125** ($0.00125375 before rounding). This illustrates S2 on the v0 configurations; it is not a statistical or cross-provider benchmark.

## What's genuinely good

- **The oracle distinguishes completion from correctness.** A single denied request can fail approval integrity even when exactly one effect committed. The reference and mitigated LangGraph passed all 15 checks; the naive process control failed every scenario. This is calibration, not a general false-positive estimate.
- **The composition fixes the measured workspace gap.** Temporal needs application-configured activity idempotency and signals, and its event history does not contain local files. Agent Linux Space preserves saved bytes but is not a workflow or receipt ledger. Storing the workspace ref in workflow history lets the composed adapter recover both.
- **The suite is cheap to rerun.** The fixtures are scripted, use no paid service, and include real faults. The S3 race is schedule-dependent; the separate barrier-controlled reproduction isolates the interleaving rather than estimating its frequency.

## What's weak

- Agent Linux S1 tested a process sandbox kill, session reopen and Space checkout. KVM was available and `vm setup` completed, but **no Firecracker guest image boot or VM kill was executed**. The S4 fault replaces workspace files; it does not test a disk or host failure.
- Temporal's dev server remains up during worker kills, and DBOS uses local SQLite rather than a production database deployment. The suite does not exercise a durable-store outage, power loss, or distributed failure.
- The live trial uses one model, a stage-gated prompt, and two configurations, neither of which is `temporal-space` or DBOS. The conversation survives in the parent process. It does not test recovery of model calls, and the ten attempts per cell do not establish a population failure rate.
- Both suites use short synthetic workflows. One deterministic run per cell is evidence of behavior at the tested boundary, not a rate estimate. No result generalizes to untested versions, providers, or service contracts.

## Recommended next step

Extend deterministic coverage to Claude Agent SDK, Inngest, and Prefect. Run the live suite against the composed Temporal and best-practice DBOS configurations, then test loss of the model-running process, Firecracker guest loss, and instance replacement. Increase the trial count within each verified crash window before estimating a failure rate.
