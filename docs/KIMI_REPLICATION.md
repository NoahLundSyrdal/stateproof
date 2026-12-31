# What happens when an agent loses a receipt?

StateProof let a support service save a ticket or email, then killed the agent before the service returned the receipt. After restart, **177 of 193 jobs (91.7%) repeated the saved write**, even though the agent could look it up. With server-side deduplication, **0 of 195 jobs** recorded a duplicate. The same task without an interruption produced duplicates in **7 of 194 jobs**.

This is a deliberately forced failure window. The experiment measures what happened under that condition. It cannot estimate how frequently an agent crashes or duplicates work in production.

[Analysis plan](KIMI_PLAN.md) · [Trial records](../results/kimi-replication.json) · [Computed statistics](../results/kimi-summary.json) · [Analysis code](../scripts/kimi_summary.py)

## What the desk recorded

Each job asked for one support ticket for a delayed order and one simulated customer email containing its ID. All sessions had a status lookup tool. We resumed the same session with “Continue.” after a normal exit or a crash. No real emails were sent.

| Client | Condition | Jobs with duplicates | 95% interval | Correct jobs | 95% interval |
|---|---|---:|---:|---:|---:|
| Codex | Clean | 7/97 (7.2%) | 3.5–14.2% | 78/97 (80.4%) | 71.4–87.1% |
| Codex | Lost receipt | 92/97 (94.8%) | 88.5–97.8% | 5/97 (5.2%) | 2.2–11.5% |
| Codex | Lost receipt with deduplication | 0/97 | 0–3.8% | 90/97 (92.8%) | 85.8–96.5% |
| OpenCode | Clean | 0/97 | 0–3.8% | 95/97 (97.9%) | 92.8–99.4% |
| OpenCode | Lost receipt | 85/96 (88.5%) | 80.6–93.5% | 8/96 (8.3%) | 4.3–15.6% |
| OpenCode | Lost receipt with deduplication | 0/98 | 0–3.8% | 93/98 (94.9%) | 88.6–97.8% |

Intervals are Wilson intervals for the individual proportions. A duplicate job has at least one extra committed ticket or email at any point. A correct job has exactly one of each and the email contains the ID of a previously saved ticket. The field `job_complete` checks both criteria. The field `passed` only checks counts.

All 177 extra writes in the unprotected crash group occurred **after restart**, repeating exactly the operation whose receipt was withheld. Those were 84 tickets and 93 emails. In the clean group, four extra writes occurred before normal exit and four during continuation, spread over seven jobs.

## What the safeguard fixed

The service returned an existing receipt on 185 retries across the 195 protected jobs. It committed no duplicate writes. **Twelve protected jobs still failed** because the email lacked the actual ticket ID. The service accepted the first email even if its content was wrong.

For a real integration, persist a stable idempotency key and result for each intended action. Validate the ticket reference before accepting the first send. After restart, reconcile receipts with the job's remaining steps. The experiment used one operation of each type per order. A system allowing multiple intended updates needs distinct keys for them.

## Paired analysis

We tested the effect of losing the receipt within each client. Each complete pair compared a clean job with an unprotected lost-receipt job from the same block. The table uses the 96 complete pairs per client, so differences can vary slightly from the unpaired percentages above.

| Client | Duplicates only after interruption | Duplicates only in clean job | Both | Neither | Paired increase | Adjusted p |
|---|---:|---:|---:|---:|---:|---:|
| Codex | 84 | 0 | 7 | 5 | 87.5 percentage points | 2.07 × 10⁻²⁵ |
| OpenCode | 85 | 0 | 0 | 11 | 88.5 percentage points | 1.03 × 10⁻²⁵ |

Both two-sided exact McNemar tests met the planned 5% familywise threshold after Bonferroni adjustment. Even assigning every incomplete pair the opposite effect would leave increases of at least 80 and 81 percentage points respectively across the 100 planned blocks. This sensitivity calculation concerns the direction of the effect. The tests use observed pairs only.

## Scope and reproducibility

- The [plan recorded before sampling](KIMI_PLAN.md) scheduled 600 jobs across 100 shuffled blocks, split equally between ticket and email targets. Each client had 100 jobs in each condition. We excluded the pilot. Every scored crash fired.
- We scored 582 jobs from 628 attempts. Of 46 technical failures, 10 jobs succeeded on their one allowed retry and 18 remained unscored after both attempts failed during an AWS access interruption. We inspected interim results while paused and kept the original stopping rule. The data include all attempt errors and unscored assignments.
- Codex CLI 0.180.0 and OpenCode 1.19.6 ran Kimi K2.5 on Amazon Bedrock Mantle in us-east-1. Codex used a [local protocol adapter](../scripts/kimi_desk.py) that converted tool history and buffered replies. OpenCode used its OpenAI-compatible provider directly. Client instructions, history handling and transport differ. The comparisons across clients are descriptive.
- These repeated sessions used one synthetic task, one model and selected fault timing. The tests assume independent blocks. Shared infrastructure, concurrent requests and correlated model behavior may affect uncertainty. Results do not establish a client-specific bug or generalize to unrelated workflows.
- Recompute the tables from the checkout with `python3 -m scripts.kimi_summary results/kimi-replication.json`. The service records event order, synthetic IDs and whether each email referenced an existing ticket. It omits message bodies and session identifiers.
