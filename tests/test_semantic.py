import os
import shutil
import time
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest
from conftest import FakeEmbed, note

from keepfold import semantic, vecstore
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
REAL_LOAD = semantic.load_embedder  # before the autouse fixture wraps it

FIXTURE = Path(__file__).parent / "fixtures" / "vault_mini"


@pytest.fixture
def root(tmp_path):
    r = tmp_path / "vault"
    shutil.copytree(FIXTURE, r)
    note(
        r,
        "notes/engines.md",
        "title: Engines\nsummary: how a motor works\n",
        "# Engines\n\nAutomobile car motor basics.",
    )
    note(
        r,
        "notes/pasta.md",
        "title: Pasta\n",
        "# Pasta\n\nA recipe from the kitchen, cooking slowly. The vehicle was late.",
    )
    note(
        r,
        "notes/gearbox.md",
        'title: Gearbox\nrelated: ["[[engines]]"]\n',
        "# Gearbox\n\nGears and teeth.",
    )
    note(
        r,
        "notes/hidden.md",
        'title: Hidden\nprivate: true\nrelated: ["[[engines]]"]\n',
        "# Hidden\n\nautomobile vehicle car diary",
    )
    return r


@pytest.fixture
def idx(root):
    v = Vault(root)
    return Index(v, Catalog.load(v))


Q = semantic.QUERY_PREFIX + "vehicle"


def ids(hits):
    return [h["id"] for h in hits]


def test_hybrid_puts_the_similar_page_first_and_expands_links(idx):
    hits = semantic.recall(idx, "vehicle", FakeEmbed(), limit=8, hops=1)
    # pasta's cosine (~0.2) is under MIN_COS, so it ranks on its keyword credit alone
    assert ids(hits)[:3] == ["engines", "gearbox", "pasta"]
    assert [h["match"] for h in hits[:3]] == ["similar", "linked", "keyword"]
    assert hits[0]["summary"] == "how a motor works" and hits[0]["kind"] == "note"
    assert hits[1]["via"] == "engines (related)" and hits[1]["score"] == pytest.approx(0.35)
    assert hits[2]["score"] == pytest.approx(semantic.fusion().w_kw)
    assert hits[0]["score"] > hits[1]["score"] > hits[2]["score"]
    assert "hidden" not in ids(hits)
    assert ids(semantic.recall(idx, "vehicle", FakeEmbed(), hops=0)) == ["engines", "pasta"]


def test_private_pages_are_never_embedded(idx):
    fake = FakeEmbed()
    semantic.recall(idx, "vehicle", fake)
    assert not any("diary" in t for t in fake.texts)
    assert not any("Private concept" in t for t in fake.texts)


def test_embed_all_sorts_by_length_but_returns_input_order():
    texts = ["car motor engine vehicle", "pasta", "", "kitchen cooking recipe pasta", "car"]
    assert np.array_equal(
        semantic.embed_all(FakeEmbed(), texts, batch=2), semantic._embed(FakeEmbed(), texts)
    )
    assert semantic.embed_all(FakeEmbed(), []).shape[0] == 0


def test_only_embeds_the_named_pages_heads(idx):
    fake = FakeEmbed()
    ids_, _, _, _ = semantic.vectors(idx, fake, 4, budget=0.0, only={"engines", "pasta"})
    assert sorted(ids_) == ["engines", "pasta"] and len(fake.texts) == 2


def test_cache_reembeds_only_changed_pages_and_drops_deleted(root, idx):
    fake = FakeEmbed()
    semantic.recall(idx, "vehicle", fake)
    n_pages = len(fake.texts) - 1  # minus the query
    assert n_pages == len(idx._notes) and (root / semantic.CACHE).is_file()

    fake.texts.clear()
    semantic.recall(idx, "vehicle", fake)
    assert fake.texts == [Q]  # nothing changed: only the (prefixed) query

    semantic._MEM.clear()  # a new process: the cache comes back from disk
    semantic.recall(idx, "vehicle", fake)
    assert fake.texts == [Q] * 2

    p = note(root, "notes/pasta.md", "title: Pasta\n", "# Pasta\n\nNow about a motor car.")
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))
    (root / "notes/gearbox.md").unlink()
    idx.refresh()
    fake.texts.clear()
    hits = semantic.recall(idx, "vehicle", fake)
    assert len(fake.texts) == 2 and "Now about a motor car." in fake.texts[1]
    assert "gearbox" not in ids(hits)
    semantic._MEM.clear()
    stored = semantic._read(root)
    assert "gearbox" not in stored and "hidden" not in stored
    assert len(stored) == n_pages - 1


def test_an_idle_server_drops_its_model_and_answers_the_same_after(root, monkeypatch):
    """M3: once the idle thread drops the last model, an idle `keepfold mcp` empties its working
    set (`_trim`); its next recall loads the model again and answers as before (fake model)."""
    loads, trims, real_trim = [], [], semantic._trim

    class Model:
        def __init__(self):
            loads.append(1)

        def embed(self, texts):
            return list(FakeEmbed()(list(texts)))

    monkeypatch.setattr(semantic, "_text_embedding", lambda download=False, threads=None: Model())
    monkeypatch.setattr(semantic, "load_embedder", REAL_LOAD)
    monkeypatch.setattr(semantic, "_trim", lambda: trims.append(1))
    semantic.models_dir().mkdir(parents=True)
    c = Keepfold(Vault(root))
    first = c.keepfold_recall("vehicle")["hits"]
    assert loads == [1] and ids(first)[0] == "engines"
    assert semantic.idle_pass() == [] and trims == []  # just used: kept
    assert semantic.idle_pass(time.monotonic() + semantic.IDLE_UNLOAD + 1) == ["embedder"]
    assert trims == [1] and semantic._main.model is None
    assert c.keepfold_recall("vehicle")["hits"] == first and len(loads) == 2
    real_trim()  # the real call (Windows: EmptyWorkingSet) runs without error


def test_without_the_model_it_falls_back_to_keyword_and_says_so(idx, tmp_path, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", None)
    monkeypatch.setattr(semantic, "models_dir", lambda: tmp_path / "no-models")
    hits, notice = semantic.search(idx, "vehicle")
    assert notice == semantic.NOT_SET_UP and "keepfold model download" in notice
    assert ids(hits) == ["pasta"] and hits[0]["match"] == "keyword"
    assert not (tmp_path / "no-models").exists()  # never downloads implicitly
    assert semantic.search(idx, "")[0] == []


def test_context_related_uses_recall_when_the_model_is_there(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    ctx = Keepfold(Vault(root)).keepfold_context(topic="automobile")["context"]
    related = ctx.split("## Related\n", 1)[1]
    assert related.index("[[engines]]") < related.index("[[gearbox]]")
    assert "hidden" not in related


def _bump(p):
    st = p.stat()
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))


def test_private_domain_hides_its_concepts_and_raw_over_mcp(root, monkeypatch):
    """SEC-2: privacy inherits from the domain over MCP too, as it does in the views."""
    with open(root / "catalog.yaml", "a", encoding="utf-8") as f:
        f.write(
            '  - id: "hobby"\n    title: "Hobby"\n    aliases: []\n    areas:\n'
            '      - id: "hobby.cars"\n        title: "Cars"\n        concepts:\n'
            '          - id: "gear-ratios"\n            title: "Gear ratios"\n'
            "            aliases: []\n            requires: []\n"
        )
    dom = note(root, "domains/hobby.md", 'id: "hobby"\ntitle: "Hobby"\nkind: "domain"\n', "# Hobby")
    note(
        root,
        "areas/hobby.cars.md",
        'id: "hobby.cars"\ntitle: "Cars"\ndomain: "hobby"\nparent: "[[hobby]]"\n',
        "# Cars",
    )
    note(
        root,
        "concepts/gear-ratios.md",
        'id: "gear-ratios"\ntitle: "Gear ratios"\ndomain: "hobby"\nparent: "[[hobby.cars]]"\n',
        "# Gear ratios\n\nautomobile car",
    )
    note(
        root,
        "resources/diary-src.md",
        'title: "Diary"\nprivate: true\nsource: "raw/diary.md"\n',
        "# Diary",
    )
    (root / "raw").mkdir(exist_ok=True)
    (root / "raw/diary.md").write_text("my diary", encoding="utf-8")
    (root / "raw/open.md").write_text("open text", encoding="utf-8")
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    c = Keepfold(Vault(root))
    assert "gear-ratios" in ids(c.keepfold_recall("vehicle")["hits"])  # domain still public

    dom.write_text(dom.read_text("utf-8").replace("kind:", "private: true\nkind:"), "utf-8")
    _bump(dom)
    assert "gear-ratios" not in ids(c.keepfold_find("gear ratios")["hits"])
    with pytest.raises(VaultError) as e:
        c.keepfold_read("gear-ratios")
    assert e.value.code == "unknown_id"
    assert "gear-ratios" not in ids(c.keepfold_recall("vehicle")["hits"])
    assert "gear-ratios" not in c.keepfold_context(topic="gear ratios")["context"]
    semantic._MEM.clear()
    stored = semantic._read(root)
    assert "gear-ratios" not in stored and "engines" in stored
    with pytest.raises(VaultError) as e:
        c.keepfold_read("raw/diary.md")
    assert e.value.code == "unknown_id"
    assert "open text" in c.keepfold_read("raw/open.md")["text"]

    dom.write_text(dom.read_text("utf-8").replace("private: true\n", ""), "utf-8")
    _bump(dom)
    assert "gear-ratios" in ids(c.keepfold_find("gear ratios")["hits"])  # privacy lifted


def test_context_topic_finds_a_concept_named_by_one_word(root, monkeypatch):
    """RETR-2: a phrase where one word names a concept still lists it, with or without the
    model (the fallback retries the full-text match on any non-stopword word)."""
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    topic = Keepfold(Vault(root)).keepfold_context(topic="how about pointers")["context"]
    assert "(two-pointers)" in topic.split("## Related", 1)[0]
    monkeypatch.setattr(semantic, "_embedder", None)  # home has no models: no embedder
    c_ctx = Keepfold(Vault(root)).keepfold_context(topic="how about pointers")["context"]
    assert "(two-pointers)" in c_ctx and "No matching concepts." not in c_ctx


def test_cosine_floor_and_stopwords_make_nothing_an_answer(root, idx, monkeypatch):
    """RETR-3: under MIN_COS and with no non-stopword keyword match, a page is no hit."""
    assert "pasta" in ids(semantic.recall(idx, "vehicle", FakeEmbed()))  # keyword hit
    assert "pasta" not in ids(semantic.recall(idx, "motor", FakeEmbed()))  # cos ~0.2 only
    assert semantic._keyword(idx, "what is the") == {}  # stopwords alone match nothing

    class Far(FakeEmbed):  # the query sits ~70 degrees from every page
        def __call__(self, texts):
            out = super().__call__(texts)
            for k, t in enumerate(texts):
                if t.startswith(semantic.QUERY_PREFIX):
                    out[k] = [0.4, 0.4, 1.0, 0.0]
            return out

    monkeypatch.setattr(semantic, "_embedder", Far())
    ctx = Keepfold(Vault(root)).keepfold_context(topic="what is quantum")["context"]
    assert "## Related" not in ctx and "No matching concepts." in ctx
    monkeypatch.setitem(semantic.FUSION, semantic.MODEL, semantic.fusion()._replace(floor=0.3))
    ctx = Keepfold(Vault(root)).keepfold_context(topic="what is quantum")["context"]
    assert "[[pasta]]" in ctx.split("## Related", 1)[1]


def test_under_the_floor_a_keyword_hit_needs_half_the_query_terms(root):
    note(root, "notes/tips.md", "title: Tips\n", "# Tips\n\nThe best way to study.")
    note(root, "problems/lc-1293.md", 'id: "lc-1293"\ntitle: "LC 1293"\n', "# LC 1293\n")
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    query = "best pizza in naples"  # "best" is 1 of 3 terms: no hit with the model
    assert "tips" not in ids(semantic.recall(idx, query, FakeEmbed(), hops=0))
    assert "tips" in ids(semantic.recall(idx, query, None, hops=0))  # keyword-only as before
    assert ids(semantic.recall(idx, "LC 1293", FakeEmbed(), hops=0))[0] == "lc-1293"


def test_a_half_embedded_vault_ranks_no_worse_than_keyword_search(root, monkeypatch):
    """PARTIAL-VECTORS-5DEC: right after an import the background fill has embedded only some
    pages. A page with no vector yet ranks as keyword search ranks it (it had to beat every
    embedded page with 0.3 of its keyword score, and match half the query's terms), while the
    embedded pages keep their meaning match."""
    note(root, "notes/rental.md", "title: Rental\n", "# Rental\n\nThe vehicle invoice from Goa.")
    note(root, "notes/trip.md", "title: Trip\n", "# Trip\n\nThree days in Goa.")
    monkeypatch.setattr(semantic, "FILL_LATER", True)
    monkeypatch.setattr(semantic, "fill_later", lambda *a: None)  # nothing embedded meanwhile
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    fake = FakeEmbed()
    pages = sorted(semantic._pages(idx))
    half = set(pages[::2]) - {"rental", "trip"} | {"engines"}
    semantic.vectors(idx, fake, 4, only=half)
    assert len(semantic.search_vectors(idx, fake, 4)[0]) == len(half) <= len(pages) / 2 + 1
    for query, answer in (("vehicle invoice goa", "rental"), ("goa beach photos", "trip")):
        words, mixed = (ids(semantic.recall(idx, query, e, hops=0)) for e in (None, fake))
        assert answer in mixed and mixed.index(answer) <= words.index(answer)
    # the embedded half still counts its meaning: engines has no "vehicle" in its words
    assert "engines" in ids(semantic.recall(idx, "vehicle", fake, hops=0))
    assert "engines" not in ids(semantic.recall(idx, "vehicle", None, hops=0))


def test_question_words_do_not_hold_the_cover(root):
    note(root, "notes/dough.md", "title: Dough\n", "# Dough\n\nNeapolitan pizza dough, rested.")
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    # 2 content words of 6 non-stopwords held the cover at 0.33 < MIN_KW_COVER; now 2 of 2
    query = "what did I say about pizza dough in my vault"
    assert semantic._terms(query) == ['"pizza"*', '"dough"*']
    assert semantic._cover(idx, query)["dough"] == 1.0
    assert "dough" in ids(semantic.recall(idx, query, FakeEmbed(), hops=0))  # cos 0: keyword
    assert semantic._terms("did I remember") == ['"did"', '"remember"*']  # all frame: kept
    assert semantic._keyword(idx, "what is the") == {}  # stopwords still match nothing


def test_hindi_and_malayalam_function_words_do_not_hold_the_cover(root, monkeypatch):
    # a multilingual model: its cosine counts for Devanagari, so the cover rule applies
    monkeypatch.setattr(semantic, "_model_name", lambda: "onnx-community/embeddinggemma-2-ONNX")
    note(
        root,
        "notes/passport.md",
        "title: पासपोर्ट\n",
        "# पासपोर्ट\n\nपासपोर्ट के लिए कागज़। फ़ीस ऑनलाइन भरनी है।",
    )
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    # "riding lessons' fee": "की" (of) and "फ़ीस" held 2 of 4 terms, the cover, so the passport
    # page was a hit; with "की" out it is 1 of 3
    assert semantic._words("घुड़सवारी सीखने की फ़ीस") == ["घुडसवारी", "सीखने", "फीस"]
    assert "passport" not in ids(semantic.recall(idx, "घुड़सवारी सीखने की फ़ीस", FakeEmbed(), hops=0))
    assert semantic._words("ഓണസദ്യയ്ക്ക് എന്തൊക്കെ വിഭവങ്ങൾ വേണം") == ["ഓണസദ്യയ്ക്ക്", "വിഭവങ്ങൾ"]
    assert semantic._words("kya hai") == ["kya", "hai"]  # romanised words stay


DEEP = "The vehicle broke down, so the car motor got fixed."


def chat_body(n=40, deep_at=30):
    """A chat page: a kitchen head, short timestamped turns, one vehicle turn deep down."""
    turns = [
        f"### 2026-05-05 00:{k:02d}\n**Me:** turn {k}\n\n**Claude:** "
        + (DEEP if k == deep_at else "filler words. " * 8)
        for k in range(n)
    ]
    return "# Trip\n\nA kitchen recipe for pasta.\n\n" + "\n\n".join(turns)


@pytest.fixture
def chat(root):
    note(root, "resources/trip.md", "title: Trip\n", chat_body())
    v = Vault(root)
    return Index(v, Catalog.load(v))


def test_chunks_are_headed_overlapping_windows_cut_at_turns():
    n = {"title": "Trip", "kind": "resource", "fields": {}, "body": chat_body()}
    body = semantic._filled(n["body"].strip())
    ch = semantic._chunks(n)
    assert ch[0] == (0, semantic._text(n)) and len(ch) > 3
    assert ch[1][0] == semantic.BODY_CHARS - semantic.CHUNK_OVERLAP
    for (s, t), (s2, _) in zip(ch[1:], ch[2:], strict=False):
        head, piece = t.split("\n", 1)
        assert head.startswith("Trip › ### ") and body[s : s + len(piece)] == piece
        assert len(piece) <= semantic.CHUNK_CHARS
        assert body[s + len(piece) :].startswith("\n### ")  # cut before a whole turn
        assert s2 == s + len(piece) - semantic.CHUNK_OVERLAP  # overlap
    s, t = ch[-1]
    assert body[s:] == t.split("\n", 1)[1]  # the last one runs to the end
    short = {"title": "S", "kind": "note", "fields": {}, "body": "x" * semantic.BODY_CHARS}
    assert semantic._chunks(short) == [(0, semantic._text(short))]
    flat = {"title": "F", "kind": "note", "fields": {}, "body": "y" * 5000}  # a hard cut
    tail = semantic._chunks(flat)[1:]
    assert [s for s, _ in tail] == [1300, 2100, 2900, 3700, 4500]  # stride 800
    assert [t.split("\n", 1) for _, t in tail][0][0] == "F · note"  # no heading, no day
    assert [len(t.split("\n", 1)[1]) for _, t in tail] == [1000] * 4 + [500]


def test_a_chunk_header_skips_comment_lines_in_code_blocks():
    """Audit 21 Nov C13: `# comment` inside a fenced block is not a heading."""
    body = (
        "## Setup\n\nInstall it.\n\n```bash\n# install deps\npip-tool sync\n```\n\n"
        + "More words here. " * 200
    )
    n = {"title": "Guide", "kind": "note", "fields": {}, "body": body}
    head = semantic._chunks(n)[1][1].split("\n", 1)[0]
    assert head.startswith("Guide › ## Setup") and "install deps" not in head


def test_c13_pages_with_code_comment_lines_are_embedded_again_once(root):
    """C13's chunk headers changed only for pages with a "# line" in a code block: the first
    load after it drops just their rows (a meta flag makes it once); a dry run changes nothing."""
    note(
        root,
        "notes/guide.md",
        "title: Guide\n",
        "# Guide\n\n```bash\n# install deps\nmotor tool\n```\n",
    )
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    semantic.vectors(idx, FakeEmbed(), 4)
    db = root / semantic.CACHE

    def store():
        with closing(vecstore.connect(db, create=False)) as con:
            return (
                vecstore.get_meta(con, "c13"),
                {i: (m, s.tobytes(), x.tobytes()) for i, m, _, s, x in vecstore.rows(con, 4)},
            )

    flag, before = store()
    assert flag is True and "guide" in before and "engines" in before
    with closing(vecstore.connect(db)) as con, vecstore.tx(con):
        vecstore.set_meta(con, "c13", False)  # a store from before C13's change
    dry = FakeEmbed()
    semantic.vectors(idx, dry, 4, save=False)
    assert store() == (False, before) and dry.texts == []
    fake = FakeEmbed()
    semantic._DONE.clear()  # the flag was reset behind this process's back: no "nothing to do"
    semantic.vectors(idx, fake, 4)  # this process's memory still holds the old rows
    flag, after = store()
    assert flag is True and fake.texts and all(t.startswith("Guide") for t in fake.texts)
    assert after.keys() == before.keys()
    assert {i: e for i, e in after.items() if i != "guide"} == {
        i: e for i, e in before.items() if i != "guide"
    }  # the rest untouched
    semantic._MEM.clear()
    again = FakeEmbed()
    semantic.vectors(idx, again, 4)
    assert again.texts == [] and store() == (True, after)


def test_a_window_without_turns_or_paragraphs_cuts_at_a_line_sentence_or_space():
    """RR-32: the cut ladder never splits a word when the window has any whitespace."""
    assert semantic._cut("a\n\nb\nc. d e") == 1  # paragraph first
    assert semantic._cut("ab\ncd. ef gh") == 2  # then a line end
    assert semantic._cut("one two. three four") == 8  # then after a sentence's end
    assert semantic._cut("one two three") == 7  # then the last space
    assert semantic._cut("x" * 50) == -1  # no whitespace: a hard cut
    words = " ".join(f"w{k:04d}" for k in range(1500))  # one long line of 6-char words
    n = {"title": "W", "kind": "note", "fields": {}, "body": words}
    body = semantic._filled(words)
    for s, t in semantic._chunks(n)[1:]:
        piece = t.split("\n", 1)[1]
        assert body[s : s + len(piece)] == piece
        assert s + len(piece) == len(body) or body[s + len(piece)] == " "  # ends on a space


def test_a_page_scores_by_its_best_chunk(chat):
    hits = semantic.recall(chat, "vehicle", FakeEmbed(), hops=0)
    trip = next(h for h in hits if h["id"] == "trip")
    # cos 1 from deep down
    assert trip["match"] == "similar" and trip["score"] > semantic.fusion().w_cos
    start, _ = next(c for c in semantic._chunks(chat._notes["trip"]) if DEEP in c[1])
    assert trip["at"] == start
    assert "at" not in next(h for h in hits if h["id"] == "engines")  # its head won


def test_partial_build_scores_by_chunk_0_and_a_build_completes_it(root, chat, monkeypatch):
    monkeypatch.setattr(semantic, "RECALL_BUDGET", 0)
    hits = semantic.recall(chat, "vehicle", FakeEmbed(), hops=0)
    assert next(h for h in hits if h["id"] == "trip")["match"] == "keyword"  # head only
    ids, page, start, _ = semantic.vectors(chat, FakeEmbed(), 4, 0)
    assert len(start) == len(ids)  # one row per page: nothing past the heads yet
    semantic.vectors(chat, FakeEmbed(), 4)  # no budget: `keepfold model build`
    semantic._MEM.clear()  # a new process
    fake = FakeEmbed()
    hits = semantic.recall(chat, "vehicle", fake, hops=0)
    assert fake.texts == [Q]  # all built and saved: nothing re-embedded
    assert next(h for h in hits if h["id"] == "trip")["match"] == "similar"


def test_an_interrupted_build_resumes_without_redoing_saved_chunks(root, chat, monkeypatch):
    monkeypatch.setattr(semantic, "BATCH", 2)
    first, heads, tail_calls = FakeEmbed(), {semantic._text(n) for n in chat._notes.values()}, []

    class Dies(FakeEmbed):  # killed on the second batch past the heads
        def __call__(self, texts):
            if texts[0] not in heads:
                tail_calls.append(1)
                if len(tail_calls) == 2:
                    raise KeyboardInterrupt
            return first(texts)

    with pytest.raises(KeyboardInterrupt):
        semantic.vectors(chat, Dies(), 4, save_every=0)
    semantic._MEM.clear()
    second = FakeEmbed()
    semantic.vectors(chat, second, 4)
    all_texts = [t for i in chat._notes for _, t in semantic._chunks(chat._notes[i])]
    assert not set(first.texts) & set(second.texts)
    assert sorted(first.texts + second.texts) == sorted(all_texts)


def test_cache_versioning_rebuilds_on_new_chunking(root, chat, monkeypatch):
    heads = {semantic._text(chat._notes[i]) for i in semantic._pages(chat)}
    semantic.vectors(chat, FakeEmbed(), 4)
    with closing(vecstore.connect(root / semantic.CACHE, create=False)) as con:
        meta = vecstore.get_meta(con, "settings")
        assert meta["text"] == semantic.TEXT_VERSION and meta["chunk"] == semantic.CHUNKING
        rows = list(vecstore.rows(con, meta["dim"]))
        assert rows and all(full and v.dtype == np.float16 for _, _, full, _, v in rows)
    semantic._MEM.clear()
    monkeypatch.setattr(semantic, "CHUNKING", [1500, 800, 100])  # other settings: rebuild
    fake = FakeEmbed()
    semantic.vectors(chat, fake, 4)
    assert heads <= set(fake.texts)


def test_a_lost_cache_rebuilds_heads_under_a_budget(root, chat, monkeypatch):
    full = semantic.vectors(chat, FakeEmbed(), 4)
    semantic._MEM.clear()
    (root / semantic.CACHE).unlink()  # PRIVACY.md: .keepfold/ may be deleted at any time
    monkeypatch.setattr(semantic, "HEAD_BUDGET", 0)
    fake = FakeEmbed()
    hits = semantic.recall(chat, "vehicle", fake, hops=0)
    assert fake.texts == [Q]  # no page embedded inside the call
    assert hits and {h["match"] for h in hits} == {"keyword"}
    assert semantic.vectors(chat, FakeEmbed(), 4, 0, heads=0)[0] == []
    ids, page, start, vecs = semantic.vectors(chat, FakeEmbed(), 4)  # a later build fills it
    assert ids == full[0] and (start == full[2]).all() and np.allclose(vecs, full[3])


def test_a_server_saving_during_a_build_keeps_the_builds_chunks(root, chat, monkeypatch):
    monkeypatch.setattr(semantic, "RECALL_BUDGET", 0)
    semantic.recall(chat, "vehicle", FakeEmbed())  # a server: heads only

    class Racing(FakeEmbed):  # while the server embeds, another process builds and saves
        def __call__(self, texts):
            if not self.texts:
                server = dict(semantic._MEM)
                semantic._MEM.clear()
                semantic.vectors(chat, FakeEmbed(), 4)  # `keepfold model build`
                semantic._MEM.clear()
                semantic._MEM.update(server)
            return super().__call__(texts)

    _bump(note(root, "notes/pasta.md", "title: Pasta\n", "# Pasta\n\nNow about a motor car."))
    chat.refresh()
    semantic.recall(chat, "vehicle", Racing())  # embeds pasta's head, then saves
    full, n_rows = semantic._read(chat.vault.root)["trip"][1:3]
    assert full and len(n_rows) > 1  # the build's chunks survived the server's save


def test_text_drops_empty_template_headings():
    body = "# Asha\n\n## Who they are to me\n- Lab partner\n\n## How I write to them\n"
    text = semantic._text({"title": "Asha", "fields": {}, "body": body})
    assert "Lab partner" in text and "Who they are to me" in text
    assert "How I write to them" not in text
    nested = "## Plan\n### Step\n- go\n## Empty\n"
    assert semantic._filled(nested) == "## Plan\n### Step\n- go"


CARS = "# {t}\n\n{tl}Automobile car motor basics{z}.\n"
TIMELINE = "Timeline: [[2026-05-01]] · Source: Gemini · Date: 2026-05-05\n\n"


@pytest.fixture
def chats(root):
    note(root, "notes/cars.md", "title: Cars\n", CARS.format(t="Cars", tl="", z=""))
    note(
        root,
        "resources/gem-cars.md",
        "title: Gem cars\n",
        CARS.format(t="Gem cars", tl=TIMELINE, z=" blimp"),
    )
    note(root, "resources/book.md", "title: Book\n", CARS.format(t="Book", tl="", z=""))
    v = Vault(root)
    return Index(v, Catalog.load(v))


def test_imported_chat_pages_rank_below_the_users_own_pages(chats):
    n = chats._notes
    assert semantic.is_chat(n["gem-cars"])
    assert not semantic.is_chat(n["book"]) and not semantic.is_chat(n["cars"])
    sc = {h["id"]: h["score"] for h in semantic.recall(chats, "vehicle", FakeEmbed(), hops=0)}
    full = {
        h["id"]: h["score"]
        for h in semantic.recall(chats, "vehicle", FakeEmbed(), hops=0, chats=True)
    }
    assert sc["cars"] > sc["gem-cars"]
    assert sc["gem-cars"] == pytest.approx(full["gem-cars"] * semantic.fusion().chat, abs=1e-3)
    assert full["cars"] == sc["cars"]
    assert sc["book"] == full["book"]  # a resource without a Timeline Source is not a chat
    # the only match is still returned
    assert ids(semantic.recall(chats, "blimp", FakeEmbed(), hops=0)) == ["gem-cars"]


def test_explain_shows_score_parts_and_the_misses(idx):
    ex = {}
    hits = semantic.recall(idx, "vehicle", FakeEmbed(), limit=1, hops=0, explain=ex)
    parts, misses = semantic.explained(idx, ex, hits, 5)
    assert ids(hits) == ["engines"] and parts[0]["cos"] == pytest.approx(1.0)
    assert parts[0]["kw"] == 0.0 and parts[0]["weight"] == 1.0
    assert "Automobile" in parts[0]["chunk"]
    why = {m["id"]: m["reason"] for m in misses}
    assert why["pasta"] == "below limit"  # a keyword hit that the limit cut
    assert next(m for m in misses if m["id"] == "pasta")["kw"] == pytest.approx(1.0)
    assert len(misses) == 5 and "hidden" not in why
    assert all(r.startswith("cosine ") and "< MIN_COS" in r for i, r in why.items() if i != "pasta")
    ex = {}  # keyword only: no cosine, no chunk
    parts, _ = semantic.explained(idx, ex, semantic.recall(idx, "vehicle", explain=ex), 0)
    assert parts[0]["cos"] is None and parts[0]["chunk"] == ""


def test_recall_cli_explain_writes_no_recall_log(root, monkeypatch):
    from typer.testing import CliRunner

    from keepfold import recall_log
    from keepfold.cli import app

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    out = CliRunner().invoke(
        app,
        [
            "recall",
            "vehicle",
            "--limit",
            "1",
            "--hops",
            "0",
            "--explain",
            "--show-misses",
            "--vault",
            str(root),
        ],
    )
    assert out.exit_code == 0, out.output
    assert "cos 1.000  kw 0.000" in out.output and "chunk@0" in out.output
    assert "missed:" in out.output and "pasta: below limit" in out.output
    assert recall_log.rows(Vault(root)) == []


def test_recall_cli_ranks_the_topic_within_the_parsed_range(root, monkeypatch):
    """As keepfold_recall, the parsed topic ranked among the pages of the range."""
    from typer.testing import CliRunner

    from keepfold.cli import app

    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    for month in ("06", "07"):
        note(
            root,
            f"notes/car-{month}.md",
            f"title: Car {month}\ndate: 2025-{month}-10\n",
            f"# Car {month}\n\nAutomobile car motor.",
        )
    out = CliRunner().invoke(
        app, ["recall", "car motor in June 2025", "--hops", "0", "--explain", "--vault", str(root)]
    )
    assert out.exit_code == 0, out.output
    assert 'ranked: the topic "car motor", kept to the range and services' in out.output
    assert "car-06" in out.output and "car-07" not in out.output
    assert "engines" not in out.output  # undated: outside any range
    out = CliRunner().invoke(
        app, ["recall", "vehicle", "--hops", "0", "--explain", "--vault", str(root)]
    )
    assert 'ranked: the topic "vehicle" (as keepfold_recall)' in out.output


def test_a_page_whose_status_no_longer_holds_ranks_below_the_current_one(root):
    note(
        root,
        "decisions/a-old.md",
        "title: Car plan\nstatus: superseded\n",
        CARS.format(t="Car plan", tl="", z=""),
    )
    note(
        root,
        "decisions/b-new.md",
        "title: Car plan\nstatus: accepted\n",
        CARS.format(t="Car plan", tl="", z=""),
    )
    note(
        root,
        "projects/c-done.md",
        "title: Car plan\nstatus: shipped\n",
        CARS.format(t="Car plan", tl="", z=""),
    )
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    sc = {h["id"]: h["score"] for h in semantic.recall(idx, "vehicle", FakeEmbed(), hops=0)}
    # equal text: by id the old one would sort first; a shipped project is still true history
    assert sc["b-new"] == sc["c-done"] == pytest.approx(sc["a-old"] / semantic.STALE_WEIGHT)
    assert semantic._factors(idx, "a-old", False, None) == {"status": semantic.STALE_WEIGHT}


def test_a_recent_journal_or_chat_page_edges_out_an_old_one(root, monkeypatch):
    monkeypatch.setattr(semantic, "_today", lambda: "2026-11-20")
    for day in ("2025-01-10", "2026-11-10"):
        note(
            root,
            f"journal/{day}.md",
            f"title: Journal {day}\n",
            CARS.format(t=f"Journal {day}", tl="", z=""),
        )
    for name, day in (("gem-a", "2025-01-10"), ("gem-b", "2026-11-10")):
        tl = TIMELINE.replace("2026-05-05", day)
        note(
            root,
            f"resources/{name}.md",
            "title: Gem cars\n",
            CARS.format(t="Gem cars", tl=tl, z=""),
        )
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    got = ids(semantic.recall(idx, "vehicle", FakeEmbed(), hops=0, limit=20))
    assert got.index("2026-11-10") < got.index("2025-01-10")
    assert got.index("gem-b") < got.index("gem-a")
    f = semantic._factors(idx, "gem-b", False, None)
    assert f["chat"] == semantic.fusion().chat
    assert f["recency"] == pytest.approx(1 + 0.12 * np.exp(-10 / 180))
    assert semantic._factors(idx, "2025-01-10", False, None)["recency"] < 1.02
    # an undated page, and a dated page of another kind, are unchanged
    assert semantic._weight(idx, "engines", False, None) == 1.0
    note(root, "notes/dated.md", "title: Dated\ndate: 2026-11-19\n", "# Dated\n\ncar")
    idx = Index(v, Catalog.load(v))
    assert semantic._factors(idx, "dated", False, None) == {}


def test_a_current_query_ranks_the_newer_of_two_like_pages_first(root, monkeypatch):
    monkeypatch.setattr(semantic, "_today", lambda: "2026-11-20")
    for name, day in (("a-old", "2025-01-10"), ("b-new", "2026-11-10")):
        note(
            root,
            f"decisions/{name}.md",
            f"title: Car plan\nstatus: accepted\ndate: {day}\n",
            CARS.format(t="Car plan", tl="", z=""),
        )
    v = Vault(root)
    idx = Index(v, Catalog.load(v))

    def order(q):
        got = ids(semantic.recall(idx, q, FakeEmbed(), hops=0, limit=20))
        return got.index("a-old") < got.index("b-new")

    assert order("vehicle")  # neutral: equal scores, by id
    assert not order("which vehicle do I use these days")
    assert semantic.is_current("Am I STILL on it?") and not semantic.is_current("knowledge")


def _long_page():
    filler = "Some words about the plan and the week. " * 30
    body = (
        f"# Week\n\n{filler}\n\n## 10 Nov\n\n### Notes\n\n{filler}\n\n"
        f"### Decisions\n\n{filler}\n\n{filler}\n\n## 11 Nov\n\n{filler}\n"
    )
    return {"title": "Week", "kind": "journal", "fields": {"date": "2026-11-10"}, "body": body}


def test_a_deep_chunk_is_headed_by_title_heading_path_day_and_kind():
    n = _long_page()
    body = semantic._filled(n["body"].strip())
    ch = semantic._chunks(n)
    assert len(ch) > 2 and ch[0] == (0, semantic._text(n))
    for s, t in ch[1:]:
        head, piece = t.split("\n", 1)
        assert body[s : s + len(piece)] == piece  # the offset still points into the real body
        above = [ln for ln in body[:s].splitlines() if ln.startswith("#")]
        assert head.endswith(" · 2026-11-10 · journal") and above[-1] in head
    assert ch[1][1].split("\n", 1)[0] == "Week › ## 10 Nov › ### Notes · 2026-11-10 · journal"
    assert ch[-1][1].startswith("Week › ## 11 Nov · ")  # a new ## closes ### Decisions
    long = semantic._header("T" * 300, ["## x"], "2026-11-10", "note")
    assert len(long) == semantic.HEADER_CHARS and long.endswith(" · 2026-11-10 · note")


def test_a_deep_passage_cites_its_span_in_the_body_not_the_header():
    from keepfold import ask

    n = _long_page()
    s, t = semantic._chunks(n)[2]
    at, size = ask._span(n["body"], t, n["title"])
    assert n["body"][at:].startswith(t.split("\n", 1)[1].strip().splitlines()[0])
    assert size <= len(t)


def test_explain_shows_the_weight_factors(root, monkeypatch):
    monkeypatch.setattr(semantic, "_today", lambda: "2026-05-05")
    note(
        root,
        "resources/gem-cars.md",
        "title: Gem cars\n",
        CARS.format(t="Gem cars", tl=TIMELINE, z=""),
    )
    note(
        root,
        "decisions/old-cars.md",
        "title: Old cars\nstatus: retired\n",
        CARS.format(t="Old cars", tl="", z=""),
    )
    v = Vault(root)
    idx = Index(v, Catalog.load(v))
    ex = {}
    hits = semantic.recall(idx, "vehicle", FakeEmbed(), hops=0, explain=ex)
    parts = {p["id"]: p for p in semantic.explained(idx, ex, hits)[0]}
    assert parts["gem-cars"]["factors"] == {"chat": semantic.fusion().chat, "recency": 1.12}
    assert parts["gem-cars"]["weight"] == pytest.approx(semantic.fusion().chat * 1.12)
    assert parts["old-cars"]["factors"] == {"status": 0.5}
    assert parts["engines"]["factors"] == {} and parts["engines"]["weight"] == 1.0


def test_models_load_from_keepfold_models_never_fastembeds_temp_cache(home, monkeypatch):
    """Fastembed's default cache is under %TEMP%, which Windows cleans; the model is
    read from (and downloaded into) ~/.keepfold/models."""
    import fastembed

    seen = []

    class Model:
        def __init__(self, name, cache_dir=None, **kw):
            seen.append(cache_dir)

    monkeypatch.setattr(fastembed, "TextEmbedding", Model)
    semantic._text_embedding()
    want = str(home / ".keepfold" / "models")
    assert semantic.models_dir() == home / ".keepfold" / "models" and seen == [want]


def test_fusion_is_the_active_models_entry_or_the_default(monkeypatch):
    """Each model's cosine scale gets its own floor and weights; any other model the
    default."""
    assert semantic.fusion() == semantic.FUSION[semantic.MODEL]  # bge-small, the shipped one
    for name, fu in semantic.FUSION.items():
        monkeypatch.setattr(semantic, "_model_name", lambda n=name: n)
        assert semantic.fusion() == fu and semantic.min_cos() == fu.floor
    monkeypatch.setattr(semantic, "_model_name", lambda: "someone/unknown-model")
    assert semantic.fusion() == semantic.DEFAULT_FUSION
    assert semantic.min_cos() == semantic.DEFAULT_FUSION.floor


def test_fusion_follows_the_model_that_embeds(idx):
    """Merge: a real embedder carries its `model`, so recall over the meaning preset
    uses that model's floor and keeps its cosine for another script, whatever MODEL says."""
    gemma = FakeEmbed()
    gemma.model = "onnx-community/embeddinggemma-2-ONNX"
    assert semantic.fusion(gemma) == semantic.FUSION[gemma.model]
    assert semantic.min_cos(gemma) == 0.66 and semantic.min_cos(FakeEmbed()) == 0.62
    assert semantic.cosine_counts("भारत यात्रा", gemma)
    assert not semantic.cosine_counts("भारत यात्रा", FakeEmbed())
    ex = {}
    semantic.recall(idx, "भारत यात्रा", gemma, hops=0, explain=ex)
    assert ex["w"] != (0.0, 1.0)  # the cosine arm is on


def test_recall_scores_with_the_active_models_fusion(idx, monkeypatch):
    plain = semantic.recall(idx, "vehicle", FakeEmbed(), hops=0)
    assert ids(plain) == ["engines", "pasta"]  # pasta: cos ~0.2, under the floor
    monkeypatch.setattr(semantic, "_model_name", lambda: "test/low-floor")
    monkeypatch.setitem(semantic.FUSION, "test/low-floor", semantic.Fusion(0.1, 0.5, 0.5, 1.0))
    hits = semantic.recall(idx, "vehicle", FakeEmbed(), hops=0)
    assert ids(hits)[:2] == ["pasta", "engines"]  # now pasta's cosine counts too
    assert hits[1]["score"] == pytest.approx(0.5)  # engines: 0.5 x cosine 1


def test_the_low_floor_counts_only_once_a_page_reaches_the_floor(idx, monkeypatch):
    """SQ2: with `near` (keepfold_recall's ranked list), `low` lets a near miss in beside a
    real match; with no page at the floor the question still gets no cosine hit (Empty stays
    empty); without `near` (every other caller) the floor holds."""
    monkeypatch.setattr(semantic, "_model_name", lambda: "test/gate")
    monkeypatch.setitem(semantic.FUSION, "test/gate", semantic.Fusion(0.9, 0.5, 0.5, 1.0, low=0.1))
    assert "pasta" in ids(semantic.recall(idx, "motor", FakeEmbed(), hops=0, near=True))
    assert "pasta" not in ids(semantic.recall(idx, "motor", FakeEmbed(), hops=0))  # cos ~0.2
    monkeypatch.setitem(semantic.FUSION, "test/gate", semantic.Fusion(1.5, 0.5, 0.5, 1.0, low=0.1))
    ex = {}
    hits = semantic.recall(idx, "motor", FakeEmbed(), hops=0, explain=ex, near=True)
    assert "pasta" not in ids(hits) and ex["floor"] == 1.5  # nothing at 1.5: no low floor


def test_a_chats_search_with_a_hit_fills_its_list_with_near_pages(idx):
    """LoCoMo: over chats a dialog chunk scores under the floor, so keepfold_recall's list
    (`near`, `chats`) stopped at its hits. Once a question has a hit, the free slots go to the
    best of the rest, after every hit, marked near; a question with no hit still gets none."""
    hits = semantic.recall(idx, "motor", FakeEmbed(), limit=3, hops=0, chats=True, near=True)
    assert ids(hits) == ["engines", "pasta"]  # pasta: cosine ~0.2, no "motor": under the floors
    assert [h["match"] for h in hits] == ["similar", "near"]
    assert hits[1]["score"] < hits[0]["score"]
    assert ids(semantic.recall(idx, "motor", FakeEmbed(), limit=3, hops=0, near=True)) == [
        "engines"
    ]  # not a chats search
    assert ids(semantic.recall(idx, "motor", FakeEmbed(), limit=3, hops=0, chats=True)) == [
        "engines"
    ]  # not keepfold_recall's ranked list
    assert semantic.recall(idx, "quantum", FakeEmbed(), hops=0, chats=True, near=True) == []
    assert ids(
        semantic.recall(
            idx,
            "motor",
            FakeEmbed(),
            limit=3,
            hops=0,
            chats=True,
            near=True,
            keep=lambda i: i != "pasta",
        )
    ) == ["engines"]


def test_an_english_model_ranks_a_question_in_another_script_by_its_words(idx, monkeypatch):
    """Bge-small's cosine for a Devanagari or Malayalam question is noise, so recall
    ranks it by the keyword and phonetic arms alone; a multilingual model keeps its cosine."""
    assert semantic.cosine_counts("vehicle") and semantic.cosine_counts("bharat yatra")
    assert not semantic.cosine_counts("भारत यात्रा") and not semantic.cosine_counts("ഭാരതം")
    ex = {}
    semantic.recall(idx, "भारत यात्रा", FakeEmbed(), hops=0, explain=ex)
    assert ex["w"] == (0.0, 1.0) and ex["cos"] == {}
    monkeypatch.setattr(semantic, "_model_name", lambda: "onnx-community/embeddinggemma-2-ONNX")
    assert semantic.cosine_counts("भारत यात्रा")


def test_a_hindi_or_malayalam_query_finds_its_passage_line():
    """Atlas batch 3, chunk 00: re's \\w+ split खोजने into ख, जन (vowel signs are not \\w), and
    the length floor dropped every piece, so the passage fell back to the page start."""
    for first, line, query in (
        ("पहली पंक्ति कुछ और है। ", "दूसरी पंक्ति में खोजने वाला शब्द है", "खोजने"),
        ("ആദ്യ വരി വേറെ ഒന്നാണ്. ", "രണ്ടാം വരിയിൽ സിനിമ എന്ന വാക്ക്", "സിനിമ"),
    ):
        body = first * 60 + "\n\n" + line + "\n"  # the line lies past the passage window
        at, text = semantic.passage({"body": body, "title": "t"}, 0, query)
        assert (at, text) == (body.index(line), line), query


def test_chinese_question_words_leave_the_query_terms():
    # a question word glued to the content must not add terms ("么学", "什么") to BM25 and cover
    assert semantic._terms("怎么学习Python") == semantic._terms("学习Python")
    assert semantic._terms("什么是闭包") == semantic._terms("是闭包")
    assert semantic._terms("如何配置Redis吗") == semantic._terms("配置Redis")
    assert semantic._words("什么") == ["什么"]  # nothing else left: kept, as QUESTION_WORDS are
    assert semantic._words("吗啡副作用") == ["吗啡副作用"]  # a particle only at the end


# ---- the GPU sidecar behind the capped copy ------------------------------------------


class _GpuEmbedder:
    """Stands in for keepfold.gpu.client.Embedder: rows of 7s, counts closes."""

    made: list = []

    def __init__(self, client, cpu_load):
        self.client, self.cpu_load, self.closed, self.seen = client, cpu_load, 0, []
        _GpuEmbedder.made.append(self)

    def embed(self, texts, batch_size=None, **_):
        self.seen.append((list(texts), batch_size))
        yield from (np.full(4, 7, np.float32) for _ in texts)

    def close(self):
        self.closed += 1


class _Cpu:
    loads: list = []

    def __init__(self, threads=None):
        _Cpu.loads.append(threads)

    def embed(self, texts, **_):
        return [np.ones(4, np.float32) for _ in texts]


@pytest.fixture
def gpu(monkeypatch):
    """A fake keepfold.gpu.client (the real one is T3's) and a counted CPU model."""
    import sys
    import types

    import keepfold.gpu

    opened = []
    fake = types.SimpleNamespace(
        open=lambda preset, cmd=None: opened.append(preset) or object(), Embedder=_GpuEmbedder
    )
    monkeypatch.setitem(sys.modules, "keepfold.gpu.client", fake)
    monkeypatch.setattr(keepfold.gpu, "client", fake, raising=False)
    monkeypatch.setattr(_GpuEmbedder, "made", [])
    monkeypatch.setattr(_Cpu, "loads", [])
    monkeypatch.setattr(
        semantic, "_text_embedding", lambda download=False, threads=None: _Cpu(threads)
    )
    semantic.models_dir().mkdir(parents=True)
    fake.opened = opened
    return fake


def test_both_presets_are_on_the_gpu_allow_list():
    assert semantic.PRESETS["fast"]["gpu"] is True and semantic.PRESETS["fast"]["gpu_mb"] == 800
    assert semantic.PRESETS["meaning"]["gpu"] is True
    assert semantic.PRESETS["meaning"]["gpu_mb"] == 3800


def test_background_embeds_on_the_gpu_client_and_closes_it_on_exit(gpu):
    embed = REAL_LOAD()
    with semantic.background():
        assert embed(["a", "b"]).tolist() == [[7.0] * 4] * 2
        embed(["c"])
        (g,) = _GpuEmbedder.made  # one child for the whole run
        assert g.closed == 0 and gpu.opened == ["fast"]
        assert semantic.BG_THREADS not in _Cpu.loads  # no capped CPU copy
    assert g.closed == 1 and semantic._capped.model is None
    assert g.seen == [(["a", "b"], None), (["c"], None)]  # the CPU batch is not forced on it


def test_the_cpu_fallback_given_to_the_gpu_embedder_is_todays_capped_load(gpu):
    embed = REAL_LOAD()
    with semantic.background():
        embed(["a"])
        (g,) = _GpuEmbedder.made
        m = g.cpu_load()
    assert isinstance(m, _Cpu) and _Cpu.loads[-1] == semantic.BG_THREADS


def test_open_returning_none_leaves_todays_cpu_capped_copy(gpu, monkeypatch):
    monkeypatch.setattr(gpu, "open", lambda preset, cmd=None: None)
    embed = REAL_LOAD()
    with semantic.background():
        assert embed(["a"]).tolist() == [[1.0] * 4]
        assert isinstance(semantic._capped.model, _Cpu)
    assert _Cpu.loads.count(semantic.BG_THREADS) == 1 and _GpuEmbedder.made == []


def test_a_failing_open_is_a_silent_cpu_run(gpu, monkeypatch):
    def boom(preset, cmd=None):
        raise OSError("note text must not matter")

    monkeypatch.setattr(gpu, "open", boom)
    embed = REAL_LOAD()
    with semantic.background():
        assert embed(["a"]).tolist() == [[1.0] * 4]
    assert _Cpu.loads.count(semantic.BG_THREADS) == 1


def test_a_preset_off_the_allow_list_never_asks_the_gpu(gpu, monkeypatch):
    monkeypatch.setitem(semantic.PRESETS["fast"], "gpu", False)
    embed = REAL_LOAD()
    with semantic.background():
        embed(["a"])
    assert gpu.opened == [] and _Cpu.loads.count(semantic.BG_THREADS) == 1


def test_queries_and_the_main_model_never_touch_the_gpu_client(gpu):
    REAL_LOAD()(["a person's query"])  # outside background()
    assert gpu.opened == [] and _GpuEmbedder.made == []
    assert semantic._main.model is not None


def test_dropping_a_held_model_closes_it_when_it_can_be_closed(monkeypatch):
    held = semantic._Held(lambda: _GpuEmbedder(None, None))
    with held.use() as m:
        assert held.drop(float("inf")) is False and m.closed == 0  # in use
    assert held.drop(time.monotonic() + semantic.IDLE_UNLOAD + 1) is True
    assert m.closed == 1 and held.model is None
    plain = semantic._Held(lambda: object())  # a model with no close(): as before
    with plain.use():
        pass
    assert plain.drop(float("inf")) is True


def test_a_page_forgotten_while_it_was_embedding_leaves_no_vector_row(root):
    """B2: the page file goes between the embed and the save (a forget in the meantime), so the
    batch must not store its row, or the vector of a forgotten page would outlive it."""
    v = Vault(root)
    idx = Index(v, Catalog.load(v))

    class Forgets(FakeEmbed):
        def __call__(self, texts):
            (root / "notes" / "pasta.md").unlink(missing_ok=True)  # the forget lands mid-embed
            return super().__call__(texts)

    semantic.vectors(idx, Forgets(), 4)
    with closing(vecstore.connect(root / semantic.CACHE, create=False)) as con:
        stored = {i for i, *_ in vecstore.rows(con, 4)}
    assert "pasta" not in stored and "engines" in stored
