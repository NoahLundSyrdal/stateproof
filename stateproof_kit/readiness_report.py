"""Offline reports for the readiness runner. No worker output or source files required."""

import re
from collections import defaultdict
from html import escape
from xml.etree import ElementTree as ET

_CLEAN_HINT = "Verify the worker and its test tools before injecting faults."
_INVALID_XML = re.compile(
    r"[^\x09\x0a\x0d\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]"
)


def _errors(trial):
    if trial["passed"]:
        return []
    return trial["errors"] or ["The trial did not meet its completion checks."]


def _events(trial):
    for number, event in enumerate(trial["events"], 1):
        fields = [str(event["worker"]), str(event["event"])]
        if event.get("step") is not None:
            fields.append(str(event["step"]))
        for key, value in event.items():
            if key not in {"worker", "event", "step"}:
                fields.append(f"{key}={value}")
        yield f"{number:02}   " + "  ·  ".join(fields)


def render_junit(report: dict) -> str:
    """Represent every executed trial and mark unrun repeats as skipped in CI."""
    workflow = report["workflow"]
    trials = [report["baseline"], *report["trials"]]
    suite = ET.Element("testsuite", name=f"StateProof / {workflow}")
    hints = {"clean": _CLEAN_HINT, **{s["id"]: s["hint"] for s in report["scenarios"]}}
    for trial in trials:
        scenario = trial["scenario"]
        name = "clean" if scenario == "clean" else f"{scenario}[{trial['repeat']}]"
        case = ET.SubElement(
            suite,
            "testcase",
            classname=workflow,
            name=name,
            time=f"{trial['duration_ms'] / 1000:.3f}",
        )
        errors = _errors(trial)
        if errors:
            failure = ET.SubElement(
                case, "failure", message=errors[0], type="ReadinessFailure"
            )
            failure.text = "\n".join([*errors, hints[scenario]])
        if trial["events"]:
            ET.SubElement(case, "system-out").text = "\n".join(_events(trial))

    if not report["baseline"]["passed"]:
        for s in report["scenarios"]:
            for repeat in range(1, report["repeats"] + 1):
                case = ET.SubElement(
                    suite,
                    "testcase",
                    classname=workflow,
                    name=f"{s['id']}[{repeat}]",
                    time="0",
                )
                ET.SubElement(case, "skipped", message="Clean run failed.")
    suite.attrib.update(
        tests=str(len(suite)),
        failures=str(sum(not t["passed"] for t in trials)),
        errors="0",
        skipped=str(len(suite) - len(trials)),
        time=f"{sum(t['duration_ms'] for t in trials) / 1000:.3f}",
    )
    ET.indent(suite)
    return _INVALID_XML.sub("�", ET.tostring(suite, encoding="unicode")) + "\n"


_CSS = """
*{box-sizing:border-box}
:root{--ink:#102e27;--muted:#49665d;--line:#cad6cc;--lime:#c4fb68;--fail:#98391c}
body{margin:0 auto;padding:0 4% 3em;max-width:1170px;background:#f7f6ee;color:var(--ink);
font:16px/1.5 system-ui,sans-serif;overflow-wrap:anywhere;font-variant-numeric:tabular-nums}
header,.hero,.metrics{display:flex;align-items:center;justify-content:space-between;gap:1rem;flex-wrap:wrap}
header{padding:1.4rem 0}
header b{font-size:1.35rem;letter-spacing:-.05em}
header b::before{content:'✓';background:var(--ink);color:var(--lime);display:inline-grid;place-items:center;
margin-right:.45rem;width:1.9rem;height:2rem;clip-path:polygon(0 0,100% 0,100% 78%,50% 100%,0 78%)}
small,thead,.status{font:600 .8rem/1.5 ui-monospace,monospace;text-transform:uppercase;letter-spacing:.06em}
.hero{background:var(--ink);color:#fffef6;padding:clamp(1.2rem,4vw,3rem);border-radius:1.1rem}
.hero div{min-width:0;flex:1 1 60%}
h1{font-size:clamp(2rem,5vw,3.6rem);line-height:1.08;letter-spacing:-.05em;margin:.4rem 0}
.hero small{color:var(--lime)}
.hero p{margin:1rem 0 0;color:#d6e6db}
a{color:var(--ink);background:var(--lime);padding:.75rem 1rem;text-decoration:none;
border-radius:.5rem;font-weight:650}
a:hover{text-decoration:underline}
.metrics{padding:1.5rem .25rem;justify-content:start;gap:1rem 3rem;color:var(--muted)}
.metrics b{display:block;font-size:1.5rem;color:var(--ink)}
table{width:100%;text-align:left;border-collapse:collapse;table-layout:fixed}
th,td{padding:1.05rem .6rem;border-bottom:1px solid var(--line);vertical-align:top}
thead th{padding:.7rem .6rem;border-top:1px solid var(--line);color:var(--muted)}
th:first-child{width:26%}th:nth-child(2){width:19%}
.status{display:inline-block;padding:.24rem .55rem;border-radius:.35rem;background:#dcf2c6}
.fail{color:var(--fail);background:#ffe1d4}
.skip{background:#e2e6df;color:var(--muted)}
tr:target{background:#fffdf4;outline:2px solid #7a9981}
.count{display:block;color:var(--muted);font-size:.88rem;margin-top:.35rem}
summary{cursor:pointer;color:var(--muted);font-size:.92rem;padding:.25rem 0}
summary:hover{color:var(--ink)}
details[open]{padding-bottom:.5rem}
details[open] summary{font-weight:600}
pre{padding:.9rem 1rem;border-radius:.5rem;background:#e9ede3;
font:.82rem/1.7 ui-monospace,monospace;white-space:pre-wrap;margin:.25rem 0}
.error{color:var(--fail);font-weight:650;margin:0}
.hint{margin:.2rem 0 .65rem}
footer{color:var(--muted);font-size:.9rem;margin-top:1.5rem}
@media(max-width:700px){
body{font-size:15px}
thead{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}
table,tbody{display:block}tr{display:grid;grid-template-columns:1fr auto;
border-top:1px solid var(--line);padding:.8rem 0}th,td{border:none;padding:.2rem}
th:first-child{width:auto}td:nth-child(2){text-align:right}td:last-child{grid-column:1/-1;min-width:0}
.metrics{gap:1rem 1.5rem}.metrics b{font-size:1.15rem}
}
@media print{.hero,.hero small,.hero p{color:black}a{display:none}tr{break-inside:avoid}}
"""


def _details(trial):
    name = f"Trial {trial['repeat']}" if trial["scenario"] != "clean" else "Clean run"
    result = "Passed" if trial["passed"] else "Failed"
    log = "\n".join(_events(trial)) or "No events recorded."
    errors = "".join(f'<p class="error">{escape(e)}</p>' for e in _errors(trial))
    return (
        f"<details><summary>{escape(name)} · {result} · {trial['duration_ms']:,} ms"
        f" · Kills {trial['kills']:,} · Events {len(trial['events'])}</summary>"
        f"{errors}<pre>{escape(log)}</pre></details>"
    )


def render_html(report: dict) -> str:
    """Render a self-contained, script-free report with expandable trial logs."""
    baseline = report["baseline"]
    workflow = escape(report["workflow"])
    grouped = defaultdict(list)
    for trial in report["trials"]:
        grouped[trial["scenario"]].append(trial)
    rows = []
    failed = None
    for i, (label, hint, trials) in enumerate(
        [
            ("Clean run", _CLEAN_HINT, [baseline]),
            *((s["label"], s["hint"], grouped[s["id"]]) for s in report["scenarios"]),
        ]
    ):
        passed = sum(t["passed"] for t in trials)
        problem = next((t for t in trials if not t["passed"]), None)
        notes = ""
        if not trials:
            state, tag, count = "skip", "Not run", ""
            notes = "Skipped because the clean run failed."
        elif problem is not None:
            state, tag, count = "fail", "Fail", f"{passed} / {len(trials)} passed"
            if failed is None:
                failed = i
            notes = (
                f'<p class="error">{escape(_errors(problem)[0])}</p>'
                f'<p class="hint">{escape(hint)}</p>'
            )
        else:
            state, tag, count = "pass", "Pass", f"{passed} / {len(trials)} passed"
        logs = "".join(map(_details, trials))
        rows.append(
            f'<tr id="row-{i}"><th scope="row">{escape(label)}</th>'
            f'<td><span class="status {state}">{tag}</span><span class="count">{count}</span></td>'
            f"<td>{notes}{logs}</td></tr>"
        )

    if not baseline["passed"]:
        headline = "Clean run failed"
        subhead = "No faults were injected. Fix the clean run and try again."
    elif report["passed"]:
        headline = "All selected checks passed"
        subhead = "The worker met the tested conditions in every trial."
    else:
        headline = "Recovery checks failed"
        subhead = "Review the failed trials before deploying this build."

    link = f'<a href="#row-{failed}">First failure ↓</a>' if failed is not None else ""
    trials = report["trials"]
    all_runs = [baseline, *trials]
    total_time = sum(t["duration_ms"] for t in all_runs) / 1000
    trial_score = (
        f"{sum(t['passed'] for t in trials)} / {len(trials)}" if trials else "Not run"
    )
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{headline} · {workflow} · StateProof</title><style>{_CSS}</style></head>
<body><header><b>StateProof</b><small>Readiness report</small></header>
<main><section class="hero"><div><small>{workflow}</small><h1>{headline}</h1>
<p>{subhead}</p></div>{link}</section>
<div class="metrics">
<span><b>{trial_score}</b>Fault trials passed</span>
<span><b>{sum(t["kills"] for t in all_runs)}</b>Process kills</span>
<span><b>{total_time:,.3f} s</b>Total trial time</span>
</div>
<table aria-label="Readiness checks"><thead><tr><th>Scenario</th><th>Result</th>
<th>Evidence · expand a trial for its log</th></tr></thead>
<tbody>{"".join(rows)}</tbody></table>
</main><footer>The fault trial count excludes the clean run. These checks cover only the
selected scenarios and workflow.</footer></body></html>
"""
