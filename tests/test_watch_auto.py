"""Unmodified HTTP clients pointed at synthetic, unresolvable hosts."""

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from stateproof_kit.cli import main

pytestmark = pytest.mark.skipif(
    sys.platform not in ("linux", "darwin"), reason="requires offline supervision"
)

DEDUPE = ("--dedupe-header", "Idempotency-Key")
READ = """from urllib.request import Request, urlopen
with urlopen("https://inventory.invalid/private-stock?ref=private-query", timeout=5) as r:
    assert r.status == 200
"""

WRITE = """from pathlib import Path
from urllib.request import Request, urlopen
if Path("attempt").exists():
    assert not Path("received").exists()
Path("attempt").touch()
job = Request("https://shop.invalid/private-order", data=b"private-body",
              headers={"Idempotency-Key": "private-key", "X-Test": "private-header"})
with urlopen(job, timeout=5) as r:
    assert r.status == 200
Path("received").touch()
"""


@pytest.fixture
def run_auto(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def run(source, *options, node=False):
        name = "agent.mjs" if node else "agent.py"
        Path(name).write_text(source)
        runtime = "node" if node else sys.executable
        rc = main(["watch", "--auto", "--ci", *options, "--", runtime, name])
        assert Path(name).read_text() == source
        assert not Path("attempt").exists()
        assert not Path("received").exists()
        report = json.loads(Path("stateproof-report/report.json").read_text())
        assert report["passed"] == (rc == 0)
        return rc, report

    return run


def test_auto_observes_reads_and_repeated_write_without_leaking_values(
    run_auto, capsys
):
    rc, report = run_auto(READ + WRITE)
    assert rc == 1 and report["baseline"]["passed"]
    assert report["trials"][0]["kills"] == 1
    captured = capsys.readouterr()
    console = captured.out + captured.err
    reports = Path("stateproof-report")
    for text in (console, (reports / "report.json").read_text()):
        for label in ("GET", "inventory.invalid", "POST", "shop.invalid"):
            assert label in text
    for text in [console] + [
        (reports / name).read_text()
        for name in ("index.html", "junit.xml", "report.json")
    ]:
        assert "private-" not in text


def test_auto_read_only_cannot_pass_recovery(run_auto, capsys):
    rc, report = run_auto(READ)
    assert rc == 1 and not report["trials"]
    assert report["baseline"]["kills"] == 0
    assert "inventory.invalid" in capsys.readouterr().out


def test_auto_distinguishes_dynamic_origins_with_the_same_key(run_auto):
    rc, report = run_auto(
        """from urllib.request import Request, urlopen
for service in ("booking", "billing"):
    req = Request(f"https://{service}.invalid/jobs", data=b"task",
                  headers={"Idempotency-Key": "job-1"})
    with urlopen(req, timeout=5) as r:
        assert r.status == 200
""",
        *DEDUPE,
        "--crash-on",
        "2",
    )
    assert rc == 0 and report["trials"][0]["kills"] == 1
    assert (
        sum(e["event"] == "receipt reused" for e in report["trials"][0]["events"]) == 2
    )


def test_auto_custom_read_and_write_responses(run_auto):
    rules = {
        "POST https://inventory.invalid/v1/find": {
            "effect": False,
            "json": {"ok": True},
        },
        "POST https://shop.invalid/orders": {
            "status": 201,
            "json": {"id": "42"},
            "idempotency_header": "Idempotency-Key",
        },
    }
    Path("responses.json").write_text(json.dumps(rules))
    rc, report = run_auto(
        """import json
from urllib.request import Request, urlopen
with urlopen("https://inventory.invalid/v1/find", data=b"lookup", timeout=5) as r:
    assert json.load(r) == {"ok": True}
req = Request("https://shop.invalid/orders", data=b"item",
              headers={"Idempotency-Key": "order-42"})
with urlopen(req, timeout=5) as r:
    assert r.status == 201 and json.load(r) == {"id": "42"}
""",
        "--responses",
        "responses.json",
    )
    assert rc == 0
    commits = [e for e in report["baseline"]["events"] if e["event"] == "committed"]
    assert len(commits) == 1 and "shop.invalid" in commits[0]["step"]


@pytest.mark.parametrize(
    ("library", "source"),
    [
        (
            "requests",
            """import requests
r = requests.post(url, json=body, headers=headers, timeout=5)
r.raise_for_status()
""",
        ),
        (
            "httpx",
            """import httpx
with httpx.Client() as client:
    r = client.post(url, json=body, headers=headers)
    r.raise_for_status()
""",
        ),
        (
            "httpx",
            """import asyncio, httpx
async def send():
    async with httpx.AsyncClient() as client:
        r = await client.post(url, json=body, headers=headers)
        r.raise_for_status()
asyncio.run(send())
""",
        ),
    ],
)
def test_auto_python_clients(run_auto, library, source):
    pytest.importorskip(library)
    rc, report = run_auto(
        """url = "https://shop.invalid/orders"
body = {"item": "book"}
headers = {"Idempotency-Key": "order-1"}
"""
        + source,
        *DEDUPE,
    )
    assert rc == 0 and report["trials"][0]["kills"] == 1


def test_auto_node_fetch(run_auto):
    if (
        not shutil.which("node")
        or int(
            subprocess.check_output(
                ["node", "-p", "process.versions.node.split('.')[0]"], text=True
            )
        )
        < 18
    ):
        pytest.skip("requires Node 18+")
    rc, report = run_auto(
        """const res = await fetch('https://delivery.invalid/events', {
  method: 'POST', headers: {'Idempotency-Key':'event-1'}, body: 'update'
})
if (!res.ok) throw Error('missing simulated receipt')
""",
        *DEDUPE,
        node=True,
    )
    assert rc == 0 and report["trials"][0]["kills"] == 1
    assert "delivery.invalid" in json.dumps(report["baseline"])


def test_single_read_only_discovery(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    Path("agent.py").write_text(READ + READ)
    assert main(["watch", "--discover", "--", sys.executable, "-m", "agent"]) == 0
    output = capsys.readouterr().out
    assert output.count("GET https://inventory.invalid") == 2
    assert "1 distinct HTTP" in output and "PASS" not in output
    assert not Path("stateproof-report").exists()


def test_no_accidental_live_fallback(run_auto):
    source = (
        """import socket
try:
    socket.getaddrinfo('localhost', 80)
except OSError:
    pass
"""
        + WRITE
    )
    rc, report = run_auto(source, *DEDUPE)
    assert rc == 1 and not report["trials"]
    assert "blocked" in report["baseline"]["errors"][0]


def test_network_restrictions_cover_children(run_auto):
    # The subprocess has no HTTP doubles. A real loopback listener must remain
    # unreachable even without the Python guard in the initial interpreter.
    import socket

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        check = f"""import socket
try:
    socket.create_connection(("127.0.0.1",{listener.getsockname()[1]}),timeout=1)
except PermissionError:
    raise SystemExit(0)
raise SystemExit(1)
"""
        source = (
            f"import sys, subprocess\nsubprocess.run([sys.executable, '-c', {check!r}],check=True)\n"
            + WRITE
        )
        rc, report = run_auto(source, *DEDUPE)
        assert rc == 0 and report["trials"][0]["kills"] == 1


def test_discovery_cannot_be_used_as_ci():
    with pytest.raises(SystemExit) as error:
        main(["watch", "--discover", "--ci", "--", sys.executable, "agent.py"])
    assert error.value.code == 2
