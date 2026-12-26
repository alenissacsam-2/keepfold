"""The always tier, the owner's own safety lines right after Core in
every prime, and the warm hook's rank (words by default, byte for byte the cold hook's)."""

from __future__ import annotations

import json
import shutil
from datetime import UTC, datetime

import pytest
from test_warm_hook import calls, cfg, hook, payload, up  # noqa: F401  (fixtures)

from keepfold import brain_host, loop_eval, prime, prime_hook, semantic, xray
from keepfold.app import brain
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
NOW = datetime(2026, 11, 20, 12, tzinfo=UTC)
PREFS = (
    "# Preferences\n\n## Coding\n- Type hints in every Python example ^c-aaaaa\n"
    "- Short answers with bullet points ^c-bbbbb\n"
    "## Personal\n- Vegetarian ^c-ccccc\n- Allergic to peanuts ^c-ddddd\n"
    "- Unwinds with evening runs ^c-eeeee\n"
)


def _me(root, page, text):
    (root / "me").mkdir(exist_ok=True)
    (root / "me" / f"{page}.md").write_text(text, encoding="utf-8")


def _guess(page, cid):
    return {
        "kind": "change",
        "day": "2026-11-19",
        "session": "s1",
        "payload": {"change": {"id": page, "kind": "me", "tier": "agent", "claim": cid}},
    }


def _core(root, prompt="Set up a Python project", events=(), **kw):
    xr: dict = {}
    parts, left = prime.core(Vault(root), prompt, list(events), NOW, xr=xr, **kw)
    return parts, left, xr


def _block(parts, head):
    return next((p for p in parts if p.startswith(f"## {head}\n")), "")


@pytest.mark.parametrize(
    "line",
    [
        "Allergic to peanuts",
        "Lactose intolerant",
        "Vegetarian",
        "Keto diet on weekdays",
        "Uses a screen reader",
        "Diabetic: carry insulin",
        "Personal: Coeliac",
        "Dyslexia",
        "Medical: asthma, has an inhaler",
        "Colour-blind (red-green)",
    ],
)
def test_always_match_names_safety_needs(line):
    assert prime.always_match(line)


@pytest.mark.parametrize(
    "line",
    [
        "Short answers with bullet points",
        "VS Code is my editor",
        "Studies medicine notes late",
        "Accessible explanations",
        "Gadget budget under 80k INR",
        "A blind spot in DP",
    ],
)
def test_always_match_leaves_other_lines(line):
    assert not prime.always_match(line)


def test_safety_lines_follow_core_and_leave_preferences(tmp_path):
    _me(tmp_path, "core", "# Core\n\n## Core\n- Write in British English\n")
    _me(tmp_path, "profile", "---\nsummary: CS student in Kochi.\n---\n# Profile\n")
    _me(tmp_path, "preferences", PREFS)
    parts, _, xr = _core(tmp_path)
    heads = [p.split("\n", 1)[0] for p in parts]
    assert heads[:3] == ["## Core", f"## {prime.ALWAYS_HEAD}", "## Profile"]
    always = _block(parts, prime.ALWAYS_HEAD)
    assert always == f"## {prime.ALWAYS_HEAD}\n" + prime._wrap(
        "me", "- [Personal] Allergic to peanuts\n- [Personal] Vegetarian"
    )  # newest first
    prefs = _block(parts, "Preferences")
    assert "peanuts" not in prefs and "Vegetarian" not in prefs and "Type hints" in prefs
    assert xr["served"]["always"] == ["^c-ddddd", "^c-ccccc"]
    assert "^c-ddddd" not in xr["served"]["preferences"] + xr["trimmed"]["preferences"]


def _always(root) -> list[str]:
    return [
        ln for ln in _block(_core(root)[0], prime.ALWAYS_HEAD).splitlines() if ln.startswith("- ")
    ]


@pytest.mark.parametrize(("pad", "n"), [(0, 3), (60, 2)])
def test_the_always_block_is_whole_lines_within_its_caps(tmp_path, pad, n):
    """Five short lines: ALWAYS_LINES of them; five of 90 chars: two fit ALWAYS_MAX."""
    lines = [f"- Allergic to item {i}{'x' * pad} ^c-a{c}aaa\n" for i, c in enumerate("bcdef")]
    _me(tmp_path, "preferences", "# P\n\n## Health\n" + "".join(lines))
    served = _always(tmp_path)
    assert len(served) == n and len("\n".join(served)) <= prime.ALWAYS_MAX
    assert all(
        ln.endswith(("item 4", "item 3", "item 2")[k] + "x" * pad) for k, ln in enumerate(served)
    )  # newest first, never cut


def test_a_guess_a_muted_line_and_a_withheld_page_stay_out(tmp_path):
    _me(tmp_path, "preferences", PREFS + "- Allergic to shellfish ^c-fffff\n")
    xray.set_flag(Vault(tmp_path), "mute", "^c-ccccc", True)  # the owner muted Vegetarian
    parts, _, xr = _core(tmp_path, events=[_guess("preferences", "c-fffff")])
    always = _block(parts, prime.ALWAYS_HEAD)
    assert "peanuts" in always
    assert "shellfish" not in always and "Vegetarian" not in always
    text = "\n\n".join(parts)
    assert "Vegetarian" not in text  # muted: nowhere
    assert xr["served"]["always"] == ["^c-ddddd"]
    parts, _, xr = _core(tmp_path, withheld={"preferences"})
    assert not _block(parts, prime.ALWAYS_HEAD) and "always" not in {
        k for k, v in xr["served"].items() if v
    }


def test_a_private_page_or_an_agent_profile_section_stays_out(tmp_path):
    _me(tmp_path, "preferences", "---\nprivate: true\n---\n" + PREFS)
    assert not _block(_core(tmp_path)[0], prime.ALWAYS_HEAD)
    _me(tmp_path, "preferences", PREFS)
    parts, _, _ = _core(tmp_path, allow=lambda p, h: h != "personal")
    assert "peanuts" not in "\n\n".join(parts)


def test_a_core_line_is_not_repeated(tmp_path):
    _me(tmp_path, "core", "# Core\n\n## Core\n- Allergic to peanuts\n")
    _me(tmp_path, "preferences", PREFS)
    parts, _, _ = _core(tmp_path)
    assert "\n\n".join(parts).count("peanuts") == 1
    assert "Vegetarian" in _block(parts, prime.ALWAYS_HEAD)


def test_ranking_never_pushes_it_out_and_prime_stays_within_2000(tmp_path):
    many = "".join(f"- Python habit number {i} with type hints and ruff\n" for i in range(80))
    _me(tmp_path, "preferences", PREFS + "## Coding more\n" + many)
    root = tmp_path
    (root / ".keepfold").mkdir(exist_ok=True)
    # ranking, not speed: a cold runner may take longer than the hook's BUDGET
    text, _ = prime_hook._light(
        root, "Set up a Python project with type hints", None, budget=30
    )  # ranking, not speed: a cold runner may take longer than BUDGET
    assert "Allergic to peanuts" in text and len(text) <= prime.PRIME_MAX


def test_words_rank_ignores_a_warm_embedder(tmp_path, monkeypatch):
    _me(tmp_path, "preferences", PREFS)
    monkeypatch.setattr(semantic, "_embedder", loop_eval.FakeEmbed())
    words = _core(tmp_path, rank="words")
    meaning = _core(tmp_path, rank="meaning")
    assert words[2]["rank"] == "words" and meaning[2]["rank"] == "meaning"
    monkeypatch.setattr(semantic, "_embedder", None)
    cold = _core(tmp_path, rank="meaning")
    assert cold[2]["rank"] == "words" and cold[0] == words[0]


@pytest.fixture
def two(root, tmp_path):
    """Two identical vaults with safety lines: one for the cold run, one for the warm."""
    _me(root, "preferences", PREFS)
    return root, shutil.copytree(root, tmp_path / "warm")


@pytest.mark.parametrize("warm_embedder", [False, True])
def test_warm_equals_cold_with_the_always_block(
    two,
    up,  # noqa: F811
    calls,  # noqa: F811
    monkeypatch,
    capsys,
    warm_embedder,
):
    """No embedder (and, with prime.rank at its default, a warm one too): byte for byte."""
    monkeypatch.setattr(brain_host, "_clock", lambda: 0.0)  # a stalled runner cannot make it "lost"
    cold_root, warm_root = two
    prompt = "Suggest a quick dinner I can cook in 20 minutes"
    cold = hook(monkeypatch, capsys, payload(prompt), cold_root)
    assert calls == [True] and "Allergic to peanuts" in cold
    if warm_embedder:
        monkeypatch.setattr(semantic, "_embedder", loop_eval.FakeEmbed())
    up(warm_root)
    warm = hook(monkeypatch, capsys, payload(prompt), warm_root)
    assert calls == [True, False] and warm == cold
    ctx = json.loads(warm)["hookSpecificOutput"]["additionalContext"]
    assert ctx.index(f"## {prime.ALWAYS_HEAD}") < ctx.index("## Preferences")
    for r in (cold_root, warm_root):
        row = xray.rows(Vault(r))[-1]
        assert row["rank"] == "words" and row["served"]["always"] == ["^c-ddddd", "^c-ccccc"]


def _req(root):
    return {
        "op": "prime",
        "client": "claude-code",
        "raw": payload("Plan a dinner"),
        "cwd": None,
        "project": None,
        "vault_env": str(root),
        "budget_ms": 3000,
    }


def test_the_app_answer_says_its_rank_and_kicks_a_warm_up(root, home, monkeypatch):
    _me(root, "preferences", PREFS)
    cfg(home, f"vault: {json.dumps(str(root))}\nprime: {{rank: meaning}}\n")
    kicked = []
    monkeypatch.setattr(semantic, "embedder_at", lambda r: kicked.append(r))
    got, row = brain.prime(root, _req(root))
    assert got["ok"] and got["rank"] == "words" and set(row) == {"c", "ms"}
    for _ in range(200):  # the warm-up thread
        if kicked and not brain_host._WARMING.locked():
            break
        brain_host.time.sleep(0.01)
    assert kicked == [root]
    monkeypatch.setattr(semantic, "_embedder", loop_eval.FakeEmbed())
    got, _ = brain.prime(root, {**_req(root), "raw": payload("Plan a dinner", sid="chat-2")})
    assert got["rank"] == "meaning" and xray.rows(Vault(root))[-1]["rank"] == "meaning"
    assert len(kicked) == 1  # warm: no second kick


def test_the_default_rank_is_words_and_kicks_nothing(root, home, monkeypatch):
    cfg(home, f"vault: {json.dumps(str(root))}\n")
    kicked = []
    monkeypatch.setattr(semantic, "embedder_at", lambda r: kicked.append(r))
    monkeypatch.setattr(semantic, "_embedder", loop_eval.FakeEmbed())
    got, _ = brain.prime(root, _req(root))
    assert got["rank"] == "words" and not kicked
