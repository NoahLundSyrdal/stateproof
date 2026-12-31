# Prior art: what does an agent actually recover?

## Recovery checkers and observed failure modes

- **Sajjad Khan, [*Resume Means Resume*](https://arxiv.org/abs/2608.03836) (August 2026), and [Waypoint](https://github.com/zhaojie-tech/waypoint).** The paper formalizes workflow persistence contracts; Waypoint checks them on fault fixtures and real framework adapters. Waypoint's C1–C6 cover prefix continuation, exactly-once effects, fork determinism, checkpoint validity, consume-once and recovery determinism. This is direct conformance prior art, including effect-ledger and competing-resumer checks; StateProof does not claim those techniques are new.
- **[AgentResilience Lab](https://github.com/yogeshdhome/agent-resilience-lab).** Tests whether an order-fulfillment business transaction survives response loss, rejection and owned-worker termination. A read-only verifier queries the service database rather than trusting the agent's report. Its durable-idempotency vs. no-dedup comparison is an important precedent: successful completion alone can't tell whether recovery duplicated an effect.
- **LangGraph reports.** [#8039](https://github.com/langchain-ai/langgraph/issues/8039) reports a `durability="sync"` race between `put_writes` and `put` that can affect post-crash replay. [#9185](https://github.com/langchain-ai/langgraph/issues/9185) reports an already-applied tool effect being repeated when a timeout leads to resume and re-execution. [#9240](https://github.com/langchain-ai/langgraph/issues/9240) asks the docs to clarify that durability modes do not imply exactly-once external effects. These motivate fault windows; they are not StateProof results or proof of a defect in the pinned version.

## Runtime and sandbox mechanisms

| Source | Mechanism and scope |
| --- | --- |
| [Temporal Sandbox Orchestration Harness](https://temporal.io/blog/temporal-sandbox-orchestration-harness-the-missing-layer-for-running-agents) (May 7, 2026) | Samples for provisioning, persisting and cleaning up sandbox compute from Temporal Workflows. Orchestration is the mechanism; agreement between recovered files and independently observed effects is a separate question. |
| [Temporal Durable Agent on Bedrock AgentCore](https://docs.temporal.io/guides/durable-agent-on-agentcore) | Shows durable agent orchestration with AgentCore as the execution environment, an example of workflow and sandbox lifecycles being managed by different layers. |
| [E2B Sandbox Persistence](https://docs.e2b.dev/sandbox/persistence) | Pause and resume preserve sandbox state. This does not by itself establish which workflow step or external write may safely be replayed. |
| [AWS Bedrock AgentCore filesystem](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-filesystem-configurations.html) | Documents persistent storage mounts in AgentCore Runtime. A persistent mount alone does not couple a file version to workflow progress, approval consumption or a service commit. |
| [Restate AI Agents](https://docs.restate.dev/use-cases/ai-agents) | Journals model calls, tool results and signals in a durable invocation. An independent service can still check what happened when a committed external effect's reply was lost before journaling. |
| [Agent Linux Space validation](AWS_VALIDATION.md) | `agentlinux space` stores SHA-256 chunks, immutable Merkle directories and commit objects, and uses SQLite WAL/FULL transactions to publish objects and advance refs. This is a real workspace durability mechanism, not a guarantee about workflow or service receipts. |

## Gap: cross-layer recovery

StateProof tests one combined invariant: after a fault, durable workspace bytes, workflow progress, single-use approvals and externally committed receipts must describe the **same** execution. A valid checkpoint and an intact filesystem can still disagree: for example, workflow progress can point past a missing artifact, or a stale checkpoint can replay an already-consumed approval and duplicate an effect. Neither a checkpoint-only conformance test nor a sandbox restore test has to detect both.

The test oracle lives outside the runtime. It observes fault boundaries, reads a separately owned approval and receipt ledger, and hashes the recovered files; a runtime log cannot certify any of those facts. The contribution is a reproducible configuration-by-scenario comparison of these cross-layer outcomes, not a new durability mechanism or a claim that no other checker tests replay safety.
