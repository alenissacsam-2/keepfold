"""The phonetic arm (index `phon`, semantic._phonetic) finds Hindi and Malayalam
typed in the other script, leaves English rankings alone, and `recall --explain` traces it."""

import shutil
from pathlib import Path

import pytest
from conftest import FakeEmbed, note, run
from typer.testing import CliRunner

from keepfold import alias_table, semantic, translit
from keepfold.catalog import Catalog
from keepfold.cli import app
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")
FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"
ENGLISH = [
    "two pointers",
    "array basics",
    "two sum",
    "off-by-one loop",
    "vehicle",
    "pasta recipe",
    "sorted array",
    "data structures",
]


def english(r):
    note(r, "notes/engines.md", "title: Engines\n", "# Engines\n\nAutomobile car motor basics.")
    note(r, "notes/pasta.md", "title: Pasta\n", "# Pasta\n\nA recipe from the kitchen.")


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    english(r)
    return r


@pytest.fixture
def mixed(root):
    note(
        root,
        "notes/itihas.md",
        'title: "भारत का इतिहास"\n',
        "# भारत का इतिहास\n\nभारत का इतिहास बहुत पुराना है।",
    )
    note(
        root,
        "notes/biriyani.md",
        'title: "ബിരിയാണി"\n',
        "# ബിരിയാണി\n\nകോഴിക്കോട് ബിരിയാണി, എന്റെ കുറിപ്പുകൾ.",
    )
    note(root, "notes/bharat-trip.md", "title: Bharat trip\n", "# Bharat trip\n\nA long train.")
    return root


def index(root) -> Index:
    v = Vault(root)
    return Index(v, Catalog.load(v))


def ids(hits):
    return [h["id"] for h in hits]


@pytest.mark.parametrize("embed", [None, FakeEmbed])
@pytest.mark.parametrize(
    "query, want",
    [
        ("bharat ka itihas", "itihas"),
        ("biriyani", "biriyani"),
        ("kozhikode biriyani", "biriyani"),
        ("ente kurippukal", "biriyani"),
    ],
)
def test_romanised_query_finds_the_script_page(mixed, query, want, embed):
    hits = semantic.recall(index(mixed), query, embed and embed(), hops=0)
    # keyword only, "Bharat trip"'s exact title word (x1) outranks the sound-alike (x0.6);
    # with the model, its 1-in-3 keyword cover is under MIN_KW_COVER
    assert ids(hits)[0] == want or embed is None and want in ids(hits)


def test_a_latin_word_the_vault_has_never_meets_latin_text_through_the_arm(mixed):
    assert semantic._phonetic(index(mixed), "bharat") == {"itihas": 1.0}
    # A spelling no page has ("bhaarat") meets the Latin name by its skeleton too
    assert set(semantic._phonetic(index(mixed), "bhaarat")) == {"itihas", "bharat-trip"}


def test_script_query_finds_the_romanised_name_after_the_exact_page(mixed):
    hits = semantic.recall(index(mixed), "भारत", hops=0)
    assert ids(hits)[:2] == ["itihas", "bharat-trip"]
    assert ids(semantic.recall(index(mixed), "बिरयानी", hops=0)) == ["biriyani"]


@pytest.fixture
def variants(root):
    """Known misses (an English loanword in script, Arabic alef forms) and pages
    that must not match them."""
    for name, title, body in (
        ("video-hi", "वीडियो", "शाम को एक वीडियो देखा।"),
        ("video-ml", "അമ്മയെ പഠിപ്പിച്ചു", "അമ്മയ്ക്ക് വീഡിയോ കോൾ."),
        ("lecture", "Lecture notes", "Watched the video at double speed."),
        ("ahmad", "أحمد", "إسلام آباد"),
        ("ahmad-plain", "صديقي", "احمد من اسلام اباد."),
        ("biryani", "Biryani", "Chicken biryani in the pressure cooker."),
        ("card", "Card", "A birthday card."),
        ("cart", "Shopping", "The cart is full."),
        ("that", "Notes", "That data on that date."),
    ):
        note(root, f"notes/{name}.md", f'title: "{title}"\n', f"# {title}\n\n{body}")
    return root


def hit_ids(root, query, embed=None):
    return set(ids(semantic.recall(index(root), query, embed, hops=0)))


@pytest.mark.parametrize("embed", [None, FakeEmbed])
@pytest.mark.parametrize(
    "says, query",
    [
        ("biryani", "biriyani"),
        ("biriyani", "biryani"),
        ("biryani", "biriyaani"),
        ("tayyari", "taiyari"),
    ],
)
def test_a_romanised_spelling_finds_the_other(root, says, query, embed):
    """Case 1 both ways: the page says one spelling, the question another (no page has it)."""
    note(root, "notes/dinner.md", 'title: "Dinner"\n', f"# Dinner\n\nKozhikode {says}, again.")
    assert "dinner" in hit_ids(root, query, embed and embed())


@pytest.mark.parametrize(
    "query, want",
    [
        ("video", {"lecture", "video-hi", "video-ml"}),  # an English loanword in script
        ("वीडियो", {"lecture", "video-hi", "video-ml"}),  # and back, from either script
        ("വീഡിയോ", {"lecture", "video-hi", "video-ml"}),
        ("احمد", {"ahmad", "ahmad-plain"}),
        ("أحمد", {"ahmad", "ahmad-plain"}),  # alef forms
        ("اسلام", {"ahmad", "ahmad-plain"}),
        ("إسلام", {"ahmad", "ahmad-plain"}),
        ("اباد", {"ahmad", "ahmad-plain"}),
        ("آباد", {"ahmad", "ahmad-plain"}),
    ],
)
def test_loanword_and_alef_variants_meet(variants, query, want):
    assert hit_ids(variants, query) == want


def test_variants_match_by_sound_never_as_keywords(variants):
    ex = {}
    semantic.recall(index(variants), "biriyani", None, hops=0, explain=ex)
    assert "biryani" not in ex["kw"] and ex["ph"]["biryani"] > 0
    assert ex["score"]["biryani"] == pytest.approx(semantic.W_PHON * ex["ph"]["biryani"])


def test_a_page_meets_each_skeleton_once(variants):
    """ "Biryani" in a page's title (phon) and its body (phw) counts once, so a script question
    ranks it as before; a page with the word in its body alone is found by phw."""
    note(variants, "notes/dinner.md", 'title: "Dinner"\n', "# Dinner\n\nKozhikode biryani.")
    idx = index(variants)
    [(p, w)] = semantic._phon_terms(idx, "बिरयानी")
    phon = dict(idx.phon_match(p))
    phw = dict(idx.phw(w))
    assert set(phon) == {"biryani"} and set(phw) == {"biryani", "dinner"}
    ph = semantic._phonetic(idx, "बिरयानी")
    assert ph["dinner"] / ph["biryani"] == pytest.approx(phw["dinner"] / phon["biryani"])


@pytest.mark.parametrize(
    "query, not_wanted",
    [
        # a word some page has never meets its sound-alikes ("cart"), so English stays as it was.
        # shortcut: so with both "biryani" and "biriyani" in a vault, each finds only its own
        # spelling by words (the other by meaning); matching per page would, at the cost of
        # English sound-alikes (card and cart, sleep and slip)
        ("card", "cart"),
        ("dat", "that"),  # a skeleton under VARIANT_MIN letters ("tat") never meets Latin words
        ("biriya", "biryani"),  # a skeleton matches Latin words whole, never as a prefix ("biri")
        ("इन", "biryani"),  # a short word in script does not fan out over English ("in")
    ],
)
def test_variants_keep_precision(variants, query, not_wanted):
    assert not_wanted not in hit_ids(variants, query)


def test_a_refresh_replaces_the_page_words(variants):
    import os

    idx = index(variants)
    assert "biryani" in semantic._phonetic(idx, "biriyani")
    p = variants / "notes" / "biryani.md"
    p.write_text('---\ntitle: "Pasta"\n---\nPenne arrabbiata.\n', encoding="utf-8")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert idx.refresh() == 1
    assert "biryani" not in semantic._phonetic(idx, "biriyani")
    assert "biryani" in semantic._phonetic(idx, "arrabiata")  # its new words, by sound
    p.unlink()
    idx.refresh()
    assert idx.db.execute("SELECT count(*) FROM phw WHERE id = 'biryani'").fetchone()[0] == 0


@pytest.fixture
def no_alias(monkeypatch):
    """The alias table off: a fixture page's id ("itihas", "ketabkhane") is the romanised word,
    so the table would name the page and these tests would no longer see the phonetic arm alone."""
    monkeypatch.setattr(alias_table, "expanded", lambda index, query: query)


def test_without_the_arm_the_romanised_query_finds_nothing(mixed, monkeypatch, no_alias):
    monkeypatch.setattr(semantic, "_phonetic", lambda index, query, marks=None: {})
    assert "itihas" not in ids(semantic.recall(index(mixed), "bharat ka itihas", hops=0))


@pytest.mark.parametrize("embed", [None, FakeEmbed])
def test_english_rankings_are_unchanged(root, mixed, monkeypatch, embed):
    idx = index(root)
    got = {q: semantic.recall(idx, q, embed and embed()) for q in ENGLISH}
    assert (
        idx.db.execute(
            "SELECT count(*) FROM phon WHERE phon MATCH '{names body} : barat OR biriani'"
        ).fetchone()[0]
        == 2
    )  # the arm has script pages
    monkeypatch.setattr(semantic, "_phonetic", lambda index, query, marks=None: {})
    assert got == {q: semantic.recall(idx, q, embed and embed()) for q in ENGLISH}


def test_english_only_vault_has_no_script_skeletons(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    english(r)
    idx = index(r)
    assert (
        idx.db.execute("SELECT count(*) FROM phon WHERE names != '' OR body != ''").fetchone()[0]
        == 0
    )
    assert semantic._phonetic(idx, "two pointers") == {}


def test_a_refresh_replaces_the_page_skeleton(mixed):
    import os

    idx = index(mixed)
    p = mixed / "notes" / "itihas.md"
    p.write_text('---\ntitle: "दिल्ली"\n---\nदिल्ली की सर्दी\n', encoding="utf-8")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))
    assert idx.refresh() == 1
    assert "itihas" not in semantic._phonetic(idx, "itihas")
    assert "itihas" in semantic._phonetic(idx, "sardi")
    rows = idx.db.execute("SELECT count(*) FROM phon").fetchone()[0]
    assert rows == idx.db.execute("SELECT count(*) FROM fts").fetchone()[0]


def test_recall_explain_traces_the_reading_and_the_phonetic_arm(mixed, monkeypatch, no_alias):
    from keepfold import recall_log

    run = CliRunner().invoke(
        app, ["recall", "bharat ka itihas", "--hops", "0", "--explain", "--vault", str(mixed)]
    )
    assert run.exit_code == 0, run.output
    out = run.output
    assert (
        'read as: topic "bharat ka itihas"; range none; order none; services none; '
        "intent search" in out
    )
    assert "arms: cosine x0 (no model), BM25 x1, phonetic BM25 x0.6\n" in out
    line = out.splitlines()[
        out.splitlines().index(next(s for s in out.splitlines() if "itihas — " in s)) + 1
    ]
    assert "cos -  kw 0.000  ph 1.000  fused 0.600" in line
    assert recall_log.rows(Vault(mixed)) == []
    run = CliRunner().invoke(
        app, ["recall", "what did I watch on youtube last week", "--explain", "--vault", str(mixed)]
    )
    assert run.exit_code == 0, run.output
    assert "services YouTube; intent list" in run.output and "Searched: YouTube, " in run.output
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    run = CliRunner().invoke(app, ["recall", "bharat", "--explain", "--vault", str(mixed)])
    assert "cosine x0.7, BM25 x0.3, phonetic BM25 x0.18\n" in run.output
    # Bge-small is English-only, so a question in script ranks by its words alone
    run = CliRunner().invoke(app, ["recall", "भारत", "--explain", "--vault", str(mixed)])
    assert (
        "cosine x0 (an English model; the question is not in Latin script), BM25 x1, "
        "phonetic BM25 x0.6\n" in run.output
    )


@pytest.fixture
def loans(root):
    for name, title, body in (
        ("radio-hi", "रेडियो", "सुबह रेडियो सुना।"),
        ("radio-ml", "റേഡിയോ", "റേഡിയോ കേട്ടു."),
        ("bus-hi", "बस", "कल बस छूट गई।"),
        ("phone-hi", "फ़ोन", "नया फोन लिया।"),
        ("phone-ml", "ഫോൺ", "പുതിയ ഫോൺ വാങ്ങി."),
        ("cam-ml", "ക്യാമറ", "ക്യാമറ ടെസ്റ്റ്."),
        ("other", "रेडार", "रेडार का काम।"),
        ("series-ml", "കായൽ കഥ സീരീസ്", "ഒന്നാം ഭാഗം."),
        ("algo-ml", "അൽഗോരിതം", "ഗ്രാഫ് പാഠം."),
    ):
        note(root, f"notes/{name}.md", f'title: "{title}"\n', f"# {title}\n\n{body}")
    return root


@pytest.mark.parametrize(
    "query, want",
    [
        ("radio", {"radio-hi", "radio-ml"}),
        ("रेडियो", {"radio-hi", "radio-ml"}),
        ("റേഡിയോ", {"radio-hi", "radio-ml"}),
        ("phone", {"phone-hi", "phone-ml"}),
        ("फोन", {"phone-hi", "phone-ml"}),
        ("bus", {"bus-hi"}),
        ("camera", {"cam-ml"}),
        ("bas", {"bus-hi"}),  # the romanised Hindi word still finds it
        ("series", {"series-ml"}),
        ("सीरीज़", {"series-ml"}),
        # and the fixture's English "dsa" page, which says "algorithm": a script question finds it
        ("algorithm", {"algo-ml", "dsa"}),
        ("एल्गोरिदम", {"algo-ml", "dsa"}),
    ],
)
def test_listed_loanwords_meet_in_both_scripts(loans, query, want):
    assert hit_ids(loans, query) == want


@pytest.mark.parametrize("query", ["radar", "rate", "rad"])
def test_an_unlisted_short_word_matches_no_loanword_page(loans, query):
    assert not hit_ids(loans, query) & {"radio-hi", "radio-ml"}


@pytest.mark.parametrize(
    ("query", "want"),
    [("bangla bhasha", "bhasha"), ("tamil mozhi", "mozhi"), ("kanapathi", "ganapathi")],
)
def test_romanised_query_finds_a_bengali_or_tamil_page(root, query, want):
    note(root, "notes/bhasha.md", 'title: "বাংলা ভাষা"\n', "# বাংলা ভাষা\n\nবাংলা আমার ভাষা।")
    note(root, "notes/mozhi.md", 'title: "தமிழ் மொழி"\n', "# தமிழ் மொழி\n\nதமிழ் என் மொழி.")
    note(root, "notes/ganapathi.md", 'title: "கணபதி"\n', "# கணபதி\n\nகணபதி கோவில்.")
    assert ids(semantic.recall(index(root), query, hops=0))[0] == want


@pytest.fixture
def urdu(root):
    """Urdu pages (each holds an Urdu-only letter, so it has consonant keys) and an Arabic one."""
    for name, title, body in (
        ("kitab", "کتاب", "یہ میری کتاب ہے۔"),
        ("nihari", "نہاری", "نہاری کیسے بناتے ہیں۔"),
        ("kitabein", "کتابیں", "میری کتابیں الماری میں ہیں۔"),
        ("fees", "فیس", "سکول کی فیس ہے۔"),
        ("class-ur", "کلاس", "آج کلاس ہے۔"),
        ("arabic", "الاكلات", "اسماء الاكلات في المطعم"),
    ):
        note(root, f"notes/{name}.md", f'title: "{title}"\n', f"# {title}\n\n{body}")
    note(root, "notes/class-en.md", "title: Class\n", "# Class\n\nThe class starts at nine.")
    return root


@pytest.mark.parametrize(
    "query, want",
    [
        ("kitab kahan hai", "kitab"),  # Roman Urdu (two function words), a word the vault lacks
        ("nihari kaise banate hain", "nihari"),
        ("किताबें", "kitabein"),  # Hindi finds the Urdu page of the same word
    ],
)
def test_roman_urdu_and_hindi_find_the_urdu_page(urdu, query, want):
    assert ids(semantic.recall(index(urdu), query, hops=0))[0] == want


def test_a_two_letter_key_never_reaches_an_urdu_page(urdu):
    assert "fees" not in hit_ids(urdu, "fee")


def test_an_english_word_the_vault_has_keeps_its_english_page_first(urdu):
    assert ids(semantic.recall(index(urdu), "class", hops=0))[0] == "class-en"


def test_an_arabic_query_ranks_an_arabic_page_as_before(urdu):
    assert ids(semantic.recall(index(urdu), "الاكلات", hops=0)) == ["arabic"]


@pytest.mark.parametrize(
    "query, count",
    [("bharat ka itihas", 3), ("kitab nihari", 2), ("किताबें", 1)],
)
def test_a_key_adds_no_term_to_the_phonetic_arm(urdu, query, count):
    assert len(semantic._phon_terms(index(urdu), query)) == count


def test_an_urdu_query_finds_the_hindi_page_of_the_same_word(urdu):
    note(urdu, "notes/kitabon-hi.md", 'title: "किताबों की अलमारी"\n', "# किताबों की अलमारी\n\nमेरी।")
    assert ids(semantic.recall(index(urdu), "کتابوں", hops=0))[0] == "kitabon-hi"


def key_terms(index_, query):
    """The `0<key>` terms in the phon matches of a query."""
    return [p for p, _ in semantic._phon_terms(index_, query) if '"0' in p]


@pytest.mark.parametrize(
    "query, keyed",
    [
        ("nihari kaise banate hain", True),  # two Hindustani function words: Roman Urdu
        ("bijli ka bill kab aata hai", True),
        ("cache that throws out the least recently used entry", False),  # English
        ("ente resume onnu nokkamo", False),  # roman Malayalam
        ("nihari ka", False),  # one marker only
        ("nihari banate", False),  # no marker; "banate hain" would be two
        ("nihari", True),  # one typed word may be Hindustani (E-URDU)
    ],
)
def test_a_latin_query_gets_keys_only_when_it_reads_as_roman_urdu(urdu, query, keyed):
    assert bool(key_terms(index(urdu), query)) is keyed


def test_a_devanagari_query_keeps_its_key_whatever_its_other_words(urdu):
    assert key_terms(index(urdu), "किताबें")


# "nihari kitne ka milega hai": the query parser keeps "nihari milega" as the topic (one Hindustani
# word), so recall and context must decide Roman Urdu from the question the user typed
ROMAN = "nihari kitne ka milega hai"


def test_recall_finds_the_urdu_page_of_a_question_the_parser_shortens(urdu):
    got = {}

    async def body(call):
        got["r"] = await call("keepfold_recall", {"query": ROMAN})

    run(urdu, body)
    assert [h["id"] for h in got["r"]["hits"]][:1] == ["nihari"]


def test_context_finds_the_urdu_page_of_a_topic_the_parser_shortens(urdu, monkeypatch):
    monkeypatch.setattr(
        semantic, "_embedder", FakeEmbed()
    )  # without a model context asks `related`
    assert "[[nihari]]" in Keepfold(Vault(urdu)).keepfold_context(topic=ROMAN)["context"]


def test_search_finds_the_urdu_page_of_the_same_question(urdu):
    assert ids(semantic.search(index(urdu), ROMAN, hops=0)[0])[:1] == ["nihari"]


def test_a_typed_text_decides_the_gate_of_a_shortened_query(urdu):
    short = "nihari milega"
    assert not key_terms(index(urdu), short)
    got = semantic.recall(index(urdu), short, hops=0, typed=ROMAN)
    assert ids(got)[:1] == ["nihari"]


@pytest.fixture
def assamese(root):
    note(
        root,
        "notes/axom.md",
        'title: "অসমৰ ভাষা"\n',
        "# অসমৰ ভাষা\n\nগুৱাহাটীত মই অসমীয়া ভাষা পঢ়ো।",
    )
    note(
        root,
        "notes/bangla.md",
        'title: "বাংলা ভাষা"\n',
        "# বাংলা ভাষা\n\nকলকাতায় আমি বাংলা ভাষা পড়ি।",
    )
    return root


@pytest.mark.parametrize("query", ["axom bhaxa", "oxomiya", "guwahati", "asomiya bhaxa"])
def test_assamese_typed_in_latin_finds_the_assamese_page_only(assamese, query):
    got = semantic._phonetic(index(assamese), query)
    assert "axom" in got and "bangla" not in got


def test_the_assamese_ra_and_a_bengali_ra_meet_in_the_script(assamese):
    idx = index(assamese)
    assert "axom" in semantic._keyword(idx, "অসমৰ")
    assert "axom" in semantic._keyword(idx, "অসমর")
    assert "axom" in semantic._phonetic(idx, "অসমৰ")


def test_a_bengali_page_is_not_found_by_the_assamese_x(assamese):
    assert "bangla" not in semantic._phonetic(index(assamese), "bhaxa")


# ---- Finglish and Arabizi: Persian and Arabic typed in Latin letters meet their script ----------
@pytest.fixture
def arabic(root):
    """Persian and Arabic pages in script, an Arabizi note, an Urdu page and English ones."""
    for name, title, body in (
        ("daneshgah", "دانشگاه تهران", "امتحان پایان ترم در دانشگاه است."),
        ("ketabkhane", "کتابخانه", "کتابخانه دانشگاه صبح باز است."),
        ("jamea", "الجامعة", "رسوم الجامعة والاختبار في المدرسة."),
        ("ahmad", "أحمد", "محمد وأحمد في المكتبة."),
        ("urdu-ketab", "کتاب", "یہ میری کتاب ہے۔"),
    ):
        note(root, f"notes/{name}.md", f'title: "{title}"\n', f"# {title}\n\n{body}")
    note(root, "notes/trip.md", "title: Trip\n", "# Trip\n\nana wa7ed ba7r 5ales ma3a sa7beh.")
    note(root, "notes/library.md", "title: Library\n", "# Library\n\nBooks and a quiet room.")
    return root


@pytest.mark.parametrize(
    "query, want",
    [
        ("emtehan daneshgah baraye nist", "daneshgah"),  # Finglish: two function words
        ("ketabkhane kojast hast", "ketabkhane"),
        ("el5ales mo7ammad", "ahmad"),  # an Arabizi digit word opens its own key, no gate
    ],
)
def test_finglish_and_arabizi_find_the_script_note(arabic, query, want):
    assert want in hit_ids(arabic, query)


def test_a_script_query_finds_the_arabizi_note(arabic):
    assert hit_ids(arabic, "بحر") == {"trip"}
    assert "trip" in hit_ids(arabic, "واحد")


def test_arabizi_never_meets_an_urdu_page(arabic):
    assert "urdu-ketab" not in hit_ids(arabic, "ma7mod 5ales ya3ni ana")
    assert all(
        '"0' not in p for p, _ in semantic._phon_terms(index(arabic), "emtehan baraye ketab")
    )


def test_one_finglish_function_word_opens_no_key(arabic, no_alias):
    assert not hit_ids(arabic, "ketabkhane kojast")


# lines that must not open the Finglish and Arabizi gate: English, Roman Urdu and the other Latin
# languages the bench holds (Indonesian, Swahili, Tagalog, Vietnamese without tone marks)
ENGLISH_LINES = [
    "what is the fee for the metro pass and when is it due",
    "how do I reset my password to the portal",
    "show me the notes on two pointers and sliding window",
    "where is the library and when does it open",
    "who is my advisor for the project this term",
    "what did I write last March about the exam schedule",
    "to do list for the hostel move on Friday",
    "my mother asked me to buy rice and dal from the market",
    "is there a bus to the campus after nine at night",
    "which chapter of the physics book has the pendulum",
    "the fi in wifi and sci-fi is not a word of its own",
    "dar es salaam trip plan and the ferry times",
    "ana is the name of my lab partner and she lives near the mesh network lab",
    "eh what was the question again",
    "has the scholarship form been sent to the dean",
    "the water bill is overdue and the landlord called",
    "remind me to call the bank on Monday morning",
    "I am not sure which room the viva is in",
    "list the deadlines of this month for all my courses",
    "why does the build fail when the cache is cold",
    "notes from the call with the placement cell",
    "how many credits do I need to graduate",
    "can you find my notes about the chemistry lab report",
    "the exam is on the fifth and the results come on the tenth",
    "ba is a degree and ma is another degree in some places",
    "ro is the short name of a reverse osmosis unit",
    "chi square test notes for statistics class",
    "he said va is short for Virginia in the address",
    "az is the state code for Arizona on the form",
    "di and bas are initials of two professors",
    "my sister made biryani and I took a photo of it",
    "find the page about docker volumes and bind mounts",
    "what is due this week",
    "the train leaves at seven from platform three",
    "write a summary of the lecture on thermodynamics",
    "I have a dentist appointment on the twelfth",
    "which of my notes mention the scholarship interview",
    "where did I save the passport photo",
    "the bus pass costs five hundred a month",
    "lunch with the study group at noon",
]
ROMAN_URDU_LINES = [
    "nihari kaise banate hain",
    "bijli ka bill kab aata hai",
    "kitab kahan hai mera",
    "fees kitni hai aur kab tak hai",
    "kya milega is hafte",
    "mera sabak kya tha aur kaun sa hai",
    "imtihan ki tareekh kab hai",
    "ghar ka kiraya kitna hai",
    "dost ke saath chai pi aur baat ki",
    "aaj ka kaam kya hai batao",
]
OTHER_LATIN_LINES = [
    "ninataka kujua ada ya shule na lini ni mtihani",  # Swahili
    "ana kazi ya muda na ana kitabu kipya cha hesabu",  # Swahili
    "saya ingin tahu biaya kuliah dan kapan ujian di kampus",  # Indonesian
    "di mana perpustakaan dan jam berapa buka",  # Indonesian
    "magkano ang bayad sa dorm at kailan ang exam",  # Tagalog
    "bayad sa matrikula at kailangan ko ng libro",  # Tagalog
    "toi muon biet hoc phi va lich thi cua ba",  # Vietnamese, no tone marks
    "chi phi di lai va ba cho em chi gai",  # Vietnamese, no tone marks
    "kuliah di kampus dan ke perpustakaan ba chi di",
    "habari ya asubuhi dar es salaam ana kitabu",
]


@pytest.mark.parametrize("line", [*ENGLISH_LINES, *OTHER_LATIN_LINES, *ROMAN_URDU_LINES])
def test_the_finglish_and_arabizi_gate_stays_shut_on_other_languages(line):
    assert translit.ARABIC_MARK not in semantic.keyword_arm._marks(line)


@pytest.mark.parametrize(
    "line",
    [
        "ketab baraye emtehan kojast",
        "daneshgah nist va ketabkhane hast",
        "emtehan chetor hast",
        "ana 3ala fein ya3ni",
        "ezay ya3ni msh 3arf",
        "feen el ketab ya3ni",
    ],
)
def test_the_gate_opens_on_two_function_words(line):
    assert translit.ARABIC_MARK in semantic.keyword_arm._marks(line)


def test_a_roman_urdu_line_keeps_its_gate():
    assert semantic.keyword_arm._marks("nihari kaise banate hain") == translit.KEY_MARK


def test_an_urdu_query_never_meets_the_keys_of_a_persian_or_arabic_page(arabic):
    idx = index(arabic)
    urdu = "یہ کتاب کہاں ہے"  # the Urdu-only letters ہ and ے
    assert "1" not in "".join(w for _, w in semantic._phon_terms(idx, urdu))
    assert '"1ktb"' in "".join(w for _, w in semantic._phon_terms(idx, "کتاب"))  # no such letter
    assert semantic.keyword_arm._marks(urdu) == ""
    assert semantic.keyword_arm._marks("کتاب") == semantic.keyword_arm.ARABIC_SCRIPT
    assert "ketabkhane" not in semantic._phonetic(idx, urdu)


@pytest.fixture
def meitei(root):
    note(root, "notes/phys.md", 'title: "ꯐꯤꯖꯤꯛꯁ ꯅꯣꯠ"\n', "# ꯐꯤꯖꯤꯛꯁ ꯅꯣꯠ\n\nꯑꯩꯒꯤ ꯅꯤ ꯃꯦꯁ꯫")
    return root


def test_a_long_meitei_word_is_found_by_its_latin_spelling(meitei):
    assert semantic._phonetic(index(meitei), "fijiks") == {"phys": 1.0}


def test_a_short_meitei_skeleton_meets_no_page(meitei):
    """ "ni" (ꯅꯤ) and "mes" are one syllable or two: the same few letters are a Swahili, Vietnamese
    or Telugu query word, so a Meitei page keeps only skeletons of VARIANT_MIN letters."""
    assert translit.columns("", "ꯅꯤ ꯃꯦꯁ ꯅꯣꯠ")[1] == ""
    for query in ("ni", "mes", "not", "san", "mama"):
        assert semantic._phonetic(index(meitei), query) == {}
