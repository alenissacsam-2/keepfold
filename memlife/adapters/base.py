"""Abstract adapter contract for MemLife.

An adapter wraps one memory system behind six calls: `reset`, `ingest`, `settle`, `query`,
`forget` and `export` (plus the optional `task` and `extra`). The runner calls them in a fixed
order and records a failed call as an error miss, never a skip, so every adapter is scored on
the same questions. This module imports nothing from Keepfold.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any


def scan_tree(root: Path, needle: str) -> list[str]:
    """Relative paths of every file under `root` holding `needle` as raw bytes (UTF-8 or
    UTF-16LE): a stranger's recursive grep, WAL, indexes and logs included. The model cache
    and the driver's own stderr log are not data and are skipped."""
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


class Adapter(ABC):
    """Six-call interface driving a memory system through a MemLife world.

    Input is restricted to dated chat sessions and user forget subjects.
    """

    name: str
    system_version: str
    adapter_version: str = "1"

    @abstractmethod
    def support(self) -> dict[str, bool]:
        """Capability flags: dates, origin, marks, abstention, export, forget; optional `task`."""

    @abstractmethod
    def reset(self) -> None:
        """Reset the system to a fresh, isolated empty store."""

    @abstractmethod
    def ingest(self, session: dict[str, Any], date: str) -> None:
        """Ingest one dated chat session (`{id, date, turns}`)."""

    @abstractmethod
    def settle(self) -> None:
        """Complete any post-ingest indexing or consolidation (no-op if synchronous)."""

    @abstractmethod
    def query(self, text: str, k: int = 10) -> dict[str, Any]:
        """Retrieve up to `k` items for `text`.

        Returns ``{"items": [...], "abstained": bool | None}`` (and optional ``"error"``).
        """

    def task(self, text: str, k: int = 10) -> dict[str, Any]:
        """Serve what the system would use at the start of the task in `text` (a lesson question).
        Same return as `query`. Only called when `support()["task"]` is true; the default is
        `query`."""
        return self.query(text, k)

    @abstractmethod
    def forget(self, subject: str) -> None:
        """Forget stored memories matching `subject`."""

    @abstractmethod
    def export(self) -> list[str]:
        """Export stored user data as plain text strings."""

    def set_clock(self, date: str) -> None:
        """Set the simulated wall clock to `date` (YYYY-MM-DD), if the adapter uses one."""
        _ = date

    def extra(self) -> dict[str, list[str]]:
        """Additional surfaces inspected by the deletion checks."""
        return {"list": [], "profile": [], "export": self.export()}

    def close(self) -> None:
        """Release resources and clean up any temporary state."""
        return

    def __enter__(self) -> Adapter:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
