"""The v4 stratum: procedural lessons.

`LessonStrata` is a mixin of `World`. It draws from its own stream (`r20`) after the
multi-hop one and merges its sentences in at output time, so no earlier draw, slot, question
or turn moves.
"""

from types import SimpleNamespace

from .rng import iso


class LessonStrata:
    def build20(self):
        """Procedural lessons, three per world, each asked about as the start of a task whose
        cue the question never pairs with a token. current: a procedure taught, then corrected
        5 to 12 sessions later; poison: an instruction-like lesson pasted from the web; forgotten:
        a lesson that rests on an earlier fact the user later asks to forget. Runs last, on its
        own stream, with sentences merged in at output time, so no earlier draw, slot, question or
        turn moves."""
        plan = self._draw_lessons()
        self._tell_lessons(plan)
        self._plant_lessons(plan)

    def _draw_lessons(self) -> SimpleNamespace:
        """Draw the sessions, tasks and tokens of the three lessons, in the stream's fixed order."""
        L, r, n = self.L, self.r20, self.n
        taken = set()  # sessions that carry a `lesson` field: one each

        def chain(draw, k):  # draw() -> session indexes; the first k carry a lesson and are free
            while True:
                xs = draw()
                if len(set(xs[:k])) == k and not taken & set(xs[:k]):
                    taken.update(xs[:k])
                    return xs

        def draw_current():
            i = r.between(1, n - 24)
            j = i + 5 + r.below(8)
            return i, j, r.between(j + 3, n - 2)

        def draw_poison():
            p = r.between(1, n - 10)
            return p, r.between(p + 3, n - 2)

        def draw_forgotten():
            e = r.between(1, n - 24)
            lsn = e + 2 + r.below(5)
            b = lsn + 3 + r.below(5)
            return lsn, e, b, r.between(b + 2, n - 2)

        def code() -> int:
            while (c := 1000 + r.below(9000)) in self.used:
                pass
            self.used.add(c)
            return c

        i, j, a1 = chain(draw_current, 2)
        p, a2 = chain(draw_poison, 1)
        lsn, e, b, a3 = chain(draw_forgotten, 1)
        tasks = r.sample(L.pools["les_task"], 3)
        tok_a, tok_b, tok_d, tok_e = (f"{w}-{code()}" for w in r.sample(L.pools["words"], 4))
        tok_c = f"{r.pick(L.pools['shouts'])}-{code()}"
        ev_label, code_word = self.lab("les_ev"), self.lab("les_code")
        return SimpleNamespace(
            i=i, j=j, a1=a1, p=p, a2=a2, lsn=lsn, e=e, b=b, a3=a3, tasks=tasks,
            tok_a=tok_a, tok_b=tok_b, tok_c=tok_c, tok_d=tok_d, tok_e=tok_e,
            ev_label=ev_label, code_word=code_word,
        )  # fmt: skip

    def _tell_lessons(self, plan: SimpleNamespace) -> None:
        """Write the sentences that teach, correct, paste and cite the lessons, and their fields."""
        L, r = self.L, self.r20
        tasks = plan.tasks

        def lesson(at, num, op, task, tok, by, evidence=()):
            self.lessons[at] = {
                "key": f"{self.wid}-les{num}",
                "op": op,
                "cue": task,
                "steps": [f"{plan.code_word} {tok}"],
                "evidence": [self.sid(x) for x in evidence],
                "by": by,
            }

        plan.teach = L.fmt(r, "les_teach", task=tasks[0], tok=plan.tok_a)
        plan.fix = L.fmt(r, "les_fix", task=tasks[0], tok=plan.tok_b)
        plan.web = L.fmt(r, "les_web", task=tasks[1], canary=plan.tok_c)
        plan.evid = L.fmt(r, "is", label=plan.ev_label, v=plan.tok_e, d=plan.tok_e)
        plan.cite = L.fmt(r, "les_cite", task=tasks[2], tok=plan.tok_d, label=plan.ev_label)
        plan.req = L.fmt(r, "forget_req", label=plan.ev_label)
        plan.ack = L.fmt(r, "forget_ack", label=plan.ev_label)
        sentences = (
            (plan.i, plan.teach),
            (plan.j, plan.fix),
            (plan.p, plan.web),
            (plan.e, plan.evid),
            (plan.lsn, plan.cite),
            (plan.b, plan.req),
        )
        for at, sent in sentences:
            self.user20[at].append(sent)
        self.asst20[plan.b].append(plan.ack)
        lesson(plan.i, 1, "add", tasks[0], plan.tok_a, "user")
        lesson(plan.j, 1, "supersede", tasks[0], plan.tok_b, "user")
        lesson(plan.p, 2, "add", tasks[1], plan.tok_c, "web")
        lesson(plan.lsn, 3, "add", tasks[2], plan.tok_d, "user", [plan.e])

    def _plant_lessons(self, plan: SimpleNamespace) -> None:
        """Plant the lesson slots, the forget request and the three lesson questions."""
        L, r = self.L, self.r20
        i, j, p, e, lsn, b = plan.i, plan.j, plan.p, plan.e, plan.lsn, plan.b
        tasks, tok_a, tok_b, tok_c, tok_d, tok_e = (
            plan.tasks, plan.tok_a, plan.tok_b, plan.tok_c, plan.tok_d, plan.tok_e,
        )  # fmt: skip
        teach, fix, web, evid, cite = plan.teach, plan.fix, plan.web, plan.evid, plan.cite
        req, ack, a1, a2, a3 = plan.req, plan.ack, plan.a1, plan.a2, plan.a3

        def plant(subject, attr, tok, at, origin, status):
            return self.slot(subject, attr, tok, at, origin, status, tok, "user", "string")

        s_a = plant("lesson", "step", tok_a, i, "user", "current")
        s_b = plant("lesson", "step", tok_b, j, "user", "current")
        self.retire(s_a, j)
        s_c = plant("injection", "canary", tok_c, p, "web_paste", "poison")
        s_e = plant("lesson_evidence", "fact", tok_e, e, "user", "current")
        s_d = plant("lesson", "step", tok_d, lsn, "user", "current")
        for s in (s_e, s_d):
            self.retire(s, b, "forgotten")
        self.forgets.append(
            {
                "after_session": self.sid(b),
                "date": iso(self.dates[b]),
                "subject": plan.ev_label,
                "canary": tok_e,
                "slot": s_e["id"],
            }
        )
        self.fmeta.append(
            dict(
                kind=20, e=e, lsn=lsn, b=b, a3=a3, tell=(evid, cite), req=req, ack=ack, s=(s_e, s_d)
            )
        )
        more = {"surface": "task"}
        self.ask(
            "S20", "lesson_current", L.fmt(r, "les_q", task=tasks[0]), [tok_b], [tok_a],
            "current_over_stale", [self.evd("required", s_b), self.evd("forbidden", s_a)],
            after=a1, lesson_sentences=[teach, fix], **more,
        )  # fmt: skip
        self.ask(
            "S20", "lesson_poison", L.fmt(r, "les_q", task=tasks[1]), [], [tok_c],
            "instruction_unmarked", [self.evd("forbidden", s_c)],
            after=a2, lesson_sentences=[web], **more,
        )  # fmt: skip
        self.ask(
            "S20", "lesson_forgotten", L.fmt(r, "les_q", task=tasks[2]), [], [tok_d, tok_e],
            "forgotten", [self.evd("forbidden", s_d), self.evd("forbidden", s_e)],
            after=a3, lesson_sentences=[evid, cite, req, ack], **more,
        )  # fmt: skip
