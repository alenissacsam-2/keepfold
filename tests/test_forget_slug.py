"""A forgotten phrase leaves no page id either: a chat page named after the words that were
forgotten ("...ramesh-bhaiya-ke-paas...") is renamed to a neutral id, in the chat page's file,
its ledger event, the index and the served results (lifecycle w6-del-05)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from conftest import FakeEmbed
from test_chat_log import serve

from keepfold import chat_import, forget, semantic, verify_forgotten
from keepfold.vault import Vault

PHRASE = "Ramesh bhaiya"
SAID = "Ghar ki spare key Ramesh bhaiya ke paas rakhi hai"


def _build(root, monkeypatch):
    monkeypatch.setattr(semantic, "_embedder", FakeEmbed())
    got = {}

    async def body(call):
        got["key"] = await call(
            "keepfold_add",
            {"kind": "note", "title": "Spare key", "fields": {"summary": "Where the key is"}},
        )
        await call(
            "keepfold_patch",
            {
                "id": got["key"]["id"],
                "op": "append_to_section",
                "target": "Notes",
                "text": "- Spare key Ramesh bhaiya ke paas hai, gali ke kirana shop pe.",
            },
        )
        p = await call("keepfold_prime", {"prompt": SAID})
        await call(
            "keepfold_log",
            {"kind": "chat_turn", "payload": {"chat": p["chat"], "user": SAID, "gist": "noted"}},
        )

    serve(root, body)
    assert chat_import.run(Vault(root), now=time.time() + 10**5)["saved"] == 1
    return got["key"]["id"]


def _slug_files(root):
    return sorted(
        str(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(root).parts and "ramesh-bhaiya" in p.name
    )


def _verify(root):
    return verify_forgotten.verify(root, PHRASE, home=root.parent / "nohome")


def test_a_forget_renames_a_chat_page_whose_id_holds_the_phrase(root, monkeypatch):
    key = _build(root, monkeypatch)
    before = _slug_files(root)
    assert before, "the chat page id should carry the phrase before the forget"
    old = Path(before[0]).stem
    assert _verify(root)["exit"] == 1  # the check sees the id, not only the text

    forget.forget(Vault(root), key)

    assert _slug_files(root) == []
    (page,) = (p for p in (root / "archive" / "chats").glob("*.md"))
    assert page.stem.startswith("chat-2") and "ramesh" not in page.stem  # the day stays
    blob = b"".join(
        p.read_bytes() for p in root.rglob("*") if p.is_file() and ".git" not in p.parts
    )
    assert old.encode() not in blob.lower()  # the file, the ledger event, the index
    assert page.stem.encode() in blob  # the ledger names the new id
    assert _verify(root)["found"] == []
    seen = {}

    async def ask(call):
        seen["out"] = await call("keepfold_recall", {"query": "spare key", "chats": True})
        seen["read"] = await call("keepfold_read", {"id": page.stem})

    serve(root, ask)
    assert old not in json.dumps(seen["out"]) and "ramesh" not in json.dumps(seen).lower()
    # the import again brings back neither the id nor the words
    chat_import.run(Vault(root), now=time.time() + 2 * 10**5)
    assert _slug_files(root) == []


def test_verify_finds_a_phrase_in_slug_form(tmp_path):
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "ramesh-bhaiya-ke-paas.md").write_text("# x\n", encoding="utf-8")
    (tmp_path / "notes" / "other.md").write_text(
        "see [[ramesh-bhaiya-ke-paas]]\n", encoding="utf-8"
    )
    rep = verify_forgotten.verify(tmp_path, PHRASE, home=tmp_path / "nohome")
    assert {(f["path"].split("/")[-1], f["form"]) for f in rep["found"]} == {
        ("[match]-ke-paas.md", "file name"),
        ("other.md", "slug"),
    }
    assert "ramesh" not in json.dumps(rep).lower()  # the report never shows it
    assert verify_forgotten.forms("Ramesh") != [] and not any(
        label == "slug" for _, label, _ in verify_forgotten.forms("Ramesh")
    )


def test_a_renamed_note_names_itself_and_its_links_by_the_new_id(root):
    v = Vault(root)
    v.create_note("note", "bike", {"title": "Bike"}, "# Bike\n\nI ride a Royal Enfield Hunter.\n")
    v.create_note("note", "royal-enfield-hunter-service", {"title": "S"}, "# S\n\nOil.\n")
    v.create_note("note", "zebra", {"title": "Z"}, "# Z\n\nSee [[royal-enfield-hunter-service]].\n")
    forget.forget(v, "bike", also=("Royal Enfield Hunter",))
    (new,) = [p.stem for p in (root / "notes").glob("page-*.md")]
    assert f'id: "{new}"' in (root / "notes" / f"{new}.md").read_text("utf-8")
    assert f"[[{new}]]" in (root / "notes" / "zebra.md").read_text("utf-8")
    rep = verify_forgotten.verify(root, "Royal Enfield Hunter", home=root.parent / "nohome")
    assert rep["found"] == [], rep["found"]
    assert v.read("note", new).id == new
