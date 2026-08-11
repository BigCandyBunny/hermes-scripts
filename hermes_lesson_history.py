#!/usr/bin/env python3
"""Collect the Daily learning drip's lesson history as pre-run context.

Installed on vm-225 at $HERMES_HOME/scripts/, attached to the agent-mode job:

    export HERMES_HOME=/home/leif/projects/hermes
    hermes cron edit d77296b45c30 --script hermes_lesson_history.py

On an agent job (no --no-agent) the script's stdout is injected into the prompt
each run under "## Script Output" (cron/scheduler.py:2464-2484). That is the
only durable cross-run recall a cron job has: `skip_memory=True` is passed
unconditionally at scheduler.py:3517 — "Cron system prompts would corrupt user
representations" — so the memory tool is dead for cron by design, and no
`memory.provider` setting revives it.

The job also carries context_from pointed at itself, which supplies the FULL
text of the single most recent lesson. The two are complementary and both are
wanted: context_from gives depth on where the curriculum just was, this gives
breadth over everything before it, for a few hundred tokens.

CRITICAL: this script must never print nothing. A cron script that produces
empty stdout makes the scheduler skip the AI call entirely (scheduler.py:2481),
so an empty history would not start a fresh curriculum — it would silence the
drip permanently. The no-history case prints an explicit line saying so.

Author: Leif Naess
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

JOB_ID = os.environ.get("LESSON_JOB_ID", "d77296b45c30")
HERMES_HOME = Path(os.environ.get("HERMES_HOME", "/home/leif/projects/hermes"))
OUTPUT_DIR = Path(os.environ.get("LESSON_OUTPUT_DIR",
                                 HERMES_HOME / "cron" / "output" / JOB_ID))
LIMIT = int(os.environ.get("LESSON_HISTORY_LIMIT", "60"))
MAX_TITLE = 120
HEADING_WINDOW = 12   # non-blank lines searched for a heading before giving up

_BOLD = re.compile(r"^\*\*(.+?)\*\*\s*$")
_HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$")


def extract_title(doc: str) -> str | None:
    """The lesson's one-line identity, or None if the run said nothing.

    Split on the LAST '## Response', not the first. Since context_from was
    enabled, every stored output quotes the previous run's whole file — its
    '## Response' included — inside its own Prompt section, so the first
    occurrence is yesterday's lesson. Reading it would report the curriculum
    one step behind, forever, and look entirely correct doing it.

    A heading is searched for across a short window rather than taken from the
    first line: some runs open by thinking out loud about which lesson comes
    next, and the real heading follows a paragraph later."""
    _, sep, body = doc.rpartition("## Response")
    if not sep:
        return None
    prose: str | None = None
    for line in [ln.strip() for ln in body.splitlines()][:HEADING_WINDOW]:
        if not line or line == "[SILENT]":
            continue
        for pattern in (_BOLD, _HEADING):
            m = pattern.match(line)
            if m:
                return m.group(1).strip()
        # Off-format lesson: remember the first prose line, but keep looking —
        # a heading further down beats a preamble sentence.
        if prose is None:
            prose = line if len(line) <= MAX_TITLE else line[:MAX_TITLE - 1].rstrip() + "…"
    return prose


def format_history(entries: list[tuple[str, str]], limit: int) -> str:
    if not entries:
        return ("There are no previous lessons on record — this is lesson 1. "
                "Start the curriculum at the beginning.")
    kept = entries[-limit:]
    lines = [f"Lessons already taught ({len(kept)} of {len(entries)} on record), oldest first.",
             "Do NOT repeat any of these; continue the progression from the last one.",
             ""]
    lines += [f"{n}. {date} — {title}" for n, (date, title) in enumerate(kept, 1)]
    return "\n".join(lines)


def collect(output_dir: Path) -> list[tuple[str, str]]:
    """(date, title) oldest first. Filenames are YYYY-MM-DD_HH-MM-SS.md, so a
    plain name sort is chronological and needs no stat() call."""
    entries: list[tuple[str, str]] = []
    for f in sorted(output_dir.glob("*.md")):
        try:
            title = extract_title(f.read_text(encoding="utf-8"))
        except OSError:
            continue
        if title:
            entries.append((f.name[:10], title))
    return entries


def main() -> int:
    try:
        entries = collect(OUTPUT_DIR) if OUTPUT_DIR.is_dir() else []
    except OSError as exc:
        # Speak, don't die: a readable error reaches the model as Script Error
        # and gets reported, where a crash would only surface as a failed job.
        print(f"Could not read lesson history from {OUTPUT_DIR}: {exc}")
        return 0
    print(format_history(entries, LIMIT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
