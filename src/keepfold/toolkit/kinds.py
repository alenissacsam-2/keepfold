"""Task kinds: a small rule table over words, the fallback that needs no embedding model.

`KINDS` maps a kind of task (design, video, security ...) to word stems. `kinds_of` reads the
kinds a prompt or a question asks for; `tag` reads the kinds a skill serves from its name and
description (a hit in the name counts NAME_WEIGHT, each distinct stem in the description 1).
A kind the table does not know is not tagged: with a model installed the meaning match
(`keepfold.toolkit.match`) still finds those skills, without one they are found by words.

Most kinds name a field of work; MODIFIERS (review, test, build, plan, git, ops, docs) only
modify one, so they weigh half when a prompt names both ("security review" is about security
first); see `weights`. Pure functions; nothing here reads a file.
"""

from __future__ import annotations

import functools
import re

NAME_WEIGHT, MIN_TAG, MAX_TAGS = 3, 3, 4

# kind -> regex fragments; each is matched at a word start, so a stem ("animat") covers its
# forms; "\b" in a fragment ends a word (the short ones: ui, ux, ci, cro)
_TABLE = {
    "design": (
        r"design",
        r"ui\b",
        r"ux\b",
        r"interface",
        r"front\s?end",
        r"landing",
        r"layout",
        r"typograph",
        r"aesthetic",
        r"glass",
        r"brand",
        r"theme",
        r"styling",
        r"css",
        r"mock\s?up",
        r"wireframe",
        r"figma",
        r"tailwind",
        r"shadcn",
        r"magicui",
        r"colou?r",
        r"accessib",
        r"wcag",
        r"visual",
        r"component",
        r"palette",
    ),
    "motion": (
        r"motion",
        r"animat",
        r"easing",
        r"gsap",
        r"framer",
        r"lottie",
        r"keyframe",
        r"transition",
        r"parallax",
    ),
    "video": (
        r"video",
        r"ffmpeg",
        r"remotion",
        r"footage",
        r"subtitle",
        r"transcod",
        r"screen\s?record",
        r"mp4",
    ),
    "3d": (r"3\s?d\b", r"three\s?js", r"shader", r"webgl", r"glsl", r"mesh", r"blender", r"sculpt"),
    "slides": (r"slide", r"deck", r"presentation", r"pptx", r"powerpoint", r"keynote"),
    "docs": (
        r"docx",
        r"pdf",
        r"xlsx",
        r"spreadsheet",
        r"word\s+processing",
        r"google\s+(?:docs|sheets)",
    ),
    "write": (
        r"writ(?:e|ing|ten)",
        r"copywrit",
        r"prose",
        r"email",
        r"blog",
        r"(?:blog|linkedin|social|forum) posts?",
        r"article",
        r"essay",
        r"humaniz",
        r"proofread",
        r"rewrit",
        r"linkedin",
        r"newsletter",
        r"cover\s+letter",
        r"copy\s?edit",
    ),
    "marketing": (
        r"marketing",
        r"seo\b",
        r"advertis",
        r"ads\b",
        r"ad\s+copy",
        r"campaign",
        r"conversion",
        r"cro\b",
        r"funnel",
        r"social",
        r"linkedin",
        r"twitter",
        r"instagram",
        r"influencer",
        r"newsletter",
        r"copywrit",
        r"product launch",
        r"launch plan",
    ),
    "sales": (r"sales", r"prospect", r"outreach", r"lead\b", r"objection", r"negotiat", r"crm\b"),
    "security": (
        r"security",
        r"insecure",
        r"secure (?:code|app|api|server|login)",
        r"owasp",
        r"vulnerab",
        r"semgrep",
        r"codeql",
        r"exploit",
        r"threat",
        r"injection",
        r"cve",
        r"sast\b",
        r"penetration",
        r"malware",
        r"secrets?\b",
    ),
    "review": (r"review", r"critique", r"audit", r"pull\s+request"),
    "test": (r"test", r"pytest", r"e2e", r"jest", r"vitest", r"tdd\b", r"qa\b"),
    "build": (
        r"implement",
        r"build",
        r"coding",
        r"code\b",
        r"python",
        r"typescript",
        r"javascript",
        r"react",
        r"backend",
        r"programming",
        r"refactor",
        r"software",
        r"develop",
        r"api\b",
        r"app\b",
    ),
    "data": (
        r"data\b",
        r"dataset",
        r"chart",
        r"plot",
        r"visuali[sz]ation",
        r"dataviz",
        r"analytics",
        r"csv",
        r"dataframe",
        r"pandas",
        r"statistic",
        r"sql\b",
        r"dashboard",
    ),
    "research": (
        r"research",
        r"papers?\b",
        r"literature",
        r"scholar",
        r"citation",
        r"investigat",
        r"pubmed",
        r"arxiv",
    ),
    "study": (
        r"study",
        r"learn",
        r"teach",
        r"tutor",
        r"quiz",
        r"flashcard",
        r"lesson",
        r"student",
        r"course",
        r"exam\b",
        r"homework",
        r"mastery",
        r"physics",
        r"revision",
    ),
    "music": (r"music", r"song", r"melod", r"chord", r"midi", r"soundtrack", r"lyric", r"beat\b"),
    "voice": (r"voice", r"speech", r"tts\b", r"narrat", r"podcast", r"transcrib"),
    "image": (r"image", r"photo", r"illustrat", r"icon", r"logo", r"raster", r"picture", r"poster"),
    "ops": (r"deploy", r"docker", r"kubernetes", r"ci\b", r"github\s+actions", r"devops", r"infra"),
    "git": (r"git\b", r"github", r"commit", r"branch", r"changelog", r"merge"),
    "plan": (r"brainstorm", r"plan\b", r"plans\b", r"roadmap", r"architecture", r"strateg"),
    "ai": (r"mcp\b", r"agent", r"llm", r"prompt", r"anthropic", r"claude\s+api"),
}
# phrases where a kind's word means something else: "motion to dismiss", "3D printing", a glass of
# water. A kind whose veto matches a prompt is not asked for (the words may still tag a skill).
_VETO = {
    "design": r"glass(?:es)? of\b|wine glass|drinking glass|glass (?:door|window|bottle)",
    "motion": r"motions? (?:to|for|of|in)\b|court|lawsuit|dismiss",
    "3d": r"3\s?d\s+print",
    "slides": r"deck of cards|card deck|slide(?:s)? (?:down|off)",
    "test": r"test drive|test match",
    "write": r"write (?:off|down)\b",
    "video": r"video (?:game|call)",
}
MODIFIERS = frozenset({"review", "test", "build", "plan", "git", "ops", "docs"})
KINDS = tuple(_TABLE)
_RE = {k: [re.compile(rf"\b{p}") for p in ps] for k, ps in _TABLE.items()}


def _norm(text: str) -> str:
    """Lower case, with dashes, underscores and colons as spaces, so `copy-editing` and `copy
    editing` read alike."""
    return " ".join(re.sub(r"[-_:]", " ", text.lower()).split())


_COMPOUND = re.compile(r"\b(\w+) design(?:ing|ers?)?\b")


def _decompound(low: str) -> str:
    """`motion design` is about motion: the word `design` after a word that names another kind
    is the field's name, not the task, so it is dropped. `ui design` stays: ui is design's."""
    return _COMPOUND.sub(
        lambda m: m[0] if _others(m[1]) == () else m[1],
        low,
    )


def _others(word: str) -> tuple[str, ...]:
    """The kinds `word` alone names, design aside."""
    return tuple(k for k, res in _RE.items() if k != "design" and any(r.search(word) for r in res))


def weights(asked: tuple[str, ...]) -> dict[str, float]:
    """How much each asked kind counts: a domain kind 1; a modifier half when the query also
    names a domain ("security review" is about security first), else 1."""
    plain = not any(k not in MODIFIERS for k in asked)
    return {k: 1.0 if plain or k not in MODIFIERS else 0.5 for k in asked}


@functools.lru_cache(maxsize=1024)  # pure in the text; a prime asks it of every preference line
def kinds_of(text: str) -> tuple[str, ...]:
    """The kinds `text` (a prompt, a question, a task line) asks for, in table order."""
    low = _decompound(_norm(text))
    return tuple(
        k
        for k, res in _RE.items()
        if any(r.search(low) for r in res) and not (k in _VETO and re.search(_VETO[k], low))
    )


def vetoed(text: str) -> tuple[str, ...]:
    """The kinds whose words `text` holds but whose veto phrase also matches ("motion to dismiss"):
    a prompt that names only these asks for no skill, and no word match may stand in."""
    low = _norm(text)
    return tuple(
        k for k, rx in _VETO.items() if re.search(rx, low) and any(r.search(low) for r in _RE[k])
    )


def tag(name: str, description: str) -> dict[str, int]:
    """{kind: score} of the kinds a skill serves, best first, at most MAX_TAGS, each at least
    MIN_TAG: NAME_WEIGHT for a stem in its name, plus one per distinct stem in its description."""
    in_name, desc = _norm(name), _norm(description)
    scores: dict[str, int] = {}
    for kind, res in _RE.items():
        score = sum(NAME_WEIGHT * bool(r.search(in_name)) + bool(r.search(desc)) for r in res)
        if score >= MIN_TAG:
            scores[kind] = score
    best = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))[:MAX_TAGS]
    return dict(best)
