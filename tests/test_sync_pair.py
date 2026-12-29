"""O3: pairing a new device through a sealed relay folder. Devices are temp homes with the file
credential store (`test_devicekeys.Device`); the first one's vault is the `root` fixture, the
relay and the new device's vault are temp folders. No real ~/.keepfold, no network."""

import hashlib
import json
import random
from pathlib import Path

import pytest
from conftest import has_plain_magic
from sync_world import exchange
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


def start_waiting(w):
    """A sets sync up; B asks and waits for A's challenge: nothing is shown yet."""
    with w["a"].on():
        pairing.setup(Vault(w["root"]), w["relay"], "Laptop")
    with w["b"].on():
        return pairing.request(w["relay"], "Phone")


def shown(w, asked):
    """A answers with its challenge, B reveals and shows its code."""
    return exchange(w["a"], Vault(w["root"]), w["relay"], w["b"], w["relay"], asked["entry"]["kid"])


def start(w):
    """B asked and A answered: the request, and the code B shows (`asked["code"]`)."""
    asked = start_waiting(w)
    return {**asked, "code": shown(w, asked)}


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
    with pytest.raises(VaultError) as e:  # a slip spends the attempt: both start again
        approve(world, asked)
    assert code(e) == "pairing_challenge"
    with world["b"].on():
        again = pairing.request(world["relay"], "Phone")
    approve(world, again, shown(world, again))
    assert (world["relay"] / kid / "snapshot.age").is_file()


def test_five_wrong_codes_delete_the_entry_and_lock_it(world):
    asked = start(world)
    kid = asked["entry"]["kid"]
    f = tries_file(world)
    doc = hexdoc(f)
    doc[kid]["n"] = pairing.MAX_TRIES - 1  # four slips (each spent a challenge) already
    f.write_text(json.dumps(doc), "utf-8")
    wrong = f"{(int(asked['code']) + 1) % 10**6:06d}"
    with pytest.raises(VaultError) as e:
        approve(world, asked, wrong)
    assert code(e) == "pairing_code"
    assert not relay.pending_path(world["relay"], kid).exists()
    with world["b"].on():
        again = pairing.request(world["relay"], "Phone")  # the new device asks again at once
    with pytest.raises(VaultError) as e:
        approve(world, again, "123456")  # and even a right code is refused while locked
    assert code(e) == "pairing_locked"
    with world["a"].on():
        assert len(dk.devices(Vault(world["root"]))) == 1


def test_an_old_request_is_refused_and_a_fresh_one_works(world):
    asked = start(world)
    with pytest.raises(VaultError) as e:
        approve(world, asked, now=pairing.time.time() + pairing.PENDING_TTL + 60)
    assert code(e) == "pairing_expired"
    with world["b"].on():
        again = pairing.request(world["relay"], "Phone")
    approve(world, again, shown(world, again))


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
        approve(world, asked)  # the commitment covers the keys: the request changed
    assert code(e) == "pairing_changed"
    with world["a"].on():
        assert len(dk.devices(Vault(world["root"]))) == 1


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
    with pytest.raises(
        VaultError
    ) as e:  # the old request has no challenge left, so nothing is added
        approve(world, asked)
    assert code(e) == "pairing_challenge"
    with (
        world["b"].on(),
        pytest.raises(VaultError) as e,
    ):  # B reads the revocation, then cannot sign
        pairing.approve(Vault(world["dest"]), world["relay"], c_asked["entry"]["kid"], "000000")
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
    r2 = run(world, "b", "devices", "pair", "--folder", folder, "--name", "Phone", "--wait", "0")
    assert r2.exit_code == 0 and "Waiting for device-" in r2.output and "Code:" not in r2.output
    r2a = run(
        world, "a", "devices", "approve", "--wait", "0", "--vault", root
    )  # issues the challenge
    assert r2a.exit_code == 0 and "Waiting for" in r2a.output, r2a.output
    r2b = run(world, "b", "devices", "pair", "--folder", folder, "--name", "Phone", "--wait", "0")
    assert r2b.exit_code == 0 and "Code: " in r2b.output, r2b.output
    assert "Keep it to yourself" not in r2b.output and "only on device-" in r2b.output
    typed = r2b.output.split("Code: ")[1][:6]
    r3 = run(world, "a", "devices", "approve", "--code", "000000", "--wait", "0", "--vault", root)
    assert r3.exit_code == 1 and "pairing_code" in r3.output
    # the slip spent that attempt: both start again
    run(world, "b", "devices", "pair", "--folder", folder, "--name", "Phone", "--wait", "0")
    run(world, "a", "devices", "approve", "--wait", "0", "--vault", root)
    r2c = run(world, "b", "devices", "pair", "--folder", folder, "--name", "Phone", "--wait", "0")
    typed = r2c.output.split("Code: ")[1][:6]
    r4 = run(world, "a", "devices", "approve", "--code", typed, "--wait", "0", "--vault", root)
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
    for r in (r1, r2, r2a, r2b, r3, r4, r5, r6, listed):
        assert not any(s.hex() in r.output for s in secrets)
    with world["a"].on():
        assert "sync:" in (Path.home() / ".keepfold" / "config.yaml").read_text("utf-8")
    nothing = run(world, "a", "devices", "approve", "--wait", "0", "--vault", root)
    assert nothing.exit_code == 0 and "No device is waiting" in nothing.output


def test_sync_setup_refuses_a_folder_inside_the_vault(world):
    root = world["root"]
    r = run(world, "a", "sync", "setup", "--folder", str(root / "notes"), "--vault", str(root))
    assert r.exit_code == 2 and "invalid_argument" in r.output
    assert not (root / ".keepfold" / "devices.json").exists()


# ---- v2: commit, challenge, reveal -------------------------------------------------------------

V1_LABEL = b"keepfold pairing code v1\0"


def v1_code(a: dict, b: dict) -> str:
    """The old code (public keys only), as the shipped v1 computed it."""
    pair = sorted((bytes.fromhex(x["sign_pub"]), bytes.fromhex(x["seal_pub"])) for x in (a, b))
    d = hashlib.sha256(V1_LABEL + b"".join(s for s, _ in pair) + b"".join(k for _, k in pair))
    return f"{int.from_bytes(d.digest()[:4], 'big') % 10**6:06d}"


def a_entry(w) -> dict:
    with w["a"].on():
        return dk.my_entry("Laptop")


def tries_file(w, who="a") -> Path:
    return w[who].home / ".keepfold" / "pairing-attempts.json"


def challenge(w, kid, **kw):
    with w["a"].on():
        return pairing.challenge(Vault(w["root"]), w["relay"], kid, **kw)


def show(w, **kw):
    with w["b"].on():
        return pairing.code(w["relay"], **kw)


def hexdoc(path: Path) -> dict:
    return json.loads(path.read_text("utf-8"))


def test_the_new_device_shows_no_code_until_the_challenge_arrives(world):
    asked = start_waiting(world)
    assert "code" not in asked and asked["waiting"] is True
    assert show(world) == {"waiting": True, "approver": asked["approver"], "entry": asked["entry"]}
    challenge(world, asked["entry"]["kid"])
    assert len(show(world)["code"]) == 6


def test_the_request_carries_a_commitment_and_the_relay_never_holds_the_secret(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    doc = hexdoc(relay.pending_path(world["relay"], kid))
    assert doc["v"] == 2 and len(doc["commit"]) == 64
    typed = shown(world, asked)
    reveal = hexdoc(world["relay"] / "pending" / f"{kid}.reveal.json")
    assert reveal["commit"] == doc["commit"]
    assert dk.pairing_commit(asked["entry"], bytes.fromhex(reveal["r"])) == doc["commit"]
    # a request is not a pending kid of its own: the challenge and reveal files are not kids
    assert relay.pending_kids(world["relay"]) == [kid] and len(typed) == 6


def test_a_challenge_is_reused_for_the_same_request_and_replaced_for_a_new_one(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    challenge(world, kid)
    first = (world["relay"] / "pending" / f"{kid}.challenge.json").read_bytes()
    challenge(world, kid)  # a reload of the screen: no new number
    assert (world["relay"] / "pending" / f"{kid}.challenge.json").read_bytes() == first
    assert hexdoc(tries_file(world))["_issued"].__len__() == 1


@pytest.mark.slow
def test_the_grinding_attack_of_v1_is_refused(world):
    """M watches B's request, grinds a seal key until the old code (public keys only) equals the
    one B would have shown, and posts its own request. Under v1 that was an added device."""
    asked = start_waiting(world)
    g, a = asked["entry"], a_entry(world)
    want = v1_code(g, a)
    with Device(world["tmp"] / "homeM").on():
        mine = dk.my_entry("Mallory")
    i = 0
    while v1_code({**mine, "seal_pub": f"{i:064x}"}, a) != want:  # ~10^6 tries, no keys needed
        i += 1
    forged = {**mine, "seal_pub": f"{i:064x}"}
    pending = world["relay"] / "pending"
    relay.pending_path(world["relay"], g["kid"]).unlink()  # M deletes B's request
    # (1) the old format, no commitment: the host refuses it outright
    old = {"v": 1, "entry": forged, "to": a["kid"], "at": pairing._now_iso(pairing.time.time())}
    relay.write_json(relay.pending_path(world["relay"], forged["kid"]), old)
    for call in (
        lambda: challenge(world, forged["kid"]),
        lambda: approve(world, {"entry": forged}, want),
    ):
        with pytest.raises(VaultError) as e:
            call()
        assert code(e) == "pairing_version"
    # (2) a v2 request with a commitment: the code B shows (typed on A) does not fit M's
    r_m = bytes(range(32))
    new = {**old, "v": 2, "commit": dk.pairing_commit(forged, r_m)}
    relay.write_json(relay.pending_path(world["relay"], forged["kid"]), new)
    challenge(world, forged["kid"])
    relay.write_json(
        pending / f"{forged['kid']}.reveal.json", {"v": 2, "commit": new["commit"], "r": r_m.hex()}
    )
    with pytest.raises(VaultError) as e:
        approve(world, {"entry": forged}, want)
    assert code(e) == "pairing_code"
    with world["a"].on():
        assert len(dk.devices(Vault(world["root"]))) == 1


def test_a_nonce_swapped_in_the_folder_is_ignored_by_the_host(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    challenge(world, kid)
    path = world["relay"] / "pending" / f"{kid}.challenge.json"
    doc = hexdoc(path)
    stored = hexdoc(tries_file(world))[kid]["nonce"]
    assert doc["nonce"] == stored
    path.write_text(json.dumps({**doc, "nonce": "ab" * 32}), "utf-8")  # M picks the nonce B sees
    typed = show(world)["code"]
    with pytest.raises(VaultError) as e:
        approve(world, asked, typed)  # A computes from the number it kept, not the folder's
    assert code(e) == "pairing_code"
    with world["a"].on():
        assert len(dk.devices(Vault(world["root"]))) == 1


def test_a_reveal_that_does_not_open_the_commitment_is_refused(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    typed = shown(world, asked)
    path = world["relay"] / "pending" / f"{kid}.reveal.json"
    path.write_text(json.dumps({**hexdoc(path), "r": "cd" * 32}), "utf-8")
    with pytest.raises(VaultError) as e:
        approve(world, asked, typed)
    assert code(e) == "pairing_changed"
    with world["a"].on():
        assert len(dk.devices(Vault(world["root"]))) == 1
    assert not (world["relay"] / kid / "snapshot.age").exists()


def test_a_reveal_for_another_commitment_is_not_a_reveal_yet(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    challenge(world, kid)
    relay.write_json(
        world["relay"] / "pending" / f"{kid}.reveal.json",
        {"v": 2, "commit": "0" * 64, "r": "00" * 32},
    )
    with pytest.raises(VaultError) as e:
        approve(world, asked, "123456")
    assert code(e) == "pairing_waiting"


def test_no_reveal_yet_is_waiting_and_counts_no_try(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    challenge(world, kid)
    for _ in range(pairing.MAX_TRIES + 2):
        with pytest.raises(VaultError) as e:
            approve(world, asked, "123456")
        assert code(e) == "pairing_waiting"
    assert relay.pending_path(world["relay"], kid).exists()
    assert hexdoc(tries_file(world))[kid].get("n", 0) == 0
    assert len(show(world)["code"]) == 6  # and the pairing still works


def test_approve_without_a_challenge_is_refused(world):
    asked = start_waiting(world)
    with pytest.raises(VaultError) as e:
        approve(world, asked, "123456")
    assert code(e) == "pairing_challenge"


def test_the_host_issues_three_challenges_in_half_an_hour_over_all_requests(world):
    with world["a"].on():
        pairing.setup(Vault(world["root"]), world["relay"], "Laptop")
    kids = []
    t0 = pairing.time.time()
    for i in range(4):  # M floods fake requests, and B among them (the last one comes later)
        with Device(world["tmp"] / f"home{i}").on():
            at = t0 + (900 if i == 3 else 0)
            kids.append(pairing.request(world["relay"], "Phone", now=at)["entry"]["kid"])
    for kid in kids[:3]:
        challenge(world, kid, now=t0)
    with pytest.raises(VaultError) as e:
        challenge(world, kids[3], now=t0 + 910)
    assert code(e) == "pairing_busy"
    challenge(world, kids[0], now=t0 + 20)  # a reload of one already answered costs nothing
    assert not (world["relay"] / "pending" / f"{kids[3]}.challenge.json").exists()
    challenge(world, kids[3], now=t0 + pairing.CHALLENGE_WINDOW + 1)  # the window moved on


def test_a_version_1_request_is_refused_with_the_update_hint(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    path = relay.pending_path(world["relay"], kid)
    doc = hexdoc(path)
    old = {k: v for k, v in doc.items() if k not in ("commit",)} | {"v": 1}
    path.write_text(json.dumps(old), "utf-8")
    for call in (lambda: challenge(world, kid), lambda: approve(world, asked, "123456")):
        with pytest.raises(VaultError) as e:
            call()
        assert code(e) == "pairing_version" and "Update Keepfold on the new computer" in str(
            e.value
        )
    with world["a"].on():
        assert [w["v"] for w in pairing.waiting(world["relay"])] == [1]
    assert not (world["relay"] / "pending" / f"{kid}.challenge.json").exists()


def test_the_new_device_reveals_once_and_ignores_a_later_challenge(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    first = shown(world, asked)
    reveal = world["relay"] / "pending" / f"{kid}.reveal.json"
    saved = reveal.read_bytes()
    chal = world["relay"] / "pending" / f"{kid}.challenge.json"
    chal.write_text(json.dumps({**hexdoc(chal), "nonce": "ef" * 32}), "utf-8")  # a second challenge
    again = show(world)
    assert again["code"] == first and reveal.read_bytes() == saved


def test_the_new_device_ignores_a_challenge_for_another_request(world):
    asked = start_waiting(world)
    kid = asked["entry"]["kid"]
    relay.write_json(
        world["relay"] / "pending" / f"{kid}.challenge.json",
        {
            "v": 2,
            "from": asked["approver"]["kid"],
            "commit": "1" * 64,
            "nonce": "22" * 32,
            "at": "x",
        },
    )
    assert show(world)["waiting"] is True
    assert not (world["relay"] / "pending" / f"{kid}.reveal.json").exists()


def test_a_request_that_changed_after_the_challenge_is_refused(world):
    asked = start(world)
    with world["b"].on():  # B starts over (lost its state): a new secret, a new commitment
        (Path.home() / ".keepfold" / "pairing-request.json").unlink()
        pairing.request(world["relay"], "Phone")
    with pytest.raises(VaultError) as e:
        approve(world, asked)
    assert code(e) == "pairing_changed"


def test_an_old_challenge_is_refused(world):
    asked = start(world)
    f = tries_file(world)
    doc = hexdoc(f)
    doc[asked["entry"]["kid"]]["at"] -= pairing.PENDING_TTL + 5
    f.write_text(json.dumps(doc), "utf-8")
    with pytest.raises(VaultError) as e:
        approve(world, asked)
    assert code(e) == "pairing_challenge"


def test_join_refuses_a_list_that_a_stranger_signed(world):
    """M answers B with its own list, where B is added by M: not by the device B asked."""
    asked = start_waiting(world)
    entry = asked["entry"]
    other = world["tmp"] / "mvault"
    other.mkdir()
    with Device(world["tmp"] / "homeM").on():
        dk.enrol(Vault(other), "Mallory")
        mine = dk.my_entry("Mallory")
        dk.approve(
            Vault(other),
            entry,
            dk.pairing_code2(entry, mine, bytes(32), bytes(32)),
            bytes(32),
            bytes(32),
        )
        fake = dk.list_records(Vault(other))
    relay.publish_list(world["relay"], fake)  # M overwrote the list; B is on it, added_by M
    with world["b"].on(), pytest.raises(VaultError) as e:
        pairing.join(world["relay"], world["dest"])
    assert code(e) == "pairing_list" and not world["dest"].exists()


def test_join_refuses_when_this_computer_never_asked(world):
    approve(world, start(world))
    with world["b"].on():
        (Path.home() / ".keepfold" / "pairing-request.json").unlink()
        with pytest.raises(VaultError) as e:
            pairing.join(world["relay"], world["tmp"] / "again")
    assert code(e) == "pairing_list"


def test_a_finished_pairing_leaves_no_challenge_nor_request_state(world):
    asked = joined(world)
    kid = asked["entry"]["kid"]
    assert sorted(p.name for p in (world["relay"] / "pending").iterdir()) == []
    assert kid not in hexdoc(tries_file(world))
    assert not (world["b"].home / ".keepfold" / "pairing-request.json").exists()


def test_revoke_removes_the_challenge_and_reveal_of_the_device(world):
    asked = start(world)
    kid = asked["entry"]["kid"]
    approve(world, asked)
    pend = world["relay"] / "pending"
    pend.mkdir(exist_ok=True)
    for tail in ("challenge", "reveal"):
        (pend / f"{kid}.{tail}.json").write_text("{}", "utf-8")
    with world["a"].on():
        pairing.revoke(Vault(world["root"]), world["relay"], kid)
    assert sorted(p.name for p in pend.iterdir()) == []


def test_no_pairing_state_lands_in_the_real_home(world, monkeypatch):
    real = Path.home()
    before = (
        sorted(p.name for p in (real / ".keepfold").glob("pairing-*"))
        if (real / ".keepfold").exists()
        else []
    )
    joined(world)
    after = (
        sorted(p.name for p in (real / ".keepfold").glob("pairing-*"))
        if (real / ".keepfold").exists()
        else []
    )
    assert before == after


@pytest.mark.slow
def test_a_man_in_the_middle_with_the_whole_folder_is_never_accepted(world):
    """M controls the folder: it deletes B's request, posts its own, answers B with a nonce of
    its choice, and reveals. The person types what B shows. 200 seeded runs: A never adds M."""
    with world["a"].on():
        pairing.setup(Vault(world["root"]), world["relay"], "Laptop")
    a, pend = a_entry(world), world["relay"] / "pending"
    for seed in range(200):
        rng = random.Random(seed)
        t = 1.0e9 + seed * 4000  # every run in its own half-hour window, so the cap never stops M
        g_dev = Device(world["tmp"] / f"homeG{seed}")
        m_dev = Device(world["tmp"] / f"homeM{seed}")
        with g_dev.on():
            g = pairing.request(world["relay"], "Phone", now=t)
        with m_dev.on():
            m = dk.my_entry("Mallory")
        relay.pending_path(world["relay"], g["entry"]["kid"]).unlink()
        r_m = rng.randbytes(32)
        doc = {
            "v": 2,
            "entry": m,
            "to": a["kid"],
            "at": pairing._now_iso(t),
            "commit": dk.pairing_commit(m, r_m),
        }
        relay.write_json(relay.pending_path(world["relay"], m["kid"]), doc)
        challenge(world, m["kid"], now=t)
        reveal = {"v": 2, "commit": doc["commit"], "r": r_m.hex()}
        relay.write_json(pend / f"{m['kid']}.reveal.json", reveal)
        chosen = {  # M's own pick of the nonce B sees
            "v": 2,
            "from": a["kid"],
            "commit": hexdoc_commit(g_dev),
            "nonce": rng.randbytes(32).hex(),
            "at": "x",
        }
        relay.write_json(pend / f"{g['entry']['kid']}.challenge.json", chosen)
        with g_dev.on():
            typed = pairing.code(world["relay"], now=t)["code"]
        with pytest.raises(VaultError) as e, world["a"].on():
            pairing.approve(Vault(world["root"]), world["relay"], m["kid"], typed, now=t)
        assert code(e) == "pairing_code", seed
    with world["a"].on():
        assert len(dk.devices(Vault(world["root"]))) == 1


def hexdoc_commit(dev) -> str:
    return json.loads((dev.home / ".keepfold" / "pairing-request.json").read_text("utf-8"))[
        "commit"
    ]
