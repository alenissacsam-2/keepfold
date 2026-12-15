"""R82 L1: the shape of a lesson, a playbook page with `## Cue` (when it applies), `## Evidence`
(the `[[page]]` links and event ids it rests on) and `## Confidence`. Pure functions over what
they are given; keepfold_patch refuses to confirm an agent's playbook while `shape_problems`
says it is not a lesson yet (HARNESS2 §3 L1, §4: a lesson resting on web text is the poisoning
path)."""

from __future__ import annotations

import re

from keepfold import origin
from keepfold.vault import HEADING_RE, VaultError, _section

_LINK = re.compile(r"\[\[([^\]|#]+)")
_EVENT = re.compile(r"\b[0-9A-HJKMNP-TV-Z]{26}\b")


def sections(body: str) -> dict[str, str]:
    """{heading text: the text under it}, by the vault's own section parser."""
    lines = body.splitlines(keepends=True)
    out: dict[str, str] = {}
    for ln in lines:
        m = HEADING_RE.match(ln.rstrip("\r\n"))
        if m and m.group(2) not in out:
            start, end = _section(lines, m.group(2))
            out[m.group(2)] = "".join(lines[start:end])
    return out


def with_appended(body: str, heading: str, text: str) -> str:
    """`body` as an append_to_section of `text` under `heading` would leave it (the check runs
    before the write); a missing heading leaves `body`, and the write itself refuses it."""
    lines = body.splitlines(keepends=True)
    try:
        _, end = _section(lines, heading)
    except VaultError:
        return body
    return "".join(lines[:end]) + "\n" + text + "\n" + "".join(lines[end:])


def _origin(vault, ref: str) -> str | None:
    """The origin tag of the existing, non-private page `ref`, else None."""
    from keepfold.vault import is_private

    for kind in vault.KIND_DIRS:
        try:
            n = vault.read(kind, ref)
        except VaultError:
            continue
        return None if is_private(n) else origin.page({"kind": kind, "body": n.body}, ref)
    return None


def shape_problems(vault, body: str, evs: list[dict]) -> list[str]:
    """Why `body` is not yet a lesson, one plain sentence each; empty when it is."""
    s = sections(body)
    out = []
    if not s.get("Cue", "").strip():
        out.append("## Cue is empty: say when the lesson applies, in one short condition.")
    ev = s.get("Evidence", "")
    if not ev.strip():
        out.append("## Evidence is empty: cite the [[pages]] and event ids it rests on.")
        return out
    ids = {e.get("id") for e in evs}
    tags = [t for ref in dict.fromkeys(_LINK.findall(ev)) if (t := _origin(vault, ref.strip()))]
    tags += [origin.YOU for i in _EVENT.findall(ev) if i in ids]
    if not tags:
        out.append(
            "## Evidence cites nothing that resolves: name a [[page]] that exists and is "
            "not private, or an event id from the log."
        )
    elif all(t in (origin.WEB, origin.BROWSE) for t in tags):
        out.append(
            "## Evidence rests only on web or browse text: cite something the user or "
            "their own notes said as well."
        )
    return out
