"""W6: `keepfold clip`. `webfetch.fetch` is replaced (no network); the write is the real one."""

import pytest
from typer.testing import CliRunner

from keepfold import cli, webfetch
from keepfold.cli import app
from keepfold.vault import Vault
from keepfold.webfetch import Page, WebFetchError

pytestmark = pytest.mark.usefixtures("home")

BODY = " ".join(f"<p>Paragraph {i} explains how spaced retrieval beats rereading, with the "
                f"example number {i * 7} and a note about sleep.</p>" for i in range(1, 9))


def page(title):
    return (f"<html><head><title>{title}</title></head><body><article><h1>{title}</h1>"
            f"{BODY}</article></body></html>")


@pytest.fixture
def net(monkeypatch):
    calls: list[str] = []

    def fetch(url, pdf=False):
        calls.append(url)
        if "boom" in url or not url.startswith("http"):  # the real fetch refuses ftp: too
            raise WebFetchError("The site answered with an error, so Keepfold stopped.")
        n = url.rstrip("/").rsplit("/", 1)[-1]
        return Page(url, 200, "text/html", page(f"Page {n}"), True, None)

    monkeypatch.setattr(webfetch, "fetch", fetch)
    return calls


def clip(root, *args):
    return CliRunner().invoke(app, ["clip", *args, "--vault", str(root)])


def saved(root):
    return sorted(p.stem for p in (root / "resources").glob("web-*.md"))


def test_clips_each_address_and_prints_the_report_line(root_plain, net):
    r = clip(root_plain, "https://a.example/one", "https://b.example/two")
    assert r.exit_code == 0, r.output
    assert "Web: read 2, imported 2, private 0, duplicate 0, skipped 0" in r.output
    assert saved(root_plain) == ["web-page-one", "web-page-two"]
    again = clip(root_plain, "https://a.example/one")
    assert again.exit_code == 0 and "imported 0" in again.output


def test_a_failed_address_is_a_skip_with_its_reason_and_exit_0(root_plain, net):
    r = clip(root_plain, "https://a.example/boom", "https://a.example/ok", "ftp://x.example/y")
    assert r.exit_code == 0, r.output
    assert "imported 1" in r.output and "skipped 2" in r.output
    assert "Keepfold stopped" in r.output and "x.example" not in r.output


def test_dry_run_writes_nothing(root_plain, net):
    r = clip(root_plain, "https://a.example/one", "--dry-run")
    assert r.exit_code == 0 and "imported 1" in r.output and "dry run" in r.output
    assert saved(root_plain) == []


def test_file_takes_lines_comments_and_blanks(root_plain, net, tmp_path):
    f = tmp_path / "urls.txt"
    f.write_text("# reading list\n\nhttps://a.example/one\n  https://a.example/two  \n"
                 "# https://a.example/three\n", encoding="utf-8")
    r = clip(root_plain, "--file", str(f), "https://a.example/four")
    assert r.exit_code == 0, r.output
    assert net == ["https://a.example/four", "https://a.example/one", "https://a.example/two"]
    assert "imported 3" in r.output


def test_file_takes_the_url_column_of_a_zotero_or_pocket_csv(root_plain, net, tmp_path):
    z = tmp_path / "zotero.csv"
    z.write_text('"Key","Item Type","Title","Url"\n"K1","webpage","A, B","https://a.example/one"\n'
                 '"K2","book","No link",""\n"K3","webpage","C","https://a.example/two"\n',
                 encoding="utf-8-sig")
    p = tmp_path / "pocket.csv"
    p.write_text("title,url,time_added,tags,status\nX,https://a.example/three,1,,unread\n",
                 encoding="utf-8")
    assert cli._clip_urls(z) == ["https://a.example/one", "https://a.example/two"]
    assert cli._clip_urls(p) == ["https://a.example/three"]
    r = clip(root_plain, "--file", str(z))
    assert r.exit_code == 0 and "imported 2" in r.output


@pytest.mark.parametrize("args", [(), ("--tier", "loud", "https://a.example/one"),
                                  ("--file", "missing.txt")])
def test_usage_errors_exit_1_and_fetch_nothing(root_plain, net, args):
    r = clip(root_plain, *args)
    assert r.exit_code == 1 and net == []


def test_a_file_over_1_mb_is_refused(root_plain, net, tmp_path):
    f = tmp_path / "big.txt"
    f.write_bytes(b"https://a.example/x\n" * 60_000)
    r = clip(root_plain, "--file", str(f))
    assert r.exit_code == 1 and "over 1 MB" in r.output and net == []


def test_tier_private_makes_the_page_private_and_never_less(root_plain, net):
    from keepfold.vault import is_private
    v = Vault(root_plain)
    r = clip(root_plain, "https://a.example/one", "--tier", "private")
    assert r.exit_code == 0 and "private 1" in r.output
    (p,) = (root_plain / "resources").glob("web-*.md")
    assert is_private(v.read_path(p))
    r = clip(root_plain, "https://a.example/two", "--tier", "skip")
    assert "imported 0" in r.output


def test_needs_no_agent_fetch_switch(root_plain, net):
    assert not webfetch.agent_fetch_on()
    assert clip(root_plain, "https://a.example/one").exit_code == 0
