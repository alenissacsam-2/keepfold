"""X4.9: hard-kill a real writer process in the middle of a multi-page operation, 200 times
(relink) and 50 times (catalog merge); the next vault lock must leave the vault exactly as before
the operation or exactly as after it, never a mix, with no journal. An atomic-write temp file a
kill orphans is removed by `sweep_tmp`."""

import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from keepfold.vault import Vault
from keepfold.vault.txn import TXN_DIR

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
SRC = Path(__file__).parent.parent / "src"

# The child alternates the operation and its undo, each inside one `Vault.transaction`, so
# every state it passes through is the full before or the full after.
CHILD = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from keepfold import relink
from keepfold.catalog import Catalog
from keepfold.vault import Vault

root, op, iters = Path(sys.argv[2]), sys.argv[3], int(sys.argv[4])
v = Vault(root)


def files():
    return {p: p.read_bytes() for p in root.rglob("*")
            if p.is_file() and not {".git", ".keepfold"} & set(p.relative_to(root).parts)}


def run_op():
    if op == "relink":
        relink.run(v, dry_run=False)
    else:
        Catalog.load(v).merge("arrays-basics", "two-pointers")


before = files()
print("ready", flush=True)
n = 0
while not iters or n < iters:
    with v.transaction():
        run_op()
    n += 1
    if iters and n == iters:
        break
    with v.transaction():
        for p in files().keys() - before.keys():
            v.remove(p)
        for p, data in before.items():
            if p.read_bytes() != data:
                v.write_text(p, data.decode("utf-8"))
"""


def tree(root: Path) -> dict[str, bytes]:
    skip = {".git", ".keepfold"}
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and not skip & set(p.relative_to(root).parts)
    }


def start(script: Path, root: Path, op: str, iters: int) -> subprocess.Popen:
    cmd = [sys.executable, "-I", str(script), str(SRC), str(root), op, str(iters)]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


@pytest.mark.slow
@pytest.mark.parametrize(("op", "runs"), [("relink", 200), ("merge", 50)])
def test_a_killed_writer_leaves_the_vault_before_or_after(tmp_path, op, runs):
    script = tmp_path / "child.py"
    script.write_bytes(CHILD.encode())
    root, ref = tmp_path / "vault", tmp_path / "ref"
    shutil.copytree(FIXTURE, root)
    shutil.copytree(FIXTURE, ref)
    if op == "relink":  # the fixture has nothing to relink: add the pages relink's own tests use
        from test_relink import _vault

        _vault(root), _vault(ref)
    before = tree(root)
    done = start(script, ref, op, 1)  # one unkilled pass gives the after state
    assert done.wait(60) == 0, done.stderr.read()
    after = tree(ref)
    assert after != before, "the operation changes nothing, so the test proves nothing"
    changed = {p for p in before if before[p] != after.get(p)} | after.keys() - before.keys()
    assert len(changed) > 1, "needs a multi-page operation"

    rng, seen, orphans = random.Random(409), {"before": 0, "after": 0}, 0
    for i in range(runs):
        proc = start(script, root, op, 0)
        assert proc.stdout.readline().strip() == "ready", proc.stderr.read()
        time.sleep(rng.uniform(0, 0.15))
        proc.kill()
        proc.wait()
        proc.stdout.close()
        proc.stderr.close()
        with Vault(root).lock():  # takes the lock: recovery runs here
            pass
        orphans += Vault(root).tmp_left(older_than=-1)  # a kill mid-write leaves a temp file
        for _ in range(40):  # Windows may hold a killed process's file a moment longer
            Vault(root).sweep_tmp(older_than=-1)
            if Vault(root).tmp_left(older_than=-1) == 0:
                break
            time.sleep(0.05)
        assert Vault(root).tmp_left(older_than=-1) == 0, f"run {i}: the sweep left a temp file"
        now = tree(root)
        state = "before" if now == before else "after" if now == after else None
        assert state, (
            f"run {i} (seed 409) left a mix: {sorted(p for p in now if now[p] != before.get(p))}"
        )
        seen[state] += 1
        assert not (root / TXN_DIR).exists(), f"run {i} left the journal"
        # next run starts from before, whatever state the kill left
        if state == "after":
            for p in now.keys() - before.keys():
                (root / p).unlink()
            for p, data in before.items():
                (root / p).write_bytes(data)
    print(op, seen, "orphan temp files swept:", orphans)
