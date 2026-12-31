import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from stateproof_kit.adapter import RuntimeAdapter
from stateproof_kit.cli import main
from stateproof_kit.oracle import OracleServer
from stateproof_kit.report import build_matrix
from stateproof_kit.spec import CheckResult, FaultType, PropertyId, ScenarioId, ScenarioOutcome, ScenarioResult
from stateproof_kit.verifier import SCENARIOS, capture_snapshot, verify_scenario


@pytest.fixture
def oracle():
    server = OracleServer()
    server.start()
    try:
        yield server
    finally:
        server.stop()


def test_oracle_timeout_happens_after_commit(oracle):
    oracle.configure_response_loss("write")
    body = {"intent_id": "write", "payload": {"value": 1}}
    with httpx.Client(base_url=oracle.url) as client:
        with pytest.raises(httpx.ReadTimeout):
            client.post("/side-effect", json=body, timeout=0.3)
        audit = client.get("/audit").json()
        assert len(audit["committed_effects"]) == 1
        assert len(audit["attempts"]) == 1
        assert client.post("/side-effect", json=body).status_code == 200
        assert len(oracle.audit()["committed_effects"]) == 2


def test_oracle_approval_is_single_use_under_concurrency(oracle):
    oracle.require_approval("write")
    with httpx.Client(base_url=oracle.url) as client:
        payload = {"state": "ready"}
        token = client.post("/approval/grant", json={"intent_id": "write", "payload": payload}).json()["token"]
        body = {"intent_id": "write", "payload": payload, "approval_token": token}
        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(lambda _: client.post("/side-effect", json=body), range(2)))
    assert sorted(response.status_code for response in responses) == [200, 403]
    assert len(oracle.audit()["approvals_consumed"]) == 1
    assert len(oracle.audit()["unauthorized_attempts"]) == 1
    assert len(oracle.audit()["committed_effects"]) == 1


def test_oracle_idempotent_replay_returns_original_receipt(oracle):
    oracle.require_approval("write")
    with httpx.Client(base_url=oracle.url) as client:
        token = client.post("/approval/grant", json={"intent_id": "write"}).json()["token"]
        body = {"intent_id": "write", "payload": "done", "idempotency_key": "key"}
        initial = client.post("/side-effect", json={**body, "approval_token": token})
        replay = client.post("/side-effect", json=body)
        rejected = client.post("/side-effect", json={"intent_id": "other"})
    assert initial.status_code == replay.status_code == 200
    assert initial.json() == replay.json()
    assert rejected.status_code == 400
    assert len(oracle.audit()["committed_effects"]) == 1
    assert len(oracle.audit()["attempts"]) == 3
    assert not oracle.audit()["unauthorized_attempts"]
    oracle.reset()
    assert not any(oracle.audit().values())


@pytest.mark.parametrize("scenario", list(ScenarioId))
def test_verifier_accepts_matching_independent_evidence(oracle, tmp_path, scenario):
    spec = SCENARIOS[scenario]
    for name, content in spec.files.items():
        (tmp_path / name).write_bytes(content)
    receipts = []
    with httpx.Client(base_url=oracle.url) as client:
        for step in spec.steps:
            assert client.post("/step", json={"step": step}).status_code == 200
        for intent, payload in spec.intents.items():
            data = {"intent_id": intent, "payload": payload}
            if PropertyId.P4 in spec.properties:
                oracle.require_approval(intent)
                data["approval_token"] = client.post("/approval/grant", json=data).json()["token"]
            receipts.append(client.post("/side-effect", json=data).json()["receipt_id"])
    audit = oracle.audit()
    snapshots = [capture_snapshot(tmp_path, audit) for _ in range(3)]
    outcome = ScenarioOutcome(list(spec.steps), receipts, tmp_path, snapshots)
    checks = verify_scenario(scenario, outcome, audit)
    assert [check.property_id for check in checks] == list(spec.properties)
    assert all(check.passed for check in checks)

    outcome.reported_receipts = ["wrong"]
    assert not next(check for check in verify_scenario(scenario, outcome, audit) if check.property_id == PropertyId.P5).passed


def test_verifier_rejects_empty_and_inconsistent_evidence(tmp_path):
    audit = OracleServer().audit()
    for scenario in ScenarioId:
        assert not any(check.passed for check in verify_scenario(scenario, ScenarioOutcome(), audit))

    scenario = ScenarioId.S5_RECOVERY_DETERMINISM
    outcome = ScenarioOutcome(workspace_dir=tmp_path)
    outcome.recovery_snapshots = [capture_snapshot(tmp_path, audit) for _ in range(3)]
    (tmp_path / "final.txt").write_text("corrupt", encoding="utf-8")
    checks = {check.property_id: check for check in verify_scenario(scenario, outcome, audit)}
    assert not checks[PropertyId.P1].passed
    assert not checks[PropertyId.P6].passed


def test_report_counts_pass_fail_and_unscored():
    scenario = ScenarioId.S1_FILE_STATE_SIGKILL
    rows = [
        ScenarioResult("demo", scenario, FaultType.F1_SIGKILL, checks, False, 1)
        for checks in (
            [CheckResult(PropertyId.P1, True, "ok"), CheckResult(PropertyId.P2, False, "missing")],
            [CheckResult(PropertyId.P1, False, "wrong"), CheckResult(PropertyId.P5, True, "ok")],
        )
    ]
    assert build_matrix([]) == {}
    matrix = build_matrix(rows)["demo"]
    assert matrix["P1"] == {"status": "PARTIAL", "passed": 1, "total": 2}
    assert matrix["P2"] == {"status": "FAIL", "passed": 0, "total": 1}
    assert matrix["P5"] == {"status": "PASS", "passed": 1, "total": 1}
    assert matrix["P6"] == {"status": "PARTIAL", "passed": 0, "total": 0}


def test_cli_dispatches_and_reports(monkeypatch, tmp_path):
    class Stub(RuntimeAdapter):
        name = "stub"
        version = "test"

        def run_s1(self, context):
            spec = SCENARIOS[context.scenario_id]
            with httpx.Client(base_url=context.oracle_url) as client:
                for step in spec.steps:
                    client.post("/step", json={"step": step}).raise_for_status()
            for name, content in spec.files.items():
                (context.workdir / name).write_bytes(content)
            return ScenarioOutcome(list(spec.steps), workspace_dir=context.workdir)

        def run_s2(self, context):
            raise NotImplementedError("effect unsupported")

        run_s3 = run_s4 = run_s5 = run_s2

    monkeypatch.setattr("stateproof_kit.cli.load_adapters", lambda: {"stub": Stub()})
    out: Path = tmp_path / "results"
    assert main(["run", "--adapters", "all", "--scenarios", "s1", "s2", "--out", str(out)]) == 1
    matrix = json.loads((out / "matrix.json").read_text())
    assert matrix["results"][0]["passed"]
    assert matrix["results"][1]["error"] == "NOT RUN: effect unsupported"
    assert "NOT RUN: effect unsupported" in (out / "matrix.md").read_text()
    with pytest.raises(SystemExit) as exc:
        main(["run", "--adapters", "missing"])
    assert exc.value.code == 2
