"""Bump every version string: `uv run python scripts/bump100.py 1.0.0 [--root DIR] [--check]`.

Rewrites the machine-read places (manifests, lock, deploy files, plugin_version.txt, the README
film link) from the version now in pyproject.toml to the new one. It never touches CHANGELOG.md,
whats_new.json or the README "New in" block: those are prose the lead writes. From 1.0.0 up it
also sets the PyPI classifier to Production/Stable and drops the README "in beta" opening.
Running it again
with the same version changes nothing. `--check` writes nothing; exit 1 if any file would change.
"""

import argparse
import re
import sys
import tomllib
from pathlib import Path

STABLE_CLASSIFIER = "Development Status :: 5 - Production/Stable"
JSON_VER = r'"version": "'
# (file, regex for the text before the version, regex for the text after it)
SITES = [
    ("pyproject.toml", r'^version = "', r'"'),
    ("sdk/python/pyproject.toml", r'^version = "', r'"'),
    ("ee/keepfold_business/pyproject.toml", r'^version = "', r'"'),
    ("ee/keepfold_business/pyproject.toml", r'"keepfold==', r'"'),
    ("ee/keepfold_business/src/keepfold_business/__init__.py", r'__version__ = "', r'"'),
    ("server.json", JSON_VER, r'"'),
    ("plugin/.claude-plugin/plugin.json", JSON_VER, r'"'),
    (".claude-plugin/marketplace.json", JSON_VER, r'"'),
    ("sdk/typescript/package.json", JSON_VER, r'"'),
    ("src/keepfold/assets/plugin_version.txt", r"^", r"\s*$"),
    ("deploy/docker/Dockerfile", r"keepfold-business:", r" "),
    ("deploy/helm/keepfold-business/Chart.yaml", r'appVersion: "', r'"'),
    ("deploy/helm/keepfold-business/values.yaml", r'tag: "', r'"'),
    ("README.md", r"/releases/download/v", r"/"),
    ("uv.lock", r'name = "keepfold(?:-business)?"\r?\nversion = "', r'"'),
]
BETA_OPENING = (
    "Keepfold is in beta until 1.0: its maker uses it every day, but expect rough edges, "
    "and please [open an issue]"
)
STABLE_OPENING = "Keepfold's maker uses it every day. Please [open an issue]"
# (file, wording before 1.0, wording from 1.0 up): the owner dropped the Beta labels at 1.0
STABLE_FLIPS = [
    ("pyproject.toml", "Development Status :: 4 - Beta", STABLE_CLASSIFIER),
    ("README.md", BETA_OPENING, STABLE_OPENING),
]
VERSION = re.compile(r"\d+\.\d+\.\d+(?:[-.][0-9A-Za-z.]+)?")


def site_regex(before, after, version):
    return re.compile(rf"(?m)({before})({re.escape(version)})({after})")


def flip_stable_labels(root, check):
    """From 1.0 up: swap the Beta classifier and README opening. Stop if the old wording is gone."""
    changed = []
    for rel, beta, stable in STABLE_FLIPS:
        path = root / rel
        text = path.read_bytes().decode("utf-8")
        if beta in text:
            changed.append(rel)
            if not check:
                path.write_bytes(text.replace(beta, stable).encode("utf-8"))
        elif stable not in text:
            raise SystemExit(f"{rel}: has neither the beta wording nor the 1.0 wording: {beta!r}")
    return changed


def bump(root, new, check=False):
    """Return the files that changed (or would). Raises if a site has neither old nor new."""
    old = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    changed = []
    for rel, before, after in SITES:
        path = root / rel
        text = path.read_bytes().decode("utf-8")
        # a lock file holds many packages: only the keepfold ones are matched, one or two hits
        out, n = site_regex(before, after, old).subn(rf"\g<1>{new}\g<3>", text)
        if n == 0 and not site_regex(before, after, new).search(text):
            raise SystemExit(f"{rel}: carries neither {old} nor {new}")
        if out != text:
            changed.append(rel)
            if not check:
                path.write_bytes(out.encode("utf-8"))
    if int(new.split(".")[0]) >= 1:
        changed += flip_stable_labels(root, check)
    return sorted(set(changed))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("version")
    ap.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    ap.add_argument("--check", action="store_true", help="write nothing; exit 1 if a file differs")
    args = ap.parse_args(argv)
    if not VERSION.fullmatch(args.version):
        raise SystemExit(f"not a version: {args.version}")
    changed = bump(args.root, args.version, args.check)
    verb = "would change" if args.check else "changed"
    print(f"{verb} {len(changed)} files" + "".join(f"\n  {c}" for c in changed))
    print("by hand: CHANGELOG.md, src/keepfold/assets/whats_new.json, README 'New in' block")
    return 1 if args.check and changed else 0


if __name__ == "__main__":
    sys.exit(main())
