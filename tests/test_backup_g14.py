"""G14: a backup carries an allow-listed subset of the settings, `keepfold backup import-key` puts
the written recovery key into a new computer's credential store, and `--with-chats` adds the
local chat history. Scrypt runs at log2 N = 10; the credstore is the file store under a temp
home; nothing here touches the real ~/.keepfold."""

import logging
import zipfile
from pathlib import Path

import pytest
from test_backup_sealed import PW, _device, _run, _seed, _setup

from keepfold import backup, cli, credstore, seal, taint
from keepfold import backupkeys as bk
from keepfold.cli import backups
from keepfold.seal import X25519Identity
from keepfold.vault import VaultError

# fake secrets: none may ever reach a backup, plain or sealed
FAKES = (
    "FAKE-API-KEY-1f3a",
    "FAKE-TOKEN-77b2",
    "cloud.example.invalid",
    "FAKE-PASSWORD-9c",
    "FAKE-SECRET-4d",
    "sk-FAKEFAKEFAKEFAKEFAKE00",
    "FAKE-AUTH-HDR-5e",
)
CHAT = "01HZZZZZZZZZZZZZZZZZZZZZZA"
CHAT_TEXT = '{"role": "user", "text": "CHAT-CANARY-31"}\n'


@pytest.fixture(autouse=True)
def _fast(monkeypatch):
    monkeypatch.setattr(seal, "SCRYPT_LOG2N", 10)
    credstore.use(None)
    yield
    credstore.use(None)


def _config(root: Path) -> dict:
    return {
        "vault": str(root),
        "version": 1,
        "exclude": ["D:/secret-project"],
        "browse": {
            "enabled": True,
            "api_key": FAKES[0],
            "interval_hours": 4,
            "nested": {"auth_header": FAKES[6], "keep": "yes"},
        },
        "chat": {"length": "long", "history": False, "sources": {"notes": True}},
        "mcp": {"tools": "all", "access_token": FAKES[1]},
        "localllm": {
            "enabled": True,
            "model": "qwen",
            "runner": "ollama",
            "url": f"http://{FAKES[2]}:8080",
            "api_password": FAKES[3],
        },
        "git": {"on": True, "client_secret": FAKES[4], "note": FAKES[5]},
        "cloudllm": {"provider": "x", "base_url": f"https://{FAKES[2]}/v1", "api_key_env": "K"},
        "app": {"night": True},
    }


def _members(zp: Path, **kw) -> dict[str, bytes]:
    from contextlib import ExitStack

    with ExitStack() as st:
        z, _ = backup._open_zip(zp, kw.get("passphrase"), kw.get("recovery_key"), st)
        return {i.filename: z.read(i) for i in z.infolist() if not i.is_dir()}


def _settings(zp: Path, **kw):
    from ruamel.yaml import YAML

    raw = _members(zp, **kw).get(backup.SETTINGS_MEMBER)
    return None if raw is None else YAML(typ="safe").load(raw.decode("utf-8"))


def _chat(root: Path) -> None:
    d = root / ".keepfold" / "browse" / "chat"
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{CHAT}.jsonl").write_bytes(CHAT_TEXT.encode())


# ---- 1. settings in the zip ---------------------------------------------------------------


def test_plain_backup_holds_only_the_allow_listed_settings(root):
    taint.write_config(_config(root))
    zp = backup.backup(root)
    got = _settings(zp)
    assert set(got) == {"exclude", "browse", "chat", "mcp", "localllm", "git"}
    assert got["exclude"] == ["D:/secret-project"]
    assert got["browse"] == {"enabled": True, "interval_hours": 4, "nested": {"keep": "yes"}}
    assert got["localllm"] == {"enabled": True, "model": "qwen", "runner": "ollama"}
    assert got["chat"]["length"] == "long" and got["git"] == {"on": True}
    assert got["mcp"] == {"tools": "all"}
    members = _members(zp)
    blob = zp.read_bytes() + b"".join(members.values())
    for fake in (*FAKES, str(root)):
        assert fake.encode() not in blob, fake


def test_sealed_backup_seals_settings_and_leaks_no_fake_secret(root):
    taint.write_config(_config(root))
    _seed(root)
    _setup(root)
    zp = backup.backup(root)
    assert zp.name.endswith(".zip.age")
    raw = zp.read_bytes()
    assert b"qwen" not in raw and backup.SETTINGS_MEMBER.encode() not in raw
    got = _settings(zp)  # decrypted with this device's key
    assert got["localllm"]["model"] == "qwen"
    blob = b"".join(_members(zp).values())
    assert taint.config()["backup"]["recovery"].encode() not in blob
    for fake in FAKES:
        assert fake.encode() not in blob + raw, fake


def test_no_settings_file_when_nothing_is_allowed(root):
    taint.write_config({"vault": str(root), "app": {"night": True}})
    assert backup.SETTINGS_MEMBER not in zipfile.ZipFile(backup.backup(root)).namelist()


def test_deny_filter_by_key_name_and_value(root):
    out = backup.settings(
        {
            "browse": {
                "a_URL": "x",
                "Api_Key": "x",
                "base_uri": "x",
                "cookie": "x",
                "host": "h",
                "ok": 1,
                "path": "https://a/b",
                "keys": 2,
                "list": [{"token": 1, "fine": 2}, "sk-" + "a" * 20],
            },
            "vault": "v",
            "backup": {"recovery": "r"},
            "cloudllm": {"x": 1},
        }
    )
    assert out == {"browse": {"ok": 1, "list": [{"fine": 2}]}}


# ---- 2. restore applies settings only after a prompt ----------------------------------------


def _stick(root, tmp_path, monkeypatch, seal_it=False):
    """A backup made with settings, then a new computer with its own, different config."""
    taint.write_config(_config(root))
    if seal_it:
        _seed(root)
        _setup(root)
    zp = backup.backup(root)
    stick = tmp_path / "stick"
    stick.mkdir()
    out = stick / zp.name
    out.write_bytes(zp.read_bytes())
    _device(monkeypatch, tmp_path / "other")
    taint.write_config({"chat": {"length": "short"}, "localllm": {"url": "http://127.0.0.1:1234"}})
    return out


def _local():
    c = taint.config()
    return c.get("chat", {}).get("length"), c.get("localllm", {}), c.get("exclude")


def test_restore_prompt_accepts(root, tmp_path, monkeypatch):
    zp = _stick(root, tmp_path, monkeypatch)
    r = _run(["restore", str(zp), str(tmp_path / "out")], stdin="y\n")
    assert r.exit_code == 0, r.output
    assert "chat.length" in r.output and "short" in r.output and "long" in r.output
    for fake in FAKES:
        assert fake not in r.output
    length, llm, ex = _local()
    assert (length, ex) == ("long", ["D:/secret-project"])
    assert llm == {
        "enabled": True,
        "model": "qwen",
        "runner": "ollama",
        "url": "http://127.0.0.1:1234",
    }  # this computer's own address stays
    assert "vault" not in taint.config() and "backup" not in taint.config()


def test_restore_prompt_declines(root, tmp_path, monkeypatch):
    zp = _stick(root, tmp_path, monkeypatch)
    before = taint.config()
    r = _run(["restore", str(zp), str(tmp_path / "out")], stdin="n\n")
    assert r.exit_code == 0 and (tmp_path / "out" / "catalog.yaml").is_file()
    assert taint.config() == before


def test_restore_without_a_terminal_answer_applies_nothing(root, tmp_path, monkeypatch):
    zp = _stick(root, tmp_path, monkeypatch)
    before = taint.config()
    r = _run(["restore", str(zp), str(tmp_path / "out")], stdin="")
    assert r.exit_code == 0 and taint.config() == before and "--apply-settings" in r.output


def test_yes_alone_does_not_apply_settings(root, tmp_path, monkeypatch):
    zp = _stick(root, tmp_path, monkeypatch)
    before = taint.config()
    r = _run(["restore", str(zp), str(tmp_path / "out"), "--yes"])
    assert r.exit_code == 0 and taint.config() == before and "--apply-settings" in r.output


def test_apply_settings_flag_applies_without_asking(root, tmp_path, monkeypatch):
    zp = _stick(root, tmp_path, monkeypatch)
    r = _run(["restore", str(zp), str(tmp_path / "out"), "--apply-settings"])
    assert r.exit_code == 0, r.output
    assert _local()[0] == "long"


def test_no_settings_flag_skips_silently(root, tmp_path, monkeypatch):
    zp = _stick(root, tmp_path, monkeypatch)
    before = taint.config()
    r = _run(["restore", str(zp), str(tmp_path / "out"), "--no-settings"])
    assert r.exit_code == 0 and taint.config() == before and "differ" not in r.output


def test_both_settings_flags_refused(root, tmp_path, monkeypatch):
    zp = _stick(root, tmp_path, monkeypatch)
    r = _run(["restore", str(zp), str(tmp_path / "out"), "--apply-settings", "--no-settings"])
    assert r.exit_code == 1 and not (tmp_path / "out").exists()


def test_sealed_restore_applies_settings_after_prompt(root, tmp_path, monkeypatch):
    zp = _stick(root, tmp_path, monkeypatch, seal_it=True)
    r = _run(["restore", str(zp), str(tmp_path / "out"), "--passphrase-stdin"], stdin=PW + "\n")
    assert r.exit_code == 0  # the passphrase line took stdin: the prompt answered no
    assert _local()[0] == "short"
    r = _run(
        ["restore", str(zp), str(tmp_path / "out2"), "--passphrase-stdin", "--apply-settings"],
        stdin=PW + "\n",
    )
    assert r.exit_code == 0, r.output
    assert _local()[0] == "long"


def test_old_zip_without_settings_restores_as_before(root, tmp_path):
    taint.write_config({"vault": str(root)})
    zp = backup.backup(root)
    assert backup.SETTINGS_MEMBER not in zipfile.ZipFile(zp).namelist()
    r = _run(["restore", str(zp), str(tmp_path / "out")])
    assert r.exit_code == 0 and (tmp_path / "out" / "catalog.yaml").is_file()
    assert "differ" not in r.output


def test_library_restore_never_unpacks_or_applies_extras(root, tmp_path, monkeypatch):
    taint.write_config(_config(root))
    _chat(root)
    zp = backup.backup(root, with_chats=True)
    before = taint.config()
    dest = backup.restore(zp, tmp_path / "out")
    assert not (dest / backup.EXTRA_DIR).exists() and taint.config() == before
    assert not (dest / ".keepfold" / "browse" / "chat").exists()


def test_a_crafted_settings_file_is_filtered_again(root, tmp_path, monkeypatch):
    taint.write_config({"chat": {"length": "short"}})
    zp = backup.backup(root)
    bad = tmp_path / "crafted.zip"
    with zipfile.ZipFile(zp) as src, zipfile.ZipFile(bad, "w") as dst:
        for i in src.infolist():
            if i.filename != backup.SETTINGS_MEMBER:
                dst.writestr(i, src.read(i.filename))
        dst.writestr(
            backup.SETTINGS_MEMBER,
            "vault: /evil\nchat: {length: long, api_key: k}\n"
            "cloudllm: {base_url: 'https://evil.invalid'}\n",
        )
    r = _run(["restore", str(bad), str(tmp_path / "out"), "--apply-settings"])
    assert r.exit_code == 0, r.output
    c = taint.config()
    assert c["chat"] == {"length": "long"} and "vault" not in c and "cloudllm" not in c


# ---- 3. import-key --------------------------------------------------------------------------


def _two_machines(root, tmp_path, monkeypatch):
    _seed(root)
    pub, secret = _setup(root)
    zp = backup.backup(root)
    stick = tmp_path / "stick"
    stick.mkdir()
    (stick / zp.name).write_bytes(zp.read_bytes())
    _device(monkeypatch, tmp_path / "other")
    return pub, secret, stick / zp.name


def test_import_key_from_stdin_stores_and_new_backups_are_encrypted(
    root, tmp_path, monkeypatch, caplog
):
    caplog.set_level(logging.DEBUG)
    pub, secret, zp = _two_machines(root, tmp_path, monkeypatch)
    assert credstore.get(bk.CRED_NAME) is None
    r = _run(
        ["backup", "import-key", "-", "--check", str(zp), "--vault", str(root)], stdin=secret + "\n"
    )
    assert r.exit_code == 0, r.output
    assert secret not in r.output and secret not in caplog.text
    assert credstore.get(bk.CRED_NAME) == secret.encode()
    assert taint.config()["backup"]["recovery"] == pub
    assert (backup.base(root) / bk.IDENTITY_FILE).is_file()  # taken from the backup's header
    new = backup.backup(root)
    assert new.name.endswith(".zip.age")
    assert backup.restore(new, tmp_path / "r1").is_dir()  # this computer's stored key
    _device(monkeypatch, tmp_path / "third")  # a third computer: the passphrase still opens it
    assert (backup.restore(new, tmp_path / "r2", passphrase=PW) / "notes" / "zebra.md").is_file()


def test_import_key_piped_without_the_dash(root, tmp_path, monkeypatch):
    _pub, secret, _zp = _two_machines(root, tmp_path, monkeypatch)
    r = _run(["backup", "import-key", "--vault", str(root)], stdin=secret + "\n")
    assert r.exit_code == 0 and credstore.get(bk.CRED_NAME) == secret.encode()


def test_import_key_hidden_prompt(root, tmp_path, monkeypatch):
    _pub, secret, _zp = _two_machines(root, tmp_path, monkeypatch)
    monkeypatch.setattr(backups, "_stdin_is_tty", lambda: True)
    asked = []
    monkeypatch.setattr("getpass.getpass", lambda prompt="": asked.append(prompt) or secret)
    r = _run(["backup", "import-key", "--vault", str(root)])
    assert r.exit_code == 0 and asked and credstore.get(bk.CRED_NAME) == secret.encode()
    assert secret not in r.output


def test_import_key_never_takes_the_key_as_an_argument(root, tmp_path, monkeypatch):
    _pub, secret, _zp = _two_machines(root, tmp_path, monkeypatch)
    r = _run(["backup", "import-key", secret, "--vault", str(root)])
    assert r.exit_code != 0 and secret not in r.output and credstore.get(bk.CRED_NAME) is None


@pytest.mark.parametrize(
    "line",
    [
        "",
        "hello",
        "AGE-SECRET-KEY-1QQQQQQQQ",
        "age1fk6a86yxwucvr757nvh8025z6zfh5c0au36q2ttuzzn0e5ttpvvsv8kyz5",
    ],
)
def test_import_key_refuses_a_bad_key(root, tmp_path, monkeypatch, line):
    _two_machines(root, tmp_path, monkeypatch)
    r = _run(["backup", "import-key", "-", "--vault", str(root)], stdin=line + "\n")
    assert r.exit_code == 1 and "recovery key" in r.output
    assert line.strip() == "" or line not in r.output
    assert credstore.get(bk.CRED_NAME) is None
    assert "recovery" not in taint.config().get("backup", {})


def test_import_key_check_refuses_a_key_that_does_not_open_the_backup(root, tmp_path, monkeypatch):
    _pub, _secret, zp = _two_machines(root, tmp_path, monkeypatch)
    other = X25519Identity.generate().secret_string()
    r = _run(
        ["backup", "import-key", "-", "--check", str(zp), "--vault", str(root)], stdin=other + "\n"
    )
    assert r.exit_code == 1 and "does not open" in r.output and other not in r.output
    assert credstore.get(bk.CRED_NAME) is None


def test_import_key_check_refuses_a_plain_zip(root, tmp_path, monkeypatch):
    plain = backup.backup(root)
    _device(monkeypatch, tmp_path / "other")
    r = _run(
        ["backup", "import-key", "-", "--check", str(plain), "--vault", str(root)],
        stdin=X25519Identity.generate().secret_string() + "\n",
    )
    assert r.exit_code == 1 and "not encrypted" in r.output


def test_import_key_does_not_replace_a_different_key(root, tmp_path, monkeypatch):
    _setup(root)
    mine = credstore.get(bk.CRED_NAME)
    r = _run(
        ["backup", "import-key", "-", "--vault", str(root)],
        stdin=X25519Identity.generate().secret_string() + "\n",
    )
    assert r.exit_code == 1 and credstore.get(bk.CRED_NAME) == mine
    r = _run(["backup", "import-key", "-", "--vault", str(root)], stdin=mine.decode() + "\n")
    assert r.exit_code == 0 and "already" in r.output


def test_import_key_error_is_a_plain_sentence(root):
    with pytest.raises(VaultError):
        cli._parse_recovery_key("nope")


# ---- 4. --with-chats ------------------------------------------------------------------------


def test_default_backup_leaves_chats_out(root):
    _chat(root)
    zp = backup.backup(root)
    assert not [n for n in zipfile.ZipFile(zp).namelist() if "chat" in n.lower()]
    assert b"CHAT-CANARY-31" not in b"".join(_members(zp).values())


def test_with_chats_round_trip_plain(root, tmp_path):
    _chat(root)
    r = _run(["backup", "--with-chats", "--to", str(tmp_path / "bk")], root=root)
    assert r.exit_code == 0, r.output
    zp = backup.zips(tmp_path / "bk")[-1]
    assert f"{backup.CHATS_PREFIX}{CHAT}.jsonl" in zipfile.ZipFile(zp).namelist()
    out = tmp_path / "plain"  # no flag, the prompt says no: chats stay behind
    assert _run(["restore", str(zp), str(out)], stdin="n\n").exit_code == 0
    assert not (out / ".keepfold" / "browse" / "chat").exists()
    out2 = tmp_path / "yes"
    assert _run(["restore", str(zp), str(out2), "--yes"]).exit_code == 0
    assert not (out2 / ".keepfold" / "browse" / "chat").exists()  # --yes alone: no
    out3 = tmp_path / "asked"
    assert _run(["restore", str(zp), str(out3)], stdin="y\n").exit_code == 0
    assert (out3 / ".keepfold/browse/chat" / f"{CHAT}.jsonl").read_bytes() == CHAT_TEXT.encode()
    out4 = tmp_path / "flag"
    assert _run(["restore", str(zp), str(out4), "--apply-chats"]).exit_code == 0
    assert (out4 / ".keepfold/browse/chat" / f"{CHAT}.jsonl").is_file()
    out5 = tmp_path / "none"
    assert _run(["restore", str(zp), str(out5), "--no-chats"]).exit_code == 0
    assert not (out5 / ".keepfold" / "browse" / "chat").exists()


def test_with_chats_sealed_and_never_with_no_private(root, tmp_path):
    _seed(root)
    _setup(root)
    _chat(root)
    zp = backup.backup(root, with_chats=True)
    assert CHAT_TEXT.encode() not in zp.read_bytes()
    assert _members(zp)[f"{backup.CHATS_PREFIX}{CHAT}.jsonl"] == CHAT_TEXT.encode()
    with pytest.raises(VaultError):
        backup.backup(root, private=False, with_chats=True)
    out = tmp_path / "out"
    assert _run(["restore", str(zp), str(out), "--apply-chats"]).exit_code == 0
    assert (out / ".keepfold/browse/chat" / f"{CHAT}.jsonl").is_file()


def test_the_app_calls_backup_with_no_options(root):
    cli.backup(vault=root)  # actions.backup: typer's default objects stand in for the flags
    assert backup.last(root) is not None


# ---- lead review fixes ----------------------------------------------------------------------


def test_no_private_zip_carries_no_settings(root):
    """A --no-private zip is the one meant to be shared; the browse section names the sites the
    user keeps private (private_domains, deny_domains), so it carries no settings file."""
    cfg = _config(root)
    cfg["browse"]["private_domains"] = ["private-site.invalid"]
    taint.write_config(cfg)
    zp = backup.backup(root, private=False)
    members = _members(zp)
    assert backup.SETTINGS_MEMBER not in members
    assert not any(b"private-site.invalid" in v for v in members.values())
    assert _settings(backup.backup(root))["browse"]["private_domains"] == ["private-site.invalid"]


def test_app_backup_call_is_a_full_backup(root, monkeypatch):
    """The app calls `cli.backup(vault=root)` in-process (app/actions.py); its option defaults must
    be real values, not typer OptionInfo objects (truthy: the Backup button wrote --no-private
    zips, 8-11 Dec)."""
    seen = {}
    real = backup.backup
    monkeypatch.setattr(backup, "backup", lambda *a, **k: seen.update(k) or real(*a, **k))
    monkeypatch.setattr(backups, "backup_mod", backup)
    cli.backup(vault=root)
    assert seen["private"] is True and seen["with_chats"] is False
