"""This device's record of where it stands with the relay, one file per vault in
`~/.keepfold/sync/<vault id>.json`: outside the vault on purpose, since a restored copy of the vault
is another device's start, not a continuation of this one. Holds ids, counters and hashes only,
never page or event text.

    seq          the last bundle this device wrote
    last_to      {kid: seq} the last bundle of mine addressed to that device (a bundle names it so
                 the receiver can tell a missing bundle from one it was never sent); a device
                 with no key here is new to this one, and gets a catch-up bundle (`engine`)
    peers        {kid: seq} the last bundle of that device applied here (replays and old bundles
                 are refused by it)
    ev_files     {event file: [size, id of its last settled line]}: lines after that id are not
                 settled yet, whatever their `ts` (`evtail`); None sends every event
    ev_recent    {id: ts} of events a bundle brought in since the last settle (not sent back)
    pages        {"<kind>:<id>": {m, s, h, k}} mtime_ns and size of the page file, its hash with
                 the derived status lines left out, and the hash last agreed with the relay
    deleted      {"<kind>:<id>": hash} pages gone from here that were agreed at that hash and
                 whose deletion is not sent yet
    resolve      conflict copies were written and `sync_resolve` has not run since
    last_ok      epoch seconds of the last round that finished
    clock_held   {kid: {seq, text}} the bundle of that device held for its clock ("400 days" ahead)
    clock_ok     {kid: seq} bundles of that device up to this number are let through despite
                 their clock (`keepfold sync accept-clock`); a later one is held again
    mend         {kid: seq} a bundle of mine that device was missing was mended by a catch-up
                 that covers every bundle up to this number (`engine._mend`)
    catchup      [kid] devices that get a catch-up though they are not new (`engine._mend`)
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

from keepfold import atomic, vault_format
from keepfold.vault import Vault

VERSION = 1


def _key(vault: Vault) -> str:
    """The vault's id from its format stamp (a restored vault has a new one), else a hash of its
    folder."""
    vid = vault_format.state(vault.root).stamp.get("vault_id")
    if isinstance(vid, str) and vid.isalnum():
        return vid
    return hashlib.sha256(str(vault.root).encode()).hexdigest()[:26]


def path(vault: Vault) -> Path:
    return Path.home() / ".keepfold" / "sync" / f"{_key(vault)}.json"


def blank() -> dict:
    return {
        "v": VERSION,
        "seq": 0,
        "last_to": {},
        "peers": {},
        "ev_files": None,
        "ev_recent": {},
        "pages": {},
        "deleted": {},
        "last_ok": 0,
        "resolve": False,
        "clock_held": {},
        "clock_ok": {},
        "mend": {},
        "catchup": [],
    }


def load(vault: Vault) -> dict:
    """The state, blank when there is none or it is damaged (the next round then starts as a
    first one: it sends everything and applies by the rules that make a repeat harmless)."""
    try:
        doc = json.loads(atomic.read_text(path(vault)) or "null")
    except ValueError:
        doc = None
    if not isinstance(doc, dict) or doc.get("v") != VERSION:
        return blank()
    return {**blank(), **doc}


def save(vault: Vault, state: dict) -> None:
    p = path(vault)
    p.parent.mkdir(parents=True, exist_ok=True)
    atomic.replace(p, json.dumps(state, sort_keys=True, separators=(",", ":")))
