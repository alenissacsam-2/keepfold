"""The toolkit's end-to-end battery: prompts, the skills an owner would call right for each, the
probes that must serve nothing, and a word-hashing stand-in for an embedding model. Used by
test_toolkit_battery and by the scripts that run the battery with a real model."""

from __future__ import annotations

import re
import shutil
import zlib
from pathlib import Path

import numpy as np

RAW = Path(__file__).parent / "fixtures" / "toolkit_home"


def copy_home(dest: Path) -> Path:
    """The fixture home copied to `dest`: its `dot-claude`, `dot-agents`, `dot-codex`,
    `dot-cursor` and `dot-claude.json` become the dot names of a real home (git ignores a
    `.claude` folder, so the fixture is stored without the dot)."""
    shutil.copytree(RAW, dest)
    for p in list(dest.glob("dot-*")):
        p.rename(dest / p.name.replace("dot-", ".", 1))
    return dest


DESIGN = {
    "impeccable", "hallmark", "design-taste-frontend", "emil-design-eng", "liquid-glass-web",
    "apple-design", "better-ui", "better-layout", "better-colors", "better-typography",
    "no-slop-ui", "high-end-visual-design", "minimalist-ui", "design-tokens",
    "frontend-design:frontend-design", "ui-ux-pro-max:design", "ui-ux-pro-max:brand",
    "image-to-code", "imagegen-frontend-web", "accessibility",
    *(f"design-{s}" for s in (
        "glassmorphism", "claymorphism", "neobrutalism", "neumorphism", "brutalism", "minimal",
        "bento", "editorial", "futuristic", "retro", "dark-premium",
    )),
}  # fmt: skip
MOTION_VIDEO = {
    "remotion-best-practices", "ffmpeg", "better-motion", "svg-animation",
    "animation-performance", "accessible-animation",
}  # fmt: skip
SECURITY = {
    "owasp-security", "semgrep", "codeql", "mcp-security-audit", "security-best-practices",
    "security-threat-model", "secret-scanning", "llm-security", "sharp-edges",
}  # fmt: skip
WRITING = {
    "humanizer", "marketing-skills:social", "marketing-skills:copywriting",
    "marketing-skills:copy-editing", "marketing-skills:emails", "remove-ai-marks",
    "clean-user-facing-text", "better-writing",
}  # fmt: skip

# prompt -> the skills that are right for it ("": none installed)
BATTERY = {
    "design a landing page": DESIGN,
    "make a motion graphics video": MOTION_VIDEO,
    "edit this video": {"ffmpeg", "remotion-best-practices"},
    "3D model / shader for the hero": {"threejs-shaders", "hero-background-web"},
    "make slides": {"anthropic-skills:pptx", "ui-ux-pro-max:slides", "frontend-slides"},
    "security review": SECURITY,
    "write a LinkedIn post": WRITING,
    "study physics with me": {"keepfold:keepfold", "mastery-tutor:mastery-tutor"},
    "compose music": set(),
    # the owner asking Keepfold directly
    "skills for motion design": MOTION_VIDEO | {"better-motion"},
    "video editing": {"ffmpeg", "remotion-best-practices"},
    "3D modelling": {"threejs-shaders", "hero-background-web"},
}
# tasks that need no skill, and vocabulary traps: nothing may be served for any of them
PROBES = [
    "rename this variable",
    "what time is it in Tokyo",
    "motion to dismiss the court case",
    "render the invoice total",
    "3D printing cost estimate",
    "glass of water",
    "deck of cards shuffle algorithm",
    "secure the front door at night",
    "test drive a car",
    "I watched a film last night",
    "post this letter at the post office",
    "tell me a joke",
]


def scores(picked: list[str], truth: set[str]) -> tuple[float, float]:
    """(precision@5, recall@5) of the first five `picked` names; recall is out of the least of
    five and the number of right skills. No picks and no right skill is a perfect answer."""
    top = picked[:5]
    if not truth:
        return (1.0 if not top else 0.0), 1.0
    hit = len(set(top) & truth)
    return (hit / len(top) if top else 0.0), hit / min(5, len(truth))


class HashEmbed:
    """A stand-in for an embedding model: a text is the hashed bag of its content-word stems, so
    two texts that share words are near. Deterministic, no download."""

    model = "hash-256"

    def __call__(self, texts):
        from keepfold.prime import matching
        from keepfold.semantic import presets

        out = np.zeros((len(texts), 256), dtype=np.float32)
        for k, t in enumerate(texts):
            t = t.removeprefix(presets.QUERY_PREFIX)
            for w in matching.stems(re.sub(r"[-_:]", " ", t)):
                out[k, zlib.crc32(w.encode()) % 256] += 1
        return out
