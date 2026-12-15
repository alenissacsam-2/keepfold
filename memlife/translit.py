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


def _units(text: str, T: dict) -> list:
    """Split text into items: str (literal) or list [consonant, vowel, suffix].

    vowel None means the inherent a, "" means no vowel (virama)."""
    out: list = []
    i = 0
    while i < len(text):
        ch = text[i]
        i += 1
        if ch in T["C"]:
            u = [T["C"][ch], None, ""]
            if T["NUK"] and i < len(text) and text[i] == T["NUK"]:
                u[0] = T["NUKTA"].get(ch, u[0])
                i += 1
            if i < len(text):
                if text[i] == T["VIR"]:
                    u[1] = ""
                    i += 1
                elif text[i] in T["M"]:
                    u[1] = T["M"][text[i]]
                    i += 1
            if (
                ch == "റ"
                and not T["schwa"]
                and out
                and isinstance(out[-1], list)
                and out[-1][0] == "n"
                and out[-1][1] == ""
            ):
                u[0] = "t"  # ന്റ is read nt
            out.append(u)
        elif ch in T["V"]:
            out.append(["", T["V"][ch], ""])
        elif ch in T["ANUS"] or ch == T["VISARGA"]:
            add = (
                "m" if not T["schwa"] and ch in T["ANUS"] else ("h" if ch == T["VISARGA"] else "n")
            )
            if out and isinstance(out[-1], list):
                u = out[-1]
                if ch in T["ANUS"] and T["schwa"] and u[1] == "e":
                    u[2] = "in"
                elif ch in T["ANUS"] and T["schwa"] and u[1] == "ee":
                    u[1], u[2] = "i", "n"
                else:
                    u[2] += add
            else:
                out.append(add)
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


def _schwa(out: list) -> None:
    """Hindi schwa deletion, right to left, per run of units."""
    k = 0
    while k < len(out):
        if not isinstance(out[k], list):
            k += 1
            continue
        j = k
        while j < len(out) and isinstance(out[j], list):
            j += 1
        run = out[k:j]
        for idx in range(len(run) - 1, -1, -1):
            u = run[idx]
            if u[1] is not None or u[2] or not u[0] or len(run) == 1:
                continue
            if idx == len(run) - 1:
                u[1] = ""
            elif idx >= 1 and run[idx - 1][1] != "" and run[idx + 1][1] != "":
                u[1] = ""
        k = j


def _render(out: list) -> str:
    s = []
    for u in out:
        if isinstance(u, list):
            vowel = "a" if u[1] is None else u[1]
            s.append(u[0] + vowel + u[2])
        else:
            s.append(u)
    return "".join(s)


def _convert(text: str, T: dict) -> str:
    out = _units(text, T)
    if T["schwa"]:
        _schwa(out)
    else:
        _word_end_u(out)
    return _render(out)


_PLACEHOLDER = re.compile(r"(\{[^{}]*\})")


def _protect(fn):
    def run(text: str) -> str:
        return "".join(p if p.startswith("{") else fn(p) for p in _PLACEHOLDER.split(text))

    return run


hindi = _protect(lambda s: _convert(s, _HI))
malayalam = _protect(lambda s: _convert(s, _ML))
