"""R81 T3: team import (`teamimport.py`): the scope map, landing in people, spaces and the sealed
unclaimed area, the personal-info screen, masking, undo, claim, drop and expiry."""

from __future__ import annotations

import hashlib
import json
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

import kit
import pytest
from keepfold_business import audit, cli, config, server, spaces, teamimport
from keepfold_business import root as rootmod
from typer.testing import CliRunner

from keepfold import claims, memrec
from keepfold.vault import Vault

FIXTURE = Path(__file__).parent / "fixtures" / "teamimport" / "mem0.jsonl"
IDS = ("2345 6789 0124", "234567890124", "6789 0124", "4111111111111111", "ABCPE1234F", "K1234567")
CANARIES = ("sick leave", "surgery", "final warning", "performance review", "Priya Nair")


class World:
    def __init__(self, root: Path, tmp: Path):
        rootmod.set_setting(root, "team_id", "t-test")
        self.root, self.st, self.tmp = root.resolve(), kit.store(root), tmp
        self.admin = kit.user(self.st, "root", "admin")
        self.ann = self.st.users_add("ann@firm.test", "Ann Rao", "member", "active")
        self.bob = self.st.users_add("bob@firm.test", "Bob Jones", "member", "active")
        spaces.create(root, self.st, "eng", "Engineering", by=self.admin)
        self.file = tmp / "export" / "mem0.jsonl"
        self.file.parent.mkdir()
        shutil.copy(FIXTURE, self.file)

    def dry(self) -> dict:
        return teamimport.run_import(self.root, "mem0", self.file, None, False)

    def edit_map(self, **targets) -> Path:
        """The map with (`key:value` -> target) changes, as the admin would edit it."""
        from ruamel.yaml import YAML

        y = YAML(typ="safe")
        p = self.file.parent / teamimport.MAP_NAME
        data = y.load(p.read_text("utf-8"))
        for r in data["rows"]:
            if (t := targets.get(f"{r['key']}:{r['value']}")) is not None:
                r["target"] = t
        with p.open("w", encoding="utf-8") as f:
            y.dump(data, f)
        return p

    def space_map(self) -> Path:
        """Every user row skipped, the project row to the eng space."""
        return self.edit_map(
            **{
                "user:ann@firm.test": "skip",
                "user:bob@firm.test": "skip",
                "user:carol": "skip",
                "user:dave@old.test": "skip",
                "project:proj-eng": "space:eng",
            }
        )

    def run(self, map_path: Path, yes: bool = True) -> dict:
        return teamimport.run_import(self.root, "mem0", self.file, map_path, yes)

    def vault(self, uid: str) -> Vault:
        return Vault(spaces.personal_root(self.root, uid))

    def tree(self, skip=("server/audit", "server/team.db")) -> dict[str, str]:
        """A hash per file. The audit chain gets its one record, and sqlite may checkpoint
        team.db and its -wal when a read connection closes: neither is the import's write."""
        out = {}
        for p in sorted(self.root.rglob("*")):
            rel = p.relative_to(self.root).as_posix()
            if p.is_file() and not rel.startswith(skip):
                out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    def text_under(self, base: Path) -> str:
        return "\n".join(
            p.read_bytes().decode("utf-8", "replace")
            for p in sorted(base.rglob("*"))
            if p.is_file()
        )

    def area(self, source_user: str) -> Path:
        return teamimport._area(self.root, teamimport._hid(self.root, source_user))

    def audit_text(self) -> str:
        audit.flush(self.root)
        return self.text_under(self.root / "server" / "audit")


@pytest.fixture
def w(team_root, tmp_path):
    return World(team_root, tmp_path)


def rows(r: dict) -> dict[tuple[str, str], dict]:
    return {(x["key"], x["value"]): x for x in r["rows"]}


# ---- the dry run ----------------------------------------------------------------------------


def test_dry_run_writes_only_the_map(w):
    before = w.tree()
    r = w.dry()
    after = w.tree()  # not one team file changed (the audit chain gets its one record)
    assert {k for k in before.keys() | after.keys() if before.get(k) != after.get(k)} == set()
    assert sorted(p.name for p in w.file.parent.iterdir()) == ["mem0.jsonl", "scope-map.yaml"]
    by = rows(r)
    assert by[("user", "ann@firm.test")]["target"] == "person:ann@firm.test"
    assert by[("user", "carol")]["target"] == "unclaimed:carol"
    assert by[("user", "dave@old.test")]["target"] == "unclaimed:dave@old.test"
    assert by[("project", "proj-eng")]["target"] == "skip"  # never a default space
    assert by[("user", "ann@firm.test")]["count"] == 3
    assert "import.dryrun" in w.audit_text()


def test_the_map_samples_are_masked_and_short(w):
    w.dry()
    text = (w.file.parent / teamimport.MAP_NAME).read_text("utf-8")
    for n in IDS:
        assert n not in text
    from ruamel.yaml import YAML

    for row in YAML(typ="safe").load(text)["rows"]:
        assert len(row["samples"]) <= teamimport.SAMPLES
        assert all(len(s) <= teamimport.SAMPLE_CHARS for s in row["samples"])


def test_a_second_dry_run_never_overwrites_the_admins_map(w):
    w.dry()
    p = w.edit_map(**{"user:carol": "skip"})
    with pytest.raises(teamimport.ImportRefused):
        w.dry()
    assert "skip" in p.read_text("utf-8")


def test_yes_needs_a_map(w):
    with pytest.raises(teamimport.ImportRefused):
        teamimport.run_import(w.root, "mem0", w.file, None, True)


# ---- targets --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad",
    [
        "person:nobody",
        "space:nope",
        "space:",
        "unclaimed:",
        "unclaimed:\x00x",
        "everyone",
        "person:",
        "Skip",
        5,
    ],
)
def test_a_bad_target_is_refused_before_anything_is_written(w, bad):
    w.dry()
    p = w.edit_map(**{"project:proj-eng": bad})
    before = w.tree()
    with pytest.raises(teamimport.ImportRefused):
        w.run(p)
    assert w.tree() == before


def test_a_map_for_another_tool_and_a_repeated_row_are_refused(w):
    p = w.file.parent / teamimport.MAP_NAME
    row = {"key": "project", "value": "p", "target": "skip"}
    for data in (
        {"source": "paste", "rows": [row]},
        {"source": "mem0", "rows": [row, row]},
        {"source": "mem0", "rows": [{"key": "colour", "value": "p", "target": "skip"}]},
        {"source": "mem0", "rows": "x"},
        ["not", "a", "map"],
    ):
        p.write_text(json.dumps(data), "utf-8")  # JSON is YAML
        with pytest.raises(teamimport.ImportRefused):
            w.run(p)
    p.write_text("rows: [unclosed", "utf-8")
    with pytest.raises(teamimport.ImportRefused):
        w.run(p)


def test_an_unmatched_person_lands_nothing(w):
    w.dry()
    p = w.edit_map(
        **{
            "user:dave@old.test": "person:dave@old.test",
            "user:carol": "skip",
            "user:ann@firm.test": "skip",
            "user:bob@firm.test": "skip",
        }
    )
    r = w.run(p)
    assert r["no_account"] == {"dave@old.test": 1}
    assert r["n"]["no_account"] == 1
    assert not any(
        "dave" in t.lower()
        for t in (w.text_under(w.root / "users"), w.text_under(w.root / "server" / "imports"))
    )
    assert not (w.root / "server" / "imports" / "unclaimed").exists()
    assert not (w.root / "users" / w.ann).exists()


# ---- landing --------------------------------------------------------------------------------


def test_people_get_their_own_lines_and_every_id_is_masked_everywhere(w):
    w.dry()
    r = w.run(w.file.parent / teamimport.MAP_NAME)
    assert r["done"]["landed"] >= 5
    ann = " ".join(x["text"] for x in claims.rows(w.vault(w.ann)))
    assert "short standups" in ann and "Aadhaar number removed" in ann
    assert "Gradle" not in ann
    # no ID number in any file of the team root (vaults, unclaimed area, manifest, audit, db)
    for p in sorted(w.root.rglob("*")):
        if p.is_file() and p.suffix != ".db":
            data = p.read_bytes().decode("utf-8", "replace")
            for n in IDS:
                assert n not in data, (p.relative_to(w.root).as_posix(), n)
    manifest = next((w.root / "server" / "imports" / "batches").glob("*.json"))
    assert r["batch"] == manifest.stem


def test_carol_waits_in_the_unclaimed_area_masked_and_sealed(w):
    w.dry()
    w.run(w.file.parent / teamimport.MAP_NAME)
    area = w.area("carol")
    assert len(list(area.parent.iterdir())) == 2  # Carol's and Dave's: neither has an account
    assert teamimport._HID.match(area.name) and "carol" not in area.name.lower()
    text = (area / "records.jsonl").read_text("utf-8")
    assert text.count("\n") == 4 and "Kotlin" in text and "PAN removed" in text
    assert json.loads((area / "meta.json").read_text("utf-8"))["count"] == 4
    # Carol's source id is in no file name and in no audit line
    assert "carol" not in w.audit_text().lower()
    assert [p for p in w.root.rglob("*") if "carol" in p.name.lower()] == []


def test_the_space_never_gets_a_health_hr_or_private_line(w):
    w.dry()
    r = w.run(w.space_map())
    space = w.text_under(w.root / "spaces" / "eng")
    assert "Gradle" in space and "Standups are at half past nine" in space
    for c in (*CANARIES, "allergy"):
        assert c not in space
    assert r["n"]["held_screen"] == 2 and r["n"]["held_private"] == 1
    # Priya's line has no user: dropped, found nowhere in the team root
    everything = w.text_under(w.root)
    assert "Priya" not in everything and "sick leave" not in everything
    # Carol's warning waits for her (no account); Ann's allergy line is hers, held in Review
    assert r["n"]["held_to_unclaimed"] == 1 and r["n"]["held_to_person"] == 1
    assert r["n"]["held_dropped"] == 1
    area = next((w.root / "server" / "imports" / "unclaimed").iterdir())
    assert "final warning" in (area / "records.jsonl").read_text("utf-8")
    assert "allergy tablets" in w.text_under(w.vault(w.ann).root)
    assert "allergy tablets" not in " ".join(
        x["text"] for x in claims.rows(w.vault(w.ann)) if x["status"] == "live"
    )


def test_a_claim_bound_for_a_space_becomes_a_page(w):
    w.dry()
    w.run(w.space_map())
    pages = list((w.root / "spaces" / "eng").rglob("*.md"))
    assert pages and not list((w.root / "spaces" / "eng" / "me").glob("*.md"))
    assert any("Gradle" in p.read_text("utf-8") for p in pages)


def test_a_chat_is_never_put_in_a_space(w):
    chat = memrec.Record(
        kind="chat",
        source_tool="mem0",
        source_id="c1",
        scope={"project": "p"},
        turns=(memrec.Turn("user", "hello team"),),
    )
    rt = teamimport.Router(w.root, w.st, {("project", "p"): "space:eng"})
    rt.place(chat)
    assert rt.n["chat_to_space"] == 1 and not rt.buckets


# ---- roles ----------------------------------------------------------------------------------


def person(email, role, **scope):
    return memrec.Record(
        kind="person",
        source_tool="mem0",
        source_id=f"x-{email}-{role}",
        text="a team member",
        scope=scope,
        extra={"email": email, "role": role},
    )


def test_a_role_record_is_a_grant_only_for_a_live_user_on_a_mapped_space(w):
    rt = teamimport.Router(w.root, w.st, {("project", "p"): "space:eng", ("org", "o"): "skip"})
    for rec in (
        person("ann@firm.test", "write", project="p"),
        person("ann@firm.test", "read", project="p"),  # never lowers
        person("bob@firm.test", "steward", project="p"),  # never a steward
        person("bob@firm.test", "admin", project="p"),  # not a grant
        person("nobody@firm.test", "write", project="p"),  # no account
        person("ann@firm.test", "write", org="o"),
    ):  # no space
        rt.place(rec)
    assert rt.grants == {("eng", w.ann): "write"}
    assert rt.n["roles_listed"] == 4 and not rt.buckets


def test_a_grant_is_made_by_the_run_and_taken_back_by_undo(w, monkeypatch):
    recs = [
        person("ann@firm.test", "write", project="proj-eng"),
        person("bob@firm.test", "write", project="proj-eng"),
    ]
    monkeypatch.setattr("keepfold.mem_mem0.read", lambda p, rep=None: iter(recs))
    w.st.grants_add("eng", w.bob, "read", w.admin)
    w.st.grants_add("eng", w.ann, "steward", w.admin)  # never lowered
    p = w.file.parent / teamimport.MAP_NAME
    p.write_text(
        json.dumps(
            {
                "source": "mem0",
                "rows": [{"key": "project", "value": "proj-eng", "target": "space:eng"}],
            }
        ),
        "utf-8",
    )
    r = w.run(p)
    perms = {g["principal"]: g["perm"] for g in w.st.grants_list("eng")}
    assert perms == {w.ann: "steward", w.bob: "write"} and r["done"]["grants"] == 1
    assert "grant.add" in w.audit_text()
    teamimport.undo(w.root, r["batch"])
    perms = {g["principal"]: g["perm"] for g in w.st.grants_list("eng")}
    assert perms == {w.ann: "steward", w.bob: "read"}


# ---- undo, claim, drop, expiry --------------------------------------------------------------


def test_undo_leaves_every_vault_as_it_was(w):
    w.dry()
    p = w.space_map()
    p2 = w.edit_map(
        **{
            "user:ann@firm.test": "person:ann@firm.test",
            "user:bob@firm.test": "person:bob@firm.test",
            "user:carol": "unclaimed:carol",
            "project:proj-eng": "space:eng",
        }
    )
    del p
    ann_before = claims.rows(
        w.vault(w.ann) if (w.root / "users" / w.ann).exists() else _fresh(w, w.ann)
    )
    ann_before = [(x["id"], x["text"], x["status"]) for x in ann_before]
    r = w.run(p2)
    assert (w.root / "server" / "imports" / "unclaimed").exists()
    got = teamimport.undo(w.root, r["batch"])
    assert got["vaults"] >= 2 and got["unclaimed"] >= 1
    assert not (w.root / "server" / "imports" / "batches" / f"{r['batch']}.json").exists()
    assert not (w.root / "server" / "imports" / "unclaimed").exists() or not list(
        (w.root / "server" / "imports" / "unclaimed").iterdir()
    )
    after = [(x["id"], x["text"], x["status"]) for x in claims.rows(w.vault(w.ann))]
    assert after == ann_before
    assert claims.rows(w.vault(w.bob)) == []
    # the space's pages are gone too
    assert "Gradle" not in w.text_under(w.root / "spaces" / "eng" / "resources")
    with pytest.raises(teamimport.ImportRefused):
        teamimport.undo(w.root, r["batch"])


def _fresh(w, uid):
    return w.vault(uid) if (w.root / "users" / uid).exists() else _empty(w, uid)


def _empty(w, uid):
    spaces.ensure_personal(w.root, uid)
    return w.vault(uid)


def test_undo_refuses_a_batch_id_that_is_a_path(w):
    for bad in ("../../team", "x", "01" * 13 + "/..", ""):
        with pytest.raises(teamimport.ImportRefused):
            teamimport.undo(w.root, bad)


def test_claim_moves_the_lines_to_the_person_as_guesses_and_deletes_the_area(w):
    w.dry()
    w.run(w.file.parent / teamimport.MAP_NAME)
    carol = w.st.users_add("carol@firm.test", "Carol", "member", "active")
    got = teamimport.claim(w.root, "carol@firm.test", "carol")
    assert got["landed"] >= 3 and got["area_deleted"] == 1
    assert not w.area("carol").exists() and w.area("dave@old.test").exists()
    mine = claims.rows(w.vault(carol))
    assert any("Kotlin" in x["text"] for x in mine)
    assert not any(x.get("user_confirmed") for x in mine)
    assert "user_confirmed" not in w.text_under(w.vault(carol).root / "me")
    with pytest.raises(teamimport.ImportRefused):
        teamimport.claim(w.root, "carol@firm.test", "carol")  # nothing waits now


def test_claim_needs_a_live_user_and_a_real_area(w):
    w.dry()
    w.run(w.file.parent / teamimport.MAP_NAME)
    with pytest.raises(teamimport.ImportRefused):
        teamimport.claim(w.root, "ghost@firm.test", "carol")
    with pytest.raises(teamimport.ImportRefused):
        teamimport.claim(w.root, "ann@firm.test", "../carol")
    off = w.st.users_add("off@firm.test", "Off", "member", "disabled")
    assert off
    with pytest.raises(teamimport.ImportRefused):
        teamimport.claim(w.root, "off@firm.test", "carol")


def test_drop_deletes_the_area_and_the_audit_holds_counts_only(w):
    w.dry()
    w.run(w.file.parent / teamimport.MAP_NAME)
    assert teamimport.drop(w.root, "carol") == 4
    assert not w.area("carol").exists() and w.area("dave@old.test").exists()
    with pytest.raises(teamimport.ImportRefused):
        teamimport.drop(w.root, "carol")
    trail = w.audit_text()
    last = [json.loads(ln) for ln in trail.splitlines() if "import.unclaimed.drop" in ln]
    assert last[-1]["meta"] == {"records": 4}
    for word in ("Kotlin", "carol", "Gradle"):
        assert word not in trail


def test_the_expiry_job_deletes_old_areas_by_the_created_stamp(w, monkeypatch):
    w.dry()
    w.run(w.file.parent / teamimport.MAP_NAME)
    area = w.area("carol")
    assert teamimport.expire(w.root, 90) == 0
    # the folder's mtime says nothing: only the created stamp counts
    meta = json.loads((area / "meta.json").read_text("utf-8"))
    old = (datetime.now(UTC) - timedelta(days=91)).isoformat(timespec="seconds")
    (area / "meta.json").write_text(json.dumps({**meta, "created": old}), "utf-8")
    assert teamimport.expire(w.root, 90) == 1
    assert not area.exists() and w.area("dave@old.test").exists()
    rec = [json.loads(ln) for ln in w.audit_text().splitlines() if "unclaimed.expire" in ln][-1]
    assert rec["actor"] == "system" and set(rec["meta"]) == {"areas", "records", "days"}


def test_an_area_with_no_readable_stamp_gets_one_and_is_kept(w):
    w.dry()
    w.run(w.file.parent / teamimport.MAP_NAME)
    area = w.area("carol")
    (area / "meta.json").unlink()
    assert teamimport.expire(w.root, 1) == 0
    assert (area / "meta.json").is_file()


def test_the_job_is_registered_and_nothing_is_served(w):
    routes, jobs = teamimport.team_parts(w.root, config.TeamConfig())
    assert routes == []
    assert [(j.name, j.every, j.on_start) for j in jobs] == [
        ("teamimport.unclaimed_expire", 86400.0, False)
    ]
    assert "teamimport" in server.PARTS
    _, all_jobs = server.collect(w.root, config.TeamConfig())
    assert "teamimport.unclaimed_expire" in {j.name for j in all_jobs}


# ---- the screen -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "line",
    [
        "Priya Nair is on sick leave this week",
        "Ask Rahul about the medication",
        "Her diagnosis was shared with Meena",
        "bob@firm.test mentioned a divorce",
        "Raj's salary was raised",
        "Anil is in a performance review",
        "Sunita told us her wife is in hospital",
        "Notes\nMeera filed a grievance",
        "Teammate depression and Jo",
        "ASHA has cancer",
        "Rahul is cancer-free now",
    ],
)
def test_the_screen_holds_a_sensitive_word_near_a_name(line):
    assert teamimport.screen(line)


@pytest.mark.parametrize(
    "line",
    [
        "the build uses gradle and the review of the code is on friday",
        "salary bands are in the handbook",
        "Standups are at half past nine",
        "",
    ],
)
def test_the_screen_lets_plain_lines_through(line):
    assert not teamimport.screen(line)


def test_the_screen_knows_a_users_name_and_not_a_far_one():
    assert teamimport.screen("meena had surgery", frozenset({"meena"}))
    far = "Rahul " + "word " * 10 + "diagnosis"
    assert not teamimport.screen(far)


# ---- masking --------------------------------------------------------------------------------


def test_mask_hides_ids_in_every_field_and_round_trips_the_rest():
    rec = memrec.Record(
        kind="claim",
        source_tool="mem0",
        source_id="id 234567890124",
        title="PAN ABCPE1234F",
        text="card 4111 1111 1111 1111",
        note="passport K1234567",
        category="c",
        tags=("t 234567890124",),
        scope={"user": "u 4111111111111111"},
        extra={"k": "ABCPE1234F"},
        links=(memrec.Link("l 234567890124", "r"),),
        turns=(memrec.Turn("user", "aadhaar 2345 6789 0124"),),
        time_source="created",
        valid_from="2026-01-02",
        tier_hint="private",
        inference=True,
    )
    got = teamimport.mask(rec)
    blob = json.dumps(memrec.to_dict(got))
    for n in ("234567890124", "4111", "ABCPE1234F", "K1234567", "2345 6789"):
        assert n not in blob
    plain = memrec.Record(
        kind="page",
        source_tool="mem0",
        text="nothing here",
        title="T",
        tags=("a",),
        scope={"user": "x"},
        valid_from="2026-01-02",
        time_source="world",
        extra={"k": "v"},
        tier_hint="private",
    )
    assert teamimport.mask(plain) == plain


# ---- paths ----------------------------------------------------------------------------------


def test_a_hostile_source_user_id_is_only_ever_a_hash(w):
    evil = "../../../server/audit"
    rt = teamimport.Router(w.root, w.st, {("user", evil): f"unclaimed:{evil}"})
    rt.place(memrec.Record(kind="claim", source_tool="mem0", text="x y z", scope={"user": evil}))
    ((kind, hid),) = rt.buckets
    assert kind == "u" and teamimport._HID.match(hid)
    for bad in ("", "x" * 600, "a\nb"):
        with pytest.raises(teamimport.ImportRefused):
            teamimport.check_target(f"unclaimed:{bad}", set())
    with pytest.raises(teamimport.ImportRefused):
        teamimport._area(w.root, "../../x")


def test_nothing_under_server_imports_is_served(w):
    routes, _ = server.collect(w.root, config.TeamConfig())
    assert not [r for r in routes if "import" in getattr(r, "path", "")]


# ---- config ---------------------------------------------------------------------------------


@pytest.mark.parametrize("bad", [0, -1, 366, "90", True, 1.5, [90], None.__class__])
def test_config_refuses_a_bad_unclaimed_days(bad):
    with pytest.raises(config.ConfigError):
        config.from_dict({"imports": {"unclaimed_days": bad}})


def test_config_refuses_imports_that_is_not_a_map_and_defaults_to_90():
    with pytest.raises(config.ConfigError):
        config.from_dict({"imports": 5})
    assert config.unclaimed_days(config.from_dict({})) == 90
    assert config.unclaimed_days(config.from_dict({"imports": {"unclaimed_days": 365}})) == 365
    assert config.unclaimed_days(config.from_dict({"imports": {}})) == 90


def test_the_imports_key_survives_a_save(tmp_path):
    cfg = config.from_dict({"imports": {"unclaimed_days": 30}})
    config.save(tmp_path, cfg)
    assert config.unclaimed_days(config.load(tmp_path)) == 30


# ---- the command ----------------------------------------------------------------------------


def test_the_command_end_to_end(w, monkeypatch):
    monkeypatch.setenv("KEEPFOLD_TEAM_ROOT", str(w.root))
    run = CliRunner()
    base = ["import", str(w.file), "--source", "mem0"]
    out = run.invoke(cli.app, base)
    assert out.exit_code == 0, out.output
    assert "scope-map.yaml" in out.output and "unclaimed:carol" in out.output
    assert run.invoke(cli.app, [*base, "--yes"]).exit_code != 0  # --yes needs --map
    mp = str(w.file.parent / teamimport.MAP_NAME)
    plan = run.invoke(cli.app, [*base, "--map", mp])
    assert plan.exit_code == 0 and "Nothing was written" in plan.output
    assert not (w.root / "server" / "imports" / "batches").exists()
    done = run.invoke(cli.app, [*base, "--map", mp, "--yes"])
    assert done.exit_code == 0 and "Batch " in done.output
    batch = done.output.split("Batch ", 1)[1].split(":", 1)[0]
    carol = w.st.users_add("carol@firm.test", "Carol", "member", "active")
    assert carol
    got = run.invoke(cli.app, ["import", "claim", "carol@firm.test", "--source-user", "carol"])
    assert got.exit_code == 0, got.output
    assert run.invoke(cli.app, ["import", "unclaimed", "drop", "carol"]).exit_code == 1
    undone = run.invoke(cli.app, ["import", "undo", batch])
    assert undone.exit_code == 0 and "Undid" in undone.output
    assert run.invoke(cli.app, ["import", "undo", batch]).exit_code == 1
    bad = run.invoke(cli.app, ["import", str(w.file), "--source", "nope"])
    assert bad.exit_code == 1 and "must be one of" in bad.output
    gone = run.invoke(cli.app, ["import", str(w.file.parent / "none.jsonl"), "--source", "mem0"])
    assert gone.exit_code == 1


def test_a_failure_part_way_names_the_batch_and_undo_works(w, monkeypatch):
    from keepfold import memwrite
    from keepfold.vault import VaultError

    real, calls = memwrite.run, []

    def flaky(*a, **kw):
        calls.append(1)
        if len(calls) == 2:
            raise VaultError("vault_locked", "busy")
        return real(*a, **kw)

    monkeypatch.setattr(memwrite, "run", flaky)
    w.dry()
    with pytest.raises(teamimport.ImportRefused) as e:
        w.run(w.file.parent / teamimport.MAP_NAME)
    batch = str(e.value).rsplit(" ", 1)[1]
    assert teamimport._BATCH.match(batch)
    got = teamimport.undo(w.root, batch)
    assert got["vaults"] == 1


def test_a_damaged_manifest_is_a_clean_error_not_a_path(w):
    p = w.root / "server" / "imports" / "batches" / ("0" * 26 + ".json")
    p.parent.mkdir(parents=True)
    p.write_text(json.dumps({"vaults": [{"vault": "../../x", "batch": "b"}]}), "utf-8")
    with pytest.raises(ValueError):
        teamimport.undo(w.root, "0" * 26)


# ---- review fixes (Qoder pre-merge review, 9 Dec) ----------------------------------------------


def test_a_held_line_whose_user_row_points_at_a_space_waits_for_its_owner(w):
    w.dry()
    r = w.run(w.edit_map(**{"user:carol": "space:eng"}))
    assert "final warning" not in w.text_under(w.root / "spaces" / "eng")
    assert "final warning" in (w.area("carol") / "records.jsonl").read_text("utf-8")
    assert r["n"]["held_to_unclaimed"] >= 1


def test_claim_keeps_a_row_it_cannot_read(w):
    w.dry()
    w.run(w.file.parent / teamimport.MAP_NAME)
    w.st.users_add("carol@firm.test", "Carol", "member", "active")
    f = w.area("carol") / "records.jsonl"
    first = json.loads(f.read_text("utf-8").splitlines()[0])
    f.write_bytes(f.read_bytes() + json.dumps({**first, "tool": "later-tool"}).encode() + b"\n")
    got = teamimport.claim(w.root, "carol@firm.test", "carol")
    assert got["unreadable"] == 1 and got["landed"] >= 3 and "area_deleted" not in got
    assert [json.loads(x)["tool"] for x in f.read_text("utf-8").splitlines()] == ["later-tool"]


def test_the_map_counts_each_value_past_the_cap_once(w, monkeypatch):
    every = w.dry()["rows"]
    (w.file.parent / teamimport.MAP_NAME).unlink()
    monkeypatch.setattr(teamimport, "MAX_ROWS", 1)
    assert w.dry()["over_rows"] == len(every) - len({x["key"] for x in every})
