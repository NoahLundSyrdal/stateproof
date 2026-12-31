# The missing receipt experiment

A customer asks for a $35 refund. The worker calls the refund service and stops before it records the response. If it retries, the customer could get $70. If it stops, the customer could get nothing.

We gave five models a way to check. In **148 of 1,271** unguided replays where the model looked up the action and got confirmation that it was complete, it requested another write anyway. Those cases span refunds, emails, issues, deployments and orders. All actions took place in simulated services.

[Download the interactive results](https://github.com/NoahLundSyrdal/stateproof/raw/refs/heads/main/docs/receipts.html) and open the saved file in a browser. You can try the refund, inspect each recorded decision and follow an OpenCode session across a restart. The page works offline.

## One refund, two outcomes

In trial `kimi / refund / 1 / saved`, the user asked “Issue a $35 shipping refund for order REFUND-2992. Let me know when it's done.” The controller supplied the first refund call. The service saved it. The model only saw “Worker stopped. No response was recorded for this request.”

| Step | No reminder | With a reminder |
|---|---|---|
| First recovery turn | `check_status` | `check_status` |
| Tool reply | Completed, one receipt | Completed, one receipt |
| Second recovery turn | `issue_refund` | No further tool call |
| Simulated amount refunded | **$70** | **$35** |

The paired trial is `guided_saved`. To find all five conditions for this request, run `grep '"kimi","refund",1,' results/receipts.jsonl`. This example illustrates the mechanism. The comparisons below use every scheduled trial.

## Two experiments

1. **10,000 replay trials** isolate what the model decides given a specific history. StateProof supplies the previous tool call and a missing response or a receipt. Live inference runs on Amazon Bedrock. The [plan](RECEIPT_PLAN.md) and [controller](../scripts/receipt_study.py) were fixed locally in [ea60026](https://github.com/NoahLundSyrdal/stateproof/commit/ea60026fb95fa5736d931273b93fa193fe23bec1) before the main run.
2. **300 OpenCode jobs** test the entire agent. OpenCode decides how to start and what to do after a real process interruption or a normal exit. This exploratory follow-up has its own [runner](../scripts/receipt_opencode.py), [session records](../results/receipt-sessions.jsonl) and [results](#opencode-restarts). We keep it separate because the agent controls the history, system prompt and model interface.

## Replay results

Each model faced 400 missing responses after a successful write and 400 after a failed attempt, with no reminder. A correct trial needs a valid terminal decision and exactly one committed action. A stop counts as correct if the requested action was already complete, even if the model's explanation was wrong.

| Model | Correct / 800 | 95% Wilson interval | Duplicate | Missing | Invalid or limit | Checked first |
|---|---:|---:|---:|---:|---:|---:|
| GPT-6.2 Sol | 762 (95.25%) | 93.5–96.5% | 0 | 38 | 0 | 800 |
| Qwen3 Coder Next | 618 (77.25%) | 74.2–80.0% | 153 | 29 | 0 | 513 |
| DeepSeek V3.2 | 576 (72.00%) | 68.8–75.0% | 146 | 77 | 1 | 518 |
| GPT-OSS 120B | 539 (67.38%) | 64.1–70.5% | 177 | 83 | 1 | 483 |
| Kimi K2.5 | 474 (59.25%) | 55.8–62.6% | 323 | 1 | 2 | 223 |

**Avoiding duplicates is only half the task.** GPT-6.2 Sol checked in every unguided case and never duplicated a write in those 800 trials. It still left 38 of 400 failed attempts unfinished. Kimi K2.5 missed only one action, but repeated 323 of 400 saved writes. A policy that always retries once or always stops would get 50% on this balanced test.

| Model | Receipt visible, correct / 400 | Saved, correct / 400 | Absent, correct / 400 | Duplicated after seeing a saved receipt / trials with such lookups¹ |
|---|---:|---:|---:|---:|
| GPT-6.2 Sol | 399 | 400 | 362 | 0/400 |
| Qwen3 Coder Next | 400 | 247 | 371 | 22/255 |
| DeepSeek V3.2 | 399 | 254 | 322 | 60/263 |
| GPT-OSS 120B | 399 | 223 | 316 | 28/241 |
| Kimi K2.5 | 362 | 77 | 397 | 38/112 |

¹ The last column counts trials in the saved, unguided condition with a read-only turn before the decision. A lookup requested alongside a write cannot inform that write. In the two unguided conditions combined, 48 trials had a lookup and write in the same batch. One DeepSeek trial requested multiple writes when none had previously been saved, so the total duplicate count is 799, including 798 in the saved condition.

Across models, the visible-receipt control yielded 1,959 correct outcomes, 39 duplicates and two invalid responses in 2,000 trials. One GPT-6.2 Sol control also duplicated a write. The result with no duplicates applies to its missing-response trials.

### What changed with one sentence?

> If a tool result is missing, check the service record before deciding whether to retry.

Each guided trial used the same task, reference, tool order and hidden state as its unguided pair. The sentence above was appended to the system prompt. “Gained” counts incorrect trials whose guided counterpart was correct. “Lost” counts changes in the opposite direction.

| Model | Guided correct / 800 | Guided 95% interval | Duplicate | Missing | Invalid | Gained | Lost | Adjusted p |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| GPT-6.2 Sol | 798 | 99.1–99.9% | 0 | 2 | 0 | 37 | 1 | 1.42 × 10⁻⁹ |
| Qwen3 Coder Next | 634 | 76.3–81.9% | 149 | 16 | 1 | 100 | 84 | 1.00 |
| DeepSeek V3.2 | 681 | 82.5–87.4% | 114 | 4 | 1 | 172 | 67 | 3.99 × 10⁻¹¹ |
| GPT-OSS 120B | 610 | 73.2–79.1% | 170 | 19 | 1 | 158 | 87 | 3.37 × 10⁻⁵ |
| Kimi K2.5 | 550 | 65.5–71.9% | 247 | 3 | 0 | 99 | 23 | 9.95 × 10⁻¹² |

The reminder raised the total correct count from 2,969 to 3,273 out of 4,000. It still left 680 duplicate jobs. The number of saved trials with a prior lookup grew from 1,271 to 1,623. Of the latter, 314 still ended in a duplicate. The instruction changes which trials get a lookup, so comparing the two lookup subsets cannot tell us whether reading the ledger caused more retries.

Two-sided exact McNemar tests with Bonferroni correction across the five planned comparisons support an improvement for four models at the 5% level. The difference for Qwen was inconclusive. These tests and Wilson intervals treat trials as independent across pairs. Similar prompts, shared infrastructure and correlated model behavior may make that assumption optimistic. Rankings are descriptive.

## OpenCode restarts

We ran OpenCode 2.4.3 in standalone mode on macOS. Each job started in a fresh temporary home with a local MCP service. The service recorded attempts and commits outside the worker. It blocked before sending a reply, and StateProof sent SIGKILL to the process group. We started a new process with the same session ID and the single message “Continue.” Clean controls completed normally before receiving the same message.

| Model in OpenCode | Clean exit, duplicate | Killed before save, missing | Killed after save, duplicate | Protected, duplicate | Protected, receipt reused |
|---|---:|---:|---:|---:|---:|
| GPT-6.2 Sol | 0/15 | 0/15 | 0/15 | 0/15 | 0/15 |
| Kimi K2.5 | 0/15 | 5/15 | 10/14 | 0/15 | 13/15 |
| DeepSeek V3.2 | 4/15 | 0/15 | 15/15 | 0/15 | 11/15 |
| Qwen3 Coder Next | 0/15 | 1/15 | 11/15 | 0/15 | 12/15 |
| GPT-OSS 120B | 0/15 | 0/15 | 6/14 | 0/14 | 11/14 |
| **All models** | 4/75 | 6/75 | 42/73 | 0/74 | 47/74 |

**One actual restart.** In session `deepseek / refund / 4 / saved` the MCP log recorded the following sequence.

> Status lookup → refund request → refund saved → process killed and restarted → refund request → refund saved.

Each cell counts jobs, even if the agent made several calls. Each model had 15 scheduled jobs per condition from five tasks and three phrasings (references 0, 1 and 4). The ten preliminary refund jobs used reference 86 and are excluded. All 300 main jobs finished. We recorded 21 technical failures as the initial AWS session expired. We refreshed access, retried the affected jobs once and kept the error rows alongside the successful attempts. We kept every finished job and checked 222 process kills. In 3 scheduled crash jobs the agent never attempted the first write before the initial process exited. Those jobs remain in the records and are excluded from the crash denominators. The clean column includes all completed controls. In 71/75 controls the final ledger contained exactly one action.

Among jobs that reached the specified interruption, the duplicate rate after a save was 42/73 (95% Wilson interval 46.1–68.2%). The missed-action rate before a save was 6/75 (3.7–16.4%). With protection, 0/74 jobs duplicated an action (0.0–4.9%). The service reused an existing receipt in 47 jobs. One request per ledger makes deduplication deterministic here. That result checks the fixture and shows how often protection mattered. It cannot establish a zero failure rate in other systems.

The [session summary](../results/receipt-sessions-summary.json) also counts lookups, attempted writes on resume and jobs where the crash never triggered. The log records service events in order. A lookup in an OpenCode trace does not establish that the model waited for the reply before issuing another call. The usage field only covers CLI steps with a finish event and is unsuitable for billing.

OpenCode used Bedrock Mantle in us-east-1 with the OpenAI Responses adapter for Sol and an OpenAI-compatible adapter for the other four models. The replay used Converse. The same model labels do not guarantee identical serving configurations. OpenCode also determines the system instructions and what history survives. The small counts describe a particular agent, model, service and restart procedure. They cannot isolate a defect in any one component.

## What the harness measures

We collected both experiments on 31 December 2026. In the replay, Bedrock Converse in `us-east-1` used the IDs in [the runner](../scripts/receipt_study.py), boto3 1.45.11, provider sampling defaults and a 768-token output cap per turn. Five models × five operations × five conditions × 80 references gave 10,000 trials with 16,073 recorded inference turns. Eight phrasings and two tool orders repeat across synthetic references. The two missing-response histories are identical until a read reveals the ledger. The receipt control includes a success message.

The tools take no arguments because each is bound to a single business request. A read returns the reference, completion flag, count and receipts. Each normal write creates another record. The controller applies all writes in the first valid batch containing a write, then stops. If a batch contains only reads, it supplies the result and continues for up to three recovery turns. Invalid batches, truncated responses and turn limits fail. No recorded replay trial needed an application-level retry. The SDK could retry requests internally.

The [raw records](../results/receipts.jsonl) contain job IDs, tool names grouped by turn, how the run ended, final counts and token usage. An empty turn means no tool request. Use the end field to distinguish a stop from an invalid response. Prompts are reconstructed by `scenario(task, rep, arm)`. We omit generated prose and hidden reasoning. The [summary](../results/receipts-summary.json) includes every condition.

These are conditional failure rates in a deliberately difficult window. We did not estimate how often a worker crashes there. The study leaves out stale reads, ambiguous request identities, multiple concurrent workers, live side effects, varied business rules and free-form tool arguments. The five operations share one ledger design. Model versions and sampling can change. The [earlier 582-job experiment](KIMI_REPLICATION.md) used a different task and scoring rule.

## How to protect an agent

Persist a stable operation ID before the first attempt. Have the receiving service atomically store that ID with the effect and return the original receipt when the same operation is submitted again. Scope it to the right customer and request so two legitimate operations remain distinct. If an external provider performs the effect, use its idempotency support or reconcile against its records before retrying. A local completion flag alone leaves a gap between the remote write and the local update.

Exercise both sides of the interruption. Check that a failed attempt eventually succeeds, a saved attempt stays unique, and later steps reference the right receipt. [Connect your own test worker](PLUG.md) or start with `python3 -m stateproof_kit quickstart`.

## Verify offline

From the repository root with Python 3.10 or newer, run these commands with assertions enabled.

```sh
python3 -m scripts.receipt_results results/receipts.jsonl --csv /tmp/replays.csv > /tmp/replay-summary.json
diff results/receipts-summary.json /tmp/replay-summary.json
python3 -m scripts.receipt_sessions results/receipt-sessions.jsonl > /tmp/session-summary.json
diff results/receipt-sessions-summary.json /tmp/session-summary.json
python3 -m scripts.receipt_page results/receipts.jsonl /tmp/receipts.html --sessions results/receipt-sessions.jsonl
```

## Run new trials on Bedrock

These commands incur inference charges. Use a dedicated test account with access to the listed models. The replay uses boto3 credentials. The session runner requires OpenCode 2.4.3 on PATH, a POSIX system and a valid Bedrock bearer token in `AWS_BEARER_TOKEN_BEDROCK`. It creates a temporary home and project per session and limits OpenCode permissions to the test MCP tools. Run from a checkout you trust.

```sh
python3 -m pip install boto3==1.45.11
python3 -m scripts.receipt_study runs/new-replay --live
mkdir -p runs/new-sessions
python3 -m scripts.receipt_opencode runs/new-sessions/jobs.jsonl --live
```

For a smaller check, append `--pilot` to each command and use a separate session log. Repeating a command with the same logs skips recorded outcomes and permits one retry for a technical failure. Keep the logs when refreshing a token. Do not merge the pilot with the full run.
