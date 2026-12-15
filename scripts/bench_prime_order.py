"""R09: would a stable-first block order in a prime make a host's prompt cache reuse more?

A prompt cache hits only on an exact byte prefix, so the measure is: for 30 consecutive new
chats (10 prompts, a few events between some, one day change) how long is the common prefix of
two consecutive primes, and how often are they byte-identical, in the shipped order (a) and in
a stable-first order (b). (b) is a post-hoc reorder of the finished blocks (no budget change),
so the same text is compared in both orders. Paths come as arguments; the real ~/.keepfold and
any real vault are never read (a temp HOME, a vault built here from tests/fixtures/vault_mini).

    uv run python scripts/bench_prime_order.py --tmp DIR [--pages 2000] [--seed 1]
"""

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

PROMPTS = [
    "How does a car motor work? Explain it.",
    "help me revise two pointers for lc-167",
    "write a cover letter for a backend internship",
    "what is my plan for the exam next week",
    "explain gradient descent in simple words",
    "summarise what I know about databases",
    "draft an email to my professor about the deadline",
    "debug my python type hints issue",
    "quiz me on operating systems",
    "what should I cook tonight, I like short answers",
]
ME = {
    "preferences": "# Preferences\n\n## Coding\n- Python first, type hints.\n- Short functions.\n"
    "\n## Personal\n- Weekend motor racing fan.\n- Vegetarian food only.\n\n## Writing\n"
    "- Plain words, no filler.\n- Email: polite, brief, one ask.\n",
    "personality": "# Personality\n\n## Communication\n- Short answers, no fluff.\n"
    "- Ask before long explanations.\n\n## How I think\n- Examples first, then the rule.\n",
    "goals": "# Goals\n\n## Now\n- Pass the databases exam.\n- Land a backend internship.\n",
    "core": "# Core\n\n- Call me by my first name.\n- Never give medical advice.\n",
    "teaching-contract": "# Teaching contract\n\n- Ask before you teach.\n- Keep answers short.\n",
}
STABLE = (
    "Core",
    "Always",
    "Profile",
    "Goals",
    "Teaching contract (core)",
    "How to read the claims",
    "Coverage",
)
CHUNK = re.compile(r"\n\n(?=## |Answer with this in mind|Keepfold saved|Keepfold refused)")


def stable_first(text: str, rank: dict | None = None) -> str:
    """(b): the head, then the stable blocks, then the prompt-dependent ones, then the tail.
    Each group keeps its shipped order; non-block chunks (the hook's head and next line) stay
    put. `rank` (b*, an oracle): blocks sorted by how many distinct texts the series made of
    each, fewest first, instead of by the STABLE list."""
    ch = CHUNK.split(text)
    head = [c for c in ch[:1] if not c.startswith("## ")]
    blocks = [c for c in ch if c.startswith("## ")]
    tail = ch[len(head) + len(blocks) :]

    def key(b: str) -> int:
        h = b[3:].split(chr(10), 1)[0]
        return rank.get(h, 0) if rank is not None else h not in STABLE

    return (chr(10) * 2).join(head + sorted(blocks, key=key) + tail)


def block_rank(texts: list[str]) -> dict:
    seen: dict[str, set] = {}
    for t in texts:
        for b in CHUNK.split(t):
            if b.startswith("## "):
                seen.setdefault(b[3:].split(chr(10), 1)[0], set()).add(b)
    return {h: len(v) for h, v in seen.items()}


def common(a: str, b: str) -> int:
    n = min(len(a), len(b))
    i = 0
    while i < n and a[i] == b[i]:
        i += 1
    return i


def build(tmp: Path, pages: int, seed: int) -> Path:
    home = tmp / "home"
    home.mkdir(parents=True)
    for var in ("HOME", "USERPROFILE"):
        os.environ[var] = str(home)
    for var in ("APPDATA", "LOCALAPPDATA"):
        os.environ[var] = str(home / var)
    Path.home = classmethod(lambda cls: home)  # type: ignore[method-assign]
    root = tmp / "vault"
    shutil.copytree(HERE.parent / "tests" / "fixtures" / "vault_mini", root)
    (root / ".gitignore").write_text(".keepfold/*\n")
    for k, v in ME.items():
        (root / "me" / f"{k}.md").write_text(v, encoding="utf-8")
    if pages:
        import bench_scale

        bench_scale.scale_vault(root, pages, seed)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "add", "-A"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=b", "-c", "user.email=b@b", "commit", "-q", "-m", "init"],
        cwd=root,
        check=True,
    )
    os.environ["KEEPFOLD_VAULT"] = str(root)
    for k, v in (("NAME", "bench"), ("EMAIL", "bench@example.invalid")):
        os.environ[f"GIT_AUTHOR_{k}"] = os.environ[f"GIT_COMMITTER_{k}"] = v
    return root


def clock() -> list:
    """Shift every `datetime.now()` of keepfold by `off[0]` days (the one day change)."""
    import datetime as dt

    off = [0]
    real = dt.datetime

    class Shifted(real):
        @classmethod
        def now(cls, tz=None):
            return real.now(tz) + dt.timedelta(days=off[0])

    dt.datetime = Shifted
    for m in list(sys.modules.values()):
        if (
            m
            and getattr(m, "__name__", "").startswith("keepfold")
            and getattr(m, "datetime", None) is real
        ):
            m.datetime = Shifted
    return off


def _events_between_primes(log, ids: list[str], step: int) -> None:
    """The events that land between two primes: a touch, a journal line."""
    if step % 4 == 1 and ids:
        log({"kind": "touch", "payload": {"ids": [ids[step % len(ids)]]}})
    if step % 7 == 3:
        log({"kind": "journal", "payload": {"text": f"idea {step}"}})


def run(tmp: Path, pages: int, seed: int) -> dict:
    root = build(tmp, pages, seed)
    import numpy as np

    from keepfold import prime_hook, semantic
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    def emb(texts):  # a deterministic bag-of-words hash embedder: no model, no download
        out = np.zeros((len(texts), 64), dtype=np.float32)
        for k, t in enumerate(texts):
            for w in re.findall(r"\w+", t.lower()):
                out[k, hash(w) % 64] += 1
        return out

    semantic._embedder = emb
    off = clock()
    c = Keepfold(Vault(root))
    ids = [i for i in list(c.index._notes)[:50] if c.index._notes[i]["kind"] == "note"] or []

    def log(kw):
        c._call("keepfold_log", c.keepfold_log, kw)

    res = {"mcp": {"texts": [], "ms": []}, "hook": {"texts": [], "ms": []}}
    for step in range(30):
        if step == 20:
            off[0] = 1  # the day change
        _events_between_primes(log, ids, step)
        prompt = PROMPTS[step % 10]
        t = time.perf_counter()
        ctx = c.keepfold_prime(prompt)["context"]
        res["mcp"]["ms"].append((time.perf_counter() - t) * 1000)
        res["mcp"]["texts"].append(ctx)
        raw = json.dumps(
            {"session_id": f"s-{step}", "hook_event_name": "UserPromptSubmit", "prompt": prompt}
        )
        t = time.perf_counter()
        out = prime_hook.run(raw)
        res["hook"]["ms"].append((time.perf_counter() - t) * 1000)
        res["hook"]["texts"].append(
            json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else ""
        )
    return res


def pct(xs, p):
    return sorted(xs)[min(len(xs) - 1, int(len(xs) * p))]


def report(res: dict, label: str) -> None:
    for path, r in res.items():
        t = r["texts"]
        print(
            f"[{label}] {path}: {len(t)} primes, chars min/med/max "
            f"{min(map(len, t))}/{int(statistics.median(map(len, t)))}/{max(map(len, t))}"
        )
        heads = [c.split("\n", 1)[0] for c in CHUNK.split(t[0]) if c.startswith("## ")]
        print(
            "  blocks:",
            ", ".join(
                f"{b[3:].split(chr(10), 1)[0]}={len(b)}"
                for b in CHUNK.split(t[0])
                if b.startswith("## ")
            ),
            "| order:",
            heads,
        )
        rank = block_rank(t)
        print("  distinct texts per block over the series:", rank)
        for name, f in (
            ("a shipped", lambda x: x),
            ("b stable-first", stable_first),
            ("b* oracle (fewest distinct)", lambda x, r=rank: stable_first(x, r)),
        ):
            ts = [f(x) for x in t]
            cp = [common(x, y) for x, y in zip(ts, ts[1:], strict=False)]
            same = sum(x == y for x, y in zip(ts, ts[1:], strict=False))
            print(
                f"  {name}: identical {same}/{len(cp)}; common prefix chars min/med/max "
                f"{min(cp)}/{int(statistics.median(cp))}/{max(cp)}; pairs >=4000: "
                f"{sum(x >= 4000 for x in cp)}; all-30 common prefix "
                f"{min(common(ts[0], x) for x in ts)}"
            )
        t0 = time.perf_counter()
        for x in t:
            stable_first(x)
        print(
            f"  reorder cost {(time.perf_counter() - t0) / len(t) * 1000:.3f} ms/prime; "
            f"prime ms p50/p95 {statistics.median(r['ms']):.1f}/{pct(r['ms'], 0.95):.1f} "
            f"(first call excluded: {statistics.median(r['ms'][1:]):.1f})"
        )


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmp", required=True, help="scratch folder (made fresh)")
    ap.add_argument("--pages", type=int, default=0, help="synthetic pages added (0: fixture only)")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()
    tmp = Path(a.tmp)
    if tmp.exists():
        shutil.rmtree(tmp, onexc=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    tmp.mkdir(parents=True)
    report(run(tmp, a.pages, a.seed), f"pages={a.pages}")


if __name__ == "__main__":
    main()
