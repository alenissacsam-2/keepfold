"""Per-form template data, loaded as a `Lang`.

Each language module holds plain data (templates, labels, filler, pools) and three small
functions (`moneys`, `counts`, `dates`) that list every surface a value may take.
The roman forms transliterate the template text with memlife.translit; their pools hold
explicit roman spellings. From dataset v3 the roman forms take hand-written code-mixed text
(hi_roman.py, ml_roman.py) instead, same slots and indexes.
"""

from .. import translit
from . import en, hi, hi_roman, ml, ml_roman, zh

_MODS = {"en": en, "hi-deva": hi, "hi-roman": hi, "ml-mlym": ml, "ml-roman": ml, "zh-hani": zh}
_TRANS = {"hi-roman": translit.hindi, "ml-roman": translit.malayalam}
# dataset v3: hand-written code-mixed text for the roman forms, used as is (no transliteration)
_V3 = {"hi-roman": hi_roman, "ml-roman": ml_roman}

# shared across forms: ASCII brand, plan and code words
SHARED = {
    "laptops": [
        "Zentra X14",
        "Orlo Air 13",
        "Kestrel Pro 15",
        "Lumio Slate",
        "Vanta Book 16",
        "Pyra Go",
    ],
    "plans": ["Lumen Plus", "Orbit Lite", "Nova Max", "Pulse Basic", "Terra Flex", "Echo Go"],
    "words": [
        "saffron",
        "tulip",
        "marigold",
        "juniper",
        "cobalt",
        "amber",
        "willow",
        "quartz",
        "ember",
        "lagoon",
    ],
    "shouts": ["OBSIDIAN", "WHISTLE", "CARAVEL", "NIMBUS", "TALLOW", "HORIZON"],
    "projects": ["Lantern", "Tamarind", "Basalt", "Sparrow", "Orchid", "Quill"],
}


class Lang:
    def __init__(self, form: str, version: int = 1):
        self.form = form
        mod = _MODS[form]
        d = mod.DATA
        self.mod = mod
        tr = _TRANS.get(form)
        if version >= 3 and form in _V3:  # text keys only; pools, ranges, months stay from mod
            d, tr = {**d, **_V3[form].DATA}, None
        roman = int(form.endswith("-roman"))

        def t(s: str) -> str:
            return tr(s) if tr else s

        def side(x):
            return x[roman] if isinstance(x, tuple) else x

        self.T = {k: [t(s) for s in v] for k, v in d["T"].items()}
        self.labels = {k: t(v) for k, v in d["LABELS"].items()}
        self.fill_u = [t(s) for s in d["FILL_U"]]
        self.fill_a = [t(s) for s in d["FILL_A"]]
        self.ack = [t(s) for s in d["ACK"]]
        self.events = [t(s) for s in d["EVENTS"]]
        self.fill_n = d["FILL_N"]
        self.ranges = d["RANGES"]
        self.months = side(d["MONTHS"])
        self.weekdays = side(d["WEEKDAYS"])
        self.pools = {k: [side(x) for x in v] for k, v in d["POOLS"].items()}
        self.pools.update(SHARED)
        self.joiner = "" if form == "zh-hani" else " "

    def fmt(self, rng, key: str, **kw) -> str:
        s = rng.pick(self.T[key]).format(**kw)
        return (s[0].upper() + s[1:]) if self.form == "en" else s

    def money(self, rng, n: int) -> str:
        return rng.pick(self.mod.moneys(self.form, n))

    def count(self, rng, n: int) -> str:
        return rng.pick(self.mod.counts(self.form, n))

    def date(self, rng, d) -> str:
        return rng.pick(self.mod.dates(self.form, d))


def load(form: str, version: int = 1) -> Lang:
    return Lang(form, version)
