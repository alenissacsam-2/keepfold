"""the user docs name only commands, options and files that exist. Read from the code: the
typer command tree (no subprocess), every `keepfold <command>` phrase in an inline code span or a
fenced code line, the `--flags` written after that phrase in the same span, and every relative
`.md` link with its `#anchor` (GitHub's heading slug). `keepfold business` is argparse: skipped."""

import re
from pathlib import Path

import typer.main

from keepfold.cli import app

ROOT = Path(__file__).resolve().parent.parent
DOCS = [
    ROOT / p
    for p in (
        "docs/GUIDE.md",
        "docs/INSTALL.md",
        "docs/AGENT-INSTALL.md",
        "docs/INSTALL-ZH.md",
        "README.md",
        "docs/PRIVACY.md",
        "docs/TEAM.md",
        "docs/REMOTE.md",
    )
    if (ROOT / p).is_file()
]
HOOKS = {"prime-hook", "taint"}  # hook entry points, handled before the CLI loads (entry.main)
SKIP = {"business"}  # argparse, not typer
SPAN = re.compile(r"`([^`\n]+)`")
PHRASE = re.compile(r"(?<![\w./-])keepfold((?:[ \t]+[a-z][a-z-]*)*)")
WORD = re.compile(r"[a-z][a-z-]*")
FLAG = re.compile(r"(?<![\w-])--[a-z][a-z-]*")
LINK = re.compile(r"\[[^\]\n]*\]\(([^)\s]+)\)")
HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t#]*$")


def _is_group(cmd) -> bool:
    """Typer groups carry `commands` (their TyperGroup class is not a click.Group subclass here)."""
    return hasattr(cmd, "commands")


def _fenced(text: str):
    """(line, in_fence) for each line; fence markers themselves are not yielded."""
    fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fence = not fence
            continue
        yield line, fence


def _spans(text: str) -> list[str]:
    """Each inline code span, and each line inside a fence (a fence line is one span)."""
    return [
        span for line, fence in _fenced(text) for span in ([line] if fence else SPAN.findall(line))
    ]


def _phrase_errors(name: str, text: str, cli) -> tuple[int, list[str]]:
    count, errs = 0, []
    opts_root = {o for p in cli.params for o in getattr(p, "opts", [])}
    for span in _spans(text):
        for m in PHRASE.finditer(span):
            words = m.group(1).split()
            if not words or words[0] in SKIP:
                continue
            count += 1
            where = f"{name}: `{span.strip()[:70]}`"
            if words[0] in HOOKS:
                continue
            if words[0] not in cli.commands:
                errs.append(f"{where}: no command `keepfold {words[0]}`")
                continue
            path = [cli, cli.commands[words[0]]]
            i = 1
            while _is_group(path[-1]) and i < len(words) and words[i] in path[-1].commands:
                path.append(path[-1].commands[words[i]])
                i += 1
            cmd = path[-1]
            if _is_group(cmd) and i < len(words) and WORD.fullmatch(words[i]):
                errs.append(f"{where}: no subcommand `keepfold {' '.join(words[: i + 1])}`")
                continue
            opts = (
                {"--help"}
                | opts_root
                | {o for c in path for p in c.params for o in getattr(p, "opts", [])}
            )
            tail = span[m.end() :].split("keepfold")[0]  # this phrase's own flags only
            errs += [
                f"{where}: no option `{flag}` on `keepfold {' '.join(words[:i])}`"
                for flag in FLAG.findall(tail)
                if flag not in opts
            ]
    return count, errs


def _slugs(text: str) -> set[str]:
    """GitHub's heading anchors: lowercase, punctuation dropped (keeps - and _), spaces to -,
    and a repeated heading gets -1, -2 ..."""
    seen: dict[str, int] = {}
    out: set[str] = set()
    for line, fence in _fenced(text):
        m = None if fence else HEADING.match(line)
        if m:
            base = re.sub(r"[^\w\- ]", "", m.group(1).strip().lower()).replace(" ", "-")
            n = seen.get(base, 0)
            seen[base] = n + 1
            out.add(base if n == 0 else f"{base}-{n}")
    return out


def _link_errors(doc: Path, text: str) -> tuple[int, list[str]]:
    count, errs = 0, []
    for target in LINK.findall(text):
        if "://" in target or target.startswith("mailto:"):
            continue  # a web link: not a file in this repo
        file_part, _, anchor = target.partition("#")
        if file_part and not file_part.endswith(".md"):
            continue  # a web link, a code file, or a directory: not a doc link
        count += 1
        dest = (doc.parent / file_part).resolve() if file_part else doc
        if not dest.is_file():
            errs.append(f"{doc.relative_to(ROOT)}: link `{target}` has no file")
        elif anchor and anchor not in _slugs(dest.read_text(encoding="utf-8")):
            errs.append(f"{doc.relative_to(ROOT)}: link `{target}` has no heading #{anchor}")
    return count, errs


def test_doc_phrases_flags_and_links_exist():
    cli = typer.main.get_command(app)
    assert cli is not None and len(DOCS) >= 4, "the user docs moved; update DOCS"
    phrases = links = 0
    errs: list[str] = []
    for doc in DOCS:
        text = doc.read_text(encoding="utf-8")
        n, e = _phrase_errors(str(doc.relative_to(ROOT)), text, cli)
        phrases += n
        errs += e
        k, e = _link_errors(doc, text)
        links += k
        errs += e
    assert phrases > 20, "too few command phrases found: the scan is broken"
    assert links > 10, "too few .md links found: the scan is broken"
    assert not errs, "\n".join(errs)
