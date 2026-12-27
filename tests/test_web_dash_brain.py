# ruff: noqa: E501, F811
"""The dashboard's Brain page (web/src/dash/brain): a night stage with the memories drawn as particle clusters
(engine.ts), the title with real counts, the filter ("/" focuses it), the Map and List switch, the card for a picked cluster
or memory with bridge arcs to the clusters it is tied to, the ask bar, the phone's sheet. Live (the page at /, under the
app's CSP) and as a snapshot (a file under the hash-only CSP), in a real headless Chrome or Edge driven by
tests/shell_driver.cjs. The pure parts (the safe area, "kept in the last hour", the filter, the zoom level, the label
budget, the layout) are web/scripts/brain.test.mjs. Skipped without node 22+ or a Chromium browser. The data is a real
build of the demo vault, or a made-up one of a thousand memories; the app's answers are stubbed in the page (window.__stub).

What the earlier Brain tests guarded and these keep: note text is text (a hostile title never becomes an element, a link or an
image), the snapshot makes no request and shows no live-only control, the page runs under the hash CSP, the source has no HTML
sink and no fetch beyond the ask bar's capture, "ask" sends nothing, and the page passes the accessibility helper."""

import importlib.util
import json
import random
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from _web_dash_helpers import STUB, E, U, _snap, serve, url  # noqa: F401  (a fixture)
from _web_dash_helpers import run as _run
from _web_shell_helpers import MOD, click, until, wait
from a11y_harness import check_a11y
from browser_harness import _init
from test_app import call, fakes  # noqa: F401  (a fixture: nothing real runs)
from test_web_skeleton import live  # noqa: F401  (a fixture)

from keepfold import dashboard, taint
from keepfold.dashboard import rails
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home", "fakes")
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "web" / "src" / "dash" / "brain"


# a page with no WebGL2: the Brain page then draws the map (reduced motion no longer does: it keeps the 3D brain)
NO_WEBGL = "const g = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (t, ...a) { return t === 'webgl2' ? null : g.call(this, t, ...a); };"


def run(tmp_path, url, steps, **cfg):
    """The map is the Brain page's fallback where WebGL2 is missing: these tests drive it with WebGL2 off and under reduced motion (the 3D brain is in test_web_dash_brain3d.py)."""
    cfg.setdefault("reduced", True)
    cfg["init"] = [NO_WEBGL, *cfg.get("init", [])]
    return _run(tmp_path, url, steps, **cfg)


HOSTILE = "<img src=x onerror=alert(1)> [[notes/limits]] <script>alert(2)</script>"


@pytest.fixture(scope="module")
def demo(tmp_path_factory) -> dict:
    """A real build of the demo vault: pages, lobes (with their data slots), the layout blob, the graph."""
    spec = importlib.util.spec_from_file_location(
        "make_demo_vault", ROOT / "scripts" / "make_demo_vault.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    root = tmp_path_factory.mktemp("demo") / "vault"
    fake_home = tmp_path_factory.mktemp("home")
    mp = pytest.MonkeyPatch()
    try:
        # a module fixture runs before the function-scoped _no_real_home, and _init points
        # ~/.keepfold at the vault it makes: never the real one
        mp.setattr(Path, "home", classmethod(lambda cls: fake_home))
        mp.setattr(taint, "config", lambda: {"git": {"enabled": False}})
        _init(root, layout="legacy")
        mp.setattr(taint, "config", dict)
        mod.main([str(root), "--force"])
        data = dashboard.build(Vault(root), now=datetime.now(UTC))
    finally:
        mp.undo()
    data["v"] = "v1"  # what the stubbed /api/home/version says, so no delta is asked for
    data["edition"], data["studies"] = "student", True
    data.setdefault("help", {"commands_md": "", "glossary_md": ""})
    return data


def made_up(demo: dict, n: int, hostile: bool = False, fresh: int = 2) -> dict:
    """The demo home with `n` made-up memories in six topics (a seeded layout, so every run is the same): a few due, `fresh` kept in the
    last hour and one kept long ago. With `hostile`, the first topic and its first memory carry markup in their names."""
    import base64
    import struct

    rnd = random.Random(7)
    names = ["Data structures", "Placements", "Operating systems", "DBMS", "Reading", "Health"]
    spots = [
        (0.05, -0.10, 0.16),
        (0.30, -0.28, 0.10),
        (0.34, 0.06, 0.14),
        (-0.20, 0.20, 0.10),
        (0.0, 0.34, 0.10),
        (0.44, -0.48, 0.07),
    ]
    share = [0.27, 0.15, 0.24, 0.14, 0.13, 0.07]
    now = datetime.now().astimezone()
    lobes = [
        {
            "id": f"c{k}",
            "title": HOSTILE if hostile and k == 0 else names[k],
            "kind": "topic",
            "count": 0,
            "slot": k + 1,
            "archive": False,
            "color": "#6295d4",
        }
        for k in range(6)
    ]
    pages, nodes, ids, xyz, lobe, wt = [], [], [], [], [], []
    today = datetime.strptime(demo["day"], "%Y-%m-%d")
    got_due = (
        False  # the first cluster always has one concept due, so its card shows "Start review"
    )
    for k, (cx, cz, r) in enumerate(spots):
        for _ in range(round(n * share[k])):
            i = len(pages)
            kind = rnd.choice(["concept"] * 5 + ["note"] * 3 + ["project", "decision", "person"])
            title = HOSTILE if hostile and i == 0 else f"Memory {i}"
            day = (now - timedelta(days=rnd.expovariate(1 / 40))).strftime("%Y-%m-%d")
            pages.append(
                {
                    "id": f"m{i}",
                    "kind": kind,
                    "title": title,
                    "summary": None,
                    "tags": ["limits"] if i % 9 == 0 else [],
                    "props": {},
                    "body": "",
                    "links": [],
                    "path": f"n/m{i}.md",
                    "updated": day,
                    "date": None,
                    "source": None,
                    "cluster": f"c{k}",
                }
            )
            ids.append(f"m{i}")
            lobe.append(k)
            wt.append(min(1.0, rnd.expovariate(3.5)))
            xyz += [cx + rnd.gauss(0, r), 0.0, cz + rnd.gauss(0, r * 0.85)]
            lobes[k]["count"] += 1
            # relative to the build's Keepfold day (04:00), not the calendar date: the two differ for hours
            first_due = k == 0 and kind == "concept" and not got_due
            got_due = got_due or first_due
            due = (
                today
                + timedelta(days=0 if first_due or rnd.random() < 0.04 else rnd.randint(2, 40))
            ).strftime("%Y-%m-%d")
            nodes.append(
                {
                    "id": f"m{i}",
                    "kind": kind,
                    "title": title,
                    "state": rnd.choice(["solid", "learning", "needs_refresh", "unverified"])
                    if kind == "concept"
                    else None,
                    "next_due": due if kind == "concept" else None,
                    "degree": 1,
                }
            )
    by: dict[str, list[str]] = {}
    for p in pages:
        by.setdefault(p["cluster"], []).append(p["id"])
    for p in pages:
        p["links"] = rnd.sample(by[p["cluster"]], 2) + (
            [rnd.choice(pages)["id"]] if rnd.random() < 0.12 else []
        )
    added = {
        pages[i]["id"]: (now - timedelta(minutes=m)).isoformat(timespec="seconds")
        for i, m in zip(range(5, 5 + fresh), [3, 40], strict=False)
    }
    added[pages[20]["id"]] = (now - timedelta(hours=3)).isoformat(
        timespec="seconds"
    )  # kept, but not in the last hour
    pack = lambda f, v: base64.b64encode(struct.pack(f"<{len(v)}{f}", *v)).decode()  # noqa: E731
    d = json.loads(json.dumps(demo))
    d["pages"] = pages
    d["clusters"] = [
        {"id": x["id"], "title": x["title"], "kind": "topic", "count": x["count"]} for x in lobes
    ]
    d["graph"] = {"nodes": nodes, "edges": []}
    d["rails"] = rails.build(pages, d["clusters"], nodes, set(ids), demo["day"])
    d["brain"] = {
        "version": 3,
        "legend": "",
        "nodes": {
            "ids": ids,
            "xyz": pack("f", xyz),
            "lobe": pack("H", lobe),
            "weight": pack("f", wt),
            "added": added,
            "born": "",
        },
        "groups": [],
        "lobes": lobes,
        "mesh": [],
        "fibres": {},
        "tracts": [],
        "near": {},
        "beacons": {},
        "stats": {},
    }
    return d


@pytest.fixture(scope="module")
def big(demo) -> dict:
    return made_up(demo, 1284)


# the answers of a quiet app, for every call the dashboard makes
APP = r"""
window.__stub['/api/chat'] = { missing: [], loads: null };
window.__stub['/api/import/pickup'] = { found: null, remind: false };
window.__stub['/api/night/letter'] = { morning: false, lines: [] };
window.__stub['/api/home/check'] = { items: [] };
window.__stub['/api/capture'] = { kind: 'journal', said: 'Kept.' };
"""
SEL = "document.querySelector('.bk-view canvas').kfMap"
MAP = "document.querySelector('.bk-view canvas')"
READY = until("!!document.querySelector('.bk-pill')")
TIME = "const sleep = (ms) => new Promise((r) => setTimeout(r, ms)); const until = async (f, n = 200) => { for (let i = 0; i < n && !f(); i++) await sleep(25); };"
SETV = "const setv = (sel, v) => { const e = document.querySelector(sel); Object.getOwnPropertyDescriptor(e.constructor.prototype, 'value').set.call(e, v); e.dispatchEvent(new Event('input', { bubbles: true })); };"
PILL = ".bk-pill:nth-of-type(1)"


def A(js: str) -> str:
    """An async body (it may await and return) as one expression."""
    return "(async () => {" + SETV + TIME + js + "})()"


def app(home, extra: str = "") -> list:
    return [STUB, serve(home) + APP + extra]


def snap(tmp_path, home, name="brain.html") -> str:
    d = {
        **home,
        "as_of": datetime.now().astimezone().isoformat(timespec="seconds"),
        "day": datetime.now().strftime("%Y-%m-%d"),
    }
    return _snap(tmp_path, d, name) + "#brain"


def go(url: str) -> str:
    return url + "#brain"


# ---- the source: no HTML sink, no fetch beyond the ask bar's capture ----

PAGE_FILES = [p for p in SRC.glob("*.ts*") if p.name not in ("host.ts", "Slot.tsx", "SlotTip.tsx")]


def test_the_page_source_has_no_html_sink_no_link_or_image_and_no_call_of_its_own():
    sinks = re.compile(
        r"innerHTML|outerHTML|dangerouslySetInnerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|\bfetch\(|XMLHttpRequest|sendBeacon|WebSocket|<img|<a[ >]|\bhref=|\bsrc="
    )
    for f in PAGE_FILES:
        text = f.read_text(encoding="utf-8")
        assert not sinks.search(text), (f.name, sinks.search(text).group(0))
    # the ask bar is Home's (home/HomeDock.tsx), only in the live app: the page itself calls only what the rails and the AI pulses need
    calls = {
        f.name: re.findall(r"dapi\(([^)]*)\)", f.read_text(encoding="utf-8")) for f in PAGE_FILES
    }
    assert {k: v for k, v in calls.items() if v} == {
        "Rails.tsx": ["'/api/brain/link', { from, to }"],  # "Link it": one click, one write
        "Stage3D.tsx": ["'/api/xray'"],  # the pages an AI app was just given, ringed on the stage
    }
    assert "<HomeDock" in (SRC / "Brain.tsx").read_text(encoding="utf-8")
    assert "LIVE && onBrain" in (SRC / "Brain.tsx").read_text(encoding="utf-8")


def test_the_stage_dims_in_with_opacity_only_and_the_sidebar_is_left_alone():
    css = (ROOT / "web" / "src" / "dash" / "brain.css").read_text(encoding="utf-8")
    frames = re.search(r"@keyframes bk-in \{(.*?)\}\n", css, re.DOTALL).group(1)
    assert re.findall(r"([a-z-]+):", frames) == ["opacity"]  # opacity only
    assert (
        "animation: bk-in 200ms" in css and ".ks-side" not in css
    )  # entering dims the stage in over 200 ms; the sidebar has no rule here


# ---- the snapshot: the hash CSP, no request, nothing live-only ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_brain_runs_under_the_hash_csp_with_no_request_and_none_of_the_live_only_controls(
    tmp_path, big
):
    out = run(
        tmp_path,
        snap(tmp_path, big),
        [
            READY,
            wait(700),
            E("frames", f"{SEL}.stats.frames"),
            E("dock", "!!document.querySelector('.ks-dock')"),
            E(
                "title",
                "[document.querySelector('#h-brain').textContent, document.querySelector('.bk-sub').textContent]",
            ),
            click(PILL),
            until("!!document.querySelector('#bk-drawer')"),
            E(
                "card",
                "[document.querySelector('#bk-drawer h2').textContent, !!document.querySelector('#bk-drawer .k-btn[data-variant=primary]')]",
            ),
            E(
                "setv",
                A(
                    "setv('#bk-filter', 'memory 1'); await sleep(200); return document.querySelector('#bk-filter').value;"
                ),
            ),
            click(".k-seg [data-id=list]"),
            until("!!document.querySelector('.bk-table tbody tr')"),
            E("rows", "document.querySelectorAll('.bk-table tbody tr').length"),
            E("calls", "window.__calls || []"),
        ],
        init=[STUB],
    )
    v = out["by"]
    assert v["frames"] >= 1 and v["dock"] is False  # drawn; the ask bar is live only
    assert v["title"] == ["Your brain", "1,285 memories in 6 clusters"]
    assert (
        v["card"][0] == "Data structures"
        and v["card"][1] is True
        and v["rows"] >= 1
        and v["calls"] == []
    )
    assert (
        out["errors"] == [] and out["csp"] == [] and out["styles"] == 1
    )  # the one <style> is the snapshot's own, in its markup


# ---- note text is text ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_hostile_names_stay_text_in_the_pill_the_card_the_list_and_the_hover_tag(
    tmp_path, url, demo
):
    data = made_up(demo, 300, hostile=True)
    out = run(
        tmp_path,
        go(url),
        [
            READY,
            E("pill", "document.querySelector('.bk-pill').textContent"),
            E(
                "show",
                A(
                    "document.dispatchEvent(new CustomEvent('kf:brain-show', { detail: 'm0' })); await until(() => document.querySelector('#bk-drawer h2')); return document.querySelector('#bk-drawer h2').textContent;"
                ),
            ),
            E(
                "card",
                "[...new Set([...document.querySelectorAll('#bk-drawer *')].map((e) => e.tagName.toLowerCase()))].filter((t) => ['img', 'script', 'a', 'iframe'].includes(t))",
            ),
            E(
                "tip",
                A(
                    f"const v = document.querySelector('.bk-view'), e = {SEL}, r = v.getBoundingClientRect(), [x, y] = e.at(0); v.dispatchEvent(new PointerEvent('pointermove', {{ clientX: r.left + x, clientY: r.top + y, bubbles: true, pointerId: 4, isPrimary: true }})); await until(() => document.querySelector('.bk-tip b')); const t = document.querySelector('.bk-tip'); return [t.querySelector('b').textContent, !!t.querySelector('img, script, a'), t.getAttribute('aria-hidden')];"
                ),
            ),
            click(".k-seg [data-id=list]"),
            until("!!document.querySelector('.bk-table tbody tr')"),
            E(
                "list",
                "[document.querySelector('.bk-table tbody tr:nth-child(2) .bk-name').textContent, !!document.querySelector('.bk-table img, .bk-table script, .bk-table a')]",
            ),
            E("any", "!!document.querySelector('.bk img, .bk script, .bk a[href], .bk iframe')"),
            E("calls", "window.__calls.filter((c) => c.startsWith('POST'))"),
        ],
        init=app(data),
    )
    v = out["by"]
    assert v["pill"].startswith(HOSTILE) and v["show"] == HOSTILE and v["card"] == []
    assert v["tip"] == [
        HOSTILE,
        False,
        "true",
    ]  # the hover tag: text, no element, hidden from assistive tech
    assert v["list"][1] is False and v["any"] is False and v["calls"] == []
    assert out["errors"] == []


# ---- the ask bar: Enter answers here, over the stage; Ctrl Enter keeps ----

# the chat POST answers with a streamed Response, which the page stub cannot make
CHAT = r"""
const f0 = window.fetch;
window.fetch = (u, o) => {
  if (new URL(u, location.href).pathname === '/api/chat' && o && o.method === 'POST') {
    window.__chatBodies = (window.__chatBodies || []).concat([JSON.parse(o.body)]);
    const e = new TextEncoder(), lines = [{ id: 'c1' }, { t: 'tok', s: 'A heap is a tree.' }];
    return Promise.resolve(new Response(new ReadableStream({ start(c) { for (const l of lines) c.enqueue(e.encode(JSON.stringify(l) + '\n')); c.close(); } }), { status: 200 }));
  }
  return f0(u, o);
};
"""


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_ask_bar_names_the_picked_cluster_enter_answers_here_ctrl_enter_keeps(
    tmp_path, url, big
):
    out = run(
        tmp_path,
        go(url),
        [
            READY,
            E(
                "hint",
                "[document.querySelector('.ks-dock-input').placeholder, document.querySelector('.ks-hint').textContent, document.querySelector('.ks-dock').hasAttribute('data-dock')]",
            ),
            click(PILL),
            until("!!document.querySelector('#bk-drawer')"),
            E("named", "document.querySelector('.ks-dock-input').placeholder"),
            E(
                "type",
                A(
                    "setv('.ks-dock-input', 'what is a heap?'); document.querySelector('.ks-dock-input').focus(); return 1;"
                ),
            ),
            {"op": "key", "key": "Enter", "code": "Enter", "vk": 13},
            until("!!document.querySelector('.hm-answer .md')"),
            E(
                "asked",
                "[window.__chatBodies, document.querySelector('.hm-answer .md').textContent]",
            ),
            E("stay", "location.hash"),
        ],
        init=app(big, CHAT),
    )
    v = out["by"]
    assert v["hint"] == ["Ask or keep anything…", f"Enter asks, {MOD}+Enter keeps", True]
    assert v["named"] == "Ask or keep in Data structures…"
    assert v["asked"] == [
        [{"id": None, "text": "In Data structures: what is a heap?"}],
        "A heap is a tree.",
    ]
    assert v["stay"] == "#brain"  # answered over the stage: the page is not left
    keep = run(
        tmp_path,
        go(url),
        [
            READY,
            E(
                "type",
                A(
                    "setv('.ks-dock-input', 'my note'); document.querySelector('.ks-dock-input').focus(); return 1;"
                ),
            ),
            {"op": "key", "key": "Enter", "code": "Enter", "vk": 13, "mod": 2},
            wait(300),
            E("posts", "window.__calls.filter((c) => c.startsWith('POST'))"),
            E("left", "document.querySelector('.ks-dock-input').value"),
        ],
        init=app(big),
    )
    assert keep["by"]["posts"] == ["POST /api/capture"] and keep["by"]["left"] == ""
    assert out["errors"] == [] and keep["errors"] == []


# ---- the filter: "/" focuses it, Esc clears and leaves it, Ctrl K is not its ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_filter_takes_slash_narrows_the_map_and_the_list_and_esc_clears_and_leaves(
    tmp_path, url, big
):
    out = run(
        tmp_path,
        go(url),
        [
            READY,
            E("ph", "document.querySelector('#bk-filter').placeholder"),
            E(
                "slash",
                "document.dispatchEvent(new KeyboardEvent('keydown', { key: '/', bubbles: true })); document.activeElement.id",
            ),
            E(
                "typed",
                A(
                    "setv('#bk-filter', 'data structures'); await sleep(250); return [document.querySelector('#bk-filter').value, document.querySelectorAll('.bk-pill[data-dim]').length];"
                ),
            ),
            click(".k-seg [data-id=list]"),
            until("!!document.querySelector('.bk-table tbody tr')"),
            E(
                "rows",
                "[...document.querySelectorAll('.bk-table tbody tr')].map((r) => [r.children[0].textContent, r.children[1].textContent])",
            ),
            E(
                "chips",
                "[...document.querySelectorAll('.bk-presets button')].map((b) => b.textContent)",
            ),
            E("focus", "document.querySelector('#bk-filter').focus(); document.activeElement.id"),
            {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
            wait(200),
            E(
                "esc",
                "[document.querySelector('#bk-filter').value, document.activeElement.id !== 'bk-filter']",
            ),
            E(
                "ctrlk",
                A(
                    "document.querySelector('#bk-filter').focus(); setv('#bk-filter', 'abc'); document.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true })); await sleep(300); return [!!document.querySelector('[cmdk-root]'), document.querySelector('#bk-filter').value];"
                ),
            ),
        ],
        init=app(big),
    )
    v = out["by"]
    assert v["ph"] == "Filter the map…" and v["slash"] == "bk-filter"
    assert v["typed"] == ["data structures", 5]  # the five other clusters step back
    assert (
        len(v["rows"]) > 50  # All has no cluster rows (their tab does)
        and all(r[1] in ("—", "Data structures") for r in v["rows"])
    )  # the cluster's memories and the ones that match, nothing else of the clusters
    assert v["chips"][:3] == ["All", "Clusters", "Concepts"]
    assert v["esc"] == ["", True]
    assert (
        v["ctrlk"][0] is True
    )  # Ctrl K opens the sidebar's search wherever it is pressed; the filter keeps its own words
    assert out["errors"] == []


# ---- a picked cluster: the card, the bridge arcs, the refit ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_picked_cluster_opens_its_card_draws_arcs_and_refits_the_map_to_the_free_area(
    tmp_path, url, big
):
    out = run(
        tmp_path,
        go(url),
        [
            READY,
            wait(500),
            E(
                "before",
                f"[{SEL}.cam.k, {SEL}.stats.arcs, !!document.querySelector('#bk-drawer'), {SEL}.cam.x]",
            ),
            click(PILL),
            until("!!document.querySelector('#bk-drawer')"),
            wait(600),
            E(
                "card",
                "[document.querySelector('#bk-drawer h2').textContent, [...document.querySelectorAll('#bk-drawer .bk-recent-row')].length, document.querySelectorAll('#bk-drawer .bk-link').length, document.querySelector('.bk-card-meta').textContent]",
            ),
            E(
                "accent",
                "[...document.querySelectorAll('#view-brain .k-btn[data-variant=primary]')].map((b) => b.textContent)",
            ),
            E(
                "open",
                f"[{SEL}.cam.k, {SEL}.stats.arcs, document.querySelector('.bk-pill[data-focus]').textContent, {SEL}.cam.x]",
            ),
            E(
                "geometry",
                "(() => { const b = (q) => document.querySelector(q).getBoundingClientRect(); return [b('#bk-drawer').width, b('#bk-drawer').left, b('.bk-tools').right, b('.bk-tools').bottom, b('#bk-drawer').top]; })()",
            ),
            {"op": "key", "key": "Escape", "code": "Escape", "vk": 27},
            wait(700),
            E(
                "closed",
                f"[!!document.querySelector('#bk-drawer'), {SEL}.stats.arcs, {SEL}.cam.k, {SEL}.cam.x]",
            ),
        ],
        init=app(big),
    )
    v = out["by"]
    assert v["before"][1] == 0 and v["before"][2] is False
    assert (
        v["card"][0] == "Data structures"
        and v["card"][1] == 4
        and v["card"][2] >= 1
        and re.search(r"\d+ memories", v["card"][3])
    )
    assert len(v["accent"]) == 1 and re.fullmatch(
        r"Start review", v["accent"][0]
    )  # the one accent button of the screen
    assert (
        v["open"][0] <= v["before"][0] and v["open"][3] < v["before"][3] - 100
    )  # the card takes the right: the map moves over (and fits smaller when the width was its limit)
    assert v["open"][1] == v["card"][2]  # one arc to each tied cluster the card lists
    assert v["open"][2].startswith("Data structures")
    assert (
        v["geometry"][0] == 352
        and (v["geometry"][2] <= v["geometry"][1] or v["geometry"][3] <= v["geometry"][4])
    )  # the tools stay clear of the card: left of it or, as one row, above it (the tools no longer move over)
    assert (
        v["closed"][0] is False
        and v["closed"][1] == 0
        and abs(v["closed"][2] - v["before"][0]) < 1e-3
        and abs(v["closed"][3] - v["before"][3]) < 1e-3
    )  # and back
    assert out["errors"] == []


# ---- coral is the last hour, due is a ring, nothing is drawn while the window is away ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_coral_is_only_what_was_kept_in_the_last_hour_and_nothing_draws_while_the_window_is_away(
    tmp_path, url, big
):
    out = run(
        tmp_path,
        go(url),
        [
            READY,
            # the pill is in the DOM before the first canvas frame: a fixed wait read stats.fresh
            # (zeroed at the top of each draw) before a loaded runner had drawn once
            until(f"{SEL}.stats.frames > 0"),
            E("fresh", f"{SEL}.stats.fresh"),
            E(
                "paused",
                A(
                    f"const e = {SEL}; window.dispatchEvent(new Event('blur')); await sleep(50); const a = e.stats.frames; e.zoomBy(1.1); await sleep(250); const b = e.stats.frames; window.dispatchEvent(new Event('focus')); for (let i = 0; i < 100 && e.stats.frames === b; i++) await sleep(50); return [a, b, e.stats.frames];"
                ),
            ),
            E(
                "reduced",
                A(f"const e = {SEL}; e.reset(); await sleep(60); return [e.cam.k, e.fitK];"),
            ),
        ],
        init=app(big),
        reduced=True,
    )
    v = out["by"]
    assert v["fresh"] == 2  # two kept within the hour; the one kept three hours ago is not coral
    a, b, c = v["paused"]
    assert a == b and c > b  # no frame while away, one when back
    assert (
        abs(v["reduced"][0] - v["reduced"][1]) < 1e-6
    )  # reduced motion: the fit is immediate, no glide
    assert out["errors"] == []


# ---- the List: every memory (All), keyboard-reachable, 200 at a time ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_list_holds_every_memory_sorts_with_aria_sort_and_shows_200_more(tmp_path, url, big):
    out = run(
        tmp_path,
        go(url),
        [
            READY,
            click(".k-seg [data-id=list]"),
            until("!!document.querySelector('.bk-table tbody tr')"),
            E(
                "first",
                "[document.querySelectorAll('.bk-table tbody tr').length, [...document.querySelectorAll('.bk-table tbody tr[data-cluster]')].length, document.querySelector('.bk-more')?.textContent]",
            ),
            E(
                "buttons",
                "[...document.querySelectorAll('.bk-table tbody tr')].every((r) => !!r.querySelector('button.bk-name'))",
            ),
            click(".bk-more .k-btn"),
            wait(200),
            E("more", "document.querySelectorAll('.bk-table tbody tr').length"),
            click(".bk-table th:nth-child(1) button"),
            E(
                "sort",
                "[document.querySelector('.bk-table th[aria-sort]').textContent, document.querySelector('.bk-table tbody tr:nth-child(7) .bk-name').textContent]",
            ),
            click(".bk-presets button:nth-child(2)"),
            E(
                "clusters",
                "[document.querySelectorAll('.bk-table tbody tr').length, document.querySelector('.bk-presets [aria-pressed=true]').textContent]",
            ),
            click(".bk-table tbody tr:nth-child(1) .bk-name"),
            until("!!document.querySelector('#bk-drawer')"),
            E(
                "picked",
                "[document.querySelector('#bk-drawer h2').textContent, document.querySelector('.bk-table tr[data-picked]') !== null]",
            ),
        ],
        init=app(big),
    )
    v = out["by"]
    assert (
        v["first"][0] == 200
        and v["first"][1] == 0  # All leaves the clusters to their tab
        and "more" in v["first"][2]
        and v["buttons"] is True
        and v["more"] == 400
    )
    assert v["sort"][0] == "Name" and v["sort"][1].startswith("Memory ")
    assert v["clusters"] == [6, "Clusters"] and v["picked"][1] is True
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_study_tile_opens_the_list_with_only_that_state_and_an_empty_brain_says_how_to_fill_it(
    tmp_path, url, big, demo
):
    out = run(
        tmp_path,
        go(url),
        [
            READY,
            E(
                "go",
                A(
                    "document.dispatchEvent(new CustomEvent('kf:brain-state', { detail: 'needs_refresh' })); await until(() => document.querySelector('.bk-table tbody tr')); return [...document.querySelectorAll('.bk-table tbody tr')].every((r) => /Needs refresh/.test(r.children[2].textContent));"
                ),
            ),
            E(
                "chip",
                "[...document.querySelectorAll('.bk-row .k-chip:not(.bk-due):not(.k-chip-icon)')].map((b) => b.textContent)",
            ),
            click(".bk-row .k-chip:not(.bk-due):not(.k-chip-icon)"),
            wait(200),
            E(
                "cleared",
                "document.querySelectorAll('.bk-row .k-chip:not(.bk-due):not(.k-chip-icon)').length",
            ),
        ],
        init=app(big),
    )
    assert (
        out["by"]["go"] is True
        and out["by"]["chip"] == ["Needs refresh"]
        and out["by"]["cleared"] == 0
    )
    empty = {
        **demo,
        "pages": [],
        "clusters": [],
        "graph": {"nodes": [], "edges": []},
        "brain": None,
    }
    e = run(
        tmp_path,
        go(url),
        [
            until("!!document.querySelector('#bk-filter')"),
            wait(300),
            E("sub", "document.querySelector('.bk-sub').textContent"),
            click(".k-seg [data-id=list]"),
            E("msg", "document.querySelector('.bk-empty')?.textContent"),
        ],
        init=app(empty),
    )
    assert e["by"]["sub"] == "0 memories in 0 clusters" and "No memories yet" in e["by"]["msg"]


# ---- the phone: a sheet above the tab bar, no ask bar, no zoom pill ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_on_a_phone_the_card_is_a_sheet_above_the_tab_bar_and_there_is_no_ask_bar_or_zoom_pill(
    tmp_path, url, big
):
    out = run(
        tmp_path,
        go(url),
        [
            {"op": "viewport", "w": 390, "h": 844},
            READY,
            wait(400),
            E(
                "chrome",
                "[getComputedStyle(document.querySelector('.ks-dock')).display, getComputedStyle(document.querySelector('.bk-zoom')).display, getComputedStyle(document.querySelector('.bk-legend')).display]",
            ),
            click(PILL),
            until("!!document.querySelector('#bk-drawer')"),
            wait(500),
            E(
                "sheet",
                "(() => { const c = document.querySelector('#bk-drawer').getBoundingClientRect(), t = document.querySelector('.ks-tabs').getBoundingClientRect(); return [Math.round(c.bottom), Math.round(t.top), Math.round(c.left), Math.round(c.right)]; })()",
            ),
            E("scroll", "document.documentElement.scrollWidth <= innerWidth"),
        ],
        init=app(big),
    )
    v = out["by"]
    assert v["chrome"] == ["none", "none", "none"]
    assert (
        v["sheet"][0] <= v["sheet"][1]
        and v["sheet"][2] >= 0
        and v["sheet"][3] <= 390
        and v["scroll"] is True
    )
    assert out["errors"] == []


# ---- the frame time of the map with 2,000 memories (run alone: -m perf) ----


@pytest.mark.perf
@pytest.mark.slow
def test_a_frame_of_two_thousand_memories_takes_a_few_milliseconds(tmp_path, url, demo):
    data = made_up(demo, 2000)
    probe = A(
        f"const e = {SEL}; const ms = []; for (let i = 0; i < 200; i++) {{ e.zoomBy(i % 2 ? 1.04 : 1 / 1.04, 700, 450); e.pan(i % 2 ? 6 : -6, 0); await new Promise((r) => requestAnimationFrame(r)); ms.push(e.stats.ms); }} ms.sort((a, b) => a - b); return [ms[100], ms[190], document.querySelector('.bk-sub').textContent];"
    )
    out = run(tmp_path, go(url), [READY, wait(800), E("ms", probe)], init=app(data))
    med, p95, sub = out["by"]["ms"]
    assert sub == "2,000 memories in 6 clusters"
    assert med < 12 and p95 < 25, (
        med,
        p95,
    )  # software-drawn in a headless browser; measured at about 3 and 7 ms
    assert out["errors"] == []


# ---- accessibility ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("sky", ["night", "day"])
def test_the_brain_page_passes_the_accessibility_helper(tmp_path, url, big, sky):
    rep = check_a11y(
        go(url) if sky == "night" else go(url).replace("?t=", "?sky=day&t="),
        tmp_path,
        ready_js="!!document.querySelector('.brain-host [role=application]')",
        init=app(big),
        setup=A("await sleep(600);"),
    )
    assert rep["problems"] == [], rep["problems"]


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_snapshot_brain_passes_the_accessibility_helper(tmp_path, big):
    rep = check_a11y(
        snap(tmp_path, big),
        tmp_path,
        ready_js="!!document.querySelector('.brain-host [role=application]')",
        setup=A("await sleep(800);"),
    )
    assert rep["problems"] == [], rep["problems"]


# ---- a locked home names no private page ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_a_locked_home_names_no_private_page_on_the_map_the_list_or_in_the_filter(
    tmp_path, url, demo
):
    unlocked = made_up(demo, 120)
    unlocked["pages"][3]["title"] = "Secret diary"
    unlocked["pages"][3]["private"] = True
    locked = json.loads(json.dumps(unlocked))
    locked["pages"] = [
        p for p in locked["pages"] if not p.get("private")
    ]  # what the server sends while the Private switch is off
    locked["brain"]["nodes"]["ids"] = [i for i in locked["brain"]["nodes"]["ids"] if i != "m3"]
    # (the blob's arrays are cut to match by the server; here the page is gone from the pages, which is what the page draws from)
    steps = [
        READY,
        click(".k-seg [data-id=list]"),
        until("!!document.querySelector('.bk-table tbody tr')"),
        E(
            "sub",
            A(
                "setv('#bk-filter', 'secret diary'); await sleep(300); return [document.querySelector('.bk-sub').textContent, [...document.querySelectorAll('.bk-table tbody tr .bk-name')].map((b) => b.textContent), document.querySelector('.bk').textContent.includes('Secret diary')];"
            ),
        ),
    ]
    seen = run(tmp_path, go(url), steps, init=app(unlocked))["by"]["sub"]
    hidden = run(tmp_path, go(url), steps, init=app(locked))["by"]["sub"]
    assert seen[1] == ["Secret diary"] and hidden[1] == [] and hidden[2] is False


# ---- names the older suites import (the sweep rewrites those suites to this page; until then they still import) ----
BRAIN = "!!document.querySelector('.bk-view canvas')"
CTL = SEL


def tab(name: str) -> dict:
    """Go to a place by the sidebar's link."""
    return click(f".ks-side a[href='#{name}']")


def B(text: str, scope: str = "#brain-stage") -> dict:
    """Press the button with these words (a synthetic click)."""
    return {
        "op": "eval",
        "js": f"[...document.querySelectorAll({scope!r} + ' button')].find((b) => b.textContent.trim() === {text!r}).click(); 1",
    }


# ---- the toolbar's private lock and the due chip's scope ----


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_toolbar_has_the_private_lock_and_the_due_chip_says_it_counts_every_cluster(
    tmp_path, url, big
):
    out = run(
        tmp_path,
        go(url),
        [
            READY,
            E(
                "lock",
                "(() => { const b = document.querySelector('.bk-row .k-chip-icon'); const r = b && b.getBoundingClientRect(); return b && [b.getAttribute('aria-label'), b.getAttribute('aria-pressed'), Math.round(r.width), Math.round(r.height)]; })()",
            ),
            E("due", "document.querySelector('.bk-due').textContent"),
            click(".k-seg [data-id=list]"),
            until("!!document.querySelector('.bk-table tbody tr')"),
            E("list_lock", "!!document.querySelector('.bk-row .k-chip-icon')"),
        ],
        init=app(big),
    )
    v = out["by"]
    assert v["lock"][0] in ("Show private items", "Hide private items") and v["lock"][2] >= 40
    assert v["due"] == "21 due now" and v["list_lock"] is True
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_the_phone_tools_wrap_into_two_lines_and_nothing_runs_off_the_edge(tmp_path, url, big):
    """N4 (replaces RS-07's sideways row, which clipped "4 due now" at 375 px): the filter and the lock share the first line,
    the view switch and the due chip the second; every tool sits inside the screen, at 375 px and at 320 px."""
    probe = (
        "(() => { const w = innerWidth, q = (s) => [...document.querySelectorAll(s)].filter((e) => e.offsetParent)"
        ".map((e) => e.getBoundingClientRect()); const all = q('.bk-filter, .bk-row > *'); "
        "return {inside: all.every((r) => r.left >= 0 && r.right <= w), n: all.length, "
        "lines: new Set(all.map((r) => Math.round(r.top / 10))).size, seg: q('.bk-seg')[0].top < q('.bk-due')[0].bottom, "
        "first: q('.bk-filter')[0].top < q('.bk-seg')[0].top}; })()"
    )
    out = run(
        tmp_path,
        go(url),
        [
            {"op": "viewport", "w": 375, "h": 812},
            READY,
            wait(400),
            E("w375", probe),
            {"op": "viewport", "w": 320, "h": 700},
            wait(400),
            E("w320", probe),
        ],
        init=app(big),
    )
    for key in ("w375", "w320"):
        v = out["by"][key]
        assert v["inside"] is True and v["n"] >= 4, (key, v)
        assert v["first"] is True and v["lines"] <= 3, (key, v)
    assert out["by"]["w375"]["lines"] == 2
    assert out["errors"] == []


def test_one_wording_for_a_count_of_everything_due_now():
    """AUD-17: Brain's chip and cards and the paths say "due now"; only Home's plan of the day says "due today"."""
    src = ROOT / "web" / "src" / "dash"
    for f in ("brain/Bar.tsx", "brain/Drawer.tsx", "study/PathDetail.tsx", "study/pathwords.ts"):
        text = (src / f).read_text(encoding="utf-8")
        assert "{n} due in all" not in text and "{n} due today" not in text, f


# ---- S11 leftovers: RS-07 phone chips in the browser, AUD-01 the composer over the tools at 1920x1080 ----

BOX = "(s) => { const e = document.querySelector(s); if (!e || getComputedStyle(e).display === 'none') return null; const r = e.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; }"


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
def test_at_390_the_brain_tools_wrap_into_at_most_three_rows_inside_the_screen(tmp_path, url, big):
    """RS-07, as N4 settled it: the tools wrap (filter and lock, then the view switch and due chip) rather than scroll sideways."""
    out = run(
        tmp_path,
        go(url),
        [
            {"op": "viewport", "w": 390, "h": 844},
            READY,
            wait(500),
            E(
                "row",
                "(() => { const k = [...document.querySelectorAll('.bk-tools .k-chip, .bk-tools .bk-seg, .bk-tools .bk-filter')].map((c) => c.getBoundingClientRect()).filter((r) => r.height > 0); return [k.length, new Set(k.map((r) => Math.round(r.top / 8))).size, Math.min(...k.map((r) => r.left)), Math.max(...k.map((r) => r.right)), document.documentElement.scrollWidth <= innerWidth]; })()",
            ),
        ],
        init=app(big),
    )
    n, rows, left, right, no_scroll = out["by"]["row"]
    assert n >= 3 and rows <= 3 and left >= 0 and right <= 390 and no_scroll, out["by"]["row"]
    assert out["errors"] == []


@pytest.mark.slow
@pytest.mark.xdist_group("browser")
@pytest.mark.parametrize("w, h", [(1920, 1080), (1280, 720)])
def test_the_composer_never_covers_the_brain_tools_on_a_big_screen(tmp_path, url, big, w, h):
    out = run(
        tmp_path,
        go(url),
        [
            {"op": "viewport", "w": w, "h": h},
            READY,
            wait(500),
            E("dock", f"({BOX})('.ks-dock')"),
            E(
                "tools",
                f"['.bk-tools', '.bk-row', '.bk-filter', '.bk-zoom', '.bk-legend'].map(({BOX}))",
            ),
        ],
        init=app(big),
    )
    dock, tools = out["by"]["dock"], out["by"]["tools"]
    assert dock and dock[3] <= h and dock[2] <= w, dock
    for t in tools:
        if t:
            assert t[2] <= dock[0] or t[0] >= dock[2] or t[3] <= dock[1] or t[1] >= dock[3], (
                t,
                dock,
            )
    assert out["errors"] == []
