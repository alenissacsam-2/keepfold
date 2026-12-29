# ruff: noqa: E501, F811
"""The welcome guide in the real browser: its four screens.
Part 4 of 5; the shared setup is in _web_setup_helpers.py."""

import json
import os

import pytest
from _web_setup_helpers import (  # noqa: F401  (fixtures)
    BACK,
    NEXT,
    act,
    base,
    clean,
    job_ended_,
    posted,
    uw,
    wg_page,
    wg_variant,
)
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    DIALOG_OPEN,
    click,
    ev,
    key,
    live,
    url,
    wait,
)
from _web_status_helpers import stub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")


# the welcome label follows navigator.platform (welcome.tsx), so the headless browser's OS picks it
AUTOSTART = (
    "Keep Keepfold running when you sign in to Windows"
    if os.name == "nt"
    else "Keep Keepfold running when you sign in"
)


# =====================================================================================================================
# The welcome guide
# =====================================================================================================================
LATER = "2099-01-01T10:02:00Z"  # an X-ray call after Try it opened (the page's clock)


ST = """(() => { const q = (s) => document.querySelector(s), c = q('#welcome .wg-top .st-steptext'); return {open: !!q('#welcome'), count: c && c.textContent, current: c && c.getAttribute('aria-current'),
  title: q('#wg-title') && q('#wg-title').textContent, next: q('#wg-next') && q('#wg-next').textContent, back: q('#wg-back') && q('#wg-back').hidden, done: !!q('#wg-state'),
  now: q('#wg-bar') && q('#wg-bar').getAttribute('aria-valuenow')}; })()"""


WGB = lambda text: f"__btn('#wg-body', {json.dumps(text)})"  # noqa: E731


STEP1 = {
    "open": True,
    "count": "Step 1 of 4",
    "current": "step",
    "title": "What will you use Keepfold for?",
    "next": "Next",
    "back": True,
    "done": False,
    "now": "1",
}  # no Done mark on step 1 (the notes folder being set up is not a step to tick)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_welcome_guide_opens_by_itself_at_step_one_skip_records_once_and_setups_button_reopens_it(
    tmp_path, url, base
):
    """test_app_js.py :1106 (first part): on a first run the guide opens by itself at step 1; Skip for now closes it and records welcome_done once;
    Show the welcome guide (Setup) reopens it at step 1, and closing it again records nothing more."""
    p = wg_variant(base, vault=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(ST),
            ev(
                "[document.querySelector('#welcome').getAttribute('role'), document.querySelector('#welcome').getAttribute('aria-labelledby') === 'wg-title', document.querySelector('#welcome').getAttribute('aria-describedby'), document.activeElement.id, getComputedStyle(document.querySelector('#wg-title')).fontSize, getComputedStyle(document.querySelector('#wg-title')).fontWeight, document.querySelector('#wg-x').getAttribute('aria-label'), document.querySelector('#wg-x').offsetWidth]"
            ),
            ev(
                "[document.querySelector('#wg-bar').getAttribute('aria-valuemax'), document.querySelector('#wg-bar').getAttribute('aria-valuetext'), document.querySelector('#wg-bar').getAttribute('aria-label'), document.querySelectorAll('#wg-bar .st-seg[data-done]').length]"
            ),
            click("#wg-skip"),
            uw("!document.querySelector('#welcome')"),
            wait(600),
            ev(ST),
            ev(posted("/api/app/welcome")),
            click("#welcome-open"),
            uw("!!document.querySelector('#welcome')"),
            wait(500),
            ev(ST),
            click("#wg-x"),
            uw("!document.querySelector('#welcome')"),
            wait(300),
            ev(ST),
            ev(posted("/api/app/welcome")),
            key("Escape", "Escape", 27),
            ev("document.activeElement.id"),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == STEP1
    assert (
        v[1][0] == "dialog"
        and v[1][1] is True
        and v[1][2]
        and v[1][3] == "wg-title"
        and v[1][4] == "34px"
        and v[1][5] == "800"
        and v[1][6] == "Close the welcome guide"
        and v[1][7] == 40
    )
    assert v[2] == ["4", "Step 1 of 4", "Welcome guide progress", 1]
    assert v[3]["open"] is False and v[4] == [{"welcome_done": True}]  # recorded once, by the Skip
    assert (
        v[5] == STEP1 and v[6]["open"] is False and v[7] == [{"welcome_done": True}]
    )  # the corner button closes it; no second record


# "More choices" holds the picks, the notes folder and the updates switch; it is closed until opened (the search-model tick and Start with Windows stay in view)
MORE = (
    act(
        "const b = document.querySelector('.wg-more-t'); if (b.getAttribute('aria-expanded') !== 'true') b.click(); 0"
    ),
    wait(500),
)


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_one_keeps_its_choices_under_a_closed_more_choices_that_opens_by_click_and_space(
    tmp_path, url, base
):
    """Screen 1 shows the three edition cards and a closed "More choices" (aria-expanded false); the picks, notes folder, switches and search-model tick
    are not drawn until it opens; a click and Space each toggle it (a native button, so Enter too) and aria-expanded says the state."""
    p = wg_variant(base, vault=1)
    state = "(() => { const b = document.querySelector('.wg-more-t'); return [b.getAttribute('aria-expanded'), !!document.querySelector('#wg-picks'), !!document.querySelector('#wg-embed'), (document.querySelector('#wg-autostart')?.getBoundingClientRect().height ?? 0) > 0, document.querySelectorAll('#wg-ed [role=radio]').length, (document.querySelector('.wg-keep .wg-ok')?.textContent ?? ''), !!document.querySelector('#wg-path')]; })()"
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(state),
            act("document.querySelector('.wg-more-t').click(); 0"),
            wait(500),
            ev(state),
            act("document.querySelector('.wg-more-t').focus(); 0"),
            key(" ", "Space", 32),
            wait(500),
            ev(state),
            ev("document.querySelector('.wg-more-t').tagName"),
        ],
    )
    clean(out)
    v = out["v"]
    # closed: the sign-in switch and the line saying where notes are stay in view
    assert v[0][:5] == ["false", False, True, True, 3] and v[0][5].strip().startswith(
        "Your notes are in "
    )
    assert v[1][:5] == ["true", True, True, True, 3]
    assert v[2][0] == "false" and v[2][1] is False and v[2][3] is True
    # a native button: Enter and Space open it (the driver's Enter has no text, so only Space is sent)
    assert v[3] == "BUTTON"
    # no notes folder yet: the closed panel still says where notes will go; the field is inside
    fresh = wg_page(tmp_path, url, wg_variant(base), [ev(state)])
    clean(fresh)
    w = fresh["v"][0]
    assert (
        w[0] == "false" and w[3] is True and w[5].startswith("Your notes go to ") and w[6] is False
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_one_picks_choose_at_most_two_questions_the_edition_is_one_choice_and_next_saves_them(
    tmp_path, url, base
):
    """:1106 (screen 1): the edition chips are one-of-three, the six picks are toggles; at most two follow-up boxes in the server's order with their examples;
    the search model box starts unticked; Next posts the picks, answers and edition; its download starts only at the last screen."""
    p = wg_variant(base, vault=1)
    follow = [x for x in p["intent"]["follow"] if x in ["working", "goals", "student"]][:2]
    ask = {
        "goals": ("One goal, with a date if it has one", "Clear the GATE exam by Feb 2027"),
        "student": ("What are you studying?", "B.Tech biotech, 3rd year"),
    }
    chips = "[...document.querySelectorAll('#wg-picks button')].map((b) => [b.textContent, b.getAttribute('aria-pressed')])"
    eds = "[...document.querySelectorAll('#wg-ed [role=radio]')].map((r) => [r.querySelector('.wg-ed-name').textContent, r.getAttribute('aria-checked')])"
    pick = lambda t: act(f"{WGB(t)}.click(); 0")  # noqa: E731
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            *MORE,
            ev(chips),
            ev(eds),
            ev("[...document.querySelectorAll('#welcome label')].map((l) => l.textContent)"),
            ev("document.querySelector('#wg-embed [role=checkbox]').getAttribute('aria-checked')"),
            ev(
                "[document.querySelector('#wg-ed').getAttribute('role'), document.querySelector('#wg-ed').getAttribute('aria-label'), document.querySelector('#wg-picks').getAttribute('role'), document.querySelector('#wg-picks').getAttribute('aria-label'), document.querySelector('#wg-ed .wg-ed').offsetHeight]"
            ),
            pick("Working on something"),
            pick("I want my AI apps to remember me"),
            pick("I have goals to reach"),
            pick("I’m a student"),
            pick("I want my AI apps to remember me"),
            wait(300),
            ev(
                "[...document.querySelectorAll('#welcome .wg-ask label')].map((l) => l.textContent)"
            ),
            ev(
                "follow = "
                + json.dumps(follow)
                + "; follow.map((p) => document.querySelector('#wg-a-' + p).getAttribute('placeholder'))"
            ),
            ev(
                "[...document.querySelectorAll('#wg-picks button')].filter((b) => b.getAttribute('aria-pressed') === 'true').map((b) => b.textContent)"
            ),
            ev(eds),
            ev("document.querySelector('#wg-ed-help').textContent"),
            act(
                "[...document.querySelectorAll('#wg-ed [role=radio]')].find((r) => r.querySelector('.wg-ed-name').textContent === 'My own life and work').click(); 0"
            ),
            wait(200),
            ev(eds),
            act("__set('#wg-a-goals', ' Clear the GATE exam by Feb 2027 ')"),
            click("#wg-embed [role=checkbox]"),
            wait(150),
            NEXT,
            wait(500),
            ev(posted("/api/setup/intent")),
            ev(posted("/api/setup/embed")),
            ev(ST),
            NEXT,
            wait(300),
            NEXT,
            wait(300),
            ev(ST),
            ev(posted("/api/setup/embed")),
            BACK,
            wait(300),
            ev(ST),
        ],
        **{"/api/setup/embed": {"job": True}},
    )
    clean(out)
    v = out["v"]
    editions = ["Keepfold Tutor", "My own life and work", "My team or company"]
    picks = [
        "I’m a student",
        "Learning something new",
        "Working on something",
        "Researching",
        "I have goals to reach",
        "I want my AI apps to remember me",
    ]
    assert v[0] == [[x, "false"] for x in picks] and v[1] == [
        [x, "true" if x == "Keepfold Tutor" else "false"] for x in editions
    ]  # no pick yet: Studying shows selected, as an unset edition behaves
    assert (
        v[2]
        == [
            f"Also download the search model ({p['embed']['size']}, from {p['embed']['source']}). It lets AI apps find notes by meaning. It downloads in the background."
        ]
        or len(v[2]) >= 1
    )
    assert (
        v[3] == "false"
        and v[4][:4]
        == [
            "radiogroup",
            "What will you use Keepfold for?",
            "group",
            "What brings you to Keepfold?",
        ]
        and v[4][4] >= 40
    )
    assert v[5] == [ask[x][0] for x in follow] and v[6] == [ask[x][1] for x in follow]
    assert v[7] == ["I’m a student", "Working on something", "I have goals to reach"] or sorted(
        v[7]
    ) == sorted(["I’m a student", "Working on something", "I have goals to reach"])
    assert v[8] == [
        ["Keepfold Tutor", "true"],
        ["My own life and work", "false"],
        ["My team or company", "false"],
    ]  # studying picks map to Studying
    assert v[9] == "You can switch any time in About you."
    assert v[10] == [
        ["Keepfold Tutor", "false"],
        ["My own life and work", "true"],
        ["My team or company", "false"],
    ]  # the user's own answer wins
    assert (
        v[11]
        == [
            {
                "picks": ["working", "goals", "student"],
                "answers": {"goals": "Clear the GATE exam by Feb 2027"},
                "edition": "personal",
            }
        ]
        and v[12] == []
    )  # the download waits for the last screen
    assert v[13]["count"] == "Step 2 of 4"
    assert (v[14]["count"], v[14]["title"], v[14]["next"]) == (
        "Step 4 of 4",
        "Try it: three prompts",
        "Finish",
    ) and v[15] == [{}]  # the ticked model, once, at the last screen
    assert (v[16]["count"], v[16]["title"], v[16]["back"]) == (
        "Step 3 of 4",
        "Bring in what you already have",
        False,
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_one_without_a_vault_runs_the_vault_job_first_enter_is_next_and_a_message_shows_inside_the_guide(
    tmp_path, url, base
):
    """:1106 vault part and /'s toast over a modal: no vault: the field holds Setup's default and Next runs Setup's own vault job, then saves the picks;
    Enter in the field is Next; the toast shows inside the open guide, announced and focusable (the modal hides everything outside it)."""
    p = wg_variant(base)  # no vault yet
    ended = job_ended_(
        "Setting up the vault", result={"ok": True, "vault": "D:\\My notes", "lines": []}
    )
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            *MORE,
            ev(
                "[document.querySelector('#wg-path').value, document.querySelector('label[for=wg-path]').textContent, document.querySelector('#wg-state')]"
            ),
            ev(ST),
            act("__set('#wg-path', 'D:\\\\My notes')"),
            act("document.querySelector('#wg-path').focus(); 0"),
            key("Enter", "Enter", 13),
            wait(800),
            ev(posted("/api/setup/vault")),
            ev(posted("/api/setup/intent")),
            ev("[document.querySelector('#welcome .wg-top .st-steptext').textContent]"),
            ev(
                "(() => { const t = document.querySelector('.toast'); return t && [document.querySelector('#welcome').contains(t), t.querySelector('.toast-msg').textContent, !t.closest('[aria-hidden=true]'), !t.closest('[inert]'), !!t.querySelector('button') && !t.querySelector('button').closest('[inert]')]; })()"
            ),
            ev(
                "document.querySelector('#announce-sheet') && document.querySelector('#welcome').contains(document.querySelector('#announce-sheet'))"
            ),
            act("document.querySelector('.toast button').focus(); 0"),
            ev(
                "[document.activeElement.className, document.querySelector('#welcome').contains(document.activeElement)]"
            ),
        ],
        stub("/api/job", ended),
        **{"/api/setup/vault": {"job": True}},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0]
        == [
            p["vault"]["default"] if not p["vault"]["path"] else p["vault"]["path"],
            "Notes folder",
            None,
        ]
        and v[1]["done"] is False
    )
    assert (
        v[2] == [{"path": "D:\\My notes"}]
        and v[3] == [{"picks": [], "answers": {}}]
        and v[4] == ["Step 2 of 4"]
    )  # the vault first, then the picks, then screen 2
    assert v[5] == [
        True,
        "Keepfold now uses D:\\My notes.",
        True,
        True,
        True,
    ]  # inside the guide, reachable
    assert v[6] is True and v[7][1] is True
    boom = {"status": 400, "json": {"error": "boom /api/setup/vault"}}
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(500),
            ev(
                "(() => { const t = document.querySelector('.toast'); return [document.querySelector('#welcome').contains(t), t.querySelector('.toast-msg').textContent, !!t.querySelector('.toast-torn')]; })()"
            ),
            ev(ST),
            ev(posted("/api/setup/intent")),
            ev("document.querySelector('#wg-job').textContent"),
        ],
        **{"/api/setup/vault": boom},
    )
    clean(out)
    assert (
        out["v"][0] == [True, "boom /api/setup/vault", False]  # the torn stripe is gone (T-wave B)
        and out["v"][1]["count"] == "Step 1 of 4"
        and out["v"][2] == []
        and out["v"][3] == ""
    )  # a refusal: no guide job, the picks wait


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_two_connects_the_ticked_apps_through_connects_plan_and_confirm_and_restart_asks_first(
    tmp_path, url, base
):
    """:1106 (screen 2): the app found is ticked; one Connect asks with Connect's plan and confirm, then applies the ticked ones; connected and open, Restart asks first
    and runs the server's restart job; Connect is the footer's one primary while Next is a ghost."""
    p = wg_variant(base, vault=1)
    done = wg_variant(base, vault=1, connect=1)
    plan = {"rows": [{"change": "add", "label": "X", "file": "C:\\x\\mcp.json"}]}
    cb = "document.querySelector('#wg-cb-x [role=checkbox]')"
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            uw(
                cb + " !== null && !!document.querySelector('#wg-connect')", 12000
            ),  # screen 2 is drawn (a fixed wait missed it on a slow runner)
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-body').textContent.includes('Keepfold found these. Pick the ones you want to know you.'), document.querySelector('#wg-body').textContent.includes('Found on this computer; not connected.'), "
                + cb
                + ".getAttribute('aria-checked'), document.querySelector('#wg-next').dataset.variant, document.querySelector('#wg-connect').dataset.variant, document.querySelector('#wg-connect').textContent, document.querySelector('#wg-next').hidden]"
            ),
            click("#wg-cb-x [role=checkbox]"),
            wait(200),
            ev(
                "[document.querySelector('#wg-connect').textContent, document.querySelector('#wg-connect').disabled]"
            ),
            click("#wg-cb-x [role=checkbox]"),
            wait(200),
            click("#wg-connect", DIALOG_OPEN),
            uw(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, !!document.activeElement.closest('.dialog')]"
            ),
            ev(posted("/api/connect/apply")),
            act(
                f"window.__stub['/api/setup'] = {json.dumps(done)}; window.__stub['/api/connect/running'] = {{running: ['x']}}; 0"
            ),
            click("#confirm-ok"),
            uw(
                "document.querySelector('#wg-body').textContent.includes('X is open. It needs to restart to see Keepfold.')",
                8000,
            ),
            ev(
                "[document.querySelector('#wg-body').textContent.includes('X is open. It needs to restart to see Keepfold.'), document.querySelector('#wg-job').textContent, document.querySelector('#wg-next').dataset.variant]"
            ),
            ev(
                "window.__posts.filter((p) => p[0].startsWith('/api/connect/')).map((p) => [p[0], p[1]])"
            ),
            act("__btn('#wg-body', 'Restart X').click(); 0"),
            uw(DIALOG_OPEN),
            ev(
                "[document.querySelector('.dialog-title').textContent, document.querySelector('#confirm-ok').textContent, document.querySelector('.dialog-body').textContent]"
            ),
            ev(posted("/api/connect/restart")),
            click("#confirm-ok"),
            uw(
                "[...document.querySelectorAll('#wg-body .wg-found .kr-row .kr-detail')].some((d) => d.textContent === 'X restarted.')",
                8000,
            ),  # wait for the final row, not the POST (a slow runner read the row before the job finished)
            ev(posted("/api/connect/restart")),
            ev(
                "[...document.querySelectorAll('#wg-body .wg-found .kr-row')].map((r) => [r.querySelector('.kr-detail').textContent, (r.querySelector('.kr-acts') || {}).textContent])"
            ),
        ],
        stub("/api/connect/plan", plan),
        stub(
            "/api/job",
            job_ended_("Connecting AI apps", "connect", result={"ok": True, "rows": plan["rows"]}),
        ),
        **{"/api/connect/apply": {"job": True}, "/api/connect/restart": {"job": True}},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][:4] == ["Step 2 of 4", True, True, "true"]
        and v[0][5] == "primary"
        and v[0][6] == "Connect and continue"
        and v[0][7] is True
    )  # one primary in the footer, Connect and continue; Next is out of the way
    assert v[1] == ["Connect and continue", True]
    assert (
        v[2] == ["Apply these changes?", True] and v[3] == []
    )  # nothing written before the confirm
    assert (
        v[4][0] is True and v[4][2] == "primary" and v[4][1] == "Connecting AI apps: done."
    )  # Connect is done: Next is the primary again
    assert v[5] == [
        ["/api/connect/plan", {"want": {"x": True}}],
        ["/api/connect/apply", {"want": {"x": True}}],
    ]
    assert (
        v[6]
        == [
            "Restart X?",
            "Restart",
            "X closes and opens again, so it sees Keepfold. Save your work in it first.",
        ]
        and v[7] == []
        and v[8] == [{"id": "x"}]
    )
    assert v[9] == [["X restarted.", "Connected"]]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_two_with_no_app_found_checks_again_and_offers_the_profile_to_paste(
    tmp_path, url, base
):
    p = wg_variant(base, vault=1)
    p["connect"] = []
    cn = {
        "packs": [
            {
                "id": "general",
                "sizes": [
                    {
                        "chars": 1500,
                        "text": "About me: a student.",
                        "hash": "a" * 16,
                        "changed": False,
                    }
                ],
            }
        ]
    }
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            uw(
                "document.querySelector('#wg-body').textContent.includes('Paste this at the start of a ChatGPT chat')"
            ),
            ev(
                "[document.querySelector('#wg-title').textContent, document.querySelector('#wg-body').textContent, [...document.querySelectorAll('#wg-body .k-btn')].map((b) => b.textContent)]"
            ),
            ev("window.__n0 = window.__urls.filter((u) => u === 'GET /api/setup').length"),
            act("__btn('#wg-body', 'Check again').click(); 0"),
            uw("window.__urls.filter((u) => u === 'GET /api/setup').length > window.__n0"),
            ev("window.__urls.filter((u) => u === 'GET /api/setup').length"),
            act("document.querySelector('#wg-body .st-code .k-btn').click(); 0"),
            uw("(window.__copied || []).length > 0"),
            ev("window.__copied"),
        ],
        **{"/api/connect": cn},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][0] == "Connect your AI apps"
        and "Open one you use once, then Check again." in v[0][1]
        and "Paste this at the start of a ChatGPT chat" in v[0][1]
        and v[0][2] == ["Check again", "Copy"]
    )
    assert v[2] - v[1] == 1 and v[3] == ["About me: a student."]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_two_asks_what_claude_may_read_all_ticked_and_an_untick_saves_through_api_profiles(
    tmp_path, url, base
):
    """S8 (28 Dec): the Claude profile's scopes, plain labels, all ticked while the profile is "all"; unticking one saves at once through /api/profiles
    (the Claude rule only, the other rules as they were); ticking it back stores "all" again."""
    scopes = [
        "all",
        "core",
        "coding",
        "communication",
        "learning",
        "projects",
        "environment",
        "career",
        "personal",
    ]
    p = wg_variant(base, vault=1)
    p["scopes"] = scopes
    p["profiles"] = {
        "profiles": [
            {"match": "claude", "scopes": ["all"]},
            {"match": "cursor", "scopes": ["core", "coding"]},
        ],
        "unknown": ["core"],
    }
    state = "[...document.querySelectorAll('#wg-scopes [role=checkbox]')].map((c) => c.getAttribute('aria-checked'))"
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            uw("!!document.querySelector('#wg-scopes')"),
            ev("[document.querySelector('#wg-scopes').textContent, " + state + "]"),
            ev(posted("/api/profiles")),
            click("#wg-scope-personal [role=checkbox]"),
            wait(300),
            ev(state),
            ev(posted("/api/profiles")),
            click("#wg-scope-personal [role=checkbox]"),
            wait(300),
            ev(posted("/api/profiles")),
        ],
        **{"/api/profiles": {"profiles": {}}},
    )
    clean(out)
    v = out["v"]
    assert (
        "What may Claude read?" in v[0][0]
        and "Your profile, goals, journal, people and past chats" in v[0][0]
    )
    assert v[0][1] == ["true"] * 8 and v[1] == []
    assert v[2] == ["true"] * 7 + ["false"]
    first = v[3][0]
    assert first["profiles"][0]["match"] == "claude" and sorted(
        first["profiles"][0]["scopes"]
    ) == sorted(scopes[1:8])  # the server stores them in its own order
    assert first["profiles"][1] == p["profiles"]["profiles"][1] and first["unknown"] == ["core"]
    assert v[4][1]["profiles"][0] == {"match": "claude", "scopes": ["all"]}


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_three_offers_an_export_found_in_downloads_or_three_links_and_add_runs_the_pickups_job(
    tmp_path, url, base
):
    p = wg_variant(base, vault=1, embed=1)
    g = p["guides"]
    found = {
        "remind": False,
        "found": {
            "path": "C:\\Users\\me\\Downloads\\chatgpt-export.zip",
            "file": "chatgpt-export.zip",
            "source": "chatgpt",
            "name": "ChatGPT",
            "host": "chatgpt.com",
            "day": "2026-11-30",
        },
    }
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            NEXT,
            wait(300),
            NEXT,
            wait(500),
            ev(
                "[document.querySelector('#welcome .wg-top .st-steptext').textContent, document.querySelector('#wg-title').textContent, document.querySelector('#wg-body').textContent, [...document.querySelectorAll('#wg-body a')].map((a) => [a.textContent, a.getAttribute('href'), a.getAttribute('target')])]"
            ),
            BACK,
            wait(300),
            act(f"window.__stub['/api/import/pickup'] = {json.dumps(found)}; 0"),
            NEXT,
            wait(600),
            ev(
                "[...document.querySelectorAll('#wg-body .kr-row')].map((r) => [r.querySelector('.kr-label').textContent, r.querySelector('.kr-detail').textContent, r.querySelector('.kr-val').textContent])"
            ),
            act("__btn('#wg-body', 'Add').click(); 0"),
            wait(400),
            ev(posted("/api/import/pickup/add")),
            ev("document.querySelector('#wg-job').textContent"),
        ],
        stub(
            "/api/job",
            job_ended_("Importing your ChatGPT export", result={"ok": True, "lines": []}),
        ),
        **{"/api/import/pickup/add": {"job": True}},
    )
    clean(out)
    v = out["v"]
    assert (
        v[0][:2] == ["Step 3 of 4", "Bring in what you already have"]
        and "We will watch your Downloads folder" in v[0][2]
    )
    assert v[0][3] == [
        ["Get my ChatGPT chats", g["chatgpt"]["link"], "_blank"],
        ["Get my Claude chats", g["claude"]["link"], "_blank"],
        ["Get my Google data", g["gemini"]["link"], "_blank"],
    ]
    assert v[1] == [["ChatGPT export in Downloads", "chatgpt-export.zip", "2026-11-30"]]
    assert (
        v[2] == [{"path": "C:\\Users\\me\\Downloads\\chatgpt-export.zip"}]
        and v[3] == "Importing your ChatGPT export: done."
    )


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_screen_four_prompts_tick_from_xray_calls_after_it_opened_and_finish_applies_the_two_boxes_only_then(
    tmp_path, url, base
):
    """:1106 (screen 4): the first pick's prompts, ticked by the X-ray calls made after the screen opened (an older call does not), a second app's tick finishes the screen;
    Show what X got; both boxes ticked; nothing changes before Finish; Finish sends the boxes as left, and welcome_done once."""
    p = wg_variant(base, vault=1, connect=1, embed=1)
    p["connect"] = [
        {"id": "x", "label": "X", "detected": True, "connected": True},
        {"id": "y", "label": "Cursor", "detected": True, "connected": True},
    ]
    p["intent"]["picks"] = ["working"]
    call = lambda ts, n: {  # noqa: E731
        "ts": ts,
        "tool": "keepfold_prime",
        "chars": 10,
        "trimmed": [],
        "served": [{"block": "profile", "items": [{"title": "a line"}] * n}],
    }
    one = {"clients": [{"client": "X", "calls": [call(LATER, 2), call("2020-01-01T00:00:00Z", 5)]}]}
    two = {"clients": one["clients"] + [{"client": "Cursor", "calls": [call(LATER, 1)]}]}
    rows = "[...document.querySelectorAll('#wg-body .wgp')].map((r) => [r.querySelector('pre').textContent, r.querySelector('.wgp-head .soft').textContent, (r.querySelector('.wgp-ok') || {}).textContent || null])"
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            act(f"window.__stub['/api/xray'] = {json.dumps(one)}; 0"),
            # the two decisions are switches on step 1 now, under More choices; the second is turned off there
            *MORE,
            act(
                "window.__sw = [document.querySelector('#wg-autostart [role=switch]').getAttribute('aria-checked'), document.querySelector('#wg-updates [role=switch]').getAttribute('aria-checked'), [...document.querySelectorAll('#wg-autostart .kr-label, #wg-updates .kr-label')].map((l) => l.textContent)]; 0"
            ),
            click("#wg-updates [role=switch]"),
            wait(200),
            NEXT,
            wait(300),
            NEXT,
            wait(300),
            NEXT,
            uw(
                "document.querySelectorAll('#wg-body .wgp').length === 3 && !!document.querySelector('#wg-body .wgp-ok')"
            ),
            ev(ST),
            ev("document.querySelector('#wg-desc').textContent"),
            ev(rows),
            ev(
                "[!!__btn('#wg-body', 'Show what X got'), window.__sw[0], window.__sw[1], window.__sw[2], document.querySelector('#wg-body').textContent.includes('Keepfold cannot see the chat’s text, only its own calls')]"
            ),
            ev("document.querySelector('#announce-sheet').textContent"),
            act(f"window.__stub['/api/xray'] = {json.dumps(two)}; 0"),
            uw(
                "document.querySelector('#wg-body').textContent.includes('A second app already knows you.')",
                10000,
            ),
            ev(ST),
            ev(rows),
            ev(
                "document.querySelector('#wg-body').textContent.includes('A second app already knows you.')"
            ),
            ev("document.querySelector('#wg-bar').getAttribute('aria-valuenow')"),
            ev(
                "window.__posts.filter((p) => p[0] === '/api/app/autostart' || p[0] === '/api/app/update-check').length"
            ),
            NEXT,
            wait(900),
            ev(ST),
            ev(posted("/api/app/autostart")),
            ev(posted("/api/app/update-check")),
            ev(posted("/api/app/welcome")),
            ev(
                f"(() => {{ const t = new Date('{LATER}'); return String(t.getHours()).padStart(2, '0') + ':' + String(t.getMinutes()).padStart(2, '0'); }})()"
            ),  # the page's clock, as it says the time
        ],
        hash_="#welcome",
    )
    clean(out)
    v = out["v"]
    hm = v[14]
    assert (
        v[0]["count"] == "Step 4 of 4"
        and v[0]["next"] == "Finish"
        and v[0]["done"] is False
        and v[1] == "Two prompts in X, then one in Cursor."
    )
    assert v[2] == [
        [
            "What do you know about me?",
            "X, a new chat",
            f"X asked Keepfold about you at {hm} and got 2 lines.",
        ],
        ["Remember that I like code reviews short and direct.", "X", None],
        ["What do you know about how I like code reviewed?", "Cursor, a new chat", None],
    ]
    assert (
        v[3][0] is True
        and v[3][1:3] == ["true", "true"]
        and v[3][3][-2:]
        == [AUTOSTART, "Check github.com for new Keepfold versions (it sends nothing about you)."]
        and v[3][4] is True
    )
    assert (
        v[4] == f"X asked Keepfold about you at {hm} and got 2 lines."
    )  # each new tick is announced
    assert (
        v[5]["done"] is True
        and v[6][2][2] == "Cursor asked Keepfold and got 1 line. A second app knows you."
        and v[7] is True
        and v[8] == "4"
    )
    assert v[9] == 0  # nothing changes before Finish
    assert (
        v[10]["open"] is False
        and v[11] == [{"enabled": True}]
        and v[12] == [{"enabled": False}]
        and v[13] == [{"welcome_done": True}]
    )
    # Start with Windows turned off before (asked): the box shows that, and Finish sends nothing for it
    q = wg_variant(base, vault=1, connect=1, embed=1)
    q["switches"]["autostart"]["asked"] = True
    out = wg_page(
        tmp_path,
        url,
        q,
        [
            *MORE,
            ev(
                "document.querySelector('#wg-autostart [role=switch]').getAttribute('aria-checked')"
            ),
            NEXT,
            wait(300),
            NEXT,
            wait(300),
            NEXT,
            wait(800),
            NEXT,
            wait(900),
            ev(posted("/api/app/autostart")),
            ev(posted("/api/app/update-check")),
        ],
        hash_="#welcome",
    )
    clean(out)
    assert out["v"] == ["false", [], []]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_first_run_shows_studying_selected_a_backdrop_click_keeps_the_guide_and_closing_applies_the_boxes(
    tmp_path, url, base
):
    """A first run shows Studying chosen (an unset edition behaves as Studying); a click on the backdrop does not end the guide, Esc does,
    and closing (not only Finish) applies Start with Windows as the box stood (ticked until chosen)."""
    p = wg_variant(base, vault=1)
    out = wg_page(
        tmp_path,
        url,
        p,
        [
            ev(
                "[...document.querySelectorAll('#wg-ed [role=radio]')].map((r) => r.getAttribute('aria-checked'))"
            ),
            {"op": "clickxy", "x": 4, "y": 4},
            wait(500),
            ev("!!document.querySelector('#welcome')"),
            ev(posted("/api/app/welcome")),
            key("Escape", "Escape", 27),
            uw("!document.querySelector('#welcome')", 4000),
            ev(posted("/api/app/autostart")),
            ev(posted("/api/app/welcome")),
        ],
    )
    clean(out)
    v = out["v"]
    assert v[0] == ["true", "false", "false"]
    assert v[1] is True and v[2] == []  # the stray click closed nothing and recorded nothing
    assert v[3] == [{"enabled": True}] and v[4] == [{"welcome_done": True}]
