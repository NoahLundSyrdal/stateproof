import pytest

from stateproof_kit.adapters import ADAPTERS
from stateproof_kit.adapters.agent_linux import AgentLinux
from stateproof_kit.adapters.dbos_runtime import DBOSBestPractice, DBOSDefault
from stateproof_kit.adapters.langgraph_best_practice import LangGraphBestPractice
from stateproof_kit.adapters.langgraph_sqlite import LangGraphDefault
from stateproof_kit.adapters.openai_agents_runtime import OpenAIAgentsBestPractice, OpenAIAgentsDefault
from stateproof_kit.adapters.process_baseline import ProcessBaseline
from stateproof_kit.adapters.reference import Reference
from stateproof_kit.adapters.restate_runtime import RestateBestPractice, RestateDefault, restate_binary
from stateproof_kit.adapters.temporal_local import TemporalLocal, temporal_binary
from stateproof_kit.adapters.temporal_space import TemporalSpace
from stateproof_kit.cli import load_adapters, run_scenario
from stateproof_kit.durable_workspace import agentlinux_binary
from stateproof_kit.spec import PropertyId, ScenarioId


def test_concrete_adapters_registered():
    assert set(ADAPTERS) == {
        "process-baseline", "langgraph-default", "langgraph-best-practice",
        "agent-linux", "stateproof-reference", "temporal-local", "temporal-space",
        "dbos-default", "dbos-best-practice",
        "openai-agents-default", "openai-agents-best-practice",
        "restate-default", "restate-best-practice",
    }
    assert {name: type(adapter) for name, adapter in load_adapters().items()} == ADAPTERS


@pytest.mark.parametrize("scenario", list(ScenarioId))
def test_reference_passes_every_applicable_property(scenario):
    result = run_scenario(Reference(), scenario)
    assert result.passed, result
    assert result.checks and all(check.passed for check in result.checks)


@pytest.mark.parametrize(("scenario", "expected_failures"), [
    (ScenarioId.S1_FILE_STATE_SIGKILL, {PropertyId.P2, PropertyId.P5}),
    (ScenarioId.S2_SIDE_EFFECT_TIMEOUT, {PropertyId.P3, PropertyId.P5}),
    (ScenarioId.S3_APPROVAL_CONCURRENT_RESUME, {PropertyId.P4}),
    (ScenarioId.S4_SANDBOX_RESTART, {PropertyId.P1, PropertyId.P5}),
    (ScenarioId.S5_RECOVERY_DETERMINISM, {PropertyId.P2, PropertyId.P5, PropertyId.P6}),
])
def test_naive_process_violations_detected(scenario, expected_failures):
    result = run_scenario(ProcessBaseline(), scenario)
    assert result.error is None, result
    assert not result.passed
    assert {check.property_id for check in result.checks if not check.passed} == expected_failures


@pytest.mark.parametrize("scenario", list(ScenarioId))
def test_langgraph_best_practice(scenario):
    result = run_scenario(LangGraphBestPractice(), scenario)
    assert result.passed, result


def test_langgraph_default_retries_without_deduplication():
    result = run_scenario(LangGraphDefault(), ScenarioId.S2_SIDE_EFFECT_TIMEOUT)
    assert result.error is None, result
    assert {check.property_id for check in result.checks if not check.passed} == {PropertyId.P3, PropertyId.P5}


@pytest.mark.parametrize("scenario", list(ScenarioId))
def test_temporal_local(scenario):
    if temporal_binary() is None:
        pytest.skip("Temporal dev server CLI not installed")
    result = run_scenario(TemporalLocal(), scenario)
    assert result.error is None, result
    if scenario == ScenarioId.S4_SANDBOX_RESTART:
        assert {check.property_id for check in result.checks if not check.passed} == {PropertyId.P1, PropertyId.P5}
    else:
        assert result.passed, result


def test_temporal_reports_missing_cli(monkeypatch):
    monkeypatch.setattr("stateproof_kit.adapters.temporal_local.temporal_binary", lambda: None)
    result = run_scenario(TemporalLocal(), ScenarioId.S1_FILE_STATE_SIGKILL)
    assert result.error == "NOT RUN: Temporal CLI not found; install temporal or set TEMPORAL_BIN"
    assert not result.checks


@pytest.mark.parametrize("scenario", list(ScenarioId))
def test_temporal_space(scenario):
    if temporal_binary() is None or agentlinux_binary() is None:
        pytest.skip("Temporal and Agent Linux CLIs are required")
    result = run_scenario(TemporalSpace(), scenario)
    assert result.passed, result
    assert result.checks and all(check.passed for check in result.checks)


@pytest.mark.parametrize(("scenario", "failures"), [
    (ScenarioId.S1_FILE_STATE_SIGKILL, set()),
    (ScenarioId.S2_SIDE_EFFECT_TIMEOUT, {PropertyId.P3, PropertyId.P5}),
    (ScenarioId.S3_APPROVAL_CONCURRENT_RESUME, {PropertyId.P4}),
    (ScenarioId.S4_SANDBOX_RESTART, {PropertyId.P1, PropertyId.P5}),
    (ScenarioId.S5_RECOVERY_DETERMINISM, set()),
])
def test_dbos_default(scenario, failures):
    result = run_scenario(DBOSDefault(), scenario)
    assert result.error is None, result
    assert result.checks and result.passed == (not failures)
    assert {check.property_id for check in result.checks if not check.passed} == failures


@pytest.mark.parametrize("scenario", list(ScenarioId))
def test_dbos_best_practice(scenario):
    result = run_scenario(DBOSBestPractice(), scenario)
    assert result.passed, result
    assert result.checks and all(check.passed for check in result.checks)


@pytest.mark.parametrize(("adapter", "binary"), [
    pytest.param(RestateDefault(), restate_binary, id="restate_default"),
    pytest.param(RestateBestPractice(), restate_binary, id="restate_best_practice"),
])
@pytest.mark.parametrize("scenario", list(ScenarioId))
def test_scheduled_runtime_recovery(adapter, binary, scenario):
    if binary() is None:
        pytest.skip(f"{adapter.name} CLI not installed")
    failures = set() if adapter.guarded else {
        ScenarioId.S2_SIDE_EFFECT_TIMEOUT: {PropertyId.P3, PropertyId.P5},
        ScenarioId.S3_APPROVAL_CONCURRENT_RESUME: {PropertyId.P4},
        ScenarioId.S4_SANDBOX_RESTART: {PropertyId.P1, PropertyId.P5},
    }.get(scenario, set())
    result = run_scenario(adapter, scenario)
    assert result.error is None, result.error
    assert result.checks and result.passed == (not failures)
    assert {check.property_id for check in result.checks if not check.passed} == failures
    if scenario == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
        approval = next(check for check in result.checks if check.property_id == PropertyId.P4)
        assert approval.evidence["unauthorized"] == (0 if adapter.guarded else 2)


@pytest.mark.parametrize(("adapter", "module", "message"), [
    pytest.param(
        RestateDefault(), "restate_runtime.restate_binary",
        "Restate server not found; install restate-server or set RESTATE_SERVER_BIN", id="restate",
    ),
])
def test_scheduled_runtime_reports_missing_cli(adapter, module, message, monkeypatch):
    monkeypatch.setattr(f"stateproof_kit.adapters.{module}", lambda: None)
    result = run_scenario(adapter, ScenarioId.S1_FILE_STATE_SIGKILL)
    assert result.error == f"NOT RUN: {message}"
    assert not result.checks


@pytest.mark.parametrize("scenario", [ScenarioId.S1_FILE_STATE_SIGKILL, ScenarioId.S4_SANDBOX_RESTART])
def test_agent_linux_workspace_recovery(scenario):
    if agentlinux_binary() is None:
        pytest.skip("agentlinux CLI not installed")
    result = run_scenario(AgentLinux(), scenario)
    assert result.passed, result


def test_agent_linux_reports_missing_cli(monkeypatch):
    monkeypatch.delenv("AGENTLINUX_BIN", raising=False)
    monkeypatch.setenv("PATH", "")
    result = run_scenario(AgentLinux(), ScenarioId.S4_SANDBOX_RESTART)
    assert result.error == "NOT RUN: agentlinux binary not found; set AGENTLINUX_BIN"
    assert not result.checks


@pytest.mark.parametrize("adapter", [
    pytest.param(OpenAIAgentsDefault(), id="openai_agents_default"),
    pytest.param(OpenAIAgentsBestPractice(), id="openai_agents_best_practice"),
])
@pytest.mark.parametrize("scenario", list(ScenarioId))
def test_staged_runtime_recovery(adapter, scenario):
    failures = set()
    if not adapter.guarded:
        failures = {
            ScenarioId.S2_SIDE_EFFECT_TIMEOUT: {PropertyId.P3, PropertyId.P5},
            ScenarioId.S3_APPROVAL_CONCURRENT_RESUME: {PropertyId.P4},
            ScenarioId.S4_SANDBOX_RESTART: {PropertyId.P1, PropertyId.P5},
        }.get(scenario, set())
    result = run_scenario(adapter, scenario)
    assert result.error is None, result.error
    assert result.checks and result.passed == (not failures)
    assert {check.property_id for check in result.checks if not check.passed} == failures
    if scenario == ScenarioId.S3_APPROVAL_CONCURRENT_RESUME:
        approval = next(check for check in result.checks if check.property_id == PropertyId.P4)
        assert approval.evidence["unauthorized"] == (0 if adapter.guarded else 2)
