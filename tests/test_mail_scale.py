"""A big mailbox stays within bounds: a synthetic 2 GB .mbox (a few percent of it the owner's
sent mail) is imported with a peak of under 500 MB of memory and in under 10 minutes. The file
is written under tmp_path and the import runs in a child process whose peak is measured there.
KEEPFOLD_MBOX_MB sets the size in MB (default 2048)."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.slow
MB = int(os.environ.get("KEEPFOLD_MBOX_MB", "2048"))
PEAK_MB, SECONDS = 500, 600
SENT_EVERY = 20  # one message in 20 is the owner's (and so in 24 of the 96 months)
PROBE = Path(__file__).with_name("_mbox_probe.py")


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _date(n: int) -> str:
    """Spread over 8 years, as a real mailbox is: a month page then holds a month of mail."""
    m = n % 96
    return f"Mon, 2 {MONTHS[m % 12]} {2012 + m // 12} 09:{n % 60:02d}:00 +0000"


def _message(n: int, sent: bool) -> bytes:
    who = "me@example.com" if sent else f"person{n % 977}@example.org"
    labels = "Sent" if sent else "Inbox"
    body = (f"Line {n} about limits and series of the course. " * 90).strip()
    return (
        f"From {who} Mon Nov  2 09:00:00 2026\n"
        f"From: {who}\nTo: you@example.net\nSubject: Message {n}\n"
        f"Date: {_date(n)}\nMessage-ID: <{n}@example.org>\n"
        f"X-Gmail-Labels: {labels}\nContent-Type: text/plain; charset=utf-8\n\n{body}\n\n"
    ).encode()


def _write_mbox(path, size: int) -> int:
    n = 0
    with path.open("wb") as f:
        while f.tell() < size:
            n += 1
            f.write(_message(n, n % SENT_EVERY == 0))
    return n


def test_a_2_gb_mailbox_imports_within_500_mb_and_10_minutes(tmp_path, root_plain):
    box = tmp_path / "Sent.mbox"
    n = _write_mbox(box, MB * 2**20)
    t0 = time.perf_counter()
    out = subprocess.run(
        [sys.executable, str(PROBE), str(box), str(root_plain)],
        capture_output=True,
        text=True,
        timeout=SECONDS + 120,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)},
    )
    code = out.returncode  # not `out`: a failed assert would print the whole process object
    assert code == 0, out.stderr[-2000:]
    got = json.loads(out.stdout.strip().splitlines()[-1])
    print(got)  # shown with -s: the peak and the seconds
    assert got["read"] >= n - n // SENT_EVERY  # a skip reason for each message not the owner's
    assert got["items"] >= 24  # a page for each month the owner wrote in
    assert got["peak_mb"] < PEAK_MB, got
    assert time.perf_counter() - t0 < SECONDS, got
