"""Stage the public site, generating the two example reports with the shipped runner."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]


def example(site: Path, *, deduplicate: bool):
    name = "deduplicated" if deduplicate else "duplicate"
    with TemporaryDirectory() as directory:
        project = Path(directory)
        shutil.copyfile(ROOT / "examples/offline/agent.py", project / "agent.py")
        command = [sys.executable, site / "stateproof.pyz", "watch", "--auto", "--ci"]
        if deduplicate:
            command += ["--dedupe-header", "Idempotency-Key"]
        result = subprocess.run(
            [*command, "--", sys.executable, "agent.py"],
            cwd=project,
            timeout=60,
            check=False,
        )
        report = project / "stateproof-report"
        data = json.loads((report / "report.json").read_text())
        (trial,) = data["trials"]
        events = [e["event"] for e in trial["events"]]
        if not (
            result.returncode == (0 if deduplicate else 1)
            and data["passed"] is deduplicate
            and data["baseline"]["passed"]
            and sum(e["event"] == "committed" for e in data["baseline"]["events"]) == 1
            and trial["kills"] == 1
            and events.count("committed") == (1 if deduplicate else 2)
            and events.count("receipt reused") == int(deduplicate)
            and events[-1] == "exited successfully"
        ):
            raise RuntimeError(f"Unexpected {name} example outcome")
        dest = site / "reports" / name
        dest.mkdir(parents=True)
        shutil.copyfile(report / "index.html", dest / "index.html")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path, help="New output directory")
    site = parser.parse_args().out.resolve()
    shutil.copytree(ROOT / "web/home", site)
    (site / "libredesk").mkdir()
    shutil.copyfile(ROOT / "docs/libredesk.html", site / "libredesk/index.html")
    shutil.copy(ROOT / "docs/libredesk-preview.png", site)
    subprocess.run(
        [sys.executable, ROOT / "scripts/build_quickstart.py", site / "stateproof.pyz"],
        check=True,
    )
    example(site, deduplicate=False)
    example(site, deduplicate=True)


if __name__ == "__main__":
    main()
