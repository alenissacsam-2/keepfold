"""Home: the live dashboard, the Private switch's reads, its layout, facts, date, the 90-second
check and quick capture.

Pure moves out of `App` (server.py): the methods keep their bodies; `App` inherits this
mixin and its get/post tables still bind `self.<name>`."""

from __future__ import annotations

import hashlib
import json
import re
import sys
import threading
import time
from datetime import UTC, date, datetime
from urllib.parse import urlsplit

from keepfold import ai_apps, backup, xray
from keepfold import home as home_mod
from keepfold.app import status
from keepfold.app.routes._common import CAPTURE_MAX, RECALL_MAX, URL_ONLY, NotFound
from keepfold.app.routes.host import AppHost
from keepfold.levels import APP_CLIENT
from keepfold.secret_rules import log_where

# the kinds "Link it" writes to
LINKABLE = frozenset({"note", "concept", "project", "decision", "resource"})
MESHES_KEPT = 4
_meshes: dict[str, bytes] = {}  # ref -> the mesh's JSON, newest last
_by_object: dict[int, tuple[list, str]] = {}  # id(mesh) -> (mesh, ref): one hash per layout
_meshes_lock = threading.Lock()


def _lean(brain: dict | None) -> dict | None:
    """The brain blob with its mesh (about 720 KB, the same until the lobes change) swapped for a
    `mesh_ref` the page fetches once from `/api/home/mesh`, so a home and a delta stay small."""
    mesh = (brain or {}).get("mesh")
    if not mesh:
        return brain
    with _meshes_lock:
        kept = _by_object.get(id(mesh))
        if kept is None or kept[0] is not mesh:
            data = json.dumps(mesh, separators=(",", ":")).encode()
            ref = hashlib.sha1(data).hexdigest()[:16]
            _meshes.pop(ref, None)
            _meshes[ref] = data
            for old in list(_meshes)[:-MESHES_KEPT]:
                del _meshes[old]
            _by_object.clear()  # the objects of dropped meshes must not be kept alive
            _by_object[id(mesh)] = (mesh, ref)
            kept = _by_object[id(mesh)]
    return {**{k: v for k, v in brain.items() if k != "mesh"}, "mesh_ref": kept[1]}


def lean_home(home: dict) -> dict:
    """`home` (a whole home or a delta) with its brain blob's mesh by reference."""
    if "brain" not in home:
        return home
    brain = home["brain"]
    if isinstance(brain, dict) and "blob" in brain and "nodes" not in brain:  # a delta's brain
        return {**home, "brain": {**brain, "blob": _lean(brain["blob"])}}
    return {**home, "brain": _lean(brain)}


def _settle_missing() -> ValueError:
    return ValueError("That test or plan is not in your notes folder.")


def _has_assessment(vault, what: str, day: str) -> bool:
    """True when an assessment page of this name (case ignored) is already dated `day`."""
    return any(
        str(n.fields.get("date") or "")[:10] == day
        and str(n.fields.get("title") or "").casefold() == what.casefold()
        for n in vault.iter_notes("assessment")
    )


def _settle_kind(vault, sid: str) -> str:
    """ "assessment", "track" or "loop" for page `sid`; a missing or private one is never named."""
    from keepfold.vault import is_private

    kind = next(
        (k for k in ("assessment", "track", "loop") if vault.path_for(k, sid).is_file()), None
    )
    if kind is None or is_private(vault.read(kind, sid)):
        raise _settle_missing()
    return kind


def _settle_ref(kind: str, sid: str) -> str:
    from keepfold.vault import Vault

    return f"{Vault.KIND_DIRS[kind]}/{sid}"


def _capturable(text: str) -> str:
    """`text` without its <private> parts; a ValueError when nothing is left to save."""
    from keepfold import chats

    clean = chats.drop_private(text).strip()
    if not clean.replace(chats.PRIVATE, "").strip():
        raise ValueError("Nothing to save: a <private> part is never saved.")
    return clean


def _recall_hit(idx, page_id: str, n: dict, path, origin) -> dict:
    """One `?` hit of the capture box: note text through `plain`, the origin in Keepfold's words."""
    from keepfold.render import plain
    from keepfold.review import CONTRA_ORIGIN
    from keepfold.tools.read import page_day

    text = str(n["fields"].get("summary") or "") or re.sub(
        r"^#[^\n]*\n", "", str(n["body"]).lstrip()
    )
    word = CONTRA_ORIGIN.get(origin(page_id), "imported")
    return {
        "id": page_id,
        "title": plain(str(n["title"]), 120) or page_id,
        "excerpt": plain(text, 140),
        "day": page_day(idx, page_id, n, path),
        "origin": "imported" if word == CONTRA_ORIGIN["chat"] else word,
    }


class HomeRoutes(AppHost):
    def _home(self):
        from keepfold.home import HomeCache
        from keepfold.vault import Vault

        root = self.need_root()
        lock, homes = self.homes
        with lock:
            if root not in homes:
                homes.clear()  # one vault at a time
                homes[root] = HomeCache(Vault(root))
            return homes[root]

    # ---- the Private switch: private items only after Windows Hello, open while in use ----
    @property
    def private_unlocked(self) -> bool:
        return time.monotonic() < self.private_until

    def _private(self, query: dict) -> bool | None:
        """True: the page asks for private items and may have them. None: it asks while the
        switch is locked (it expired, or Windows locked), so it relocks. An open switch that
        is asked for is in use, so it renews."""
        if (query.get("private") or [""])[0] != "1":
            return False
        return True if self.renew_private() else None

    def warm_home(self) -> None:
        try:
            self._home().get(False)
        except Exception as e:  # noqa: BLE001  (the page's own read reports a real problem)
            print(f"keepfold app: the home warm-up failed: {log_where(e)}", file=sys.stderr)

    def home(self, query: dict) -> dict:
        """The live home (keepfold.home): the dashboard's data plus feed, next_up and exams.
        Builds and keeps the brain layout (`.keepfold/brain-layout.json`) and the last brain it
        drew (`.keepfold/brain-blob.json`) with its build's memo (`.keepfold/brain-memo.json`),
        all view caches. A page
        that must relock gets the public home with `relock`."""
        private = self._private(query)
        home = home_mod.blob(self._vault(), self._home(), private=private is True)
        home = {
            **home,
            **self._connected(home),
            "reads": self._reads({p["id"] for p in home["pages"]}),
        }
        home = lean_home(self._home().slim(home))
        # Home's one quiet line, with the command to run; absent once a backup exists
        if backup.unsaved(self.need_root()):
            home["no_backup"] = "keepfold backup" if backup.encrypted() else "keepfold backup setup"
        return home if private is not None else {**home, "relock": True}

    def home_mesh(self, ref: str) -> bytes:
        """The mesh `ref` named in a home, as JSON: the same bytes every time."""
        with _meshes_lock:
            data = _meshes.get(ref)
        if data is None:
            raise NotFound
        return data

    def _reads(self, shown: set[str]) -> list[dict]:
        """Pages an AI app read in the last 90 s (xray.recent_reads), only ones in `shown`
        (the ids of this response's pages), so a locked Private switch never names a
        private id. Live only, never in the export."""
        got = xray.recent_reads(self._vault(), datetime.now(UTC))
        return [r for r in got if r["id"] in shown]

    # ---- UX-E: Home's pinned layout and its Get started board (config.yaml `app:`) ----
    def _home_prefs(self, home: dict) -> dict:
        """`home.prefs` (the keys the snapshot holds too) and, while Get started shows,
        `connected`: an AI app is connected, as Setup's Connect step reads it."""
        from keepfold.vault import Vault

        out = home_mod.prefs(Vault(self.need_root()))
        return {**out, **self._connected({**home, **out})}

    def _connected(self, home: dict) -> dict:
        from keepfold.app import desktop

        a = desktop._app_cfg()
        if home.get("get_started") and a.get("first_run_hidden") is not True:
            entry = self.entry()
            return {
                "connected": any(
                    t["connected"]
                    for t in status.kept(
                        ("targets", json.dumps(entry, sort_keys=True)),
                        lambda: ai_apps.describe(entry),
                    )
                )
            }
        return {}

    def home_layout(self, body: dict) -> dict:
        """Pin layout (`order`: Home's groups in order, null to unpin) and Get started's Hide
        (`first_run_hidden`: true), kept in config.yaml's `app:` as app.notify is."""
        from keepfold import dashboard
        from keepfold.app import desktop

        if not body or set(body) - {"order", "first_run_hidden"}:
            raise ValueError("send order or first_run_hidden")
        order = body.get("order")
        if (
            "order" in body
            and order is not None
            and dashboard.home_layout({"app": {"home_layout": order}}) is None
        ):
            raise ValueError(f"order must list {', '.join(dashboard.HOME_GROUPS)}, each once")
        if "first_run_hidden" in body and body["first_run_hidden"] is not True:
            raise ValueError("first_run_hidden can only be true")

        def merge(a: dict) -> dict:
            a = {**a, **({"first_run_hidden": True} if "first_run_hidden" in body else {})}
            if "order" in body:
                a = {k: v for k, v in a.items() if k != "home_layout"}
                if order is not None:
                    a["home_layout"] = list(order)
            return a

        desktop._merge_app(merge)
        return self._home_prefs({})

    # ---- Settings, About you: the picks, the goal lines and the playbook gallery ----
    GET = {"/api/about": "about", "/api/then": "then_view"}
    POST = {
        "/api/about/picks": "about_picks",
        "/api/about/goal": "about_goal",
        "/api/about/edition": "about_edition",
    }

    @staticmethod
    def _goals(v) -> list[dict]:
        from keepfold import claims

        return [
            {"id": r["id"], "text": claims.bare(r["text"])}
            for r in claims.rows(v)
            if r["page"] == "goals" and r["section"].lower() == "now" and r["status"] == "live"
        ]

    def about(self) -> dict:
        from keepfold import flags, gaps, intent, starters
        from keepfold.app.routes.playbooks import templates
        from keepfold.events import EventLog
        from keepfold.planner.energy import series
        from keepfold.vault import Vault

        v = Vault(self.need_root())
        today = self._today()
        picks = intent.load(v)
        ticks = intent.playbook_ticks(picks)
        return {
            "picks": picks,
            "edition": flags.edition(),
            "goals": self._goals(v),
            "max_chars": intent.MAX_CHARS,
            "playbooks": [
                {"id": i, "title": t, "summary": s, "ticked": i in ticks}
                for i, (t, s, _) in templates().items()
            ],
            "how": self._how(),
            "starters": starters.listing(v),
            "gaps": gaps.gaps(v, EventLog(v).iter_events(), today),
            "mood": series(v, today),
            "today": today,
        }

    def then_view(self, query: dict) -> dict:
        """About you's "Then and now" (?day=YYYY-MM-DD): `keepfold.then.then`, a read-only fold
        of the pages and the log; private pages are never in it."""
        from keepfold import then
        from keepfold.vault import Vault, VaultError

        try:
            return then.then(Vault(self.need_root()), (query.get("day") or [""])[0])
        except VaultError as e:  # a bad or future day: a 400 with the sentence, not a 500
            raise ValueError(str(e)) from e

    def about_edition(self, body: dict) -> dict:
        """Change the edition (Settings): config.yaml only. Notes and events are never touched,
        so switching back brings every screen back as it was."""
        from keepfold import flags

        if not isinstance(body, dict) or set(body) != {"edition"}:
            raise ValueError("send edition only.")
        return {"edition": flags.set_edition(body["edition"])}

    def about_picks(self, body: dict) -> dict:
        """Change the picks: only `.keepfold/intent.json`, through keepfold.vault."""
        from keepfold import intent
        from keepfold.vault import Vault

        if not isinstance(body, dict) or set(body) != {"picks"}:
            raise ValueError("send picks only.")
        picks = intent.check(body["picks"])
        intent.save(Vault(self.need_root()), picks)
        return {"picks": picks}

    def about_goal(self, body: dict) -> dict:
        """Add, reword or retire a `## Now` goal line of me/goals.md: user-confirmed, through
        keepfold_patch's own code path (append_to_section, revise, retire)."""
        from keepfold import intent
        from keepfold.vault import Vault

        op, cid, text = body.get("op"), body.get("id"), body.get("text", "")
        if op not in ("add", "revise", "retire") or not isinstance(text, str):
            raise ValueError("op must be add, revise or retire.")
        text = " ".join(text.split()).removeprefix("- ")
        if op != "retire" and not text:
            raise ValueError("Write the goal first.")
        if len(text) > intent.MAX_CHARS:
            raise ValueError(f"Keep each goal to {intent.MAX_CHARS} characters.")
        if op != "add" and cid not in {g["id"] for g in self._goals(Vault(self.need_root()))}:
            raise ValueError("That goal is not in your list.")
        args = {
            "add": {"op": "append_to_section", "target": "Now", "text": text},
            "revise": {"op": "revise", "target": cid, "text": text},
            "retire": {"op": "retire", "target": cid},
        }[op]

        def write(core) -> dict:
            if op == "add":
                core._ensure_section("goals", "Now")
            out = core._call(
                "keepfold_patch",
                core.keepfold_patch,
                {"id": "me/goals", "user_confirmed": True, **args},
            )
            if "error" in out:
                raise ValueError(out.get("message") or out["error"])
            return out

        self._with_core(write, "About you in the Keepfold app")
        return {"goals": self._goals(Vault(self.need_root()))}

    def home_fact(self, body: dict) -> dict:
        """Get started's one line about you, saved as a `//fact:` typed in a chat is (tags:
        me/profile under Background, the owner's own words)."""
        from keepfold import tags
        from keepfold.vault import Vault

        text = body.get("text")
        text = " ".join(text.split()) if isinstance(text, str) else ""
        if not text:
            raise ValueError("Write one line about you first.")
        if len(text) > tags.MAX_CHARS:
            raise ValueError(f"Keep it to {tags.MAX_CHARS} characters.")
        root, refused = self.need_root(), []
        with self.reviewing:
            saved = tags.apply_in(Vault(root), [("fact", text, self._today())], refused=refused)
        if refused:
            raise ValueError(refused[0])
        return {"saved": saved}

    def home_version(self) -> dict:
        """The home's version, the Private switch, a prepared update and the recent `reads`
        (the page's 3 s poll; a read changes no version, so it rides here; public pages only)."""
        r = self.update_ready
        return {
            "reads": self._reads(self._home().pages_seen()),
            "v": self._home().version(),
            "private": self.private_unlocked,
            "update": r and {"version": r["version"], "mode": r["mode"]},
            "indexing": status.facts.indexing(self.root),  # a big first embedding: {done, total}
        }

    def home_delta(self, query: dict) -> dict:
        """Changes since `since`; a page that must relock gets the public home whole, so no
        private item stays on it."""
        private = self._private(query)
        cache = self._home()
        if private is None:
            return lean_home(cache.slim({**cache.get(False), "full": True, "relock": True}))
        return lean_home(cache.slim(cache.delta((query.get("since") or [None])[0], private)))

    def home_page(self, query: dict) -> dict:
        """One page's text for the reader, which the live home leaves out of its rows (home_pages):
        {id, body, back} (`back`: the line of each linking page that names this one). A page the
        home does not show, a private one included, is a 404."""
        got = self._home().page((query.get("id") or [""])[0])
        if got is None:
            raise NotFound
        return got

    def home_find(self, body: dict) -> dict:
        """The pages a word search finds in their text, which the live home does not carry:
        {hits: [{id, snippet}]}, best first. The words are not kept or logged."""
        q = body.get("q")
        if not isinstance(q, str) or len(q) > CAPTURE_MAX:
            raise ValueError("Type something first.")
        return {"hits": self._home().seek(q.strip())}

    def home_site(self, query: dict) -> dict:
        """One website of the brain's stem, read from the browsing store (never the vault's
        Markdown). A private site while the switch is locked is a 404, as if it did not exist."""
        got = self._home().site((query.get("site") or [""])[0], self._private(query) is True)
        if got is None:
            raise NotFound
        return got

    # ---- the 90-second check on Home: self-graded, recorded through keepfold_grade ----
    COLD_ANSWERS = {
        "forgot": ("wrong", None, "Forgot"),
        "shaky": ("correct", 2, "Shaky"),
        "knew": ("correct", 4, "Knew it"),
    }

    def cold_check(self) -> dict:
        """Up to 3 cloud-visible concepts due today or tomorrow, most overdue first, with each
        page's one-line summary (home.cold_check). Never a private concept."""
        from datetime import UTC, datetime

        from keepfold import home

        return {"items": home.cold_check(self._vault(), datetime.now(UTC))}

    def _ambient_call(self, root, tool: str, kwargs: dict, summary: str) -> dict:
        """`tool(kwargs)` through the shared core as the owner's own click: an `app_clicks`
        Keepfold, the app as client (server-set, as grader.client always is), model "self", in a
        session closed at once so it is committed and `keepfold undo` takes it back. Call with
        `self.reviewing` held. A refusal is a ValueError with the core's own message."""
        from keepfold.tools.keepfold import Keepfold
        from keepfold.vault import Vault

        if self.core is None or self.core[0] != root:
            core = Keepfold(Vault(root))
            core.app_clicks = True  # every write here is the user's own click
            self.core = (root, core)
        core = self.core[1]
        client = core.sessions.client
        core.sessions.client = APP_CLIENT
        try:
            core.session = core.sessions.start("ambient", None, "self")
            core._reset()
            out = core._call(tool, getattr(core, tool), kwargs)
        finally:
            core.sessions.client = client
            if core.sessions.current is not None:
                core.sessions.close(summary=summary)
        if "error" in out:
            raise ValueError(out.get("message") or out["error"])
        return out

    def cold_answer(self, body: dict) -> dict:
        """One answer: a closed-book recall item graded by the user (wrong; right at confidence
        2; right at confidence 4), written by keepfold_grade's own code path as the Review's clicks
        are (`_click`: an `app_clicks` Keepfold, a session closed at once so it is committed and
        `keepfold undo` takes it back), with the app as client and model "self". A concept the
        check would not offer now (unknown, private, not due) is a 404."""
        cid, answer = body.get("id"), body.get("answer")
        if answer not in self.COLD_ANSWERS:
            raise ValueError("answer must be forgot, shaky or knew.")
        if not isinstance(cid, str) or cid not in self._cold_offer():
            raise NotFound
        verdict, confidence, said = self.COLD_ANSWERS[answer]
        kwargs = {
            "concept": cid,
            "question": "90-second check: recall what you know, then reveal.",
            "item_type": "recall",
            "learner_answer": said,
            "verdict": verdict,
            **({"confidence": confidence} if confidence else {}),
        }
        root = self.need_root()
        with self.reviewing:
            self._ambient_call(
                root, "keepfold_grade", kwargs, "90-second check in the Keepfold app"
            )
        return {"recorded": True}

    def _cold_offer(self) -> list[str]:
        """The concepts the 90-second check would offer now."""
        from datetime import UTC, datetime

        from keepfold import home, planner
        from keepfold.catalog import Catalog
        from keepfold.events import local_day

        v = self._vault()
        day = local_day(datetime.now(UTC))
        catalog = Catalog.load(v)
        states = planner.current_states(v, day, catalog)[0]
        return home.cold_due(states, catalog, planner.hidden(v, catalog), day)

    DATE_KINDS = ("exam", "deadline")

    def _date_fields(self, body: dict) -> tuple[str, date, str]:
        """(name, day, kind) of an Add a date body; a ValueError says what to fix."""
        what, when, kind = body.get("what"), body.get("when"), body.get("kind", "exam")
        what = what.strip() if isinstance(what, str) else ""
        if not what:
            raise ValueError("Give it a name, such as DSA exam.")
        if len(what) > 120:
            raise ValueError("Keep the name to 120 characters.")
        try:
            day = date.fromisoformat(when) if isinstance(when, str) else None
        except ValueError:
            day = None
        if day is None:
            raise ValueError("Pick a date.")
        if day.isoformat() < self._today():
            raise ValueError("That date has passed. Pick today or a later day.")
        if kind not in self.DATE_KINDS:
            raise ValueError("kind must be exam or deadline.")
        return what, day, kind

    def home_date(self, body: dict) -> dict:
        """Home's Add a date: an exam or deadline as an assessment page {title, date,
        kind, outcome: pending}, written by keepfold_add's own code path as an AI app's add is (an
        `app_clicks` Keepfold, the app as client, a session closed at once so `keepfold undo` takes
        it back), so the planner, Next up, Chat and the snapshot see it. Refused: a name empty
        or over 120 characters, a date that is not real or before today, another kind, and the
        same name on the same day (an assessment page already has it)."""
        from keepfold.vault import Vault

        what, day, kind = self._date_fields(body)
        root = self.need_root()
        with self.reviewing:
            if _has_assessment(Vault(root), what, day.isoformat()):
                raise ValueError("That is on your board already.")
            # force: another day's page of the same name (last term's DSA exam) is no copy
            kwargs = {
                "kind": "assessment",
                "title": what,
                "force": True,
                "fields": {"date": day.isoformat(), "kind": kind, "outcome": "pending"},
            }
            out = self._ambient_call(
                root, "keepfold_add", kwargs, "Added a date in the Keepfold app"
            )
        return {"id": out["id"], "title": what, "date": day.isoformat(), "kind": kind}

    SETTLE_OUTCOMES = ("taken", "pass", "fail", "unknown")

    def home_settle(self, body: dict) -> dict:
        """Home's Needs a date or a result rows (dashboard `unsettled`): one action on a test
        or a plan, written by the core's own calls as home_date is (an `app_clicks` Keepfold,
        the app as client, a session closed at once so `keepfold undo` takes it back).
        Body {id, and one of outcome | date | plan | task}: `outcome` taken|pass|fail|unknown logs
        an assessment_result; `date` YYYY-MM-DD sets a test's date (a past day too) or a plan's
        deadline (today or later); `plan` "done" ends a plan; `task` "done" closes an open loop.
        Refused: an unknown or private id, the wrong kind for the action, a bad outcome or date,
        and more than one action."""
        from keepfold.vault import ID_RE, Vault

        acts = [k for k in ("outcome", "date", "plan", "task") if k in body]
        if set(body) - {"id", "outcome", "date", "plan", "task"} or len(acts) != 1:
            raise ValueError("Send the id and one of outcome, date, plan or task.")
        act, value, sid = acts[0], body[acts[0]], body.get("id")
        if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
            raise _settle_missing()
        root = self.need_root()
        with self.reviewing:
            kind = _settle_kind(Vault(root), sid)
            build = {
                "outcome": self._settle_outcome,
                "date": self._settle_date,
                "plan": self._settle_plan,
                "task": self._settle_task,
            }
            tool, kwargs = build[act](kind, sid, value)
            self._ambient_call(root, tool, kwargs, "Settled a test or plan in the Keepfold app")
        return {"id": sid, "kind": kind, act: value}

    @staticmethod
    def _settle_outcome(kind: str, sid: str, value) -> tuple[str, dict]:
        if kind != "assessment":
            raise ValueError("Only a test takes a result.")
        if value not in HomeRoutes.SETTLE_OUTCOMES:
            raise ValueError("outcome must be taken, pass, fail or unknown.")
        payload = {"assessment": sid, "outcome": value}
        return "keepfold_log", {"kind": "assessment_result", "payload": payload}

    def _settle_date(self, kind: str, sid: str, value) -> tuple[str, dict]:
        try:
            day = (
                date.fromisoformat(value)
                if isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)
                else None
            )
        except ValueError:
            day = None
        if day is None:
            raise ValueError("Pick a date.")
        if kind == "loop":
            raise ValueError("A task has no date to set here.")
        if kind == "track" and day.isoformat() < self._today():
            raise ValueError("That date has passed. Pick today or a later day.")
        field = "date" if kind == "assessment" else "deadline"
        ref = _settle_ref(kind, sid)
        return "keepfold_patch", {
            "id": ref,
            "op": "set_field",
            "text": day.isoformat(),
            "target": field,
        }

    @staticmethod
    def _settle_plan(kind: str, sid: str, value) -> tuple[str, dict]:
        if kind != "track":
            raise ValueError("Only a plan can be marked done.")
        if value != "done":
            raise ValueError("plan must be done.")
        ref = _settle_ref(kind, sid)
        return "keepfold_patch", {"id": ref, "op": "set_field", "target": "status", "text": "done"}

    @staticmethod
    def _settle_task(kind: str, sid: str, value) -> tuple[str, dict]:
        if kind != "loop":
            raise ValueError("Only a task can be ticked.")
        if value != "done":
            raise ValueError("task must be done.")
        ref = _settle_ref(kind, sid)
        return "keepfold_patch", {"id": ref, "op": "set_field", "target": "status", "text": "done"}

    def capture(self, body: dict) -> dict:
        """Quick capture (the desktop app's hotkey box): one typed line, written through the
        shared core (`_with_core`) as the owner's own words. //pref, //fact and //forget lines
        take the chat's own tag path (tags.find, tags.apply); a line that is only an http(s)
        URL becomes a resource titled with its host and path (no fetch), unless a resource in
        the index has that URL already; anything else is a journal line. {kind, said}: `said`
        is the hint line's text. A refusal (a secret, an unsafe line) is a ValueError with the
        core's own message, and nothing is written."""
        from keepfold import tags

        text = body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise ValueError("Type something first.")
        if len(text) > CAPTURE_MAX:
            raise ValueError(f"Keep it to {CAPTURE_MAX:,} characters.")
        clean = _capturable(text)
        if (found := tags.find(text)) == [("off", "")]:  # a chat's switch, not a capture
            raise ValueError("Nothing saved: //off only works in a chat.")
        if found:
            return self._capture_tags(found, tags.pasted_forgets(text))
        parts = urlsplit(clean) if URL_ONLY.fullmatch(clean) else None
        if parts is not None and parts.hostname:
            return self._capture_link(clean, parts)
        return self._capture_journal(clean)

    def _capture_tags(self, found: list, held: frozenset = frozenset()) -> dict:
        from keepfold import tags
        from keepfold.events import local_day

        def tag(core) -> tuple[list[str], list[str]]:
            refused: list[str] = []
            day = local_day(core._now())
            items = [(t, x, day) for t, x in found]
            return tags.apply(core, items, refused=refused, held=held), refused

        lines, refused = self._with_core(tag, "Quick capture in the Keepfold app")
        if refused:
            raise ValueError("; ".join(lines + refused))
        return {"kind": "tag", "said": "; ".join(lines) or "Already saved today."}

    def _capture_link(self, clean: str, parts) -> dict:
        want = clean.removesuffix("/")
        title = (parts.hostname + parts.path.removesuffix("/"))[:200]

        def link(core) -> dict:
            core.index.refresh()
            for n in core.index._notes.values():  # the index's parsed frontmatter
                u = n["fields"].get("url")
                if (
                    n["kind"] == "resource"
                    and isinstance(u, str)
                    and u.strip().removesuffix("/") == want
                ):
                    return {"already": n["title"]}
            return core._call(
                "keepfold_add",
                core.keepfold_add,
                {"kind": "resource", "title": title, "force": True, "fields": {"url": clean}},
            )

        out = self._with_core(link, "Quick capture in the Keepfold app")
        if "error" in out:
            raise ValueError(out.get("message") or out["error"])
        if "already" in out:
            return {"kind": "link", "said": f"Already saved: {out['already']}"}
        return {"kind": "link", "said": "Link saved"}

    def _capture_journal(self, clean: str) -> dict:
        from keepfold import dates
        from keepfold.events import local_day

        def journal(core) -> dict:
            now = core._now()
            # typed just now, so its relative dates get today's day; _log_journal pins
            # nothing itself under app_clicks (tools.framing._pin_day), so this is the one pin
            line = dates.pin(clean, date.fromisoformat(local_day(now)))
            out = core._call(
                "keepfold_log", core.keepfold_log, {"kind": "journal", "payload": {"text": line}}
            )
            return {**out, "hhmm": f"{now.astimezone():%H:%M}"}

        out = self._with_core(journal, "Quick capture in the Keepfold app")
        if "error" in out:
            raise ValueError(out.get("message") or out["error"])
        return {"kind": "journal", "said": f"Added to today's journal {out['hhmm']}"}

    def brain_link(self, body: dict) -> dict:
        """The Brain's "Link it": one click appends `- [[to]]` under `## Links` of the page
        `from`, through `vault.update_text` and `relink.with_row`. Both ids must be shown pages of
        the owner's own kinds (never private, never a me/ page); a link the page already has is
        refused. {ok, said}; nothing else is touched."""
        from keepfold import relink
        from keepfold.vault import ID_RE

        src, dst = body.get("from"), body.get("to")
        if not all(isinstance(x, str) and ID_RE.fullmatch(x) for x in (src, dst)) or src == dst:
            raise ValueError("Pick two different pages.")

        def link(core) -> dict:
            core.index.refresh()
            idx, kinds = core.index, {}
            for pid in (src, dst):
                n = idx._notes.get(pid)
                if n is None or not idx.visible(pid) or n["fields"].get("private") is True:
                    raise ValueError("That page is not in your notes.")
                if n["kind"] not in LINKABLE:
                    raise ValueError("Keepfold does not add links to that kind of page.")
                kinds[pid] = n["kind"]
            path = core.vault.path_for(kinds[src], src)
            return core.vault.update_text(path, lambda text: relink.with_row(text, "Links", dst))

        if not self._with_core(link, "Link it in the Keepfold app"):
            raise ValueError("That link is already there.")
        return {"ok": True, "said": "Linked"}

    def capture_recall(self, body: dict) -> dict:
        """The box's `?` line: up to RECALL_MAX pages in keepfold_find's own order (`_find` of
        the shared core, where private and hidden pages never rank; `visible` and `private:`
        check again). {hits: [{id, title, excerpt, day, origin}]}: every text is note text
        through `plain` (no link, image, URL or tag), the excerpt cut at 140 characters; origin
        is Keepfold's words (review.CONTRA_ORIGIN). Nothing is written."""
        q = body.get("q")
        if not isinstance(q, str) or len(q) > CAPTURE_MAX:
            raise ValueError("Type something first.")
        if not q.strip():
            return {"hits": []}

        def find(core) -> list[dict]:
            text = q.strip()
            hits = core._find(text, None, RECALL_MAX, None, None, None).get("hits") or []
            found = [h["id"] for h in hits]
            found += core._romanised(text, found)  # a romanised word meets a page in script
            idx, origin = core.index, core._origin()
            paths = {i: p for p, i in idx._ids.items()}
            rows = []
            for pid in found:
                n = idx._notes.get(pid)
                if n is None or not idx.visible(pid) or n["fields"].get("private") is True:
                    continue
                rows.append(_recall_hit(idx, pid, n, paths.get(pid), origin))
            return rows[:RECALL_MAX]

        return {"hits": self._with_core(find, "Quick capture search in the Keepfold app")}

    def lock(self, body: dict | None = None) -> dict:
        self.private_until = 0.0
        return {"ok": True}
