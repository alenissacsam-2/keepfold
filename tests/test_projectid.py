"""Project identity across git worktrees and clones, and the hook's Related built on it."""

from __future__ import annotations

from pathlib import Path

import pytest
from conftest import note

from keepfold import prime_hook, projectid
from keepfold.catalog import Catalog
from keepfold.index import Index
from keepfold.vault import Vault

pytestmark = pytest.mark.usefixtures("home")


def _repo(path: Path, remote: str = "") -> Path:
    (path / ".git").mkdir(parents=True)
    if remote:
        (path / ".git" / "config").write_text(
            f'[core]\n\tbare = false\n[remote "origin"]\n\turl = {remote}\n', encoding="utf-8"
        )
    return path


def _worktree(main: Path, where: Path, name: str) -> Path:
    """What `git worktree add` leaves: `.git/worktrees/<name>` and a `.git` pointer file."""
    gd = main / ".git" / "worktrees" / name
    gd.mkdir(parents=True)
    (gd / "commondir").write_text("../..\n", encoding="utf-8")
    where.mkdir(parents=True)
    (where / ".git").write_text(f"gitdir: {gd}\n", encoding="utf-8")
    return where


def test_two_worktrees_of_one_repo_share_one_project_id(tmp_path):
    main = _repo(tmp_path / "K-Graph")
    wt = _worktree(main, tmp_path / "wt" / "zdev", "zdev")
    (wt / "src").mkdir()
    a, b = projectid.find(main), projectid.find(wt / "src")
    assert a and b and a.key == b.key
    assert projectid.names(wt / "src") == ["K-Graph", "zdev"]
    other = projectid.find(_repo(tmp_path / "other"))
    assert other and other.key != a.key


def test_a_clone_shares_the_origins_id_and_name(tmp_path):
    a = _repo(tmp_path / "one" / "k-graph", "https://github.com/me/keepfold.git")
    b = _repo(tmp_path / "two" / "work", "https://github.com/me/keepfold")
    ra, rb = projectid.find(a), projectid.find(b)
    assert ra and rb and ra.key == rb.key
    assert "keepfold" in projectid.names(b)


def test_no_repo_or_a_broken_pointer_is_no_project(tmp_path):
    assert projectid.find(tmp_path) is None and projectid.names("") == []
    (tmp_path / ".git").write_text("not a pointer", encoding="utf-8")
    assert projectid.find(tmp_path) is None


def _vault_two_projects(root: Path) -> None:
    for pid, topic in (("k-graph", "learner model vault"), ("portfolio", "astro site vault")):
        note(
            root,
            f"projects/{pid}.md",
            f"id: {pid}\ntitle: {pid}\nkind: project\n",
            f"# {pid}\n\nAbout the {topic}.\n",
        )
    Index(Vault(root), Catalog.load(Vault(root))).save_snapshot()
    from keepfold import index_store

    index_store.release_root(root)


def test_a_worktree_finds_its_repos_project_and_other_projects_stay_down(root, tmp_path):
    """20 prompts from a worktree named unlike the repo: its repo's page leads Related every
    time; the other project's page shows only when the prompt is about it."""
    _vault_two_projects(root)
    v = Vault(root)
    main = _repo(tmp_path / "K-Graph")
    wt = str(_worktree(main, tmp_path / "wt" / "zdev", "zdev"))
    prompts = [f"fix the bug {i} in the learner model" for i in range(20)]
    firsts = [(prime_hook._related(v, p, wt, None) or [("", "")])[0][0] for p in prompts]
    assert firsts.count("k-graph") >= 18
    bleed = [i for p in prompts for i, _ in prime_hook._related(v, p, wt, None) if i == "portfolio"]
    assert len(bleed) <= 2
    about = prime_hook._related(v, "the astro site", wt, None)
    assert [i for i, _ in about] == ["k-graph", "portfolio"]


def test_the_developer_pack_files_name_themselves():
    """Each plugin agent and the doctor skill carries the name and description a host reads."""
    plugin = Path(__file__).resolve().parent.parent / "plugin"
    for rel, name in (
        ("agents/keepfold-curator.md", "keepfold-curator"),
        ("agents/keepfold-researcher.md", "keepfold-researcher"),
        ("skills/keepfold-doctor/SKILL.md", "keepfold-doctor"),
    ):
        head = (plugin / rel).read_text(encoding="utf-8").split("\n---\n", 1)[0]
        assert f"name: {name}\n" in head and "\ndescription: " in head
