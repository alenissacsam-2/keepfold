"""Edit the text of a hub or a page body: sections, the `Part of` line, the `Topics:` line.

Each function takes a body and returns the new body; none touches the vault. Line endings and a
missing final newline are kept as they were."""

from __future__ import annotations

from keepfold.vault import HEADING_RE, VaultError, _section, _split

from .consts import TL_RE, TOP_RE

__all__ = (
    "_parts",
    "_find",
    "_blank_tail",
    "_replace_section",
    "_insert_section",
    "_set_section",
    "_set_partof",
    "_owned",
    "_insert_topics_line",
    "_topics_line",
)


def _parts(text: str) -> tuple[str, str]:
    p = _split(text)
    return ("".join(p[:3]), p[3]) if p else ("", text)


def _find(lines: list[str], names) -> tuple[int, int] | None:
    for name in names:
        try:
            return _section(lines, name)
        except VaultError:
            continue
    return None


def _blank_tail(lines: list[str]) -> list[str]:
    n = 0
    while n < len(lines) and not lines[-1 - n].strip():
        n += 1
    return lines[len(lines) - n :]


def _replace_section(lines: list[str], sec: tuple[int, int], block: list[str], nl: str) -> None:
    """Put `block` where the section `sec` was, its trailing blank lines kept."""
    s, e = sec
    tail = _blank_tail(lines[s:e])
    if block:
        block += tail or ([nl] if e < len(lines) else [])
    if block and lines[e - 1 : e] and not lines[e - 1].endswith("\n") and e == len(lines):
        block[-1] = block[-1].rstrip("\r\n")  # the file had no final newline
    lines[s - 1 : e] = block


def _insert_section(lines: list[str], block: list[str], before, nl: str) -> None:
    """Put a new section before the first `before` heading present, else at the end."""
    at = next(
        (
            i
            for i, ln in enumerate(lines)
            if (m := HEADING_RE.match(ln.rstrip("\r\n"))) and m.group(2) in before
        ),
        len(lines),
    )
    if at < len(lines):
        block.append(nl)
    if at and lines[at - 1].strip():
        if not lines[at - 1].endswith("\n"):
            lines[at - 1] += nl
        block.insert(0, nl)
    lines[at:at] = block


def _set_section(body: str, heading: str, rows: list[str], nl: str, *, alts=(), before=()) -> str:
    """`## heading` (found under it or an alternative name, then renamed) holding `rows`, its
    trailing blank lines kept; no rows removes the section. A missing one goes before the first
    `before` heading present, else at the end."""
    lines = body.splitlines(keepends=True)
    sec = _find(lines, (heading, *alts))
    block = [f"## {heading}{nl}", *(r + nl for r in rows)] if rows else []
    if sec:
        _replace_section(lines, sec, block, nl)
    elif block:
        _insert_section(lines, block, before, nl)
    return "".join(lines)


def _set_partof(body: str, line: str, nl: str) -> str:
    """`line` as the `Part of …` line under the first heading (replaced, else inserted)."""
    lines = body.splitlines(keepends=True)
    h = next((i for i, ln in enumerate(lines) if ln.startswith("# ")), None)
    if h is None:
        return body
    j = h + 1
    while j < len(lines) and not lines[j].strip():
        j += 1
    if j < len(lines) and lines[j].startswith("Part of "):
        lines[j] = line + (lines[j][len(lines[j].rstrip("\r\n")) :] or nl)
        return "".join(lines)
    if not lines[h].endswith("\n"):
        lines[h] += nl
    new = [nl, line + nl]
    if h + 1 < len(lines) and lines[h + 1].strip():
        new.append(nl)
    lines[h + 1 : h + 1] = new
    return "".join(lines)


def _owned(body: str, headings) -> list[str]:
    """The body without the generated parts, blank lines dropped: what `build` must keep."""
    lines = body.splitlines(keepends=True)
    for name in headings:
        if sec := _find(lines, (name,)):
            del lines[sec[0] - 1 : sec[1]]
    h = next((i for i, ln in enumerate(lines) if ln.startswith("# ")), None)
    if h is not None:
        part = next((j for j in range(h + 1, len(lines)) if lines[j].strip()), None)
        if part is not None and lines[part].startswith("Part of "):
            del lines[part]
    return [ln.rstrip() for ln in lines if ln.strip()]


def _insert_topics_line(body: str, line: str, nl: str) -> str:
    """`line` after the Timeline line, else under the first heading, else first."""
    if t := TL_RE.search(body):
        return body[: t.end()] + nl + line + body[t.end() :]
    lines = body.splitlines(keepends=True)
    if lines and lines[0].startswith("# "):
        if not lines[0].endswith("\n"):
            lines[0] += nl
        new = [nl, line + nl]
        if len(lines) > 1 and lines[1].strip():
            new.append(nl)
        lines[1:1] = new
        return "".join(lines)
    return line + nl + (nl if body.strip() and body[:1] not in "\r\n" else "") + body


def _topics_line(body: str, line: str | None, nl: str) -> str:
    """The body with its `Topics:` line set to `line`; added if missing, removed if None."""
    m = TOP_RE.search(body)
    if m is None:
        return body if line is None else _insert_topics_line(body, line, nl)
    if line is not None:
        return body[: m.start()] + line + body[m.end() :]
    end = m.end() + (len(nl) if body.startswith(nl, m.end()) else 0)
    return body[: m.start()] + body[end:]
