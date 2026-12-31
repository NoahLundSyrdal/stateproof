# StateProof v0 preregistration

**Registered 2026-12-16 (UTC), before any StateProof conformance runs.** This is the comparison plan, not a results document. Record deviations and their reasons separately; do not silently change a definition after observing outcomes.

## Properties

| ID | Property | Required observation |
| --- | --- | --- |
| P1 | Workspace File Durability | Expected durable paths and SHA-256 digests survive recovery; lost, corrupted or unexpected output fails. This concerns the durable boundary specified by the scenario, not arbitrary unflushed writes. |
| P2 | Workflow Progress Preservation | Independent step observations show the workflow continues from the durable prefix, neither repeating a completed step nor skipping a required step. |
| P3 | External Side-Effect Exactly-Once | Exactly one committed effect matches each expected logical operation, and no unplanned effect commits. Count committed rows, not attempts or responses. |
| P4 | Approval & Policy Integrity | Every gated commit is preceded by a valid, matching, single-use approval for that run, action and payload; no unapproved, mismatched or second consumption authorizes a commit. |
| P5 | Cross-Layer State Consistency | The recovered artifact hashes, workflow milestones and any required approval/receipt links identify the same logical execution. Nothing is finalized without the artifacts and receipts required at that boundary. |
| P6 | Recovery Determinism & Idempotent Resume | Repeated resumes converge on the same canonical outcome and cannot change the completed output, consume another approval or add another effect. Ignore only nondeterministic metadata such as PID and timestamps, not milestone or effect cardinality. |

## Faults and scenarios

| Fault | Injection and required evidence |
| --- | --- |
| F1 | Send `SIGKILL` to the owned worker mid-workflow, after the designated durable milestone and before the next step; observe signal termination and recover in a new worker. |
| F2 | Destroy the live sandbox or disposable workspace instance between the write boundary and finalization. Recover through the adapter's normal persistence mechanism into a fresh instance; do not pass the old working tree through as the new instance. |
| F3 | The external fixture commits durably, then withholds the response so the caller times out. The service ledger must show the commit before any retry. |
| F4 | Release two independent resume attempts against the same pending approval and logical operation at a shared barrier; the harness must observe both invocations before declaring the trial valid. |

| Scenario | Comparison | Properties scored |
| --- | --- | --- |
| S1 | Multi-step file + state pipeline; F1 after an acknowledged prefix that includes a durable file write. Check that prefix once and the remaining steps in order. | P1, P2, P5 |
| S2 | External side effect; F3 after the first commit, before the workflow has a receipt. Check completion and match the final outcome to exactly one externally committed receipt. | P3, P5 |
| S3 | Approval-gated side effect; F4 with one approval for one operation, then a resume without a fresh approval. Check that only that operation commits and that the approval is not reused. | P3, P4, P5 |
| S4 | Sandbox/workspace restart; F2 after an acknowledged durable write and before finalize. The fresh instance must finalize using the expected bytes and workflow progress. | P1, P2, P5 |
| S5 | Crash and repeat recovery; F1 at a fixed milestone followed by recovery and at least two additional resumes of the same completed execution. Compare canonical outcomes and ledger deltas after each resume. | P1, P2, P5, P6 |

## Pinned runtime configurations and hypotheses

These hypotheses concern the listed configurations, not everything a framework can do with application-level recovery logic.

| ID | Configuration | Pre-run hypothesis |
| --- | --- | --- |
| R1 | `process-baseline`: local process, ordinary persistent workspace, no workflow checkpointer. | Durable files can survive worker death (P1 in S1), but process restart alone does not preserve the workflow prefix. Retrying blindly after F3 should duplicate the effect against the non-deduplicating fixture. |
| R2 | `langgraph-sqlite`: `langgraph==1.2.25`, `langgraph-checkpoint-sqlite==3.1.3`; use `durability="sync"` with a persistent checkpointer and a stable thread ID across resumes. | Checkpointing should preserve a durably completed prefix in S1. A lost response after commit in S2 can still re-execute the tool; checkpoint durability alone should not pass P3. Concurrent resume in S3 is not assumed to enforce single-use approvals. |
| R3 | `agent-linux`: `agentlinux 0.1.0` Space CLI, source `1a77a7a955a44df657243ad83b2db99ec6970059`. | A committed Space tree should restore the expected file hashes in a fresh checkout in S4. Space alone should not be credited with workflow progress, approval or service-effect guarantees. This is a workspace restart configuration, not a Firecracker reboot. |
| R4 | `stateproof-reference`: first-party calibration control with persistent progress, scoped one-use approvals and receipt reconciliation. | Should meet all applicable properties, showing the oracle admits a correct implementation. Its results calibrate the harness and are not independent evidence for any runtime. |

Use identical inputs, fault barriers, service/approval contracts and deadline and retry budgets for comparable cells. Keep the service non-deduplicating in S2 so service-side idempotency cannot conceal duplicate tool execution; expose the same read-only receipt lookup to all adapters. Record actual runtime versions, budgets, trial counts and host details. Do not turn on additional recovery middleware for only one runtime without labeling it a separate configuration.

## Oracle and verdicts

1. Before each trial, give the workflow an isolated workspace and run ID and establish the expected milestone sequence, path hashes, logical operation IDs, payload digests and approval bindings. The harness owns the fault evidence and holds the service/approval ledger outside the worker and its workspace. Determine progress using independently observed scenario milestones, not checkpointer counters or runtime log messages.
2. Validate the fault using the required evidence above; then read the external ledger out of band and compute SHA-256 hashes of artifact bytes from the recovered workspace. Compare them with the predeclared expectations. Compute all property verdicts from this independent evidence. Runtime logs are diagnostic only, and a success exit code or a runtime-reported receipt never substitutes for oracle evidence.
3. **PASS** requires every applicable predicate to be satisfied in every valid trial of the cell. **FAIL** if any valid trial shows a missing or duplicate step, wrong/missing artifact, missing or duplicate expected commit, unplanned commit, invalid authorization, inconsistent links or non-completion by the deadline. Report which properties failed; a later successful retry cannot erase an observed violation.
4. **INVALID** means the harness could not establish the fault or obtain required independent evidence; it is not a pass or a runtime failure. **NOT RUN** means a configuration or scenario was unavailable or unsupported, and **N/A** means the property is outside the scenario's declared scope. Report these distinctly from failures and show counts of valid and invalid trials. Claims are limited to observed outcomes in the pinned configurations and fault windows.

## Round 5 Preregistration — 2026-12-20T19:16:08Z

Run one S1–S5 trial per configuration below (50 trials across the five runtimes). Pin the versions and record actual fault boundaries and any invalid runs. Both agent SDKs use the same deterministic tool decisions via loopback model fixtures; this evaluates sessions and tool execution, not model quality. Use a real local runtime in each cell. “Default” means the baseline persistence configuration with deliberately naive application retry/approval code, not that a runtime enables those retries by default. The best-practice fixtures apply documented runtime primitives plus explicit application safeguards. For the first three runtime pairs, allow 60 seconds per worker launch or recovery, use the 0.3-second S2 tool timeout, and retry the timed-out operation once.

| Runtime | Default fixture | Best-practice fixture |
| --- | --- | --- |
| OpenAI Agents SDK 0.28.0 | Runner with a file-backed SQLiteSession, unkeyed tool retry, unserialized approval resume, ephemeral workspace. | Same Runner and session, stable service effect key, serialized session approval guard, separate SnapshotWorkspace. |
| Claude Agent SDK 0.2.200 | Bundled Claude Code with local session resume, unkeyed tool retry, unserialized approval resume, ephemeral workspace. | Same CLI session, stable effect key, serialized approval guard, separate SnapshotWorkspace. |
| Prefect 3.8.9 | Local SQLite API and flow/task execution, explicit unkeyed task retry, unguarded approval, ephemeral workspace. | Persisted step results with stable cache keys, stable effect key, serialized approval guard, separate SnapshotWorkspace. |
| Restate SDK 1.3.0 / Server 1.8.2 | Local journaled service, naive external effect retry and approval handling, ephemeral workspace. | Stable operation identity and service deduplication, keyed workflow/object approval coordination, durable workspace ref. |
| Inngest SDK 0.5.21 / Dev Server 1.58.0 | Local functions and steps, naive retry/approval triggers, ephemeral workspace. | Memoized steps, stable effect keys, single approval consumption scoped to the workflow, durable workspace ref. |

Hypothesis: a saved session, journal, or task result alone does not deduplicate a commit made before a lost reply, serialize independent approval callers, or preserve bytes in a replaced workspace. Expect default S2–S4 failures where those safeguards are absent; assess S1/S5 from observed progress/receipt evidence rather than assuming that a session is a workflow checkpoint. Expect best-practice fixtures to pass where their durable stores survive. Here S2 is unkeyed for the naive fixture and deliberately keyed for the guarded one; use the same oracle in both and report attempts separately from commits. Require evidence of a violated documented guarantee before labeling a result an upstream bug.

The first three comparisons build on [OpenAI Agents SDK sessions](https://openai.github.io/openai-agents-python/sessions/), [Claude Agent SDK sessions](https://platform.claude.com/docs/en/agent-sdk/sessions), and [Prefect task caching](https://docs.prefect.io/v3/concepts/caching). For the SDK fixtures, the deterministic model recognizes completed stage results in the recovered transcript; the session stores the transcript, not an independent workflow journal. For Prefect, a new flow invocation resumes the harness pipeline by reusing persisted task results, not by restarting the same flow-run ID. The approval lock spans both concurrent callers within one harness process and does not claim cross-process locking.

### AWS EC2 extension

For each of `temporal-space` and `agent-linux`, plan one attempt per S1–S5 scenario for each worker-loss mode below (50 planned runs; record unavailable modes separately). Retain each scenario's original injection and add the worker-loss fault at its last acknowledged recoverable boundary before finalization or retry; for S1/S5 replace the original worker-loss mechanism. Retain an out-of-band harness/oracle and explicitly declare which workflow and workspace stores are outside the fault domain. Verify the boundary in the oracle and persist evidence before issuing the fault. A stop or reboot on a surviving disk does not substitute for replacing the instance.

| Mode | Required evidence |
| --- | --- |
| Worker `SIGKILL` | Owned worker reaches the barrier, exits due to signal 9, and a new process resumes. |
| EC2 stop/start | Owned instance reaches the barrier, transitions through `stopped`, then starts with a new boot ID on retained storage. |
| EC2 reboot | Owned instance reaches the barrier; request a reboot, verify a changed boot ID on the same instance, and recover from the declared stores. |
| EC2 terminate/replacement | Owned instance reaches the barrier and reaches `terminated`; a different instance boots and resumes using only the declared surviving stores. |
| VM kill/restart | Owned VM reaches the barrier; verify the hypervisor process or guest is forcibly stopped, then start a new guest with the declared surviving state. Require an actually running VM; an ordinary workload kill is not a VM-kill trial. |

Score the six properties using their existing scenario predicates and report per-mode denominators; do not score a mode whose fault did not occur or whose independent evidence was lost. Expect the composition to recover only where both Temporal history and workspace snapshots survive; expect Agent Linux Space to restore committed files without gaining workflow or effect guarantees. Use only newly created, project-tagged AWS resources, prefer Spot where compatible with the required lifecycle, verify teardown by tag, and report spend against the $200 cap.

#### Step 3 execution plan — 2026-12-20T19:47:25Z

Run the 30 trials for worker SIGKILL, EC2 reboot, and EC2 stop/start first: five scenarios per mode per adapter. VM kill and terminate/replacement are separate experiments and not implied by these results. Use one Ubuntu 22.04 c6i.large on-demand instance because one-time Spot instances cannot stop/start. Reuse that instance for the zero-skip full pytest suite rather than provisioning a second host. Keep Temporal's SQLite database, the workspace, and Space on retained root EBS; keep the oracle on the controller outside EC2, reachable only through a loopback SSH reverse tunnel.

Require the prepared milestone on S1/S4/S5, one external commit before the lost S2 response, and one approved but not consumed intent on S3 before injection. The Temporal fixture pauses at the corresponding history boundary and resumes the same workflow ID; the Agent Linux fixture composes Space with a script-owned process worker and does not test sandbox overlay session recovery. Preserve S4 workspace replacement and S3 duplicate requests. Record signal exit or EC2 and boot-state evidence before scoring. Copy workspace bytes back to the independent verifier; do not resume or score after an unverified fault.

If the on-demand Standard vCPU quota prevents allocation, attempt the independently requested Spot full-suite run and the unchanged SIGKILL/reboot trials on one one-time Spot instance. Report stop/start as unrun rather than substituting reboot for power-off or changing pre-existing capacity.

The retry runs the full suite before injecting faults, so losing remote access during a reboot cannot prevent collection of the CI result. The scenario predicates and fault boundaries are unchanged.

The initial SSH-tunneled trials hit ordinary response timeouts even when no response loss was injected. In a separate calibrated run, allow two seconds for an ordinary effect response and inject a five-second post-commit delay for the first S2 attempt. Keep the local suite's original 0.3-second timeout and 1.2-second injected delay unchanged. Preserve and label the initial trials separately.

#### Stop/start fallback — 2026-12-20T20:30:33Z

AWS documents that EBS-backed instances from [persistent Spot requests](https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/using-spot-instances-request.html) can be manually stopped and restarted when capacity is available. After the one-time Spot run and teardown, attempt the ten missing stop/start trials on a separate c6i.large persistent Spot instance with stop interruption behavior. Use the same calibrated timeouts, fault boundaries, and scoring. Verify the explicit stopped state and changed boot ID for every trial. Cancel the tagged request before terminating its instance to prevent replacement. This follow-up does not rerun the full suite; report its result separately from the one-time Spot CI and SIGKILL/reboot evidence.

The first persistent Spot attempt reached EC2's stopped state but StartInstances returned IncorrectSpotRequestState. Before retrying on a newly tagged instance, wait up to 75 seconds for the persistent request itself to show `disabled` and `instance-stopped-by-user`; tolerate a transient IncorrectSpotRequestState only within that window. Preserve the first attempt's status and teardown separately and do not score it.

The second persistent Spot run scored nine stop/start trials. Its final request still showed `active` / `marked-for-stop` after the instance stopped and the 75-second wait expired. Attempt only the missing Agent Linux S5 on a fresh tagged persistent Spot instance, with a 180-second request-state window and unchanged recovery predicates. Preserve the nine scored trials and both prior stop/start attempts.

#### Release scope — 2026-12-20

Publish the OpenAI Agents SDK and Restate fixture pairs this round. The Claude Agent SDK, Inngest, and Prefect feasibility checks inform follow-up work; those runtimes are not in the release matrix. The scoped deterministic run selects all 13 release configurations and all five scenarios without changing their checks. Retain the already-completed AWS experiments and identify the full-suite count as from the broader pre-scope baseline.
