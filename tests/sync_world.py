"""Two paired devices for the sync tests: A and B are temp homes with the file credential store
(`test_devicekeys.Device`), A's vault is the `root` fixture, B's vault is restored from A's first
copy, the relay is a temp folder. No real ~/.keepfold, no network. `clone` copies a whole world, so
a test can try many crash points from one prepared state."""

import hashlib
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from test_devicekeys import Device

from keepfold import tombstone
from keepfold.events import EventLog
from keepfold.sync import engine, pairing
from keepfold.vault import Vault

FIXED = datetime(2026, 12, 24, 10, 0, 0, tzinfo=UTC)


def exchange(a_dev, a_vault: Vault, a_folder: Path, b_dev, b_folder: Path, kid: str) -> str:
    """The honest challenge and reveal for the waiting device `kid`: the host issues its challenge
    in `a_folder`, the new device reads it in `b_folder` (the same folder unless a carrier moves
    the files) and shows its code, which is returned."""
    with a_dev.on():
        pairing.challenge(a_vault, a_folder, kid)
    with b_dev.on():
        return pairing.code(b_folder)["code"]


class World:
    """Devices "a" and "b", paired. `vault(x)` is device x's vault, `sync(x)` runs its round."""

    def __init__(self, base: Path):
        self.base = base
        self.paths = {"a": base / "vaultA", "b": base / "vaultB"}
        self.relay = base / "relay"
        self.dev = {"a": Device(base / "homeA"), "b": Device(base / "homeB")}

    def vault(self, who: str) -> Vault:
        return Vault(self.paths[who])

    def sync(self, who: str, **kw):
        with self.dev[who].on():
            return engine.sync_now(self.vault(who), self.relay, **kw)

    def on(self, who: str):
        return self.dev[who].on()

    def add(self, who: str, label: str) -> None:
        """A third (or fourth) device `who`: it asks, device "a" approves, it joins."""
        self.paths[who] = self.base / f"vault{who.upper()}"
        self.dev[who] = Device(self.base / f"home{who.upper()}")
        with self.on(who):
            asked = pairing.request(self.relay, label)
        typed = exchange(
            self.dev["a"],
            self.vault("a"),
            self.relay,
            self.dev[who],
            self.relay,
            asked["entry"]["kid"],
        )
        with self.on("a"):
            pairing.approve(self.vault("a"), self.relay, asked["entry"]["kid"], typed)
        with self.on(who):
            pairing.join(self.relay, self.paths[who])

    def clone(self, base: Path) -> World:
        """The same world, copied to `base` (homes, vaults and relay all move)."""
        shutil.copytree(
            self.base, base, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.lock")
        )
        other = World.__new__(World)
        other.base = base
        other.paths = {"a": base / "vaultA", "b": base / "vaultB"}
        other.relay = base / "relay"
        other.dev = {k: _Same(base / f"home{k.upper()}") for k in "ab"}
        return other


class _Same(Device):
    """A device whose home already exists (a copy)."""

    def __init__(self, home: Path):
        self.home = home


def pair(base: Path, a_root: Path) -> World:
    """A's vault `a_root` is moved into the world; B pairs, is approved and joins."""
    w = World(base)
    shutil.copytree(a_root, w.paths["a"])
    with w.on("a"):
        pairing.setup(w.vault("a"), w.relay, "Laptop")
    with w.on("b"):
        asked = pairing.request(w.relay, "Phone")
    typed = exchange(w.dev["a"], w.vault("a"), w.relay, w.dev["b"], w.relay, asked["entry"]["kid"])
    with w.on("a"):
        pairing.approve(w.vault("a"), w.relay, asked["entry"]["kid"], typed)
    with w.on("b"):
        pairing.join(w.relay, w.paths["b"])
    return w


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def commit(root: Path) -> None:
    """Commit the vault as it is: a page's committed text is the base `sync_resolve` merges on."""
    git(root, "add", "-A")
    git(
        root,
        "-c",
        "user.name=t",
        "-c",
        "user.email=t@t",
        "commit",
        "-q",
        "-m",
        "x",
        "--allow-empty",
    )


def edit(vault: Vault, kind: str, page_id: str, change) -> None:
    vault.update_text(vault.path_for(kind, page_id), change)


def log_event(vault: Vault, text: str) -> dict:
    """An event written the usual way (a `log` event with a payload)."""
    return EventLog(vault).append(
        session="cli",
        kind="log",
        source="self",
        fields={"payload": {"kind": "touch", "topic": text}},
    )


def pages(root: Path) -> dict[str, str]:
    """Every .md file outside the dot folders, by vault-relative path, with its hash."""
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*.md"))
        if ".keepfold" not in p.parts and ".git" not in p.parts
    }


def event_ids(root: Path) -> list[str]:
    """Event ids in the raw event files (one per line), so a duplicate shows."""
    out = []
    for p in sorted((root / "events").rglob("*.jsonl")):
        out += [json.loads(line)["id"] for line in p.read_text("utf-8").splitlines() if line]
    return out


def ledger_ids(world: World, who: str) -> set[str]:
    with world.on(who):
        return {e["id"] for e in tombstone.ledger(world.vault(who))}
