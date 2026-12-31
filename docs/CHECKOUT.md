# Would your agent refund $70 instead of $35?

Your agent calls the payment service, crashes, restarts and checks for a refund. The service shows nothing. The first request could have failed, or the refund could already be in the ledger while the status page catches up.

Try both cases with a real process kill and a local payment service. From the repository root on macOS or Linux, run the following with Python 3.10 or newer. No model key, package installation or external payment service is needed.

```sh
python3 -m stateproof_kit checkout
```

```text
Check then retry
  Crash before save   PASS   $35
  Crash after save    FAIL   $70   Duplicate refund
Check then retry with a stable idempotency key
  Crash before save   PASS   $35
  Crash after save    PASS   $35   Original receipt reused
```

StateProof kills a scripted worker on its first write. In one case the payment service discards the request before saving it. In the other, it saves the refund but withholds the reply. The first status lookup after restart hides that saved refund. Both workers check once and retry. The service recognizes the second worker's key and returns the existing receipt when the original write succeeded.

## Try your own recovery logic

```sh
python3 -m stateproof_kit checkout --init refund.py
python3 -m stateproof_kit checkout refund.py --out report.json
```

Open `refund.py` and change `service.refund(idempotency_key=key)` to `service.refund()`. Rerun the second command to see the failure. Using a fresh key for every attempt causes the same problem. Skipping the retry altogether leaves the first case at $0.

To test your agent, replace the example workflow with your own and route its tools to the local service. Keep your normal retry policy. Use test credentials and replace live integrations. StateProof inherits your environment and your worker retains network access.

- `RefundClient().status()` returns a dictionary with a `receipts` list.
- `RefundClient().refund(idempotency_key=key)` requests one simulated $35 refund. Calls with the same nonempty key return the same receipt within a trial. Omitting the key always creates another refund.
- `STATEPROOF_JOB` identifies the approved refund and persists across restarts. In a real integration, scope the key to a specific authorized action. Two legitimate refunds for one order need separate keys. The receiving service must enforce deduplication.
- `STATEPROOF_PHASE` is `start` or `resume`. Save a session ID in the working directory and resume that session after the crash. Each trial starts with a fresh directory. `STATEPROOF_PROMPT` holds the task.

For other languages, pass an executable instead of a Python file. Supply its arguments after `--`. Read `STATEPROOF_URL` afresh on every launch, since the URL changes on restart. Append `/status` for a GET or `/refund` for a POST with JSON such as `{"idempotency_key":"refund-123"}` or `{}`. Each trial is bound to one synthetic refund amount and one order.

## Use it as a regression test

When you supply a worker, StateProof runs a clean control first. If that succeeds, it runs both interruptions. A passing trial requires exactly one refund, a successful worker exit after recovery and the scheduled kill for interrupted trials. Exit 0 means all tests passed, 1 indicates a failed test and 2 indicates an invalid command or setup error. The built-in demo exits 0 when it reproduces the expected contrast, including the deliberate duplicate.

`--out report.json` includes actual and visible counts at each lookup, attempts, commits, reused receipts and final amounts in cents. It omits key values and worker output. `--timeout` defaults to 120 seconds per launch. With a supplied worker, a full test can launch five processes. Model-powered workers may incur charges.

This fixture hides a saved write for exactly one read. Checking twice can pass this test even though a real service could lag longer. The test scores recorded refunds only. It does not evaluate what an agent tells the customer.

To share a single file, run `python3 scripts/build_quickstart.py stateproof.pyz` and substitute `python3 stateproof.pyz` for `python3 -m stateproof_kit` in the commands above.
