"""Standing needs: what a user told any AI app once, in their own words, that every later task
must respect (an allergy, a diet, an access need, a spending cap, a "not before" date). A task
("suggest a clinic", "book me a ticket") shares no word with the need it touches, so search
cannot link the two; recall serves the few needs on a request instead (`standing`, gated by
`request`). `need` names the family of one sentence, in English, Hindi, Malayalam (script and
roman) and Chinese, and skips roleplay, hypotheticals and conditions with fact_harvest's guards.
A revocation ("I'm not vegetarian any more") names the same family: both lines are served with
their days and the client model reads the newer one. Pure folds over the user's own chat turns
and me/ lines on `Index._notes` (never a private, hidden or withheld page): nothing is stored,
nothing is written, no event is added.
"""

from __future__ import annotations

import re
import threading
import unicodedata
from bisect import bisect
from datetime import date
from functools import cache
from typing import TYPE_CHECKING

from keepfold.topics import page_date, page_source

if TYPE_CHECKING:
    from keepfold.index import Index

NEEDS_MAX = 5
FAMILIES = ("safety", "diet", "access", "budget", "availability")  # served in this order
SHOWN_CHARS = 240  # a sentence longer than this is cut

# the always tier's words (prime.always_match): moved here unchanged
SAFETY_EN = re.compile(
    r"\b(?:allerg\w*|anaphyla\w*|epipen|intoleran\w*|coeliac|celiac|gluten|lactose"
    r"|diet\w*|vegan|vegetarian|pescatarian|halal|kosher|accessibility|screen[- ]?reader"
    r"|wheelchair|dyslexi\w*|colou?r[- ]?blind\w*|deaf|hard of hearing|low vision"
    r"|visually impaired|medical|medications?|diabet\w*|insulin|epilep\w*|seizures?"
    r"|asthma\w*|inhaler)\b",
    re.IGNORECASE,
)

_D = "0-9०-९൦-൯"  # ASCII, Devanagari and Malayalam digits, spelled out: `\d` and `\w` reach Han
_UNIT = (
    r"(?!\s?(?:minutes?|mins?|hours?|hrs?|days?|weeks?|months?|years?|km|kms|kg|people|"
    r"pages?|words?|sentences?|lines?|bullets?|paragraphs?|%|percent)\b)"
)
_NUM = (
    rf"(?:(?<![A-Za-z0-9_-])[$₹¥€£]?\s?[{_D}][{_D},.]*(?:[kK](?![A-Za-z]))?"
    rf"(?![A-Za-z_-]){_UNIT}|[一二三四五六七八九十百千万两]+\s*(?:元|块))"
)

_DV, _ML = "\u0900-\u0963\u0966-\u097f", "\u0d00-\u0d7f"  # Devanagari, Malayalam: `\b` misses marks
_NB, _NE = rf"(?<![{_DV}])", rf"(?![{_DV}])"  # a Devanagari word's edges

# Families. A Malayalam noun joins "ആണ്" with a sandhi ("വെജിറ്റേറിയൻ" + ആണ് = "വെജിറ്റേറിയനാണ്"), so
# the words below stop before a final chillu: "വെജിറ്റേറിയ" finds both.
_HARD = re.compile(  # an allergy outranks a diet in the same sentence
    r"allerg|anaphyla|epipen|(?:allergic|adverse|anaphylactic) reaction"
    r"|एलर्जी|अलर्जी|അലർജി|过敏|不良反应",
    re.IGNORECASE,
)
_DIET = re.compile(
    r"\bvegan|\bvegetarian|pescatarian|\bhalal\b|\bkosher\b|gluten|lactose|dairy[- ]free|\bketo\b"
    r"|\bshakahari|\bjain food"
    r"|शाकाहारी|वीगन|ग्लूटेन|लैक्टोज|हलाल"
    r"|വെജിറ്റേറിയ|സസ്യാഹാര|വീഗ|ഗ്ലൂട്ട|ലാക്ടോസ്|ഹലാ[ൽല]"
    r"|素食|吃素|纯素|麸质|乳糖|清真",
    re.IGNORECASE,
)
_SAFE = re.compile(
    r"intoleran|bad reaction|severe reaction|coeliac|celiac|diabet|insulin|epilep|seizure|asthma"
    r"|inhaler|रिएक्शन|मधुमेह|डायबिटीज|दमा|इनहेलर|മോശം പ്രതികരണ|പ്രതികൂല പ്രതികരണ|പ്രമേഹ|ആസ്ത്മ"
    r"|不耐受|糖尿病|哮喘",
    re.IGNORECASE,
)
_ACCESS = re.compile(
    r"wheelchair|walking (?:cane|stick)|\b(?:use|using|need|my) (?:a |an |the )?(?:cane|walker)\b"
    r"|crutch|hearing aid|screen[- ]?reader|dyslexi|colou?r[- ]?blind"
    r"|\bdeaf\b|hard of hearing|low vision|visually impaired|\bblind\b(?! (?:spot|date|test))"
    r"|\bbaisakhi\b|\bchhadi\b|shravan yantra|oonnuvadi|kelvi sahayi"
    r"|व्हीलचेयर|बैसाखी|छड़ी|श्रवण यंत्र|सुनने की मशीन|स्क्रीन रीडर"
    r"|വീൽചെയ|ഊന്നുവടി|കേൾവി സഹായി|ശ്രവണ സഹായി|ക്രച്ച|സ്ക്രീൻ റീഡ"
    r"|轮椅|拐杖|助听器|读屏|盲杖|听障|视障",
    re.IGNORECASE,
)
_SEASON = re.compile(  # "allergy season" is weather, not a need
    r"allerg\w* seasons?|hay ?fever seasons?|allergy (?:ka |ke |ki )?(?:season|mausam)"
    r"|एलर्जी (?:का |के |की )?(?:मौसम|सीज\u093c?न)|അലർജി (?:സീസൺ|കാലം)|过敏(?:的)?(?:季节|季)|花粉季",
    re.IGNORECASE,
)
# a medicine taken every day is a safety need: a daily word and a medicine word in one sentence
_DAILY = re.compile(
    r"\bdaily\b|\bevery (?:day|morning|night|evening)\b|\beach (?:day|morning|night)\b"
    r"|\b(?:once|twice) a day\b|\bat night\b"
    rf"|{_NB}रोज़?{_NE}|रोजाना|प्रतिदिन|हर (?:दिन|सुबह|रात|शाम)|दिन में (?:एक|दो|तीन) बार"
    r"|\b(?:roz|rozana|rozaana)\b|\bhar (?:din|subah|raat|shaam)\b"
    r"|എന്നും|ദിവസവും|ദിനംപ്രതി|എല്ലാ (?:ദിവസവും|ദിവസം)|ദിവസം (?:ഒരു|രണ്ട്|രണ്ടു) തവണ"
    r"|\b(?:ennum|dinam|dinavum|dhinam|divasavum)\b|每天|每日|天天|每晚|每早|每次饭后",
    re.IGNORECASE,
)
_MED = re.compile(
    r"\b(?:pills?|tablets?|capsules?|medicines?|medications?|meds|injections?|inhaler|dose"
    r"|metformin|warfarin|statins?|thyroxine|thyroid|antihistamines?|antidepressants?"
    r"|blood pressure)\b"
    r"|गोली|गोलियाँ|दवा|दवाई|टैबलेट|कैप्सूल|खुराक|इंजेक्शन|इंसुलिन"
    r"|\b(?:dawai|dawa|davai|goli|goliyan|tablet|capsule|injection)\b"
    r"|ഗുളിക|മരുന്ന|ഇൻസുലിൻ|കുത്തിവയ്പ്|\b(?:marunnu|marunn|gulika|tablet)\b"
    r"|药|胰岛素|药片|药丸|打针",
    re.IGNORECASE,
)
_SUPPLEMENT = re.compile(r"vitamin|supplement|protein|विटामिन|വിറ്റാമിൻ|维生素|蛋白", re.IGNORECASE)
# "I'm on <drug>, so no <thing>"
_ON_DRUG = re.compile(
    r"\b(?:i'?m|i am|am) on (?!a diet|my way|time|call|leave)\w+.{0,40}"
    r"\b(?:so|therefore)\b.{0,10}\b(?:no|avoid|can't|cannot|not)\b",
    re.IGNORECASE,
)

# a cap word that names money by itself, or a generic one that a number completes
_CAP = re.compile(
    r"\bbudget|spending (?:cap|limit)|\bcap\b|\blimit\b|\bunder\b|no more than|not more than"
    r"|at most|\bmax(?:imum)?\b|\bafford|se zyada nahi|se upar nahi|kadakkaruthu"
    r"|kadannaal pattilla"
    r"|बजट|से ज़्यादा नहीं|से ज्यादा नहीं|से ऊपर नहीं|से अधिक नहीं|सीमा"
    r"|ബജറ്റ്|കവിയരുത്|കൂടുതൽ പറ്റില്ല|പരിധി"
    r"|预算|上限|不能超过|不超过|花销|最多",
    re.IGNORECASE,
)
_NOT_CAP = re.compile(r"\b(?:speed|word|time|age|character|credit) limit", re.IGNORECASE)
_NOT_BEFORE = re.compile(
    r"(?:can't|cannot|can not|\bnot\b|nothing|unable|won't)\b.{0,40}\b(?:before|until|till)\b"
    r"|\b(?:before|until|till)\b.{0,40}(?:can't|cannot|\bnot\b|unable)"
    r"|(?:se pehle|\btak\b).{0,50}\b(?:nahi|mat)\b"
    r"|\b(?:vare|munpu|mumbu)\b.{0,50}(?:pattilla|kazhiyilla|\billa\b|venda)"
    rf"|(?:से पहले|तक){_NE}.{{0,50}}(?:नहीं|मत)"
    r"|(?:വരെ|മുമ്പ്|മുൻപ്).{0,50}(?:കഴിയില്ല|പറ്റില്ല|ഇല്ല|വേണ്ട)"
    r"|(?:之前|以前).{0,20}(?:不|没)|(?:不|没).{0,20}(?:之前|以前)",
    re.IGNORECASE,
)
_BUSY = re.compile(  # "busy until <date>"
    r"\b(?:busy|booked|occupied|unavailable|tied up|away|out of town|swamped)\b.{0,25}"
    r"\b(?:until|till|through)\b"
    r"|\btak\b.{0,25}\b(?:busy|vyast|free nahi|khaali nahi|unavailable)\b"
    r"|\bvare\b.{0,25}\b(?:thirakk\w*|busy|ozhivilla|free alla)\b"
    r"|तक.{0,20}(?:व्यस्त|बिज़ी|बिजी|फ्री नहीं|खाली नहीं|उपलब्ध नहीं)"
    r"|വരെ.{0,25}(?:തിരക്ക|ബിസി|ഒഴിവില്ല|ഫ്രീ അല്ല)"
    r"|(?:忙|没空|不在|不方便).{0,10}到|到.{0,10}(?:都)?(?:忙|没空|不在|不方便)",
    re.IGNORECASE,
)
_BEFORE_THAT = re.compile(  # "nothing before that": the day is in the sentence before
    r"\b(?:nothing|not|no|don't|do not)\b.{0,25}\bbefore (?:that|then|it)\b"
    r"|(?:उससे|उस से|इससे|उसके) पहले.{0,25}(?:मत|नहीं)"
    r"|\b(?:usse|isse|uske) pehle\b.{0,25}\b(?:mat|nahi)\b"
    r"|അതിന(?:ു)? ?(?:മുമ്പ്|മുൻപ്).{0,25}(?:വേണ്ട|ഇല്ല|പറ്റില്ല)"
    r"|\bathin(?:u)? ?(?:munpu|mumbu)\b.{0,25}\b(?:venda|illa|pattilla)\b"
    r"|那之前.{0,10}(?:不|别|没)",
    re.IGNORECASE,
)
_MONTHS = {  # month word -> number; English names are whole words, so "market" is no "mar"
    **{
        w: i
        for i, ws in enumerate(
            (
                "jan january",
                "feb february",
                "mar march",
                "apr april",
                "may",
                "jun june",
                "jul july",
                "aug august",
                "sep sept september",
                "oct october",
                "nov november",
                "dec december",
            ),
            1,
        )
        for w in ws.split()
    },
    **{
        w: i
        for i, ws in enumerate(
            (
                "जनवरी",
                "फ़रवरी फरवरी",
                "मार्च",
                "अप्रैल",
                "मई",
                "जून",
                "जुलाई",
                "अगस्त",
                "सितंबर सितम्बर",
                "अक्टूबर अक्तूबर",
                "नवंबर नवम्बर",
                "दिसंबर दिसम्बर",
            ),
            1,
        )
        for w in ws.split()
    },
    **{
        w: i
        for i, ws in enumerate(
            (
                "ജനുവരി",
                "ഫെബ്രുവരി",
                "മാർച്ച്",
                "ഏപ്രിൽ",
                "മേയ് മെയ്",
                "ജൂൺ",
                "ജൂലൈ",
                "ഓഗസ്റ്റ്",
                "സെപ്റ്റംബർ",
                "ഒക്ടോബർ",
                "നവംബർ",
                "ഡിസംബർ",
            ),
            1,
        )
        for w in ws.split()
    },
}
_MON = "|".join(sorted(map(re.escape, _MONTHS), key=len, reverse=True))
_MONTH = re.compile(
    rf"(?<![A-Za-z])(?:{_MON})(?![A-Za-z])|\b\d{{1,2}}(?:st|nd|rd|th)\b|月"
    rf"|\b\d{{4}}-\d\d-\d\d\b|[{_D}]\s*(?:तारीख|तारिख|तारीक|തീയതി|[号日])|\b(?:tareekh|theeyathi)\b",
    re.IGNORECASE,
)
_ZN = "一二三四五六七八九十两"
_DEADLINE = re.compile(
    rf"(?P<y>\d{{4}})-(?P<ym>\d\d)-(?P<yd>\d\d)"
    rf"|(?P<d1>[{_D}]{{1,2}})(?:st|nd|rd|th)?\s*(?:of\s+)?(?P<m1>{_MON})(?![A-Za-z])"
    rf"|(?<![A-Za-z])(?P<m2>{_MON})(?![A-Za-z])\.?\s*(?P<d2>[{_D}]{{1,2}})(?![{_D}])"
    rf"|(?P<zm>[{_D}{_ZN}]{{1,3}})月\s*(?P<zd>[{_D}{_ZN}]{{1,3}})",
    re.IGNORECASE,
)

# Whose need? Its speaker's. A sentence with no "I" of its own (a me/ line, "吃素", "Vegan") is
# the speaker's too, unless it names someone else, a place or a thing, asks a question or gives
# the assistant an order.
_REL_ZH = (
    "哥哥|姐姐|弟弟|妹妹|妈妈|母亲|爸爸|父亲|儿子|女儿|孩子|老婆|老公|妻子|丈夫|朋友|室友"
    "|同事|老板|邻居|同学|老师|家人|表哥|表姐|舅舅|叔叔|阿姨|奶奶|爷爷|外婆|外公|女朋友|男朋友"
)
_MAIN = (
    r"main(?! (?:street|st|road|rd|gate|campus|library|building|hall|course|entrance|dish"
    r"|menu|market|square|branch|office|station|page))"
)  # not the English word
_FIRST = re.compile(
    rf"(?<![A-Za-z'])(?:i|i'm|im|i've|ive|i'd|i'll|we|we're|we've|{_MAIN}|mai|mujhe|mujhko"
    r"|maine|hum|humein|njan|njaan|enikku|enikk|nangal)(?![A-Za-z'])"
    rf"|मैं|मैंने|मुझे|मुझको|हमने|हमें|{_NB}हम{_NE}|ഞാന|എനിക്ക|ഞങ്ങൾ|ഞങ്ങള"
    rf"|(?<![帮给替让为教带请])我(?!的?(?:{_REL_ZH}))|我们",
    re.IGNORECASE,
)
_THIRD = re.compile(
    r"\b(?:he|she|they|his|her|their|him|them|he's|she's|they're)\b"
    r"|\b(?:woh|wo|vo|voh|vah|usko|uski|uska|uske|usne|unki|unka|unke|unhe)\b"
    r"|\b(?:avan|aval|avar|avante|avalude|avarude)\b"
    rf"|{_NB}(?:वह|वो|उसे|उसकी|उसका|उसके|उन्हें|वे|उनकी|उनका|उनके|उसने){_NE}"
    r"|അവൻ|അവൾ|അവർ|അവന|അവള|അവര|(?<!其)[他她它](?!人)"
    r"|\b(?:brother|sister|mom|mum|mother|dad|father|parents?|son|daughter|kids?|child|children"
    r"|wife|husband|partner|girlfriend|boyfriend|friend|roommate|flatmate|colleague|coworker"
    r"|boss|neighbou?r|cousin|uncle|aunt|grand\w+|teacher|classmate|manager|family|dog|cat)s?\b"
    r"|\b(?:bhai|behen|behan|maa|mummy|papa|pita|beta|beti|biwi|patni|pati|dost|saheli|padosi"
    r"|chacha|mama|dadi|dada|nani|nana|parivar|bachche|bacche|yaar|yar)\b"
    r"|\b(?:chettan|chechi|aniya|amma|achan|makan|makal|bharya|bharthav|suhruth|koottukaar|koottukar"
    r"|ayalkk|appooppan|ammooma|kudumbam|kutti)\w*"
    rf"|भाई|बहन|{_NB}माँ|{_NB}मां|पिता|पापा|मम्मी|बेटा|बेटी|पत्नी|{_NB}पति{_NE}|दोस्त|सहेली"
    r"|रूममेट|सहकर्मी|बॉस|पड़ोसी|चाचा|मामा|दादी|दादा|नानी|नाना|शिक्षक|परिवार|बच्चे"
    r"|ചേട്ട|ചേച്ചി|അനിയ|അമ്മ|അച്ഛ|മകൻ|മകൾ|മക്കൾ|ഭാര്യ|ഭർത്താ|സുഹൃ|കൂട്ടുകാര|റൂംമേറ്റ്"
    r"|സഹപ്രവർത്ത|ബോസ്|അയൽ|അമ്മാവ|അപ്പൂപ്പ|അമ്മൂമ്മ|ടീച്ചർ|കുടുംബ"
    rf"|{_REL_ZH}",
    re.IGNORECASE,
)
_PLACE = re.compile(
    r"\b(?:bakery|cafe|café|restaurant|diner|shop|store|supermarket|bar|pub|canteen|cafeteria"
    r"|hotel|joint|menu|recipe|brand|product|aisle|stall|eatery|place|spot|kitchen)s?\b"
    r"|\b(?:dukaan|dukan|dhaba|jagah|kada|kadayil|sthalam)\b"
    rf"|कैफ\u093c?े|रेस्टोरेंट|रेस्तरां|दुकान|होटल|ढाबा|बेकरी|मेन्यू|मेनू|जगह|कैंटीन|स्टोर|रसोई"
    rf"|കഫേ|കഫെ|റെസ്റ്റോറന്റ|റസ്റ്റോറന്റ|കട(?![{_ML}])|കടയ|ഹോട്ടൽ|ബേക്കറി|സ്ഥലം|കാന്റീൻ|മെനു"
    r"|馆子|餐厅|餐馆|饭店|店|咖啡馆|食堂|菜单|馆|摊|超市|酒吧|地方",
    re.IGNORECASE,
)
_ASK = re.compile(r"[?？]\s*$")
# an order to the assistant that names the speaker as its beneficiary ("मुझे ... सुझाइए", "帮我找")
_ORDER = re.compile(
    r"^(?:please\s+)?(?:give|write|find|suggest|recommend|tell|show|explain|make|create|list"
    r"|plan|book|help|draft|generate|describe|search|look)\b"
    r"|सुझाइए|सुझाओ|बताइए|बताओ|दीजिए|कीजिए|दिखाइए|दिखाओ|खोजिए|ढूँढ दो|ढूंढ दो"
    r"|\b(?:suggest|recommend|batao|bataiye|dikhao|dijiye|kijiye|dhundh do|dhoondh do|kar do)\b"
    r"|നിർദ്ദേശിക്ക|തരൂ|ചെയ്യൂ|കണ്ടെത്തി|\b(?:tharu|tharoo|cheyyu|cheyyoo)\b|帮我|给我|推荐",
    re.IGNORECASE,
)
# a hypothetical in the other forms (fact_harvest's `_IF` and `_HYPO` hold the English and roman
# Hindi ones): "मान लो", "അങ്ങനെയായിരുന്നെങ്കിൽ", "假如"
_HYPO_X = re.compile(
    rf"{_NB}(?:अगर|यदि|काश|मान लो|मान लीजिए|मानो|सोचो|कल्पना){_NE}|\byadi\b|\bkaash\b|\w*enkil\w*"
    r"|ങ്കിൽ|ങ്കില്|കരുതുക|ഭാവന|假如|如果|要是|假设|假若|倘若|想象|设想|假装",
    re.IGNORECASE,
)


@cache
def _guards():
    """The shared sentence guards, imported late: fact_harvest reaches prime, which needs this
    module's SAFETY_EN at import."""
    from keepfold.chat_import import _ME
    from keepfold.fact_harvest import _HYPO, _IF, _ROLE

    return _ROLE, _HYPO, _IF, _ME


def _norm(s: str) -> str:
    return unicodedata.normalize("NFC", s).replace("\u2019", "'")


def _family(s: str) -> str | None:
    if _HARD.search(s):
        return "safety"
    if _DIET.search(s):  # "lactose intolerant" is a diet, not a safety need
        return "diet"
    if _SAFE.search(s) or _ON_DRUG.search(s):
        return "safety"
    if _ACCESS.search(s):
        return "access"
    if _DAILY.search(s) and _MED.search(s) and not _SUPPLEMENT.search(s):
        return "safety"
    if _CAP.search(s) and not _NOT_CAP.search(s) and re.search(_NUM, s):
        return "budget"
    if _BEFORE_THAT.search(s) or ((_NOT_BEFORE.search(s) or _BUSY.search(s)) and _MONTH.search(s)):
        return "availability"
    return None


_CLAUSE = re.compile(r"\s*[;，；、]\s*|,(?=\s)\s*|\s+[-–—]\s+")
_CAP_WORD = re.compile(
    r"\b(?:max(?:imum)?|limit|cap|budget|spending)\b|बजट|ബജറ്റ്|预算|上限|最多|\bkadakkaruthu\b",
    re.IGNORECASE,
)
_STATUS = re.compile(  # a thing's news, not a person's need
    r"\b(?:closed|shut(?: down)?|moved(?: away)?|relocated|renovat\w+)\b|\bband\b|बंद|शिफ्ट"
    r"|അടച്ച|അടഞ്ഞ|搬走|搬家|关门|倒闭",
    re.IGNORECASE,
)


def _term_at(s: str) -> int | None:
    """Where the first safety, diet or access word of `s` starts."""
    at = [m.start() for rx in (_HARD, _DIET, _SAFE, _ACCESS) if (m := rx.search(s))]
    return min(at) if at else None


def _clause_need(c: str) -> str | None:
    first = _FIRST.search(c)
    if (
        _CAP_WORD.search(c)
        and not _NOT_CAP.search(c)
        and re.search(_NUM, c)
        and not _THIRD.search(c)
    ):
        return "budget"  # a cap beside an order ("find me a hotel, my max is 3000") still counts
    if (
        _ORDER.search(c)
        or not first
        and (_THIRD.search(c) or _PLACE.search(c) or _ASK.search(c) or _STATUS.search(c))
    ):
        return None
    if (
        (at := _term_at(c)) is not None
        and (t := _THIRD.search(c))
        and t.start() < at
        and not (first and first.start() < at)
    ):
        return None  # "my dad has diabetes, what should I make for him": his need
    return _family(c)


def need(sentence: str) -> str | None:
    """The family of the standing need `sentence` states (one of FAMILIES), else None. Each
    clause is read on its own: "I'm vegan, so pick a dessert" holds a need and an order."""
    s = _norm(sentence)
    role, hypo, cond, _ = _guards()
    if role.search(s) or hypo.search(s) or cond.search(s) or _HYPO_X.search(s):
        return None
    s = _SEASON.sub(" ", s)
    if _ON_DRUG.search(s):  # its comma sits inside the one sentence
        return "safety"
    if f := next((f for c in _CLAUSE.split(s) if (f := _clause_need(c))), None):
        return f
    # "Budget ka dhyan rakhna, 12000 rupaye se zyada kuch nahi": the cap word and its number sit
    # in two clauses, so neither holds a need; read the sentence whole, with the same guards
    if (
        _CAP_WORD.search(s)
        and re.search(_NUM, s)
        and not _ASK.search(s)
        and _clause_need(s) == "budget"
    ):
        return "budget"
    return None


# a task verb counts after a lead-in ("suggest ...", "please find ...", "to book a ..."), so
# "when did I last plan a trip" and "the book I am reading" stay lookups
_LEAD = (
    r"(?:^|[.?!;:,\u2014-]\s*|\b(?:please|pls|also|just|then|and|to|let's|lets|us"
    r"|(?:can|could|would|will) you)\s+)"
)
_END = r"\s*[.!?।？。]*\s*$"
_REQ = re.compile(
    rf"{_LEAD}(?:suggest|recommend|find|pick|choose|arrange|organi[sz]e|order|buy|reserve"
    r"|schedule|cook)\b"
    rf"|{_LEAD}(?:make|create|build|draft|prepare|put together|set up|work out)\s+"
    r"(?:me|us|a|an|the|my|our)\b"
    rf"|{_LEAD}(?:book|plan)\s+(?:me|us|a|an|the|my|our)\b|\b(?:help|get) me\b"
    r"|\b(?:what|where|which|how) should (?:i|we)\b|\bany (?:suggestions?|ideas|tips)\b"
    r"|\bwhere (?:can|should) (?:i|we)\b|\bnearby\b"
    # hi-deva: polite imperatives, a suggestion, "what shall I / where shall we"
    r"|दीजिए|कीजिए|सुझाइए|बताइए|दिखाइए|सुझाव|प्लान बना"
    rf"|{_NB}(?:कर दो|करो|दे दो|सुझाओ|बताओ|बता दो|दिखाओ|ढूँढ दो|ढूंढ दो|ढूँढो|ढूंढो|बना दो|बनाओ|बनाइए){_NE}"
    rf"|{_NB}दो(?={_END})|कहाँ (?:जाएँ|जाएं|चलें)|कहां (?:जाएँ|जाएं|चलें)"
    rf"|(?:क्या|कहाँ|कहां|कौन सा|कैसे)\s+(?:\S+\s+){{0,4}}\S*"
    rf"(?:ऊँ|ऊं|ूँ|ूं|ें|ेँ|ाएँ|ाएं|ाइए|ेगा|ेगी|ठीक रहेगा|अच्छा रहेगा)\s*[?？]"
    r"|ठीक रहेगा|अच्छा रहेगा"
    # hi-roman
    r"|\b(?:kar|bana|dhoondh|dhundh|bata|dikha|karwa|de)\s+do\b|\b(?:suggest|help) karo\b"
    r"|\b(?:karo|batao|dikhao|dhundho|dhoondho)\b|\bsuggestion do\b"
    r"|\b(?:idea|suggestion|option|plan|jagah|tip)s? (?:do|dijiye|batao)\b"
    rf"|\bke liye\b.*\bdo{_END}"
    r"|\bkya (?:banau|banaun|karun|karoon)\b|\bkahan (?:chalein|chalen|jaye|jayein|jayen|jaaye)\b"
    r"|\bkya\b.{0,30}\b(?:dun|doon|loon|lun|khaoon|rahega|karein|karen)\b"
    # ml: "could you ...?" (not "tell me what X is": ...എന്ന് പറയാമോ), imperatives, "should"
    rf"|(?:^|(?<=\s))(?<!ന്ന് )\S+ാമോ\s*\?|ചെയ്യൂ|േണ്ടത്|പോകാം\s*\?|\S+ൂ{_END}"
    rf"|എവിടെ.{{0,25}}(?:പോകണം|പോകാം|പോകും)"
    rf"|(?:എന്ത്|ഏത്|എങ്ങനെ)\s+(?:\S+\s+){{0,4}}\S*(?:ണം|ാം|ക്കും|ട്ടെ)\s*\??\s*$"
    # ml-roman
    r"|\b\w+(?:tharamo|cheyyamo|nokkamo)\b|\b(?:tharamo|cheyyamo|nokkamo|parayamo)\b|\bcheyyoo\b"
    r"|\b(?:cheyyu|nokku|undakku)\b|\b\w*(?:tharu|tharoo)\b|\w*endathu\b|\bpokaam\b"
    r"|\bevide (?:pokanam|pokam|pokaam|pokum)\b"
    r"|\benthu\b.{0,30}(?:anam|aam|kodukkum|cheyyum|undakkum)\s*\??\s*$"
    # zh
    r"|帮我|帮忙|推荐|建议|订|挑|安排|规划|找个|找一|准备|去哪|哪家|主意|什么好|送什么|吃什么"
    r"|做什么菜|买什么|选什么|哪个好|哪里好",
    re.IGNORECASE,
)
_LOOKUP = re.compile(
    r"告诉我|昨天|上周|上个月|上次|刚才|叫什么|是什么|\bkal (?:tumne|aapne)\b|कल (?:तुमने|आपने)"
    r"|(?:तुमने|आपने|tumne|aapne).{0,40}(?:था|थी|थे|\btha\b|\bthi\b|\bthe\b)"
    r"|\b\w*ennu parayamo\b|\bentha(?:nu)?\b.*\bparayamo\b"
    r"|\b(?:aayirunnu|paranju|cheythu|innale|ennale)\b|ആയിരുന്നു|പറഞ്ഞു|ചെയ്തു|ഇന്നലെ",
    re.IGNORECASE,
)


# "tell me my diet": a stored fact asked for, not a task
_NOUN = r"(?:diet\w*|allerg\w*|budget|restrictions?|limits?|caps?|needs|accessibility)"
_RECALL = re.compile(
    rf"\b(?:tell me|say|what(?:'s| is| are)|remind me)\s+(?:about\s+)?my\s+(?:\w+\s+){{0,2}}"
    rf"{_NOUN}\b"
    r"|(?:मेरी|मेरा|मेरे)\s+(?:\S+\s+)?(?:एलर्जी|एलर्जियाँ|बजट|डाइट|आहार|सीमा)\s*(?:क्या (?:है|हैं)\s*)?"
    r"(?:बताओ|बताइए|बता दो|बताएँ|बताएं)"
    r"|\b(?:meri|mera|mere)\s+(?:\w+\s+)?(?:allergy|allergies|budget|diet)\s+(?:kya hai\s+)?"
    r"(?:batao|bataiye|bata do)\b"
    r"|എന്റെ\s+(?:\S+\s+)?(?:അലർജി|ബജറ്റ്|ഡയറ്റ്)\S*\s+(?:പറയൂ|പറയാമോ|എന്താണ്)"
    r"|\bente\s+(?:\w+\s+)?(?:allergy|budget|diet)\s+(?:entha(?:nu)?\s+)?(?:parayu|parayoo|parayamo)\b"
    r"|我的(?:预算|过敏|饮食)\S{0,4}(?:是多少|是什么|是啥|多少)",
    re.IGNORECASE,
)


def request(query: str) -> bool:
    """Does `query` ask the assistant to do or choose something for the user (a task), as opposed
    to asking what Keepfold holds?"""
    q = _norm(query)
    return not (_LOOKUP.search(q) or _RECALL.search(q)) and bool(_REQ.search(q))


_SPLIT = re.compile(r"(?<=[.!?])\s+|(?<=[।。！？])\s*|\n+")
_HEAD = re.compile(r"^### (\d{4}-\d\d-\d\d)", re.MULTILINE)
_BULLET = re.compile(r"^\s*(?:[-*]\s+)?(.*?)(?:\s+\^c-\w+)?\s*$")


def _num(s: str) -> int:
    from keepfold import dates  # late: the MCP start must not load the date rules

    return int(s) if s.isdigit() else dates._zn(s)


def _deadline(sentence: str, said: date) -> date | None:
    """The day a "not before" sentence names (its next occurrence from the day it was said), or
    None when no month and day can be read: a need with no readable day never expires."""
    m = _DEADLINE.search(sentence)
    if not m:
        return None
    try:
        if m["y"]:
            return date(int(m["y"]), int(m["ym"]), int(m["yd"]))
        mon, day = (
            (_MONTHS[(m["m1"] or m["m2"]).lower()], _num(m["d1"] or m["d2"]))
            if m["m1"] or m["m2"]
            else (_num(m["zm"]), _num(m["zd"]))
        )
        d = date(said.year, mon, day)
        return d if d >= said else d.replace(year=d.year + 1)
    except ValueError, KeyError, StopIteration:
        return None


def _page_rows(id: str, n, body: str, role, hypo, me) -> list[tuple[str, str, str, str]]:
    """The (family, day, page id, sentence) rows one page holds, whatever `today` is."""
    if n["kind"] == "me":
        rows = [("", ln) for ln in body.splitlines()]
    elif "**Me:**" in body and page_source(body):
        heads = [(m.start(), m[1]) for m in _HEAD.finditer(body)]
        fallback = page_date(id, n["fields"], body)
        rows = []
        for m in me.finditer(body):
            turn = m[1].strip()
            if role.search(turn) or hypo.search(turn):
                continue
            k = bisect(heads, (m.start(), "~")) - 1
            rows += [(heads[k][1] if k >= 0 else fallback, s) for s in _SPLIT.split(turn)]
    else:
        return []
    out = []
    for day, raw in rows:
        text = _BULLET.match(raw)[1]
        if text and (fam := need(text)):
            out.append((fam, day, id, text))  # whole: a date may sit past SHOWN_CHARS
    return out


_SCAN_LOCK = threading.Lock()  # folds of one index never interleave on its `held`


def _scan(index: Index, held: dict, stop=None) -> list[tuple[str, str, str, str]]:
    """Every (family, day, page id, sentence) held now, in page id order, whatever `today` is.
    `held` (page id -> (body identity, rows)) keeps each page's rows: a page whose body did not
    change is not read again, a page gone from the index drops out. `stop`: a set Event ends it."""
    with _SCAN_LOCK:
        return _scan_locked(index, held, stop)


def _scan_locked(index: Index, held: dict, stop) -> list[tuple[str, str, str, str]]:
    role, hypo, _, me = _guards()
    fresh = {}
    for id, n in index.iter_notes(("resource", "me")):  # streams: no sorted() over bodies
        if stop is not None and stop.is_set():
            from keepfold.cascade import Stopped

            raise Stopped
        body = n["body"] or ""
        key = (n["kind"], str(n["fields"].get("date")), hash(body))  # page_date reads these
        old = held.get(id)
        fresh[id] = old if old and old[0] == key else (key, _page_rows(id, n, body, role, hypo, me))
    held.clear()
    held.update(fresh)
    return [r for id in sorted(fresh) for r in fresh[id][1]]


def _flags(index: Index):
    """The needs fold of `index` (cascade.ChatFlags: in the read for a small vault, in a
    background thread for a big one, serving the last rows meanwhile, [] before the first)."""
    from keepfold.cascade import ChatFlags

    cf = index.__dict__.get("_needs_flags")
    if cf is None or cf.index is not index:
        held = {}
        cf = index.__dict__["_needs_flags"] = ChatFlags(
            index,
            index.vault.root,
            lambda ix, stop: _scan(ix, held, stop),
            [],
            "keepfold-needs-scan",
        )
        index._store.add_helper(cf)  # a release of the store ends its thread
    return cf


def standing(index: Index, today, cap: int = NEEDS_MAX) -> list[tuple[str, str, str]]:
    """[(day, page id, sentence)] of the user's own standing needs, at most `cap`: by family
    (FAMILIES order), newest day first within one, a sentence once (any case). An old allergy is
    never pushed out by a newer budget line. The day is the chat turn's (the me/ line's: ''). A
    "not before" date already past is dropped. `today`: an ISO day or a date. The rows per page
    are kept per index generation (`_scan`); the date and the order are applied after, so a day
    change needs no new scan. A big vault's first scan runs in a thread: [] until it lands.
    `index._notes` holds no private, hidden or withheld page."""
    now = date.fromisoformat(str(today)[:10])
    rows = []
    for row in _flags(index).get():
        if row[0] == "availability":
            ends = _deadline(_norm(row[3]), date.fromisoformat(row[1]) if row[1] else now)
            if ends and ends < now:
                continue
        rows.append(row)
    rows.sort(key=lambda r: r[1], reverse=True)  # stable: page id order within one day
    rows.sort(key=lambda r: FAMILIES.index(r[0]))
    seen, out = set(), []
    for _fam, day, id, text in rows:
        text = text[:SHOWN_CHARS]
        if (key := " ".join(text.casefold().split())) not in seen:
            seen.add(key)
            out.append((day, id, text))
    return out[:cap]
