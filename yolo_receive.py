#!/usr/bin/env python3
"""Take yolo's report, ledger copy and alert over ssh, and nothing else.

Written to be a key's forced command (`restrict,command=` in authorized_keys),
so that the login carries no shell, no scp and no port forward. It accepts:

    report <bytes>               stdin to ~/.hermes/yolo-daily.md
    backup <YYYY-MM-DD> <bytes>  stdin to ~/backups/yolo/yolo-<day>.db
    alert                        run Hermes' YOLO job on its next tick

As a forced command it gets no arguments: sshd puts the client's request in
SSH_ORIGINAL_COMMAND. Called by its path, it reads its arguments. Either way
the first word is the program and is ignored, so the same line works both ways.

The byte count is there because a dropped connection looks like the end of the
file. A backup is taken for today (UTC) only: with any day allowed, the sender
could replace the history, or age it out at once with future days. Sending a
bad copy every day still ages it out in 30.

Author: Leif Naess
"""

from __future__ import annotations

import datetime as dt
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import NoReturn

KEEP = 30
MAX_BYTES = 100_000_000
HERMES_JOB = "47f8ecf21eb1"  # "YOLO daily report"
_COPY = re.compile(r"yolo-\d{4}-\d{2}-\d{2}\.db")


def _refuse(why: str) -> NoReturn:
    sys.exit(f"yolo_receive: refused: {why}")


def _size(word: str) -> int:
    if not re.fullmatch(r"[0-9]{1,12}", word) or not 1 <= int(word) <= MAX_BYTES:
        _refuse(f"{word!r} is not a size from 1 to {MAX_BYTES} bytes")
    return int(word)


def _receive(target: Path, size: int) -> None:
    """Write exactly `size` bytes of stdin to `target`, renamed into place."""
    data = sys.stdin.buffer.read(size + 1)
    if len(data) != size:
        got = "more" if len(data) > size else len(data)
        _refuse(f"expected {size} bytes, got {got}; {target} unchanged")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(target)


def _prune(folder: Path) -> None:
    """Delete all but the newest KEEP daily copies; leave any other file."""
    copies = sorted(p for p in folder.iterdir() if _COPY.fullmatch(p.name))
    for p in copies[:-KEEP]:
        p.unlink()


def main(words: list[str], home: Path) -> int:
    """Carry out one request.

    Args:
        words: The request, the program's name first.
        home: The home directory the files live in.

    Returns:
        The exit code; a refusal exits 1 with its reason on stderr.

    Author: Leif Naess
    """
    match words[1:]:
        case ["report", size]:
            _receive(home / ".hermes" / "yolo-daily.md", _size(size))
        case ["backup", day, size]:
            today = dt.datetime.now(dt.UTC).date().isoformat()
            if day != today:
                _refuse(f"a backup is for today, {today}, not {day!r}")
            folder = home / "backups" / "yolo"
            _receive(folder / f"yolo-{today}.db", _size(size))
            _prune(folder)
        case ["alert"]:
            # the request is the sender's text; the job has no use for it
            env = {k: v for k, v in os.environ.items() if k != "SSH_ORIGINAL_COMMAND"}
            return subprocess.run(
                [home / ".local" / "bin" / "hermes", "cron", "run", HERMES_JOB],
                env={**env, "HERMES_HOME": str(home / "projects" / "hermes")},
                stdin=subprocess.DEVNULL,
                check=False,  # its exit code is the answer
            ).returncode
        case other:
            _refuse(f"{' '.join(other)!r} is not report, backup or alert")
    return 0


if __name__ == "__main__":
    asked = os.environ.get("SSH_ORIGINAL_COMMAND")
    sys.exit(main(sys.argv if asked is None else asked.split(), Path.home()))
