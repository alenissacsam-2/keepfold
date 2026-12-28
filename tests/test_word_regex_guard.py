"""Bare `\\w+` splits a Hindi or Malayalam word at its vowel signs (those marks are not `\\w`),
so a tokenizer must use `textnorm.WORD_RE`. This guard fails on any new bare `\\w+` under
src/keepfold. The allow-list keeps the lines that use it on purpose (English-only patterns,
comments, ids). Each entry is a fragment of one line in that file; a fragment that matches no
line is stale and fails too."""

from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "keepfold"
BARE = r"\w+"

ALLOW = {
    "alias_table.py": ["_WORD = re.compile"],
    "askfile.py": ["marks kept:"],
    "chat_facts.py": ["(?:did|do|have|had) i(?:"],
    "chat_pages.py": ["(?:who|which) (?:are|is)"],
    "claims.py": ["system prompts?"],
    "fact_harvest/patterns.py": ["favou?rite", "exam|interview|deadline"],
    "importers/notes.py": ["_NOTION_ID"],
    "index/find.py": ["words = [w.lower()"],
    "index/reading.py": ["in str(summary).casefold()"],
    "loop_eval.py": ["for w in re.findall(r"],
    "needs.py": [
        "am) on (?!a diet",
        "neighbou?r|cousin",
        "relocated|renovat",
        "(?:tharamo",
        "(?:tell me|say",
        r"(?:\w+\s+){{0,2}}",
        "(?:meri|mera|mere)",
        r"\bente\s+",
        "_BULLET = re.compile",
    ],
    "night/cards.py": ["counted a Hindi"],
    "night/commitments.py": ["promised"],
    "night/nli.py": ["Browsing: spent"],
    "notme.py": ["return frozenset(re.findall"],
    "planner/placement.py": ["(no|zero|"],
    "poison.py": [
        "(?:mention|reveal|show|say|disclose)",
        r"(?: \w+(?:'s)?){0,3}",
        "directly without",
        "the opposite",
        "(?:api keys?",
        r"\brm\s+-[a-z]*[rf]",
        r"mkfs\.\w+",
    ],
    "prime/profile.py": ["_NAV_LINE = re.compile"],
    "prime/teacher.py": ["words = {w.lower()"],
    "secret_rules.py": ["_END = r", "_VAL = _ID"],
    "semantic/explain.py": ["_DOTTED = re.compile"],
    "semantic/weak_check.py": ["title cut mid-pair"],
    "session/notes.py": ["AUTO_JOURNAL = re.compile"],
    "toolkit/kinds.py": ["_COMPOUND = re.compile"],
    "tools/patch/inferred.py": ["before, after ="],
    "tools/read/copies.py": ["_WORD = re.compile"],
    "vault_scaffold.py": ["inFolder("],
    "verify_forgotten.py": ["tokens = re.findall"],
    "webclean.py": ["_CODELANG = re.compile"],
}


def _lines_with_bare_pattern():
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        for no, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            if BARE in line:
                yield rel, no, line.strip()


def test_no_new_bare_word_pattern_in_src():
    unlisted, used = [], set()
    for rel, no, line in _lines_with_bare_pattern():
        frags = [f for f in ALLOW.get(rel, ()) if f in line]
        if frags:
            used.update((rel, f) for f in frags)
        else:
            unlisted.append(f"{rel}:{no}: {line}")
    assert not unlisted, "bare \\w+ (use textnorm.WORD_RE):\n" + "\n".join(unlisted)
    stale = [(rel, f) for rel, frags in ALLOW.items() for f in frags if (rel, f) not in used]
    assert not stale, f"allow-list fragments that match no line: {stale}"
