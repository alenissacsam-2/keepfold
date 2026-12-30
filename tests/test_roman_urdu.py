"""Roman Urdu: Urdu typed in English letters.

Its function words are Roman Hindi's (ka, kya, mein, hai), so its frames ("kab hai", "ke baare
mein") leave a query only when the query holds a word of Urdu's own (imtihan, jumeraat); then the
Latin words of the query meet Urdu keys, and a Roman Urdu page stores keys that an Urdu-script word
meets.
"""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

import pytest
from conftest import note

from keepfold import dates, semantic, translit
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.semantic import keyword_arm, query_words
from keepfold.vault import Vault

KEY, words, marks = translit.KEY_MARK, query_words._words, keyword_arm._marks

# English and Hinglish questions, what the words and the gate gave for each before Urdu's own
# words were read (none holds one): they must give the same now
BEFORE = [
    ("when is my physics lab viva", "", ["physics", "lab", "viva"]),
    ("how do I cook nihari at home", "", ["cook", "nihari", "home"]),
    ("what did I note about the scholarship form", "", ["scholarship", "form"]),
    ("which helmet should I buy for my bike", "", ["helmet", "should", "buy", "bike"]),
    ("remind me to submit the fee challan", "", ["remind", "submit", "fee", "challan"]),
    ("how much is the mobile data package", "", ["mobile", "data", "package"]),
    (
        "what is the deadlock condition in operating systems",
        "",
        ["deadlock", "condition", "operating", "systems"],
    ),
    ("train timings to Multan", "", ["train", "timings", "multan"]),
    ("notes about the chemistry exam on Thursday", "", ["chemistry", "exam", "thursday"]),
    ("who is the principal of my college", "", ["principal", "college"]),
    ("where do I buy second hand textbooks", "", ["buy", "hand", "textbooks"]),
    ("what was the hostel mess menu on Monday", "", ["hostel", "mess", "menu", "monday"]),
    ("show my cricket practice schedule", "", ["cricket", "practice", "schedule"]),
    (
        "did I write anything about my mother's eye operation",
        "",
        ["write", "mother", "s", "eye", "operation"],
    ),
    ("what does the essay outline look like", "", ["essay", "outline", "look", "like"]),
    ("last week's Urdu grammar notes", "", ["week", "s", "urdu", "grammar"]),
    ("how many marks is the viva worth", "", ["marks", "viva", "worth"]),
    ("kal is a word in Hindi", "", ["kal", "word", "hindi"]),
    ("what is imtihan in English", "", ["imtihan", "english"]),
    ("tell me about the ohm's law problems", "", ["ohm", "s", "law", "problems"]),
    ("kal ka test kab hai", "0", ["kal", "ka", "test", "kab", "hai"]),
    (
        "mera laptop bohot garam ho jata hai kya karun",
        "0",
        ["mera", "laptop", "bohot", "garam", "ho", "jata", "hai", "kya", "karun"],
    ),
    ("hostel mess ka menu kya hai", "0", ["hostel", "mess", "ka", "kya", "hai"]),
    ("aaj ki class mein kya padhaya", "0", ["aaj", "ki", "class", "mein", "kya", "padhaya"]),
    ("fees ki last date kab hai", "0", ["fees", "ki", "date", "kab", "hai"]),
    (
        "scholarship form kahan jama karna hai",
        "0",
        ["scholarship", "form", "kahan", "jama", "karna", "hai"],
    ),
    ("mujhe notes bhejo kal tak", "", ["mujhe", "bhejo", "kal", "tak"]),
    ("cricket practice kitne baje hai", "0", ["cricket", "practice", "kitne", "baje", "hai"]),
    ("bijli ka bill kab aata hai", "0", ["bijli", "ka", "bill", "kab", "aata", "hai"]),
    ("pichle hafte kya likha tha maine", "0", ["pichle", "hafte", "kya", "likha", "tha", "maine"]),
    ("dhaba pe chai kitne ki hai", "0", ["dhaba", "pe", "chai", "kitne", "ki", "hai"]),
    ("shukriya bhai notes ke liye", "", ["shukriya", "bhai", "ke", "liye"]),
    ("mera exam kab hai", "0", ["mera", "exam", "kab", "hai"]),
    ("kaise banate hain biryani", "0", ["kaise", "banate", "hain", "biryani"]),
    ("mama ki aankh ka operation kab hai", "0", ["ki", "aankh", "ka", "operation", "kab", "hai"]),
    (
        "train ka ticket kab book karna hai",
        "0",
        ["train", "ka", "ticket", "kab", "book", "karna", "hai"],
    ),
    ("kya mujhe form bharna hai", "0", ["kya", "mujhe", "form", "bharna", "hai"]),
    ("assignment kab submit karna hai", "0", ["assignment", "kab", "submit", "karna", "hai"]),
    ("ek baar phir se samjhao", "", ["ek", "baar", "phir", "se", "samjhao"]),
    ("kitne ka milega helmet", "0", ["kitne", "ka", "milega", "helmet"]),
]


@pytest.mark.parametrize(("text", "gate", "kept"), BEFORE)
def test_an_english_or_hinglish_question_reads_as_it_did(text, gate, kept):
    assert (marks(text), words(text)) == (gate, kept)


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("imtihan ka natija kab hai", ["imtihan", "ka", "natija"]),  # the frame "kab hai" goes
        ("qanoon ke baare mein kya hai", ["qanoon"]),
        ("kyunke meray liay chai", ["chai"]),  # Urdu's own spellings go
        ("kyunke mera imtihan hai", ["mera", "imtihan", "hai"]),  # Roman Hindi's words stay
        (
            "pichle saal january mein imtihan ke baare mein kya likha tha",
            ["pichle", "saal", "january", "mein", "imtihan"],
        ),
    ],
)
def test_a_word_of_urdus_own_makes_a_query_roman_urdu_and_its_frames_leave(text, kept):
    assert words(text) == kept
    assert marks(text) == KEY


def test_one_word_of_urdus_own_opens_the_key_gate_only_in_a_plain_query():
    assert marks("imtihan") == marks("dastakhat kahan karne hain") == KEY
    assert (
        marks("what is imtihan") == marks("is imtihan ka natija") == ""
    )  # an English function word
    assert marks("bohot accha hai") == ""  # Roman Hindi's own words
    assert marks("kahan") == KEY  # E-URDU: a lone Latin word now meets Urdu keys (traps 0/20)
    assert marks("kahan hai") == KEY  # two Hindustani function words, as before


def test_a_roman_urdu_word_that_roman_hindi_types_too_is_no_mark():
    assert words("kal ka natija kab hai") == ["kal", "ka", "natija", "kab", "hai"]
    assert "bohot" in words("bohot imtihan") and "bohot" not in query_words._UR_WORDS


def page(body: str) -> str:
    return translit.columns("title", body)[3]


def test_a_roman_urdu_page_stores_the_keys_of_its_latin_words_that_an_urdu_word_meets():
    stored = page("jumeraat ko chemistry ka imtihan hai. lab ki file jama karani hai.").split()
    for urdu in ("امتحان", "جمعرات"):
        assert [KEY + k for k in translit.arabic_keys(urdu)][0] in stored
    assert translit.fold("imtihan") in stored  # its skeletons stay


@pytest.mark.parametrize(
    "text",
    [
        "Knapsack: take the item or leave it. The table holds the best value for each capacity.",
        "mera laptop bohot garam ho jata hai, kya karun? pankhe ki dhool saaf karwao.",
        "kal ka test kab hai? hostel mess ka menu bhi bhejo.",
    ],
)
def test_a_page_with_no_word_of_urdus_own_stores_no_key(text):
    assert not [w for w in page(text).split() if w.startswith(KEY)]


TODAY = date(2026, 11, 29)  # a Sunday: this week began on Monday 23 Nov


@pytest.mark.parametrize(
    ("text", "first", "last"),
    [
        ("aaj ka imtihan", date(2026, 11, 29), date(2026, 11, 29)),
        ("kal imtihan tha", date(2026, 11, 28), date(2026, 11, 28)),
        ("kal imtihan hoga", date(2026, 11, 30), date(2026, 11, 30)),
        ("parson ka test", date(2026, 11, 27), date(2026, 12, 1)),  # no tense: both sides
        ("guzishta kal", date(2026, 11, 28), date(2026, 11, 28)),
        ("pichle hafte ke notes", date(2026, 11, 16), date(2026, 11, 22)),
        ("guzishta hafte ke notes", date(2026, 11, 16), date(2026, 11, 22)),
        ("guzishta mahine ka imtihan", date(2026, 10, 1), date(2026, 10, 31)),
        ("3 din pehle", date(2026, 11, 25), date(2026, 11, 27)),
    ],
)
def test_the_roman_urdu_date_words_the_hindi_rules_already_read(text, first, last):
    assert dates.when(text, TODAY) == (first, last)


FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


@pytest.fixture
def vault(tmp_path, home):
    root = tmp_path / "vault"
    shutil.copytree(FIXTURE, root)
    for name, title, body in (
        ("sign", "دستخط", "فارم پر پرنسپل کے دستخط لینے ہیں۔"),
        ("exam-ur", "امتحان", "جمعرات کو کیمسٹری کا امتحان ہے۔"),
        (
            "exam-roman",
            "chemistry ka imtihan",
            "jumeraat ko chemistry ka imtihan hai. file jama karni hai.",
        ),
        (
            "exam-hinglish",
            "chemistry ka exam",
            "jumeraat ko chemistry ka exam hai. file jama karni hai.",
        ),
    ):
        note(root, f"notes/{name}.md", f'title: "{title}"\n', f"# {title}\n\n{body}")
    return root


def found(root, query):
    v = Vault(root)
    return [h["id"] for h in semantic.recall(Index(v, Catalog.load(v)), query, hops=0)]


def test_one_word_of_urdus_own_finds_the_urdu_page(vault):
    assert found(vault, "dastakhat")[:1] == ["sign"]


def test_an_urdu_word_finds_a_roman_urdu_page_and_no_roman_hindi_one(vault):
    got = found(vault, "امتحان")
    assert "exam-roman" in got[:2] and "exam-hinglish" not in got
