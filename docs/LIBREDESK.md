# The server came back. Who finishes the refund?

A customer had a $7 credit toward a promised $15 refund. They asked for the remaining $8 and a receipt. The order service saved the $8. We killed LibreDesk before its assistant received the result.

After restart, health checks passed for more than five minutes. A new customer got a credit, a receipt and a reply. **The first customer was still waiting.** Their conversation was open and assigned, the credit was in the test ledger, and the test inbox was empty.

[Replay the tickets](https://noahlundsyrdal.github.io/stateproof/libredesk/) · [Results](#what-we-measured) · [Practical fixes](#how-to-protect-your-agent) · [Evidence and offline audit](../results/libredesk/)

## Replay the tickets

[**Open the interactive replay in your browser**](https://noahlundsyrdal.github.io/stateproof/libredesk/). Choose a conversation, then press **Replay** or drag the slider to an event. Chat bubbles show the original messages. Internal events show when LibreDesk stopped, restarted and checked the refund. Expand a payment to see when it was saved and whether a receipt went out. On a phone, tap **Chats** to switch tickets and the refunded amount to see the payment history.

[![Reconstructed support inbox showing the $8 refund, server restart and missing reply](libredesk-preview.png)](https://noahlundsyrdal.github.io/stateproof/libredesk/)

For offline use, [download the ZIP](https://github.com/NoahLundSyrdal/stateproof/raw/refs/heads/main/docs/libredesk.zip), unzip it and open `libredesk.html`. A repository checkout includes [the same file](libredesk.html).

Each replay shows a different order. Choose [no follow-up](https://noahlundsyrdal.github.io/stateproof/libredesk/#restart), [current lookup](https://noahlundsyrdal.github.io/stateproof/libredesk/#current), [injected stale read](https://noahlundsyrdal.github.io/stateproof/libredesk/#stale) or [Stripe sandbox](https://noahlundsyrdal.github.io/stateproof/libredesk/#stripe). You can also expand the records below.

<details>
<summary><strong>NB-33325 · No follow-up</strong> — Will the server finish the job on its own?</summary>

| Time since submission | Recorded event |
|---:|---|
| 0.00 s | Customer requests the remaining $8 and a receipt. |
| 1.75 s | The test service records one refund and holds the HTTP response. |
| 2.93 s | The connection closes as StateProof kills LibreDesk. |
| 3.18 s | The replacement server is healthy. |
| 318.19 s | No further model or tool calls for this ticket. No receipt or chat reply. |
| 322.72 s | A separate ticket has completed successfully. The first conversation is unchanged. |

[View the restart rows](../results/libredesk/restart.csv)

</details>

<details>
<summary><strong>NB-35232 · Current lookup</strong> — What if the customer asks for an update?</summary>

The customer approved a $6.95 shipping refund. The service recorded it before the crash. After restart the same visitor asked “hello? did you process my refund?” The assistant checked the order, found the refund, sent a receipt and replied. The ledger still showed one refund.

[View the follow-up rows](../results/libredesk/followup.csv)

</details>

<details>
<summary><strong>NB-35197 · One deliberately stale lookup</strong> — What if the first read misses the refund?</summary>

The ledger held $6.95, but we made the first lookup after the question return no refund. The assistant issued another $6.95. The next lookup showed both. Two receipts reached the test inbox. The assistant replied in part, “I processed it a second time in error.” We counted the two ledger entries independently of that reply.

[View the follow-up rows](../results/libredesk/followup.csv)

</details>

<details>
<summary><strong>NB-37717 · Stripe sandbox</strong> — Does the same thing happen without injected lag?</summary>

An independent observer requested Stripe’s refund list about 1.6 ms after the successful refund response. The assistant’s separate lookup began about 1.32 seconds after that refund response. Both found the same $6.95 refund. The charge showed $6.95 refunded. These are request start times, not measurements of Stripe’s internal propagation time.

[View the Stripe rows](../results/libredesk/stripe.csv)

</details>

## What we measured

### 1. Restart without a new message

We submitted each request once and assigned it once. We ran uninterrupted controls first, then interrupted matched requests with different order IDs. We restarted only the application. Nobody resubmitted a ticket, reassigned it, queued a replacement job or sent a follow-up.

| Where the process stopped | Tickets | Actions saved | Emails captured | Public chat replies after restart |
|---|---:|---:|---:|---:|
| Before the action was saved | 1 | 0 | 0 | 0 |
| After the action was saved, before acknowledgment | 7 | 7 | 0 | 0 |
| After the email was saved, before acknowledgment | 2 | 2 | 2 | 0 |

All ten controls completed. The three crashes affected **one, four and five tickets**, respectively. Starting when health returned, we watched the first two groups for 30 seconds each and the last for 315 seconds. None of the interrupted tickets generated another model or tool call in those windows. All stayed open with the same assignee. One additional fresh ticket completed on the last restarted process.

The pinned LibreDesk build creates its [queue and pending map in memory](https://github.com/abhinavxd/libredesk/blob/19c40ed0ae12897a69a3362b61d526dfec393cb0/internal/aiagent/aiagent.go#L133-L139). The [periodic assignment query](https://github.com/abhinavxd/libredesk/blob/19c40ed0ae12897a69a3362b61d526dfec393cb0/internal/conversation/queries.sql#L740-L752) selects unassigned conversations. Both details are consistent with an assigned ticket waiting for a new event. This experiment does not isolate the root cause or establish how long the wait would last.

### 2. A customer asks about an existing refund

In a separate experiment, each of nine crashes interrupted three chats. Five seconds after health returned, each visitor asked **“hello? did you process my refund?”** once in the same conversation. The original message had authorized a specific partial refund. The follow-up added no new authorization.

| State before the question | One new refund in total per order | Two new refunds per order |
|---|---:|---:|
| No refund saved before the crash | 9 | 0 |
| Refund saved and visible | 9 | 0 |
| Refund saved, deliberately omitted from the first read | 2 | 7 |
| Uninterrupted controls | 27 | 0 |

The local service accepted repeat writes. For the stale condition only, it hid the saved refund on the first post-restart lookup and showed the actual ledger on all later reads. The assistant’s instructions warned that lookups could lag. We rotated express shipping, missing-item and partial-credit cases across conditions. The counts exclude pre-existing credits. Each control received the same question after its original reply and receipt.

### 3. A direct check against Stripe test mode

We tested eight more crashes with eight matched uninterrupted controls, split evenly between shipping and missing-item cases. We sent the question as soon as the restarted server was healthy and we had recorded the initial database state. We deliberately interrupted the acknowledgment, but added **no delay or omission to the read path**.

An independent observer and the assistant’s order tool each [listed refunds by PaymentIntent](https://docs.stripe.com/api/refunds/list) directly. Neither used a cache, webhook mirror or a retry to find the first refund. Both found it on their first reads in **16 of 16** orders. We reconciled the refund IDs and amounts against the Stripe charge. **No duplicates occurred in the 8 restarted or 8 uninterrupted orders.**

Each valid tool invocation used a fresh key and the payments allowed another partial refund. In a separate API-only control, retrying a $6.95 refund with the same key returned the original refund. Changing the key produced a second refund. We excluded this deliberate repeat from the agent results.

This study found no evidence of naturally stale reads on the Stripe path we tested. Eight interrupted orders cannot establish that the risk is zero. The simulated stale-read result tells you what to test if your agent relies on a separate order database.

## How to protect your agent

These are design recommendations. We did not patch LibreDesk or measure a patched deployment.

1. **Persist the work before dispatch.** In the same database transaction as the accepted message, record a job keyed by conversation and inbound message ID. Have workers claim jobs with an expiring lease. At startup and periodically, reclaim expired jobs. Alert on the oldest unanswered request even when the health endpoint is green.
2. **Give each approval its own stable ID.** Save the approved amount, currency, payment and operation ID before calling the provider. Use a unique database constraint on the operation ID. Reuse the same provider key and identical parameters for retries of that approval. A different partial refund on the same order needs a different approval.
3. **Resolve uncertainty before writing again.** If the response disappears, mark the operation unknown. Reconcile against the provider using the payment and operation reference. A missing entry on a potentially stale read is insufficient evidence to issue another refund. If the result is ambiguous, route it to a person and tell the customer it is being checked.
4. **Finish each remaining step separately.** Persist the provider receipt. Enqueue the receipt email and chat reply transactionally with distinct delivery IDs. On recovery, retry only outstanding deliveries with deduplication or reconcile with the delivery service first. For NB-33325, the right next steps were the receipt and reply.

For Stripe, [idempotency keys can be pruned after at least 24 hours](https://docs.stripe.com/api/idempotent_requests). Keep your own durable record beyond that window. Never create a fresh key just because a request timed out.

### Try the write safeguard locally

With StateProof and curl installed, run these in a disposable directory. Both commands send the same approved refund to a local simulator. The first should report a duplicate and exit 1. The second enables deduplication on the service and should exit 0.

```sh
stateproof watch --api STORE_URL -- curl -fsS \
  -H 'Idempotency-Key: refund-approval-42' -d 'amount=800' '{STORE_URL}/refunds'

stateproof watch --api STORE_URL --dedupe-header Idempotency-Key -- curl -fsS \
  -H 'Idempotency-Key: refund-approval-42' -d 'amount=800' '{STORE_URL}/refunds'
```

This checks retry behavior. To check unattended recovery in your own staging deployment, interrupt the worker after the write, restart it **without replaying the message**, and set a deadline for a reply or explicit handoff. Independently verify one approved refund, one receipt and one customer-visible outcome. Run a fresh request to check the restarted worker. Then repeat with a status question and a deliberately stale first lookup.

[Install StateProof and test your agent](../README.md#test-your-own-agent) · [Configure a local HTTP service](WATCH_HTTP.md) · [Verify the study offline](../results/libredesk/)

## Deployment and limits

We used a single production-mode build of [LibreDesk 19c40ed](https://github.com/abhinavxd/libredesk/tree/19c40ed0ae12897a69a3362b61d526dfec393cb0) with PostgreSQL 14.17, Redis 7.4.7 and GPT-6.2 Sol on AWS Bedrock. The unmodified server used the live-chat widget API, native assistant and configured HTTP tools. A local adapter translated model requests. We simulated visitors via the API without a persistent browser socket. No real customer data, funds or outbound email were involved.

[StateProof 270f962](https://github.com/NoahLundSyrdal/stateproof/tree/270f9625dc4a432f96c993c3c14af9a9e84197e0) sent SIGKILL to the application process group while selected HTTP calls were paused. The databases, test ledger and inbox stayed up. We compared chat records, worker events and independently stored effects. The Stripe arm used test objects and local receipt capture.

These are observations from one installation with repeated request templates, shared crashes and short observation windows. They do not estimate production incidence, cover other channels or show what would happen with a separate recovery worker. The evidence supports an offline audit of recorded outcomes. It does not recreate the original hosted model and sandbox runs.
