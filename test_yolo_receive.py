"""Tests for yolo_receive.py: three requests taken, anything else refused.

The script is run as a process against a temporary HOME, both ways it is
reached: by its path, and as the key's forced command, where sshd puts what
the client asked for in SSH_ORIGINAL_COMMAND and passes no arguments.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).with_name("yolo_receive.py")
PROG = "~/projects/hermes/scripts/yolo_receive.py"
TODAY = dt.datetime.now(dt.UTC).date()
REPORT = b"*YOLO 2026-12-12: OK*\n\npaper 1.00\n"


def _run(
    home: Path, words: str, stdin: bytes = b"", forced: bool = True
) -> subprocess.CompletedProcess[bytes]:
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}
    argv = [sys.executable, str(SCRIPT)]
    if forced:
        env["SSH_ORIGINAL_COMMAND"] = f"{PROG} {words}".rstrip()
    else:
        argv += words.split()
    return subprocess.run(argv, env=env, input=stdin, capture_output=True, check=False)


def _files(home: Path) -> list[str]:
    return sorted(str(p.relative_to(home)) for p in home.rglob("*") if p.is_file())


def _hermes(home: Path, code: int = 0) -> Path:
    """A hermes that records its arguments and HERMES_HOME."""
    log = home / "hermes.log"
    exe = home / ".local" / "bin" / "hermes"
    exe.parent.mkdir(parents=True)
    exe.write_text(
        f'#!/bin/sh\necho "$HERMES_HOME $*$SSH_ORIGINAL_COMMAND" >> "{log}"\nexit {code}\n'
    )
    exe.chmod(0o755)
    return log


@pytest.mark.parametrize("forced", [True, False])
def test_a_report_lands_where_the_digest_reads_it(tmp_path, forced):
    out = _run(tmp_path, f"report {len(REPORT)}", REPORT, forced)
    assert out.returncode == 0, out.stderr
    assert _files(tmp_path) == [".hermes/yolo-daily.md"]
    assert (tmp_path / ".hermes/yolo-daily.md").read_bytes() == REPORT


@pytest.mark.parametrize("sent", [REPORT[:-1], b"", REPORT + b"x"])
def test_a_transfer_of_the_wrong_size_leaves_the_previous_report(tmp_path, sent):
    # a dropped connection looks like the end of the file
    old = tmp_path / ".hermes" / "yolo-daily.md"
    old.parent.mkdir()
    old.write_bytes(b"yesterday")
    out = _run(tmp_path, f"report {len(REPORT)}", sent)
    assert out.returncode != 0
    assert b"bytes" in out.stderr
    assert old.read_bytes() == b"yesterday"
    assert _files(tmp_path) == [".hermes/yolo-daily.md"]


def test_a_backup_keeps_its_bytes_and_its_day(tmp_path):
    data = bytes(range(256)) * 40
    out = _run(tmp_path, f"backup {TODAY} {len(data)}", data)
    assert out.returncode == 0, out.stderr
    assert _files(tmp_path) == [f"backups/yolo/yolo-{TODAY}.db"]
    assert (tmp_path / f"backups/yolo/yolo-{TODAY}.db").read_bytes() == data


def test_a_backup_keeps_the_newest_thirty_and_touches_nothing_else(tmp_path):
    d = tmp_path / "backups" / "yolo"
    d.mkdir(parents=True)
    for n in range(1, 33):
        (d / f"yolo-{TODAY - dt.timedelta(days=n)}.db").write_bytes(b"x")
    (d / "yolo.v6.bak.db").write_bytes(b"x")
    assert _run(tmp_path, f"backup {TODAY} 1", b"y").returncode == 0
    want = [f"yolo-{TODAY - dt.timedelta(days=n)}.db" for n in range(30)]
    assert sorted(p.name for p in d.iterdir()) == sorted([*want, "yolo.v6.bak.db"])


@pytest.mark.parametrize("days", [-1, 1])
def test_a_backup_for_another_day_is_refused(tmp_path, days):
    # else the sender could replace the history, or age it out with future days
    out = _run(tmp_path, f"backup {TODAY + dt.timedelta(days=days)} 1", b"y")
    assert out.returncode != 0
    assert b"today" in out.stderr
    assert _files(tmp_path) == []


def test_a_cut_off_backup_prunes_nothing(tmp_path):
    d = tmp_path / "backups" / "yolo"
    d.mkdir(parents=True)
    for n in range(1, 33):
        (d / f"yolo-{TODAY - dt.timedelta(days=n)}.db").write_bytes(b"x")
    assert _run(tmp_path, f"backup {TODAY} 9", b"y").returncode != 0
    assert len(list(d.iterdir())) == 32


def test_an_alert_runs_the_one_job(tmp_path):
    log = _hermes(tmp_path)
    assert _run(tmp_path, "alert").returncode == 0
    assert log.read_text() == f"{tmp_path}/projects/hermes cron run 47f8ecf21eb1\n"


def test_a_failed_alert_fails(tmp_path):
    _hermes(tmp_path, code=3)
    assert _run(tmp_path, "alert").returncode != 0


@pytest.mark.parametrize(
    "words",
    [
        "",
        "shell",
        "report",
        "report x",
        "report -1",
        "report 0",
        "report 999999999999",
        "report 1 ../../.ssh/authorized_keys",
        "backup 1",
        "backup ../../.ssh/authorized_keys 1",
        "alert; touch pwned",
        "alert deadbeef",
    ],
)
def test_anything_else_is_refused_and_writes_nothing(tmp_path, words):
    log = _hermes(tmp_path)
    before = _files(tmp_path)
    out = _run(tmp_path, words, b"y")
    assert out.returncode != 0
    assert b"refused" in out.stderr
    assert _files(tmp_path) == before
    assert not log.exists()


@pytest.mark.parametrize(
    "asked",
    [
        "bash -i",
        "scp -t ~/.ssh/authorized_keys",
        "/usr/lib/openssh/sftp-server",
        "cat /etc/passwd",
    ],
)
def test_a_command_of_the_clients_own_is_refused(tmp_path, asked):
    env = {
        "HOME": str(tmp_path),
        "PATH": "/usr/bin:/bin",
        "SSH_ORIGINAL_COMMAND": asked,
    }
    out = subprocess.run(
        [sys.executable, str(SCRIPT)],
        env=env,
        input=b"",
        capture_output=True,
        check=False,
    )
    assert out.returncode != 0
    assert b"refused" in out.stderr
    assert out.stdout == b""


def test_the_script_is_executable():
    # the client runs it by its path until the key is limited
    assert os.access(SCRIPT, os.X_OK)


def test_a_size_over_the_cap_is_refused_before_reading(tmp_path):
    # by its size, not by the byte count that follows
    out = _run(tmp_path, "report 100000001", b"y")
    assert out.returncode != 0
    assert b"is not a size" in out.stderr


def test_a_reader_of_the_old_report_never_sees_the_new_one_half_written(tmp_path):
    # renamed into place: whoever has the old file open keeps all of it
    old = tmp_path / ".hermes" / "yolo-daily.md"
    old.parent.mkdir()
    old.write_bytes(b"yesterday")
    with old.open("rb") as reader:
        assert _run(tmp_path, f"report {len(REPORT)}", REPORT).returncode == 0
        assert reader.read() == b"yesterday"
    assert old.read_bytes() == REPORT
