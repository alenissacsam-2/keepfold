"""`keepfold file-guard`: the opt-in PreToolUse hook that denies an agent's file tools on private
vault files (a fixture home and vault; the real ones are never read)."""

import json
import time

import pytest
from typer.testing import CliRunner

from keepfold import file_guard, taint
from keepfold.cli import app
from keepfold.vault.note import TRUTHY

pytestmark = pytest.mark.usefixtures("home")


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "vault"
    (root / "notes").mkdir(parents=True)
    (root / "people").mkdir()
    (root / "browse" / "private").mkdir(parents=True)
    (root / ".keepfold").mkdir()
    (root / "notes" / "open.md").write_text("---\nid: open\n---\nhello\n", encoding="utf-8")
    (root / "notes" / "secret.md").write_text(
        "---\nid: s\nprivate: yes\n---\nx\n", encoding="utf-8"
    )
    (root / "notes" / "shown.md").write_text("---\nprivate: false\n---\nx\n", encoding="utf-8")
    (root / "people" / "ana.md").write_text("---\nid: ana\n---\nx\n", encoding="utf-8")
    (root / "browse" / "private" / "day.md").write_text("x", encoding="utf-8")
    (root / ".keepfold" / "events.jsonl").write_text("{}", encoding="utf-8")
    return root


def on(vault, flag=True):
    taint.write_config({"vault": str(vault), "guard": {"file_reads": flag}})


def call(tool, vault=None, **args):
    return file_guard.run(json.dumps({"tool_name": tool, "tool_input": args, "cwd": str(vault)}))


def denied(out) -> bool:
    return json.loads(out)["hookSpecificOutput"]["permissionDecision"] == "deny" if out else False


@pytest.mark.parametrize(
    "rel", ["notes/secret.md", "people/ana.md", "browse/private/day.md", ".keepfold/events.jsonl"]
)
def test_read_of_a_private_path_is_denied(vault, rel):
    on(vault)
    out = call("Read", vault, file_path=str(vault / rel))
    assert denied(out)
    assert json.loads(out)["hookSpecificOutput"]["hookEventName"] == "PreToolUse"


def test_public_pages_and_outside_paths_pass_silently(vault, tmp_path):
    on(vault)
    (tmp_path / "other.md").write_text("---\nprivate: true\n---\n", encoding="utf-8")
    for p in ("notes/open.md", "notes/shown.md", "notes/missing.md"):
        assert call("Read", vault, file_path=str(vault / p)) == ""
    assert call("Read", vault, file_path=str(tmp_path / "other.md")) == ""
    assert call("Read", vault, file_path="relative-and-outside.md") == ""


def test_relative_path_resolves_from_the_session_dir(vault):
    on(vault)
    assert denied(call("Read", vault, file_path="notes/secret.md"))


def test_grep_and_glob(vault):
    on(vault)
    assert denied(call("Grep", vault, path=str(vault), pattern="x"))  # a folder reaches them all
    assert denied(call("Grep", vault, pattern="x"))  # no path: the session dir, the vault
    assert denied(call("Grep", vault, path=str(vault / "browse" / "private"), pattern="x"))
    assert denied(call("Glob", vault, path=str(vault / ".keepfold"), pattern="*"))
    assert call("Grep", vault, path=str(vault / "notes" / "open.md"), pattern="x") == ""


def test_bash_naming_a_protected_path(vault):
    on(vault)
    root = str(vault)
    assert denied(call("Bash", vault, command=f"cat {root}/.keepfold/events.jsonl"))
    assert denied(call("Bash", vault, command=f"type {root}\\browse\\private\\day.md"))
    assert denied(call("Bash", vault, command=f"head -3 {root}/notes/secret.md"))
    assert denied(call("PowerShell", vault, command="ls .keepfold"))  # relative, cwd in vault
    assert call("Bash", vault, command=f"cat {root}/notes/open.md") == ""
    assert call("Bash", None, command="git log -p") == ""  # cwd outside, no vault path
    assert call("Bash", vault, command="git status") == ""
    assert call("Bash", None, command="ls .keepfold") == ""  # cwd outside the vault


@pytest.mark.parametrize("rel", ["app.json", "keys/redaction-keys", "sync/abc.json", "team.json"])
def test_secret_files_in_the_keepfold_home_are_denied(vault, home, rel):
    on(vault)
    p = home / ".keepfold" / rel
    assert denied(call("Read", vault, file_path=str(p)))
    assert denied(call("Bash", vault, command=f"cat {p}"))
    assert denied(call("PowerShell", vault, command=f"Get-Content {str(p).replace('/', chr(92))}"))
    assert denied(call("Bash", vault, command=f"cat ~/.keepfold/{rel}"))
    assert denied(call("Bash", vault, command=f"type $HOME/.keepfold/{rel}"))


def test_keepfold_home_search_and_allowed_files(vault, home):
    on(vault)
    kf = home / ".keepfold"
    assert denied(call("Grep", vault, path=str(kf), pattern="x"))
    assert denied(call("Grep", vault, path=str(kf / "keys"), pattern="x"))
    assert call("Read", vault, file_path=str(kf / "config.yaml")) == ""
    assert call("Bash", home, command=f"cat {kf}/config.yaml") == ""  # cwd outside the vault
    assert call("Bash", home, command="cat ~/.keepfold/config.yaml") == ""
    assert call("Read", vault, file_path=str(kf / "app.json.txt")) == ""


def test_secret_files_pass_when_the_guard_is_off(vault, home):
    taint.write_config({"vault": str(vault)})
    assert call("Read", vault, file_path=str(home / ".keepfold" / "app.json")) == ""


def test_off_by_default_and_when_off(vault):
    taint.write_config({"vault": str(vault)})
    assert call("Read", vault, file_path=str(vault / "notes/secret.md")) == ""
    on(vault, False)
    assert call("Read", vault, file_path=str(vault / "notes/secret.md")) == ""


def test_no_vault_configured_allows(vault):
    taint.write_config({"guard": {"file_reads": True}})
    assert call("Read", vault, file_path=str(vault / "notes/secret.md")) == ""


def test_unreadable_config_fails_open_and_logs(vault, home):
    (home / ".keepfold").mkdir(exist_ok=True)
    (home / ".keepfold" / "config.yaml").write_text("guard: [file_reads\n", encoding="utf-8")
    assert call("Read", vault, file_path=str(vault / "notes/secret.md")) == ""
    assert "file_guard" in (home / ".keepfold" / "logs" / "crash.log").read_text(encoding="utf-8")


@pytest.mark.parametrize("raw", ["", "not json", "[]", '{"tool_name": "Read"}', '{"tool_name": 3}'])
def test_garbage_input_allows(vault, raw):
    on(vault)
    assert file_guard.run(raw) == ""


def test_other_tools_are_not_judged(vault):
    on(vault)
    assert call("WebFetch", vault, url="x", file_path=str(vault / ".keepfold/events.jsonl")) == ""


def test_a_private_flag_past_the_first_8_kb_of_front_matter_is_read(vault):
    on(vault)
    pad = "".join(f"k{i}: v\n" for i in range(2000))  # over 8 KB before the flag
    late = vault / "notes" / "late.md"
    late.write_text("---\nid: late\n" + pad + "private: yes\n---\nx\n", encoding="utf-8")
    assert denied(call("Read", vault, file_path=str(late)))


def test_front_matter_that_never_closes_fails_closed(vault):
    on(vault)
    cut = vault / "notes" / "cut.md"
    cut.write_text("---\nid: cut\nbody with no closing line\n", encoding="utf-8")
    assert denied(call("Read", vault, file_path=str(cut)))


def test_paths_compare_case_blind_on_macos(vault, monkeypatch):
    monkeypatch.setattr(file_guard.sys, "platform", "darwin")
    assert file_guard._norm(vault / "Notes") == file_guard._norm(vault / "notes")


def test_the_truthy_words_match_the_vault_rule():
    assert file_guard._TRUTHY == TRUTHY


def test_the_decision_is_fast(vault):
    on(vault)
    raw = json.dumps(
        {"tool_name": "Read", "tool_input": {"file_path": str(vault / "notes/open.md")}}
    )
    file_guard.run(raw)
    t = time.process_time()  # CPU time: a loaded box does not count
    for _ in range(20):
        file_guard.run(raw)
    assert (time.process_time() - t) / 20 < 0.02


def test_guard_command_and_doctor_row(vault):
    from keepfold import doctor

    r = CliRunner()
    assert r.invoke(app, ["guard", "status"]).stdout.strip() == "file guard off"
    assert doctor.check_file_guard()[2] == "off"
    assert r.invoke(app, ["guard", "on"]).exit_code == 0
    assert file_guard.enabled(taint.config())
    assert json.loads(r.invoke(app, ["guard", "status", "--json"]).stdout) == {"file_reads": True}
    assert doctor.check_file_guard()[2].startswith("on")
    r.invoke(app, ["guard", "off"])
    assert not file_guard.enabled(taint.config())


def test_the_plugin_registers_the_hook():
    from keepfold.update import CHECKOUT

    hooks = json.loads((CHECKOUT / "plugin/hooks/hooks.json").read_text("utf-8"))["hooks"]
    [g] = hooks["PreToolUse"]
    assert "keepfold file-guard" in g["hooks"][0]["command"]
    assert {"Read", "Grep", "Glob", "Bash"} <= set(g["matcher"].strip("^()$").split("|"))


def test_guard_on_and_off_keep_the_marker_and_doctor_checks_they_agree(vault, home, monkeypatch):
    from keepfold import doctor

    r = CliRunner()
    marker = home / ".keepfold" / "file-guard.on"
    assert not marker.exists()
    monkeypatch.setattr("shutil.which", lambda name: None)
    out = r.invoke(app, ["guard", "on"])
    assert marker.is_file() and "bash was not found" in out.output
    assert doctor.check_file_guard()[0] == "PASS"
    marker.unlink()  # config says on, the hook's gate says off
    assert doctor.check_file_guard()[0] == "WARN"
    r.invoke(app, ["guard", "on"])
    r.invoke(app, ["guard", "off"])
    assert not marker.exists() and doctor.check_file_guard()[2] == "off"


def test_the_hook_gates_in_the_shell_before_starting_keepfold():
    from keepfold.update import CHECKOUT

    hooks = json.loads((CHECKOUT / "plugin/hooks/hooks.json").read_text("utf-8"))["hooks"]
    h = hooks["PreToolUse"][0]["hooks"][0]
    assert h["shell"] == "bash"
    assert h["command"] == (
        '[ -f "${KEEPFOLD_HOME:-$HOME/.keepfold}/file-guard.on" ] || exit 0; '
        "keepfold file-guard; exit 0"
    )
    assert file_guard.marker().name == "file-guard.on"


@pytest.fixture
def subject(vault):
    """A private area with a concept under it and a mistake about that concept; none of the
    three pages says `private` itself."""
    (vault / "catalog.yaml").write_text(
        'schema: 1\ndomains:\n  - id: "dsa"\n    title: "DSA"\n    areas:\n'
        '      - id: "dsa.diary"\n        title: "Diary"\n        concepts:\n'
        '          - id: "slip"\n            title: "Slip"\n            aliases: []\n'
        "            requires: []\n",
        encoding="utf-8",
    )
    (vault / "areas").mkdir()
    (vault / "areas" / "dsa.diary.md").write_text(
        '---\nid: "dsa.diary"\nkind: "area"\ndomain: "dsa"\nprivate: true\n---\nx\n',
        encoding="utf-8",
    )
    (vault / "concepts").mkdir()
    (vault / "concepts" / "slip.md").write_text(
        '---\nid: "slip"\ndomain: "dsa"\nparent: "[[dsa.diary]]"\n---\nx\n', encoding="utf-8"
    )
    (vault / "mistakes").mkdir()
    (vault / "mistakes" / "slip-up.md").write_text(
        '---\nid: "slip-up"\nconcepts: ["[[slip]]"]\n---\nx\n', encoding="utf-8"
    )
    return vault


@pytest.mark.parametrize("rel", ["concepts/slip.md", "mistakes/slip-up.md"])
def test_a_page_under_a_private_subject_is_denied(subject, rel):
    on(subject)
    assert denied(call("Read", subject, file_path=str(subject / rel)))
    assert denied(call("Bash", subject, command=f"head -3 {subject}/{rel}"))
    assert call("Read", subject, file_path=str(subject / "notes" / "open.md")) == ""


def test_a_command_with_the_app_token_header_is_denied(vault):
    on(vault)
    curl = 'curl -s -H "X-Keepfold-Token: abc123" http://127.0.0.1:8765/api/home'
    assert denied(call("Bash", vault, command=curl))
    assert denied(call("PowerShell", vault, command=curl.replace("curl -s", "iwr").lower()))
    assert call("Bash", vault, command="curl -s http://127.0.0.1:8765/") == ""


# ---- R4 package D: git history, raw sources, saved chats, the guard's own files -----------


def test_the_git_folder_is_protected_like_keepfold(vault):
    on(vault)
    (vault / ".git").mkdir()
    (vault / ".git" / "config").write_text("[core]", encoding="utf-8")
    (vault / ".gitignore").write_text("x", encoding="utf-8")
    assert denied(call("Read", vault, file_path=str(vault / ".git" / "config")))
    assert denied(call("Bash", vault, command=f"cat {vault}/.git/config"))
    assert call("Read", vault, file_path=str(vault / ".gitignore")) == ""  # not the folder
    assert call("Bash", vault, command=f"cat {vault}/.gitignore") == ""


@pytest.mark.parametrize(
    "cmd",
    [
        "git log -p",
        "git --no-pager show HEAD~1",
        "git -C {root} diff",
        "GIT Blame notes/x.md",
        'git -c "core.pager=cat" grep -n x',
        "git cat-file -p HEAD:a",
        "git stash show -p",
    ],
)
def test_a_git_history_reader_aimed_at_the_vault_is_denied(vault, cmd):
    on(vault)
    cmd = cmd.format(root=vault)
    assert denied(call("Bash", vault, command=cmd))  # run from inside the vault
    assert denied(call("PowerShell", None, command=f"git -C {vault} log"))  # a vault path named


def test_git_commands_that_read_no_history_pass_in_the_vault(vault):
    on(vault)
    assert call("Bash", None, command="git log -p") == ""  # cwd outside, no vault path
    assert call("Bash", vault, command="git status") == ""
    assert call("Bash", vault, command='git commit -m "show the log"') == ""
    assert call("Bash", vault, command="git add -A && git push") == ""


def test_a_raw_file_of_a_private_resource_is_denied(vault):
    on(vault)
    (vault / "raw").mkdir()
    (vault / "resources").mkdir()
    pages = {"priv": "private: true", "pub": "private: false"}
    for rid, flag in pages.items():
        (vault / "resources" / f"{rid}.md").write_text(
            f"---\nid: {rid}\nsource: raw/{rid}.md\n{flag}\n---\nx\n", encoding="utf-8"
        )
        (vault / "raw" / f"{rid}.md").write_text("original text", encoding="utf-8")
    (vault / "raw" / "orphan.md").write_text("no page names it", encoding="utf-8")
    assert denied(call("Read", vault, file_path=str(vault / "raw" / "priv.md")))
    assert denied(call("Bash", vault, command=f"cat {vault}/raw/priv.md"))
    assert call("Read", vault, file_path=str(vault / "raw" / "pub.md")) == ""
    assert call("Read", vault, file_path=str(vault / "raw" / "orphan.md")) == ""


def test_the_saved_chats_folder_is_denied(vault, home, monkeypatch):
    on(vault)
    monkeypatch.delenv("KEEPFOLD_CHAT_EXPORT_DIR")  # the suite pins it away from the home
    chat = home / ".keepfold" / "claude-chat" / "c1.json"
    assert denied(call("Read", vault, file_path=str(chat)))
    assert denied(call("Grep", vault, path=str(chat.parent), pattern="x"))
    assert call("Read", vault, file_path=str(home / ".keepfold" / "claude-chats-notes.txt")) == ""
    other = home / "elsewhere"  # the env override moves the folder
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(other))
    assert denied(call("Read", vault, file_path=str(other / "c.json")))
    assert call("Read", vault, file_path=str(chat)) == ""


def test_the_guard_reads_the_chat_export_folder_as_chats_does(home, monkeypatch):
    from keepfold import chats

    assert file_guard._norm(chats.export_root()) in file_guard._secret_paths()
    monkeypatch.setenv("KEEPFOLD_CHAT_EXPORT_DIR", str(home / "moved"))
    assert file_guard._norm(chats.export_root()) in file_guard._secret_paths()


@pytest.mark.parametrize("name", ["file-guard.on", "config.yaml"])
@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit"])
def test_writing_the_guards_own_files_is_denied_but_reading_config_is_not(vault, home, name, tool):
    on(vault)
    p = home / ".keepfold" / name
    assert denied(call(tool, vault, file_path=str(p)))
    assert call(tool, vault, file_path=str(home / ".keepfold" / f"{name}.txt")) == ""
    if name == "config.yaml":
        assert call("Read", vault, file_path=str(p)) == ""


@pytest.mark.parametrize(
    "cmd",
    [
        "rm ~/.keepfold/file-guard.on",
        "del %USERPROFILE%\\.keepfold\\config.yaml",
        "echo x > ~/.keepfold/config.yaml",
        "sed -i s/true/false/ ~/.keepfold/config.yaml",
        "Set-Content ~/.keepfold/config.yaml 'a: b'",
        "Remove-Item ~/.keepfold/file-guard.on",
    ],
)
def test_a_command_writing_the_guards_own_files_is_denied(vault, home, cmd):
    on(vault)
    assert denied(call("Bash", home, command=cmd))


@pytest.mark.parametrize(
    "cmd",
    ["cat ~/.keepfold/config.yaml", "grep guard ~/.keepfold/config.yaml 2>&1", "ls ~/.keepfold"],
)
def test_a_command_reading_the_guards_own_files_passes(vault, home, cmd):
    on(vault)
    assert call("Bash", home, command=cmd) == ""


@pytest.mark.parametrize(
    "command",
    [
        "keepfold guard off",
        "uv run keepfold guard off",
        "uv run keepfold.exe backup --to D:/x",
        "python -m keepfold export context",
        "KEEPFOLD restore a.zip b",
        '"keepfold" restore a.zip b',
    ],
)
def test_guard_blocks_the_cli_that_switches_it_off_or_copies_the_vault(vault, command):
    on(vault)
    assert denied(call("Bash", vault, command=command))
    assert denied(call("PowerShell", vault, command=command))


def test_guard_allows_other_keepfold_commands(vault):
    on(vault)
    for c in ("keepfold find notes", "uv run keepfold --help", "keepfold_backup x"):
        assert call("Bash", vault, command=c) == ""


def test_the_macos_case_fold_reaches_a_shell_command_text(vault, tmp_path, monkeypatch):
    """On darwin `_norm` lower-cases the root, so the command text is lower-cased too (a mixed-case
    temp path such as /private/var/.../T/... named in a command); run on any OS."""
    monkeypatch.setattr(file_guard.sys, "platform", "darwin")
    mixed = tmp_path / "MixedCase"
    vault.rename(mixed)
    on(mixed)
    assert denied(call("PowerShell", None, command=f"git -C {mixed} log"))
    assert denied(call("Bash", mixed, command=f"cat {mixed}/.keepfold/events.jsonl"))
