"""D1a: the shared `md()` of the new UI (web/src/dash/md.ts), an exact port of dashboard.js
`INLINE`/`inline()`/`md()`. The page tests open the story page `#md` of the committed build under the
app's real CSP in headless Chrome or Edge (a small CDP driver in node) and are skipped without node 22+
or a Chromium browser. One browser run per test.

- table-driven cases (the escaped pipe, the quick chat answer shapes);
- a seeded property test: the OLD md (code sliced out of dashboard.js, run in the same page) against
  the new one, both through one strict DOM normalizer; KEEPFOLD_MD_SEED=<n> replays a run;
- a hostile corpus: only the allowed elements, no `on*` attribute, no href or src;
- speed: a 200 KB note under 200 ms.
"""

# ruff: noqa: E501  (the corpus and the expected DOM strings are data, one case a line)

import json
import os
import random
import shutil
import subprocess
import sys
import time

import pytest
from test_app import (
    _serve,  # noqa: F401
    fakes,  # noqa: F401  (a fixture: nothing real runs)
)
from test_dashboard_js import BROWSER, BROWSER_ENV, ROOT
from test_web_skeleton import welcome_seen

pytestmark = [pytest.mark.usefixtures("home", "fakes"), pytest.mark.slow,
              pytest.mark.xdist_group("browser")]

DRIVER = r"""
const { spawn } = require('child_process');
const fs = require('fs'), path = require('path');
const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const proc = spawn(cfg.browser, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + cfg.profile,
  '--no-first-run', '--no-default-browser-check', '--disable-extensions', '--disable-sync',
  '--disable-background-networking', '--mute-audio', '--window-size=1000,700', 'about:blank'], { stdio: 'ignore' });
const out = { errors: [], csp: [], urls: [] };
const bye = (code) => process.stdout.write(JSON.stringify(out) + '\n', () => { try { proc.kill(); } catch (e) { /* gone */ } process.exit(code); });
setTimeout(() => { out.fatal = 'watchdog: ' + cfg.watchdog + ' s'; bye(3); }, cfg.watchdog * 1000).unref();
(async () => {
  let port = null;
  for (let i = 0; i < 1200 && !port; i++) {
    try { port = fs.readFileSync(path.join(cfg.profile, 'DevToolsActivePort'), 'utf8').split('\n')[0].trim() || null; }
    catch (e) { /* not written yet */ }
    if (!port) await sleep(50);
  }
  if (!port) throw new Error('the browser wrote no DevToolsActivePort in 60 s');
  const list = await (await fetch(`http://127.0.0.1:${port}/json/list`)).json();
  const ws = new WebSocket(list.find((t) => t.type === 'page').webSocketDebuggerUrl);
  await new Promise((r) => ws.addEventListener('open', r));
  let id = 0;
  const waiting = new Map();
  ws.addEventListener('message', (m) => {
    const msg = JSON.parse(m.data);
    if (msg.id && waiting.has(msg.id)) { waiting.get(msg.id)(msg); waiting.delete(msg.id); return; }
    const p = msg.params || {};
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = p.exceptionDetails;
      out.errors.push((d.exception && d.exception.description) || d.text);
    } else if (msg.method === 'Runtime.consoleAPICalled' && (p.type === 'error' || p.type === 'warning')) {
      out.errors.push('console.' + p.type + ' ' + p.args.map((a) => a.value || a.description).join(' '));
    } else if (msg.method === 'Log.entryAdded' && p.entry.level === 'error') {
      out.errors.push('log ' + p.entry.source + ': ' + p.entry.text);
    } else if (msg.method === 'Network.requestWillBeSent') out.urls.push(p.request.url);
  });
  const send = (method, params) => new Promise((r) => { const i = ++id; waiting.set(i, r); ws.send(JSON.stringify({ id: i, method, params: params || {} })); });
  const ev = async (expression) => {
    const r = (await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })).result;
    if (r.exceptionDetails) throw new Error((r.exceptionDetails.exception || {}).description || r.exceptionDetails.text);
    return r.result.value;
  };
  for (const d of ['Runtime', 'Log', 'Page', 'Network']) await send(d + '.enable');
  await send('Page.addScriptToEvaluateOnNewDocument', { source:
    "window.__csp = []; document.addEventListener('securitypolicyviolation', (e) => window.__csp.push(e.violatedDirective + ' ' + e.blockedURI));" });
  await send('Page.navigate', { url: cfg.url });
  for (let i = 0; i < 200 && !(await ev('!!window.__mdStory')); i++) await sleep(50);
  if (!(await ev('!!window.__mdStory'))) throw new Error('the story page never exposed window.__mdStory');
  await ev('window.__vars = ' + JSON.stringify(cfg.vars));
  if (cfg.pre) await ev(cfg.pre);
  out.result = await ev(cfg.script);
  out.csp = await ev('window.__csp');
  out.global = await ev("typeof window.__mdStory");
  bye(0);
})().catch((e) => { out.fatal = String((e && e.stack) || e); bye(2); });
"""  # noqa: E501  (JavaScript)

# the pages the story page resolves: a, b-c, "x y" (web/src/dash/MdStory.tsx)
PAGES = {"a": "Alpha", "b-c": "B C", "x y": "Spaced"}


@pytest.fixture
def live(root_committed, request):
    (root_committed / ".keepfold").mkdir(exist_ok=True)
    welcome_seen(request)
    srv, app = _serve(root_committed)
    yield app
    srv.shutdown()
    srv.server_close()


def _old_md_js() -> str:
    """The old renderer, sliced out of dashboard.js as test_a_table_cell_keeps_its_escaped_pipe
    slices `cells`, with the helpers it needs; `window.__old(src)` gives its DocumentFragment."""
    js = (ROOT / "src/keepfold/assets/dashboard.js").read_text(encoding="utf-8")

    def cut(start: str, end: str) -> str:
        a = js.index(start)
        return js[a:js.index(end, a)]

    el = cut("  function el(tag, cls, text) {", "  function svgEl(")
    button = cut("  function button(cls, text, onClick, label) {", "  const isDay")
    body = cut("  let selfId = null;", "  let BACK = null;")
    pages = ",".join(f"[{json.dumps(k)},{{title:{json.dumps(v)}}}]" for k, v in PAGES.items())
    return (f"window.__old = (() => {{ const PAGES = new Map([{pages}]); const openReader = () => {{}};\n"
            f"{el}\n{button}\n{body}\nreturn (src) => md(src); }})();")


def _run(tmp_path, live, script: str, vars=None, *, pre: str | None = None, watchdog: int = 150) -> dict:
    node = shutil.which("node")
    if node is None or BROWSER is None:
        pytest.skip("needs node and a Chromium browser (Chrome or Edge)")
    major = subprocess.run([node, "--version"], capture_output=True, text=True).stdout
    if int((major.strip().lstrip("v").split(".") or ["0"])[0] or 0) < 22:
        pytest.skip("needs node 22 or newer (a global WebSocket)")
    run = tmp_path / f"run-{len(list(tmp_path.glob('run-*')))}"
    run.mkdir()
    (run / "driver.cjs").write_text(DRIVER, encoding="utf-8")
    (run / "cfg.json").write_text(json.dumps({
        "browser": BROWSER, "profile": str(run / "profile"), "watchdog": watchdog,
        "url": f"http://127.0.0.1:{live.port}/manage?t={live.token}#md",
        "script": script, "pre": pre, "vars": vars}), encoding="utf-8")
    r = subprocess.run([node, str(run / "driver.cjs"), str(run / "cfg.json")], capture_output=True,
                       text=True, encoding="utf-8", env=BROWSER_ENV, timeout=watchdog + 60)
    crashed_on_exit = sys.platform == "win32" and "UV_HANDLE_CLOSING" in (r.stderr or "")
    assert r.returncode == 0 or crashed_on_exit, r.stderr or r.stdout[-2000:]
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert "fatal" not in out, out["fatal"]
    assert out["errors"] == [] and out["csp"] == [], (out["errors"], out["csp"])
    assert all(u.startswith(f"http://127.0.0.1:{live.port}/") for u in out["urls"]), out["urls"]
    return out["result"]


# ---- 1. table-driven cases ----

def _tag(t, *kids, **attrs):
    a = "".join(f" {k}={json.dumps(v)}" for k, v in sorted(attrs.items()))
    return f"<{t}{a}>{''.join(kids)}</{t}>"


def _s(text):
    return json.dumps(text, ensure_ascii=False)


WL = _tag("button", _s("Alpha"), **{"class": "wl", "type": "button"})
CASES = [
    # the escaped pipe (test_dashboard_js.py :1331): `a\|b` in a cell is one cell holding `a|b`
    ("| `log assessment\\|result\\|solved` | Records results |\n|---|---|\n| x | y \\| z |",
     _tag("div", _tag("table", _tag("thead", _tag("tr", _tag("th", _tag("code", _s("log assessment|result|solved"))),
                                                 _tag("th", _s("Records results")))),
                      _tag("tbody", _tag("tr", _tag("td", _s("x")), _tag("td", _s("y | z"))))),
          **{"class": "md-table"})),
    ("|a|b|\n|-|-|", _tag("div", _tag("table", _tag("thead", _tag("tr", _tag("th", _s("a")), _tag("th", _s("b")))),
                                      _tag("tbody")), **{"class": "md-table"})),
    # the quick chat answer (X6): task list, wikilink buttons, links and images dropped
    ("- [ ] todo\n- [x] done **bold** [[a]]\n  more",
     _tag("ul", _tag("li", _s("☐ todo")),
          _tag("li", _s("☑ done "), _tag("strong", _s("bold")), _s(" "), WL, _s(" more")))),
    ("1. one\n2) two\n   - nested", _tag("ol", _tag("li", _s("one")), _tag("li", _s("two"))) +
     _tag("ul", _tag("li", _s("nested"), style="margin-left: 16px;"))),
    ("See [the docs](https://evil.example/x) and ![pic](http://evil.example/p.png) now",
     _tag("p", _s("See the docs and  now"))),
    ("[[a|the alpha]] [[b-c]] [[nope]] [[nope|shown]] [[a#sec]]",
     _tag("p", _tag("button", _s("the alpha"), **{"class": "wl", "type": "button"}), _s(" "),
          _tag("button", _s("B C"), **{"class": "wl", "type": "button"}), _s(" "),
          _tag("span", _s("nope"), **{"class": "wl-missing"}), _s(" "),
          _tag("span", _s("shown"), **{"class": "wl-missing"}), _s(" "), WL)),
    ("# One\n###### Six\n####### seven",
     _tag("h4", _s("One"), **{"class": "md-h1"}) + _tag("h6", _s("Six"), **{"class": "md-h6"})
     + _tag("p", _s("####### seven"))),
    ("a\n\n---\n* * *\nb\n```py\n<b>x</b>\n```", _tag("p", _s("a")) + "<hr></hr><hr></hr>" + _tag("p", _s("b"))
     + _tag("pre", _tag("code", _s("<b>x</b>")))),
    ("> quote\n> more\n\ntext `a<b>` _it_ __st__ *em*",
     _tag("blockquote", _tag("p", _s("quote more"))) + _tag("p", _s("text "), _tag("code", _s("a<b>")), _s(" "),
                                                            _tag("em", _s("it")), _s(" "), _tag("strong", _s("st")),
                                                            _s(" "), _tag("em", _s("em")))),
    ("<script>alert(1)</script> &amp; <img src=x onerror=alert(1)>",
     _tag("p", _s("<script>alert(1)</script> &amp; <img src=x onerror=alert(1)>"))),
]


def test_the_cases_render_as_the_old_md_did(tmp_path, live):
    got = _run(tmp_path, live, "window.__vars.map((c) => window.__mdStory.render(c))", [c for c, _ in CASES])
    for (src, want), have in zip(CASES, got, strict=True):
        assert have == want, (src, have)


def test_a_resolved_wikilink_is_a_button_that_opens_the_page(tmp_path, live):
    got = _run(tmp_path, live, "window.__vars.map((c) => window.__mdStory.click(c))",
               ["[[a]]", "[[b-c|alias]]", "[[nope]]", "[[ x y ]]", "no link"])
    assert got == [["a"], ["b-c"], [], ["x y"], []]


# ---- 2. old against new, a seeded grammar ----

INLINES = ["word", "two words", "snake_case_name", "2*3*4", "**bold**", "__bold__", "*em*", "_em_", "`code`",
           "``a`b``", "`", "``", "*", "**", "_", "__", "[", "]", "(", ")", "[[a]]", "[[b-c|alias]]", "[[nope]]",
           "[[nope|shown]]", "[[a#sec|x]]", "[[a|]]", "[[x y]]", "[[ a ]]", "[[]]", "[[a", "[l](u)", "[](u)", "[l]()",
           "![a](b)", "![](b)", "![a](b", "<script>x</script>", "<img src=x onerror=y>", "&amp;", "&lt;b&gt;",
           "&#60;", "\\|", "\\*", "**un*bal", "*a **b** c*", "**a *b* c**", "_a_b_", "__a__b", "x__y__z", "#",
           "javascript:alert(1)", "[x](javascript:alert(1))", "[a](b)(c)", "[[a]]]", "`[[a]]`", "**[[a]]**",
           "é", "അ", "हिन्दी", "\t", "<", ">", "&"]


def _inline(rng, n=None):
    parts = [rng.choice(INLINES) for _ in range(n or rng.randint(1, 6))]
    return "".join(p + rng.choice([" ", " ", "", "  "]) for p in parts).rstrip() if rng.random() < .9 else " ".join(parts)


def _block(rng):
    k = rng.randrange(14)
    if k == 0:
        return "\n".join(_inline(rng) for _ in range(rng.randint(1, 3)))
    if k == 1:
        return "#" * rng.randint(1, 7) + rng.choice([" ", " ", "  ", ""]) + _inline(rng) + rng.choice(["", " ##", "#", " #"])
    if k == 2:
        return rng.choice(["---", "* * *", "___", "- - -", "-- -", "**", "***", "  ***  ", "----------", "_ _"])
    if k == 3:
        fence = rng.choice(["```", "~~~", "````", "```py", "  ```"])
        body = [_inline(rng) for _ in range(rng.randint(0, 3))]
        return "\n".join([fence, *body, *([] if rng.random() < .15 else [fence.strip()[:3]])])
    if k in (4, 5):
        d = rng.choice([1, 1, 2, 3, 5, 12, 19, 20, 21, 25])
        marks = rng.choice([">" * d, "> " * d, ">" * d + " "])
        return "\n".join(marks + _inline(rng) for _ in range(rng.randint(1, 3))) + rng.choice(["", "\nlazy"])
    if k in (6, 7):
        cols = rng.randint(1, 4)
        sep = rng.choice(["|" + "---|" * cols, "---|" * cols, "| :-: |" + " --- |" * (cols - 1), "|-|", "| - |",
                          "|:--|--:|", "|  |", "| a |", "---"])
        row = lambda: rng.choice(["|", ""]) + "|".join(_inline(rng, 2) for _ in range(rng.randint(1, cols + 1))) + rng.choice(["|", ""])  # noqa: E731
        return "\n".join(["|" + "|".join(_inline(rng, 2) for _ in range(cols)) + "|", sep,
                          *[row() for _ in range(rng.randint(0, 3))]])
    if k in (8, 9, 10):
        out = []
        for _ in range(rng.randint(1, 5)):
            bullet = rng.choice(["-", "*", "+", "1.", "2)", "10."])
            task = rng.choice(["", "", "[ ] ", "[x] ", "[X] ", "[y] ", "[ ]"])
            out.append(rng.choice(["", "", " ", "  ", "    ", "\t", "      ", "   "]) + bullet + " " + task + _inline(rng))
            if rng.random() < .25:
                out.append(rng.choice(["  ", "    ", "\t"]) + _inline(rng))
        return "\n".join(out)
    if k == 11:
        return rng.choice(["", " ", "\n", "  \n  "])
    if k == 12:
        return _inline(rng, 1)
    return rng.choice(["*", "-", "- ", "1.", "# ", ">", "> ", "|", "| |", "```", "~~~", "[[", "---|---"])


def corpus(seed: int, n: int) -> list[str]:
    rng = random.Random(seed)
    cases = []
    for _ in range(n):
        doc = rng.choice(["\n", "\n\n", "\n", "\r\n"]).join(_block(rng) for _ in range(rng.randint(1, 7)))
        cases.append(doc)
    return cases


COMPARE = r"""
(() => {
  const S = window.__mdStory;
  const run = (f, src) => { try { return f(src); } catch (e) { return 'THROW ' + e.name; } };
  const bad = [];
  window.__vars.cases.forEach((src, i) => {
    const old = run((s) => S.norm(window.__old(s)), src), now = run((s) => S.render(s), src);
    if (old !== now && bad.length < 5) bad.push({ i, src, old, now });
  });
  return { n: window.__vars.cases.length, bad };
})()
"""


def test_the_port_equals_the_old_md_on_a_seeded_grammar(tmp_path, live):
    seed = int(os.environ.get("KEEPFOLD_MD_SEED") or random.SystemRandom().randrange(2**31))
    cases = corpus(seed, 3000)
    print(f"md property test: seed={seed}, {len(cases)} cases (KEEPFOLD_MD_SEED={seed} replays it)")
    got = _run(tmp_path, live, COMPARE, {"cases": cases}, pre=_old_md_js())
    assert got["n"] == len(cases) >= 2000
    if got["bad"]:
        first = got["bad"][0]
        pytest.fail(f"seed={seed}: the port differs from the old md on case {first['i']} "
                    f"({len(got['bad'])} shown)\ninput {first['src']!r}\nold  {first['old']}\nnew  {first['now']}")


def test_the_grammar_is_deterministic_and_reaches_the_hard_shapes():
    a = corpus(7, 3000)
    assert a == corpus(7, 3000) and a != corpus(8, 3000)
    text = "\n".join(a)
    for needle in ("```", "~~~", "\\|", "[[b-c|alias]]", "![a](b)", "<script>", "&amp;", "[x] ", ">>>>>>>>>>>>>>>>>>>>>>>>>",
                   "\r\n", "###### ", "####### ", "|---|"):
        assert needle in text, needle
    assert sum("> > > > > > > > > > > > > > > > > > > > >" in c for c in a) > 0  # 21 and 25 deep, spaced


# ---- 3. hostile input ----

ALLOWED_TAGS = {"p", "h4", "h5", "h6", "pre", "code", "hr", "blockquote", "table", "thead", "tbody", "tr",
                "th", "td", "ul", "ol", "li", "strong", "em", "div", "span", "button"}
HOSTILE = [
    "<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "<a href=\"javascript:alert(1)\">x</a>",
    "[x](javascript:alert(1))", "[x](data:text/html;base64,PHNjcmlwdD4=)", "![x](y)", "![x](javascript:alert(1))",
    "![](data:image/svg+xml,<svg onload=alert(1)>)", "[[a|<img src=x onerror=alert(1)>]]",
    "<iframe src=//evil.example></iframe>", "<svg onload=alert(1)><script>x</script></svg>",
    "| <b onclick=x>h</b> |\n|---|\n| <a href=javascript:x>c</a> |", "- <img src=x onerror=y>\n  [l](javascript:x)",
    "# <script>x</script> [l](u) ![i](u)", "```\n<script>x</script>\n```", "`<img src=x onerror=y>`",
    "> " * 25 + "deep", ">" * 25 + "deep", "\n".join(">" * d + " x" for d in range(1, 30)),
    "a" * 10_000, "`" * 10_000, "`a" * 5_000, "*" * 10_000, "_" * 10_000, "[" * 10_000, "[[" * 5_000,
    "![" * 5_000, "**a " * 2_500, "[a](" * 3_000, "- " * 5_000, "> " * 5_000, "|" * 10_000,
    "|a" * 5_000 + "\n" + "|-" * 5_000, "# " + "#" * 10_000, "```\n" + "x" * 10_000, "1. " * 3_000,
    "[[a]]" * 2_000, "&amp;&lt;&#60;" * 1_000, "\n" * 10_000, "\r" * 5_000,
]
AUDIT = r"""
window.__vars.map((src) => {
  const S = window.__mdStory, t0 = performance.now(), a = S.audit(src);
  return { tags: a.tags, attrs: a.attrs, ms: performance.now() - t0, q: S.render(src).split('<blockquote').length - 1 };
})
"""


def test_hostile_input_makes_only_the_allowed_elements(tmp_path, live):
    got = _run(tmp_path, live, AUDIT, HOSTILE)
    for src, r in zip(HOSTILE, got, strict=True):
        assert set(r["tags"]) <= ALLOWED_TAGS, (src[:80], r["tags"])
        assert set(r["attrs"]) <= {"class", "type", "style"}, (src[:80], r["attrs"])  # no on*, href, src
        assert not any(a.startswith("on") or a in ("href", "src", "srcset", "action", "formaction", "xlink:href")
                       for a in r["attrs"])
        assert not {"script", "img", "a", "iframe", "svg", "style", "h1", "h2", "h3"} & set(r["tags"])
        assert r["ms"] < 1500, (src[:40], r["ms"])  # a regex blow-up
    deep = got[HOSTILE.index(">" * 25 + "deep")]
    assert deep["q"] == 21  # depth 0 to 20 are quotes; the 22nd level on is a text paragraph


def test_hostile_text_stays_text(tmp_path, live):
    srcs = ["<script>alert(1)</script>", "<img src=x onerror=alert(1)>", "[x](javascript:alert(1))", "![x](y)",
            "[[a|<b>hi</b>]]"]
    got = _run(tmp_path, live, "window.__vars.map((c) => window.__mdStory.render(c))", srcs)
    assert got[0] == _tag("p", _s("<script>alert(1)</script>"))
    assert got[1] == _tag("p", _s("<img src=x onerror=alert(1)>"))
    assert got[2] == _tag("p", _s("x)"))  # the label stays, the address goes; old bug ported: `[^)]*` ends at the first `)`, so one stray `)` shows
    assert got[3] == _tag("p")  # an image gives nothing
    assert got[4] == _tag("p", _tag("button", _s("<b>hi</b>"), **{"class": "wl", "type": "button"}))


# ---- 4. speed ----

def _big_note(size=200_000) -> str:
    rng = random.Random(1)
    parts, n = [], 0
    while n < size:
        d = _block(rng) + "\n"
        parts.append(d)
        n += len(d)
    return "\n".join(parts)[:size]


def test_a_200_kb_note_renders_in_under_200_ms(tmp_path, live):
    note = _big_note()
    assert len(note) == 200_000
    t = time.time()
    got = _run(tmp_path, live, "(() => { const S = window.__mdStory; S.time('warm up **x**');"
                               " const r = [S.time(window.__vars.note), S.time(window.__vars.note)];"
                               " return r; })()", {"note": note})
    print(f"md speed: {got} (run took {time.time() - t:.1f} s)")
    assert min(r["elements"] for r in got) > 1000  # it really made a page
    assert min(r["ms"] for r in got) < 200, got
