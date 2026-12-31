"""Exercise the composite action locally without a GitHub token or network calls."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml


ROOT = Path(__file__).resolve().parents[1]
ACTION = yaml.safe_load((ROOT / "action.yml").read_text())


def run_step(index, adapter, tmp_path):
    env = {
        **os.environ,
        "PATH": str(Path(sys.executable).parent) + os.pathsep + os.environ["PATH"],
        "ADAPTER": adapter,
        "GITHUB_ACTION_PATH": str(ROOT),
        "GITHUB_OUTPUT": str(tmp_path / "outputs"),
        "GITHUB_STEP_SUMMARY": str(tmp_path / "summary"),
        "RUNNER_TEMP": str(tmp_path),
        "PYTHONPATH": str(tmp_path),
        "PIP_NO_INDEX": "1",
    }
    step = ACTION["runs"]["steps"][index]
    assert step["env"]["ADAPTER"] == "${{ inputs.adapter }}"
    assert "${{" not in step["run"]
    return subprocess.run(
        ["bash", "-c", step["run"]], cwd=tmp_path, env=env, timeout=60,
        capture_output=True, text=True,
    )


@pytest.mark.parametrize("adapter", ["", "all", "--help", "two names", "$(touch injected)"])
def test_reject_invalid_adapter_before_install(adapter, tmp_path):
    result = run_step(0, adapter, tmp_path)
    assert result.returncode == 2
    assert "Select a single adapter" in result.stdout
    assert not (tmp_path / "injected").exists()


def test_unscored_custom_adapter_fails_without_exposing_evidence(tmp_path):
    # An entry point on the import path simulates a downstream package installation.
    dist = tmp_path / "sample-1.dist-info"
    dist.mkdir()
    (dist / "METADATA").write_text("Name: sample\nVersion: 1\n")
    (dist / "entry_points.txt").write_text("[stateproof.adapters]\nsample = sample:Adapter\n")
    (tmp_path / "sample.py").write_text(
        "class Adapter:\n"
        "    name = 'sample'\n"
        "    version = '1'\n"
        "    def unsupported(self, context):\n"
        "        raise NotImplementedError('private details')\n"
        "    run_s1 = run_s2 = run_s3 = run_s4 = run_s5 = unsupported\n"
    )
    result = run_step(1, "sample", tmp_path)
    assert result.returncode == 1, result.stderr
    output = (tmp_path / "outputs").read_text().strip()
    report = Path(output.removeprefix("report-dir="))
    rows = json.loads((report / "matrix.json").read_text())["results"]
    assert len(rows) == 5 and all("NOT RUN" in row["error"] for row in rows)
    summary = (tmp_path / "summary").read_text()
    assert summary.count("ERROR") == 5 and "private details" not in summary
