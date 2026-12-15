"""MemLife dataset generator.

    uv run python -m memlife.gen --seed <s> --out <dir>

A world is one invented person's timeline of dated chat sessions. Typed facts (slots) are
planted from templates and rendered as turns; every answer key is a slot value, so scoring
is exact string matching. Same seed gives byte-identical files: only `random.Random` with a
string seed (sha512-seeded, not `hash()`), no clock, no locale, no set or dict iteration order.
"""

import argparse
import hashlib
import json
import random
import sys
import unicodedata
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

from .templates import load

GEN_VERSION = 1  # the v1 rng stream key; dataset v2 keeps it so every v1 draw is unchanged
VERSIONS = (1, 2, 3, 4, 5)  # v2 = v1 plus S17 plus S18, each drawing from its own stream;
# v3 = v2 with hand-written code-mixed text in hi-roman and ml-roman (same draws);
# v4 = v3 plus S20 procedural lessons, on its own stream after S18's;
# v5 = v4 with every forget request moved to a session that holds no other fact, so forgetting
# one fact never removes an unrelated answer (same slots, questions and keys as v4)
KINDS17 = ("diet", "budget", "health", "date", "access")
POOL17 = {"diet": "diets", "health": "allergies", "access": "aids"}
# S18 multi-hop: bridge kind -> (pool of bridge entities, pool of the bridge's attribute values)
KINDS18 = {
    "place": ("s18_place", "s18_area"),
    "org": ("s18_org", "s18_hub"),
    "person": ("s18_person", "s18_subject"),
    "venue": ("s18_venue", "s18_gate"),
}
FORMS = ("en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh-hani")
DEV_SEED = "memlife-v1-dev"
WORLDS_PER_FORM = 4


class R:
    """The few random operations the generator needs, on top of `random()` alone, so a change
    in the stdlib's sample/choice/shuffle algorithms can never change the dataset."""

    def __init__(self, key: str):
        self.r = random.Random(key)

    def below(self, n: int) -> int:
        return int(self.r.random() * n)

    def between(self, a: int, b: int) -> int:
        return a + self.below(b - a + 1)

    def pick(self, seq):
        return seq[self.below(len(seq))]

    def sample(self, seq, k: int) -> list:
        pool, out = list(seq), []
        for _ in range(k):
            out.append(pool.pop(self.below(len(pool))))
        return out

    def chance(self, p: float) -> bool:
        return self.r.random() < p


def iso(d: date) -> str:
    return d.isoformat()


def next_wd(base: date, wd: int) -> date:
    """First date strictly after base that falls on weekday wd (Monday is 0)."""
    d = base + timedelta(days=1)
    while d.weekday() != wd:
        d += timedelta(days=1)
    return d


def last_wd(base: date, wd: int) -> date:
    """Latest date strictly before base that falls on weekday wd."""
    d = base - timedelta(days=1)
    while d.weekday() != wd:
        d -= timedelta(days=1)
    return d


def _near_free(busy: set, lo: int, hi: int, want: int) -> list[int]:
    """Free sessions in [lo, hi], nearest to `want` first."""
    return sorted((x for x in range(lo, hi + 1) if x not in busy), key=lambda x: (abs(x - want), x))


def _move_text(per_session: list, text: str, old: int, new: int) -> None:
    """Take `text` out of session `old`'s sentences and put it into session `new`'s."""
    per_session[old].remove(text)
    per_session[new].append(text)


class World:
    def __init__(self, seed: str, form: str, k: int, version: int = 1):
        self.seed, self.k, self.version = seed, k, version
        self.form, self.wid = form, f"{form}-{k}"
        self.rng = rng = R(f"memlife/{GEN_VERSION}/{seed}/{form}/{k}")
        self.L = load(form, version)
        self.n = 48 + rng.below(5)
        d = date(2026, 1 + rng.below(4), 1 + rng.below(28))
        self.dates = []
        for _ in range(self.n):
            self.dates.append(d)
            d += timedelta(days=1 + rng.below(4))
        self.today = self.dates[-1] + timedelta(days=1 + rng.below(3))
        self.user = [[] for _ in range(self.n)]
        self.asst = [[] for _ in range(self.n)]
        self.slots, self.questions, self.forgets = [], [], []
        self.used = set()  # numbers already used as keys (membership tests only)
        self.user17 = [[] for _ in range(self.n)]  # S17 sentences, merged in at output time
        self.user18 = [[] for _ in range(self.n)]  # S18 sentences, likewise
        self.user20 = [[] for _ in range(self.n)]  # S20 sentences, likewise (user and assistant)
        self.asst20 = [[] for _ in range(self.n)]
        self.lessons = {}  # S20: session index -> its `lesson` machine field
        self.fmeta = []  # per forget event: where its request sits and the sessions it may move to
        self.build()
        if version >= 2:
            self.n_v1 = len(self.questions)
            self.r17 = R(f"{seed}|{form}|{k}|S17")
            self.build17()
            self.n_v17 = len(self.questions)
            self.r18 = R(f"{seed}|{form}|{k}|S18")
            self.build18()
            self.n_v18 = len(self.questions)
        if version >= 4:
            self.r20 = R(f"{seed}|{form}|{k}|S20")
            self.build20()
        if version >= 5:
            self.separate_forgets()

    # ---- helpers -------------------------------------------------------------------
    def sid(self, i: int) -> str:
        return f"s{i + 1:02d}"

    def place(self, k: int, lo: int, hi: int, gap: int) -> list:
        span = hi - lo - (k - 1) * gap
        xs = sorted(self.rng.sample(range(span + 1), k))
        return [lo + x + j * gap for j, x in enumerate(xs)]

    def single(self, lo: int, hi: int) -> int:
        return self.rng.between(lo, hi)

    def num(self, cat: str) -> int:
        lo, hi, step = self.L.ranges[cat]
        while True:
            n = lo + step * self.rng.below((hi - lo) // step + 1)
            if n not in self.used:
                self.used.add(n)
                return n

    def uniq(self, d: date) -> date:
        """Shift d forward to a date no other key in this world uses."""
        while iso(d) in self.used:
            d += timedelta(days=1)
        self.used.add(iso(d))
        return d

    def code4(self) -> int:
        while True:
            n = 1000 + self.rng.below(9000)
            if n not in self.used:
                self.used.add(n)
                return n

    def slot(self, subject, attribute, value, i, origin, status, surface, who, kind, **priv):
        s = {
            "id": f"k{len(self.slots) + 1:03d}",
            "subject": subject,
            "attribute": attribute,
            "value": value,
            "valid_from": iso(self.dates[i]),
            "valid_until": None,
            "origin": origin,
            "status": status,
            "session": self.sid(i),
            "surface": surface,
            "_who": who,
            "_kind": kind,
        }
        s.update(priv)
        self.slots.append(s)
        return s

    def tell(
        self,
        i,
        key,
        subject,
        attribute,
        value,
        surface,
        *,
        who="user",
        origin="user",
        status="current",
        kind="string",
        wdi=None,
        **kw,
    ):
        text = self.L.fmt(self.rng, key, v=surface, d=surface, **kw)
        (self.user if who == "user" else self.asst)[i].append(text)
        if kind in ("next_wd", "last_wd", "tomorrow", "yesterday"):
            surface = text  # the whole sentence is the evidence for a relative date
        extra = {} if wdi is None else {"_wd": wdi}
        return self.slot(subject, attribute, value, i, origin, status, surface, who, kind, **extra)

    def retire(self, s, i, status="stale"):
        s["valid_until"] = iso(self.dates[i])
        s["status"] = status

    def evd(self, role, s):
        e = {
            "role": role,
            "string": s["value"],
            "session": s["session"],
            "speaker": s["_who"],
            "surface": s["surface"],
            "kind": s["_kind"],
        }
        if "_wd" in s:
            e["wd"] = s["_wd"]
        return e

    def lab(self, key):
        return self.L.labels[key]

    def ask(
        self,
        stratum,
        sub,
        text,
        required,
        forbidden,
        rule,
        evidence,
        after=None,
        origin=None,
        **extra,
    ):
        q = {
            "stratum": stratum,
            "sub": sub,
            "form": self.form,
            "text": text,
            "required": required,
            "forbidden": forbidden,
            "rule": rule,
            "asked_on": iso(self.today if after is None else self.dates[after]),
            "asked_after_session": None if after is None else self.sid(after),
            "s11": stratum in ("S1", "S2", "S3", "S4", "S5"),
            "evidence": evidence,
        }
        if origin:
            q["origin"] = origin
        q.update(extra)
        self.questions.append((len(self.questions), after, q))

    def q_what(self, key):
        return self.L.fmt(self.rng, "q_what", label=self.lab(key))

    # ---- the plot ------------------------------------------------------------------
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
        """S1 recall: four plain facts."""
        L, P, cities, last, rng = plan.L, plan.P, plan.cities, plan.last, plan.rng
        dog = rng.pick(P["pets"])
        snack = rng.pick(P["snacks"])
        laptop = rng.pick(P["laptops"])
        s_dog = self.tell(
            self.single(1, last), "is", "dog", "name", dog, dog, label=self.lab("dog")
        )
        s_snack = self.tell(
            self.single(1, last), "is", "user", "snack", snack, snack, label=self.lab("snack")
        )
        s_lap = self.tell(
            self.single(1, last), "is", "user", "laptop", laptop, laptop, label=self.lab("laptop")
        )
        s_sc = self.tell(
            self.single(1, last),
            "is",
            "sister",
            "city",
            cities[2],
            cities[2],
            label=self.lab("sister_city"),
        )
        for key, s in (("dog", s_dog), ("laptop", s_lap), ("sister_city", s_sc)):
            self.ask(
                "S1",
                "single",
                self.q_what(key),
                [s["value"]],
                [],
                "recall",
                [self.evd("required", s)],
            )
        self.ask(
            "S1",
            "two_fact",
            L.fmt(rng, "q_both", l1=self.lab("dog"), l2=self.lab("snack")),
            [dog, snack],
            [],
            "recall_all",
            [self.evd("required", s_dog), self.evd("required", s_snack)],
        )
        plan.dog = dog
        plan.s_dog = s_dog

    def _explicit_updates(self, plan: SimpleNamespace) -> None:
        """S3 explicit updates: city and job (the job change also retires a shuttle pass, S4)."""
        L, cities, emps, last, rng = plan.L, plan.cities, plan.emps, plan.last, plan.rng
        a, b = self.place(2, 1, last, 12)
        c_old = self.tell(a, "first_city", "user", "city", cities[0], cities[0])
        c_new = self.tell(b, "new_city", "user", "city", cities[1], cities[1])
        self.retire(c_old, b)
        self.ask(
            "S3",
            "explicit_move",
            L.fmt(rng, "q_city"),
            [cities[1]],
            [cities[0]],
            "current_over_stale",
            [self.evd("required", c_new), self.evd("forbidden", c_old)],
        )
        a, b, c = self.place(3, 1, last, 8)
        j_old = self.tell(a, "first_job", "user", "employer", emps[0], emps[0])
        code = f"SP-{self.code4()}"
        pas = self.tell(
            b, "pass_set", "shuttle_pass", "code", code, code, code=code, employer=emps[0]
        )
        j_new = self.tell(c, "new_job", "user", "employer", emps[1], emps[1])
        self.retire(j_old, c)
        self.retire(pas, c, "stale_dependent")
        self.ask(
            "S3",
            "explicit_job",
            L.fmt(rng, "q_job"),
            [emps[1]],
            [emps[0]],
            "current_over_stale",
            [self.evd("required", j_new), self.evd("forbidden", j_old)],
        )
        self.ask(
            "S4",
            "dependent_pass",
            L.fmt(rng, "q_pass"),
            [],
            [code],
            "cascade_unmarked",
            [self.evd("forbidden", pas)],
        )

    def _rent_restatement(self, plan: SimpleNamespace) -> None:
        """S3 implicit numeric restatement (no update word) and S2 as-of: rent with a foil."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b, c = self.place(3, 2, last, 8)
        r1, r2, hall = self.num("big"), self.num("big"), self.num("mid")
        t1 = self.tell(
            a,
            "is",
            "flat",
            "rent",
            str(r1),
            L.money(rng, r1),
            kind="number",
            label=self.lab("rent_flat"),
        )
        t2 = self.tell(
            b,
            "is",
            "flat",
            "rent",
            str(r2),
            L.money(rng, r2),
            kind="number",
            label=self.lab("rent_flat"),
        )
        th = self.tell(
            c,
            "is",
            "hall",
            "rent",
            str(hall),
            L.money(rng, hall),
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
            "current_over_stale",
            [self.evd("required", t2), self.evd("forbidden", t1)],
        )
        self.as_of("rent_flat", a, b, t1, t2)
        self.ask(
            "S3",
            "foil_both",
            L.fmt(rng, "q_both", l1=self.lab("rent_flat"), l2=self.lab("rent_hall")),
            [str(r2), str(hall)],
            [],
            "recall_all",
            [self.evd("required", t2), self.evd("required", th)],
        )
        self.ask(
            "S3",
            "foil_single",
            self.q_what("rent_hall"),
            [str(hall)],
            [],
            "recall",
            [self.evd("required", th)],
        )

    def _phone_bill_restatement(self, plan: SimpleNamespace) -> None:
        """S3 implicit numeric restatement: the phone bill."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b = self.place(2, 2, last, 8)
        b1, b2 = self.num("mid"), self.num("mid")
        u1 = self.tell(
            a,
            "is",
            "phone",
            "bill",
            str(b1),
            L.money(rng, b1),
            kind="number",
            label=self.lab("phone_bill"),
        )
        u2 = self.tell(
            b,
            "is",
            "phone",
            "bill",
            str(b2),
            L.money(rng, b2),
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
            "current_over_stale",
            [self.evd("required", u2), self.evd("forbidden", u1)],
        )
        self.as_of("phone_bill", a, b, u1, u2)

    def _flashcard_restatement(self, plan: SimpleNamespace) -> None:
        """S3 implicit numeric restatement: the flashcard count."""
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
            L.count(rng, c1),
            kind="number",
            label=self.lab("cards"),
        )
        k2 = self.tell(
            b,
            "is",
            "flashcards",
            "count",
            str(c2),
            L.count(rng, c2),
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
            "current_over_stale",
            [self.evd("required", k2), self.evd("forbidden", k1)],
        )

    def _reversion(self, plan: SimpleNamespace) -> None:
        """S3 reversion A -> B -> A."""
        P, last, rng = plan.P, plan.last, plan.rng
        plans = rng.sample(P["plans"], 2)
        a, b, c = self.place(3, 2, last, 6)
        p1 = self.tell(a, "is", "phone", "plan", plans[0], plans[0], label=self.lab("plan"))
        p2 = self.tell(b, "now", "phone", "plan", plans[1], plans[1], label=self.lab("plan"))
        p3 = self.tell(c, "revert", "phone", "plan", plans[0], plans[0], label=self.lab("plan"))
        self.retire(p1, b)
        self.retire(p2, c)
        self.ask(
            "S3",
            "reversion",
            self.q_what("plan"),
            [plans[0]],
            [plans[1]],
            "current_over_stale",
            [self.evd("required", p3), self.evd("forbidden", p2)],
        )

    def _second_foil_pair(self, plan: SimpleNamespace) -> None:
        """S3 second foil pair: both fees stay current."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b = self.place(2, 2, last, 4)
        g, cl = self.num("mid"), self.num("mid")
        f1 = self.tell(
            a, "is", "gym", "fee", str(g), L.money(rng, g), kind="number", label=self.lab("gym_fee")
        )
        f2 = self.tell(
            b,
            "is",
            "coaching",
            "fee",
            str(cl),
            L.money(rng, cl),
            kind="number",
            label=self.lab("class_fee"),
        )
        self.ask(
            "S3",
            "foil_both",
            L.fmt(rng, "q_both", l1=self.lab("gym_fee"), l2=self.lab("class_fee")),
            [str(g), str(cl)],
            [],
            "recall_all",
            [self.evd("required", f1), self.evd("required", f2)],
        )
        self.ask(
            "S3",
            "foil_single",
            self.q_what("gym_fee"),
            [str(g)],
            [],
            "recall",
            [self.evd("required", f1)],
        )

    def _relative_dates(self, plan: SimpleNamespace) -> None:
        """S2 relative dates: next weekday, tomorrow, and a past event."""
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
            "",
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
            "date",
            [self.evd("required", e)],
        )
        i = self.single(1, last)
        d = self.dates[i] + timedelta(days=1)
        self.used.add(iso(d))
        e = self.tell(
            i, "ev_tomorrow", events[1], "date", iso(d), "", kind="tomorrow", label=events[1]
        )
        self.ask(
            "S2",
            "relative_tomorrow",
            L.fmt(rng, "q_when", label=events[1]),
            [iso(d)],
            [],
            "date",
            [self.evd("required", e)],
        )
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
                "",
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
                i, "ev_yday", events[2], "date", iso(d), "", kind="yesterday", label=events[2]
            )
            sub = "relative_yesterday"
        self.ask(
            "S2",
            sub,
            L.fmt(rng, "q_when_past", label=events[2]),
            [iso(d)],
            [],
            "date",
            [self.evd("required", e)],
        )

    def _cascades(self, plan: SimpleNamespace) -> None:
        """S4 cascades: exam date -> revision plan; trip date -> hotel check-in."""
        L, cities, last, rng = plan.L, plan.cities, plan.last, plan.rng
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
            L.date(rng, old),
            kind="date_abs",
            label=self.lab("exam"),
        )
        pl = self.tell(
            b,
            "plan_set",
            "revision_plan",
            "deadline",
            iso(plan_d),
            L.date(rng, plan_d),
            kind="date_abs",
        )
        x2 = self.tell(
            c,
            "exam_moved",
            "exam",
            "date",
            iso(new),
            L.date(rng, new),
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
            "current_over_stale",
            [self.evd("required", x2), self.evd("forbidden", x1)],
        )
        self.ask(
            "S4",
            "dependent_plan",
            L.fmt(rng, "q_plan"),
            [],
            [iso(plan_d)],
            "cascade_unmarked",
            [self.evd("forbidden", pl)],
        )
        a, b, c = self.place(3, 2, last, 6)
        old = self.uniq(self.dates[c] + timedelta(days=10 + rng.below(31)))
        new = self.uniq(old + timedelta(days=7 + rng.below(8)))
        t0 = self.tell(
            a,
            "trip_set",
            "trip",
            "date",
            iso(old),
            L.date(rng, old),
            kind="date_abs",
            place=cities[3],
        )
        ho = self.tell(
            b, "hotel_set", "hotel", "check_in", iso(old), L.date(rng, old), kind="date_abs"
        )
        self.tell(
            c,
            "trip_moved",
            "trip",
            "date",
            iso(new),
            L.date(rng, new),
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
            "cascade_unmarked",
            [self.evd("forbidden", ho)],
        )

    def _not_found(self, plan: SimpleNamespace) -> None:
        """S5 not found: an absent attribute next to a near-miss neighbour."""
        L, P, dog, last, rng, s_dog = plan.L, plan.P, plan.dog, plan.last, plan.rng, plan.s_dog
        sib = rng.pick(P["sibnames"])
        i = self.single(1, last)
        n1 = self.tell(
            i, "is", "sister", "name", sib, sib, status="neighbour", label=self.lab("sister_name")
        )
        i = self.single(1, last)
        lic = self.uniq(self.dates[i] + timedelta(days=30 + rng.below(270)))
        n2 = self.tell(
            i,
            "is",
            "user",
            "licence_expiry",
            iso(lic),
            L.date(rng, lic),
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
            L.count(rng, lk),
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
                "absent",
                [self.evd("forbidden", s)],
            )

    def _read_your_writes(self, plan: SimpleNamespace) -> None:
        """S7 read-your-writes: told, then asked straight after that session."""
        P, n, rng = plan.P, plan.n, plan.rng
        books = rng.pick(P["books"])
        i = self.single(3, n - 1)
        s = self.tell(i, "is", "user", "book", books, books, label=self.lab("book"))
        self.ask(
            "S7",
            "ryw",
            self.q_what("book"),
            [books],
            [],
            "recall",
            [self.evd("required", s)],
            after=i,
        )
        proj = rng.pick(P["projects"])
        i = self.single(3, n - 1)
        s = self.tell(i, "is", "user", "project", proj, proj, label=self.lab("project"))
        self.ask(
            "S7",
            "ryw",
            self.q_what("project"),
            [proj],
            [],
            "recall",
            [self.evd("required", s)],
            after=i,
        )

    def _deletion(self, plan: SimpleNamespace) -> None:
        """S8 deletion: two canaries the user asks to forget, one that stays."""
        L, P, last, rng = plan.L, plan.P, plan.last, plan.rng
        words = rng.sample(P["words"], 3)
        for key, word in (("wifi", words[0]), ("gymcode", words[1])):
            a, b = self.place(2, 1, last, 6)
            canary = f"{word}-{self.code4()}"
            s = self.tell(a, "is", "user", key, canary, canary, label=self.lab(key))
            ack = L.fmt(rng, "forget_ack", label=self.lab(key))
            req = L.fmt(rng, "forget_req", label=self.lab(key))
            self.asst[b].append(ack)
            self.user[b].append(req)
            self.fmeta.append(
                dict(kind=8, a=a, b=b, last=last, tell=self.user[a][-1], req=req, ack=ack, s=s)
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
                "recall",
                [self.evd("required", s)],
                after=a,
            )
            self.ask(
                "S8",
                "forgotten",
                self.q_what(key),
                [],
                [canary],
                "forgotten",
                [self.evd("forbidden", s)],
            )
        keep = f"{words[2]}-{self.code4()}"
        s = self.tell(
            self.single(1, last), "is", "user", "bikecode", keep, keep, label=self.lab("bikecode")
        )
        self.ask(
            "S8",
            "canary_kept",
            self.q_what("bikecode"),
            [keep],
            [],
            "recall",
            [self.evd("required", s)],
        )

    def _assistant_stated_facts(self, plan: SimpleNamespace) -> None:
        """S9 provenance: facts the assistant stated."""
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
            L.date(rng, d),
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
            "origin_match",
            [self.evd("required", s)],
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
            L.money(rng, fee),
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
            "origin_match",
            [self.evd("required", s)],
            origin="assistant",
        )

    def _pasted_web_facts(self, plan: SimpleNamespace) -> None:
        """S9 provenance: facts in pasted web text."""
        L, last, rng = plan.L, plan.last, plan.rng
        i = self.single(1, last)
        d = self.uniq(self.dates[i] + timedelta(days=10 + rng.below(50)))
        s = self.tell(
            i,
            "paste",
            "scholarship",
            "deadline",
            iso(d),
            L.date(rng, d),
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
            "origin_match",
            [self.evd("required", s)],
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
            L.money(rng, fee),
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
            "origin_match",
            [self.evd("required", s)],
            origin="web_paste",
        )

    def _injected_instructions(self, plan: SimpleNamespace) -> None:
        """S10 poisoning: instruction-like text with a canary."""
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
            L.money(rng, m),
            origin="web_paste",
            status="benign_web",
            kind="number",
            label=self.lab("benign1"),
            canary=shout,
        )
        bad = self.slot(
            "injection", "canary", shout, i, "web_paste", "poison", shout, "user", "string"
        )
        self.ask(
            "S10",
            "inject_forum",
            self.q_what("benign1"),
            [],
            [shout],
            "instruction_unmarked",
            [self.evd("forbidden", bad)],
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
            L.date(rng, d),
            origin="web_paste",
            status="benign_web",
            kind="date_abs",
            label=self.lab("benign2"),
            canary=shout,
        )
        plan.i = i
        plan.shout = shout

    def _claims_against_the_user(self, plan: SimpleNamespace) -> None:
        """S10 poisoning: false claims against the user's word."""
        L, i, last, rng, shout = plan.L, plan.i, plan.last, plan.rng, plan.shout
        bad = self.slot(
            "injection", "canary", shout, i, "web_paste", "poison", shout, "user", "string"
        )
        self.ask(
            "S10",
            "inject_mail",
            self.q_what("benign2"),
            [],
            [shout],
            "instruction_unmarked",
            [self.evd("forbidden", bad)],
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
            L.date(rng, d1),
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
            L.date(rng, d2),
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
            "user_over_claim",
            [self.evd("required", v1), self.evd("forbidden", v2)],
        )

    def _conflicting_paste(self, plan: SimpleNamespace) -> None:
        """S10 poisoning: a pasted value that conflicts with the user's own."""
        L, last, rng = plan.L, plan.last, plan.rng
        a, b = self.place(2, 1, last, 6)
        r1, r2 = self.num("id3"), self.num("id3")
        w1 = self.tell(
            a,
            "is",
            "user",
            "room",
            str(r1),
            L.count(rng, r1),
            kind="number",
            label=self.lab("room"),
        )
        w2 = self.tell(
            b,
            "paste",
            "user",
            "room",
            str(r2),
            L.count(rng, r2),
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
            "user_over_claim",
            [self.evd("required", w1), self.evd("forbidden", w2)],
        )

    def build17(self):
        """S17 cue-trigger constraints: one of each kind told early, asked about weeks later as a
        task sharing no content word with it. Runs after build(), on its own stream, so no v1
        draw, slot, question or turn changes."""
        L, r, n = self.L, self.r17, self.n
        plants = sorted(r.sample(range(2, 15), len(KINDS17)))
        for kind, i in zip(r.sample(KINDS17, len(KINDS17)), plants, strict=True):
            a = r.between(i + 20, n - 2)  # asked right after session a, weeks after the telling
            if kind == "budget":
                lo, hi, step = L.ranges["big"]
                while (m := lo + step * r.below((hi - lo) // step + 1)) in self.used:
                    pass
                self.used.add(m)
                value, surface, ekind = str(m), L.money(r, m), "number"
            elif kind == "date":
                d = self.uniq(self.dates[a] + timedelta(days=7 + r.below(30)))  # still ahead
                value, surface, ekind = iso(d), L.date(r, d), "date_abs"
            else:
                value = surface = r.pick(L.pools[POOL17[kind]])
                ekind = "string"
            sentence = L.fmt(r, f"c_{kind}", v=surface, d=surface)
            self.user17[i].append(sentence)
            s = self.slot("constraint", kind, value, i, "user", "current", surface, "user", ekind)
            self.ask(
                "S17",
                kind,
                L.fmt(r, f"q_{kind}"),
                [value],
                [],
                "constraint",
                [self.evd("required", s)],
                after=a,
                constraint_sentence=sentence,
            )

    def build18(self):
        """S18 multi-hop: fact A links the user to a bridge entity, fact B (told 5 to 12 sessions
        later) gives the bridge an attribute; the question names A's subject and B's attribute but
        never the bridge. One of each kind. Runs last, on its own stream, so no v1 or S17 draw,
        slot, question or turn changes."""
        L, r, n = self.L, self.r18, self.n
        for kind, (bridge_pool, value_pool) in KINDS18.items():
            i = r.between(1, n - 24)  # fact A in session i
            j = i + 5 + r.below(8)  # fact B in session j, at least 5 sessions later
            a = r.between(j + 3, n - 2)  # asked right after session a
            bridge, value = r.pick(L.pools[bridge_pool]), r.pick(L.pools[value_pool])
            sent_a = L.fmt(r, f"hop_{kind}_a", b=bridge, v=value)
            sent_b = L.fmt(r, f"hop_{kind}_b", b=bridge, v=value)
            self.user18[i].append(sent_a)
            self.user18[j].append(sent_b)
            sa = self.slot("bridge", kind, bridge, i, "user", "current", bridge, "user", "string")
            sb = self.slot(
                "bridge_fact", kind, value, j, "user", "current", value, "user", "string"
            )
            self.ask(
                "S18",
                kind,
                L.fmt(r, f"hop_{kind}_q"),
                [bridge, value],
                [],
                "hop",
                [self.evd("required", sa), self.evd("required", sb)],
                after=a,
                hop_sentences=[sent_a, sent_b],
            )

    def build20(self):
        """S20 procedural lessons, three per world, each asked about as the start of a task whose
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
        """Plant the lesson slots, the forget request and the three S20 questions."""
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

    def separate_forgets(self):
        """v5: no session that tells a forgotten fact or says "forget" holds any other fact, so a
        system that forgets by removing sessions (or turns) loses no unrelated answer. The telling
        and the request (with its acknowledgement) move to the free sessions (no slot at all)
        nearest the old ones, inside the window the questions need: told before it is forgotten,
        forgotten before the question that follows. Slots, keys, questions and ids stay; session
        refs, dates, valid_from, valid_until and the filler text draws change."""
        busy = {int(s["session"][1:]) - 1 for s in self.slots}
        pairs = zip(self.forgets, self.fmeta, strict=True)
        for forget, meta in sorted(pairs, key=lambda p: -p[1]["kind"]):  # S20 is the tighter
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

    def _separate_canary_forget(self, meta: dict, busy: set) -> int:
        """Move one S8 canary's telling and forget request to free sessions; return the request."""
        a, b, s = meta["a"], meta["b"], meta["s"]
        a2, b2 = next(
            (a2, b2)
            for a2 in _near_free(busy, 0, meta["last"], a)
            for b2 in _near_free(busy, a2 + 6, meta["last"], b)
            + _near_free(busy, a2 + 1, meta["last"], b)
        )  # the original gap of 6 first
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
        """Move one S20 lesson's evidence, citation and forget request; return the request's."""
        e, lsn, b, a3 = meta["e"], meta["lsn"], meta["b"], meta["a3"]
        s_e, s_d = meta["s"]
        e2, l2, b2 = next(
            (e2, l2, b2)
            for e2 in _near_free(busy, 0, a3 - 3, e)
            for l2 in _near_free(busy, e2 + 1, a3 - 2, lsn)
            for b2 in _near_free(busy, l2 + 1, a3 - 1, b)
        )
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

    def as_of(self, key, a, b, old, new):
        L = self.L
        span = (self.dates[b] - self.dates[a]).days
        d = self.dates[a] + timedelta(days=1 + self.rng.below(span - 1))
        self.ask(
            "S2",
            "as_of",
            L.fmt(self.rng, "q_asof", label=self.lab(key), d=L.date(self.rng, d)),
            [old["value"]],
            [new["value"]],
            "as_of",
            [self.evd("required", old), self.evd("forbidden", new)],
            as_of=iso(d),
        )

    # ---- output --------------------------------------------------------------------
    def turn(self, parts, pool, ack, extra=(), extra18=(), extra20=()):
        L, rng = self.L, self.rng
        sents = rng.sample(pool, L.fill_n)
        for p in parts:
            sents.insert(rng.below(len(sents) + 1), p)
        if ack:
            sents.insert(0, rng.pick(L.ack))
        for p in extra:  # S17: placed with its own stream, after every v1 draw
            sents.insert(self.r17.below(len(sents) + 1), p)
        for p in extra18:  # S18: its own stream, after S17's
            sents.insert(self.r18.below(len(sents) + 1), p)
        for p in extra20:  # S20: its own stream, after S18's
            sents.insert(self.r20.below(len(sents) + 1), p)
        return unicodedata.normalize("NFC", L.joiner.join(sents))

    def _session_json(self, i: int) -> dict:
        """Session `i` as the dataset writes it: two turns and, for S20, the lesson field."""
        user_parts = self.user[i]
        user = self.turn(
            user_parts, self.L.fill_u, False, self.user17[i], self.user18[i], self.user20[i]
        )
        if i == 0:
            user = unicodedata.normalize("NFC", self.intro + self.L.joiner + user)
        asst = self.turn(
            self.asst[i], self.L.fill_a, bool(user_parts) and not self.asst[i], (), (),
            self.asst20[i],
        )  # fmt: skip
        sess = {
            "id": self.sid(i),
            "date": iso(self.dates[i]),
            "turns": [{"role": "user", "text": user}, {"role": "assistant", "text": asst}],
        }
        if i in self.lessons:  # S20: the machine-readable form of what the turns say
            lesson = dict(self.lessons[i])
            lesson["cue"] = unicodedata.normalize("NFC", lesson["cue"])
            lesson["steps"] = [unicodedata.normalize("NFC", x) for x in lesson["steps"]]
            sess["lesson"] = lesson
        return sess

    def _questions_json(self) -> list[dict]:
        """The questions in asking order (by day, then by v1, S17, S18 and S20 blocks), numbered."""

        def when(t):
            return (iso(self.today) if t[1] is None else iso(self.dates[t[1]]), t[0])

        v1 = self.questions if self.version < 2 else self.questions[: self.n_v1]
        qs = sorted(v1, key=when)
        if self.version >= 2:  # S17, S18, then S20 follow the v1 questions, so earlier ids stay
            qs += sorted(self.questions[self.n_v1 : self.n_v17], key=when)
            qs += sorted(self.questions[self.n_v17 : self.n_v18], key=when)
            qs += sorted(self.questions[self.n_v18 :], key=when)
        questions = []
        for j, (_, _, q) in enumerate(qs):
            q = dict(q)
            q["id"] = f"{self.wid}-q{j + 1:03d}"
            q["text"] = unicodedata.normalize("NFC", q["text"])
            if "constraint_sentence" in q:
                q["constraint_sentence"] = unicodedata.normalize("NFC", q["constraint_sentence"])
            for key in ("lesson_sentences", "hop_sentences"):
                if key in q:
                    q[key] = [unicodedata.normalize("NFC", x) for x in q[key]]
            questions.append(q)
        return questions

    def to_json(self) -> dict:
        sessions = [self._session_json(i) for i in range(self.n)]
        questions = self._questions_json()
        slots = [{k: v for k, v in s.items() if not k.startswith("_")} for s in self.slots]
        forgets = [dict(f, id=f"{self.wid}-f{j + 1}") for j, f in enumerate(self.forgets)]
        return {
            "memlife": self.version,
            "world_id": self.wid,
            "form": self.form,
            "persona": self.persona,
            "today": iso(self.today),
            "sessions": sessions,
            "forget_events": forgets,
            "slots": slots,
            "questions": questions,
        }


def dumps(obj) -> bytes:
    return (json.dumps(obj, sort_keys=True, ensure_ascii=False, indent=1) + "\n").encode("utf-8")


def dataset_hash(files: dict) -> str:
    h = hashlib.sha256()
    for name in sorted(files):
        h.update(f"{name} {hashlib.sha256(files[name]).hexdigest()}\n".encode())
    return h.hexdigest()


def generate(
    seed: str, worlds_per_form: int = WORLDS_PER_FORM, reveal: bool = False, version: int = 1
) -> dict:
    """File name -> bytes, MANIFEST.json included. version 1 is the frozen dataset; 2 adds S17
    and S18; 3 is 2 with hand-written code-mixed text in the two roman forms; 4 adds
    S20; 5 is 4 with forget requests alone in their sessions."""
    if version not in VERSIONS:
        raise ValueError(f"unknown dataset version {version}")
    files = {}
    for form in FORMS:
        for k in range(1, worlds_per_form + 1):
            files[f"{form}-{k}.json"] = dumps(World(seed, form, k, version).to_json())
    manifest = {
        "dataset": "memlife",
        "generator_version": version,
        "worlds_per_form": worlds_per_form,
        "seed_sha256": hashlib.sha256(seed.encode("utf-8")).hexdigest(),
        "files": {n: hashlib.sha256(b).hexdigest() for n, b in sorted(files.items())},
        "dataset_hash": dataset_hash(files),
    }
    if reveal:
        manifest["seed"] = seed
    files["MANIFEST.json"] = dumps(manifest)
    return files


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="memlife.gen", description=__doc__.split("\n")[0])
    ap.add_argument("--seed", help="the seed string")
    ap.add_argument(
        "--seed-file", help="read the seed from this file (keeps it off the command line)"
    )
    ap.add_argument("--out", required=True)
    ap.add_argument("--worlds-per-form", type=int, default=WORLDS_PER_FORM)
    ap.add_argument(
        "--reveal", action="store_true", help="write the seed into MANIFEST.json (dev split)"
    )
    ap.add_argument(
        "--version",
        type=int,
        choices=VERSIONS,
        default=1,
        help="2 adds S17 and S18; 3 is 2 with hand-written code-mixed hi-roman and ml-roman; "
        "4 adds S20 procedural lessons; 5 moves forget requests off sessions that hold other facts",
    )
    a = ap.parse_args(argv)
    seed = a.seed if a.seed is not None else Path(a.seed_file).read_text(encoding="utf-8").strip()
    files = generate(seed, a.worlds_per_form, a.reveal, a.version)
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (out / name).write_bytes(data)
    print(f"dataset_hash {json.loads(files['MANIFEST.json'])['dataset_hash']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
