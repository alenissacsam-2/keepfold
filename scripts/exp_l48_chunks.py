"""L48 (ledger X7.10): import a synthetic ~3 MB claude.ai chat export, count the pages, chunks and
vectors, time each phase on this PC, and check the pages and chunks against the documented caps.

`gen` writes a seeded synthetic `conversations.json` (seed 0; English, Hindi and Malayalam turns;
no real data) into a folder and prints its size and sha256. `run` imports it into a throwaway
vault under a temp home (Path.home patched in-process; the real ~/.keepfold is never touched),
then embeds every chunk with the Fast model (bge-small, CPU) from the models folder, and writes
the counts and timings as JSON. Pre-registration: docs/benchmarks/prereg/L48.md.

    uv run python scripts/exp_l48_chunks.py gen --out DIR
    uv run python scripts/exp_l48_chunks.py run --export DIR/conversations.json --out FILE.json
        [--models-dir DIR] [--skip-embed]
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import random
import shutil
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET_BYTES = 3 * 1024 * 1024  # "about 3 MB": 3 MiB of UTF-8 JSON
SEED = 0

EN_FRAMES = [
    "I am trying to {v} the {n} before {d}, but the {n2} keeps failing.",
    "Can you explain how {n} works in plain words? I only know the basics of {n2}.",
    "My teacher said the {n} section is hard. What should I read first?",
    "Could you review my plan for {n} and tell me what is missing?",
    "I need a short summary of {n2} for a meeting on {d}.",
    "Why does {n} behave differently when I use {n2}?",
    "I want to learn {n} but I only have an hour each evening.",
    "What is the difference between {n} and {n2}? Keep it simple please.",
    "We decided to move {n} to next week because of {d}.",
    "I forgot the steps for {n}. Can you list them again?",
    "Give me three practice questions about {n} at an easy level.",
    "My notes on {n2} are messy. How would you organise them?",
    "I prefer short answers. How do I {v} a {n} safely?",
    "Please check whether my reasoning about {n} is correct: first I assume {n2}, then I conclude.",
    "I am planning a trip on {d} and the {n} budget is tight.",
]
EN_PLAIN = [
    "Thanks, that makes sense now.",
    "I think I will try the second option tomorrow.",
    "Sorry, I missed the last part of your message.",
    "Could you shorten that a little?",
    "That example helped a lot.",
    "I still do not understand the middle step.",
    "I usually work best in the morning, so I will start early.",
    "Also, I am vegetarian, so keep that in mind for the recipe.",
    "I live in a small flat and do not have much desk space.",
    "My sister says I should use a notebook instead of an app.",
]
EN_REPLY = [
    "Start with the definition, then work one small example by hand.",
    "The key idea is that each step depends on the one before it.",
    "A good habit is to write down what you expected before you check the answer.",
    "If the result looks wrong, check the units and the order of the operations first.",
    "Here is a simple plan: read, summarise in your own words, then test yourself.",
    "There are a few common mistakes, and most of them come from skipping the setup step.",
    "This is a trade-off: the faster method is less precise, so pick based on your deadline.",
]
TOPICS = [
    "algebra", "photosynthesis", "the French revolution", "budget spreadsheets", "the cover letter",
    "a Python script", "the bus timetable", "sourdough", "chess openings", "the chemistry lab",
    "a short story", "the job interview", "the water bill", "a bike repair", "the history essay",
    "statistics homework", "a garden plan", "the group project", "a SQL query", "the gym routine",
    "a poem", "the exam timetable", "a recipe for dal", "the grammar rules", "a physics problem",
    "the presentation slides", "a React component", "the rental agreement", "a map of Kerala",
    "the savings plan", "a cricket scorecard", "the lecture notes", "a vocabulary list",
]
VERBS = ["fix", "understand", "finish", "revise", "plan", "check", "summarise", "test", "organise"]
DATES = ["Monday", "Friday", "next week", "the end of the month", "Sunday evening", "the 14th"]
HINDI = [
    "मुझे यह समझाइए कि यह कोड क्यों काम नहीं कर रहा है।",
    "मैं कल सुबह दिल्ली जा रहा हूँ, इसलिए मुझे जल्दी तैयारी करनी है।",
    "क्या आप इस वाक्य का सरल अर्थ बता सकते हैं?",
    "परीक्षा से पहले मैं हर दिन एक घंटा पढ़ना चाहता हूँ।",
    "धन्यवाद, अब यह बात मेरी समझ में आ गई।",
]
MALAYALAM = [
    "എനിക്ക് മലയാളം വ്യാകരണം കൂടുതൽ നന്നായി പഠിക്കണം.",
    "ഇന്ന് വൈകുന്നേരം മഴ പെയ്യാൻ സാധ്യതയുണ്ട്.",
    "ഈ വാക്യത്തിന്റെ അർത്ഥം എന്താണ്?",
    "ഞാൻ എല്ലാ ദിവസവും രാവിലെ അര മണിക്കൂർ വായിക്കാറുണ്ട്.",
    "നന്ദി, ഇപ്പോൾ എനിക്ക് കാര്യം മനസ്സിലായി.",
]
CODE = [
    "```python\ndef total(xs):\n    return sum(x * 2 for x in xs)\n```",
    "```sql\nSELECT name, score FROM results WHERE score > 50 ORDER BY score DESC;\n```",
    "```js\nconst items = list.filter((x) => x.done).map((x) => x.title);\n```",
]


def _sentence(rng: random.Random) -> str:
    if rng.random() < 0.08:
        return rng.choice(HINDI if rng.random() < 0.5 else MALAYALAM)
    if rng.random() < 0.35:
        return rng.choice(EN_PLAIN)
    return rng.choice(EN_FRAMES).format(
        v=rng.choice(VERBS), n=rng.choice(TOPICS), n2=rng.choice(TOPICS), d=rng.choice(DATES)
    )


def _para(rng: random.Random, n: int) -> str:
    return " ".join(_sentence(rng) for _ in range(n))


def _user_text(rng: random.Random) -> str:
    roll = rng.random()
    if roll < 0.04:  # a long pasted message: past chats.LINE_CHARS, so the page cuts it
        return "\n\n".join(_para(rng, 6) for _ in range(rng.randint(6, 12)))
    if roll < 0.10:  # a Hindi or Malayalam turn of its own
        return "\n".join(rng.choice(HINDI + MALAYALAM) for _ in range(rng.randint(1, 3)))
    return _para(rng, rng.randint(1, 4))


def _reply_text(rng: random.Random) -> str:
    roll = rng.random()
    if roll < 0.12:  # a reply with a code block
        return f"{_para(rng, 2)}\n\n{rng.choice(CODE)}\n\n{_para(rng, 2)}"
    if roll < 0.20:  # a long reply
        return "\n\n".join(_para(rng, 5) for _ in range(rng.randint(4, 9)))
    return "\n\n".join(rng.choice(EN_REPLY) + " " + _para(rng, 1) for _ in range(rng.randint(1, 3)))


def _stamp(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _conversation(rng: random.Random, base: datetime) -> dict:
    start = base + timedelta(seconds=rng.randint(0, 400 * 86400))
    turns = 1 if rng.random() < 0.05 else min(40, 2 * (1 + int(rng.expovariate(1 / 4))))
    msgs, t = [], start
    for i in range(turns):
        sender, text = ("human", _user_text(rng)) if i % 2 == 0 else ("assistant", _reply_text(rng))
        t = t + timedelta(seconds=rng.randint(5, 600))
        msgs.append(
            {
                "uuid": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
                "sender": sender,
                "created_at": _stamp(t),
                "updated_at": _stamp(t),
                "text": text,
                "content": [{"type": "text", "text": text}],
            }
        )
    name = f"{rng.choice(VERBS).capitalize()} {rng.choice(TOPICS)}"
    return {
        "uuid": str(uuid.UUID(int=rng.getrandbits(128), version=4)),
        "name": name,
        "created_at": _stamp(start),
        "updated_at": _stamp(t),
        "chat_messages": msgs,
    }


def generate(seed: int = SEED, target: int = TARGET_BYTES) -> bytes:
    """The export file's bytes: conversations until the JSON reaches `target` bytes."""
    rng = random.Random(seed)
    base = datetime(2025, 6, 1, tzinfo=UTC)
    convs: list[dict] = []
    size = 2  # "[]"
    while size < target:
        c = _conversation(rng, base)
        convs.append(c)
        size += len(json.dumps(c, ensure_ascii=False).encode("utf-8")) + 2
    return json.dumps(convs, ensure_ascii=False).encode("utf-8")


def _peak_mb() -> float:
    """Peak working set of this process in MB (Windows; -1 elsewhere)."""
    if sys.platform != "win32":
        return -1.0

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", ctypes.c_ulong),
            ("PageFaultCount", ctypes.c_ulong),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    c = Counters()
    c.cb = ctypes.sizeof(c)
    handle = ctypes.windll.kernel32.GetCurrentProcess()
    ctypes.windll.psapi.GetProcessMemoryInfo(handle, ctypes.byref(c), c.cb)
    return c.PeakWorkingSetSize / (1024 * 1024)


def gen(out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    data = generate()
    path = out / "conversations.json"
    path.write_bytes(data)
    print(f"wrote {path}: {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")


def run(export: Path, out: Path, models: Path | None, skip_embed: bool) -> dict:
    # the temp home: Path.home is patched in-process, so ~/.keepfold (the owner's) is never read
    tmp = Path(tempfile.mkdtemp(prefix="l48-", dir=os.environ.get("TMP")))
    home = tmp / "home"
    home.mkdir()
    Path.home = classmethod(lambda cls: home)  # type: ignore[method-assign]
    for var in ("KEEPFOLD_VAULT", "KEEPFOLD_CHAT_EXPORT_DIR", "KEEPFOLD_CHATS_DIR"):
        os.environ.pop(var, None)
    sys.path.insert(0, str(ROOT / "src"))

    from keepfold import chats, semantic
    from keepfold.catalog import Catalog
    from keepfold.chat_import import run as import_run
    from keepfold.index import Index
    from keepfold.semantic import presets
    from keepfold.vault import Vault

    if models is not None:  # the bench's model folder; nothing here downloads
        presets.models_dir = lambda: models  # type: ignore[assignment]

    vault_root = tmp / "vault"
    (vault_root / ".keepfold").mkdir(parents=True)
    vault = Vault(vault_root)
    res: dict = {"export_bytes": export.stat().st_size, "phases": {}, "peak_mb": {}}
    try:
        t = time.perf_counter()
        source, n = chats.import_export(export, "claude", vault=vault)
        res["phases"]["convert_save_s"] = round(time.perf_counter() - t, 2)
        res["conversations_saved"] = n
        res["peak_mb"]["after_convert"] = round(_peak_mb(), 1)

        t = time.perf_counter()
        counts = import_run(vault, everything=True)
        res["phases"]["pages_s"] = round(time.perf_counter() - t, 2)
        res["import_counts"] = counts
        res["peak_mb"]["after_pages"] = round(_peak_mb(), 1)
        res["phases"]["import_total_s"] = round(
            res["phases"]["convert_save_s"] + res["phases"]["pages_s"], 2
        )

        cat = Catalog.load(vault)
        idx = Index(vault, cat)
        notes = idx._notes
        res["pages"] = len(notes)
        res["page_body_chars_max"] = max(len(x["body"]) for x in notes.values())

        # the documented caps, from the chunker's own constants (semantic/chunking.py)
        from keepfold.semantic import chunking as ch

        deep_max, head_max, over_deep, over_head = 0, 0, [], []
        chunk_total = 0
        for pid, node in notes.items():
            chunks = ch._chunks(node)
            chunk_total += len(chunks)
            for start, text in chunks:
                if start == 0:
                    head_max = max(head_max, len(text))
                    if len(text) > len(node["title"]) + len(node["fields"].get("summary") or "") + ch.BODY_CHARS + 2:
                        over_head.append(pid)
                else:
                    deep_max = max(deep_max, len(text))
                    if len(text) > ch.HEADER_CHARS + 1 + ch.CHUNK_CHARS + ch.CHUNK_OVERLAP:
                        over_deep.append(pid)
        res["chunks_planned"] = chunk_total
        res["deep_chunk_chars_max"] = deep_max
        res["head_chunk_chars_max"] = head_max
        res["over_deep_cap"] = sorted(set(over_deep))
        res["over_head_cap"] = sorted(set(over_head))

        embed = None if skip_embed else semantic.embedder.load_embedder(download=False)
        if embed is not None:
            t = time.perf_counter()
            dim = len(embed(["keepfold"])[0])
            ids, _, start, vecs = semantic.vectors(Index(vault, cat), embed, dim)
            res["phases"]["embed_s"] = round(time.perf_counter() - t, 2)
            res["vector_pages"] = len(ids)
            res["vector_chunks"] = len(start)
            res["vector_rows"] = int(vecs.shape[0])
            res["vector_dim"] = dim
            res["peak_mb"]["after_embed"] = round(_peak_mb(), 1)
            res["embed_model"] = getattr(embed, "model", "?")
        else:
            res["embed_model"] = "not run"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8", newline="\n")
    return res


def main() -> None:
    args = sys.argv[1:]
    if args[:1] == ["gen"]:
        gen(Path(args[args.index("--out") + 1]))
        return
    if args[:1] == ["run"]:
        models = Path(args[args.index("--models-dir") + 1]) if "--models-dir" in args else None
        if models is None and (ROOT / ".bench" / "models").is_dir():
            models = ROOT / ".bench" / "models"
        res = run(
            Path(args[args.index("--export") + 1]),
            Path(args[args.index("--out") + 1]),
            models,
            "--skip-embed" in args,
        )
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return
    print(__doc__)


if __name__ == "__main__":
    main()
