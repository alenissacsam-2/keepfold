"""The night's disagreement flags (night.nli) as Review cards (`contra_cards`) and as the "(ask)"
mark of a served row (`contra_asks`). Private pages appear only when the app's Review asks."""

from __future__ import annotations

from keepfold.render import plain

from . import limits

__all__ = (
    "contra_cards",
    "contra_asks",
)


def contra_cards(vault, events, today: str, private: bool = False) -> list[dict]:
    """The night's disagreement flags that wait (night.nli.pending) as Review cards
    {key (the pid), by (Keepfold's words), a, b}, each side {page, title, date, origin (words),
    text}; every text is note text, shown through `plain`. Keepfold never says which side is
    right. Nothing is read unless a flag waits (nli.live, from the log alone). `private` (only the
    app's Review passes it): also the flags with a private page, whose private side says
    so in its origin words; no other caller ever gets one."""
    from keepfold.catalog import Catalog
    from keepfold.index import Index
    from keepfold.night import nli

    if not nli.live(events, today) and not (private and nli.stored_live(vault, events, today)):
        return []  # no flag waits: no index is opened
    idx = Index(vault, Catalog.load(vault))
    try:
        flags = nli.pending(vault, today, events, idx, private)
        paths = {i: idx._rel(p) for p, i in idx._ids.items()} if flags else {}
    finally:
        idx.close()

    def side(x: dict) -> dict:
        word = limits.CONTRA_ORIGIN.get(x["origin"], "imported")
        if x["origin"] == "chat" and not x["own"]:
            word = "imported"
        if x["origin"] == "AI" and x.get("app"):
            word = f"{plain(x['app'], 40)} wrote"  # the app's handshake name: "Cursor wrote"
        if x["private"]:
            word += ", Private page"
        return {
            "page": x["page"],
            "path": paths.get(x["page"]),
            "title": plain(x["title"], 80),
            "date": x["date"] or "",
            "origin": word,
            "private": x["private"],
            "text": plain(x["text"], limits.SHOWN),
        }

    return [
        {
            "key": f["pid"],
            "by": limits.CONTRA_BY.get(f["by"], "meaning check"),
            "a": side(f["a"]),
            "b": side(f["b"]),
            "private": f["private"],
        }
        for f in flags
    ]


def contra_asks(vault, view, idx, today: str, memo: dict, in_scope) -> dict[str, tuple[str, str]]:
    """{page id: (why, detail)} for a served row's "(ask)" mark (cascade.line): a page
    in a waiting flag whose other page `in_scope(id)` says the client may get. `why` holds ids
    only; `detail` is the other statement, plain, at most 120 characters (note text: the caller
    serves it inside the untrusted wrap). The flags are folded once per log, index and day
    (`memo`, the caller's dict); nothing is read while the log holds no flag."""
    if not view.of_kinds(("log:contradiction",)):
        return {}
    from keepfold.night import nli

    key = (view.kinds(("log:contradiction", "change", "void")), idx.gen, today)
    if memo.get("key") != key:
        memo["flags"] = nli.pending(vault, today, view.events, idx)
        memo["key"] = key
    out: dict[str, tuple[str, str]] = {}
    for f in memo["flags"]:
        for x, y in ((f["a"], f["b"]), (f["b"], f["a"])):
            if x["page"] not in out and in_scope(y["page"]):
                out[x["page"]] = (f"may disagree with [[{y['page']}]]", plain(y["text"], 120))
    return out
