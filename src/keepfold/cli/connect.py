"""`keepfold setup` and the commands that connect Keepfold to AI apps.

Setup is a list of steps (preflight, vault, sample, model, Claude Code plugin, Claude desktop,
doctor), each safe to rerun. `disconnect` takes Keepfold out of every AI app again; it is also
the first step of `uninstall`. Config files of other apps change only through `keepfold.clients`
and `keepfold.ai_apps`, with a backup beside each file.
"""

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer

from keepfold import clients, i18n, taint
from keepfold.cli import common
from keepfold.cli.common import cli_command, config_path, open_vault
from keepfold.cli.health import doctor
from keepfold.cli.launch import app_cmd
from keepfold.cli.model import model_download
from keepfold.cli.root import app, examples
from keepfold.cli.scaffold import init_vault, install_folder, print_init_report


def releases_url() -> str:
    from keepfold import ai_apps

    return f"https://github.com/{ai_apps.REPO}/releases"


FIRST_PROMPTS = ("what do you know about me?", "/keepfold", "remember that I prefer short answers")


PRIVACY = (
    "Privacy: the vault stays in a folder on this disk; Keepfold has no account or "
    "telemetry. It downloads the search model, Ollama or a local model only when you ask. "
    "While the app runs it checks GitHub for a new version (turn this off under Status → "
    "Updates). Its server listens on 127.0.0.1 only. Tool results go to the AI model you "
    "chat with. See docs/PRIVACY.md."
)


NO_MARKETPLACE = (
    "Claude Code plugin: no Keepfold source checkout found and no published repo "
    "yet. Clone the Keepfold repo, then in Claude Code type `/plugin marketplace add "
    "<the clone's folder>` and `/plugin install keepfold@keepfold`, and restart it."
)


def default_vault_folder() -> Path:
    return taint._vault_root() or Path.home() / "Keepfold"


@dataclass
class _SetupPlan:
    """What `keepfold setup` decided to do, before it changes anything."""

    root: Path
    new: bool  # the vault folder has no .keepfold/ yet
    sample: bool
    model: bool
    no_code: bool
    no_desktop: bool
    entry: dict  # the mcpServers entry for the Claude desktop config
    configs: list[Path]  # the Claude desktop config files that exist


def _make_ask(yes: bool):
    """The setup's yes/no question: --yes takes every default."""

    def ask(question: str) -> bool:
        return yes or common.ask(question, default=True)

    return ask


def _preflight() -> None:
    """Python must work (else exit 1); a missing git or PATH entry is a warning."""
    from keepfold import doctor as doctor_mod
    from keepfold import session as session_mod

    status, name, detail, fix = doctor_mod.check_python()
    typer.echo(f"{status:<4}  {name}: {detail}")
    if status == "FAIL":
        typer.echo(f"      fix: {fix}")
        raise typer.Exit(1)
    if session_mod.git_exe() is None and session_mod.git_choice()[0]:
        typer.echo(
            i18n.t(
                "WARN  git not found: the vault gets no history or push block until you "
                "install git and rerun `keepfold setup`."
            )
        )
    if shutil.which("keepfold") is None:
        typer.echo(
            i18n.t(
                "WARN  `keepfold` is not on PATH: run `uv tool update-shell`, then open a new "
                "terminal. Claude Code's plugin needs it on PATH."
            )
        )


def _choose_vault_folder(vault: Path | None, yes: bool) -> Path:
    """The vault folder: --vault, else the default or the typed answer. Raise when it is a file
    or inside the install folder; warn when a sync service holds it."""
    from keepfold import doctor as doctor_mod
    from keepfold.vault import VaultError

    if vault is None:
        vault = (
            default_vault_folder()
            if yes
            else Path(
                common.prompt(  # Explorer's "Copy as path" quotes
                    "Vault folder",
                    flag="--vault (or --yes)",
                    default=str(default_vault_folder()),
                )
                .strip()
                .strip("\"'")
            )
        )
    root = vault.expanduser().resolve()
    if root.exists() and not root.is_dir():
        raise VaultError("invalid_argument", f"{root} is a file; pick a folder.")
    if inst := install_folder(root):  # before the sample pages land there
        raise VaultError(
            "invalid_argument",
            f"{root} is inside the folder Keepfold is installed "
            f"in ({inst}); pick another folder for your notes.",
        )
    sync = doctor_mod.check_onedrive(root)
    if sync[0] != "PASS":
        typer.echo(f"WARN  {sync[2]}: {sync[3]}")
    return root


def _confirm_adopting(root: Path, new: bool, ask) -> None:
    """A folder that has files but no vault yet needs a yes; a no exits 1."""
    if not (new and root.is_dir() and any(root.iterdir())):
        return
    if not ask(
        f"{root} has files but is no Keepfold vault yet. Use it? Keepfold adds folders and "
        "never changes your notes."
    ):
        typer.echo(i18n.t("Nothing changed. Run `keepfold setup` again and pick another folder."))
        raise typer.Exit(1)


def _plan_setup(
    root: Path,
    new: bool,
    ask,
    *,
    sample: bool | None,
    no_model: bool,
    no_code: bool,
    no_desktop: bool,
) -> _SetupPlan:
    """Ask the setup's questions (sample vault, model download) and look up the Claude desktop
    config files."""
    from keepfold import clients

    if sample is None:
        sample = new and ask(
            "Add a small sample vault (a made-up person, Sam) to try things? "
            "`keepfold sample remove` clears it."
        )
    model = not no_model and ask(
        "Download the search model now? About 150 MB, once, from "
        "huggingface.co; without it recall uses keywords only."
    )
    configs = [] if no_desktop else clients.setup_targets(clients.claude_desktop_config_paths())
    return _SetupPlan(
        root=root,
        new=new,
        sample=sample,
        model=model,
        no_code=no_code,
        no_desktop=no_desktop,
        entry=clients.server_entry(clients.mcp_command(), root),
        configs=configs,
    )


def _print_plan(plan: _SetupPlan) -> None:
    """`setup --dry-run`: one line per step it would take."""
    from keepfold import ai_apps

    typer.echo(
        f"plan     vault {plan.root} ({'new' if plan.new else 'exists'}): missing folders, "
        f"me/ pages, .gitignore, git repo, pre-push hook; pointer {config_path()}"
    )
    if plan.sample:
        from keepfold import sample as sample_mod

        missing = [r for r in sample_mod.files() if not (plan.root / r).exists()]
        typer.echo(
            f"plan     sample: {len(missing)} of {len(sample_mod.files())} pages "
            f"missing, {len(sample_mod.SEED)} sample events"
        )
    typer.echo(
        f"plan     model: download (about 150 MB) into {Path.home() / '.keepfold' / 'models'}"
        if plan.model
        else "skip     model"
    )
    src = ai_apps.marketplace()
    typer.echo(
        "skip     Claude Code plugin"
        if plan.no_code
        else f"plan     Claude Code: claude plugin marketplace add {src}; "
        "claude plugin install keepfold@keepfold"
        if src
        else f"plan     {NO_MARKETPLACE}"
    )
    _print_desktop_plan(plan)
    typer.echo("plan     run the doctor checks")
    typer.echo(i18n.t("dry run: nothing written"))


def _print_desktop_plan(plan: _SetupPlan) -> None:
    for p in plan.configs:
        try:
            typer.echo(
                f"plan     Claude desktop {p}: {_desktop_change(p, plan.entry, dry_run=True)}"
            )
        except ValueError as e:
            typer.echo(f"warning  {e}")
    if not plan.no_desktop and not plan.configs:
        typer.echo("plan     Claude desktop: no config folder found; print the entry")
    typer.echo(
        "skip     Claude desktop"
        if plan.no_desktop
        else f"         entry: {json.dumps({'keepfold': plan.entry})}"
    )


def _create_vault(plan: _SetupPlan) -> None:
    """The sample pages first, so Sam's me/ pages take the place of the empty templates; then
    the vault itself."""
    from keepfold import sample as sample_mod
    from keepfold.vault import Vault

    did, skipped = [], []
    if plan.sample:
        plan.root.mkdir(parents=True, exist_ok=True)
        d, s = sample_mod.seed(Vault(plan.root))
        did, skipped = [f"sample {x}" for x in d], [f"sample {x}" for x in s]
    d, s, warned = init_vault(plan.root, default=True)  # the wizard's vault choice is explicit
    if plan.new and not plan.sample and sample_mod.seed_welcome(Vault(plan.root)):
        d.append("note welcome-to-keepfold")
    print_init_report(did + d, skipped + s, warned)


def _download_model_step(plan: _SetupPlan) -> None:
    if not plan.model:
        typer.echo("skipped  model (run `keepfold model download` later)")
        return
    try:
        model_download(vault=plan.root)
    except Exception as e:  # noqa: BLE001  (offline, disk, Hugging Face down)
        typer.echo(
            f"warning  model download failed ({e}); recall uses keyword search "
            "until `keepfold model download` works."
        )


def _claude_code_step(plan: _SetupPlan, ask) -> None:
    from keepfold import doctor as doctor_mod

    if plan.no_code:
        typer.echo("skipped  Claude Code plugin")
    elif doctor_mod.plugin_enabled():
        typer.echo("skipped  Claude Code plugin (enabled)")
    else:
        _setup_code(ask)


def _verify_and_finish(root: Path, yes: bool) -> None:
    """Run the doctor, say what to try first and offer to open the app; exit 1 when a check
    FAILed, once the rest has been said."""
    from keepfold import fde

    if not (disk := fde.cached(root)).on:  # a warning, never a stop
        word = "off" if disk.state == "off" else "not known"
        typer.echo(f"\nwarning  Disk encryption is {word}. {fde.warning()}")
    typer.echo("\nChecks:")
    failed = False
    try:
        doctor(vault=root)
    except typer.Exit:
        failed = True
        typer.echo(i18n.t("Fix the FAIL lines above, then rerun `keepfold setup`."))
    typer.echo("\nTry these in Claude: " + " | ".join(f'"{p}"' for p in FIRST_PROMPTS))
    typer.echo(PRIVACY)
    # a script that finished the setup has no one to ask: the app stays closed
    if (
        not yes
        and common.is_terminal()
        and common.ask(
            "Open the Keepfold app for other AI apps, a local model and browsing?", default=True
        )
    ):
        app_cmd(vault=root)
    if failed:
        raise typer.Exit(1)


SetupVault = Annotated[
    Path | None,
    typer.Option("--vault", help="Vault folder; asked when missing (default ~/Keepfold)."),
]

SetupYes = Annotated[bool, typer.Option("--yes", "-y", help="Take every default; ask nothing.")]

SetupNoDesktop = Annotated[
    bool, typer.Option("--no-desktop", help="Leave the Claude desktop config alone.")
]

SetupNoCode = Annotated[bool, typer.Option("--no-code", help="Skip the Claude Code plugin.")]

SetupSample = Annotated[
    bool | None,
    typer.Option(
        "--sample/--no-sample", help="Add the sample vault (default: yes for a new vault)."
    ),
]

SetupDryRun = Annotated[bool, typer.Option("--dry-run", help="Print the plan; change nothing.")]

SetupPrintMcpConfig = Annotated[
    bool,
    typer.Option(
        "--print-mcp-config",
        help="Print only an mcpServers JSON snippet that runs `keepfold mcp "
        "--vault` (Cursor, Gemini CLI); change nothing.",
    ),
]
SetupSsh = Annotated[
    str | None,
    typer.Option(
        "--ssh",
        metavar="USER@HOST[:VAULT]",
        help="With --print-mcp-config: the entry that runs Keepfold on that host over ssh "
        "(JSON and Codex TOML). Changes nothing.",
    ),
]
SetupRemoteKeepfold = Annotated[
    str,
    typer.Option("--remote-keepfold", help="With --ssh: the keepfold path on the host."),
]


@app.command(
    epilog=examples("keepfold setup", "keepfold setup --dry-run", "keepfold setup --yes --no-model")
)
@cli_command
def setup(
    *,
    vault: SetupVault = None,
    yes: SetupYes = False,
    no_model: Annotated[bool, typer.Option("--no-model", help="Skip the model download.")] = False,
    no_desktop: SetupNoDesktop = False,
    no_code: SetupNoCode = False,
    sample: SetupSample = None,
    dry_run: SetupDryRun = False,
    print_mcp_config: SetupPrintMcpConfig = False,
    ssh: SetupSsh = None,
    remote_keepfold: SetupRemoteKeepfold = clients.REMOTE_KEEPFOLD,
) -> None:
    """Set up Keepfold step by step; safe to rerun.

    The steps are the vault, the sample, the search model, Claude Code, Claude desktop and the
    checks."""
    if ssh is not None and not print_mcp_config:
        raise typer.BadParameter("needs --print-mcp-config", param_hint="--ssh")
    if print_mcp_config and ssh is not None:
        print_ssh_mcp_config(ssh, vault, remote_keepfold)
        return
    if print_mcp_config:
        print_mcp_config_snippet(
            vault or os.environ.get("KEEPFOLD_VAULT")
        )  # as VaultOpt resolves it
        return
    ask = _make_ask(yes)
    _preflight()
    root = _choose_vault_folder(vault, yes)
    new = not (root / ".keepfold").is_dir()
    _confirm_adopting(root, new, ask)
    plan = _plan_setup(
        root, new, ask, sample=sample, no_model=no_model, no_code=no_code, no_desktop=no_desktop
    )
    if dry_run:
        _print_plan(plan)
        return
    _create_vault(plan)
    _download_model_step(plan)
    _claude_code_step(plan, ask)
    if not no_desktop:
        _setup_desktop(plan.configs, plan.entry, ask)
    _verify_and_finish(root, yes)


def _setup_code(ask) -> None:
    from keepfold import ai_apps
    from keepfold import session as session_mod
    from keepfold._proc import NO_WINDOW

    src = ai_apps.marketplace()
    if src is None:
        typer.echo(NO_MARKETPLACE)
        return
    cmds = [["plugin", "marketplace", "add", src], ["plugin", "install", "keepfold@keepfold"]]
    claude = shutil.which("claude")
    if src == ai_apps.REPO and session_mod.git_exe() is None:  # Claude Code clones it with git
        from keepfold.app.wizard import GIT_PAGE

        typer.echo(
            "Claude Code needs Git to download the Keepfold plugin from GitHub. Install Git "
            f"from {GIT_PAGE}, open a new terminal, then run `keepfold setup` again."
        )
        return
    # runs `claude` itself only once a published repo is chosen; a checkout path is printed
    if claude and "<" not in ai_apps.REPO and ask("Install the Claude Code plugin with `claude`?"):
        for c in cmds:
            r = subprocess.run(
                [claude, *c],
                capture_output=True,
                text=True,
                creationflags=NO_WINDOW,
                stdin=subprocess.DEVNULL,
            )
            ok = r.returncode == 0
            typer.echo(
                f"{'ran     ' if ok else 'warning '} claude {' '.join(c)}"
                + ("" if ok else f": {(r.stderr or r.stdout).strip()[:200]}")
            )
        typer.echo(i18n.t("Restart Claude Code, then type /keepfold."))
        return
    typer.echo(i18n.t("In Claude Code, type these two commands, then restart it:"))
    for c in cmds:
        typer.echo(f"  /{' '.join(c)}")


def _desktop_change(p: Path, entry: dict, dry_run: bool = False) -> str:
    """Set mcpServers.keepfold in `p` through the app's writer (timestamped backups); returns
    "created", "updated" or "unchanged". ValueError leaves a file it cannot parse untouched."""
    from keepfold import ai_apps

    existed = p.is_file()
    if ai_apps.edit_json(p, "mcpServers", entry, dry_run=dry_run) == "none":
        return "unchanged"
    return "updated" if existed else "created"


def _setup_desktop(configs: list[Path], entry: dict, ask) -> None:
    from keepfold import ai_apps

    if not configs:
        typer.echo(
            i18n.t(
                "Claude desktop: no config folder found. Open Settings > Developer > Edit "
                'Config and add this under "mcpServers":'
            )
        )
        typer.echo(json.dumps({"keepfold": entry}, indent=2))
    for p in configs:
        if not ask(f"Add Keepfold to the Claude desktop config {p}?"):
            typer.echo(f"skipped  {p}")
            continue
        try:
            status = _desktop_change(p, entry)
        except ValueError as e:
            typer.echo(f'warning  {e} Or add this under "mcpServers" yourself:')
            typer.echo(json.dumps({"keepfold": entry}, indent=2))
            continue
        typer.echo(
            f"skipped  {p} (keepfold entry exists)"
            if status == "unchanged"
            else f"{status:<8} {p} (backup beside it: {p.name}.keepfold-<time>.bak)"
            if status == "updated"
            else f"created  {p}"
        )
    src = ai_apps.marketplace()
    checkout = ai_apps.CHECKOUT
    zip_from = (
        f"{checkout / 'dist'} (build it with `uv run python scripts/build_skills.py` in {checkout})"
        if src == str(checkout)
        else f"{releases_url()}/latest/download/keepfold-skill.zip"
    )
    typer.echo(
        "Fully quit Claude desktop (tray or menu bar > Quit) and open it again. For "
        f"/keepfold in Chat, upload keepfold-skill.zip from {zip_from} under Settings > "
        "Capabilities > Skills."
    )
    _paste_text(
        "Chat has no hooks, so Claude uses Keepfold in every chat only when its "
        "instructions say so. " + ai_apps.PASTE_DESKTOP
    )


def _paste_text(where: str) -> None:
    """Print packs.use_text() (the app's Copy instructions) with where to paste it."""
    from keepfold import packs

    typer.echo(f"\n{where} The text:\n")
    typer.echo(packs.use_text())


@app.command(hidden=True)  # the uninstaller's step; people use Connect AI apps in the app
def disconnect() -> None:
    """Remove Keepfold from every AI app it is connected to, as Connect AI apps does (backups
    beside each file). The Windows uninstaller runs it when asked."""
    from keepfold import ai_apps

    rows = ai_apps.apply_all({t.id: False for t in ai_apps.targets()}, None, typer.echo)
    for r in rows:
        typer.echo(
            f"{r['change']:<8} {r['label']}: {r.get('file') or ''} {r.get('detail') or ''}".rstrip()
        )
    if not rows:
        typer.echo(i18n.t("No AI app had Keepfold."))
    if any(r["change"] == "error" for r in rows):
        raise typer.Exit(1)


def print_mcp_config_snippet(vault: Path | None) -> None:
    """The mcpServers JSON snippet for clients `setup` does not write (Cursor, Gemini CLI)."""
    entry = clients.server_entry(clients.mcp_command(), open_vault(vault).root.resolve())
    typer.echo(json.dumps({"mcpServers": {"keepfold": entry}}, indent=2))


def print_ssh_mcp_config(spec: str, vault: Path | None, remote: str) -> None:
    """`--print-mcp-config --ssh USER@HOST[:VAULT]`: the ssh entry as JSON mcpServers, then as
    Codex TOML. Only prints; the remote vault is not opened here."""
    from keepfold.ai_apps.codex_hermes import codex_text

    host, colon, vault_part = spec.partition(":")
    if colon and vault is not None:
        raise typer.BadParameter(
            "give the remote vault once: in --ssh or --vault", param_hint="--ssh"
        )
    remote_vault = vault_part if colon else (vault.as_posix() if vault is not None else None)
    try:
        entry = clients.ssh_entry(host, remote_vault, remote)
    except ValueError as e:
        raise typer.BadParameter(str(e), param_hint="--ssh") from None
    typer.echo(json.dumps({"mcpServers": {"keepfold": entry}}, indent=2))
    typer.echo("")
    typer.echo("# Codex CLI: add this to ~/.codex/config.toml")
    typer.echo(codex_text("", entry).strip())
