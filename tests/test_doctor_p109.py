"""P1-09: the doctor's disk-space and page-file rows, and `doctor --export` with nothing
private in it."""

from __future__ import annotations

from collections import namedtuple

from test_report import USER, fake_home  # noqa: F401  (the fixture)
from typer.testing import CliRunner

from keepfold import doctor
from keepfold.app import status
from keepfold.cli import app as cli

Usage = namedtuple("Usage", "total used free")


def test_free_space_under_a_gigabyte_warns(fake_home, monkeypatch):  # noqa: F811
    _, vault = fake_home
    monkeypatch.setattr(doctor.system.shutil, "disk_usage", lambda p: Usage(10**12, 0, 5 * 10**8))
    state, _, detail, fix = doctor.check_disk_space(vault)
    assert state == "WARN" and "0.5 GB free" in detail and fix
    monkeypatch.setattr(doctor.system.shutil, "disk_usage", lambda p: Usage(10**12, 0, 3 * 10**9))
    assert doctor.check_disk_space(vault)[0] == "PASS"


def test_an_unreadable_disk_is_a_warning_not_a_crash(fake_home, monkeypatch):  # noqa: F811
    _, vault = fake_home

    def boom(p):
        raise OSError("gone")

    monkeypatch.setattr(doctor.system.shutil, "disk_usage", boom)
    assert doctor.check_disk_space(vault)[0] == "WARN"


def test_page_files_name_a_hand_made_file_and_an_unreadable_me_page(fake_home):  # noqa: F811
    _, vault = fake_home
    assert doctor.check_page_files(vault)[0] == "PASS"
    (vault / "notes").mkdir(exist_ok=True)
    (vault / "notes" / "My Hand Made Note.md").write_text("# hi\n", encoding="utf-8")
    (vault / "me" / "bad.md").write_bytes(b"\xff\xfe\x00 not utf-8 \x80")
    state, name, detail, fix = doctor.check_page_files(vault)
    assert (state, name) == ("WARN", "Page files")
    assert "My Hand Made Note.md" in detail and "unreadable me/ page 'bad.md'" in detail
    assert "hi" not in detail.replace("hand", "")  # names only, never page text
    assert fix


def test_export_has_no_vault_path_url_proxy_host_or_token(fake_home, tmp_path):  # noqa: F811
    home, vault = fake_home
    logs = home / ".keepfold" / "logs"
    logs.mkdir(parents=True)
    (logs / "app.log").write_text(
        "ProxyError: HTTPSConnectionPool(host='proxy.corp.example', port=8080)\n"
        "GET https://huggingface.co/x/model.onnx?token=hf_abcd1234 failed\n"
        f"vault {vault} user {USER}\n",
        encoding="utf-8",
    )
    out = tmp_path / "export.txt"
    r = CliRunner().invoke(cli, ["doctor", "--export", str(out), "--vault", str(vault)])
    assert r.exit_code == 0, r.output
    text = out.read_text(encoding="utf-8")
    for gone in ("proxy.corp.example", "huggingface.co", "hf_abcd1234", str(vault), USER):
        assert gone not in text, gone
    assert "<url>" in text and "host=<host>" in text


def test_redact_hides_a_proxy_url():
    assert status.redact("via http://user:pw@10.0.0.5:3128/ now") == "via <url> now"
