from xml.etree import ElementTree as ET

from stateproof_kit.readiness_report import render_html, render_junit


def _trial(scenario="clean", repeat=0, passed=True):
    return {
        "scenario": scenario,
        "repeat": repeat,
        "duration_ms": 83,
        "passed": passed,
        "errors": []
        if passed
        else ["Duplicate <operation> & bad state", "Expected one"],
        "kills": int(repeat > 0),
        "events": [
            {"worker": "initial", "event": "write", "step": "notify", "count": 1},
            {"worker": "resume", "event": "done", "verified": False},
        ],
    }


def _report(clean=True, recovered=True):
    return {
        "workflow": "Publish & archive",
        "passed": clean and recovered,
        "repeats": 2,
        "baseline": _trial(passed=clean),
        "trials": [_trial("restart", 1), _trial("restart", 2, recovered)]
        if clean
        else [],
        "scenarios": [
            {
                "id": "restart",
                "label": "Restart worker",
                "hint": "Check the receipt.",
                "passed": (1 + int(recovered)) if clean else 0,
                "total": 2 if clean else 0,
            }
        ],
    }


def test_all_pass():
    report = _report()
    html = render_html(report)
    assert "All selected checks passed" in html and "First failure" not in html
    assert html.count("<details>") == 3
    assert "2 / 2" in html and "<b>2</b>Process kills" in html
    assert "<table" in html and "<script" not in html and "https:" not in html
    xml = ET.fromstring(render_junit(report))
    assert xml.attrib["tests"] == "3" and xml.attrib["time"] == "0.249"
    assert xml.attrib["failures"] == "0" and xml.attrib["skipped"] == "0"
    assert [c.attrib["name"] for c in xml] == ["clean", "restart[1]", "restart[2]"]


def test_partial_failure():
    report = _report(recovered=False)
    html = render_html(report)
    assert 'href="#row-1"' in html and "1 / 2" in html
    assert "Check the receipt." in html
    assert "Duplicate &lt;operation&gt; &amp; bad state" in html
    assert "Expected one" in html and "notify" in html and "verified=False" in html
    xml = ET.fromstring(render_junit(report))
    assert xml.attrib["failures"] == "1"
    failure = xml[2].find("failure")
    assert failure.attrib["message"] == report["trials"][1]["errors"][0]
    assert "Check the receipt." in failure.text
    assert "resume" in xml[2].findtext("system-out")


def test_failed_baseline_marks_skips():
    report = _report(clean=False)
    report["baseline"]["events"] = []
    html = render_html(report)
    assert 'href="#row-0"' in html and "Not run" in html
    assert "Clean run failed" in html and "No events recorded." in html
    assert "0 / 0" not in html
    xml = ET.fromstring(render_junit(report))
    assert xml.attrib["failures"] == "1"
    assert xml.attrib["tests"] == "3" and xml.attrib["skipped"] == "2"
    assert len(xml.findall("./testcase/skipped")) == 2


def test_untrusted_text_escaped():
    report = _report(recovered=False)
    value = '</pre><script>alert("x")</script>'
    report["workflow"] = value
    report["scenarios"][0].update(label=value, hint=value)
    report["trials"][0]["events"][0].update(event=value, step=value)
    report["trials"][1]["errors"] = [value + "\x1b"]
    html = render_html(report)
    assert "<script>" not in html and "&lt;script&gt;" in html
    xml = ET.fromstring(render_junit(report))
    assert xml[0].attrib["classname"] == value
    assert value in xml[1].findtext("system-out")
    assert xml[2].find("failure").attrib["message"] == value + "�"
