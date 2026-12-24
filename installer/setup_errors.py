"""Plain causes for a failed install: uv's and Windows' own error text, matched to the five
things that go wrong on a student's laptop. The text is the tool's output, never a path or a
note, and the first match wins (a full disk or a refused certificate can also read as offline)."""

from __future__ import annotations

# (cause, lowercase fragments of the error text)
_RULES = (
    (
        "The disk is full. Free up some space (empty the Recycle Bin, remove big files), "
        "then run setup again.",
        ("os error 112", "no space left", "not enough space on the disk"),
    ),
    (
        "A security certificate was refused. This is usual on a school or work network that "
        "inspects traffic; try another network, or ask whoever runs this one to allow it.",
        ("certificate verify failed", "invalid peer certificate", "unknownissuer", "self-signed"),
    ),
    (
        "The network's proxy asked for a sign-in (error 407) and refused Keepfold. Use "
        "another network, or ask whoever runs this one for a way around the proxy.",
        ("407", "proxy authentication required"),
    ),
    (
        "Windows or an antivirus program is holding a file Keepfold needs (os error 32, "
        "5 or 225). Pause the antivirus, close other programs, then run setup again.",
        ("os error 32", "os error 5)", "os error 225", "access is denied", "contains a virus"),
    ),
    (
        "This computer could not reach the internet. Check the connection, or try another "
        "Wi-Fi, then run setup again.",
        (
            "dns error",
            "failed to lookup address",
            "no such host",
            "network is unreachable",
            "error sending request",
            "timed out",
            "connection refused",
        ),
    ),
)
CAUSES = tuple(c for c, _ in _RULES)


def cause(text: str) -> str | None:
    """The plain cause for an install error's text, or None when it matches none of them."""
    low = text.lower()
    for sentence, fragments in _RULES:
        if any(f in low for f in fragments):
            return sentence
    return None


def has_cause(text: str) -> bool:
    """True when `text` already carries one of the causes."""
    return any(c in text for c in CAUSES)
