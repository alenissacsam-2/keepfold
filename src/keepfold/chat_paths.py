"""The grammar of Chat's study-path questions: "what did I start to learn recently?", "what am I
studying these days?", "what are my subjects?", "when did I start History?", "how am I doing in
History?", in English and in romanised or scripted Hindi and Malayalam.

`parse` reads the question's own words only, no vault: every word of it is a signal word (start,
learn, now, recently, a noun such as "subjects") or filler ("what", "did", "I", "maine"). A word
left over is a topic, and a topic means another answer ("what did I learn about graphs?" is the
passages'), except the one that names a path in a "when" or "how am I doing" question, which
`chat_study` checks against the learner's paths. Callers: `chat_study.kind` and `answer`."""

from __future__ import annotations

import re
from dataclasses import dataclass

from keepfold.textnorm import WORD_RE, normalize_for_search

RECENT_DAYS = 30  # "recently", "lately" and "these days" mean the last 30 days


@dataclass(frozen=True)
class PathAsk:
    """What a study-path question asks. `mode`: started (paths begun in the window), current (the
    paths being studied now), all (every path), when (when one path began) or doing (how one path
    is going); `subject` names that one path. `recent`: a word asked for the last RECENT_DAYS
    days. `concepts`: it named topics, not subjects ("what topics did I study lately?"), so
    the concepts studied are the answer."""

    mode: str
    recent: bool = False
    subject: str = ""
    concepts: bool = False


def _words(text: str) -> frozenset[str]:
    return frozenset(normalize_for_search(w) for w in text.split())


_START = _words(
    "start started starting starts begin began begun beginning begins "
    "shuru shuruat thudangi thudangiyath thudangiyathu thudangan thudangiyathe "
    "शुरू शुरु शुरुआत തുടങ്ങി തുടങ്ങിയത് തുടങ്ങിയതു തുടങ്ങാൻ തുടങ്ങിയ"
)
# what was studied or learnt ("what did I study?", "kya padha"), what is ("learning", "padh raha")
_STUDY = _words("study studied padha padhi पढ़ा पढ़ी padichu padichath padichathu പഠിച്ചു പഠിച്ചത്")
_LEARN = _words(
    "learn learned learnt seekha sikha सीखा सीखी "
    "seekhna seekhne sikhna padhna padhne सीखना सीखने पढ़ना पढ़ने padikkan padikkuka "
    "പഠിക്കാൻ പഠിക്കുക"
)
_ONGOING = _words(
    "learning studying seekh padh padhai सीखना पढ़ पढ़ाई padikkunnu padikkunnath padikkunnathu "
    "പഠിക്കുന്നു പഠിക്കുന്നത്"
)
_NOW = _words("now currently nowadays ippol ippo ippozhum abhi aajkal आजकल अभी ഇപ്പോൾ ഇപ്പോഴും")
_RECENT = _words(
    "recently lately newly new ee aduthu eeyide ഈയിടെ അടുത്തിടെ "
    "pichhle pichle पिछले पिछली"  # "pichhle dino": the last days; "pichhle hafte" is a date
)
# "these days", "of late", "haal hi mein", "इन दिनों": joined into one word before the words are read
_PHRASES = {
    "these days": "nowadays",
    "right now": "now",
    "at the moment": "now",
    "of late": "recently",
    "in recent days": "recently",
    "haal hi mein": "recently",
    "haal hi me": "recently",
    "pichhle dino": "recently",
    "pichle dino": "recently",
    "ee aduthu": "recently",
    "ee adutha kalath": "recently",
    "इन दिनों": "nowadays",
    "हाल ही में": "recently",
    "पिछले दिनों": "recently",
    "ഈ അടുത്ത്": "recently",
}
_PHRASE = re.compile(
    "|".join(
        rf"(?<!\S){re.escape(normalize_for_search(p))}(?!\S)"
        for p in sorted(_PHRASES, key=len, reverse=True)
    )
)
_PHRASE_WORD = {normalize_for_search(p): w for p, w in _PHRASES.items()}
# subjects and paths, and (`_CONCEPT_NOUN`) the topics a question may name instead
_PATH_NOUN = _words("subject subjects course courses path paths विषय कोर्स കോഴ്സ് വിഷയങ്ങൾ വിഷയം")
_CONCEPT_NOUN = _words("topic topics concept concepts skill skills lesson lessons")
_WHEN = _words("when kab eppol eppozha epol कब എപ്പോൾ")
_FILL = _words(
    # English
    "what which who am are is was were do does did have has had been i me my mine to the a an "
    "of in on at for and or please tell show give list so far ever just things thing stuff "
    "that it this these those there s all "
    # Hindi, romanised and in script
    "maine mainne main mai mere mera meri mujhe humne hamne hum kya kaun kaunse kaunsi kaunsa "
    "hain hai hoon ho tha thi the kiya kiye kie kar kara diya raha rahi rahe ka ki ke ko se mein "
    "me par aur ya bhi tak kitne "
    "मैंने मैं मेरे मेरा मेरी मुझे हमने क्या कौन कौनसे कौनसी हैं है हूँ हूं था थी थे किया किये "
    "किए कर रहा रही रहे का की के को से में पर और या भी तक कितने "
    # Malayalam, romanised and in script
    "njan njaan nan ente enikku enthu enthaanu enthanu entha enthokke ethokke ethu ethanu aanu "
    "aan und unde "
    "ഞാൻ എന്റെ എനിക്ക് എന്ത് എന്താണ് എന്തൊക്കെ ഏതൊക്കെ ഏത് ഏതാണ് ആണ് ഉണ്ട് ഉണ്ടോ"
)
_SIGNAL = (
    _START
    | _STUDY
    | _LEARN
    | _ONGOING
    | _NOW
    | _RECENT
    | _PATH_NOUN
    | _CONCEPT_NOUN
    | _WHEN
    | _FILL
)
# "how am I doing in History?", "how is my Politics going?": the path is the group "x"
_DOING = re.compile(
    r"(?:how am i (?:doing|progressing) (?:in|with|on|at) (?:my )?(?P<x>.+)"
    r"|how is (?:my )?(?P<y>.+?) (?:going|coming along|progressing)"
    r"|how far am i (?:in|with|on) (?:my )?(?P<z>.+)"
    r"|(?:my )?progress (?:in|with|on) (?:my )?(?P<w>.+))"
)
# the general progress question ("how am I doing with my studies?") is chat_study's `progress`
_GENERAL = frozenset({"studies", "studying", "learning", "prep", "preparation", "study", "it"})


def _read(rest: str) -> list[str]:
    """The words of `rest`, a "these days" or "haal hi mein" as one word."""
    s = re.sub(r"\b(how|what)['’]s\b", r"\1 is", rest.lower())
    s = normalize_for_search(s)
    s = " ".join(WORD_RE.findall(s))
    return _PHRASE.sub(lambda m: _PHRASE_WORD[m[0]], s).split()


def _doing(words: list[str]) -> str:
    """The path "how am I doing in X?" names, else ""."""
    m = _DOING.fullmatch(" ".join(words))
    x = next((g for g in m.groups() if g), "") if m else ""
    subject = " ".join(w for w in x.split() if w not in _PATH_NOUN)
    return "" if subject in _GENERAL else subject


def parse(rest: str, *, dated: bool = False) -> PathAsk | None:
    """The study-path question `rest` is, or None. `rest`: the question with its date phrase cut
    out; `dated`: it had one ("what did I begin studying last week?" asks the paths begun then)."""
    words = _read(rest)
    if not words:
        return None
    if subject := _doing(words):
        return PathAsk("doing", subject=subject)
    have = set(words)
    if left := [w for w in words if w not in _SIGNAL]:
        return _when(have, left)
    return _listing(have, dated)


def _when(have: set[str], left: list[str]) -> PathAsk | None:
    """ "When did I start History?": the words left over beside the signal words are the path."""
    asks_when = bool(have & _WHEN) and bool(have & (_START | _STUDY | _LEARN | _ONGOING))
    return PathAsk("when", subject=" ".join(left)) if asks_when else None


def _listing(have: set[str], dated: bool) -> PathAsk | None:
    """A question of signal words only: which paths were started, are going, or exist."""
    recent = bool(have & (_RECENT | _NOW))
    learns = bool(have & (_STUDY | _LEARN | _ONGOING))
    if have & _START:
        return PathAsk("started" if recent or dated else "current", recent)
    if learns and have & _NOW:  # "what am I studying these days?"
        return PathAsk("current", recent)
    if have & (_STUDY | _LEARN) and (recent or dated):  # "what did I learn lately?"
        return PathAsk("started", recent, concepts=bool(have & (_STUDY | _CONCEPT_NOUN)))
    if have & _ONGOING:
        return PathAsk("current", recent)
    return PathAsk("all") if have & _PATH_NOUN else None
