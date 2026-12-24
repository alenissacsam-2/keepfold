"""The importers' small helpers: the citation linker (two papers citing one arXiv id or DOI get
one edge), transcript cleaning, and the Chinese site list."""

import pytest

from keepfold import more_sources, sources
from keepfold.browse import lists
from keepfold.browse.sites import site_keys
from keepfold.importers import citations, transcript
from keepfold.vault import Vault

C, L = sources.Audience.CLOUD, sources.Audience.LOCAL
FILLER = " ".join(f"line{i}x{j}" for i in range(3) for j in range(14))  # past the quality gate


@pytest.mark.parametrize(
    ("text", "ids"),
    [
        (
            "see arXiv:1706.03762v5 [cs.CL] and https://arxiv.org/abs/2005.14165.",
            {"arxiv:1706.03762", "arxiv:2005.14165"},
        ),
        ("arXiv:hep-th/9711200", {"arxiv:hep-th/9711200"}),
        (
            "doi:10.1145/3292500.3330701, and https://doi.org/10.1038/NATURE14539).",
            {"doi:10.1145/3292500.3330701", "doi:10.1038/nature14539"},
        ),
        ("pages 1706.03762 of 2005 (no prefix) and a phone 10.5/12", set()),
    ],
)
def test_citations_are_read_by_regex_only(text, ids):
    assert citations.cited_ids(text) == ids


def _papers(root, tmp_path, **texts):
    folder = tmp_path / "papers"
    folder.mkdir()
    for name, text in texts.items():
        (folder / f"{name}.md").write_bytes(f"# {name}\n\n{text}\n\n{FILLER}\n".encode())
    v = Vault(root)
    sources.run(v, more_sources.docs_source(folder), C)
    return v


def _related(v: Vault) -> dict[str, list]:
    return {n.id: [str(x) for x in n.fields.get("related") or []] for n in v.iter_notes("resource")}


def test_two_papers_citing_one_arxiv_id_get_one_edge(root_plain, tmp_path):
    v = _papers(
        root_plain,
        tmp_path,
        alpha="Builds on arXiv:1706.03762v3 and doi:10.1000/xyz123.",
        beta="Uses https://arxiv.org/pdf/1706.03762 too, and doi:10.1000/XYZ123.",
        gamma="Cites arXiv:2005.14165 only.",
    )
    assert citations.link_citations(v) == 1
    rel = _related(v)
    assert (
        rel["docs-alpha"] == ["[[docs-beta]]"]
        and not rel.get("docs-beta")
        and not rel.get("docs-gamma")
    )
    assert citations.link_citations(v) == 0  # a rerun adds nothing


def test_three_papers_citing_one_id_each_link_to_the_first(root_plain, tmp_path):
    v = _papers(root_plain, tmp_path, a="arXiv:1111.2222", b="arXiv:1111.2222", c="arXiv:1111.2222")
    assert citations.link_citations(v) == 1
    assert _related(v)["docs-a"] == ["[[docs-b]]", "[[docs-c]]"]


def test_a_public_paper_never_links_a_private_one(root_plain, tmp_path):
    folder = tmp_path / "p"
    folder.mkdir()
    (folder / "a.md").write_bytes(f"# A\n\narXiv:3333.4444\n\n{FILLER}\n".encode())
    v = Vault(root_plain)
    sources.run(v, more_sources.docs_source(folder), C)
    (folder / "b.md").write_bytes(f"# B\n\narXiv:3333.4444\n\n{FILLER} more\n".encode())
    sources.run(v, more_sources.docs_source(folder), L)  # B comes in private
    assert citations.link_citations(v) == 1
    rel = _related(v)
    assert rel["docs-b"] == ["[[docs-a]]"] and not rel.get("docs-a")


VTT = """WEBVTT

NOTE made by a tool

1
00:00:01.000 --> 00:00:04.000
<c>Um, so today we talk</c> about [00:00:02] limits.

2
00:00:04.000 --> 00:00:07.000
<00:00:04.500>about limits. Uh, you know, they matter.

3
00:00:07.000 --> 00:00:09.000
I mean it, really.
"""


def test_a_subtitle_file_becomes_its_spoken_words():
    assert transcript.is_transcript("lecture.vtt", "") and transcript.is_transcript("a.md", VTT)
    assert transcript.clean(VTT) == (
        "so today we talk about limits. about limits. they matter. I mean it, really."
    )


def test_timestamped_lines_lose_their_times_and_a_note_with_two_is_left_alone():
    text = "[00:01] Hello there.\n[00:05] Um, welcome back.\n01:02 Next topic.\nPlain line"
    assert transcript.is_transcript("call transcript.txt", text)
    assert transcript.clean(text) == "Hello there. welcome back. Next topic. Plain line"
    assert not transcript.is_transcript("plan.md", text)  # a timed list keeps its times
    assert not transcript.is_transcript("notes.txt", "10:30 class\n11:30 lab\n12:00 lunch")


def test_long_transcripts_are_cut_into_paragraphs():
    text = "\n".join(f"[00:{i % 60:02d}] Sentence number {i} goes here." for i in range(60))
    paragraphs = transcript.clean(text).split("\n\n")
    assert len(paragraphs) > 2 and all(p.endswith(".") for p in paragraphs)


def test_chinese_video_and_study_sites_are_listed():
    for host, cat in (
        ("bilibili.com", "video"),
        ("v.qq.com", "video"),
        ("zhihu.com", "social"),
        ("music.163.com", "music"),
        ("kimi.com", "ai"),
        ("taobao.com", "shopping"),
    ):
        assert lists.SITE_HOSTS[host] == cat
        assert site_keys.site_category(host, {}) == cat  # no sensitive word claims it first
    assert site_keys.site_category("www.bilibili.com".removeprefix("www."), {}) == "video"
    assert all(h == h.lower() for h in lists.SITE_HOSTS)


def test_a_subtitle_file_is_imported_as_its_spoken_words(root_plain, tmp_path):
    folder = tmp_path / "n"
    folder.mkdir()
    (folder / "lecture.vtt").write_bytes((VTT + "\n" + FILLER + "\n").encode())
    (folder / "plan.md").write_bytes(
        f"# Plan\n\n10:30 class\n11:30 lab\n12:00 lunch {FILLER}\n".encode()
    )
    v = Vault(root_plain)
    from keepfold import importers

    importers.import_notes(v, folder, tier="normal")
    lecture = (root_plain / "resources" / "notes-lecture.md").read_bytes().decode()
    assert (
        "so today we talk about limits" in lecture and "-->" not in lecture and "Um" not in lecture
    )
    assert "10:30 class" in (root_plain / "resources" / "notes-plan.md").read_bytes().decode()
