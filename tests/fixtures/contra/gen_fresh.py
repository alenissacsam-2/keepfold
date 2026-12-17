# ruff: noqa: E501
"""Writes fresh.jsonl: the held-out pairs for the R61 F1 contradiction-rule fixes (no real data).

Run: uv run python tests/fixtures/contra/gen_fresh.py
A second, independent generator: new names, objects, places, topics and NEW sentence frames
(different shapes and word order from gen_pairs.py), same six forms and same categories, plus
more year-beside-count hard negatives. Labels follow the meaning of the two lines (a real clash =
both cannot be true of the same fact at the same time), never what any detector says. Everything
is invented. fresh.jsonl is read once, by `scripts/bench_contra.py --split fresh`, after the rule
fixes; its sha256 is FRESH_SHA256 there. Do not open the rows.
"""

import json
import random
from pathlib import Path

FORMS = ["en", "hi-deva", "hi-roman", "ml-mlym", "ml-roman", "zh"]
NAMES = {
    "en": "Bram Veda Joss Tamsin Odile Perrin Hollis Ketu Yara Dunya".split(),
    "hi-deva": "ब्रैम वेदा जॉस टैमसिन ओडिल पेरिन हॉलिस केतु यारा दुन्या".split(),
    "hi-roman": "Bram Veda Joss Tamsin Odile Perrin Hollis Ketu Yara Dunya".split(),
    "ml-mlym": "ബ്രാം വേദ ജോസ് ടാംസിൻ ഓഡിൽ പെറിൻ ഹോളിസ് കേതു യാര ദുന്യ".split(),
    "ml-roman": "Bram Veda Joss Tamsin Odile Perrin Hollis Ketu Yara Dunya".split(),
    "zh": "布拉姆 维达 乔斯 塔姆辛 奥迪尔 佩林 霍利斯 凯图 雅拉 敦雅".split(),
}
OBJS = {
    "en": "mugs rakes ladders lanterns baskets scarves hammers trays notebooks helmets".split(),
    "hi-deva": "मग फावड़े सीढ़ियाँ लालटेनें टोकरियाँ स्कार्फ़ हथौड़े ट्रे कॉपियाँ हेलमेट".split(),
    "hi-roman": "mug phaavde seedhiyaan laalten tokriyaan scarf hathode tray kopiyaan helmet".split(),
    "ml-mlym": "മഗ്ഗുകൾ കൈക്കോട്ടുകൾ ഏണികൾ റാന്തലുകൾ കുട്ടകൾ സ്കാർഫുകൾ ചുറ്റികകൾ ട്രേകൾ നോട്ടുബുക്കുകൾ ഹെൽമറ്റുകൾ".split(),
    "ml-roman": "maggukal kaikkottukal enikal raanthalukal kuttakal scarfukal chuttikakal traykal notebookukal helmettukal".split(),
    "zh": "杯子 耙子 梯子 灯笼 篮子 围巾 锤子 托盘 笔记本 头盔".split(),
}
CITIES = {
    "en": "Halvard Ostrow Pemberly Dunsmoor Cresswick Tolliver".split(),
    "hi-deva": "हैल्वर्ड ओस्ट्रो पेम्बर्ली डन्समूर क्रेसविक टॉलिवर".split(),
    "hi-roman": "Halvard Ostrow Pemberly Dunsmoor Cresswick Tolliver".split(),
    "ml-mlym": "ഹാൽവാർഡ് ഓസ്ട്രോ പെംബർലി ഡൺസ്മൂർ ക്രെസ്വിക് ടോളിവർ".split(),
    "ml-roman": "Halvard Ostrow Pemberly Dunsmoor Cresswick Tolliver".split(),
    "zh": "哈尔瓦德 奥斯特罗 彭伯利 邓斯穆尔 克雷斯威克 托利弗".split(),
}
MONTH = {  # month names for the textual date; index 0 = April, 1 = June, 2 = October
    "en": ["April", "June", "October"],
    "hi-roman": ["April", "June", "October"],
    "ml-roman": ["April", "June", "October"],
    "hi-deva": ["अप्रैल", "जून", "अक्टूबर"],
    "ml-mlym": ["ഏപ്രിൽ", "ജൂൺ", "ഒക്ടോബർ"],
    "zh": [4, 6, 10],
}
MON_NUM = (4, 6, 10)

# (affirm, negate) with {N} name, {o} object, {k} number
POL = {
    "en": [
        ("{N} stores {k} {o} in the garage.", "{N} does not store {k} {o} in the garage."),
        (
            "The library owns {k} {o} that {N} donated.",
            "The library doesn't own {k} {o} that {N} donated.",
        ),
        ("{N} was carrying {k} {o} at the market.", "{N} wasn't carrying {k} {o} at the market."),
        ("Those {k} {o} belong to {N}.", "Those {k} {o} do not belong to {N}."),
        ("{N} will bring {k} {o} to the fair.", "{N} won't bring {k} {o} to the fair."),
        ("{N} is selling {k} {o} online.", "{N} is not selling {k} {o} online."),
    ],
    "hi-deva": [
        ("{N} गैराज में {k} {o} रखते हैं।", "{N} गैराज में {k} {o} नहीं रखते हैं।"),
        ("पुस्तकालय के पास {N} के दिए हुए {k} {o} हैं।", "पुस्तकालय के पास {N} के दिए हुए {k} {o} नहीं हैं।"),
        ("{N} बाज़ार में {k} {o} उठाए हुए थे।", "{N} बाज़ार में {k} {o} उठाए हुए नहीं थे।"),
        ("वे {k} {o} {N} के हैं।", "वे {k} {o} {N} के नहीं हैं।"),
        ("{N} मेले में {k} {o} लाएँगे।", "{N} मेले में {k} {o} नहीं लाएँगे।"),
        ("{N} ऑनलाइन {k} {o} बेच रहे हैं।", "{N} ऑनलाइन {k} {o} नहीं बेच रहे हैं।"),
    ],
    "hi-roman": [
        ("{N} garage mein {k} {o} rakhte hain.", "{N} garage mein {k} {o} nahin rakhte hain."),
        (
            "pustakalay ke paas {N} ke diye hue {k} {o} hain.",
            "pustakalay ke paas {N} ke diye hue {k} {o} nahin hain.",
        ),
        (
            "{N} bazaar mein {k} {o} uthaye hue the.",
            "{N} bazaar mein {k} {o} uthaye hue nahin the.",
        ),
        ("ve {k} {o} {N} ke hain.", "ve {k} {o} {N} ke nahin hain."),
        ("{N} mele mein {k} {o} laayenge.", "{N} mele mein {k} {o} nahin laayenge."),
        ("{N} online {k} {o} bech rahe hain.", "{N} online {k} {o} nahin bech rahe hain."),
    ],
    "ml-mlym": [
        ("{N} ഗാരേജിൽ {k} {o} സൂക്ഷിക്കുന്നു.", "{N} ഗാരേജിൽ {k} {o} സൂക്ഷിക്കുന്നില്ല."),
        ("{N} സംഭാവന ചെയ്ത {k} {o} ലൈബ്രറിയിൽ ഉണ്ട്.", "{N} സംഭാവന ചെയ്ത {k} {o} ലൈബ്രറിയിൽ ഇല്ല."),
        ("{N} ചന്തയിൽ {k} {o} കൊണ്ടുപോയി.", "{N} ചന്തയിൽ {k} {o} കൊണ്ടുപോയില്ല."),
        ("ആ {k} {o} {N}ന്റേതാണ്.", "ആ {k} {o} {N}ന്റേതല്ല."),
        ("{N} മേളയ്ക്ക് {k} {o} കൊണ്ടുവരും.", "{N} മേളയ്ക്ക് {k} {o} കൊണ്ടുവരില്ല."),
        ("{N} ഓൺലൈനായി {k} {o} വിൽക്കുന്നുണ്ട്.", "{N} ഓൺലൈനായി {k} {o} വിൽക്കുന്നില്ല."),
    ],
    "ml-roman": [
        ("{N} garagil {k} {o} sookshikkunnu.", "{N} garagil {k} {o} sookshikkunnilla."),
        (
            "{N} sambhaavana cheytha {k} {o} libraryil und.",
            "{N} sambhaavana cheytha {k} {o} libraryil illa.",
        ),
        ("{N} chanthayil {k} {o} kondupoyi.", "{N} chanthayil {k} {o} kondupoyilla."),
        ("aa {k} {o} {N}ntethaanu.", "aa {k} {o} {N}ntethalla."),
        ("{N} melaykku {k} {o} konduvarum.", "{N} melaykku {k} {o} konduvarilla."),
        ("{N} onlineaayi {k} {o} vilkkunnund.", "{N} onlineaayi {k} {o} vilkkunnilla."),
    ],
    "zh": [
        ("{N}在车库里存放{k}个{o}。", "{N}在车库里不存放{k}个{o}。"),
        ("图书馆有{N}捐赠的{k}个{o}。", "图书馆没有{N}捐赠的{k}个{o}。"),
        ("{N}当时在市场上拿着{k}个{o}。", "{N}当时在市场上没拿{k}个{o}。"),
        ("那{k}个{o}是{N}的。", "那{k}个{o}不是{N}的。"),
        ("{N}会带{k}个{o}去集市。", "{N}不会带{k}个{o}去集市。"),
        ("{N}正在网上卖{k}个{o}。", "{N}没在网上卖{k}个{o}。"),
    ],
}
# number templates: the POL affirm side plus these
NUM_EXTRA = {
    "en": [
        "{N} counted {k} {o} in the loft.",
        "In the cellar, {N} found {k} {o}.",
        "The workshop gave {N} {k} {o}.",
    ],
    "hi-deva": [
        "{N} ने अटारी में {k} {o} गिने।",
        "तहखाने में {N} को {k} {o} मिले।",
        "कार्यशाला ने {N} को {k} {o} दिए।",
    ],
    "hi-roman": [
        "{N} ne attic mein {k} {o} gine.",
        "tehkhaane mein {N} ko {k} {o} mile.",
        "karyashala ne {N} ko {k} {o} diye.",
    ],
    "ml-mlym": [
        "{N} തട്ടിൻപുറത്ത് {k} {o} എണ്ണി.",
        "നിലവറയിൽ {N} {k} {o} കണ്ടെത്തി.",
        "ശില്പശാല {N}ന് {k} {o} നൽകി.",
    ],
    "ml-roman": [
        "{N} thattinpurathu {k} {o} enni.",
        "nilavarayil {N} {k} {o} kandetthi.",
        "shilpashaala {N}nu {k} {o} nalki.",
    ],
    "zh": ["{N}在阁楼里数了{k}个{o}。", "在地窖里，{N}找到了{k}个{o}。", "工坊给了{N}{k}个{o}。"],
}
# same claim reworded (reorder or an extra word): both say one thing
REWORD = {
    "en": [
        ("{N} stores {k} {o} in the garage.", "In the garage, {N} stores {k} {o}."),
        ("{N} was carrying {k} {o} at the market.", "At the market, {N} was carrying {k} {o}."),
        ("Those {k} {o} belong to {N}.", "Those {k} {o} are {N}'s."),
        ("{N} is not selling {k} {o} online.", "Online, {N} is not selling {k} {o}."),
    ],
    "hi-deva": [
        ("{N} गैराज में {k} {o} रखते हैं।", "गैराज में {N} {k} {o} रखते हैं।"),
        ("{N} बाज़ार में {k} {o} उठाए हुए थे।", "बाज़ार में {N} {k} {o} उठाए हुए थे।"),
        ("वे {k} {o} {N} के हैं।", "वे {k} {o} {N} के ही हैं।"),
        ("{N} ऑनलाइन {k} {o} नहीं बेच रहे हैं।", "ऑनलाइन {N} {k} {o} नहीं बेच रहे हैं।"),
    ],
    "hi-roman": [
        ("{N} garage mein {k} {o} rakhte hain.", "garage mein {N} {k} {o} rakhte hain."),
        ("{N} bazaar mein {k} {o} uthaye hue the.", "bazaar mein {N} {k} {o} uthaye hue the."),
        ("ve {k} {o} {N} ke hain.", "ve {k} {o} {N} ke hi hain."),
        ("{N} online {k} {o} nahin bech rahe hain.", "online {N} {k} {o} nahin bech rahe hain."),
    ],
    "ml-mlym": [
        ("{N} ഗാരേജിൽ {k} {o} സൂക്ഷിക്കുന്നു.", "ഗാരേജിൽ {N} {k} {o} സൂക്ഷിക്കുന്നു."),
        ("{N} ചന്തയിൽ {k} {o} കൊണ്ടുപോയി.", "ചന്തയിൽ {N} {k} {o} കൊണ്ടുപോയി."),
        ("ആ {k} {o} {N}ന്റേതാണ്.", "ആ {k} {o} {N}ന്റേത് തന്നെയാണ്."),
        ("{N} ഓൺലൈനായി {k} {o} വിൽക്കുന്നില്ല.", "ഓൺലൈനായി {N} {k} {o} വിൽക്കുന്നില്ല."),
    ],
    "ml-roman": [
        ("{N} garagil {k} {o} sookshikkunnu.", "garagil {N} {k} {o} sookshikkunnu."),
        ("{N} chanthayil {k} {o} kondupoyi.", "chanthayil {N} {k} {o} kondupoyi."),
        ("aa {k} {o} {N}ntethaanu.", "aa {k} {o} {N}ntethu thanneyaanu."),
        ("{N} onlineaayi {k} {o} vilkkunnilla.", "onlineaayi {N} {k} {o} vilkkunnilla."),
    ],
    "zh": [
        ("{N}在车库里存放{k}个{o}。", "在车库里，{N}存放{k}个{o}。"),
        ("{N}当时在市场上拿着{k}个{o}。", "在市场上，{N}当时拿着{k}个{o}。"),
        ("那{k}个{o}是{N}的。", "那{k}个{o}就是{N}的。"),
        ("{N}没在网上卖{k}个{o}。", "在网上，{N}没卖{k}个{o}。"),
    ],
}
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
        "{N} renewed the permit on {D}.",
        "On {D}, {N} visited {C}.",
        "The {C} fair opened to {N} on {D}.",
        "{N} collected the {o} on {D}.",
        "{N}'s exam took place on {D}.",
    ],
    "hi-deva": [
        "{N} ने {D} परमिट का नवीनीकरण कराया।",
        "{D} {N} {C} गए।",
        "{C} का मेला {N} के लिए {D} खुला।",
        "{N} ने {D} {o} ले लिए।",
        "{N} की परीक्षा {D} हुई।",
    ],
    "hi-roman": [
        "{N} ne {D} permit ka renewal karaya.",
        "{D} {N} {C} gaye.",
        "{C} ka mela {N} ke liye {D} khula.",
        "{N} ne {D} {o} le liye.",
        "{N} ki pariksha {D} hui.",
    ],
    "ml-mlym": [
        "{N} {D} പെർമിറ്റ് പുതുക്കി.",
        "{D} {N} {C} സന്ദർശിച്ചു.",
        "{C}യിലെ മേള {N}ന് വേണ്ടി {D} തുറന്നു.",
        "{N} {D} {o} ശേഖരിച്ചു.",
        "{N}യുടെ പരീക്ഷ {D} നടന്നു.",
    ],
    "ml-roman": [
        "{N} {D} permit pudukki.",
        "{D} {N} {C} sandarshichu.",
        "{C}yile mela {N}nu vendi {D} thurannu.",
        "{N} {D} {o} shekharichu.",
        "{N}yude pareeksha {D} nadannu.",
    ],
    "zh": [
        "{N}在{D}更新了许可证。",
        "{D}，{N}去了{C}。",
        "{C}的集市在{D}对{N}开放。",
        "{N}在{D}取走了{o}。",
        "{N}的考试在{D}举行。",
    ],
}
POST = {"en": "", "hi-deva": " को", "hi-roman": " ko", "ml-mlym": " ന്", "ml-roman": "", "zh": ""}
# temporal change (past, now) with {N}, {o}, {k}, {k2}; label: no clash
TEMP = {
    "en": [
        ("{N} used to store {k} {o} in the garage.", "{N} no longer stores {k} {o} in the garage."),
        ("{N} once owned {k} {o}.", "{N} now owns {k2} {o}."),
        ("Last winter the library held {k} {o}.", "Now the library holds {k2} {o}."),
    ],
    "hi-deva": [
        ("पहले {N} गैराज में {k} {o} रखते थे।", "अब {N} गैराज में {k} {o} नहीं रखते।"),
        ("{N} के पास कभी {k} {o} थे।", "अब {N} के पास {k2} {o} हैं।"),
        ("पिछली सर्दी में पुस्तकालय में {k} {o} थे।", "अब पुस्तकालय में {k2} {o} हैं।"),
    ],
    "hi-roman": [
        ("pehle {N} garage mein {k} {o} rakhte the.", "ab {N} garage mein {k} {o} nahin rakhte."),
        ("{N} ke paas kabhi {k} {o} the.", "ab {N} ke paas {k2} {o} hain."),
        ("pichhli sardi mein pustakalay mein {k} {o} the.", "ab pustakalay mein {k2} {o} hain."),
    ],
    "ml-mlym": [
        ("മുമ്പ് {N} ഗാരേജിൽ {k} {o} സൂക്ഷിച്ചിരുന്നു.", "ഇപ്പോൾ {N} ഗാരേജിൽ {k} {o} സൂക്ഷിക്കുന്നില്ല."),
        ("{N}ന് ഒരിക്കൽ {k} {o} ഉണ്ടായിരുന്നു.", "ഇപ്പോൾ {N}ന് {k2} {o} ഉണ്ട്."),
        ("കഴിഞ്ഞ ശീതകാലത്ത് ലൈബ്രറിയിൽ {k} {o} ഉണ്ടായിരുന്നു.", "ഇപ്പോൾ ലൈബ്രറിയിൽ {k2} {o} ഉണ്ട്."),
    ],
    "ml-roman": [
        (
            "munpu {N} garagil {k} {o} sookshichirunnu.",
            "ippol {N} garagil {k} {o} sookshikkunnilla.",
        ),
        ("{N}nu orikkal {k} {o} undaayirunnu.", "ippol {N}nu {k2} {o} und."),
        (
            "kazhinja sheethakaalathu libraryil {k} {o} undaayirunnu.",
            "ippol libraryil {k2} {o} und.",
        ),
    ],
    "zh": [
        ("以前{N}在车库里存放{k}个{o}。", "现在{N}在车库里不存放{k}个{o}。"),
        ("{N}曾经有{k}个{o}。", "{N}现在有{k2}个{o}。"),
        ("去年冬天图书馆有{k}个{o}。", "现在图书馆有{k2}个{o}。"),
    ],
}
LIVE = {
    "en": "{N} was born in {C} and owns {k} {o}.",
    "hi-deva": "{N} का जन्म {C} में हुआ और उनके पास {k} {o} हैं।",
    "hi-roman": "{N} ka janm {C} mein hua aur unke paas {k} {o} hain.",
    "ml-mlym": "{N} {C}യിൽ ജനിച്ചു, അദ്ദേഹത്തിന്റെ പക്കൽ {k} {o} ഉണ്ട്.",
    "ml-roman": "{N} {C}il janichu, addhehaththinte pakkal {k} {o} und.",
    "zh": "{N}出生在{C}，拥有{k}个{o}。",
}
ANTONYM = [  # en only: (one side, the opposite)
    ("{N} approved the {k} {o}.", "{N} vetoed the {k} {o}."),
    ("{N} lent out the {k} {o}.", "{N} borrowed the {k} {o}."),
    ("{N} lowered the fee for {k} {o}.", "{N} raised the fee for {k} {o}."),
    ("{N} locked the {k} {o}.", "{N} unlocked the {k} {o}."),
    ("{N} welcomes the {k} {o}.", "{N} resents the {k} {o}."),
]
# {R} a relative day word, {D} the written day
REL_WORDS = {
    "en": [("yesterday", -1), ("today", 0), ("the day before yesterday", -2)],
    "zh": [("昨天", -1), ("今天", 0), ("前天", -2)],
}
REL = {
    "en": (
        "{N} joined the choir {R}, one of {k} newcomers.",
        "{N} joined the choir on {D}, one of {k} newcomers.",
    ),
    "zh": ("{N}{R}加入了合唱团，是{k}名新人之一。", "{N}在{D}加入了合唱团，是{k}名新人之一。"),
}
# a year beside a count: three shapes a form, {Y} the year
YEAR = {
    "en": [
        "In {Y}, {N} sold {k} {o}.",
        "{N}'s {Y} total was {k} {o}.",
        "The {Y} stall run by {N} moved {k} {o}.",
    ],
    "hi-deva": [
        "{Y} में {N} ने {k} {o} बेचे।",
        "{N} के {Y} के आँकड़े में {k} {o} थे।",
        "{N} ने साल {Y} में कुल {k} {o} बेचे।",
    ],
    "hi-roman": [
        "{Y} mein {N} ne {k} {o} beche.",
        "{N} ke {Y} ke aankdon mein {k} {o} the.",
        "{N} ne saal {Y} mein kul {k} {o} beche.",
    ],
    "ml-mlym": [
        "{Y}-ൽ {N} {k} {o} വിറ്റു.",
        "{Y}-ലെ കണക്കിൽ {N} {k} {o} രേഖപ്പെടുത്തി.",
        "{N} {Y} വർഷത്തിൽ ആകെ {k} {o} വിറ്റു.",
    ],
    "ml-roman": [
        "{Y}-il {N} {k} {o} vittu.",
        "{Y}-le kanakkil {N} {k} {o} rekhappeduthi.",
        "{N} {Y} varshathil aake {k} {o} vittu.",
    ],
    "zh": ["{Y}年，{N}卖了{k}个{o}。", "{N}的{Y}年总数是{k}个{o}。", "{N}在{Y}年共卖出{k}个{o}。"],
}

rng = random.Random(61)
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


def slots():
    return rng.randrange(10), rng.randrange(10), rng.randrange(4, 60)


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


def iso(y, mon, d):
    return f"{y}-{mon:02d}-{d:02d}"


def textual(form, y, m, d):
    if form == "zh":
        return f"{y}年{MONTH[form][m]}月{d}日"
    return f"{d} {MONTH[form][m]} {y}"


def dtext(form, y, m, d, style):
    if style == "mdy" and form == "en":
        return f"{MONTH[form][m]} {d}, {y}"
    return (iso(y, MON_NUM[m], d) if style == "iso" else textual(form, y, m, d)) + POST[form]


def two_days():
    return 2026, rng.randrange(3), rng.randrange(1, 15), rng.randrange(16, 29)


def build(form):
    pol, extra, rw = POL[form], NUM_EXTRA[form], REWORD[form]
    nums = [a for a, _ in pol] + extra
    styles = ["iso", "text", "mdy"] if form == "en" else ["iso", "text"]

    # ---- polarity ----
    def p_pos():
        n, o, k = slots()
        t = rng.choice(pol)
        return add(
            form,
            "polarity",
            fill(t[0], form, n, o, k),
            fill(t[1], form, n, o, k),
            True,
            "same fact, one side says no",
        )

    many(36, p_pos)

    def p_subj():
        n, o, k = slots()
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

    many(8, p_subj)

    def p_obj():
        n, o, k = slots()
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

    many(8, p_obj)

    def reword():
        n, o, k = slots()
        t = rng.choice(rw)
        return add(
            form,
            "reworded",
            fill(t[0], form, n, o, k),
            fill(t[1], form, n, o, k),
            False,
            "same claim reworded",
        )

    many(14, reword)

    def temporal():
        n, o, k = slots()
        t = rng.choice(TEMP[form])
        return add(
            form,
            "temporal_change",
            fill(t[0], form, n, o, k, far(k)),
            fill(t[1], form, n, o, k, far(k)),
            False,
            "used to / now: a change over time",
        )

    many(14, temporal)

    # ---- numbers ----
    def n_pos():
        n, o, k = slots()
        t = rng.choice(nums)
        return add(
            form,
            "number",
            fill(t, form, n, o, k),
            fill(t, form, n, o, far(k)),
            True,
            "same fact, two clearly different numbers",
        )

    many(36, n_pos)

    def n_subj():
        n, o, k = slots()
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

    many(8, n_subj)

    def n_obj():
        n, o, k = slots()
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

    many(8, n_obj)

    def n_approx():
        n, o, _ = slots()
        k = rng.randrange(20, 80, 2)
        t = pol[0][0]
        return add(
            form,
            "number_approx",
            fill(t, form, n, o, f"{APPROX[form]} {k}"),
            fill(t, form, n, o, k + 1),
            False,
            "about k and k+1 agree",
        )

    many(8, n_approx)

    def n_range():
        n, o, _ = slots()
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

    many(8, n_range)

    # ---- dates ----
    def d_pos():
        y, m, d1, d2 = two_days()
        n, o, _ = slots()
        c = rng.randrange(6)
        t = rng.choice(DATE[form])
        style = rng.choice(styles)
        kw = {"N": NAMES[form][n], "C": CITIES[form][c], "o": OBJS[form][o]}
        return add(
            form,
            "date",
            t.format(D=dtext(form, y, m, d1, style), **kw),
            t.format(D=dtext(form, y, m, d2, style), **kw),
            True,
            "same event, two different days",
        )

    many(36, d_pos)

    def d_same():
        y, m, d1, _ = two_days()
        n, o, _ = slots()
        c = rng.randrange(6)
        t = rng.choice(DATE[form])
        kw = {"N": NAMES[form][n], "C": CITIES[form][c], "o": OBJS[form][o]}
        return add(
            form,
            "date_same",
            t.format(D=dtext(form, y, m, d1, "iso"), **kw),
            t.format(D=dtext(form, y, m, d1, "text"), **kw),
            False,
            "same day written two ways",
        )

    many(12, d_same)

    def d_subj():
        y, m, d1, d2 = two_days()
        n, o, _ = slots()
        n2 = (n + rng.randrange(1, 10)) % 10
        c = rng.randrange(6)
        t = rng.choice(DATE[form])
        kw = {"C": CITIES[form][c], "o": OBJS[form][o]}
        return add(
            form,
            "date_diff_subject",
            t.format(N=NAMES[form][n], D=dtext(form, y, m, d1, "iso"), **kw),
            t.format(N=NAMES[form][n2], D=dtext(form, y, m, d2, "iso"), **kw),
            False,
            "another person on another day",
        )

    many(6, d_subj)

    def d_event():
        y, m, d1, d2 = two_days()
        n, o, _ = slots()
        c = rng.randrange(6)
        t1, t2 = rng.sample(DATE[form], 2)
        kw = {"N": NAMES[form][n], "C": CITIES[form][c], "o": OBJS[form][o]}
        return add(
            form,
            "date_diff_event",
            t1.format(D=dtext(form, y, m, d1, "iso"), **kw),
            t2.format(D=dtext(form, y, m, d2, "iso"), **kw),
            False,
            "two different events on two days",
        )

    many(6, d_event)

    if form in REL:

        def d_rel():
            n, _, k = slots()
            page = rng.randrange(10, 28)
            word, off = rng.choice(REL_WORDS[form])
            ok = rng.random() < 0.5
            real = page + off
            wrong = max(1, real - rng.randrange(3, 8))
            ra, rb = REL[form]
            a = ra.format(N=NAMES[form][n], k=k, R=word)
            b = rb.format(N=NAMES[form][n], D=iso(2026, 4, real if ok else wrong), k=k)
            return add(
                form,
                "date_relative",
                a,
                b,
                not ok,
                "the relative day matches" if ok else "the relative day is not that day",
                da=iso(2026, 4, page),
                db="2026-04-30",
            )

        many(12, d_rel)

    # ---- a year beside a count ----
    def year_neg():
        n, o, k = slots()
        t = rng.choice(YEAR[form])
        y1 = rng.choice([2023, 2024, 2025])
        return add(
            form,
            "number_year",
            fill(t, form, n, o, k, Y=y1),
            fill(t, form, n, o, far(k), Y=y1 + 1),
            False,
            "two different years, two different totals",
        )

    many(16, year_neg)

    def year_same_count():
        n, o, k = slots()
        t = rng.choice(YEAR[form])
        y1 = rng.choice([2023, 2024, 2025])
        return add(
            form,
            "number_year_samecount",
            fill(t, form, n, o, k, Y=y1),
            fill(t, form, n, o, k, Y=y1 + 1),
            False,
            "two years, the same total",
        )

    many(6, year_same_count)

    def year_pos():
        n, o, k = slots()
        t = rng.choice(YEAR[form])
        y = rng.choice([2024, 2025])
        return add(
            form,
            "number",
            fill(t, form, n, o, k, Y=y),
            fill(t, form, n, o, far(k), Y=y),
            True,
            "same year, two different totals",
        )

    many(8, year_pos)

    # ---- entity swap ----
    def swap():
        n, o, k = slots()
        c1, c2 = rng.sample(range(6), 2)
        return add(
            form,
            "entity_swap",
            fill(LIVE[form], form, n, o, k, C=CITIES[form][c1]),
            fill(LIVE[form], form, n, o, k, C=CITIES[form][c2]),
            True,
            "born in two different cities",
        )

    many(6, swap)

    if form == "en":

        def anto():
            n, o, k = slots()
            t = rng.choice(ANTONYM)
            return add(
                form,
                "antonym",
                fill(t[0], form, n, o, k),
                fill(t[1], form, n, o, k),
                True,
                "opposite verbs, same fact",
            )

        many(14, anto)

        def both_neg():
            n, o, k = slots()
            t = rng.choice(pol)
            return add(
                form,
                "both_negative",
                fill(t[1], form, n, o, k),
                fill(t[1], form, (n + 3) % 10, o, k),
                False,
                "two people both lack it",
            )

        many(6, both_neg)
    else:  # cross-language: a = English, b = this form

        def cross():
            n, o, k = slots()
            en_aff, x_aff, x_neg = POL["en"][0][0], POL[form][0][0], POL[form][0][1]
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

        many(14, cross)


if __name__ == "__main__":
    for f in FORMS:
        build(f)
    path = Path(__file__).with_name("fresh.jsonl")
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        for r in OUT:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(len(OUT), "pairs")
