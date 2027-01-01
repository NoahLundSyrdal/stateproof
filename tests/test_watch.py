import json
import os
import shlex
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from stateproof_kit.cli import main

pytestmark = pytest.mark.skipif(os.name != "posix", reason="local process supervision")

# Ordinary programs, with no test hooks or StateProof imports.
JOB = """from pathlib import Path
import sys, time
assert sys.argv[1:] == ["--user", "private argument"]
Path("receipt").write_text(Path("order").read_text())
time.sleep(0.25)
Path("summary").write_text("complete")
"""

APPEND = """from pathlib import Path
import time
with open("receipt", "a") as f:
    f.write(Path("order").read_text())
time.sleep(0.25)
Path("summary").write_text("complete")
"""


@pytest.fixture
def watch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("order").write_text("private order data")

    def run(source, *options):
        Path("agent.py").write_text(source)
        return main(
            [
                "watch",
                *options,
                "--",
                sys.executable,
                "agent.py",
                "--user",
                "private argument",
            ]
        )

    return run


def test_watch_original_command_and_files_unchanged(watch):
    Path("receipt").write_text("previous version")
    assert watch(JOB) == 0
    assert Path("receipt").read_text() == "previous version"
    assert Path("agent.py").read_text() == JOB
    assert not Path("summary").exists()


def test_duplicate_append_fails_despite_successful_exit(watch):
    assert watch(APPEND, "--after", "receipt", "--ci") == 1
    reports = Path("stateproof-report")
    result = json.loads((reports / "report.json").read_text())
    assert result["baseline"]["passed"] and not result["passed"]
    assert result["trials"][0]["kills"] == 1
    assert "Duplicate output" in result["trials"][0]["errors"][0]
    assert ET.parse(reports / "junit.xml").findall(".//failure")
    for name in ("report.json", "junit.xml", "index.html"):
        text = (reports / name).read_text()
        assert "private order data" not in text
        assert "private argument" not in text
    assert not Path("receipt").exists()


def test_resume_can_use_existing_checkpoint(watch):
    Path("finish job.py").write_text("""from pathlib import Path
assert Path("receipt").read_text() == Path("order").read_text()
assert not Path("summary").exists()
Path("summary").write_text("complete")
""")
    resume = shlex.join([sys.executable, "finish job.py"])
    assert watch(APPEND, "--after", "receipt", "--resume", resume) == 0


def test_expect_limits_comparison_but_requires_every_named_output(watch):
    noisy = JOB + 'Path("log").write_text(str(time.time_ns()))\n'
    assert watch(noisy, "--expect", "receipt", "--expect", "summary") == 0
    assert watch(noisy, "--expect", "receipt", "--expect", "absent") == 1


@pytest.mark.parametrize("expected", [0, 1])
def test_verifier_can_judge_variable_outputs(watch, expected):
    source = JOB + 'Path("log").write_text(str(time.time_ns()))\n'
    Path("verify.py").write_text(f"""from pathlib import Path
assert Path("summary").read_text() == "complete"
raise SystemExit({expected})
""")
    verify = shlex.join([sys.executable, "verify.py"])
    assert watch(source, "--verify", verify) == expected


@pytest.mark.parametrize(
    "source,options",
    [
        ("pass", ()),
        ("raise SystemExit(3)", ()),
        (JOB, ("--after", "order")),  # Present from the start, never changed.
        ("import time; time.sleep(10)", ("--timeout", "0.1")),
    ],
)
def test_no_false_pass_without_a_control_output_and_kill(watch, source, options):
    assert watch(source, *options) == 1


def test_missing_command_is_setup_error():
    with pytest.raises(SystemExit) as error:
        main(["watch", "--"])
    assert error.value.code == 2


def test_stdout_requires_an_explicit_nonempty_result(watch):
    job = "import time; time.sleep(0.18); print('order processed')"
    assert watch(job) == 1
    assert watch(job, "--stdout") == 0
    assert watch("pass", "--stdout") == 1
    assert (
        watch("import time; time.sleep(0.18); print(time.time_ns())", "--stdout") == 1
    )


def test_watch_limits_environment_and_preserves_local_links(watch, monkeypatch):
    monkeypatch.setenv("SP_TEST", "allowed")
    monkeypatch.setenv("SP_OTHER", "hidden")
    Path(".env").write_text("SECRET=ignored")
    Path("alias").symlink_to("order")
    assert (
        watch(
            """import os, time
from pathlib import Path
assert os.getenv("SP_TEST") == "allowed"
assert "SP_OTHER" not in os.environ and not Path(".env").exists()
Path("record").write_text(Path("alias").read_text())
time.sleep(0.2)
""",
            "--env",
            "SP_TEST",
        )
        == 0
    )


def test_watch_declines_external_links(watch):
    Path("link").symlink_to("../other-project")
    with pytest.raises(SystemExit) as exc:
        watch(JOB)
    assert exc.value.code == 2
