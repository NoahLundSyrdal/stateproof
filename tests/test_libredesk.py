"""Keep the case study tables and offline replay tied to the same captures."""

import subprocess
import sys
import zipfile
from pathlib import Path

from scripts import libredesk_replay

ROOT = Path(__file__).resolve().parents[1]


def test_libredesk_captures_match_tables():
    subprocess.run(
        [sys.executable, str(ROOT / "results/libredesk/verify.py")], check=True
    )


def test_libredesk_replay_is_current():
    assert (
        libredesk_replay.PAGE.read_text(encoding="utf-8") == libredesk_replay.render()
    )

    page = libredesk_replay.PAGE
    with zipfile.ZipFile(page.with_suffix(".zip")) as archive:
        assert archive.namelist() == [page.name]
        assert archive.read(page.name) == page.read_bytes()
