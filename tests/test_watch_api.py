import json
import os
import sys
from pathlib import Path

import pytest

from stateproof_kit.cli import main

pytestmark = pytest.mark.skipif(os.name != "posix", reason="local process supervision")

# A plain HTTP client, with no imports from the harness or external SDKs.
CLIENT = """import json, os
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

def post(path, body, key=None):
    email = path == "/emails"
    base = os.environ["RESEND_API_URL" if email else "STRIPE_API_BASE"]
    assert urlsplit(base).hostname in ("127.0.0.1", "localhost", "::1")
    headers = {"Content-Type": "application/json" if email else "application/x-www-form-urlencoded"}
    if key:
        headers["Idempotency-Key"] = key
    data = json.dumps(body) if email else urlencode(body)
    with urlopen(Request(base.rstrip("/") + path, data.encode(), headers), timeout=5) as r:
        return json.load(r)["id"]

charge = dict(amount=3500, currency="usd", source="tok_private_source")
message = {"from": "test@example.invalid", "to": ["private@example.invalid"],
           "subject": "private subject", "text": "private message"}
"""

PAY = 'post("/v1/charges", charge, "private-charge-key")'
SEND = 'post("/emails", message, "private-email-key")'


@pytest.fixture
def watch_api(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def run(source, *options):
        Path("agent.py").write_text(CLIENT + source + "\n")
        rc = main(["watch", *options, "--ci", "--", sys.executable, "agent.py"])
        report = json.loads(Path("stateproof-report/report.json").read_text())
        assert report["passed"] == (rc == 0)
        return rc, report

    return run


@pytest.mark.parametrize(
    "operation,provider",
    [
        (PAY, "--stripe"),
        (SEND, "--resend"),
        (
            'post("/v1/refunds", dict(charge="ch_test", amount=3500), "refund")',
            "--stripe",
        ),
        (
            (
                'post("/v1/payment_intents", dict(amount=3500, currency="usd", '
                'confirm="true", payment_method="pm_card_visa"), "intent")'
            ),
            "--stripe",
        ),
    ],
)
def test_stable_key_recovers_without_file_outputs(watch_api, operation, provider):
    rc, report = watch_api(operation, provider)
    assert rc == 0
    assert report["trials"][0]["kills"] == 1


@pytest.mark.parametrize(
    "operation,provider",
    [
        ('post("/v1/charges", charge)', "--stripe"),
        ('post("/emails", message)', "--resend"),
    ],
)
def test_duplicate_even_when_final_files_match(watch_api, operation, provider):
    rc, report = watch_api(operation + '\nPath("result").write_text("done")', provider)
    assert rc == 1 and report["baseline"]["passed"]
    assert report["trials"][0]["kills"] == 1
    assert not Path("result").exists()


def test_crash_on_second_commit_withholds_reply_and_redacts_reports(watch_api, capsys):
    # A restart must see the first receipt but cannot have seen the second.
    source = f"""if Path("started").exists():
    assert Path("charged").exists() and not Path("sent").exists()
Path("started").touch()
{PAY}
Path("charged").touch()
{SEND}
Path("sent").touch()
"""
    rc, report = watch_api(source, "--stripe", "--resend", "--crash-on", "2")
    assert rc == 0 and report["trials"][0]["kills"] == 1
    output = capsys.readouterr()
    text = output.out + output.err
    for name in ("report.json", "index.html", "junit.xml"):
        text += (Path("stateproof-report") / name).read_text()
    for value in (
        "tok_private_source",
        "private@",
        "private subject",
        "private message",
        "private-charge-key",
        "private-email-key",
    ):
        assert value not in text


@pytest.mark.parametrize(
    "source",
    [
        # No API contact despite the worker producing a file.
        'Path("result").write_text("done")',
        PAY,  # Requested email simulator was never used.
        f"""{PAY}
{SEND}
try:
    post("/v1/unsupported", charge)
except HTTPError:
    pass""",
    ],
)
def test_missing_or_unsupported_provider_activity_fails_control(watch_api, source):
    rc, report = watch_api(source, "--stripe", "--resend")
    assert rc == 1 and not report["baseline"]["passed"]
    assert not report["trials"]


def test_reuse_of_key_with_changed_parameters_fails_even_if_worker_swallows_error(
    watch_api,
):
    source = f"""if Path("started").exists():
    charge["amount"] = 7000
Path("started").touch()
try:
    {PAY}
except HTTPError:
    pass
"""
    rc, report = watch_api(source, "--stripe")
    assert rc == 1 and report["baseline"]["passed"]
    assert report["trials"][0]["kills"] == 1


def test_crash_index_must_be_positive(watch_api):
    with pytest.raises(SystemExit) as error:
        watch_api(PAY, "--stripe", "--crash-on", "0")
    assert error.value.code == 2


def test_sdk_order_commits_once_with_stable_keys(tmp_path, monkeypatch):
    pytest.importorskip("stripe")
    pytest.importorskip("resend")
    example = Path(__file__).resolve().parents[1] / "examples" / "api" / "order.py"
    monkeypatch.chdir(tmp_path)
    Path("order.py").write_bytes(example.read_bytes())
    args = [
        "watch",
        "--stripe",
        "--resend",
        "--crash-on",
        "2",
        "--ci",
        "--",
        sys.executable,
        "-m",
        "order",
    ]
    assert main(args) == 1
    report = json.loads(Path("stateproof-report/report.json").read_text())
    assert report["trials"][0]["errors"] == [
        "Duplicate simulated Stripe charge after restart.",
        "Duplicate simulated Resend email after restart.",
    ]
    assert main([*args, "--stable-keys"]) == 0
    events = json.loads(Path("stateproof-report/report.json").read_text())["trials"][0][
        "events"
    ]
    assert [e["step"] for e in events if e["event"] == "receipt reused"] == [
        "Stripe charge",
        "Resend email",
    ]


def test_missing_email_and_impossible_target(watch_api):
    source = f"""resume = Path("started").exists()
Path("started").touch()
{PAY}
if not resume:
    {SEND}
"""
    rc, report = watch_api(source, "--stripe", "--resend")
    assert (
        rc == 1 and "Missing simulated Resend email" in report["trials"][0]["errors"][0]
    )
    rc, report = watch_api(PAY, "--stripe", "--crash-on", "2")
    assert rc == 1 and not report["trials"]


def test_can_retrieve_existing_charge_without_new_commit(watch_api):
    source = f"""receipt = {PAY}
with urlopen(os.environ["STRIPE_API_BASE"] + "/v1/charges/" + receipt, timeout=5) as r:
    assert json.load(r)["id"] == receipt
"""
    rc, report = watch_api(source, "--stripe")
    assert rc == 0
    assert sum(e["event"] == "committed" for e in report["trials"][0]["events"]) == 1
