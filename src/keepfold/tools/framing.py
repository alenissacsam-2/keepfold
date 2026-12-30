"""Small pure helpers that turn pages and hits into tool output fields."""

from __future__ import annotations

import json
import os
import re
from datetime import date

from keepfold import anchor, cascade, chats, claims, origin, poison, render, secret_rules
from keepfold.events import local_day
from keepfold.index import _wrap
from keepfold.tools.limits import SOURCE_LINE


def _pin_day(core) -> date | None:
    """Today for dates.pin (the day events are stamped with), or None when today is not the
    day the words were written, since a wrong day is worse than none: old chats (a harvest
    bundle, fact_harvest's session), the owner's clicks in the app (Approve of a line proposed
    days ago) and a //tag (tags.apply pins it as of its own turn's day, or not at all)."""
    if (
        core.app_clicks
        or core.tagged
        or core.sessions.harvesting
        or getattr(core.session, "mode", None) == "harvest"
    ):
        return None
    return date.fromisoformat(local_day(core._now()))


def _unprivate(v):
    """A field value with its `<private>` spans dropped (chats.drop_private), in lists too."""
    if isinstance(v, str):
        return chats.drop_private(v)
    return [_unprivate(x) for x in v] if isinstance(v, list) else v


def _same_file(a, b) -> bool:  # by file id: Path == is case-sensitive on macOS's APFS
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def _same_company(a: dict, b: dict) -> bool:
    """Do two pages' fields name one company: equal `company`, or one's company a whole word of
    the other's title ("Hyland" and "Hyland OA")?"""

    def co(f):
        return " ".join(str(f.get("company") or "").casefold().split())

    def within(c, f):
        return (
            bool(c)
            and re.search(rf"(?<!\w){re.escape(c)}(?!\w)", str(f.get("title") or "").casefold())
            is not None
        )

    ca, cb = co(a), co(b)
    return bool(ca) and ca == cb or within(ca, b) or within(cb, a)


def _hit_ids(hits) -> list[str]:
    """The string ids among a tool's hits, for its X-ray row; any other shape is skipped,
    so the X-ray never breaks the tool."""
    return (
        [h["id"] for h in hits if isinstance(h, dict) and isinstance(h.get("id"), str)]
        if isinstance(hits, list)
        else []
    )


def served_title(id: str, text, limit: int = 120, shown: str | None = None) -> str:
    """A page title (note text) as one tool field. Bare when safe: `render.plain(text, limit)`,
    or `shown` (the caller's own rendering, e.g. `render.esc`) when given. When what `plain`
    would serve reads as an instruction (`claims.unsafe`, `poison.instruction_like`) it is
    framed as `<untrusted_note id="id">`, as every other note text is, so the model reads it as
    data. The check runs on the plain text, so a tag or a link cannot hide a phrase. A secret in a
    hand-edited title is `[redacted]` on every path (the page on disk is never touched)."""
    text = secret_rules.mask("" if text is None else str(text))  # before the cut: no half a key
    probe = render.plain(text, limit if shown is None else max(limit, 400))
    if probe and (claims.unsafe(probe) or poison.instruction_like(probe)):
        return _wrap(id, probe)
    return render.plain(text, limit) if shown is None else secret_rules.mask(shown)


def _find_out(hits: list[dict], asks: dict | None = None, origins=None) -> dict:
    """keepfold_find's result: ids, kinds and states as data; titles, summaries, snippets and
    loop fields (note text) as one `<untrusted_note id="find">` block, one line per hit. A hit
    resting on a changed premise (`asks`: Keepfold._cascade) says why in its row (`ask`) and
    line. `origins` (Keepfold._origin): each hit's origin tag in its row and line."""
    lines, asks = [], asks or {}
    for h in hits:
        tag = ", ".join(
            str(x)
            for x in (h.get("status"), h.get("loop_type"), h.get("due") and f"due {h['due']}")
            if x
        )
        lines.append(
            f"- [[{h['id']}]] {origin.neutral(str(h['title']))}"
            + (f" {origin.tag(origins(h['id']))}" if origins else "")
            + (anchor.ANCHOR_SAYS if h.get("anchor_for") else "")
            + (f" ({tag})" if tag else "")
            + cascade.line(asks.get(h["id"]))
            + (f" — {origin.neutral(str(h['summary']))}" if h.get("summary") else "")
            + (
                f"\n  {origin.neutral(str(h['snippet']))}"
                + (f" {origin.tag(origin.AI)}" if h.get("ai_snippet") else "")
                if h.get("snippet")
                else ""
            )
        )
    return {
        "hits": [
            {
                **{
                    k: h[k]
                    for k in ("id", "kind", "state", "glyph", "anchor_for", "path")
                    if k in h
                },
                **({"origin": origins(h["id"])} if origins else {}),
                **({"ask": asks[h["id"]][0]} if h["id"] in asks else {}),
            }
            for h in hits
        ],
        "text": _wrap("find", "\n".join(lines)) if hits else "",
    }


def page_label(n: dict) -> str:
    """The import `Source:` label of an index note (`Git`, `Notes`, `ChatGPT`), "" if none."""
    m = SOURCE_LINE.search(n["body"][:600])
    return m[1].strip() if m else ""


def _update_of(u: dict | None, out: dict) -> dict:
    """Plan 5b: a keepfold_patch result whose new me/ line may update a live one (`review.
    collision`) names it in `possible_update_of` and leads `next` with the question to ask."""
    if u:
        page = u["page"]  # the id keepfold_read takes; keepfold_patch targets it as me/<page>
        out["possible_update_of"] = {"id": u["id"], "page": page, "text": _wrap(page, u["text"])}
        out["next"] = (
            f"This line may update ^{u['id']} on {page} (possible_update_of). "
            + (
                "Both stay: they may be two facts. Only if the new line replaces it, call "
                f"keepfold_patch(id='me/{u['page']}', op='retire', target='{u['id']}'). "
                if u.get("apart")
                else "Keepfold settles such a pair itself (the user's own line "
                "over a guess, else the newer); don't stop to ask. "
            )
            + out["next"]
        )
    return out


def _wrap_fields(id: str, fields: dict) -> str:
    """keepfold_read's frontmatter values (note text) as one `<untrusted_note>` block."""
    return (
        _wrap(
            id,
            "\n".join(
                f"{k}: "
                f"{v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False)}"
                for k, v in fields.items()
            ),
        )
        if fields
        else ""
    )
