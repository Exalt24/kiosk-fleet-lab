"""Compile and run the host-side Java tests (plain JDK, no Android): the schedule rule against the shared table, and tic-tac-toe.

Run:  python scripts/java_tests.py
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "android" / "src" / "io" / "github" / "exalt24" / "kioskfleet"
JAVA_HOME = os.environ.get("JAVA_HOME") or str(Path("C:/Program Files/Microsoft/jdk-21.0.12.8-hotspot"))
BIN = Path(JAVA_HOME) / "bin"
EXE = ".exe" if os.name == "nt" else ""


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


def main() -> int:
    with tempfile.TemporaryDirectory() as out:
        files = [str(SRC / n) for n in ("Schedule.java", "ScheduleTest.java", "TicTacToe.java", "TicTacToeTest.java")]
        c = run([str(BIN / f"javac{EXE}"), "-encoding", "UTF-8", "-d", out, *files])
        if c.returncode:
            print(c.stdout + c.stderr)
            return 1
        bad = 0
        for cls, args in (("io.github.exalt24.kioskfleet.ScheduleTest", [str(ROOT / "fixtures" / "schedule_cases.tsv")]),
                          ("io.github.exalt24.kioskfleet.TicTacToeTest", [])):
            r = run([str(BIN / f"java{EXE}"), "-cp", out, cls, *args])
            print((r.stdout + r.stderr).strip())
            bad += r.returncode != 0
        return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
