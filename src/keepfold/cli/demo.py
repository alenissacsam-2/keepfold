"""`keepfold demo`: the app on a made-up vault that lives in a temp folder and is deleted on exit.

The whole process gets a fresh home folder inside that temp folder, so the app's own settings
(`~/.keepfold`) are written there too: the learner's config, vault and app settings are never read
or changed. Nothing is fetched and no model is used."""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Annotated

import typer


@contextlib.contextmanager
def own_home(home: Path) -> Iterator[None]:
    """Point every way of finding the home folder at `home`, then put them back."""
    names = ("HOME", "USERPROFILE", "KEEPFOLD_VAULT")
    saved = {n: os.environ.get(n) for n in names}
    os.environ["HOME"] = os.environ["USERPROFILE"] = str(home)
    os.environ.pop("KEEPFOLD_VAULT", None)
    try:
        yield
    finally:
        for n, v in saved.items():
            if v is None:
                os.environ.pop(n, None)
            else:
                os.environ[n] = v


def make_vault(base: Path) -> Path:
    """A made-up vault in `base`/vault. Call inside `own_home`: `init` points the home's
    config at it."""
    from keepfold import demo_vault
    from keepfold.cli.scaffold import init_vault
    from keepfold.vault import Vault

    config = base / "home" / ".keepfold"
    config.mkdir(parents=True)
    (config / "config.yaml").write_bytes(b"git:\n  enabled: false\n")  # no git in a throwaway
    root = base / "vault"
    init_vault(root, layout="legacy")
    demo_vault.build(Vault(root))
    return root


def demo_cmd(
    no_open: Annotated[bool, typer.Option("--no-open", help="Print the link only.")] = False,
    port: Annotated[
        int, typer.Option(help="Port on 127.0.0.1 (0: 47615 if free, else any free one).")
    ] = 0,
) -> None:
    """Try the app on a made-up learner's vault.

    The vault lives in a temporary folder and is deleted when you stop it. Your own vault and
    settings are not read or changed."""
    from keepfold.app import server

    with tempfile.TemporaryDirectory(prefix="keepfold-demo-", ignore_cleanup_errors=True) as tmp:
        base = Path(tmp)
        with own_home(base / "home"):
            root = make_vault(base)
            typer.echo("A made-up learner's vault, deleted when this stops. Yours is not touched.")
            server.run(root, open_browser=not no_open, port=port, echo=typer.echo)
