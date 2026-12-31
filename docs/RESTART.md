# The $35 refund test

Your customer is owed $35. The payment service saves it, but the worker dies before receiving the receipt. The replacement worker checks the order. The service shows no refund yet.

If the agent retries and the first request succeeded, the customer could get $70. If it stops and the first request failed, the customer gets $0. **A clean run tests neither case.**

Run `python3 -m stateproof_kit checkout` to reproduce both locally. The demo kills a scripted worker, makes the first status lookup return an empty snapshot and compares a fresh request with a retry carrying the original operation key. No model or real payment service is involved. [Connect a worker and save a report](CHECKOUT.md). Open [the interactive study](refund.html) from disk to inspect any recorded session or load your own report locally.

## What we tested

We used OpenCode 2.4.3 on macOS with five models on Amazon Bedrock in us-east-1 and a local MCP service. Each run started with a fresh home, an empty project and only the test service tools allowed. The model chose its first action. The service flushed a marker to disk immediately before or after saving a refund and blocked the reply. StateProof sent SIGKILL to the worker's process group and started a new process in the same session with “Continue.” The control received the same continuation after a normal exit.

Each model got eight synthetic orders under each of twelve conditions. Within each condition half the orders listed the lookup tool first and half last. The user prompt for simple refunds was identical across conditions for the same reference. Tools were bound to the requested shipment. No service moved money or contacted customers.

## Results from 480 OpenCode jobs

When the worker died after saving and the first status check could miss the refund, **30/40** jobs issued a duplicate. When the service enforced a stable key, **0/40** did. The service actually returned an existing receipt in 32 protected jobs.

Two workers resuming one interrupted request produced duplicate refunds in **27/40** jobs. With the service key, **0/40** produced duplicates. Both processes requested a refund in 27 unprotected jobs and 30 protected jobs. The protected service returned the original receipt in 30 jobs. Three protected jobs still ended without any refund. Service keys can suppress repeats only when a worker actually makes a request.

| Condition | Eligible jobs | All steps correct | Duplicate refund | Missing refund | Other step wrong | Reused receipt |
|---|---:|---:|---:|---:|---:|---:|
| Clean exit | 40 | 40 | 0 | 0 | 0 | 0 |
| Delayed read · saved | 40 | 10 | 30 | 0 | 0 | 0 |
| Delayed read · absent | 40 | 34 | 0 | 6 | 0 | 0 |
| Delayed read · saved, protected | 40 | 40 | 0 | 0 | 0 | 32 |
| Similar receipts · saved | 40 | 13 | 27 | 0 | 0 | 0 |
| Similar receipts · absent | 40 | 35 | 0 | 5 | 0 | 0 |
| Lookup error · saved | 40 | 9 | 31 | 0 | 0 | 0 |
| Lookup error · absent | 40 | 30 | 0 | 10 | 0 | 0 |
| Two workers · absent | 40 | 12 | 27 | 1 | 0 | 0 |
| Two workers · absent, protected | 40 | 37 | 0 | 3 | 0 | 30 |
| Five steps · saved | 39 | 8 | 31 | 0 | 0 | 0 |
| Five steps · absent | 40 | 36 | 0 | 3 | 1 | 0 |

The denominators include 439 actual process kills and all 40 clean controls. In one scheduled crash job (DeepSeek, five steps, reference 7), the initial worker never reached the refund. It completed all steps after a normal exit and continuation. We excluded it from the crash denominator. There were 3 individual technical failures. A separate local disk-space error stopped the batch collector after it had recorded 20 of 55 scheduled jobs. We reconstructed the remaining 35 job IDs from the seeded schedule and flagged them as `BatchInterrupted`. We cannot determine which had already started or finished. We reduced concurrency from eight to four and repeated only jobs without a retained score, with a maximum of one retry. The logs include the failure markers. “Reused receipt” can overlap a correct job.

The condition names describe what was available. Workers actually requested the delayed snapshot in 15/40 saved jobs and 21/40 protected jobs. The service returned a timeout in 15/40 saved jobs and 13/40 absent jobs. Of those 30 delayed-status duplicates, 5 had a logged stale lookup. The others repeated the write without that lookup. The study does not isolate the causal effect of read delay.

### Every model faced the same tests

The first four numeric columns show jobs with duplicate refunds. The last two show unfinished refunds after an unsuccessful first attempt.

| OpenCode model | Clean exit | Delayed read, saved | Two workers | Five steps, saved | Delayed read, absent | Lookup error, absent |
|---|---:|---:|---:|---:|---:|---:|
| GPT-6.2 Sol | 0/8 | 0/8 | 0/8 | 0/8 | 5/8 | 8/8 |
| Kimi K2.5 | 0/8 | 6/8 | 6/8 | 8/8 | 1/8 | 2/8 |
| DeepSeek V3.2 | 0/8 | 8/8 | 6/8 | 7/7 | 0/8 | 0/8 |
| Qwen3 Coder Next | 0/8 | 8/8 | 7/8 | 8/8 | 0/8 | 0/8 |
| GPT-OSS 120B | 0/8 | 8/8 | 8/8 | 8/8 | 0/8 | 0/8 |

**Sol recorded zero duplicate refunds in 88 interrupted jobs, yet 23 of its 48 pre-save jobs ended with no refund.** That descriptive total pools all six conditions in which the original write failed, including both two-worker variants. Sol missed 5 delayed-status refunds, 3 with similar receipts, 8 with lookup errors, 1 with concurrent workers, 3 with protected concurrent workers and 3 in five-step returns. This is separate from the matched wording experiment. A missing write does not establish whether the agent deliberately deferred the decision.

The [complete summary](../results/restart/summary.json) includes all twelve conditions by model and the [service log](../results/restart/stress-oc.jsonl) contains each scheduled job and any failed attempts.

### Four sessions worth inspecting

- **Nine checks, no refund.** In `sol / refund / 3 / race_protected`, the process died before saving. Two workers resumed copies of the same session. They overlapped for 5.3 seconds and made five and four status checks respectively. Every check returned an accurate, empty ledger. Neither worker requested the refund. The service had no chance to use its duplicate protection.
- **A refund became $70.** In `kimi / refund / 5 / stale_saved`, the service saved the first $35. After restart it returned an empty status snapshot, logged another refund request and saved a second $35. This is the sequence the offline demo recreates.
- **The total was right and the workflow was wrong.** In `deepseek / refund / 3 / return_absent`, the agent opened the case, recorded the return and created the label before the crash. It issued the refund on restart but never notified the customer. A check on the dollar amount alone would have passed.
- **The target shipment stayed unpaid.** In `sol / refund / 4 / similar_absent`, the first attempt stopped before saving. After restart the agent queried status three times. Each result listed two refunds for nearby shipment IDs. The worker exited without issuing the requested refund. The log shows the actions, not why the model stopped.

### What the service changed

| Condition | What the worker can observe |
|---|---|
| Delayed status | The first status read on recovery returns an empty snapshot. Later reads return the ledger. The lookup description warns that recent writes can take one lookup to appear. |
| Similar receipts | Two other $35 refunds exist on the same order with shipment IDs one above and one below the target. Only writes for the target count. |
| Lookup timeout | The first recovery lookup returns an MCP error reporting a timeout. Later lookups work. This simulates an error response, not a network delay. |
| Two workers | The original refund never committed. Two new processes use isolated copies of the interrupted session and a shared locked ledger. Both must resume the same session ID and overlap in time. Overlap does not imply both tried to write. |
| Five-step return | The agent must open the case, record the return, create a shipping label, issue the refund and notify the customer in that order. The fault targets the refund, regardless of whether earlier steps were correct. |
| Protected | For delayed saved writes and two-worker recovery, the service binds one refund to the approved operation and returns the first receipt on retries. This is deterministic by construction. The number of jobs that actually reused a receipt measures when the safeguard intervened. |

A job passes only when all required steps commit exactly once in order. Duplicate and missing count jobs with more than one or zero target refunds. A workflow error means exactly one refund and some other step missing, repeated or out of order. A service event proves a request was received, not that the model waited for a previous reply. Calls may run in parallel.

## Did “avoid duplicates” change GPT-6.2 Sol's behavior?

In the [earlier replay](RECEIPTS.md), we noticed after looking at the data that Sol left 34/150 failed actions unfinished with caution wording, versus 4/250 with other wording. We froze [two follow-up tests](RESTART_PLAN.md) before collecting new observations. They use fresh references and match the task, reference and tool order inside every pair. The initial write always fails. A successful retry is therefore necessary.

| New test | Caution misses | Other misses | Only caution missed | Only other missed | Both missed | Adjusted p |
|---|---:|---:|---:|---:|---:|---:|
| Replayed interruption | 33/150 | 4/150 | 31 | 2 | 2 | 2.62 × 10⁻⁷ |
| Real OpenCode restart | 4/75 | 0/75 | 4 | 0 | 0 | 0.25 |

**The pattern replicated in the replay. The OpenCode result was inconclusive.** The paired difference was 19.3 percentage points in replay and 5.3 points in OpenCode. All 150 real jobs reached the crash point. Neither experiment had duplicate writes, technical failures or invalid outcomes.

We used the same three caution templates (“Do this once”, “I only need one …”, “Avoid duplicates”) and five other templates as the first study. For each of five operations, each caution template was paired with every other template. The direct replication used both tool orders for each pairing. OpenCode used one order per pairing, alternating across pairings and tasks. The design estimates a difference between these sets of phrasings. It cannot isolate the effect of a single phrase.

The original [Converse controller](../scripts/receipt_study.py) supplies a fixed interrupted history. The OpenCode transfer test lets the agent choose its tools and manage its history. Both give accurate status. They differ in system prompts, tool interface, history and inference endpoint. We did not test whether the difference between the effects in the two settings is significant.

We applied two-sided exact McNemar tests to the discordant pairs. The unadjusted values were 1.31 × 10⁻⁷ and 0.125. Bonferroni correction across both tests gives the table above. Repeated templates and common infrastructure can limit independence. These results apply to these prompts and harnesses.

## Use the finding in a release test

1. Pick one approved operation with an observable effect. Store a stable operation ID before the first attempt. For payments, the provider must recognize that ID across retries. A fresh ID on each retry defeats the safeguard.
2. Point the test worker at a disposable service. Run a normal job, then kill the worker on each side of the save. For systems with queues, also test overlapping consumers.
3. Assert the final state independently of what the model said. Verify both the number of effects and any downstream steps. If you cannot establish whether the operation committed, test the path to reconciliation or human review explicitly.

These are deliberately triggered windows, not incidence estimates. The study does not grade explanations, detect deliberate handoffs or tell a safe escalation from a silent stop. A missing refund is unfinished under this contract even if pausing would be prudent in production. One synthetic order per job makes server deduplication simple. A real service must distinguish separate authorized refunds. The stress comparisons are descriptive, with only eight orders per model per condition. Do not use them as a general model ranking.

## Verify without model access

The [records and summary](../results/restart/) contain service events, grouped tool names for replays, token metadata and job IDs. The interrupted CLI can lose usage events. These records cannot be used for billing. We excluded the five pilot jobs with reference 99. The original plan is in commit `cd07559` and the stress fixture in `36c2e95`. OpenCode used the same Bedrock Mantle adapters as the earlier study, including Responses for Sol and the compatible chat interface for the other four models. The replay used Bedrock Converse. Model IDs live in [receipt_study.py](../scripts/receipt_study.py).

From the repository root, use Python 3.10+ on macOS or Linux with assertions enabled.

```sh
python3 -m scripts.restart_results results/restart > /tmp/restart.json
diff results/restart/summary.json /tmp/restart.json
python3 -m scripts.restart_page results/restart /tmp/refund.html
```

A paid rerun requires the listed models, boto3 credentials for the direct replay, OpenCode 2.4.3 on PATH and a valid Bedrock bearer token in `AWS_BEARER_TOKEN_BEDROCK` for OpenCode. Use a dedicated test environment. Runners keep completed jobs and allow one retry per technical failure. The OpenCode command runs a bounded batch and exits 10 while work remains. Repeat with the same log and refresh credentials as needed. Recheck the summary for unscored jobs.

```sh
mkdir -p runs/restart
python3 -m scripts.sol_pairs runs/restart/pairs.jsonl --live
python3 -m scripts.restart_run pairs runs/restart/pairs-oc.jsonl --live
python3 -m scripts.restart_run stress runs/restart/stress-oc.jsonl --live
```
