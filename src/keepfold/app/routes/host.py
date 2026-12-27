"""What each route mixin may assume `self` is, for the type checker only.

`App` (in the server package) is the route mixins plus the state and helpers that are not tied to
a page. The mixins use that state (`self.root`, `self.jobs`, `self.reviewing`, ...) and helpers
(`self.need_root()`, `self.kept(...)`); `AppHost` declares them with their real types, so a
misspelt one is an error. Calls from one mixin to another (`self._home()`, `self._with_core()`)
are not declared. At run time `AppHost` is `object`: bases and attributes do not change.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import threading
    from collections.abc import Callable
    from pathlib import Path
    from typing import Any

    from keepfold.app.desktop.window import Desktop
    from keepfold.askfile import Store
    from keepfold.vault.handle import Vault

    from ..server.jobs import Jobs  # for the checker only: no run-time import of the server

    class AppHost:
        """The members of `App` that its route mixins use."""

        root: Path | None
        jobs: Jobs
        scanned: dict
        uploads: dict[str, Path]
        chatting: threading.Lock
        echo: Callable[..., Any]
        files: Store
        stop: threading.Event
        desktop: Desktop | None
        private_refused_until: float
        update_ready: dict | None
        homes: tuple[threading.Lock, dict]
        dry: threading.Lock
        warming: threading.Thread | None
        reviewing: threading.Lock
        memo: dict

        def need_root(self) -> Path: ...
        def read_only(self) -> str: ...
        def entry(self) -> dict | None: ...
        def _vault(self) -> Vault: ...
        def kept(self, name: str, build: Callable[[], Any], *extra: Any) -> Any: ...
        def unlock(self, body: dict) -> dict: ...
        def renew_private(self) -> bool: ...
        def refuse_private(self) -> None: ...
        @staticmethod
        def _today() -> str: ...
else:
    AppHost = object

__all__ = ["AppHost"]
