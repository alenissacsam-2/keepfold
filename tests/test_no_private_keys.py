"""No tracked file holds private key material (design): the Business license private key
stays on the owner's machine (ee/tools/issue_key.py keygen writes it outside the repo). The
patterns are assembled from parts so this file does not match itself."""

import base64
import json
import re
import subprocess
import time
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
PEM = re.compile("-----BEGIN [A-Z ]*" + "PRIVATE" + " KEY-----")
# a 32-byte key (base64 or hex) assigned to a private-looking name, in code, JSON or YAML;
# a name ending in sha256/hash/digest holds a public commitment (MemLife's sealed seed_sha256).
# The name starts at a word start and is bounded: unbounded [\w-]* around the alternation
# backtracks for ever on a fixture's 300k-character run (tests/fixtures/memimport/letta)
RAW = re.compile(r"""(?ix)(?<![\w-])["']?[\w-]{0,64}(?:priv|signing[_-]?key|seed)[\w-]{0,64}
                     (?<!sha256)(?<!hash)(?<!digest)["']?\s*[:=]\s*
                     ["'](?:[A-Za-z0-9+/_-]{43}={0,2}|[0-9a-f]{64})["']""")
# fake keys on purpose: the cases for vault.scan_secrets
FAKES = {"tests/test_vault.py"}
SAMPLES = {
    "pem": "-----BEGIN " + "PRIVATE" + " KEY-----\nMC4C\n",
    "named": 'private_key = "' + "A" * 43 + '="',
    "json": '{"signing-key": "' + "ab" * 32 + '"}',
}


def tracked() -> list[Path]:
    try:
        out = (
            subprocess.run(
                ["git", "-C", str(REPO), "ls-files", "-z"], capture_output=True, check=True
            )
            .stdout.decode()
            .split("\0")
        )
    except OSError, subprocess.CalledProcessError:
        pytest.skip("not a git checkout")
    return [REPO / p for p in out if p]


def test_the_patterns_catch_what_they_should():
    assert (
        PEM.search(SAMPLES["pem"]) and RAW.search(SAMPLES["named"]) and RAW.search(SAMPLES["json"])
    )
    assert not RAW.search('public_key = "' + "A" * 43 + '="')
    assert not RAW.search('"seed_sha256": "' + "ab" * 32 + '"')
    assert RAW.search('"seed": "' + "ab" * 32 + '"')


def test_no_tracked_file_holds_private_key_material():
    hits = []
    for p in tracked():
        try:
            text = p.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            continue  # a binary or a file deleted in the working tree
        if p.relative_to(REPO).as_posix() in FAKES:
            continue
        if PEM.search(text) or RAW.search(text):
            hits.append(str(p.relative_to(REPO)))
    assert not hits, f"private key material in tracked files: {hits}"


def test_keys_json_holds_only_public_keys():
    for p in REPO.glob("ee/*/src/*/keys.json"):
        data = json.loads(p.read_text(encoding="utf-8") or "{}")
        for kid, value in data.items():
            assert not re.search(r"(?i)priv|secret|seed", kid), f"{p.name}: {kid}"
            assert len(base64.b64decode(value, validate=True)) == 32, f"{p.name}: {kid}"


def test_a_long_word_run_is_scanned_fast():
    # tests/fixtures/memimport/letta has a 300k-character run; the old unbounded name pattern
    # backtracked on it for ever and hung the core suite
    run = "a" * 150_000 + "seed" + "b" * 150_000
    t = time.process_time()  # CPU time: a loaded box does not count
    assert not RAW.search(run) and not RAW.search(run + ' = "' + "A" * 43 + '="')
    assert time.process_time() - t < 2
