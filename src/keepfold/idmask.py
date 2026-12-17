"""ID numbers hidden from cloud AI apps. Aadhaar, PAN, passport, card, Pakistan CNIC, Indonesian
NIK and Bangladesh NID numbers in text that goes to Claude, ChatGPT, Gemini and the other cloud
apps (MCP tool results, the prompt hook, rules files, context packs) are replaced with a short
note. The vault keeps the full text, and
the app's Chat, `keepfold ask` and `keepfold mcp --private` (local models) never mask.

The switch is `privacy.hide_ids` in ~/.keepfold/config.yaml (on unless false) and
`privacy.hide_id_types` (default all of TYPES); `active` reads them."""

from __future__ import annotations

import re

TYPES = ("aadhaar", "pan", "passport", "card", "cnic", "nik", "bd_nid")

# a number starts after no letter, digit or "+" (a phone's country code), not after "digit and
# one separator" (the middle of a longer grouped run) and not after a UUID's "xxxx-"
_L = r"(?<![0-9A-Za-z+])(?<![0-9][ -])(?<![0-9A-Fa-f]{4}-)"
_R = r"(?![0-9A-Za-z])(?![ -][0-9])"  # and ends before none of those
_AADHAAR = re.compile(_L + r"[2-9][0-9]{3}(?:[0-9]{8}|([ -])[0-9]{4}\1[0-9]{4})" + _R)
_CARD = re.compile(
    _L + r"(?:[0-9]{13,19}"
    r"|[0-9]{4}([ -])[0-9]{4}(?:\1[0-9]{4}){1,2}(?:\1[0-9]{1,3})?"
    r"|[0-9]{4}([ -])[0-9]{6}\2[0-9]{4,5})" + _R
)
_PAN = re.compile(r"(?<![0-9A-Za-z])[A-Z]{3}[ABCFGHJLPT][A-Z][0-9]{4}[A-Z](?![0-9A-Za-z])")
_PASSPORT = re.compile(r"(?<![0-9A-Za-z])[A-PR-WYa-pr-wy][1-9][0-9]{5}[1-9](?![0-9A-Za-z])")
# Malayalam's chillu ർ is typed as one letter or as ര + virama (+ ZWJ, removed before the check)
PASSPORT_WORDS = ("passport", "पासपोर्ट", "പാസ്പോർട്ട്", "പാസ്പോര്ട്ട്")
PASSPORT_NEAR = 40  # the keyword window, in characters before the number, of passport, nik, bd_nid

# Pakistan CNIC: 5-7-1 digits with the dashes (no dashless form: 13 digits are too common), the
# first digit a province code 1-7; the last digit is no checksum
_CNIC = re.compile(r"(?=[1-7])" + _L + r"[1-7][0-9]{4}-[0-9]{7}-[0-9]" + _R)
# Indonesia NIK: 16 digits = province 11-94, regency and district (01-99 each), birth day (women
# add 40), month, year, serial 0001-9999. A card (Luhn and an issuer prefix) is masked as a card
# first; a NIK also needs a keyword before it (`_NIK_WORDS`).
_NIK = re.compile(r"(?=[1-9])" + _L + r"[0-9]{16}" + _R)
_NIK_SHAPE = re.compile(
    r"(?:1[1-9]|[2-8][0-9]|9[0-4])(?:0[1-9]|[1-9][0-9]){2}"
    r"(?:0[1-9]|[12][0-9]|3[01]|4[1-9]|[56][0-9]|7[01])(?:0[1-9]|1[0-2])[0-9]{2}(?!0000)[0-9]{4}"
)
_NIK_WORDS = re.compile(r"(?<![a-z])(?:nik|ktp|nomor induk kependudukan)(?![a-z])")
_NIK_HINT = ("nik", "ktp", "nomor induk kependudukan")  # a cheap test before the regex above
# Bangladesh NID: 10, 13 or 17 digits (the 17-digit form starts with a birth year 19xx or 20xx),
# only after a keyword. Bengali digits are not matched: no type here matches non-ASCII digits.
_BD_NID = re.compile(r"(?=[0-9])" + _L + r"(?:[0-9]{10}(?:[0-9]{3})?|(?:19|20)[0-9]{15})" + _R)
_YA = r"(?:\u09df|\u09af\u09bc)"  # য় is U+09DF or ya + nukta; the text is not normalised, so both
_BD_NID_WORDS = re.compile(
    r"(?<![a-z])(?:nid|national\s+id)(?![a-z])"
    rf"|জাতী{_YA}\s+পরিচ{_YA}\s?পত্র|এনআইডি"
)
# a cheap test before the regex above; the second জাতীয় is spelled with U+09DF
_BD_NID_HINT = ("nid", "national", "জাতীয়", "\u099c\u09be\u09a4\u09c0\u09df", "এনআইডি")

# Verhoeff: the multiplication and permutation tables (UIDAI's Aadhaar check digit)
_D = (
    "0123456789",
    "1234067895",
    "2340178956",
    "3401289567",
    "4012395678",
    "5987604321",
    "6598710432",
    "7659821043",
    "8765932104",
    "9876543210",
)
_P = (
    "0123456789",
    "1576283094",
    "5803796142",
    "8916043527",
    "9453126870",
    "4286573901",
    "2793806415",
    "7046913258",
)


def verhoeff(digits: str) -> bool:
    """Is the check digit (the last) of `digits` right?"""
    c = 0
    for i, ch in enumerate(reversed(digits)):
        c = int(_D[c][int(_P[i % 8][int(ch)])])
    return c == 0


def luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch) * (2 if i % 2 else 1)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


def _note(kind: str, shown: str, default: str, label: str | None, found: list | None) -> str:
    """The note for one hidden number. With a `label` (a place that must hold no digit, e.g.
    "shared space") the note says it was removed there and keeps no digit; `found` collects
    `kind`."""
    if found is not None:
        found.append(kind)
    return f"[{shown} removed: {label}]" if label else default


def _aadhaar(m: re.Match, label=None, found=None) -> str:
    d = re.sub(r"[^0-9]", "", m.group(0))
    return (
        _note(
            "aadhaar",
            "Aadhaar number",
            f"[Aadhaar ending {d[-4:]}, hidden from cloud apps]",
            label,
            found,
        )
        if verhoeff(d)
        else m.group(0)
    )


# A card needs a real issuer prefix: a Luhn-valid UTC time stamp (19xx/20xx...) is never hidden.
# Visa 4; MC 51-55, 2221-2720; Amex/Diners/JCB 30, 34-38; Discover/RuPay/UnionPay/Maestro 50, 56-69;
# RuPay 81, 82
_ISSUER = re.compile(
    r"4|5[0-6]|3[0145678]|6|8[12]"
    r"|2(?:22[1-9]|2[3-9][0-9]|[3-6][0-9]{2}|7[01][0-9]|720)"
)


def _card(m: re.Match, label=None, found=None) -> str:
    d = re.sub(r"[^0-9]", "", m.group(0))
    return (
        _note(
            "card", "card number", f"[card ending {d[-4:]}, hidden from cloud apps]", label, found
        )
        if 13 <= len(d) <= 19 and _ISSUER.match(d) and luhn(d)
        else m.group(0)
    )


# a note this module wrote (maybe cut in half by the window); its own "NIK" or "NID" is no keyword
_NOTE = re.compile(r"\[?[^\[\]]*?(?:hidden from cloud apps|removed: [^\[\]]*)\]")


def _keyword_before(text: str, m: re.Match, words: re.Pattern) -> bool:
    """Is a keyword of `words` within PASSPORT_NEAR characters before the match? ZWNJ and ZWJ
    (a Malayalam or Bengali conjunct may carry them) are removed first, and so are notes, so
    that a second `mask` of masked text hides no more than the first."""
    near = text[max(0, m.start() - PASSPORT_NEAR) : m.start()].casefold()
    near = near.replace("\u200c", "").replace("\u200d", "")
    # the strip runs only for a hit that may be a note's own word (this runs once per number)
    return bool(words.search(near)) and (
        "]" not in near or bool(words.search(_NOTE.sub(" ", near)))
    )


def _passport(text: str, label=None, found=None):
    def sub(m: re.Match) -> str:
        near = text[max(0, m.start() - PASSPORT_NEAR) : m.start()].casefold()
        near = near.replace("‌", "").replace("‍", "")
        hit = any(w in near for w in PASSPORT_WORDS)
        return (
            _note(
                "passport",
                "passport number",
                "[passport number hidden from cloud apps]",
                label,
                found,
            )
            if hit
            else m.group(0)
        )

    return sub


def _nik(text: str, label=None, found=None):
    def sub(m: re.Match) -> str:
        hit = _NIK_SHAPE.fullmatch(m.group(0)) and _keyword_before(text, m, _NIK_WORDS)
        return (
            _note("nik", "NIK", "[NIK hidden from cloud apps]", label, found) if hit else m.group(0)
        )

    return sub


def _bd_nid(text: str, label=None, found=None):
    def sub(m: re.Match) -> str:
        hit = _keyword_before(text, m, _BD_NID_WORDS)
        return (
            _note("bd_nid", "NID", "[NID hidden from cloud apps]", label, found)
            if hit
            else m.group(0)
        )

    return sub


def mask(text: str, types=TYPES, label: str | None = None, found: list | None = None) -> str:
    """`text` with each ID number of `types` replaced by a note. No input is changed. `label`
    (default none) makes the notes say "removed: <label>" with no digit, and `found` (a list)
    gets the type of each number replaced; without both the output is the cloud-app note."""
    if not types or not isinstance(text, str) or sum(map(str.isdigit, text)) < 4:
        return text  # a PAN has 4 digits, every other ID more
    if "aadhaar" in types:
        text = _AADHAAR.sub(lambda m: _aadhaar(m, label, found), text)
    if "card" in types:
        text = _CARD.sub(lambda m: _card(m, label, found), text)
    if "pan" in types:
        text = _PAN.sub(
            lambda m: _note("pan", "PAN", "[PAN hidden from cloud apps]", label, found), text
        )
    if "passport" in types:
        text = _PASSPORT.sub(_passport(text, label, found), text)
    if "cnic" in types:
        text = _CNIC.sub(
            lambda m: _note("cnic", "CNIC", "[CNIC hidden from cloud apps]", label, found), text
        )
    if "nik" in types or "bd_nid" in types:
        # these two need a keyword: no keyword anywhere in the text, no scan for numbers
        low = text.casefold().replace("\u200c", "").replace("\u200d", "")
        if "nik" in types and any(w in low for w in _NIK_HINT):
            text = _NIK.sub(_nik(text, label, found), text)
        if "bd_nid" in types and any(w in low for w in _BD_NID_HINT):
            text = _BD_NID.sub(_bd_nid(text, label, found), text)
    return text


def mask_obj(
    obj, types=TYPES, label: str | None = None, found: list | None = None, keys: bool = False
):
    """A copy of `obj` (dicts, lists, tuples, strings inside) with every string masked; dict
    keys unchanged unless `keys`; the input is never mutated. `label` and `found`: see `mask`."""

    def go(o):
        if isinstance(o, str):
            return mask(o, types, label, found)
        if isinstance(o, dict):
            return {(go(k) if keys else k): go(v) for k, v in o.items()}
        if isinstance(o, list):
            return [go(v) for v in o]
        if isinstance(o, tuple):
            return tuple(go(v) for v in o)
        return o

    return go(obj)


def active(config: dict | None = None) -> tuple[str, ...]:
    """The ID types to hide from cloud AI apps now: () when `privacy.hide_ids` is false, else
    `privacy.hide_id_types` (TYPES unless a list). A config that cannot be read is {} here
    (taint.config), so masking stays on."""
    if config is None:
        from keepfold.taint import config as read

        config = read()
    p = config.get("privacy") if isinstance(config, dict) else None
    p = p if isinstance(p, dict) else {}
    if p.get("hide_ids") is False:
        return ()
    t = p.get("hide_id_types")
    if not isinstance(t, list):
        return TYPES
    want = {str(x).strip().lower() for x in t}
    return tuple(x for x in TYPES if x in want)
