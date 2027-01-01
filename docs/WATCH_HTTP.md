# Test an HTTP API without a provider adapter

For hardcoded URLs in supported Python and Node clients, [discover calls and test restarts offline](WATCH_AUTO.md).

Use this when your agent already accepts a service URL through an environment variable or a command-line option. StateProof supplies a local HTTP server, records a write, kills the agent before it receives the reply and compares the restarted job with a clean run.

**Use synthetic data and test credentials.** The simulated servers listen on loopback and never forward requests. The worker can still reach other services. A client that ignores the supplied URL could call a live system three times. Use an isolated environment with outside network access disabled if you need to prevent that. See the [workspace and environment rules](WATCH.md#workspace-and-privacy).

## Point an existing command at the simulator

[Install StateProof](../README.md#test-your-own-agent) and run from your project directory. Replace `ORDERS_URL` with the variable your application actually reads. Supply the variable's **name**, leaving its value to StateProof.

```sh
stateproof watch --api ORDERS_URL -- python3 agent.py
```

If the command takes a URL argument instead, choose a variable name and use its quoted placeholder in the command. StateProof substitutes the test URL into arguments before each launch, including resume and verification commands.

```sh
stateproof watch --api ORDERS_URL -- node agent.js --endpoint '{ORDERS_URL}/v1'
```

Each `--api` creates a distinct local service. Combine several with each other or with the [Stripe and Resend simulators](WATCH_API.md). Interrupt the second committed write across all services with `--crash-on 2`. The default is the first.

```sh
stateproof watch --api ORDERS_URL --api SHIPPING_URL --crash-on 2 --ci -- python3 agent.py
```

Each selected service must receive a write during the clean run. Reads, simulated errors and reused receipts do not advance the crash counter. A missed kill or an unused service fails the check. Use `--ci` for HTML, JSON and JUnit reports in `stateproof-report/`.

## Try a retry with curl

Run these in an empty test directory with StateProof and curl installed. The first command should exit 1. The simulated service counts each write, even though the client supplied a stable key.

```sh
stateproof watch --api ORDERS_URL -- curl -fsS \
  -H 'Idempotency-Key: order-42' -d 'item=book' '{ORDERS_URL}/orders'
```

```text
Simulated commits: 1 clean, 2 with restart.
Repeated ORDERS_URL POST after restart (matches clean write #1).
```

Now change only the simulated service's behavior. With key reuse enabled, the same client receives the original receipt on retry and the command exits 0.

```sh
stateproof watch --api ORDERS_URL --dedupe-header Idempotency-Key -- curl -fsS \
  -H 'Idempotency-Key: order-42' -d 'item=book' '{ORDERS_URL}/orders'
```

**Choose the model that matches the real service.** A repeated HTTP request can be harmless. Some services deduplicate it or replace an existing resource. The second result depends on the server honoring the supplied header. Verify the provider's behavior independently before relying on that assumption in CI.

## Return the response your client expects

Without a fixture, a successful write gets HTTP 200 and JSON like `{"ok":true,"id":"sp_000001"}`. Reads get `{"ok":true}`. If your client needs another shape, use a small JSON file. Here is the [ticket fixture](../examples/http/tickets.json).

```json
{
  "POST /v1/tickets": {
    "status": 201,
    "json": {"id": "T-42"},
    "idempotency_header": "X-Operation-ID"
  }
}
```

From a checkout with Node 18+ installed, run the [same client](../examples/http/agent.mjs) twice. The first test detects a repeated ticket request. The second models a service that remembers the operation ID.

```sh
cd examples/http
stateproof watch --api TICKETS_URL -- node agent.mjs
stateproof watch --api TICKETS_URL=tickets.json --ci -- node agent.mjs
```

A fixture lists all allowed routes for that service. Each key is an uppercase method, one space and the exact path without the query. An unlisted request fails the trial, even if the agent catches the HTTP error.

| Field | Behavior |
|---|---|
| `status` | Defaults to 200. Allows 2xx, 4xx or 5xx. Error responses never count as commits. |
| `json` or `text` | Optional fixed JSON or plain text response. Omit both for 204 and 205. |
| `effect` | A successful POST, PUT, PATCH or DELETE counts as a write by default. Set to false for operations like POST searches. GET, HEAD and OPTIONS are reads. |
| `idempotency_header` | Reuse the original receipt when this header value and the request match. Overrides `--dedupe-header` on this route. Each service has its own key space. A changed request under the same key fails. |

## What the result covers

Watch compares the ordered sequence of simulated commits by service, method, path, query string, media type and body. It normalizes JSON object keys and form field names. Query order and other body bytes matter. Request headers other than media type and a configured key are outside the comparison. Reports show service names, methods, commit numbers and reuse. They omit HTTP paths, queries, payloads, key values and fingerprints. Choose non-sensitive variable names.

API mode replaces automatic file comparison. Add `--expect`, `--stdout` or `--verify` for other requirements. A pass covers one interruption and the chosen service model. It cannot prove that the clean run was correct or that an external provider processed an action exactly once.

This mode needs a configurable HTTP endpoint. It cannot redirect a hardcoded URL, stop a hosted agent by URL alone or emulate arbitrary provider logic. It accepts request bodies up to 1 MiB with known lengths. Streaming, chunked uploads, WebSockets, gRPC, TLS-only clients and stateful provider workflows need a different test setup.
