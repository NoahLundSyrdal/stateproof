#!/usr/bin/env bash
set -euo pipefail

root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
tools="$root/.venv/stateproof-tools"
python="${PYTHON_BIN:-python3}"
mode="${1:-all}"
if [[ ! "$mode" =~ ^(all|--setup-only|--pytest-only)$ || "$#" -gt 1 ]]; then
    echo "Usage: $0 [--setup-only|--pytest-only]" >&2
    exit 2
fi
if [[ "$(uname -s)-$(uname -m)" != Linux-x86_64 ]]; then
    echo "The pinned full-suite toolchain requires Linux x86_64." >&2
    exit 2
fi

install_tool() {
    local name="$1" version="$2" url="$3" member="$4" version_flag="$5"
    if [[ -x "$tools/$name" ]] && "$tools/$name" "$version_flag" | grep -Fq "$version"; then
        return
    fi
    curl --fail --silent --show-error --location --retry 3 --max-time 300 "$url" -o "$downloads/$name.archive"
    tar -xf "$downloads/$name.archive" -O "$member" > "$downloads/$name"
    chmod +x "$downloads/$name"
    "$downloads/$name" "$version_flag" | grep -F "$version"
    mv "$downloads/$name" "$tools/$name"
}

if [[ "$mode" != --pytest-only ]]; then
    "$python" -m venv .venv
    .venv/bin/python -m pip install -e '.[dev]'
    mkdir -p "$tools"
    downloads="$(mktemp -d "$tools/download.XXXXXXXX")"
    trap 'rm -rf -- "$downloads"' EXIT
    install_tool temporal 1.10.2 \
        https://github.com/temporalio/cli/releases/download/v1.10.2/temporal_cli_1.10.2_linux_amd64.tar.gz \
        temporal --version
    install_tool restate-server 1.8.2 \
        https://github.com/restatedev/restate/releases/download/v1.8.2/restate-server-x86_64-unknown-linux-musl.tar.xz \
        restate-server-x86_64-unknown-linux-musl/restate-server --version
    install_tool inngest 1.58.0 \
        https://github.com/inngest/inngest/releases/download/v1.58.0/inngest_1.58.0_linux_amd64.tar.gz \
        inngest version
    if [[ -z "${AGENTLINUX_BIN:-}" && -n "${AGENTLINUX_REPO:-}" ]]; then
        CARGO_TARGET_DIR="$tools/cargo-target" cargo build --locked --release --manifest-path "$AGENTLINUX_REPO/Cargo.toml" --bin agentlinux
    fi
fi

export TEMPORAL_BIN="$tools/temporal"
export RESTATE_SERVER_BIN="$tools/restate-server"
export INNGEST_BIN="$tools/inngest"
export AGENTLINUX_BIN="${AGENTLINUX_BIN:-$tools/cargo-target/release/agentlinux}"
for binary in "$TEMPORAL_BIN" "$RESTATE_SERVER_BIN" "$INNGEST_BIN" "$AGENTLINUX_BIN"; do
    if [[ ! -x "$binary" ]]; then
        echo "Missing required executable: $binary (set AGENTLINUX_BIN or AGENTLINUX_REPO for Agent Linux)." >&2
        exit 2
    fi
done
if [[ "$mode" == --setup-only ]]; then
    exit 0
fi

junit="$tools/pytest.xml"
rm -f -- "$junit"
pytest_status=0
.venv/bin/python -m pytest --junitxml "$junit" || pytest_status=$?
if [[ ! -s "$junit" ]]; then
    exit "$(( pytest_status == 0 ? 1 : pytest_status ))"
fi
.venv/bin/python - "$junit" <<'PY'
import sys
from xml.etree import ElementTree

root = ElementTree.parse(sys.argv[1]).getroot()
suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
total = sum(int(suite.attrib["tests"]) for suite in suites)
skipped = sum(int(suite.attrib["skipped"]) for suite in suites)
failed = sum(int(suite.attrib["failures"]) for suite in suites)
errors = sum(int(suite.attrib["errors"]) for suite in suites)
print(f"FULL_SUITE: {total - skipped - failed - errors} passed, {failed} failed, {errors} errors, {skipped} skipped")
raise SystemExit(not total or bool(skipped or failed or errors))
PY
exit "$pytest_status"
