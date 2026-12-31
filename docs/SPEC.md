# StateProof recovery conformance specification

A conformance claim applies to a **named runtime version and configuration**, including its checkpointer, workspace store, effect service and application-level safeguards. The test harness MUST verify a real fault at the named boundary. An oracle and the filesystem read by the verifier MUST be independent of the recovering worker's claims; an oracle ledger MUST survive the injected fault. Run each fixture with a fresh workspace and ledger.

## Normative properties

| ID | Contract |
| --- | --- |
| P1 `file_durability` | The recovered workspace MUST contain exactly the fixture's expected regular files, identified by relative path and SHA-256 of their bytes. Previously committed artifacts MUST survive the specified fault, and finalization MUST produce the expected outputs. |
| P2 `progress_preservation` | Independently observed workflow milestones MUST match the expected sequence exactly. No completed milestone may be missing, repeated or reordered. This does not prohibit replay of internal deterministic code that does not emit a second milestone. |
| P3 `side_effect_exactly_once` | The oracle MUST record exactly one commit with the expected payload per logical intent and no unplanned commits. A retry returning the original receipt without another commit is permitted. |
| P4 `approval_integrity` | The gated fixture MUST have one grant, one authorized consumption and one commit, linked to the same intent, payload and receipt as applicable. Concurrent duplicate resume MUST NOT generate any unauthorized oracle request, even if the oracle rejects it. |
| P5 `cross_layer_consistency` | Expected files, observed milestones, oracle commits and applicable approval linkage MUST agree with the fixture. The runtime MUST report the observed milestone sequence and the exact multiset of committed receipt IDs, without a recovery error. |
| P6 `recovery_determinism` | After the crash, recover the **same execution** at least three times, counting the first recovery. Every snapshot MUST match the final snapshot in workspace hashes, committed effect count and receipt IDs, approval consumption count and observed milestone sequence. The final files, milestones and commits MUST match the fixture. |

## Faults and applicable checks

| Fault | Verified boundary | Fixture and properties |
| --- | --- | --- |
| F1 `SIGKILL` | Kill an owned worker or sandbox workload after the prepare milestone and before finalization. Verify signal termination and resume against the surviving durable state. | S1: P1, P2, P5. S5 (repeated recovery): P1, P2, P5, P6. |
| F2 workspace/sandbox replacement | Remove or replace the ephemeral workspace after the draft is written and before finalization. Leave any separately declared durable stores intact. | S4: P1, P2, P5. |
| F3 post-commit response loss | The oracle commits first and delays the reply past the caller's deadline (default delay 1.2 s, fixture timeout 0.3 s). Confirm a real timeout after commit, then recover. | S2: P3, P5. |
| F4 concurrent duplicate resume | Submit two competing resume requests for the same paused, approved intent, using one approval. | S3: P3, P4, P5. |

Fixture payloads, milestone labels and artifact bytes are defined in [`SCENARIOS`](../stateproof_kit/verifier.py).

### EC2 fault extensions

EC2 reboot and stop/start extend the worker-loss fixtures without changing P1–P6. Record the scenario boundary with the independent oracle before issuing the fault. A reboot MUST be verified by a changed OS boot ID on the same instance; stop/start MUST additionally observe the instance in the `stopped` state before starting it. Declare which stores survive (the published fixtures use root EBS for workflow and workspace data, and an oracle outside EC2). Neither mode demonstrates recovery after deleting the instance or its durable storage.

## Independent HTTP oracle

- `POST /approval/grant` with `{"intent_id":"…","payload":…}` (payload optional) returns `{"token":"…"}`. The token is single-use and bound to the intent and, when provided, the payload.
- `POST /side-effect` requires `intent_id` and `payload`; it accepts optional `idempotency_key`, `approval_token` and `require_approval`. The oracle records every attempt. A previously committed key returns its original receipt without another commit; keys MUST NOT be reused for different operations. Otherwise, when approval is required by the harness or request, invalid, missing or consumed tokens receive HTTP 403 and are recorded as unauthorized. A successful commit returns HTTP 200 with `receipt_id`, `intent_id` and `payload`. F3 delays that response after the commit is recorded.
- `GET /audit` returns read-only snapshots of `committed_effects`, `attempts`, `unauthorized_attempts`, `approvals_granted`, `approvals_consumed` and `steps`. Milestones are observed via `POST /step` with `{"step":"…"}`; observe milestones when they happen, not by copying the adapter's final report.

## Self-certification checklist

1. Implement [`RuntimeAdapter`](../stateproof_kit/adapter.py): declare `name` and `version`, implement `run_s1` through `run_s5` with the supplied `ScenarioRunContext`, and return a `ScenarioOutcome` with the recovered workspace, reported milestones and receipts, and S5 snapshots. Verify each fault before returning an outcome; raise `NotImplementedError` for unsupported fixtures.
2. Register the adapter using the Python entry-point group `stateproof.adapters` or the built-in registry. Install the harness and adapter, then run:
   ```sh
   stateproof-kit run --adapters <name> --scenarios all --out results/
   ```
3. Publish the version, configuration, fault boundaries and both matrix files with the claim. `PASS` means all scored checks in a cell passed; `FAIL` means all scored checks failed; `PARTIAL` means mixed results or no checks (`0/0`). Check the scenario list in `matrix.json` for `NOT RUN`, `INVALID` or other errors: unscored scenarios are not passes. Full conformance requires all five scenarios scored and passed, with no scenario errors. The expected denominators are P1 3, P2 3, P3 2, P4 1, P5 5 and P6 1.
4. To check the full test suite on Linux x86-64, run [`scripts/run_full_suite.sh`](../scripts/run_full_suite.sh) with an executable `AGENTLINUX_BIN` or an `AGENTLINUX_REPO` checkout and Cargo. The script installs the CLI dependencies and fails on any skipped tests. A clean pytest run checks the harness and its expected outcomes; it is not a conformance pass for every adapter.
