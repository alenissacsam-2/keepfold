"""One generated world: an invented person's dated chat sessions, slots, questions and forgets.

`World` holds the state and the small helpers (placing facts, telling, asking). The strata
that fill it live in the mixins it inherits; `to_json` renders the result. Same seed, same
bytes: all randomness comes from `R`.
"""

import unicodedata
from datetime import date, timedelta

from ..templates import load
from .constants import GEN_VERSION
from .rng import R, iso
from .separate import ForgetSeparation
from .strata_v1 import V1Strata
from .strata_v2 import ConstraintStrata
from .strata_v4 import LessonStrata


class World(V1Strata, ConstraintStrata, LessonStrata, ForgetSeparation):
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
        self.user17 = [[] for _ in range(self.n)]  # cue-trigger sentences, merged in at output time
        self.user18 = [[] for _ in range(self.n)]  # multi-hop sentences, likewise
        self.user20 = [[] for _ in range(self.n)]  # lesson sentences, likewise (user and assistant)
        self.asst20 = [[] for _ in range(self.n)]
        self.lessons = {}  # procedural lessons: session index -> its `lesson` machine field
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

    def slot(self, subject, attribute, value, i, *, origin, status, surface, who, kind, **priv):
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
        *,
        surface,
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
        return self.slot(
            subject,
            attribute,
            value,
            i,
            origin=origin,
            status=status,
            surface=surface,
            who=who,
            kind=kind,
            **extra,
        )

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
        *,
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
            rule="as_of",
            evidence=[self.evd("required", old), self.evd("forbidden", new)],
            as_of=iso(d),
        )

    # ---- output --------------------------------------------------------------------
    def turn(self, parts, pool, ack, *, extra=(), extra18=(), extra20=()):
        L, rng = self.L, self.rng
        sents = rng.sample(pool, L.fill_n)
        for p in parts:
            sents.insert(rng.below(len(sents) + 1), p)
        if ack:
            sents.insert(0, rng.pick(L.ack))
        for p in extra:  # cue-trigger: placed with its own stream, after every v1 draw
            sents.insert(self.r17.below(len(sents) + 1), p)
        for p in extra18:  # multi-hop: its own stream, after the cue-trigger one's
            sents.insert(self.r18.below(len(sents) + 1), p)
        for p in extra20:  # procedural lessons: their own stream, after the multi-hop one's
            sents.insert(self.r20.below(len(sents) + 1), p)
        return unicodedata.normalize("NFC", L.joiner.join(sents))

    def _session_json(self, i: int) -> dict:
        """Session `i` as the dataset writes it: two turns and, for a lesson, the lesson field."""
        user_parts = self.user[i]
        user = self.turn(
            user_parts,
            self.L.fill_u,
            False,
            extra=self.user17[i],
            extra18=self.user18[i],
            extra20=self.user20[i],
        )
        if i == 0:
            user = unicodedata.normalize("NFC", self.intro + self.L.joiner + user)
        asst = self.turn(
            self.asst[i],
            self.L.fill_a,
            bool(user_parts) and not self.asst[i],
            extra20=self.asst20[i],
        )
        sess = {
            "id": self.sid(i),
            "date": iso(self.dates[i]),
            "turns": [{"role": "user", "text": user}, {"role": "assistant", "text": asst}],
        }
        if i in self.lessons:  # procedural lessons: the machine-readable form of what the turns say
            lesson = dict(self.lessons[i])
            lesson["cue"] = unicodedata.normalize("NFC", lesson["cue"])
            lesson["steps"] = [unicodedata.normalize("NFC", x) for x in lesson["steps"]]
            sess["lesson"] = lesson
        return sess

    def _questions_json(self) -> list[dict]:
        """The questions in asking order (by day, then by dataset block), numbered."""

        def when(t):
            return (iso(self.today) if t[1] is None else iso(self.dates[t[1]]), t[0])

        v1 = self.questions if self.version < 2 else self.questions[: self.n_v1]
        qs = sorted(v1, key=when)
        if self.version >= 2:  # later strata's questions follow the v1 ones: earlier ids stay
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
