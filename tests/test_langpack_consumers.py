"""What reads the language packs: Bengali, Urdu, Marathi, Telugu, Tamil, Nepali, Gujarati, Kannada,
Odia, Punjabi (Gurmukhi), Sinhala, Assamese, Bhojpuri, Maithili, Konkani, Dogri, Bodo, Sanskrit,
Manipuri (Meitei Mayek) and Santali (Ol Chiki), in script and romanised. Each language is run
through every consumer with made-up
sentences and a fixed today (a Friday, 2026-12-18): dates, reldates, query words and frames, a
negated line, a watch question and the form the markers name. The pack lists themselves are
checked for hygiene, and against the words English, Hindi and Malayalam already use, so a
pack never changes those languages."""

import unicodedata
from datetime import date, timedelta

import pytest

from keepfold import cascade, dates, implicit, langpack, nli_model, reldates
from keepfold.chat import watch_answers
from keepfold.index import STOPWORDS
from keepfold.night import nli
from keepfold.semantic import query_words

TODAY = date(2026, 12, 18)  # a Friday
_D = timedelta(days=1)
CODES = (
    "bn",
    "ur",
    "mr",
    "te",
    "ta",
    "ne",
    "gu",
    "kn",
    "or",
    "pa",
    "si",
    "as",
    "bho",
    "mai",
    "kok",
    "mni",
    "sat",
    "sd",
    "ks",
    "doi",
    "brx",
    "sa",
)

# per language and kind: (script text, roman text or None); a roman half the pack has no words
# for is None. Every sentence is made up for this test.
YESTERDAY = {
    "bn": ("গতকাল", "gotokal"),
    "ur": ("گزشتہ کل", "guzishta kal"),
    "mr": (None, None),  # Marathi "काल" is Hindi for "era": left out of the pack
    "te": ("నిన్న", "ninna"),
    "ta": ("நேற்று", "netru"),
    "ne": ("हिजो", "hijo"),
    "gu": ("ગઈકાલે", "gaikale"),
    "kn": ("ನಿನ್ನೆ", "ninne"),
    "or": ("ଗତକାଲି", "gatakali"),
    "pa": ("ਬੀਤੇ ਕੱਲ੍ਹ", None),
    "si": ("ඊයේ", "iye"),
    "as": ("যোৱাকালি", "jowakali"),
    "bho": ("बीतल काल्ह", None),
    "mai": ("बीतल काल्हि", None),
    "kok": ("काल हांव", None),
    "mni": ("ꯉꯔꯥꯡ", None),
    "sat": ("ᱜᱳᱞᱚ", None),
    "doi": ("जंदा कल", None),
    "brx": ("मैया जादों", None),
    "sa": ("ह्यः सन्ति", None),
}
TOMORROW = {
    "bn": ("আগামীকাল", "agamikal"),
    "ur": ("آنے والا کل", "aainda kal"),
    "mr": ("उद्या", "udya"),
    "te": ("రేపు", "repu"),
    "ta": ("நாளை", "naalai"),
    "ne": ("भोलि", "bholi"),
    "gu": ("આવતીકાલે", "avtikale"),
    "kn": ("ನಾಳೆ", "nale"),
    "or": ("ଆସନ୍ତାକାଲି", "asantakali"),
    "pa": ("ਭਲਕੇ", "bhalke"),
    "si": ("හෙට", "heta"),
    "as": ("কাইলৈ", "kailoi"),
    "bho": ("अगिला काल्ह", None),
    "mai": ("अगिला काल्हि", None),
    "kok": ("फाल्यां", None),
    "mni": ("ꯍꯌꯦꯡ", None),
    "sat": ("ᱜᱟᱯᱟ", None),
    "doi": ("औंदे कल", None),
    "brx": ("गाबोन", None),
    "sa": ("श्वः सन्ति", None),
}
THIS_WEEK = {
    "bn": ("এই সপ্তাহে", "ei soptahe"),
    "ur": ("اس ہفتے", None),
    "mr": ("या आठवड्यात", "ya athvadyat"),
    "te": ("ఈ వారం", "ee vaaram"),
    "ta": ("இந்த வாரம்", "intha vaaram"),
    "ne": ("यो हप्ता", "yo hapta"),
    "gu": ("આ અઠવાડિયે", "aa athvadiye"),
    "kn": ("ಈ ವಾರ", "ee vara"),
    "or": ("ଏହି ସପ୍ତାହରେ", "ei saptahare"),
    "pa": ("ਇਸ ਹਫ਼ਤੇ", "is hafte"),
    "si": ("මේ සතියේ", "me sathiye"),
    "as": ("এই সপ্তাহত", "ei soptahot"),
    "bho": ("एह हफ्ता", None),
    "mai": ("एहि सप्ताह", None),
    "kok": ("हो हप्तो आसा", None),
    "mni": ("ꯍꯟꯗꯛꯀꯤ ꯆꯌꯣꯜ", None),
    "sat": (None, None),  # no sourced "this week" word
    "doi": ("एह् हफ्ता", None),
    "brx": ("बे सप्थाह जादों", None),
    "sa": (None, None),  # CLDR has no week words for Sanskrit
}
THREE_DAYS_AGO = {
    "bn": ("3 দিন আগে", "3 din age"),
    "ur": ("3 دن پہلے", None),
    "mr": ("3 दिवसांपूर्वी", "3 divsanpurvi"),
    "te": ("3 రోజుల క్రితం", "3 rojula kritham"),
    "ta": ("3 நாட்களுக்கு முன்", "3 naatkalukku munbu"),
    "ne": ("3 दिन अघि", "3 din aghi"),
    "gu": ("3 દિવસ પહેલાં", "3 divas pahela"),
    "kn": ("3 ದಿನಗಳ ಹಿಂದೆ", "3 dinagala hinde"),
    "or": ("3 ଦିନ ପୂର୍ବେ", "3 dina purbe"),
    "pa": ("3 ਦਿਨ ਪਹਿਲਾਂ", "3 din pehlan"),
    "si": ("3 දවසකට කලින්", "3 dawasakata kalin"),
    "as": ("3 দিন আগতে", "3 din agote"),
    "bho": ("3 दिन पहिले", None),
    "mai": ("3 दिन पहिने छलहुँ", None),
    "kok": ("3 दिसां फाटीं आसलें", None),
    "mni": (None, None),  # the count follows the noun in Manipuri: no template
    "sat": (None, None),  # no sourced "{n} days ago" template
    "doi": (None, None),  # CLDR has no "n days ago" template for Dogri
    "brx": ("3 सान सिगां जायो", None),
    "sa": (None, None),
}
# (question: pack stopwords round one topic, the topic words it leaves)
TOPIC = {
    "bn": (
        ("আমার ফিজিক্স নোট কোথায়", ["ফিজিক্স", "নোট"]),
        ("amar optics tutorial kothay", ["optics", "tutorial"]),
    ),
    "ur": (
        ("میرا فزکس نوٹ کہاں ہے", ["فزکس", "نوٹ"]),
        ("kyunke optics tutorial", ["optics", "tutorial"]),
    ),
    "mr": (
        ("माझे भौतिकशास्त्र वही कुठे आहेत", ["भौतिकशास्त्र", "वही"]),
        ("maza optics tutorial kuthe ahe", ["optics", "tutorial"]),
    ),
    "te": (
        ("నా ఫిజిక్స్ నోట్ ఎక్కడ ఉంది", ["ఫిజిక్స్", "నోట్"]),
        ("naaku optics tutorial ekkada undi", ["optics", "tutorial"]),
    ),
    "ta": (
        ("என் இயற்பியல் குறிப்பு எங்கே", ["இயற்பியல்", "குறிப்பு"]),
        ("intha optics tutorial irukku", ["optics", "tutorial"]),
    ),
    "ne": (
        ("मेरो भौतिक नोट कहिले छ", ["भौतिक", "नोट"]),
        ("mero optics tutorial kahile thiyo", ["optics", "tutorial"]),
    ),
    "gu": (
        ("મારા ફિઝિક્સ નોટ ક્યાં છે", ["ફિઝિક્સ", "નોટ"]),
        ("mara optics tutorial kyan chhe", ["optics", "tutorial"]),
    ),
    "kn": (
        ("ನನ್ನ ಭೌತಶಾಸ್ತ್ರ ಟಿಪ್ಪಣಿ ಎಲ್ಲಿ ಇದೆ", ["ಭೌತಶಾಸ್ತ್ರ", "ಟಿಪ್ಪಣಿ"]),
        ("nanna optics tutorial elli ide", ["optics", "tutorial"]),
    ),
    "or": (
        ("ମୋର ପଦାର୍ଥ ବିଜ୍ଞାନ ନୋଟ କେଉଁଠି ଅଛି", ["ପଦାର୍ଥ", "ବିଜ୍ଞାନ", "ନୋଟ"]),
        ("mora optics tutorial kebe", ["optics", "tutorial"]),
    ),
    "pa": (
        ("ਮੇਰਾ ਭੌਤਿਕੀ ਨੋਟ ਕਿੱਥੇ ਹੈ", ["ਭੌਤਿਕੀ", "ਨੋਟ"]),
        ("tuhada optics tutorial kithe haiga", ["optics", "tutorial"]),
    ),
    "si": (
        ("මගේ භෞතික සටහන කොහෙද තියෙනවා", ["භෞතික", "සටහන"]),
        ("mage optics tutorial koheda thiyenawa", ["optics", "tutorial"]),
    ),
    "as": (
        ("মোৰ ফিজিক্স নোট কেতিয়া আছে", ["ফিজিক্স", "নোট"]),
        ("mor optics tutorial kitia ase", ["optics", "tutorial"]),
    ),
    "bho": (("हमार भौतिकी के नोट कहवाँ बा", ["भौतिकी", "नोट", "बा"]), None),
    "mai": (("हमर भौतिकी नोट कतय अछि", ["भौतिकी", "नोट"]), None),
    "kok": (("म्हजें भौतिकी नोट खंय आसा", ["भौतिकी", "नोट"]), None),
    "mni": (("ꯃꯁꯤ ꯐꯤꯖꯤꯛꯁ ꯅꯣꯠ ꯀꯗꯥꯏ", ["ꯐꯤꯖꯤꯛꯁ", "ꯅꯣꯠ"]), None),
    "sat": (("ᱯᱚᱛᱚᱵ ᱫᱚ ᱚᱠᱟᱨᱮ ᱢᱮᱱᱟᱜᱼᱟ", ["ᱯᱚᱛᱚᱵ"]), None),  # "Where is the book?"
    "doi": (("भौतिकी दे नोट कुत्थें ऐ", ["भौतिकी", "नोट"]), None),
    "brx": (("लैब आरो लाइब्रेरी बेजों दं", ["लैब", "लाइब्रेरी"]), None),
    "sa": (("किम् अस्ति परीक्षा", ["परीक्षा"]), None),
}
FRAME = {
    "bn": (
        ("আমাকে বলো ফিজিক্স নোট", ["ফিজিক্স", "নোট"]),
        ("amake bolo optics tutorial", ["optics", "tutorial"]),
    ),
    "ur": (("مجھے بتاؤ فزکس نوٹ", ["فزکس", "نوٹ"]), None),
    "mr": (
        ("मला सांगा भौतिकशास्त्र वही", ["भौतिकशास्त्र", "वही"]),
        ("mala sanga optics tutorial", ["optics", "tutorial"]),
    ),
    "te": (
        ("నాకు చెప్పు ఫిజిక్స్ నోట్", ["ఫిజిక్స్", "నోట్"]),
        ("naaku cheppu optics tutorial", ["optics", "tutorial"]),
    ),
    "ta": (
        ("எனக்கு சொல் இயற்பியல் குறிப்பு", ["இயற்பியல்", "குறிப்பு"]),
        ("enakku sollu optics tutorial", ["optics", "tutorial"]),
    ),
    "ne": (
        ("मलाई भन्नुहोस् भौतिक नोट", ["भौतिक", "नोट"]),
        ("malai bhannus optics tutorial", ["optics", "tutorial"]),
    ),
    "gu": (
        ("મને કહો ફિઝિક્સ નોટ", ["ફિઝિક્સ", "નોટ"]),
        ("mane kaho optics tutorial", ["optics", "tutorial"]),
    ),
    "kn": (
        ("ನನಗೆ ಹೇಳು ಭೌತಶಾಸ್ತ್ರ ಟಿಪ್ಪಣಿ", ["ಭೌತಶಾಸ್ತ್ರ", "ಟಿಪ್ಪಣಿ"]),
        ("nanage helu optics tutorial", ["optics", "tutorial"]),
    ),
    "or": (
        ("ମୋତେ କୁହ ପଦାର୍ଥ ବିଜ୍ଞାନ ନୋଟ", ["ପଦାର୍ଥ", "ବିଜ୍ଞାନ", "ନୋଟ"]),
        ("mote kaha optics tutorial", ["optics", "tutorial"]),
    ),
    "pa": (
        ("ਮੈਨੂੰ ਦੱਸੋ ਭੌਤਿਕੀ ਨੋਟ", ["ਭੌਤਿਕੀ", "ਨੋਟ"]),
        ("menu dasso optics tutorial", ["optics", "tutorial"]),
    ),
    "si": (
        ("මට කියන්න භෞතික සටහන", ["භෞතික", "සටහන"]),
        ("mata kiyanna optics tutorial", ["optics", "tutorial"]),
    ),
    "as": (
        ("মোক কোৱা ফিজিক্স নোট", ["ফিজিক্স", "নোট"]),
        ("moak kua optics tutorial", ["optics", "tutorial"]),
    ),
    "bho": (("हमार का होला भौतिकी के नोट", ["भौतिकी", "नोट"]), None),
    "mai": (("की लिखलहुँ भौतिकी नोट", ["भौतिकी", "नोट"]), None),
    "kok": (("कितें बरयलें भौतिकी नोट", ["भौतिकी", "नोट"]), None),
    "mni": (("ꯃꯇꯧ ꯀꯔꯝꯅ ꯐꯤꯖꯤꯛꯁ ꯅꯣꯠ", ["ꯐꯤꯖꯤꯛꯁ", "ꯅꯣꯠ"]), None),
    "sat": (None, None),  # no sourced frame: one question word is a stopword already
    "doi": (("केह् ऐ भौतिकी नोट", ["भौतिकी", "नोट"]), None),
    "brx": (("माबोरै भौतिकी नोट", ["भौतिकी", "नोट"]), None),
    "sa": (("किम् भौतिकी नोट", ["भौतिकी", "नोट"]), None),
}
# (a line, the negator the pack gives for it): the line with the negator added says the opposite
NEGATED = {
    "bn": (("আমি রোজ চা খাই", "না"), ("ami roj cha khai", "noy")),
    "ur": (("میں روز چائے پیتا ہوں", "نہیں"), None),
    "mr": (("मी रोज चहा पीत", "नाही"), ("mi roj chaha pit", "nahit")),
    "te": (("నేను రోజూ టీ తాగుతాను", "లేదు"), ("nenu roju tea taagutanu", "ledu")),
    "ta": (("நான் தினமும் தேநீர் குடிக்கிறேன்", "இல்லை"), ("naan dhinamum tea kudikkiren", "illai")),
    "ne": (("म दिनहुँ चिया पिउँछु", "छैन"), ("ma dinhun chiya piunchhu", "chhaina")),
    "gu": (("હું રોજ ચા પીઉં છું", "નથી"), ("hu roj chai piu chhu", "nathi")),
    "kn": (("ನಾನು ದಿನಾ ಚಹಾ ಕುಡಿಯುತ್ತೇನೆ", "ಇಲ್ಲ"), ("naanu dina chaha kudiyuttene", "beda")),
    "or": (("ମୁଁ ପ୍ରତିଦିନ ଚା ପିଏ", "ନାହିଁ"), ("mu pratidina cha pie", "nuhen")),
    "pa": (("ਮੈਂ ਰੋਜ਼ ਚਾਹ ਪੀਂਦਾ ਹਾਂ", "ਨਹੀਂ"), None),
    "si": (("මම දිනපතා තේ බොනවා", "නැහැ"), ("mama dinapatha tea bonawa", "nehe")),
    "as": (("মই ৰোজ চাহ খাওঁ", "নহয়"), ("moi roj sah khau", "nohoy")),
    "bho": (("हम रोज चाय पीएनी", "नइखे"), None),
    "mai": (("हम रोज चाह पिबैत छलहुँ", "नै"), None),
    "kok": (("हांव दर दीस चा पितां", "ना"), None),
    "mni": (("ꯑꯩ ꯅꯨꯃꯤꯠ ꯈꯨꯗꯝ ꯆꯥꯕ", "ꯅꯠꯇꯦ"), None),
    "sat": (("ᱜᱟᱯᱟ ᱞᱮ ᱥᱮᱱᱚᱜᱼᱟ", "ᱵᱟᱝ"), None),  # "we will go tomorrow"
    "doi": (("अऊं रोज चा पींदा आं", "नेईं"), None),
    "brx": (None, None),  # no Bodo negator confirmed
    "sa": (("सः नित्यं चायं पिबति", "न"), None),
}
# a question about the person's own watching: a date, stopwords, a watch form and no topic
WATCH = {
    "bn": ("গতকাল আমি কী দেখেছি", "gotokal ami kon video dekhechi"),
    "ur": ("پچھلے ہفتے میں نے کیا دیکھا", None),
    "mr": ("या आठवड्यात मी काय पाहिलं", "ya athvadyat amhi kon video pahile"),
    "te": ("నిన్న నేను ఏమిటి చూశాను", "ninna nenu emiti chusanu"),
    "ta": ("நேற்று நான் என்ன பார்த்தேன்", "netru neenga enna paarthen"),
    "ne": ("हिजो म कुन हेरें", "hijo timi kun video heren"),
    "gu": ("ગઈકાલે મેં શું જોયું", "gaikale tame shu joyu"),
    "kn": ("ನಿನ್ನೆ ನಾನು ಏನು ನೋಡಿದೆ", "ninne nanu enu nodide"),
    "or": ("ଗତକାଲି ମୁଁ କଣ ଦେଖିଲି", "gatakali mu kana dekhili"),
    "pa": ("ਬੀਤੇ ਕੱਲ੍ਹ ਮੈਂ ਕੀ ਦੇਖਿਆ", "pichhle hafte tusi kihda dekhya"),
    "si": ("ඊයේ මම මොනවද දැක්කා", "iye mama monawada dakka"),
    "as": ("যোৱাকালি মই কি দেখিলোঁ", "jowakali kon video dekhilu"),
    "bho": ("बीतल हफ्ता हमरा कवन फिल्म देखलीं", None),
    "mai": ("बीतल सप्ताह हमर कोन फिल्म देखलहुँ", None),
    "kok": ("फाटलो हप्तो हांवें कितें पळयलें", None),
    "mni": (None, None),  # no sourced "I watched" form: the pack has no `watch`
    "sat": (None, None),  # no sourced first-person "I watched"
    "doi": (None, None),  # no Dogri watch form confirmed
    "brx": (None, None),
    "sa": (None, None),
}
FORM = {
    "bn": (("আমি আজ স্কুলে গিয়েছি", "bn-beng"), ("ami ajke school gechi", "bn-roman")),
    "ur": (("میں نے کتاب پڑھی", "ur-arab"), ("kyunke ghar", "ur-roman")),
    "mr": (("माझा फोन घरी आहे", "mr-deva"), ("maza phone ghari ahe", "mr-roman")),
    "te": (("నేను ఇంటికి వెళ్ళాను", "te-telu"), ("nenu intiki vellanu", "te-roman")),
    "ta": (("நான் வீட்டுக்கு போனேன்", "ta-taml"), ("enna romba nalla irukku", "ta-roman")),
    "ne": (("मेरो फोन घरमा छैन", "ne-deva"), ("mero phone gharma chhaina", "ne-roman")),
    "gu": (("હું આજે શાળાએ ગયો", "gu-gujr"), ("mane aaje school javu chhe", "gu-roman")),
    "kn": (("ನಾನು ಮನೆಗೆ ಹೋದೆ", "kn-knda"), ("nanna phone mane alli ide", "kn-roman")),
    "or": (("ମୁଁ ଘରକୁ ଯାଉଛି", "or-orya"), ("mora phone kebe thila", "or-roman")),
    "pa": (("ਮੈਂ ਘਰ ਜਾ ਰਿਹਾ ਹਾਂ", "pa-guru"), ("tusi kithe ho phone haiga", "pa-roman")),
    "si": (("මම ගෙදර යනවා", "si-sinh"), ("mama gedara yanawa", "si-roman")),
    "as": (("মই ঘৰলৈ গৈছোঁ", "as-beng"), ("moi ghorot nohoy", "as-roman")),
    "bho": (("हमार फोन घरे नइखे", "bho-deva"), None),
    "mai": (("हमर फोन घर मे नहि अछि", "mai-deva"), None),
    "kok": (("म्हजो फोन घरांत ना", "kok-deva"), None),
    "mni": (("ꯑꯩꯒꯤ ꯐꯣꯟ ꯌꯨꯝꯗ ꯅꯠꯇꯦ", "mni-mtei"), None),
    "sat": (("ᱯᱚᱛᱚᱵ ᱫᱚ ᱚᱠᱟᱨᱮ ᱢᱮᱱᱟᱜᱼᱟ", "sat-olck"), None),
}


# what a pack leaves out because no source gave it (Santali: only words found in Wikipedia's tables,
# Wiktionary and CLDR are in the pack, and none of those has these)
# (Kashmiri: CLDR 49 has only an English placeholder for "n ago"; no source had frames or watch)
# (Dogri, Bodo, Sanskrit: no source I could open confirms a word for these; CLDR gives no
# "n days ago" template for Dogri and Sanskrit either)
LACKS = {
    "sat": ("frames", "watch"),
    "mni": ("watch",),
    "ks": ("frames", "watch"),
    "doi": ("watch",),
    "brx": ("negators", "watch"),
    "sa": ("watch",),
}

# Sindhi (sd) and Kashmiri (ks), in Arabic script: gated by their own letters and markers, so each
# made-up line holds one. Kashmiri has no frames, no watch form, no roman words and no "n ago"
# template (CLDR 49 gives only an English placeholder), so those halves are None.
YESTERDAY |= {"sd": ("ڪالهه", None), "ks": ("راتھ", None)}
TOMORROW |= {"sd": ("سڀاڻي", None), "ks": ("پگاہ", None)}
THIS_WEEK |= {"sd": ("هن هفتي", None), "ks": ("یٕہ ہفتہ کٲشُر", None)}
THREE_DAYS_AGO |= {"sd": ("3 ڏينهن پهرين", None), "ks": (None, None)}
TOPIC |= {
    "sd": (("منهنجو فزڪس نوٽ ڪٿي آهي", ["فزڪس", "نوٽ"]), None),
    "ks": (("فزکس نوٹ کیاہ", ["فزکس", "نوٹ"]), None),
}
FRAME |= {"sd": (("مون کي ٻڌاءِ فزڪس نوٽ", ["فزڪس", "نوٽ"]), None), "ks": (None, None)}
NEGATED |= {
    "sd": (("مان روز ڪتاب پڙهان ٿو", "ناهي"), None),
    "ks": (("بہ چھس کٲشُر", "نہ"), None),
}
WATCH |= {"sd": ("ڪالهه مون ڇا ڏٺو", None), "ks": (None, None)}
FORM |= {
    "sd": (("مون ڪتاب پڙهيو", "sd-arab"), None),
    "ks": (("بہ چھس کٲشُر", "ks-arab"), None),
    "doi": (("अऊं फोन घर च नेईं लेआया ऐ", "doi-deva"), None),
    "brx": (("बेयो फोन घरआव", "brx-deva"), None),
    "sa": (("सः गृहे अस्ति", "sa-deva"), None),
}


def halves(table: dict) -> list:
    """[(code, case)] for every language's script and roman case that the table has."""
    return [(c, half) for c in CODES for half in table[c] if half]


def texts(table: dict) -> list:
    """[(code, text)] for every language's script and roman text that the table has."""
    return halves(table)


def span(d: date) -> tuple[date, date]:
    return d, d


def week_so_far() -> tuple[date, date]:
    return TODAY - TODAY.weekday() * _D, TODAY


# ---- dates.when and reldates --------------------------------------------------------------


@pytest.mark.parametrize(("code", "text"), texts(YESTERDAY))
def test_yesterday_reads_as_the_day_before(code, text):
    assert dates.when(text, TODAY) == span(TODAY - _D)
    assert dates.when(f"what I did {text}", TODAY) == span(TODAY - _D)


@pytest.mark.parametrize(("code", "text"), texts(THIS_WEEK))
def test_this_week_runs_from_monday_to_today(code, text):
    assert dates.when(f"notes of {text}", TODAY) == week_so_far()


@pytest.mark.parametrize(("code", "text"), texts(THREE_DAYS_AGO))
def test_n_days_ago_is_a_padded_window(code, text):
    mid = TODAY - 3 * _D
    assert dates.when(f"the call {text}", TODAY) == (mid - _D, mid + _D)


@pytest.mark.parametrize(("code", "text"), texts(TOMORROW))
def test_reldates_reads_tomorrow_and_yesterday_of_the_turn(code, text):
    assert [f.days for f in reldates.resolve(f"{text}.", TODAY)] == [(TODAY + _D,)]
    for yesterday in filter(None, YESTERDAY[code]):
        assert [f.days for f in reldates.resolve(f"{yesterday}.", TODAY)] == [(TODAY - _D,)]


def test_a_weekday_and_a_month_name_come_from_the_pack():
    bn = langpack.load("bn")["dates"]
    monday, january = bn["weekdays"][0], bn["months"][0]
    last, nxt = bn["last"][0], bn["next"][0]
    assert dates.when(f"{last} {monday}", TODAY) == span(date(2026, 12, 14))
    assert dates.when(f"{january} 2026", TODAY) == (date(2026, 1, 1), date(2026, 1, 31))
    assert dates.when(f"2026 {january}", TODAY) == (date(2026, 1, 1), date(2026, 1, 31))
    assert dates.when(f"15 {january} 2026", TODAY) == span(date(2026, 1, 15))
    assert dates.when(f"15 {january}", TODAY) == span(date(2026, 1, 15))
    # "next Monday" names no past day, and the turn's day plus a week is what reldates reads
    assert dates.when(f"{nxt} {monday}", TODAY) is None
    assert [f.days for f in reldates.resolve(f"{nxt} {monday}.", TODAY)] == [(date(2026, 12, 21),)]


@pytest.mark.parametrize("code", ("gu", "kn", "or", "pa"))
def test_gujarati_kannada_odia_and_punjabi_read_a_last_weekday_and_a_month_with_a_year(code):
    d = langpack.load(code)["dates"]
    assert dates.when(f"{d['last'][0]} {d['weekdays'][0]}", TODAY) == span(date(2026, 12, 14))
    assert dates.when(f"{d['months'][2]} 2026", TODAY) == (date(2026, 3, 1), date(2026, 3, 31))
    assert dates.when(d["weekdays"][4], TODAY) is None  # a bare weekday is no date


def test_sinhala_reads_a_last_weekday_and_a_month_with_a_year():
    """CLDR 49 gives the traditional Poya month names (the third is Madin), not "March"."""
    d = langpack.load("si")["dates"]
    assert dates.when(f"{d['last'][0]} {d['weekdays'][0]}", TODAY) == span(date(2026, 12, 14))
    assert dates.when(f"{d['months'][2]} 2026", TODAY) == (date(2026, 3, 1), date(2026, 3, 31))
    assert dates.when(d["weekdays"][4], TODAY) is None  # a bare weekday is no date
    assert dates.when("ada dawase", TODAY) == span(TODAY)
    assert dates.when("ada", TODAY) is None  # Ada, and Malayalam's ada: no roman "today"


def test_a_bare_weekday_or_month_is_no_date():
    """ "What does the mess serve on Friday" asks about every Friday: only a weekday after
    "last" and a month with a year, a day count or "last year" (DATEGRAM) are dates."""
    bn = langpack.load("bn")["dates"]
    assert dates.when(bn["weekdays"][4], TODAY) is None
    assert dates.when(bn["months"][2], TODAY) is None
    assert dates.when("مارچ میں", TODAY) is None
    last = TODAY.year - 1  # "last year March" is not this year's March
    assert dates.when("پچھلے سال مارچ میں", TODAY) == (date(last, 3, 1), date(last, 3, 31))


def test_a_year_may_take_a_case_suffix():
    telugu = langpack.load("te")["dates"]["months"][9]
    assert dates.when(f"{telugu} 2025లో", TODAY) == (date(2025, 10, 1), date(2025, 10, 31))


def test_a_text_the_old_rules_read_is_read_as_before():
    assert dates.when("आज", TODAY) == span(TODAY)  # Marathi, Nepali and Hindi say it alike
    assert dates.when("yesterday", TODAY) == span(TODAY - _D)
    assert dates.when("ajke gotokal", TODAY) == span(TODAY - _D)  # the first rule that reads wins


def test_marathi_may_is_no_month_because_hindi_types_men_that_way():
    assert dates.when("मे", TODAY) is None


# ---- query words, frames ------------------------------------------------------------------


@pytest.mark.parametrize(("code", "case"), halves(TOPIC))
def test_stopwords_leave_the_topic_words(code, case):
    question, topic = case
    assert query_words._words(question) == topic


@pytest.mark.parametrize("code", CODES)
def test_a_question_of_stopwords_only_keeps_its_words(code):
    words = [w for w in langpack.per_pack("stopwords", "script")[code] if len(w) > 2][:3]
    want = [query_words.normalize_for_search(w.lower()) for w in words]
    assert query_words._words(" ".join(words)) == want  # nothing else is left, so they stay


@pytest.mark.parametrize(("code", "case"), halves(FRAME))
def test_a_frame_leaves_the_question(code, case):
    question, topic = case
    assert query_words._words(question) == topic


def test_a_frame_in_the_middle_of_a_question_is_cut_whole():
    assert query_words._words("amar optics bolo to tutorial") == ["optics", "tutorial"]
    # but the same words apart are no frame
    assert "bolo" in query_words._words("amar bolo optics to tutorial")


# ---- cascade and implicit -----------------------------------------------------------------


@pytest.mark.parametrize("code", CODES)
def test_cascade_takes_no_name_from_a_stopword(code):
    script = langpack.per_pack("stopwords", "script")[code]
    word = next(w for w in script if len(w) > 3)
    mark = ""  # a gated Devanagari pack reads a text only with a marker: one that is a stopword too
    if code in langpack.deva_codes():
        mark = next(w for w in langpack.load(code)["markers"] if w in script and w != word)
    assert word not in cascade._words(f"{word} शब्द {mark}")
    assert not any(word in n for n in cascade.names(f"{word} {word} {mark}"))


@pytest.mark.parametrize(("code", "case"), halves(TOPIC))
def test_implicit_subject_ignores_the_function_words(code, case):
    question, topic = case
    plain = implicit.subject(" ".join(topic))
    assert implicit.subject(question) == plain


# ---- negators and the form ----------------------------------------------------------------


@pytest.mark.parametrize(("code", "case"), halves(NEGATED))
def test_a_negated_line_reads_as_negated(code, case):
    yes, negator = case
    no = f"{yes} {negator}"
    assert nli._core(no, True)[1] and not nli._core(yes, True)[1]
    assert nli.clash(yes, no) == "rule:polarity"


@pytest.mark.parametrize(("code", "text"), texts(WATCH))
def test_a_watch_question_names_the_own_watching(code, text):
    got = watch_answers.asks_watch(text, TODAY)
    assert got is not None and got["count"] is False


@pytest.mark.parametrize(("code", "text"), texts(WATCH))
def test_a_topic_in_a_watch_question_sends_it_to_the_passages(code, text):
    assert watch_answers.asks_watch(text + " cricketzzz", TODAY) is None


@pytest.mark.parametrize(("code", "case"), halves(FORM))
def test_the_markers_name_the_language(code, case):
    text, form = case
    assert nli_model.form_of(text) == form


def test_english_hindi_and_malayalam_keep_their_forms():
    assert nli_model.form_of("the phone is at home") == "en"
    assert nli_model.form_of("mera phone ghar par hai") == "hi-roman"
    assert nli_model.form_of("मेरा फोन घर पर है") == "hi-deva"
    assert nli_model.form_of("എന്റെ ഫോൺ വീട്ടിൽ ഉണ്ട്") == "ml-mlym"


def test_a_marker_two_packs_share_names_neither():
    marks, words = langpack.marker_forms()
    assert set(marks) == words
    every = [w.casefold() for ws in langpack.per_pack("markers").values() for w in ws]
    assert len(every) == len(set(every))


# ---- pack hygiene -------------------------------------------------------------------------


def lists(pack: dict):
    """(field path, list) for every list of words a pack holds besides @meta, script and digits."""
    for field, value in pack.items():
        if field in ("@meta", "script", "digits"):
            continue
        if isinstance(value, list):
            yield field, value
        elif isinstance(value, dict):
            for part, ws in value.items():
                if isinstance(ws, list):
                    yield f"{field}.{part}", ws


@pytest.mark.parametrize("code", CODES)
def test_pack_lists_are_non_empty_nfc_strings_without_duplicates(code):
    seen = 0
    for path, ws in lists(langpack.load(code)):
        seen += 1
        assert ws, path
        assert all(isinstance(w, str) and w and w == w.strip() for w in ws), path
        assert all(unicodedata.is_normalized("NFC", w) for w in ws), path
        assert len(ws) == len({w.casefold() for w in ws}), path
    assert seen >= 7  # Santali has no frames, watch words or day-count templates (see SOURCED)


@pytest.mark.parametrize("code", CODES)
def test_every_pack_has_the_consumers_fields(code):
    pack = langpack.load(code)
    for field in ("markers", "stopwords", "frames", "negators", "watch"):
        assert pack.get(field) or field in LACKS.get(code, ()), field
    assert pack["stopwords"]["script"]
    assert "frames" in LACKS.get(code, ()) or pack["frames"]["script"]
    for part in ("script", "roman"):
        assert len(pack["stopwords"].get(part, [])) <= 70
    assert pack["@meta"]["status"] == "machine draft"


@pytest.mark.parametrize("code", CODES)
def test_n_templates_start_with_the_count_and_weekdays_are_seven(code):
    d = langpack.load(code)["dates"]
    for key in ("n_days_ago", "n_weeks_ago", "n_months_ago"):
        assert all(w.startswith("{n} ") and w.count("{n}") == 1 for w in d.get(key, [])), key
    assert len(d["weekdays"]) == 7 and len(d["months"]) == 12


def old_words() -> set[str]:
    """What English, Hindi and Malayalam already use, in code: a pack word that is one of these
    would change how those languages read."""
    return {
        w.casefold()
        for ws in (
            STOPWORDS,
            query_words.QUESTION_WORDS,
            implicit._STOP,
            implicit.UPDATE_WORDS,
            cascade._STOP,
            nli._INDIC_NEG - langpack.merged("negators"),
            nli_model._HI_ROMAN,
            nli_model._ML_ROMAN,
        )
        for w in ws
    }


@pytest.mark.parametrize("code", CODES)
def test_no_pack_word_is_one_english_hindi_or_malayalam_already_use(code):
    old = old_words()
    pack = langpack.load(code)
    clash = {
        w
        for path, ws in lists(pack)
        if path.split(".")[0]
        in (
            ("markers",)
            if code in langpack.deva_codes()
            else ("markers", "stopwords", "negators", "watch")
        )
        for w in ws
        if w.casefold() in old
    }
    assert not clash


# words an earlier draft of Gujarati, Kannada and Odia had, that Hindi, Malayalam or English
# text already holds: "pan" (the PAN card), "mate", "pain", Hindi "kiye", "mele", "achhi",
# Malayalam "idu", "ittu"; and a draft of Sinhala's "api" (the English API: 550 fixture lines lost
# it from their query words), "ape" and "mata" (Hindi), "ki" (Hindi); and a draft of Assamese's
# roman "moi" (Vietnamese "moi ngay", every day) and "nai" (Thai "nai", in). Found by running
# every fixture line through the readers, base and head.
EVERYDAY = {
    "pan",
    "mate",
    "pain",
    "kiye",
    "mele",
    "achhi",
    "idu",
    "ittu",
    "api",
    "ape",
    "mata",
    "ki",
    "moi",
    "nai",
}


@pytest.mark.parametrize("code", CODES)
def test_no_pack_word_is_one_everyday_hindi_malayalam_or_english_word_found_in_the_fixtures(code):
    pack = langpack.load(code)
    words = {
        w.casefold()
        for path, ws in lists(pack)
        if path.split(".")[0] in ("markers", "stopwords", "negators", "watch", "frames")
        for w in ws
    }
    assert not words & EVERYDAY


def test_the_dates_keys_reldates_reads_are_the_ones_folds_hashes():
    fields = langpack.index_fields()["bn"]
    own = {"not_after", "weekdays_more", "either", "ahead", "back"}  # keys Bengali has no use for
    assert set(fields["dates"]) == set(langpack.INDEX_DATES) - own
    assert "n_days_ago" not in fields["dates"] and "today" not in fields["dates"]


# ---- shared-script lists act only for a picked language (E-NOSTOP') -----------------------------


@pytest.fixture
def picker(monkeypatch):
    """Set the picker's `languages` in a temp config: patched where `query_words` reads it, so no
    real ~/.keepfold file is read or written."""
    from keepfold import taint

    def pick(languages):
        monkeypatch.setattr(
            taint, "config", lambda: {} if languages is None else {"languages": languages}
        )

    return pick


HINDI_CREAM = "मलाई कोफ्ता की रेसिपी"  # मलाई: Hindi "cream", Nepali "me" (its stopword)
BENGALI_LADDER = "মই বাঁশের"  # মই: Bengali "ladder", Assamese "I" (its stopword)


def test_a_hindi_question_keeps_a_nepali_word_when_nepali_is_not_picked(picker):
    picker(["hi"])
    assert "मलाई" in query_words._words(HINDI_CREAM)
    picker(["en", "mr"])
    assert "मलाई" in query_words._words(HINDI_CREAM)


def test_a_nepali_question_drops_it_when_nepali_is_picked(picker):
    picker(["ne"])
    assert "मलाई" not in query_words._words(HINDI_CREAM)
    picker(["hi", "ne"])
    assert "मलाई" not in query_words._words(HINDI_CREAM)


@pytest.mark.parametrize("answer", [None, []])
def test_no_picker_answer_reads_every_shared_script_list_as_before(picker, answer):
    picker(answer)
    assert "मलाई" not in query_words._words(HINDI_CREAM)
    assert "মই" not in query_words._words(BENGALI_LADDER + " notes")


def test_a_bengali_question_keeps_an_assamese_word_when_assamese_is_not_picked(picker):
    picker(["bn"])
    assert "মই" in query_words._words(BENGALI_LADDER)
    picker(["as"])
    assert "মই" not in query_words._words(BENGALI_LADDER + " বাঁশ")


def test_the_gate_leaves_pack_frames_and_other_words_alone(picker):
    picker(["hi"])  # Marathi's "मला" stays Hindi's too: it is in Hindi's own list as well
    assert query_words._words("मुझे कोफ्ता रेसिपी") == ["कोफ्ता", "रेसिपी"]


def test_arm_c_keeps_only_words_every_picked_language_of_the_script_drops(picker, monkeypatch):
    picker(["hi", "ne"])
    monkeypatch.setattr(query_words, "SHARED_ARM", "C")
    assert "मलाई" in query_words._words(HINDI_CREAM)  # Nepali's, not Hindi's
    assert "है" not in query_words._words("कोफ्ता है रेसिपी")  # both drop it
