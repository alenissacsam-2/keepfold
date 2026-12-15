"""R81 T4: a steward confirms imported team knowledge in bulk (`teamimport_confirm.py`): preview,
confirm, undo, who may, what is never confirmed, counts-only audit. Synthetic pages only."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import kit
import pytest
from keepfold_business import audit, cli, policy, spaces, teamimport, teamimport_confirm
from keepfold_business import root as rootmod
from typer.testing import CliRunner

from keepfold import origin
from keepfold.events import EventLog
from keepfold.vault import Vault

FIXTURE = Path(__file__).parent / "fixtures" / "teamimport" / "mem0.jsonl"
TC = teamimport_confirm


class World:
    def __init__(self, root: Path, tmp: Path):
        rootmod.set_setting(root, "team_id", "t-test")
        self.root, self.st, self.tmp = root.resolve(), kit.store(root), tmp
        self.admin = kit.user(self.st, "root", "admin")
        self.ann = kit.user(self.st, "ann")  # steward of eng
        self.bob = kit.user(self.st, "bob")  # member of eng
        self.vic = self.st.users_add("vic@firm.test", "Vic", "viewer", "active")
        self.cat = kit.user(self.st, "cat")  # steward of ops only
        spaces.create(root, self.st, "eng", "Engineering", by=self.admin)
        spaces.create(root, self.st, "ops", "Operations", by=self.admin)
        self.st.grants_add("eng", self.ann, "steward", "kit")
        self.st.grants_add("eng", self.bob, "write", "kit")
        self.st.grants_add("eng", self.vic, "read", "kit")
        self.st.grants_add("ops", self.cat, "steward", "kit")
        self.vault = Vault(spaces.space_root(self.root, "eng"))
        self.n = 0

    def view(self, uid: str) -> policy.View:
        return policy.view_for(self.root, kit.principal(uid))

    def plant(
        self,
        text: str,
        *,
        kind: str = "resource",
        tags=(),
        batch: str = "B1",
        private: bool = False,
        status: str = "reference",
        tool: str = "add",
        pid: str | None = None,
        sid: str = "eng",
        body: str | None = None,
    ) -> str:
        """A page as the import lands it: the note, and the `add` change event that makes it AI."""
        self.n += 1
        pid = pid or f"pg-{self.n}"
        v = self.vault if sid == "eng" else Vault(spaces.space_root(self.root, sid))
        fields = {"title": text[:40], "kind": kind, "status": status, "tags": list(tags)}
        if private:
            fields["private"] = True
        with teamimport._system(self.root):
            v.create_note(
                kind, pid, fields, body or f"# {text[:40]}\n\nSource: mem0 · Date: x\n\n{text}\n"
            )
            EventLog(v).append(
                session="import",
                kind="change",
                source="imported",
                fields={
                    "payload": {
                        "note": "added",
                        "change": {
                            "tool": tool,
                            "id": pid,
                            "kind": kind,
                            "op": "create",
                            "target": None,
                            "producer": "import:mem0",
                            "batch": batch,
                        },
                    }
                },
            )
        return pid

    def events(self, sid: str = "eng") -> list[dict]:
        with teamimport._system(self.root):
            return list(EventLog(Vault(spaces.space_root(self.root, sid))).iter_events())

    def ai(self) -> set[str]:
        return origin.ai_pages(self.events())

    def tree(self) -> dict[str, bytes]:
        return {
            p.relative_to(self.root).as_posix(): p.read_bytes()
            for p in sorted(self.root.rglob("*"))
            if p.is_file()
            and "server/audit" not in p.as_posix()
            and not p.name.startswith("team.db")
        }

    def audit_text(self) -> str:
        audit.flush(self.root)
        base = self.root / "server" / "audit"
        return "\n".join(
            p.read_bytes().decode("utf-8", "replace")
            for p in sorted(base.rglob("*"))
            if p.is_file()
        )


@pytest.fixture
def w(team_root, tmp_path):
    return World(team_root, tmp_path)


def preview(w, who=None, sid="eng", **kw):
    return TC.preview(w.root, sid, w.view(who or w.ann), **kw)


def confirm(w, who=None, sid="eng", **kw):
    return TC.confirm(w.root, sid, w.view(who or w.ann), **kw)


# ---- preview ----------------------------------------------------------------------------------


def test_preview_counts_match_the_confirm_and_write_nothing(w):
    for i in range(7):
        w.plant(f"Team fact number {i} about the build")
    w.plant("Held guess", private=True)
    w.plant("Held by status", status="held")
    before_tree, before_ids = w.tree(), [e["id"] for e in w.events()]
    p = preview(w)
    assert (p["pages"], p["held"], p["contradictions"]) == (7, 2, 0)
    assert len(p["samples"]) == 5 and all(len(s.split()) <= 8 for s in p["samples"])
    assert w.tree() == before_tree and [e["id"] for e in w.events()] == before_ids
    assert "import.confirm" not in w.audit_text()
    r = confirm(w)
    assert r["confirmed"] == p["pages"]
    assert len(w.ai()) == 2  # the two held pages stay AI-marked: never confirmed


def test_a_confirm_after_a_preview_confirms_the_pages_it_counted(w):
    ids = {w.plant(f"Fact {i}") for i in range(3)}
    assert preview(w)["pages"] == 3
    assert w.ai() == ids
    assert confirm(w)["confirmed"] == 3 and w.ai() == set()


# ---- who may ----------------------------------------------------------------------------------


@pytest.mark.parametrize("who", ["bob", "vic", "cat", "root"])
def test_only_a_steward_of_that_space_may(w, who):
    w.plant("A team fact")
    before = (w.tree(), [e["id"] for e in w.events()])
    uid = getattr(w, {"bob": "bob", "vic": "vic", "cat": "cat", "root": "admin"}[who])
    with pytest.raises(TC.ConfirmRefused):
        preview(w, uid)
    with pytest.raises(TC.ConfirmRefused):
        confirm(w, uid)
    assert (w.tree(), [e["id"] for e in w.events()]) == before
    assert "import.confirm" not in w.audit_text()


def test_the_cli_operator_is_a_steward_only_through_a_star_grant(w, monkeypatch):
    # exports.operator(root) is user "cli" with no grants: fails closed until a `*` steward grant
    w.plant("A team fact")
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(w.root))
    run = CliRunner()
    out = run.invoke(cli.app, ["import", "confirm", "--space", "eng", "--yes"])
    assert out.exit_code == 1 and "steward" in out.output and w.ai()
    w.st.grants_add("eng", "*", "steward", "kit")
    out = run.invoke(cli.app, ["import", "confirm", "--space", "eng"])
    assert out.exit_code == 0 and "Nothing was written" in out.output and w.ai()
    out = run.invoke(cli.app, ["import", "confirm", "--space", "eng", "--yes"])
    assert out.exit_code == 0 and "Confirm " in out.output and not w.ai()
    cid = out.output.split("Confirm ", 1)[1].split()[0].strip(":.")
    out = run.invoke(cli.app, ["import", "confirm", "undo", cid])
    assert out.exit_code == 0 and w.ai()
    out = run.invoke(cli.app, ["import", "confirm", "undo", cid, "--space", "eng"])
    assert out.exit_code == 0 and "nothing" in out.output.lower()


# ---- confirm and undo -------------------------------------------------------------------------


def test_confirm_clears_the_ai_mark_undo_brings_it_back_and_a_second_undo_is_a_noop(w):
    ids = {w.plant(f"Fact {i}") for i in range(3)}
    r = confirm(w)
    assert w.ai() == set() and r["confirm"]
    evs = [e for e in w.events() if e["payload"].get("change", {}).get("tool") == "confirm"]
    assert len(evs) == 3 and {e["payload"]["change"]["id"] for e in evs} == ids
    assert all(e["payload"]["change"]["batch"] == r["confirm"] for e in evs)
    got = TC.undo(w.root, "eng", w.view(w.ann), r["confirm"])
    assert got["undone"] == 3 and w.ai() == ids
    n = len(w.events())
    again = TC.undo(w.root, "eng", w.view(w.ann), r["confirm"])
    assert again["undone"] == 0 and len(w.events()) == n


def test_undo_takes_only_its_own_confirm(w):
    a = w.plant("First fact", batch="B1")
    b = w.plant("Second fact", batch="B2")
    c1 = confirm(w, batch="B1")["confirm"]
    c2 = confirm(w, batch="B2")["confirm"]
    assert w.ai() == set()
    TC.undo(w.root, "eng", w.view(w.ann), c1)
    assert w.ai() == {a}
    TC.undo(w.root, "eng", w.view(w.ann), c2)
    assert w.ai() == {a, b}


def test_undo_needs_a_steward_too(w):
    w.plant("A fact")
    cid = confirm(w)["confirm"]
    with pytest.raises(TC.ConfirmRefused):
        TC.undo(w.root, "eng", w.view(w.bob), cid)
    assert not w.ai()


def test_batch_confirms_only_that_import_batch(w):
    a = w.plant("From the first import", batch="B1")
    b = w.plant("From the second import", batch="B2")
    assert preview(w, batch="B1")["pages"] == 1
    confirm(w, batch="B1")
    assert w.ai() == {b} and a not in w.ai()


def test_batch_accepts_the_team_batch_id_an_import_printed(w, monkeypatch):
    w.st.grants_add("eng", "*", "steward", "kit")
    shutil.copy(FIXTURE, w.tmp / "m.jsonl")
    teamimport.run_import(w.root, "mem0", w.tmp / "m.jsonl", None, False)
    from ruamel.yaml import YAML

    y, mp = YAML(typ="safe"), w.tmp / teamimport.MAP_NAME
    data = y.load(mp.read_text("utf-8"))
    for r in data["rows"]:
        r["target"] = "space:eng" if (r["key"], r["value"]) == ("project", "proj-eng") else "skip"
    with mp.open("w", encoding="utf-8") as f:
        y.dump(data, f)
    ran = teamimport.run_import(w.root, "mem0", w.tmp / "m.jsonl", mp, True)
    other = w.plant("Planted by hand", batch="HAND")
    landed = w.ai() - {other}
    assert landed
    p = preview(w, batch=ran["batch"])
    assert p["pages"] == len(landed)
    confirm(w, batch=ran["batch"])
    assert w.ai() == {other}


def test_filter_confirms_only_pages_with_that_tag(w):
    a = w.plant("Tagged fact", tags=["platform", "x"])
    b = w.plant("Other fact", tags=["sales"])
    c = w.plant("Untagged fact")
    assert preview(w, tag="platform")["pages"] == 1
    confirm(w, tag="platform")
    assert w.ai() == {b, c} and a not in w.ai()


# ---- never confirmed --------------------------------------------------------------------------


def test_held_person_me_and_about_a_person_are_never_confirmed(w):
    ok = w.plant("The build uses Gradle")
    held = [w.plant("A private guess", private=True), w.plant("Held by status", status="held")]
    person = w.plant("Ann Rao", kind="person")
    me = w.plant("Prefers short standups", kind="me")
    about = w.plant("Priya Nair is on sick leave after her surgery")
    assert w.ai() >= {ok, *held, person, about} and me not in w.ai()  # the fold never marks me
    p = preview(w)
    assert (p["pages"], p["held"], p["skipped"]) == (1, 2, 2)
    confirm(w)
    assert w.ai() == {*held, person, about}
    assert not any(
        e["payload"]["change"]["id"] == me
        for e in w.events()
        if e["payload"].get("change", {}).get("tool") == "confirm"
    )


def test_a_person_named_only_in_a_heading_is_still_never_confirmed(w):
    hid = w.plant(
        "General team notes",
        body="# Priya Nair is on sick leave after her surgery\n\nGeneral team notes.\n",
    )
    ok = w.plant("The build uses Gradle")
    assert (preview(w)["pages"], preview(w)["skipped"]) == (1, 1)
    confirm(w)
    assert w.ai() == {hid} and ok not in w.ai()


def test_a_broken_manifest_is_refused_and_a_null_batch_matches_nothing(w):
    w.plant("No batch on this one", batch=None)
    batches = teamimport._manifest_path(w.root, "0" * 26).parent
    batches.mkdir(parents=True, exist_ok=True)
    (batches / f"{'0' * 26}.json").write_text("[]", "utf-8")
    with pytest.raises(TC.ConfirmRefused):
        preview(w, batch="0" * 26)
    (batches / f"{'1' * 26}.json").write_text(
        json.dumps({"vaults": [{"vault": "eng", "batch": None}]}), "utf-8"
    )
    assert preview(w, batch="1" * 26)["pages"] == 0


def test_a_failed_audit_after_a_partial_confirm_still_prints_the_undo(w, monkeypatch):
    for i in range(3):
        w.plant(f"Fact {i}")
    real, rec, calls = TC.EventLog.append, TC.audit.record, []

    def flaky(self, *a, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise OSError("disk full")
        return real(self, *a, **kw)

    def no_audit(*a, **kw):
        raise OSError("audit disk full")

    monkeypatch.setattr(TC.EventLog, "append", flaky)
    monkeypatch.setattr(TC.audit, "record", no_audit)
    with pytest.raises(TC.ConfirmRefused) as e:
        confirm(w)
    assert "1 pages confirmed" in str(e.value) and "confirm undo" in str(e.value)
    cid = str(e.value).split("confirm undo ", 1)[1].split()[0]
    monkeypatch.setattr(TC.EventLog, "append", real)  # not monkeypatch.undo(): fixtures share it
    monkeypatch.setattr(TC.audit, "record", rec)
    assert len(w.ai()) == 2
    assert TC.undo(w.root, "eng", w.view(w.ann), cid)["undone"] == 1 and len(w.ai()) == 3


def test_a_page_that_is_not_ai_is_left_alone(w):
    mine = w.plant("Typed by a person", tool="confirm")
    w.plant("Imported fact")
    assert preview(w)["pages"] == 1
    n = len(w.events())
    confirm(w)
    assert len(w.events()) == n + 1 and mine not in w.ai()


def test_a_deleted_space_a_personal_vault_and_an_unclaimed_area_are_refused(w):
    w.plant("A team fact")
    spaces.delete(w.root, w.st, "ops", by=w.admin)
    w.st.grants_add("ops", w.ann, "steward", "kit")
    hid = teamimport._hid(w.root, "carol")
    for sid in ("ops", f"{w.ann}", f"unclaimed:{hid}", "nope", "../eng", ""):
        with pytest.raises(TC.ConfirmRefused):
            preview(w, sid=sid)
        with pytest.raises(TC.ConfirmRefused):
            confirm(w, sid=sid)


# ---- contradictions ---------------------------------------------------------------------------


def test_an_opposed_pair_counts_one(w):
    w.plant("Always uses tabs")
    w.plant("Never uses tabs", tool="confirm")  # live and already confirmed
    w.plant("The deploy runs on Fridays")
    p = preview(w)
    assert p["contradictions"] == 1 and p["pages"] == 2
    assert confirm(w)["contradictions"] == 1


# ---- the audit --------------------------------------------------------------------------------


def test_the_audit_holds_counts_only(w):
    pid = w.plant("Secret roadmap codename Bluebird")
    cid = confirm(w)["confirm"]
    TC.undo(w.root, "eng", w.view(w.ann), cid)
    text = w.audit_text()
    recs = [json.loads(ln) for ln in text.splitlines() if "import.confirm" in ln]
    assert [r["action"] for r in recs] == ["import.confirm", "import.confirm.undo"]
    for r in recs:
        assert all(isinstance(v, int) for v in r["meta"].values()), r
        assert r.get("space") == "eng"
    assert pid not in text and "Bluebird" not in text and "roadmap" not in text
