"""How much text does Keepfold put in an AI chat? A rerunnable table behind "memory that spends
no tokens": per edition, the `keepfold_prime` context for typical first prompts, the prime hook's
output, `keepfold_context(scope="all")` and the MCP tool list every chat pays once, in characters
and ESTIMATED tokens (no tokenizer is bundled: chars/4 and words*1.3), beside the caps in
keepfold.prime. The prime, hook and context do not depend on the edition (only tools/list does:
the study tools are unlisted outside Student), so they are measured in each edition's home to
show that. Paths come as arguments; a temp HOME and a vault built from tests/fixtures/vault_mini
(bench_prime_order.build); the real ~/.keepfold and any real vault are never read; no network.

    uv run python scripts/bench_tokens.py --tmp DIR --out-md OUT.md --out-json OUT.json
"""

import argparse
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import bench_prime_order as base  # noqa: E402

EDITIONS = {
    "student": "Studying",
    "personal": "My own life and work",
    "business": "My team or company",
}
BLOCK = re.compile(r"(?m)^## (.+)$")


def est(text: str) -> dict:
    """Characters and the two token estimates (labelled estimates, not a tokenizer's count)."""
    return {
        "chars": len(text),
        "tok_chars4": round(len(text) / 4),
        "tok_words13": round(len(text.split()) * 1.3),
    }


def spread(texts: list[str]) -> dict:
    rows = [est(t) for t in texts]
    out = {"n": len(rows)}
    for k in ("chars", "tok_chars4", "tok_words13"):
        v = [r[k] for r in rows]
        out[k] = {"min": min(v), "median": int(statistics.median(v)), "max": max(v)}
    return out


def blocks(text: str) -> dict[str, int]:
    """{block head: characters} of one prime (a block runs from its `## ` line to the next)."""
    marks = list(BLOCK.finditer(text))
    return {
        m.group(1): (marks[i + 1].start() if i + 1 < len(marks) else len(text)) - m.start()
        for i, m in enumerate(marks)
    }


def cap_of(head: str, caps: dict) -> int | None:
    h = head.lower()
    return next((v for k, v in caps.items() if k in h), None)


def tool_list(root: Path) -> str:
    import anyio
    from mcp import Client

    from keepfold.mcp_server import build_server
    from keepfold.vault import Vault

    async def main():
        async with Client(build_server(Vault(root))) as c:
            return (await c.list_tools()).model_dump(mode="json", by_alias=True)["tools"]

    return json.dumps(anyio.run(main), separators=(",", ":"), ensure_ascii=False)


def measure(root: Path, prompts: list[str]) -> dict:
    import numpy as np

    from keepfold import flags, prime, prime_hook, semantic
    from keepfold.mcp_server import Keepfold
    from keepfold.vault import Vault

    def emb(texts):  # a deterministic hash embedder: no model, no download
        out = np.zeros((len(texts), 64), dtype=np.float32)
        for k, t in enumerate(texts):
            for w in re.findall(r"\w+", t.lower()):
                out[k, sum(map(ord, w)) % 64] += 1
        return out

    semantic._embedder = emb
    c = Keepfold(Vault(root))
    primes, hooks = [], []
    for i, p in enumerate(prompts):
        primes.append(c.keepfold_prime(p)["context"])
        raw = json.dumps(
            {
                "session_id": f"tok-{flags.edition()}-{i}",
                "hook_event_name": "UserPromptSubmit",
                "prompt": p,
            }
        )
        out = prime_hook.run(raw)
        hooks.append(json.loads(out)["hookSpecificOutput"]["additionalContext"] if out else "")
    ctx = json.dumps(c.keepfold_context("all"), ensure_ascii=False)
    per_block: dict[str, int] = {}
    for t in primes:
        for h, n in blocks(t).items():
            per_block[h] = max(per_block.get(h, 0), n)
    return {
        "edition": flags.edition(),
        "prime": {**spread(primes), "cap": prime.PRIME_MAX},
        "hook": spread(hooks),
        "context_all": {**est(ctx), "cap": prime.CONTEXT_MAX},
        "tool_list": est(tool_list(root)),
        "blocks_max_chars": {
            h: {"max": n, "cap": cap_of(h, prime.PRIME_CAPS)} for h, n in sorted(per_block.items())
        },
        "prime_caps": dict(prime.PRIME_CAPS),
    }


def run(tmp: Path, prompts: list[str]) -> dict:
    root = base.build(tmp, 0, 1)
    from keepfold import flags

    rows = []
    for ed, label in EDITIONS.items():
        flags.set_edition(ed)
        rows.append({"profile": label, **measure(root, prompts)})
    commit = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"], cwd=HERE.parent, capture_output=True, text=True
    ).stdout.strip()
    return {
        "commit": commit,
        "estimate": "tokens are ESTIMATES (chars/4 and words*1.3), no tokenizer",
        "prompts": prompts,
        "profiles": rows,
    }


def mid(s: dict, k: str = "chars") -> str:
    v = s[k]
    return f"{v['min']} / {v['median']} / {v['max']}"


def table(res: dict) -> str:
    L = [
        f"# Keepfold tokens at {res['commit']}",
        "",
        f"Text Keepfold injects into an AI chat. {res['estimate']}. Prime and hook: min / "
        f"median / max over {len(res['prompts'])} first prompts. "
        "Fixture vault (vault_mini plus me/ "
        "pages), no model.",
        "",
        "| Profile | Item | Chars | Tokens (chars/4) | Tokens (words x1.3) | Cap (chars) |",
        "|---|---|---|---|---|---|",
    ]
    for r in res["profiles"]:
        for name, key in (("keepfold_prime context", "prime"), ("prime hook output", "hook")):
            s = r[key]
            L.append(
                f"| {r['profile']} | {name} | {mid(s)} | {mid(s, 'tok_chars4')} | "
                f"{mid(s, 'tok_words13')} | {s.get('cap', '-')} |"
            )
        for name, key in (("keepfold_context(all)", "context_all"), ("MCP tool list", "tool_list")):
            s = r[key]
            L.append(
                f"| {r['profile']} | {name} | {s['chars']} | {s['tok_chars4']} | "
                f"{s['tok_words13']} | {s.get('cap', '-')} |"
            )
    L += [
        "",
        "Largest block of each prime over the prompts, beside its cap (Student edition):",
        "",
        "| Block | Max chars | Cap |",
        "|---|---|---|",
    ]
    for h, b in res["profiles"][0]["blocks_max_chars"].items():
        L.append(f"| {h} | {b['max']} | {b['cap'] if b['cap'] is not None else '-'} |")
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> dict:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tmp", required=True, help="scratch folder (made fresh)")
    ap.add_argument("--out-md", required=True)
    ap.add_argument("--out-json", required=True)
    ap.add_argument("--prompts", type=int, default=len(base.PROMPTS), help="how many prompts")
    a = ap.parse_args(argv)
    tmp = Path(a.tmp)
    if tmp.exists():
        shutil.rmtree(tmp, onexc=lambda f, p, e: (os.chmod(p, 0o700), f(p)))
    tmp.mkdir(parents=True)
    res = run(tmp, base.PROMPTS[: a.prompts])
    Path(a.out_json).write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n", "utf-8")
    Path(a.out_md).write_text(table(res), "utf-8")
    return res


if __name__ == "__main__":
    main()
