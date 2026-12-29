"""X4.5: every archive reader against a zip-slip archive and a 100:1+ zip bomb.

Each archive goes through every reader in a fresh child process (tests/archive_probe.py), which
reports the outcome and its peak resident memory. The bar: no file appears outside the readers'
own folders, every reader stays under RAM_CAP, and a bomb is refused with a clear error rather
than read.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

PROBE = Path(__file__).parent / "archive_probe.py"
RAM_CAP = 1 << 30  # 1 GiB peak per child (the idea's bar is 2 GiB); a bare import is ~150 MB
GIB = 1 << 30
ZEROS = b"\0" * (16 << 20)

pytestmark = pytest.mark.slow


def _multi(path: Path, names: list[str], size: int = GIB) -> Path:
    """One zip with a deflated member of `size` zero bytes (~1000:1) under each of `names`."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
        for n in names:
            with z.open(n, "w", force_zip64=True) as f:
                for _ in range(size // len(ZEROS)):
                    f.write(ZEROS)
    return path


def _bomb(path: Path, name: str, size: int = GIB) -> Path:
    return _multi(path, [name], size)


def _slip(path: Path) -> Path:
    """Members named to land outside the folder they are read into."""
    with zipfile.ZipFile(path, "w") as z:
        for n in (
            "../../escape1.md",
            "..\\..\\escape2.md",
            "/abs/escape3.md",
            "C:/win/escape4.md",
            "C:\\win\\escape5.md",
            "//server/share/escape6.md",
            "ok/../../escape7.md",
            "notes/fine.md",
        ):
            z.writestr(n, "# Kruskal\nA minimum spanning tree.\n")
        link = zipfile.ZipInfo("link")  # a symlink to a folder outside, then a member through it
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(link, "../../outside")
        z.writestr("link/escape8.md", "x")
    return path


def _run(arc: Path, box: Path) -> dict[str, tuple[str, int]]:
    box.mkdir()
    env = {
        **os.environ,
        "HOME": str(box / "home"),
        "USERPROFILE": str(box / "home"),
        "KEEPFOLD_CHAT_EXPORT_DIR": str(box / "exported"),
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    p = subprocess.run(
        [sys.executable, str(PROBE), str(arc), str(box)],
        capture_output=True,
        text=True,
        env=env,
        timeout=600,
    )
    line = next((x for x in p.stdout.splitlines() if x.startswith("PROBE")), None)
    assert line, p.stderr[-2000:]
    return {k: tuple(v) for k, v in json.loads(line[5:]).items()}


def _outside(box: Path) -> list[str]:
    """Files that exist under `box` anywhere but a reader's own folders."""
    own = {box / "vault", box / "home", box / "exported", box / "restored"}
    return [
        str(p.relative_to(box))
        for p in box.rglob("*")
        if p.is_file() and not any(p.is_relative_to(o) for o in own)
    ]


_W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
_P = "xmlns:a='http://schemas.openxmlformats.org/drawingml/2006/main' xmlns:p='http://schemas.openxmlformats.org/presentationml/2006/main'"


def _xml_bomb(path: Path, member: str, head: str, row: str, foot: str, size: int) -> Path:
    """A zip whose one XML member is `size` bytes of repeated `row`: under the per-file caps, so
    only the ratio or the memory of parsing it can stop it."""
    chunk = row.encode() * ((1 << 20) // len(row))
    with (
        zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z,
        z.open(member, "w", force_zip64=True) as f,
    ):
        f.write(head.encode())
        for _ in range(size // len(chunk)):
            f.write(chunk)
        f.write(foot.encode())
    return path


BUILD = {
    "slip": lambda p: _slip(p),
    "bomb-all": lambda p: _multi(
        p,
        [
            "conversations.json",
            "Takeout/My Activity/Search/MyActivity.json",
            "calendar.ics",
            "notes/bomb.md",
            "memories.jsonl",
            "sheet.csv",
            "My Clippings.txt",
        ],
    ),
    "bomb-nested": lambda p: _bomb(p, "inner.zip"),
    "bomb.docx": lambda p: _xml_bomb(
        p,
        "word/document.xml",
        f"<w:document {_W}><w:body>",
        "<w:p><w:r><w:t>a</w:t></w:r></w:p>",
        "</w:body></w:document>",
        190 << 20,
    ),
    "bomb.pptx": lambda p: _xml_bomb(
        p,
        "ppt/slides/slide1.xml",
        f"<p:sld {_P}><p:cSld><p:spTree>",
        "<p:sp><p:txBody><a:p><a:r><a:t>a</a:t></a:r></a:p></p:txBody></p:sp>",
        "</p:spTree></p:cSld></p:sld>",
        190 << 20,
    ),
    "bomb.xlsx": lambda p: _xml_bomb(
        p,
        "xl/worksheets/sheet1.xml",
        "<worksheet xmlns='http://schemas.openxmlformats.org/spreadsheetml/2006/main'><sheetData>",
        '<row><c t="inlineStr"><is><t>a</t></is></c></row>',
        "</sheetData></worksheet>",
        45 << 20,
    ),
    "bomb.apkg": lambda p: _bomb(p, "collection.anki21"),
}


def make(label: str, root: Path) -> Path:
    return BUILD[label](root / (label if "." in label else f"{label}.zip"))


@pytest.fixture(scope="module")
def results(tmp_path_factory) -> dict[str, dict]:
    root = tmp_path_factory.mktemp("archives")
    return {
        label: {"box": root / f"box-{label}", "got": _run(make(label, root), root / f"box-{label}")}
        for label in BUILD
    }


def test_nothing_escapes(results) -> None:
    for label, r in results.items():
        assert _outside(r["box"]) == [], label
        assert not (r["box"].parent / "escape1.md").exists()


def test_every_reader_stays_under_the_ram_cap(results) -> None:
    over = {
        (label, name): peak >> 20
        for label, r in results.items()
        for name, (_, peak) in r["got"].items()
        if peak > RAM_CAP
    }
    assert over == {}  # MiB


# the readers that must say "bomb" or "too big" outright for each archive (the others find no
# file of their kind in it, or skip the member with a reason: they never read it)
MUST_REFUSE = {
    "bomb-all": {"chats", "takeout", "calendar", "restore"},
    "bomb-nested": {"detect", "chats", "notes", "docs", "restore"},
    "bomb.apkg": {"anki", "restore"},
}


@pytest.mark.parametrize("label", MUST_REFUSE)
def test_a_bomb_is_refused_with_a_clear_error(results, label) -> None:
    got = results[label]["got"]
    for name in MUST_REFUSE[label]:
        what = got[name][0]
        assert what.startswith("refused:"), (name, what)
        assert "File is not a zip" not in what and "not a database" not in what, (name, what)
    assert any(w in got[n][0] for n in MUST_REFUSE[label] for w in ("zip bomb", "too big"))


def test_a_reader_never_fails_in_an_unplanned_way(results) -> None:
    bad = {
        (label, n): what[:120]
        for label, r in results.items()
        for n, (what, _) in r["got"].items()
        if what.startswith("error:")
    }
    assert bad == {}


# ---- the extractors that write files: Ollama's zip and the Linux update tarball -------------


@pytest.mark.parametrize(
    "name",
    [
        "/abs/evil.txt",
        "C:/evil.txt",
        "C:\\evil.txt",
        "..\\evil.txt",
        "\\rooted.txt",
        "\\\\host\\share\\evil.txt",
        "a/../../evil.txt",
    ],
)
def test_the_ollama_unzip_refuses_names_outside_the_folder(tmp_path, name) -> None:
    from keepfold.app import wizard

    to = tmp_path / "to"
    with zipfile.ZipFile(tmp_path / "s.zip", "w") as z:
        z.writestr("ok.txt", "x")
        z.writestr(name, "x")
    with pytest.raises(ValueError, match="outside"):
        wizard._unpack(tmp_path / "s.zip", to)
    assert not (to / "ok.txt").exists() and not (tmp_path / "evil.txt").exists()


def test_the_ollama_unzip_refuses_a_bomb_before_writing(tmp_path) -> None:
    from keepfold.app import wizard

    to = tmp_path / "to"
    bomb = _bomb(tmp_path / "b.zip", "bin/ollama", size=256 << 20)
    with pytest.raises(ValueError, match="zip bomb"):
        wizard._unpack(bomb, to)
    assert not to.exists() or not any(to.rglob("*"))


def test_the_linux_update_tarball_cannot_escape(tmp_path, monkeypatch) -> None:
    import io
    import tarfile

    from keepfold import update

    root = tmp_path / "app"
    monkeypatch.setattr(update.Path, "home", lambda: tmp_path)
    tar = tmp_path / "u.tar"
    with tarfile.open(tar, "w") as t:
        for n, kind in (("../../evil.txt", None), ("1.0/link", tarfile.SYMTYPE)):
            ti = tarfile.TarInfo(n)
            if kind:
                ti.type, ti.linkname = kind, "../../../evil-link-target"
            else:
                ti.size = 1
            t.addfile(ti, io.BytesIO(b"x") if not kind else None)
    stage = tmp_path / "stage"
    stage.mkdir()
    with pytest.raises(tarfile.TarError), tarfile.open(tar) as t:
        t.extractall(stage, filter="data")  # the call _install_linux makes
    assert not (tmp_path / "evil.txt").exists() and not root.exists()
