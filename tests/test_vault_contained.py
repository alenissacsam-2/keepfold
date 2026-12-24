"""Vault._contained and vault.paths.inside: a path that leaves the vault (a `..` or a link
that leads out) is refused whichever way it is asked, and an index build's own listing, which
asks for every page, does not pay a resolve for each one."""

import os
import subprocess
import time

import pytest

from keepfold import index_parse
from keepfold.vault import Vault, VaultError, paths

pytestmark = pytest.mark.usefixtures("home")


def link(at, to):
    """A folder link at `at` to `to`: a symlink, or a junction where Windows refuses one."""
    try:
        os.symlink(to, at, target_is_directory=True)
    except OSError:
        if os.name != "nt":
            pytest.skip("no symlinks here")
        subprocess.run(
            ["cmd", "/c", "mklink", "/J", str(at), str(to)], check=True, capture_output=True
        )


@pytest.fixture
def v(root):
    (root / "resources").mkdir(exist_ok=True)
    return Vault(root)


def test_a_listed_path_is_returned_as_the_resolve_would_and_a_new_one_too(v):
    page = v.root / "resources" / "a.md"
    page.write_text("x", encoding="utf-8")
    assert v._contained(page, listed=True) == v._contained(page) == page.resolve()
    new = v.root / "resources" / "not-yet.md"
    assert v._contained(new, listed=True) == v._contained(new)
    assert paths.plainly_inside(v.root, new) and paths.inside(v.root, new)


@pytest.mark.parametrize("listed", [False, True])
def test_a_dotdot_that_leaves_the_vault_is_refused(v, listed):
    for bad in (v.root / "resources" / ".." / ".." / "x.md", "../x.md", v.root.parent / "x.md"):
        with pytest.raises(VaultError):
            v._contained(bad, listed=listed)
    assert not paths.plainly_inside(v.root, v.root / "resources" / ".." / "a.md")
    assert not paths.inside(v.root, v.root.parent / "x.md")
    assert paths.inside(
        v.root, v.root / "resources" / ".." / "a.md"
    )  # back inside: resolve says so


@pytest.mark.parametrize("listed", [False, True])
def test_a_link_to_outside_is_refused_as_a_folder_and_as_a_page(v, tmp_path, listed):
    out = tmp_path / "outside"
    out.mkdir()
    (out / "secret.md").write_text("s", encoding="utf-8")
    link(v.root / "resources" / "door", out)
    with pytest.raises(VaultError):
        v._contained(v.root / "resources" / "door" / "secret.md", listed=listed)
    assert not paths.inside(v.root, v.root / "resources" / "door" / "secret.md")
    try:
        os.symlink(out / "secret.md", v.root / "resources" / "peek.md")
    except OSError:
        return  # a file link needs a privilege here; the folder link above is the same check
    with pytest.raises(VaultError):
        v._contained(v.root / "resources" / "peek.md", listed=listed)


def test_a_link_that_stays_inside_is_still_followed(v):
    (v.root / "resources" / "real").mkdir()
    (v.root / "resources" / "real" / "p.md").write_text("x", encoding="utf-8")
    link(v.root / "resources" / "alias", v.root / "resources" / "real")
    got = v._contained(v.root / "resources" / "alias" / "p.md", listed=True)
    assert got == (v.root / "resources" / "real" / "p.md").resolve()


def test_an_index_worker_refuses_a_page_outside_and_reads_one_inside(v, tmp_path):
    out = tmp_path / "elsewhere.md"
    out.write_text("---\ntitle: X\n---\nb\n", encoding="utf-8")
    inside = v.root / "resources" / "in.md"
    inside.write_text("---\ntitle: In\n---\nb\n", encoding="utf-8")
    root = str(v.root)
    assert index_parse.parse_one(("elsewhere", "resource", str(out), False, root))[0] == "err"
    assert index_parse.parse_one(("in", "resource", str(inside), False, root))[0] == "ok"


@pytest.mark.slow
@pytest.mark.perf
def test_the_listing_of_a_big_vault_is_checked_without_a_resolve_each(v):
    pages = []
    for i in range(3000):
        p = v.root / "resources" / f"p{i}.md"
        p.write_text(f"---\ntitle: P{i}\n---\nb\n", encoding="utf-8")
        pages.append(p)
    t = time.perf_counter()
    for p in pages:
        v._contained(p, listed=True)
    took = time.perf_counter() - t
    assert took < 1.5, took  # 0.3 s here; a resolve each took 1.2 s and 4 s on a vault of 10,000
