"""The team pages' code (B9) under node, with a small stub DOM (the approach of the core's
tests/test_app_js.py): the real index.html ids, a scripted fetch, team.js and admin.js loaded as the
page loads them. Covers: the nav shows Admin only to admins, the join code shows once, page text and
titles render as text (an `<img onerror>` stays literal), the two-click confirm, the typed-STOP kill
switch, the license banner, and that no business JS has an HTML sink. Skipped without node."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import keepfold_business
import pytest

ASSETS = Path(keepfold_business.__file__).parent / "assets"
TEAM = ASSETS / "team"
SINKS = re.compile(
    r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|DOMParser|"
    r"createContextualFragment|\beval\(|new Function"
)
EVIL = '<img src=x onerror="alert(1)">'

HARNESS = r"""
const fs = require('fs'), vm = require('vm');
const [teamPath, adminPath, htmlPath, dataPath] = process.argv.slice(2);
const DATA = JSON.parse(fs.readFileSync(dataPath, 'utf8'));
const errors = [], sinks = [], fetched = [], assigned = [], clipboard = [], timers = [], docL = {}, winL = {};
process.on('unhandledRejection', (e) => errors.push(String(e && e.stack || e)));
process.on('uncaughtException', (e) => errors.push(String(e && e.stack || e)));
Object.defineProperty(globalThis, 'navigator', { configurable: true, value: { clipboard: { writeText: async (t) => { clipboard.push(t); } } } });

class Node {
  constructor() { this.childNodes = []; this.parentNode = null; }
  get textContent() { return this.childNodes.map((c) => c.textContent).join(''); }
  set textContent(v) { this.replaceChildren(String(v)); }
  append(...ns) {
    for (let n of ns) {
      if (!(n instanceof Node)) n = new Text(String(n));
      if (n.parentNode) n.parentNode.childNodes.splice(n.parentNode.childNodes.indexOf(n), 1);
      n.parentNode = this;
      this.childNodes.push(n);
    }
  }
  replaceChildren(...ns) { for (const c of this.childNodes) c.parentNode = null; this.childNodes = []; this.append(...ns); }
  remove() { if (this.parentNode) { this.parentNode.childNodes.splice(this.parentNode.childNodes.indexOf(this), 1); this.parentNode = null; } }
}
class Text extends Node {
  constructor(data) { super(); this.data = data; }
  get textContent() { return this.data; }
  set textContent(v) { this.data = String(v); }
}
class Element extends Node {
  constructor(tag) { super(); this.tagName = tag.toUpperCase(); this.attributes = {}; this.listeners = {}; this.hidden = false;
    if (['INPUT', 'TEXTAREA', 'SELECT'].includes(this.tagName)) this.value = ''; }
  get id() { return this.attributes.id || ''; }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  getAttribute(k) { return k in this.attributes ? this.attributes[k] : null; }
  removeAttribute(k) { delete this.attributes[k]; }
  addEventListener(t, fn) { (this.listeners[t] = this.listeners[t] || []).push(fn); }
  fire(t, ev) { for (const fn of this.listeners[t] || []) fn({ preventDefault() {}, target: this, ...ev }); }
  focus() { document.activeElement = this; }
  click() { this.fire('click'); }
  *walk() { for (const c of this.childNodes) if (c instanceof Element) { yield c; yield* c.walk(); } }
  matches(s) { return s.startsWith('.') ? (this.attributes.class || '').split(/\s+/).includes(s.slice(1)) : this.tagName === s.toUpperCase(); }
  querySelectorAll(sel) { return [...this.walk()].filter((e) => e.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}
for (const k of ['innerHTML', 'outerHTML']) {
  Object.defineProperty(Element.prototype, k, { get() { sinks.push('get ' + k); return ''; }, set() { sinks.push('set ' + k); } });
}
Element.prototype.insertAdjacentHTML = function () { sinks.push('insertAdjacentHTML'); };

const body = new Element('body');
const html = fs.readFileSync(htmlPath, 'utf8');
for (const m of html.matchAll(/<(\w+)([^>]*?)\sid="([^"]+)"([^>]*)>/g)) {
  const e = new Element(m[1]);
  e.setAttribute('id', m[3]);
  e.hidden = /\shidden\b/.test(m[2] + m[4]);
  body.append(e);
}
globalThis.setTimeout = (fn, ms) => { timers.push({ fn, ms, live: true }); return timers.length - 1; };
globalThis.clearTimeout = (i) => { if (timers[i]) timers[i].live = false; };
Object.assign(globalThis, {
  window: globalThis, location: { hash: '', origin: 'https://team.test', assign: (p) => assigned.push(p) },
  addEventListener: (t, fn) => (winL[t] = winL[t] || []).push(fn),
  document: {
    body, activeElement: null,
    addEventListener: (t, fn) => (docL[t] = docL[t] || []).push(fn),
    getElementById: (id) => [...body.walk()].find((e) => e.id === id) || null,
    createElement: (t) => new Element(t),
    querySelectorAll: (s) => body.querySelectorAll(s),
  },
  fetch: async (path, opts) => {
    const o = opts || {}, method = o.method || 'GET';
    fetched.push({ method, path, body: o.body ? JSON.parse(o.body) : null, headers: o.headers || {} });
    const hit = DATA.routes[method + ' ' + path] || DATA.routes[method + ' ' + path.split('?')[0]];
    const status = hit ? (hit.status || 200) : 404;
    return { status, ok: status < 400, json: async () => (hit ? JSON.parse(JSON.stringify(hit.data)) : {}), blob: async () => ({}) };
  },
});

const tick = async () => { for (let i = 0; i < 40; i++) await new Promise((r) => setImmediate(r)); };
const $ = (id) => document.getElementById(id);
const all = (sel, root) => (root || body).querySelectorAll(sel);
const byText = (sel, text, root) => all(sel, root).find((e) => e.textContent === text);
const names = (id) => all('button', $(id)).map((b) => b.textContent.replace(/\d+$/, ''));
const navButtons = () => all('button').filter((b) => b.getAttribute('data-s') !== null);  // the stub's ids are flat
const nav = async (label) => {
  const b = navButtons().find((x) => x.textContent.replace(/\d+$/, '') === label);
  if (!b) throw new Error('no nav button ' + label);
  b.click(); await tick();
};
const posts = () => fetched.filter((f) => f.method === 'POST');
const out = {};

async function member() {
  out.hidden = { admin: $('side-admin').hidden, navAdmin: $('nav-admin').hidden };
  out.nav = names('nav-you');
  out.adminButtons = names('nav-admin');
  out.current = navButtons().filter((b) => b.getAttribute('aria-current') === 'page').map((b) => b.textContent);
  out.title = $('title').textContent;
  out.focus = document.activeElement && document.activeElement.id;
  out.badge = $('queue-badge').textContent;
  out.banner = [$('banner').textContent, $('banner').hidden];
  out.who = $('who').textContent;
  // the queue: a proposal's fields are text, never markup
  await nav('Queue');
  out.queueRows = all('.brow', $('body')).map((r) => r.textContent);
  out.imgs = all('img').length;
  // Reject asks twice: the first click only changes the label (and reverts after 5 s)
  const row = () => all('.brow', $('body'))[0];
  const rej = byText('button', 'Reject', row());
  rej.click(); await tick();
  out.reject1 = [rej.textContent, posts().length];
  timers.filter((t) => t.live && t.ms === 5000).forEach((t) => t.fn());
  out.reverted = rej.textContent;
  rej.click(); await tick(); rej.click(); await tick();
  out.reject2 = posts().filter((p) => p.path === '/api/team/queue/reject').map((p) => p.body);
  out.rowsAfterReject = all('.brow', $('body')).length;
  // Edit in place, then Approve: only what changed is sent; Undo appears
  const ap = all('.brow', $('body'))[0];
  byText('button', 'Edit', ap).click(); await tick();
  const title = all('input', ap)[0];
  title.value = 'Edited title';
  byText('button', 'Approve', ap).click(); await tick();
  out.approve = posts().filter((p) => p.path === '/api/team/queue/approve').map((p) => p.body);
  out.approved = [ap.textContent.includes('Approved'), !!byText('button', 'Undo', ap), $('queue-badge').hidden];
  byText('button', 'Undo', ap).click(); await tick();
  out.undo = posts().filter((p) => p.path === '/api/team/queue/undo').map((p) => p.body);
  // search and read: titles, snippets and page text are set as text
  await nav('Search');
  all('input', $('body'))[0].value = 'plan';
  all('form', $('body'))[0].fire('submit'); await tick();
  out.hit = all('.brow', $('body')).map((r) => r.textContent);
  byText('button', '<b>bold</b> title', $('body')).click(); await tick();
  const text = all('.pagetext', $('body'))[0];
  out.page = [text.textContent, all('img').length, all('b').length];
  // tokens: the join code is shown once, with its line and a Copy button
  await nav('Apps and tokens');
  byText('button', 'Create token', $('body')).click(); await tick();
  out.created = posts().filter((p) => p.path === '/api/team/tokens').map((p) => p.body);
  out.code = [$('joincode').textContent, all('p', $('body')).some((p) => p.textContent === 'Shown once. On your computer run: keepfold business join')];
  byText('button', 'Copy', $('body')).click(); await tick();
  out.clipboard = clipboard.slice();
  await nav('Spaces');
  await nav('Apps and tokens');
  out.codeAgain = $('joincode');
  // Revoke: two clicks
  const rv = byText('button', 'Revoke', $('body'));
  const before = posts().length;
  rv.click(); await tick();
  out.revoke1 = [rv.textContent, posts().length === before];
  rv.click(); await tick();
  out.revoke2 = posts().slice(before).map((p) => [p.path, p.body]);
  out.csrf = [...new Set(posts().map((p) => p.headers['X-Keepfold-CSRF']))];
  out.ctype = [...new Set(posts().map((p) => p.headers['Content-Type']))];
  $('signout').click(); await tick();
  out.signout = [posts().some((p) => p.path === '/auth/logout'), assigned.slice(-1)[0]];
}

async function admin() {
  out.hidden = { admin: $('side-admin').hidden, navAdmin: $('nav-admin').hidden };
  out.adminButtons = names('nav-admin');
  // People: Remove stays disabled until the person's email is typed
  await nav('People');
  const dee = all('tr', $('body')).find((r) => r.textContent.includes('d@x.test'));
  const remove = byText('button', 'Remove', dee), typed = all('input', dee)[0];
  out.remove = [remove.disabled];
  typed.value = 'wrong@x.test'; typed.fire('input');
  out.remove.push(remove.disabled);
  typed.value = 'D@X.test'; typed.fire('input');
  out.remove.push(remove.disabled);
  remove.click(); await tick();
  out.removed = posts().filter((p) => p.path === '/api/team/admin/users/remove').map((p) => p.body);
  // a new sign-in link for an active person asks twice, then shows the link once with Copy
  const bea = all('tr', $('body')).find((r) => r.textContent.includes('b@x.test'));
  const nl = byText('button', 'New sign-in link', bea);
  const n0 = posts().length;
  nl.click(); await tick();
  out.link1 = [nl.textContent, posts().length === n0];
  nl.click(); await tick();
  out.link2 = posts().filter((p) => p.path === '/api/team/admin/users/link').map((p) => p.body);
  out.link = [$('signinlink') && $('signinlink').textContent, all('p', $('body')).some((p) => p.textContent === 'Send this link to them. Works once, for 72 hours.')];
  byText('button', 'Copy', $('body')).click(); await tick();
  out.linkClip = clipboard.slice();
  out.linkButtons = Object.fromEntries(all('tr', $('body')).slice(1).map((r) => [r.childNodes[1].textContent, all('button', r).map((b) => b.textContent)]));
  // adding a person shows their link
  const inputs = all('input', $('body'));
  inputs[0].value = 'new@x.test';
  byText('button', 'Add person', $('body')).click(); await tick();
  out.added = [posts().filter((p) => p.path === '/api/team/admin/users').map((p) => p.body.email), $('signinlink') && $('signinlink').textContent];
  await nav('Spaces and access');
  await nav('People');
  out.linkAgain = $('signinlink');
  // the kill switch: only the exact word arms the button
  await nav('Tokens and kill switch');
  const stop = byText('button', 'Stop every AI app now', $('body')), word = all('input', $('body'))[0];
  out.stop = [stop.disabled];
  word.value = 'stop'; word.fire('input'); out.stop.push(stop.disabled);
  word.value = 'STOP'; word.fire('input'); out.stop.push(stop.disabled);
  stop.click(); await tick();
  out.kill = [posts().filter((p) => p.path === '/api/team/admin/kill').map((p) => p.body), assigned.slice(-1)[0]];
  out.tokens = all('tr', $('body')).map((r) => r.textContent);
  // audit: Verify chain reports the result in the status line
  await nav('Audit');
  out.auditRows = all('tr', $('body')).length;
  byText('button', 'Verify chain', $('body')).click(); await tick();
  out.verify = $('msg').textContent;
  // forget: two clicks, then the receipt counts
  await nav('Forget');
  const f = all('input', $('body'));
  f[0].value = '@hr/page'; all('select', $('body'))[0].value = 'legal';
  const fg = byText('button', 'Forget everywhere', $('body'));
  fg.click(); await tick();
  const n = posts().length;
  fg.click(); await tick();
  out.forget = [posts().length - n, posts().slice(-1)[0].body, all('.brow', $('body')).map((r) => r.textContent)];
  await nav('Settings');
  out.settings = all('.brow', $('body')).map((r) => r.textContent);
}

(async () => {
  try {
    vm.runInThisContext(fs.readFileSync(teamPath, 'utf8'), { filename: teamPath });
    vm.runInThisContext(fs.readFileSync(adminPath, 'utf8'), { filename: adminPath });
    for (const fn of docL.DOMContentLoaded || []) fn();
    await tick();
    if (DATA.scenario === 'member') await member();
    else if (DATA.scenario === 'admin') await admin();
    else out.banner = [$('banner').textContent, $('banner').hidden, $('banner').getAttribute('class')];
  } catch (e) { errors.push(String(e && e.stack || e)); }
  out.errors = errors;
  out.sinks = sinks;
  process.stdout.write(JSON.stringify(out) + '\n', () => process.exit(0));
})();
"""  # noqa: E501  (JavaScript)

LICENSE = {
    "mode": "evaluation",
    "firm": "",
    "seats": 5,
    "used": 3,
    "days_left": 12,
    "until": "2026-12-18",
}


def route(data, status=200):
    return {"data": data, "status": status}


def routes(role="member", license_=None, **extra):
    r = {
        "GET /auth/session": route({"csrf": "csrf-token", "role": role, "user_id": "u-1"}),
        "GET /api/team/me": route(
            {
                "id": "u-1",
                "name": "Alice",
                "email": "a@x.test",
                "role": role,
                "license": license_ or LICENSE,
            }
        ),
        "GET /api/team/spaces": route({"spaces": [{"id": "hr", "name": "HR", "perm": "steward"}]}),
        "POST /auth/logout": route({"ok": True}),
    }
    return {**r, **{k: route(v) for k, v in extra.items()}}


def run(tmp_path, scenario, rts):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed")
    data = tmp_path / "data.json"
    data.write_text(json.dumps({"scenario": scenario, "routes": rts}), encoding="utf-8")
    harness = tmp_path / "harness.cjs"
    harness.write_text(HARNESS, encoding="utf-8")
    r = subprocess.run(
        [
            node,
            str(harness),
            str(TEAM / "team.js"),
            str(TEAM / "admin.js"),
            str(TEAM / "index.html"),
            str(data),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["errors"] == [] and out["sinks"] == [], out
    return out


def test_no_business_js_has_an_html_sink():
    files = sorted(ASSETS.rglob("*.js"))
    assert {f.name for f in files} >= {"team.js", "admin.js", "login.js"}
    for f in files:
        assert not SINKS.findall(f.read_text("utf-8")), f.name
    html = (TEAM / "index.html").read_text("utf-8")
    assert "<script>" not in html and " style=" not in html and "onclick" not in html


def test_member_pages(tmp_path):
    item = lambda qid, title: {
        "id": qid,
        "space": "hr",
        "tool": "keepfold_add",
        "who": "Bob / claude-ai",  # noqa: E731
        "ts": "",
        "looks_like": [],
        "args": {"kind": "note", "title": title, "fields": {"summary": "s"}},
    }
    rts = routes(
        **{
            "GET /api/team/queue": {"items": [item("Q1", EVIL), item("Q2", "Second")]},
            "GET /api/team/queue/mine": {"items": []},
            "GET /api/team/search": {
                "results": [
                    {
                        "id": "@hr/p1",
                        "space": "hr",
                        "kind": "note",
                        "title": "<b>bold</b> title",
                        "snippet": f"snip {EVIL}",
                    }
                ]
            },
            "GET /api/team/read": {
                "id": "@hr/p1",
                "title": "<b>bold</b> title",
                "space": "hr",
                "text": f"Line {EVIL}\nsecond",
            },
            "GET /api/team/tokens": {
                "tokens": [
                    {
                        "id": "t-1",
                        "label": "laptop",
                        "created_at": "2026-12-01T00:00:00Z",
                        "expires_at": "2027-03-01T00:00:00Z",
                        "last_used_at": None,
                        "revoked_at": None,
                        "state": "live",
                    }
                ]
            },
        }
    )
    for k, v in {
        "POST /api/team/tokens": {"id": "t-2", "code": "kft_SECRETCODE"},
        "POST /api/team/tokens/revoke": {"ok": True},
        "POST /api/team/queue/reject": {"ok": True, "id": "Q1"},
        "POST /api/team/queue/approve": {"ok": True, "id": "Q2"},
        "POST /api/team/queue/undo": {"ok": True, "id": "Q2"},
    }.items():
        rts[k] = route(v)
    o = run(tmp_path, "member", rts)
    # Admin appears only for admins; the member's nav is the You group, in order
    assert o["hidden"] == {"admin": True, "navAdmin": True} and o["adminButtons"] == []
    assert o["nav"] == [
        "Spaces",
        "Search",
        "My proposals",
        "Queue",
        "Receipts",
        "Apps and tokens",
        "My export",
    ]
    assert (o["current"], o["title"], o["focus"]) == (["Spaces"], "Spaces", "title")
    assert o["badge"] == "2" and o["who"] == "Alice, member"
    assert o["banner"] == ["Evaluation: 12 days left, 3 of 5 people", False]
    # a proposal's text is shown as text: the <img onerror> title stays literal
    assert any("title: " + EVIL in r for r in o["queueRows"]) and o["imgs"] == 0
    # Reject: the first click only asks, and the ask lapses after 5 s; two clicks reject
    assert o["reject1"] == ["Confirm reject", 0] and o["reverted"] == "Reject"
    assert o["reject2"] == [{"space": "hr", "id": "Q1"}] and o["rowsAfterReject"] == 1
    assert o["approve"] == [{"space": "hr", "id": "Q2", "edits": {"title": "Edited title"}}]
    assert o["approved"] == [True, True, True] and o["undo"] == [{"space": "hr", "id": "Q2"}]
    # search results, the read view and page text: literal text, no elements
    assert any("<b>bold</b> title" in r and EVIL in r for r in o["hit"])
    assert o["page"] == [f"Line {EVIL}\nsecond", 0, 0]
    # the join code: once, with its line; a Copy button; gone on the next visit
    assert o["created"] == [{"label": "laptop", "days": 90}]
    assert o["code"] == ["kft_SECRETCODE", True] and o["clipboard"] == ["kft_SECRETCODE"]
    assert o["codeAgain"] is None
    assert o["revoke1"] == ["Confirm revoke", True] and o["revoke2"] == [
        ["/api/team/tokens/revoke", {"id": "t-1"}]
    ]
    # every state-changing request is JSON with the CSRF token from /auth/session
    assert o["csrf"] == ["csrf-token"] and o["ctype"] == ["application/json"]
    assert o["signout"] == [True, "/login"]


def test_admin_pages(tmp_path):
    user = lambda i, name, email, status: {
        "id": i,
        "name": name,
        "email": email,
        "role": "member",  # noqa: E731
        "status": status,
        "created_at": "2026-12-01",
        "tokens": 0,
        "link": status != "disabled",
    }
    rts = routes(
        "admin",
        **{
            "GET /api/team/queue/mine": {"items": []},
            "GET /api/team/admin/users": {
                "roles": ["admin", "member", "viewer"],
                "users": [
                    user("u-1", "Alice", "a@x.test", "active"),
                    user("u-2", "Dee", "d@x.test", "disabled"),
                    user("u-6", "Bea", "b@x.test", "active"),
                    user("u-3", "Ivy", "i@x.test", "invited"),
                    user("u-4", "Sso", "s@x.test", "invited") | {"link": False},
                ],
            },
            "GET /api/team/admin/tokens": {
                "killed": False,
                "tokens": [
                    {
                        "id": "t-1",
                        "who": EVIL,
                        "label": "laptop",
                        "last_used_at": None,
                        "state": "live",
                    }
                ],
            },
            "GET /api/team/admin/audit": {
                "rows": [
                    {
                        "ts": "2026-12-01T00:00:00Z",
                        "action": "kill.on",
                        "actor": "u-1",
                        "via": "web",
                        "space": None,
                        "ids": ["abcd1234abcd1234"],
                        "result": "ok",
                        "meta": {},
                    }
                ]
            },
            "GET /api/team/admin/audit/verify": {"ok": True, "records": 7, "broken": None},
            "GET /api/team/admin/settings": {
                "tls": {"mode": "generated", "fingerprint": "AB:CD"},
                "disk": {"state": "on", "method": "BitLocker"},
                "zero_egress": True,
                "oidc": [],
            },
        },
    )
    for k, v in {
        "POST /api/team/admin/users/remove": {"ok": True},
        "POST /api/team/admin/users/link": {"ok": True, "link": "/auth/invite#CODE1"},
        "POST /api/team/admin/users": {"ok": True, "id": "u-5", "link": "/auth/invite#CODE2"},
        "POST /api/team/admin/kill": {"ok": True, "killed": True},
        "POST /api/team/admin/forget": {
            "ok": True,
            "vaults": ["hr"],
            "removed": {"notes": 1},
            "left": ["Backups"],
        },
    }.items():
        rts[k] = route(v)
    o = run(tmp_path, "admin", rts)
    assert o["hidden"] == {"admin": False, "navAdmin": False}
    assert o["adminButtons"] == [
        "People",
        "Spaces and access",
        "Tokens and kill switch",
        "Audit",
        "Exports",
        "Forget",
        "License",
        "Settings",
        "Status",
    ]
    assert o["remove"] == [True, True, False]  # armed only by the person's own email
    assert o["removed"] == [{"id": "u-2", "email": "D@X.test"}]
    assert o["link1"] == ["Confirm reset", True] and o["link2"] == [{"id": "u-6"}]
    assert o["link"] == ["https://team.test/auth/invite#CODE1", True]
    assert o["linkClip"] == ["https://team.test/auth/invite#CODE1"]
    # not for yourself (u-1) or a disabled person; none for one the provider signs in ("link": false)
    assert o["linkButtons"]["a@x.test"] == [] and o["linkButtons"]["s@x.test"] == ["Disable"]
    assert o["linkButtons"]["i@x.test"] == ["Disable", "New sign-in link"]
    assert o["linkButtons"]["b@x.test"] == ["Disable", "New sign-in link"]
    assert o["linkButtons"]["d@x.test"] == ["Enable", "Remove"]
    assert o["added"] == [["new@x.test"], "https://team.test/auth/invite#CODE2"]
    assert o["linkAgain"] is None
    assert o["stop"] == [True, True, False]  # armed only by the exact word STOP
    assert o["kill"] == [[{"confirm": "STOP"}], "/login"]  # then the page shows the login
    assert any(EVIL in t for t in o["tokens"])  # a person's name is text too
    assert o["verify"] == "Chain OK: 7 records." and o["auditRows"] == 2
    assert o["forget"][0] == 1 and o["forget"][1] == {"ref": "@hr/page", "reason": "legal"}
    assert any("notes: 1" in r for r in o["forget"][2])
    assert any("BitLocker" in r for r in o["settings"]) and any("AB:CD" in r for r in o["settings"])


@pytest.mark.parametrize(
    "lic, text, hidden, cls",
    [
        (LICENSE, "Evaluation: 12 days left, 3 of 5 people", False, "readonly"),
        (
            {
                "mode": "licensed",
                "firm": "Acme",
                "seats": 25,
                "used": 3,
                "days_left": 90,
                "until": "2027-03-05",
            },
            "",
            True,
            "readonly",
        ),
        (
            {
                "mode": "licensed",
                "firm": "Acme",
                "seats": 25,
                "used": 3,
                "days_left": 9,
                "until": "2026-12-15",
            },
            "Licensed to Acme until 2026-12-15",
            False,
            "readonly",
        ),
        (
            {"mode": "expired", "firm": "", "seats": 5, "used": 3, "days_left": 0, "until": None},
            "License expired: pages are read-only; exports still work",
            False,
            "readonly expired",
        ),
    ],
)
def test_the_license_banner(tmp_path, lic, text, hidden, cls):
    o = run(tmp_path, "banner", routes(license_=lic))
    assert o["banner"] == [text, hidden, cls]
