# Preregistration: local runtime feasibility

This smoke-check round decides which runtimes can proceed to adapter development. It is not a conformance run and will not score P1–P6. Dependency and binary downloads may use the network; execution must not use a paid model API or a vendor-hosted scheduler. Mock model responses, if needed, must come from a loopback endpoint or an in-process test model.

| Runtime | Acceptance check |
| --- | --- |
| OpenAI Agents SDK | Run a `Runner` with a local mock model and a `SQLiteSession`, then reopen the session and verify that the turn persisted. |
| Claude Agent SDK | Start the SDK's CLI transport, direct model requests to a loopback Anthropic-compatible fixture, and receive a completed SDK result. A CLI startup alone is insufficient. |
| Restate | Start a local Restate server, register a local Python SDK service, and invoke it via local ingress. |
| Inngest | Start a local dev server, register a local Python SDK function, send a local event, and observe execution. |
| Prefect | Run a small flow with a task using the local test harness and SQLite, and read the completed run from its local API. |

Record resolved versions and exact blockers. An SDK install, a healthy server, or a documented local mode may support feasibility but does not replace the acceptance check. If a probe cannot complete, distinguish an environment limitation from evidence that self-hosted or offline execution is unsupported.

## Feasibility results

All five smoke checks completed on Linux with Python 3.10.12. The two agent SDKs used loopback model responses rather than running model weights locally. Neither paid model calls nor a hosted scheduler was needed.

| Runtime | Tested versions | Observed result |
| --- | --- | --- |
| OpenAI Agents SDK | `openai-agents==0.28.0` | `Runner` returned the marker from a loopback Chat Completions fixture; reopening the file-backed `SQLiteSession` recovered both messages. Tracing was disabled. |
| Claude Agent SDK | `claude-agent-sdk==0.2.200`, bundled Claude Code 2.1.353 | The CLI called the loopback Messages endpoint and parsed its streamed completion into a successful SDK `ResultMessage`. This verifies the local mock endpoint, not local inference. |
| Restate | `restate-sdk==1.3.0`, Restate Server 1.8.2 | The local Admin API registered the Python SDK endpoint with `use_http_11` for Uvicorn. Local ingress invoked a journaled step and returned HTTP 200 with the marker. |
| Inngest | `inngest==0.5.21`, Inngest 1.58.0 | The local dev server accepted an event (HTTP 200), invoked the registered Python function, and the function executed an SDK step and wrote the marker. |
| Prefect | `prefect==3.8.9` | A task returned the marker under the local SQLite test harness; the loopback API reported the flow run as `Completed`. |

These checks do not establish recovery behavior or score any property. All five can proceed to adapter development.
