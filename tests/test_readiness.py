import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from stateproof_kit.cli import main
from stateproof_kit.readiness import DEFAULT, STARTER
from stateproof_kit.readiness_run import CASES

pytestmark = pytest.mark.skipif(os.name != "posix", reason="local process supervision")
ROOT = Path(__file__).resolve().parents[1]


def invoke(tmp_path, monkeypatch, source, *opts):
    monkeypatch.chdir(tmp_path)
    Path("stateproof.json").write_text(json.dumps(DEFAULT))
    Path("agent.py").write_text(source)
    rc = main(
        [
            "test",
            *opts,
            "--out",
            "result.json",
            "--html",
            "report.html",
            "--junit",
            "ci.xml",
            "--",
            sys.executable,
            "agent.py",
        ]
    )
    result = json.loads(Path("result.json").read_text())
    assert (rc == 0) == result["passed"]
    assert bool(ET.parse("ci.xml").findall(".//failure")) == (rc == 1)
    for name in ("result.json", "ci.xml", "report.html"):
        content = Path(name).read_text()
        assert "grant-" not in content and "Preserve routing label" not in content
        assert DEFAULT["prompt"] not in content
    return result


def test_ready_worker(tmp_path, monkeypatch):
    report = invoke(tmp_path, monkeypatch, STARTER)
    assert report["passed"]
    assert set(CASES) == {r["scenario"] for r in report["trials"]}
    assert sum(t["kills"] for t in report["trials"]) == 4
    logs = {t["scenario"]: t["events"] for t in report["trials"]}
    assert {e["worker"] for e in logs["concurrent"] if e["event"] == "finish"} == {
        "resume-a",
        "resume-b",
    }
    for case, event in (
        ("partial", "tool unavailable"),
        ("rate", "rate limited"),
        ("context", "history shortened"),
        ("timeout", "reply withheld"),
        ("file", "mid-write"),
    ):
        assert any(e["event"] == event for e in logs[case])
    assert len([e for e in logs["timeout"] if e["event"] == "reused"]) == 1


@pytest.mark.parametrize(
    "case,old,new,evidence",
    [
        ("crash", 'key=tools.job + "/" + step', "key=None", "Duplicate operation"),
        ("timeout", 'key=tools.job + "/" + step', "key=None", "Duplicate operation"),
        ("concurrent", 'key=tools.job + "/" + step', "key=None", "Duplicate operation"),
        ("rate", "time.sleep(error.retry_after)", "pass", "Retry-After"),
        (
            "context",
            'instruction=saved["instruction"]',
            'instruction=checkpoint["history"][0]["content"]',
            "instruction lost",
        ),
        (
            "approval",
            'approval=saved["approval"]',
            'approval=saved["approval"] if tools.phase == "start" else None',
            "approval",
        ),
        ("partial", "time.sleep(error.retry_after)", "return None", "reported success"),
        ("file", "atomic=True", "atomic=False", "torn"),
    ],
)
def test_fault_catches_defect(tmp_path, monkeypatch, case, old, new, evidence):
    report = invoke(
        tmp_path, monkeypatch, STARTER.replace(old, new), "--scenario", case
    )
    assert report["baseline"]["passed"]
    assert not report["passed"]
    assert evidence in " ".join(report["trials"][0]["errors"])


def test_unconnected_and_custom_check(tmp_path, monkeypatch):
    report = invoke(tmp_path, monkeypatch, 'print("success")')
    assert not report["passed"] and not report["trials"]
    assert len(ET.parse("ci.xml").findall(".//skipped")) == 8
    Path("verify.py").write_text("raise SystemExit(1)")
    r = invoke(
        tmp_path, monkeypatch, STARTER, "--scenario", "rate", "--verify", "verify.py"
    )
    assert "Custom verification failed." in r["baseline"]["errors"]


def test_no_false_coverage(tmp_path, monkeypatch):
    src = STARTER.replace(
        'write_file("release.txt",', 'Path("release.txt").write_text('
    ).replace(", atomic=True", "")
    result = invoke(tmp_path, monkeypatch, src, "--scenario", "file")
    assert result["baseline"]["passed"] and not result["passed"]
    assert "Required fault did not trigger." in result["trials"][0]["errors"]


def test_scaffold_and_validation(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    with pytest.raises(SystemExit):
        main(["init"])
    assert (
        main(
            [
                "test",
                "--scenario",
                "partial",
                "--repeats",
                "2",
                "--",
                "stateproof_worker.py",
            ]
        )
        == 0
    )
    for opts in (
        ["--repeats", "0"],
        ["--out", "stateproof_worker.py"],
        ["--html", "stateproof.json"],
        ["--timeout", "nan"],
    ):
        with pytest.raises(SystemExit):
            main(["test", *opts, "--", "stateproof_worker.py"])
    Path("stateproof.json").write_text(
        json.dumps(DEFAULT | {"file": {"path": "../file", "content": "xx"}})
    )
    with pytest.raises(SystemExit):
        main(["test", "--", "stateproof_worker.py"])


def test_standalone_archive(tmp_path):
    exe = [sys.executable, str(tmp_path / "ready.pyz")]
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_quickstart.py"), exe[1]],
        check=True,
        cwd=tmp_path,
    )
    subprocess.run([*exe, "init"], check=True, cwd=tmp_path)
    subprocess.run(
        [*exe, "test", "--scenario", "crash", "--", "stateproof_worker.py"],
        check=True,
        cwd=tmp_path,
    )


def test_project_mode_and_ci(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    app = Path("agent.py")
    source = """def run_agent(*, history, perform, write_file, job, phase):
    assert "staging" in history[-1]["content"]
    perform("publish", "staging/42")
    perform("notify", "qa/42")
    write_file("release.txt", "Release 42 published to staging. QA notified.\\n")
    return True
"""
    app.write_text(source)
    assert main(["init"]) == 0
    assert app.read_text() == source
    assert main(["test", "--scenario", "partial"]) == 0
    assert "Example only" in capsys.readouterr().out
    worker = Path("stateproof_worker.py")
    worker.write_text("# extra comment\n" + worker.read_text())
    for argv in (
        ["test", "--ci"],
        ["test", "--ci", "--", sys.executable, str(worker)],
        ["check", "--demo", "--ci"],
    ):
        with pytest.raises(SystemExit) as exc:
            main(argv)
        assert exc.value.code == 2
    assert not Path("stateproof-report").exists()
    worker.write_text(
        "from agent import run_agent\n"
        + STARTER[STARTER.index("import json") : STARTER.index("def run_agent")]
        + STARTER[STARTER.index("tools = Client()") :]
    )
    assert main(["test", "--ci", "--scenario", "crash"]) == 0
    folder = Path("stateproof-report")
    assert {p.name for p in folder.iterdir()} == {
        "index.html",
        "report.json",
        "junit.xml",
    }
    assert json.loads((folder / "report.json").read_text())["passed"]
    app.write_text(source.replace("return True", "return False"))
    assert main(["test", "--ci", "--scenario", "crash"]) == 1
    assert not json.loads((folder / "report.json").read_text())["passed"]
    assert (
        main(["test", "--ci", "--scenario", "crash", "--", sys.executable, str(worker)])
        == 1
    )


def test_single_effect_project(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    spec = {
        "name": "Invite",
        "prompt": "Invite Ada",
        "steps": [{"name": "invite", "value": "Ada"}],
        "checks": ["rate", "timeout"],
    }
    Path("stateproof.json").write_text(json.dumps(spec))
    Path("stateproof_worker.py").write_text("""import time
from stateproof_kit.readiness import Client, ToolError
c=Client()
task=c.task()
c.checkpoint()
for i in range(2):
    try:
        c.apply("invite",task["prompt"].split()[-1],key=c.job,approval=task["approval"],instruction=task["instruction"])
        break
    except ToolError as exc:
        time.sleep(exc.retry_after)
c.finish(True)
""")
    assert main(["test", "--ci"]) == 0
    report = json.loads(Path("stateproof-report/report.json").read_text())
    assert [r["scenario"] for r in report["trials"]] == spec["checks"]
    for bad in ([], ["file"], ["crash"], ["unsupported"], ["rate", "rate"], "timeout"):
        Path("stateproof.json").write_text(json.dumps(spec | {"checks": bad}))
        with pytest.raises(SystemExit):
            main(["test"])
