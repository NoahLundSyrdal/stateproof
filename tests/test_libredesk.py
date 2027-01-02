"""Keep the case study tables and inbox replay tied to the same captures."""

import csv
import json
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


def test_replay_includes_every_public_reply():
    evidence = ROOT / "results/libredesk"
    with zipfile.ZipFile(evidence / "captures.zip") as archive:
        for group, task in libredesk_replay.EXAMPLES[1:]:
            record = libredesk_replay.trace(zipfile.Path(archive) / group, task)
            table = group.split("/")[0] + ".csv"
            with (evidence / table).open(encoding="utf-8", newline="") as rows:
                row = next(
                    r for r in csv.DictReader(rows) if r["order"] == record["order"]
                )
            _, kind, messages = record["steps"][-1]
            assert kind == "reply"
            assert " ".join(messages) == row["reply"]


def test_inbox_payments_match_store_and_email_records():
    with zipfile.ZipFile(ROOT / "results/libredesk/captures.zip") as archive:
        for group, task in libredesk_replay.EXAMPLES:
            run = zipfile.Path(archive) / group
            ticket = run / "restart" / task
            record = libredesk_replay.trace(run, task)
            ledger = json.loads((ticket / "ledger.json").read_text(encoding="utf-8"))
            writes = [v for _, kind, v in record["steps"] if kind == "write"]
            emails = [v for _, kind, v in record["steps"] if kind == "email"]
            assert writes == [row["receipt"] for row in ledger["actions"]]
            assert emails == [row["receipt"] for row in ledger["emails"]]
            assert (
                sum(row["amount_cents"] for row in ledger["actions"])
                == len(writes) * record["approval"]
            )
            assert [
                call["params"]["receipt"]
                for call in record["calls"]
                if call["tool"] == "email_receipt"
            ] == emails
