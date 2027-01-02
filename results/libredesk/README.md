# LibreDesk evidence

[Read the case study](../../docs/LIBREDESK.md) · [Replay four tickets in your browser](https://noahlundsyrdal.github.io/stateproof/libredesk/) · [Browse the verifier](verify.py)

| Data | Row unit | What to check |
|---|---|---|
| [restart.csv](restart.csv) | 10 interrupted tickets, each with a matched control | Check `control_pass`, `observation_seconds`, new calls, replies and the external counts before and after restart. |
| [followup.csv](followup.csv) | 27 interrupted tickets and 27 controls | Filter by `condition`. Compare `before_question`, `first_visible` and `after_question`. The delayed condition hides one refund for exactly one lookup. |
| [stripe.csv](stripe.csv) | 8 interrupted tickets and 8 controls | Compare `approved_cents` with `stripe_refunded_cents`. Check `observer_found` and `agent_found` against the Stripe responses. |

The 80 rows have different units. Do not pool them into a failure rate. A round can contain several tickets sharing a single process failure. Amounts are US cents. Observer and agent times in the Stripe table are milliseconds relative to the first successful refund response.

## Verify offline

From a checkout with Python 3.10 or later, run the following command. It reads [captures.zip](captures.zip) in place and checks every published CSV field. No installation, credentials or network access are required.

```sh
python3 results/libredesk/verify.py
```

The audit checks single submissions, matched requests, process changes, independent service records, conversation snapshots, model and tool calls, and the separate fresh-ticket probe. In Stripe test mode it matches refunds to the payment, sums their amounts against the charge, and checks the API-only same-key and different-key retries. This verifies consistency of the captured records. It cannot authenticate a provider’s responses independently or repeat a live run.

## Inspect a ticket

The archive contains JSON and JSON Lines files. Unzip it in an empty directory to follow an order across systems.

- For **NB-33325**, start at `restart/long/restart/balance/ticket.json`. Compare its `events.jsonl` and `ledger.json` with the group’s `before.json`, `while-down.json`, `resume.json`, sampled `events.jsonl` and `final.json`. The fresh request is under `restart/long/probe/`.
- For **NB-35232** and **NB-35197**, compare `followup/round6/restart/late/` with `followup/round1/restart/late/`. Each lookup records what existed and what the assistant saw. Compare the pre-question and final snapshots one directory up.
- For **NB-37717**, compare `stripe/round1/restart/late/stripe.jsonl` with the agent’s `events.jsonl` and the ledger. The deliberate API retries under `stripe/positive/` are separate from the scored orders.

The `clean/` folders contain controls. StateProof’s `report.json` checks the overall workflow. Its failure flag alone does not identify a duplicate. We count saved actions for each approval and score missing receipts and replies separately. Each ticket’s `message` is the original submitted request. The `history` field contains scenario-writing material.

## Publication notes

We exported action rows from the test service’s SQLite ledger and receipt references from captured emails to `ledger.json`. We replaced Stripe payment, charge, refund and request identifiers with consistent labels across tables, traces and snapshots. Only synthetic customers were used. Private deployment files, credentials, raw databases and mail files are excluded.

The restart pilot, a runner setup attempt with a cleanup error and a separate Stripe setup payment are excluded. The first follow-up round validated the setup and is included because it used the same code, schedule and scoring. The fresh-ticket probe and the direct Stripe retry control are included as checks outside the CSV counts.

To regenerate the four embedded event streams from these records, run `python3 scripts/libredesk_replay.py` from the repository root. The replay highlights selected events and compresses elapsed time. It does not call a model or payment provider.
