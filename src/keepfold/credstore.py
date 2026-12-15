"""R74: where the secrets Keepfold holds live. Today the redaction keys (name `redaction-keys`);
later device keys (R31 M6) and connector credentials.

`get`, `put`, `delete` and `backend` front one store, chosen once per process:

- Windows: Credential Manager (`advapi32` CredWriteW, CredReadW, CredDeleteW through ctypes);
- macOS: the Keychain, through the `security` tool;
- Linux: the Secret Service (libsecret), through `secret-tool`, when it is on PATH and a session
  bus is up;
- otherwise the file (`FileStore`): DPAPI-wrapped on Windows, mode 0o600 in a 0o700 folder
  elsewhere, so a headless server still works.

The OS stores keep a secret as base64 text (so every one of them takes bytes). The command
line tools are fed the secret on stdin, never in argv, which `ps` shows. The file keeps the raw
bytes, as the redaction key file always did. A store that fails raises VaultError with a plain
sentence that never holds the secret; it is never skipped for the file, or a key could be minted
while the real one sits in the store. Service `SERVICE`, account the secret's name.

A device that loses its store (a Linux box without `secret-tool` any more) falls back to the
file, which holds nothing the store took in: `FileStore.migrated` renames, never deletes.

Tests: under pytest the file store is used unless `KEEPFOLD_REAL_KEYCHAIN=1` (so no test writes
the owner's credential store by accident); `use(fake)` injects a store.
"""

from __future__ import annotations

import base64
import binascii
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

from keepfold import atomic
from keepfold._proc import NO_WINDOW
from keepfold.vault import VaultError

SERVICE = "keepfold"
CODE = "credstore_error"
FILES = {"redaction-keys": "redaction.key"}  # a name's file where it had one before R74
_NAME = re.compile(r"[A-Za-z0-9._-]{1,64}")  # also what the macOS command line takes unquoted
TOOL_TIMEOUT_S = 30
WIN_MAX_BLOB = 2560  # CRED_MAX_CREDENTIAL_BLOB_SIZE: the stored (base64) blob


def _fail(msg: str) -> VaultError:
    return VaultError(CODE, msg)


def _check(name: str) -> str:
    if not _NAME.fullmatch(name):
        raise VaultError(
            "invalid_argument", "A secret's name is letters, digits, dots, dashes and underscores."
        )
    return name


def _b64(data: bytes) -> bytes:
    return base64.b64encode(data)


def _unb64(text: bytes, where: str) -> bytes:
    try:
        return base64.b64decode(text.strip(), validate=True)
    except binascii.Error, ValueError:
        raise _fail(
            f"The secret held by {where} is damaged; Keepfold leaves it as it is."
        ) from None


def _clean(text: str, secret: bytes) -> str:
    """One line of a tool's complaint, without the secret."""
    line = (text.strip().splitlines() or [""])[0]
    for s in (secret.decode("ascii", "replace"), _b64(secret).decode("ascii")):
        if s:
            line = line.replace(s, "***")
    return line[:200]


def _run(argv: list[str], stdin: bytes | None = None) -> tuple[int, bytes, str]:
    """(exit code, stdout, stderr) of `argv`; `stdin` goes to its standard input."""
    try:
        p = subprocess.run(
            argv,
            input=stdin if stdin is not None else b"",
            capture_output=True,
            timeout=TOOL_TIMEOUT_S,
            creationflags=NO_WINDOW,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise _fail(f"{Path(argv[0]).name} did not run ({type(e).__name__}).") from None
    return p.returncode, p.stdout, p.stderr.decode("utf-8", "replace")


Runner = Callable[[list[str], bytes | None], tuple[int, bytes, str]]


# ---- the file ---------------------------------------------------------------------------------


def file_path(name: str) -> Path:
    return Path.home() / ".keepfold" / "keys" / FILES.get(_check(name), f"{name}.key")


def _dpapi(data: bytes, protect: bool) -> bytes:
    """`data` sealed (or opened) by Windows DPAPI for the signed-in user."""
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    # data in, description, entropy, reserved, prompt, CRYPTPROTECT_UI_FORBIDDEN, data out
    if not fn(ctypes.byref(src), None, None, None, None, 0x1, ctypes.byref(out)):
        raise OSError(ctypes.get_last_error(), "DPAPI refused the secret")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(out.pbData)


def seal(raw: bytes) -> bytes:
    return _dpapi(raw, True) if sys.platform == "win32" else raw


class FileStore:
    """A secret's raw bytes in `file_path(name)`; `reason` says why this store is the one."""

    label = "file"

    def __init__(self, reason: str = ""):
        self.reason = reason

    def get(self, name: str) -> bytes | None:
        p = file_path(name)
        try:
            raw = p.read_bytes()
            return _dpapi(raw, False) if sys.platform == "win32" else raw
        except FileNotFoundError:
            return None
        except OSError as e:
            raise _fail(
                f"The secret {name} in {p} cannot be read ({e}); Keepfold leaves it as it is."
            ) from None

    def put(self, name: str, data: bytes) -> None:
        p = file_path(name)
        try:
            p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            atomic.replace(p, seal(data))  # mkstemp's temp file: mode 0o600
        except OSError as e:
            raise _fail(f"The secret {name} cannot be saved to {p} ({e}).") from None

    def delete(self, name: str) -> bool:
        try:
            file_path(name).unlink()
        except FileNotFoundError:
            return False
        except OSError as e:
            raise _fail(f"The secret {name} cannot be deleted ({e}).") from None
        return True

    def migrated(self, name: str) -> bool:
        """Rename the file to `<file>.migrated` (never deleted, never over an older copy), once
        a store holds what it held. False when it is gone or cannot be renamed."""
        p = file_path(name)
        for i in range(100):
            to = p.with_name(p.name + (".migrated" if not i else f".migrated.{i}"))
            if not to.exists():
                try:
                    os.rename(p, to)
                except OSError:
                    return False
                return True
        return False


# ---- Windows ----------------------------------------------------------------------------------


class WindowsCredentialManager:
    label = "Windows Credential Manager"
    reason = ""
    CRED_TYPE_GENERIC, CRED_PERSIST_LOCAL_MACHINE, ERROR_NOT_FOUND = 1, 2, 1168

    def __init__(self, api=None, last_error: Callable[[], int] | None = None):
        """`api`: advapi32 (default the real one); tests pass a fake with the same four calls."""
        self._api, self._err, self._ct = api, last_error, None

    def _load(self):
        if self._ct is not None:
            return self._ct
        import ctypes
        from ctypes import wintypes

        class Cred(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        self.Cred = Cred
        if self._api is None:
            a = ctypes.WinDLL("advapi32", use_last_error=True)
            pc = ctypes.POINTER(Cred)
            a.CredWriteW.argtypes, a.CredWriteW.restype = [pc, wintypes.DWORD], wintypes.BOOL
            a.CredReadW.argtypes = [
                wintypes.LPCWSTR,
                wintypes.DWORD,
                wintypes.DWORD,
                ctypes.POINTER(pc),
            ]
            a.CredReadW.restype = wintypes.BOOL
            a.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
            a.CredDeleteW.restype = wintypes.BOOL
            a.CredFree.argtypes, a.CredFree.restype = [ctypes.c_void_p], None
            self._api, self._err = a, ctypes.get_last_error
        self._ct = ctypes
        return ctypes

    @staticmethod
    def _target(name: str) -> str:
        return f"{SERVICE}/{_check(name)}"

    def put(self, name: str, data: bytes) -> None:
        ct = self._load()
        blob = _b64(data)
        if len(blob) > WIN_MAX_BLOB:
            raise _fail(
                f"The secret {name} is too big for Windows Credential Manager "
                f"({len(blob)} bytes stored, the most is {WIN_MAX_BLOB}); Keepfold "
                "did not save it."
            )
        buf = (ct.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = self.Cred(
            Type=self.CRED_TYPE_GENERIC,
            TargetName=self._target(name),
            CredentialBlobSize=len(blob),
            CredentialBlob=ct.cast(buf, ct.POINTER(ct.c_ubyte)),
            Persist=self.CRED_PERSIST_LOCAL_MACHINE,
            UserName=name,
        )
        if not self._api.CredWriteW(ct.pointer(cred), 0):
            raise _fail(
                f"Windows Credential Manager refused the secret {name} (error {self._err()})."
            )

    def get(self, name: str) -> bytes | None:
        ct = self._load()
        out = ct.POINTER(self.Cred)()
        if not self._api.CredReadW(self._target(name), self.CRED_TYPE_GENERIC, 0, ct.pointer(out)):
            if (e := self._err()) == self.ERROR_NOT_FOUND:
                return None
            raise _fail(f"Windows Credential Manager cannot read the secret {name} (error {e}).")
        try:
            c = out.contents
            raw = ct.string_at(c.CredentialBlob, c.CredentialBlobSize)
        finally:
            self._api.CredFree(out)
        return _unb64(raw, f"Windows Credential Manager ({name})")

    def delete(self, name: str) -> bool:
        self._load()
        if self._api.CredDeleteW(self._target(name), self.CRED_TYPE_GENERIC, 0):
            return True
        if (e := self._err()) == self.ERROR_NOT_FOUND:
            return False
        raise _fail(f"Windows Credential Manager cannot delete the secret {name} (error {e}).")


# ---- macOS ------------------------------------------------------------------------------------


class MacKeychain:
    label = "macOS Keychain"
    reason = ""
    NOT_FOUND = 44  # `security`'s exit code for an item that is not there

    def __init__(self, runner: Runner | None = None, tool: str = "security"):
        self._run, self._tool = runner or _run, tool

    def put(self, name: str, data: bytes) -> None:
        _check(name)
        b = _b64(data)
        # `security -i` reads its commands from stdin, so the secret is never in argv
        line = f'add-generic-password -U -s {SERVICE} -a {name} -w "{b.decode("ascii")}"\n'
        rc, _, err = self._run([self._tool, "-i"], line.encode("ascii"))
        if rc or "security:" in err:  # interactive mode reports a failed command on stderr
            raise _fail(f"The macOS Keychain refused the secret {name}: {_clean(err, data)}")

    def get(self, name: str) -> bytes | None:
        rc, out, err = self._run(
            [self._tool, "find-generic-password", "-s", SERVICE, "-a", _check(name), "-w"], None
        )
        if rc == self.NOT_FOUND:
            return None
        if rc:
            raise _fail(
                f"The macOS Keychain cannot read the secret {name} (exit {rc}): {_clean(err, b'')}"
            )
        return _unb64(out, f"the macOS Keychain ({name})")

    def delete(self, name: str) -> bool:
        rc, _, err = self._run(
            [self._tool, "delete-generic-password", "-s", SERVICE, "-a", _check(name)], None
        )
        if rc == self.NOT_FOUND:
            return False
        if rc:
            raise _fail(
                f"The macOS Keychain cannot delete the secret {name} (exit {rc}): "
                f"{_clean(err, b'')}"
            )
        return True


# ---- Linux ------------------------------------------------------------------------------------


class SecretService:
    label = "Secret Service"
    reason = ""

    def __init__(self, runner: Runner | None = None, tool: str = "secret-tool"):
        self._run, self._tool = runner or _run, tool

    def _attrs(self, name: str) -> list[str]:
        return ["service", SERVICE, "account", _check(name)]

    def put(self, name: str, data: bytes) -> None:
        # `store` reads the secret from stdin, so it is never in argv
        rc, _, err = self._run(
            [self._tool, "store", f"--label=Keepfold {name}", *self._attrs(name)], _b64(data)
        )
        if rc:
            raise _fail(f"The Secret Service refused the secret {name}: {_clean(err, data)}")

    def get(self, name: str) -> bytes | None:
        rc, out, err = self._run([self._tool, "lookup", *self._attrs(name)], None)
        if rc == 1 and not out and not err.strip():
            return None  # secret-tool says nothing when no item matches
        if rc:
            raise _fail(f"The Secret Service cannot read the secret {name}: {_clean(err, b'')}")
        return _unb64(out, f"the Secret Service ({name})")

    def delete(self, name: str) -> bool:
        if self.get(name) is None:  # `clear` succeeds whether or not an item was there
            return False
        rc, _, err = self._run([self._tool, "clear", *self._attrs(name)], None)
        if rc:
            raise _fail(f"The Secret Service cannot delete the secret {name}: {_clean(err, b'')}")
        return True


# ---- the choice -------------------------------------------------------------------------------


def _bus_up() -> bool:
    if os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return True
    return hasattr(os, "getuid") and Path(f"/run/user/{os.getuid()}/bus").exists()


def choose(platform: str | None = None):
    """The store for this machine; the file, with its `reason`, when no OS store is usable."""
    platform = platform or sys.platform
    if "PYTEST_CURRENT_TEST" in os.environ and os.environ.get("KEEPFOLD_REAL_KEYCHAIN") != "1":
        return FileStore("a test run never touches the real credential store")
    if platform == "win32":
        return WindowsCredentialManager()
    if platform == "darwin":
        if tool := shutil.which("security"):
            return MacKeychain(tool=tool)
        return FileStore("the macOS `security` tool is not on PATH")
    if not (tool := shutil.which("secret-tool")):
        return FileStore("`secret-tool` (libsecret) is not installed")
    if not _bus_up():
        return FileStore("no desktop session bus is running, as on a headless server")
    return SecretService(tool=tool)


_BACKEND = None


def use(store) -> None:
    """Use `store` (a fake in tests) from now on; None chooses again."""
    global _BACKEND
    _BACKEND = store


def current():
    global _BACKEND
    if _BACKEND is None:
        _BACKEND = choose()
    return _BACKEND


def get(name: str) -> bytes | None:
    """The secret `name`, or None when the store holds none."""
    return current().get(name)


def put(name: str, data: bytes) -> None:
    if not isinstance(data, bytes) or not data:
        raise VaultError("invalid_argument", "A secret is some bytes.")
    current().put(name, data)


def delete(name: str) -> bool:
    """True when `name` was there."""
    return current().delete(name)


def backend() -> str:
    """The store in use: "Windows Credential Manager", "macOS Keychain", "Secret Service" or
    "file" (see `why`)."""
    return current().label


def why() -> str:
    """Why the file is in use; "" for an OS store."""
    return current().reason


def is_file() -> bool:
    return isinstance(current(), FileStore)
