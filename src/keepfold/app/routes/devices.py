"""Settings > Devices: pairing and the paired list (keepfold.sync) as six JSON routes, and
the Review card's Settle for sync conflict copies (POST /api/review/sync-copies).

GET /api/devices lists the devices with their last sync, and the devices waiting to be approved
here; POST /api/devices/pair (on the new computer) writes its request into the sync folder and
answers who must approve it; POST /api/devices/pair/code (the new computer, polled) answers the
6-digit code once the approver's challenge has come back (it writes the reveal, so it is a POST);
POST /api/devices/challenge (the first computer, when its waiting list shows a request) answers a
new computer's request, at most three times in half an hour; POST /api/devices/approve (the first
computer) takes the code typed from the new one; POST /api/devices/revoke revokes a device. The
relay folder holds public keys and ciphertext only; no route answers a key."""

from __future__ import annotations

import functools
from pathlib import Path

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


class DevicesRoutes(AppHost):
    GET = {"/api/devices": "devices_view"}
    POST = {
        "/api/devices/pair": "devices_pair",
        "/api/devices/pair/code": "devices_pair_code",
        "/api/devices/challenge": "devices_challenge",
        "/api/devices/approve": "devices_approve",
        "/api/devices/revoke": "devices_revoke",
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
        return {
            "folder": str(folder) if folder else None,
            "folder_exists": here,
            "enrolled": enrolled,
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
        """{"kid": the waiting device, "code": the 6 digits shown on it}."""
        from keepfold.sync import pairing, relay

        kid, code = body.get("kid"), body.get("code")
        if not isinstance(kid, str) or not isinstance(code, str):
            raise ValueError("kid and code must be text")
        v = self._vault()
        record = pairing.approve(v, relay.folder_for(v.root, None), kid, code.strip())
        return {"ok": True, "name": record["name"]}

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
