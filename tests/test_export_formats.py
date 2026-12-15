"""R26: `keepfold export notes --format okf|mem`. Both validate; a private page and a forgotten
phrase never reach either; the tombstone shows in audit/tombstones.jsonl without its text; an
unknown frontmatter key survives; an unchanged vault exports the same items and checksums."""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

from keepfold import export_notes, tombstone
from keepfold.cli import app
from keepfold.events import EventLog
from keepfold.vault import Vault, VaultError

pytestmark = pytest.mark.usefixtures("home")
CANARY = "CANARY-7Q4ZX"
FORGOT = "Quokka-7h3k-zzy"
NOW = datetime(2026, 12, 8, 9, tzinfo=UTC)


def _page(root, rel, text):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _setup(root):
    _page(root, "notes/diary.md", f"---\nprivate: true\n---\n# Diary\n{CANARY}\n")
    _page(
        root,
        "notes/open.md",
        f"---\ntitle: Open note\nzeta_custom: keep-me\n---\nPublic line.\nThe {FORGOT} line.\n",
    )
    _page(root, "notes/typed.md", "---\ntitle: Typed\ntype: custom-type\n---\nbody\n")
    _page(root, "archive/chats/chat-one.md", "---\ntitle: A chat\n---\nChat words.\n")
    v = Vault(root)
    tombstone.add(v, tombstone.phrases([FORGOT], [FORGOT]))
    return v


def _export(v, dest, fmt):
    return export_notes.export(v, dest, list(EventLog(v).iter_events()), NOW, fmt=fmt)


def _files(d: Path) -> dict[str, bytes]:
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in d.rglob("*") if p.is_file()}


def _fm(text: str) -> dict:
    return yaml.safe_load(re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)[1])


def validate_okf(d: Path) -> int:
    pages = list(d.rglob("*.md"))
    for p in pages:
        assert str(_fm(p.read_text(encoding="utf-8")).get("type") or "").strip(), p
    assert _fm((d / "index.md").read_text(encoding="utf-8"))["okf_version"]
    return len(pages)


def validate_mem(d: Path) -> dict:
    man = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
    assert man["exporter"]["name"] == "keepfold" and man["format_version"] and man["created"]
    items = [
        json.loads(x)
        for x in (d / "items" / "pages.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    tombs = [
        json.loads(x)
        for x in (d / "audit" / "tombstones.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert all(i["id"] for i in items)
    assert man["counts"] == {"items": len(items), "tombstones": len(tombs)}
    sums = dict(
        reversed(x.split("  ", 1))
        for x in (d / "CHECKSUMS").read_text(encoding="utf-8").splitlines()
    )
    assert set(sums) == {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file()} - {
        "CHECKSUMS"
    }
    for rel, h in sums.items():
        assert hashlib.sha256((d / rel).read_bytes()).hexdigest() == h, rel
    return {"items": items, "tombs": tombs}


def test_okf_validates_and_keeps_the_rules(root, tmp_path):
    v = _setup(root)
    dest = tmp_path / "okf"
    got = _export(v, dest, "okf")
    assert validate_okf(dest) == got["pages"] + 1
    blob = b"".join(_files(dest).values())
    assert CANARY.encode() not in blob and FORGOT.encode() not in blob
    assert not (dest / "notes" / "diary.md").exists()
    page = (dest / "notes" / "open.md").read_text(encoding="utf-8")
    assert _fm(page)["zeta_custom"] == "keep-me" and _fm(page)["type"] == "note"
    assert _fm((dest / "notes" / "typed.md").read_text(encoding="utf-8"))["type"] == "custom-type"
    chat = (dest / "archive" / "chats" / "chat-one.md").read_text(encoding="utf-8")
    assert _fm(chat)["type"] == "resource" and "chat-one.md" in (dest / "index.md").read_text()
    assert not list(tmp_path.glob(".okf-stage-*"))


def test_mem_validates_and_keeps_the_rules(root, tmp_path):
    v = _setup(root)
    dest = tmp_path / "mem"
    _export(v, dest, "mem")
    got = validate_mem(dest)
    blob = b"".join(_files(dest).values())
    assert CANARY.encode() not in blob and FORGOT.encode() not in blob
    by = {i["id"]: i for i in got["items"]}
    assert "diary" not in by and by["open"]["ext"]["zeta_custom"] == "keep-me"
    assert by["open"]["kind"] == "note" and by["open"]["title"] == "Open note"
    assert by["chat-one"]["kind"] == "resource"
    assert set(_export(v, tmp_path / "again", "mem")) == {
        "dest",
        "format",
        "pages",
        "private",
        "unreadable",
        "tombstones",
    }
    assert got["tombs"] and all(t["id"] and t["forgotten_on"] for t in got["tombs"])


def test_mem_second_export_is_the_same(root, tmp_path):
    v = _setup(root)
    _export(v, tmp_path / "a", "mem")
    _export(v, tmp_path / "b", "mem")
    a, b = _files(tmp_path / "a"), _files(tmp_path / "b")
    for k in a.keys() - {"manifest.json", "CHECKSUMS"}:
        assert a[k] == b[k], k
    assert a.keys() == b.keys()
    sums = lambda f: {x for x in f["CHECKSUMS"].decode().splitlines() if "manifest" not in x}  # noqa: E731
    assert sums(a) == sums(b)


def test_unknown_format_and_cli(root, tmp_path):
    v = _setup(root)
    with pytest.raises(VaultError):
        _export(v, tmp_path / "x", "pdf")
    r = CliRunner().invoke(
        app, ["export", "notes", str(tmp_path / "m"), "--format", "mem", "--vault", str(root)]
    )
    assert r.exit_code == 0, r.output
    validate_mem(tmp_path / "m")
