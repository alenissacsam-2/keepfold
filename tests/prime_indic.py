"""X2.14: real token counts of the prime's blocks in Hindi and Malayalam against the English twin.

`measure(root, tokenizer_json)` builds one vault per language (tests/fixtures/prime_indic/texts.json:
the same three notes, one goal and one preference, written in each language), runs five prompts on
keepfold_prime and counts the tokens of the returned context with a real tokenizer. Tokens per
character of each language divided by English's is the ratio the bar reads. Shared by
scripts/measure_indic_tokens.py and tests/test_prime_indic.py. Nothing is downloaded: the tokenizer
is a local tokenizer.json and the embedder is the test FakeEmbed."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

from tokenizers import Tokenizer

TESTS = Path(__file__).parent
if str(TESTS) not in sys.path:  # prime_golden's Core, conftest's FakeEmbed
    sys.path.insert(0, str(TESTS))

TEXTS = json.loads((TESTS / "fixtures" / "prime_indic" / "texts.json").read_text("utf-8"))
LANGS = ("en", "hi", "ml")


def build(root: Path, lang: str):
    """A fresh vault at `root` with `lang`'s pages, goal and preference; returns the server Core."""
    from keepfold import cli
    from keepfold.vault import Vault
    from prime_golden import Core, _goal

    cli._init(root, layout="legacy")
    c = Core(Vault(root))
    t = TEXTS[lang]
    for p in t["pages"]:
        c.do("keepfold_add", kind="note", title=p["title"], fields={"summary": p["summary"]})
    _goal(c, t["goal"])
    _goal(c, t["preference"], "preferences", "Coding")
    return c


def measure(root: Path, tokenizer_json: Path) -> dict:
    """{lang: {chars, tokens, tokens_per_char}, ratio: {hi, ml}} over each language's prompts."""
    from conftest import FakeEmbed

    from keepfold import semantic

    tok = Tokenizer.from_file(str(tokenizer_json))
    rows: dict = {}
    with (
        mock.patch.object(semantic, "_embedder", FakeEmbed()),
        mock.patch("pathlib.Path.home", classmethod(lambda cls: root / "home")),
    ):
        for lang in LANGS:
            c = build(root / lang, lang)
            chars = tokens = 0
            for prompt in TEXTS[lang]["prompts"]:
                ctx = c(f"{lang} {prompt}", "keepfold_prime", prompt=prompt)["context"]
                chars += len(ctx)
                tokens += len(tok.encode(ctx).ids)
            rows[lang] = {"chars": chars, "tokens": tokens, "tokens_per_char": tokens / chars}
    en = rows["en"]["tokens_per_char"]
    rows["ratio"] = {lang: rows[lang]["tokens_per_char"] / en for lang in ("hi", "ml")}
    return rows
