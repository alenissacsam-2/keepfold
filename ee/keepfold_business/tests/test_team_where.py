"""R35: `where`, `since`, `until`, `source` and `space` on the team server's find. The filters cut
inside each space before fusion, with the core find's validation; `space` limits the search to one
space and answers the same for a space the caller cannot read as for one that does not exist."""

# ruff: noqa: F811  (the `w` fixture is imported from test_federate)
from __future__ import annotations

import json

import pytest
from keepfold_business import federate, hooks, policy
from test_federate import acting, core_tool, ids, twin, view, w  # noqa: F401

from keepfold.vault import VaultError


def put(vault, pid, title, body, date="", team=""):
    (vault / "notes").mkdir(parents=True, exist_ok=True)
    fm = "".join(f'{k}: "{v}"\n' for k, v in (("date", date), ("team", team)) if v)
    (vault / "notes" / f"{pid}.md").write_text(
        f'---\nid: "{pid}"\ntitle: "{title}"\nkind: "note"\n{fm}---\n'
        f"# {title}\n\n## Notes\n{body}\n",
        "utf-8",
    )


@pytest.fixture
def d(w):
    put(w.hr, "hr-red", "Red plan", "orbitword red page", date="2026-03-05", team="red")
    put(w.hr, "hr-blue", "Blue plan", "orbitword blue page", date="2026-05-20", team="blue")
    put(w.eng, "eng-red", "Eng red", "orbitword engineering", date="2026-04-10", team="red")
    return w


def find(w, who="ann", **kw):
    with acting(w, who) as v:
        return federate.find(v, w.ix, "orbitword", personal=False, **kw)


def test_where_keeps_matching_pages_in_every_shared_space(d):
    assert sorted(ids(find(d, where="team=red"))) == ["@eng/eng-red", "@hr/hr-red"]
    assert ids(find(d, where="team=blue")) == ["@hr/hr-blue"]
    assert find(d, where="team=green") == []


def test_since_and_until_cut_by_page_date(d):
    assert sorted(ids(find(d, since="2026-04-01"))) == ["@eng/eng-red", "@hr/hr-blue"]
    assert ids(find(d, until="2026-03-31")) == ["@hr/hr-red"]
    assert ids(find(d, since="2026-04-01", until="2026-04-30")) == ["@eng/eng-red"]


def test_only_limits_the_search_to_one_space(d):
    assert ids(find(d, only="eng")) == ["@eng/eng-red"]
    assert sorted(ids(find(d, only="hr"))) == ["@hr/hr-blue", "@hr/hr-red"]


def test_a_space_the_caller_cannot_read_is_empty_like_a_missing_one(d):
    assert find(d, "bob", only="hr") == find(d, "bob", only="nope") == []
    assert find(d, "cy", only="hr") == find(d, "cy", only="nope") == []


def test_bad_filters_raise_the_cores_error_once(d, tmp_path):
    plain = twin(d.personal["cy"], tmp_path / "twin")
    for kw in (
        {"since": "yesterday"},
        {"where": "team"},
        {"since": "2026-05-01", "until": "2026-04-01"},
        {"source": " "},
    ):
        with pytest.raises(VaultError) as e:
            find(d, **kw)
        assert e.value.code == "invalid_argument"
        core = core_tool(plain, "keepfold_find", query="orbitword", **kw)
        assert core["error"] == "invalid_argument" and core["message"] == str(e.value)


def test_a_filter_does_not_starve_the_limit(d):
    for i in range(30):  # higher-ranked pages (short, the word repeated) that the filter drops
        put(d.hr, f"hr-noise-{i}", f"Noise {i}", "orbitword " * 8, team="grey")
    for i in range(3):
        put(d.eng, f"eng-pick-{i}", f"Pick {i}", "orbitword " + "filler " * 40, team="red")
    got = find(d, limit=4, where="team=red")
    assert len(got) == 4 and all(
        i in ("@eng/eng-red", "@hr/hr-red") or "eng-pick" in i for i in ids(got)
    )


def test_no_readable_space_keeps_the_personal_order(d, tmp_path):
    plain = twin(d.personal["cy"], tmp_path / "twin")
    want = core_tool(plain, "keepfold_find", query="headcount")["hits"]
    with acting(d, "cy") as v:
        got = federate.find(v, d.ix, "headcount", where=None)
    assert ids(got) == [h["id"] for h in want]


def hooked(d, who):
    p = policy.Principal(d.u[who], "mcp", None, "t")
    return hooks.TeamHooks(d.root, d.st, p, view(d, who), d.ix)


PERSONAL_OUT = {"hits": [{"id": "idea-one", "kind": "note"}], "text": "<untrusted_note>x"}


def after(d, who, **kw):
    return hooked(d, who).after("keepfold_find", {"query": "orbitword", **kw}, dict(PERSONAL_OUT))


def test_the_hook_passes_the_filters_through(d):
    got = after(d, "ann", where="team=red")
    assert sorted(h["id"] for h in got["hits"]) == ["@eng/eng-red", "@hr/hr-red", "idea-one"]
    assert [h["id"] for h in after(d, "ann", where="team=blue")["hits"]] == [
        "idea-one",
        "@hr/hr-blue",
    ]


def test_the_hook_space_drops_the_personal_hits_and_personal_keeps_them(d):
    assert [h["id"] for h in after(d, "ann", space="eng")["hits"]] == ["@eng/eng-red"]
    assert after(d, "ann", space="personal") == PERSONAL_OUT


def test_the_hook_answers_a_forbidden_space_as_a_missing_one(d):
    for who in ("bob", "cy"):
        a, b = after(d, who, space="hr"), after(d, who, space="nope")
        assert a == b and a["hits"] == [] and a["text"] == ""
        assert "orbitword" not in json.dumps(a)
