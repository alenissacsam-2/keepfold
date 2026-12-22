# ruff: noqa: E501, F811
"""What the test_web_connect_*.py tests share: stubs, fixtures and helpers.
Nothing here is collected as a test."""

from _web_egress_helpers import setup
from _web_shell_helpers import (  # noqa: F401  (a fixture)
    url,
    wait,
)
from _web_status_helpers import stub
from test_app import (  # noqa: F401  (a fixture)
    fakes,
)

from keepfold import access

SKILL_URL = "https://github.com/example/keepfold/releases/latest/download/keepfold-skill.zip"


UNDO = [
    {"file": "C:\\Users\\me\\.claude.json", "backup": "x.bak", "when": "2026-12-01 10:00:00"},
    {"file": "C:\\Users\\me\\.claude\\CLAUDE.md", "backup": "y.bak", "when": "2026-12-01 10:00:01"},
]


PASTE = "Paste into Claude: Settings → Your Claude → Instructions, so every chat uses Keepfold."


def tgt(id, label, **kw) -> dict:
    return {
        "id": id,
        "label": label,
        "detected": True,
        "connected": False,
        "files": [f"C:\\Users\\me\\{id}.json"],
        "snippet": '{"mcpServers": {"keepfold": {"command": "keepfold"}}}',
        "commands": False,
        "note": "",
        "private_offer": False,
        "private": False,
        "paste": "",
        "stale": False,
        "undo": [],
        **kw,
    }


def pack(id, changed=False, empty=False) -> dict:
    sizes = []
    for chars in (1500, 5000):
        text = (
            ""
            if empty
            else f"About me: a student. [{id} {chars}]\n" + "line\n" * (3 if chars == 1500 else 8)
        )
        sizes.append(
            {
                "chars": chars,
                "text": text,
                "hash": f"{chars:016x}",
                "changed": changed and chars == 1500,
            }
        )
    return {"id": id, "sizes": sizes}


def connect_payload(**kw) -> dict:
    p = {
        "targets": [
            tgt("cursor", "Cursor", detected=False, files=["C:\\Users\\me\\.cursor\\mcp.json"]),
            tgt(
                "claude-desktop",
                "Claude Desktop",
                connected=True,
                stale=True,
                paste=PASTE,
                note="Restart it after Apply.",
            ),
            tgt(
                "claude-code",
                "Claude Code",
                connected=True,
                commands=True,
                snippet="claude plugin install keepfold",
                undo=UNDO,
            ),
            tgt(
                "lmstudio",
                "LM Studio",
                private_offer=True,
                files=["C:\\Users\\me\\.lmstudio\\mcp.json"],
            ),
            tgt("zed", "Zed", snippet="", files=[]),
        ],
        "vault": True,
        "instructions": "Use Keepfold at the start of every chat.",
        "skill_zip": "C:\\Keepfold\\dist\\keepfold-skill.zip",
        "skill_zip_found": True,
        "skill_url": SKILL_URL,
        "hide_ids": True,
        "skill_stale": [],
        "packs": [pack("general", changed=True), pack("coding"), pack("interview", empty=True)],
        "profiles": {
            "profiles": [
                {"match": "claude", "scopes": ["all"]},
                {"match": "cursor", "scopes": ["coding"]},
                {"match": "lmstudio", "scopes": ["all", "core"]},
            ],
            "unknown": ["core"],
        },
        "scopes": list(access.SCOPES),
    }
    return {**p, **kw}


PLAN = [
    {
        "id": "claude-desktop",
        "label": "Claude Desktop",
        "op": "add",
        "file": "C:\\Users\\me\\claude_desktop_config.json",
        "change": "update",
        "detail": "",
    },
    {
        "id": "claude-code",
        "label": "Claude Code",
        "op": "remove",
        "file": "C:\\Users\\me\\.claude.json",
        "change": "remove",
        "detail": "",
    },
    {
        "id": "lmstudio",
        "label": "LM Studio",
        "op": "add",
        "file": "C:\\Users\\me\\.lmstudio\\mcp.json",
        "change": "add",
        "detail": "with private search",
    },
]


DONE = {"ok": True, "rows": [PLAN[0], PLAN[2]]}


DEFAULTS = [
    stub("/api/connect/plan", {"rows": PLAN}),
    stub("/api/connect/apply", {"job": True}),
    stub(
        "/api/connect/undo",
        {
            "ok": True,
            "rows": [{"change": "update", "file": "x"}, {"change": "update", "file": "y"}],
        },
    ),
    stub("/api/privacy", {"ok": True}),
    stub("/api/profiles", {"profiles": {}}),
    stub("/api/connect/copied", {"ok": True}),
    stub("/api/open", {"ok": True}),
]


def cpage(
    tmp_path,
    url,
    p,
    steps,
    *more,
    ready="!!document.querySelector('#connect-apps')",
    hash_="#connect",
    **cfg,
) -> dict:
    """The Connect page with `p` as GET /api/connect; `more` are extra init scripts (stubs of the POST routes, read-after-write answers)."""
    from _web_egress_helpers import page

    return page(
        tmp_path,
        url,
        setup(None, stub("/api/connect", p), *DEFAULTS, *more),
        [wait(300), *steps],
        hash_=hash_,
        ready=ready,
        **cfg,
    )


def cb(id) -> str:
    return f"#connect-apps .cn-t[data-id={id}] > .kr-row [role=checkbox]"


# ---- Undo the last change: a plain confirm that opens on Cancel ----

UNDO_BTN = "#connect-apps .cn-t[data-id=claude-code] > .kr-row .kr-acts button"


GEN = "#connect-packs #pack-general"
