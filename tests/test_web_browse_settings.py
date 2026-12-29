# ruff: noqa: E501, F811
"""Browsing in the real browser: the boards, the privacy form, receiver and import settings.
Part 1 of 2; the shared setup is in _web_browse_helpers.py."""

import json

import pytest
from _web_browse_helpers import (
    AUDIENCE,
    CATS,
    FULL,
    LOCKED,
    LOGIN,
    NONE_FOUND,
    POSTS,
    SCANNED,
    SETTINGS,
    URLS,
    clean,
    commit,
    page,
    press,
    run,
    setup,
    typ,
    view,
    wt,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    TOASTS,
    click,
    ev,
    key,
    live,
    url,
    wait,
)
from _web_status_helpers import fnstub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


BOARDS = "[...document.querySelectorAll('#s-browse h2')].map((h) => h.textContent)"


# ---- the page: boards in order, texts, controls named, nothing but counts ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_page_has_its_boards_in_order_and_every_control_is_named(tmp_path, url):
    """The boards in order; the 8 categories each a Select named by the category with today's three options in today's order;
    the switches are settings rows; the three domain lists are one Seg over one 4-row field, labelled by what the chosen list does and tied to its help
    by aria-describedby."""
    init = setup(FULL, LOCKED)
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(BOARDS),
            ev(
                "[...document.querySelectorAll('#b-privacy .k-sel')].map((b) => [b.id, b.getAttribute('aria-label'), b.textContent])"
            ),
            ev(
                "[...document.querySelectorAll('#b-privacy [role=switch]')].map((c) => [document.getElementById(c.getAttribute('aria-labelledby')).textContent, c.getAttribute('aria-checked')])"
            ),
            ev(
                "[...document.querySelectorAll('#b-lists textarea')].map((t) => [t.id, t.rows, t.labels[0].textContent, document.getElementById(t.getAttribute('aria-describedby')).textContent, t.value])"
            ),
            ev(
                "[...document.querySelectorAll('#b-lists [role=radio]')].map((b) => [b.textContent, b.getAttribute('aria-checked')])"
            ),
            click("#b-aud-adult"),
            wt("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            ev("[...document.querySelectorAll('.k-pop-item')].map((i) => i.textContent)"),
            key("Escape", "Escape", 27),
            wait(200),
            ev(
                "[...document.querySelectorAll('#s-browse input, #s-browse textarea')].filter((e) => !e.labels || !e.labels.length).filter((e) => !e.getAttribute('aria-label') && e.getAttribute('aria-hidden') !== 'true' && e.type !== 'checkbox').map((e) => e.id)"
            ),
            ev(
                "document.querySelector('#s-browse').textContent.includes('Hide ID numbers')"
            ),  # test_app_js :3311: that switch lives on Connect
        ],
    )
    clean(out)
    boards, selects, boxes, areas, seg, options, unlabelled, hide = out["v"][:8]
    assert boards == [
        "Import status",
        "Privacy",
        "Domain lists",
        "Chats kept private",
        "Past history",
        "Receiver",
        "Actions",
    ]
    assert [s[:2] for s in selects[:8]] == [
        [f"b-aud-{c}", n]
        for c, n in zip(
            CATS,
            [
                "Adult",
                "Health",
                "Money and banking",
                "Betting",
                "Dating",
                "Sexuality",
                "Drugs",
                "Self-harm",
            ],
            strict=True,
        )
    ]
    assert [s[2] for s in selects[:8]] == ["Don't save"] + ["Local AI only"] * 7
    assert boxes == [
        ["Cloud AI apps can read", "false"],
        ["Local AI access (LM Studio only)", "false"],
    ]
    assert seg == [["Never record", "true"], ["Only record", "false"], ["Private only", "false"]]
    assert areas == [
        [
            "b-domains",
            4,
            "These sites are dropped before anything is stored.",
            "One domain per line, like example.com; a domain covers its subdomains.",
            "ads.example.net",
        ]
    ]
    assert options == ["Don't save", "Local AI only", "Cloud AI apps can read"]
    assert unlabelled == [], unlabelled
    assert hide is False


# ---- Privacy: every change applies at once; Undo puts it back; a refused one is put back with its reason ----

BLUR = "document.activeElement.blur(); true"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_line_that_is_not_a_domain_is_named_under_the_box_and_nothing_is_posted_until_it_is_fixed(
    tmp_path, url
):
    """U2-9 (c): the box checks each line with the server's own rule when it loses focus. The error names the lines (never the text), marks the
    box invalid and holds the Seg on its list; fixing the lines clears it and the list is saved."""
    init = setup(SCANNED, LOCKED, **{"/api/browse/settings": {"ok": True}})
    out = page(
        tmp_path,
        url,
        init,
        [
            typ("#b-domains", "ads.example.net\nhttps://tracker.example.org/x\nnot a domain"),
            run(BLUR),
            wait(250),
            ev(
                "(() => { const t = document.querySelector('#b-domains'); return [document.querySelector('#b-domains-err').textContent, t.getAttribute('aria-invalid'), t.getAttribute('aria-describedby'), document.querySelector('#b-domains-err').getAttribute('role')]; })()"
            ),
            ev(POSTS + ".length"),
            click("#b-lists [data-id=allow]"),
            wait(250),
            ev(
                "[document.querySelector('#b-lists [data-id=deny]').getAttribute('aria-checked'), document.activeElement.id]"
            ),
            typ("#b-domains", "ads.example.net\nTracker.Example.org"),
            ev("document.querySelector('#b-domains-err')"),
            run(BLUR),
            wait(300),
            ev(POSTS),
            click("#b-lists [data-id=allow]"),
            wait(250),
            ev("document.querySelector('#b-lists [data-id=allow]').getAttribute('aria-checked')"),
        ],
    )
    clean(out)
    err, posted, held, cleared, posts, moved = out["v"]
    assert err == [
        "Lines 2, 3 are not domains. Use names like example.com.",
        "true",
        "b-domains-help b-domains-err",
        "alert",
    ]
    assert posted == 0  # a bad list posts nothing
    assert held == ["true", "b-domains"]  # the Seg stays on its list, and the box has focus
    assert cleared is None  # fixed: the error is gone as it is typed
    assert [p[1]["deny"] for p in posts] == ["ads.example.net\nTracker.Example.org"]
    assert moved == "true"  # a good list lets the Seg move


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_each_row_keeps_to_one_sentence_and_how_this_works_opens_the_rest(tmp_path, url):
    """U2-9 (a, d): Privacy says one sentence per row and keeps the long explanation under a closed How this works line, which opens in
    place."""
    out = page(
        tmp_path,
        url,
        setup(FULL, LOCKED),
        [
            ev(
                "[...document.querySelectorAll('#b-vis .kr-detail, #b-local .kr-detail')].map((d) => d.textContent)"
            ),
            ev(
                "[...document.querySelectorAll('.st-how .st-more')].map((b) => [b.textContent, b.getAttribute('aria-expanded'), b.closest('.st-panel').id])"
            ),
            ev("document.querySelector('#b-how') === null"),
            click("#b-privacy .st-how .st-more"),
            wait(300),
            ev(
                "[document.querySelector('#b-privacy .st-more').getAttribute('aria-expanded'), document.querySelectorAll('#b-how p').length, document.querySelector('#b-how p').textContent.slice(0, 32)]"
            ),
        ],
    )
    clean(out)
    details, triggers, closed, opened = out["v"]
    assert details == [
        "Lets cloud AI apps such as Claude and ChatGPT read your browsing through Keepfold.",
        "Lets LM Studio search all your browsing, private pages included.",
    ]
    assert triggers == [["How this works", "false", "b-privacy"]]
    assert closed is True
    assert opened == ["true", 3, "Off (the default): browsing goes"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_privacy_changes_apply_at_once_and_a_list_applies_when_it_loses_focus(tmp_path, url):
    """There is no Save: a switch or a category pick posts the whole form the moment it changes and says Saved (a toast with Undo); a domain
    list posts when its field loses focus with a change in it (a click on the next control is that). The section is asked again after each save."""
    init = setup(SCANNED, LOCKED, **{"/api/browse/settings": {"ok": True}})
    base = {
        "visible_to_claude": False,
        "private_mcp": False,
        "audience": AUDIENCE,
        "deny": "ads.example.net\ntracker.example.org",
        "allow": "",
        "private": "",
    }
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("document.querySelectorAll('#b-privacy button.k-btn[data-variant=primary]').length"),
            typ("#b-domains", "ads.example.net\ntracker.example.org"),
            wait(250),
            ev(POSTS + ".length"),  # typing posts nothing
            click(
                "#b-vis [role=switch]"
            ),  # leaving the field posts the list; the switch asks first (it widens what cloud apps read)
            wt("!!document.querySelector('#confirm-ok')"),
            ev("[document.querySelector('.dialog-title').textContent, " + POSTS + ".length]"),
            click("#confirm-ok"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            ev(POSTS),
            ev("document.querySelector('#b-vis .saved') !== null"),
            click("#b-aud-adult"),
            wt("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            click(".k-pop-item[data-opt=cloud]"),
            wt("!document.querySelector('.k-pop[data-open]')"),
            wt(
                "!!document.querySelector('#confirm-ok')"
            ),  # a category to cloud while the switch is on asks too
            click("#confirm-ok"),
            wait(300),
            click("#b-local [role=switch]"),
            wait(300),
            click("#b-lists [data-id=allow]"),
            wait(300),
            typ("#b-domains", "only.example.com"),
            run(BLUR),
            wait(300),
            ev(POSTS),
            ev(URLS + ".filter((u) => u === 'GET /api/browse').length"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == 0  # no Save button, no primary
    assert v[1] == 0
    assert v[2] == [
        "Let cloud AI apps read your browsing?",
        1,
    ]  # only the list was posted before the yes
    on = {**base, "visible_to_claude": True}
    assert v[3] == [["/api/browse/settings", base], ["/api/browse/settings", on]]
    assert (
        v[4] is False
    )  # after the yes the toast says Saved (with Undo); the row's own mark is for one-click changes
    cloud = {**on, "audience": {**AUDIENCE, "adult": "cloud"}}
    mcp = {**cloud, "private_mcp": True}
    assert v[5] == [
        ["/api/browse/settings", b]
        for b in (base, on, cloud, mcp, {**mcp, "allow": "only.example.com"})
    ]
    assert v[6] >= 5


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_privacy_undo_puts_the_old_value_back_and_a_refusal_says_why_and_reverts(tmp_path, url):
    init = setup(SCANNED, LOCKED, **{"/api/browse/settings": {"ok": True}})
    out = page(
        tmp_path,
        url,
        init,
        [
            click("#b-vis [role=switch]"),
            wt("!!document.querySelector('#confirm-ok')"),
            click("#confirm-no"),
            wait(400),
            ev(
                "[document.querySelector('#b-vis [role=switch]').getAttribute('aria-checked'), window.__posts.length]"
            ),
            click("#b-vis [role=switch]"),
            wt("!!document.querySelector('#confirm-ok')"),
            click("#confirm-ok"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            click(".toast .k-btn"),  # Undo
            wait(400),
            ev(
                "[document.querySelector('#b-vis [role=switch]').getAttribute('aria-checked'), window.__posts.map((p) => p[1].visible_to_claude)]"
            ),
            run(
                "window.__stub['/api/browse/settings'] = {status: 400, json: {error: 'domain list is too long'}}; 0"
            ),
            typ("#b-domains", "edited.example.net"),
            run(BLUR),
            wt("(" + TOASTS + ").includes('domain list is too long')"),
            ev("document.querySelector('#b-domains').value"),
            ev("document.querySelector('.toast-ic') !== null"),
            click("#b-local [role=switch]"),
            wait(400),
            ev("document.querySelector('#b-local [role=switch]').getAttribute('aria-checked')"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == ["false", 0]  # Cancel: nothing posted, the switch stays off
    assert v[1] == ["false", [True, False]]  # the switch is off again and the old value was posted
    assert (
        v[2] == "edited.example.net" and v[3] is True
    )  # the edit stays, with the reason in an error toast
    assert v[4] == "false"  # a refused switch goes back


# ---- Past history: the hours field, the profiles, the import ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_saved_unticks_start_unticked_and_the_import_sends_them(tmp_path, url):
    """test_app_js.py :1523: browse.skip_profiles (sent as `skip` per source) starts unticked; Import sends the ticked keys as sources and the
    unticked as skip; ticking again moves it back. 'Tick at least one browser.' when none is ticked."""
    init = setup(view(), LOCKED, **{"/api/browse/import": {"job": True}})
    boxes = "[...document.querySelectorAll('#b-history .kr-row[id^=h-]')].map((l) => [l.id, l.querySelector('[role=checkbox]').getAttribute('aria-checked')])"
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(boxes),
            ev("[...document.querySelectorAll('#b-history .hrow-help')].map((p) => p.textContent)"),
            click("#h-browse-comet_Default [role=checkbox]"),
            wait(150),
            press("#b-history", "Import my past history"),
            wt("(" + TOASTS + ").includes('Tick at least one browser.')"),
            click("#h-browse-chrome_Default [role=checkbox]"),
            wait(150),
            click("#h-browse-comet_Default [role=checkbox]"),
            wait(150),
            press("#b-history", "Import my past history"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    assert out["v"][0] == [["h-browse-chrome_Default", "false"], ["h-browse-comet_Default", "true"]]
    assert out["v"][1] == ["Unticked profiles are also left out of the automatic imports."]
    assert out["v"][-1] == [
        [
            "/api/browse/import",
            {"sources": ["chrome/Default", "comet/Default"], "skip": [], "from": "browse"},
        ]
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_import_new_history_now_sends_the_ticked_profiles(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED, **{"/api/browse/import": {"job": True}}),
        [press("#b-history", "Import new history now"), wait(300), ev(POSTS)],
    )
    clean(out)
    assert out["v"][-1] == [
        [
            "/api/browse/import",
            {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "browse"},
        ]
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_profile_rows_say_counts_an_unread_profile_and_a_profile_not_counted_yet(tmp_path, url):
    """Counts in tabular figures; an unread profile carries the half glyph and today's sentence; not counted yet says so; no browsers is one
    ink-soft row. The rows never carry a page."""
    out = page(
        tmp_path,
        url,
        setup(SCANNED, LOCKED, **{"/api/browse/scan": {"job": True}}),
        [
            ev(
                "[...document.querySelectorAll('#b-history .kr-row[id^=h-]')].map((r) => [r.querySelector('.kr-label').textContent, (r.querySelector('.kr-val') || {}).textContent, r.querySelector('.kr-detail').textContent, r.querySelector('.kr-detail svg path') !== null])"
            ),
            ev(
                "getComputedStyle(document.querySelector('#b-history .kr-row[id^=h-] .kr-val')).fontVariantNumeric"
            ),
            press("#b-history", "Scan (counts only)"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    rows = out["v"][0]
    assert (
        rows[0][:2] == ["Chrome, Default", "1,204 visits"]
        and rows[0][2]
        == "From 2026-09-01 to 2026-12-09. The privacy filter would leave out 31 and keep 12 private."
    )
    assert rows[1][:2] == ["Comet, Default", "88 visits"]
    assert (
        rows[2][0] == "Firefox, x"
        and rows[2][1] is None
        and rows[2][2] == "Could not be read; close that browser and scan again."
        and rows[2][3] is True
    )
    assert "tabular-nums" in out["v"][1]
    assert out["v"][-1] == [["/api/browse/scan", {"from": "browse"}]]
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED),
        [ev("document.querySelector('#b-history').textContent")],
    )
    assert "Not counted yet: Scan reads the counts only." in out["v"][0]
    out = page(
        tmp_path,
        url,
        setup(NONE_FOUND, LOCKED),
        [
            ev("document.querySelector('#b-history').textContent"),
            ev("document.querySelector('#b-auto') === null"),
        ],
    )
    assert (
        "No browser history found on this computer (looked for Comet, Chrome, Edge, Brave and Firefox)."
        in out["v"][0]
        and out["v"][1] is True
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_hours_field_validates_and_empty_is_not_zero(tmp_path, url):
    """0 to 168 saves on change; empty and out of range post nothing and say so under the field (torn-edge glyph, aria-invalid,
    aria-describedby) and in a toast; 0 says automatic import is off."""
    init = setup(view(), LOCKED, **{"/api/browse/auto": {"ok": True}})
    err = "(() => { const i = document.querySelector('#b-auto'); const e = document.getElementById(i.getAttribute('aria-describedby') || 'none'); return [i.getAttribute('aria-invalid'), e && e.textContent, e && e.querySelector('svg.st-alert') !== null]; })()"
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(
                "[document.querySelector('#b-auto').value, document.querySelector('#b-auto').min, document.querySelector('#b-auto').max, document.querySelector('#b-auto').getBoundingClientRect().width < 120]"
            ),
            commit("#b-auto", ""),
            wt("(" + TOASTS + ").includes('Enter hours from 0 to 168; 0 turns it off.')"),
            ev(err),
            ev(POSTS),
            commit("#b-auto", "169"),
            wait(200),
            ev(POSTS + ".length"),
            commit("#b-auto", "12"),
            wait(300),
            ev(POSTS),
            ev(
                "[document.querySelector('#b-auto').getAttribute('aria-invalid'), document.querySelector('#b-auto-err')]"
            ),
            commit("#b-auto", "0"),
            wt("(" + TOASTS + ").includes('Saved: automatic import is off.')"),
            ev(POSTS),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0][:3] == ["6", "0", "168"] and v[0][3] is True
    assert v[1] == ["true", "Enter hours from 0 to 168; 0 turns it off.", True]
    assert v[2] == [] and v[3] == 0
    assert v[4] == [["/api/browse/auto", {"hours": 12}]] and v[5] == [None, None]
    assert v[6] == [["/api/browse/auto", {"hours": 12}], ["/api/browse/auto", {"hours": 0}]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_login_hint_shows_only_while_automatic_import_is_on_and_the_receiver_is_not_at_login(
    tmp_path, url
):
    hint = "New history comes in only while Keepfold runs. Start the receiver at login to keep it going in the background."
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED, **{"/api/browse/login": {"job": True}}),
        [
            ev(
                "document.querySelector('#b-history').textContent.includes("
                + json.dumps(hint)
                + ")"
            ),
            press("#b-history", "Start at login"),
            wait(300),
            ev(POSTS),
        ],
    )
    clean(out)
    assert out["v"][0] is True and out["v"][-1] == [["/api/browse/login", {"on": True}]]
    for v in (
        view(login={**LOGIN, "exists": True}),
        view(settings={**SETTINGS, "auto_import_hours": 0}),
    ):
        out = page(
            tmp_path,
            url,
            setup(v, LOCKED),
            [
                ev(
                    "document.querySelector('#b-history').textContent.includes('New history comes in only')"
                )
            ],
        )
        assert out["v"][0] is False


# ---- Receiver and Actions ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_receiver_and_actions_post_what_they_did_before(tmp_path, url):
    """Receiver: On/Off with the glyph word, Add or Remove, the command as a Pre. Actions: Process now, Run self-test, Open private folder in
    Obsidian (a toast when it is not installed)."""
    init = setup(
        view(),
        LOCKED,
        **{
            "/api/browse/login": {"job": True},
            "/api/browse/process": {"job": True},
            "/api/browse/selftest": {"job": True},
            "/api/open": {"ok": True, "obsidian": False},
        },
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev(
                "[document.querySelector('#b-login .k-state').textContent, [...document.querySelectorAll('#b-login button')].map((b) => b.textContent), document.querySelector('#b-receiver pre').textContent]"
            ),
            press("#b-receiver", "Add"),
            wait(200),
            press("#b-actions", "Process now"),
            wait(200),
            press("#b-actions", "Run self-test"),
            wait(200),
            press("#b-actions", "Open private folder in Obsidian"),
            wt("(" + TOASTS + ").some((t) => t.startsWith('Obsidian is not installed'))"),
            ev(POSTS),
            ev("document.querySelector('#b-actions .st-note').textContent"),
        ],
    )
    clean(out)
    assert out["v"][0] == ["Off", ["Add"], "keepfold-receiver --background"]
    assert out["v"][-2] == [
        ["/api/browse/login", {"on": True}],
        ["/api/browse/process", {}],
        ["/api/browse/selftest", {}],
        ["/api/open", {"what": "private"}],
    ]
    assert out["v"][-1] == "processed 2026-12-10T08:00:00Z"
    out = page(
        tmp_path,
        url,
        setup(
            view(login={**LOGIN, "exists": True}), LOCKED, **{"/api/browse/login": {"job": True}}
        ),
        [
            ev("document.querySelector('#b-login .k-state').textContent"),
            press("#b-receiver", "Remove"),
            wait(300),
            ev(POSTS),
        ],
    )
    assert out["v"][0] == "On" and out["v"][-1] == [["/api/browse/login", {"on": False}]]


# ---- the every-control sweep (test_app_js.py :1826, the browse section) ----

SWEEP = {
    "Add": ("/api/browse/login", {"on": True}),
    "Process now": ("/api/browse/process", {}),
    "Run self-test": ("/api/browse/selftest", {}),
    "Open private folder in Obsidian": ("/api/open", {"what": "private"}),
    "Import new history now": (
        "/api/browse/import",
        {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "browse"},
    ),
    "Import my past history": (
        "/api/browse/import",
        {"sources": ["comet/Default"], "skip": ["chrome/Default"], "from": "browse"},
    ),
    "Scan (counts only)": ("/api/browse/scan", {"from": "browse"}),
}


CLICK = "(() => { const b = [...document.querySelectorAll('#s-browse button')].find((x) => (x.getAttribute('aria-label') || x.textContent) === %s); b.click(); b.click(); return b.getAttribute('aria-busy'); })()"


BUSY = "[...document.querySelectorAll('#s-browse button[aria-busy=true]')].length"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_every_button_sends_once_shows_busy_and_a_failure_is_an_error_toast(tmp_path, url):
    """Every button on the page, clicked twice at once while the app holds the answer: it sends the expected request once, is busy
    (aria-busy, never disabled) only while it waits, and with the app refusing, says so in an error toast."""
    slow = (
        "() => new Promise((r) => setTimeout(() => r({job: true, ok: true, obsidian: true}), 250))"
    )
    routes = {p: slow for p, _ in SWEEP.values()}
    init = setup(view(), LOCKED, *[fnstub(p, s) for p, s in routes.items()])
    steps = []
    for label in SWEEP:
        steps += [
            ev(CLICK % json.dumps(label)),
            ev(
                "document.querySelector('#s-browse [aria-busy=true]') !== null && !document.querySelector('#s-browse [aria-busy=true]').disabled"
            ),
            wt(BUSY + " === 0", 4000),
            wait(150),
            ev(POSTS),
            run("window.__posts = []; 0"),
        ]
    out = page(tmp_path, url, init, steps)
    clean(out)
    for i, (label, (path, body)) in enumerate(SWEEP.items()):
        busy, not_disabled, posts = out["v"][i * 3 : i * 3 + 3]
        assert busy == "true" and not_disabled is True, label
        assert posts == [[path, body]], (label, posts)
    refuse = "{status: 400, json: {error: 'The app said no.'}}"
    init = setup(view(), LOCKED, *[fnstub(p, refuse) for p, _ in SWEEP.values()])
    steps = []
    for label in SWEEP:
        steps += [
            ev(CLICK % json.dumps(label)),
            wt("(" + TOASTS + ").includes('The app said no.')"),
            wt(BUSY + " === 0", 4000),
            wait(150),
        ]
    out = page(tmp_path, url, init, steps)
    clean(out)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_with_no_receiver_for_this_computer_nothing_says_windows_only(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(view(login={"supported": False}), LOCKED),
        [ev("document.getElementById('s-browse').innerText")],
    )
    clean(out)
    text = out["v"][0]
    assert "Windows only" not in text and "Windows-only" not in text
