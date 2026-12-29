"""RR-17a: vault files are written only through `keepfold.vault` (lock, temp file, os.replace
with retry). The scan finds direct writes in src/keepfold — `open(..., 'w'/'a'/'x'/'+')`,
`Path.open` with such a mode, `Path.write_text`/`write_bytes`, `os.replace`, `shutil.move` /
`copy*` — and fails for any module not in ALLOWED. `vault.write_text(path, text)` (two
positional arguments) is the Vault method and passes. A new module that writes outside the vault
gets one ALLOWED line saying where it writes and why that is not a vault file."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src" / "keepfold"
MODES = set("wax+")
SHUTIL = {"move", "copy", "copy2", "copyfile", "copytree"}
# module (relative to src/keepfold): why it writes without keepfold.vault
ALLOWED = {
    "localstate_move.py": "S7's mover copies this computer's own stores (SQLite backup, JSONL "
    "copies) between <vault>/.keepfold and ~/.keepfold/local-state under the vault and move "
    "locks, and writes its pointer and moved.json there; never a page",
    "atomic.py": "the one temp file + os.replace helper every data write goes through",
    "remote/hooks.py": "empty stamp files (forwarded, nudged, failed) under ~/.keepfold/remote, "
    "this computer's state for `keepfold remote`; never the vault",
    "tui/prefs.py": "the shell's intro-played-today stamp under ~/.keepfold/cache; never the vault",
    "vault/txn.py": "Vault.transaction's journal in .keepfold/txn: one fsynced append per saved "
    "file under the vault lock, deleted at commit; never a page",
    "cachedir.py": "moves a vault's caches into this device's ~/.keepfold/cache/<hash> (the "
    "marker and the copies): rebuildable files, never a page or an event",
    "cli/demo.py": "keepfold demo's throwaway home config.yaml in a temp folder, deleted on exit; "
    "never the user's config or a vault page",
    "sync_resolve.py": "scratch ours/base/theirs files for git merge-file under "
    ".keepfold/tmp, removed after; the page itself goes through vault",
    "events.py": "the append-only event log: one O_APPEND line per event under the vault lock",
    "app/actions.py": "the Start-at-login file in the user's Startup folder, outside the vault",
    "app/desktop/settings.py": "~/.keepfold/desktop.json, the desktop app's window state",
    "night/schedule.py": "a temp crontab file in a temp folder, handed to `crontab FILE`, deleted "
    "at once: the OS scheduler entry lives outside the vault, never a vault file",
    "app/wizard.py": "the Ollama download and its unpacked app under ~/.keepfold (staging + "
    "os.replace), not the vault",
    "app/launch.py": "~/.keepfold/logs, the windowless app's stdout log",
    "crashlog.py": "~/.keepfold/logs/crash.log, the hooks' and server's crash record (type and "
    "place, no note text), plain append + os.replace rotation, not a vault file",
    "app/server/application.py": "the owner's chosen snapshot file and ~/.keepfold app state, "
    "outside the vault",
    "ai_apps/files.py": "agent rule files in other tools' folders (backed up, temp + os.replace)",
    "backup/writing.py": "the backup zip at a path the owner names",
    "backup/restoring.py": "restore: a backup unpacked into a new or empty folder the owner names "
    "(a .partial temp folder beside it, then os.replace)",
    "seal.py": "SealedWriter: the sealed (age) backup zip at the path backup/writing.py names, via "
    "<path>.tmp, fsync and os.replace; never a vault file",
    "backupkeys.py": "rekey_header rewrites a sealed backup's header in the backup folder "
    "(mkstemp beside it, fsync, os.replace); never a vault file",
    "sync/mirror.py": "allowlisted sync-relay files (public device lists, sealed bundles, signed "
    "acks, snapshots) copied between relay folders, USB drives and staging via a .kfmirror temp "
    "file + os.replace, checked against the listed size and sha256; never a vault file",
    "sync/lan/client.py": "a fetched relay file is appended to its own .part file in the sync "
    "staging folder (resumed GET, size and sha256 checked before it is kept); never a vault file",
    "sync/lan/server.py": "a pushed relay file is written to a .part file in the sync inbox, "
    "checked against its size and sha256, then os.replace; never a vault file",
    "sync/gitrelay.py": "TreeSource.copy_to streams one allowlisted relay file out of the private "
    "git staging repo into mirror's temp file (mirror checks size and sha256, then os.replace); "
    "never a vault file",
    "loop_eval.py": "made-up chat transcripts and a config file in `keepfold eval loop`'s own "
    "temp home, and a vault_mini copy there; never the owner's vault or home",
    "migrate.py": "the one-time move from Cortex: os.replace of the ~/.cortex and vault "
    ".cortex/ folders, its own marker files and renamed backup zips; note "
    "pages go through Vault._mutate",
    "layout.py": "the move to the rooms layout: os.replace renames whole kind folders under the "
    "vault lock (the journal, bases, settings and links go through Vault)",
    "browse/sources.py": "temp copies of browser history databases, deleted after reading",
    "browse/store/page_move.py": "browse page zips: temp + os.replace under the browse job lock",
    "browse/store/erase.py": "browse page zips rewritten without a forgotten page: temp + "
    "os.replace under the browse job lock",
    "chats.py": "imported chat logs in the chats export folder (~/.keepfold), not vault pages",
    "cli/evaluate.py": "--out: the chat eval report at a path the owner names",
    "cli/exchange.py": "--out: the context export file at a path the owner names",
    "cli/health.py": "doctor --export: the redacted bug-report bundle at a path the owner names",
    "cli/study.py": "--out: the flashcard export file at a path the owner names (refused inside "
    "the vault by export_context.check_target)",
    "skillfile.py": "a playbook exported as SKILL.md under a folder the owner names (check_dest "
    "refuses the vault); never a vault file",
    "export_notes.py": "open_sealed: an encrypted export unpacked into a new or empty folder the "
    "owner names (a .partial temp folder beside it, then os.replace)",
    "redteam.py": "P2's made-up chat export in the red team's own temp folder, not a vault file",
    "gpu/pack.py": "the GPU pack's .complete mark in its own folder under ~/.keepfold, not the "
    "vault",
    "file_guard.py": "the opt-in file guard's ~/.keepfold/file-guard.on marker, a one-word file "
    "the plugin hook tests for; never a vault file",
    "nli_model.py": "the NLI model's .complete-nli mark in ~/.keepfold/models, not the vault",
    "semantic/model_load.py": "the meaning preset's tokenizer_config.json in "
    "~/.keepfold/models (adds the model_max_length fastembed needs), not the vault",
    "ann_usearch.py": "the approximate-search index (.usearch) and its stamp file under "
    ".keepfold/vectors: a disposable cache rebuilt from vectors.db, written "
    "as a temp file + os.replace, never a Markdown or JSONL file",
    "vecmap.py": "the vector cache's float32 files under .keepfold/vectors, a disposable cache "
    "written inside vectors.db's transactions like the store itself, never a "
    "Markdown or JSONL file",
    "update.py": "the downloaded installer or update file and its checksum in the update "
    "folder, the Mac or Linux app swapped in by Update now, and its per-user "
    "copies removed by Uninstall Keepfold…",
    "zotero.py": "copies Zotero's database into a temp folder to read it; never the vault",
    "anki.py": "copies Anki's collection into a temp folder to read it; never the vault",
    "hermes_import.py": "copies Hermes' state.db and its WAL into a tempfile.TemporaryDirectory to "
    "read them; never the vault",
    "verify_forgotten.py": "copies an FTS5 database and its WAL into a mkdtemp folder to query its "
    "index terms read-only, deleted in finally; never the vault",
    "mem_mempalace.py": "copies a MemPalace palace into a private bounded temp folder to read it, "
    "deleted after; never the vault",
}


def _mode(node: ast.Call, at: int) -> str:
    """The mode argument; "?" when it is computed (counted as a write for the builtin open)."""
    arg = (
        node.args[at]
        if len(node.args) > at
        else next((k.value for k in node.keywords if k.arg == "mode"), None)
    )
    if arg is None:
        return ""
    return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else "?"


def _writes(path: Path):
    """(kind, line) of each direct file write in `path`."""
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
        via = getattr(f.value, "id", "") if isinstance(f, ast.Attribute) else ""
        if name in ("write_text", "write_bytes") and len(node.args) < 2:  # 2 args: Vault's
            yield name, node.lineno
        elif (via, name) == ("os", "replace") or (via == "shutil" and name in SHUTIL):
            yield f"{via}.{name}", node.lineno
        elif isinstance(f, ast.Name) and name == "open" and (MODES | {"?"}) & set(_mode(node, 1)):
            yield "open", node.lineno
        elif (
            isinstance(f, ast.Attribute)
            and name == "open"
            and via not in ("os", "webbrowser")
            and MODES & set(_mode(node, 0))
        ):  # Path.open("a"); zip/url openers take no mode
            yield "Path.open", node.lineno


def test_only_allowed_modules_write_files_directly():
    bad = []
    for p in sorted(SRC.rglob("*.py")):
        rel = p.relative_to(SRC).as_posix()
        if rel not in ALLOWED:
            bad += [f"{rel}:{line} {kind}" for kind, line in _writes(p)]
    assert not bad, (
        "write vault files through keepfold.vault (Vault.write_text/update_text), "
        "or add the module to ALLOWED with its reason: " + ", ".join(bad)
    )


def test_every_allowed_module_still_writes():
    """A stale ALLOWED line would let a later vault write through unseen."""
    idle = [m for m in ALLOWED if not list(_writes(SRC / m))]
    assert not idle, f"drop these from ALLOWED, they no longer write directly: {idle}"


def test_the_scan_finds_each_write(tmp_path):
    p = tmp_path / "m.py"
    p.write_text(
        "import os, shutil\n"
        "p.write_text('x')\n"
        "vault.write_text(p, 'x')\n"
        "open(p, 'a')\n"
        "open(p)\n"
        "open(p, m)\n"
        "p.open('wb')\n"
        "z.open(i)\n"
        "os.replace(a, b)\n"
        "shutil.copy2(a, b)\n"
        "p.write_bytes(b'')\n"
    )
    assert [k for k, _ in sorted(_writes(p), key=lambda x: x[1])] == [
        "write_text",
        "open",
        "open",
        "Path.open",
        "os.replace",
        "shutil.copy2",
        "write_bytes",
    ]
