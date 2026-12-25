# ruff: noqa: E501, F811
"""Chat in the real browser: the empty chat, streaming, failures, citations, evidence and files.
Part 1 of 2; the shared setup is in _web_chat_helpers.py."""

import json
import re
from pathlib import Path

import pytest
from _web_chat_helpers import (
    GROUP,
    INPUT,
    LOGCALLS,
    PICK_PAGES,
    SLOW,
    TO_CHAT,
    TO_STATUS,
    TOAST,
    Run,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    click,
    key,
    live,
    until,
    url,
    wait,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


ROOT = Path(__file__).resolve().parents[1]


SRC = ROOT / "web" / "src"


BOT = "[...document.querySelectorAll('.msg.bot')].pop()"


# ---- static: the examples, the words, the sinks ----

DATA_EXAMPLES = [
    "Which sites did I visit yesterday?",
    "What should I study today?",
    "What is due for review?",
    "Where am I weak?",
]


def test_data_examples_need_no_model():
    """Each example shown while the search or local model is missing is one that chat.reply
    answers from Keepfold's own data (a site list or a study question)."""
    from keepfold import chat, chat_study

    js = (SRC / "screens" / "chat.tsx").read_text(encoding="utf-8")
    m = re.search(r"const DATA_EXAMPLES = \[(.*?)\];", js, re.DOTALL)
    assert re.findall(r"'([^']*)'", m[1]) == DATA_EXAMPLES
    for q in DATA_EXAMPLES:
        sites = chat._SITES_Q.search(q) and chat._LIST_Q.search(q)
        assert sites or chat_study.kind(q) is not None, q


def test_chat_source_has_no_html_sinks_and_no_second_markdown():
    """Chat text and note text are untrusted: text nodes only (no innerHTML, no dangerouslySetInnerHTML,
    no eval, no style attribute string) in every file of the screen."""
    files = [SRC / "screens" / "chat.tsx", *(SRC / "chat").glob("*.tsx")]
    for f in files:
        t = f.read_text(encoding="utf-8")
        assert not re.search(
            r"innerHTML|outerHTML|insertAdjacentHTML|dangerouslySetInnerHTML|\beval\(|new Function|setAttribute\('style'|<style|style=\"",
            t,
        ), f.name
    md = (SRC / "chat" / "Md.tsx").read_text(encoding="utf-8")
    assert "href" not in md and "<a " not in md and "<img" not in md  # never a link or an image
    assert "from '../dash/md'" in md and "'**'" not in md  # the shared md(), no renderer of its own


# ---- the empty chat, a vault-less chat, a missing piece ----


@SLOW
@GROUP
def test_the_empty_chat_asks_with_example_chips_that_fill_the_box_and_a_missing_piece_names_its_fix(
    tmp_path, url
):
    r = Run()
    r.ev(
        "empty",
        "[document.querySelector('.chat-empty p').textContent, [...document.querySelectorAll('.examples .k-btn')].map((b) => b.textContent), document.querySelectorAll('.chat-empty .mascot').length]",
    )
    r.ev(
        "side",
        "[[...document.querySelectorAll('.chat-list .t')].map((e) => e.textContent), document.querySelector('.chat-list').getAttribute('aria-label')]",
    )
    r.do(click(".examples .k-btn"), wait(100))
    r.ev("filled", "[document.getElementById('chat-input').value, document.activeElement.id]")
    r.js(
        "window.__r['/api/chat'] = {...window.__r['/api/chat'], chats: [], missing: ['embed', 'llm'], llm_error: 'No runner is up.'}"
    )
    r.do(TO_STATUS, wait(300), TO_CHAT, wait(500))
    r.ev("none", "document.querySelector('.chat-past .soft').textContent")
    r.ev(
        "miss",
        "[document.querySelector('.chat-missing > p').textContent, [...document.querySelectorAll('.chat-missing .chat-miss')].map((x) => [x.querySelector('strong').textContent, x.querySelector('.soft').textContent, x.querySelector('button').textContent])]",
    )
    r.ev(
        "variants",
        "[...document.querySelectorAll('.chat-missing .chat-miss button')].map((b) => b.dataset.variant)",
    )
    r.ev(
        "works",
        "[...document.querySelectorAll('.chat-missing .chat-miss .soft.small')].map((p) => p.textContent)",
    )
    r.ev(
        "nocard",
        "[!!document.querySelector('.chat-past.k-tile'), !!document.querySelector('.chat-empty .chat-starters .examples')]",
    )
    r.ev(
        "data",
        "[document.querySelectorAll('.chat-empty p')[1].textContent, [...document.querySelectorAll('.examples .k-btn')].map((b) => b.textContent)]",
    )
    r.do(click(".chat-missing .chat-miss button"), wait(300))
    r.ev("setup", "[location.hash, document.querySelector('main h1').textContent]")
    g = r.go(tmp_path, url)
    assert (
        g["empty"][0] == "Ask about anything you've saved or browsed."
        and len(g["empty"][1]) == 4
        and g["empty"][2] == 0
    )
    assert g["side"] == [["Heaps", "Graphs <b>x</b>"], "Past chats"]
    assert g["filled"] == ["What did I decide about the payments retry?", "chat-input"]
    assert g["none"] == "No chats yet. Ask something to start one."
    assert g["miss"][0] == "The local model is not used: No runner is up."
    assert g["miss"][1] == [
        ["Find matching notes", "search model not downloaded", "Set up the search model"],
        ["Write answers", "local model not running", "Set up a local model"],
    ]
    assert g["variants"] == ["secondary", "secondary"]
    assert (
        "Without it" in g["works"][0] and "Without it" in g["works"][1]
    )  # what still works without each
    assert g["nocard"] == [
        True,
        True,
    ]  # no chats: the card shows from the start with a line inside; the starters sit in a card
    assert (
        g["data"][0]
        == "Until then, Chat can still answer questions like these from what Keepfold already has:"
    )
    assert g["data"][1] == DATA_EXAMPLES
    assert g["setup"] == ["#settings/setup", "Setup"]


@SLOW
@GROUP
def test_the_fact_pills_are_soft_and_the_note_button_starts_a_hash_at_the_caret(tmp_path, url):
    r = Run()
    r.ev(
        "pill",
        "(() => { const s = getComputedStyle(document.getElementById('chat-model-pill')); return [s.boxShadow, s.cursor]; })()",
    )  # a fact, not a button: no ring, no pointer
    r.ev("label", "document.getElementById('chat-ref').getAttribute('aria-label')")
    r.js("window.__type('look at'); 0")
    r.do(click("#chat-ref"), wait(300))
    r.ev("hash", "[document.getElementById('chat-input').value, document.activeElement.id]")
    g = r.go(tmp_path, url)
    assert g["pill"] == ["none", "auto"] and g["label"] == "Reference a note"
    assert g["hash"] == ["look at #", "chat-input"]  # a space first, the box keeps the cursor


@SLOW
@GROUP
def test_chat_without_a_notes_folder_says_so_with_open_setup(tmp_path, url):
    r = Run()
    r.js("window.__r['/api/chat'] = {vault: false}")
    r.do(
        TO_STATUS,
        wait(300),
        TO_CHAT,
        until("!!document.querySelector('.chat-missing strong')"),
    )
    r.ev(
        "board",
        "[document.querySelector('.chat-missing strong').textContent, document.querySelector('.chat-missing .soft').textContent, document.querySelector('.chat-missing button').textContent, !!document.getElementById('chat-input')]",
    )
    r.do(click(".chat-missing button"), wait(300))
    r.ev("hash", "location.hash")
    g = r.go(tmp_path, url)
    assert (
        g["board"] == ["No notes folder yet", "Set one up first.", "Open Setup", False]
        and g["hash"] == "#settings/setup"
    )


# ---- thinking, streaming, stopped, failed ----


@SLOW
@GROUP
def test_thinking_counts_the_seconds_until_the_first_text_then_a_caret_streams(tmp_path, url):
    r = Run()
    r.js("window.__type('why is the sky blue?'); document.getElementById('chat-send').click(); 0")
    r.until("!!window.__stream")
    r.ev(
        "sending",
        "[document.querySelector('.thinking').textContent, "
        + "document.getElementById('chat-log').getAttribute('aria-busy'), window.__send(), document.getElementById('chat-send').getAttribute('aria-label'), "
        + INPUT
        + ".value]",
    )
    r.ev(
        "sound_busy", "document.getElementById('chat-send').dataset.sound"
    )  # Stop is a skip, not a keep
    r.js("window.__stream.push({t: 'start', model: 'm'}, {t: 'step', s: 'Searching your pages'})")
    r.until("document.querySelector('.thinking').textContent.startsWith('Searching your pages')")
    r.ev("step", "document.querySelector('.thinking').textContent")
    r.js("window.__stream.push({t: 'think'})")
    r.until("document.querySelector('.thinking').textContent.startsWith('Thinking')")
    r.until(
        "/^Thinking… [5-9]\\d* s$/.test(document.querySelector('.thinking').textContent)", 9000
    )  # the count joins after 5 s: wait for it
    r.ev("tick", "document.querySelector('.thinking').textContent")
    r.js("window.__stream.push({t: 'tok', s: 'Because '}, {t: 'tok', s: 'of **light** [1].'})")
    r.until("!!document.querySelector('.caret')")
    r.ev(
        "text",
        "[!!document.querySelector('.thinking'), "
        + "document.querySelector('.msg.bot .md').textContent, !!document.querySelector('.msg.bot strong'), document.querySelectorAll('.msg.bot .cite').length, document.querySelector('.caret').parentElement.tagName, getComputedStyle(document.querySelector('.caret')).animationName, document.querySelector('.msg.bot .msg-acts'), document.getElementById('chat-log').getAttribute('aria-busy')]",
    )
    r.js(
        "window.__stream.push({t: 'src', sources: [{n: 1, path: 'a.md', title: 'A', kind: 'note'}], certainty: 'exact'}, {t: 'done', seconds: 4.2, remembers: 0}); window.__stream.end()"
    )
    r.until("!document.querySelector('.caret')")
    r.do(wait(200))
    r.ev(
        "done",
        "[document.getElementById('chat-log').getAttribute('aria-busy'), document.querySelector('.msg.bot .who').textContent, window.__send(), !!document.querySelector('.msg-acts button'), document.querySelectorAll('.msg.bot .src-pill').length, "
        + "document.activeElement.id]",
    )
    r.ev("sound_done", "document.getElementById('chat-send').dataset.sound")
    g = r.go(tmp_path, url)
    assert g["sound_busy"] == "skip" and g["sound_done"] == "keep"
    assert (
        g["sending"][0] == "Sending your question…"
    )  # the dots carry the wait; a count joins after 5 s
    assert g["sending"][1:] == [
        "true",
        "Stop",
        "Stop the answer",
        "",
    ]  # the question left the box
    assert re.fullmatch(r"Searching your pages…( \d+ s)?", g["step"]) and re.fullmatch(
        r"Thinking… [5-9]\d* s", g["tick"]
    )
    assert g["text"][0] is False  # the first text replaces the thinking line
    assert g["text"][1] == "Because of light 1." and g["text"][2] is True and g["text"][3] == 1
    assert (
        g["text"][4] == "P"
        and g["text"][5] == "chat-caret"
        and g["text"][6] is None
        and g["text"][7] == "true"
    )
    assert g["done"] == ["false", "Keepfold" + "m" + "4 s", "Send", True, 1, "chat-input"]


@SLOW
@GROUP
def test_the_caret_is_steady_and_nothing_runs_under_reduced_motion(tmp_path, url):
    r = Run()
    r.js("window.__ask('q', [{t: 'start', model: 'm'}, {t: 'tok', s: 'Half an answer'}], true)")
    r.until("!!document.querySelector('.caret')")
    r.ev("caret", "getComputedStyle(document.querySelector('.caret')).animationName")
    r.js(
        "window.__stream.push({t: 'src', sources: [{n: 1, path: 'a.md', title: 'A', kind: 'note'}]}, {t: 'done', seconds: 1}); window.__stream.end()"
    )
    r.do(wait(400))
    r.js(
        "window.__ask('q2', [{t: 'start', model: 'm'}, {t: 'tok', s: 'See [1].'}, {t: 'src', sources: [{n: 1, path: 'a.md', title: 'A', kind: 'note'}], certainty: 'exact'}, {t: 'done', seconds: 1}])"
    )
    r.do(wait(500), click(".msg.bot:last-of-type .cite"), wait(600))
    r.ev("passage", "!!document.querySelector('.passage')")
    r.ev("anims", "document.getAnimations().length")
    g = r.go(tmp_path, url, reduced=True)
    assert g["caret"] == "none" and g["passage"] is True and g["anims"] == 0


@SLOW
@GROUP
def test_a_stopped_answer_says_so_and_esc_in_the_picker_does_not_stop_it(tmp_path, url):
    r = Run()
    r.js("window.__type('long one'); document.getElementById('chat-send').click(); 0")
    r.until("!!window.__stream")
    r.js(
        "window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Part one '}); window.__r['/api/chat/pages'] = {pages: [{id: 'p1', title: 'Page one', kind: 'note'}]}; window.__type('#pa')"
    )
    r.until("document.getElementById('chat-input').getAttribute('aria-expanded') === 'true'")
    r.do(key("Escape", "Escape", 27), wait(150))
    r.ev(
        "picker",
        "[document.getElementById('chat-input').getAttribute('aria-expanded'), window.__stream.aborted, window.__send(), "
        + INPUT
        + ".value]",
    )
    r.do(key("Escape", "Escape", 27), wait(300))
    r.ev(
        "stopped",
        "[window.__stream.aborted, window.__send(), document.querySelector('.stopped').textContent.trim(), document.querySelector('.msg.bot .md').textContent, document.activeElement.id, document.getElementById('chat-log').getAttribute('aria-busy')]",
    )
    g = r.go(tmp_path, url)
    assert g["picker"] == ["false", False, "Stop", "#pa"]
    assert g["stopped"] == [
        True,
        "Send",
        "Stopped before the end.",
        "Part one",
        "chat-input",
        "false",
    ]


@SLOW
@GROUP
def test_a_failed_answer_is_the_no_answer_board_and_the_question_goes_back_in_the_box(
    tmp_path, url
):
    r = Run()
    boards = (
        "[document.querySelector('.chat-fail .fail-t').textContent.trim(), document.querySelector('.chat-fail .soft').textContent, document.querySelectorAll('.msg.you').length, "
        + INPUT
        + ".value, window.__send(), !!document.querySelector('.chat-fail .fail-t svg')]"
    )
    r.js(
        "window.__fail = {status: 500, json: {error: 'The model fell over.'}}; window.__ask('first', [])"
    )
    r.do(wait(400))
    r.ev("app", boards)
    r.js("window.__fail = null; window.__netfail = true; window.__ask('second', [])")
    r.do(wait(400))
    r.ev("net", boards)
    r.js(
        "window.__netfail = false; window.__ask('third', [{t: 'err', code: 'not_set_up', message: 'The search model is not downloaded.'}])"
    )
    r.do(wait(400))
    r.ev(
        "setup",
        "[document.querySelector('.chat-missing > p').textContent, [...document.querySelectorAll('.chat-missing strong')].map((e) => e.textContent), document.querySelectorAll('.msg.you').length, "
        + INPUT
        + ".value]",
    )
    r.js(
        "window.__ask('fourth', [{t: 'err', code: 'no_local_model', message: 'No local model is running.'}])"
    )
    r.do(wait(400))
    r.ev(
        "llm",
        "[[...document.querySelectorAll('.chat-missing strong')].map((e) => e.textContent), "
        + INPUT
        + ".value]",
    )
    r.js("window.__ask('fifth', [{t: 'err', code: 'other', message: 'The answer broke off.'}])")
    r.do(wait(400))
    r.ev(
        "other",
        "[document.querySelector('.chat-fail .soft').textContent, document.querySelectorAll('.msg.you').length, "
        + INPUT
        + ".value, [...document.querySelectorAll('.msg.you')].pop().textContent]",
    )
    g = r.go(tmp_path, url)
    assert g["app"] == [
        "No answer",
        "The model fell over.",
        0,
        "first",
        "Send",
        True,
    ]  # the question went back
    assert g["net"][:5] == ["No answer", "The app is not answering.", 0, "second", "Send"]
    assert g["setup"] == [
        "The search model is not downloaded.",
        ["Find matching notes"],
        0,
        "third",
    ]
    assert g["llm"] == [["Write answers"], "fourth"]
    assert g["other"][:3] == ["The answer broke off.", 1, ""] and g["other"][3].endswith(
        "fifth"
    )  # kept: the server has it


# ---- the answer: citations, the passage, the facts ----


@SLOW
@GROUP
def test_a_citation_opens_its_passage_as_text_and_folds_again_and_a_locked_one_offers_unlock(
    tmp_path, url
):
    r = Run()
    r.do(click(".chat-open"), until("!!document.querySelector('.msg.bot')"))
    r.ev(
        "cite",
        "[document.querySelector('.cite').getAttribute('aria-label'), document.querySelector('.cite').getAttribute('aria-pressed'), document.querySelector('.src-pill').textContent, document.querySelector('.src-pill').getAttribute('aria-pressed')]",
    )
    r.do(click(".cite"), until("!!document.querySelector('.passage .pv-text')"))
    r.ev(
        "open",
        "(() => { const p = document.querySelector('.passage'); return [p.getAttribute('role'), p.getAttribute('aria-label'), p.querySelector('.pv-where').textContent, p.querySelector('.pv-text').textContent, p.querySelectorAll('img, i, a').length, [...p.querySelectorAll('button')].map((b) => b.textContent), document.querySelector('.cite').getAttribute('aria-pressed'), document.querySelector('.src-pill').getAttribute('aria-pressed'), getComputedStyle(p).borderRadius, window.__log.filter((c) => c.u.startsWith('/api/chat/passage')).map((c) => c.u)]; })()",
    )
    r.do(click(".cite"), wait(200))
    r.ev(
        "folded",
        "[!!document.querySelector('.passage'), document.querySelector('.cite').getAttribute('aria-pressed')]",
    )
    r.do(
        click(".src-pill"),
        until("!!document.querySelector('.passage .pv-text')"),
        click(".passage .msg-acts button"),
        wait(200),
    )
    r.ev("obsidian", LOGCALLS % "/api/open")
    r.js(
        "window.__r['/api/chat/passage'] = {path: 'me/p.md', title: 'Private page', kind: 'note', text: '', locked: true}"
    )
    r.do(
        click(".passage .msg-acts button:last-child"),
        wait(100),
        click(".src-pill"),
        until("!!document.querySelector('.passage .msg-acts')"),
        wait(200),
    )
    r.ev("locked", "[...document.querySelectorAll('.passage button')].map((b) => b.textContent)")
    r.do(click(".passage .msg-acts button"), wait(300))
    r.ev("unlock", "[" + TOAST + ", " + LOGCALLS % "/api/home/unlock" + "]")
    g = r.go(tmp_path, url)
    assert g["cite"] == ["Source 1", "false", "1Heapnote", "false"]
    o = g["open"]
    assert o[:2] == ["region", "Passage 1"] and "Basics" in o[2] and o[2].startswith("note")
    assert (
        o[3] == "A heap keeps the smallest on top. <img src=x>" and o[4] == 0
    )  # text, never markup
    assert (
        o[5] == ["Open the page in Obsidian", "Close"]
        and o[6] == "true"
        and o[7] == "true"
        and o[8] == "14px"
    )
    assert o[9] == ["/api/chat/passage?path=notes%2Fheap.md&at=0&len=10"]
    assert g["folded"] == [False, "false"]
    assert g["obsidian"] == [{"what": "page", "path": "notes/heap.md"}]
    assert g["locked"] == ["Unlock Private", "Close"]
    assert g["unlock"] == ["Private items stay hidden.", [{}]]


@SLOW
@GROUP
def test_the_facts_box_says_what_keepfold_counted_without_middle_dots(tmp_path, url):
    facts = {
        "kind": "count",
        "total": 1234,
        "focus": "notes",
        "period": ["2026-11-01", "2026-11-30"],
        "query": "heaps",
        "sources": {"notes": 1000, "chats": 234},
        "coverage": {"read": 40, "matched": 1234, "off": ["private"]},
    }
    r = Run()
    r.js(
        f"window.__ask('how many?', [{{t: 'start', model: 'Keepfold'}}, {{t: 'facts', facts: {json.dumps(facts)}}}, {{t: 'tok', s: 'You have many.'}}, {{t: 'done', seconds: 1}}])"
    )
    r.ev(
        "facts",
        "(() => { const f = document.querySelector('.facts'); return [f.getAttribute('role'), f.getAttribute('aria-label'), f.querySelector('.fx-ttl').textContent, f.querySelector('.fx-top').textContent, f.querySelector('.fx-head').textContent, f.querySelector('.fx-src').textContent, f.querySelector('.fx-cov').textContent, document.querySelector('.msg.bot .who').textContent]; })()",
    )
    r.ev("dots", "document.querySelector('.chat').textContent.includes('\\u00b7')")
    g = r.go(tmp_path, url)
    assert g["facts"][:3] == ["group", "Facts computed by Keepfold", "Computed from your data"]
    assert g["facts"][3] == "Computed from your data2026-11-01 to 2026-11-30“heaps”"
    assert g["facts"][4] == "1,234notes" and g["facts"][5] == "notes1,000chats234"
    assert g["facts"][6] == "Counted all 1,234 matches in 40 items read. Switched off: private"
    assert g["facts"][7] == "Keepfoldfrom your data1 s" and g["dots"] is False


# ---- the evidence line and the model-off line (ported) ----


@SLOW
@GROUP
def test_chat_evidence_line_says_certainty_horizon_and_what_replaced_what(tmp_path, url):
    src = {"n": 1, "path": "me/new.md", "title": "New job", "kind": "note", "at": 0, "len": 10}
    hz = {"first": "2024-01", "last": "2026-11"}
    done = {"t": "done", "seconds": 1}
    clash = [
        {
            "old": {"path": "me/old.md", "title": "Old job", "day": "2026-01-05"},
            "new": {"path": "me/new.md", "title": "New job", "day": "2026-03-12"},
        }
    ]

    def ask(q, *events):
        return (
            f"await window.__ask({json.dumps(q)}, [{{t: 'start', model: 'm'}}, {{t: 'tok', s: 'An answer [1].'}}, "
            + ", ".join(json.dumps(e) for e in events)
            + "]);"
        )

    lines = "[...(" + BOT + ").querySelectorAll('.chat-evidence')].map((p) => p.textContent)"
    r = Run()
    for name, evs in [
        ("exact", [{"t": "src", "sources": [src], "certainty": "exact", "horizon": hz}, done]),
        (
            "grounded",
            [
                {
                    "t": "src",
                    "sources": [
                        src,
                        {**src, "n": 2, "path": "me/b.md"},
                        {**src, "n": 3, "path": "me/c.md"},
                    ],
                    "certainty": "grounded",
                },
                done,
            ],
        ),
        ("thin", [{"t": "src", "sources": [src], "certainty": "thin", "horizon": hz}, done]),
        (
            "none",
            [{"t": "src", "sources": [], "searched": [], "certainty": "none", "horizon": hz}, done],
        ),
        ("nohz", [{"t": "src", "sources": [], "searched": [], "certainty": "none"}, done]),
        ("old", [{"t": "src", "sources": [src]}, done]),
        (
            "conflict",
            [{"t": "src", "sources": [src], "certainty": "grounded", "conflicts": clash}, done],
        ),
    ]:
        r.js("(async () => { " + ask(name, *evs) + " })()")
        r.do(wait(450))
        r.ev(name, lines)
        if name == "thin":
            r.ev("thinStrong", "(" + BOT + ").querySelector('.chat-evidence strong').textContent")
    r.ev(
        "conflictBtns",
        "[...(" + BOT + ").querySelectorAll('.chat-conflict button')].map((b) => b.textContent)",
    )
    r.ev(
        "onlyButtons",
        "[...("
        + BOT
        + ").querySelector('.chat-conflict').querySelectorAll('*')].every((n) => n.tagName === 'BUTTON')",
    )
    r.do(click(".msg.bot:last-of-type .chat-conflict button"), wait(300))
    r.ev(
        "openedNew",
        "[window.__log.filter((c) => c.u.startsWith('/api/chat/passage')).map((c) => c.u), ("
        + BOT
        + ").querySelector('.src-pill').getAttribute('aria-pressed'), ("
        + BOT
        + ").querySelector('.chat-conflict button').getAttribute('aria-pressed')]",
    )
    r.do(click(".msg.bot:last-of-type .chat-conflict button:nth-of-type(2)"), wait(300))
    r.ev(
        "openedOld",
        "window.__log.filter((c) => c.u.startsWith('/api/chat/passage')).map((c) => c.u).slice(-1)",
    )
    # a saved answer shows it again; a stopped one shows nothing
    r.js(
        "window.__r['/api/chat/get?id=c1'] = {id: 'c1', remembers: 0, messages: [{role: 'user', text: 'jobs?'}, "
        "{role: 'assistant', text: 'He changed jobs [1].', model: 'm', sources: ["
        + json.dumps(src)
        + "], certainty: 'thin', horizon: "
        + json.dumps(hz)
        + ", conflicts: "
        + json.dumps(clash)
        + "}, "
        "{role: 'user', text: 'and?'}, {role: 'assistant', text: 'Half an ans', model: 'm', stopped: true, certainty: 'thin'}]}"
    )
    r.do(
        click(".chat-item:first-child .chat-open"),
        until("document.querySelectorAll('.msg.bot').length === 2"),
    )
    r.ev(
        "saved",
        "[...document.querySelectorAll('.msg.bot')[0].querySelectorAll('.chat-evidence')].map((p) => p.textContent)",
    )
    r.ev(
        "stopped",
        "[...document.querySelectorAll('.msg.bot')[1].querySelectorAll('.chat-evidence')].map((p) => p.textContent)",
    )
    g = r.go(tmp_path, url, limit=150)
    assert g["exact"] == ["Exact: counted or quoted from your pages"]  # no horizon when exact
    assert g["grounded"] == ["From 3 of your pages"]
    assert (
        g["thin"] == ["Thin: check the sources Your data covers Jan 2024 to Nov 2026"]
        and g["thinStrong"] == "Thin"
    )
    assert g["none"] == ["Nothing on record Your data covers Jan 2024 to Nov 2026"] and g[
        "nohz"
    ] == ["Nothing on record"]
    assert g["old"] == []  # an answer saved before the rail: no line
    assert g["conflict"] == [
        "From 1 of your pages",
        "Changed: New job (12 Mar 2026) replaces Old job (5 Jan 2026)",
    ]
    assert g["conflictBtns"] == ["New job", "Old job"] and g["onlyButtons"] is True
    assert g["openedNew"] == [["/api/chat/passage?path=me%2Fnew.md&at=0&len=10"], "true", "true"]
    assert g["openedOld"] == ["/api/chat/passage?path=me%2Fold.md&at=0&len=0"]
    assert g["stopped"] == []
    assert g["saved"] == [
        "Thin: check the sources Your data covers Jan 2024 to Nov 2026",
        "Changed: New job (12 Mar 2026) replaces Old job (5 Jan 2026)",
    ]


@SLOW
@GROUP
def test_chat_says_when_no_local_model_wrote_the_answer_with_one_action(tmp_path, url):
    def ask(q, off):
        o = ("model_off: " + json.dumps(off) + ", ") if off else ""
        return f"window.__ask({json.dumps(q)}, [{{t: 'start', model: 'Keepfold'}}, {{t: 'tok', s: 'Your day.'}}, {{t: 'src', sources: [], certainty: 'exact', {o}}}, {{t: 'done', seconds: 1}}])"

    line = (
        "(() => { const p = ("
        + BOT
        + ").querySelector('.off'); return p ? [p.textContent, [...p.querySelectorAll('button')].map((x) => x.textContent)] : null; })()"
    )
    r = Run()
    r.js(ask("a", {"say": "The local model is off.", "act": "on"}))
    r.do(wait(400))
    r.ev("on", line)
    r.do(click(".msg.bot:last-of-type .off button"), wait(300))
    r.ev("llm", "[location.hash, document.querySelector('main h1').textContent]")
    r.do(TO_CHAT, wait(400))
    r.js(ask("b", {"say": "LM Studio is not running.", "act": "lms", "model": "qwen3.5-2b"}))
    r.do(wait(400))
    r.ev("lms", line)
    r.do(click(".msg.bot:last-of-type .off button"), wait(300))
    r.ev("posts", LOGCALLS % "/api/llm/load")
    r.js(ask("c", {"say": "<b>The local model</b> is not running."}))
    r.do(wait(400))
    r.ev("plain", line)
    r.js(ask("d", None))
    r.do(wait(400))
    r.ev("none", line)
    g = r.go(tmp_path, url, limit=150)
    assert g["on"] == ["The local model is off. Turn on", ["Turn on"]] and g["llm"] == [
        "#settings/llm",
        "Local model",
    ]
    assert g["lms"] == ["LM Studio is not running. Start LM Studio", ["Start LM Studio"]]
    assert g["posts"] == [{"model": "qwen3.5-2b"}]
    assert g["plain"] == ["<b>The local model</b> is not running. ", []]
    assert g["none"] is None


# ---- files: attach, drop, the lines ----


@SLOW
@GROUP
def test_chat_attaches_a_file_shows_its_line_saves_removes_and_names_it_in_sources(tmp_path, url):
    r = Run()
    box = "document.getElementById('chat-files').textContent"
    r.ev(
        "crow",
        "[...document.querySelector('.crow').children].map((c) => c.tagName + ':' + (c.id || c.getAttribute('aria-label')))",
    )
    r.ev(
        "pick",
        "(() => { const p = document.getElementById('chat-file'); return [p.getAttribute('type'), p.getAttribute('accept'), p.hasAttribute('hidden')]; })()",
    )
    r.js("window.__drop('a.exe', 1)")
    r.do(wait(100))
    r.ev("wrong", box)
    r.js("window.__pickFile('big.txt', 6 * 2 ** 20)")
    r.do(wait(100))
    r.ev("big", box)
    r.js("window.__pickFile('notes.pdf', 1000)")
    r.do(wait(100))
    r.ev("reading", box)
    r.until("!!document.querySelector('.chip-line')", 3000)
    r.ev(
        "xhr",
        "(() => { const x = window.__xhrs[0]; return [x.m, x.u, x.h['X-Keepfold-Name'], x.h['X-Keepfold-Token'] === (sessionStorage.getItem('keepfold.key') ?? ''), x.h['Content-Type'], x.size]; })()",
    )
    r.ev("attached", LOGCALLS % "/api/chat/attach")
    r.ev(
        "line",
        "(() => { const p = document.querySelector('.chip-line'); return [p.querySelector('span').textContent, [...p.querySelectorAll('button')].map((b) => b.getAttribute('aria-label') || b.textContent)]; })()",
    )
    r.js(
        "window.__ask('what is it?', [{t: 'start', model: 'm'}, {t: 'tok', s: 'It is a heap [1].'}, {t: 'src', sources: [{n: 1, path: '', title: 'notes.pdf, page 3', kind: 'file'}]}, {t: 'done', seconds: 1}])"
    )
    r.do(wait(300))
    r.ev("sent", LOGCALLS % "/api/chat")
    r.ev(
        "chip",
        "(() => { const c = ("
        + BOT
        + ").querySelector('.src-pill'); return [c.tagName, c.textContent]; })()",
    )
    r.do(click(".msg.bot .src-pill"), wait(200))
    r.ev("passageGet", "window.__log.some((c) => c.u.startsWith('/api/chat/passage'))")
    r.do(click(".chip-line button"), wait(300))
    r.ev("save", LOGCALLS % "/api/chat/file/save")
    r.ev(
        "saved",
        "(() => { const p = document.querySelector('.chip-line'); return [p.textContent.trim(), [...p.querySelectorAll('button')].map((b) => b.getAttribute('aria-label') || b.textContent)]; })()",
    )
    r.do(click(".chip-line button[aria-label^='Remove']"), wait(300))
    r.ev("removed", "[" + LOGCALLS % "/api/chat/file/remove" + ", " + box + "]")
    g = r.go(tmp_path, url)
    assert g["crow"] == [
        "BUTTON:Attach a file",
        "BUTTON:chat-ref",
        "TEXTAREA:chat-input",
        "SPAN:null",
        "BUTTON:chat-send",
        "INPUT:chat-file",
        "UL:chat-pk",
    ]
    assert g["pick"] == ["file", ".pdf,.docx,.txt,.md", True]
    assert g["wrong"] == "Attach a .pdf, .docx, .txt or .md file."
    assert g["big"] == "This file is over 5 MB, the most Keepfold reads from one .txt file."
    assert g["reading"] == "Reading notes.pdf…"
    assert g["xhr"] == [
        "POST",
        "/api/import/upload",
        "notes.pdf",
        True,
        "application/octet-stream",
        1000,
    ]
    assert g["attached"] == [{"upload": "u1", "name": "notes.pdf"}]
    assert g["line"] == ["notes.pdf, 12 pages", ["Save to your brain", "Remove notes.pdf"]]
    assert g["sent"] == [{"id": None, "text": "what is it?", "files": ["f1"]}]
    assert g["chip"] == ["SPAN", "1notes.pdf, page 3file"] and g["passageGet"] is False
    assert g["save"] == [{"id": "f1"}]
    assert g["saved"][0].startswith("notes.pdf, 12 pages Saved as Notes")
    assert g["saved"][1] == ["Open the page in Obsidian", "Remove notes.pdf"]
    assert g["removed"] == [[{"id": "f1"}], ""]


@SLOW
@GROUP
def test_a_file_over_the_log_shows_a_dashed_edge_and_drop_to_attach_and_a_stray_drop_never_navigates(
    tmp_path, url
):
    over = "window.__over = (t) => { const dt = window.__file('n.pdf', 5); document.querySelector('.chat-sheet').dispatchEvent(new DragEvent(t, {dataTransfer: dt, bubbles: true, cancelable: true, relatedTarget: t === 'dragleave' ? document.body : null})); return 0; };"
    sheet = "(() => { const s = document.querySelector('.chat-sheet'); const c = getComputedStyle(s); return [s.dataset.drop, c.outlineStyle, c.outlineWidth, (document.querySelector('.drop-line') || {}).textContent || null]; })()"
    r = Run()
    r.js(over + " window.__over('dragenter')")
    r.do(wait(100))
    r.ev("over", sheet)
    r.js("window.__over('dragleave')")
    r.do(wait(100))
    r.ev("left", sheet)
    r.ev(
        "guard",
        "(() => { const out = []; for (const t of ['dragover', 'drop']) { const e = new DragEvent(t, {bubbles: true, cancelable: true}); document.body.dispatchEvent(e); out.push(e.defaultPrevented); } return out; })()",
    )
    r.ev(
        "logOver",
        "(() => { const e = new DragEvent('dragover', {bubbles: true, cancelable: true}); document.getElementById('chat-log').dispatchEvent(e); return e.defaultPrevented; })()",
    )
    g = r.go(tmp_path, url)
    assert g["over"] == ["true", "dashed", "2px", "Drop to attach"]
    assert g["left"][0] == "false" and g["left"][3] is None
    assert g["guard"] == [True, True] and g["logOver"] is True  # the window-level guard stays


@SLOW
@GROUP
@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_hash_lists_pages_and_picks_them_into_the_message(tmp_path, url, scheme):
    """UX-B: "#" at the start or after a space opens the listbox over the message box (the ARIA combobox
    attributes on the textarea); arrows move, Enter, Tab or a click pick and never send, Esc closes for
    that "#"; a picked page is a line like an attached file's with Remove; at most 3 ("Up to 3 pages");
    the send carries their ids and clears the lines. Text only, in both themes."""
    state = "(() => { const t = document.getElementById('chat-input'), l = document.getElementById('chat-pk'); return {expanded: t.getAttribute('aria-expanded'), active: t.getAttribute('aria-activedescendant'), rows: [...l.querySelectorAll('li')].map((li) => [li.getAttribute('role'), li.id, li.getAttribute('aria-selected'), [...li.children].map((c) => c.textContent)])}; })()"
    chips = "[...document.querySelectorAll('#chat-files .chip-line')].map((p) => [p.querySelector('span').textContent, p.querySelector('button').getAttribute('aria-label')])"
    posts = LOGCALLS % "/api/chat"
    pages_calls = "window.__log.filter((c) => c.u.startsWith('/api/chat/pages')).map((c) => c.u)"

    opened = (
        INPUT + ".getAttribute('aria-expanded') === 'true'"
    )  # the 120 ms debounce and the fetch are done
    shut = INPUT + ".getAttribute('aria-expanded') === 'false'"

    def typ(v, until_js=None):
        """Type, then wait for what the next step needs; a fixed 350 ms only where nothing may happen."""
        step = {"op": "eval", "js": f"window.__type({json.dumps(v)})", "skip": True}
        return [step, until(until_js, 8000) if until_js else wait(350)]

    def chips_n(n):
        return until(f"document.querySelectorAll('#chat-files .chip-line').length === {n}", 8000)

    r = Run()
    r.js("window.__r['/api/chat/pages'] = " + json.dumps(PICK_PAGES))
    r.ev(
        "theme",
        "[matchMedia('(prefers-color-scheme: dark)').matches, getComputedStyle(document.body).backgroundColor]",
    )
    r.ev(
        "closed",
        "["
        + INPUT
        + ".getAttribute('aria-controls'), document.getElementById('chat-pk').getAttribute('role'), "
        + state
        + ", "
        + INPUT
        + ".getAttribute('role')]",
    )
    r.do(*typ("c#"))  # in a word: nothing opens, nothing is asked (waits the full debounce)
    r.ev("inWord", "[" + INPUT + ".getAttribute('aria-expanded'), " + pages_calls + ".length]")
    r.do(*typ("see #He", opened))
    r.ev("asked", pages_calls)
    r.ev("open", state)
    r.do(key("ArrowDown", "ArrowDown", 40))
    r.ev("down", state)
    r.do(key("ArrowUp", "ArrowUp", 38), key("ArrowUp", "ArrowUp", 38))
    r.ev("wrap", state + ".active")
    r.do(
        key("ArrowDown", "ArrowDown", 40),
        key("ArrowDown", "ArrowDown", 40),
        key("Enter", "Enter", 13),
        chips_n(1),
        until(shut, 8000),
    )  # picks the second row; never sends
    r.ev(
        "picked",
        "["
        + INPUT
        + ".value, "
        + chips
        + ", "
        + INPUT
        + ".getAttribute('aria-expanded'), "
        + posts
        + ".length]",
    )
    r.do(*typ("#mi", opened))
    r.do(key("Escape", "Escape", 27), until(shut, 8000))
    r.ev("esc", "[" + INPUT + ".value, " + INPUT + ".getAttribute('aria-expanded')]")
    r.do(*typ("#min"))  # Esc closed this "#": nothing may reopen it (waits the full debounce)
    r.ev("stillShut", INPUT + ".getAttribute('aria-expanded')")
    r.do(*typ("x #a", opened))
    r.do(key("Tab", "Tab", 9), chips_n(2), until(shut, 8000))
    r.do(*typ("#b", opened))
    r.js("document.querySelectorAll('#chat-pk li')[2].click()")
    r.do(chips_n(3), until(shut, 8000), *typ("#c", opened))
    # row 0 is a page already picked: Enter takes nothing and closes the list (the toast comes at the fourth, below)
    r.do(key("Enter", "Enter", 13), until(shut, 8000))
    r.ev("three", "[" + chips + ".map((c) => c[0]), " + TOAST + "]")
    r.do(*typ("#d", opened))
    r.do(
        key("ArrowDown", "ArrowDown", 40),
        key("ArrowDown", "ArrowDown", 40),
        key("ArrowDown", "ArrowDown", 40),
        key("Enter", "Enter", 13),
        until(shut, 8000),
    )  # a 4th: refused, said, the text stays
    r.ev("fourth", "[" + chips + ".length, " + TOAST + ", " + INPUT + ".value]")
    r.do(click("#chat-files button[aria-label='Remove Heap <b>sort</b>']"), wait(100))
    r.ev("removed", chips + ".map((c) => c[0])")
    r.js("window.__type('what do they say?')")
    r.do(key("Enter", "Enter", 13), until("!!window.__stream"), wait(150))
    r.ev("sent", posts)
    r.ev("after", chips)
    g = r.go(tmp_path, url, scheme=scheme, limit=150)
    assert g["theme"][0] is (scheme == "dark")
    assert (
        g["closed"][:2] == ["chat-pk", "listbox"]
        and g["closed"][2] == {"expanded": "false", "active": None, "rows": []}
        and g["closed"][3] == "combobox"
    )
    assert g["inWord"] == ["false", 0]
    assert g["asked"] == ["/api/chat/pages?q=He"]
    rows = [
        ["option", "chat-pk-0", "true", ["Heap <b>sort</b>", "concept"]],
        ["option", "chat-pk-1", "false", ["Min heap", "note"]],
        ["option", "chat-pk-2", "false", ["Heaps, a paper", "resource"]],
        ["option", "chat-pk-3", "false", ["Heap four", "note"]],
    ]
    assert g["open"] == {"expanded": "true", "active": "chat-pk-0", "rows": rows}
    assert g["down"]["active"] == "chat-pk-1" and g["down"]["rows"][1][2] == "true"
    assert g["wrap"] == "chat-pk-3"
    assert g["picked"] == ["see ", [["Min heap", "Remove Min heap"]], "false", 0]
    assert g["esc"] == ["#mi", "false"] and g["stillShut"] == "false"
    assert g["three"][0] == ["Min heap", "Heap <b>sort</b>", "Heaps, a paper"]
    assert g["fourth"] == [3, "Up to 3 pages", "#d"]
    assert g["removed"] == ["Min heap", "Heaps, a paper"]
    assert g["sent"] == [
        {"id": None, "text": "what do they say?", "pages": ["min-heap", "heap-paper"]}
    ]
    assert g["after"] == []


@SLOW
@GROUP
def test_a_saved_tag_shows_the_saved_in_this_chat_card_and_its_undo_posts_the_events(tmp_path, url):
    """B2-022: the //tag reply is words from Keepfold, with a "Saved in this chat" card; Undo of a
    line posts its event ids to the receipts route and turns into "Undone."; a refused line has
    no Undo."""
    ids = ["01HZZZZZZZZZZZZZZZZZZZZZZZ"]
    r = Run()
    r.js("window.__r['/api/receipts/undo'] = {ok: true, undone: 1, kept: 0}")
    saved = [
        {"say": "//pref saved to me/preferences", "events": ids},
        {"say": "//fact line: not saved <b>x</b>", "events": []},
    ]
    r.ev(
        "ask",
        "window.__ask('//pref: tables', [{t: 'start', model: 'Keepfold'}, {t: 'saved', saved: "
        + json.dumps(saved)
        + "}, {t: 'text', s: 'ok'}, {t: 'done', seconds: 0, remembers: 0}])",
    )
    r.ev(
        "card",
        "[document.querySelector('.chat-saved strong').textContent, "
        + "document.querySelectorAll('.chat-saved li').length, "
        + "document.querySelectorAll('.chat-saved li button').length, "
        + "document.querySelectorAll('.chat-saved b').length]",
    )
    r.js("document.querySelector('.chat-saved li button').click()")
    r.until("!document.querySelector('.chat-saved li button')")
    r.ev("after", "document.querySelector('.chat-saved li').textContent")
    r.ev("posted", LOGCALLS % "/api/receipts/undo")
    g = r.go(tmp_path, url)
    assert g["card"] == ["Saved in this chat", 2, 1, 0]  # the refused line is text, with no Undo
    assert "Undone." in g["after"] and g["posted"] == [{"events": ids}]
