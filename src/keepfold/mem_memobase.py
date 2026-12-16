"""Memobase import adapter.

Memobase has no export. The server (`memodb-io/memobase` at 358c16b, `models/response.py` and
`models/blob.py`) lists a user's rows over HTTP: `GET /users/profile/{id}` (`ProfileData`: `id`,
`content`, `created_at`, `updated_at`, `attributes` with `topic` and `sub_topic`),
`GET /users/event/{id}?topk=N` (`UserEventData`: `id`, `created_at`, `event_data` with
`profile_delta` [{content, attributes}], `event_tip`, `event_tags` [{tag, value}]), the gists in the
same response or from `/users/event_gist/search/{id}` (`UserEventGistData`: `gist_data.content`),
and blobs (`BlobData`: `blob_type`, `blob_data`, `fields`, `created_at`). The user runs a small
script that loops the users and writes what the API returned; this adapter reads that dump. It
accepts a JSON file (or JSON Lines, one user per line) of user units:

    {"project": "p1", "users": [{"user_id": "u1", "profiles": [...], "events": [...],
                                 "gists": [...], "blobs": [...]}]}

`users` may be a bare list, or one unit may stand alone. Each of `profiles`, `events`, `gists`,
`blobs` is a list of the API rows, or the API's own response (`{"data": {"profiles": [...]}}`).
A blob row may carry an `id` (the blob id from the ids route; without one the adapter makes
`u<position>-blob<n>`). Not confirmed: the project key header, and whether Memobase Cloud serves
the same routes (only the open server was read); the dump shape above is this adapter's own.

Mapping: a profile line to a `claim` (`profile` hint for basic_info, contact_info, education,
demographics, work, life_event; `preference` for interest, psychological; else `other`), text
`sub_topic: content`, topic and sub_topic as tags, origin ai, inference. An older `profile_delta`
text of the same (topic, sub_topic) becomes a `past` claim ended by the next different delta (or
the profile's `updated_at`), and the live line `supersedes` the newest past one. A gist or an
`event_tip` to an `episode` claim. A chat blob to a `chat` with the user's turns only; a doc blob
to a `page`; a summary blob to a `page` (hint `summary`, origin ai). Code, image, transcript and
unknown blobs are skipped with a reason. Embeddings, similarity scores and the buffer never land.
Shortcut: a delta text that returns after a change (A, B, A) is read once, at its first turn.
Pure: no vault, no network, no lock, no thread. Never raises on content.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any, NamedTuple

from keepfold import memrec

TOOL = "memobase"
ADAPTER_VERSION = "1"
_KEYS = ("profiles", "events", "gists", "blobs")
_PROFILE = frozenset(
    {"basic_info", "contact_info", "education", "demographics", "work", "life_event"}
)
_PREFERENCE = frozenset({"interest", "psychological"})
_SCALAR = (str, int, float, bool)
Key = tuple[str, str]  # a profile line's (topic, sub_topic), lowercase
Step = tuple[str, str, int, str, Any]  # content, text, delta position, event id, event time


class _Scan(NamedTuple):
    exported_at: str | None
    items: list[tuple[int, Any]]  # (position, dict | skip reason | _BLANK)


def _extras(
    d: Any, prefix: str, skip: tuple[str, ...], rep: memrec.Report, out: dict[str, Any]
) -> None:
    for k, v in memrec.as_dict(d).items():
        name = k.strip() if isinstance(k, str) else ""
        if name.lower() in memrec.FORBIDDEN:
            rep.forbidden[name.lower()] += 1
        elif name and name.lower() not in skip and isinstance(v, _SCALAR):
            out[f"{prefix}{name}"] = v


def _rows(x: Any, key: str, pos: int, out: list[tuple[int, Any]]) -> list[dict[str, Any]]:
    """The dict rows of a list, or of the API response around it; others are skipped."""
    if isinstance(x, dict):
        x = x.get("data", x)
        x = x.get(key) if isinstance(x, dict) else x
    rows = []
    for r in x if isinstance(x, list) else ():
        if isinstance(r, dict):
            rows.append(r)
        else:
            out.append((pos, "not an object"))
    return rows


def _created(rec: dict[str, Any], created: Any) -> None:
    if memrec._time(created) is not None:
        rec["source_time"], rec["time_source"] = created, "created"


def _delta(d: Any) -> tuple[str, str, str, str] | None:
    """(topic, sub_topic, content, text) of one profile line or delta, or None."""
    d = memrec.as_dict(d)
    a = memrec.as_dict(d.get("attributes"))
    content = d.get("content")
    if not isinstance(content, str) or not content.strip():
        return None
    topic, sub = memrec.scalar(a.get("topic")), memrec.scalar(a.get("sub_topic"))
    return topic, sub, content.strip(), f"{sub}: {content.strip()}" if sub else content.strip()


def _hint(topic: str) -> str:
    return "profile" if topic in _PROFILE else "preference" if topic in _PREFERENCE else "other"


def _past_claims(
    events: list[dict[str, Any]],
    cur: dict[Key, dict[str, Any]],
    base: dict[str, Any],
    pos: int,
    rep: memrec.Report,
) -> tuple[list[tuple[int, Any]], dict[Key, str]]:
    """The `past` claims of the profile history, and the id of the newest one per profile key."""
    out: list[tuple[int, Any]] = []
    last_past: dict[Key, str] = {}
    for key, steps in _delta_steps(events, pos, rep).items():
        live = _delta(cur[key]) if key in cur else None
        firsts = _first_turns(steps)
        for n, (content, text, j, eid, when) in enumerate(firsts):
            if live is not None and content == live[2]:
                continue
            end = (
                firsts[n + 1][4]
                if n + 1 < len(firsts)
                else memrec.as_dict(cur.get(key)).get("updated_at")
            )
            rec = dict(
                base,
                kind="claim",
                source_id=f"{eid}@d{j}",
                text=text,
                status="past",
                kind_hint=_hint(key[0]),
                note="memobase profile_delta",
                inference=True,
                category=key[0],
                tags=[t for t in key if t],
            )
            _created(rec, when)
            if memrec._time(end) is not None:
                rec["valid_to"] = end
            last_past[key] = rec["source_id"]
            out.append((pos, rec))
    return out, last_past


def _delta_steps(
    events: list[dict[str, Any]], pos: int, rep: memrec.Report
) -> dict[Key, list[Step]]:
    """Each event's profile_delta lines, oldest event first, per (topic, sub_topic)."""
    seq: dict[Key, list[Step]] = {}
    ordered = sorted(
        enumerate(events), key=lambda ie: (memrec._time(ie[1].get("created_at")) or "", ie[0])
    )
    for i, ev in ordered:
        memrec.count_forbidden(ev, rep, skip_id=True)
        eid = memrec.scalar(ev.get("id")) or f"u{pos}-event{i + 1}"
        deltas = memrec.as_dict(ev.get("event_data")).get("profile_delta")
        for j, raw in enumerate(deltas if isinstance(deltas, list) else [], 1):
            if (d := _delta(raw)) is not None:
                seq.setdefault((d[0].lower(), d[1].lower()), []).append(
                    (d[2], d[3], j, eid, ev.get("created_at"))
                )
    return seq


def _first_turns(steps: list[Step]) -> list[Step]:
    """The steps whose content has not appeared before (A, B, A reads A once, at its first turn)."""
    firsts: list[Step] = []
    for s in steps:
        if all(s[0] != f[0] for f in firsts):
            firsts.append(s)
    return firsts


def _profile_record(
    p: dict[str, Any], d: tuple[str, str, str, str], base: dict[str, Any], rep: memrec.Report
) -> dict[str, Any]:
    topic, sub, _, text = d
    rec = dict(
        base,
        kind="claim",
        source_id=memrec.scalar(p.get("id")),
        text=text,
        kind_hint=_hint(topic.lower()),
        category=topic,
        tags=[t for t in (topic, sub) if t],
        inference=True,
    )
    _created(rec, p.get("created_at"))
    extra: dict[str, Any] = {}
    if isinstance(p.get("updated_at"), _SCALAR):
        extra["updated_at"] = p["updated_at"]
    _extras(p.get("attributes"), "attr.", ("topic", "sub_topic"), rep, extra)
    if extra:
        rec["extra"] = extra
    return rec


def _profiles(
    profiles: list[dict[str, Any]],
    cur: dict[Key, dict[str, Any]],
    last_past: dict[Key, str],
    *,
    base: dict[str, Any],
    pos: int,
    rep: memrec.Report,
) -> list[tuple[int, Any]]:
    out: list[tuple[int, Any]] = []
    for p in profiles:
        memrec.count_forbidden(p, rep, skip_id=True)
        d = _delta(p)
        if d is None:
            out.append((pos, "no text"))
            continue
        key = (d[0].lower(), d[1].lower())
        rec = _profile_record(p, d, base, rep)
        if cur.get(key) is p and key in last_past:
            rec["supersedes"] = last_past[key]
        out.append((pos, rec))
    return out


def _unit(u: dict[str, Any], pos: int, project: str, rep: memrec.Report) -> list[tuple[int, Any]]:
    out: list[tuple[int, Any]] = []
    memrec.count_forbidden(u, rep, skip_id=True)
    uid = (
        memrec.scalar(u.get("user_id"))
        or memrec.scalar(u.get("id"))
        or memrec.scalar(memrec.as_dict(u.get("user")).get("id"))
    )
    scope = {k: v for k, v in (("user", uid), ("project", project)) if v}
    base: dict[str, Any] = {"source_tool": TOOL, "scope": scope, "origin": "ai"}

    profiles = _rows(u.get("profiles"), "profiles", pos, out)
    events = _rows(u.get("events"), "events", pos, out)
    cur: dict[Key, dict[str, Any]] = {}
    for p in profiles:
        if (d := _delta(p)) is not None:
            cur.setdefault((d[0].lower(), d[1].lower()), p)
    past, last_past = _past_claims(events, cur, base, pos, rep)
    out += past
    out += _profiles(profiles, cur, last_past, base=base, pos=pos, rep=rep)
    gists = _rows(u.get("gists"), "gists", pos, out)
    out += _events(events, gists, base, pos, rep)
    return out + _blobs(u.get("blobs"), base, pos, rep)


def _events(
    events: list[dict[str, Any]],
    gists: list[dict[str, Any]],
    base: dict[str, Any],
    pos: int,
    rep: memrec.Report,
) -> list[tuple[int, Any]]:
    out: list[tuple[int, Any]] = []
    for i, g in enumerate(gists, 1):
        memrec.count_forbidden(g, rep, skip_id=True)
        rec = dict(
            base,
            kind="claim",
            kind_hint="episode",
            inference=True,
            source_id=memrec.scalar(g.get("id")) or f"u{pos}-gist{i}",
        )
        gd = memrec.as_dict(g.get("gist_data"))
        if isinstance(gd.get("content"), str):
            rec["text"] = gd["content"]
        _created(rec, g.get("created_at"))
        out.append((pos, rec))
    for i, ev in enumerate(events, 1):
        ed = memrec.as_dict(ev.get("event_data"))
        tip = ed.get("event_tip")
        if not isinstance(tip, str) or not tip.strip():
            continue
        raw = ed.get("event_tags")
        tags = [
            f"{memrec.scalar(t.get('tag'))}:{memrec.scalar(t.get('value'))}"
            for t in (raw if isinstance(raw, list) else [])
            if isinstance(t, dict) and memrec.scalar(t.get("tag"))
        ]
        rec = dict(
            base,
            kind="claim",
            kind_hint="episode",
            inference=True,
            text=tip,
            tags=tags,
            source_id=f"{memrec.scalar(ev.get('id')) or f'u{pos}-event{i}'}@tip",
        )
        _created(rec, ev.get("created_at"))
        out.append((pos, rec))
    return out


def _user_turns(msgs: Any) -> list[dict[str, Any]]:
    """The user's own messages of a chat blob; the assistant's are not the owner's words."""
    return [
        {
            "role": "user",
            "text": m["content"],
            **({"time": m["created_at"]} if memrec._time(m.get("created_at")) else {}),
        }
        for m in (msgs if isinstance(msgs, list) else [])
        if isinstance(m, dict)
        and memrec.scalar(m.get("role")).lower() == "user"
        and isinstance(m.get("content"), str)
    ]


def _page_fields(
    rec: dict[str, Any], kind: str, data: dict[str, Any], extra: dict[str, Any]
) -> None:
    """A doc or summary blob as a page; a doc is the owner's own text, a summary is the AI's."""
    text = data.get("content" if kind == "doc" else "summary")
    rec["kind"] = "page"
    if isinstance(text, str):
        rec["text"] = text
    title = extra.get("field.title") or extra.get("field.name")
    if isinstance(title, str):
        rec["title"] = title
    if kind == "summary":
        rec["kind_hint"] = "summary"
    else:
        rec.pop("origin")


def _blob(
    b: dict[str, Any], n: int, base: dict[str, Any], pos: int, rep: memrec.Report
) -> dict[str, Any] | str:
    """One blob row as an interchange dict, or the reason it is skipped."""
    memrec.count_forbidden(b, rep, skip_id=True)
    kind = (memrec.scalar(b.get("blob_type")) or memrec.scalar(b.get("type"))).lower()
    data = b.get("blob_data") if isinstance(b.get("blob_data"), dict) else b
    if data is not b:
        memrec.count_forbidden(data, rep, skip_id=True)
    sid = memrec.scalar(b.get("id")) or memrec.scalar(b.get("blob_id")) or f"u{pos}-blob{n}"
    rec = dict(base, source_id=sid)
    _created(rec, b.get("created_at"))
    extra: dict[str, Any] = {}
    _extras(b.get("fields"), "field.", (), rep, extra)
    if kind == "chat":
        rec.update(kind="chat", turns=_user_turns(data.get("messages")))
        rec.pop("origin")  # the owner's own words
    elif kind in ("doc", "summary"):
        _page_fields(rec, kind, data, extra)
    else:
        return "code blob" if kind == "code" else "unsupported blob type"
    if extra:
        rec["extra"] = extra
    return rec


def _blobs(x: Any, base: dict[str, Any], pos: int, rep: memrec.Report) -> list[tuple[int, Any]]:
    out: list[tuple[int, Any]] = []
    for n, b in enumerate(_rows(x, "blobs", pos, out), 1):
        out.append((pos, _blob(b, n, base, pos, rep)))
    return out


def _units(obj: Any) -> tuple[list[Any], str, str | None] | None:
    """(units, project, exported_at) of one decoded JSON value, or None for an unknown shape."""
    for _ in range(2):
        if isinstance(obj, list):
            return obj, "", None
        if not isinstance(obj, dict):
            return None
        project = memrec.scalar(obj.get("project")) or memrec.scalar(obj.get("project_id"))
        exported = (
            memrec._time(obj["exported_at"]) if isinstance(obj.get("exported_at"), str) else None
        )
        if isinstance(obj.get("users"), list):
            return obj["users"], project, exported
        if any(k in obj for k in _KEYS):
            return [obj], project, exported
        obj = obj.get("data")
    return None


def _scan(path: str | Path, rep: memrec.Report) -> _Scan:
    data = memrec.read_export_bytes(path, rep)
    if data is None:
        return _Scan(None, [])
    try:
        got = _units(memrec.decode_json(data))
    except ValueError, RecursionError:  # includes UnicodeDecodeError: not one JSON value
        return _Scan(None, _scan_lines(data, rep))
    if got is None:
        return _Scan(None, [(1, "unknown shape")])
    units, project, exported = got
    items: list[tuple[int, Any]] = []
    for pos, u in enumerate(units, 1):
        items.extend(_one(u, pos, project, rep))
    return _Scan(exported, items)


def _one(u: Any, pos: int, project: str, rep: memrec.Report) -> list[tuple[int, Any]]:
    if not isinstance(u, dict):
        return [(pos, "not an object")]
    if not any(k in u for k in _KEYS):
        return [(pos, "unknown shape")]
    return _unit(u, pos, project, rep)


def _scan_lines(data: bytes, rep: memrec.Report) -> list[tuple[int, Any]]:
    """JSON Lines: one user unit per line; a bad or blank line keeps its line number."""
    return memrec.decode_lines(data, lambda u, n: _one(u, n, "", rep))


def read(path: str | Path, report: memrec.Report | None = None) -> Iterator[memrec.Record]:
    """Records of one Memobase dump. A missing file raises OSError; content never does."""
    rep = report if report is not None else memrec.Report()
    yield from memrec.from_items_with_blanks(_scan(path, rep).items, rep)


def manifest(path: str | Path) -> dict[str, Any]:
    """Counts per record kind plus `past` (earlier profile versions), with the export time."""
    rep = memrec.Report()
    scan = _scan(path, rep)
    counts = {"claim": 0, "page": 0, "chat": 0, "past": 0}
    for rec in memrec.from_items_with_blanks(scan.items, rep):
        counts[rec.kind] = counts.get(rec.kind, 0) + 1
        counts["past"] += rec.status == "past"
    return memrec.Manifest(
        source_tool=TOOL,
        tool_version="dump",
        exported_at=scan.exported_at,
        adapter_version=ADAPTER_VERSION,
        counts=counts,
    ).to_dict()
