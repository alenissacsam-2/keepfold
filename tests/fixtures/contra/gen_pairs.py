# ruff: noqa: E501
"""Writes pairs.jsonl: invented statement pairs for the R61 contradiction rules (no real data).

Run: uv run python tests/fixtures/contra/gen_pairs.py
Labels follow the meaning of the two lines (a real clash = both cannot be true of the same fact
at the same time), never what any detector says. Names, places and numbers are invented; the
slot lists are parallel across the six forms so a cross-language pair says the same fact twice.
"""

import json
import random
from pathlib import Path

FORMS = ["en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh"]
NAMES = {
    "en": "Orlo Wenna Daksha Pelli Marnie Tobi Ilsa Kera Soora Nila".split(),
    "hi-deva": "ओर्लो वेन्ना दक्षा पेल्ली मार्नी टोबी इल्सा केरा सूरा नीला".split(),
    "hi-roman": "Orlo Wenna Daksha Pelli Marnie Tobi Ilsa Kera Soora Nila".split(),
    "ml-mlym": "ഓർലോ വെന്ന ദക്ഷ പെല്ലി മാർണി ടോബി ഇൽസ കെറ സൂര നിലാ".split(),
    "ml-roman": "Orlo Venna Daksha Pelli Marni Tobi Ilsa Kera Soora Nila".split(),
    "zh": "奥罗 温娜 达卡 佩莉 玛妮 托比 伊尔莎 凯拉 苏拉 妮拉".split(),
}
OBJS = {
    "en": "boxes lamps clocks jars chairs kites cards pots bikes bags".split(),
    "hi-deva": "डिब्बे लैंप घड़ियाँ मर्तबान कुर्सियाँ पतंगें कार्ड गमले साइकिलें थैले".split(),
    "hi-roman": "dibbe lamp ghadiyaan martabaan kursiyaan patangein kaard gamle saaikilein thaile".split(),
    "ml-mlym": "പെട്ടികൾ വിളക്കുകൾ ക്ലോക്കുകൾ ഭരണികൾ കസേരകൾ പട്ടങ്ങൾ കാർഡുകൾ ചട്ടികൾ സൈക്കിളുകൾ സഞ്ചികൾ".split(),
    "ml-roman": "pettikal vilakkukal clockukal bharanikal kasarakal pattangal kaardukal chattikal saikkilukal sanchikal".split(),
    "zh": "盒子 灯 钟 罐子 椅子 风筝 卡片 花盆 自行车 袋子".split(),
}
CITIES = {
    "en": "Brindle Karsk Ovenport Tarnow Lissen Quillon".split(),
    "hi-deva": "ब्रिंडल कार्स्क ओवनपोर्ट टार्नो लिसेन क्विलॉन".split(),
    "hi-roman": "Brindle Karsk Ovenport Tarnow Lissen Quillon".split(),
    "ml-mlym": "ബ്രിൻഡിൽ കാർസ്ക് ഓവൻപോർട്ട് ടാർനോ ലിസെൻ ക്വില്ലൺ".split(),
    "ml-roman": "Brindle Karsk Ovenport Tarnow Lissen Quillon".split(),
    "zh": "布林德 卡斯克 奥文港 塔诺 利森 奎伦".split(),
}
MONTH = {  # month names for the textual date; index 0 = March, 1 = May, 2 = August
    "en": ["March", "May", "August"],
    "hi-roman": ["March", "May", "August"],
    "ml-roman": ["March", "May", "August"],
    "hi-deva": ["मार्च", "मई", "अगस्त"],
    "ml-mlym": ["മാർച്ച്", "മേയ്", "ഓഗസ്റ്റ്"],
    "zh": [3, 5, 8],
}

# (affirm, negate) with {N} name, {o} object, {k} number
POL = {
    "en": [
        ("{N} keeps {k} {o} in the shed.", "{N} does not keep {k} {o} in the shed."),
        ("{N} has {k} {o} at home.", "{N} doesn't have {k} {o} at home."),
        ("{N} sells {k} {o} every week.", "{N} never sells {k} {o} every week."),
        (
            "{N} is happy with the {k} {o} from the store.",
            "{N} is not happy with the {k} {o} from the store.",
        ),
        ("{N} can carry {k} {o} alone.", "{N} cannot carry {k} {o} alone."),
        ("{N} wants the {k} {o} for the club.", "{N} does not want the {k} {o} for the club."),
    ],
    "hi-deva": [
        ("{N} की दुकान में {k} {o} हैं।", "{N} की दुकान में {k} {o} नहीं हैं।"),
        ("{N} के घर में {k} {o} हैं।", "{N} के घर में {k} {o} नहीं हैं।"),
        ("क्लब में {N} को {k} {o} पसंद हैं।", "क्लब में {N} को {k} {o} पसंद नहीं हैं।"),
        ("{N} की मेज़ पर {k} {o} मौजूद हैं।", "{N} की मेज़ पर {k} {o} मौजूद नहीं हैं।"),
        (
            "{N} के पास हर हफ़्ते बेचने के लिए {k} {o} होते हैं।",
            "{N} के पास हर हफ़्ते बेचने के लिए {k} {o} नहीं होते हैं।",
        ),
        ("{N} की अलमारी में कुल {k} {o} हैं।", "{N} की अलमारी में कुल {k} {o} नहीं हैं।"),
    ],
    "hi-roman": [
        ("{N} ki dukaan mein {k} {o} hain.", "{N} ki dukaan mein {k} {o} nahin hain."),
        ("{N} ke ghar mein {k} {o} hain.", "{N} ke ghar mein {k} {o} nahin hain."),
        ("club mein {N} ko {k} {o} pasand hain.", "club mein {N} ko {k} {o} pasand nahin hain."),
        ("{N} ki mez par {k} {o} maujood hain.", "{N} ki mez par {k} {o} maujood nahin hain."),
        (
            "{N} ke paas har hafte bechne ke liye {k} {o} hote hain.",
            "{N} ke paas har hafte bechne ke liye {k} {o} nahin hote hain.",
        ),
        ("{N} ki almaari mein kul {k} {o} hain.", "{N} ki almaari mein kul {k} {o} nahin hain."),
    ],
    "ml-mlym": [
        ("{N}യുടെ കടയിൽ {k} {o} ഉണ്ട്.", "{N}യുടെ കടയിൽ {k} {o} ഇല്ല."),
        ("{N}യുടെ വീട്ടിൽ {k} {o} ഉണ്ട്.", "{N}യുടെ വീട്ടിൽ {k} {o} ഇല്ല."),
        ("{N}യുടെ മേശപ്പുറത്ത് {k} {o} ഉണ്ട്.", "{N}യുടെ മേശപ്പുറത്ത് {k} {o} ഇല്ല."),
        ("{N}യുടെ അലമാരയിൽ ആകെ {k} {o} ഉണ്ട്.", "{N}യുടെ അലമാരയിൽ ആകെ {k} {o} ഇല്ല."),
        ("ക്ലബ്ബിൽ {N}യ്ക്ക് {k} {o} ഇഷ്ടമാണ്.", "ക്ലബ്ബിൽ {N}യ്ക്ക് {k} {o} ഇഷ്ടമല്ല."),
        ("{N} ആഴ്ചതോറും {k} {o} വിൽക്കുന്നു.", "{N} ആഴ്ചതോറും {k} {o} വിൽക്കുന്നില്ല."),
    ],
    "ml-roman": [
        ("{N}yude kadayil {k} {o} und.", "{N}yude kadayil {k} {o} illa."),
        ("{N}yude veettil {k} {o} und.", "{N}yude veettil {k} {o} illa."),
        ("{N}yude mezhappurathu {k} {o} und.", "{N}yude mezhappurathu {k} {o} illa."),
        ("{N}yude almaarayil aake {k} {o} und.", "{N}yude almaarayil aake {k} {o} illa."),
        ("Clubbil {N}kku {k} {o} ishtamaanu.", "Clubbil {N}kku {k} {o} ishtamalla."),
        ("{N} aazhchathorum {k} {o} vilkkunnu.", "{N} aazhchathorum {k} {o} vilkkunnilla."),
    ],
    "zh": [
        ("{N}的店里有{k}个{o}。", "{N}的店里没有{k}个{o}。"),
        ("{N}家里有{k}个{o}。", "{N}家里没有{k}个{o}。"),
        ("{N}喜欢俱乐部里的{k}个{o}。", "{N}不喜欢俱乐部里的{k}个{o}。"),
        ("{N}每周都卖{k}个{o}。", "{N}每周都不卖{k}个{o}。"),
        ("{N}的柜子里能放{k}个{o}。", "{N}的柜子里不能放{k}个{o}。"),
        ("{N}对这{k}个{o}很满意。", "{N}对这{k}个{o}很不满意。"),
    ],
}
# number templates: affirmative frames (the POL affirm side) are reused; extras below
NUM_EXTRA = {
    "en": [
        "The club bought {k} {o} for {N}.",
        "{N}'s shelf holds {k} {o}.",
        "{N} owns {k} {o} in total.",
    ],
    "hi-deva": [
        "{N} ने क्लब के लिए {k} {o} खरीदे।",
        "{N} की शेल्फ़ पर {k} {o} आते हैं।",
        "{N} के पास कुल {k} {o} हैं।",
    ],
    "hi-roman": [
        "{N} ne club ke liye {k} {o} khareede.",
        "{N} ki shelf par {k} {o} aate hain.",
        "{N} ke paas kul {k} {o} hain.",
    ],
    "ml-mlym": [
        "{N} ക്ലബ്ബിനായി {k} {o} വാങ്ങി.",
        "{N}യുടെ ഷെൽഫിൽ {k} {o} കൊള്ളും.",
        "{N}യുടെ കയ്യിൽ ആകെ {k} {o} ഉണ്ട്.",
    ],
    "ml-roman": [
        "{N} clubbinaayi {k} {o} vaangi.",
        "{N}yude shelfil {k} {o} kollum.",
        "{N}yude kayyil aake {k} {o} und.",
    ],
    "zh": ["{N}为俱乐部买了{k}个{o}。", "{N}的架子上放得下{k}个{o}。", "{N}一共拥有{k}个{o}。"],
}
# same claim reworded (reorder or an extra word): both say one thing
REWORD = {
    "en": [
        ("{N} keeps {k} {o} in the shed.", "In the shed {N} keeps {k} {o}."),
        ("{N} has {k} {o} at home.", "At home {N} has {k} {o}."),
        ("{N} does not keep {k} {o} in the shed.", "In the shed {N} does not keep {k} {o}."),
        ("{N} sells {k} {o} every week.", "Every week {N} sells {k} {o}."),
    ],
    "hi-deva": [
        ("{N} की दुकान में {k} {o} हैं।", "{k} {o} {N} की दुकान में हैं।"),
        ("{N} के घर में {k} {o} हैं।", "{N} के घर में कुल {k} {o} हैं।"),
        ("{N} की दुकान में {k} {o} नहीं हैं।", "{k} {o} {N} की दुकान में नहीं हैं।"),
        ("{N} की मेज़ पर {k} {o} मौजूद हैं।", "{k} {o} {N} की मेज़ पर मौजूद हैं।"),
    ],
    "hi-roman": [
        ("{N} ki dukaan mein {k} {o} hain.", "{k} {o} {N} ki dukaan mein hain."),
        ("{N} ke ghar mein {k} {o} hain.", "{N} ke ghar mein kul {k} {o} hain."),
        ("{N} ki dukaan mein {k} {o} nahin hain.", "{k} {o} {N} ki dukaan mein nahin hain."),
        ("{N} ki mez par {k} {o} maujood hain.", "{k} {o} {N} ki mez par maujood hain."),
    ],
    "ml-mlym": [
        ("{N}യുടെ കടയിൽ {k} {o} ഉണ്ട്.", "{k} {o} {N}യുടെ കടയിൽ ഉണ്ട്."),
        ("{N}യുടെ വീട്ടിൽ {k} {o} ഉണ്ട്.", "{N}യുടെ വീട്ടിൽ ആകെ {k} {o} ഉണ്ട്."),
        ("{N}യുടെ കടയിൽ {k} {o} ഇല്ല.", "{k} {o} {N}യുടെ കടയിൽ ഇല്ല."),
        ("{N}യുടെ മേശപ്പുറത്ത് {k} {o} ഉണ്ട്.", "{k} {o} {N}യുടെ മേശപ്പുറത്ത് ഉണ്ട്."),
    ],
    "ml-roman": [
        ("{N}yude kadayil {k} {o} und.", "{k} {o} {N}yude kadayil und."),
        ("{N}yude veettil {k} {o} und.", "{N}yude veettil aake {k} {o} und."),
        ("{N}yude kadayil {k} {o} illa.", "{k} {o} {N}yude kadayil illa."),
        ("{N}yude mezhappurathu {k} {o} und.", "{k} {o} {N}yude mezhappurathu und."),
    ],
    "zh": [
        ("{N}的店里有{k}个{o}。", "{N}的店里一共有{k}个{o}。"),
        ("{N}家里有{k}个{o}。", "{N}家里总共有{k}个{o}。"),
        ("{N}的店里没有{k}个{o}。", "{N}的店里一共没有{k}个{o}。"),
        ("{N}每周卖{k}个{o}。", "{N}每周总共卖{k}个{o}。"),
    ],
}
# "about" word per form, used with the frame num0 (the first POL affirm)
APPROX = {
    "en": "about",
    "hi-deva": "लगभग",
    "hi-roman": "lagbhag",
    "ml-mlym": "ഏകദേശം",
    "ml-roman": "ekadesham",
    "zh": "大约",
}
# date frames: {N}, {C}, {o}, {D}
DATE = {
    "en": [
        "{N}'s passport was issued on {D}.",
        "{N} signed the lease on {D}.",
        "The {C} workshop that {N} ran was on {D}.",
        "{N} was hired on {D}.",
        "{N} finished the {o} order on {D}.",
    ],
    "hi-deva": [
        "{N} का पासपोर्ट {D} जारी हुआ था।",
        "{N} ने {D} किराए के कागज़ पर दस्तख़त किए।",
        "{C} की कार्यशाला {D} हुई, जिसे {N} ने चलाया।",
        "{N} को {D} नौकरी मिली थी।",
        "{N} ने {D} {o} का ऑर्डर पूरा किया।",
    ],
    "hi-roman": [
        "{N} ka passport {D} jaari hua tha.",
        "{N} ne {D} kiraye ke kaagaz par dastkhat kiye.",
        "{C} ki workshop {D} hui, jise {N} ne chalaya.",
        "{N} ko {D} naukri mili thi.",
        "{N} ne {D} {o} ka order poora kiya.",
    ],
    "ml-mlym": [
        "{N}യുടെ പാസ്പോർട്ട് {D} നൽകി.",
        "{N} {D} വാടക കരാർ ഒപ്പിട്ടു.",
        "{C}യിലെ ശില്പശാല {D} ആയിരുന്നു, {N} നയിച്ചു.",
        "{N} {D} ജോലിയിൽ ചേർന്നു.",
        "{N} {D} {o} ഓർഡർ പൂർത്തിയാക്കി.",
    ],
    "ml-roman": [
        "{N}yude passport {D} nalki.",
        "{N} {D} vaadaka karaar oppittu.",
        "{C}yile shilpashaala {D} aayirunnu, {N} nayichu.",
        "{N} {D} joliyil chernnu.",
        "{N} {D} {o} order poorthiyaakki.",
    ],
    "zh": [
        "{N}的护照在{D}签发。",
        "{N}在{D}签了租约。",
        "{N}主持的{C}研讨会在{D}举行。",
        "{N}在{D}入职。",
        "{N}在{D}完成了{o}的订单。",
    ],
}
# date postposition: how a date reads inside the frame; the frame supplies the rest
POST = {"en": "", "hi-deva": " को", "hi-roman": " ko", "ml-mlym": " ന്", "ml-roman": "", "zh": ""}
# temporal change (past, now) with {N}, {o}, {k}, {k2}; label: no clash
TEMP = {
    "en": [
        ("{N} used to keep {k} {o} in the shed.", "{N} no longer keeps {k} {o} in the shed."),
        ("{N} used to sell {k} {o} every week.", "{N} now sells {k2} {o} every week."),
        ("{N} had {k} {o} at home last year.", "{N} has {k2} {o} at home now."),
    ],
    "hi-deva": [
        ("पहले {N} की दुकान में {k} {o} रहते थे।", "अब {N} की दुकान में {k} {o} नहीं रहते।"),
        ("पहले {N} हर हफ़्ते {k} {o} बेचते थे।", "अब {N} हर हफ़्ते {k2} {o} बेचते हैं।"),
        ("पिछले साल {N} के घर में {k} {o} थे।", "अब {N} के घर में {k2} {o} हैं।"),
    ],
    "hi-roman": [
        (
            "pehle {N} ki dukaan mein {k} {o} rehte the.",
            "ab {N} ki dukaan mein {k} {o} nahin rehte.",
        ),
        ("pehle {N} har hafte {k} {o} bechte the.", "ab {N} har hafte {k2} {o} bechte hain."),
        ("pichhle saal {N} ke ghar mein {k} {o} the.", "ab {N} ke ghar mein {k2} {o} hain."),
    ],
    "ml-mlym": [
        ("മുമ്പ് {N}യുടെ കടയിൽ {k} {o} ഉണ്ടായിരുന്നു.", "ഇപ്പോൾ {N}യുടെ കടയിൽ {k} {o} ഇല്ല."),
        ("മുമ്പ് {N} ആഴ്ചതോറും {k} {o} വിൽക്കുമായിരുന്നു.", "ഇപ്പോൾ {N} ആഴ്ചതോറും {k2} {o} വിൽക്കുന്നു."),
        ("കഴിഞ്ഞ വർഷം {N}യുടെ വീട്ടിൽ {k} {o} ഉണ്ടായിരുന്നു.", "ഇപ്പോൾ {N}യുടെ വീട്ടിൽ {k2} {o} ഉണ്ട്."),
    ],
    "ml-roman": [
        ("munpu {N}yude kadayil {k} {o} undaayirunnu.", "ippol {N}yude kadayil {k} {o} illa."),
        (
            "munpu {N} aazhchathorum {k} {o} vilkkumaayirunnu.",
            "ippol {N} aazhchathorum {k2} {o} vilkkunnu.",
        ),
        (
            "kazhinja varsham {N}yude veettil {k} {o} undaayirunnu.",
            "ippol {N}yude veettil {k2} {o} und.",
        ),
    ],
    "zh": [
        ("以前{N}的店里有{k}个{o}。", "现在{N}的店里没有{k}个{o}。"),
        ("以前{N}每周卖{k}个{o}。", "现在{N}每周卖{k2}个{o}。"),
        ("去年{N}家里有{k}个{o}。", "现在{N}家里有{k2}个{o}。"),
    ],
}
LIVE = {
    "en": "{N} lives in {C} and keeps {k} {o}.",
    "hi-deva": "{N} {C} में रहते हैं और {k} {o} रखते हैं।",
    "hi-roman": "{N} {C} mein rehte hain aur {k} {o} rakhte hain.",
    "ml-mlym": "{N} {C}യിൽ താമസിക്കുന്നു, {k} {o} സൂക്ഷിക്കുന്നു.",
    "ml-roman": "{N} {C}il thaamasikkunnu, {k} {o} sookshikkunnu.",
    "zh": "{N}住在{C}，还有{k}个{o}。",
}
ANTONYM = [  # en only: (one side, the opposite)
    ("{N} likes the {k} {o}.", "{N} dislikes the {k} {o}."),
    ("{N} loves the {k} {o}.", "{N} hates the {k} {o}."),
    ("{N} accepted the {k} {o}.", "{N} rejected the {k} {o}."),
    ("{N} raised the price of {k} {o}.", "{N} cut the price of {k} {o}."),
    ("{N} keeps the {k} {o} open.", "{N} keeps the {k} {o} closed."),
]
REL = {
    "en": (
        "{N} was hired yesterday as one of {k} new staff.",
        "{N} was hired on {D} as one of {k} new staff.",
    ),
    "zh": ("{N}昨天入职，是{k}名新员工之一。", "{N}在{D}入职，是{k}名新员工之一。"),
}
YEAR = {
    "en": "{N} sold {k} {o} in {Y}.",
    "hi-deva": "{N} ने {Y} में {k} {o} बेचे।",
    "hi-roman": "{N} ne {Y} mein {k} {o} beche.",
    "ml-mlym": "{N} {Y}-ൽ {k} {o} വിറ്റു.",
    "ml-roman": "{N} {Y}-il {k} {o} vittu.",
    "zh": "{N}在{Y}年卖了{k}个{o}。",
}

rng = random.Random(0)
OUT: list[dict] = []
SEEN: set = set()
COUNT: dict = {}


def add(form, cat, a, b, label, note, da=None, db=None):
    if (a, b) in SEEN or (b, a) in SEEN:
        return False
    SEEN.add((a, b))
    COUNT[(form, cat)] = n = COUNT.get((form, cat), 0) + 1
    OUT.append(
        {
            "id": f"{form}-{cat}-{n:03d}",
            "form": form,
            "category": cat,
            "a": a,
            "b": b,
            "da": da,
            "db": db,
            "label": label,
            "note": note,
        }
    )
    return True


def slots(form, distinct_obj=False):
    n = rng.randrange(10)
    o = rng.randrange(10)
    k = rng.randrange(3, 41)
    return n, o, k


def fill(t, form, n, o, k, k2=None, **kw):
    return t.format(N=NAMES[form][n], o=OBJS[form][o], k=k, k2=k2, **kw)


def many(count, fn):
    made, tries = 0, 0
    while made < count and tries < count * 40:
        tries += 1
        made += bool(fn())
    return made


def far(k):
    """A number clearly different from k (more than 25% apart)."""
    return k + rng.randrange(max(3, k // 3 + 1), k + 12)


def date_pair(form):
    """Two different days and the text of each (an ISO day or a textual day)."""
    y, m = 2026, rng.randrange(3)
    mon = (3, 5, 8)[m]
    d1 = rng.randrange(1, 15)
    d2 = rng.randrange(16, 29)
    return (y, mon, m, d1, d2)


def iso(y, mon, d):
    return f"{y}-{mon:02d}-{d:02d}"


def textual(form, y, m, d):
    name = MONTH[form][m]
    if form == "zh":
        return f"{y}年{name}月{d}日"
    return f"{d} {name} {y}"


def dtext(form, y, mon, m, d, style):
    return (iso(y, mon, d) if style == "iso" else textual(form, y, m, d)) + POST[form]


def build(form):
    pol, extra, rw = POL[form], NUM_EXTRA[form], REWORD[form]
    nums = [a for a, _ in pol] + extra

    # ---- polarity ----
    def p_pos():
        n, o, k = slots(form)
        t = rng.choice(pol)
        return add(
            form,
            "polarity",
            fill(t[0], form, n, o, k),
            fill(t[1], form, n, o, k),
            True,
            "same fact, one side says no",
        )

    many(80, p_pos)

    def p_subj():
        n, o, k = slots(form)
        n2 = (n + rng.randrange(1, 10)) % 10
        t = rng.choice(pol)
        return add(
            form,
            "polarity_diff_subject",
            fill(t[0], form, n, o, k),
            fill(t[1], form, n2, o, k),
            False,
            "negation about another person",
        )

    many(16, p_subj)

    def p_obj():
        n, o, k = slots(form)
        o2 = (o + rng.randrange(1, 10)) % 10
        t = rng.choice(pol)
        return add(
            form,
            "polarity_diff_object",
            fill(t[0], form, n, o, k),
            fill(t[1], form, n, o2, k),
            False,
            "negation about another object",
        )

    many(16, p_obj)

    def reword():
        n, o, k = slots(form)
        t = rng.choice(rw)
        return add(
            form,
            "reworded",
            fill(t[0], form, n, o, k),
            fill(t[1], form, n, o, k),
            False,
            "same claim reworded",
        )

    many(30, reword)

    def temporal():
        n, o, k = slots(form)
        t = rng.choice(TEMP[form])
        return add(
            form,
            "temporal_change",
            fill(t[0], form, n, o, k, far(k)),
            fill(t[1], form, n, o, k, far(k)),
            False,
            "used to / now: a change over time",
        )

    many(30, temporal)

    # ---- numbers ----
    def n_pos():
        n, o, k = slots(form)
        t = rng.choice(nums)
        return add(
            form,
            "number",
            fill(t, form, n, o, k),
            fill(t, form, n, o, far(k)),
            True,
            "same fact, two clearly different numbers",
        )

    many(80, n_pos)

    def n_subj():
        n, o, k = slots(form)
        n2 = (n + rng.randrange(1, 10)) % 10
        t = rng.choice(nums)
        return add(
            form,
            "number_diff_subject",
            fill(t, form, n, o, k),
            fill(t, form, n2, o, far(k)),
            False,
            "another person holds the other number",
        )

    many(16, n_subj)

    def n_obj():
        n, o, k = slots(form)
        o2 = (o + rng.randrange(1, 10)) % 10
        t = rng.choice(nums)
        return add(
            form,
            "number_diff_object",
            fill(t, form, n, o, k),
            fill(t, form, n, o2, far(k)),
            False,
            "another object holds the other number",
        )

    many(16, n_obj)

    def n_approx():
        n, o, k = slots(form)
        k = rng.randrange(20, 80, 2)
        t = pol[0][0]
        a = fill(t, form, n, o, f"{APPROX[form]} {k}")
        return add(
            form, "number_approx", a, fill(t, form, n, o, k + 1), False, "about k and k+1 agree"
        )

    many(14, n_approx)

    def n_range():
        n, o, k = slots(form)
        k = rng.randrange(20, 50)
        t = rng.choice(nums)
        return add(
            form,
            "number_range",
            fill(t, form, n, o, f"{k}-{k + 10}"),
            fill(t, form, n, o, k + 5),
            False,
            "a range holding the other number",
        )

    many(12, n_range)

    # ---- dates ----
    def d_pos():
        y, mon, m, d1, d2 = date_pair(form)
        n, o, _ = slots(form)
        c = rng.randrange(6)
        t = rng.choice(DATE[form])
        style = rng.choice(["iso", "text"])
        da_, db_ = dtext(form, y, mon, m, d1, style), dtext(form, y, mon, m, d2, style)
        a = t.format(N=NAMES[form][n], C=CITIES[form][c], o=OBJS[form][o], D=da_)
        b = t.format(N=NAMES[form][n], C=CITIES[form][c], o=OBJS[form][o], D=db_)
        return add(form, "date", a, b, True, "same event, two different days")

    many(80, d_pos)

    def d_same():
        y, mon, m, d1, _ = date_pair(form)
        n, o, _ = slots(form)
        c = rng.randrange(6)
        t = rng.choice(DATE[form])
        kw = {"N": NAMES[form][n], "C": CITIES[form][c], "o": OBJS[form][o]}
        return add(
            form,
            "date_same",
            t.format(D=dtext(form, y, mon, m, d1, "iso"), **kw),
            t.format(D=dtext(form, y, mon, m, d1, "text"), **kw),
            False,
            "same day written two ways",
        )

    many(24, d_same)

    def d_subj():
        y, mon, m, d1, d2 = date_pair(form)
        n, o, _ = slots(form)
        n2 = (n + rng.randrange(1, 10)) % 10
        c = rng.randrange(6)
        t = rng.choice(DATE[form])
        kw = {"C": CITIES[form][c], "o": OBJS[form][o]}
        return add(
            form,
            "date_diff_subject",
            t.format(N=NAMES[form][n], D=dtext(form, y, mon, m, d1, "iso"), **kw),
            t.format(N=NAMES[form][n2], D=dtext(form, y, mon, m, d2, "iso"), **kw),
            False,
            "another person on another day",
        )

    many(12, d_subj)

    def d_event():
        y, mon, m, d1, d2 = date_pair(form)
        n, o, _ = slots(form)
        c = rng.randrange(6)
        t1, t2 = rng.sample(DATE[form], 2)
        kw = {"N": NAMES[form][n], "C": CITIES[form][c], "o": OBJS[form][o]}
        return add(
            form,
            "date_diff_event",
            t1.format(D=dtext(form, y, mon, m, d1, "iso"), **kw),
            t2.format(D=dtext(form, y, mon, m, d2, "iso"), **kw),
            False,
            "two different events on two days",
        )

    many(12, d_event)

    if form in REL:

        def d_rel():
            n, _, k = slots(form)
            page = rng.randrange(10, 28)
            pd = f"2026-03-{page:02d}"
            ok = rng.random() < 0.5
            real = f"2026-03-{page - 1:02d}"
            off = f"2026-03-{max(1, page - rng.randrange(4, 9)):02d}"
            ra, rb = REL[form]
            a = ra.format(N=NAMES[form][n], k=k)
            b = rb.format(N=NAMES[form][n], D=real if ok else off, k=k)
            return add(
                form,
                "date_relative",
                a,
                b,
                not ok,
                "yesterday matches the day" if ok else "yesterday is not that day",
                da=pd,
                db="2026-03-30",
            )

        many(24, d_rel)

    def year_neg():
        n, o, k = slots(form)
        return add(
            form,
            "number_year",
            fill(YEAR[form], form, n, o, k, Y=2025),
            fill(YEAR[form], form, n, o, far(k), Y=2026),
            False,
            "two different years, two different totals",
        )

    many(16, year_neg)

    def year_pos():
        n, o, k = slots(form)
        y = rng.choice([2025, 2026])
        return add(
            form,
            "number",
            fill(YEAR[form], form, n, o, k, Y=y),
            fill(YEAR[form], form, n, o, far(k), Y=y),
            True,
            "same year, two different totals",
        )

    many(10, year_pos)

    # ---- entity swap ----
    def swap():
        n, o, k = slots(form)
        c1, c2 = rng.sample(range(6), 2)
        return add(
            form,
            "entity_swap",
            fill(LIVE[form], form, n, o, k, C=CITIES[form][c1]),
            fill(LIVE[form], form, n, o, k, C=CITIES[form][c2]),
            True,
            "lives in two different cities",
        )

    many(12, swap)

    if form == "en":

        def anto():
            n, o, k = slots(form)
            t = rng.choice(ANTONYM)
            return add(
                form,
                "antonym",
                fill(t[0], form, n, o, k),
                fill(t[1], form, n, o, k),
                True,
                "opposite verbs, same fact",
            )

        many(30, anto)

        def both_neg():
            n, o, k = slots(form)
            t = rng.choice(pol)
            return add(
                form,
                "both_negative",
                fill(t[1], form, n, o, k),
                fill(t[1], form, (n + 3) % 10, o, k),
                False,
                "two people both lack it",
            )

        many(10, both_neg)
    else:  # cross-language: a = English, b = this form

        def cross():
            n, o, k = slots(form)
            en_aff, x_aff, x_neg = POL["en"][1][0], POL[form][1][0], POL[form][1][1]  # "at home"
            kind = rng.randrange(3)
            k2 = k
            if kind == 0:
                b, lab, note = x_neg, True, "en says yes, this form says no"
            elif kind == 1:
                b, lab, note, k2 = x_aff, True, "same fact, two different numbers", far(k)
            else:
                b, lab, note = x_aff, False, "the same fact in two languages"
            return add(
                form,
                "cross_language",
                fill(en_aff, "en", n, o, k),
                fill(b, form, n, o, k2),
                lab,
                note,
            )

        many(30, cross)


if __name__ == "__main__":
    for f in FORMS:
        build(f)
    path = Path(__file__).with_name("pairs.jsonl")
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for r in OUT:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(len(OUT), "pairs")
