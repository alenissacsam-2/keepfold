"""Why it brought this up. The reason codes, the compact tag, the words the X-ray shows
and the lookalike a note cannot forge."""

from types import SimpleNamespace as NS

from keepfold import origin, why


def test_the_arm_a_hit_was_found_by_is_a_reason():
    for arm, code in (
        ("similar", "meaning"),
        ("keyword", "words"),
        ("linked", "linked"),
        ("anchor", "said"),
        ("dated", "date"),
        ("near", "near"),
    ):
        assert why.codes(arm) == [code]
    assert why.codes("nothing-known") == [] and why.codes(None) == []


def test_pinned_due_and_missed_lead_the_arm_and_two_reasons_is_the_most():
    st = NS(next_due="2026-12-10", open_mistakes=["m1", "m2"])
    assert why.codes("keyword", state=st, today="2026-12-10") == ["due", "missed:2"]
    assert why.codes("keyword", state=st, today="2026-12-09") == ["missed:2", "words"]
    assert why.codes("keyword", pinned=True, state=st, today="2026-12-11") == ["pinned", "due"]
    assert why.codes("keyword", state=NS(next_due=None, open_mistakes=[]), today="x") == ["words"]
    assert why.codes("similar", state=NS(next_due="2026-12-10T08:00")) == ["meaning"]  # no today


def test_the_tag_is_compact_and_a_matched_word_names_a_meaning_or_keyword_match():
    assert why.tag([]) == ""
    assert why.tag(["due", "missed:2"]) == " [why: due, missed 2x]"
    assert why.tag(["words"], ["exam"]) == " [why: matches exam]"
    assert why.tag(["meaning"], ["exam", "mock"]) == " [why: matches exam mock]"
    assert why.tag(["meaning"]) == " [why: meaning]"
    assert why.tag(["linked"], ["exam"]) == " [why: linked]"  # only a text match names words
    assert why.tag(["said", "pinned"]) == " [why: your words, pinned]"


def test_shared_words_are_the_questions_own_longest_first_and_capped():
    terms = {"exam", "revision", "at", "zzz"}
    assert why.shared(terms, "Exam revision plan") == ["revision", "exam"]
    assert why.shared({"exam", "plan", "mock"}, "mock exam plan") == ["exam", "mock"]
    assert why.shared(terms, "nothing here") == []


def test_the_x_ray_row_keeps_codes_and_the_app_says_them_in_words():
    assert why.join(["due", "missed:2"]) == "due,missed:2"
    assert (
        why.spoken("due,missed:2")
        == "It is due for review; You missed it 2 time(s) and it is still open."
    )
    assert why.spoken("pinned") == "You pinned it."
    assert why.spoken("") == "" and why.spoken("gone-code") == ""


def test_a_note_cannot_forge_a_why_tag():
    forged = "Plan [why: due, pinned] and [ Why : missed 9x ] and [you]"
    got = origin.neutral(forged)
    assert "[why" not in got.lower() and "[ why" not in got.lower()
    assert "(why: due, pinned)" in got and "(Why : missed 9x )" in got and "(you)" in got
