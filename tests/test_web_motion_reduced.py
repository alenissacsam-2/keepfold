# ruff: noqa: E501
"""Premium UI wave F: every motion added in this wave is skipped under reduced motion (fades stay, movement goes), read from the styles the real bundle
gives real elements in headless Chrome (emulated prefers-reduced-motion). The dashboard snapshot carries the same base.css, kit.css, home.css and
tokens.css as the app, so each case injects the markup the components render and reads what the browser computes. Skipped without node or a Chromium browser."""

import pytest
from browser_harness import demo_page, demo_vault, engine_run  # noqa: F401  (fixtures)

PROBE = r"""
(async () => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  await sleep(300);
  const out = {};
  const $ = (id) => document.getElementById(id);
  const box = document.createElement('div');
  box.className = 'hm';
  box.innerHTML = `
    <div class="hm-needs-fold" id="t-fold"><div class="hm-needs-in"><section class="hm-needs k-tile" id="t-card"><p id="t-p">card</p></section></div></div>
    <div id="t-next"></div>
    <div class="hm-kept-item" id="t-kept" data-fresh>row</div>`;
  const rest = document.createElement('div');
  rest.innerHTML = `
    <div class="jobline" id="t-job" data-state="running"></div>
    <div class="jobline" id="t-job-out" data-state="ok" data-leaving></div>
    <div class="unfold" id="t-unfold"><div class="unfold-in">x</div></div>
    <svg class="k-ring"><circle class="k-ring-arc" id="t-arc" cx="18" cy="18" r="14" stroke-dasharray="10 88"></circle></svg>
    <button class="k-btn k-pbtn" data-busy id="t-pb"><span class="k-pbtn-bar"><span class="k-pbtn-fill" id="t-fill"></span></span><span class="k-pbtn-t"><span>Downloading 40%</span></span></button>
    <button class="k-btn k-pbtn" data-busy data-indeterminate id="t-pbi"><span class="k-pbtn-bar"><span class="k-pbtn-fill"></span></span><span class="k-pbtn-t"><span>Downloading…</span></span></button>
    <button class="k-sw" id="t-sw" data-checked><span class="k-sw-thumb"></span></button>
    <button class="k-choice" id="t-choice" data-checked>c</button>`;
  document.body.append(box, rest);
  // the page's CSP refuses a style attribute, so the sizes are set through the style object
  $('t-p').style.cssText = 'height:60px;margin:0';
  $('t-next').style.height = '10px';
  $('t-fill').style.setProperty('--p', '.4');
  const cs = (id, pseudo) => getComputedStyle($(id), pseudo);
  const rule = (name) => [...document.styleSheets].flatMap((s) => [...s.cssRules]).find((r) => r.name === name);
  // the job line: the bar slides in, or only fades; leaving, it moves down or stays put
  out.jobIn = cs('t-job').animationName;
  out.jobKeyframesMove = { 'job-in': /transform/.test(rule('job-in').cssText), 'job-fade': /transform/.test(rule('job-fade').cssText) };
  // the Needs card: it fades, then its row folds shut, or (reduced) it only fades and the row stays
  const top = () => $('t-next').getBoundingClientRect().top - box.getBoundingClientRect().top;
  out.nextBefore = top();
  $('t-fold').setAttribute('data-closing', '');
  // the fade ends the closing: wait for it (frames stall under load), then let the fold settle
  for (let i = 0; i < 40 && cs('t-card').opacity !== '0'; i++) await sleep(100);
  await sleep(700);
  out.nextAfter = top();
  out.cardOpacity = cs('t-card').opacity;
  // an opening panel: a grid row and a fade, or a fade
  out.unfold = cs('t-unfold').transitionProperty;
  // the kept ring: an opacity animation, never a movement
  out.ring = { name: cs('t-kept', '::after').animationName, moves: /transform|scale|translate/.test(rule('hm-kept-ring').cssText) };
  // numbers: the ring's arc draws on, the progress fill grows, the indeterminate fill sweeps
  out.arc = cs('t-arc').transitionProperty;
  out.fill = getComputedStyle(document.querySelector('#t-pb .k-pbtn-fill')).transitionProperty;
  out.sweep = getComputedStyle(document.querySelector('#t-pbi .k-pbtn-fill')).animationName;
  // no box-shadow is ever transitioned: the switch edge and the chosen ring fade as pseudo-elements
  out.shadow = [cs('t-sw').transitionProperty, cs('t-choice').transitionProperty, cs('t-sw', '::before').transitionProperty, cs('t-choice', '::before').transitionProperty];
  return out;
})()
"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("reduced", [False, True])
def test_the_new_motion_is_skipped_under_reduced_motion(tmp_path, demo_page, reduced):  # noqa: F811
    out = engine_run(tmp_path, demo_page, PROBE, reduced=reduced)
    assert out["errors"] == []
    p = out["probe"]
    # whatever the setting: the keyframes the job line plays on a key or reduced motion move nothing, the kept ring moves nothing, no box-shadow transitions
    assert p["jobKeyframesMove"] == {"job-in": True, "job-fade": False}
    assert (
        p["ring"]["moves"] is False and p["ring"]["name"] == "hm-kept-ring"
    )  # a fade is allowed, so it runs either way
    assert all("box-shadow" not in x for x in p["shadow"])
    assert "opacity" in p["unfold"] and p["cardOpacity"] == "0"  # the fades stay
    if reduced:
        assert p["jobIn"] == "job-fade"
        assert (
            p["nextAfter"] == p["nextBefore"] > 0
        )  # the Needs row does not fold: the card fades and is gone
        assert "grid-template-rows" not in p["unfold"]
        assert "stroke-dasharray" not in p["arc"]
        assert "transform" not in p["fill"] and p["sweep"] == "none"
    else:
        assert p["jobIn"] == "job-in"
        assert p["nextAfter"] == 0 < p["nextBefore"]  # the row folded shut, gap included
        assert "grid-template-rows" in p["unfold"]
        assert "stroke-dasharray" in p["arc"]
        assert "transform" in p["fill"] and p["sweep"] == "k-pbtn-sweep"
