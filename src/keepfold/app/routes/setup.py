"""Setup: the wizard's steps, Connect, the Local model, and the browsing settings and jobs.

`SetupRoutes` is a mixin that `App` inherits; the get/post tables in server/routing.py bind
`self.<name>` to these methods. A body is checked here before anything runs; config changes go
through `taint.write_config`, jobs through `self.jobs`, and vault writes through the core."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from keepfold import ai_apps, app_bundle, update
from keepfold.app import actions, status, wizard
from keepfold.app.routes._common import (
    CLOUD_FIELDS,
    _bool,
    _checkout,
    _connect_skipped,
    _disk,
    _domains,
    skill_url,
)
from keepfold.app.routes.host import AppHost
from keepfold.i18n import t
from keepfold.secret_rules import log_where

BUSINESS_CHOICES = ("solo", "server", "joined")  # app.business_choice: the screen's last action


def business_package() -> dict:
    """What the installed business package carries, read without importing it here beyond what
    the CLI already loaded: {"installed", "join"} (`join`: its join flow has landed). A package
    that is missing or does not load is "not installed"."""
    from keepfold import seams

    for name, sub in seams.plugins("keepfold.cli"):
        if name != "business":
            continue
        join = False
        try:
            cb = next(c.callback for c in sub.registered_commands if c.name == "join")
            mod = sys.modules.get(cb.__module__)
            join = bool(mod and Path(mod.__file__).with_name("join.py").is_file())
        except StopIteration, AttributeError, TypeError, OSError:
            pass
        return {"installed": True, "join": join}
    return {"installed": False, "join": False}


def team_root() -> Path:
    """Where "Run the team server on this computer" keeps its files: ~/.keepfold/team."""
    return Path.home() / ".keepfold" / "team"


def _preset_text(presets: list[dict]) -> list[dict]:
    """The search presets' `size`, `ram` and `languages` phrases in the app's language
    (`semantic.PRESETS` stays English: the CLI prints it)."""
    from keepfold import semantic

    return [
        {
            **p,
            "size": t(p["size"]),
            "ram": t(p["ram"]),
            "languages": t(semantic.PRESETS[p["id"]]["languages"]),
        }
        for p in presets
    ]


def _language_card() -> dict:
    """The language picker: what it offers, the ticked ones (config `languages`) and the model
    that rule picks for them on this computer."""
    from keepfold import taint
    from keepfold.app import hardware_probe
    from keepfold.semantic import languages

    chosen = taint.config().get("languages")
    try:
        chosen = languages.valid(chosen)
    except ValueError:  # unset or edited by hand
        chosen = []
    return {
        "offered": languages.offered(),
        "chosen": chosen,
        "pick": languages.pick(chosen, hardware_probe._ram_gb()),
    }


_MODEL_CHARS = "._:@/-"  # besides letters and digits, what a model name may hold


def _model_chars_ok(name: str) -> bool:
    """Whether `name` holds only letters, digits and _MODEL_CHARS."""
    return all(c.isalnum() or c in _MODEL_CHARS for c in name)


def _check_runner(runner) -> None:
    """Refuse a runner other than Ollama or LM Studio."""
    if runner not in ("ollama", "lmstudio"):
        raise ValueError("runner must be ollama or lmstudio")


def _check_model_name(name) -> None:
    """Refuse a model name that is not text of up to 200 allowed characters."""
    if not isinstance(name, str) or len(name) > 200 or not _model_chars_ok(name):
        raise ValueError("not a model name")


def _merge_llm_settings(cfg: dict, body: dict) -> dict:
    """The `localllm:` block with the page's changes applied (called under the config lock)."""
    old = cfg.get("localllm")
    new = dict(old) if isinstance(old, dict) else {}
    if "enabled" in body:
        new["enabled"] = _bool(body, "enabled")
    if "model" in body:
        m = body["model"]
        if not isinstance(m, str) or not m:  # never write `model: null`
            raise ValueError("Choose a model first.")
        _check_model_name(m)
        r = body.get("runner", "lmstudio")  # no runner: an LM Studio choice, as before
        if r not in wizard.RUNNERS:
            raise ValueError("runner must be ollama or lmstudio")
        new["model"], new["runner"] = m, r
    if "background_model" in body:  # "" or null: the main model does background work too
        b = body["background_model"] or ""
        _check_model_name(b)
        if b:
            new["background_model"] = b
        else:
            new.pop("background_model", None)
    return {"localllm": new}


def _browse_body_with_lists(body: dict) -> dict:
    """The browse settings body, checked; a per-category `audience` is turned into the
    `skip_categories` and `hidden_from_claude` lists."""
    from keepfold.browse import lists

    for key, ok in (("adult", ("skip", "private")), ("sensitive", ("private", "skip"))):
        if key in body and body[key] not in ok:
            raise ValueError(f"{key} must be {' or '.join(ok)}")
    if "audience" not in body:
        return body
    aud = body["audience"]  # one three-way choice per category, as the two lists
    if (
        not isinstance(aud, dict)
        or set(aud) != set(lists.CATEGORIES)
        or not all(v in ("skip", "local", "cloud") for v in aud.values())
    ):
        raise ValueError("audience must give every category skip, local or cloud")
    return {
        **body,
        "skip_categories": [c for c, v in aud.items() if v == "skip"],
        "hidden_from_claude": [c for c, v in aud.items() if v == "local"],
    }


def _merge_browse_settings(cfg: dict, body: dict) -> dict:
    """The `browse:` block with the page's changes applied, its other keys kept (called under
    the config lock)."""
    from keepfold.browse import lists

    old = cfg.get("browse")
    new = {
        **(old if isinstance(old, dict) else {}),
        **{k: body[k] for k in ("adult", "sensitive") if k in body},
        "visible_to_claude": _bool(body, "visible_to_claude"),
        "deny_domains": _domains(body.get("deny", []), "deny"),
        "allow_domains": _domains(body.get("allow", []), "allow"),
        "private_domains": _domains(body.get("private", []), "private"),
    }
    for key in ("hidden_from_claude", "skip_categories"):
        if key in body:
            new[key] = _categories(body[key], key)
    if "skip_categories" in body:
        skip = new["skip_categories"]
        new["adult"] = "skip" if "adult" in skip else "private"
        rest = (c for c in lists.CATEGORIES if c != "adult")
        new["sensitive"] = "skip" if all(c in skip for c in rest) else "private"
    if "private_mcp" in body:
        new["private_mcp"] = _bool(body, "private_mcp")
    if "hidden_from_claude" in body:  # stored as the cloud allowlist; new categories stay local
        hidden = new.pop("hidden_from_claude")
        new["cloud_categories"] = [c for c in lists.CATEGORIES if c not in hidden]
    return {"browse": new}


def _categories(value, key: str) -> list[str]:
    """`value` as a list of browse categories, in the canonical order."""
    from keepfold.browse import lists

    if not isinstance(value, list) or not all(c in lists.CATEGORIES for c in value):
        raise ValueError(f"{key} must list categories from {', '.join(lists.CATEGORIES)}")
    return [c for c in lists.CATEGORIES if c in value]


def _checked_cloud_fields(body: dict) -> dict:
    """The cloud model's text fields from the page (empty ones as None), checked. The caller has
    refused any other field."""
    from keepfold import cloudllm

    got = {k: body.get(k) or None for k in CLOUD_FIELDS[1:]}
    if not all(v is None or (isinstance(v, str) and len(v) <= 300) for v in got.values()):
        raise ValueError("provider, model, base_url and api_key_env must be text")
    if got["provider"] is not None and got["provider"] not in (*cloudllm.PRESETS, "custom"):
        raise ValueError(f"provider must be one of {', '.join(cloudllm.PRESETS)} or custom")
    if got["model"] is not None and not _model_chars_ok(got["model"]):
        raise ValueError("not a model name")
    if got["provider"] != "custom":
        got["base_url"] = None  # a preset's base is its own
    elif got["base_url"] is not None:
        cloudllm._check(got["base_url"])  # https with a host, or ValueError
    _check_key_variable(got["api_key_env"])
    return got


def _check_key_variable(env: str | None) -> None:
    """The key's variable name must be a name, never the key itself."""
    from keepfold import cloudllm
    from keepfold.vault import secret_pattern

    if env is None:
        return
    cloudllm.check_env_name(env)
    if secret_pattern(env):
        raise ValueError(
            "api_key_env is the NAME of an environment variable, such as "
            "OPENAI_API_KEY; never paste the key here"
        )


def _check_cloud_complete(got: dict) -> None:
    """Turning the cloud model on needs every field its provider uses."""
    need = {"provider": "a provider", "model": "a model", "api_key_env": "the variable name"}
    if got["provider"] == "custom":
        need["base_url"] = "the Base URL"
    if gap := [w for k, w in need.items() if got[k] is None]:
        raise ValueError(f"To turn the cloud model on, fill in {' and '.join(gap)} first.")


def _merge_cloud(old: dict, got: dict, on: bool) -> dict:
    """The `cloudllm:` and `browse:` blocks with the cloud fields applied (under the lock)."""
    c = old.get("cloudllm") if isinstance(old.get("cloudllm"), dict) else {}
    c = {k: v for k, v in c.items() if k not in CLOUD_FIELDS}
    b = old.get("browse") if isinstance(old.get("browse"), dict) else {}
    return {
        "cloudllm": {**c, **{k: v for k, v in got.items() if v is not None}},
        "browse": {**b, "cloud_processing": on},
    }


class SetupRoutes(AppHost):
    GET = {"/api/business": "business"}
    POST = {
        "/api/business/server": "business_server",
        "/api/business/join": "business_join",
        "/api/business/solo": "business_solo",
    }

    def business(self) -> dict:
        """The Business screen and the nav: the edition, what the business package can do and
        what this screen did last. Nothing is installed from here."""
        from keepfold import flags
        from keepfold.app import desktop

        choice = desktop._app_cfg().get("business_choice")
        return {
            "edition": flags.edition(),
            **business_package(),
            "choice": choice if choice in BUSINESS_CHOICES else None,
            "root": str(team_root()),
        }

    @staticmethod
    def _choose(choice: str) -> None:
        from keepfold.app import desktop

        desktop._merge_app(lambda a: {**a, "business_choice": choice})

    def business_server(self, body: dict) -> dict:
        """ "Run the team server on this computer": `keepfold business init` on ~/.keepfold/team
        (its lines, with the first-admin link, show on the page), then `serve` as a process of
        its own that keeps running after the job ends."""
        from keepfold import clients

        if not isinstance(body, dict) or body:
            raise ValueError("send nothing.")
        if not business_package()["installed"]:
            raise ValueError("Install the business package first (keepfold-business).")
        root = team_root()

        def run(job):
            exe = clients.mcp_command()
            out = actions.run_proc(job, [exe, "business", "init", str(root)])
            if not out["ok"]:
                return out
            job.say("Starting the team server")
            actions._popen(
                [exe, "business", "serve", str(root)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=actions.NO_WINDOW,
                start_new_session=True,
            )
            self._choose("server")
            return out

        return self.jobs.start("Setting up the team server", "business", run)

    def business_join(self, body: dict) -> dict:
        """ "Join a team": the team's URL, the join code and the server fingerprint the person
        typed from the admin's Settings page, handed to `keepfold business join`. The code goes
        in on its stdin, never as an argument (the process list and the job's first line show
        arguments)."""
        from keepfold import clients

        if not isinstance(body, dict) or set(body) != {"url", "code", "fingerprint"}:
            raise ValueError("send url, code and fingerprint only.")
        pkg = business_package()
        if not pkg["installed"]:
            raise ValueError("Install the business package first (keepfold-business).")
        if not pkg["join"]:
            raise ValueError("Joining a team is coming in this release.")
        url, code, fp = body["url"], body["code"], body["fingerprint"]
        if not isinstance(url, str) or not re.fullmatch(r"https://\S{1,300}", url.strip()):
            raise ValueError("The team address starts with https://.")
        if not isinstance(code, str) or not re.fullmatch(r"[\w.~-]{4,200}", code.strip()):
            raise ValueError("Paste the join code exactly as the team page shows it.")
        if not isinstance(fp, str) or not re.fullmatch(r"(?:[0-9a-fA-F]{2}:?){32}", fp.strip()):
            raise ValueError(
                "The server fingerprint is 64 hex characters (with or without "
                "colons), from the team admin's Settings page."
            )
        fp = fp.replace(":", "").strip().lower()

        def run(job):
            out = actions.run_proc(
                job,
                [clients.mcp_command(), "business", "join", url.strip(), "--fingerprint", fp],
                input=code.strip().encode() + b"\n",
            )
            if out["ok"]:
                self._choose("joined")
            return {**out, "lines": [ln for ln in out["lines"] if code.strip() not in ln]}

        return self.jobs.start("Joining the team", "business", run)

    def business_solo(self, body: dict) -> dict:
        """ "Just me for now": remember the choice; nothing starts and nothing is installed."""
        if not isinstance(body, dict) or body:
            raise ValueError("send nothing.")
        self._choose("solo")
        return {"choice": "solo"}

    def setup(self) -> dict:
        from keepfold import chats, cli, importers
        from keepfold.app import desktop

        if self.warming not in (None, threading.current_thread()):
            self.warming.join()  # the warm-up is asking the same probes: wait, not ask twice
        st = wizard.state(self.root, self.scanned)
        sw = getattr(self, "search_switch", None)  # (job, preset) of the last Use this model
        job, preset = sw if sw is not None and sw[0] is self.jobs.cur else (None, None)
        st["embed"] |= wizard.search_card(self.entry() and self.root, job, preset)
        st["embed"]["presets"] = _preset_text(st["embed"]["presets"])
        st["embed"]["languages"] = _language_card()
        from keepfold import access, flags, intent, packs, profiles, taint
        from keepfold.vault import Vault

        cfg = desktop._app_cfg()
        picks = intent.load(Vault(self.root)) if self.entry() else []
        return {
            **st,
            "intent": {"picks": picks, "follow": list(intent.FOLLOW)},
            # the first question, asked once: `asked` when the config holds an answer
            "edition": {
                "value": flags.edition(),
                "suggest": intent.edition_for(picks),
                "asked": taint.config().get("edition") in flags.EDITIONS,
            },
            # the guide's last screen: its two boxes, applied on Finish only
            "switches": {
                "autostart": {
                    **desktop.autostart_state(),
                    "asked": cfg.get("autostart_asked") is True,
                },
                "update_check": desktop.update_check(),
            },
            # Claude Desktop's two steps Keepfold cannot do itself
            "claude": {
                "instructions": packs.use_text(),
                "paste": ai_apps.PASTE_DESKTOP,
                "skill_url": skill_url(),
            },
            "connect": [
                {k: t[k] for k in ("id", "label", "detected", "connected")}
                for t in ai_apps.describe(self.entry())
            ],
            "first_prompts": list(cli.FIRST_PROMPTS),
            "connect_skipped": _connect_skipped(),
            "welcome_done": cfg.get("welcome_done") is True,
            "guides": {**chats.GUIDES, **importers.GUIDES},
            "imports": status.imports(self.root if self.entry() else None),
            "watched": self._watched(),
            # the welcome's Claude-scopes question (saved through /api/profiles)
            "profiles": profiles.load(Vault(self.root)) if self.entry() else None,
            "scopes": list(access.SCOPES),
        }

    def _want(self, body: dict) -> dict:
        want = body.get("want")
        if not isinstance(want, dict) or not all(
            isinstance(v, bool) or (k == "lmstudio" and v == "private") for k, v in want.items()
        ):
            raise ValueError("want must map app ids to true or false")
        return want

    def connect(self) -> dict:
        """Connect: the AI apps, plus (with a vault) the context packs for web chats and the
        per-agent profiles."""
        from keepfold import access, doctor, idmask, packs, profiles, trust

        extra = {}
        if self.entry() is not None:
            v = self._vault()
            extra = {
                "packs": self.kept("packs", lambda: self._packs(v), idmask.active()),
                "profiles": profiles.load(v),
                "untrusted": sorted(trust.load(v)),
                "spaces": self._spaces(v),
                "scopes": list(access.SCOPES),
            }
        return {
            "targets": ai_apps.describe(self.entry()),
            "vault": self.entry() is not None,
            "instructions": packs.use_text(),  # Copy instructions on rows with a `paste`
            "skill_zip": str(_checkout() / "dist" / "keepfold-skill.zip"),
            "skill_zip_found": (_checkout() / "dist" / "keepfold-skill.zip").is_file(),
            "skill_url": skill_url(),
            "hide_ids": bool(idmask.active()),
            # an installed skill copy older than this Keepfold, and how to update it
            "skill_stale": doctor.stale_skills(),
            **extra,
        }

    def _packs(self, v) -> list[dict]:
        """Every context pack at each size, with its hash and whether it changed since it was
        last copied; the log is read once for all of them."""
        from keepfold import packs
        from keepfold.events import EventLog

        events = list(EventLog(v).iter_events())
        last = packs.copied(events)

        def size(n, s, text):  # changed only when copied before and now different
            h = packs.digest(text)
            return {
                "chars": s,
                "text": text,
                "hash": h,
                "changed": (n, s) in last and last[(n, s)] != h,
            }

        return [
            {"id": n, "sizes": [size(n, s, t) for s, t in packs.sized(v, n, events=events).items()]}
            for n in packs.PACKS
        ]

    def pack_copied(self, body: dict) -> dict:
        """The owner pressed Copy on a context pack; one log event, so Connect can say
        when the pack changed since. Only pack, chars and hash come from the app."""
        from keepfold import packs
        from keepfold.events import EventLog

        if not isinstance(body, dict) or set(body) != {"pack", "chars", "hash"}:
            raise ValueError("send pack, chars and hash only.")
        name, chars, h = body["pack"], body["chars"], body["hash"]
        if not isinstance(name, str) or name not in packs.PACKS:
            raise ValueError(f"pack must be one of {', '.join(packs.PACKS)}.")
        if type(chars) is not int or chars not in packs.SIZES:
            raise ValueError("chars must be 1500 or 5000.")
        if not isinstance(h, str) or not re.fullmatch(r"[0-9a-f]{16}", h):
            raise ValueError("hash must be 16 hex characters.")
        EventLog(self._vault()).append(
            session="cli",
            kind="log",
            source="self",
            fields={"payload": {"kind": "pack_copied", "pack": name, "chars": chars, "hash": h}},
        )
        return {"ok": True}

    def profiles_set(self, body: dict) -> dict:
        """The owner's per-agent profiles, saved from the app only (never from MCP input)."""
        from keepfold import profiles

        return {"profiles": profiles.save(self._vault(), body)}  # body: {profiles, unknown}

    def trust_set(self, body: dict) -> dict:
        """Stop trusting an AI app, or trust it again (keepfold.trust); from the app only."""
        from keepfold import trust
        from keepfold.vault import VaultError

        if not isinstance(body, dict) or set(body) != {"app", "trusted"}:
            raise ValueError("send app and trusted only.")
        app, on = body["app"], body["trusted"]
        if not isinstance(app, str) or not isinstance(on, bool):
            raise ValueError("app must be a name and trusted true or false.")
        try:
            return {"untrusted": trust.set_trusted(self._vault(), app, on)}
        except VaultError as e:  # the app's own name, a blank name, too many: the owner's input
            raise ValueError(str(e)) from e

    @staticmethod
    def _spaces(v, data: dict | None = None) -> dict:
        """The owner's spaces (keepfold.spaces) and every space name they have made."""
        from keepfold import index_ro, spaces

        data = spaces.load(v) if data is None else data
        return {**data, "names": spaces.names(data, index_ro.space_marks(v.root))}

    def spaces_set(self, body: dict) -> dict:
        """Which spaces each AI app may read and which folders hold a space, saved from the
        app only (never from MCP input); undone by saving fewer rules."""
        from keepfold import spaces
        from keepfold.vault import VaultError

        if not isinstance(body, dict) or set(body) != {"folders", "apps"}:
            raise ValueError("send folders and apps only.")
        try:
            return {"spaces": self._spaces(self._vault(), spaces.save(self._vault(), body))}
        except VaultError as e:  # the owner's input: a plain message
            raise ValueError(str(e)) from e

    def connect_plan(self, body: dict) -> dict:
        if app_bundle.translocated():  # the configs would name a temporary path: Move first
            return {"move": True}
        return {"rows": ai_apps.plan_all(self._want(body), self.entry())}

    def connect_apply(self, body: dict) -> dict:
        if app_bundle.translocated():
            return {"move": True}
        want, base = self._want(body), self.entry()

        def run(job):
            app_bundle.link_local_bin()  # the Mac app's ~/.local/bin/keepfold; elsewhere nothing
            return {"ok": True, "rows": ai_apps.apply_all(want, base, job.say)}

        return self.jobs.start("Connecting AI apps", "connect", run)

    def connect_undo(self, body: dict) -> dict:
        """Connect's "Undo the last change" for one app: its newest backups come back
        (targets.undo_last). The app sends an id only; it never names a file."""
        if not isinstance(body, dict) or set(body) != {"id"} or not isinstance(body["id"], str):
            raise ValueError("send the app id only.")
        return {"ok": True, "rows": ai_apps.undo_last(body["id"])}

    def connect_running(self) -> dict:
        """FIRST's Restart helper: which connected AI apps run now (Windows first)."""
        return {
            "running": wizard.running(
                [t["id"] for t in ai_apps.describe(self.entry()) if t["connected"]]
            )
        }

    def connect_restart(self, body: dict) -> dict:
        """The Restart helper's click, after the page asked first: close one AI app and open it
        again (wizard.restart). The page sends an id only."""
        if not isinstance(body, dict) or set(body) != {"id"} or body["id"] not in wizard.RESTART:
            raise ValueError("send the app id only.")
        label = next(
            (t["label"] for t in ai_apps.describe(self.entry()) if t["id"] == body["id"]),
            body["id"],
        )
        return self.jobs.start(
            f"Restarting {label}", "setup", lambda job: wizard.restart(job, body["id"])
        )

    def app_move(self, body: dict) -> dict:
        """Move Keepfold to Applications: copy the translocated Mac app there and quit; the copy
        opens once this app has ended."""
        app_bundle.move_to_applications()
        threading.Timer(2, self.stop.set).start()  # the page reads the answer first
        return {"ok": True}

    def app_uninstall(self, body: dict) -> dict:
        """Uninstall Keepfold… (Mac/Linux app only; Windows keeps Apps & Features): the steps of
        `keepfold uninstall --yes`, then the app itself goes (update.remove_app) and it quits.
        The vault and ~/.keepfold are kept."""
        if update.mode() != "app":
            raise ValueError("Uninstall from here is only in the Mac and Linux app.")

        def run(job):
            from keepfold import cli

            failed = cli.uninstall_steps(job.say)
            out = update.remove_app(job.say)
            if out["removed"]:
                threading.Timer(2, self.stop.set).start()  # the page reads the result first
            return {**out, "steps_failed": failed}

        return self.jobs.start("Uninstalling Keepfold", "uninstall", run)

    def connect_path(self, body: dict) -> dict:
        """Status's Claude Code Fix (status.claude_code_row): the installed Keepfold's bin folder
        first on the user PATH, so the `keepfold` Claude Code starts is the app's."""
        from keepfold import clients
        from keepfold.app import winpath

        exe = clients.installed_keepfold() if update.mode() != "app" else None  # a Windows fix
        if exe is None:
            raise ValueError("This copy of Keepfold was not installed with KeepfoldSetup.exe.")
        winpath.put_first(str(exe.parent))
        # this app's own PATH too, so Status and what it starts see the change at once
        os.environ["PATH"] = winpath.first(os.environ.get("PATH", ""), str(exe.parent))
        print("PATH: Keepfold moved first")  # never the PATH itself: it may name private folders
        return {
            "ok": True,
            "say": "Done. Quit Claude completely and open it again, so its "
            f"Keepfold tools use {update.current()}.",
        }

    def llm(self) -> dict:
        """The Local model page: both runners' chat models (embedding models left out by the
        chat's own name rule), the suggested 2B and the larger sizes."""
        from keepfold import localllm

        if self.warming not in (None, threading.current_thread()):
            self.warming.join()  # the warm-up is asking the same probes: wait, not ask twice
        d, hw = status.llm(quick=True), wizard.hardware()  # kept like Status's (~3 s fresh)
        hw = {**hw, "label": wizard.hardware_label(hw["label"])}
        sizes = wizard.models()

        def chats(names):
            return [n for n in names if not localllm._NOT_CHAT.search(n)]

        return {
            **d,
            "ollama": None if d["ollama"] is None else chats(d["ollama"]),
            "ollama_state": wizard._ollama_state(d["ollama"]),  # the words Setup uses
            "models": [
                m for m in status.kept(("lms_models", None), status.lms_models) if chats([m["key"]])
            ],
            "hardware": hw,
            "recommend": next(m for m in sizes if m["id"] == wizard.recommend()),
            "sizes": sizes,
        }  # the larger ones go under More sizes

    def llm_settings(self, body: dict) -> dict:
        """Save `localllm:` (enabled, model, runner, background model), its other keys kept."""
        from keepfold import taint

        taint.write_config(lambda cfg: _merge_llm_settings(cfg, body))
        return {"ok": True}

    def llm_load(self, body: dict) -> dict:
        """Start a job that loads the chosen model in its runner."""
        m = body.get("model")
        if not isinstance(m, str) or not m:
            raise ValueError("choose a model first")
        return self.jobs.start(f"Loading {m}", "llm", lambda job: actions.llm_load(job, m))

    def llm_size(self, body: dict) -> dict:
        """A model's download size, asked before the page offers to download it (one request
        to ollama.com for a name Setup does not list)."""
        n = wizard.ollama_size(body.get("name"))
        return {
            "name": body["name"],
            "bytes": n,
            "size": wizard.size_text(n),
            "source": "ollama.com",
        }

    def llm_pull(self, body: dict) -> dict:
        """Start a cancellable download of an Ollama model, unless the disk is too full."""
        from keepfold import localllm

        name = wizard.ollama_name(body.get("name"))
        if not localllm._local_name(status.ollama_models() or [], name) and (
            stop := _disk(body, wizard.models_dir("ollama"), wizard.ollama_size(name))
        ):
            return stop
        return self.jobs.start(
            f"Downloading {name}",
            "llm",
            lambda job: wizard.pull_ollama(job, name),
            cancellable=True,
        )

    def llm_test(self, body: dict) -> dict:
        """Start a job that tests the local model."""
        # a test may start LM Studio and load the chosen model, as `enabled: true` would
        return self.jobs.start(
            "Testing the local model",
            "llm",
            lambda job: actions.llm_test(job, actions.llm_config(enabled=True)),
        )

    def browse(self) -> dict:
        """The browsing page: its settings, past history and cloud model state."""
        b = status.browse(self.root if self.entry() else None)
        return {
            **b,
            "history": status.history(self.root if self.entry() else None, self.scanned),
            "cloud": status.cloud(self.root if self.entry() else None),
        }

    def browse_settings(self, body: dict) -> dict:
        """Save `browse:`, keeping its other keys and the rest of the config. The page sends
        per-category lists; the legacy adult/sensitive pair is then written to match them."""
        from keepfold import taint

        body = _browse_body_with_lists(body)
        taint.write_config(lambda cfg: _merge_browse_settings(cfg, body))
        return {"ok": True}

    def privacy(self, body: dict) -> dict:
        """Save `privacy.hide_ids` only, keeping `privacy.hide_id_types` and the rest."""
        from keepfold import taint

        if extra := set(body) - {"hide_ids"}:
            raise ValueError(f"unknown field {sorted(extra)[0]!r}")
        on = _bool(body, "hide_ids")

        def merge(cfg: dict) -> dict:  # under the config lock
            old = cfg.get("privacy")
            return {"privacy": {**(old if isinstance(old, dict) else {}), "hide_ids": on}}

        taint.write_config(merge)
        try:  # the rules files' pinned core follows the switch at once
            ai_apps.refresh_rules(self.entry())
        except Exception as e:  # noqa: BLE001  (the periodic pass tries again)
            print(f"keepfold app: rules block refresh failed: {log_where(e)}", file=sys.stderr)
        return {"ok": True}

    def cloud(self, body: dict) -> dict:
        """Save the cloud model: `browse.cloud_processing` and `cloudllm` (other keys kept).
        Never a key: only the name of the variable that holds it. Empty fields are removed."""
        from keepfold import taint

        if extra := set(body) - set(CLOUD_FIELDS):
            raise ValueError(
                f"unknown field {sorted(extra)[0]!r}: the key itself is never "
                "sent here, only the name of the variable that holds it"
            )
        on = _bool(body, "cloud_processing")
        got = _checked_cloud_fields(body)
        if on:
            _check_cloud_complete(got)
        taint.write_config(lambda old: _merge_cloud(old, got, on))
        return {"ok": True}

    def auto_settings(self, body: dict) -> dict:
        """Save `browse.auto_import_hours` (0-168; 0 = off), the other browse keys kept."""
        from keepfold import taint

        h = body.get("hours")
        if not (isinstance(h, (int, float)) and not isinstance(h, bool) and 0 <= h <= 168):
            raise ValueError("hours must be a number from 0 (off) to 168")
        taint.write_config(
            lambda cfg: {
                "browse": {
                    **(cfg["browse"] if isinstance(cfg.get("browse"), dict) else {}),
                    "auto_import_hours": int(h) if h == int(h) else h,
                }
            }
        )
        return {"ok": True}

    def login(self, body: dict) -> dict:
        """Start a job that turns the browse receiver's start at login on or off."""
        on, root = _bool(body, "on"), self.need_root()
        return self.jobs.start(
            "Start at login" if on else "Removing start at login",
            "browse",
            lambda job: actions.login(job, root, on),
        )

    def process(self, body: dict) -> dict:
        """Start a job that processes the browsing received so far."""
        root = self.need_root()
        return self.jobs.start(
            "Processing browsing",
            "browse",
            lambda job: actions.browse_process(job, root),
            quiet_errors=True,
        )

    def selftest(self, body: dict) -> dict:
        return self.jobs.start(
            "Browse self-test", "browse", actions.browse_selftest, quiet_errors=True
        )

    def _section(self, body: dict) -> str:
        return "setup" if body.get("from") == "setup" else "browse"

    def scan(self, body: dict) -> dict:
        """Start a job that counts the history each browser holds."""

        def run(job):
            out = actions.browse_scan(job)
            self.scanned = {r["source"]: r for r in out["rows"]}
            return out

        return self.jobs.start(
            "Counting browser history", self._section(body), run, quiet_errors=True
        )

    def history_import(self, body: dict) -> dict:
        root, keys = self.need_root(), body.get("sources")
        if not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys):
            raise ValueError("Tick at least one browser.")
        if "skip" in body:  # only the tick list sends it; Status's button must not clear it
            skip = body["skip"]
            if not isinstance(skip, list) or not all(isinstance(k, str) for k in skip):
                raise ValueError("skip must list profile keys")
            self._skip_profiles(skip, keys)
        return self.jobs.start(
            "Importing past history",
            self._section(body),
            lambda job: actions.history_import(job, root, set(keys)),
            cancellable=True,
            quiet_errors=True,
        )

    @staticmethod
    def _skip_profiles(skip: list, ticked: list) -> None:
        """Keep `browse.skip_profiles` as the user's last ticks: the unticked keys added, the
        ticked ones removed; the automatic imports (`sources.chosen`) leave those out."""
        from keepfold import taint

        def merge(cfg: dict) -> dict:  # under the config lock; unchanged: no write
            old = cfg.get("browse")
            old = old if isinstance(old, dict) else {}
            had = old.get("skip_profiles")
            had = [k for k in had if isinstance(k, str)] if isinstance(had, list) else []
            new = sorted((set(had) | set(skip)) - set(ticked))
            return {"browse": {**old, "skip_profiles": new}} if new != sorted(had) else {}

        taint.write_config(merge)

    def setup_skip(self, body: dict) -> dict:
        """Skip the Connect step (Status becomes the landing page), or un-skip it."""
        from keepfold import taint

        skip = _bool(body, "skipped")

        def merge(cfg: dict) -> dict:  # under the config lock
            app = cfg.get("app")
            app = (
                {k: v for k, v in app.items() if k != "connect_skipped"}
                if isinstance(app, dict)
                else {}
            )
            return {"app": {**app, "connect_skipped": True} if skip else app}

        taint.write_config(merge)
        return {"ok": True}

    def setup_intent(self, body: dict) -> dict:
        """First-run screen 1: the picks to .keepfold/intent.json, and each answered
        follow-up as a user-confirmed me/ line in the user's own words, through the app's shared
        core (`keepfold undo` takes them back). Nothing is written when a line is refused."""
        from keepfold import flags, intent
        from keepfold.vault import Vault

        if not isinstance(body, dict) or set(body) - {"picks", "answers", "edition"}:
            raise ValueError("send picks, answers and edition only.")
        picks = intent.check(body.get("picks", []))
        todo = intent.lines(picks, body.get("answers", {}))
        if "edition" in body and body["edition"] not in flags.EDITIONS:
            raise ValueError(f"edition must be one of {', '.join(flags.EDITIONS)}.")
        intent.save(Vault(self.need_root()), picks)
        if "edition" in body:  # the first question's answer: config only, no note changes
            flags.set_edition(body["edition"])

        def write(core) -> None:
            for page, section, line in todo:
                core._ensure_section(page, section)
                out = core._call(
                    "keepfold_patch",
                    core.keepfold_patch,
                    {
                        "id": f"me/{page}",
                        "op": "append_to_section",
                        "target": section,
                        "text": line,
                        "user_confirmed": True,
                        "key": intent.key(page, line),
                    },
                )
                if "error" in out:
                    raise ValueError(out.get("message") or out["error"])

        if todo:
            self._with_core(write, "First run in the Keepfold app")
        return {"picks": picks, "saved": len(todo)}

    def setup_vault(self, body: dict) -> dict:
        """Start a job that sets up the vault at the chosen folder and moves the app to it."""
        path = body.get("path")
        wizard.vault_path(path)  # a refused folder: one plain message (400), no failed job

        def run(job):
            old = self.root
            root, out = wizard.make_vault(job, path)
            self.root = root
            if old is None or Path(old).resolve() == root:
                return out
            from keepfold import index_store, semantic  # the old folder's open files go, so

            index_store.release_root(Path(old))  # the owner can move or delete it (an open
            semantic.release(Path(old).resolve())  # or mapped file blocks that on Windows)
            # The vault moved. Start at login is Keepfold's own: it follows at once, but
            # only the entry this Keepfold made for the old folder (never another install's).
            # AI apps' configs are the owner's: Connect re-points them after a confirm.
            if status.login_is_for(Path(old)):
                try:
                    actions.login(job, root, True)
                    out["lines"].append("Start at login now uses the new folder.")
                except Exception as e:  # noqa: BLE001  (the vault itself is set up)
                    out["lines"].append(f"Start at login still uses the old folder: {e}")
            if any(t.get("stale") for t in ai_apps.describe(self.entry())):
                out["reconnect"] = True
            return out

        return self.jobs.start("Setting up the vault", "setup", run)

    def setup_embed(self, body: dict) -> dict:
        root = self.entry() and self.root
        if (preset := body.get("preset")) is not None:  # Setup's Use this model
            from keepfold import semantic

            if not isinstance(preset, str) or preset not in semantic.PRESETS:
                raise ValueError(f"preset must be one of: {', '.join(semantic.PRESETS)}")
            out = self.jobs.start(
                "Downloading the search model",
                "setup",
                lambda job: wizard.use_model(job, root, preset),
                cancellable=True,
            )
            self.search_switch = (self.jobs.cur, preset)
            return out

        def run(job):  # a successful download goes straight on to indexing the notes
            out = wizard.embed(job, root)
            if not out["ok"] or not root or job.cancelled.is_set():
                return out
            job.say("downloaded; now indexing your notes")
            idx = wizard.index(job, root)
            return {**idx, "lines": [*out["lines"][-5:], *idx["lines"]]}

        return self.jobs.start("Downloading the search model", "setup", run, cancellable=True)

    def setup_languages(self, body: dict) -> dict:
        """Save the languages the person writes in (config `languages`) and answer with the
        model that picks. It downloads nothing: Setup's Use this model does, on a click."""
        from keepfold import cli
        from keepfold.semantic import languages

        if not isinstance(body, dict) or set(body) != {"languages"}:
            raise ValueError("send languages only.")
        cli._write_config(languages=languages.valid(body["languages"]))
        return _language_card()

    def setup_voice(self, body: dict) -> dict:
        """Start a cancellable job that installs the speech model."""
        return self.jobs.start(
            "Installing the speech model", "setup", wizard.voice, cancellable=True
        )

    def setup_index(self, body: dict) -> dict:
        """Start a cancellable job that indexes the notes."""
        root = self.need_root()
        return self.jobs.start(
            "Indexing your notes", "setup", lambda job: wizard.index(job, root), cancellable=True
        )

    def setup_install(self, body: dict) -> dict:
        """Start a cancellable Ollama install, unless the disk is too full."""
        if stop := _disk(body, wizard.install_dir(), wizard.OLLAMA_BYTES):
            return stop
        return self.jobs.start(
            "Installing Ollama", "setup", wizard.install_ollama, cancellable=True
        )

    def setup_git(self, body: dict) -> dict:
        """winget's Git for this Windows account; scope "machine" only when the owner chose
        it after that failed. `from` "status": the result shows on Status."""
        scope = "machine" if body.get("scope") == "machine" else "user"
        if stop := _disk(body, wizard.install_dir(), wizard.GIT_BYTES):
            return stop
        root = self.root
        return self.jobs.start(
            "Installing Git",
            "status" if body.get("from") == "status" else "setup",
            lambda job: wizard.install_git(job, scope, root),
            cancellable=True,
        )

    def _model_runner(self, body: dict) -> tuple[str, str]:
        m, r = body.get("model"), body.get("runner")
        wizard.model(m if isinstance(m, str) else "")
        _check_runner(r)
        return m, r

    @staticmethod
    def _model_disk(body: dict, m: str, r: str) -> dict | None:
        """The free-space refusal for a Setup model this runner does not hold yet."""
        have = wizard._have(
            wizard.model(m), status.ollama_models(), status.lms_models() if r == "lmstudio" else []
        )[r]
        return None if have else _disk(body, wizard.models_dir(r), wizard.model(m)["bytes"])

    def setup_pull(self, body: dict) -> dict:
        m, r = self._model_runner(body)
        if stop := self._model_disk(body, m, r):
            return stop
        return self.jobs.start(
            f"Downloading {wizard.model(m)['label']}",
            "setup",
            lambda job: wizard.pull(job, m, r),
            cancellable=True,
        )

    def setup_test(self, body: dict) -> dict:
        m, r = self._model_runner(body)
        return self.jobs.start(
            f"Testing {wizard.model(m)['label']}",
            "setup",
            lambda job: wizard.test_and_save(job, m, r),
        )

    def setup_start(self, body: dict) -> dict:
        r = body.get("runner")
        _check_runner(r)
        name = "Ollama" if r == "ollama" else "LM Studio"
        return self.jobs.start(f"Starting {name}", "setup", lambda job: wizard.start(r))

    def setup_model(self, body: dict) -> dict:
        """One click: download the model, then test it and turn it on."""
        m, r = self._model_runner(body)
        if stop := self._model_disk(body, m, r):
            return stop

        def run(job):
            out = wizard.pull(job, m, r)
            return wizard.test_and_save(job, m, r) if out["ok"] else out

        return self.jobs.start(
            f"Setting up {wizard.model(m)['label']}", "setup", run, cancellable=True
        )
