# ruff: noqa: E501, F811
"""Browsing in the real browser: the boards, the privacy form, cloud, receiver and import settings.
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
    """The six boards in today's order; the 8 categories each a Select named by the category with today's three options in today's order;
    the checkboxes are settings rows; the three domain lists are labelled 6-row fields tied to their help by aria-describedby."""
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
                "[...document.querySelectorAll('#b-privacy textarea')].map((t) => [t.id, t.rows, t.labels[0].textContent, document.getElementById(t.getAttribute('aria-describedby')).textContent, t.value])"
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
    boards, selects, boxes, areas, options, unlabelled, hide = out["v"][:7]
    assert boards == [
        "Import status",
        "Privacy",
        "Chats kept private",
        "Cloud model",
        "Recent cloud runs",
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
    assert (
        areas[0][:3] == ["b-deny", 6, "Never record"]
        and areas[1][:3] == ["b-allow", 6, "Only record"]
        and areas[2][:3] == ["b-private", 6, "Private only"]
    )
    assert (
        areas[0][3] == "These sites are dropped before anything is stored."
        and areas[0][4] == "ads.example.net"
    )
    assert options == ["Don't save", "Local AI only", "Cloud AI apps can read"]
    assert unlabelled == [], unlabelled
    assert hide is False


# ---- Privacy: every change applies at once; Undo puts it back; a refused one is put back with its reason ----

BLUR = "document.activeElement.blur(); true"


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
            typ("#b-deny", "ads.example.net\ntracker.example.org"),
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
            typ("#b-allow", "only.example.com"),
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
            typ("#b-deny", "edited.example.net"),
            run(BLUR),
            wt("(" + TOASTS + ").includes('domain list is too long')"),
            ev("document.querySelector('#b-deny').value"),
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


# ---- Cloud model: the switch refreshes the badge; provider and base URL; the key variable; one OS ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_cloud_switch_refreshes_the_header_badge_and_shows_the_base_url_only_for_custom(
    tmp_path, url
):
    """test_egress_switches.py's page half: a post to /api/browse/cloud asks /api/egress again (the Local badge). The Base URL field shows only for
    Custom; the server's https-only message is the toast. The body is today's, blank fields as ''."""
    init = setup(
        view(),
        LOCKED,
        fnstub(
            "/api/browse/cloud",
            "{status: 400, json: {error: 'base_url must be https with a host'}}",
        ),
    )
    out = page(
        tmp_path,
        url,
        init,
        [
            ev("document.querySelector('#c-base') === null"),
            click("#c-provider"),
            wt("!!document.querySelector('.k-pop[data-open] .k-pop-item')"),
            ev("[...document.querySelectorAll('.k-pop-item')].map((i) => i.textContent)"),
            click(".k-pop-item[data-opt=custom]"),
            wt("!!document.querySelector('#c-base')"),
            ev("document.querySelector('label[for=c-base]').textContent"),
            typ("#c-base", "http://example.com"),
            click("#c-on [role=checkbox]"),
            ev(URLS + ".filter((u) => u === 'GET /api/egress').length"),
            press("#b-cloud", "Save"),
            wt("(" + TOASTS + ").includes('base_url must be https with a host')"),
            wait(300),
            ev(URLS + ".filter((u) => u === 'GET /api/egress').length"),
            ev(POSTS),
            run("window.__stub['/api/browse/cloud'] = {ok: true}; 0"),
            typ("#c-base", "https://example.com/v1"),
            press("#b-cloud", "Save"),
            wt("(" + TOASTS + ").includes('Saved.')"),
            wait(300),
            ev(URLS + ".filter((u) => u === 'GET /api/egress').length"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] is True
    assert v[1] == [
        "Choose a provider",
        "OpenAI",
        "OpenRouter",
        "Google Gemini",
        "Anthropic",
        "Custom (OpenAI-compatible)",
    ]
    assert v[2] == "Base URL (https only)"
    assert v[4] == v[3]  # a refused save changes no switch: the badge is not asked
    assert v[6] == v[3] + 1  # a saved one asks /api/egress again (the Local badge)
    assert v[5] == [
        [
            "/api/browse/cloud",
            {
                "cloud_processing": True,
                "provider": "custom",
                "model": "",
                "base_url": "http://example.com",
                "api_key_env": "",
            },
        ]
    ]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_key_variable_row_and_the_steps_for_this_computer_only(tmp_path, url):
    """'Set' with the filled glyph or 'Not set' with the empty one, plus the sentence; one Pre with Copy for the computer this runs on."""
    out = page(
        tmp_path,
        url,
        setup(FULL, LOCKED),
        [
            ev(
                "(() => { const r = document.querySelector('#c-key'); return [r.querySelector('.k-state').textContent, r.querySelector('.k-state svg circle:nth-of-type(2)') !== null, r.textContent]; })()"
            ),
            ev(
                "[...document.querySelectorAll('#b-cloud .bro-step')].map((s) => [s.querySelector('.bro-help').textContent, s.querySelector('pre').textContent, !!s.querySelector('.st-code-copy button')])"
            ),
            ev("navigator.userAgent"),
        ],
    )
    clean(out)
    state, steps, ua = out["v"]
    assert state[0] == "Set" and state[1] is True and "TEST_KEY is set for this app." in state[2]
    assert len(steps) == 1
    mine = "Windows" if "Windows" in ua else "macOS" if "Mac" in ua else "Linux"
    assert steps[0][0].startswith(mine + ":") and "your-key" in steps[0][1] and steps[0][2] is True
    if mine == "Windows":
        assert steps[0][1] == 'setx TEST_KEY "your-key"'
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED),
        [
            ev("document.querySelector('#c-key').textContent"),
            ev("document.querySelector('#c-key .k-state').textContent"),
            ev("document.querySelector('#b-cloud .bro-step pre').textContent.includes('NAME')"),
        ],
    )
    clean(out)
    assert out["v"] == ["Not setNo variable named yet.", "Not set", True]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_recent_cloud_runs_are_counts_in_a_table_and_empty_says_so(tmp_path, url):
    out = page(
        tmp_path,
        url,
        setup(FULL, LOCKED),
        [
            ev(
                "[...document.querySelectorAll('#b-runs th')].map((h) => [h.textContent, h.getAttribute('scope')])"
            ),
            ev("[...document.querySelectorAll('#b-runs td')].map((c) => c.textContent)"),
        ],
    )
    clean(out)
    assert out["v"][0] == [
        [t, "col"]
        for t in ["When", "Provider", "Model", "Requests", "Characters", "Skipped for a secret"]
    ]
    assert out["v"][1] == ["2026-12-10 08:00:00 UTC", "openai", "gpt-x", "12", "3400", "1"]
    out = page(
        tmp_path, url, setup(view(), LOCKED), [ev("document.querySelector('#b-runs').textContent")]
    )
    assert "No cloud runs yet." in out["v"][0]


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
    "Save: Cloud model": (
        "/api/browse/cloud",
        {"cloud_processing": False, "provider": "", "model": "", "base_url": "", "api_key_env": ""},
    ),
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
def test_the_cloud_key_help_is_for_this_computers_platform_and_no_text_says_windows_only(
    tmp_path, url
):
    """(test_app_js.py::test_copy_hint_uses_cmd_on_mac): with navigator.userAgent stubbed, the help for setting the key variable names the
    Linux file (~/.profile), the Mac one, or the Windows command, and a computer it cannot name gets all three; with no receiver for this
    computer ({supported: false}) nothing says "Windows only"."""
    helps = "[...document.querySelectorAll('#b-cloud .bro-step')].map((s) => [s.querySelector('.bro-help').textContent, s.querySelector('pre').textContent])"

    def as_(
        agent, platform
    ):  # another computer from here on (CDP), then a redraw of the cloud board (typing in a field)
        return [
            {"op": "useragent", "ua": agent, "platform": platform, "skip": True},
            typ("#c-model", platform[:3]),
            ev(helps),
        ]

    out = page(
        tmp_path,
        url,
        setup(view(login={"supported": False}), LOCKED),
        [
            *as_(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
                "Linux x86_64",
            ),
            *as_(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
                "MacIntel",
            ),
            *as_(
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36",
                "Win32",
            ),
            *as_("SomethingElse/1.0", "Other"),
            ev("document.getElementById('s-browse').innerText"),
        ],
    )
    clean(out)
    linux, mac, win, other, text = out["v"]
    assert linux == [
        ["Linux: add this line to ~/.profile, then log out and in.", 'export NAME="your-key"']
    ]
    assert mac == [
        ["macOS: add this line to ~/.zshrc, then open a new terminal.", 'export NAME="your-key"']
    ]
    assert win == [
        ["Windows: in PowerShell run this, then open a new terminal.", 'setx NAME "your-key"']
    ]
    assert [h[0].split(":")[0] for h in other] == [
        "Windows",
        "macOS",
        "Linux",
    ]  # unknown: all three
    assert "Windows only" not in text and "Windows-only" not in text


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_cloud_model_fields_show_their_example_placeholders(tmp_path, url):
    """(test_app.py::test_cloud_on_needs_provider_model_and_variable): the empty cloud fields hint at a model and a variable name."""
    out = page(
        tmp_path,
        url,
        setup(view(), LOCKED),
        [
            ev(
                "['#c-model', '#c-env'].map((s) => [document.querySelector(s).value, document.querySelector(s).placeholder])"
            )
        ],
    )
    clean(out)
    assert out["v"][0] == [["", "e.g. gpt-4o-mini"], ["", "e.g. OPENAI_API_KEY"]]
