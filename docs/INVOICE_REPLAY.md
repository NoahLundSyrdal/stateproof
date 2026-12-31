# One invoice, two receipts, even with an idempotency key

We killed a LangGraph worker after a local service recorded a synthetic $10,000 payment, before the worker received the receipt. We restarted from the same SQLite thread and used the LangGraph task ID as the payment key.

**Resuming the pending task** reused the key and recovered the first receipt in all five trials. **Sending the same invoice again** created a new task ID and a second $10,000 entry in all five trials. The recovered worker returned one receipt either way. Only the independent ledger revealed the duplicate.

## What changed on restart?

Both paths used synchronous checkpointing. StateProof checked that the charge step was pending. In separate trials, we changed the recovery call.

```python
# Resume pending work
app.invoke(None, config, durability="sync")

# Or deliver the invoice as new input on the same thread
app.invoke({"invoice": "invoice-1042"}, config, durability="sync")
```

A task ID identifies an execution. A customer can request the same payment twice across different executions. A service that deduplicates by task ID can correctly accept both keys and still charge twice.

## Duplicate payments after a committed charge and lost reply

Each cell counts trials with two committed receipts for one invoice.

| Recovery path | No key | Task or tool call ID | Stable invoice key |
|---|---:|---:|---:|
| LangGraph, resume pending task | 5/5 | 0/5 | 0/5 |
| LangGraph, submit invoice again | 5/5 | 5/5 | 0/5 |
| OpenAI Agents SDK, submit request again with a scripted fresh tool call | 5/5 | 5/5 | 0/5 |

The other **30 controls** used runtime IDs. All 15 uninterrupted trials and all 15 trials killed before the service committed produced exactly one receipt.

Each of the 75 trials started with fresh storage. StateProof sent SIGKILL to its own worker in 60 trials. The service stayed alive. No real payments or hosted models were involved. These are repeatability checks at specific fault points. They cannot estimate production failure rates.

We used LangGraph 1.2.25 with langgraph-checkpoint-sqlite 3.1.3 and OpenAI Agents SDK 0.28.0 with SQLiteSession. The SDK fixture starts a new run in the same session. A local scripted model issues a fresh tool ID on purpose. The application initiates redelivery in both frameworks. This demonstrates an integration mistake and makes no claim about automatic SDK retries or framework defects.

## How to prevent it

Persist a payment ID before the first attempt and carry it through restarts and redeliveries. The invoice ID works here because the fixture permits one payment per invoice. For split payments, give each intended payment its own ID. Scope it to the account and operation. Have the receiving service atomically store the key, payload and receipt with the effect, reject changed payloads under the same key and return the original receipt on retries. Keep that record through the retry window.

## Reproduce it

Use a fresh Python 3.12 environment on macOS or Linux from the repository root.

```sh
python -m pip install .
stateproof-kit replay
stateproof-kit replay --full --repeats 5 --out my-replay.json
```

The short command runs six LangGraph cases. The full command includes controls and the SDK fixture. Intentional duplicate examples can exit successfully. A duplicate or missing payment with a stable invoice key or in a control fails the command.

[Raw traces](../results/invoice-replay.json) · [Experiment code](../stateproof_kit/replay.py) · [Test service](../stateproof_kit/oracle.py)

Compare the first repeat's runtime-key rows for `graph-resume` and `graph-redeliver`. Check `commits_at_kill`, then compare `evaluated_keys` and `receipts` with the single `reported` receipt. The offline simulator illustrates why changing a key matters. It runs entirely in the browser.
