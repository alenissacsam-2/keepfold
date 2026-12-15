"""R60 G2: entity bridges in recall. A page that shares a rare name with a ranked page takes one of
the linked slots (`match == "linked"`, `via == "<seed> (entity)"`), under the same filters as an
explicit link. Keyword-only ranking (no embedder), pages made by hand."""

# ruff: noqa: F811  (the home fixture)
import pytest
from test_index_store import page

from keepfold import graph, semantic
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.mcp_server import Keepfold
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")

A = "My cousin settled in Fenwick Bay last spring."
B = "The post office in Fenwick Bay moved to Rookfield Lane."
FILL = {f"f{i}": f"Gadget {i} review about batteries and cables." for i in range(8)}
Q = "cousin settled spring"  # matches A only


def make(tmp_path, pages, withhold=None, name="v", **fm):
    root = tmp_path / name
    root.mkdir()
    for id, body in pages.items():
        extra = fm.get(id, {})
        page(root, f"notes/{id}.md", body, id=id, title=id.upper(), **extra)
    v = Vault(root)
    return Index(v, Catalog.load(v), withhold=withhold)


def rec(ix, query=Q, hops=1, **kw):
    return semantic.recall(ix, query, None, kw.pop("limit", 8), hops, **kw)


def by_id(hits):
    return {h["id"]: h for h in hits}


def test_entity_bridge_pulls_second_fact(tmp_path):
    ix = make(tmp_path, {"a": A, "b": B} | FILL)
    hits = by_id(rec(ix))
    assert hits["a"]["match"] == "keyword"
    assert hits["b"]["match"] == "linked" and hits["b"]["via"] == "a (entity)"


def test_hops_zero_no_entity(tmp_path):
    ix = make(tmp_path, {"a": A, "b": B} | FILL)
    assert "b" not in by_id(rec(ix, hops=0))


def test_via_carries_no_name(tmp_path):
    ix = make(tmp_path, {"a": A, "b": B} | FILL)
    vias = [h["via"] for h in rec(ix) if "via" in h]
    assert vias and all("fenwick" not in v.lower() and "rookfield" not in v.lower() for v in vias)


def test_explicit_link_outranks_entity(tmp_path, monkeypatch):
    monkeypatch.setattr(semantic, "ENTITY_SLOTS", "reserved")
    ix = make(
        tmp_path, {"a": A, "b": B, "x": "Unrelated gizmo notes."} | FILL, a={"related": ["[[x]]"]}
    )
    hits = by_id(rec(ix, limit=4))  # one reserved linked slot
    assert "x" in hits and hits["x"]["via"].startswith("a (")
    assert "b" not in hits


def test_df_cap_ignores_hub_key(tmp_path, monkeypatch):
    monkeypatch.setattr(graph, "DF_CAP", 3)
    pages = {"a": A} | {f"h{i}": f"Hub {i}: Fenwick Bay again." for i in range(3)} | FILL
    assert "h0" not in by_id(rec(make(tmp_path, pages)))  # df 4 > DF_CAP


def test_withheld_page_no_effect(tmp_path):
    base = {"a": A, "b": B} | FILL
    plain = rec(make(tmp_path, base))
    held = rec(
        make(
            tmp_path,
            base | {"c": "Fenwick Bay has a new library."},
            withhold=lambda _: {"c"},
            name="w",
        )
    )
    assert held == plain and "c" not in by_id(held)


def test_private_page_not_reached(tmp_path):
    ix = make(tmp_path, {"a": A, "p": B} | FILL, p={"private": True})
    assert "p" not in by_id(rec(ix))


def test_keep_date_filter_applies(tmp_path):
    ix = make(tmp_path, {"a": A, "b": B} | FILL)
    assert "b" in by_id(rec(ix))
    assert "b" not in by_id(rec(ix, keep=lambda i: i != "b"))


def test_quiet_zero_not_reached(tmp_path):
    ix = make(tmp_path, {"a": A, "b": B} | FILL)
    assert "b" not in by_id(rec(ix, quiet={"b": 0}))


def test_empty_graph_same_ranking(tmp_path, monkeypatch):
    ix = make(tmp_path, {"a": A, "b": B} | FILL)
    monkeypatch.setattr(graph, "ensure", lambda store: None)  # ment stays empty
    empty = rec(ix)
    monkeypatch.setattr(semantic, "_entities", lambda index, seeds: {s: [] for s in seeds})
    assert rec(ix) == empty and "b" not in by_id(empty)


def test_explain_has_entity(tmp_path):
    ix = make(tmp_path, {"a": A, "b": B} | FILL)
    ex = {}
    hits = by_id(rec(ix, explain=ex))
    sc, seed = ex["entity"]["b"]
    assert seed == "a" and round(sc, 3) == hits["b"]["score"]


def test_compete_takes_no_reserved_slot(tmp_path, monkeypatch):
    # spare pages that match well stay: B only displaces a spare on a higher score
    spares = {f"s{i}": f"My cousin settled in spring, note {i}." for i in range(6)}
    ix = make(
        tmp_path,
        {"a": A + " Cousin settled spring, cousin settled spring.", "b": B} | spares | FILL,
    )
    monkeypatch.setattr(semantic, "ENTITY_SLOTS", "reserved")
    assert "b" in by_id(rec(ix, limit=4))  # reserved: B takes the linked slot
    monkeypatch.setattr(semantic, "ENTITY_SLOTS", "compete")
    assert "b" not in by_id(rec(ix, limit=4))


def test_find_untouched(tmp_path, monkeypatch):
    root = tmp_path / "fv"
    for id, body in ({"a": A, "b": B} | FILL).items():
        page(root, f"notes/{id}.md", body, id=id, title=id.upper())
    k = Keepfold(Vault(root))
    empty = k.keepfold_find("cousin settled")
    graph.fill(Index(Vault(root), Catalog.load(Vault(root)))._store)
    monkeypatch.setattr(graph, "ensure", lambda store: pytest.fail("find touched the graph"))
    assert k.keepfold_find("cousin settled") == empty


def test_minus_word_drops_linked_and_entity_pages(tmp_path):
    pages = {"a": A, "l": "Notes on the zebra crossing.", "b": B + " Zebra mascot."} | FILL
    ix = make(tmp_path, pages, a={"related": ["l"]})
    got = by_id(rec(ix))
    assert got["l"]["match"] == "linked" and got["b"]["via"] == "a (entity)"
    assert not {"l", "b"} & by_id(rec(ix, Q + " -zebra")).keys()


def test_hub_key_seed_does_not_crowd_out_a_name_bridge(tmp_path):
    # S18 q050: the best-matching page shared only the hub name "Claude" with a dozen pages and
    # its bridges (p was 1.0, the seed's best) outscored the second hop of a lower-ranked seed
    hubs = {f"h{i}": f"Chat {i} with Claude about gadgets." for i in range(12)}
    pages = (
        {
            "a": A,
            "b": B,
            "c": "Cousin settled spring, ask Claude.",
            "d": "My cousin settled spring days.",
        }
        | hubs
        | FILL
    )
    hits = by_id(rec(make(tmp_path, pages), limit=4))
    assert hits["a"]["match"] == "keyword"
    assert hits["b"]["match"] == "linked" and hits["b"]["via"] == "a (entity)"
