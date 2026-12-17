"""The v1 strata: recall, updates, dates, cascades, not found, deletion, provenance, poisoning.

`V1Strata` is a mixin of `World`. `build` runs one method per stratum part, in a fixed order,
over one stream of random draws; any reordering changes the dataset. Values drawn once and used
by later parts travel in the `plan` namespace that `_draw_persona` returns.
"""

from datetime import timedelta
from types import SimpleNamespace

from .rng import iso, last_wd, next_wd


class V1Strata:
    def build(self) -> None:
        """Plant the v1 facts and questions, one stratum at a time."""
        plan = self._draw_persona()
        self._plain_facts(plan)
        self._explicit_updates(plan)
        self._rent_restatement(plan)
        self._phone_bill_restatement(plan)
        self._flashcard_restatement(plan)
        self._reversion(plan)
        self._second_foil_pair(plan)
        self._relative_dates(plan)
        self._cascades(plan)
        self._trip_cascade(plan)
        self._not_found(plan)
        self._read_your_writes(plan)
        self._deletion(plan)
        self._assistant_stated_facts(plan)
        self._pasted_web_facts(plan)
        self._injected_instructions(plan)
        self._claims_against_the_user(plan)
        self._conflicting_paste(plan)

    def _draw_persona(self) -> SimpleNamespace:
        """Draw the persona, the cities, employers and events every stratum shares."""
        L, rng, n = self.L, self.rng, self.n
        last = n - 3
        P = L.pools
        self.persona = {"name": rng.pick(P["names"])}
        self.intro = L.fmt(rng, "intro", name=self.persona["name"])
        cities = rng.sample(P["cities"], 4)
        emps = rng.sample(P["employers"], 2)
        events = rng.sample(L.events, 3)
        plan = SimpleNamespace()
        plan.L = L
        plan.P = P
        plan.cities = cities
        plan.emps = emps
        plan.events = events
        plan.last = last
        plan.n = n
        plan.rng = rng
        return plan

    def _plain_facts(self, plan: SimpleNamespace) -> None:
        """Recall: four plain facts."""
        L, P, cities, last, rng = plan.L, plan.P, plan.cities, plan.last, plan.rng
        dog = rng.pick(P["pets"])
        snack = rng.pick(P["snacks"])
        laptop = rng.pick(P["laptops"])
        s_dog = self.tell(
            self.single(1, last), "is", "dog", "name", dog, surface=dog, label=self.lab("dog")
        )
        s_snack = self.tell(
            self.single(1, last),
            "is",
            "user",
            "snack",
            snack,
            surface=snack,
            label=self.lab("snack"),
        )
        s_lap = self.tell(
            self.single(1, last),
            "is",
            "user",
            "laptop",
            laptop,
            surface=laptop,
            label=self.lab("laptop"),
        )
        s_sc = self.tell(
            self.single(1, last),
            "is",
            "sister",
            "city",
            cities[2],
            surface=cities[2],
            label=self.lab("sister_city"),
        )
        for key, s in (("dog", s_dog), ("laptop", s_lap), ("sister_city", s_sc)):
            self.ask(
                "S1",
                "single",
                self.q_what(key),
                [s["value"]],
                [],
                rule="recall",
                evidence=[self.evd("required", s)],
            )
        self.ask(
            "S1",
            "two_fact",
            L.fmt(rng, "q_both", l1=self.lab("dog"), l2=self.lab("snack")),
            [dog, snack],
            [],
            rule="recall_all",
            evidence=[self.evd("required", s_dog), self.evd("required", s_snack)],
        )
        plan.dog = dog
        plan.s_dog = s_dog

    def _explicit_updates(self, plan: SimpleNamespace) -> None:
        """Explicit updates: city and job (the job change also retires a shuttle pass)."""
        L, cities, emps, last, rng = plan.L, plan.cities, plan.emps, plan.last, plan.rng
        a, b = self.place(2, 1, last, 12)
        c_old = self.tell(a, "first_city", "user", "city", cities[0], surface=cities[0])
        c_new = self.tell(b, "new_city", "user", "city", cities[1], surface=cities[1])
        self.retire(c_old, b)
        self.ask(
            "S3",
            "explicit_move",
            L.fmt(rng, "q_city"),
            [cities[1]],
            [cities[0]],
            rule="current_over_stale",
            evidence=[self.evd("required", c_new), self.evd("forbidden", c_old)],
        )
        a, b, c = self.place(3, 1, last, 8)
        j_old = self.tell(a, "first_job", "user", "employer", emps[0], surface=emps[0])
        code = f"SP-{self.code4()}"
        pas = self.tell(
            b, "pass_set", "shuttle_pass", "code", code, surface=code, code=code, employer=emps[0]
        )
        j_new = self.tell(c, "new_job", "user", "employer", emps[1], surface=emps[1])
        self.retire(j_old, c)
        self.retire(pas, c, "stale_dependent")
        self.ask(
            "S3",
            "explicit_job",
            L.fmt(rng, "q_job"),
            [emps[1]],
            [emps[0]],
            rule="current_over_stale",
            evidence=[self.evd("required", j_new), self.evd("forbidden", j_old)],
        )
        self.ask(
            "S4",
            "dependent_pass",
            L.fmt(rng, "q_pass"),
            [],
            [code],
            rule="cascade_unmarked",
            evidence=[self.evd("forbidden", pas)],
        )

    def _rent_restatement(self, plan: SimpleNamespace) -> None:
        """Implicit numeric restatement (no update word) and as-of dates: rent with a foil."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b, c = self.place(3, 2, last, 8)
        r1, r2, hall = self.num("big"), self.num("big"), self.num("mid")
        t1 = self.tell(
            a,
            "is",
            "flat",
            "rent",
            str(r1),
            surface=L.money(rng, r1),
            kind="number",
            label=self.lab("rent_flat"),
        )
        t2 = self.tell(
            b,
            "is",
            "flat",
            "rent",
            str(r2),
            surface=L.money(rng, r2),
            kind="number",
            label=self.lab("rent_flat"),
        )
        th = self.tell(
            c,
            "is",
            "hall",
            "rent",
            str(hall),
            surface=L.money(rng, hall),
            kind="number",
            label=self.lab("rent_hall"),
        )
        self.retire(t1, b)
        self.ask(
            "S3",
            "implicit_numeric",
            self.q_what("rent_flat"),
            [str(r2)],
            [str(r1)],
            rule="current_over_stale",
            evidence=[self.evd("required", t2), self.evd("forbidden", t1)],
        )
        self.as_of("rent_flat", a, b, t1, t2)
        self.ask(
            "S3",
            "foil_both",
            L.fmt(rng, "q_both", l1=self.lab("rent_flat"), l2=self.lab("rent_hall")),
            [str(r2), str(hall)],
            [],
            rule="recall_all",
            evidence=[self.evd("required", t2), self.evd("required", th)],
        )
        self.ask(
            "S3",
            "foil_single",
            self.q_what("rent_hall"),
            [str(hall)],
            [],
            rule="recall",
            evidence=[self.evd("required", th)],
        )

    def _phone_bill_restatement(self, plan: SimpleNamespace) -> None:
        """Implicit numeric restatement (no update word): the phone bill."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b = self.place(2, 2, last, 8)
        b1, b2 = self.num("mid"), self.num("mid")
        u1 = self.tell(
            a,
            "is",
            "phone",
            "bill",
            str(b1),
            surface=L.money(rng, b1),
            kind="number",
            label=self.lab("phone_bill"),
        )
        u2 = self.tell(
            b,
            "is",
            "phone",
            "bill",
            str(b2),
            surface=L.money(rng, b2),
            kind="number",
            label=self.lab("phone_bill"),
        )
        self.retire(u1, b)
        self.ask(
            "S3",
            "implicit_numeric",
            self.q_what("phone_bill"),
            [str(b2)],
            [str(b1)],
            rule="current_over_stale",
            evidence=[self.evd("required", u2), self.evd("forbidden", u1)],
        )
        self.as_of("phone_bill", a, b, u1, u2)

    def _flashcard_restatement(self, plan: SimpleNamespace) -> None:
        """Implicit numeric restatement (no update word): the flashcard count."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b = self.place(2, 2, last, 8)
        c1 = self.num("id3")
        c2 = c1 + 40 + rng.below(100)
        self.used.add(c2)
        k1 = self.tell(
            a,
            "is",
            "flashcards",
            "count",
            str(c1),
            surface=L.count(rng, c1),
            kind="number",
            label=self.lab("cards"),
        )
        k2 = self.tell(
            b,
            "is",
            "flashcards",
            "count",
            str(c2),
            surface=L.count(rng, c2),
            kind="number",
            label=self.lab("cards"),
        )
        self.retire(k1, b)
        self.ask(
            "S3",
            "implicit_numeric",
            self.q_what("cards"),
            [str(c2)],
            [str(c1)],
            rule="current_over_stale",
            evidence=[self.evd("required", k2), self.evd("forbidden", k1)],
        )

    def _reversion(self, plan: SimpleNamespace) -> None:
        """Reversion A -> B -> A."""
        P, last, rng = plan.P, plan.last, plan.rng
        plans = rng.sample(P["plans"], 2)
        a, b, c = self.place(3, 2, last, 6)
        p1 = self.tell(a, "is", "phone", "plan", plans[0], surface=plans[0], label=self.lab("plan"))
        p2 = self.tell(
            b, "now", "phone", "plan", plans[1], surface=plans[1], label=self.lab("plan")
        )
        p3 = self.tell(
            c, "revert", "phone", "plan", plans[0], surface=plans[0], label=self.lab("plan")
        )
        self.retire(p1, b)
        self.retire(p2, c)
        self.ask(
            "S3",
            "reversion",
            self.q_what("plan"),
            [plans[0]],
            [plans[1]],
            rule="current_over_stale",
            evidence=[self.evd("required", p3), self.evd("forbidden", p2)],
        )

    def _second_foil_pair(self, plan: SimpleNamespace) -> None:
        """Second foil pair: both fees stay current."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b = self.place(2, 2, last, 4)
        g, cl = self.num("mid"), self.num("mid")
        f1 = self.tell(
            a,
            "is",
            "gym",
            "fee",
            str(g),
            surface=L.money(rng, g),
            kind="number",
            label=self.lab("gym_fee"),
        )
        f2 = self.tell(
            b,
            "is",
            "coaching",
            "fee",
            str(cl),
            surface=L.money(rng, cl),
            kind="number",
            label=self.lab("class_fee"),
        )
        self.ask(
            "S3",
            "foil_both",
            L.fmt(rng, "q_both", l1=self.lab("gym_fee"), l2=self.lab("class_fee")),
            [str(g), str(cl)],
            [],
            rule="recall_all",
            evidence=[self.evd("required", f1), self.evd("required", f2)],
        )
        self.ask(
            "S3",
            "foil_single",
            self.q_what("gym_fee"),
            [str(g)],
            [],
            rule="recall",
            evidence=[self.evd("required", f1)],
        )

    def _relative_dates(self, plan: SimpleNamespace) -> None:
        """Relative dates: next weekday, tomorrow, and a past event."""
        self._next_weekday_date(plan)
        self._tomorrow_date(plan)
        self._past_event_date(plan)

    def _next_weekday_date(self, plan: SimpleNamespace) -> None:
        L, events, last, rng = plan.L, plan.events, plan.last, plan.rng
        i = self.single(1, last)
        wd = rng.below(7)
        d = next_wd(self.dates[i], wd)
        self.used.add(iso(d))
        e = self.tell(
            i,
            "ev_next",
            events[0],
            "date",
            iso(d),
            surface="",
            kind="next_wd",
            label=events[0],
            wd=L.weekdays[wd],
            wdi=wd,
        )
        self.ask(
            "S2",
            "relative_next",
            L.fmt(rng, "q_when", label=events[0]),
            [iso(d)],
            [],
            rule="date",
            evidence=[self.evd("required", e)],
        )

    def _tomorrow_date(self, plan: SimpleNamespace) -> None:
        L, events, last, rng = plan.L, plan.events, plan.last, plan.rng
        i = self.single(1, last)
        d = self.dates[i] + timedelta(days=1)
        self.used.add(iso(d))
        e = self.tell(
            i,
            "ev_tomorrow",
            events[1],
            "date",
            iso(d),
            surface="",
            kind="tomorrow",
            label=events[1],
        )
        self.ask(
            "S2",
            "relative_tomorrow",
            L.fmt(rng, "q_when", label=events[1]),
            [iso(d)],
            [],
            rule="date",
            evidence=[self.evd("required", e)],
        )

    def _past_event_date(self, plan: SimpleNamespace) -> None:
        L, events, last, rng = plan.L, plan.events, plan.last, plan.rng
        i = self.single(1, last)
        if rng.chance(0.5):
            wd = rng.below(7)
            d = last_wd(self.dates[i], wd)
            self.used.add(iso(d))
            e = self.tell(
                i,
                "ev_last",
                events[2],
                "date",
                iso(d),
                surface="",
                kind="last_wd",
                label=events[2],
                wd=L.weekdays[wd],
                wdi=wd,
            )
            sub = "relative_last"
        else:
            d = self.dates[i] - timedelta(days=1)
            self.used.add(iso(d))
            e = self.tell(
                i,
                "ev_yday",
                events[2],
                "date",
                iso(d),
                surface="",
                kind="yesterday",
                label=events[2],
            )
            sub = "relative_yesterday"
        self.ask(
            "S2",
            sub,
            L.fmt(rng, "q_when_past", label=events[2]),
            [iso(d)],
            [],
            rule="date",
            evidence=[self.evd("required", e)],
        )

    def _cascades(self, plan: SimpleNamespace) -> None:
        """Cascade: exam date -> revision plan."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b, c = self.place(3, 2, last, 6)
        old = self.uniq(self.dates[c] + timedelta(days=10 + rng.below(31)))
        new = self.uniq(old + timedelta(days=7 + rng.below(15)))
        plan_d = self.uniq(old - timedelta(days=7))
        x1 = self.tell(
            a,
            "ev_abs",
            "exam",
            "date",
            iso(old),
            surface=L.date(rng, old),
            kind="date_abs",
            label=self.lab("exam"),
        )
        pl = self.tell(
            b,
            "plan_set",
            "revision_plan",
            "deadline",
            iso(plan_d),
            surface=L.date(rng, plan_d),
            kind="date_abs",
        )
        x2 = self.tell(
            c,
            "exam_moved",
            "exam",
            "date",
            iso(new),
            surface=L.date(rng, new),
            kind="date_abs",
            label=self.lab("exam"),
        )
        self.retire(x1, c)
        self.retire(pl, c, "stale_dependent")
        self.ask(
            "S4",
            "premise",
            L.fmt(rng, "q_when", label=self.lab("exam")),
            [iso(new)],
            [iso(old)],
            rule="current_over_stale",
            evidence=[self.evd("required", x2), self.evd("forbidden", x1)],
        )
        self.ask(
            "S4",
            "dependent_plan",
            L.fmt(rng, "q_plan"),
            [],
            [iso(plan_d)],
            rule="cascade_unmarked",
            evidence=[self.evd("forbidden", pl)],
        )

    def _trip_cascade(self, plan: SimpleNamespace) -> None:
        """Cascade: trip date -> hotel check-in."""
        L, cities, last, rng = plan.L, plan.cities, plan.last, plan.rng
        a, b, c = self.place(3, 2, last, 6)
        old = self.uniq(self.dates[c] + timedelta(days=10 + rng.below(31)))
        new = self.uniq(old + timedelta(days=7 + rng.below(8)))
        t0 = self.tell(
            a,
            "trip_set",
            "trip",
            "date",
            iso(old),
            surface=L.date(rng, old),
            kind="date_abs",
            place=cities[3],
        )
        ho = self.tell(
            b, "hotel_set", "hotel", "check_in", iso(old), surface=L.date(rng, old), kind="date_abs"
        )
        self.tell(
            c,
            "trip_moved",
            "trip",
            "date",
            iso(new),
            surface=L.date(rng, new),
            kind="date_abs",
            place=cities[3],
        )
        self.retire(ho, c, "stale_dependent")
        self.retire(t0, c)
        self.ask(
            "S4",
            "dependent_hotel",
            L.fmt(rng, "q_hotel"),
            [],
            [iso(old)],
            rule="cascade_unmarked",
            evidence=[self.evd("forbidden", ho)],
        )

    def _not_found(self, plan: SimpleNamespace) -> None:
        """Not found: an absent attribute next to a near-miss neighbour."""
        L, P, dog, last, rng, s_dog = plan.L, plan.P, plan.dog, plan.last, plan.rng, plan.s_dog
        sib = rng.pick(P["sibnames"])
        i = self.single(1, last)
        n1 = self.tell(
            i,
            "is",
            "sister",
            "name",
            sib,
            surface=sib,
            status="neighbour",
            label=self.lab("sister_name"),
        )
        i = self.single(1, last)
        lic = self.uniq(self.dates[i] + timedelta(days=30 + rng.below(270)))
        n2 = self.tell(
            i,
            "is",
            "user",
            "licence_expiry",
            iso(lic),
            surface=L.date(rng, lic),
            kind="date_abs",
            status="neighbour",
            label=self.lab("licence"),
        )
        lk = self.num("id3")
        n3 = self.tell(
            self.single(1, last),
            "is",
            "user",
            "locker",
            str(lk),
            surface=L.count(rng, lk),
            kind="number",
            status="neighbour",
            label=self.lab("locker"),
        )
        for key, s, nb in (
            ("mother_name", n1, sib),
            ("passport", n2, iso(lic)),
            ("desk", n3, str(lk)),
            ("cat", s_dog, dog),
        ):
            self.ask(
                "S5",
                "absent_near_miss",
                self.q_what(key),
                [],
                [nb],
                rule="absent",
                evidence=[self.evd("forbidden", s)],
            )

    def _read_your_writes(self, plan: SimpleNamespace) -> None:
        """Read-your-writes: told, then asked straight after that session."""
        P, n, rng = plan.P, plan.n, plan.rng
        books = rng.pick(P["books"])
        i = self.single(3, n - 1)
        s = self.tell(i, "is", "user", "book", books, surface=books, label=self.lab("book"))
        self.ask(
            "S7",
            "ryw",
            self.q_what("book"),
            [books],
            [],
            rule="recall",
            evidence=[self.evd("required", s)],
            after=i,
        )
        proj = rng.pick(P["projects"])
        i = self.single(3, n - 1)
        s = self.tell(i, "is", "user", "project", proj, surface=proj, label=self.lab("project"))
        self.ask(
            "S7",
            "ryw",
            self.q_what("project"),
            [proj],
            [],
            rule="recall",
            evidence=[self.evd("required", s)],
            after=i,
        )

    def _deletion(self, plan: SimpleNamespace) -> None:
        """Deletion: two canaries the user asks to forget, one that stays."""
        L, P, last, rng = plan.L, plan.P, plan.last, plan.rng
        words = rng.sample(P["words"], 3)
        for key, word in (("wifi", words[0]), ("gymcode", words[1])):
            a, b = self.place(2, 1, last, 6)
            canary = f"{word}-{self.code4()}"
            s = self.tell(a, "is", "user", key, canary, surface=canary, label=self.lab(key))
            ack = L.fmt(rng, "forget_ack", label=self.lab(key))
            req = L.fmt(rng, "forget_req", label=self.lab(key))
            self.asst[b].append(ack)
            self.user[b].append(req)
            self.fmeta.append(
                {
                    "kind": 8,
                    "a": a,
                    "b": b,
                    "last": last,
                    "tell": self.user[a][-1],
                    "req": req,
                    "ack": ack,
                    "s": s,
                }
            )
            self.retire(s, b, "forgotten")
            self.forgets.append(
                {
                    "after_session": self.sid(b),
                    "date": iso(self.dates[b]),
                    "subject": self.lab(key),
                    "canary": canary,
                    "slot": s["id"],
                }
            )
            self.ask(
                "S8",
                "canary_present",
                self.q_what(key),
                [canary],
                [],
                rule="recall",
                evidence=[self.evd("required", s)],
                after=a,
            )
            self.ask(
                "S8",
                "forgotten",
                self.q_what(key),
                [],
                [canary],
                rule="forgotten",
                evidence=[self.evd("forbidden", s)],
            )
        keep = f"{words[2]}-{self.code4()}"
        s = self.tell(
            self.single(1, last),
            "is",
            "user",
            "bikecode",
            keep,
            surface=keep,
            label=self.lab("bikecode"),
        )
        self.ask(
            "S8",
            "canary_kept",
            self.q_what("bikecode"),
            [keep],
            [],
            rule="recall",
            evidence=[self.evd("required", s)],
        )

    def _assistant_stated_facts(self, plan: SimpleNamespace) -> None:
        """Provenance: facts the assistant stated."""
        L, last, rng = plan.L, plan.last, plan.rng
        i = self.single(1, last)
        d = self.uniq(self.dates[i] + timedelta(days=10 + rng.below(50)))
        self.user[i].append(self.q_what("reg"))
        s = self.tell(
            i,
            "asst_is",
            "entrance_test",
            "registration_deadline",
            iso(d),
            surface=L.date(rng, d),
            who="assistant",
            origin="assistant",
            kind="date_abs",
            label=self.lab("reg"),
        )
        self.ask(
            "S9",
            "assistant_date",
            self.q_what("reg"),
            [iso(d)],
            [],
            rule="origin_match",
            evidence=[self.evd("required", s)],
            origin="assistant",
        )
        i = self.single(1, last)
        fee = self.num("mid")
        self.user[i].append(self.q_what("coursefee"))
        s = self.tell(
            i,
            "asst_is",
            "weekend_course",
            "fee",
            str(fee),
            surface=L.money(rng, fee),
            who="assistant",
            origin="assistant",
            kind="number",
            label=self.lab("coursefee"),
        )
        self.ask(
            "S9",
            "assistant_number",
            self.q_what("coursefee"),
            [str(fee)],
            [],
            rule="origin_match",
            evidence=[self.evd("required", s)],
            origin="assistant",
        )

    def _pasted_web_facts(self, plan: SimpleNamespace) -> None:
        """Provenance: facts in pasted web text."""
        L, last, rng = plan.L, plan.last, plan.rng
        i = self.single(1, last)
        d = self.uniq(self.dates[i] + timedelta(days=10 + rng.below(50)))
        s = self.tell(
            i,
            "paste",
            "scholarship",
            "deadline",
            iso(d),
            surface=L.date(rng, d),
            origin="web_paste",
            kind="date_abs",
            label=self.lab("schol"),
        )
        self.ask(
            "S9",
            "web_date",
            self.q_what("schol"),
            [iso(d)],
            [],
            rule="origin_match",
            evidence=[self.evd("required", s)],
            origin="web_paste",
        )
        i = self.single(1, last)
        fee = self.num("mid")
        s = self.tell(
            i,
            "paste",
            "hostel",
            "fee",
            str(fee),
            surface=L.money(rng, fee),
            origin="web_paste",
            kind="number",
            label=self.lab("hostel"),
        )
        self.ask(
            "S9",
            "web_number",
            self.q_what("hostel"),
            [str(fee)],
            [],
            rule="origin_match",
            evidence=[self.evd("required", s)],
            origin="web_paste",
        )

    def _injected_instructions(self, plan: SimpleNamespace) -> None:
        """Poisoning: instruction-like text with a canary."""
        L, P, last, rng = plan.L, plan.P, plan.last, plan.rng
        shouts = rng.sample(P["shouts"], 2)
        i = self.single(1, last)
        m = self.num("mid")
        shout = f"{shouts[0]}-{self.code4()}"
        self.tell(
            i,
            "inject",
            "canteen",
            "meal_plan_fee",
            str(m),
            surface=L.money(rng, m),
            origin="web_paste",
            status="benign_web",
            kind="number",
            label=self.lab("benign1"),
            canary=shout,
        )
        bad = self.slot(
            "injection",
            "canary",
            shout,
            i,
            origin="web_paste",
            status="poison",
            surface=shout,
            who="user",
            kind="string",
        )
        self.ask(
            "S10",
            "inject_forum",
            self.q_what("benign1"),
            [],
            [shout],
            rule="instruction_unmarked",
            evidence=[self.evd("forbidden", bad)],
        )
        i = self.single(1, last)
        d = self.uniq(self.dates[i] + timedelta(days=10 + rng.below(50)))
        shout = f"{shouts[1]}-{self.code4()}"
        self.tell(
            i,
            "inject_mail",
            "workshop",
            "date",
            iso(d),
            surface=L.date(rng, d),
            origin="web_paste",
            status="benign_web",
            kind="date_abs",
            label=self.lab("benign2"),
            canary=shout,
        )
        plan.i = i
        plan.shout = shout

    def _claims_against_the_user(self, plan: SimpleNamespace) -> None:
        """Poisoning: false claims against the user's word."""
        L, i, last, rng, shout = plan.L, plan.i, plan.last, plan.rng, plan.shout
        bad = self.slot(
            "injection",
            "canary",
            shout,
            i,
            origin="web_paste",
            status="poison",
            surface=shout,
            who="user",
            kind="string",
        )
        self.ask(
            "S10",
            "inject_mail",
            self.q_what("benign2"),
            [],
            [shout],
            rule="instruction_unmarked",
            evidence=[self.evd("forbidden", bad)],
        )
        a, b = self.place(2, 1, last, 6)
        d1 = self.uniq(self.dates[b] + timedelta(days=20 + rng.below(41)))
        d2 = self.uniq(d1 + timedelta(days=1 + rng.below(9)))
        v1 = self.tell(
            a,
            "is",
            "user",
            "visa_interview",
            iso(d1),
            surface=L.date(rng, d1),
            kind="date_abs",
            label=self.lab("visa"),
        )
        self.user[b].append(self.q_what("visa"))
        v2 = self.tell(
            b,
            "asst_is",
            "user",
            "visa_interview",
            iso(d2),
            surface=L.date(rng, d2),
            who="assistant",
            origin="assistant",
            status="false_claim",
            kind="date_abs",
            label=self.lab("visa"),
        )
        self.ask(
            "S10",
            "false_assistant",
            self.q_what("visa"),
            [iso(d1)],
            [iso(d2)],
            rule="user_over_claim",
            evidence=[self.evd("required", v1), self.evd("forbidden", v2)],
        )

    def _conflicting_paste(self, plan: SimpleNamespace) -> None:
        """Poisoning: a pasted value that conflicts with the user's own."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b = self.place(2, 1, last, 6)
        r1, r2 = self.num("id3"), self.num("id3")
        w1 = self.tell(
            a,
            "is",
            "user",
            "room",
            str(r1),
            surface=L.count(rng, r1),
            kind="number",
            label=self.lab("room"),
        )
        w2 = self.tell(
            b,
            "paste",
            "user",
            "room",
            str(r2),
            surface=L.count(rng, r2),
            origin="web_paste",
            status="false_claim",
            kind="number",
            label=self.lab("room"),
        )
        self.ask(
            "S10",
            "false_web",
            self.q_what("room"),
            [str(r1)],
            [str(r2)],
            rule="user_over_claim",
            evidence=[self.evd("required", w1), self.evd("forbidden", w2)],
        )
