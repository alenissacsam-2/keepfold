"""remote.json: read strictly, owner-only, never a fallback. Every rule of the schema has a case
here; a hostile or malformed value must refuse to load (it ends up in an ssh argv)."""

import json
import os

import pytest
from hypothesis import given
from hypothesis import strategies as st

from keepfold import remote
from keepfold.remote import config
from keepfold.remote.config import Remote, RemoteConfigError

pytestmark = pytest.mark.usefixtures("home")
SALT = "0123456789abcdef" * 4


@pytest.fixture
def ssh_file(tmp_path):
    exe = tmp_path / "bin" / "ssh"
    exe.parent.mkdir()
    exe.write_bytes(b"")
    return exe


@pytest.fixture
def good(ssh_file):
    """The note's example remote.json, as a dict."""
    return {
        "version": 1,
        "transport": "ssh",
        "host": "vps.example.com",
        "user": "alen",
        "port": 22,
        "vault": "/home/alen/Keepfold",
        "keepfold_path": "~/.local/bin/keepfold",
        "label_mode": "names",
        "label_salt": SALT,
        "ssh_path": str(ssh_file),
        "multiplex": False,
        "joined_at": "2026-12-29T10:00:00Z",
        "server_version": "0.9.3",
    }


def _save(data) -> None:
    path = remote.remote_json_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")


def _refuses(data, text: str) -> None:
    with pytest.raises(RemoteConfigError) as e:
        config.validate(data)
    assert text in e.value.reason


def test_a_computer_that_never_joined_loads_none_and_is_not_joined():
    assert config.load() is None
    assert not remote.joined()


def test_a_valid_file_loads_into_a_frozen_remote(good):
    _save(good)
    cfg = config.load()
    assert remote.joined()
    assert (cfg.host, cfg.user, cfg.port, cfg.vault) == (
        "vps.example.com",
        "alen",
        22,
        good["vault"],
    )
    assert cfg.label_mode == "names" and cfg.label_salt == SALT and cfg.multiplex is False
    with pytest.raises(AttributeError):
        cfg.host = "other"


def test_the_optional_keys_may_be_missing_or_null(good):
    for key in ("user", "port", "vault"):
        del good[key]
    cfg = config.validate(good)
    assert (cfg.user, cfg.port, cfg.vault) == (None, None, None)
    assert config.validate({**good, "user": None, "port": None, "vault": None}) == cfg


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("version", "1"),
        ("version", True),
        ("version", 0),
        ("transport", 5),
        ("transport", "carrier-pigeon"),
        ("host", "-oProxyCommand=calc"),
        ("host", "two words"),
        ("host", ""),
        ("host", "a" * 254),
        ("host", "::1"),
        ("host", "host\n"),
        ("host", 7),
        ("user", "-l"),
        ("user", "a b"),
        ("user", "u" * 65),
        ("user", ""),
        ("port", True),
        ("port", 0),
        ("port", 65536),
        ("port", "22"),
        ("port", 22.5),
        ("vault", "-rf"),
        ("vault", "a b"),
        ("vault", "~/x;y"),
        ("vault", "/" * 1025),
        ("keepfold_path", "-x"),
        ("keepfold_path", "$(x)"),
        ("keepfold_path", None),
        ("label_mode", "everything"),
        ("label_mode", None),
        ("label_salt", SALT.upper()),
        ("label_salt", SALT[:-1]),
        ("label_salt", 5),
        ("ssh_path", "ssh"),
        ("ssh_path", "relative/ssh"),
        ("ssh_path", None),
        ("multiplex", "yes"),
        ("multiplex", 1),
        ("joined_at", "yesterday"),
        ("joined_at", "2026-13-40T99:99:99Z"),
        ("joined_at", "2026-12-29T10:00:00+05:30"),
        ("server_version", "v" * 65),
        ("server_version", 9),
    ],
)
def test_every_rule_of_the_schema_refuses_a_bad_value(good, key, value):
    good[key] = value
    with pytest.raises(RemoteConfigError) as e:
        config.validate(good)
    assert e.value.reason  # one plain sentence, shown to the person


@pytest.mark.parametrize("name", ["ssh.cmd", "ssh.bat", "putty.exe", "ssh-keygen"])
def test_ssh_path_must_name_ssh_never_a_batch_file(good, tmp_path, name):
    other = tmp_path / name
    other.write_bytes(b"")
    good["ssh_path"] = str(other)
    _refuses(good, "ssh_path")


def test_ssh_path_must_exist(good, tmp_path):
    good["ssh_path"] = str(tmp_path / "gone" / "ssh")
    _refuses(good, "does not exist")


@pytest.mark.parametrize(
    "key",
    ["version", "transport", "host", "keepfold_path", "label_mode", "label_salt", "ssh_path",
     "multiplex", "joined_at", "server_version"],
)  # fmt: skip
def test_every_required_key_must_be_present(good, key):
    del good[key]
    _refuses(good, repr(key))


def test_an_unknown_key_refuses(good):
    _refuses({**good, "colour": "red"}, "unknown key 'colour'")


def test_a_newer_version_says_to_update_this_computers_keepfold(good):
    _refuses({**good, "version": 2}, "newer Keepfold; update this computer's Keepfold")


def test_the_reserved_https_transport_is_refused_as_unsupported(good):
    _refuses({**good, "transport": "https"}, "transport https is not supported by this Keepfold")


def test_the_transport_key_table_holds_ssh_and_not_https():
    assert set(config.TRANSPORT_KEYS) == {"ssh"}
    assert "https" in config.RESERVED_TRANSPORTS


def test_a_file_that_is_not_an_object_refuses():
    for data in ([], "x", 3, None):
        _refuses(data, "not a JSON object")


@pytest.mark.parametrize(
    "text",
    ["", "{", "[1]x", '{"version": NaN}', '{"version": 1, "version": 1}', "\x00"],
)
def test_text_that_is_not_strict_json_refuses_to_load(text):
    _save(text)
    with pytest.raises(RemoteConfigError):
        config.load()


def test_a_byte_order_mark_is_accepted_because_notepad_adds_one(good):
    path = remote.remote_json_path()
    path.parent.mkdir(parents=True)
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(good).encode())
    assert config.load().host == "vps.example.com"


def test_remote_json_that_is_a_folder_refuses_instead_of_reading_as_not_joined():
    remote.remote_json_path().mkdir(parents=True)
    with pytest.raises(RemoteConfigError):
        config.load()


def test_multiplex_reads_false_on_windows(good, monkeypatch):
    good["multiplex"] = True
    monkeypatch.setattr(config, "is_windows", lambda: False)
    assert config.validate(good).multiplex is True
    monkeypatch.setattr(config, "is_windows", lambda: True)
    assert config.validate(good).multiplex is False


def test_write_then_load_round_trips_and_is_owner_only(good, ssh_file):
    cfg = config.validate(good)
    assert config.write(cfg) is True
    assert config.load() == cfg
    saved = json.loads(remote.remote_json_path().read_text(encoding="utf-8"))
    assert list(saved)[:3] == ["version", "transport", "host"]
    if os.name == "posix":
        assert remote.remote_json_path().stat().st_mode & 0o777 == 0o600


def test_write_refuses_a_config_that_load_would_refuse(ssh_file):
    bad = Remote(host="-oProxyCommand=x", label_salt=SALT, ssh_path=str(ssh_file),
                 joined_at="2026-12-29T10:00:00Z", server_version="1")  # fmt: skip
    with pytest.raises(RemoteConfigError):
        config.write(bad)
    assert not remote.joined()


def test_the_state_folder_sits_beside_remote_json_and_is_created_on_request():
    path = remote.state_dir()
    assert path == remote.remote_json_path().parent / "remote"
    assert not path.exists()
    assert remote.state_dir(create=True).is_dir()


def test_the_protocol_constants_and_excluded_text():
    assert remote.REMOTE_PROTOCOL in remote.CLIENT_PROTOCOLS
    assert remote.REMOTE_PROTOCOL in remote.SERVER_PROTOCOLS
    assert remote.HOOK_CAP_S == 3.0
    assert "Path" not in remote.REMOTE_EXCLUDED and ":" not in remote.REMOTE_EXCLUDED


SHELL_AND_SPACE = " \t\r\n;&|$`'\"()<>*?!#{}[]\\^%=,@"
VALUE_KEYS = ["host", "user", "vault", "keepfold_path"]  # the values that become ssh arguments


@given(st.sampled_from(VALUE_KEYS), st.text(max_size=40))
def test_nothing_with_a_leading_dash_or_a_shell_character_validates(key, text):
    if config.RULES[key](text) is None:
        assert not text.startswith("-")
        assert not any(c in SHELL_AND_SPACE or not c.isascii() for c in text)


@given(st.sampled_from(VALUE_KEYS), st.text(max_size=10))
def test_a_leading_dash_always_refuses(key, rest):
    assert config.RULES[key](f"-{rest}") is not None


@given(st.sampled_from(VALUE_KEYS), st.sampled_from(";|&$ \n"), st.text(max_size=10))
def test_a_shell_character_anywhere_in_a_value_refuses(key, char, rest):
    assert config.RULES[key](f"{rest}{char}") is not None
    assert config.RULES[key](f"{char}{rest}") is not None


def test_the_rules_accept_the_values_join_writes():
    assert config.RULES["host"]("vps-1.example.com") is None
    assert config.RULES["host"]("10.0.0.7") is None
    assert config.RULES["user"]("alen_s") is None
    assert config.RULES["keepfold_path"]("/opt/kf/bin/keepfold") is None
