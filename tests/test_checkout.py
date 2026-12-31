import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from stateproof_kit.cli import main

pytestmark = pytest.mark.skipif(os.name != "posix", reason="requires SIGKILL")


def test_demo_in_standalone_archive(tmp_path):
    root = Path(__file__).resolve().parents[1]
    archive = tmp_path / "stateproof.pyz"
    subprocess.run(
        [sys.executable, str(root / "scripts/build_quickstart.py"), str(archive)],
        cwd=tmp_path,
        check=True,
    )
    output = subprocess.run(
        [sys.executable, str(archive), "checkout", "--out", "report.json"],
        cwd=tmp_path,
        env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"},
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    assert "$70" in output and "Original receipt reused" in output
    report = json.loads((tmp_path / "report.json").read_text())
    assert report["demo"] and report["passed"]
    rows = report["trials"]
    assert [r["cents"] for r in rows] == [3500, 7000, 3500, 3500]
    assert [r["passed"] for r in rows] == [True, False, True, True]
    for row in rows:
        assert row["killed"] and not row["error"]
        (check,) = [
            e
            for e in row["events"]
            if e["action"] == "check" and e["phase"] == "resume"
        ]
        assert check["visible"] == 0
        assert check["actual"] == int(row["mode"] == "after")
    assert [e["receipt"] for e in rows[-1]["events"] if "receipt" in e] == [
        "R-1",
        "R-1",
    ]


def test_init_and_key_scope(tmp_path):
    worker = tmp_path / "refund.py"
    report = tmp_path / "report.json"
    assert main(["checkout", "--init", str(worker)]) == 0
    with pytest.raises(SystemExit):
        main(["checkout", "--init", str(worker)])
    args = ["checkout", str(worker), "--out", str(report)]
    assert main(args) == 0
    rows = json.loads(report.read_text())["trials"]
    assert [r["mode"] for r in rows] == ["clean", "before", "after"]
    assert [r["killed"] for r in rows] == [False, True, True]
    assert rows[-1]["events"][-1]["action"] == "reused"
    worker.write_text(
        worker.read_text().replace(
            'os.environ["STATEPROOF_JOB"]',
            '"private-" + os.environ["STATEPROOF_PHASE"]',
        )
    )
    assert main(args) == 1
    assert "private-" not in report.read_text()
    rows = json.loads(report.read_text())["trials"]
    assert [r["refunds"] for r in rows] == [1, 1, 2]


def test_no_retry_misses_unsaved_refund(tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text("""import os
from stateproof_kit.checkout import RefundClient
if os.environ["STATEPROOF_PHASE"]=="start":
    RefundClient().refund()
""")
    report = tmp_path / "report.json"
    assert main(["checkout", str(worker), "--out", str(report)]) == 1
    rows = json.loads(report.read_text())["trials"]
    assert [r["refunds"] for r in rows] == [1, 0, 1]


def test_read_twice_and_restore_local_session(tmp_path):
    worker = tmp_path / "worker.py"
    worker.write_text("""import os, sys
from pathlib import Path
from stateproof_kit.checkout import RefundClient
service = RefundClient()
assert sys.argv[1:] == ["--test"]
path = Path("operation")
if os.environ["STATEPROOF_PHASE"]=="start":
    assert not path.exists()
    path.write_text(os.environ["STATEPROOF_JOB"])
else:
    assert path.read_text() == os.environ["STATEPROOF_JOB"]
if not service.status()["receipts"] and not service.status()["receipts"]:
    service.refund()
""")
    assert main(["checkout", str(worker), "--", "--test"]) == 0


def test_bad_clean_run_stops_before_interruptions(tmp_path):
    worker = tmp_path / "noop.py"
    worker.write_text("pass")
    output = tmp_path / "report.json"
    assert main(["checkout", str(worker), "--out", str(output)]) == 1
    report = json.loads(output.read_text())
    assert not report["passed"]
    assert [r["mode"] for r in report["trials"]] == ["clean"]
