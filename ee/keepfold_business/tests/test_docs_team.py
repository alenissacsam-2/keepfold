"""docs/TEAM.md names only things that exist: every `keepfold business ...` command and option, the
`team.yaml` keys, the license and token numbers, and the audit actions, read from the code."""

import dataclasses
import re
import shlex
from pathlib import Path

import typer.main
from keepfold_business import audit, cli, license, tokens, web_auth
from keepfold_business import config as cfgmod
from keepfold_business import root as rootmod

ROOT = Path(__file__).resolve().parents[3]
TEXT = (ROOT / "docs" / "TEAM.md").read_text(encoding="utf-8")
SRC = Path(cli.__file__).parent
# the commands that parse their own arguments: their words are checked against the module's source
PASS = {
    "users": "users.py",
    "token": "tokens.py",
    "kill": "tokens.py",
    "audit": "audit.py",
    "backup": "rootbackup.py",
    "export": "exports.py",
    "forget": "cascade.py",
    "hold": "cascade.py",
    "groups": "groups.py",
    "import": "teamimport.py",
    "connector": "conn.py conn_ids.py",
}
# the others take a path, a space id or a ref
SUBCOMMANDS = {"users", "token", "kill", "audit", "groups", "connector"}


def _commands() -> list[list[str]]:
    """Each `keepfold business ...` in a code block or a code span, as its words."""
    lines = re.findall(r"^keepfold business .+$", TEXT, re.MULTILINE) + [
        c for c in re.findall(r"`([^`\n]+)`", TEXT) if c.startswith("keepfold business ")
    ]
    return [shlex.split(re.sub(r"\.\.\.|<[^>]*>", "x", ln))[2:] for ln in lines]


def test_every_command_and_option_exists():
    group = typer.main.get_command(cli.app)
    found = 0
    for words in _commands():
        if words[0].startswith("--"):  # `keepfold business --help`
            continue
        cmd = group.commands.get(words[0])
        assert cmd is not None and not cmd.hidden, f"no command `keepfold business {words[0]}`"
        found += 1
        rest = words[1:]
        if cmd.name == "license":
            cmd, rest = cmd.commands[rest[0]], rest[1:]
        if cmd.name in PASS:
            src = "".join((SRC / f).read_text(encoding="utf-8") for f in PASS[cmd.name].split())
            for w in rest:
                if w.startswith("--"):
                    assert w[2:] in src, f"`{cmd.name}` has no option {w}"
                elif cmd.name in SUBCOMMANDS and re.fullmatch(r"[a-z]+", w) and w == rest[0]:
                    assert f'"{w}"' in src, f"`{cmd.name}` has no word {w}"
            continue
        have = {o for p in cmd.params for o in getattr(p, "opts", [])}
        for w in rest:
            if w.startswith("--"):
                assert w in have, f"`{cmd.name}` has no option {w}"
    assert found >= 25


def test_team_yaml_keys_and_defaults():
    fields = {f.name: f.default for f in dataclasses.fields(cfgmod.TeamConfig)}
    table = TEXT.split("| Key |", 1)[1].split("\n\n", 1)[0]
    cells = [row.split("|")[1] for row in table.splitlines()[2:]]
    keys = {k for cell in cells for k in re.findall(r"`([a-z_]+)`", cell)}
    assert keys and keys <= set(fields), keys - set(fields)
    assert fields["port"] == cfgmod.DEFAULT_PORT == 8443 and fields["token_ttl_days"] == 90
    assert fields["zero_egress"] is True and fields["git"] is False
    assert (fields["session_idle_minutes"], fields["session_hours"]) == (30, 8)
    assert re.findall(r"^  - (\w+):", TEXT, re.MULTILINE)[:1] == [
        "issuer"
    ]  # the oidc example's keys:
    for key in re.findall(r"^    (\w+):", TEXT, re.MULTILINE):
        assert key in {
            "issuer",
            "client_id",
            "client_secret_file",
            "name",
            "domains",
            "url",
            "secret_env",
            "events",
            "groups_claim",  # + the webhooks keys
            "entity_id",
            "sso_url",
            "cert_file",
            "email_attribute",
            "groups_attribute",
            "email_trusted",
        }  # + the saml keys


def test_numbers_the_page_states():
    assert (license.EVAL_DAYS, license.EVAL_SEATS, license.GRACE_DAYS) == (30, 5, 14)
    assert tokens.TTL_DAYS == 90 and tokens.MAX_DAYS == 366 and tokens.PREFIX == "kft_"
    assert web_auth.BOOTSTRAP_HOURS == web_auth.INVITE_HOURS == rootmod.BOOTSTRAP_HOURS == 72
    assert "72 hours" in TEXT and "14 days of grace" in TEXT and "366" in TEXT
    from keepfold_business import exports, local_auth, queue

    assert exports.KEEP_DAYS == 7 and "7 days" in TEXT
    assert (local_auth.MIN_PW, local_auth.LOCK_AFTER, local_auth.LOCK_MINUTES) == (12, 5, 15)
    assert (queue.PER_PROPOSER, queue.PER_SPACE) == (25, 500)
    assert tuple(queue.KINDS) == ("note", "resource", "project", "decision", "loop")


def test_the_page_no_longer_says_the_operator_commands_are_missing():
    for stale in (
        "says it is not built",
        "no `backup` command",
        "`backup`, `export` and `forget` command",
    ):
        assert stale not in TEXT
    for cmd in ("backup", "export", "forget"):  # each has an example the claim check reads
        assert any(w[0] == cmd for w in _commands()), cmd


def test_audit_actions_it_names_exist():
    prefixes = {a.split(".")[0] for a in audit.ACTIONS}
    # whole tokens only: a host (auth.atlassian.com) or scope part is not an action name
    words = re.findall(r"(?<![\w.])([a-z]+[.][a-z]+)(?!\w|[.]\w)", TEXT)
    named = {n for n in words if n.split(".")[0] in prefixes and n != "audit.jsonl"}
    assert {"retention.pass", "token.create", "backup.create"} <= named
    assert named <= audit.ACTIONS, named - audit.ACTIONS


def test_pages_it_names_exist():
    js = (SRC / "assets" / "team" / "admin.js").read_text(encoding="utf-8") + (
        SRC / "assets" / "team" / "team.js"
    ).read_text(encoding="utf-8")
    for page in (
        "People",
        "Spaces and access",
        "Tokens and kill switch",
        "Audit",
        "Forget",
        "License",
        "Settings",
        "Status",
        "Queue",
        "Receipts",
        "My proposals",
        "Apps and tokens",
        "My export",
        "Verify chain",
        "Resume access",
        "New sign-in link",
    ):
        assert f'"{page}"' in js, page


def test_share_links_section_matches_the_code():
    from keepfold_business import policy, share

    sec = TEXT.split("## Share links", 1)[1]
    assert (policy.SHARE_DEFAULT_DAYS, policy.SHARE_CAP_DAYS, share.KEEP_DAYS) == (7, 30, 30)
    assert "7 days" in sec and "never more than 30" in sec and "30 days are deleted" in sec
    paths = {r.path for r in share.routes()}
    for p in re.findall(r"`(?:GET|POST) (/[a-z/]+)", sec):
        assert p in paths, p
    assert {"share.create", "share.revoke", "share.open"} <= audit.ACTIONS
