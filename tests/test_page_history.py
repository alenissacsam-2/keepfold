"""G29: `keepfold history` lists the commits that changed a page, shows an old version and puts it
back; it is off when git is off, and it never shows or restores a forgotten page."""

import json

import pytest
from conftest import git
from typer.testing import CliRunner

from keepfold import forget, page_history, taint
from keepfold.cli import app
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")

S1, S2 = "s_01ARZ3NDEKTSV4RRFFQ69G5FAV", "s_01ARZ3NDEKTSV4RRFFQ69G5FAW"
PAGE = "g29-page"
V1 = '---\ntitle: "G29"\n---\n# G29\n\nfirst line\n'
V2 = V1 + "second line\nthird line\n"
V3 = V2.replace("first line\n", "")


def put(root, text, subject, rel="notes/g29-page.md"):
    (root / rel).parent.mkdir(parents=True, exist_ok=True)
    (root / rel).write_bytes(text.encode("utf-8"))
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", subject)
    return git(root, "rev-parse", "HEAD").strip()


@pytest.fixture
def hist(root):
    """root with the page in three commits: two sessions and one hand edit."""
    shas = [
        put(root, V1, f"keepfold: session {S1} learn"),
        put(root, V2, f"keepfold: session {S2} learn"),
        put(root, V3, "hand edit"),
    ]
    return root, shas


def cli(root, *args):
    return CliRunner().invoke(app, ["history", PAGE, *args, "--vault", str(root)])


def test_git_off_says_history_is_off(hist, monkeypatch):
    root, shas = hist
    monkeypatch.setattr(taint, "config", lambda: {"git": {"enabled": False}})
    h = page_history.history(Vault(root), PAGE)
    assert h["on"] is False and "git is off" in h["why"] and "Keep the vault's history" in h["why"]
    for args in ((), ("--show", shas[0]), ("--restore", shas[0])):
        r = cli(root, *args)
        assert r.exit_code == 0 and r.output.startswith("History is off: git is off"), r.output
    assert json.loads(cli(root, "--json").output)["on"] is False


def test_no_repo_and_no_git_say_why(root_plain, monkeypatch):
    (root_plain / ".git").rename(root_plain / "dotgit")
    assert "no git repo" in page_history.history(Vault(root_plain), PAGE)["why"]
    monkeypatch.setattr(page_history.session, "git_exe", lambda: None)
    assert "not installed" in page_history.history(Vault(root_plain), PAGE)["why"]


def test_two_sessions_list_newest_first(hist):
    root, shas = hist
    h = page_history.history(Vault(root), PAGE)
    assert h["on"] and h["page"] == PAGE
    assert [c["rev"] for c in h["commits"]] == [s[:10] for s in reversed(shas)]
    assert [c["session"] for c in h["commits"]] == [None, S2, S1]
    assert [(c["added"], c["removed"]) for c in h["commits"]] == [(0, 1), (2, 0), (6, 0)]
    assert {c["path"] for c in h["commits"]} == {"notes/g29-page.md"}
    assert len(page_history.history(Vault(root), PAGE, limit=1)["commits"]) == 1
    r = cli(root)
    assert r.exit_code == 0 and f"  {S2}" in r.output and shas[0][:10] in r.output


def test_older_cortex_subjects_count(root):
    put(root, V1, f"cortex: undo {S1}")
    assert page_history.history(Vault(root), PAGE)["commits"][0]["session"] == S1


def test_json_shape(hist):
    root, _ = hist
    data = json.loads(cli(root, "--json").output)
    assert set(data) == {"on", "page", "commits"} and data["on"] is True
    assert set(data["commits"][0]) == {"rev", "day", "session", "added", "removed", "path"}
    assert len(data["commits"][0]["day"]) == 10


def test_show_an_older_version(hist):
    root, shas = hist
    assert page_history.show(Vault(root), PAGE, shas[0][:10]) == V1
    assert page_history.show(Vault(root), PAGE, shas[1].upper()) == V2
    r = cli(root, "--show", shas[0][:8])
    assert r.exit_code == 0 and r.output == V1.rstrip("\n") + "\n"
    j = json.loads(cli(root, "--show", shas[0][:8], "--json").output)
    assert j["text"] == V1 and j["rev"] == shas[0][:8]


def test_show_strips_control_characters(root):
    sha = put(root, "# T\n\x1b[31mred\x1b[0m\r\x07\tkeep‮end\n", "dirty page")
    out = page_history.show(Vault(root), PAGE, sha)
    assert out == "# T\n[31mred[0m\tkeepend\n"


def test_restore_puts_the_old_text_back_and_commits(hist):
    root, shas = hist
    v = Vault(root)
    r = page_history.restore(v, PAGE, shas[1][:10])
    assert r["changed"] and r["from"] == shas[1][:10] and r["commit"]
    assert (root / "notes/g29-page.md").read_text(encoding="utf-8") == V2
    assert git(root, "log", "-1", "--format=%s").strip() == f"keepfold: restore {PAGE} {r['from']}"
    assert git(root, "status", "--porcelain") == ""
    top = page_history.history(v, PAGE)["commits"][0]
    assert top["rev"] == r["commit"] and (top["added"], top["removed"]) == (1, 0)
    again = page_history.restore(v, PAGE, shas[1])
    assert again["changed"] is False and again["commit"] is None


def test_restore_from_the_cli(hist):
    root, shas = hist
    r = cli(root, "--restore", shas[0][:10], "--json")
    assert r.exit_code == 0, r.output
    assert json.loads(r.output)["changed"] is True
    assert (root / "notes/g29-page.md").read_text(encoding="utf-8") == V1
    assert git(root, "log", "-1", "--format=%s").startswith("keepfold: restore")
    assert git(root, "status", "--porcelain") == ""


def test_restore_keeps_crlf(root):
    git(root, "config", "core.autocrlf", "false")  # else Windows git stores the page as LF
    sha = put(root, "# T\r\nline\r\n", "crlf")
    put(root, "# T\nline\nmore\n", "lf")
    page_history.restore(Vault(root), PAGE, sha)
    assert (root / "notes/g29-page.md").read_bytes() == b"# T\r\nline\r\n"


def test_restore_refuses_a_dirty_tree_and_a_busy_repo(hist):
    root, shas = hist
    (root / "inbox.md").write_text("- hand edit\n", encoding="utf-8")
    with pytest.raises(VaultError, match="uncommitted changes"):
        page_history.restore(Vault(root), PAGE, shas[0])
    assert (root / "notes/g29-page.md").read_text(encoding="utf-8") == V3
    git(root, "checkout", "--", "inbox.md")
    (root / ".git" / "MERGE_HEAD").write_text(shas[0] + "\n")
    with pytest.raises(VaultError, match="mid-operation"):
        page_history.restore(Vault(root), PAGE, shas[0])


@pytest.mark.parametrize(
    "bad",
    [
        "--help",
        "-1",
        "abc",
        "zzzzzzz",
        "HEAD",
        "HEAD~1",
        "0123456789abcdef0123456789abcdef01234567",
        "a" * 41,
        "",
    ],
)
def test_a_bad_rev_is_refused(hist, bad):
    root, _ = hist
    for fn in (page_history.show, page_history.restore):
        with pytest.raises(VaultError) as e:
            fn(Vault(root), PAGE, bad)
        assert e.value.code == "invalid_argument"
    assert (root / "notes/g29-page.md").read_text(encoding="utf-8") == V3


def test_a_rev_that_does_not_touch_the_page_is_refused(hist):
    root, _ = hist
    other = put(root, "# other\n", "other page", rel="notes/other.md")
    init = git(root, "rev-list", "--max-parents=0", "HEAD").strip()
    for rev in (other, init):
        with pytest.raises(VaultError, match="not a commit that changed this page"):
            page_history.show(Vault(root), PAGE, rev)
        r = cli(root, "--restore", rev)
        assert r.exit_code == 1 and "not a commit that changed this page" in r.output


def test_a_page_that_moved_is_followed(hist):
    root, shas = hist
    (root / "resources").mkdir(exist_ok=True)
    git(root, "mv", "notes/g29-page.md", "resources/g29-page.md")
    git(root, "commit", "-q", "-m", "keepfold: cli move")
    commits = page_history.history(Vault(root), PAGE)["commits"]
    assert len(commits) == 4 and commits[0]["path"] == "resources/g29-page.md"
    assert commits[1]["path"] == "notes/g29-page.md"
    assert page_history.show(Vault(root), PAGE, shas[0]) == V1  # at its old path
    with pytest.raises(VaultError):
        page_history.history(Vault(root), "no-such-page")


def test_a_deleted_page_has_history_but_its_delete_has_no_text(hist):
    root, shas = hist
    git(root, "rm", "-q", "notes/g29-page.md")
    git(root, "commit", "-q", "-m", "gone")
    assert len(page_history.history(Vault(root), PAGE)["commits"]) == 4
    with pytest.raises(VaultError, match="deleted the page"):
        page_history.show(Vault(root), PAGE, git(root, "rev-parse", "HEAD").strip())
    assert page_history.restore(Vault(root), PAGE, shas[0])["changed"]
    assert (root / "notes/g29-page.md").read_text(encoding="utf-8") == V1


def test_a_forgotten_page_lists_commits_but_shows_and_restores_nothing(root):
    canary = "zqcanary9x"
    sha = put(root, f"# G29\n\nThe {canary} kiln stands here.\n", f"keepfold: session {S1} learn")
    v = Vault(root)
    forget.forget(v, PAGE)
    assert not (root / "notes/g29-page.md").exists()
    h = page_history.history(v, PAGE)
    assert h["on"] and h["commits"] and canary not in json.dumps(h)
    for fn in (page_history.show, page_history.restore):
        with pytest.raises(VaultError, match="was forgotten") as e:
            fn(v, PAGE, sha)
        assert e.value.code == "forgotten" and canary not in str(e.value)
    r = cli(root, "--show", sha)
    assert r.exit_code == 1 and canary not in r.output
    assert not (root / "notes/g29-page.md").exists()


def test_a_version_with_forgotten_text_is_refused(root):
    canary = "zqcanary9x"
    put(root, "# T\n\nkeep this\n", "v1")
    old = put(root, f"# T\n\nthe {canary} kiln is here\n", "v2")
    put(root, "# T\n\nkeep this\n", "v3")
    v = Vault(root)
    from keepfold import tombstone

    tombstone.add(v, tombstone.phrases([f"the {canary} kiln"], []), "phrases")
    with pytest.raises(VaultError, match="forget") as e:
        page_history.show(v, PAGE, old)
    assert canary not in str(e.value)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "ledger")
    with pytest.raises(VaultError, match="forget"):
        page_history.restore(v, PAGE, old)
    assert canary not in (root / "notes/g29-page.md").read_text(encoding="utf-8")


def test_private_browse_pages_have_no_history(root):
    put(root, "# day\n", "private", rel="browse/private/2026-11-01.md")
    for page in ("2026-11-01", "browse/private/2026-11-01"):
        h = page_history.history(Vault(root), page)
        assert h["on"] is False and "private browsing" in h["why"]
    r = CliRunner().invoke(app, ["history", "browse/private/2026-11-01", "--vault", str(root)])
    assert r.exit_code == 0 and r.output.startswith("History is off: private browsing")


def test_options_and_ids_are_checked(hist):
    root, shas = hist
    r = cli(root, "--show", shas[0], "--restore", shas[1])
    assert r.exit_code == 1 and "not both" in r.output
    for bad in ("../x", "-x", "bad id", "nosuchfolder/x"):
        with pytest.raises(VaultError):
            page_history.history(Vault(root), bad)
