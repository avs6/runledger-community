"""
Run every example against a stack and report pass/fail (used by `make samples-run`
and the CI `examples-smoke` job).

    python examples/run_examples.py                 # all Python journeys
    python examples/run_examples.py 10 20 40_budgets  # only matching prefixes
    python examples/run_examples.py --ts            # also the TypeScript examples (npx tsx)

Each example gets its own process and a timeout (EXAMPLE_TIMEOUT seconds, default 120).
Examples whose third-party SDK is missing are reported as "skipped", not failed.
Exit code: 0 when nothing failed, 1 otherwise.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Example output contains non-ASCII (checks, arrows); a Windows console defaults to cp1252.
for _stream in (sys.stdout, sys.stderr):
    with contextlib.suppress(AttributeError, ValueError):
        _stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
TIMEOUT = int(os.getenv("EXAMPLE_TIMEOUT", "120"))
MISSING_MODULE = re.compile(r"ModuleNotFoundError: No module named '([^']+)'")


def journeys(filters: list[str], include_ts: bool) -> list[Path]:
    found = sorted(p for p in HERE.glob("[0-9][0-9]_*.py"))
    if include_ts:
        found += sorted((HERE / "ts").glob("[0-9][0-9]_*.ts"))
    if filters:
        found = [p for p in found if any(p.name.startswith(f) for f in filters)]
    return found


def command(path: Path) -> list[str]:
    if path.suffix == ".ts":
        npx = shutil.which("npx") or "npx"
        return [npx, "--yes", "tsx", str(path)]
    return [sys.executable, str(path)]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("filters", nargs="*", help="run only examples starting with these")
    parser.add_argument("--ts", action="store_true", help="also run examples/ts/*.ts")
    parser.add_argument("-v", "--verbose", action="store_true", help="print each example's output")
    args = parser.parse_args()

    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
    results: list[tuple[str, str, float, str]] = []
    for path in journeys(args.filters, args.ts):
        name = path.relative_to(HERE).as_posix()
        started = time.monotonic()
        try:
            proc = subprocess.run(
                command(path),
                cwd=path.parent,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=TIMEOUT,
            )
            output = proc.stdout + proc.stderr
            missing = MISSING_MODULE.search(output)
            if proc.returncode == 0:
                status, note = "pass", ""
            elif missing:
                status, note = (
                    "skipped",
                    f"needs {missing.group(1)} (pip install -r requirements.txt)",
                )
            else:
                status = "FAIL"
                tail = [line for line in output.strip().splitlines() if line.strip()][-3:]
                note = " | ".join(tail)[:300]
        except subprocess.TimeoutExpired as exc:
            status, note = "FAIL", f"timed out after {TIMEOUT}s"
            output = (exc.stdout or "") if isinstance(exc.stdout, str) else ""
        elapsed = time.monotonic() - started
        results.append((name, status, elapsed, note))
        print(f"{status:<8} {elapsed:6.1f}s  {name}  {note}", flush=True)
        if args.verbose or status == "FAIL":
            print("    " + "\n    ".join(output.strip().splitlines()[-40:]))

    passed = sum(1 for r in results if r[1] == "pass")
    failed = [r for r in results if r[1] == "FAIL"]
    skipped = sum(1 for r in results if r[1] == "skipped")
    print(f"\n{passed} passed, {len(failed)} failed, {skipped} skipped of {len(results)}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
