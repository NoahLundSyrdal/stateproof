# Test recovery on each pull request

The [StateProof action](../action.yml) runs all five scenarios against **one named adapter**. The check fails for missing prerequisites, invalid runs, incomplete results or any failed property. Each job shows the counts in its GitHub Actions summary. Built-in tests use synthetic effects and require no model key.

## Check your application

1. [Implement and register an adapter](SELF_CERTIFY.md) that exercises your application's real recovery paths. Install the package containing its `stateproof.adapters` entry point in the same Python environment as the action. Use test services and disposable data.
2. Save the workflow below as `.github/workflows/recovery.yml`. Replace `STATEPROOF_COMMIT_SHA` with a reviewed 40-character commit SHA containing the action, and `my-runtime-default` with your adapter's registered name. The runner must have access to the StateProof repository.
3. Add any adapter-specific runtime tools before the action. A missing tool produces an unsuccessful check. Keep the runner free of production credentials. The adapter and your application's code execute on the runner.

```yaml
name: Agent recovery
on:
  pull_request:
  push:
    branches: [main]
permissions:
  contents: read

jobs:
  recovery:
    runs-on: ubuntu-24.04
    timeout-minutes: 15
    steps:
      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4
        with:
          persist-credentials: false
      - uses: actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065 # v5
        with:
          python-version: '3.12'
      - run: python -m pip install .
      - name: Test the application's recovery paths
        id: recovery
        uses: NoahLundSyrdal/stateproof@STATEPROOF_COMMIT_SHA
        with:
          adapter: my-runtime-default
```

The action installs StateProof from the selected checkout. It changes into that checkout before running the adapter. Package any needed fixtures with the adapter, or locate the caller's checkout with `GITHUB_WORKSPACE`. Runtime writes belong in `context.workdir`. Use standard adapter names beginning with a letter or digit and containing only letters, digits, periods, underscores and hyphens. The selector `all` is reserved.

For a first smoke test, omit the application installation step and use `adapter: stateproof-reference`. This tests the harness itself. The [repository workflow](../.github/workflows/recovery.yml) checks the reference and a safeguarded LangGraph example in separate jobs. Neither measures your application's recovery.

## Read the result

A passing adapter completes 15 checks across [six properties](SPEC.md). To reproduce locally on Linux with your adapter and StateProof installed together, run:

```sh
stateproof-kit run --adapters my-runtime-default --scenarios all --out runs/recovery/
```

Look at `matrix.md` for failed checks and `matrix.json` for the underlying records. On the runner, the step output `${{ steps.recovery.outputs.report-dir }}` points to these files when the CLI generated a report. Subsequent diagnostic steps should use `if: always()` and check the files exist. The action keeps raw evidence on the runner because custom adapter details may be sensitive.

## Add a live status badge

After the workflow runs on `main`, replace `OWNER/REPO` in both URLs below and add this Markdown to your README. Adjust the workflow filename and branch if yours differ.

```markdown
[![Agent recovery on main](https://github.com/OWNER/REPO/actions/workflows/recovery.yml/badge.svg?branch=main&event=push)](https://github.com/OWNER/REPO/actions/workflows/recovery.yml)
```

This badge shows the workflow status for pushes to the chosen branch. Label it with the tested adapter or configuration. Keep the recovery step required and avoid `continue-on-error` or conditional skips. A passing workflow covers only the exercised scenarios and configuration.
