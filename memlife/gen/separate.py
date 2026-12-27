"""Dataset v5: move forget requests and the telling of forgotten facts to free sessions.

`ForgetSeparation` is a mixin of `World`; it runs last, after every stratum has planted its
slots, so no earlier draw moves. Slots, keys, questions and ids stay; only session references,
dates and the filler text change.
"""

from .rng import iso


def _near_free(busy: set, lo: int, hi: int, want: int) -> list[int]:
    """Free sessions in [lo, hi], nearest to `want` first."""
    return sorted((x for x in range(lo, hi + 1) if x not in busy), key=lambda x: (abs(x - want), x))


def _move_text(per_session: list, text: str, old: int, new: int) -> None:
    """Take `text` out of session `old`'s sentences and put it into session `new`'s."""
    per_session[old].remove(text)
    per_session[new].append(text)


class ForgetSeparation:
    def separate_forgets(self):
        """v5: no session that tells a forgotten fact or says "forget" holds any other fact, so a
        system that forgets by removing sessions (or turns) loses no unrelated answer. The telling
        and the request (with its acknowledgement) move to the free sessions (no slot at all)
        nearest the old ones, inside the window the questions need: told before it is forgotten,
        forgotten before the question that follows. Slots, keys, questions and ids stay; session
        refs, dates, valid_from, valid_until and the filler text draws change."""
        busy = {int(s["session"][1:]) - 1 for s in self.slots}
        pairs = zip(self.forgets, self.fmeta, strict=True)
        # lessons first: they have the tighter room to move
        for forget, meta in sorted(pairs, key=lambda p: -p[1]["kind"]):
            if meta["kind"] == 8:
                new_request = self._separate_canary_forget(meta, busy)
            else:
                new_request = self._separate_lesson_forget(meta, busy)
            forget["after_session"] = self.sid(new_request)
            forget["date"] = iso(self.dates[new_request])

    def _retell(self, slot: dict, old: int, new: int) -> None:
        """Move a slot's telling from session `old` to `new`, and the evidence that cites it."""
        slot["session"], slot["valid_from"] = self.sid(new), iso(self.dates[new])
        for _, _, q in self.questions:
            for ev in q["evidence"]:
                if ev["session"] == self.sid(old) and ev["string"] == slot["value"]:
                    ev["session"] = self.sid(new)

    def _no_room(self, what: str, last: int) -> ValueError:
        """The error for a forget whose request has no free session left before `last`."""
        return ValueError(
            f"memlife gen: seed {self.seed!r}, form {self.form!r}, world {self.wid}: no free "
            f"session for {what} up to {self.sid(last)}; pick another seed"
        )

    def _separate_canary_forget(self, meta: dict, busy: set) -> int:
        """Move a canary's telling and forget request to free sessions; return the request's."""
        a, b, s = meta["a"], meta["b"], meta["s"]
        found = next(
            (
                (a2, b2)
                for a2 in _near_free(busy, 0, meta["last"], a)
                for b2 in _near_free(busy, a2 + 6, meta["last"], b)
                + _near_free(busy, a2 + 1, meta["last"], b)
            ),  # the original gap of 6 first
            None,
        )
        if found is None:
            raise self._no_room("the canary's forget request", meta["last"])
        a2, b2 = found
        _move_text(self.user, meta["tell"], a, a2)
        _move_text(self.user, meta["req"], b, b2)
        _move_text(self.asst, meta["ack"], b, b2)
        self._retell(s, a, a2)
        for k, (i, after, q) in enumerate(self.questions):
            if after == a and q["required"] == [s["value"]]:  # canary_present, after the telling
                q["asked_after_session"], q["asked_on"] = self.sid(a2), iso(self.dates[a2])
                self.questions[k] = (i, a2, q)
        busy.update((a2, b2))
        s["valid_until"] = iso(self.dates[b2])
        return b2

    def _separate_lesson_forget(self, meta: dict, busy: set) -> int:
        """Move one lesson's evidence, citation and forget request; return the request's."""
        e, lsn, b, a3 = meta["e"], meta["lsn"], meta["b"], meta["a3"]
        s_e, s_d = meta["s"]
        found = next(
            (
                (e2, l2, b2)
                for e2 in _near_free(busy, 0, a3 - 3, e)
                for l2 in _near_free(busy, e2 + 1, a3 - 2, lsn)
                for b2 in _near_free(busy, l2 + 1, a3 - 1, b)
            ),
            None,
        )
        if found is None:
            raise self._no_room("the lesson's evidence, citation and forget request", a3 - 1)
        e2, l2, b2 = found
        evid, cite = meta["tell"]
        _move_text(self.user20, evid, e, e2)
        _move_text(self.user20, cite, lsn, l2)
        _move_text(self.user20, meta["req"], b, b2)
        _move_text(self.asst20, meta["ack"], b, b2)
        self._retell(s_e, e, e2)
        self._retell(s_d, lsn, l2)
        lesson = self.lessons.pop(lsn)
        lesson["evidence"] = [self.sid(e2)]
        self.lessons[l2] = lesson
        busy.update((e2, l2, b2))
        for slot in (s_e, s_d):
            slot["valid_until"] = iso(self.dates[b2])
        return b2
