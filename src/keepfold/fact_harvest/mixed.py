"""Code-mixed Latin script (Hinglish, Manglish): a fixed table of verb forms, no translation.

Each rule matches a whole clause; the line is built in English from the table and the owner's own
words for the thing. No free text is translated and no model reads it."""

from __future__ import annotations

import re

from .clauses import _groups, _object, _third, _vet, _words
from .patterns import _MYK

__all__ = (
    "_MIXED",
    "_MX_AANU",
    "_MX_ADV",
    "_MX_FUNC",
    "_MX_HAI",
    "_MX_HOON",
    "_MX_I",
    "_MX_KEY",
    "_MX_KIN",
    "_MX_SUBJECT",
    "_MX_VERB",
    "_MX_X",
    "_mixed_line",
    "_mixed_part",
    "_mixed",
)


# Code-mixed Latin script, the self-statements a fixed table of Hinglish (hi-Latn) and Manglish
# (ml-Latn) verb forms and postpositions can read ("main Kochi mein rehti hoon", "njan Kochi-il aanu
# thamasikkunnathu"). Each rule is a whole clause; the line is built in English from the table
# and the words the owner used for the thing (a place, a name, a food); no free text is translated
# and no model reads it. A guard (`_IF`, `_NOW`, `_META`, `_ROLE`, `_HYPO`, `_OTHER`) runs first.
_MX_X = r"[\w.'+#-]+(?: [\w.'+#-]+){0,3}?"
_MX_HOON = r"(?:hoon|hun|hu|hoo)"
_MX_I = r"(?:main|mai)"
_MX_HAI = r"(?:hai|he|h)"
_MX_AANU = r"(?:aanu|aan|annu)"
_MX_ADV = r"(?:(?:roz|hamesha|aksar|zyada|bahut|kaafi) )?"
_MX_SUBJECT = re.compile(
    r"(?:main|mai|mera|meri|mere|mujhe|mjhe|njan|njaan|ente|enikku|enikk)\b", re.IGNORECASE
)
_MX_FUNC = frozenset(
    "mein me se ko ka ki ke par pe ne tak bhi aur nahi nahin hai hoon hu ho kya "
    "aanu aan alla illa il yil".split()
)
_MX_KEY = {
    "naam": "Name",
    "nam": "Name",
    "umar": "Age",
    "umr": "Age",
    "shehar": "City",
    "sheher": "City",
    "gaon": "Hometown",
    "peru": "Name",
    "per": "Name",
}
_MX_KIN = frozenset(
    (
        "dost friend bhai bhaiya behen behan didi papa pitaji mummy mama maa mom dad chacha nani "
        "dadi "
        "nana dada boss manager teacher sir madam wife biwi husband pati girlfriend boyfriend "
        "colleague roommate dikkat sawal chettan chechi ammayi achan amma ammachan appachan "
        "ammooma "
        "appooppan aniyan aniyathi sahodaran kootukaran bharya bharthavu prashnam samshayam"
    ).split()
)
_MX_VERB = {
    "khat": "eat",
    "khaat": "eat",
    "pee": "drink",
    "pit": "drink",
    "kazhikk": "eat",
    "kudikk": "drink",
}
_MIXED = [
    (re.compile(rx, re.IGNORECASE), page, fmt)
    for rx, page, fmt in (
        # Hinglish
        (
            rf"{_MX_I} (?P<x>{_MX_X}) (?:mein|me|main|mai) (?:reh|rah|rh)(?:ta|ti|te) {_MX_HOON}",
            "profile",
            "Lives in {x}",
        ),
        (rf"mer[aei] (?:naam|nam|name) (?P<x>{_MX_X}) {_MX_HAI}", "profile", "Name is {x}"),
        (
            rf"(?:mujhe|mjhe|muje) (?P<x>{_MX_X}) (?:(?:bahut|bohot|kaafi|bhut) )?(?:pasand|psand) "
            rf"(?:nahi|nahin|nhi) {_MX_HAI}",
            "preferences",
            "Doesn't like {x}",
        ),
        (
            rf"(?:mujhe|mjhe|muje) (?P<x>{_MX_X}) (?:(?:bahut|bohot|kaafi|bhut) )?(?:pasand|psand) "
            rf"{_MX_HAI}",
            "preferences",
            "Likes {x}",
        ),
        (
            rf"(?:mujhe|mjhe|muje) (?P<x>{_MX_X}) (?:(?:bahut|bohot|kaafi) "
            rf")?(?:acc?ha|achha|achcha) "
            rf"(?:nahi|nahin|nhi) (?:lagta|lagti)(?: {_MX_HAI})?",
            "preferences",
            "Doesn't like {x}",
        ),
        (
            rf"(?:mujhe|mjhe|muje) (?P<x>{_MX_X}) (?:(?:bahut|bohot|kaafi) "
            rf")?(?:acc?ha|achha|achcha) "
            rf"(?:lagta|lagti)(?: {_MX_HAI})?",
            "preferences",
            "Likes {x}",
        ),
        (
            rf"{_MX_I} {_MX_ADV}(?P<x>{_MX_X}) (?:nahi|nahin|nhi) "
            rf"(?P<v>khaa?t[ai]|pee?t[ai]|pit[ai])"
            rf"(?: {_MX_HOON})?",
            "preferences",
            "Doesn't {v} {x}",
        ),
        (
            rf"{_MX_I} {_MX_ADV}(?P<x>{_MX_X}) (?P<v>khaa?t[ai]|pee?t[ai]|pit[ai]) {_MX_HOON}",
            "preferences",
            "{V} {x}",
        ),
        (
            rf"{_MX_I} (?P<x>\d{{2}}) (?:saal|sal|years?) (?:ka|ki|ke) {_MX_HOON}",
            "profile",
            "Is {x} years old",
        ),
        (
            rf"mer[ie] (?:umar|umr|age) (?P<x>\d{{2}})(?: (?:saal|sal))? {_MX_HAI}",
            "profile",
            "Is {x} years old",
        ),
        (
            rf"{_MX_I} (?P<x>{_MX_X}) (?:mein|me) (?:kaam|work|job) (?:karta|karti) {_MX_HOON}",
            "profile",
            "Works at {x}",
        ),
        (
            rf"{_MX_I} (?P<x>{_MX_X}) (?:mein|me) (?:padhta|padhti|padhai karta|padhai karti) "
            rf"{_MX_HOON}",
            "profile",
            "Studies at {x}",
        ),
        (rf"{_MX_I} (?P<x>{_MX_X}) (?:padhta|padhti) {_MX_HOON}", "profile", "Studies {x}"),
        (
            rf"{_MX_I} (?P<x>{_MX_X}) (?:ki|ka) padhai (?:kar|kr) (?:raha|rahi) {_MX_HOON}",
            "profile",
            "Is studying {x}",
        ),
        (
            rf"{_MX_I} (?P<x>{_MX_X}) (?:ki|ka) taiyari (?:kar|kr) (?:raha|rahi) {_MX_HOON}",
            "goals",
            "Is preparing for {x}",
        ),
        (rf"{_MX_I} (?P<x>{_MX_X}) (?:ka|ki) student {_MX_HOON}", "profile", "Is a {x} student"),
        (
            rf"(?:mujhe|mjhe|muje) (?P<x>{_MX_X}) (?:aata|aati) (?:nahi|nahin|nhi) {_MX_HAI}",
            "profile",
            "Doesn't know {x}",
        ),
        (rf"(?:mujhe|mjhe|muje) (?P<x>{_MX_X}) (?:aata|aati) {_MX_HAI}", "profile", "Knows {x}"),
        (
            rf"mer[aei] (?P<x>{_MX_X}) (?:mein|me) (?:interest|ruchi) {_MX_HAI}",
            "preferences",
            "Is interested in {x}",
        ),
        (
            rf"{_MX_I} (?P<x>{_MX_X}) (?:use|istemal|istemaal) (?:karta|karti) {_MX_HOON}",
            "preferences",
            "Uses {x}",
        ),
        (
            rf"{_MX_I} {_MX_ADV}(?P<x>{_MX_X}) (?:khelta|khelti|bajata|bajati) {_MX_HOON}",
            "preferences",
            "Plays {x}",
        ),
        (
            rf"{_MX_I} (?P<x>{_MX_X}) (?:se|(?:ka|ki)(?: (?:reh|rah)ne (?:wala|wali))?) {_MX_HOON}",
            "profile",
            "From {x}",
        ),
        (
            rf"mere paas (?P<a>ek )?(?P<x>{_MX_X}) (?:nahi|nahin|nhi) {_MX_HAI}",
            "profile",
            "Doesn't have {a}{x}",
        ),
        (rf"mere paas (?P<a>ek )?(?P<x>{_MX_X}) (?:hai|he|h|hain)", "profile", "Has {a}{x}"),
        (rf"{_MX_I} (?P<a>ek )?(?P<x>{_MX_X}) {_MX_HOON}", "profile", "Is {a}{x}"),
        (rf"mer[aei] (?P<k>[a-z]+(?: [a-z]+)?) (?P<x>{_MX_X}) {_MX_HAI}", "profile", "{K} is {x}"),
        # Manglish
        (
            r"(?:njan|njaan|nyan) (?P<x>[\w.'-]+?)-?y?il(?:aanu|aan)?(?: aanu| aan)? "
            r"(?:th?aa?masi?kkunn\w*|th?aa?masam\w*)",
            "profile",
            "Lives in {x}",
        ),
        (
            rf"ente (?:peru|per|pere|name) (?P<x>{_MX_X}) (?:{_MX_AANU}|ennaanu|ennanu)",
            "profile",
            "Name is {x}",
        ),
        (rf"enikk?u (?P<x>{_MX_X}) ishtam ?(?:alla|illa|allaa)", "preferences", "Doesn't like {x}"),
        (rf"enikk?u (?P<x>{_MX_X}) ishtam ?(?:aa?nu|aan|annu)", "preferences", "Likes {x}"),
        (
            rf"(?:njan|njaan) (?P<x>{_MX_X}) (?P<v>kazhikk|kudikk)(?:illa|arilla|aarilla)",
            "preferences",
            "Doesn't {v} {x}",
        ),
        (
            rf"(?:njan|njaan) (?P<x>{_MX_X}) (?P<v>kazhikk|kudikk)(?:um|arundu|arund)",
            "preferences",
            "{V} {x}",
        ),
        (
            r"(?:njan|njaan) (?P<x>[\w.'-]+(?: [\w.'-]+){0,2}?)-?y?il (?:aanu |aan "
            r")?(?:padikkunn\w*)",
            "profile",
            "Studies at {x}",
        ),
        (
            r"(?:njan|njaan) (?P<x>[\w.'-]+(?: [\w.'-]+){0,2}?)-?y?il (?:aanu |aan )?"
            r"(?:joli ?|work |pani )(?:cheyyunn\w*)",
            "profile",
            "Works at {x}",
        ),
        (rf"(?:njan|njaan) (?P<x>{_MX_X}) padikkunn\w*", "profile", "Studies {x}"),
        (r"ente vayass?u (?P<x>\d{2}) (?:aanu|aan|annu)", "profile", "Is {x} years old"),
        (r"enikk?u (?P<x>\d{2}) vayass?u (?:aanu|aan|annu)", "profile", "Is {x} years old"),
        (rf"ente (?:naadu|nadu|naattil|nattu) (?P<x>{_MX_X}) {_MX_AANU}", "profile", "From {x}"),
        (
            rf"(?:njan|njaan) (?P<x>[\w.'-]+?)-?(?:karan|kaaran|kaari|kari) {_MX_AANU}",
            "profile",
            "From {x}",
        ),
        (rf"enikk?u (?P<x>{_MX_X}) ariyilla", "profile", "Doesn't know {x}"),
        (rf"enikk?u (?P<x>{_MX_X}) ariyaa?m", "profile", "Knows {x}"),
        (rf"(?:njan|njaan) (?P<a>oru )?(?P<x>{_MX_X}) {_MX_AANU}", "profile", "Is {a}{x}"),
        (rf"ente (?P<k>[a-z]+(?: [a-z]+)?) (?P<x>{_MX_X}) {_MX_AANU}", "profile", "{K} is {x}"),
    )
]


def _mixed_line(m: re.Match, page: str, fmt: str) -> tuple[str, str] | None:
    """The vetted (page, line) one `_MIXED` rule's match states, or None when its object is not
    one the owner could mean (a function word, a relative, a place with a postposition)."""
    g = _groups(m)
    x = _object(g["x"], 4)
    k = (g.get("k") or "").casefold()
    if (
        x is None
        or _words(g["x"]) & _MX_FUNC
        or (k and (k in _MX_KIN or k in _MYK))
        or (fmt == "Is {a}{x}" and x.casefold().endswith(("il", "yil")))
    ):
        return None
    v = next((b for k2, b in _MX_VERB.items() if g.get("v", "").casefold().startswith(k2)), "")
    fill = {
        "x": x,
        "a": "a " if g.get("a") else "",
        "v": v,
        "V": _third(v).capitalize(),
        "K": _MX_KEY.get(k, k.capitalize()),
    }
    return _vet(page, re.sub(r"(?<![\w-])veg\b", "vegetarian", fmt.format(**fill)))


def _mixed_part(part: str) -> tuple[str, str] | None:
    """The line the first `_MIXED` rule that fits the whole of `part` gives."""
    for rx, page, fmt in _MIXED:
        if m := rx.fullmatch(part):
            return _mixed_line(m, page, fmt)
    return None


def _mixed(clause: str) -> list[tuple[str, str]]:
    """The (page, line)s a code-mixed clause states (`_MIXED`), else []. "X aur Y" is two
    statements; the second one without its own subject gets "main"."""
    out = []
    for i, part in enumerate(
        re.split(r"\s+aur\s+", clause.strip().rstrip(".!"), flags=re.IGNORECASE)
    ):
        part = part if i == 0 or _MX_SUBJECT.match(part) else f"main {part}"
        if got := _mixed_part(part):
            out.append(got)
    return out
