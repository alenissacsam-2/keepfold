# ruff: noqa: E501, F811
"""U2: the small motion pass, now the dashboard's: CSS text checks for its style sheet and its tab
glide (a real browser, skipped without one). The app's motion is the new build's: test_web_tokens (the
reduced-motion block), test_web_sweeps (the progress fill, the copy button) and test_web_shell."""

import re

import pytest
from test_dashboard_js import (
    _run as browser_run,  # imported at collection: it reads the real environment
)
from test_dashboard_js import demo_page, demo_vault  # noqa: F401  (fixtures)

from keepfold import dashboard

pytestmark = pytest.mark.usefixtures("home")

DASH_CSS = (dashboard.ASSETS / "dashboard.css").read_text(encoding="utf-8")
TOKENS = ("--dur-1: 120ms; --dur-2: 200ms; --ease-out: cubic-bezier(.2,.7,.2,1); "
          "--ease-in: cubic-bezier(.4,0,1,1)")


def _block(css: str, head: str) -> str:
    """The text inside the braces of the last `head {` (a media query, say)."""
    start = css.rindex(head) + len(head)
    depth, i = 1, css.index("{", start) + 1
    for j in range(i, len(css)):
        depth += {"{": 1, "}": -1}.get(css[j], 0)
        if not depth:
            return css[i:j]
    raise AssertionError("unbalanced braces")


@pytest.mark.parametrize("css", [DASH_CSS], ids=["dashboard"])
def test_both_style_sheets_share_the_motion_tokens_and_reduce_them(css):
    assert TOKENS in re.sub(r"\s+", " ", css)
    reduced = _block(css, "@media (prefers-reduced-motion: reduce)")
    assert "transition: none !important" in reduced and "animation: none !important" in reduced
    assert re.search(r"button:active:not\(:disabled\)[^{]*\{ transform: none; \}", reduced)


@pytest.mark.parametrize("css", [DASH_CSS], ids=["dashboard"])
def test_a_press_scales_to_97_and_never_on_a_disabled_button(css):
    rules = re.findall(r"([^{}]*:active[^{}]*)\{([^}]*)\}", css)
    scaling = [sel for sel, body in rules if "scale(" in body]
    assert len(scaling) == 1 and "scale(.97)" in dict(rules)[scaling[0]]
    assert "button:active:not(:disabled)" in scaling[0]  # a disabled button has no :active rule
    assert not re.search(r"button:disabled[^{]*\{[^}]*(scale|transform)", css)


def test_dashboard_toast_is_css_alone_with_starting_style_and_discrete_display():
    assert "@starting-style { .toast { opacity: 0; transform: translateX(-50%) translateY(6px); } }" in DASH_CSS
    assert re.search(r"\.toast\[hidden\] \{ opacity: 0; transition: opacity var\(--dur-1\) var\(--ease-in\), "
                     r"display var\(--dur-1\) allow-discrete", DASH_CSS)


@pytest.mark.parametrize(("css", "sel"), [(DASH_CSS, r"\.bar > span"),
                                          (DASH_CSS, r"\.tbar \.track span")])
def test_a_progress_fill_moves_with_scalex(css, sel):
    body = re.search(sel + r" \{(.*?)\}", css, re.S)[1]
    assert "scaleX(var(--f, 0))" in body and "transition: transform var(--dur-2) var(--ease-out)" in body
    assert "width: 100%" in body


def test_dashboard_highlight_is_a_pseudo_element_the_glide_slides():
    assert re.search(r":is\(\.seg, \.viewswitch, \.presets, \.scrub-span\) button\[aria-pressed=\"true\"\]::before",
                     DASH_CSS)
    assert '.tabs button[aria-selected="true"]::after' in DASH_CSS
    js = (dashboard.ASSETS / "dashboard.js").read_text(encoding="utf-8")
    assert "if (REDUCED.matches) return;" in js and "pseudoElement:" in js


TABS_PROBE = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await __L.ready();
  const calls = [], real = Element.prototype.animate;
  Element.prototype.animate = function (k, o) {
    if (o && o.pseudoElement && /^tab-/.test(this.id)) calls.push([this.id, o.pseudoElement, o.duration, k[1].transform]);
    return real.call(this, k, o);
  };
  const tabs = () => [...document.getElementById('tabs').children].map((t) => t.getAttribute('aria-selected'));
  document.getElementById('tab-brain').click();
  await sleep(80);
  const brain = [tabs(), calls.slice()];
  document.getElementById('tab-brain').click();  // the same tab again: nothing moves
  await sleep(80);
  return { brain, again: calls.length };
})()
"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_dashboard_tab_underline_glides_from_the_old_tab_and_not_under_reduced_motion(
        tmp_path, demo_page):
    out = browser_run(tmp_path, demo_page, probe=TABS_PROBE)
    assert out["errors"] == []
    selected, calls = out["probe"]["brain"]
    assert selected.count("true") == 1 and selected.index("true") == 1
    assert calls == [["tab-brain", "::after", 200, "none"]] and out["probe"]["again"] == 1


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_dashboard_tab_underline_does_not_glide_under_reduced_motion(tmp_path, demo_page):
    out = browser_run(tmp_path, demo_page, probe=TABS_PROBE, reduced=True)
    assert out["errors"] == []
    assert out["probe"]["brain"][1] == [] and out["probe"]["again"] == 0
