"""The keepfold shell. PLACEHOLDER: replaced by T4 (intro, fold, home).

Until then bare `keepfold` prints today's help, exactly as `keepfold --help` does.
"""

from __future__ import annotations


def main(force: bool = False, no_motion: bool = False) -> int:
    """Run the shell and return its exit code. `force` ignores the config off-switch and
    `no_motion` cuts the animation; the placeholder honours neither."""
    from keepfold.cli import app

    app(["--help"])  # prints the help and exits 0 (click's SystemExit)
    return 0
