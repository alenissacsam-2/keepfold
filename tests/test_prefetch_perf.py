"""R56 gate: a prefetched `keepfold_prime(related_only=true)`, as an MCP tool call in the brain
(request in to result out, scripts/bench_scale.py `prefetch_lat`), has a p75 under 15 ms on a
modest synthetic vault. The 10k-page numbers are in docs/benchmarks/scale.md. Run alone:
`uv run pytest -m perf tests/test_prefetch_perf.py`."""

import importlib.util
import shutil
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "bench_scale.py"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "vault_mini"

pytestmark = pytest.mark.usefixtures("home")


@pytest.mark.slow
@pytest.mark.perf
def test_a_prefetched_prime_p75_is_under_15_ms(tmp_path, capsys):
    spec = importlib.util.spec_from_file_location("bench_scale", SCRIPT)
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.vault import Vault

    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    bench.scale_vault(root, 2000)
    Index(Vault(root), Catalog.load(Vault(root)))  # the store a brain starts from
    got = bench.prefetch_lat(root, 20)
    with capsys.disabled():
        print(
            "\nprefetched prime, 2,000 pages, hit / miss p50 p75 p95 ms: "
            + " / ".join(
                " ".join(f"{got[k][m]:.1f}" for m in ("p50_ms", "p75_ms", "p95_ms"))
                for k in ("hit", "miss")
            )
        )
    assert got["hit"]["p75_ms"] < 15, got["hit"]
    assert got["hit"]["p50_ms"] < got["miss"]["p50_ms"]
