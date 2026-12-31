from abc import ABC, abstractmethod

from .spec import ScenarioOutcome, ScenarioRunContext


class RuntimeAdapter(ABC):
    """Harness integrations, not runtime-provided reports about fault injection.

    Verify the fault boundary before returning an outcome. Raise if the harness
    cannot establish it, or raise NotImplementedError for unsupported scenarios.
    Put observed runtime failures in the outcome's error field.
    """

    name: str
    version: str

    @abstractmethod
    def run_s1(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError

    @abstractmethod
    def run_s2(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError

    @abstractmethod
    def run_s3(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError

    @abstractmethod
    def run_s4(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError

    @abstractmethod
    def run_s5(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError
