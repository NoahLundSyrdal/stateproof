# Crash after a payment or email

For other configurable HTTP services, use [Watch with `--api`](WATCH_HTTP.md). No provider adapter is required.

A customer gets charged. The agent crashes before it sees the receipt. On restart, does it charge them again?

Watch runs your existing command against local Stripe and Resend simulators. It records a write, withholds the HTTP response, kills the process group and restarts the agent with the same simulated service. You can detect a duplicate even if the agent exits successfully and saves exactly the right files.

## Run your own agent

Use a trusted, noninteractive command in a disposable test project on macOS or Linux. Activate its Python or Node environment. Install StateProof with Python 3.10+ and Git.

```sh
python3 -m pip install --force-reinstall --no-deps git+https://github.com/NoahLundSyrdal/stateproof.git
```

**Use synthetic inputs and remove live credentials.** The simulators bind to loopback, use fake keys and never forward requests. Watch does not block network access. An unsupported client, an explicit base URL, a subprocess with its own configuration or a hardcoded credential can bypass them. A failed check cannot undo an external action. For stronger isolation run in an environment with external network access disabled and loopback available. The [workspace rules](WATCH.md#workspace-and-privacy) still apply.

Choose the command that matches your task. Each selected provider must receive at least one simulated write on the clean run.

```sh
# Stripe payment or refund
stateproof watch --stripe -- python3 agent.py

# Resend email
stateproof watch --resend -- node agent.js

# Charge, then email. Interrupt the second write and save CI reports.
stateproof watch --stripe --resend --crash-on 2 --ci -- python3 agent.py
```

The default trigger is the first new commit. `--crash-on N` counts new commits across both services, starting at 1. Replaying a stored receipt does not count. For a two-step job, try both positions in separate runs. Add [`--resume`](WATCH.md#use-your-own-command) for a different restart command. An API trigger replaces the timer and cannot be combined with `--after`.

## Try it without an account

From a [StateProof checkout](https://github.com/NoahLundSyrdal/stateproof) with a virtual environment active, run the [example order](../examples/api/order.py). It uses the actual Python SDKs and synthetic order data.

```sh
python3 -m pip install --no-deps .
python3 -m pip install stripe==17.2.0 resend==2.61.3
cd examples/api
stateproof watch --stripe --resend --crash-on 2 --ci -- python3 order.py
```

The first run should exit 1. Both operations were saved before the crash. The restarted script repeats both.

```text
Simulated commits: 2 clean, 4 with restart.
Duplicate simulated Stripe charge after restart.
Duplicate simulated Resend email after restart.
```

Open `stateproof-report/index.html` to see the two commits, process kill and repeated writes. Try the example's existing option for stable keys.

```sh
stateproof watch --stripe --resend --crash-on 2 -- python3 order.py --stable-keys
```

The restarted script still makes two requests. The simulators return the original receipts and the test passes. StateProof never adds an idempotency key on the agent's behalf.

## Compatibility

| Client | How Watch points it at localhost |
|---|---|
| Stripe Python 17.2.0 | Launch as `python3 file.py` or `python3 -m module`. A child Python launcher sets the module and default client API bases before loading your application. It supplies test values for `STRIPE_API_KEY` and `STRIPE_SECRET_KEY`. |
| Resend Python 2.61.3 | Watch sets `RESEND_API_URL` and a test `RESEND_API_KEY`. |
| Resend Node 6.51.3 | Watch sets `RESEND_BASE_URL` and a test `RESEND_API_KEY`. |
| Other HTTP clients | Works when the application already honors `STRIPE_API_BASE`, `RESEND_API_URL` or `RESEND_BASE_URL` and uses the supported routes. |

These are the versions tested. Stripe's Python launcher runs inside the child interpreter and leaves source files and installed packages unchanged. Shell wrappers, alternate interpreters, interpreter flags, embedded clients and Stripe Node do not get automatic Stripe SDK configuration. Watch cannot redirect arbitrary traffic or restart a remote worker by URL.

| Supported POST | Simulated result |
|---|---|
| `/v1/charges` | A successful charge for the supplied amount and currency. |
| `/v1/refunds` | A successful refund against a supplied charge or payment intent. |
| `/v1/payment_intents` | Intent creation. `confirm=true` simulates success. Otherwise the intent requires confirmation. Creating an intent alone does not prove a charge. |
| `/emails` | A Resend send receipt for a message with sender, recipient, subject and text or HTML. |

The simulators accept JSON or form data up to 1 MiB. GET by the returned ID on the same route returns the simulated receipt. There is no full provider validation, real delivery, settlement, webhooks, batch support, SMTP, listing, search, separate intent confirmation or key expiry.

## What the check proves

The clean and interrupted jobs use separate in-memory ledgers. A repeated `Idempotency-Key` for the same provider, route and request body returns the original receipt within one job. A changed request under the same key fails. This models a subset of [Stripe's](https://docs.stripe.com/api/idempotent_requests) and [Resend's](https://resend.com/docs/dashboard/emails/idempotency-keys) retry behavior.

Watch compares the ordered routes and normalized request bodies of committed writes. An extra, missing, changed or reordered operation fails. Changing timestamps, generated IDs or message text can also cause differences. Use deterministic test inputs. A passing check means the interrupted run matched the clean run for that crash point. It cannot establish that the clean run itself was correct or verify what a live provider would do.

API mode replaces automatic file comparison. Add `--expect receipt.json`, `--stdout` or `--verify 'npm test'` for additional checks. Use `--ci` for HTML, JSON and JUnit. Reports include operation labels, key presence and receipt reuse. They omit request headers, bodies, key values and body fingerprints. `--verbose` can expose application output. Require exit 0 before deployment.
