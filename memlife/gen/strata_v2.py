"""The v2 strata: cue-trigger constraints and multi-hop questions.

`ConstraintStrata` is a mixin of `World`. Each stratum draws from its own stream (`r17`, `r18`)
after the v1 build, so adding it never moves a v1 draw.
"""

from datetime import timedelta

from .constants import KINDS17, KINDS18, POOL17
from .rng import iso


class ConstraintStrata:
    def build17(self):
        """Cue-trigger constraints: one of each kind told early, asked about weeks later as a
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
            s = self.slot(
                "constraint",
                kind,
                value,
                i,
                origin="user",
                status="current",
                surface=surface,
                who="user",
                kind=ekind,
            )
            self.ask(
                "S17",
                kind,
                L.fmt(r, f"q_{kind}"),
                [value],
                [],
                rule="constraint",
                evidence=[self.evd("required", s)],
                after=a,
                constraint_sentence=sentence,
            )

    def build18(self):
        """Multi-hop: fact A links the user to a bridge entity, fact B (told 5 to 12 sessions
        later) gives the bridge an attribute; the question names A's subject and B's attribute but
        never the bridge. One of each kind. Runs last, on its own stream, so no v1 or cue-trigger
        draw, slot, question or turn changes."""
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
            sa = self.slot(
                "bridge",
                kind,
                bridge,
                i,
                origin="user",
                status="current",
                surface=bridge,
                who="user",
                kind="string",
            )
            sb = self.slot(
                "bridge_fact",
                kind,
                value,
                j,
                origin="user",
                status="current",
                surface=value,
                who="user",
                kind="string",
            )
            self.ask(
                "S18",
                kind,
                L.fmt(r, f"hop_{kind}_q"),
                [bridge, value],
                [],
                rule="hop",
                evidence=[self.evd("required", sa), self.evd("required", sb)],
                after=a,
                hop_sentences=[sent_a, sent_b],
            )
