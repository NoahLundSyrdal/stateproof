import json
import os
import sys

import pytest

from stateproof_kit.cli import main

pytestmark = pytest.mark.skipif(os.name != "posix", reason="requires SIGKILL")


def test_offline_demo_checks_ledger(tmp_path, capsys):
    path = tmp_path / "nested" / "out.json"
    assert main(["test", "--demo", "--out", str(path)]) == 0
    report = json.loads(path.read_text())
    assert capsys.readouterr().out.count("Seed ") == 5
    assert report["passed"] and report["baseline"]["passed"]
    assert report["summary"]["recovered"] == report["summary"]["killed"] == 5
    assert {row["seed"] for row in report["trials"]} == set(range(3, 8))
    for row in report["trials"]:
        assert row["checks"] == 2
        assert row["killed"]
        assert any(
            e["phase"] == "resume" and e["action"] == "check" for e in row["events"]
        )
        assert any(e.get("linked") for e in row["events"])


def test_scaffold_does_not_overwrite(tmp_path):
    path = tmp_path / "agent.py"
    assert main(["test", "--init", str(path)]) == 0
    with pytest.raises(SystemExit):
        main(["test", "--init", str(path)])
    assert main(["test", str(path), "--trials", "1"]) == 0


def test_executable_args_are_forwarded_without_shell(tmp_path):
    path = tmp_path / "worker"
    path.write_text("""#!/bin/sh
test "$1" = '--flag' && test "$2" = 'a b' || exit 3
exec "$3" -c 'from stateproof_kit.desk import DeskClient
d=DeskClient()
if not d.status()["ticket"]: d.ticket()
if not d.status()["email"]: d.email()'
""")
    path.chmod(0o700)
    assert (
        main(
            ["test", str(path), "--trials", "1", "--", "--flag", "a b", sys.executable]
        )
        == 0
    )


def test_cwd_shared_only_within_trial_and_deduplication(tmp_path):
    worker = tmp_path / "worker.py"
    report = tmp_path / "output.json"
    worker.write_text("""import os
from pathlib import Path
from stateproof_kit.desk import DeskClient
p=Path("session")
if os.environ["STATEPROOF_PHASE"]=="start":
    assert not p.exists()
    p.write_text(os.environ["STATEPROOF_JOB"])
else:
    assert p.read_text()==os.environ["STATEPROOF_JOB"]
assert os.environ["STATEPROOF_PROMPT"]
d=DeskClient()
d.ticket("sensitive test string")
d.email()
""")
    args = ["test", str(worker), "--out", str(report), "--seed", "5", "--trials", "1"]
    assert main(args) == 1
    assert "sensitive test string" not in report.read_text()
    row = json.loads(report.read_text())["trials"][0]
    assert row["counts"] == {"ticket": 2, "email": 2}
    assert row["duplicates"] == 2
    assert main([*args, "--dedupe"]) == 0
    row = json.loads(report.read_text())["trials"][0]
    assert row["counts"] == {"ticket": 1, "email": 1}
    assert sum(e["action"] == "reused" for e in row["events"]) == 2
    assert not (tmp_path / "session").exists()


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ("print('DO-NOT-PRINT-THIS-WORKER-OUTPUT')", "No service calls"),
        ("raise SystemExit(4)", "exited with code 4"),
        ("import time; time.sleep(4)", "timed out"),
    ],
)
def test_bad_baseline_fails_fast(tmp_path, script, message, capfd):
    path = tmp_path / "broken.py"
    path.write_text(script)
    report = tmp_path / "out.json"
    assert main(["test", str(path), "--timeout", "1", "--out", str(report)]) == 1
    record = json.loads(report.read_text())
    assert not record["passed"] and not record["trials"]
    assert message in record["baseline"]["error"]
    assert "DO-NOT-PRINT-THIS-WORKER-OUTPUT" not in capfd.readouterr().out


def test_resume_error_overrides_completed_effects(tmp_path):
    script = tmp_path / "failure.py"
    script.write_text("""import os
from stateproof_kit.desk import DeskClient
if os.environ["STATEPROOF_PHASE"]=="resume": raise SystemExit(2)
d=DeskClient()
d.ticket()
d.email()
""")
    path = tmp_path / "report.json"
    assert (
        main(["test", str(script), "--trials", "1", "--seed", "5", "--out", str(path)])
        == 1
    )
    row = json.loads(path.read_text())["trials"][0]
    assert row["counts"] == {"ticket": 1, "email": 1}
    assert "resume exited" in row["error"] and not row["passed"]


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--demo", "--trials", "0"],
        ["--demo", "--timeout", "nan"],
        ["--demo", "agent"],
        ["--demo", "--", "bad"],
    ],
)
def test_invalid_options(args):
    with pytest.raises(SystemExit) as exc:
        main(["test", *args])
    assert exc.value.code == 2


def test_quickstart_compares_receipts(capsys):
    assert main(["quickstart"]) == 0
    output = capsys.readouterr().out
    assert "2 emails. Duplicate detected." in output
    assert "1 email. Original receipt reused." in output
    ids = [line.split()[-1] for line in output.splitlines() if "   E-" in line]
    assert len(ids) == 4 and ids[0] != ids[1] and ids[2] == ids[3]
