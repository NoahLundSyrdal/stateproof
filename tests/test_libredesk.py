"""Keep the case study tables and offline replay tied to the same captures."""

import subprocess
import sys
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
