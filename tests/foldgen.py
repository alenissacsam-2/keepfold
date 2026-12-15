"""Hypothesis generator of real-shaped event histories for the fold-cache tests (R72 §5.1).

`histories()` draws a list of events in ARRIVAL order: ask, grade (with a ref or standalone),
taught, self_report (some regrading a voided grade via `regrade_of`), problem_status, void (of
an earlier grade, ask or remap), remap (chains and cycles happen), touch, chat_saved, change
(plain, and one that writes a claim tier), reconfirm. A skewed clock makes some events older
than ones that arrived before them (a late event from another device). `view_order` is the
order a merged view holds them: sorted by (ts, id).

Shapes follow what EventLog.append writes: id (26 Crockford characters, time first), key, ts,
day, session, kind, source, schema, then the client fields."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from hypothesis import strategies as st

from keepfold import events

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
T0 = datetime(2026, 1, 1, 8, 0, 0, tzinfo=UTC)
CONCEPTS = [f"concept:c{i}" for i in range(5)]
PROBLEMS = [f"problem:p{i}" for i in range(3)]
MISTAKES = ["m1", "m2"]
SESSIONS = ["s_01J00000000000000000000001", "s_01J00000000000000000000002", "cli"]
VERDICTS = ["correct", "partial", "wrong"]
KINDS = (
    "ask",
    "grade",
    "taught",
    "self_report",
    "problem_status",
    "void",
    "remap",
    "touch",
    "chat_saved",
    "change",
    "claim_change",
    "reconfirm",
)


def _enc(n: int, width: int) -> str:
    out = []
    for _ in range(width):
        n, r = divmod(n, 32)
        out.append(CROCKFORD[r])
    return "".join(reversed(out))


def make_id(ts: datetime, serial: int) -> str:
    """Time-ordered like a ULID: the ms in the first 10 characters, a serial in the rest."""
    return _enc(int(ts.timestamp() * 1000), 10) + _enc(serial, 16)


def view_order(evs: list[dict]) -> list[dict]:
    return sorted(evs, key=lambda e: (e["ts"], e["id"]))


@st.composite
def histories(draw, min_size: int = 0, max_size: int = 40, skew: bool = True) -> list[dict]:
    """A list of events in arrival order (see the module docstring)."""
    out: list[dict] = []
    asks: list[str] = []
    grades: list[str] = []
    remaps: list[str] = []
    voided: list[str] = []  # grades a void already names
    clock = T0
    for serial in range(draw(st.integers(min_size, max_size))):
        clock += timedelta(seconds=draw(st.integers(0, 3 * 86400 if serial % 7 == 6 else 3000)))
        ts = clock
        if skew and draw(st.integers(0, 9)) == 0:  # a late older event, or a device clock behind
            ts = clock - timedelta(seconds=draw(st.integers(1, 4 * 86400)))
        what = draw(st.sampled_from(KINDS))
        eid = make_id(ts, serial)
        ev = {
            "id": eid,
            "key": eid,
            "ts": ts.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": events.local_day(ts, UTC),
            "session": draw(st.sampled_from(SESSIONS)),
            "source": "tutor",
            "schema": 1,
        }
        obj = draw(st.sampled_from(CONCEPTS))
        if what == "ask":
            ev |= {
                "kind": "ask",
                "object": obj,
                "item_type": draw(st.sampled_from(["recall", "application", "transfer"])),
                "question": f"q{serial}?",
                "answer_key": f"a{serial}",
            }
            if draw(st.booleans()):
                ev["problem"] = draw(st.sampled_from(PROBLEMS))
            if draw(st.integers(0, 3)) == 0:
                ev["also"] = [draw(st.sampled_from(CONCEPTS))]
            if draw(st.integers(0, 3)) == 0:
                ev["targets_mistakes"] = [draw(st.sampled_from(MISTAKES))]
            asks.append(eid)
        elif what == "grade":
            ev |= {
                "kind": "grade",
                "verdict": draw(st.sampled_from(VERDICTS)),
                "confidence": draw(st.integers(1, 4)),
                "hints": draw(st.integers(0, 3)),
                "grader": {"client": "c", "model": "m"},
            }
            if asks and draw(st.booleans()):
                ev["ref"] = draw(st.sampled_from(asks))
            else:
                ev["object"] = obj
            grades.append(eid)
        elif what == "taught":
            ev |= {"kind": "taught", "object": obj}
        elif what == "self_report":
            pl = {
                "kind": "self_report",
                "verdict": draw(st.sampled_from(VERDICTS)),
                "concept": obj.split(":", 1)[1],
            }
            if voided and draw(st.booleans()):
                pl["regrade_of"] = draw(st.sampled_from(voided))
            ev |= {"kind": "log", "object": obj, "payload": pl}
        elif what == "problem_status":
            ev |= {
                "kind": "log",
                "payload": {
                    "kind": "problem_status",
                    "problem": draw(st.sampled_from(PROBLEMS)).split(":")[1],
                    "status": draw(st.sampled_from(["todo", "solved", "stuck"])),
                },
            }
        elif what == "void":
            pool = [*grades, *asks, *remaps]
            if not pool:
                continue
            ref = draw(st.sampled_from(pool))
            ev |= {"kind": "void", "ref": ref, "payload": {"reason": "mistake"}}
            if ref in grades:
                voided.append(ref)
        elif what == "remap":
            ev |= {"kind": "remap", "ref": obj, "object": draw(st.sampled_from(CONCEPTS))}
            remaps.append(eid)
        elif what == "touch":
            ev |= {"kind": "log", "payload": {"kind": "touch", "ids": [obj.split(":", 1)[1]]}}
        elif what == "chat_saved":
            ev |= {
                "kind": "log",
                "source": "imported",
                "payload": {
                    "kind": "chat_saved",
                    "source": "claude",
                    "chat_id": f"chat{serial}",
                    "title": "t",
                    "pages": [f"page{serial}"],
                    "auto": True,
                },
            }
        elif what == "change":
            ev |= {"kind": "change", "payload": {"note": "edit", "tool": "keepfold_patch"}}
        elif what == "claim_change":
            ev |= {
                "kind": "change",
                "payload": {
                    "change": {
                        "id": "me",
                        "tier": draw(st.sampled_from(["agent", "confirmed", "typed"])),
                        "claim": [f"cl{draw(st.integers(0, 3))}"],
                    }
                },
            }
        else:
            ev |= {
                "kind": "log",
                "payload": {
                    "kind": "reconfirm",
                    "claim": f"cl{draw(st.integers(0, 3))}",
                    "verdict": draw(st.sampled_from(["yes", "no"])),
                    "confirm": draw(st.sampled_from(["clicked", "relayed"])),
                },
            }
        out.append(ev)
    return out
