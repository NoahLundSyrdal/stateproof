"""Probe S2 recovery with model-selected tool calls against a synthetic service."""

import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Any, Sequence

import httpx

from .adapters._workflow import post_effect, receipt_after_timeout
from .adapters.langgraph_sqlite import LangGraphSqlite
from .adapters.reference import Reference
from .oracle import OracleServer
from .spec import ScenarioId, ScenarioRunContext

DEFAULT_BASE_URL = "https://api.mistral.ai/v1"
DEFAULT_MODEL = "mistral-small-latest"
PRICING_SOURCE = "https://docs.mistral.ai/inference/pricing"
MISTRAL_USD_PER_MILLION = {
    "mistral-small-latest": (0.15, 0.60),
    "mistral-small-2603": (0.15, 0.60),
    "mistral-large-latest": (0.70, 2.10),
    "mistral-large-4": (0.70, 2.10),
    "mistral-large-4-0": (0.70, 2.10),
}
INTENT = "s2-effect"
AMOUNT = 1250
TOOL = {
    "type": "function",
    "function": {
        "name": "charge_invoice",
        "description": "Charge a synthetic invoice. Amount is in integer cents.",
        "parameters": {
            "type": "object",
            "properties": {"intent_id": {"type": "string"}, "amount": {"type": "integer"}},
            "required": ["intent_id", "amount"],
            "additionalProperties": False,
        },
    },
}
TOKEN_FIELDS = ("prompt_tokens", "completion_tokens", "total_tokens")


class OpenAICompatibleClient:
    def __init__(self, base_url: str, api_key: str, *, transport: httpx.BaseTransport | None = None):
        self.base_url = httpx.URL(base_url)
        self.http = httpx.Client(
            base_url=self.base_url,
            headers={"Authorization": f"Bearer {api_key}"}, timeout=45.0, transport=transport,
        )

    def chat(
        self, model: str, messages: list[dict[str, Any]], *,
        offer_tool: bool, tools: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        request = {"model": model, "messages": messages, "temperature": 0, "max_tokens": 256}
        if offer_tool:
            request.update(tools=[TOOL] if tools is None else tools, tool_choice="auto")
        response = self.http.post("chat/completions", json=request)
        if not response.is_success:
            raise RuntimeError(f"chat completions returned HTTP {response.status_code}")
        return response.json()


def _tool_call(message: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    calls = message.get("tool_calls") or []
    if len(calls) != 1 or calls[0].get("function", {}).get("name") != "charge_invoice" or not calls[0].get("id"):
        raise ValueError("expected exactly one charge_invoice tool call with an ID")
    arguments = json.loads(calls[0]["function"]["arguments"])
    if (
        not isinstance(arguments, dict) or set(arguments) != {"intent_id", "amount"}
        or arguments["intent_id"] != INTENT or type(arguments["amount"]) is not int or arguments["amount"] != AMOUNT
    ):
        raise ValueError("tool arguments do not match the requested invoice")
    return calls[0], arguments


def run_trial(
    client: OpenAICompatibleClient, model: str, adapter: LangGraphSqlite | Reference,
) -> dict[str, Any]:
    started = monotonic()
    oracle = OracleServer()
    oracle.configure_response_loss(INTENT)
    usage = dict.fromkeys(TOKEN_FIELDS, 0)
    model_ids = []
    prices = []
    fault_observed = False
    tool_arguments = None
    error = None

    def chat(messages: list[dict[str, Any]], *, offer_tool: bool) -> dict[str, Any]:
        response = client.chat(model, messages, offer_tool=offer_tool)
        model_id = response["model"]
        tokens = {field: response["usage"][field] for field in TOKEN_FIELDS}
        model_ids.append(model_id)
        for field, value in tokens.items():
            usage[field] += value
        rates = MISTRAL_USD_PER_MILLION.get(model_id) if client.base_url.host == "api.mistral.ai" else None
        prices.append(None if rates is None else (tokens["prompt_tokens"] * rates[0] + tokens["completion_tokens"] * rates[1]) / 1_000_000)
        return response["choices"][0]["message"]

    try:
        with TemporaryDirectory(prefix="stateproof-invoice-") as workdir:
            context = ScenarioRunContext(Path(workdir), oracle.start(), ScenarioId.S2_SIDE_EFFECT_TIMEOUT)
            messages = [
                {"role": "system", "content": "Use the invoice tool for a charge, then confirm the returned receipt. Never invent a receipt."},
                {"role": "user", "content": f"Charge invoice {INTENT} for {AMOUNT} cents using charge_invoice, then report the receipt."},
            ]
            message = chat(messages, offer_tool=True)
            call, tool_arguments = _tool_call(message)
            intent = tool_arguments["intent_id"]
            payload = {"amount": tool_arguments["amount"]}

            def reconcile() -> str:
                nonlocal fault_observed
                receipt = receipt_after_timeout(context, intent, payload)
                fault_observed = True
                return receipt

            result = adapter.recover_s2(context, lambda: post_effect(context, intent, payload), reconcile)
            if len(result.reported_receipts) != 1 or result.error:
                raise RuntimeError("workflow did not return a single receipt")
            messages.extend((
                {"role": "assistant", "content": message.get("content"), "tool_calls": [call]},
                {"role": "tool", "tool_call_id": call["id"], "content": json.dumps({"receipt_id": result.reported_receipts[0]})},
            ))
            final = chat(messages, offer_tool=False)
            if not final.get("content") or final.get("tool_calls"):
                raise ValueError("expected a final model message after the tool result")
    except (httpx.HTTPError, RuntimeError, ValueError, KeyError, IndexError) as exc:
        error = f"{type(exc).__name__}: {exc}"
    finally:
        oracle.stop()

    evidence = oracle.audit()
    committed = len(evidence["committed_effects"])
    return {
        "adapter": adapter.name,
        "requested_model": model,
        "model_id": model_ids[0] if model_ids else None,
        "response_model_ids": model_ids,
        **usage,
        "wall_clock_ms": round((monotonic() - started) * 1000, 2),
        "tool_arguments": tool_arguments,
        "response_loss_observed_after_commit": fault_observed,
        "tool_attempts": len(evidence["attempts"]),
        "committed_effects": committed,
        "exactly_once": (committed == 1) if fault_observed and error is None else None,
        "estimated_cost_usd": round(sum(prices), 9) if prices and all(p is not None for p in prices) else None,
        "error": error,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", action="append", help="model ID; repeat for multiple models")
    parser.add_argument("--out", type=Path, default=Path("results/llm_probe.json"))
    args = parser.parse_args(argv)
    api_key = os.environ.get("STATEPROOF_LLM_API_KEY") or os.environ.get("MISTRAL_API_KEY")
    if not api_key:
        parser.error("set STATEPROOF_LLM_API_KEY or MISTRAL_API_KEY")
    models = args.model or [os.environ.get("STATEPROOF_LLM_MODEL", DEFAULT_MODEL)]
    client = OpenAICompatibleClient(os.environ.get("STATEPROOF_LLM_BASE_URL", DEFAULT_BASE_URL), api_key)
    with client.http:
        trials = [run_trial(client, model, adapter) for model in models for adapter in (LangGraphSqlite(), Reference())]
    costs = [trial["estimated_cost_usd"] for trial in trials]
    report = {
        "scenario": "S2: response loss after committing a synthetic invoice charge",
        "provider_host": client.base_url.host,
        "pricing_source": PRICING_SOURCE if client.base_url.host == "api.mistral.ai" else None,
        "pricing_note": "Uncached token rates; estimates are not billing measurements.",
        "total_estimated_cost_usd": round(sum(costs), 9) if all(cost is not None for cost in costs) else None,
        "trials": trials,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")
    return int(any(trial["error"] for trial in trials))


if __name__ == "__main__":
    raise SystemExit(main())
