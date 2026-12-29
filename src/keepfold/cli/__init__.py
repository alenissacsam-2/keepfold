"""The `keepfold` command-line interface. Logic lives in the core modules.

Each module holds one group of commands and attaches them to `root.app`, or to a sub-app it
defines. This file imports them all, attaches the sub-apps and re-exports the names other code
reaches as `keepfold.cli.X`. `keepfold --help` lists the commands in the panels of
`root.PANELS`, not in import order; plugins (`keepfold business`) mount when first needed.
"""

import importlib
import sys
import types

from keepfold.cli import (
    about_you,
    backups,
    bot,
    browse,
    catalog,
    chats,
    common,
    connect,
    demo,
    devices,
    evaluate,
    exchange,
    health,  # noqa: F401
    imports,
    install,  # noqa: F401
    launch,
    lessons,
    llm,
    log,
    model,
    night,
    paths,  # noqa: F401
    pocket,
    privacy,
    recovery,  # noqa: F401
    remote,
    routines,
    rules,
    scaffold,
    search,  # noqa: F401
    serve,  # noqa: F401
    session,
    sheet,
    status,  # noqa: F401
    statusline,  # noqa: F401
    study,
    toolkit,
    topics,
    trust,
    vault_tools,  # noqa: F401
    verify,
)
from keepfold.cli.backups import backup
from keepfold.cli.backups import parse_recovery_key as _parse_recovery_key
from keepfold.cli.browse import browse_sources as _browse_sources
from keepfold.cli.common import cli_command as _errors
from keepfold.cli.common import config_path as _pointer
from keepfold.cli.common import is_terminal as _tty
from keepfold.cli.common import open_vault as _vault
from keepfold.cli.common import upgrade_vault_format as _upgrade
from keepfold.cli.common import write_config as _write_config
from keepfold.cli.connect import (
    FIRST_PROMPTS,
    _paste_text,
    _setup_code,
    disconnect,
)
from keepfold.cli.connect import default_vault_folder as _default_vault
from keepfold.cli.health import doctor
from keepfold.cli.health import doctor_results as _doctor_results
from keepfold.cli.imports import _clip_urls
from keepfold.cli.install import uninstall_steps
from keepfold.cli.launch import app_cmd
from keepfold.cli.model import _download_error, _download_setup, model_download
from keepfold.cli.recovery import undo
from keepfold.cli.root import EPILOG, app, examples, mount_plugins
from keepfold.cli.scaffold import init_vault as _init
from keepfold.cli.study import FIRST_STEPS, _today_line, replay, today

# The old private names stay for the code that reads them as `keepfold.cli.X` (the app's
# wizard and actions, the migrations, the business package, scripts and tests).
__all__ = [
    "EPILOG",
    "FIRST_PROMPTS",
    "FIRST_STEPS",
    "_browse_sources",
    "_clip_urls",
    "_default_vault",
    "_doctor_results",
    "_download_error",
    "_download_setup",
    "_errors",
    "_init",
    "_paste_text",
    "_parse_recovery_key",
    "_pointer",
    "_setup_code",
    "_today_line",
    "_tty",
    "_upgrade",
    "_vault",
    "_write_config",
    "app",
    "app_cmd",
    "backup",
    "disconnect",
    "doctor",
    "mount_plugins",
    "model_download",
    "replay",
    "today",
    "undo",
    "uninstall_steps",
]

app.command(
    "app",
    epilog=examples("keepfold app", "keepfold app --no-open", "keepfold app --safe"),
)(launch.app_cmd)
app.command("tui-data", hidden=True)(launch.tui_data_cmd)

app.command("shell", epilog=examples("keepfold shell", "keepfold shell --no-motion"))(
    launch.shell_cmd
)

app.command("demo", epilog=examples("keepfold demo", "keepfold demo --no-open"))(demo.demo_cmd)

for _name, _sub in (
    ("log", log.log_app),
    ("lessons", lessons.lessons_app),
    ("concept", catalog.concept_app),
    ("catalog", catalog.catalog_app),
    ("session", session.session_app),
    ("model", model.model_app),
    ("eval", evaluate.eval_app),
    ("topics", topics.topics_app),
    ("sheet", sheet.sheet_app),
    ("study", study.study_app),
    ("index", catalog.index_app),
    ("sample", scaffold.sample_app),
    ("chats", chats.chats_app),
    ("watch", imports.watch_app),
    ("voice", about_you.voice_app),
    ("backup", backups.backup_app),
    ("vault", privacy.vault_app),
    ("exclude", privacy.exclude_app),
    ("guard", privacy.guard_app),
    ("chat", evaluate.chat_app),
    ("night", night.night_app),
    ("routines", routines.routines_app),
    ("rules", rules.rules_app),
    ("harvest", chats.harvest_app),
    ("sync", exchange.sync_app),
    ("devices", devices.devices_app),
    ("bot", bot.bot_app),
    ("export", exchange.export_app),
    ("browse", browse.browse_app),
    ("llm", llm.llm_app),
    ("toolkit", toolkit.toolkit_app),
    ("trust", trust.trust_app),
    ("verify", verify.verify_app),
    ("remote", remote.remote_app),
):
    app.add_typer(_sub, name=_name)


app.add_typer(pocket.pocket_app, name="pocket")

# Names other code reads as `keepfold.cli.X` that live in modules the commands load on use, so
# `import keepfold.cli` stays cheap (keepfold.cli.vault_layout imports keepfold.vault).
_LAZY = dict.fromkeys(
    (
        "CHAT_ARCHIVE_IGNORE",
        "COLOR_GROUPS",
        "FORMAT_KEEP",
        "GITIGNORE",
        "ME_PAGES",
        "PRIVATE_BROWSE_IGNORE",
        "SECTIONS",
        "TMP_IGNORE",
        "WORKSPACE_IGNORE",
    ),
    "keepfold.cli.vault_layout",
)


def __getattr__(name: str):
    if name == "RELEASES":
        return connect.releases_url()
    if module := _LAZY.get(name):
        return getattr(importlib.import_module(module), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class _Package(types.ModuleType):
    """`cli._depth` reads and writes `common._depth`, the counter `_errors` keeps: page_history
    raises it so the commands it reruns do not commit on their own."""

    @property
    def _depth(self) -> int:
        return common._depth

    @_depth.setter
    def _depth(self, value: int) -> None:
        common._depth = value


sys.modules[__name__].__class__ = _Package
