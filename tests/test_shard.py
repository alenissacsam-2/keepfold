"""`--shard=I/N` (tests/conftest.py): each test file lands in exactly one shard."""

import subprocess
import sys
import zlib
from pathlib import Path

from conftest import shard_of

FILES = [f"tests/test_{n}.py" for n in range(200)]
HERE = Path(__file__).parent


def test_every_file_in_exactly_one_shard():
    for f in FILES:
        assert [i for i in (1, 2, 3) if shard_of(f"{f}::t[x]", 3) == i] == [shard_of(f, 3)]
    assert {shard_of(f, 3) for f in FILES} == {1, 2, 3}


def test_shard_follows_the_file_not_the_test():
    assert shard_of("a.py::t1", 3) == shard_of("a.py::Cls::t2", 3) == zlib.crc32(b"a.py") % 3 + 1


def _collected(*args: str) -> set[str]:
    out = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            *args,
            str(HERE / "test_shard.py"),
            str(HERE / "test_smoke.py"),
        ],
        capture_output=True,
        text=True,
        cwd=HERE.parent,
        check=False,
    ).stdout
    return {ln for ln in out.splitlines() if "::" in ln}


def test_shards_partition_the_unsharded_collection():
    whole = _collected()
    assert whole
    parts = [_collected(f"--shard={i}/3") for i in (1, 2, 3)]
    assert set().union(*parts) == whole
    assert sum(len(p) for p in parts) == len(whole)
