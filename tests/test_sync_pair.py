"""O3: pairing a new device through a sealed relay folder. Devices are temp homes with the file
credential store (`test_devicekeys.Device`); the first one's vault is the `root` fixture, the
relay and the new device's vault are temp folders. No real ~/.keepfold, no network."""

import hashlib
import json
from pathlib import Path

import pytest
from conftest import has_plain_magic
from test_devicekeys import Device
from typer.testing import CliRunner

from keepfold import backup, forget, tombstone
from keepfold import devicekeys as dk
from keepfold.cli import app
from keepfold.sync import pairing, relay
from keepfold.vault import Vault, VaultError

CANARY = "ZEBRA-CANARY-91"
FUTURE = 10**10  # a clock far past every pending entry's window


@pytest.fixture
def world(tmp_path, root):
    """A's vault (with a canary page), the relay folder, A's and B's homes, B's vault folder."""
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, f"# Zebra\n\n{CANARY}\n")
    return {
        "root": root,
        "relay": tmp_path / "relay",
        "a": Device(tmp_path / "homeA"),
        "b": Device(tmp_path / "homeB"),
        "dest": tmp_path / "vaultB",
        "tmp": tmp_path,
    }


def code(e) -> str:
    return e.value.code


def start(w):
    """A sets sync up; B asks. The pending request and the vault A made."""
    with w["a"].on():
        pairing.setup(Vault(w["root"]), w["relay"], "Laptop")
    with w["b"].on():
        return pairing.request(w["relay"], "Phone")


def approve(w, asked, typed=None, **kw):
    with w["a"].on():
        return pairing.approve(
            Vault(w["root"]), w["relay"], asked["entry"]["kid"], typed or asked["code"], **kw
        )


def joined(w):
    asked = start(w)
    approve(w, asked)
    with w["b"].on():
        pairing.join(w["relay"], w["dest"])
    return asked


def files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file() and ".git" not in p.relative_to(root).parts
    }


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ---- the whole flow ----------------------------------------------------------------------------


def test_two_homes_pair_and_the_new_vault_equals_the_first(world):
    asked = joined(world)
    mine, theirs = files(world["root"]), files(world["dest"])
    pages = lambda t: {k: sha(v) for k, v in t.items() if k.endswith(".md")}  # noqa: E731
    assert pages(theirs) == pages(mine) and any("zebra" in k for k in pages(mine))
    ev = lambda t: {sha(line) for k, v in t.items() if "events/" in k for line in v.splitlines()}  # noqa: E731
    assert ev(mine) <= ev(
        theirs
    )  # every event of the first arrived; the restore adds one of its own
    with world["a"].on():
        a_list = dk.devices(Vault(world["root"]))
    with world["b"].on():
        b_list = dk.devices(Vault(world["dest"]))
        assert dk.my_kid() == asked["entry"]["kid"]
    strip = lambda devs: [{k: v for k, v in d.items() if k != "name"} for d in devs]  # noqa: E731
    assert strip(a_list) == strip(b_list)
    # each computer knows its own name; the other is a hash label
    assert [d["name"] for d in a_list] == ["Laptop", dk.label(b_list[1]["kid"])]
    assert [d["name"] for d in b_list] == [dk.label(a_list[0]["kid"]), "Phone"]
    assert not relay.pending_path(world["relay"], asked["entry"]["kid"]).exists()


def test_the_relay_holds_public_keys_and_ciphertext_only(world):
    asked = joined(world)
    names = sorted(
        p.relative_to(world["relay"]).as_posix() for p in world["relay"].rglob("*") if p.is_file()
    )
    kid = asked["entry"]["kid"]
    assert names == sorted(["devices.json", f"{kid}/snapshot.age", f"{kid}/snapshot.sig"])
    secrets = [s for d in ("a", "b") for s in world[d].secrets()]
    for p in world["relay"].rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            assert not has_plain_magic(data, CANARY.encode(), b"Zebra")
            assert not any(s in data or s.hex().encode() in data for s in secrets)
    assert (world["relay"] / kid / "snapshot.age").read_bytes().startswith(b"age-encryption.org")


def test_the_first_copy_opens_only_with_the_new_devices_key(world):
    asked = start(world)
    approve(world, asked)
    snap = world["relay"] / asked["entry"]["kid"] / "snapshot.age"
    with world["a"].on():  # the approving device itself cannot open what was sealed to B
        with pytest.raises(VaultError) as e:
            backup.restore(snap, world["tmp"] / "x", identities=[dk.my_identity()])
        assert e.value.code.startswith("sealed_")
    assert not (world["tmp"] / "x").exists()


def test_the_new_devices_forget_keys_arrive_with_the_copy(world):
    v = Vault(world["root"])
    v.create_note("note", "bike", {"title": "Bike"}, "# Bike\n\nI ride a Royal Enfield Hunter.\n")
    with world["a"].on():
        forget.forget(v, "bike", also=("Royal Enfield Hunter",))
        keys = tombstone.keys()
    assert keys
    asked = start(world)
    approve(world, asked)
    with world["b"].on():
        assert tombstone.keys() == ()
        pairing.join(world["relay"], world["dest"])
        assert tombstone.keys() == keys
    assert not [p for p in files(world["dest"]).values() if b"enfield" in p.lower()]


# ---- the code ----------------------------------------------------------------------------------


def test_a_wrong_code_adds_nothing(world):
    asked = start(world)
    wrong = f"{(int(asked['code']) + 1) % 10**6:06d}"
    with pytest.raises(VaultError) as e:
        approve(world, asked, wrong)
    assert code(e) == "pairing_code"
    with world["a"].on():
        assert len(dk.devices(Vault(world["root"]))) == 1
    kid = asked["entry"]["kid"]
    assert relay.pending_path(world["relay"], kid).exists() and not (world["relay"] / kid).exists()
    approve(world, asked)  # the right code still works after one slip
    assert (world["relay"] / kid / "snapshot.age").is_file()


def test_five_wrong_codes_delete_the_entry_and_lock_it(world):
    asked = start(world)
    wrong = f"{(int(asked['code']) + 1) % 10**6:06d}"
    for _ in range(pairing.MAX_TRIES):
        with pytest.raises(VaultError) as e:
            approve(world, asked, wrong)
        assert code(e) in ("pairing_code", "invalid_argument")
    kid = asked["entry"]["kid"]
    assert not relay.pending_path(world["relay"], kid).exists()
    with world["b"].on():
        pairing.request(world["relay"], "Phone")  # the new device asks again at once
    with pytest.raises(VaultError) as e:
        approve(world, asked)  # and even the right code is refused while locked
    assert code(e) == "pairing_locked"
    with world["a"].on():
        assert len(dk.devices(Vault(world["root"]))) == 1


def test_an_old_request_is_refused_and_a_fresh_one_works(world):
    asked = start(world)
    with pytest.raises(VaultError) as e:
        approve(world, asked, now=pairing.time.time() + pairing.PENDING_TTL + 60)
    assert code(e) == "pairing_expired"
    with world["b"].on():
        pairing.request(world["relay"], "Phone")
    approve(world, asked)


def test_a_request_names_the_device_that_may_approve_it(world):
    asked = start(world)
    path = relay.pending_path(world["relay"], asked["entry"]["kid"])
    doc = json.loads(path.read_text("utf-8"))
    doc["to"] = "0" * 16
    path.write_text(json.dumps(doc), "utf-8")
    with pytest.raises(VaultError) as e:
        approve(world, asked)
    assert code(e) == "invalid_argument" and "another computer" in str(e.value)


def test_a_joiner_too_old_for_the_vault_format_is_refused_before_the_copy(world):
    asked = start(world)
    stamp = world["root"] / ".keepfold" / "format.json"
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.write_text(json.dumps({"format": 2, "applied": []}), "utf-8")  # a format-2 vault
    path = relay.pending_path(world["relay"], asked["entry"]["kid"])
    doc = json.loads(path.read_text("utf-8"))
    doc["format"] = 1  # the joiner's Keepfold reads format 1 at most
    path.write_text(json.dumps(doc), "utf-8")
    with pytest.raises(VaultError) as e:
        approve(world, asked)
    assert code(e) == "invalid_argument" and "format 1 at most" in str(e.value)
    sent = relay.device_dir(world["relay"], asked["entry"]["kid"]) / relay.SNAPSHOT
    assert not sent.exists()  # nothing was sealed for the joiner
    doc["format"] = 2  # a joiner that reads format 2 pairs as before
    path.write_text(json.dumps(doc), "utf-8")
    approve(world, asked)


def test_a_swapped_seal_key_in_the_pending_file_fails_the_code(world):
    asked = start(world)
    path = relay.pending_path(world["relay"], asked["entry"]["kid"])
    doc = json.loads(path.read_text("utf-8"))
    doc["entry"]["seal_pub"] = "ab" * 32  # the kid still matches: it only covers the sign key
    path.write_text(json.dumps(doc), "utf-8")
    with pytest.raises(VaultError) as e:
        approve(world, asked)
    assert code(e) == "pairing_code"


def test_a_pending_file_under_another_kids_name_is_ignored(world):
    asked = start(world)
    kid = asked["entry"]["kid"]
    other = "1" * 16
    relay.pending_path(world["relay"], kid).rename(relay.pending_path(world["relay"], other))
    with world["a"].on():
        assert pairing.waiting(world["relay"]) == []
    with pytest.raises(VaultError):
        approve(world, {**asked, "entry": {**asked["entry"], "kid": other}})


# ---- revocation --------------------------------------------------------------------------------


def test_a_revoked_device_cannot_be_approved_again_nor_approve(world):
    asked = start(world)
    kid = asked["entry"]["kid"]
    pending = relay.pending_path(world["relay"], kid)
    saved = pending.read_bytes()
    approve(world, asked)
    with world["b"].on():
        pairing.join(world["relay"], world["dest"])
    third = Device(world["tmp"] / "homeC")
    with third.on():  # C asks B to approve it, while B is still on the list
        c_asked = pairing.request(world["relay"], "Tablet", approver=kid)
    with world["a"].on():
        pairing.revoke(Vault(world["root"]), world["relay"], kid)
        assert [d["revoked_at"] is None for d in dk.devices(Vault(world["root"]))] == [True, False]
    assert not (world["relay"] / kid / "snapshot.age").exists()
    pending.parent.mkdir(exist_ok=True)
    pending.write_bytes(saved)  # the old request comes back from a sync folder's history
    with pytest.raises(VaultError) as e:
        approve(world, asked)
    assert code(e) == "device_revoked"
    with (
        world["b"].on(),
        pytest.raises(VaultError) as e,
    ):  # B reads the revocation, then cannot sign
        pairing.approve(
            Vault(world["dest"]), world["relay"], c_asked["entry"]["kid"], c_asked["code"]
        )
    assert code(e) == "device_not_enrolled"
    with world["a"].on():
        names = [d["name"] for d in dk.devices(Vault(world["root"]))]
        assert names[0] == "Laptop" and names[1].startswith("device-")
    with world["b"].on(), pytest.raises(VaultError):
        pairing.request(world["relay"], "Phone")  # a revoked key cannot ask again


# ---- the folder --------------------------------------------------------------------------------


def test_a_relay_inside_or_around_the_vault_is_refused(world):
    root = world["root"]
    for bad in (root, root / "notes", root / ".keepfold" / "relay", root.parent):
        with pytest.raises(VaultError) as e:
            relay.check_folder(bad, root)
        assert code(e) == "invalid_argument"
    with world["a"].on(), pytest.raises(VaultError):
        pairing.setup(Vault(root), root / "notes", "Laptop")
    assert not (root / "notes" / "devices.json").exists()
    assert relay.check_folder(world["relay"], root) == world["relay"].resolve()


def test_a_vault_is_never_restored_into_the_relay(world):
    start(world)
    with world["b"].on(), pytest.raises(VaultError) as e:
        pairing.join(world["relay"], world["relay"] / "vault")
    assert code(e) == "invalid_argument"


def test_join_waits_until_the_approval_and_the_copy_have_arrived(world):
    asked = start(world)
    with world["b"].on(), pytest.raises(VaultError) as e:
        pairing.join(world["relay"], world["dest"])
    assert code(e) == "pairing_pending" and not world["dest"].exists()
    approve(world, asked)
    (world["relay"] / asked["entry"]["kid"] / "snapshot.sig").unlink()
    with world["b"].on(), pytest.raises(VaultError) as e:
        pairing.join(world["relay"], world["dest"])
    assert code(e) == "pairing_pending"


def test_a_changed_snapshot_is_refused_before_it_is_opened(world):
    asked = start(world)
    approve(world, asked)
    snap = world["relay"] / asked["entry"]["kid"] / "snapshot.age"
    data = bytearray(snap.read_bytes())
    data[len(data) // 2] ^= 1
    snap.write_bytes(bytes(data))
    with world["b"].on(), pytest.raises(VaultError) as e:
        pairing.join(world["relay"], world["dest"])
    assert code(e) == "bundle_signature" and not world["dest"].exists()


def test_a_snapshot_signed_by_an_unknown_device_is_refused(world):
    asked = start(world)
    approve(world, asked)
    sig = world["relay"] / asked["entry"]["kid"] / "snapshot.sig"
    doc = json.loads(sig.read_text("utf-8"))
    sig.write_text(json.dumps({**doc, "signer": "2" * 16}), "utf-8")
    with world["b"].on(), pytest.raises(VaultError) as e:
        pairing.join(world["relay"], world["dest"])
    assert code(e) == "bundle_signer" and not world["dest"].exists()


def test_a_device_list_with_another_history_is_refused_and_a_rolled_back_one_healed(world):
    asked = start(world)
    approve(world, asked)
    v = Vault(world["root"])
    full = json.loads((world["relay"] / "devices.json").read_text("utf-8"))["records"]
    relay.publish_list(world["relay"], full[:1])  # rolled back to before B was added
    with world["a"].on():
        assert len(pairing.sync_list(v, world["relay"])) == 2
    assert relay.read_list(world["relay"]) == full
    outsider = Device(world["tmp"] / "homeX")
    (world["tmp"] / "other").mkdir()
    with outsider.on():
        dk.enrol(Vault(world["tmp"] / "other"), "Stranger")
        theirs = dk.list_records(Vault(world["tmp"] / "other"))
    relay.publish_list(world["relay"], theirs)
    with world["a"].on(), pytest.raises(VaultError) as e:
        pairing.sync_list(v, world["relay"])
    assert code(e) == "devices_diverged"
    with world["a"].on():
        assert len(dk.devices(v)) == 2  # nothing of the stranger's list was taken


def test_a_big_or_damaged_file_in_the_relay_is_refused_not_read(world):
    start(world)
    (world["relay"] / "devices.json").write_bytes(b" " * (relay.LIST_MAX + 1))
    with pytest.raises(VaultError) as e:
        relay.read_list(world["relay"])
    assert code(e) == "relay_file_too_big"
    (world["relay"] / "devices.json").write_text("[1, 2]", "utf-8")
    with pytest.raises(VaultError) as e:
        relay.read_list(world["relay"])
    assert code(e) == "relay_file_damaged"
    (world["relay"] / "pending" / "notakid.json").write_text("{}", "utf-8")
    assert relay.pending_kids(world["relay"]) != ["notakid"]


# ---- the commands ------------------------------------------------------------------------------


def run(w, who, *args):
    with w[who].on():
        return CliRunner().invoke(app, list(args))


def test_the_commands_pair_two_devices_and_print_no_key(world):
    root, folder, dest = str(world["root"]), str(world["relay"]), str(world["dest"])
    r1 = run(world, "a", "sync", "setup", "--folder", folder, "--name", "Laptop", "--vault", root)
    assert r1.exit_code == 0, r1.output
    r2 = run(world, "b", "devices", "pair", "--folder", folder, "--name", "Phone")
    assert r2.exit_code == 0, r2.output
    typed = r2.output.split("Code: ")[1][:6]
    r3 = run(world, "a", "devices", "approve", "--code", "000000", "--vault", root)
    assert r3.exit_code == 1 and "pairing_code" in r3.output
    r4 = run(world, "a", "devices", "approve", "--code", typed, "--vault", root)
    assert r4.exit_code == 0 and "added device-" in r4.output, r4.output
    r5 = run(world, "b", "devices", "join", "--folder", folder, "--into", dest)
    assert r5.exit_code == 0 and "keepfold setup --vault" in r5.output, r5.output
    listed = run(world, "a", "devices", "list", "--json", "--vault", root)
    rows = json.loads(listed.output)
    assert rows[0]["name"] == "Laptop" and rows[1]["name"].startswith("device-")
    assert rows[0]["this_device"]
    kid = rows[1]["kid"]
    r6 = run(world, "a", "devices", "revoke", kid, "--yes", "--vault", root)
    assert r6.exit_code == 0 and "revoked device-" in r6.output
    secrets = [s for d in ("a", "b") for s in world[d].secrets()]
    for r in (r1, r2, r3, r4, r5, r6, listed):
        assert not any(s.hex() in r.output for s in secrets)
    with world["a"].on():
        assert "sync:" in (Path.home() / ".keepfold" / "config.yaml").read_text("utf-8")
    nothing = run(world, "a", "devices", "approve", "--vault", root)
    assert nothing.exit_code == 0 and "No device is waiting" in nothing.output


def test_sync_setup_refuses_a_folder_inside_the_vault(world):
    root = world["root"]
    r = run(world, "a", "sync", "setup", "--folder", str(root / "notes"), "--vault", str(root))
    assert r.exit_code == 1 and "invalid_argument" in r.output
    assert not (root / ".keepfold" / "devices.json").exists()
