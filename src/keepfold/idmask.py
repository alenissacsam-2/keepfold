"""ID numbers hidden from cloud AI apps. Aadhaar, PAN, passport and card numbers in text that
goes to Claude, ChatGPT, Gemini and the other cloud apps (MCP tool results, the prompt hook,
rules files, context packs) are replaced with a short note. The vault keeps the full text, and
the app's Chat, `keepfold ask` and `keepfold mcp --private` (local models) never mask.

The switch is `privacy.hide_ids` in ~/.keepfold/config.yaml (on unless false) and
`privacy.hide_id_types` (default all of TYPES); `active` reads them."""

from __future__ import annotations

import re

TYPES = ("aadhaar", "pan", "passport", "card")

# a number starts after no letter, digit or "+" (a phone's country code), not after "digit and
# one separator" (the middle of a longer grouped run) and not after a UUID's "xxxx-"
_L = r"(?<![0-9A-Za-z+])(?<![0-9][ -])(?<![0-9A-Fa-f]{4}-)"
_R = r"(?![0-9A-Za-z])(?![ -][0-9])"  # and ends before none of those
_AADHAAR = re.compile(_L + r"[2-9][0-9]{3}(?:[0-9]{8}|([ -])[0-9]{4}\1[0-9]{4})" + _R)
_CARD = re.compile(_L + r"(?:[0-9]{13,19}"
                   r"|[0-9]{4}([ -])[0-9]{4}(?:\1[0-9]{4}){1,2}(?:\1[0-9]{1,3})?"
                   r"|[0-9]{4}([ -])[0-9]{6}\2[0-9]{4,5})" + _R)
_PAN = re.compile(r"(?<![0-9A-Za-z])[A-Z]{3}[ABCFGHJLPT][A-Z][0-9]{4}[A-Z](?![0-9A-Za-z])")
_PASSPORT = re.compile(r"(?<![0-9A-Za-z])[A-PR-WYa-pr-wy][1-9][0-9]{5}[1-9](?![0-9A-Za-z])")
# Malayalam's chillu ർ is typed as one letter or as ര + virama (+ ZWJ, removed before the check)
PASSPORT_WORDS = ("passport", "पासपोर्ट", "പാസ്പോർട്ട്", "പാസ്പോര്ട്ട്")
PASSPORT_NEAR = 40

# Verhoeff: the multiplication and permutation tables (UIDAI's Aadhaar check digit)
_D = ("0123456789", "1234067895", "2340178956", "3401289567", "4012395678", "5987604321",
      "6598710432", "7659821043", "8765932104", "9876543210")
_P = ("0123456789", "1576283094", "5803796142", "8916043527", "9453126870", "4286573901",
      "2793806415", "7046913258")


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


def _aadhaar(m: re.Match) -> str:
    d = re.sub(r"[^0-9]", "", m.group(0))
    return f"[Aadhaar ending {d[-4:]}, hidden from cloud apps]" if verhoeff(d) else m.group(0)


# A card needs a real issuer prefix: a Luhn-valid UTC time stamp (19xx/20xx...) is never hidden.
# Visa 4; MC 51-55, 2221-2720; Amex/Diners/JCB 30, 34-38; Discover/RuPay/UnionPay/Maestro 50, 56-69;
# RuPay 81, 82
_ISSUER = re.compile(r"4|5[0-6]|3[0145678]|6|8[12]"
                     r"|2(?:22[1-9]|2[3-9][0-9]|[3-6][0-9]{2}|7[01][0-9]|720)")


def _card(m: re.Match) -> str:
    d = re.sub(r"[^0-9]", "", m.group(0))
    return (f"[card ending {d[-4:]}, hidden from cloud apps]"
            if 13 <= len(d) <= 19 and _ISSUER.match(d) and luhn(d) else m.group(0))


def _passport(text: str):
    def sub(m: re.Match) -> str:
        near = text[max(0, m.start() - PASSPORT_NEAR):m.start()].casefold()
        near = near.replace("‌", "").replace("‍", "")
        hit = any(w in near for w in PASSPORT_WORDS)
        return "[passport number hidden from cloud apps]" if hit else m.group(0)
    return sub


def mask(text: str, types=TYPES) -> str:
    """`text` with each ID number of `types` replaced by a note. No input is changed."""
    if not types or not isinstance(text, str) or sum(map(str.isdigit, text)) < 4:
        return text  # a PAN has 4 digits, every other ID more
    if "aadhaar" in types:
        text = _AADHAAR.sub(_aadhaar, text)
    if "card" in types:
        text = _CARD.sub(_card, text)
    if "pan" in types:
        text = _PAN.sub("[PAN hidden from cloud apps]", text)
    if "passport" in types:
        text = _PASSPORT.sub(_passport(text), text)
    return text


def mask_obj(obj, types=TYPES):
    """A copy of `obj` (dicts, lists, tuples, strings inside) with every string masked; dict
    keys unchanged; the input is never mutated."""
    if isinstance(obj, str):
        return mask(obj, types)
    if isinstance(obj, dict):
        return {k: mask_obj(v, types) for k, v in obj.items()}
    if isinstance(obj, list):
        return [mask_obj(v, types) for v in obj]
    if isinstance(obj, tuple):
        return tuple(mask_obj(v, types) for v in obj)
    return obj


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
