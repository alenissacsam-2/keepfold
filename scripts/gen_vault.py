"""A deterministic, rich synthetic vault for the scale bench.

    uv run python scripts/gen_vault.py --pages 50000 --seed 1 --out <dir>
        [--plant tests/fixtures/bench] [--layout rooms]

Per 50k pages: 30k notes, 8k resources, 6k chat pages, 3k concept pages in 40 domains (the
domain pages count among them), 2k mistakes, 1k people and journal days; and about two events a
page (100k) dated over two years. Text is the 4,000 word VOCAB (the same as bench_scale's) drawn
Zipf; concepts, links and the events' targets follow preferential attachment, so the graph has
hubs and bridges. Pages are written as `Vault.create_note` writes them (a test checks the
bytes) but without its clash checks; planted pages go through it. Events are built in the shape
`EventLog.append` stamps and written through the vault's atomic writer, one file per (month,
session), because `append` mints random ULIDs, fsyncs per event and reads the device's key file.

Same seed, same bytes on any machine: no wall clock, no random ULIDs (ids and timestamps come
from the seed), one `random.Random` (Mersenne Twister, stable across Python versions), sorted
iteration, and the Zipf draw by random.choices over a cumulative table (IEEE division and addition).
Synthetic only: no private data, no names from any real vault, no network.
"""

from __future__ import annotations

import argparse
import json
import random
import shutil
import sys
import time
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

_SYL = "ka lo mi ne ru sa te vi zo ba de fi gu ho ja ku le mo nu pi".split()
VOCAB = sorted({a + b + c for a in _SYL for b in _SYL for c in _SYL})[:4000]  # as bench_scale
BASE = date(2024, 12, 9)  # day 0 of the two years the pages and events spread over
DAYS = 730
ULID_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
SHARES = {"note": 0.60, "resource": 0.16, "chat": 0.12, "concept": 0.06, "mistake": 0.04}
SESSION_PAIRS = 20  # ask+grade pairs in one study session


def counts(pages: int) -> dict[str, int]:
    """Pages per kind; people and journal days take the rest (1k of 50k)."""
    out = {k: round(pages * s) for k, s in SHARES.items()}
    out["people_journal"] = pages - sum(out.values())
    if min(out.values()) < 1:
        raise SystemExit("--pages must be at least 50")
    return out


def _ulid(ms: int, low: int) -> str:
    n, s = (ms << 80) | low, ""
    for _ in range(26):
        n, r = divmod(n, 32)
        s = ULID_ALPHABET[r] + s
    return s


def _yaml(v) -> str:
    """A frontmatter value as Vault.create_note dumps it: quoted strings, flow lists. (ASCII
    only: JSON's escapes equal YAML's double quotes for it; the planted corpus has other text
    and goes through create_note.)"""
    if isinstance(v, str):
        return json.dumps(v)
    return "[" + ", ".join(_yaml(x) for x in v) + "]"


def page_text(pid: str, fields: dict, body: str) -> str:
    fm = "".join(f"{k}: {_yaml(v)}\n" for k, v in {"id": pid, **fields}.items())
    return "---\n" + fm + "---\n" + (body if body.endswith("\n") else body + "\n")


class Gen:
    def __init__(self, root: Path, seed: int):
        from keepfold import atomic
        from keepfold.vault import Vault

        self.atomic, self.v = atomic, Vault(root)
        self.homes = {k: self.v.home(k) for k in Vault.KIND_DIRS}  # the stamp picks the layout
        self.rng = random.Random(seed)
        total, self.cum = 0.0, []
        for r in range(len(VOCAB)):
            total += 1.0 / (r + 1)
            self.cum.append(total)
        self.n = 0  # pages written; the unique tail of every id
        self.ends: list[str] = []  # link endpoints so far: a draw from it is degree-weighted
        self.concepts: list[str] = []
        self.chats: list[tuple[str, str, str]] = []  # (id, title, day)
        self.notes: list[str] = []
        self.bytes = 0
        self.dirs: set[Path] = set()
        self.cends: list[str] = []  # the concepts' degree-weighted endpoints
        self.base_ms = int(datetime(BASE.year, BASE.month, BASE.day, tzinfo=UTC).timestamp() * 1000)

    # ---- text -----------------------------------------------------------------------------

    def words(self, n: int) -> list[str]:
        return self.rng.choices(VOCAB, cum_weights=self.cum, k=n)  # one random() a word

    def text(self, n: int, per_line: int = 12) -> str:
        w = self.words(n)
        return "\n".join(" ".join(w[i : i + per_line]) for i in range(0, n, per_line))

    def day(self) -> str:
        return (BASE + timedelta(days=self.rng.randrange(DAYS))).isoformat()

    def ident(self, words: int = 2) -> tuple[str, str]:
        """(id, title): a slug of words, unique by the page counter."""
        w = self.words(words)
        self.n += 1
        return "-".join(w) + f"-{self.n}", " ".join(w).capitalize()

    # ---- links ----------------------------------------------------------------------------

    def pick(self, k: int) -> list[str]:
        """Up to k distinct earlier pages, degree-weighted (hubs get most)."""
        out: list[str] = []
        for _ in range(k if self.ends else 0):
            t = self.ends[self.rng.randrange(len(self.ends))]
            if t not in out:
                out.append(t)
        return out

    def link(self, me: str, targets: list[str]) -> list[str]:
        self.ends += targets + [me] * 1
        return [f"[[{t}]]" for t in targets]

    # ---- pages ----------------------------------------------------------------------------

    def put(self, kind: str, pid: str, fields: dict, body: str, folder: str | None = None):
        """One page. Ids are unique by construction (the counter), so this skips create_note's
        clash checks and YAML dump (~8 ms a page; 50k would miss the time gate) and writes
        `page_text` (what create_note writes, a test compares) through the vault's atomic
        writer (temp file, fsync, os.replace). write_text's path resolve and secret scan cost
        ~3 ms a page, and the words are 6-letter syllable strings that match no secret."""
        text = page_text(pid, fields, body)
        d = self.v.root / (folder or self.homes[kind])
        if d not in self.dirs:
            d.mkdir(parents=True, exist_ok=True)
            self.dirs.add(d)
        # fsync off (atomic.replace's hot-path option): it was 30% of the 50k run, and a
        # crashed generation is simply run again
        self.atomic.replace(d / f"{pid}.md", text.encode(), fsync=False)
        self.bytes += len(text.encode())

    def domains_and_concepts(self, c: int) -> None:
        d = min(40, max(1, c // 5))
        doms = []
        for _ in range(d):
            pid, title = self.ident(1)
            doms.append(pid)
            self.put(
                "domain",
                pid,
                {"title": title, "kind": "domain"},
                f"# {title}\n\n## Notes\n{self.text(24)}\n",
            )
        for _ in range(c - d):
            pid, title = self.ident()
            dom = doms[int(d * self.rng.random() ** 2)]  # a few big domains, many small
            req = self.pick(1 + (self.rng.random() < 0.5))  # prefers hubs: scale free
            if self.rng.random() < 0.1 and self.concepts:  # a bridge: any concept at all
                req.append(self.concepts[self.rng.randrange(len(self.concepts))])
            req = sorted(set(req))
            self.put(
                "concept",
                pid,
                {
                    "title": title,
                    "parent": f"[[{dom}]]",
                    "domain": dom,
                    "aliases": [],
                    "requires": self.link(pid, req),
                    "mistakes": [],
                },
                f"# {title}\n\n## Notes\n{self.text(60)}\n",
            )
            self.concepts.append(pid)
        self.cends = list(self.ends)  # hub-weighted concept picks, for notes and events

    def mistakes(self, k: int) -> None:
        for _ in range(k):
            pid, title = self.ident(3)
            cs = sorted(set(self.pick(1 + (self.rng.random() < 0.3))))
            self.put(
                "mistake",
                pid,
                {"title": title, "concepts": self.link(pid, cs)},
                f"# {title}\n\n## Pattern\n{self.text(40)}\n\n## Fix\n{self.text(30)}\n",
            )

    def people_and_journal(self, k: int) -> None:
        days = min(k // 2, DAYS)
        for j in range(days):
            d = (BASE + timedelta(days=j * DAYS // days)).isoformat()
            lines = "".join(
                f"- {9 + i:02d}:{self.rng.randrange(60):02d} {self.text(14, 14)}\n"
                for i in range(1 + self.rng.randrange(3))
            )
            self.n += 1
            self.put(
                "journal",
                d,
                {"title": f"Journal {d}", "kind": "journal", "date": d},
                f"## Log\n{lines}",
            )
        for _ in range(k - days):
            pid, _ = self.ident(2)
            title = " ".join(w.capitalize() for w in pid.split("-")[:2])
            self.put(
                "person",
                pid,
                {"title": title, "kind": "person", "relation": "contact"},
                f"# {title}\n\n{self.text(36)}\n",
            )

    def notes_and_resources(self, kind: str, k: int, folder: str | None = None) -> None:
        for _ in range(k):
            pid, title = self.ident(3)
            cs = [self.cends[self.rng.randrange(len(self.cends))]] if self.cends else []
            rel = self.pick(1 + self.rng.randrange(3))
            fields = {"title": title, "kind": kind, "date": self.day()}
            if kind == "resource":
                fields["resource_type"] = "other"
            if folder:
                fields["source"] = "chatgpt"
            fields["related"] = self.link(pid, sorted(set(rel)))
            n = {"note": 216, "resource": 300}.get(kind, 400)
            body = f"# {title}\n\n{self.text(n)}\n" if not folder else self._chat(title, n)
            if cs:
                body += "\nSee " + ", ".join(f"[[{c}]]" for c in cs) + ".\n"
            self.put(kind, pid, fields, body, folder)
            if folder:
                self.chats.append((pid, title, fields["date"]))
            elif kind == "note":
                self.notes.append(pid)

    def _chat(self, title: str, n: int) -> str:
        turns, out = n // 40, [f"# {title}\n"]
        for i in range(turns):
            out.append(f"**{'You' if i % 2 == 0 else 'Assistant'}:** {self.text(40, 20)}\n")
        return "\n".join(out)

    def plant(self, fixture: Path) -> int:
        """The bench corpus (docs.jsonl) as pages, the way bench_search's make_vault writes
        them, so the recall mode's questions find their answers among the generated pages."""
        docs = [
            json.loads(x)
            for x in (fixture / "docs.jsonl").read_text("utf-8").splitlines()
            if x.strip()
        ]
        for d in docs:
            head = f"# {d['title']}\n\n"
            if d["kind"] == "note":
                self.v.create_note(
                    "note", d["id"], {"title": d["title"], "date": d["day"]}, head + d["text"]
                )
            elif d["kind"] == "chat":
                self.v.create_note(
                    "resource",
                    d["id"],
                    {"title": d["title"]},
                    f"{head}Timeline: [[{d['day']}]] · Source: {d['source']} · Date: "
                    f"{d['day']}\n\n{d['text']}",
                )
            else:
                line = " · ".join(
                    f"{k}: {d[v]}"
                    for k, v in (("Site", "site"), ("Channel", "channel"), ("Day", "day"))
                    if d[v]
                )
                self.v.create_note(
                    "browse",
                    d["id"],
                    {"title": d["title"], "date": d["day"], "site": d["site"]},
                    head + line,
                )
        return len(docs)

    # ---- events ---------------------------------------------------------------------------

    def _stamp(
        self,
        sec: int,
        session: str,
        kind: str,
        source: str,
        fields: dict,
        *,
        key=None,
        mode=None,
        p=None,
    ) -> dict:
        """One event `sec` seconds after BASE, with a time-ordered id, in the vault's schema."""
        from keepfold.events import _check_fields, local_day

        now = datetime(BASE.year, BASE.month, BASE.day, tzinfo=UTC) + timedelta(seconds=sec)
        eid = _ulid(self.base_ms + sec * 1000, self.rng.getrandbits(80))
        e = {
            "id": eid,
            "key": key or eid,
            "ts": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "day": local_day(now, UTC),
            "session": session,
            "kind": kind,
        }
        if mode:
            e["mode"] = mode
        e["source"] = source
        e.update(fields)
        if p is not None:
            e["predicted_p"] = p
        e["schema"] = 1
        _check_fields(fields)
        return e

    def _chat_events(self) -> list[dict]:
        """A chat_saved event per chat page, on the chat's own day."""
        rng, ev = self.rng, []
        for pid, title, day in self.chats:
            sec = (date.fromisoformat(day) - BASE).days * 86400 + rng.randrange(86400)
            payload = {
                "kind": "chat_saved",
                "source": "chatgpt",
                "chat_id": pid,
                "title": title,
                "pages": [pid],
                "auto": True,
                "hash": f"{rng.getrandbits(40):010x}",
            }
            ev.append(
                self._stamp(
                    sec, "import", "log", "imported", {"payload": payload}, key=f"chat-import:{pid}"
                )
            )
        return ev

    def _ask_grade_events(self, pairs: int) -> list[dict]:
        """`pairs` ask+grade pairs on hub-weighted concepts, `SESSION_PAIRS` to a session."""
        from keepfold.events import SESSION_RE

        rng, ev = self.rng, []
        starts = sorted(rng.randrange(DAYS * 86400) for _ in range(pairs))
        for i, sec in enumerate(starts):
            if i % SESSION_PAIRS == 0:
                session = "s_" + _ulid(self.base_ms + sec * 1000, rng.getrandbits(80))
                assert SESSION_RE.fullmatch(session)
            obj = "concept:" + self.cends[rng.randrange(len(self.cends))]
            question = {
                "object": obj,
                "item_type": ("recall", "application", "transfer")[i % 3],
                "question": self.text(10, 10),
                "answer_key": self.text(16, 16),
            }
            ev.append(self._stamp(sec, session, "ask", "tutor", question, mode="learn"))
            verdict = ("correct", "partial", "wrong")[min(2, int(3 * rng.random() ** 1.6))]
            # the draw order below (delay, answer fields, probability) keeps every vault's bytes
            delay = rng.randrange(280)
            answer = {
                "object": obj,
                "verdict": verdict,
                "confidence": 1 + rng.randrange(4),
                "hints": rng.randrange(4),
                "learner_answer": self.text(12, 12),
            }
            probability = round(rng.random(), 2)
            ev.append(
                self._stamp(
                    sec + 20 + delay, session, "grade", "tutor", answer, mode="learn", p=probability
                )
            )
        return ev

    def _write_events(self, ev: list[dict]) -> None:
        """Write the events, one file per (month, session), through the vault's atomic writer."""
        files: dict[Path, list[str]] = {}
        for e in ev:
            p = self.v.root / "events" / e["day"][:4] / e["day"][5:7] / f"{e['session']}.jsonl"
            files.setdefault(p, []).append(
                json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n"
            )
        for p in sorted(files):
            p.parent.mkdir(parents=True, exist_ok=True)
            data = "".join(sorted(files[p])).encode()  # by id: the time order the reader sorts to
            self.v._atomic_write(p, data)
            self.bytes += len(data)

    def events(self, total: int) -> int:
        """About `total` events: a chat_saved per chat page, the rest ask+grade pairs on
        hub-weighted concepts, spread over the two years, written one file per (month, session)
        through the vault's atomic writer. Returns the count."""
        ev = self._chat_events()
        ev += self._ask_grade_events(max(0, (total - len(ev)) // 2))
        self._write_events(ev)
        return len(ev)


def _stamp(root: Path, rooms: bool) -> None:
    """The `rooms-1` format stamp, so the vault reads and writes the room folders; a legacy vault
    has none (the lock's run state is deleted below, and a missing stamp is legacy)."""
    from keepfold import vault_format

    stamp = root / vault_format.STAMP
    stamp.parent.mkdir(parents=True, exist_ok=True)
    if rooms:
        stamp.write_text(
            json.dumps(vault_format.with_layout({"format": 1}, vault_format.ROOMS_LAYOUT)),
            encoding="utf-8",
        )


def generate(
    root: Path,
    pages: int,
    seed: int = 1,
    plant: Path | None = None,
    events_per_page: float = 2.0,
    *,
    layout: str = "legacy",
) -> dict:
    """Write the vault under `root` (an existing or new folder; no page id may clash), in the
    `legacy` kind folders or the `rooms` ones. Returns {counts, planted, events, bytes, notes
    (note ids, for a bench to edit)}."""
    if (root / ".keepfold").exists():  # its state is deleted below: never run over a real vault
        raise ValueError(f"{root} holds a vault's .keepfold; generate only builds new bench vaults")
    n = counts(pages)
    root.mkdir(parents=True, exist_ok=True)
    rooms = layout == "rooms"
    _stamp(root, rooms)
    g = Gen(root, seed)
    with g.v.lock():  # one lock for the whole run: every write below re-enters it
        c = n["concept"]
        g.domains_and_concepts(c)
        g.mistakes(n["mistake"])
        g.people_and_journal(n["people_journal"])
        g.notes_and_resources("note", n["note"])
        g.notes_and_resources("resource", n["resource"])
        g.notes_and_resources("resource", n["chat"], folder=g.v.chat_home())
        planted = g.plant(plant) if plant else 0
        ev = g.events(round(pages * events_per_page))
    # the lock leaves its run's state behind (pid, host): not part of the vault's bytes
    shutil.rmtree(root / ".keepfold", ignore_errors=True)
    if rooms:
        _stamp(root, True)
    return {"counts": n, "planted": planted, "events": ev, "bytes": g.bytes, "notes": g.notes}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--pages", type=int, default=10_000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--plant", type=Path, help="copy this bench corpus in (tests/fixtures/bench)")
    ap.add_argument("--layout", choices=("legacy", "rooms"), default="legacy")
    ap.add_argument("--out", type=Path, required=True, help="an empty or new folder")
    a = ap.parse_args()
    if a.out.is_dir() and any(a.out.iterdir()):
        raise SystemExit(f"{a.out} is not empty")
    t = time.perf_counter()
    r = generate(a.out, a.pages, a.seed, a.plant, layout=a.layout)
    print(
        f"{a.pages} pages (+{r['planted']} planted), {r['events']} events, "
        f"{r['bytes'] / 2**20:.1f} MB in {time.perf_counter() - t:.1f} s: {a.out}",
        file=sys.stdout,
    )


if __name__ == "__main__":
    main()
