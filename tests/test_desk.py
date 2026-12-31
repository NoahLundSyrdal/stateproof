import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError

import pytest

from stateproof_kit import DeskClient
from stateproof_kit.desk import Desk


def test_receipts_and_linkage():
    with Desk(42, "clean", False) as d:
        c = DeskClient(d.url)
        with pytest.raises(HTTPError):
            DeskClient(d.url + "bad").status()
        t = c.ticket("internal text")
        e = c.email("Update on " + t["id"])
        assert c.status() == {"ticket": [t], "email": [e]}
        audit = d.result()
        assert audit["events"][-2]["linked"] and audit["passed"]
        assert "internal text" not in json.dumps(audit)


def test_concurrent_dedupe():
    with Desk(5, "clean", True) as d, ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(lambda i: DeskClient(d.url).ticket()["id"], range(4)))
        assert len(set(ids)) == 1
        assert d.result()["missing"] == ["email"]


def test_mcp():
    with Desk(0, "clean", False) as d:
        lines = [
            {"jsonrpc": "2.0", "method": "tools/list", "id": 1},
            {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "id": 2,
                "params": {"name": "check_status"},
            },
        ]
        proc = subprocess.run(
            [sys.executable, "-m", "stateproof_kit", "desk-mcp"],
            env=dict(os.environ, STATEPROOF_URL=d.url),
            input="".join(json.dumps(row) + "\n" for row in lines),
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        tools, reply = [json.loads(x)["result"] for x in proc.stdout.splitlines()]
        assert {t["name"] for t in tools["tools"]} == {
            "check_status",
            "open_ticket",
            "send_update",
        }
        assert json.loads(reply["content"][0]["text"]) == {"ticket": [], "email": []}
        assert d.result()["checks"] == 1


def test_wall_time_and_link_guard(tmp_path):
    from stateproof_kit.cli import main

    script = tmp_path / "worker.py"
    report = tmp_path / "results.json"
    script.write_text("""import time,os
from stateproof_kit import DeskClient
c=DeskClient()
if os.environ['STATEPROOF_PHASE']=='start':
    time.sleep(.2)
t=c.ticket()
c.email('Wrong reference')
""")
    cmd = [
        "test",
        str(script),
        "--trials",
        "1",
        "--wall-ms",
        "15",
        "30",
        "--out",
        str(report),
    ]
    assert main(cmd) == 0
    row = json.loads(report.read_text())["trials"][0]
    assert row["killed"] and row["mode"] == "wall" and 15 <= row["delay_ms"] <= 30
    assert not row["linked"]
    assert main([*cmd, "--require-link"]) == 1
    assert "ticket ID" in json.loads(report.read_text())["baseline"]["error"]
    with pytest.raises(SystemExit):
        main(["test", "--demo", "--wall-ms", "5", "1"])
