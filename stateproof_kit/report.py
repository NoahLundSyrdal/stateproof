import json
from dataclasses import asdict
from html import escape
from pathlib import Path
from typing import Any

from .spec import PropertyId, ScenarioResult


def build_matrix(results: list[ScenarioResult]) -> dict[str, dict[str, dict[str, Any]]]:
    matrix = {}
    for adapter in sorted({result.adapter for result in results}):
        rows = [result for result in results if result.adapter == adapter]
        matrix[adapter] = cells = {}
        for prop in PropertyId:
            checks = [check for row in rows for check in row.checks if check.property_id == prop]
            passed = sum(check.passed for check in checks)
            total = len(checks)
            if total and passed == total:
                status = "PASS"
            elif total and not passed:
                status = "FAIL"
            else:
                status = "PARTIAL"
            cells[prop.name] = {"status": status, "passed": passed, "total": total}
    return matrix


def write_matrix(results: list[ScenarioResult], out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    matrix = build_matrix(results)
    data = {"matrix": matrix, "results": [asdict(result) for result in results]}
    (out / "matrix.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")

    lines = [
        "# StateProof conformance matrix", "",
        "Cells summarize scored checks as passes/total. PARTIAL means mixed results or no scored checks (0/0).",
        "", "| Adapter | " + " | ".join(prop.name for prop in PropertyId) + " |",
        "| --- |" + " --- |" * len(PropertyId),
    ]
    for adapter, cells in matrix.items():
        summary = " | ".join(f"{cell['status']} ({cell['passed']}/{cell['total']})" for cell in cells.values())
        lines.append(f"| {escape(adapter).replace('|', '&#124;')} | {summary} |")
    lines.extend(("", "## Failures and unscored runs", ""))
    details = []
    for result in results:
        label = f"{result.adapter} / {result.scenario_id.value}"
        if result.error:
            details.append(f"- {label}: <code>{escape(result.error)}</code>")
        for check in result.checks:
            if not check.passed:
                evidence = json.dumps(check.evidence, sort_keys=True)
                if len(evidence) > 320:
                    evidence = evidence[:317] + "..."
                details.append(
                    f"- {label} / {check.property_id.name}: {escape(check.reason)} "
                    f"<code>{escape(evidence)}</code>"
                )
    lines.extend(details or ["None."])
    (out / "matrix.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
