"""Build a stdlib-only .pyz for StateProof test and its MCP tools."""

import argparse
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def main():
    p = argparse.ArgumentParser()
    p.add_argument("out", type=Path)
    args = p.parse_args()
    root = Path(__file__).resolve().parents[1]
    with ZipFile(args.out, "w", compression=ZIP_DEFLATED) as z:
        for file in sorted((root / "stateproof_kit").glob("*.py")):
            z.write(file, file.relative_to(root))
        z.write(root / "stateproof_kit/watch_fetch.cjs", "stateproof_kit/watch_fetch.cjs")
        z.write(root / "LICENSE", "LICENSE")
        z.writestr(
            "__main__.py",
            """import sys
from stateproof_kit.cli import main
if len(sys.argv) == 1:
    sys.argv.append("quickstart")
if sys.argv[1] not in ("quickstart", "watch", "init", "check", "test", "checkout", "desk-mcp"):
    print("Run: python3 stateproof.pyz  or  python3 stateproof.pyz watch --help  or  python3 stateproof.pyz check --demo  or  python3 stateproof.pyz checkout  or  python3 stateproof.pyz test --help")
    sys.exit(0 if sys.argv[1:] in ([],["--help"],["-h"]) else 2)
raise SystemExit(main())
""",
        )


if __name__ == "__main__":
    main()
