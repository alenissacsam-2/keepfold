"""R74: the OS credential store. Each backend runs against a fake of the OS layer (no real
keychain is touched), the redaction keys move into the store without ever being lost, and one
real round trip runs only with KEEPFOLD_REAL_KEYCHAIN=1."""

import base64
import ctypes
import os
import shlex
import sys
import threading
import time

import pytest

from keepfold import credstore, doctor, tombstone
from keepfold.vault import VaultError

NAME = "redaction-keys"
K1, K2, K3 = (bytes([i]) * tombstone.KEY_BYTES for i in (1, 2, 3))


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    """No store chosen yet, and none left behind for another test."""
    monkeypatch.setattr(credstore, "_BACKEND", None)
    tombstone._KEYS.clear()
    yield
    tombstone._KEYS.clear()


def _no_secret(secret: bytes, *texts) -> None:
    for t in texts:
        t = t if isinstance(t, bytes) else str(t).encode()
        assert secret not in t and base64.b64encode(secret) not in t


# ---- macOS ------------------------------------------------------------------------------------


class FakeSecurity:
    """The `security` tool: records every call, keeps the items it was told to add."""

    def __init__(self):
        self.calls, self.items = [], {}

    def __call__(self, argv, stdin):
        self.calls.append((list(argv), stdin))
        if argv[1:] == ["-i"]:
            cmd = shlex.split(stdin.decode())
            assert cmd[0] == "add-generic-password"
            self.items[(cmd[cmd.index("-s") + 1], cmd[cmd.index("-a") + 1])] = cmd[
                cmd.index("-w") + 1
            ].encode()
            return 0, b"", ""
        key = (argv[argv.index("-s") + 1], argv[argv.index("-a") + 1])
        if key not in self.items:
            return (
                44,
                b"",
                "security: SecKeychainSearchCopyNext: The specified item could not "
                "be found in the keychain.",
            )
        if argv[1] == "delete-generic-password":
            del self.items[key]
            return 0, b"", ""
        return 0, self.items[key] + b"\n", ""


def test_the_mac_keychain_takes_the_secret_on_stdin_and_never_in_argv():
    run = FakeSecurity()
    kc = credstore.MacKeychain(run)
    secret = os.urandom(32)
    assert kc.get(NAME) is None  # exit 44: not found, not an error
    kc.put(NAME, secret)
    assert kc.get(NAME) == secret
    assert kc.delete(NAME) is True and kc.delete(NAME) is False and kc.get(NAME) is None
    for argv, _ in run.calls:
        _no_secret(secret, " ".join(argv))
    ((argv, stdin),) = [c for c in run.calls if c[0][1:] == ["-i"]]
    assert argv[0] == "security" and base64.b64encode(secret) in stdin
    assert [c[0][1] for c in run.calls if c[0][1:] != ["-i"]][:1] == ["find-generic-password"]
    assert f"-s {credstore.SERVICE} -a {NAME}".encode() in stdin


def test_a_mac_keychain_failure_is_a_plain_error_without_the_secret():
    secret = os.urandom(32)
    leaky = base64.b64encode(secret).decode()
    kc = credstore.MacKeychain(lambda a, s: (1, b"", f"security: could not add {leaky}\nmore"))
    with pytest.raises(VaultError) as e:
        kc.put(NAME, secret)
    _no_secret(secret, str(e.value))
    with pytest.raises(VaultError, match="cannot read"):
        credstore.MacKeychain(lambda a, s: (36, b"", "denied")).get(NAME)
    with pytest.raises(VaultError, match="damaged"):
        credstore.MacKeychain(lambda a, s: (0, b"not base64!", "")).get(NAME)


# ---- Linux ------------------------------------------------------------------------------------


class FakeSecretTool:
    def __init__(self):
        self.calls, self.items = [], {}

    def __call__(self, argv, stdin):
        self.calls.append((list(argv), stdin))
        key = tuple(argv[argv.index("service") :])
        if argv[1] == "store":
            self.items[key] = stdin
            return 0, b"", ""
        if key not in self.items:
            return (1, b"", "") if argv[1] == "lookup" else (0, b"", "")
        if argv[1] == "clear":
            del self.items[key]
            return 0, b"", ""
        return 0, self.items[key], ""  # lookup prints the secret, no newline


def test_the_secret_service_reads_the_secret_from_stdin_and_never_in_argv():
    run = FakeSecretTool()
    ss = credstore.SecretService(run)
    secret = os.urandom(32)
    assert ss.get(NAME) is None  # exit 1, no output: not found
    ss.put(NAME, secret)
    assert ss.get(NAME) == secret
    assert ss.delete(NAME) is True and ss.delete(NAME) is False
    for argv, _ in run.calls:
        _no_secret(secret, " ".join(argv))
    store = next(c for c in run.calls if c[0][1] == "store")
    assert store[1] == base64.b64encode(secret)
    assert store[0][-4:] == ["service", credstore.SERVICE, "account", NAME]


def test_a_secret_service_error_is_not_taken_for_not_found():
    ss = credstore.SecretService(lambda a, s: (1, b"", "Cannot autolaunch D-Bus"))
    with pytest.raises(VaultError, match="Cannot autolaunch"):
        ss.get(NAME)


# ---- Windows ----------------------------------------------------------------------------------


class FakeAdvapi:
    """advapi32's Cred calls over a dict, with real ctypes structures."""

    def __init__(self):
        self.items, self.err, self.written, self.keep = {}, 0, [], []
        self.be = None

    def CredWriteW(self, p, flags):  # noqa: N802
        c = p.contents
        self.written.append((c.TargetName, c.UserName, c.Type, c.Persist))
        self.items[c.TargetName] = ctypes.string_at(c.CredentialBlob, c.CredentialBlobSize)
        return 1

    def CredReadW(self, target, typ, flags, out):  # noqa: N802
        if target not in self.items:
            self.err = 1168
            return 0
        blob = self.items[target]
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = self.be.Cred(
            CredentialBlobSize=len(blob),
            CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)),
        )
        self.keep += [buf, cred]
        out[0] = ctypes.pointer(cred)
        return 1

    def CredDeleteW(self, target, typ, flags):  # noqa: N802
        if target not in self.items:
            self.err = 1168
            return 0
        del self.items[target]
        return 1

    def CredFree(self, p):  # noqa: N802
        pass


def _win():
    api = FakeAdvapi()
    be = credstore.WindowsCredentialManager(api, lambda: api.err)
    api.be = be
    be._load()
    return be, api


def test_credential_manager_calls_and_not_found():
    be, api = _win()
    secret = os.urandom(32)
    assert be.get(NAME) is None  # ERROR_NOT_FOUND
    be.put(NAME, secret)
    assert api.written == [(f"{credstore.SERVICE}/{NAME}", NAME, 1, 2)]  # generic, local machine
    assert api.items[f"{credstore.SERVICE}/{NAME}"] == base64.b64encode(secret)
    assert be.get(NAME) == secret
    assert be.delete(NAME) is True and be.delete(NAME) is False and be.get(NAME) is None
    api.err = 5
    api.CredDeleteW = lambda *a: 0
    with pytest.raises(VaultError, match="error 5"):
        be.delete(NAME)


def test_credential_manager_refuses_a_too_big_secret_and_writes_nothing():
    be, api = _win()
    be.put(NAME, bytes(1920))  # 2560 bytes of base64: the most the OS takes
    api.written.clear()
    big = os.urandom(1921)
    with pytest.raises(VaultError, match="too big") as e:
        be.put(NAME, big)
    _no_secret(big, str(e.value))
    assert api.written == []


# ---- the choice -------------------------------------------------------------------------------


def test_the_file_is_chosen_when_the_tool_is_missing(monkeypatch):
    monkeypatch.delenv("PYTEST_CURRENT_TEST")  # a test run is otherwise given the file
    monkeypatch.setattr(credstore.shutil, "which", lambda t: None)
    for platform, tool in (("linux", "secret-tool"), ("darwin", "security")):
        got = credstore.choose(platform)
        assert isinstance(got, credstore.FileStore) and tool in got.reason
    monkeypatch.setattr(credstore.shutil, "which", lambda t: f"/usr/bin/{t}")
    monkeypatch.delenv("DBUS_SESSION_BUS_ADDRESS", raising=False)
    monkeypatch.setattr(credstore, "_bus_up", lambda: False)
    assert "bus" in credstore.choose("linux").reason  # a headless server
    monkeypatch.setattr(credstore, "_bus_up", lambda: True)
    assert isinstance(credstore.choose("linux"), credstore.SecretService)
    assert isinstance(credstore.choose("darwin"), credstore.MacKeychain)
    assert isinstance(credstore.choose("win32"), credstore.WindowsCredentialManager)


def test_a_test_run_never_gets_the_real_store():
    assert isinstance(credstore.choose("win32"), credstore.FileStore)
    assert credstore.backend() == "file" and credstore.why()


def test_a_bad_name_is_refused():
    with pytest.raises(VaultError, match="name"):
        credstore.MacKeychain(FakeSecurity()).get('x" -w "y')


def test_the_file_store_round_trips_and_renames_never_over_a_copy(tmp_path):
    f = credstore.FileStore()
    assert f.get("t-one") is None and f.delete("t-one") is False
    f.put("t-one", b"abc")
    assert f.get("t-one") == b"abc"
    assert f.migrated("t-one") and f.get("t-one") is None
    f.put("t-one", b"def")
    assert f.migrated("t-one")
    p = credstore.file_path("t-one")
    assert sorted(x.name for x in p.parent.glob("t-one.key*")) == [
        "t-one.key.migrated",
        "t-one.key.migrated.1",
    ]
    assert f.migrated("t-one") is False  # nothing left to rename


# ---- the redaction keys move into the store ---------------------------------------------------


class Mem:
    """A store in memory; `fail_put` and `drop_put` make it fail loudly or silently."""

    label, reason = "Test store", ""

    def __init__(self, items=None, fail_put=False, drop_put=False):
        self.items, self.fail_put, self.drop_put = dict(items or {}), fail_put, drop_put
        self.file_at_get, self.owner = [], threading.get_ident()

    def get(self, name):
        if threading.get_ident() == self.owner:  # this test's own reads, not a stray thread's
            self.file_at_get.append(credstore.file_path(name).exists())
        return self.items.get(name)

    def put(self, name, data):
        if self.fail_put:
            raise VaultError(credstore.CODE, "The test store refused it.")
        if not self.drop_put:
            self.items[name] = data

    def delete(self, name):
        return self.items.pop(name, None) is not None


def _file(*keys):
    credstore.FileStore().put(NAME, b"".join(keys))
    # A thread an earlier test of this worker left behind can ask `tombstone.keys()` (it follows
    # the patched Path.home, so it reads this test's home) before the file is here, and its
    # empty answer then stays for RESTAT_S. Drop it: the file is what this test brings.
    tombstone._KEYS.clear()


def _migrated():
    p = tombstone.key_file()
    return sorted(x.name for x in p.parent.glob(p.name + ".migrated*"))


def test_a_key_file_with_two_keys_moves_into_the_store_after_a_read_back():
    mem = Mem()
    credstore.use(mem)
    _file(K1, K2)
    assert tombstone.keys() == (K1, K2)
    assert mem.items[NAME] == K1 + K2
    assert not tombstone.key_file().exists() and _migrated() == ["redaction.key.migrated"]
    # the file was still there when the store was read back, and the renamed copy opens as before
    assert mem.file_at_get[:2] == [True, True]
    assert tombstone.keys() == (K1, K2)


def test_a_failing_put_leaves_the_file_and_keeps_the_keys():
    mem = Mem(fail_put=True)
    credstore.use(mem)
    _file(K1, K2)
    assert tombstone.keys() == (K1, K2)
    assert tombstone.key_file().exists() and _migrated() == [] and NAME not in mem.items


def test_a_put_that_reads_back_differently_leaves_the_file():
    credstore.use(Mem(drop_put=True))  # says yes, keeps nothing
    _file(K1)
    assert tombstone.keys() == (K1,)
    assert tombstone.key_file().exists() and _migrated() == []


def test_the_store_and_a_file_give_the_union_store_first():
    mem = Mem({NAME: K2 + K3})
    credstore.use(mem)
    _file(K1, K2)  # a second device's keys, or a restore
    assert tombstone.keys() == (K2, K3, K1)
    assert mem.items[NAME] == K2 + K3 + K1
    assert not tombstone.key_file().exists() and _migrated() == ["redaction.key.migrated"]


def test_a_file_the_store_already_holds_is_only_renamed():
    mem = Mem({NAME: K1 + K2})
    credstore.use(mem)
    _file(K2)
    assert tombstone.keys() == (K1, K2) and mem.items[NAME] == K1 + K2
    assert _migrated() == ["redaction.key.migrated"]


def test_a_damaged_store_is_never_replaced():
    mem = Mem({NAME: b"short"})
    credstore.use(mem)
    _file(K1)
    with pytest.raises(VaultError, match="damaged"):
        tombstone.keys()
    assert mem.items[NAME] == b"short" and tombstone.key_file().exists()


def test_a_damaged_file_is_left_when_the_store_has_the_keys():
    credstore.use(Mem({NAME: K1}))
    tombstone.key_file().parent.mkdir(parents=True)
    credstore.FileStore().put(NAME, b"damaged")
    assert tombstone.keys() == (K1,)
    assert tombstone.key_file().exists() and _migrated() == []


def test_a_first_key_is_minted_into_the_store():
    mem = Mem()
    credstore.use(mem)
    assert tombstone.keys() == ()
    key = tombstone._mint()
    assert tombstone.keys() == (key,) and mem.items[NAME] == key
    assert _migrated() == ["redaction.key.migrated"]  # the file it was minted in is joined in


def test_export_and_import_keys_round_trip_through_the_store():
    mem = Mem({NAME: K1})
    credstore.use(mem)
    raw = tombstone.export_keys()
    assert raw == K1
    ids = tombstone.import_keys(K2 + K1)  # K1 is held already
    assert ids == [tombstone.key_id(K1), tombstone.key_id(K2)]
    assert mem.items[NAME] == K1 + K2 and tombstone.export_keys() == K1 + K2
    with pytest.raises(VaultError):
        tombstone.import_keys(b"short")


def test_the_key_file_still_works_as_the_fallback():
    credstore.use(credstore.FileStore("no store here"))
    assert tombstone.keys() == ()
    key = tombstone._mint()
    assert tombstone.keys() == (key,) and tombstone.key_file().exists()
    tombstone.import_keys(K1)
    assert tombstone.export_keys() == key + K1
    if sys.platform != "win32":
        assert oct(tombstone.key_file().stat().st_mode & 0o777) == "0o600"


def test_doctor_names_the_store_that_holds_the_keys():
    credstore.use(credstore.FileStore("`secret-tool` (libsecret) is not installed"))
    status, name, detail, _ = doctor.check_key_store()
    assert (status, name) == ("PASS", "Redaction key store")
    assert "key file" in detail and "secret-tool" in detail
    credstore.use(Mem())
    assert doctor.check_key_store()[2] == "Test store"


# ---- the real store, off by default -----------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("KEEPFOLD_REAL_KEYCHAIN") != "1",
    reason="writes the real credential store: set KEEPFOLD_REAL_KEYCHAIN=1",
)
def test_a_real_round_trip_on_this_os(monkeypatch):
    monkeypatch.setattr(credstore, "SERVICE", f"keepfold-test-{os.urandom(4).hex()}")
    store = credstore.choose()
    assert not isinstance(store, credstore.FileStore), store.reason
    secret = os.urandom(32)
    try:
        assert store.get("round-trip") is None
        store.put("round-trip", secret)
        assert store.get("round-trip") == secret
    finally:
        store.delete("round-trip")
    assert store.get("round-trip") is None and store.delete("round-trip") is False


# ---- two processes at once: a key is never lost -----------------------------------------------


class SlowMem(Mem):
    """A store that hands back what it held, then dawdles: a read-modify-write that does not
    hold the lock writes over a key another thread put meanwhile."""

    def get(self, name):
        got = super().get(name)
        time.sleep(0.05)
        return got

    def put(self, name, data):
        time.sleep(0.02)
        super().put(name, data)


def _together(a, b):
    ts = [threading.Thread(target=a), threading.Thread(target=b)]
    ts[0].start()
    time.sleep(0.01)
    ts[1].start()
    for t in ts:
        t.join(30)


def test_two_writers_keep_both_keys():
    mem = SlowMem()
    credstore.use(mem)
    _together(lambda: tombstone._write_keys([K1]), lambda: tombstone._write_keys([K2]))
    assert sorted(tombstone._parse(mem.items[NAME], "x")) == [K1, K2]


def test_a_migration_and_a_write_keep_both_keys():
    mem = SlowMem()
    credstore.use(mem)
    _file(K1)
    _together(tombstone.keys, lambda: tombstone._write_keys([K2]))
    assert sorted(tombstone._parse(mem.items[NAME], "x")) == [K1, K2]
    assert not tombstone.key_file().exists()


def test_a_lock_held_too_long_is_a_plain_error(monkeypatch):
    monkeypatch.setattr(tombstone, "LOCK_WAIT_S", 0.2)
    credstore.use(Mem())
    with tombstone._locked(), pytest.raises(VaultError, match="held the redaction keys"):
        tombstone._write_keys([K1])


def test_no_key_yet_asks_the_store_once_within_restat():
    mem = Mem()
    credstore.use(mem)
    assert tombstone.keys() == () and tombstone.keys() == ()
    assert len(mem.file_at_get) == 1
