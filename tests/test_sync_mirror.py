"""P1 of the sync transports: `keepfold.sync.mirror`, the rules for which relay file may be copied
or deleted where. Devices are temp homes (`sync_world`), each with its own private relay folder
and a carrier folder (a drive, a git tree) beside them: no real ~/.keepfold, no network, no
fixed ports."""

import hashlib
import json
import os
import time
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from sync_world import commit, exchange, pages, pair
from test_devicekeys import Device

from keepfold import devicekeys as dk
from keepfold.sync import bundle, engine, mirror, pairing, relay
from keepfold.sync.mirror import FolderSource, classify, merge
from keepfold.vault import Vault, VaultError

NOTE = "# Zebra\n\nstripes\n"


def dummy(folder, kid, *seqs):
    """Bundle files with any bytes: the mirror never opens a bundle."""
    for seq in seqs:
        relay.write_bytes(folder / kid / f"{seq}.bundle", f"{kid}-{seq}".encode())


def put(folder, path, data=b"x"):
    relay.write_bytes(folder.joinpath(*path.split("/")), data)


def names(folder):
    return sorted(mirror._walk(folder))


def make_net(w, base):
    net = SimpleNamespace(w=w, rel={}, kid={})
    for who in w.paths:
        net.rel[who] = base / f"rel{who}"
        with w.on(who):
            net.kid[who] = dk.my_kid()
    return net


def pull(net, who, src):
    """Merge folder `src` into `who`'s own relay."""
    with net.w.on(who):
        return merge(
            net.w.vault(who), FolderSource(src), net.rel[who], me=net.kid[who], dst_is_mine=True
        )


def push(net, who, dst):
    """Merge `who`'s own relay into a carrier folder."""
    with net.w.on(who):
        return merge(
            net.w.vault(who), FolderSource(net.rel[who]), dst, me=net.kid[who], dst_is_mine=False
        )


def carry(net, who, src, dst):
    """`who` merges `src` into the carrier `dst` (a device that holds the carrier)."""
    with net.w.on(who):
        return merge(net.w.vault(who), FolderSource(src), dst, me=net.kid[who], dst_is_mine=False)


def rounds(net, who):
    with net.w.on(who):
        return engine.sync_now(net.w.vault(who), net.rel[who])


def ack(net, who, folder, **applied):
    """`who`'s signed acks file in `folder`; `applied` maps a device letter to the number."""
    folder.mkdir(parents=True, exist_ok=True)
    with net.w.on(who):
        bundle.write_acks(
            net.w.vault(who), folder, net.kid[who], {net.kid[k]: n for k, n in applied.items()}
        )


@pytest.fixture
def net(tmp_path, root):
    """Devices a and b, paired, each with a private relay; a page `zebra` on both."""
    Vault(root).create_note("note", "zebra", {"title": "Zebra"}, NOTE)
    commit(root)
    w = pair(tmp_path / "world", root)
    commit(w.paths["b"])
    return make_net(w, tmp_path)


@pytest.fixture
def net3(net, tmp_path):
    """a, b and c: c was approved by a; b has not heard of c yet."""
    net.w.add("c", "Tablet")
    return make_net(net.w, tmp_path)


def learn(net):
    """b reads the full device list (from the pairing folder)."""
    with net.w.on("b"):
        pairing.sync_list(net.w.vault("b"), net.w.relay)


class DictSource:
    """A source held in memory, so a test can make it lie."""

    def __init__(self, data: dict, listed: dict | None = None):
        self.data, self.reads = data, []
        self.listed = listed

    def files(self):
        if self.listed is not None:
            return self.listed
        return {p: (len(b), hashlib.sha256(b).hexdigest()) for p, b in self.data.items()}

    def read(self, path, cap):
        self.reads.append(path)
        return self.data[path]

    def copy_to(self, path, out_path, cap):
        out_path.write_bytes(self.data[path])


def symlink_or_skip(link, target):
    try:
        os.symlink(target, link, target_is_directory=target.is_dir())
    except OSError, NotImplementedError:
        pytest.skip("symlinks are not allowed here")


# ---- names -------------------------------------------------------------------------------------

KID = "0123456789abcdef"


@pytest.mark.parametrize(
    "path",
    [
        "devices.json",
        f"pending/{KID}.json",
        f"{KID}/1.bundle",
        f"{KID}/4294967295.bundle",
        f"{KID}/acks.json",
        f"{KID}/snapshot.age",
        f"{KID}/snapshot.sig",
    ],
)
def test_the_allowed_names(path):
    assert classify(path) is not None


@pytest.mark.parametrize(
    "path",
    [
        "../devices.json",
        f"{KID}/../x.bundle",
        f"..\\{KID}\\1.bundle",
        f"{KID}\\1.bundle",
        f"C:/{KID}/1.bundle",
        f"/{KID}/1.bundle",
        f"{KID}/0.bundle",
        f"{KID}/01.bundle",
        f"{KID}/12345678901.bundle",
        f"{KID}/1.bundle.tmp",
        f"{KID}/1.bundle\n",
        f"{KID.upper()}/1.bundle",
        f"{KID}0/1.bundle",
        f"{KID}/sub/1.bundle",
        f"{KID}/acks.json.sync-conflict-20260101",
        f"pending/{KID}.json.tmp",
        "pending/../devices.json",
        "pending/x.json",
        "devices.json/",
        "x" * 5000,
        "",
        "notes.md",
        None,
        7,
    ],
)
def test_every_other_name_is_not_a_relay_file(path):
    assert classify(path) is None


def test_planted_names_are_ignored_and_nothing_leaves_the_destination(net, tmp_path):
    good = f"{net.kid['b']}/1.bundle"
    bad = [
        "../escape.bundle",
        f"{net.kid['b']}/../../escape.bundle",
        "..\\escape",
        "C:/escape",
        "notes.md",
        f"{net.kid['b']}/1.bundle.sync-conflict",
    ]
    src = DictSource({good: b"ok", **dict.fromkeys(bad, b"evil")})
    dst = tmp_path / "dst"
    with net.w.on("a"):
        report = merge(net.w.vault("a"), src, dst, me=net.kid["a"], dst_is_mine=True)
    assert report.copied == 1 and report.ignored == len(bad)
    assert src.reads == [good] and names(dst) == [good]
    assert not (tmp_path / "escape.bundle").exists()


def test_malformed_listings_are_ignored(net, tmp_path):
    path = f"{net.kid['b']}/1.bundle"
    for value in [(-1, "0" * 64), ("3", "x"), (3, 7), (3,), None, "ab", (True, "x")]:
        src = DictSource({}, listed={path: value})
        with net.w.on("a"):
            report = merge(net.w.vault("a"), src, tmp_path / "d", me=net.kid["a"], dst_is_mine=True)
        assert report.copied == 0 and report.ignored == 1 and src.reads == [], value


def test_links_are_never_followed(net, tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "1.bundle").write_bytes(b"secret")
    linked, src, dst = tmp_path / "linked", tmp_path / "src", tmp_path / "dst"
    linked.mkdir()
    dst.mkdir()
    kid_b = net.kid["b"]
    symlink_or_skip(linked / kid_b, outside)  # a source folder that is a link
    assert FolderSource(linked).files() == {}
    dummy(src, kid_b, 2)
    symlink_or_skip(src / kid_b / "1.bundle", outside / "1.bundle")  # a file that is a link
    assert list(FolderSource(src).files()) == [f"{kid_b}/2.bundle"]
    symlink_or_skip(dst / kid_b, outside)  # a destination folder that is a link
    with net.w.on("a"):
        report = merge(net.w.vault("a"), FolderSource(src), dst, me=net.kid["a"], dst_is_mine=True)
    assert report.copied == 0 and report.refused == 1
    assert sorted(p.name for p in outside.iterdir()) == ["1.bundle"]
    assert (outside / "1.bundle").read_bytes() == b"secret"


# ---- two private relays exchange files ---------------------------------------------------------


def test_two_private_relays_exchange_what_the_engine_needs(net):
    with net.w.on("a"):
        net.w.vault("a").create_note("note", "lion", {"title": "Lion"}, "# Lion\n\nmane\n")
    assert rounds(net, "a").sent == 1
    got = pull(net, "b", net.rel["a"])
    assert got.copied == 1 and got.list_state == "same" and not got.problems
    assert not (net.rel["b"] / relay.LIST_FILE).exists()  # the list is never file-copied
    r = rounds(net, "b")
    assert r.applied == 1 and r.pages == 1
    assert "mane" in net.w.vault("b").path_for("note", "lion").read_text("utf-8")
    back = pull(net, "a", net.rel["b"])
    assert back.copied == 1  # b's acks
    assert rounds(net, "a").pruned == 1
    assert relay.bundle_seqs(net.rel["a"], net.kid["a"]) == []
    assert pull(net, "b", net.rel["a"]).copied == 0  # nothing left to carry


def test_a_new_device_on_the_list_is_adopted_not_copied(net3):
    rounds(net3, "a")  # a publishes [a, b, c] to its relay
    report = pull(net3, "b", net3.rel["a"])
    assert report.list_state == "adopted"
    with net3.w.on("b"):
        assert len(dk.devices(net3.w.vault("b"))) == 3
    assert not (net3.rel["b"] / relay.LIST_FILE).exists()


def test_a_list_with_another_history_stops_the_merge(net, tmp_path, root):
    other = pair(tmp_path / "other", root)  # another vault family
    with net.w.on("a"):
        report = merge(
            net.w.vault("a"),
            FolderSource(other.relay),
            tmp_path / "d",
            me=net.kid["a"],
            dst_is_mine=True,
        )
    assert report.copied == 0 and report.deleted == 0 and "devices_diverged" in report.problems[0]
    assert not (tmp_path / "d").exists() or names(tmp_path / "d") == []


def test_a_vault_with_no_list_adopts_nothing(net, tmp_path, root):
    other = pair(tmp_path / "other", root)  # offers a list
    fresh = Vault(root)  # the demo vault itself has no device list
    with Device(tmp_path / "homeF").on():
        report = merge(fresh, FolderSource(other.relay), tmp_path / "d", me=None, dst_is_mine=False)
        assert dk.devices(fresh) == []
    assert report.copied == 0 and report.problems


def test_a_carrier_gets_our_list_only_when_it_is_behind(net3, tmp_path):
    carrier = tmp_path / "carrier"
    rounds(net3, "a")
    assert push(net3, "a", carrier).list_state == "written"
    with net3.w.on("a"):
        ours = dk.list_records(net3.w.vault("a"))
    assert relay.read_list(carrier) == ours
    relay.publish_list(carrier, ours[:2])  # a rolled-back copy is healed
    assert push(net3, "a", carrier).list_state == "written"
    assert relay.read_list(carrier) == ours
    (carrier / relay.LIST_FILE).write_text("not json", "utf-8")  # a damaged one too
    push(net3, "a", carrier)
    assert relay.read_list(carrier) == ours
    assert push(net3, "a", carrier).list_state == "same"


# ---- the own folder ----------------------------------------------------------------------------


def test_the_own_folder_is_never_written_or_pruned_by_a_merge(net, tmp_path):
    carrier = tmp_path / "carrier"
    kid_a, kid_b = net.kid["a"], net.kid["b"]
    dummy(carrier, kid_a, 1, 2)
    ack(net, "a", carrier, b=7)
    assert pull(net, "a", carrier).copied == 0
    assert not (net.rel["a"] / kid_a).exists()
    dummy(net.rel["a"], kid_a, 1)  # b acked it, yet only the engine prunes a's own bundles
    ack(net, "b", net.rel["a"], a=1)
    pull(net, "a", tmp_path / "empty")
    assert relay.bundle_seqs(net.rel["a"], kid_a) == [1]
    assert (net.rel["a"] / kid_b / relay.ACKS).exists()


# ---- floor: what an unacked peer still needs ---------------------------------------------------


@pytest.mark.parametrize("c_acked, kept", [(None, [1, 2, 3, 4]), (1, [2, 3, 4]), (3, [3, 4])])
def test_bundles_stay_until_every_other_live_device_has_them(net3, tmp_path, c_acked, kept):
    """b acked 2; c acked `c_acked` (nothing: it counts as 0): the floor is the lower of them."""
    src, carrier = tmp_path / "src", tmp_path / "carrier"
    kid_a = net3.kid["a"]
    dummy(src, kid_a, 3, 4)
    dummy(carrier, kid_a, 1, 2)
    ack(net3, "b", carrier, a=2)
    if c_acked is not None:
        ack(net3, "c", carrier, a=c_acked)
    carry(net3, "a", src, carrier)
    assert relay.bundle_seqs(carrier, kid_a) == kept


def test_only_what_a_peer_lacks_is_copied_and_the_rest_is_deleted(net3, tmp_path):
    src, carrier = tmp_path / "src", tmp_path / "carrier"
    kid_a = net3.kid["a"]
    dummy(src, kid_a, 1, 2, 3, 4)
    dummy(carrier, kid_a, 1, 2)
    ack(net3, "b", carrier, a=2)
    ack(net3, "c", carrier, a=3)
    report = carry(net3, "a", src, carrier)
    assert relay.bundle_seqs(carrier, kid_a) == [3, 4]  # floor is 2: 1 and 2 go, 3 and 4 come
    assert report.copied == 2 and report.deleted == 2


def test_a_lone_device_keeps_no_bundles(net, tmp_path):
    with net.w.on("a"):
        pairing.revoke(net.w.vault("a"), net.w.relay, net.kid["b"])
    carrier = tmp_path / "carrier"
    dummy(carrier, net.kid["a"], 1)
    dummy(tmp_path / "src", net.kid["a"], 2)
    carry(net, "a", tmp_path / "src", carrier)
    assert relay.bundle_seqs(carrier, net.kid["a"]) == []


# ---- acks --------------------------------------------------------------------------------------


def test_acks_are_copied_only_when_signed_and_not_older(net3, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    kid_a, kid_b = net3.kid["a"], net3.kid["b"]
    ack(net3, "b", src, a=3)
    carry(net3, "a", src, dst)
    assert bundle.read_acks(dst, kid_b, mirror_devs(net3)) == {kid_a: 3}
    ack(net3, "b", src, a=2)  # older: not copied over the newer one
    assert carry(net3, "a", src, dst).copied == 0
    ack(net3, "b", src, a=5)
    assert carry(net3, "a", src, dst).copied == 1
    assert bundle.read_acks(dst, kid_b, mirror_devs(net3)) == {kid_a: 5}


def mirror_devs(net):
    with net.w.on("a"):
        return dk.devices(net.w.vault("a"))


def test_forged_and_misattributed_acks_are_refused(net, tmp_path):
    src, dst = tmp_path / "src", tmp_path / "dst"
    kid_a, kid_b = net.kid["a"], net.kid["b"]
    ack(net, "b", src, a=3)
    doc = json.loads((src / kid_b / relay.ACKS).read_text("utf-8"))
    doc["acks"][kid_a] = 99  # edited after signing
    (src / kid_b / relay.ACKS).write_text(json.dumps(doc), "utf-8")
    report = carry(net, "a", src, dst)
    assert report.copied == 0 and not (dst / kid_b).exists()
    ack(net, "a", tmp_path / "other", b=1)  # a's acks put into b's folder
    (src / kid_b / relay.ACKS).write_bytes((tmp_path / "other" / kid_a / relay.ACKS).read_bytes())
    assert carry(net, "a", src, dst).copied == 0 and not (dst / kid_b).exists()


# ---- revoked devices ---------------------------------------------------------------------------


def test_a_revoked_devices_files_are_removed_and_never_copied(net3, tmp_path):
    kid_c = net3.kid["c"]
    with net3.w.on("a"):
        pairing.revoke(net3.w.vault("a"), net3.w.relay, kid_c)
    carrier, src = tmp_path / "carrier", tmp_path / "src"
    dummy(carrier, kid_c, 5)
    for name in (relay.ACKS, relay.SNAPSHOT, relay.SNAPSHOT_SIG):
        put(carrier, f"{kid_c}/{name}")
    put(carrier, f"{kid_c}/notes.txt")  # not a relay file: left alone
    dummy(src, kid_c, 6)
    carry(net3, "a", src, carrier)
    assert sorted(p.name for p in (carrier / kid_c).iterdir()) == ["notes.txt"]
    (carrier / kid_c / "notes.txt").unlink()
    carry(net3, "a", src, carrier)
    assert not (carrier / kid_c).exists()


# ---- pending entries ---------------------------------------------------------------------------


def test_pending_entries_travel_until_the_device_is_on_the_list(net, tmp_path):
    stage, carrier = tmp_path / "stage", tmp_path / "carrier"
    with net.w.on("a"):
        relay.publish_list(stage, dk.list_records(net.w.vault("a")))
    new = Device(tmp_path / "homeD")
    with new.on():
        asked = pairing.request(stage, "Tablet")
    kid = asked["entry"]["kid"]
    assert carry(net, "a", stage, carrier).copied == 1
    assert (carrier / "pending" / f"{kid}.json").exists()
    assert carry(net, "a", stage, carrier).copied == 0
    typed = exchange(net.w.dev["a"], net.w.vault("a"), stage, new, stage, kid)
    with net.w.on("a"):
        pairing.approve(net.w.vault("a"), stage, kid, typed)
    report = carry(net, "a", stage, carrier)
    assert not (carrier / "pending" / f"{kid}.json").exists() and report.deleted == 1


def test_pairing_challenges_and_reveals_are_relay_names_and_carried_by_the_same_rules(
    net, tmp_path
):
    assert classify(f"pending/{KID}.challenge.json").kind == "challenge"
    assert classify(f"pending/{KID}.reveal.json").kind == "reveal"
    for bad in (
        f"pending/{KID}.other.json",
        f"pending/{KID}.challenge.json.bak",
        "pending/x.reveal.json",
    ):
        assert classify(bad) is None
    h = "ab" * 32
    chal = json.dumps({"v": 2, "from": KID, "commit": h, "nonce": h, "at": "2026-12-28T10:00:00Z"})
    rev = json.dumps({"v": 2, "commit": h, "r": h, "at": "2026-12-28T10:00:01Z"})
    src = DictSource(
        {
            f"pending/{KID}.challenge.json": chal.encode(),
            f"pending/{KID}.reveal.json": rev.encode(),
            f"pending/{KID[::-1]}.challenge.json": b'{"nonce": "zz"}',  # damaged: refused
        }
    )
    dst = tmp_path / "d"
    with net.w.on("a"):
        report = merge(net.w.vault("a"), src, dst, me=net.kid["a"], dst_is_mine=True)
    assert report.copied == 2 and report.refused == 1
    assert (dst / "pending" / f"{KID}.challenge.json").read_text("utf-8") == chal


def test_a_request_that_starts_over_replaces_its_older_copy_but_never_the_reverse(net, tmp_path):
    h, dst = "ab" * 32, tmp_path / "d"
    doc = lambda at, nonce: json.dumps(  # noqa: E731
        {"v": 2, "from": KID, "commit": h, "nonce": nonce, "at": at}
    ).encode()
    now = time.time()  # inside the pairing window, or the mirror would prune it
    old, new = doc(stamp(now - 120), "11" * 32), doc(stamp(now - 60), "22" * 32)
    path = f"pending/{KID}.challenge.json"

    def run(data):
        with net.w.on("a"):
            return merge(
                net.w.vault("a"), DictSource({path: data}), dst, me=net.kid["a"], dst_is_mine=True
            )

    assert run(old).copied == 1
    assert run(new).copied == 1 and (dst / path).read_bytes() == new
    assert run(old).copied == 0 and (dst / path).read_bytes() == new


def stamp(t):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


def test_expired_pending_files_of_strangers_are_pruned_and_free_the_slots(net, tmp_path):
    """64 old pending files of unknown kids no longer block a fresh one; a listed device's folder
    and a fresh stranger entry stay."""
    dst, h = tmp_path / "d", "ab" * 32
    old = stamp(time.time() - pairing.PENDING_TTL - pairing.CLOCK_SLACK - 60)
    for i in range(mirror.PENDING_MAX):
        junk = json.dumps({"v": 2, "from": KID, "commit": h, "nonce": h, "at": old}).encode()
        put(dst, f"pending/{i:016x}.challenge.json", junk)
    fresh_at = stamp(time.time() - 10)
    fresh = json.dumps({"v": 2, "from": KID, "commit": h, "nonce": h, "at": fresh_at}).encode()
    dummy(dst, net.kid["b"], 1)
    src = DictSource({f"pending/{KID}.challenge.json": fresh})
    with net.w.on("a"):
        report = merge(net.w.vault("a"), src, dst, me=net.kid["a"], dst_is_mine=True)
    assert report.copied == 1 and (dst / "pending" / f"{KID}.challenge.json").exists()
    assert [n for n in names(dst) if n.startswith("pending/")] == [f"pending/{KID}.challenge.json"]
    assert (dst / net.kid["b"] / "1.bundle").exists()


def test_a_full_list_of_fresh_strangers_is_not_evicted(net, tmp_path):
    """Inside the window nothing is evicted: a flood cannot push out the entry being approved."""
    dst, h = tmp_path / "d", "ab" * 32
    at = stamp(time.time() - 10)
    for i in range(mirror.PENDING_MAX):
        junk = json.dumps({"v": 2, "from": KID, "commit": h, "nonce": h, "at": at}).encode()
        put(dst, f"pending/{i:016x}.challenge.json", junk)
    src = DictSource(
        {
            f"pending/{KID}.challenge.json": json.dumps(
                {"v": 2, "from": KID, "commit": h, "nonce": h, "at": at}
            ).encode()
        }
    )
    with net.w.on("a"):
        report = merge(net.w.vault("a"), src, dst, me=net.kid["a"], dst_is_mine=True)
    assert report.copied == 0 and len(names(dst)) == mirror.PENDING_MAX


def test_a_damaged_pending_entry_is_refused(net, tmp_path):
    src = DictSource({f"pending/{KID}.json": b'{"entry": 5}', f"pending/{KID[::-1]}.json": b"[1"})
    with net.w.on("a"):
        report = merge(net.w.vault("a"), src, tmp_path / "d", me=net.kid["a"], dst_is_mine=True)
    assert report.copied == 0 and report.refused == 2


# ---- the snapshot pair -------------------------------------------------------------------------


class Spy(FolderSource):
    """Records, for each call, what the destination held at that moment."""

    def __init__(self, root, dst):
        super().__init__(root)
        self.dst, self.log = dst, []

    def _seen(self, what, path):
        kid = path.split("/")[0]
        has = lambda name: (self.dst / kid / name).exists()  # noqa: E731
        self.log.append((what, path, has(relay.SNAPSHOT), has(relay.SNAPSHOT_SIG)))

    def read(self, path, cap):
        self._seen("read", path)
        return super().read(path, cap)

    def copy_to(self, path, out_path, cap):
        self._seen("copy", path)
        super().copy_to(path, out_path, cap)


def snapshot(folder, kid, age=b"AGE" * 100, sig=b'{"v":1}'):
    put(folder, f"{kid}/{relay.SNAPSHOT}", age)
    put(folder, f"{kid}/{relay.SNAPSHOT_SIG}", sig)


def test_the_snapshot_pair_is_written_age_first_and_sig_last(net, tmp_path):
    src, carrier, kid_b = tmp_path / "src", tmp_path / "carrier", net.kid["b"]
    snapshot(src, kid_b)
    snapshot(carrier, kid_b, age=b"OLD", sig=b'{"v":0}')  # a different pair is replaced
    spy = Spy(src, carrier)
    with net.w.on("a"):
        report = merge(net.w.vault("a"), spy, carrier, me=net.kid["a"], dst_is_mine=False)
    assert report.copied == 2
    copy = next(e for e in spy.log if e[0] == "copy")
    sig = next(e for e in spy.log if e[0] == "read" and e[1].endswith(".sig"))
    assert copy[3] is False  # the old .sig was gone before the .age was replaced
    assert sig[2] is True  # the .age was whole when the .sig was written
    assert (carrier / kid_b / relay.SNAPSHOT).read_bytes() == b"AGE" * 100
    assert not [p for p in (carrier / kid_b).iterdir() if p.name.startswith(".")]
    assert carry(net, "a", src, carrier).copied == 0  # the same pair is not copied again


def test_a_half_pair_or_a_stranger_gets_no_snapshot(net, tmp_path):
    src, carrier = tmp_path / "src", tmp_path / "carrier"
    put(src, f"{net.kid['b']}/{relay.SNAPSHOT}", b"AGE")  # no .sig
    snapshot(src, KID)  # a kid that is not on the list
    assert carry(net, "a", src, carrier).copied == 0


@pytest.mark.parametrize("where", ["source", "destination"])
def test_the_snapshot_is_dropped_once_that_device_has_acked(net, tmp_path, where):
    src, carrier, kid_b = tmp_path / "src", tmp_path / "carrier", net.kid["b"]
    snapshot(src, kid_b)
    snapshot(carrier, kid_b)
    ack(net, "b", src if where == "source" else carrier, a=1)
    report = carry(net, "a", src, carrier)
    assert not (carrier / kid_b / relay.SNAPSHOT).exists()
    assert not (carrier / kid_b / relay.SNAPSHOT_SIG).exists() and report.deleted >= 2


def test_a_snapshot_that_does_not_match_its_listing_is_refused(net, tmp_path):
    kid_b = net.kid["b"]
    path = f"{kid_b}/{relay.SNAPSHOT}"
    data = b"AGE" * 100
    listed = {
        path: (len(data), hashlib.sha256(data).hexdigest()),
        f"{kid_b}/{relay.SNAPSHOT_SIG}": (3, hashlib.sha256(b"sig").hexdigest()),
    }

    class Liar(DictSource):
        def copy_to(self, path, out_path, cap):
            out_path.write_bytes(b"EVIL" * 75)  # the same size, other bytes

    src = Liar({path: data, f"{kid_b}/{relay.SNAPSHOT_SIG}": b"sig"}, listed=listed)
    carrier = tmp_path / "carrier"
    with net.w.on("a"):
        report = merge(net.w.vault("a"), src, carrier, me=net.kid["a"], dst_is_mine=False)
    assert report.copied == 0 and report.refused >= 1
    assert not list((carrier / kid_b).iterdir())


# ---- a source that lies ------------------------------------------------------------------------


def test_a_source_that_lies_about_size_or_hash_is_refused(net, tmp_path):
    kid_b = net.kid["b"]
    ok, big = f"{kid_b}/1.bundle", f"{kid_b}/2.bundle"
    sha = hashlib.sha256(b"data").hexdigest()

    class Raises(DictSource):
        def read(self, path, cap):
            if path.endswith("5.bundle"):
                raise VaultError("relay_unreadable", "nope")
            return super().read(path, cap)

    listed = {
        ok: (4, sha),
        big: (relay.BUNDLE_MAX + 1, sha),  # over the cap: never read
        f"{kid_b}/3.bundle": (4, "0" * 64),  # wrong hash
        f"{kid_b}/4.bundle": (9, sha),  # wrong size
        f"{kid_b}/5.bundle": (4, sha),  # unreadable
    }
    data = dict.fromkeys(listed, b"data")
    src = Raises(data, listed=listed)
    with net.w.on("a"):
        report = merge(net.w.vault("a"), src, tmp_path / "d", me=net.kid["a"], dst_is_mine=True)
    assert report.copied == 1 and report.refused == 4
    assert big not in src.reads and names(tmp_path / "d") == [ok]
    assert not any(kid_b in p for p in report.problems)  # no name from the source in the text


def test_a_full_destination_stops_the_copies_not_the_deletions(net3, tmp_path, monkeypatch):
    src, carrier, kid_a = tmp_path / "src", tmp_path / "carrier", net3.kid["a"]
    dummy(src, kid_a, 4, 5)
    dummy(carrier, kid_a, 1)
    ack(net3, "b", carrier, a=1)
    ack(net3, "c", carrier, a=1)
    calls = []

    def full(path, data):
        calls.append(path)
        raise OSError(28, "no space left")

    monkeypatch.setattr(relay, "write_bytes", full)
    report = carry(net3, "a", src, carrier)
    assert len(calls) == 1 and report.copied == 0 and report.problems
    assert relay.bundle_seqs(carrier, kid_a) == []  # bundle 1 was acked by all and went


def test_stale_temp_files_are_swept(net, tmp_path):
    carrier, kid_b = tmp_path / "carrier", net.kid["b"]
    old, new, other = (
        carrier / kid_b / n for n in (".kfmirror-a.tmp", ".kfmirror-b.tmp", ".x.tmp")
    )
    for path in (old, new, other):
        put(carrier, f"{kid_b}/{path.name}")
    hour_ago = time.time() - 7200
    os.utime(old, (hour_ago, hour_ago))
    os.utime(other, (hour_ago, hour_ago))
    carry(net, "a", tmp_path / "empty", carrier)
    assert not old.exists() and new.exists() and other.exists()


def test_a_destination_inside_the_vault_is_refused(net):
    with net.w.on("a"), pytest.raises(VaultError) as e:
        merge(
            net.w.vault("a"),
            FolderSource(net.rel["b"]),
            net.w.paths["a"] / "relay",
            me=net.kid["a"],
            dst_is_mine=True,
        )
    assert e.value.code == "invalid_argument"


def test_the_own_relay_needs_the_device_id(net, tmp_path):
    with pytest.raises(VaultError):
        merge(None, FolderSource(tmp_path), tmp_path / "d", me=None, dst_is_mine=True)
    with pytest.raises(VaultError):
        merge(None, FolderSource(tmp_path), tmp_path / "d", me="XYZ", dst_is_mine=False)


# ---- whole flows through carriers --------------------------------------------------------------


def test_pairing_a_new_computer_through_a_drive_with_no_shared_folder(net, tmp_path):
    carrier, stage, dest = tmp_path / "drive", tmp_path / "stage", tmp_path / "vaultD"
    rounds(net, "a")
    push(net, "a", carrier)  # the list reaches the drive
    new = Device(tmp_path / "homeD")

    def on_new(src, dst):
        with new.on():
            return merge(None, FolderSource(src), dst, me=None, dst_is_mine=False)

    assert on_new(carrier, stage).list_state == "written"  # the raw list, verified
    with new.on():
        asked = pairing.request(stage, "Tablet")
    on_new(stage, carrier)  # the request reaches the drive
    assert (carrier / "pending" / f"{asked['entry']['kid']}.json").exists()
    kid = asked["entry"]["kid"]
    pull(net, "a", carrier)
    with net.w.on("a"):
        pairing.challenge(net.w.vault("a"), net.rel["a"], kid)
    push(net, "a", carrier)  # the challenge reaches the drive
    on_new(carrier, stage)
    assert (carrier / "pending" / f"{kid}.challenge.json").exists()
    with new.on():
        typed = pairing.code(stage)["code"]
    on_new(stage, carrier)  # the reveal reaches the drive
    pull(net, "a", carrier)
    assert (net.rel["a"] / "pending" / f"{kid}.reveal.json").exists()
    with net.w.on("a"):
        pairing.approve(net.w.vault("a"), net.rel["a"], kid, typed)
    push(net, "a", carrier)  # the approval and the snapshot reach the drive
    on_new(carrier, stage)
    with new.on():
        pairing.join(stage, dest)
    assert "stripes" in Vault(dest).path_for("note", "zebra").read_text("utf-8")


def test_a_device_in_the_middle_carries_bundles_it_never_needed(net3, tmp_path):
    """b meets a and c, a and c never meet: c still gets a's page, and a gets c's acks back."""
    with net3.w.on("a"):
        net3.w.vault("a").create_note("note", "lion", {"title": "Lion"}, "# Lion\n\nmane\n")
    rounds(net3, "a")
    pull(net3, "b", net3.rel["a"])
    rounds(net3, "b")
    pull(net3, "c", net3.rel["b"])  # a's bundle travelled through b's relay
    assert relay.bundle_seqs(net3.rel["c"], net3.kid["a"]) == [1]
    assert rounds(net3, "c").applied >= 1
    with net3.w.on("c"):
        assert "mane" in net3.w.vault("c").path_for("note", "lion").read_text("utf-8")
    pull(net3, "b", net3.rel["c"])  # c's acks reach b
    pull(net3, "a", net3.rel["b"])  # and then a
    assert rounds(net3, "a").pruned == 1
    assert pages(net3.w.paths["a"]) == pages(net3.w.paths["c"])


# ---- any order of merges ends the same ---------------------------------------------------------


def test_any_sequence_of_merges_settles_to_the_same_files(net3, tmp_path_factory):
    """Three relays hold their owner's bundles and signed acks; after random merges and then
    settling passes every device's acks are everywhere, a bundle above the floor is everywhere,
    one at or below it is only with its owner, and a merge repeated changes nothing."""
    learn(net3)
    letters, tmp = "abc", tmp_path_factory.mktemp("prop")
    pairs = [(x, y) for x in letters for y in letters if x != y]
    counts = st.integers(0, 4)

    def build(folder, bundles, acked):
        for who in letters:
            rel = folder / who
            dummy(rel, net3.kid[who], *range(1, bundles[who] + 1))
            ack(net3, who, rel, **{k: acked[(who, k)] for k in letters if k != who})
        return {who: folder / who for who in letters}

    def step(rel, src, dst):
        with net3.w.on(dst):
            return merge(
                net3.w.vault(dst),
                FolderSource(rel[src]),
                rel[dst],
                me=net3.kid[dst],
                dst_is_mine=True,
            )

    @settings(max_examples=25, deadline=None)
    @given(
        bundles=st.fixed_dictionaries(dict.fromkeys(letters, counts)),
        acked=st.fixed_dictionaries({(x, y): counts for x in letters for y in letters if x != y}),
        order=st.lists(st.sampled_from(pairs), max_size=10),
    )
    def prop(bundles, acked, order):
        # an ack cannot be above what the other device wrote
        acked = {(x, y): min(n, bundles[y]) for (x, y), n in acked.items()}
        folder = tmp / f"ex{len(list(tmp.iterdir()))}"
        rel = build(folder, bundles, acked)
        own = {who: names(rel[who]) for who in letters}
        for src, dst in order + pairs + pairs:
            step(rel, src, dst)
        for src, dst in pairs:
            again = step(rel, src, dst)
            assert again.copied == 0 and again.deleted == 0
        for who in letters:
            assert set(own[who]) <= set(names(rel[who]))  # nobody lost its own files
        for owner in letters:
            floor = min(acked[(x, owner)] for x in letters if x != owner)
            kid = net3.kid[owner]
            for holder in letters:
                have = {
                    int(p.split("/")[1].split(".")[0])
                    for p in names(rel[holder])
                    if p.startswith(kid) and p.endswith(".bundle")
                }
                above = {n for n in range(1, bundles[owner] + 1) if n > floor}
                assert have == (set(range(1, bundles[owner] + 1)) if holder == owner else above)
                acks_file = rel[holder] / net3.kid[owner] / relay.ACKS
                assert (
                    acks_file.read_bytes()
                    == (rel[owner] / net3.kid[owner] / relay.ACKS).read_bytes()
                )

    prop()
