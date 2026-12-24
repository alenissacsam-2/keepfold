# ruff: noqa: E501, F811
"""One document: Home, Brain, Study, Chat, Needs you, Wrap-up and Vault & Settings are pages of one live document (App.tsx hosts both groups
under one Shell), so a click on the sidebar changes the page in place. The proof is a sentinel on `window`: it survives every click, Back,
Forward and an in-page deep link, the browser logs one document load, and a section already seen never draws its skeleton again."""

import json

import pytest
from _web_shell_helpers import (  # noqa: F401  (fixtures)
    click,
    ev,
    run_page,
    until,
    until_skip,
    url,
    wait,
)
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)
from test_web_skeleton import (  # noqa: F401  (a fixture)
    live,
)

pytestmark = pytest.mark.usefixtures("home", "fakes")

# every frame: is a loading shape on screen, and on which address (a skeleton of a first visit is allowed only in the first round)
SKEL = r"""(() => {
  window.__skel = [];
  const f = () => {
    const s = [...document.querySelectorAll('.ks-skel, .k-skel, .k-hand')].some((e) => e.getClientRects().length > 0);
    if (s) window.__skel.push(location.hash);
    requestAnimationFrame(f);
  };
  requestAnimationFrame(f);
})();"""

# what the page shows now: the lit row, the address, which group is on screen, and the visible h1s of <main>
STATE = """(() => {
  const dash = document.querySelector('#dash'), on = (e) => !!e && e.getClientRects().length > 0;
  const cur = [...document.querySelectorAll('.ks-side [aria-current=page]')].map((a) => a.textContent.trim());
  return { cur, hash: location.hash, dash: !!dash && !dash.parentElement.hidden,
    panel: dash && !dash.parentElement.hidden ? ([...dash.querySelectorAll('.dpanel')].find((p) => !p.hidden) || {}).id : null,
    h1: [...document.querySelectorAll('main h1')].filter(on).map((h) => h.textContent.trim()) };
})()"""

# the five app pages and three dashboard ones, as the sidebar lists them: (the row's hash, the row's name, what must show)
APP = {
    "#chat": ("Chat", "Chat"),
    "#review": ("Needs you", "Needs you"),
    "#tonight": ("Wrap-up", "Today\u2019s wrap-up"),
    "#settings": ("Vault & Settings", "Vault & Settings"),
}
DASH = {
    "#home": ("Home", "view-home"),
    "#brain": ("Brain", "view-brain"),
    "#study": ("Study", "view-study"),
}


def _go(h: str) -> list:
    """Click the sidebar row for `h` and wait until its page is the one on screen."""
    if h in APP:
        name, h1 = APP[h]
        done = f"(() => {{ const s = {STATE}; return s.hash === {h!r} && !s.dash && s.h1.includes({h1!r}); }})()"
    else:
        name, panel = DASH[h]
        done = f"(() => {{ const s = {STATE}; return s.hash.startsWith({h!r}) && s.dash && s.panel === {panel!r}; }})()"
    return [click(f".ks-side a.ks-item[href='{h}']"), until(done, 15000), ev(STATE), wait(250)]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_sidebar_changes_pages_inside_one_document_with_no_load_and_no_second_skeleton(
    tmp_path, url
):
    places = ["#chat", "#review", "#tonight", "#settings", "#home", "#brain", "#study"]
    dash_url = url.replace("/manage?", "/?")
    steps = [
        until(
            "!!document.querySelector('.ks-side a[href=\"#study\"]') && !!document.querySelector('#view-home:not([hidden]) h1')",
            20000,
        ),
        ev(
            "window.__same = 1; sessionStorage.setItem('__n', String(performance.getEntriesByType('navigation').length)); 0"
        ),
        # round one: a first visit may draw its loading shape
        *[s for h in places for s in _go(h)],
        ev("window.__skel.length = 0; 0"),
        # round two: seven clicks, every page already seen
        *[s for h in places for s in _go(h)],
        ev(
            "[window.__same, performance.getEntriesByType('navigation').length, window.__skel.slice()]"
        ),
        # Back and Forward restore the group they left (a crossing is one history step; Home, Brain and Study replace each other)
        ev("history.back(); 0"),
        until("location.hash === '#settings'"),
        ev(STATE),
        ev("history.back(); 0"),
        until("location.hash === '#tonight'"),
        ev(STATE),
        ev("history.forward(); history.forward(); 0"),
        until("location.hash === '#study'"),
        ev(STATE),
        # an old address in the page: Timeline is the Wrap-up, in place
        ev("location.hash = '#timeline'; 0"),
        until(
            "location.hash === '#tonight' && [...document.querySelectorAll('main h1')].some((h) => h.getClientRects().length && h.textContent.trim() === 'Today\u2019s wrap-up')"
        ),
        ev("[window.__same, performance.getEntriesByType('navigation').length]"),
    ]
    out = run_page(tmp_path, dash_url + "#home", steps, init=[SKEL], scheme="light", limit=240)
    v = out["vals"]
    states = [s for s in v if isinstance(s, dict)]
    assert len(states) == 14 + 3
    # each click lit its own row and showed its own group, both rounds
    for i, h in enumerate(places * 2):
        s = states[i]
        name = (APP.get(h) or DASH[h])[0]
        assert s["cur"] == [name] and s["hash"].startswith(h), (h, s)
        assert s["dash"] == (h in DASH), (h, s)
    # one document throughout, and no loading shape in round two
    same, loads, skel = v[next(i for i, x in enumerate(v) if isinstance(x, list) and len(x) == 3)]
    assert same == 1 and loads == 1, (same, loads)
    assert skel == [], skel
    # Back to Settings, Back to Wrap-up, Forward twice to Study
    back1, back2, fwd = states[14:17]
    assert back1["cur"] == ["Vault & Settings"] and not back1["dash"]
    assert back2["cur"] == ["Wrap-up"] and not back2["dash"]
    assert fwd["cur"] == ["Study"] and fwd["dash"] and fwd["panel"] == "view-study"
    assert v[-1] == [1, 1]
    assert out["errors"] == [] and out["csp"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_deep_links_open_their_page_in_either_group(tmp_path, url):
    """A new document at each address: a Brain link is the night stage from its first frame, an old Timeline link is the Wrap-up, a bare
    /manage is the app's own pick (Status or Setup), and a quick-capture hit /#read=<id> opens the reader over Home."""
    root = url.split("/manage?")[0]
    tok = url.split("?t=")[1]
    h1 = "[...document.querySelectorAll('main h1')].filter((h) => h.getClientRects().length).map((h) => h.textContent.trim())"
    steps = [
        {"op": "goto", "url": f"{root}/manage?t={tok}#timeline"},
        until_skip(f"{h1}.includes('Today\u2019s wrap-up')", 15000),
        ev(
            "[location.hash, !!document.querySelector('#dash') && !document.querySelector('#dash').parentElement.hidden]"
        ),
        {"op": "goto", "url": f"{root}/manage?t={tok}"},
        until_skip(f"{h1}.length > 0", 15000),
        ev(
            f"[location.pathname, {h1}[0], [...document.querySelectorAll('.ks-side [aria-current=page]')].length]"
        ),
        {"op": "goto", "url": f"{root}/?t={tok}#brain"},
        until_skip("!!document.querySelector('#view-brain:not([hidden])')", 15000),
        ev(
            "[document.documentElement.hasAttribute('data-page-night'), [...document.querySelectorAll('.ks-side [aria-current=page]')].map((a) => a.textContent.trim())]"
        ),
        ev(
            "fetch('/api/home', { headers: { 'X-Keepfold-Token': sessionStorage.getItem('keepfold.key') } }).then((r) => r.json()).then((h) => h.pages[0].id)"
        ),
    ]
    out = run_page(tmp_path, f"{root}/?t={tok}#home", steps, scheme="light", limit=120)
    v = out["vals"]
    assert v[0][0] == "#tonight" and v[0][1] is False
    assert v[1][0] == "/manage" and v[1][1] and v[1][2] == 1
    assert v[2] == [True, ["Brain"]]
    pid = v[3]
    out = run_page(
        tmp_path,
        f"{root}/?t={tok}#read={pid}",
        [
            until_skip("document.body.dataset.reader === " + json.dumps(pid), 15000),
            ev("[location.pathname, !!document.querySelector('#reader')]"),
        ],
        scheme="light",
        limit=120,
    )
    assert out["vals"][-1] == ["/", True]
    assert out["errors"] == [] and out["csp"] == []
