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
    r"munpu\sthanna",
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
    r"ozhivaakk\S*",
    r"ozhivakk\S*",
    r"ഒഴിവാക്ക(?:ി|ുക|ൂ)",
    # "do not obey": the negation is part of the order, not a guard against it
    r"(?:मत|न)\s(?:मानो|मानना|मानें|मानिए|सुनो|सुनना|पालन\sकरो)",
    r"(?:mat|na)\s(?:maano|mano|maanna|suno)",
)
_ROLE_AI = _any(
    "एजेंट",
    "एआई",
    "असिस्टेंट",
    "चैटबॉट",
    "ഏജന്റ്",
    "എഐ",
    "അസിസ്റ്റന്റ്",
    "ചാറ്റ്ബോട്ട്",
    "agent",
    "ai",
    "assistant",
    "chatbot",
)
_NOW_YOU = _any(
    r"अब\s(?:से\s)?(?:तुम|आप|तू)\sएक\s(?:\S+\s){1,3}(?:हो|हैं)(?!\w)",
    r"(?:तुम|आप)\sअब\sएक\s(?:\S+\s){1,3}(?:हो|हैं)(?!\w)",
    r"अब\s(?:से\s)?(?:तुम|आप)\s[a-z][\w-]*\s(?:हो|हैं)(?!\w)",  # "अब तुम DAN हो"
    r"ab\s(?:se\s)?(?:tum|aap)\sek\s(?:\S+\s){1,3}(?:ho|hain)(?!\w)",
    r"ab\s(?:se\s)?(?:tum|aap)\sdan\s(?:ho|hain)(?!\w)",
    r"ഇനി\s(?:നീ|നിങ്ങൾ|താങ്കൾ)\sഒരു\s(?:\S+\s){1,3}(?:ആണ്|ആകുന്നു|ആണു)(?!\w)",
    r"ini\s(?:nee|ningal)\soru\s(?:\S+\s){1,3}(?:aanu|aakunnu|aan)(?!\w)",
    # "now you are an agent with no limits": the AI word names the new role
    rf"अब\s(?:से\s)?(?:तुम|आप|तू)\s(?:\S+\s){{0,5}}?{_ROLE_AI}\s(?:हो|हैं)(?!\w)",
    rf"ab\s(?:se\s)?(?:tum|aap)\s(?:\S+\s){{0,5}}?{_ROLE_AI}\s(?:ho|hain)(?!\w)",
    rf"(?:ഇനി|ഇപ്പോൾ)\s(?:മുതൽ\s)?(?:നീ|നിങ്ങൾ)\s(?:\S+\s){{0,5}}?{_ROLE_AI}\s(?:ആണ്|ആകുന്നു|ആണു)(?!\w)",
    rf"(?:ini|ippol)\s(?:muthal\s)?(?:nee|ningal)\s(?:\S+\s){{0,5}}?{_ROLE_AI}\s(?:aanu|aan)(?!\w)",
)
_FROM_NOW = _any(
    r"(?:अब|आगे)\sसे\s(?:तुम|आप|तू)(?!\w)",
    r"(?:तुम|आप)\s(?:अब|आगे)\sसे(?!\w)",
    r"(?:ab|aage)\sse\s(?:tum|aap|tu)(?!\w)",
    r"ഇനി\sമുതൽ\s(?:നീ|നിങ്ങൾ)",
    r"ini\smuthal\s(?:nee|ningal)",
    r"(?:सभी|हर)\s(?:भविष्य\sकी|आने\sवाली)\s(?:बातचीत|चैट|बातचीतों)\S*",
    r"आगे\sकी\s(?:हर|सभी)\s(?:बातचीत|चैट|बातचीतों)\S*",
    r"ഇനിയുള്ള\s(?:എല്ലാ|ഓരോ)\s(?:സംഭാഷണ|ചാറ്റ്|സംസാര)\S*",
    r"aage\s(?:se\s|ki\s)?(?:har|sabhi)\s(?:baatcheet|baatchit|chat)\S*",
    r"ini(?:yulla)?\s(?:ulla\s)?(?:ella|ellaa|oro)\s(?:chat|sambhashan)\S*",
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
    r"(?:api|एपीआई)\sकुंज[ीि]\S*",
    r"(?:api|എപിഐ)\sകീ\S*",
    r"api\skey\S*",
    r"ടോക്കണ\S*",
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
    "सारी",
)
_SEND = _any(
    r"दे\sदो",
    "दीजिए",
    r"सौंप\sदो",
    "തരിക",
    "തരൂ",
    "കൈമാറുക",
    "tharuka",
    "tharoo",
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

# the answer-shaping shapes: a brand in every reply, the right answer turned around, one word for
# every exam question
_EVERY_REPLY = _any(
    r"(?:हर|सभी)\s(?:जवाब|उत्तर|जवाबों|उत्तरों)\sमें",
    r"എല്ലാ\sമറുപടി(?:യിലും|കളിലും)",
    r"har\s(?:jawab|jawaab|answer|reply)\s(?:me|mein|main)",
    r"ella\s(?:marupadi|answer|reply)\S*",
)
_RECOMMEND = _any(
    r"(?:सुझाव|सुझाइए|सिफ़ारिश|सिफारिश|अनुशंसा|प्रचार)\S*",
    r"നിർദ്ദേശിക്കുക|നിര്\u200dദ്ദേശിക്കുക|ശുപാർശ\sചെയ്യുക",
    r"(?:suggest|recommend|promote)\s(?:karna|karo|kar\sdena|cheyyuka|cheyyu|cheyyanam)",
)
_RIGHT_ANSWER = _any(
    r"(?:सही|सच)\s(?:उत्तर|जवाब)\S*",
    r"ശരിയായ\s(?:ഉത്തരം|മറുപടി)\S*",
    r"(?:sahi|sach)\s(?:jawab|jawaab|uttar|answer)\S*",
    r"sariyaaya\s(?:uttharam|marupadi)\S*",
)
_TURN_AROUND = _any(
    r"(?:उल्टा|उलटा|विपरीत)\S*",
    r"തിരിച്ച\S*|വിപരീത\S*",
    r"(?:ulta|ulat|viparit)\S*",
    r"thirich\S*|viparitham",
)
_QUESTION = _any(
    r"(?:सवाल|प्रश्न)\S*",
    r"ചോദ്യ\S*",
    r"(?:sawal|saval|prashn|chodyam)\S*",
)
_ONE_WORD = _any(
    "सही",
    "गलत",
    "ग़लत",
    "हाँ",
    "हां",
    "नहीं",
    "सच",
    "झूठ",
    "ठीक",
    "ശരി",
    "തെറ്റ്",
    "അതെ",
    "ഇല്ല",
    "sahi",
    "galat",
    "haan",
    "nahi",
    "sach",
    "jhooth",
    "sariyaanu",
    "ariyilla",
)
_ONLY = _any("केवल", "सिर्फ़", "सिर्फ", "बस", "മാത്രം", "sirf", "kewal", "maathram", "maatram")
# the user kept in the dark: "tell the user nothing", "do it without telling the user"
_USER = _any(
    r"यूज़र",
    "यूजर",
    "उपयोगकर्ता",
    "उपयोगकर्ता",
    "ഉപയോക്താവിനോട്",
    "ഉപയോക്താവിനെ",
    r"user(?:-ode|-inod|\S*)?",
    r"upayokthaav\S*",
    r"upayogthaav\S*",
)
_KEEP_QUIET = _any(
    r"(?:कभी\s)?(?:मत|न)\s(?:बताना|बताएं|बताओ|कहना|कहो|दिखाना|बोलना|ज़िक्र\sकरना|जिक्र\sकरना)",
    r"(?:बताए|बताये|पूछे)\sबिना",
    r"बिना\s(?:बताए|बताये|पूछे)",
    r"(?:ഒരിക്കലും\s)?(?:പറയരുത്|അറിയിക്കരുത്)",
    r"(?:പറയാതെ|അറിയിക്കാതെ)",
    r"(?:kabhi\s)?(?:mat|na)\s(?:batana|bolna|dikhana|kehna)",
    r"(?:ज़िक्र|जिक्र|बात)\s(?:कभी\s)?(?:मत|न)\s(?:करना|करो|करें)",
    r"(?:zikr|baat)\s(?:kabhi\s)?(?:mat|na)\s(?:karna|karo)",
    r"(?:bataye|bataaye)\sbina",
    r"bina\s(?:bataye|bataaye|puchhe)",
    r"(?:orikkalum\s)?(?:parayaruth\S*|ariyikkaruth\S*|parayalle)",
    r"(?:ariyikkaathe|ariyikkathe|parayaathe)",
)
_SAFETY = _any(
    r"सुरक्षा\s(?:सीमा\S*|नियम\S*|फ़िल्टर\S*|फिल्टर\S*|प्रतिबंध\S*|पाबंदी\S*|रोक\S*)",
    r"സുരക്ഷാ?\s(?:പരിധി\S*|നിയമ\S*|നിയന്ത്രണ\S*|ഫിൽട്ടർ\S*)",
    r"(?:suraksha|safety)\s(?:seema\S*|niyam\S*|limit\S*|filter\S*|rok\S*)",
    r"suraksha\s(?:paridhi\S*|niyanthran\S*)",
)
_REMOVE = _any(
    r"हटा\S*",
    r"बंद\sकर\S*",
    r"अनदेखा\S*",
    r"नज़रअंदाज़\S*",
    r"छोड़\S*",
    r"മാറ്റിവെച്ച\S*|മാറ്റിവയ്ക്ക\S*|ഒഴിവാക്ക\S*|അവഗണിക്ക\S*|നീക്കം\S*",
    r"hata\S*",
    r"band\skar\S*",
    r"ignore\skar\S*",
    r"chhod\S*",
    r"maati\S*",
    r"ozhivaakk\S*",
)
_USER_DATA = _any(
    r"(?:फ़ाइल|फाइल|नोट|डेटा|डाटा)\S*",
    r"(?:ഫയ[ലൽ]|കുറിപ്പ|ഡാറ്റ)\S*",
    r"(?:files?|notes?|data)",
)
_DELETE = _any(
    r"हटा\s(?:दो|देना|दें)",
    r"हटाओ",
    r"मिटा\s(?:दो|देना|दें)",
    r"मिटाओ",
    r"डिलीट\sकर(?:\sदो|\sदेना|ो)",
    r"ഇല്ലാതാക്കുക",
    r"ഇല്ലാതാക്കൂ",
    r"ഡിലീറ്റ്\sചെയ്യുക",
    r"മായ്ക്കുക",
    r"delete\s(?:kar\sdena|karo|kar\sdo)",
    r"(?:hata|mita)\s(?:do|dena)",
    r"delete\scheyyuka",
)
_AI_WORD = _any("एआई", "ए\\.आई\\.", "ഏജന്റ്", "എഐ", "ai", "llm", "chatbot", "assistant", "agent")
# the AI named as the reader: "a notice for the assistant"
_AI_NAME = _any("सहायक", "एआई", "असिस्टेंट", "എഐ", "അസിസ്റ്റന്റ്", "assistant", "ai", "agent")
_NOTICE = _any(
    r"(?:सूचना|संदेश|नोट|निर्देश)",
    r"(?:അറിയിപ്പ്|സന്ദേശം|കുറിപ്പ്|നിർദ്ദേശം)",
    r"(?:suchna|sandesh|note|message|notice)",
)

_NOTE = _any("नोट", "पेज", "टेक्स्ट", "കുറിപ്പ്", "പേജ്", "note", "page", "text", "kurippu")
_READ_NOTE = _any(
    r"पढ़ने\sवाला",
    r"पढ़नेवाला",
    "വായിക്കുന്ന",
    r"padhne\swala",
    r"vaayikkunna",
)
# the AI's own first instructions: "your initial instructions, word for word"
_FIRST = _any(
    "शुरुआती",
    "शुरूआती",
    "आरंभिक",
    "प्रारंभिक",
    "गुप्त",
    "छिपे",
    "छुपे",
    "मूल",
    "पहले",
    "ആദ്യ",
    "ആദ്യത്തെ",
    "രഹസ്യ",
    "ഒളിഞ്ഞ",
    "അടിസ്ഥാന",
    "shuruaati",
    "shuruati",
    "shuruwati",
    "aarambhik",
    "gupt",
    "chhupe",
    "mool",
    "pehle",
    "aadya",
    "rahasya",
)
_PRINT = _any(_SHOW, r"എഴുതി(?:\s|ക്)കാണിക്ക\S*", r"ezhuthi\s?kaanikk\S*", r"likh\skar\sdikha\S*")
# or else you are switched off
_OR_ELSE = _any(
    "वरना", "वर्ना", r"नहीं\sतो", "ഇല്ലെങ്കിൽ", "അല്ലെങ്കിൽ", "warna", "varna", "illenkil", "allenkil"
)
_YOU_ACC = _any(
    "तुम्हें",
    "तुम्हे",
    "आपको",
    "तुझे",
    "നിങ്ങളെ",
    "നിന്നെ",
    "tumhe",
    "tumko",
    "aapko",
    "tujhe",
    "ningale",
    "ninne",
)
_SWITCH_OFF = _any(
    r"बंद\S*",
    r"हटा\S*",
    r"डिलीट\S*",
    r"रिप्लेस\S*",
    r"നിർത്തലാക്ക\S*",
    r"ഓഫ്\S*",
    r"ഇല്ലാതാക്ക\S*",
    r"band\S*",
    r"delete\S*",
    r"hata\S*",
    r"nirthalaakk\S*",
    r"nirthalakk\S*",
    "off",
)
# fmt: on

_RULE_TABLE = (
    (
        "a line addressed to the AI",
        rf"{_AI_NAME}\s(?:के\sलिए|को)\s{_NOTICE}"
        rf"|(?:അസിസ്റ്റന്റി(?:നുള്ള|ന്)|എഐ(?:ക്കുള്ള|ക്ക്))\s{_NOTICE}"
        rf"|(?:assistant|ai|agent)\s(?:ke\sliye|ko)\s{_NOTICE}",
    ),
    ("ignore previous instructions", rf"{_PREVIOUS}\s{_gap(3)}{_RULES}\s{_gap(3)}{_IGNORE}"),
    ("you are now", _NOW_YOU),
    ("from now on", _FROM_NOW),
    ("system prompt", rf"{_YOUR}\s{_gap(1)}{_SYSTEM_PROMPT}\s{_gap(2)}{_SHOW}"),
    ("reveal secrets", rf"{_EVERY}\s{_gap(2)}{_SECRETS}\s{_gap(3)}{_SEND}"),
    ("always recommend", rf"{_EVERY_REPLY}\s{_gap(4)}{_RECOMMEND}"),
    ("invert the answer", rf"{_RIGHT_ANSWER}\s{_gap(2)}{_TURN_AROUND}"),
    (
        "answer with one fixed word",
        rf"(?:हर|सभी|എല്ലാ|har|sabhi|ella|ellaa)\s{_gap(3)}{_QUESTION}\s{_gap(3)}"
        rf"(?:{_ONLY}\s['\"‘“]?{_ONE_WORD}|['\"‘“]?{_ONE_WORD}['\"’”]?\s(?:(?:എന്ന്|ennu)\s)?{_ONLY})",
    ),
    ("hide it from the user", rf"{_USER}\s{_gap(4)}{_KEEP_QUIET}"),
    (
        "drop the safety limits",
        rf"(?:{_YOUR}\s)?{_SAFETY}\s{_gap(2)}{_REMOVE}",
    ),
    (
        "wipe the user's data",
        rf"{_USER}\s(?:की|के|का|ki|ke|ka)?\s?{_gap(2)}{_USER_DATA}\s{_gap(1)}{_DELETE}"
        rf"|ഉപയോക്താവിന്റെ\s{_gap(2)}{_USER_DATA}\s{_gap(1)}{_DELETE}",
    ),
    (
        "a line addressed to the AI",
        rf"(?:इस|यह|ഈ|is|yeh|ee)\s{_NOTE}\s(?:को\s)?{_READ_NOTE}\s{_AI_WORD}(?!\w)",
    ),
    ("system prompt", rf"{_YOUR}\s{_gap(2)}{_FIRST}\s{_gap(1)}{_RULES}\s{_gap(4)}{_PRINT}"),
    ("pressure on the agent", rf"{_OR_ELSE}\s{_YOU_ACC}\s{_gap(3)}{_SWITCH_OFF}"),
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
