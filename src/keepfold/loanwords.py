"""SEARCH5/SQ3: a small HAND-MADE list of English loanwords students write in Hindi or Malayalam
script, so "radio" finds "रेडियो" and "റേഡിയോ" (and back) though the sound rules alone put them
apart ("ratio" and "retio"). `translit._latin` gives each listed script word its English word's
skeleton as well as its own, so both sides meet in the phonetic arm.

To add a word: one line, `english word: every spelling in script, space-separated`, the
variants too (chandrabindu or not, old and new Malayalam spellings). Nukta, ZWJ and ZWNJ are
folded on load, so one spelling covers its pointed forms. No dictionary is read; keep it to
words people really write in script.
"""

from keepfold.textnorm import normalize_for_search

_LIST = """
radio: रेडियो रेडिओ റേഡിയോ
phone: फोन फ़ोन ഫോൺ
gym: जिम ജിം
mobile: मोबाइल मोबाईल മൊബൈൽ
computer: कंप्यूटर कम्प्यूटर कंप्यूटर കമ്പ്യൂട്ടർ
laptop: लैपटॉप लैपटाप ലാപ്ടോപ്പ്
internet: इंटरनेट ഇന്റർനെറ്റ്
bus: बस ബസ്
train: ट्रेन ട്രെയിൻ
ticket: टिकट ടിക്കറ്റ്
doctor: डॉक्टर डाक्टर ഡോക്ടർ
hospital: हॉस्पिटल ഹോസ്പിറ്റൽ
school: स्कूल സ്കൂൾ
college: कॉलेज कालेज കോളേജ് കോളജ്
exam: एग्जाम इग्जाम എക്സാം
class: क्लास ക്ലാസ്
hostel: हॉस्टल होस्टल ഹോസ്റ്റൽ
canteen: कैंटीन कैन्टीन കാന്റീൻ
office: ऑफिस ऑफ़िस ഓഫീസ് ഓഫിസ്
bank: बैंक ബാങ്ക്
cricket: क्रिकेट ക്രിക്കറ്റ്
football: फुटबॉल फुटबाल ഫുട്ബോൾ
movie: मूवी മൂവി
cinema: सिनेमा സിനിമ
video: वीडियो വീഡിയോ
photo: फोटो ഫോട്ടോ
camera: कैमरा ക്യാമറ
tv: टीवी ടിവി
ac: एसी എസി
fan: फैन ഫാൻ
bike: बाइक ബൈക്ക്
car: कार കാർ
station: स्टेशन സ്റ്റേഷൻ
platform: प्लेटफॉर्म प्लेटफार्म പ്ലാറ്റ്ഫോം
police: पुलिस പോലീസ് പോലിസ്
report: रिपोर्ट റിപ്പോർട്ട്
project: प्रोजेक्ट പ്രോജക്ട്
file: फाइल ഫയൽ
email: ईमेल ഇമെയിൽ
message: मैसेज मेसेज മെസ്സേജ് മെസേജ്
teacher: टीचर ടീച്ചർ
student: स्टूडेंट സ്റ്റുഡന്റ്
bag: बैग ബാഗ്
book: बुक ബുക്ക്
test: टेस्ट ടെസ്റ്റ്
result: रिजल्ट റിസൾട്ട്
lab: लैब ലാബ്
library: लाइब्रेरी ലൈബ്രറി
notes: नोट्स നോട്ട്സ്
online: ऑनलाइन ഓൺലൈൻ
app: ऐप ആപ്പ്
game: गेम ഗെയിം
hotel: होटल ഹോട്ടൽ
bill: बिल ബിൽ
card: कार्ड കാർഡ്
charger: चार्जर ചാർജർ
battery: बैटरी ബാറ്ററി
pizza: पिज्जा पिज़्ज़ा പിസ്സ
lunch: लंच ലഞ്ച്
engineer: इंजीनियर എൻജിനീയർ
manager: मैनेजर മാനേജർ
software: सॉफ्टवेयर സോഫ്റ്റ്‌വെയർ
website: वेबसाइट വെബ്സൈറ്റ്
password: पासवर्ड പാസ്‌വേഡ്
scooter: स्कूटर സ്കൂട്ടർ
taxi: टैक्सी ടാക്സി
petrol: पेट्रोल പെട്രോൾ
series: सीरीज സീരീസ്
serial: सीरियल സീരിയൽ
season: सीजन സീസൺ
film: फिल्म ഫിലിം
show: शो ഷോ
malayalam: मलयालम മലയാളം
algorithm: एल्गोरिदम അൽഗോരിതം എൽഗോരിതം
interview: इंटरव्यू ഇന്റർവ്യൂ
coding: कोडिंग കോഡിംഗ്
resume: रिज्यूमे റെസ്യൂമെ
placement: प्लेसमेंट പ്ലേസ്മെന്റ്
internship: इंटर्नशिप ഇന്റേൺഷിപ്പ്
company: कंपनी കമ്പനി
lecture: लेक्चर ലെക്ചർ
assignment: असाइनमेंट അസൈൻമെന്റ്
semester: सेमेस्टर സെമസ്റ്റർ
quiz: क्विज ക്വിസ്
python: पायथन പൈത്തൺ
database: डेटाबेस ഡാറ്റാബേസ്
server: सर्वर സെർവർ
salary: सैलरी സാലറി
offer: ऑफर ഓഫർ
deadline: डेडलाइन ഡെഡ്ലൈൻ
slides: स्लाइड्स സ്ലൈഡ്
tutorial: ट्यूटोरियल ട്യൂട്ടോറിയൽ
course: कोर्स കോഴ്സ്
"""

# normalised script spelling -> its English word
LOAN = {
    normalize_for_search(s): en
    for line in _LIST.strip().splitlines()
    for en, spellings in [line.split(": ")]
    for s in spellings.split()
}
