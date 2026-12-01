"""Run each unit suite in its own interpreter, without cloud or model access."""

from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    suites = sorted((ROOT / "tests/unit").glob("test_*.py"))
    failed = []
    for suite in suites:
        print(f"Running {suite.relative_to(ROOT)}", flush=True)
        result = subprocess.run([sys.executable, str(suite)], cwd=ROOT)
        if result.returncode:
            failed.append(str(suite.relative_to(ROOT)))
    if failed:
        print("Failed suites: " + ", ".join(failed), file=sys.stderr)
        return 1
    print(f"All {len(suites)} unit suites passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
