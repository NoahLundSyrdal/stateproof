# Contributing to StateProof

## Set up and run

Use Linux and Python 3.10 or newer. From the repository root:

```sh
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
pytest
stateproof-kit run --adapters all --scenarios all --out results/
```

No model key is needed. The [framework guide](docs/EXAMPLES.md#install-the-framework-suite) lists optional CLI dependencies for Agent Linux and Temporal. Integration tests that need missing binaries skip. The conformance command intentionally exits nonzero if any selected scenario fails or is unscored; inspect both matrix files.

## Add a runtime adapter

Start with the [property specification](docs/SPEC.md) and [self-certification guide](docs/SELF_CERTIFY.md). Implement the five scenario methods and register the adapter. Exercise the actual runtime and fault boundary; distinguish unsupported scenarios from conformance failures. Add tests under `tests/` that check expected failures as well as passes.

## Pull requests

Keep changes focused. Describe the fault boundaries, pinned runtime versions, prerequisites, and commands you ran. For results changes, include both matrix artifacts and label application safeguards separately from runtime defaults. Link to relevant runtime documentation before interpreting a failure; don't put keys, local paths, or private logs in reports.

Contributions are licensed under the project's [Apache License 2.0](LICENSE).
