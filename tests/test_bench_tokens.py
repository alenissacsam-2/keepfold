"""scripts/bench_tokens.py on the tiny fixture with 2 prompts: a row per edition, no prime over
PRIME_MAX. Run as a subprocess: the script sets its own temp HOME for its whole process."""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from keepfold.prime import PRIME_MAX

SCRIPT = Path(__file__).parent.parent / "scripts" / "bench_tokens.py"


@pytest.mark.slow  # 30 s: the script builds a vault and three servers
def test_bench_tokens_table(tmp_path):
    md, js = tmp_path / "t.md", tmp_path / "t.json"
    subprocess.run(
        [
            sys.executable,
            str(SCRIPT),
            "--tmp",
            str(tmp_path / "run"),
            "--prompts",
            "2",
            "--out-md",
            str(md),
            "--out-json",
            str(js),
        ],
        check=True,
        timeout=300,
    )
    res = json.loads(js.read_text(encoding="utf-8"))
    text = md.read_text(encoding="utf-8")
    assert [r["profile"] for r in res["profiles"]] == [
        "Studying",
        "My own life and work",
        "My team or company",
    ]
    assert all(r["profile"] in text and r["prime"]["n"] == 2 for r in res["profiles"])
    assert all(r["prime"]["chars"]["max"] <= PRIME_MAX for r in res["profiles"])
    assert "ESTIMATES" in text and res["commit"] in text
