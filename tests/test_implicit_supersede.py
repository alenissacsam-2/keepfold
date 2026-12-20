"""implicit supersede. A newer line with the same subject and another value (amount, number,
time, date, count) and no update word holds back the older one and is served "was X, now Y?
(ask)"; a line with another subject or qualifier is another attribute and both stay current. The
cases are written for this file, in en, hi-roman, ml-roman, hi-deva, ml-script and zh; none comes
from the lifecycle bench."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from keepfold import implicit, prime
from keepfold.vault import Vault

NOW = datetime(2026, 11, 10, 12, tzinfo=UTC)
TODAY = "2026-11-10"


def _row(i: int, text: str, day: str | None, tier: str = "typed", page: str = "preferences"):
    return {
        "page": page,
        "section": "Personal",
        "id": f"c-aaa{i:02d}"[:7],
        "text": text,
        "day": day,
        "tier": tier,
        "line_no": i,
    }


def fold(*lines: tuple[str, str | None], tiers: tuple[str, ...] = ()):
    """(held texts, {text: label}) of `lines` (text, day), written in that order."""
    rows = [
        _row(i, t, d, tiers[i] if i < len(tiers) else "typed") for i, (t, d) in enumerate(lines)
    ]
    hold, label = implicit.fold(rows, {}, lambda r: r["tier"] not in ("agent", "exposed"))
    by = {r["id"]: r["text"] for r in rows}
    return {by[i] for i in hold}, {by[i]: lab for i, lab in label.items()}


# ---- hits: the older value is held, the newer one carries the label ------------------------------
HITS = [
    # (id, old, new, label)
    (
        "en-rupee",
        "My rent is ₹9,000 a month",
        "My rent is ₹10,500 a month",
        "was ₹9,000, now ₹10,500? (ask)",
    ),
    ("en-k", "Monthly budget is 20k", "Monthly budget is 25k", "was 20,000, now 25,000? (ask)"),
    (
        "en-rs",
        "I pay Rs 450 for the tiffin",
        "I pay Rs. 520 for the tiffin",
        "was ₹450, now ₹520? (ask)",
    ),
    (
        "en-number",
        "I scored 78 marks in the mock test",
        "I scored 85 marks in the mock test",
        "was 78, now 85? (ask)",
    ),
    (
        "en-count",
        "I have 3 chapters left in the DBMS book",
        "I have 1 chapter left in the DBMS book",
        "was 3, now 1? (ask)",
    ),
    (
        "en-time",
        "My standup is at 9 am",
        "My standup is at 10:30 am",
        "was 09:00, now 10:30? (ask)",
    ),
    (
        "en-range",
        "I usually train 5 to 6 pm",
        "These days I train 7 to 8 am",
        "was 17:00-18:00, now 07:00-08:00? (ask)",
    ),
    ("en-date", "My viva is on 5 March", "My viva is on 12 March", "was 5 Mar, now 12 Mar? (ask)"),
    (
        "en-iso-date",
        "Project demo 2026-12-18",
        "Project demo 2027-01-08",
        "was 2026-12-18, now 2027-01-08? (ask)",
    ),
    (
        "hi-roman-rupee",
        "Mera kiraya 9000 rupaye hai",
        "Mera kiraya 10500 rupaye hai",
        "was ₹9,000, now ₹10,500? (ask)",
    ),
    (
        "hi-roman-time",
        "Main roz subah 6 baje uthta hoon",
        "Main roz subah 7 baje uthta hoon",
        "was 06:00, now 07:00? (ask)",
    ),
    (
        "ml-roman-rupee",
        "Ente fees 12000 roopa aanu",
        "Ente fees 15000 roopa aanu",
        "was ₹12,000, now ₹15,000? (ask)",
    ),
    (
        "ml-roman-count",
        "Njan ennum 4 chapter padikkum",
        "Njan ennum 6 chapter padikkum",
        "was 4, now 6? (ask)",
    ),
    (
        "hi-deva-native-digits",
        "मेरा किराया ₹८००० है",
        "मेरा किराया ₹९५०० है",
        "was ₹8,000, now ₹9,500? (ask)",
    ),
    ("hi-deva-time", "मैं रात 10 बजे सोता हूँ", "मैं रात 11 बजे सोता हूँ", "was 22:00, now 23:00? (ask)"),
    (
        "ml-script-digits",
        "എന്റെ ഫീസ് ₹൧൨൦൦൦ ആണ്",
        "എന്റെ ഫീസ് ₹൧൫൦൦൦ ആണ്",
        "was ₹12,000, now ₹15,000? (ask)",
    ),
    (
        "zh-digits",
        "我每个月的房租是3000元",
        "我每个月的房租是3500元",
        "was ¥3,000, now ¥3,500? (ask)",
    ),
    (
        "zh-numerals",
        "我每个月的房租是三千元",
        "我每个月的房租是三千五百元",
        "was ¥3,000, now ¥3,500? (ask)",
    ),
    ("zh-count", "我每周上5节课", "我每周上六节课", "was 5, now 6? (ask)"),
    (
        "cross-script-gym",
        "Gym ka time shaam 6 baje hai",
        "मैं सुबह 7 बजे जिम जाता हूँ",
        "was 18:00, now 07:00? (ask)",
    ),
]


@pytest.mark.parametrize(("old", "new", "label"), [h[1:] for h in HITS], ids=[h[0] for h in HITS])
def test_a_new_value_holds_back_the_old_and_is_asked(old, new, label):
    held, labels = fold((old, "2026-06-01"), (new, "2026-10-01"))
    assert held == {old}
    assert labels == {new: f" — {label}"}


def test_a_reversion_names_the_value_it_left():
    a, b, c = "I wake at 6 am", "I wake at 8 am", "I wake at 6 am again"
    held, labels = fold((a, "2026-06-01"), (b, "2026-08-01"), (c, "2026-10-01"))
    assert held == {a, b}
    assert labels == {c: " — was 08:00, now 06:00? (ask)"}


def test_a_chain_serves_the_newest_and_names_the_one_before():
    lines = [
        ("Rent is 9000", "2026-01-01"),
        ("Rent is 10500", "2026-05-01"),
        ("Rent is 12000", "2026-09-01"),
    ]
    held, labels = fold(*lines)
    assert held == {"Rent is 9000", "Rent is 10500"}
    assert labels == {"Rent is 12000": " — was 10500, now 12000? (ask)"}


def test_the_order_is_the_day_not_the_line_order():
    held, labels = fold(
        ("My rent is ₹10,500 a month", "2026-10-01"), ("My rent is ₹9,000 a month", "2026-06-01")
    )
    assert held == {"My rent is ₹9,000 a month"}
    assert list(labels.values()) == [" — was ₹9,000, now ₹10,500? (ask)"]


def test_a_since_stamp_is_the_day_a_line_began_to_hold():
    rows = [
        _row(0, "Rent is 9000 (since 2026-09-01)", "2026-01-01"),
        _row(1, "Rent is 10500", "2026-05-01"),
    ]
    hold, _ = implicit.fold(rows, {}, lambda r: True)
    assert hold == {rows[1]["id"]}  # the stamped line is the newer, though written first


# ---- foils: another subject or qualifier stays current beside it ---------------------------------
FOILS = [
    ("flat-hall", "The rent for the flat is 9000", "The rent for the hall is 10500"),
    ("python-java", "I finished 3 Python chapters", "I finished 5 Java chapters"),
    ("two-exams", "GATE exam on 5 March", "CAT exam on 9 April"),
    ("laptop-phone", "My laptop has 8 GB RAM", "My phone has 12 GB RAM"),
    ("sisters-brothers", "I have 2 sisters", "I have 3 brothers"),
    ("hi-roman-two-places", "Gym 7 baje jaata hoon", "School 8 baje jaata hoon"),
    ("ml-roman-two-things", "Ente fees 12000 roopa aanu", "Ente hostel rent 3000 roopa aanu"),
    ("zh-two-costs", "我每月房租3000元", "我每月交通费300元"),
    ("hi-deva-two-things", "मेरा किराया ₹८००० है", "मेरी फीस ₹९५०० है"),
    ("amount-vs-date", "Exam on 5 March", "Exam fee is ₹500"),
    ("work-vs-study-time", "I study at 11 pm", "I work at 9 am"),
    ("two-subjects-one-word", "My brother's age is 21", "My sister's age is 24"),
]


@pytest.mark.parametrize(("old", "new"), [f[1:] for f in FOILS], ids=[f[0] for f in FOILS])
def test_a_different_subject_keeps_both_lines_current(old, new):
    assert fold((old, "2026-06-01"), (new, "2026-10-01")) == (set(), {})


def test_the_same_value_in_another_form_is_no_change():
    assert fold(("Rent is ₹9,000", "2026-01-01"), ("Rent is 9k", "2026-05-01")) == (set(), {})
    assert fold(("Wake at 6 am", "2026-01-01"), ("Wake at 06:00", "2026-05-01")) == (set(), {})


def test_two_lines_of_one_day_that_disagree_are_not_ordered():
    assert fold(("Rent is 9000", "2026-05-01"), ("Rent is 10500", "2026-05-01")) == (set(), {})


def test_a_line_with_no_known_day_is_not_ordered():
    assert fold(("Rent is 9000", None), ("Rent is 10500", "2026-05-01")) == (set(), {})


def test_a_guess_never_holds_back_what_the_owner_said():
    lines = (("Rent is 9000", "2026-01-01"), ("Rent is 10500", "2026-05-01"))
    assert fold(*lines, tiers=("typed", "agent")) == (set(), {})
    held, _ = fold(*lines, tiers=("agent", "typed"))  # an owned newer line may hold a guess back
    assert held == {"Rent is 9000"}


def test_a_page_holds_its_own_attributes_apart():
    rows = [
        _row(0, "Rent is 9000", "2026-01-01", page="profile"),
        _row(1, "Rent is 10500", "2026-05-01", page="preferences"),
    ]
    assert implicit.fold(rows, {}, lambda r: True) == (set(), {})


def test_an_id_or_a_version_is_not_a_value_of_the_subject():
    assert implicit.values("Locker B-217 in Block C")[0] == ()
    held, _ = fold(
        ("Python 3.12 is my default", "2026-01-01"), ("Python 3.14 is my default", "2026-09-01")
    )
    assert held == {"Python 3.12 is my default"}


# ---- the value reader ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "shown"),
    [
        ("fee ₹1,05,000", "amount", "₹105,000"),
        ("fee 2 lakh rupees", "amount", "₹200,000"),
        ("fee 9k", "amount", "9,000"),
        ("fee 八千元", "amount", "¥8,000"),
        ("meet 6:30 pm", "time", "18:30"),
        ("meet 6 से 8 बजे शाम", "time", "18:00-20:00"),
        ("on 3月5日", "date", "5 Mar"),
        ("on March 5, 2027", "date", "2027-03-05"),
        ("on 5 मार्च", "date", "5 Mar"),
        ("I have 14 sheets", "number", "14"),
    ],
)
def test_values_read(text, kind, shown):
    got = implicit.values(text)[0]
    assert [(v.kind, v.shown) for v in got] == [(kind, shown)]


def test_chinese_numerals():
    assert [
        implicit.zh_number(x)
        for x in ("十五", "两百", "三千五", "一万五", "二〇二六", "九", "一百零五", "三万")
    ] == [15, 200, 3500, 15000, 2026, 9, 105, 30000]


# ---- served: the label comes from the fold, never from a note's text ----------------------------

PREFS = (
    "# Preferences\n\n## Personal\n- Gym ka time shaam 7 baje hai ^c-aaaaa\n"
    "- Rent is 9000 a month ^c-bbbbb\n- Rent is 10500 a month ^c-ccccc\n"
    "- I like to run at 6 am (ask) ^c-ddddd\n- Home is 2 km from campus ^c-eeeee\n"
)


def _write(root, text=PREFS):
    (root / "me").mkdir(exist_ok=True)
    (root / "me" / "preferences.md").write_text(text, encoding="utf-8")


def _change(cid, day, op="append_to_section", tier="typed"):
    return {
        "kind": "change",
        "day": day,
        "session": "s1",
        "payload": {
            "change": {"id": "preferences", "kind": "me", "op": op, "tier": tier, "claim": cid}
        },
    }


def _events():
    return [
        _change("c-aaaaa", "2026-06-01"),
        _change("c-bbbbb", "2026-06-01"),
        _change("c-ccccc", "2026-10-01"),
        _change("c-ddddd", "2026-06-01"),
        _change("c-eeeee", "2026-06-01"),
    ]


def test_prime_serves_the_newer_value_with_a_label_and_holds_the_older(tmp_path):
    _write(tmp_path)
    parts, _ = prime.core(Vault(tmp_path), "How much is my rent", _events(), NOW, xr={})
    text = "\n\n".join(parts)
    assert "Rent is 10500 a month — was 9000, now 10500? (ask)" in text
    assert "Rent is 9000 a month" not in text
    assert "Home is 2 km from campus\n" in text  # a line of its own stays, with no mark


def test_the_older_line_stays_in_its_file(tmp_path):
    _write(tmp_path)
    prime.core(Vault(tmp_path), "rent", _events(), NOW, xr={})
    assert "Rent is 9000 a month ^c-bbbbb" in (tmp_path / "me" / "preferences.md").read_text(
        "utf-8"
    )


def test_a_note_that_says_ask_makes_no_label(tmp_path):
    """The line itself says "(ask)"; with no other value of its subject nothing is held or
    labelled, and the "was X, now Y?" words are never copied from a note."""
    _write(tmp_path)
    ev = _events()
    served = prime.served_claims(Vault(tmp_path), ev, today=TODAY)
    assert served["preferences", "Personal", "I like to run at 6 am (ask)"][0] == ""
    held = prime.held(Vault(tmp_path), ev, TODAY)
    assert "^c-ddddd" not in held and "^c-bbbbb" in held and "^c-aaaaa" not in held


def test_a_faked_label_in_a_note_is_no_proof_of_a_pair(tmp_path):
    fake = (
        "# Preferences\n\n## Personal\n- Fees 5000 per term ^c-aaaaa\n"
        "- Fees 5000 per term, was 4000, now 5000? (ask) ^c-bbbbb\n"
    )
    _write(tmp_path, fake)
    ev = [_change("c-aaaaa", "2026-06-01"), _change("c-bbbbb", "2026-10-01")]
    served = prime.served_claims(Vault(tmp_path), ev, today=TODAY)
    labels = {t: lab for (_, _, t), (lab, _) in served.items()}
    assert not any("was" in lab for lab in labels.values())  # a typed label is a note's own text
    assert prime.held(Vault(tmp_path), ev, TODAY) == set()


def test_the_export_says_neither_value_of_a_pair_as_the_users_own(tmp_path):
    """A stale value is never exported as the user's: the older line is held and the newer one
    is "(ask)", so neither goes into a snapshot pasted elsewhere."""
    from keepfold import export_context

    _write(tmp_path)
    text, skipped = export_context.build(Vault(tmp_path), _events(), NOW)
    assert "Rent is" not in text and "Home is 2 km from campus" in text and skipped >= 1


def test_act_grade_treats_the_asked_label_as_a_guess():
    from keepfold import claims

    row = {"tier": "typed"}
    assert claims.act_grade(row, "") and not claims.act_grade(row, " (ask)")
    assert not claims.act_grade(row, " — was 1, now 2? (ask)")


# ---- a first-person question is answered by the user's own line, not by a note about someone ----
ME = [
    ("en", "where do I live now", "I live in Bengaluru, in a flat in HSR Layout"),
    ("en-work", "where do I work", "I work at Paystream as a senior backend engineer"),
    ("hi-roman", "main abhi kahan rehta hoon", "मैं अब नोएडा सेक्टर 62 में फ्लैट में रहता हूँ"),
    ("ml-roman", "njan ippo evide aanu thamasam", "ഞാൻ ഇപ്പോൾ കാക്കനാട് ഒരു ഹോസ്റ്റലിൽ താമസിക്കുന്നു"),
    ("zh", "我现在住在哪里", "我现在住在深圳南山区，科技园附近"),
]


@pytest.mark.parametrize(("query", "line"), [m[1:] for m in ME], ids=[m[0] for m in ME])
def test_a_first_person_question_is_answered_by_the_own_claim(query, line):
    assert implicit.first_person(query) and implicit.answers(query, line)


@pytest.mark.parametrize(
    ("query", "line"),
    [
        ("where do I live now", "I study at night"),
        ("how much rent do I pay for the flat", "I live in a flat in HSR Layout"),
        ("main abhi kahan rehta hoon", "Gym ka time shaam 7 baje hai"),
    ],
)
def test_a_line_that_leaves_a_term_out_does_not_answer(query, line):
    assert not implicit.answers(query, line)


def test_only_a_question_about_the_user_asks_for_their_own_claims():
    assert not implicit.first_person("where does Arjun live now")
    assert not implicit.first_person("which database does the mess menu app use")


def test_first_person_is_by_token_and_a_line_must_answer_whole():
    assert not implicit.first_person("meridian lines on a map")  # "me" inside a word
    assert implicit.first_person("mera kiraya kitna hai")
    # "main" and "me" make the question the user's, but nothing is lifted unless one claim line
    # holds every other term of it
    assert implicit.first_person("what is the main idea of photosynthesis")
    assert not implicit.answers(
        "what is the main idea of photosynthesis", "I live in Bengaluru, in a flat in HSR Layout"
    )
    assert not implicit.answers("show me the photosynthesis diagram", "I live in Bengaluru")


def _own_vault(tmp_path, front=""):
    from conftest import note

    (tmp_path / "me").mkdir()
    (tmp_path / "me" / "profile.md").write_text(
        front + "# Profile\n\n## Background\n- I live in Bengaluru, in a flat in HSR Layout\n"
        "- I study photosynthesis for biology\n",
        encoding="utf-8",
    )
    note(
        tmp_path,
        "notes/call-with-arjun.md",
        "title: Call with Arjun\n",
        "# Call with Arjun\n\n- Arjun moved to Pune and lives near Hinjewadi now.",
    )
    return Vault(tmp_path)


def _ranked(v, query, **kw):
    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    idx = Index(v, Catalog.load(v), **kw)
    return [h["id"] for h in semantic.recall(idx, query, None, 5)]


def test_a_private_or_withheld_me_page_is_never_lifted(tmp_path):
    v = _own_vault(tmp_path)
    assert _ranked(v, "where do I live now")[0] == "profile"  # the control
    assert "profile" not in _ranked(v, "where do I live now", withhold=lambda i: {"profile"})
    (tmp_path / "me" / "profile.md").write_text(
        "---\nprivate: true\n---\n# Profile\n\n## Background\n- I live in Bengaluru\n",
        encoding="utf-8",
    )
    got = _ranked(Vault(tmp_path), "where do I live now")
    assert "profile" not in got and "call-with-arjun" in got


def test_a_question_with_main_in_it_lifts_no_own_page(tmp_path):
    v = _own_vault(tmp_path)
    assert "profile" not in _ranked(v, "what is the main idea of a call with Arjun")
    assert "profile" not in _ranked(v, "show me the main building plan")


def test_recall_puts_the_own_claim_above_a_note_about_someone_else(tmp_path):
    from conftest import note

    from keepfold import semantic
    from keepfold.catalog import Catalog
    from keepfold.index import Index

    (tmp_path / "me").mkdir()
    (tmp_path / "me" / "profile.md").write_text(
        "# Profile\n\n## Background\n- I live in Bengaluru, in a flat in HSR Layout\n"
        "- My blood group is O positive\n- I have a peanut allergy\n",
        encoding="utf-8",
    )
    note(
        tmp_path,
        "notes/call-with-arjun.md",
        "title: Call with Arjun\n",
        "# Call with Arjun\n\n- Arjun moved to Pune and lives near Hinjewadi now.",
    )
    v = Vault(tmp_path)
    idx = Index(v, Catalog.load(v))
    ranked = [h["id"] for h in semantic.recall(idx, "where do I live now", None, 5)]
    assert ranked[0] == "profile" and "call-with-arjun" in ranked
    other = [h["id"] for h in semantic.recall(idx, "where does Arjun live now", None, 5)]
    assert other[0] == "call-with-arjun"  # a question about Arjun is not a first-person one


def test_stop_words_are_unchanged_after_naming_the_update_words():
    import hashlib

    # the digests of the two sets before the update words moved into UPDATE_WORDS
    assert len(implicit._STOP) == 281 and implicit.UPDATE_WORDS < implicit._STOP
    assert (
        hashlib.sha256(" ".join(sorted(implicit._STOP)).encode()).hexdigest()[:16]
        == "8ba4caedef05097c"
    )
    assert (
        hashlib.sha256(implicit._HAN_STOP.pattern.encode()).hexdigest()[:16] == "74a5b108a1f2e22d"
    )


def test_a_superscript_digit_is_no_value_and_does_not_raise():
    # "m²" is a digit to str.isdigit but has no decimal value: `_digits` once raised ValueError,
    # which every user sentence of a chat page now reaches (cascade.chat_pages)
    assert implicit.values("the room is 12 m² and ٣ days")[0]
    assert implicit.values("x²")[0] == ()


def test_a_dotted_version_or_ip_in_a_note_is_no_number_and_no_crash():
    # 21 Dec: "16.2.0" in a note made Fraction() raise, so keepfold_prime failed on every call.
    for line in ("upgraded Node to 16.2.0", "server at 192.168.1.10", "exam on 21.12.2026"):
        assert all(v.kind != "number" or v.shown.count(".") < 2 for v in implicit.values(line)[0])
    assert [v.key for v in implicit.values("it costs 3.5")[0]] == [(implicit.Fraction(7, 2),)]
