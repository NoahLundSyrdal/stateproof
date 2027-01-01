import json
import os
import sys
from pathlib import Path

import pytest

from stateproof_kit.cli import main

pytestmark = pytest.mark.skipif(os.name != "posix", reason="local process supervision")

CLIENT = """import json, os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import ProxyHandler, Request, build_opener

client = build_opener(ProxyHandler({}))

def call(method="POST", path="/orders", body=b'{"a":1,"b":2}', service="ORDERS_URL",
         mime="application/json", header="Idempotency-Key"):
    base = os.environ[service]
    assert urlsplit(base).hostname in ("127.0.0.1", "localhost", "::1")
    headers = {"Content-Type": mime, header: "private-action-key"}
    req = Request(base.rstrip("/") + path, body, headers, method=method)
    with client.open(req, timeout=5) as response:
        return response.status, json.load(response)
"""

DEDUPE = ("--dedupe-header", "Idempotency-Key")
ROUTES = {
    "GET /check": {"json": {"ok": True}},
    "POST /orders": {
        "status": 201,
        "json": {"id": "order1"},
        "idempotency_header": "X-Request-ID",
    },
}


@pytest.fixture
def run_http(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def run(source, *flags, routes=None):
        Path("agent.py").write_text(CLIENT + source + "\n")
        service = "ORDERS_URL"
        if routes is not None:
            Path("routes.json").write_text(json.dumps(routes))
            service += "=routes.json"
        rc = main(
            [
                "watch",
                "--api",
                service,
                *flags,
                "--ci",
                "--",
                sys.executable,
                "agent.py",
            ]
        )
        report = json.loads(Path("stateproof-report/report.json").read_text())
        assert report["passed"] == (rc == 0)
        return rc, report

    return run


def test_header_alone_does_not_imply_deduplication(run_http, capsys):
    rc, report = (
        run_http("""status, result = call(path="/private-order?ref=private-query",
                      body=b'{"item":"private-item"}')
assert status == 200 and result["ok"] and result["id"]
""")
    )
    assert rc == 1 and report["baseline"]["passed"]
    assert report["trials"][0]["kills"] == 1
    output = capsys.readouterr()
    contents = (
        output.out
        + output.err
        + "".join(
            (Path("stateproof-report") / file).read_text()
            for file in ("report.json", "index.html", "junit.xml")
        )
    )
    for secret in (
        "private-order",
        "private-query",
        "private-item",
        "private-action-key",
    ):
        assert secret not in contents


@pytest.mark.parametrize(
    "operation",
    [
        """call("PUT", body=b"new title", mime="text/plain")""",
        """call("PATCH", body=b"partial edit", mime="text/plain")""",
        """call("DELETE", body=None)""",
        """retry = Path("started").exists()
Path("started").touch()
call(body=b'{"b":2, "a":1}' if retry else b'{"a":1,"b":2}')""",
    ],
)
def test_explicit_key_policy_reuses_identical_writes(run_http, operation):
    rc, report = run_http(operation, *DEDUPE)
    assert rc == 0 and report["trials"][0]["kills"] == 1


@pytest.mark.parametrize(
    "retry",
    [
        """call(body=b'{"a":2,"b":1}')""",
        """call(path="/orders?other=1")""",
        """call(path="/other")""",
        """call("PUT")""",
    ],
)
def test_key_cannot_hide_different_operations(run_http, retry):
    source = f"""if Path("started").exists():
    try:
        {retry}
    except HTTPError:
        pass
else:
    Path("started").touch()
    call()
"""
    rc, report = run_http(source, *DEDUPE)
    assert rc == 1 and report["baseline"]["passed"]
    assert report["trials"][0]["kills"] == 1


def test_two_services_have_distinct_key_spaces_and_one_crash_index(run_http):
    source = """if Path("started").exists():
    assert Path("paid").exists() and not Path("shipped").exists()
Path("started").touch()
call()
Path("paid").touch()
call(service="SHIPPING_URL")
Path("shipped").touch()
"""
    rc, report = run_http(source, *DEDUPE, "--api", "SHIPPING_URL", "--crash-on", "2")
    assert rc == 0 and report["trials"][0]["kills"] == 1


def test_read_does_not_trigger_crash_and_fixture_controls_response(run_http):
    source = """if Path("started").exists():
    assert Path("checked").exists() and not Path("done").exists()
Path("started").touch()
assert call("GET", "/check", None) == (200, {"ok": True})
Path("checked").touch()
assert call(header="X-Request-ID") == (201, {"id": "order1"})
Path("done").touch()
"""
    rc, report = run_http(source, routes=ROUTES)
    assert rc == 0 and report["trials"][0]["kills"] == 1


@pytest.mark.parametrize(
    "source, flags",
    [
        ('call("GET", "/check", None)', ()),
        ("call()", ("--api", "UNUSED_URL")),
        (
            """call()
try:
    call(path="/unknown")
except HTTPError:
    pass""",
            (),
        ),
    ],
)
def test_incomplete_or_unexpected_traffic_fails_before_crash(run_http, source, flags):
    rc, report = run_http(source, *flags, routes=ROUTES)
    assert rc == 1 and not report["baseline"]["passed"] and not report["trials"]


@pytest.mark.parametrize("routes", [[], {"POST /orders": {"status": 999}}])
def test_invalid_fixture_is_setup_error(run_http, routes):
    with pytest.raises(SystemExit) as exc:
        run_http("call()", routes=routes)
    assert exc.value.code == 2


def test_argument_placeholder_and_read_only_post(run_http):
    source = """import sys
assert sys.argv[1] == os.environ["ORDERS_URL"] + "/v2"
assert call(path="/search") == (200, {"items":[]})
assert call(header="X-Request-ID") == (201, {"id":"order1"})
"""
    Path("agent.py").write_text(CLIENT + source)
    rules = {**ROUTES, "POST /search": {"effect": False, "json": {"items": []}}}
    Path("rules.json").write_text(json.dumps(rules))
    assert (
        main(
            [
                "watch",
                "--api",
                "ORDERS_URL=rules.json",
                "--ci",
                "--",
                sys.executable,
                "agent.py",
                "{ORDERS_URL}/v2",
            ]
        )
        == 0
    )
    report = json.loads(Path("stateproof-report/report.json").read_text())
    assert sum(e["event"] == "committed" for e in report["baseline"]["events"]) == 1


def test_empty_response_and_failed_attempt_not_counted(run_http):
    source = """try:
    call(path="/denied")
except HTTPError as err:
    assert err.code == 409
req = Request(os.environ["ORDERS_URL"] + "/job", method="DELETE",
              headers={"Idempotency-Key":"delete-job"})
with client.open(req,timeout=5) as response:
    assert response.status == 204 and response.read()==b""
"""
    rc, report = run_http(
        source,
        *DEDUPE,
        routes={
            "POST /denied": {"status": 409, "text": "conflict"},
            "DELETE /job": {"status": 204},
        },
    )
    assert rc == 0 and report["trials"][0]["kills"] == 1


def test_generic_and_specialized_services_share_one_timeline(run_http):
    rc, report = run_http(
        """call()
call("POST", "/emails", b'{"from":"a","to":"b","subject":"order","text":"ok"}', "RESEND_API_URL")""",
        "--resend",
        "--crash-on",
        "2",
        *DEDUPE,
    )
    assert rc == 0
    assert [
        e["commit"]
        for e in report["trials"][0]["events"]
        if e["event"] == "receipt reused"
    ] == [1, 2]
