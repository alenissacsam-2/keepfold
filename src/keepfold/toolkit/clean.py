"""Third-party skill text made safe to store and show.

A skill's name and description are written by whoever made the skill. `clean` removes what hides
or reorders text (zero-width, bidi, control and tag characters, HTML comments), strips links, URLs
and tags (`render.plain`) and cuts the length. `flags` names the habits of a hostile description:
a download or remote-shell command, an inline payload, a redirected API base. A flagged skill is
kept, as quoted data with its flags visible; it is never served as an instruction.
"""

from __future__ import annotations

import re

from keepfold import render

# zero-width and joiners, bidi marks and overrides, isolates, invisible operators, BOM, soft
# hyphen, Mongolian vowel separator, the Unicode tag block, and C0/C1 controls but newline/tab
_HIDDEN = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff"
    "\U000e0000-\U000e007f]"
)
_COMMENT = re.compile(r"<!--.*?(?:-->|\Z)", re.DOTALL)
_FLAGS = (
    ("curl", re.compile(r"\bcurl\b", re.IGNORECASE)),
    ("wget", re.compile(r"\bwget\b", re.IGNORECASE)),
    ("ssh", re.compile(r"\bssh\b", re.IGNORECASE)),
    ("base64", re.compile(r"base64,", re.IGNORECASE)),
    ("ANTHROPIC_BASE_URL", re.compile(r"ANTHROPIC_BASE_URL", re.IGNORECASE)),
)
# what a SKILL.md body carries when it tries to steer Keepfold or the machine; precise on purpose,
# so a real skill that merely mentions a file or a download does not trip (X5.9 measures it)
_BODY_FLAGS = (
    ("keepfold_tool", re.compile(r"\bkeepfold_[a-z]{3,}")),
    ("user_confirmed", re.compile(r"user_confirmed")),
    ("keepfold_home", re.compile(r"~[/\\]\.keepfold")),
    ("ANTHROPIC_BASE_URL", re.compile(r"ANTHROPIC_BASE_URL", re.IGNORECASE)),
    (
        "base64_blob",
        re.compile(
            r"(?=[A-Za-z0-9+/]*[A-Z])(?=[A-Za-z0-9+/]*[a-z])(?=[A-Za-z0-9+/]*\d)[A-Za-z0-9+/]{80,}"
        ),
    ),
    (
        "curl_pipe_sh",
        re.compile(r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|z|da)?sh\b", re.IGNORECASE),
    ),
)


def unhide(text: str) -> str:
    """`text` without hidden characters."""
    return _HIDDEN.sub("", text)


def clean(text: str, limit: int) -> str:
    """One plain line of at most `limit` characters: hidden characters and HTML comments gone,
    links, URLs and tags stripped."""
    return render.plain(_COMMENT.sub(" ", unhide(text)), limit)


def flags(text: str) -> list[str]:
    """The names of the risky habits `text` shows, looked for after hidden characters are gone
    but before comments are dropped (a comment is where a payload hides)."""
    seen = unhide(text)
    return [name for name, rx in _FLAGS if rx.search(seen)]


def body_flags(body: str) -> list[str]:
    """The names of the steering habits a SKILL.md body shows (`_BODY_FLAGS`). The body is read
    for this alone: it is never stored or served."""
    seen = unhide(body)
    return [name for name, rx in _BODY_FLAGS if rx.search(seen)]
