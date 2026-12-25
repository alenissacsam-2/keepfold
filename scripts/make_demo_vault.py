"""Fill a throwaway vault with made-up study history for screenshots and demos.

Adds the packaged sample (Sam, a made-up learner) and then more made-up evidence through the
normal vault and event APIs: extra concepts and notes, two mistakes, graded answers with a
"how sure" level of 1-4, two upcoming assessments and a few lessons taught. Every event is
keyed `demo:<n>`, so running it again adds nothing. Dates are relative to today; everything
else is fixed. It refuses the configured vault and any vault with events of its own (not demo
or sample ones) unless --force; in a home with no vault yet, `keepfold init` makes the new
folder the configured one, so pass --force there only if that home is throwaway. For
imported chats, run `keepfold import` on the synthetic exports in tests/fixtures/exports
afterwards.

    uv run keepfold init <vault>
    uv run python scripts/make_demo_vault.py <vault>
"""

from __future__ import annotations

import argparse
from pathlib import Path

from keepfold.demo_vault import build, events, pages, refusal  # noqa: F401  (the tests use them)
from keepfold.vault import Vault


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("vault", type=Path, help="an existing throwaway vault (keepfold init)")
    ap.add_argument(
        "--force",
        action="store_true",
        help="write even into the configured vault or one with events of its own",
    )
    a = ap.parse_args(argv)
    if not a.force and (why := refusal(a.vault.resolve())):
        ap.error(
            f"{why}; refusing to add made-up history. Use a fresh `keepfold init` folder, "
            "or pass --force."
        )
    vault = Vault(a.vault.resolve())
    print(f"demo vault ready: {build(vault)} demo events in {vault.root}")


if __name__ == "__main__":
    main()
