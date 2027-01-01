# Discover HTTP calls and test hardcoded URLs

Start with a local Python or Node command. StateProof runs it in a disposable project copy with offline HTTP test doubles. The agent can build URLs at runtime or include them directly in source. You do not need to set a base URL, edit the agent, install a certificate or supply live API credentials.

## See what the agent calls

After [installation](../README.md#test-your-own-agent), activate the environment containing your agent's dependencies. Use one of these commands in its project directory.

```sh
stateproof watch --discover -- python3 agent.py
stateproof watch --discover -- node agent.mjs
```

Discovery runs once. Each observed call prints its method, origin and a route number. Two paths on the same host get different numbers. Repeated calls to the same method, host and path keep their number for that run. Paths and queries stay out of the report.

```text
  clean   GET https://inventory.invalid · route 1
  clean   POST https://orders.invalid · route 2
2 distinct HTTP routes observed. No recovery test run.
```

The inventory includes only the calls a supported client attempted on this execution path. Synthetic replies can change which branches run. If the agent stops early, the calls printed so far can help diagnose the missing response. A failed command or zero observed calls returns a nonzero exit code. Discovery cannot be used as a passing CI recovery check.

## Crash after a write

```sh
stateproof watch --auto --ci -- python3 agent.py
```

Watch runs a clean job, then starts a second copy. It records the first simulated write, kills the worker before returning its receipt and restarts the worker in the interrupted copy. Use `--crash-on 2` for the second write. The counter excludes reads and reused receipts. A read-only job has no write to interrupt and fails this check.

By default, GET, HEAD and OPTIONS are reads. POST, PUT, PATCH and DELETE count as writes. A read gets HTTP 200 with `{"ok":true}`. A write also gets a synthetic ID. A different sequence of committed writes after restart fails. The comparison includes method, origin, path, query, media type and exact request body bytes. A repeated request alone cannot prove an external service created two records.

Open `stateproof-report/index.html` for the timeline. The directory also contains JSON and JUnit. Use [Watch options](WATCH.md#use-your-own-command) to specify a resume command or require a particular file. Verification commands run under the same network restrictions, without the mock clients.

## Try it offline

From a checkout with StateProof installed, try the [example order script](../examples/offline/agent.py). Its inventory and order URLs are hardcoded. The example sends a stable key on every attempt.

```sh
cd examples/offline
stateproof watch --discover -- python3 agent.py
stateproof watch --auto --ci -- python3 agent.py
```

The second command should exit 1. Without a service rule for retries, the simulated order was recorded twice. Now tell the simulator to honor the key.

```sh
stateproof watch --auto --responses responses.json -- python3 agent.py
```

This should exit 0. The [response file](../examples/offline/responses.json) specifies the expected reads and writes.

```json
{
  "GET https://inventory.invalid/v1/books": {
    "json": {"ok": true, "remaining": 3}
  },
  "POST https://orders.invalid/v1/orders": {
    "status": 201,
    "json": {"id": "order-42"},
    "idempotency_header": "Idempotency-Key"
  }
}
```

Use `--responses` with either mode when the client expects specific fields. The file lists every allowed method and URL, excluding the query. An unmatched call fails the run. Set `"effect": false` for a POST that performs a search or model inference. For an agent that calls a model first, provide a synthetic model response that leads to the action you want to test. See the [response field reference](WATCH_HTTP.md#return-the-response-your-client-expects).

Offline mode supports only `Idempotency-Key` for modeled deduplication. Use `--dedupe-header Idempotency-Key` to enable it across all routes. Each origin has an independent key space. Verify that the real service implements the same behavior before relying on a pass.

## Compatibility and limits

| Runtime | Covered in the initial worker |
|---|---|
| Python 3.10+ | Direct `python3 agent.py` and `python3 -m package`. Standard `urllib.request`, Requests' HTTP adapter and HTTPX's default synchronous and asynchronous transports. |
| Node 18+ | Direct `node agent.js`, `.cjs` or `.mjs` with built-in global `fetch`. |

Use trusted local programs with synthetic inputs. The launcher requires macOS with `sandbox-exec` or Linux with `libseccomp.so.2` and permission to install a process filter. It starts the worker with network restrictions. If setup fails it does not fall back to running the command online. It does not isolate access to local files or provide a general sandbox for untrusted code.

The test clients handle buffered requests up to 1 MiB. Streaming, WebSockets, gRPC, native clients, Node's lower-level HTTP modules, custom transports and calls in subprocesses are outside automatic coverage. An unsupported client may fail or have its error swallowed by the application. The report cannot certify that every attempted connection was observed. Use [configurable HTTP services](WATCH_HTTP.md) for other runtimes with a configurable base URL. A remote URL alone cannot restart a deployed agent.

The report includes hostnames, methods and route numbers. It omits raw URL paths, query strings, request bodies, response payloads, headers and key values. The runner compares per-run fingerprints in temporary storage. The agent's own output can contain sensitive information if you enable `--verbose`. Review hostnames and filenames before sharing results.
