# Self-certify your runtime

Read the [StateProof specification](SPEC.md) first. It defines the six properties, four faults, five scenarios, and independent oracle contract. Self-certification applies to the tested configuration and fault boundaries, not every use of a runtime.

## 1. Implement the adapter

Put this starting point in `my_runtime/adapter.py` in your own Python package. Replace each stub with a real scenario implementation:

```python
from stateproof_kit.adapter import RuntimeAdapter
from stateproof_kit.spec import ScenarioOutcome, ScenarioRunContext


class MyRuntimeAdapter(RuntimeAdapter):
    name = "my-runtime-default"
    version = "1.2.3"  # Replace with the tested runtime version.

    def run_s1(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError("worker SIGKILL and resume")

    def run_s2(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError("response loss after external commit")

    def run_s3(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError("concurrent duplicate approval resume")

    def run_s4(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError("ephemeral workspace replacement")

    def run_s5(self, context: ScenarioRunContext) -> ScenarioOutcome:
        raise NotImplementedError("repeated recovery of one execution")
```

Use `context.workdir` for isolated test state and `context.oracle_url` for real milestone and effect calls as they happen. Verify that each fault occurred before returning a `ScenarioOutcome` with the runtime's reported steps and receipts, the recovered workspace path where applicable, and the S5 recovery snapshots. Leave unsupported fixtures as `NotImplementedError` (`NOT RUN`); do not simulate success or populate reported values from the oracle's audit log. For a working example, see the [reference adapter](../stateproof_kit/adapters/reference.py).

## 2. Register and run it

For a separately installed adapter, add an entry point to its `pyproject.toml`; the target must be callable with no arguments and return an adapter:

```toml
[project.entry-points."stateproof.adapters"]
my-runtime-default = "my_runtime.adapter:MyRuntimeAdapter"
```

Install your package and StateProof in the same environment. For an in-tree adapter, import the class in [`stateproof_kit/adapters/__init__.py`](../stateproof_kit/adapters/__init__.py) and add it to the `ADAPTERS` registry's class tuple. The CLI selects the adapter's `name`. Verify it with `stateproof-kit list`, then run:

```sh
stateproof-kit run --adapters my-runtime-default --scenarios all --out results/
```

Replace `my-runtime-default` with your adapter name. Full conformance requires all five scenarios to be scored and pass, with **15/15 checks across P1–P6**. Review `matrix.json` for errors: `NOT RUN` and `INVALID` are not passes, and a matrix cell of `PARTIAL (0/0)` means there were no scored checks.

## 3. Report the tested configuration

If you test both default and best-practice configurations, give them separate names and run the same scenarios and fault boundaries. List the pinned versions and exact changes between them: durability mode, effect keys and service deduplication, approval coordination, workspace store, or any other application safeguards. Include both matrix files, skipped or invalid runs, and what the faults did not cover. A result below full conformance is not an upstream bug unless it demonstrates a violation of a documented guarantee.
