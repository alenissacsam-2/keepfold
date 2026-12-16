"""Script to Latin transliteration for the romanised forms (hi-roman, ml-roman).

Deterministic table lookups only. Applied to template text, never to slot values (those
carry explicit roman spellings). The output is typed-style Hindi and Malayalam, machine-made.
"""

import re

# --- Devanagari -------------------------------------------------------------------
_HI_C = dict(
    zip(
        "कखगघङचछजझञटठडढणतथदधनपफबभमयरलवशषसह",
        "k kh g gh ng ch chh j jh ny t th d dh n t th d dh n p ph b bh m y r l v sh sh s h".split(),
        strict=True,
    )
)
_HI_NUKTA = {"ड": "r", "ढ": "rh", "फ": "f", "ज": "z", "क": "q", "ख": "kh", "ग": "g"}
_HI_V = dict(zip("अआइईउऊऋएऐओऔऑ", "a aa i ee u oo ri e ai o au o".split(), strict=True))
_HI_M = dict(zip("ािीुूृेैोौॉ", "a i ee u oo ri e ai o au o".split(), strict=True))
_HI = {
    "C": _HI_C,
    "NUKTA": _HI_NUKTA,
    "V": _HI_V,
    "M": _HI_M,
    "VIR": "्",
    "NUK": "़",
    "ANUS": "ंँ",
    "VISARGA": "ः",
    "PUNCT": {"।": ".", "॥": "."},
    "schwa": True,
}

# --- Malayalam --------------------------------------------------------------------
_ML_C = dict(
    zip(
        "കഖഗഘങചഛജഝഞടഠഡഢണതഥദധനപഫബഭമയരലവശഷസഹളഴറ",
        (
            "k kh g gh ng ch chh j jh nj t th d dh n th th d dh n p ph b bh m y r l v sh sh s h "
            "l zh r"
        ).split(),
        strict=True,
    )
)
_ML_V = dict(zip("അആഇഈഉഊഋഎഏഐഒഓഔ", "a aa i ee u oo ru e e ai o o au".split(), strict=True))
_ML_M = dict(zip("ാിീുൂൃെേൈൊോൗ", "aa i ee u oo ru e e ai o o au".split(), strict=True))
_ML_CHILLU = {"ൻ": "n", "ർ": "r", "ൽ": "l", "ൾ": "l", "ൺ": "n", "ൿ": "k"}
_ML = {
    "C": _ML_C,
    "NUKTA": {},
    "V": _ML_V,
    "M": _ML_M,
    "VIR": "്",
    "NUK": "",
    "ANUS": "ം",
    "VISARGA": "ഃ",
    "PUNCT": {},
    "schwa": False,
    "CHILLU": _ML_CHILLU,
}


def _consonant(text: str, i: int, ch: str, T: dict, out: list) -> int:
    """Append the unit for consonant `ch`, with its nukta and vowel sign; return the next index."""
    unit = [T["C"][ch], None, ""]
    if T["NUK"] and i < len(text) and text[i] == T["NUK"]:
        unit[0] = T["NUKTA"].get(ch, unit[0])
        i += 1
    if i < len(text):
        if text[i] == T["VIR"]:
            unit[1] = ""
            i += 1
        elif text[i] in T["M"]:
            unit[1] = T["M"][text[i]]
            i += 1
    previous = out[-1] if out else None
    after_dead_n = isinstance(previous, list) and previous[0] == "n" and previous[1] == ""
    if ch == "റ" and not T["schwa"] and after_dead_n:
        unit[0] = "t"  # ന്റ is read nt
    out.append(unit)
    return i


def _nasal_or_visarga(ch: str, T: dict, out: list) -> None:
    """Add anusvara or visarga to the unit before it, or keep it as a literal at a run start."""
    is_anusvara = ch in T["ANUS"]
    add = "h" if ch == T["VISARGA"] else "n"
    if not T["schwa"] and is_anusvara:
        add = "m"
    if not (out and isinstance(out[-1], list)):
        out.append(add)
        return
    unit = out[-1]
    if is_anusvara and T["schwa"] and unit[1] == "e":
        unit[2] = "in"
    elif is_anusvara and T["schwa"] and unit[1] == "ee":
        unit[1], unit[2] = "i", "n"
    else:
        unit[2] += add


def _units(text: str, T: dict) -> list:
    """Split text into items: str (literal) or list [consonant, vowel, suffix].

    vowel None means the inherent a, "" means no vowel (virama)."""
    out: list = []
    i = 0
    while i < len(text):
        ch = text[i]
        i += 1
        if ch in T["C"]:
            i = _consonant(text, i, ch, T, out)
        elif ch in T["V"]:
            out.append(["", T["V"][ch], ""])
        elif ch in T["ANUS"] or ch == T["VISARGA"]:
            _nasal_or_visarga(ch, T, out)
        elif ch in T.get("CHILLU", {}):
            out.append(["", T["CHILLU"][ch], ""])
        elif ch in T["PUNCT"]:
            out.append(T["PUNCT"][ch])
        else:
            out.append(ch)
    return out


def _word_end_u(out: list) -> None:
    """Malayalam: a consonant with a trailing virama at a word end is read with a final u."""
    for k, u in enumerate(out):
        if isinstance(u, list) and u[1] == "" and u[0]:
            nxt = out[k + 1] if k + 1 < len(out) else None
            if not (isinstance(nxt, list) and nxt[0]):
                u[1] = "u"


def _between_vowelled(run: list, idx: int) -> bool:
    """True when both neighbours of run[idx] keep a vowel (so its own schwa goes)."""
    return idx >= 1 and run[idx - 1][1] != "" and run[idx + 1][1] != ""


def _delete_schwas(run: list) -> None:
    """Hindi schwa deletion inside one run of units, right to left."""
    for idx in range(len(run) - 1, -1, -1):
        unit = run[idx]
        if unit[1] is not None or unit[2] or not unit[0] or len(run) == 1:
            continue
        if idx == len(run) - 1 or _between_vowelled(run, idx):
            unit[1] = ""


def _schwa(out: list) -> None:
    """Hindi schwa deletion, per run of units."""
    k = 0
    while k < len(out):
        if not isinstance(out[k], list):
            k += 1
            continue
        j = k
        while j < len(out) and isinstance(out[j], list):
            j += 1
        _delete_schwas(out[k:j])
        k = j


def _render(out: list) -> str:
    """Join the units into the Latin text."""
    parts = []
    for unit in out:
        if isinstance(unit, list):
            vowel = "a" if unit[1] is None else unit[1]
            parts.append(unit[0] + vowel + unit[2])
        else:
            parts.append(unit)
    return "".join(parts)


def _convert(text: str, T: dict) -> str:
    """Transliterate one placeholder-free piece of text with table T."""
    out = _units(text, T)
    if T["schwa"]:
        _schwa(out)
    else:
        _word_end_u(out)
    return _render(out)


_PLACEHOLDER = re.compile(r"(\{[^{}]*\})")


def _protect(fn):
    """Wrap a converter so `{placeholders}` pass through unchanged."""

    def run(text: str) -> str:
        return "".join(p if p.startswith("{") else fn(p) for p in _PLACEHOLDER.split(text))

    return run


hindi = _protect(lambda s: _convert(s, _HI))
malayalam = _protect(lambda s: _convert(s, _ML))
