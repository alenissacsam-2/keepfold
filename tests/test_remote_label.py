"""The folder label: a salted HMAC key plus, by default, up to three project-name slugs. The
server must learn nothing of the path, and the same project must always get the same key."""

import hashlib
import hmac
import os
import re
import tempfile
from pathlib import Path

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st
from remote_cfg import OTHER_SALT, SALT, make_cfg

from keepfold import projectid, taint
from keepfold.remote import label
from keepfold.remote.label import LABEL_RE, RemoteArgs, RemoteArgsError

pytestmark = pytest.mark.usefixtures("home")


def _repo(tmp_path: Path, name="Main Tree", origin="https://example.com/Org/Repo-Name.git"):
    """A repo folder with an origin, and a linked worktree of it called `wt`; (main, worktree)."""
    main = tmp_path / name
    git = main / ".git"
    (git / "worktrees" / "wt").mkdir(parents=True)
    (git / "config").write_text(f'[remote "origin"]\n\turl = {origin}\n', encoding="utf-8")
    (git / "worktrees" / "wt" / "commondir").write_text("../..", encoding="utf-8")
    wt = tmp_path / "wt"
    wt.mkdir()
    (wt / ".git").write_text(f"gitdir: {git / 'worktrees' / 'wt'}", encoding="utf-8")
    return main, wt


def test_the_same_folder_gives_the_same_label(tmp_path):
    cfg = make_cfg()
    assert label.make(cfg, (str(tmp_path), None)) == label.make(cfg, (str(tmp_path), None))


def test_two_salts_give_different_keys_for_one_folder(tmp_path):
    dirs = (str(tmp_path), None)
    one = label.make(make_cfg(label_mode="hash"), dirs)
    two = label.make(make_cfg(label_mode="hash", label_salt=OTHER_SALT), dirs)
    assert one != two


def test_two_folders_give_different_keys(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    cfg = make_cfg(label_mode="hash")
    assert label.make(cfg, (str(tmp_path / "a"), None)) != label.make(
        cfg, (str(tmp_path / "b"), None)
    )


def test_the_key_is_the_documented_hmac_and_not_a_plain_hash_of_the_path(tmp_path):
    folder = tmp_path.resolve()
    data = os.path.normcase(str(folder)).encode()
    want = hmac.new(bytes.fromhex(SALT), data, hashlib.sha256).hexdigest()[:16]
    assert label.make(make_cfg(label_mode="hash"), (str(tmp_path), None)) == want
    assert want != hashlib.sha256(data).hexdigest()[:16]


def test_the_salt_and_the_path_never_appear_in_the_label(tmp_path):
    out = label.make(make_cfg(), (str(tmp_path), None))
    assert SALT not in out and SALT[:16] not in out
    assert str(tmp_path) not in out and os.sep not in out


def test_a_worktree_and_the_main_tree_share_one_key(tmp_path):
    main, wt = _repo(tmp_path)
    cfg = make_cfg(label_mode="hash")
    assert label.make(cfg, (str(main), None)) == label.make(cfg, (str(wt), None))


def test_a_subfolder_of_a_repo_shares_the_repos_key(tmp_path):
    main, _ = _repo(tmp_path)
    (main / "src" / "deep").mkdir(parents=True)
    cfg = make_cfg(label_mode="hash")
    assert label.make(cfg, (str(main / "src" / "deep"), None)) == label.make(cfg, (str(main), None))


def test_claude_project_dir_beats_the_cwd(tmp_path):
    (tmp_path / "proj").mkdir()
    (tmp_path / "proj" / "sub").mkdir()
    cfg = make_cfg(label_mode="hash")
    proj = str(tmp_path / "proj")
    assert label.make(cfg, (str(tmp_path / "proj" / "sub"), proj)) == label.make(cfg, (proj, None))
    assert label.make(cfg, (str(tmp_path), proj)) == label.make(cfg, (proj, None))


def test_names_mode_sends_the_repo_names_as_slugs(tmp_path):
    main, wt = _repo(tmp_path)
    got = label.make(make_cfg(), (str(wt), None))
    key, names = label.split(got)
    assert re.fullmatch(r"[0-9a-f]{16}", key)
    assert names == ["main-tree", "repo-name", "wt"]


def test_a_plain_folder_is_named_by_its_own_slug(tmp_path):
    folder = tmp_path / "My Thesis (draft)"
    folder.mkdir()
    assert label.split(label.make(make_cfg(), (str(folder), None)))[1] == ["my-thesis-draft"]


def test_at_most_three_names_are_kept_without_duplicates(tmp_path, monkeypatch):
    monkeypatch.setattr(projectid, "names", lambda cwd: ["A", "a!", "b", "c", "d", "e"])
    assert label.split(label.make(make_cfg(), (str(tmp_path), None)))[1] == ["a", "b", "c"]


def test_hash_mode_sends_a_key_and_no_names(tmp_path):
    main, _ = _repo(tmp_path)
    got = label.make(make_cfg(label_mode="hash"), (str(main), None))
    assert re.fullmatch(r"[0-9a-f]{16}", got)


def test_none_mode_sends_no_label(tmp_path):
    assert label.make(make_cfg(label_mode="none"), (str(tmp_path), None)) is None


def test_no_usable_folder_sends_no_label():
    for dirs in ((None, None), ("", ""), (3, None)):
        assert label.make(make_cfg(), dirs) is None
    assert label.anchor((None, None)) is None


def test_a_null_byte_in_a_folder_is_never_a_crash_or_a_bad_label():
    got = label.make(make_cfg(), ("a\x00b", None))
    assert got is None or LABEL_RE.fullmatch(got)


def test_slug_matches_the_prime_hooks_for_names_that_fit():
    from keepfold import prime_hook

    for text in ("K-Graph", "My Thesis (draft)", "ünïcode Ünit", "a__b", "--x--", "Ünï", ""):
        assert label.slug(text) == prime_hook._slug(text)


def test_slug_is_cut_to_64_and_never_ends_in_a_dash():
    got = label.slug("a" * 62 + " b")
    assert len(got) <= 64 and not got.endswith("-")
    assert LABEL_RE.fullmatch("0123456789abcdef:" + label.slug("x" * 200))


@pytest.mark.parametrize(
    "text",
    [
        "0123456789abcdef",
        "0123456789abcdef:a",
        "0123456789abcdef:a,b,c",
        "0123456789abcdef:a-b,c1",
    ],
)
def test_the_label_regex_accepts_valid_labels(text):
    assert LABEL_RE.fullmatch(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "0123456789abcde",
        "0123456789ABCDEF",
        "0123456789abcdef:",
        "0123456789abcdef:a,b,c,d",
        "0123456789abcdef:-a",
        "0123456789abcdef:a-",
        "0123456789abcdef:A",
        "0123456789abcdef:a/b",
        "0123456789abcdef:a b",
        "0123456789abcdef\n",
        "C:\\Users\\x",
    ],
)
def test_the_label_regex_refuses_everything_else(text):
    assert not LABEL_RE.fullmatch(text)


ROOT = Path(tempfile.gettempdir()) / "keepfold-label-props"  # never created: only named


@given(
    name=st.text(
        st.characters(blacklist_categories=("Cs", "Cc"), blacklist_characters='\\/:*?"<>|'),
        min_size=1,
        max_size=40,
    ),
    mode=st.sampled_from(["names", "hash"]),
)
def test_every_label_matches_the_regex_and_carries_no_path(name, mode):
    assume(name.strip(". ") == name and name)
    got = label.make(make_cfg(label_mode=mode), (str(ROOT / name), None))
    assume(got is not None)  # Windows refuses to resolve a few reserved names: that is no label
    assert LABEL_RE.fullmatch(got)
    assert not any(c in got for c in "\\/ ") and got.count(":") <= 1


def test_remote_args_to_args_for_each_case():
    assert RemoteArgs().to_args() == ["--remote-protocol", "1"]
    assert RemoteArgs("0123456789abcdef:a").to_args() == [
        "--remote-protocol", "1", "--remote-label", "0123456789abcdef:a",
    ]  # fmt: skip
    assert RemoteArgs(None, True).to_args() == ["--remote-protocol", "1", "--remote-excluded"]


def test_parse_gives_none_when_no_remote_flag_was_given():
    assert RemoteArgs.parse(None) is None


def test_parse_round_trips_what_to_args_writes():
    got = RemoteArgs.parse("1", "0123456789abcdef:a,b")
    assert got == RemoteArgs("0123456789abcdef:a,b", False)
    assert RemoteArgs.parse("1") == RemoteArgs(None, False)
    assert RemoteArgs.parse("1", None, True) == RemoteArgs(None, True)


@pytest.mark.parametrize(
    ("args", "code"),
    [
        ((None, "0123456789abcdef"), 2),  # a flag without the protocol
        ((None, None, True), 2),
        (("2",), 3),
        (("0",), 3),
        (("x",), 3),
        (("１",), 3),  # a full-width digit is not a protocol number
        (("1", "bad label"), 2),
        (("1", "C:\\Users\\alen\\Clients"), 2),
        (("1", "0123456789abcdef", True), 2),  # excluded and a label exclude each other
    ],
)
def test_parse_refuses_what_a_server_must_refuse(args, code):
    with pytest.raises(RemoteArgsError) as e:
        RemoteArgs.parse(*args)
    assert e.value.code == code


def test_preview_says_what_would_be_sent(tmp_path, monkeypatch):
    main, _ = _repo(tmp_path)
    dirs = (str(main), None)
    assert "main-tree, repo-name" in label.preview(make_cfg(), dirs)
    assert label.preview(make_cfg(label_mode="hash"), dirs) == "only a key"
    assert label.preview(make_cfg(label_mode="none"), dirs) == "nothing"
    monkeypatch.setattr(taint, "excluded", lambda *d: "somewhere")
    assert "excluded; nothing is sent" in label.preview(make_cfg(), dirs)
