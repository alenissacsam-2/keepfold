"""The shell's Search page (keepfold.tui.pages.search): the matches of a fixture vault, private
pages never shown, the debounce and the generation counter, the keys, the states with nothing to
show, a golden frame, and hostile page text kept off the screen. No terminal, no network."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest
from conftest import note

from keepfold import index_store
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.tui import jobs
from keepfold.tui.boot import Ctx
from keepfold.tui.pages import search
from keepfold.tui.pages.search import Found, Hit
from keepfold.tui.state import Shell
from keepfold.vault import Vault

NOW = datetime(2026, 12, 30, 9, 41).timestamp()
GOLDEN = Path(__file__).parent / "fixtures" / "tui" / "search-120x34.txt"
HOUR_NS = 3600 * 10**9


def screen_text(frame) -> str:
    return "\n".join("".join(cell[0] for cell in row).rstrip() for row in frame.cells)


@pytest.fixture
def built(root):
    """The fixture vault plus a public page and a private one that both say 'zebracrossing', and
    a page with a hostile title; its store built, then forgotten as by a process that never
    opened it."""
    note(
        root,
        "notes/zebra.md",
        "id: zebra\ntitle: Zebra crossing notes\nkind: note\n",
        "A zebracrossing is where walkers have the way. Cars wait. See [[notes/other]].",
    )
    note(
        root,
        "notes/secret.md",
        "id: secret\ntitle: Secret zebracrossing\nkind: note\nprivate: true\n",
        "zebracrossing, private words that must never be listed",
    )
    note(
        root,
        "notes/evil.md",
        'id: evil\ntitle: "Evil \\e[31mred \\u202erev"\nkind: note\n',
        "evil zebracrossing \u202e text",
    )
    v = Vault(root)
    Index(v, Catalog.load(v))
    index_store.release_root(root)
    return root


@pytest.fixture(autouse=True)
def no_real_hub_config(monkeypatch):
    """The header reads the hub's config when joined: never the real one."""
    monkeypatch.setattr(Shell, "_hub_config", lambda self: None)
    monkeypatch.setattr(Shell, "vault_label", property(lambda self: "~/LearnerVault"))


def make_shell(root=None, *, joined=False) -> Shell:
    shell = Shell(Ctx(root=root, joined=joined), spawner=jobs.Spawner(threaded=False))
    shell.page = "search"
    return shell


def settle(shell, text: str, t: float = NOW) -> float:
    """Type `text`, let the debounce pass and the worker's answer land; returns the time."""
    shell.set_text(text, t)
    shell.tick(t)
    shell.tick(t + search.DEBOUNCE + 0.01)
    shell.spawner.pump()
    return t + search.DEBOUNCE + 0.01


def hit(page_id="a", title="A page", score: float | None = 0.5, text="Words in a page.") -> Hit:
    return Hit(page_id, title, score, "note", int(NOW * 1e9) - 5 * HOUR_NS, 2, text, text)


# ---------- the data ----------


def test_find_returns_the_page_with_the_word_and_never_a_private_one(built):
    got = search.find(built, "zebracrossing")
    ids = [h.id for h in got.hits]
    assert "zebra" in ids and "evil" in ids
    assert "secret" not in ids
    assert all("private words" not in h.text for h in got.hits)
    top = got.hits[0]
    assert top.score is not None and top.title and top.text and got.problem == ""


def test_find_with_no_words_lists_the_recent_pages_without_scores(built):
    got = search.find(built, "   ")
    assert got.hits and all(h.score is None for h in got.hits)
    assert len(got.hits) <= search.RECENT and "secret" not in {h.id for h in got.hits}


def test_find_writes_nothing_and_logs_no_recall(built):
    def files():
        return {
            str(p.relative_to(built)): p.stat().st_mtime_ns
            for p in built.rglob("*")
            if p.is_file() and ".git" not in p.parts and not p.name.endswith(("-wal", "-shm"))
        }

    before = files()
    search.find(built, "zebracrossing")
    assert files() == before


def test_find_without_a_store_says_so_and_builds_none(root):
    assert search.find(root, "zebra") == Found([], 0, "no_index")
    assert not (root / ".keepfold" / "index.db").exists()


def test_snippet_prefers_the_sentence_with_the_word():
    text = "First sentence here. The needle is in this one. Last."
    assert search._snippet(text, ["needle"]) == "The needle is in this one."
    assert search._snippet(text, ["absent"]) == "First sentence here."


# ---------- debounce and generations ----------


def test_the_search_waits_for_typing_to_pause(built, monkeypatch):
    calls = []
    monkeypatch.setattr(search, "find", lambda root, text, **kw: calls.append(text) or Found([], 1))
    shell = make_shell(built)
    shell.tick(NOW)  # the empty box: the recent pages are asked at once
    assert calls == [""]
    for i, text in enumerate(["z", "ze", "zeb"]):
        shell.set_text(text, NOW + i * 0.05)
        shell.tick(NOW + 1 + i * 0.05)  # keys 50 ms apart: no search between them
    assert calls == [""]
    shell.tick(NOW + 1 + 0.1 + search.DEBOUNCE + 0.01)
    assert calls == ["", "zeb"]
    shell.tick(NOW + 5)  # nothing changed: nothing asked again
    assert calls == ["", "zeb"]


def test_a_stale_answer_is_dropped(monkeypatch):
    answers = {"old": Found([hit("old")], 1), "new": Found([hit("new")], 1)}
    monkeypatch.setattr(search, "find", lambda root, text, **kw: answers[text])
    shell = make_shell(Path("x"))
    search.launch(shell, "old")
    search.launch(shell, "new")  # asked before the first answer landed
    shell.spawner.pump()  # runs both callbacks, in the order they finished
    st = search.state(shell)
    assert [h.id for h in st.results] == ["new"] and st.shown_for == "new" and not st.busy


def test_a_worker_error_becomes_a_problem_not_a_crash(monkeypatch):
    def boom(root, text, **kw):
        raise OSError("disk")

    monkeypatch.setattr(search, "find", boom)
    shell = make_shell(Path("x"))
    search.launch(shell, "q")
    shell.spawner.pump()
    assert search.state(shell).problem == "OSError"
    assert "did not work (OSError)" in screen_text(shell.canvas(120, 34, NOW))


def test_the_page_searches_what_is_typed_and_shows_it(built):
    shell = make_shell(built)
    settle(shell, "zebracrossing")
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "Zebra crossing notes" in text and "[[zebra]]" in text
    assert "matches in" in text and "Secret" not in text and "private words" not in text
    assert "updated" in text and "links" in text  # the preview pane


# ---------- keys ----------


def test_up_and_down_move_the_selection_and_stay_inside(monkeypatch):
    shell = make_shell(Path("x"))
    st = search.state(shell)
    st.results, st.shown_for = [hit("a"), hit("b"), hit("c")], "words"
    for key, want in [("DOWN", 1), ("DOWN", 2), ("DOWN", 2), ("UP", 1), ("UP", 0), ("UP", 0)]:
        shell.handle(key, NOW)
        assert st.sel == want


def test_enter_toasts_when_the_app_runs_and_starts_it_when_it_does_not(monkeypatch):
    from keepfold import app_running

    started = []
    monkeypatch.setattr(jobs, "detach", lambda argv: started.append(argv) or True)
    shell = make_shell(Path("x"))
    search.state(shell).results, search.state(shell).asked = [hit()], "words"
    shell.set_text("words", NOW)

    from keepfold.app.server import lifecycle

    asked = []
    monkeypatch.setattr(lifecycle, "show_window", lambda url, page="": asked.append(page) or True)
    monkeypatch.setattr(app_running, "running_url", lambda: "http://127.0.0.1:1/?t=x")
    shell.handle("ENTER", NOW)
    shell.spawner.pump()
    assert shell.toast and "Opened in the app" in shell.toast[0] and not started
    assert asked == [hit().id]  # the selected page's id, nothing from its text

    # the browser app (no window): its own page is opened on that id
    browser = []
    monkeypatch.setattr(lifecycle, "show_window", lambda url, page="": False)
    monkeypatch.setattr(
        lifecycle, "open_browser", lambda url, page="": browser.append(page) or True
    )
    shell.handle("ENTER", NOW)
    shell.spawner.pump()
    assert browser == [hit().id] and "Opened in the app" in shell.toast[0]

    monkeypatch.setattr(app_running, "running_url", lambda: None)
    shell.handle("ENTER", NOW)
    shell.spawner.pump()
    assert (
        started == [["app", "--read", hit().id]] and shell.text == "words"
    )  # Enter did not run the line


def test_enter_with_nothing_listed_does_nothing(monkeypatch):
    monkeypatch.setattr(jobs, "detach", lambda argv: pytest.fail("no app for no match"))
    shell = make_shell(Path("x"))
    shell.set_text("nothing", NOW)
    shell.handle("ENTER", NOW)
    assert shell.page == "search" and shell.text == "nothing" and not shell.log


def test_the_search_command_opens_the_page_with_the_words_typed(built):
    shell = Shell(Ctx(root=built), spawner=jobs.Spawner(threaded=False))
    shell.set_text("/search zebracrossing", NOW)
    shell.handle("ENTER", NOW)
    assert shell.page == "search" and shell.text == "zebracrossing"
    shell.tick(NOW)
    shell.tick(NOW + search.DEBOUNCE + 0.01)
    shell.spawner.pump()
    assert "zebra" in {h.id for h in search.state(shell).results}


def test_typing_on_the_page_goes_to_the_query():
    shell = make_shell(Path("x"))
    for key in "abc":
        shell.handle(key, NOW)
    assert shell.text == "abc"


# ---------- states ----------


def test_no_index_state_is_said(root):
    shell = make_shell(root)
    settle(shell, "zebra")
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "search index is not built yet" in text and "try again in a moment" in text


def test_no_match_state_names_the_query(built):
    shell = make_shell(built)
    settle(shell, "qqqxxxnomatch")
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "No matches for \u201cqqqxxxnomatch\u201d." in text and "/recall" in text


def test_empty_query_lists_recent_pages(built):
    shell = make_shell(built)
    settle(shell, "")
    frame = screen_text(shell.canvas(120, 34, NOW))
    assert "recent pages" in frame and "[[" in frame and "matches in" not in frame


def test_no_vault_state():
    shell = make_shell(None)
    shell.tick(NOW)
    shell.tick(NOW + 1)
    assert "No vault yet." in screen_text(shell.canvas(120, 34, NOW))


def test_joined_says_to_press_enter_and_never_searches_while_typing(monkeypatch):
    monkeypatch.setattr(search, "find", lambda *a: pytest.fail("no local search while joined"))
    monkeypatch.setattr(search, "find_on_hub", lambda *a: pytest.fail("no hub call per key"))
    shell = make_shell(None, joined=True)
    shell.set_text("words", NOW)
    shell.tick(NOW + 1)
    assert "Search on the hub: press Enter" in screen_text(shell.canvas(120, 34, NOW))


# ---------- drawing ----------


def _shown_shell() -> Shell:
    shell = make_shell(Path("x"))
    st = search.state(shell)
    st.results = [
        Hit(
            "notes/rust-lifetimes",
            "Rust lifetimes: notes",
            0.88,
            "note",
            int(NOW * 1e9) - 48 * HOUR_NS,
            4,
            "A lifetime names how long a reference stays valid. The compiler checks that every "
            "borrow outlives its use; annotations like 'a only describe relationships between "
            "references and never extend a lifetime. Open question: when does a struct need two "
            "lifetimes?",
            "A lifetime names how long a reference stays valid.",
        ),
        hit("study/rust-lifetimes-examples", "Rust lifetimes, worked examples", 0.5),
        hit("sources/rust-book-ch10", "The Rust Book, chapter 10.3", None),
    ]
    st.shown_for, st.ms, st.asked, st.text = (
        "rust lifetimes",
        38,
        "rust lifetimes",
        "rust lifetimes",
    )
    shell.set_text("rust lifetimes", NOW)
    return shell


def test_the_search_picture_at_120_by_34_is_stable():
    text = screen_text(_shown_shell().canvas(120, 34, NOW))
    if os.environ.get("KEEPFOLD_UPDATE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(text + "\n", encoding="utf-8", newline="\n")
    assert text + "\n" == GOLDEN.read_text(encoding="utf-8")
    assert not [ch for ch in text if ord(ch) < 32 and ch != "\n"]


@pytest.mark.parametrize(("cols", "rows"), [(150, 40), (120, 34), (80, 24), (60, 20)])
def test_the_page_draws_at_every_size(cols, rows):
    text = screen_text(_shown_shell().canvas(cols, rows, NOW))
    assert "Rust lifetimes: notes" in text and "matches in 38 ms" in text
    assert ("updated 2 d ago" in text) == (cols >= 100)  # the preview needs room
    assert all(len(line) <= cols for line in text.split("\n"))


def test_too_small_a_terminal_degrades_to_the_size_message():
    assert "a little bigger" in screen_text(_shown_shell().canvas(50, 15, NOW))


def test_hostile_page_text_cannot_put_a_control_character_on_screen(built):
    shell = make_shell(built)
    settle(shell, "zebracrossing")
    text = screen_text(shell.canvas(120, 34, NOW))
    assert "Evil" in text and "\u202e" not in text and "\x1b" not in text


def test_wrap_counts_cells_and_cuts_long_words():
    assert search.wrap("aa bb cc", 5) == ["aa bb", "cc"]
    assert search.wrap("\u4e2d\u6587 \u4e2d\u6587", 5) == ["\u4e2d\u6587", "\u4e2d\u6587"]
    assert all(len(line) <= 6 for line in search.wrap("x" * 30 + " y", 6))
    assert search.wrap("", 10) == []


# ---------- two stages: words while typing, meaning on a pause ----------


@pytest.fixture
def staged(monkeypatch):
    """A shell with a ready model whose `find` records (text, lexical) and searches nothing."""
    monkeypatch.setattr(Shell, "model_ready", property(lambda self: True))
    calls = []

    def fake(root, text, *, lexical=False, cache=None):
        calls.append((text, lexical))
        return Found([hit(text)], 1)

    monkeypatch.setattr(search, "find", fake)
    return make_shell(Path("x")), calls


def test_typing_asks_words_only_and_a_pause_asks_the_full_search_once(staged):
    shell, calls = staged
    shell.tick(NOW - 1)
    shell.set_text("zeb", NOW)
    shell.tick(NOW)
    shell.tick(NOW + search.DEBOUNCE + 0.01)
    shell.spawner.pump()
    assert calls[1:] == [("zeb", True)]
    shell.tick(NOW + search.FULL_PAUSE - 0.05)  # not paused long enough
    assert calls[1:] == [("zeb", True)]
    shell.tick(NOW + search.FULL_PAUSE + 0.01)
    shell.tick(NOW + 5)  # asked once only
    shell.spawner.pump()
    assert calls[1:] == [("zeb", True), ("zeb", False)]
    assert not search.state(shell).quick


def test_enter_on_quick_matches_opens_the_match_at_once(staged, monkeypatch):
    shell, calls = staged
    started = []
    monkeypatch.setattr(jobs, "detach", lambda argv: started.append(argv) or True)
    shell.tick(NOW - 1)
    shell.set_text("zeb", NOW)
    shell.tick(NOW)
    shell.tick(NOW + search.DEBOUNCE + 0.01)
    shell.spawner.pump()
    shell.handle("ENTER", NOW + 0.2)  # one Enter: no full search first
    shell.spawner.pump()
    assert started == [["app", "--read", "zeb"]] and calls[1:] == [("zeb", True)]


def test_a_stale_full_answer_is_dropped(monkeypatch):
    answers = {"old": Found([hit("old")], 1), "new": Found([hit("new")], 1)}
    monkeypatch.setattr(search, "find", lambda root, text, **kw: answers[text])
    shell = make_shell(Path("x"))
    search.launch(shell, "new", lexical=True)
    search.launch(shell, "old")  # the full search of an older text answers last
    search.launch(shell, "new")
    shell.spawner.pump()
    st = search.state(shell)
    assert [h.id for h in st.results] == ["new"] and not st.quick


def test_without_a_model_one_full_search_runs(built, monkeypatch):
    monkeypatch.setattr(Shell, "model_ready", property(lambda self: False))
    calls = []
    real = search.find
    monkeypatch.setattr(
        search, "find", lambda r, t, **kw: calls.append(kw["lexical"]) or real(r, t, **kw)
    )
    shell = make_shell(built)
    settle(shell, "zebracrossing")
    shell.tick(NOW + 5)
    assert calls == [False]


def test_the_index_is_built_once_per_visit_and_again_on_a_new_visit(built, monkeypatch):
    monkeypatch.setattr(Shell, "model_ready", property(lambda self: True))
    builds = []
    real = search.Index if hasattr(search, "Index") else Index

    import keepfold.index as index_mod

    class Counting(real):
        def __init__(self, *a, **k):
            builds.append(1)
            super().__init__(*a, **k)

    monkeypatch.setattr(index_mod, "Index", Counting)
    shell = make_shell(built)
    t = settle(shell, "zebra")  # quick
    t = settle(shell, "zebracrossing", t + 1)  # quick again
    shell.tick(t + 1)  # full
    shell.spawner.pump()
    assert len(builds) == 1
    shell.goto("home", t + 2)
    shell.goto("search", t + 3)
    settle(shell, "zebra", t + 4)
    assert len(builds) == 2


def test_lexical_search_embeds_nothing(built, monkeypatch):
    from keepfold.semantic import embedder

    def boom(root):
        raise AssertionError("the model was asked for")

    monkeypatch.setattr(embedder, "embedder_at", boom)
    got = search.find(built, "zebracrossing", lexical=True)
    assert "zebra" in [h.id for h in got.hits]


def test_snippet_comes_from_the_body_line_with_the_word_not_the_page_start():
    body = "# Journal\n" + "\n".join(f"- 09:{i:02d} note number {i}" for i in range(60))
    body += "\n- 10:00 the zebra crossed"
    assert search._body_snippet(body, ["zebra"]) == "10:00 the zebra crossed"
    assert search._body_snippet(body, ["absent"]).startswith("# Journal")
