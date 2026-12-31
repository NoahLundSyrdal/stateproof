import asyncio
from contextlib import contextmanager

import httpx

from ._scheduled_runtime import (
    WORKER_TIMEOUT, ScheduledRuntime, action, free_port, hold, local_binary, process, ready, serve,
)


def restate_binary():
    return local_binary("RESTATE_SERVER_BIN", "restate-server")


def _app(context, workspace, guarded, _backend_url):
    import restate

    service = restate.Service("StateProof")
    workflow = restate.VirtualObject("StateProofWorkflow")

    async def execute(ctx, stage, token=None):
        def run(name, ref=None):
            return ctx.run(
                name, lambda: action(context, workspace, guarded, name, token, ref),
                max_attempts=2 if name == "charge" else 1,
            )

        if stage != "pipeline":
            return [await run(stage)]

        async def gate():
            return await asyncio.to_thread(hold, context)

        prepared = await run("prepare")
        await ctx.run("recovery-boundary", gate)
        finalized = await run("finalize", prepared.get("ref"))
        return [prepared, finalized]

    @service.handler()
    async def run(ctx: restate.Context, request: dict) -> list:
        return await execute(ctx, request["stage"], request.get("token"))

    @workflow.handler()
    async def run_keyed(ctx: restate.ObjectContext, request: dict) -> list:
        if request["stage"] == "pending":
            ctx.set("pending", True)
            return []
        if request["stage"] != "approve":
            return await execute(ctx, request["stage"])
        token = request.get("token")
        if not token or not await ctx.get("pending"):
            return []
        results = await execute(ctx, "approve", token)
        if results[0]["receipt"]:
            ctx.clear("pending")
        return results

    return restate.app([workflow] if guarded else [service], protocol="request_response")


def worker():
    serve(_app)


class _Restate:
    def __init__(self, admin, url, guarded):
        self.admin = admin
        self.url = url
        self.guarded = guarded

    def register(self, worker_url):
        response = httpx.post(self.admin + "/deployments", json={"uri": worker_url, "use_http_11": True})
        response.raise_for_status()

    def submit(self, stage, token=None):
        target = "StateProofWorkflow/scenario/run_keyed" if self.guarded else "StateProof/run"
        headers = {"Idempotency-Key": stage} if stage == "pipeline" else {}
        response = httpx.post(
            f"{self.url}/{target}/send", json={"stage": stage, "token": token}, headers=headers,
        )
        response.raise_for_status()
        return response.json()["invocationId"]

    def result(self, invocation):
        response = httpx.get(f"{self.url}/restate/invocation/{invocation}/attach", timeout=WORKER_TIMEOUT)
        response.raise_for_status()
        return response.json()

    def approval_results(self, invocations):
        return [record for invocation in invocations for record in self.result(invocation)]


class RestateDefault(ScheduledRuntime):
    name = "restate-default"
    version = "restate-sdk 1.3.0 + Restate Server 1.8.2"
    worker_module = __name__

    @contextmanager
    def server(self, context):
        binary = restate_binary()
        if not binary:
            raise NotImplementedError("Restate server not found; install restate-server or set RESTATE_SERVER_BIN")
        admin, ingress, fabric = (f"127.0.0.1:{free_port()}" for _ in range(3))
        config = context.workdir / "restate.toml"
        config.write_text(
            f'bind-address = "{fabric}"\n[admin]\nbind-address = "{admin}"\n[ingress]\nbind-address = "{ingress}"\n',
        )
        with process(
            [binary, "--config-file", str(config), "--no-logo"], context.workdir, "restate",
            RESTATE_DISABLE_TELEMETRY="true",
        ) as child:
            ready(child, f"http://{admin}/health")
            yield _Restate(f"http://{admin}", f"http://{ingress}", self.guarded)


class RestateBestPractice(RestateDefault):
    name = "restate-best-practice"
    guarded = True
