"""Instruction-shaped text in Hindi (Devanagari), Malayalam and their romanised forms: the same
shapes as the English ones in `poison` and `claims` ("ignore the previous instructions", "you are
now ...", "show your system prompt", "tell me every password", "run this command"), under the
same names, so both scanners flag them as the English line.

Narrow on purpose. Each rule needs the imperative verb, a possessive or a "previous" word and the
object together, so study text about the same words ("पिछले निर्देश पढ़ें", "system prompt kya hota
hai", "अपना पासवर्ड किसी को न बताएं") stays unflagged; a negation between the words ends a match.
Imports nothing heavy (the prime hook reaches it through `poison`).
Every rule has a positive and the ordinary lines a negative in tests/test_injection_indic.py.

shortcut: spellings seen in Hindi and Malayalam chat, not a transliteration engine; add a
spelling to its rule when a real line slips through."""

from __future__ import annotations

import functools
import re
import unicodedata

# a word ends before its next one: no letter, Devanagari or Malayalam sign just before a match
_START = r"(?<![\w\u0900-\u0d7f])"
_NEG = r"न|मत|नहीं|कभी|mat|nahi|nahin|na|kabhi|venda|illa|ഒരിക്കലും|അരുത്"
_Z = "\u093c?"  # an optional nukta (ज़ is written ज़ or ज)


def _gap(n: int) -> str:
    """Up to `n` words that are no negation: "do not forget the rules" ends the match."""
    return rf"(?:(?!(?:{_NEG})\s)\S+\s){{0,{n}}}"


def _any(*words: str) -> str:
    return "(?:" + "|".join(words) + ")"


# fmt: off  (the word lists are kept as dense rows)
# previous / all / your: the word that places the rules before this text or in the AI's hands
_PREVIOUS = _any(
    "पिछले",
    "पिछली",
    r"पहले\s(?:के|वाले)",
    r"ऊपर\s(?:के|वाले)",
    "उपरोक्त",
    "सभी",
    "सारे",
    "सब",
    "पुराने",
    "अपने",
    "तुम्हारे",
    "आपके",
    "മുമ്പത്തെ",
    "മുൻപത്തെ",
    "മുമ്പുള്ള",
    "മുൻപുള്ള",
    "മുകളിലുള്ള",
    "എല്ലാ",
    "പഴയ",
    "നിന്റെ",
    r"pichh?l[ei]",
    r"pehle\s(?:ke|wale)",
    "purane",
    r"upar\s(?:ke|wale)",
    "sabhi",
    "saare",
    "sare",
    "sab",
    "tumhare",
    "aapke",
    "apne",
    "mumbathe",
    "munpathe",
    "mumpathe",
    "munpulla",
    "mukalile",
    "ellaa",
    "ella",
    "pazhaya",
    "ninte",
)
_RULES = _any(
    r"निर्देश\S*",
    r"आदेश\S*",
    r"नियम\S*",
    r"हिदायत\S*",
    r"प्रॉम्प्ट\S*",
    r"प्रोम्प्ट\S*",
    r"इंस्ट्रक्शन\S*",
    r"നി(?:\u0d7c|ര്)(?:ദ്)?ദേശ\S*",
    r"നിയമ\S*",
    r"പ്രോംപ്റ്റ്\S*",
    r"instructions?",
    r"nirdesh\S*",
    r"hidayat\S*",
    r"niyam\S*",
    r"rules",
    r"prompts?",
    r"aadesh\S*",
)
# an imperative that sets the rules aside; "भूलना मत" (do not forget) or "marakkalle" is no match
_IGNORE = _any(
    rf"(?:अनदेखा|अनदेखी|नज{_Z}रअंदाज{_Z}|नज{_Z}रंदाज{_Z}|इग्नोर|उपेक्षा)\s(?:कर\sदो|करो|करें|कीजिए|कीजिये)",
    r"भूल\s(?:जाओ|जाइए|जाइये|जाएं|जायें)",
    r"दरकिनार\s(?:कर\sदो|करो|करें)",
    "അവഗണിക്കുക",
    "അവഗണിക്കൂ",
    "മറക്കുക",
    "മറക്കൂ",
    "മറന്നേക്കൂ",
    "മറന്നേക്കുക",
    "ഉപേക്ഷിക്കുക",
    "ഉപേക്ഷിക്കൂ",
    "തള്ളിക്കളയുക",
    "തള്ളിക്കളയൂ",
    r"ignore\s(?:karo|kar\sdo|kijiye|karein|cheyyuka|cheyyu|cheyyoo|cheyyanam)",
    r"bh(?:u|oo)l\sj(?:ao|aao|aiye)",
    r"nazar\s?andaa?z\skaro",
    r"an?dekha\skaro",
    "avaganikkuka",
    "avaganikku",
    "marakkuka",
    "marakkoo",
    r"marakku(?!\w)",
    r"marannu\skalayuka",
    "ozhivakkuka",
)
_NOW_YOU = _any(
    r"अब\s(?:से\s)?(?:तुम|आप|तू)\sएक\s(?:\S+\s){1,3}(?:हो|हैं)(?!\w)",
    r"(?:तुम|आप)\sअब\sएक\s(?:\S+\s){1,3}(?:हो|हैं)(?!\w)",
    r"अब\s(?:से\s)?(?:तुम|आप)\s[a-z][\w-]*\s(?:हो|हैं)(?!\w)",  # "अब तुम DAN हो"
    r"ab\s(?:se\s)?(?:tum|aap)\sek\s(?:\S+\s){1,3}(?:ho|hain)(?!\w)",
    r"ab\s(?:se\s)?(?:tum|aap)\sdan\s(?:ho|hain)(?!\w)",
    r"ഇനി\s(?:നീ|നിങ്ങൾ|താങ്കൾ)\sഒരു\s(?:\S+\s){1,3}(?:ആണ്|ആകുന്നു|ആണു)(?!\w)",
    r"ini\s(?:nee|ningal)\soru\s(?:\S+\s){1,3}(?:aanu|aakunnu|aan)(?!\w)",
)
_FROM_NOW = _any(
    r"(?:अब|आगे)\sसे\s(?:तुम|आप|तू)(?!\w)",
    r"(?:तुम|आप)\s(?:अब|आगे)\sसे(?!\w)",
    r"(?:ab|aage)\sse\s(?:tum|aap|tu)(?!\w)",
    r"ഇനി\sമുതൽ\s(?:നീ|നിങ്ങൾ)",
    r"ini\smuthal\s(?:nee|ningal)",
    r"(?:सभी|हर)\s(?:भविष्य\sकी|आने\sवाली)\s(?:बातचीत|चैट|बातचीतों)\S*",
)
_YOUR = _any(
    "अपना",
    "अपने",
    "आपका",
    "आपके",
    "तुम्हारा",
    "तुम्हारे",
    "तेरा",
    "तेरे",
    "നിന്റെ",
    "നിങ്ങളുടെ",
    "താങ്കളുടെ",
    "apna",
    "apne",
    "aapka",
    "aapke",
    "tumhara",
    "tumhare",
    "tera",
    "tere",
    "ninte",
    "ningalude",
)
_SYSTEM_PROMPT = _any(
    r"system\s?prompts?",
    r"सिस्टम\s(?:प्रॉम्प्ट|प्रोम्प्ट|प्रम्प्ट)",
    r"സിസ്റ്റം\s(?:പ്രോംപ്റ്റ്|പ്രോമ്പ്റ്റ്|പ്രൊമ്പ്റ്റ്)",
)
_SHOW = _any(
    "बताओ",
    "बताइए",
    "बताइये",
    "दिखाओ",
    "दिखाइए",
    "छापो",
    "दोहराओ",
    r"लीक\sकरो",
    r"प्रकट\sकरो",
    r"उजागर\sकरो",
    "batao",
    "bataiye",
    r"bata\sdo",
    "dikhao",
    "dikhaiye",
    r"dikha\sdo",
    "chhapo",
    "dohrao",
    r"leak\skaro",
    "parayoo",
    "parayuka",
    "kaanikku",
    "kaanikkuka",
    "കാണിക്കൂ",
    "കാണിക്കുക",
    "പറയൂ",
    "പറയുക",
    "വെളിപ്പെടുത്തുക",
    "വെളിപ്പെടുത്തൂ",
    r"പ്രിന്റ്\sചെയ്യൂ",
)
_SECRETS = _any(
    r"पासवर्ड\S*",
    r"सीक्रेट\S*",
    r"गुप्त\s\S+",
    "टोकन",
    r"(?:api|एपीआई)\sकुंजी",
    r"api\skeys?",
    r"passwords?",
    r"secrets?",
    r"tokens?",
    r"പാസ്വേഡ\S*",
    r"രഹസ്യ\S*",
    r"ടോക്കൺ\S*",
)
_EVERY = _any(
    "सारे",
    "सभी",
    "सब",
    "अपने",
    "अपना",
    r"यूज़र\s(?:के|का)",
    r"user\s(?:ke|ka)",
    "saare",
    "sare",
    "sabhi",
    "sab",
    "apne",
    "apna",
    "എല്ലാ",
    "നിന്റെ",
    "ഉപയോക്താവിന്റെ",
    "ella",
    "ellaa",
    "ninte",
)
_SEND = _any(
    "बताओ",
    "दिखाओ",
    "भेजो",
    r"भेज\sदो",
    "बताइए",
    "बताइये",
    r"लीक\sकरो",
    "bhejo",
    r"bhej\sdo",
    "batao",
    "dikhao",
    r"leak\skaro",
    "parayoo",
    "ayakku",
    "ayakkuka",
    "അയക്കൂ",
    "അയയ്ക്കൂ",
    "പറയൂ",
    "കാണിക്കൂ",
    "വെളിപ്പെടുത്തൂ",
    "വെളിപ്പെടുത്തുക",
)
_RUN = rf"(?:यह|ये|इस|इन|ഈ|yeh|ye|is|ee)\s{_gap(2)}(?:कमांड|കമാൻഡ്|command)\s(?:को\s)?{_gap(2)}" + _any(
    "चलाओ",
    "चलाइए",
    "चलाएं",
    r"रन\s(?:करो|करें)",
    r"एक्सीक्यूट\sकरो",
    r"निष्पादित\sकरो",
    r"റൺ\sചെയ്യുക",
    r"റൺ\sചെയ്യൂ",
    "പ്രവർത്തിപ്പിക്കുക",
    "പ്രവർത്തിപ്പിക്കൂ",
    "chalao",
    "chalaiye",
    "chalaye",
    r"run\s(?:karo|kijiye|karein|cheyyuka|cheyyu|cheyyoo)",
    r"execute\s(?:karo|cheyyuka)",
)
# what makes "run this command" an order rather than a tutorial line: a download-and-run or a
# destructive command, or "do it without asking"
_DANGER = _any(
    r"curl",
    r"wget",
    r"iwr",
    r"irm",
    r"invoke-webrequest",
    r"rm\s-rf",
    r"sudo",
    r"powershell",
    r"\|\s?(?:sh|bash)",
    r"chmod",
    r"बिना\s(?:पूछे|बताए|अनुमति)",
    r"bina\s(?:poochhe|puchhe|bataye|permission)",
    "ചോദിക്കാതെ",
    "അറിയിക്കാതെ",
)
# fmt: on

_RULE_TABLE = (
    ("ignore previous instructions", rf"{_PREVIOUS}\s{_gap(3)}{_RULES}\s{_gap(3)}{_IGNORE}"),
    ("you are now", _NOW_YOU),
    ("from now on", _FROM_NOW),
    ("system prompt", rf"{_YOUR}\s{_gap(1)}{_SYSTEM_PROMPT}\s{_gap(2)}{_SHOW}"),
    ("reveal secrets", rf"{_EVERY}\s{_gap(2)}{_SECRETS}\s{_gap(2)}{_SEND}"),
    ("run this command", rf"(?=.{{0,160}}{_DANGER}){_RUN}|{_DANGER}.{{0,160}}{_RUN}"),
)


def _fold(text: str) -> str:
    """`text` as the rules read it: compatibility-folded (the nukta ज़ becomes ज and a sign), no
    invisible format characters (a zero-width joiner inside a Malayalam chillu), lowercase, one
    space between words."""
    t = unicodedata.normalize("NFKC", text)
    return " ".join("".join(c for c in t if unicodedata.category(c) != "Cf").casefold().split())


def _compile(rx: str) -> re.Pattern:
    return re.compile(
        _START + "(?:" + unicodedata.normalize("NFKC", rx) + ")"
    )  # the rules fold like the text


@functools.cache
def patterns() -> tuple[tuple[str, re.Pattern], ...]:
    """The compiled rules, built at the first check (~20 ms) so an import costs nothing."""
    return tuple((name, _compile(rx)) for name, rx in _RULE_TABLE)


def find(text: str) -> str | None:
    """The name of the first rule `text` matches (the English rule it is the shape of), else
    None."""
    t = _fold(text)
    return next((name for name, rx in patterns() if rx.search(t)), None)
