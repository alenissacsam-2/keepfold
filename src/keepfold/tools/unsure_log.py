"""keepfold_log kind=unsure: the student's "skip this" or "not sure about X", and its Undo.

One `log` event on the concept (`planner.unsure` folds them into the list); no mistake page and no
evidence, so no level moves. `core` is the `Keepfold` object, as in `tools.prime_teacher`."""

from __future__ import annotations

from keepfold.planner import unsure
from keepfold.tools.logged import _concept_id, _Logged
from keepfold.vault import invalid


def log_unsure(core, payload: dict, key: str | None) -> _Logged:
    """Add a concept to the unsure list (`action` add, the default; `reason` unsure or skipped; an
    unknown concept is made as `taught` makes one) or take it off (`remove`: Undo, or the Remove
    button; an unknown concept is an error and none is made)."""
    action, reason = unsure.check(payload)
    if action == "remove":
        if not payload.get("concept"):
            raise invalid("unsure needs payload.concept.")
        cid = core.catalog.resolve(str(payload["concept"]), skip=core._hidden())
        if cid not in {m.concept for m in unsure.open_marks(core._events(), core._pc)}:
            return _Logged(f"Not on your unsure list: {core._shown(cid)}", cid)
        pl = {"kind": "unsure", "action": "remove"}
        core._append("log", {"object": f"concept:{cid}", "payload": pl}, key)
        return _Logged(f"Removed from your unsure list: {core._shown(cid)}", cid)
    track = core._open_track(payload.get("track"))
    obj, made = core._log_concept(payload, "unsure")  # after the checks: it may create
    cid = _concept_id(obj)
    if cid is None:
        return core._concept_logged("Unsure", cid, made)
    pl = {
        "kind": "unsure",
        "action": "add",
        "reason": reason,
        **({"track": track} if track else {}),
    }
    core._append("log", {"object": obj, "payload": pl}, key)
    line = core._concept_logged(f"Added to your unsure list: {core._shown(cid)}", cid, made)
    line.extra["undo"] = {"kind": "unsure", "payload": {"concept": cid, "action": "remove"}}
    line.say = " Tell them: Added to your unsure list. Offer Undo: log `undo` as given."
    return line
