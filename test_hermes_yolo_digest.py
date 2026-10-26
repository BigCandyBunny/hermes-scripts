"""Tests for hermes-yolo-digest.sh: when it speaks, and what it says.

The script is run as Hermes runs it (`/bin/bash`, a sanitised environment)
against a temporary HOME. Every case speaks: the YOLO report is wanted daily,
so there is no legitimate silence, and a missing or stale report means the
trading run on vm-222 did not happen or did not push.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import time
from pathlib import Path

SCRIPT = Path(__file__).with_name("hermes-yolo-digest.sh")
TODAY = dt.datetime.now(dt.UTC).date().isoformat()


def _run(home: Path, report: str | None, age_hours: float = 0.0) -> str:
    if report is not None:
        path = home / ".hermes" / "yolo-daily.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(report)
        t = time.time() - age_hours * 3600
        os.utime(path, (t, t))
    out = subprocess.run(
        ["/bin/bash", str(SCRIPT)],
        env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=True,
    )
    return out.stdout


def test_a_fresh_report_for_today_is_delivered_as_is(tmp_path):
    report = f"*YOLO {TODAY}: OK*\n\n`paper` equity 101,331.00\n"
    assert _run(tmp_path, report, age_hours=1) == report


def test_a_problem_report_is_delivered_as_is(tmp_path):
    report = f"*YOLO {TODAY}: PROBLEM*\ntestnet: not booked; last booked x\n"
    assert _run(tmp_path, report) == report


def test_no_report_says_so(tmp_path):
    out = _run(tmp_path, None)
    assert "NO REPORT ARRIVED" in out
    assert "daily_report.py --push" in out


def test_a_stale_report_says_the_run_did_not_happen(tmp_path):
    out = _run(tmp_path, f"*YOLO {TODAY}: OK*\n", age_hours=7)
    assert "REPORT IS STALE" in out
    assert f"*YOLO {TODAY}: OK*" not in out


def test_a_fresh_report_for_another_day_is_not_todays(tmp_path):
    out = _run(tmp_path, "*YOLO 2026-01-01: OK*\nold\n", age_hours=0)
    assert "NOT TODAY'S" in out
    assert "2026-01-01" in out
    assert "old" not in out


def test_an_empty_report_says_so(tmp_path):
    assert "REPORT IS EMPTY" in _run(tmp_path, "")
