"""Release gate: which mechanical checks pass before the single 1.0 publish.

Run: uv run python scripts/release_gate.py [--json] [--ci]
Changes nothing (no bump, tag or upload). --ci also asks GitHub (gh) about the Full suite run.
Exit 0 unless a line says FAIL; WAIT means "not yet" and does not fail the gate.
"""

import argparse
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = "1.0.0"
PASS, FAIL, WAIT = "PASS", "FAIL", "WAIT"


def _json(root, rel, *keys):
    node = json.loads((root / rel).read_text(encoding="utf-8"))
    for k in keys:
        node = node[k]
    return node


def _toml(root, rel):
    return tomllib.loads((root / rel).read_text(encoding="utf-8"))["project"]["version"]


# (file, how to read the version out of it)
VERSION_PLACES = [
    ("pyproject.toml", lambda r: _toml(r, "pyproject.toml")),
    ("server.json", lambda r: _json(r, "server.json", "version")),
    ("server.json (package)", lambda r: _json(r, "server.json", "packages", 0, "version")),
    (
        ".claude-plugin/marketplace.json",
        lambda r: _json(r, ".claude-plugin/marketplace.json", "plugins", 0, "version"),
    ),
    (
        "plugin/.claude-plugin/plugin.json",
        lambda r: _json(r, "plugin/.claude-plugin/plugin.json", "version"),
    ),
    ("sdk/python/pyproject.toml", lambda r: _toml(r, "sdk/python/pyproject.toml")),
    ("sdk/typescript/package.json", lambda r: _json(r, "sdk/typescript/package.json", "version")),
]


def run(cmd, cwd):
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=300)


def check_version(root):
    found = {}
    for name, read in VERSION_PLACES:
        try:
            found[name] = read(root)
        except Exception as e:  # missing file or key: say which
            return (
                FAIL,
                "version",
                f"Could not read the version from {name} ({type(e).__name__}).",
                None,
            )
    if len(set(found.values())) > 1:
        bad = "; ".join(f"{n} says {v}" for n, v in found.items())
        return FAIL, "version", f"The files disagree about the version: {bad}.", None
    v = next(iter(found.values()))
    if v != TARGET:
        return WAIT, "version", f"Every file says {v}; the 1.0 release needs {TARGET}.", v
    return PASS, "version", f"Every file says {v}.", v


def check_changelog(root, version):
    path = root / "CHANGELOG.md"
    if not path.is_file():
        return FAIL, "changelog", "There is no CHANGELOG.md."
    # a heading that runs on (1.0.0-rc.1) is another release, not this one
    pat = re.compile(rf"^#+\s*\[?v?{re.escape(version)}(?![\w.-])", re.MULTILINE)
    if not pat.search(path.read_text(encoding="utf-8")):
        return FAIL, "changelog", f"CHANGELOG.md has no section for {version}."
    return PASS, "changelog", f"CHANGELOG.md has a section for {version}."


STABLE = "Development Status :: 5 - Production/Stable"
USER_DOCS = ("README.md", "docs/GUIDE.md", "docs/INSTALL.md")
BETA = re.compile(r"\bbeta\b", re.IGNORECASE)


def check_classifier(root, version):
    if version != TARGET:
        return WAIT, "classifier", f"Every file says {version}; the 1.0 release sets {STABLE!r}."
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    line = next(
        (c for c in project.get("classifiers", []) if c.startswith("Development Status ::")),
        "no Development Status classifier",
    )
    if line != STABLE:
        return FAIL, "classifier", f"pyproject.toml says {line!r}; 1.0.0 needs {STABLE!r}."
    return PASS, "classifier", f"pyproject.toml says {STABLE!r}."


def check_docs(root, version):
    if version != TARGET:
        return WAIT, "docs", f"Every file says {version}; the user docs are checked at 1.0.0."
    missing = [d for d in USER_DOCS if not (root / d).is_file()]
    if missing:
        return FAIL, "docs", f"Missing user docs: {', '.join(missing)}."
    stale = [d for d in USER_DOCS if BETA.search((root / d).read_text(encoding="utf-8"))]
    if stale:
        return FAIL, "docs", f"{', '.join(stale)} still say beta. Fix the wording for 1.0.0."
    return PASS, "docs", f"{', '.join(USER_DOCS)} exist and say no beta."


def check_lock(root):
    r = run(["uv", "lock", "--check"], root)
    if r.returncode:
        return FAIL, "lockfile", "uv.lock is out of date. Run uv lock and commit it."
    return PASS, "lockfile", "uv.lock is current."


def check_web(root):
    npm = shutil.which("npm")
    if not npm or not shutil.which("node"):
        return WAIT, "web build", "Node is not installed, so the web build was not checked."
    if not (root / "web" / "node_modules").is_dir():
        return WAIT, "web build", "Run npm ci in web/ first, so the web build can be checked."
    r = run([npm, "run", "check"], root / "web")
    if r.returncode:
        return (
            FAIL,
            "web build",
            "The committed web build is stale. Run npm run build in web/ and commit.",
        )
    return PASS, "web build", "The committed web build is current."


def check_skills(root):
    spec = importlib.util.spec_from_file_location(
        "build_skills", root / "scripts" / "build_skills.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp)
        mod.build(root / "skills" / "keepfold" / "SKILL.md", out)
        fresh = out / "plugin" / "skills" / "keepfold"
        have = root / "plugin" / "skills" / "keepfold"

        def names(d):
            return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())

        bad = [
            n
            for n in names(fresh)
            if not (have / n).is_file() or (have / n).read_bytes() != (fresh / n).read_bytes()
        ]
        extra = [n for n in names(have) if n not in names(fresh)]
    if bad or extra:
        return (
            FAIL,
            "skills",
            "The plugin skill copy differs from skills/keepfold/ ("
            + ", ".join(bad + extra)
            + "). Run scripts/build_skills.py.",
        )
    return PASS, "skills", "The plugin skill copy matches skills/keepfold/."


def check_ci(root):
    head = run(["git", "rev-parse", "HEAD"], root).stdout.strip()
    r = run(
        [
            "gh",
            "run",
            "list",
            "--workflow",
            "Full suite",
            "--branch",
            "main",
            "--limit",
            "20",
            "--json",
            "headSha,conclusion,url",
        ],
        root,
    )
    if r.returncode:
        return (
            WAIT,
            "full suite",
            "Could not ask GitHub (is gh signed in?), so the Full suite run was not checked.",
        )
    runs = [x for x in json.loads(r.stdout or "[]") if x.get("headSha") == head]
    if not runs:
        return (
            WAIT,
            "full suite",
            f"No Full suite run on {head[:8]} yet. Start one from the Actions tab.",
        )
    if runs[0].get("conclusion") != "success":
        return (
            WAIT,
            "full suite",
            f"The Full suite run on {head[:8]} is not green: {runs[0].get('url')}",
        )
    return (
        PASS,
        "full suite",
        f"The Full suite run on {head[:8]} is green on all three systems: {runs[0].get('url')}",
    )


def needs_a_person(root):
    sign = root / "CODE_SIGNING.md"
    state = (
        "not signed yet"
        if sign.is_file() and "not signed yet" in sign.read_text(encoding="utf-8")
        else "check CODE_SIGNING.md"
    )
    return [
        "Run the full local suite and then `-m perf`; both must be green on the release commit.",
        "The owner says yes to publish.",
        f"Code signing: {state} (see CODE_SIGNING.md).",
    ]


def gate(root, ci=False):
    results = []
    status, name, msg, version = check_version(root)
    results.append((status, name, msg))
    if version:
        # the changelog must hold the TARGET section; before the bump it is only "not yet"
        status, name, msg = check_changelog(root, TARGET)
        if status == FAIL and version != TARGET:
            status = WAIT
        results.append((status, name, msg))
        results.append(check_classifier(root, version))
        results.append(check_docs(root, version))
    for fn in (check_lock, check_web, check_skills) + ((check_ci,) if ci else ()):
        results.append(fn(root))
    return results


def main(argv=None, root=ROOT):
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(
        prog="release_gate.py",
        description=(
            "Check the mechanical 1.0 release gate: version agreement, changelog, "
            "classifier, user docs, uv.lock, the web build and the plugin skill copy. "
            "Changes nothing. Exit 0 unless a line says FAIL; WAIT means not yet."
        ),
    )
    parser.add_argument("--json", action="store_true", help="print the result as JSON")
    parser.add_argument(
        "--ci", action="store_true", help="also ask GitHub (gh) for the Full suite run on main"
    )
    parser.parse_known_args(argv)  # unknown args are ignored, as before
    results = gate(root, ci="--ci" in argv)
    todo = needs_a_person(root)
    ok = all(s != FAIL for s, _, _ in results)
    if "--json" in argv:
        print(
            json.dumps(
                {
                    "ok": ok,
                    "checks": [{"status": s, "name": n, "message": m} for s, n, m in results],
                    "needs_a_person": todo,
                },
                indent=2,
            )
        )
    else:
        for s, n, m in results:
            print(f"{s}  {n}: {m}")
        print("\nStill needs a person:")
        for t in todo:
            print(f"  - {t}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
