"""F2 (7 Dec leak review): `GET /api/team/who` reads each space's event log once per request, not
once per hit, and answers exactly as the per-hit path did."""

from __future__ import annotations

from keepfold_business import queue
from test_onboarding import Clock, seed_who, who  # noqa: F401
from test_onboarding import w as w  # noqa: F401

from keepfold import events


def _count_reads(monkeypatch) -> list[str]:
    reads: list[str] = []
    real = events.EventLog.iter_events

    def counting(self, *a, **k):
        reads.append(str(getattr(self, "vault", self)))
        return real(self, *a, **k)

    monkeypatch.setattr(events.EventLog, "iter_events", counting)
    return reads


def test_who_reads_a_space_log_once_however_many_hits(w, monkeypatch):
    seed_who(w)  # ops holds two matching pages, hr one; the steward "a" reads both spaces
    reads = _count_reads(monkeypatch)
    body = who(w, "a").json()
    assert len(body["pages"]) == 3
    assert len(reads) == 2 and len(set(reads)) == 2, reads  # one read per space, not per hit


def test_who_answers_the_same_as_the_per_hit_path(w, monkeypatch):
    seed_who(w)
    new = {u: who(w, u).json() for u in ("a", "b")}
    real = queue.attribution
    monkeypatch.setattr(queue, "attribution", lambda vault, pid, events=None: real(vault, pid))
    old = {u: who(w, u).json() for u in ("a", "b")}
    assert new == old and new["a"]["people"]
