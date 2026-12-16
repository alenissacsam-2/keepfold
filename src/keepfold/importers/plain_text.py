"""Cleaning text another party wrote: addresses become `[email]`, and links, images and
markup go.
"""

from __future__ import annotations

import re

from keepfold import render

__all__ = [
    "_EMAIL",
    "_plain",
]


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _plain(v, limit: int = 200) -> str:
    """An export's text as one safe line: no links, images or markup (it is another party's)."""
    return _EMAIL.sub("[email]", render.plain(str(v or ""), limit=limit)).replace("\n", " ").strip()
