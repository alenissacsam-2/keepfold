# ruff: noqa: E501, F811
"""Chat in the real browser: the composer keys, past chats, the settings popover, layout and a11y.
Part 2 of 2; the shared setup is in _web_chat_helpers.py."""

import json
import os
from datetime import datetime
from pathlib import Path

import pytest
from _web_chat_helpers import (
    CHAT_STUB,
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
    DIALOG_OPEN,
    TIMEZONES,
    click,
    days_init,
    key,
    live,
    until,
    url,
    wait,
)
from a11y_harness import check_a11y
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


FOCUS = "document.getElementById('chat-input').focus(); 0"


# ---- the composer: keys, the guard, the box ----


@SLOW
@GROUP
def test_enter_sends_shift_enter_and_composing_do_not_an_empty_box_asks_and_the_box_grows(
    tmp_path, url
):
    keydown = "(init) => { const t = document.getElementById('chat-input'); const e = new KeyboardEvent('keydown', Object.assign({bubbles: true, cancelable: true, key: 'Enter'}, init)); t.dispatchEvent(e); return e.defaultPrevented; }"
    r = Run()
    r.do({"op": "eval", "js": FOCUS, "skip": True}, key("Enter", "Enter", 13), wait(150))
    r.ev("empty", "[" + TOAST + ", window.__n]")
    r.js("window.__type('one line')")
    r.ev("h1", INPUT + ".getBoundingClientRect().height")
    r.js("window.__type('a\\nb\\nc')")
    r.ev("h3", INPUT + ".getBoundingClientRect().height")
    r.js("window.__type(Array(12).fill('line').join('\\n'))")
    r.ev(
        "h12",
        "["
        + INPUT
        + ".getBoundingClientRect().height, getComputedStyle("
        + INPUT
        + ").overflowY, "
        + INPUT
        + ".rows]",
    )
    r.ev("shift", "[(" + keydown + ")({shiftKey: true}), window.__n]")
    r.ev("ime", "[(" + keydown + ")({isComposing: true}), window.__n]")
    r.ev("plain", "(" + keydown + ")({})")
    r.do(until("window.__n === 1"))  # the send first asks the app whether to ask (GET), then posts
    g = r.go(tmp_path, url)
    assert g["empty"] == ["Type a message first.", 0]
    assert g["h1"] < g["h3"] < g["h12"][0] and g["h12"][1] == "auto" and g["h12"][2] == 6
    assert g["shift"] == [False, 0] and g["ime"] == [False, 0] and g["plain"] is True


@SLOW
@GROUP
def test_send_double_clicked_is_not_a_stop_a_stop_later_is(tmp_path, url):
    stopped = "document.getElementById('chat-log').textContent.includes('Stopped before the end.')"
    r = Run()
    r.js(
        "window.__type('q1'); const b = document.getElementById('chat-send'); b.click(); b.click()"
    )
    r.until("!!window.__stream")
    r.js("window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Hello'})")
    r.do(wait(100))
    r.ev(
        "double",
        "[window.__send(), " + stopped + ", " + LOGCALLS % "/api/chat" + ".length]",
    )
    r.do(wait(450), click("#chat-send"), wait(300))
    r.ev("later", "[window.__send(), " + stopped + "]")
    g = r.go(tmp_path, url)
    assert g["double"] == ["Stop", False, 1] and g["later"] == ["Send", True]


MSG_TOP = "(() => { const m = [...document.querySelectorAll('.msg.you')].pop(); return Math.round(m.getBoundingClientRect().top); })()"


def at_top(width):
    """The sent message's top is 72 px under the sticky chat bar (1000 px up: 56 px bar + 16 px), 24 px where the bar is static."""
    lo, hi = (71, 73) if width >= 1000 else (0, 24)  # 71-73: Math.round of the 72 px anchor
    return f"(() => {{ const t = {MSG_TOP}; return t >= {lo} && t <= {hi}; }})()", lo, hi


LONG = {
    "t": "tok",
    "s": "\n\n".join(f"Paragraph {i} of a long answer about heaps." for i in range(90)),
}


@SLOW
@GROUP
def test_the_page_does_not_chase_a_stream_a_long_answer_offers_jump_to_latest_esc_stops_copy_leaves_markers_out(
    tmp_path, url
):
    """D10-D13: the sent message goes to the top and the page stays there as the answer streams; a long
    answer shows Jump to latest, which goes to the end; Esc stops; Copy leaves the [n] markers out."""
    y = "[Math.round(scrollY), Math.round(document.documentElement.scrollHeight - innerHeight)]"
    r = Run()
    r.js("document.querySelector('.ks-main').style.minHeight = '3000px'; window.scrollTo(0, 0)")
    r.js("window.__type('q1'); document.getElementById('chat-send').click()")
    r.until("!!window.__stream")
    r.js("window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Hello'})")
    r.until(
        "document.getElementById('chat-log').textContent.includes('Hello') && " + at_top(1440)[0],
        8000,
    )
    r.ev("streaming", "[window.__send(), " + MSG_TOP + ", !!document.querySelector('.new-text')]")
    r.js("window.__stream.push(" + json.dumps(LONG) + ")")
    r.until("!!document.querySelector('.new-text')")
    r.ev(
        "long",
        "["
        + MSG_TOP
        + ", (document.querySelector('.new-text') || {textContent: ''}).textContent.trim()]",
    )
    r.js("window.scrollTo(0, 0)")  # the reader scrolls up
    r.until(
        "new Promise((d) => requestAnimationFrame(() => requestAnimationFrame(() => d(Math.round(scrollY) === 0))))"
    )
    r.js("window.__stream.push({t: 'tok', s: ' more [1]'})")
    r.do(wait(250))
    r.ev("scrolledUp", "[Math.round(scrollY), !!document.querySelector('.new-text')]")
    r.do(click(".new-text"))
    r.until("!document.querySelector('.new-text')")
    r.ev("jumped", "[" + y + ", !!document.querySelector('.new-text')]")
    r.do({"op": "eval", "js": FOCUS, "skip": True}, key("Escape", "Escape", 27))
    r.until("document.getElementById('chat-log').textContent.includes('Stopped before the end.')")
    r.ev(
        "stopped",
        "[window.__send(), document.getElementById('chat-log').textContent.includes('Stopped before the end.'), document.activeElement.id]",
    )
    r.do(click(".msg.bot .msg-acts button"))
    r.until("window.__clip.length === 1")
    r.ev(
        "copied",
        "[window.__clip.slice(-1)[0].slice(-12), document.querySelector('.msg.bot .msg-acts button').textContent.trim(), document.getElementById('announce').textContent]",
    )
    r.js(
        "window.__ask('q2', [{t: 'start', model: 'm'}, {t: 'tok', s: 'A heap [1] is a tree [1, 2].'}, {t: 'src', sources: [{n: 1, path: 'a.md', title: 'A', kind: 'note'}]}, {t: 'done', seconds: 1}]); document.activeElement.blur()"
    )
    r.until("document.getElementById('chat-log').textContent.includes('is a tree')", 8000)
    r.until("!!document.querySelector('.msg.bot:last-of-type .msg-acts button')", 8000)
    r.js("document.querySelector('.msg.bot:last-of-type .msg-acts button').click()")
    r.until("window.__clip.length === 2")
    r.ev(
        "whole",
        "[window.__clip.slice(-1)[0], document.activeElement.id, window.__send()]",
    )
    g = r.go(tmp_path, url, limit=150)
    assert g["streaming"] == ["Stop", g["streaming"][1], False] and 71 <= g["streaming"][1] <= 73
    # the page did not move to the end of the 90 paragraphs: the message is still at the top, and the chip offers the way down
    assert 71 <= g["long"][0] <= 73 and g["long"][1] == "Jump to latest"
    assert g["scrolledUp"] == [0, True]  # a reader who scrolled up is left there
    assert g["jumped"][0][0] >= g["jumped"][0][1] - 48 and g["jumped"][1] is False
    assert g["stopped"] == ["Send", True, "chat-input"]
    assert g["copied"][0].endswith("more") and g["copied"][1] == "Copied"
    assert g["whole"][0] == "A heap is a tree." and g["whole"][2] == "Send"


@SLOW
@GROUP
@pytest.mark.parametrize(
    "size,reduced",
    [((1280, 800), False), ((375, 812), False), ((1280, 800), True)],
    ids=["desktop", "phone", "reduced-motion"],
)
@pytest.mark.parametrize("old", [False, True], ids=["new-chat", "open-chat"])
def test_a_sent_message_sits_at_the_top_and_stays_while_a_long_answer_streams(
    tmp_path, url, size, reduced, old
):
    """On a new chat and an open one, desktop and phone, with reduced motion (an instant scroll): after
    Send the message's top is within 24 px of the view's top, and it stays there as tokens stream."""
    r = Run()
    if old:  # a chat with two turns is open (the past-chats list; click() works while it is hidden on a phone)
        r.js("document.querySelector('.chat-open').click()")
        r.until("document.querySelectorAll('.msg').length >= 2", 6000)
    r.js("window.__type('where do heaps come from?'); document.getElementById('chat-send').click()")
    r.until("!!window.__stream")
    r.js("window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Short start.'})")
    js, lo, hi = at_top(size[0])
    r.until(js, 8000)
    r.ev("first", MSG_TOP)
    for i in range(3):
        r.js("window.__stream.push(" + json.dumps(LONG) + ")")
        r.do(wait(300))
        r.ev(f"t{i}", "[" + MSG_TOP + ", Math.round(scrollY)]")
    g = r.go(tmp_path, url, width=size[0], height=size[1], reduced=reduced, limit=150)
    assert lo <= g["first"] <= hi
    for i in range(3):
        assert lo <= g[f"t{i}"][0] <= hi, g[f"t{i}"]


# ---- past chats: open, the memory line, delete ----


@SLOW
@GROUP
def test_opening_a_past_chat_shows_it_marks_where_the_model_remembers_and_the_narrow_select_does_the_same(
    tmp_path, url
):
    r = Run()
    r.do(
        click(".chat-item:nth-child(2) .chat-open"),
        until("document.querySelectorAll('.msg').length === 4"),
    )
    r.ev(
        "open",
        "[[...document.querySelectorAll('.msg')].map((m) => m.className), document.querySelector('.chat-item.on .chat-open').getAttribute('aria-current'), document.activeElement.id, document.getElementById('chat-pick').textContent]",
    )
    r.ev(
        "mem",
        "(() => { const m = document.querySelector('.chat-mem'); return [m.textContent, m.previousElementSibling.textContent.includes('graphs?')]; })()",
    )
    r.do({"op": "viewport", "w": 600, "h": 800}, wait(300))
    r.ev(
        "narrow",
        "[getComputedStyle(document.querySelector('.chat-past')).display, getComputedStyle(document.getElementById('chat-pick')).display]",
    )
    r.do(click("#chat-pick"), until("!!document.querySelector('.k-pop-item')"))
    r.ev("opts", "[...document.querySelectorAll('.k-pop-item')].map((o) => o.textContent)")
    r.do(click(".k-pop-item[data-opt=c1]"))
    r.until("document.querySelectorAll('.msg').length === 2")
    r.ev(
        "viaSelect",
        "[document.getElementById('chat-pick').textContent, document.querySelector('.chat-mem')]",
    )
    r.do(
        wait(400),
        click("#chat-pick"),
        until("!!document.querySelector('.k-pop-item')"),
        click(".k-pop-item[data-opt='']"),
    )
    r.until("!!document.querySelector('.chat-empty')")
    r.ev(
        "fresh",
        "[document.getElementById('chat-pick').textContent, !!document.querySelector('.chat-empty')]",
    )
    g = r.go(tmp_path, url)
    assert g["open"][1:] == ["true", "chat-input", "Graphs <b>x</b>, 2 Jan 2020"]
    assert g["open"][0] == ["msg you", "msg bot", "msg you", "msg bot"]
    assert g["mem"] == ["The model remembers from here", True]
    assert g["opts"] == ["New chat", "Heaps, today", "Graphs <b>x</b>, 2 Jan 2020"]
    assert g["narrow"] == ["none", "flex"]
    assert g["viaSelect"] == ["Heaps, today", None] and g["fresh"] == ["New chat", True]


@SLOW
@GROUP
def test_deleting_a_chat_holds_the_button_for_1_2_s_posts_once_and_reloads(tmp_path, url):
    r = Run()
    r.ev(
        "del",
        "[...document.querySelectorAll('.chat-del')].map((b) => b.getAttribute('aria-label'))",
    )
    r.do(
        {"op": "move", "sel": ".chat-item:first-child"},
        until("getComputedStyle(document.querySelector('.chat-del')).opacity === '1'", 3000),
    )  # the hover fades the button in
    r.ev("visible", "getComputedStyle(document.querySelector('.chat-del')).opacity")
    r.do({"op": "down", "sel": ".chat-del"}, wait(400), {"op": "up"}, wait(400))
    r.ev("early", [LOGCALLS % "/api/chat/delete", "!!document.querySelector('.dialog')"])
    r.do({"op": "down", "sel": ".chat-del"}, wait(1500), {"op": "up"}, wait(500))
    r.ev(
        "deleted",
        "["
        + LOGCALLS % "/api/chat/delete"
        + ", !!document.querySelector('.dialog'), window.__log.filter((c) => c.u === '/api/chat').length]",
    )
    g = r.go(tmp_path, url)
    assert g["del"] == ["Delete chat: Heaps", "Delete chat: Graphs <b>x</b>"]
    assert g["visible"] == "1"
    assert g["early"] == [[], False]  # a short press does nothing, and no dialog opens
    assert g["deleted"] == [[{"id": "c1"}], False, 2]  # posted once, the section asked again


@SLOW
@GROUP
def test_a_bare_activation_of_delete_opens_the_confirm_dialog_which_deletes_on_ok(tmp_path, url):
    r = Run()
    r.js(
        "document.querySelector('.chat-del').click()"
    )  # a screen reader's click: no press before it
    r.do(until(DIALOG_OPEN))
    r.ev(
        "dialog",
        "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, document.getElementById('confirm-ok').textContent.trim(), document.activeElement.id]",
    )
    r.do(click("#confirm-no"), wait(300))
    r.ev("cancelled", LOGCALLS % "/api/chat/delete")
    r.js("document.querySelector('.chat-del').click()")
    r.do(until(DIALOG_OPEN), click("#confirm-ok"), wait(500))
    r.ev("deleted", LOGCALLS % "/api/chat/delete")
    g = r.go(tmp_path, url)
    assert g["dialog"] == [
        "Delete this chat?",
        "“Heaps” is deleted from this computer. This cannot be undone.",
        "Delete",
        "confirm-no",
    ]
    assert g["cancelled"] == []
    assert g["deleted"] == [{"id": "c1"}]


@SLOW
@GROUP
def test_delete_all_chats_holds_to_confirm_then_toasts_the_count_and_clears_the_log(tmp_path, url):
    r = Run()
    r.do(click(".chat-open"), until("!!document.querySelector('.msg')"))
    r.do(click("#chat-settings"), until("!!document.getElementById('chat-length')"))
    r.ev(
        "label",
        "[...document.querySelectorAll('.pop .k-hold')].map((b) => b.textContent.trim())",
    )
    # a person presses once the button is scrolled to, under the pointer, and the popover has settled its focus: wait for all (a toast or a late move of the popup can cover the button on a slow runner)
    pressable = (
        "(() => { const h = document.querySelector('.pop .k-hold'); if (!h) return false; h.scrollIntoView({ block: 'center' }); const b = h.getBoundingClientRect(); const e = document.elementFromPoint(b.left + b.width / 2, b.top + b.height / 2); "
        "return !!e && h.contains(e) && document.querySelector('.pop').contains(document.activeElement); })()"
    )
    r.do(
        until(pressable, 8000),
        {"op": "down", "sel": ".pop .k-hold"},
        until(
            "document.querySelector('.pop .k-hold').dataset.phase !== 'idle'", 3000
        ),  # the press started the fill
        until(LOGCALLS % "/api/chat/delete" + ".length > 0", 8000),
        {"op": "up"},
        wait(600),
    )
    r.ev(
        "after",
        "["
        + LOGCALLS % "/api/chat/delete"
        + ", "
        + TOAST
        + ", document.querySelectorAll('.msg').length, !!document.querySelector('.chat-empty')]",
    )
    g = r.go(tmp_path, url)
    assert g["label"] == ["Hold to delete all chats"]
    assert g["after"] == [[{"all": True}], "Deleted 2 chats.", 0, True]


# ---- Chat settings: the popover ----


@SLOW
@GROUP
def test_chat_settings_is_a_popover_with_every_control_saved_once_on_change_with_the_saved_mark(
    tmp_path, url
):
    posts = LOGCALLS % "/api/chat/settings"
    saved = "[...document.querySelectorAll('.pop .saved')].map((s) => s.textContent.trim())"

    shown_opts = "[...document.querySelectorAll('[role=option]')].filter((o) => o.getClientRects().length)"  # Base UI keeps a closed popup's options in the DOM, unrendered

    def pick_option(
        trigger, label, n
    ):  # a Base UI select: open it, choose by its option, wait for the n-th post and for its popup to be gone
        return [
            click(trigger),
            until(f"{shown_opts}.some((o) => o.textContent.trim() === '{label}')"),
            {
                "op": "eval",
                "js": f"{shown_opts}.find((o) => o.textContent.trim() === '{label}').click()",
                "skip": True,
            },
            until(f"({posts}).length === {n} && {shown_opts}.length === 0"),
        ]

    r = Run()
    r.ev(
        "closed",
        "[document.getElementById('chat-settings').textContent.trim(), document.getElementById('chat-settings').getAttribute('aria-expanded'), !!document.querySelector('.pop')]",
    )
    r.do(click("#chat-settings"), until("!!document.getElementById('chat-length')"))
    r.ev(
        "labels",
        "[document.querySelector('.pop').getAttribute('role'), document.querySelector('.pop').getAttribute('aria-label'), [...document.querySelectorAll('.pop label, .pop .lbl')].map((l) => l.textContent.trim()), [...document.querySelectorAll('.pop .k-btn')].map((b) => b.textContent.trim()), document.getElementById('chat-length').textContent.trim(), document.getElementById('chat-k').textContent.trim()]",
    )
    r.do(*pick_option("#chat-length", "Short", 1), until(f"({saved}).length === 1"))
    r.ev("length", [posts, saved])
    r.do(
        {
            "op": "eval",
            "js": "document.querySelector('.pop input[type=range]').focus()",
            "skip": True,
        },
        key("ArrowRight", "ArrowRight", 39),
        until(f"({posts}).length === 2 && ({saved}).length === 1"),
    )
    r.ev("temp", [posts, saved])
    r.do(*pick_option("#chat-k", "4", 3))
    r.ev("k", [posts, saved])
    for i in range(1, 5):  # the visible control (Base UI keeps its own input hidden)
        r.do(
            click(f".pop fieldset label:nth-of-type({i}) .chat-cb"),
            until(f"({posts}).length === {3 + i}"),
        )
    r.do(
        click("#chat-keep-label .chat-cb"),
        until(
            f"({posts}).length === 8 && [...document.querySelectorAll('.pop [role=checkbox]')].every((c) => c.getAttribute('aria-checked') === 'false')"
        ),
    )  # the box is controlled: it flips when the answer lands, not when the post leaves
    r.ev(
        "boxes",
        [
            posts,
            "[...document.querySelectorAll('.pop [role=checkbox]')].map((c) => c.getAttribute('aria-checked'))",
        ],
    )
    r.ev(
        "legend",
        "[document.querySelector('.pop fieldset legend').textContent, [...document.querySelectorAll('.pop fieldset label')].map((l) => l.textContent.trim())]",
    )
    r.js(
        "const b = [...document.querySelectorAll('.pop .k-btn')].find((b) => b.textContent.trim() === 'Run Chat test'); b.click(); b.click()"
    )
    r.do(wait(400))
    r.ev("test", LOGCALLS % "/api/chat/eval")
    # a failure: an error toast, and no Saved mark
    r.do(wait(1700))  # the last Saved mark has gone
    r.js(
        "window.__r['/api/chat/settings'] = {status: 500, json: {error: 'boom /api/chat/settings'}}"
    )
    r.do(click("#chat-keep-label .chat-cb"), wait(400))
    r.ev(
        "fail",
        [
            TOAST,
            "document.querySelector('.toast').getAttribute('data-type')",
            "[...document.querySelectorAll('.pop .saved')].length",
        ],
    )
    r.do(
        key("Escape", "Escape", 27), until("!document.querySelector('.pop')")
    )  # the popup leaves after its exit transition (macOS CI still had it at 300 ms)
    r.ev(
        "esc",
        "[!!document.querySelector('.pop'), document.getElementById('chat-settings').getAttribute('aria-expanded')]",
    )
    g = r.go(tmp_path, url, limit=150)
    assert g["closed"] == ["Chat settings", "false", False]
    assert g["labels"][:2] == ["dialog", "Chat settings"]
    assert g["labels"][2] == [
        "Answer length",
        "Creativity",
        "Pages read per answer",
        "Search in",
        "Notes and mistakes",
        "Saved AI chats",
        "Browsing",
        "Private notes and browsing",
        "Keep chat history",
    ]
    assert g["labels"][3] == ["Hold to delete all chats", "Run Chat test"] and g["labels"][4:] == [
        "Normal",
        "6",
    ]
    assert g["length"] == [[{"length": "short"}], ["Saved"]]
    assert g["temp"][0] == [{"length": "short"}, {"temperature": 0.6}] and g["temp"][1] == ["Saved"]
    assert g["k"][0][-1] == {"passages": 4}
    assert g["boxes"][0][3:] == [
        {"sources": {"notes": False}},
        {"sources": {"chats": False}},
        {"sources": {"browsing": False}},
        {"sources": {"private": False}},
        {"history": False},
    ]
    assert g["boxes"][1] == ["false"] * 5
    assert g["legend"][0] == "Search in"
    assert g["test"] == [{}]  # a double click posts once
    assert (
        g["fail"][0] == "boom /api/chat/settings" and g["fail"][1] == "error" and g["fail"][2] == 0
    )
    assert g["esc"] == [False, "false"]


@SLOW
@GROUP
def test_the_settings_popover_is_remembered_open_across_sections_and_the_chat_test_result_shows_in_it(
    tmp_path, url
):
    job = {
        "name": "Chat test",
        "section": "chat",
        "running": False,
        "seconds": 3,
        "error": None,
        "result": {
            "kind": "chat_eval",
            "result": "pass",
            "passed": 38,
            "ran": 40,
            "blocked": 0,
            "model": "qwen",
            "bar": 36,
            "total": 40,
            "manifest": "demo",
            "stopped": False,
            "queries": {"exact": 5},
            "misses": {"no_data": 1},
            "blockers": [],
            "failures": [{"id": "q1", "question": "Which?", "why": "no source", "answer": "none"}],
        },
    }
    r = Run()
    r.do(click("#chat-settings"), until("!!document.querySelector('.pop')"))
    r.do(
        TO_STATUS,
        wait(400),
        TO_CHAT,
        until("!!document.getElementById('chat-input')"),
        wait(500),
    )
    r.ev(
        "remembered",
        "[!!document.querySelector('.pop'), document.getElementById('chat-settings').getAttribute('aria-expanded')]",
    )
    r.js("window.__r['/api/job'] = {job: " + json.dumps(job) + "}")
    r.js(
        "[...document.querySelectorAll('.pop .k-btn')].find((b) => b.textContent.trim() === 'Run Chat test').click()"
    )
    r.until("!!document.querySelector('.test-out')", 6000)
    r.ev(
        "out",
        "[document.querySelector('.test-out h3').textContent, document.querySelector('.test-out').textContent]",
    )
    g = r.go(tmp_path, url, limit=150)
    assert g["remembered"] == [True, "true"]
    assert g["out"][0] == "Last action: Chat test finished"
    assert (
        "Score pass: 38 of 40 passed" in g["out"][1]
        and "q1 Which?, no source. Answer: none" in g["out"][1]
        and "·" not in g["out"][1]
    )


@SLOW
@GROUP
def test_a_chat_job_refused_for_disk_space_asks_once_and_continue_anyway_posts_the_same_body_with_override_exactly_once(
    tmp_path, url
):
    """, a chat job (Run Chat test): {disk} opens one confirm with the app's words; Cancel posts nothing more; Continue anyway re-posts
    the same body plus override: true, once."""
    posts = LOGCALLS % "/api/chat/eval"
    dialog = "(() => { const d = [...document.querySelectorAll('.dialog')]; return [d.length, d.length && d[0].querySelector('.dialog-title').textContent, d.length && d[0].querySelector('.dialog-body').textContent]; })()"
    run = "[...document.querySelectorAll('.pop .k-btn')].find((b) => b.textContent.trim() === 'Run Chat test').click()"
    r = Run()
    r.js(
        "window.__r['/api/chat/eval'] = (b) => (b.override ? {ok: true} : {disk: 'Only 1.1 GB is free on C:. This needs about 4 GB.'})"
    )
    r.do(click("#chat-settings"), until("!!document.querySelector('.pop')"))
    r.js(run)
    r.until(DIALOG_OPEN)
    r.ev("dialog", dialog)
    r.ev("first", posts)
    r.do(click("#confirm-no"), until("!document.querySelector('.dialog')"), wait(300))
    r.ev("cancelled", posts)
    r.js(run)
    r.until(DIALOG_OPEN)
    r.do(
        click("#confirm-ok"),
        until(f"({posts}).length === 3"),
        until("!document.querySelector('.dialog')"),
        wait(300),
    )
    r.ev("last", posts)
    g = r.go(tmp_path, url, limit=150)
    assert g["dialog"] == [
        1,
        "Not enough free space",
        "Only 1.1 GB is free on C:. This needs about 4 GB.",
    ]
    assert g["first"] == [{}] and g["cancelled"] == [{}]
    assert g["last"] == [{}, {}, {"override": True}]


@SLOW
@GROUP
@pytest.mark.parametrize(("tz", "hour"), TIMEZONES)
def test_the_past_chats_show_the_local_day_far_from_utc_and_yesterday_by_local_time(
    tmp_path, url, tz, hour
):
    """(test_app_js.py::test_an_old_date_is_the_local_day_far_from_utc): under America/Los_Angeles and Pacific/Auckland a chat from 10 UTC days
    ago, whose UTC date is not its local date, shows the local date in words; one from local yesterday says "yesterday"."""
    patch = (
        "window.__r['/api/chat'].chats = window.__r['/api/chat/list'].chats = [{id: 'c1', title: 'Old', updated: window.__days.old, count: 2}, "
        "{id: 'c2', title: 'Yday', updated: window.__days.yday, count: 2}]; 0"
    )
    r = Run()
    r.ev("days", "window.__days")
    r.ev(
        "side",
        "[...document.querySelectorAll('.chat-list .chat-open')].map((b) => [b.querySelector('.t').textContent, b.querySelector('.d').textContent])",
    )
    r.do(
        {"op": "viewport", "w": 600, "h": 800},
        wait(300),
        click("#chat-pick"),
        until("!!document.querySelector('.k-pop-item')"),
    )
    r.ev("pick", "[...document.querySelectorAll('.k-pop-item')].map((o) => o.textContent)")
    g = r.go(tmp_path, url, timezone=tz, init=[CHAT_STUB, days_init(tz, hour), patch])
    d = g["days"]
    assert (
        d["zone"] == tz and d["localOld"] != d["utcOld"]
    )  # the zone took, and the UTC date is the wrong one
    old = datetime.strptime(
        d["localOld"], "%Y-%m-%d"
    )  # past a week the date reads "11 Dec" (the year only when it is not this one)
    said = f"{old.day} {old:%b}" + (
        "" if old.year == int(d["localToday"][:4]) else f" {old.year}"
    )  # the page's year, not the runner's (Auckland reaches 1 Jan first)
    assert g["side"] == [["Old", said], ["Yday", "yesterday"]]
    assert g["pick"] == ["New chat", f"Old, {said}", "Yday, yesterday"]


# ---- the narrow layout and the shape of the page ----


@SLOW
@GROUP
def test_at_320_the_list_hides_the_select_shows_and_nothing_scrolls_sideways(tmp_path, url):
    wide = "document.scrollingElement.scrollWidth <= document.scrollingElement.clientWidth"
    r = Run()
    r.do({"op": "viewport", "w": 320, "h": 700}, wait(400))
    r.ev(
        "n",
        "[getComputedStyle(document.querySelector('.chat-past')).display, getComputedStyle(document.getElementById('chat-pick')).display, "
        + wide
        + ", document.querySelectorAll('.examples')[0].style.gridTemplateColumns, getComputedStyle(document.querySelector('.examples')).gridTemplateColumns.split(' ').length]",
    )
    r.do(click("#chat-settings"), until("!!document.querySelector('.pop')"), wait(300))
    r.ev(
        "pop",
        "["
        + wide
        + ", document.querySelector('.pop').getBoundingClientRect().right <= innerWidth]",
    )
    g = r.go(tmp_path, url)
    assert g["n"][0] == "none" and g["n"][1] == "flex" and g["n"][2] is True and g["n"][4] == 1
    assert g["pop"] == [True, True]


@SLOW
@GROUP
def test_the_composer_stays_above_the_job_line_and_the_page_has_one_log_region(tmp_path, url):
    r = Run()
    r.ev(
        "shape",
        "[document.querySelectorAll('[role=log]').length, document.querySelectorAll('main h1').length, getComputedStyle(document.querySelector('.composer')).position, document.getElementById('chat-log').getAttribute('aria-live'), document.getElementById('chat-log').getAttribute('aria-label')]",
    )
    r.do(click(".chat-open"), until("!!document.querySelector('.msg')"))
    r.js(
        "document.getElementById('chat-log').style.minHeight = '2500px'; window.scrollTo(0, 0)"
    )  # a long conversation: the composer stays fixed at the bottom
    r.ev(
        "sticky",
        "(() => { const b = document.querySelector('.composer').getBoundingClientRect(); return b.bottom <= innerHeight && b.bottom > innerHeight - 200; })()",
    )
    g = r.go(tmp_path, url)
    assert g["shape"] == [1, 1, "fixed", "polite", "Conversation"] and g["sticky"] is True


# ---- accessibility: the P2-2 harness on each state, in light, dark, forced colours, 320 px, 200 % ----

READY_A11Y = "!!document.getElementById('chat-input')"


def _a11y(tmp_path, url, setup=None, hash_="#chat"):
    report = check_a11y(url + hash_, tmp_path, ready_js=READY_A11Y, init=[CHAT_STUB], setup=setup)
    assert report["problems"] == [], report["problems"]


@SLOW
@GROUP
def test_a11y_the_empty_chat_and_the_missing_board(tmp_path, url):
    _a11y(
        tmp_path,
        url,
        "window.__r['/api/chat'] = {...window.__r['/api/chat'], missing: ['embed', 'llm'], llm_error: null, chats: []}; location.hash = '#status'; new Promise((r) => setTimeout(() => { location.hash = '#chat'; setTimeout(r, 600); }, 300))",
    )


@SLOW
@GROUP
def test_a11y_a_conversation_with_citations_sources_and_an_open_passage(tmp_path, url):
    _a11y(
        tmp_path,
        url,
        "document.querySelector('.chat-open').click(); window.__sleep(500).then(() => document.querySelector('.cite').click()).then(() => window.__sleep(500))",
    )


@SLOW
@GROUP
def test_a11y_thinking_streaming_stopped_and_failed(tmp_path, url):
    _a11y(
        tmp_path,
        url,
        "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300).then(() => { window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Part of an answer'}); return window.__sleep(300); })",
    )
    _a11y(
        tmp_path,
        url,
        "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300)",
    )
    _a11y(
        tmp_path,
        url,
        "window.__fail = {status: 500, json: {error: 'The model fell over.'}}; window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(500)",
    )
    _a11y(
        tmp_path,
        url,
        "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300).then(() => { window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Part'}); return window.__sleep(200); }).then(() => { window.__type('x'); document.getElementById('chat-send').click(); return window.__sleep(100); }).then(() => window.__sleep(500)).then(() => document.getElementById('chat-send').click()).then(() => window.__sleep(400))",
    )


@SLOW
@GROUP
def test_a11y_the_composer_with_chips_the_picker_and_the_drop_edge(tmp_path, url):
    _a11y(
        tmp_path,
        url,
        "window.__r['/api/chat/pages'] = "
        + json.dumps(PICK_PAGES)
        + "; window.__pickFile('notes.pdf', 100); window.__sleep(900).then(() => { window.__type('see #He'); return window.__sleep(500); })",
    )
    _a11y(
        tmp_path,
        url,
        "document.querySelector('.chat-sheet').dispatchEvent(new DragEvent('dragenter', {dataTransfer: window.__file('n.pdf', 5), bubbles: true, cancelable: true})); window.__sleep(300)",
    )


@SLOW
@GROUP
def test_a11y_the_settings_popover_and_a_select_open(tmp_path, url):
    _a11y(tmp_path, url, "document.getElementById('chat-settings').click(); window.__sleep(500)")
    _a11y(
        tmp_path,
        url,
        "document.getElementById('chat-settings').click(); window.__sleep(400).then(() => document.getElementById('chat-length').click()).then(() => window.__sleep(400))",
    )


@SLOW
@GROUP
def test_a11y_the_vault_less_chat(tmp_path, url):
    report = check_a11y(
        url + "#chat",
        tmp_path,
        ready_js="!!document.querySelector('.chat-missing strong')",
        init=[CHAT_STUB.replace("{vault: true, missing", "{vault: false, missing")],
    )
    assert report["problems"] == [], report["problems"]


# ---- screenshots: light and dark at 1440 and 320, per state (KEEPFOLD_SHOTS=<folder>) ----


@pytest.mark.skipif(
    not os.environ.get("KEEPFOLD_SHOTS"), reason="set KEEPFOLD_SHOTS=<folder> for screenshots"
)
def test_screenshots(tmp_path, url):
    d = Path(os.environ["KEEPFOLD_SHOTS"])
    d.mkdir(parents=True, exist_ok=True)
    states = {
        "empty": "0",
        "missing": "window.__r['/api/chat'] = {...window.__r['/api/chat'], missing: ['embed', 'llm']}; location.hash = '#status'; new Promise((r) => setTimeout(() => { location.hash = '#chat'; setTimeout(r, 600); }, 300))",
        "conversation": "document.querySelector('.chat-open').click(); window.__sleep(500).then(() => document.querySelector('.cite').click()).then(() => window.__sleep(500))",
        "thinking": "window.__type('why is the sky blue?'); document.getElementById('chat-send').click(); window.__sleep(1500)",
        "streaming": "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300).then(() => { window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Because the air scatters blue light **more** than red'}); return window.__sleep(300); })",
        "failed": "window.__fail = {status: 500, json: {error: 'The model fell over.'}}; window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(500)",
        "stopped": "window.__type('q'); document.getElementById('chat-send').click(); window.__sleep(300).then(() => { window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Half an answer'}); return window.__sleep(200); }).then(() => window.__sleep(500)).then(() => document.getElementById('chat-send').click()).then(() => window.__sleep(400))",
        "settings": "document.getElementById('chat-settings').click(); window.__sleep(500)",
        "picker": "window.__r['/api/chat/pages'] = "
        + json.dumps(PICK_PAGES)
        + "; window.__type('see #He'); window.__sleep(500)",
        "files": "window.__pickFile('notes.pdf', 100); window.__sleep(900)",
        "drop": "document.querySelector('.chat-sheet').dispatchEvent(new DragEvent('dragenter', {dataTransfer: window.__file('n.pdf', 5), bubbles: true, cancelable: true})); window.__sleep(300)",
        "novault": "window.__r['/api/chat'] = {vault: false}; location.hash = '#status'; new Promise((r) => setTimeout(() => { location.hash = '#chat'; setTimeout(r, 600); }, 300))",
    }
    only = os.environ.get("KEEPFOLD_STATES")
    for state, setup in states.items():
        if only and state not in only.split(","):
            continue
        for scheme in ("light", "dark"):
            for w, h in ((1440, 900), (320, 700)):
                steps = [
                    {
                        "op": "media",
                        "features": [{"name": "prefers-color-scheme", "value": scheme}],
                    },
                    {"op": "viewport", "w": w, "h": h},
                    wait(400),
                    {"op": "eval", "js": setup, "skip": True},
                    wait(400),
                    {"op": "shot", "path": str(d / f"{state}-{scheme}-{w}.png")},
                ]
                got = Run()
                got.steps = steps
                got.go(tmp_path, url, scheme=scheme)


@SLOW
@GROUP
def test_chat_asks_before_windows_hello_unlock_and_skip_send_their_choice_and_cancel_and_esc_send_nothing(
    tmp_path, url
):
    """With private notes on and the app locked (GET /api/chat/private says ask), Send opens
    "Use your private notes for this answer?" first. Cancel and Esc send nothing and keep the
    draft; "Answer without them" posts private: "skip" and the answer says so; "Unlock private
    notes" posts private: "unlock"; with no ask a send carries no flag."""
    posts = LOGCALLS % "/api/chat"
    draft = INPUT + ".value"
    send = "window.__type('q1'); document.getElementById('chat-send').click()"
    dialog = "[document.querySelector('.dialog-title').textContent, document.querySelector('.dialog-body').textContent, [...document.querySelectorAll('.dialog-actions .k-btn')].map((b) => b.textContent.trim()), document.activeElement.id]"
    r = Run()
    r.js("window.__r['/api/chat/private'] = {ask: true}")
    r.js(send)
    r.do(until(DIALOG_OPEN))
    r.ev("dialog", dialog)
    r.ev("held", "[" + posts + ".length, " + draft + "]")  # nothing sent yet, the draft stays
    r.do(click("#confirm-no"), until("!document.querySelector('.dialog')"), wait(300))
    r.ev("cancelled", "[" + posts + ".length, " + draft + "]")
    r.js("document.getElementById('chat-send').click()")
    r.do(
        until(DIALOG_OPEN),
        key("Escape", "Escape", 27),
        until("!document.querySelector('.dialog')"),
        wait(300),
    )
    r.ev("esc", "[" + posts + ".length, " + draft + "]")
    r.js("document.getElementById('chat-send').click()")
    r.do(until(DIALOG_OPEN), click("#confirm-alt"), until("!!window.__stream"))
    r.js(
        "window.__stream.push({t: 'start', model: 'm'}, {t: 'step', s: 'Answering without your private notes'})"
    )
    r.do(wait(200))
    r.ev(
        "skip",
        "["
        + posts
        + ", document.getElementById('chat-log').textContent.includes('Answering without your private notes')]",
    )
    r.js(
        "window.__stream.push({t: 'tok', s: 'Fine.'}, {t: 'done', seconds: 1}); window.__stream.end()"
    )
    r.do(until("document.querySelectorAll('.msg.bot').length === 1 && window.__send() === 'Send'"))
    r.js(send)
    r.do(until(DIALOG_OPEN), click("#confirm-ok"), until("window.__n === 2"))
    r.ev("unlock", posts)
    r.js(
        "window.__stream.push({t: 'start', model: 'm'}, {t: 'tok', s: 'Yes.'}, {t: 'done', seconds: 1}); window.__stream.end()"
    )
    r.do(until("window.__send() === 'Send'"))
    r.js(
        "window.__r['/api/chat/private'] = {ask: false}; window.__type('q3'); document.getElementById('chat-send').click()"
    )
    r.do(until("window.__n === 3"))
    r.ev("plain", posts)
    g = r.go(tmp_path, url, limit=150)
    assert g["dialog"] == [
        "Use your private notes for this answer?",
        "Your computer asks for your PIN, face or fingerprint once; your private notes then stay open while you use them.",
        ["Cancel", "Answer without them", "Unlock private notes"],
        "confirm-ok",
    ]
    assert g["held"] == [0, "q1"] and g["cancelled"] == [0, "q1"] and g["esc"] == [0, "q1"]
    assert g["skip"][1] is True and [b.get("private") for b in g["skip"][0]] == ["skip"]
    assert [b.get("private") for b in g["unlock"]] == ["skip", "unlock"]
    assert [b.get("private") for b in g["plain"]] == ["skip", "unlock", None]
