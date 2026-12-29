"""Settings > Devices: pairing and the paired list (keepfold.sync) as six JSON routes, and
the Review card's Settle for sync conflict copies (POST /api/review/sync-copies).

GET /api/devices lists the devices with their last sync, and the devices waiting to be approved
here; POST /api/devices/pair (on the new computer) writes its request into the sync folder and
answers who must approve it; POST /api/devices/pair/code (the new computer, polled) answers the
6-digit code once the approver's challenge has come back (it writes the reveal, so it is a POST);
POST /api/devices/challenge (the first computer, when its waiting list shows a request) answers a
new computer's request, at most three times in half an hour; POST /api/devices/approve (the first
computer) takes the code typed from the new one; POST /api/devices/revoke revokes a device. The
relay folder holds public keys and ciphertext only; no route answers a key.

The ways the computers meet: GET /api/devices also answers `ways` (the same-network listener, a
USB drive, the sync folder, a git remote: its host name only) and `last_round`; POST
/api/devices/sync-now runs one round over every way as a job; POST /api/devices/lan and
/api/devices/lan/overlay are the two switches (the listener starts and stops with the first);
POST /api/devices/lan/pair-window opens the 10-minute window; POST /api/devices/usb/setup
makes a drive a sync drive.

A new computer joins over the network from the page: POST /api/devices/lan/look finds the
computers with an open pairing window (short IDs and addresses only; it turns `sync.lan.discover`
on, the same rule as `keepfold devices pair --lan`), POST /api/devices/lan/join starts the join
as a job (the steps of `sync.lan.joining`), GET /api/devices/lan/join is its state for the
page to poll, POST /api/devices/lan/join/code takes the joined code typed from the first
computer, and POST /api/devices/lan/discover is the switch for looking on the network."""

from __future__ import annotations

import functools
from datetime import UTC, datetime
from pathlib import Path

from keepfold.app.routes._common import _bool
from keepfold.app.routes.host import AppHost
from keepfold.vault import VaultError


def _refuse(fn):
    """A VaultError is the person's to read (a wrong code, a folder inside the vault): a 400 with
    its fixed text, never the 500 of an unknown error."""

    @functools.wraps(fn)
    def wrapped(self, *args):
        try:
            return fn(self, *args)
        except VaultError as e:
            if e.code == "read_only":
                raise
            raise ValueError(str(e)) from None

    return wrapped


def _last_sync(folder: Path, kid: str) -> float | None:
    """When device `kid` last wrote to the relay (its newest bundle or ack file), epoch seconds."""
    from keepfold.sync import relay

    names = [relay.ACKS, *(f"{n}.bundle" for n in relay.bundle_seqs(folder, kid))]
    times = [(folder / kid / n).stat().st_mtime for n in names if (folder / kid / n).is_file()]
    return max(times, default=None)


def _lan_config(**keys) -> None:
    """Set keys of `sync.lan` in config.yaml, its other keys kept (under the config lock)."""
    from keepfold import taint

    def merge(cfg: dict) -> dict:
        sync = cfg.get("sync") if isinstance(cfg.get("sync"), dict) else {}
        lan = sync.get("lan") if isinstance(sync.get("lan"), dict) else {}
        return {"sync": {**sync, "lan": {**lan, **keys}}}

    taint.write_config(merge)


def _usb_row(devs: list[dict]) -> dict:
    """{state: plugged | unplugged | not_set_up, label, foreign}: a drive that carries this
    vault's marker, or one of another vault (left alone). `unplugged` once a drive was set up
    here (`sync.usb.set_up`)."""
    from keepfold import taint
    from keepfold.sync import drives

    try:
        found = drives.find_relay_drives(devs[0]["kid"])
    except VaultError, OSError:
        found = []
    mine = next((d for d in found if not d.foreign), None)
    usb = (taint.config().get("sync") or {}).get("usb")
    was = isinstance(usb, dict) and usb.get("set_up") is True
    state = "plugged" if mine else "unplugged" if was else "not_set_up"
    return {
        "state": state,
        "label": str(mine.root) if mine else None,
        "foreign": any(d.foreign for d in found),
    }


def _lan_row(me: str | None, names: dict[str, str], last: dict | None) -> dict:
    from keepfold import devicekeys as dk
    from keepfold.sync.lan import client, server

    cfg, live = server.settings(), server.current()
    window = live is not None and live.limits.window_open()
    # a peer was found but its connect was refused or timed out in the last round
    blocked = bool(last and last["lan_blocked"])
    return {
        "listen": cfg.listen,
        "overlay": cfg.overlay,
        "discover": cfg.discover,
        "blocked_hint": blocked,
        "blocked_at": last["at"] if blocked else None,
        "listening": live is not None,
        "addresses": server.local_addresses(live.port) if live else [],
        "window": {"label": dk.label(me), "left": round(live.limits.window_left())}
        if live and window and me
        else None,
        "peers": [
            {"name": names[k], "last_sync": p["last_ok"] or None}
            for k, p in client.load_peers().items()
            if k in names
        ],
    }


def _ways(
    devs: list[dict], me: str | None, folder: Path | None, here: bool, last: dict | None
) -> dict:
    """The row of each way, no key or address of a remote in it: a git remote is its host only."""
    from keepfold.sync import drives, transports

    remote = transports.settings()["git"]["remote"].strip()
    try:
        kind = drives.folder_kind(folder).kind if folder and here else "plain"
    except OSError:
        kind = "plain"
    return {
        "lan": _lan_row(me, {d["kid"]: d["name"] for d in devs}, last),
        "usb": _usb_row(devs),
        "folder": {"path": str(folder), "exists": here, "kind": kind} if folder else None,
        "git": transports.remote_host(remote) if remote else None,
    }


def _last_round() -> dict | None:
    """The last `sync_all` on this computer: {at (epoch seconds), ways that carried something,
    problem: the first error, else the first warning, as {way, text, error}}."""
    from keepfold.sync import engine, transports
    from keepfold.sync.transports import Level

    last = transports.last_result()
    if last is None:
        return None
    try:
        at = datetime.strptime(last["at"], engine.TIME_FORMAT).replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None
    lines = last["lines"]
    bad = next((x for x in lines if x.level is Level.ERROR), None) or next(
        (x for x in lines if x.level is Level.WARN), None
    )
    return {
        "at": at,
        "ways": list(dict.fromkeys(x.way for x in lines if x.level is Level.INFO)),
        "problem": {"way": bad.way, "text": bad.text, "error": bad.level is Level.ERROR}
        if bad
        else None,
        "lan_blocked": any(x.code == "lan_unreachable" for x in lines),
    }


class DevicesRoutes(AppHost):
    GET = {"/api/devices": "devices_view", "/api/devices/lan/join": "devices_lan_join_view"}
    POST = {
        "/api/devices/pair": "devices_pair",
        "/api/devices/pair/code": "devices_pair_code",
        "/api/devices/challenge": "devices_challenge",
        "/api/devices/approve": "devices_approve",
        "/api/devices/revoke": "devices_revoke",
        "/api/devices/sync-now": "devices_sync_now",
        "/api/devices/lan": "devices_lan",
        "/api/devices/lan/overlay": "devices_lan_overlay",
        "/api/devices/lan/pair-window": "devices_lan_window",
        "/api/devices/lan/discover": "devices_lan_discover",
        "/api/devices/lan/look": "devices_lan_look",
        "/api/devices/lan/join": "devices_lan_join",
        "/api/devices/lan/join/code": "devices_lan_join_code",
        "/api/devices/usb/setup": "devices_usb_setup",
        "/api/review/sync-copies": "review_sync_copies",
    }

    @_refuse
    def devices_view(self) -> dict:
        from keepfold import devicekeys as dk
        from keepfold.sync import pairing, relay
        from keepfold.sync import state as st

        v, folder = self._vault(), relay.configured()
        devs = dk.devices(v)
        me = dk.my_kid() if devs else None  # a GET never makes this computer's keys
        enrolled = any(d["kid"] == me and d["revoked_at"] is None for d in devs)
        here = folder is not None and folder.is_dir()
        waiting = pairing.waiting(folder) if enrolled and here else []
        last = _last_round() if enrolled else None
        return {
            "folder": str(folder) if folder else None,
            "folder_exists": here,
            "enrolled": enrolled,
            "ways": _ways(devs, me, folder, here, last) if enrolled else None,
            "last_round": last,
            "last_ok": (st.load(v)["last_ok"] or None) if enrolled else None,
            "devices": [
                {
                    "kid": d["kid"],
                    "name": d["name"],
                    "revoked_at": d["revoked_at"],
                    "this_device": d["kid"] == me,
                    "last_sync": _last_sync(folder, d["kid"]) if here and d["kid"] != me else None,
                }
                for d in devs
            ],
            "waiting": [
                {
                    "kid": w["kid"],
                    "name": w["name"],
                    "short": dk.short_kid(w["kid"]),
                    "v": w["v"],
                    "ref": w["commit"],
                    "ready": w["ready"],
                }
                for w in waiting
                if w["to"] == me
            ],
        }

    def _new_computer_folder(self, body: dict) -> Path:
        from keepfold.sync import relay

        folder = body.get("folder")
        if not isinstance(folder, str) or not folder.strip():
            raise ValueError("folder must be the sync folder's path")
        try:  # a new computer has no vault yet; then nothing to keep the folder out of
            root = self.need_root()
        except ValueError:
            root = None
        return relay.check_folder(folder, root)

    @_refuse
    def devices_pair(self, body: dict) -> dict:
        """{"folder": the sync folder}: ask the first computer to add this one. Answers the name
        of the computer that must answer and later type the code, and this computer's short ID;
        no code yet (`devices_pair_code`)."""
        from keepfold import devicekeys as dk
        from keepfold.sync import pairing

        asked = pairing.request(self._new_computer_folder(body), dk.host_name())
        return {
            "waiting": True,
            "approver": asked["approver"]["name"],
            "short": dk.short_kid(asked["entry"]["kid"]),
        }

    @_refuse
    def devices_pair_code(self, body: dict) -> dict:
        """{"folder"}: `{waiting: true, approver}` until the first computer's challenge for this
        request has arrived, then `{code, approver}` (the same one on every later call)."""
        from keepfold.sync import pairing

        shown = pairing.code(self._new_computer_folder(body))
        return {
            **({"code": shown["code"]} if "code" in shown else {"waiting": True}),
            "approver": shown["approver"]["name"],
        }

    @_refuse
    def devices_challenge(self, body: dict) -> dict:
        """{"kid": the waiting device}: answer its request so it can show its code. The same
        request keeps its challenge; `pairing_busy` after three in half an hour."""
        from keepfold.sync import pairing, relay

        kid = body.get("kid")
        if not isinstance(kid, str):
            raise ValueError("kid must be a device id")
        v = self._vault()
        pairing.challenge(v, relay.folder_for(v.root, None), kid)
        return {"ok": True}

    @_refuse
    def devices_approve(self, body: dict) -> dict:
        """{"kid": the waiting device, "code": the 6 digits shown on it}. A computer that came over
        the network also gets `joined_code` back: the 6 digits to type on that computer."""
        from keepfold.sync import pairing, relay

        kid, code = body.get("kid"), body.get("code")
        if not isinstance(kid, str) or not isinstance(code, str):
            raise ValueError("kid and code must be text")
        v = self._vault()
        record = pairing.approve(v, relay.folder_for(v.root, None), kid, code.strip())
        out = {"ok": True, "name": record["name"]}
        if (
            "joined_code" in record
        ):  # a same-network guest: the person types this on the new computer
            out["joined_code"] = record["joined_code"]
        return out

    @_refuse
    def devices_revoke(self, body: dict) -> dict:
        """{"kid": a device's id}: it gets no new bundles and its later ones are refused."""
        from keepfold.sync import pairing, relay

        kid = body.get("kid")
        if not isinstance(kid, str):
            raise ValueError("kid must be a device id")
        v = self._vault()
        record = pairing.revoke(v, relay.folder_for(v.root, None), kid)
        return {"ok": True, "name": record["name"]}

    @_refuse
    def devices_sync_now(self, body: dict) -> dict:
        """{}: one round over every way (`transports.sync_all`) as a job; `busy` while another job
        runs. A refusal or an engine problem fails the job; a way that is not there is only a
        line in the last round."""
        from keepfold.sync import relay, transports

        if relay.configured() is None:
            raise ValueError("Sync is not set up on this computer.")
        v = self._vault()

        def run(job) -> dict:
            if problems := transports.sync_all(v).problems:
                raise RuntimeError("; ".join(problems))
            return {"ok": True}

        return self.jobs.start("Syncing your computers", "devices", run)

    @_refuse
    def devices_lan(self, body: dict) -> dict:
        """{"on": bool}: `sync.lan.listen`, and the listener starts or stops with it. {ok,
        listening}: not listening after an on means it could not start (Local model only is on, or
        the port is taken)."""
        from keepfold import devicekeys as dk
        from keepfold.sync.lan import server

        on, v = _bool(body, "on"), self._vault()
        if on:
            dk.enrolled_kid(v)
        _lan_config(listen=on)
        server.stop()
        if on:
            server.start_if_enabled(v)
        return {"ok": True, "listening": server.current() is not None}

    @_refuse
    def devices_lan_overlay(self, body: dict) -> dict:
        """{"on": bool}: `sync.lan.overlay` (Tailscale and WireGuard addresses). Only while the
        listener switch is on; the listener restarts to read it."""
        from keepfold.sync.lan import server

        on, v = _bool(body, "on"), self._vault()
        if not server.settings().listen:
            raise ValueError("Turn on Same network first.")
        _lan_config(overlay=on)
        server.stop()
        server.start_if_enabled(v)
        return {"ok": True, "listening": server.current() is not None}

    @_refuse
    def devices_lan_window(self, body: dict) -> dict:
        """{}: open the 10-minute pairing window of the listener. {ok, label: this computer's short
        ID, left: seconds}."""
        from keepfold import devicekeys as dk
        from keepfold.sync.lan import server

        live = server.current()
        if live is None:
            raise ValueError("Turn on Same network first.")
        live.open_pair_window()
        return {"ok": True, "label": dk.label(live.me), "left": round(live.limits.window_left())}

    @_refuse
    def devices_lan_discover(self, body: dict) -> dict:
        """{"on": bool}: `sync.lan.discover` (probes on this network, and answers to them). The
        listener restarts to read it, when it runs. Computers named by `keepfold sync lan peer`
        sync either way."""
        from keepfold.sync.lan import server

        on, v = _bool(body, "on"), self._vault()
        _lan_config(discover=on)
        if server.current() is not None:
            server.stop()
            server.start_if_enabled(v)
        return {"ok": True}

    def _not_on_the_list(self) -> None:
        """A computer already on a device list never joins another: the join would replace its
        sync folder."""
        from keepfold import devicekeys as dk

        if self.entry() is None:
            return
        devs = dk.devices(self._vault())
        me = dk.my_kid() if devs else None
        if any(d["kid"] == me and d["revoked_at"] is None for d in devs):
            raise ValueError("This computer is already on your list of devices.")

    @_refuse
    def devices_lan_look(self, body: dict) -> dict:
        """{}: the computers on this network with an open pairing window, as {found: [{label:
        short ID, host: address:port}], discover_turned_on}. The person pressed a button, so it
        turns `sync.lan.discover` on first (the same rule as `pair --lan`); Local model only
        refuses. No key, kid or fingerprint is in the answer."""
        from keepfold.sync.lan import client, discover, joining, server

        joining.refuse_if_off()
        self._not_on_the_list()
        turned_on = joining.turn_on_discover()
        found = discover.find_pair_windows(server.settings().port)
        return {
            "discover_turned_on": turned_on,
            "found": [
                {"label": label, "host": client.format_hostport(addr, port)}
                for addr, port, label in found
            ],
        }

    def _join_folder(self) -> Path:
        """Where the vault of a join is restored: this app's notes folder, or the default one when
        none is set up. It must be new or empty: a vault is never restored over notes."""
        root = self.root or Path.home() / "Keepfold"
        if root.exists() and (not root.is_dir() or any(root.iterdir())):
            raise ValueError(
                f"{root} already has files in it, and a vault is never restored over them. Choose "
                "an empty notes folder in Setup first, or run `keepfold devices pair --lan --into "
                "<an empty folder>`."
            )
        return root

    @_refuse
    def devices_lan_join(self, body: dict) -> dict:
        """{"host": address:port from the look}: join the computer with the open window, as a
        job. The page polls GET /api/devices/lan/join: the session code to compare, then the
        joined code to type (POST .../join/code). The vault goes into this app's own (empty)
        notes folder, which the app then uses."""
        from keepfold import devicekeys as dk
        from keepfold import taint
        from keepfold.sync.lan import client, joining

        host = body.get("host")
        if not isinstance(host, str):
            raise ValueError("host must be the address from the list")
        address, port = client.parse_hostport(host)
        joining.refuse_if_off()
        self._not_on_the_list()
        into, session = self._join_folder(), joining.Join()

        def run(job) -> dict:
            out = session.run(address, port, dk.host_name(), into, job.cancelled)
            self.root = into.resolve()
            taint.write_config(lambda cfg: {"vault": str(into)})
            return out

        started = self.jobs.start("Joining a computer", "devices", run, cancellable=True)
        self.lan_join = (self.jobs.cur, session)
        return started

    def devices_lan_join_view(self) -> dict:
        """The join's state for the page: state (none, asking, code, approved, joined, failed), the
        session code and the short IDs to compare, the tries left and the error."""
        job, session = getattr(self, "lan_join", (None, None))
        if session is None:
            return {"state": "none"}
        return {**session.view(), "running": job is not None and job.running}

    @_refuse
    def devices_lan_join_code(self, body: dict) -> dict:
        """{"code": the joined code the first computer shows after it approved}: a wrong one counts
        (a refusal with the tries left); the right one lets the join finish."""
        job, session = getattr(self, "lan_join", (None, None))
        code = body.get("code")
        if session is None or job is None or not job.running:
            raise ValueError("No join is running.")
        if not isinstance(code, str):
            raise ValueError("code must be the 6 digits")
        session.submit(code)
        return {"ok": True}

    @_refuse
    def devices_usb_setup(self, body: dict) -> dict:
        """{"path": the drive or a folder on it}: make a Keepfold Sync folder there with the marker
        (`keepfold sync usb setup`). A drive of another vault is refused."""
        from keepfold import devicekeys as dk
        from keepfold.sync import transports

        path = body.get("path")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("path must be the drive or a folder on it")
        folder = transports.set_up_usb(self._vault(), Path(path), dk.host_name())
        return {"ok": True, "label": str(folder.parent)}  # the drive the person named

    @_refuse
    def review_sync_copies(self, body: dict) -> dict:
        """The Review card for a sync tool's conflict copies, Settle: `sync_resolve.resolve` (a
        copy with the same text, or one that only adds lines, is merged into its page and
        removed; any other stays for the owner). {ok, applied, left}."""
        from keepfold import sync_resolve

        if body.get("answer") != "settle":
            raise ValueError("answer must be settle.")
        with self.reviewing:  # never beside a Review click
            out = sync_resolve.resolve(self._vault())
        return {"ok": True, "applied": len(out["applied"]), "left": len(out["left"])}
