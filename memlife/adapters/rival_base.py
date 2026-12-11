"""Shared base for MemLife adapters that drive an open-source rival in its OWN venv (S05).

The rival is never imported here and never enters Keepfold's dependencies. `RivalAdapter`
starts `$MEMLIFE_RIVALS/<venv>/Scripts/python.exe rivals/<name>_driver.py` (`bin/python` off
Windows) and talks JSON lines over stdin/stdout. Every home, config and data dir of the child
is a fresh temp dir under the system temp folder (or `MEMLIFE_RIVAL_TMP`); the driver aborts
if a resolved path escapes it. The only
network use is `warm()`, the one-time model download.

    uv run python -m memlife.adapters.rival_base warm mempalace
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import warnings
from pathlib import Path
from typing import Any

from .base import Adapter

RIVALS = Path(os.environ.get("MEMLIFE_RIVALS") or Path(tempfile.gettempdir()) / "memlife-rivals")
TMP_BASE = Path(os.environ.get("MEMLIFE_RIVAL_TMP") or tempfile.gettempdir())
DRIVERS = Path(__file__).resolve().parent / "rivals"
CALL_TIMEOUT = 600.0  # a hung rival is killed, the call then fails as an error miss
_SCRUB = ("KEEPFOLD", "MEMPALACE", "BASIC_MEMORY", "MEMPAL_", "MEM0", "GRAPHITI")


class RivalError(RuntimeError):
    pass


class RivalAdapter(Adapter):
    """Subclasses set `name`, `system_version`, `venv`, `driver` and implement `_env`."""

    venv: str
    driver: str
    base_support = {
        "dates": False,
        "origin": False,
        "marks": False,
        "abstention": False,
        "export": True,
        "forget": True,
        "task": False,
    }

    def __init__(self, **_ignored: Any) -> None:  # the runner passes `model_key`; rivals have one
        self._root: Path | None = None
        self._proc: subprocess.Popen[str] | None = None
        self._log: Any = None
        self.ingest_failures = 0  # turns the rival refused or crashed on; reported at close()

    # -- per-rival hooks -------------------------------------------------
    def _env(self, root: Path, *, offline: bool = True) -> dict[str, str]:
        raise NotImplementedError

    def _seed(self, root: Path) -> None:
        """Copy any warm model cache into the fresh root (before the child starts)."""

    # -- plumbing --------------------------------------------------------
    @classmethod
    def python(cls) -> Path:
        d = RIVALS / cls.venv
        for rel in ("Scripts/python.exe", "bin/python"):
            if (d / rel).is_file():
                return d / rel
        raise RivalError(
            f"{cls.name} is not installed: no venv python under {d} (see rivals/SUPPLY.md)"
        )

    @classmethod
    def available(cls) -> bool:
        try:
            cls.python()
        except RivalError:
            return False
        return (RIVALS / cls.venv / "warm" / "READY").is_file()

    def _spawn(self, root: Path, *, offline: bool = True) -> None:
        (root / "tmp").mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items() if not k.startswith(_SCRUB)}
        env.update(self._env(root, offline=offline))
        env["MEMLIFE_ROOT"] = str(root)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONUTF8"] = "1"
        self._log = open(root.parent / (root.name + ".stderr.log"), "wb")  # noqa: SIM115
        self._proc = subprocess.Popen(
            [str(self.python()), "-I", str(DRIVERS / self.driver)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self._log,
            text=True,
            encoding="utf-8",
            env=env,
            cwd=str(root),
        )
        self._call({"op": "ping"})

    def _call(self, req: dict[str, Any]) -> dict[str, Any]:
        p = self._proc
        if p is None or p.poll() is not None:
            raise RivalError("rival driver is not running; call reset()")
        timer = threading.Timer(CALL_TIMEOUT, p.kill)
        timer.start()
        try:
            assert p.stdin and p.stdout
            p.stdin.write(json.dumps(req) + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
        finally:
            timer.cancel()
        if not line:
            raise RivalError(
                f"driver died (exit {p.poll()}); see {self._log.name if self._log else '?'}"
            )
        out = json.loads(line)
        if not out.get("ok"):
            raise RivalError(str(out.get("error")))
        return out

    # -- Adapter ---------------------------------------------------------
    def support(self) -> dict[str, bool]:
        return dict(self.base_support)

    def reset(self) -> None:
        self.close()
        TMP_BASE.mkdir(parents=True, exist_ok=True)
        self._root = Path(tempfile.mkdtemp(prefix=f"memlife-{self.venv}-", dir=TMP_BASE)) / "r"
        self._root.mkdir()
        self._seed(self._root)
        self._spawn(self._root)

    def ingest(self, session: dict[str, Any], date: str) -> None:
        turns = [
            {"role": t.get("role", "user"), "text": str(t.get("text") or "")}
            for t in session.get("turns") or []
        ]
        out = self._call(
            {"op": "ingest", "sid": str(session.get("id")), "date": date, "turns": turns}
        )
        self.ingest_failures += int(out.get("failed") or 0)

    def settle(self) -> None:
        return None

    def query(self, text: str, k: int = 10) -> dict[str, Any]:
        try:
            out = self._call({"op": "query", "text": text, "k": k})
        except RivalError as exc:
            return {"items": [], "abstained": None, "error": str(exc)}
        return {"items": out["items"][:k], "abstained": None}

    def forget(self, subject: str) -> None:
        self._call({"op": "forget", "subject": subject})

    def export(self) -> list[str]:
        return list(self._call({"op": "export"})["texts"])

    # -- S8 byte scan ----------------------------------------------------
    def data_dir(self) -> Path:
        if self._root is None:
            raise RivalError("not initialised; call reset()")
        return self._root

    def scan(self, needle: str) -> list[str]:
        """Relative paths of every file under the system's data folder holding `needle` as raw
        bytes (UTF-8 or UTF-16LE): a stranger's recursive grep, WAL, indexes and logs included.
        The model cache and the driver's own stderr log are not data and are skipped."""
        root = self.data_dir()
        pats = [needle.encode("utf-8"), needle.encode("utf-16-le")]
        found = []
        for f in sorted(root.rglob("*")):
            if not f.is_file() or ".cache" in f.parts or "fastembed" in f.parts:
                continue
            try:
                blob = f.read_bytes()
            except OSError:
                continue
            if any(p in blob for p in pats):
                found.append(f.relative_to(root).as_posix())
        return found

    def stop(self) -> None:
        """Stop the child (flushing its files) but keep the data folder for a closed-store scan."""
        p, self._proc = self._proc, None
        if p is not None:
            try:
                if p.poll() is None:
                    p.stdin.write('{"op":"close"}\n')  # type: ignore[union-attr]
                    p.stdin.flush()  # type: ignore[union-attr]
                    p.wait(timeout=30)
            except Exception:
                p.kill()
                p.wait()
        if self._log is not None:
            self._log.close()
            self._log = None

    def close(self) -> None:
        if self.ingest_failures:
            warnings.warn(
                f"{self.name}: {self.ingest_failures} turns failed to ingest", stacklevel=2
            )
            self.ingest_failures = 0
        self.stop()
        if self._root is not None:
            shutil.rmtree(self._root.parent, ignore_errors=True)
            self._root = None

    # -- one-time warm-up (the only network use) --------------------------
    @classmethod
    def warm(cls) -> Path:
        """Download the rival's embedding model once into `<rivals>/<venv>/warm`."""
        w = RIVALS / cls.venv / "warm"
        shutil.rmtree(w, ignore_errors=True)
        a = cls()
        a._root = w / "r"
        a._root.mkdir(parents=True)
        a._seed(a._root)
        a._spawn(a._root, offline=False)
        a.ingest(
            {"id": "warm", "turns": [{"role": "user", "text": "warm up the model"}]}, "2026-01-01"
        )
        a.query("warm up", 1)
        a.stop()
        (w / "READY").write_text(cls.system_version, encoding="utf-8")
        return w


def main(argv: list[str] | None = None) -> int:
    from memlife.adapters import ADAPTERS
    from memlife.adapters.rival_base import RivalAdapter as Rival  # `-m` runs this file as __main__

    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] != "warm" or args[1] not in ADAPTERS:
        print("usage: python -m memlife.adapters.rival_base warm <system>", file=sys.stderr)
        return 2
    cls = ADAPTERS[args[1]]
    if not issubclass(cls, Rival):
        print(f"{args[1]} is not a rival adapter", file=sys.stderr)
        return 2
    print(cls.warm())
    return 0


if __name__ == "__main__":
    sys.exit(main())
