"""A stand-in for `import numpy as np` that loads numpy on first use (about 0.2-0.9 s cold).

`np = lazy_np(globals())` at a module's top: the first `np.x` imports numpy, rebinds the
module's `np` to it (so every later use is a plain module attribute) and returns `x`.
"""

from __future__ import annotations

from typing import Any


class _LazyNp:
    def __init__(self, namespace: dict[str, Any]):
        self._ns = namespace

    def __getattr__(self, name: str) -> Any:
        import numpy

        self._ns["np"] = numpy
        return getattr(numpy, name)


def lazy_np(namespace: dict[str, Any]) -> Any:
    return _LazyNp(namespace)
