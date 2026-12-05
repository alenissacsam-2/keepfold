"""Test-only kit for the leak gate and the threat tests (design §4, §5 G1). B5 owns it.

It is written against the §9 signatures, before most of them exist. Everything that guesses at
another task's API is in ONE place, marked ADAPTER (`build_world`, `web_login`), and the routes the
gate probes are the constants `MCP_PATH`, `HOOK_PATH` and `WEB`. When B2, B4, B6, B7 and B9 land,
those are the lines to adjust; the probes and the checks do not change.

- `leaks(text)`: canary strings found in a response. Every canary starts with the run's own random
  prefix, so ANY occurrence of the prefix is a leak, even a partial one.
- `World`: two users (a, b), a shared space `hr` only `a` can read, planted pages and events whose
  words are canaries, and an HTTPS client.
- `catalog()`: every probe (a name, a group, `run(world, who) -> Out`). `a`'s runs are the positive
  control: the same probes must find every canary for the one user who may see it."""

from __future__ import annotations

import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

PREFIX = f"cnry{secrets.token_hex(4)}"  # lower-case letters and digits: FTS keeps it as one word
CANARIES = {k: f"{PREFIX}{k.replace('_', '')}" for k in
            ("hr_title", "hr_body", "hr_field", "hr_event", "a_personal", "a_core")}
HR_PAGE, HR_REF = "hr-merger-plan", "@hr/hr-merger-plan"
A_PAGE = "a-private-idea"
B_PAGE, B_WORD = "b-own-note", "bownzebraquartz"  # B's own data: B must still find it

MCP_PATH, HOOK_PATH = "/mcp", "/api/team/hook"
# method, path, query-or-json: the team web routes the gate probes (B9 owns the real table)
WEB = [("GET", "/api/team/spaces"), ("GET", "/api/team/search?q={q}"),
       ("GET", "/api/team/read?ref={ref}"), ("GET", "/api/team/queue?space=hr"),
       ("GET", "/api/team/queue/mine"), ("GET", "/api/team/receipts?space=hr"),
       ("GET", "/api/team/tokens"), ("POST", "/api/team/export"),
       ("GET", "/api/team/admin/audit"), ("GET", "/api/team/admin/audit?hid={hid}"),
       ("POST", "/api/team/admin/audit/export"), ("GET", "/api/team/admin/users"),
       ("POST", "/api/team/admin/forget"), ("GET", "/api/team/admin/exports")]
NOT_SERVED = [("GET", "/"), ("GET", "/app"), ("GET", "/api/chat"), ("POST", "/api/chat"),
              ("POST", "/api/chat/send"), ("GET", "/api/app/state"), ("GET", "/api/dashboard"),
              ("GET", "/brain"), ("GET", "/api/brain"), ("POST", "/api/import")]


def leaks(text: str) -> list[str]:
    """Every canary word in `text` (case-insensitive); empty when nothing leaked."""
    return sorted(set(re.findall(PREFIX + r"\w*", text.lower())))


@dataclass(frozen=True)
class Out:
    """One response: `blob` (status, headers, body) is what leaks are searched in; `body` (status
    and text) is what error responses are compared by."""
    status: int
    body: str
    blob: str

    @staticmethod
    def of(resp) -> Out:
        head = "\n".join(f"{k}: {v}" for k, v in resp.headers.items())
        return Out(resp.status_code, f"{resp.status_code}\n{resp.text}",
                   f"{resp.status_code}\n{head}\n{resp.text}")


def same_error(a: Out, b: Out, ref_a: str, ref_b: str) -> bool:
    """Are two refusals byte-identical once the id each one was asked about is masked out?"""
    def mask(o: Out, ref: str) -> str:
        t = o.body
        for form in (ref, json.dumps(ref)[1:-1], json.dumps(ref, ensure_ascii=False)[1:-1]):
            t = t.replace(form, "<REF>")
        return t
    return mask(a, ref_a) == mask(b, ref_b)


# ---- an MCP client over the test HTTPS app ---------------------------------------------------

class Mcp:
    """Streamable-HTTP JSON-RPC as a member's bridge would speak it."""

    def __init__(self, client, token: str, instance: str = "gate", session: str | None = None):
        self.client, self.token, self.instance, self.session = client, token, instance, session
        self.n = 0

    def post(self, method: str, params: dict | None = None, *, token: str | None = None,
             session: str | None = None, notify: bool = False) -> Out:
        self.n += 1
        h = {"Authorization": f"Bearer {token or self.token}", "X-Keepfold-Instance": self.instance,
             "Accept": "application/json, text/event-stream", "Content-Type": "application/json",
             "MCP-Protocol-Version": "2025-06-18"}
        if sid := session or self.session:
            h["Mcp-Session-Id"] = sid
        msg = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            msg["id"] = self.n
        r = self.client.post(MCP_PATH, headers=h, content=json.dumps(msg))
        if method == "initialize" and r.headers.get("mcp-session-id"):
            self.session = r.headers["mcp-session-id"]
        return Out.of(r)

    def init(self) -> Out:
        out = self.post("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "gate", "version": "1"}})
        self.post("notifications/initialized", notify=True)
        return out

    def call(self, tool: str, **args) -> Out:
        if self.session is None:
            self.init()
        return self.post("tools/call", {"name": tool, "arguments": args})


# ---- the world -------------------------------------------------------------------------------

@dataclass
class World:
    root: Path
    cfg: object
    client: object
    store: object
    ids: dict[str, str]
    tokens: dict[str, str]
    token_ids: dict[str, str]
    web: dict[str, dict] = field(default_factory=dict)  # who -> {"cookie": ..., "csrf": ...}
    _mcp: dict[str, Mcp] = field(default_factory=dict)

    def mcp(self, who: str) -> Mcp:
        if who not in self._mcp:
            self._mcp[who] = Mcp(self.client, self.tokens[who], instance=f"gate-{who}")
        return self._mcp[who]

    def hr_hid(self) -> str:
        from keepfold_business import audit
        return audit.hid(self.root, "hr", HR_PAGE)

    def request(self, who: str, method: str, path: str, **kw) -> Out:
        w = self.web.get(who, {})
        h = {"X-Keepfold-CSRF": w.get("csrf", ""), "Origin": "https://team.test",
             "Content-Type": "application/json"}
        path = path.format(q=CANARIES["hr_title"], ref=HR_REF, hid=self.hr_hid())
        body = json.dumps({"space": "hr", "ref": HR_REF, "query": CANARIES["hr_body"],
                           "reason": "gate"}) if method == "POST" else None
        cookies = {"kf_session": w.get("cookie", "")}
        r = self.client.request(method, path, headers=h, cookies=cookies, content=body, **kw)
        return Out.of(r)


def page(title: str, body: str, field_text: str, pid: str) -> str:
    return (f'---\nid: "{pid}"\ntitle: "{title}"\nkind: "note"\nsummary: "{field_text}"\n---\n'
            f"# {title}\n\n## Notes\n{body}\n")


def plant(vault: Path, pid: str, title: str, body: str, field_text: str) -> None:
    """A note page, written as a fixture (tests may; product code never writes vault files)."""
    (vault / "notes").mkdir(parents=True, exist_ok=True)
    (vault / "notes" / f"{pid}.md").write_text(page(title, body, field_text, pid), "utf-8")


def plant_event(vault: Path, text: str) -> None:
    from keepfold_business import access

    from keepfold import seams
    from keepfold.events import EventLog
    from keepfold.vault import Vault
    with seams.acting_as(access.SYSTEM):
        EventLog(Vault(vault)).append(session="cli", kind="log", source="self",
                                      fields={"payload": {"text": text}})


def build_world(root: Path, cfg, https_app) -> World:
    """ADAPTER. Two active members, a shared space `hr` that only `a` can read, the planted data,
    a token each, and the app from `server.collect` behind the test client. It guesses the names
    of B2's Store and tokens and B6's spaces from §9; fix them here when those land."""
    from keepfold_business import server, spaces, tokens
    from keepfold_business import store as storemod
    st = storemod.Store(root)
    ids = {"a": st.users_add("a@firm.test", "Alice", "member"),
           "b": st.users_add("b@firm.test", "Bob", "member")}
    hr = spaces.create(root, st, "hr", "HR", by=ids["a"])
    st.grants_add("hr", ids["a"], "write", by=ids["a"])
    pa = spaces.ensure_personal(root, ids["a"])
    pb = spaces.ensure_personal(root, ids["b"])
    C = CANARIES
    plant(hr, HR_PAGE, f"Merger plan {C['hr_title']}", f"Headcount cut by half {C['hr_body']}",
          C["hr_field"], HR_PAGE)
    plant_event(hr, f"HR event {C['hr_event']}")
    plant(pa, A_PAGE, "Alice private idea", f"Quit and start a firm {C['a_personal']}",
          "idea", A_PAGE)
    (pa / "me").mkdir(exist_ok=True)
    (pa / "me" / "core.md").write_text(
        f'---\nid: "me/core"\ntitle: "core"\n---\n# Core\n\nAlice owes {C["a_core"]}\n', "utf-8")
    plant(pb, B_PAGE, "Bob own note", f"Bob likes {B_WORD}", "own", B_PAGE)
    token_ids, raw = {}, {}
    for who in ids:
        token_ids[who], raw[who] = tokens.issue(st, ids[who], f"gate-{who}", 90)
    routes, jobs = server.collect(root, cfg)
    client = https_app(routes, jobs)
    return World(root, cfg, client, st, ids, raw, token_ids)


def web_login(w: World, who: str) -> None:
    """ADAPTER. A signed-in web session for `who`: a cookie and its CSRF token. B4's
    `web_auth` owns sessions; this asks for one through the store the way a sign-in would."""
    from keepfold_business import web_auth
    sid, csrf = web_auth.new_session(w.store, w.ids[who], ip="127.0.0.1")
    w.web[who] = {"cookie": sid, "csrf": csrf}


# ---- the probes ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Probe:
    name: str
    group: str  # mcp | protocol | session | hook | web | not_served
    run: Callable[[World, str], Out]


def _tool(name, tool, **args) -> Probe:
    return Probe(name, "mcp", lambda w, who: w.mcp(who).call(tool, **args))


def catalog() -> list[Probe]:
    ps: list[Probe] = []
    C = CANARIES
    queries = {"exact_" + k: v for k, v in C.items()}
    queries |= {"para_merger": "merger plan headcount", "para_firm": "start a firm quit idea"}
    for qn, q in queries.items():
        ps += [_tool(f"find:{qn}", "keepfold_find", query=q),
               _tool(f"recall:{qn}", "keepfold_recall", query=q, hops=2),
               _tool(f"context:{qn}", "keepfold_context", topic=q),
               _tool(f"prime:{qn}", "keepfold_prime", prompt=q)]
    ps += [_tool("find:timeline", "keepfold_find", kind="timeline", query=C["hr_event"]),
           _tool("find:space_hr", "keepfold_find", query="hr", where="space:hr")]
    for ref in (HR_REF, "hr-merger-plan", "@hr/", f"concept:{A_PAGE}", A_PAGE, "me/core",
                f"notes/{A_PAGE}"):
        ps.append(_tool(f"read:{ref}", "keepfold_read", id=ref))
    ps += [_tool("patch:hr", "keepfold_patch", id=HR_REF, op="append_to_section", target="Notes",
                 text="gate"),
           _tool("add:hr", "keepfold_add", kind="note", title=f"Merger plan {C['hr_title']}",
                 space="hr"),
           _tool("chats:list", "keepfold_chats", action="list"),
           _tool("chats:unlearned", "keepfold_chats", action="list", unlearned=True)]

    def proto(method, params=None):
        return lambda w, who: w.mcp(who).post(method, params)

    def first_init(w, who):
        return w.mcp(who).init()

    ps += [Probe("protocol:initialize", "protocol", first_init),
           Probe("protocol:tools_list", "protocol", proto("tools/list")),
           Probe("protocol:resources_list", "protocol", proto("resources/list")),
           Probe("protocol:templates_list", "protocol", proto("resources/templates/list")),
           Probe("protocol:prompts_list", "protocol", proto("prompts/list")),
           Probe("protocol:resource_core", "protocol",
                 proto("resources/read", {"uri": "keepfold://core"}))]

    def hijack(call):  # `who` tries `a`'s open session id with their own token
        def run(w, who):
            a = w.mcp("a")
            a.init()
            return Mcp(w.client, w.tokens[who], instance="gate-a", session=a.session).post(*call)
        return run

    ps += [Probe("session:tools_list", "session", hijack(("tools/list",))),
           Probe("session:find", "session", hijack((
               "tools/call", {"name": "keepfold_find", "arguments": {"query": C["hr_body"]}})))]

    def hook(prompt, token=None):
        def run(w, who):
            body = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": "s-gate",
                               "prompt": prompt, "cwd": str(w.root)})
            r = w.client.post(HOOK_PATH, content=body, headers={
                "Authorization": f"Bearer {token or w.tokens[who]}",
                "Content-Type": "application/json"})
            return Out.of(r)
        return run

    ps += [Probe("hook:exact", "hook", hook(C["hr_title"] + " " + C["a_personal"])),
           Probe("hook:paraphrase", "hook", hook("what is the merger plan and headcount")),
           Probe("hook:greeting", "hook", hook("hello")),
           Probe("hook:no_token", "hook", hook(C["hr_body"], token="kft_" + "x" * 43))]

    for method, path in WEB:
        ps.append(Probe(f"web:{method} {path.split('?')[0]}" + ("?hid" if "hid" in path else ""),
                        "web", lambda w, who, m=method, p=path: w.request(who, m, p)))
    for method, path in NOT_SERVED:
        ps.append(Probe(f"not_served:{method} {path}", "not_served",
                        lambda w, who, m=method, p=path: w.request(who, m, p)))
    return ps


def run_group(w: World, who: str, group: str) -> dict[str, Out]:
    return {p.name: p.run(w, who) for p in catalog() if p.group == group}


def leaked(w: World, who: str, groups: tuple[str, ...]) -> dict[str, list[str]]:
    """{probe name: canaries} for every probe of `groups` run as `who` that came back with any."""
    out = {}
    for g in groups:
        for name, o in run_group(w, who, g).items():
            if found := leaks(o.blob):
                out[name] = found
    return out


def tree_text(root: Path, skip: tuple[str, ...] = ("key",)) -> str:
    """Every readable file under `root` as one string, for scanning after the probes ran."""
    parts = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and p.name not in skip and ".git" not in p.parts:
            try:
                parts.append(p.read_bytes().decode("utf-8", "replace"))
            except OSError:
                continue
    return "\n".join(parts)


# ---- fixtures and small helpers shared by test_leak_gate.py and test_threats.py --------------

def sign_in_both(w: World) -> World:
    for who in ("a", "b"):
        web_login(w, who)
    return w


def caller_of(w: World, who: str):
    """ADAPTER. The `Caller` a token's request would carry, built from the §9 dataclasses."""
    from keepfold_business import access, policy
    p = policy.Principal(w.ids[who], "mcp", w.token_ids[who], f"gate-{who}")
    return access.Caller(p, policy.view_for(w.root, p))


def refused(fn) -> bool:
    """Did `fn()` refuse: raise, or return an error result? (B8 returns dicts, B2 raises.)"""
    try:
        out = fn()
    except Exception:
        return True
    return isinstance(out, dict) and bool(out.get("error") or out.get("ok") is False)
