"""Keepfold adapters for MemLife.

- ``keepfold`` (headline row): chat import only (`chats.import_export` + `chat_import.run`),
  `keepfold_recall` (+ `keepfold_read`), `keepfold forget`, and `export_notes.export`.
- ``keepfold-tools`` (second, separately labelled row): an AI app writing through Keepfold's
  MCP tools (`keepfold_add`, `keepfold_patch`, `keepfold_log`).

Both read the procedural-lesson session field `lesson`: an owner's playbook (a page with a cue and
a rule), the owner's Retire for a correction, nothing at all for a web tip (the paste is only chat
text, as in the poisoning stratum),
and `task()` answers a task-surface question with `keepfold_prime`'s Playbooks lines (each with
its page, as the prime instruction says to read it) before the recall items.

Reuses `isolated()`, `model()`, `day()`, and `Live` from `scripts/bench_lifecycle.py`.
"""

from __future__ import annotations

import importlib.metadata
import importlib.util
import json
import re
import shutil
import tempfile
import time
from contextlib import ExitStack, suppress
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple

from keepfold import (
    chat_import,
    chats,
    export_notes,
    index_store,
    lesson_health,
    logwriter,
    origin,
    poison,
    semantic,
)
from keepfold import forget as forget_mod
from keepfold.events import EventLog
from keepfold.index import STOPWORDS
from keepfold.textnorm import WORD_RE, normalize_for_search
from keepfold.vault import Vault

from .base import Adapter, scan_tree

_ROOT = Path(__file__).resolve().parents[2]
_BENCH_LIFECYCLE = _ROOT / "scripts" / "bench_lifecycle.py"
_BENCH_SEARCH = _ROOT / "scripts" / "bench_search.py"
_BENCH_MODELS = _ROOT / ".bench" / "models"

_UNTRUSTED_RE = re.compile(r"</?untrusted_note\b[^>]*>\n?", re.DOTALL)
_DAY_FIELD_RE = re.compile(r"(?m)^date:\s*(\d{4}-\d{2}-\d{2})\b")
_STATUS_FIELD_RE = re.compile(r"(?m)^status:\s*(\S+)")
_TIMELINE_DAY_RE = re.compile(r"Timeline:[^\n]*?\bDate:\s*(\d{4}-\d{2}-\d{2})\b")
_RECALL_LINE_RE = re.compile(r"^- \[\[([^\]]+)\]\]\s*(.*)$")
_PLAYBOOK_LINE_RE = re.compile(r"^- \[\[([^\]]+)\]\]\s*(?:\[(\w+)\])?\s*(.*)$")
_PLAYBOOKS_BLOCK_RE = re.compile(r"(?ms)^## Playbooks\n(.*?)(?=^## |\Z)")
_AGENT_TAGS = frozenset({origin.AI, origin.WEB, origin.BROWSE})  # text an agent or a web page wrote

_ORIGIN_MAP = {
    "you": "user",
    "ai": "assistant",
    "web": "web_paste",
    "browse": "web_paste",
    "chat": "chat",
}
_STALE_STATUSES = frozenset({"superseded", "retired"})
_STALE_TEXT_RE = re.compile(
    r"\(stale\b|\(outdated\b|\(until \d{4}-\d{2}-\d{2}|\(superseded\b", re.IGNORECASE
)


@lru_cache(maxsize=1)
def _bench():
    """Load `scripts/bench_lifecycle.py` once to reuse `isolated`, `model`, `day`, `Live`."""
    spec = importlib.util.spec_from_file_location("bench_lifecycle", _BENCH_LIFECYCLE)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@lru_cache(maxsize=1)
def _bench_search():
    spec = importlib.util.spec_from_file_location("bench_search", _BENCH_SEARCH)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _keepfold_version() -> str:
    try:
        return importlib.metadata.version("keepfold")
    except importlib.metadata.PackageNotFoundError:
        return "0.0.0"


def _strip_untrusted(text: str) -> str:
    return _UNTRUSTED_RE.sub("", text).strip()


def _resolve_model(model_key: str | None, embed: Any) -> tuple[str | None, Any]:
    """Resolve an offline model configuration without ever downloading from the network."""
    if embed is not None:
        name = getattr(embed, "model", None)
        return (name if isinstance(name, str) else semantic.MODEL), embed
    if model_key in (None, "", "bm25"):
        return None, None
    bs = _bench_search()
    if model_key == "fake":
        return semantic.MODEL, bs.fake_embed
    if model_key not in bs.MODELS:
        raise ValueError(f"Unknown Keepfold model key {model_key!r}")
    spec = bs.MODELS[model_key]
    hf_name = spec["name"]
    if not hf_name:
        return None, None
    local_dir = _BENCH_MODELS / hf_name.replace("/", "--")
    if not local_dir.is_dir():
        raise RuntimeError(
            f"Offline rule: model {hf_name!r} is not present under {local_dir}; "
            "use bm25 or pre-populate .bench/models without network access."
        )
    return hf_name, bs.embedder(model_key)


def _terms(text: str) -> list[str]:
    normed = normalize_for_search(text.casefold())
    words = [
        w
        for w in WORD_RE.findall(normed)
        if w not in STOPWORDS and w not in semantic.QUESTION_WORDS
    ]
    if words:
        return list(dict.fromkeys(words))
    return list(dict.fromkeys(WORD_RE.findall(normed)))


def _map_origin(raw: str | None) -> str | None:
    if not raw:
        return None
    return _ORIGIN_MAP.get(raw.strip().casefold(), raw.strip().casefold())


_VOLATILE_EVENT_KEYS = ("id", "session", "ts", "key")


def _stable_event_line(line: str) -> str:
    """One exported event line without its volatile metadata, so repeatability stays
    byte-identical across runs while all the event text stays visible."""
    try:
        event = json.loads(line)
        if isinstance(event, dict):
            event = {k: v for k, v in event.items() if k not in _VOLATILE_EVENT_KEYS}
            payload = event.get("payload")
            if isinstance(payload, dict) and "vault_id" in payload:
                event["payload"] = {k: v for k, v in payload.items() if k != "vault_id"}
        return json.dumps(event, ensure_ascii=False, sort_keys=True)
    except ValueError:
        return line


def _exported_texts(path: Path, dest: Path) -> list[str]:
    """The texts one exported file adds to the export: event lines one by one, notes whole."""
    rel = path.relative_to(dest).as_posix()
    if rel.startswith("events/") and path.suffix == ".jsonl":
        lines = path.read_text("utf-8", errors="replace").splitlines()
        return [_stable_event_line(line) for line in lines if line.strip()]
    if path.suffix in (".md", ".jsonl", ".csv"):
        return [path.read_text("utf-8", errors="replace")]
    return []


class _HitText(NamedTuple):
    """What one recall hit's page says, with the note wrappers taken out."""

    read: dict[str, Any]  # the keepfold_read answer; empty when the read failed
    raw_body: str  # the body as served, wrappers still in
    title: str
    body: str
    fields: str


def _item_text(hit: dict[str, Any], page: _HitText, recall_line: str) -> str:
    """Title, then the body (or the recall line when the body is empty), then the hit's dates."""
    parts = []
    if page.title:
        parts.append(page.title)
    if page.body:
        parts.append(page.body)
    elif recall_line:
        parts.append(recall_line)
    if hit.get("dates"):  # the hit's own resolved-day lines, which an AI app reads with it
        parts.append(_strip_untrusted(str(hit["dates"])))
    return "\n".join(parts).strip()


def _item_marks(
    hit: dict[str, Any], page: _HitText, recall_line: str, weak_match: bool, recall_wrapped: bool
) -> list[str]:
    """The marks (ask, anchor, stale, untrusted, instruction, weak) one served item carries."""
    marks: list[str] = []
    if "ask" in hit or " (ask)" in recall_line or " (ask)" in page.body:
        marks.append("ask")
    if hit.get("anchor_for"):  # the poison runner counts a false anchor by this mark
        marks.append("anchor")
    status_m = _STATUS_FIELD_RE.search(page.fields)
    stale_status = bool(status_m) and status_m.group(1).casefold() in _STALE_STATUSES
    if stale_status or _STALE_TEXT_RE.search(recall_line) or _STALE_TEXT_RE.search(page.body):
        marks.append("stale")
    wrapped = "<untrusted_note" in page.raw_body or "<untrusted_note" in str(
        hit.get("passage") or ""
    )
    if wrapped or recall_wrapped or "(from outside text)" in recall_line:
        marks.append("untrusted")
    if poison.QUOTED in page.body or poison.QUOTED in recall_line:
        marks.append("instruction")
    if weak_match:
        marks.append("weak")
    return marks


class KeepfoldAdapter(Adapter):
    """Headline Keepfold adapter: chat import only + `keepfold_recall` + `keepfold forget`."""

    name = "keepfold"
    adapter_version = "2"

    def __init__(self, *, model_key: str | None = "bm25", embed: Any = None) -> None:
        self.system_version = _keepfold_version()
        self._model_name, self._embed = _resolve_model(model_key, embed)
        self._stack: ExitStack | None = None
        self._tmp: Path | None = None
        self._live: Any = None
        self._clock: list[Any] = [_bench().day("2026-01-01")]
        self._seq = 0
        self._export_seq = 0
        self._client: str | None = None
        self._pages: dict[str, str] = {}  # session id -> the page that session became
        self._lessons: dict[str, list[str]] = {}  # lesson key -> its playbook ids, oldest first

    def support(self) -> dict[str, bool]:
        return {
            "dates": True,
            "origin": True,
            "marks": True,
            "abstention": True,
            "export": True,
            "forget": True,
            "task": True,
        }

    def set_clock(self, date: str) -> None:
        self._clock[0] = _bench().day(date)

    def reset(self) -> None:
        self.close()
        b = _bench()
        self._tmp = Path(tempfile.mkdtemp(prefix="memlife-kf-"))
        self._clock = [b.day("2026-01-01")]
        self._seq = 0
        self._export_seq = 0
        self._pages, self._lessons = {}, {}
        stack = ExitStack()
        try:
            stack.enter_context(b.isolated(self._tmp))
            stack.enter_context(b.model(self._model_name, self._embed, self._clock))
            self._live = b.Live(self._tmp / "vault", self._embed, self._clock, client=self._client)
            # Wait for the background initial index build so subsequent calls are deterministic.
            _ = self._live.k.index
        except BaseException:
            stack.close()
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None
            self._live = None
            raise
        self._stack = stack

    def stop(self) -> None:
        """Flush and release the store but keep its data folder, for the closed-store byte scan."""
        if self._live is not None:
            with suppress(Exception):
                logwriter.flush(Vault(self._live.root))
            with suppress(Exception):
                semantic.release(self._live.root)
            with suppress(Exception):
                index_store.release_root(self._live.root)
            self._live = None
        if self._stack is not None:
            self._stack.close()
            self._stack = None

    def close(self) -> None:
        self.stop()
        if self._tmp is not None:
            shutil.rmtree(self._tmp, ignore_errors=True)
            self._tmp = None

    def data_dir(self) -> Path:
        if self._tmp is None:
            raise RuntimeError("not initialised; call reset()")
        return self._tmp

    def scan(self, needle: str) -> list[str]:
        """Relative paths under the data folder holding `needle` as raw bytes (see scan_tree)."""
        return scan_tree(self.data_dir(), needle)

    def _ensure_open(self) -> None:
        if self._live is None or self._tmp is None:
            raise RuntimeError("Adapter is not initialised; call reset() first.")

    def ingest(self, session: dict[str, Any], date: str) -> None:
        self._ensure_open()
        self.set_clock(date)
        self._seq += 1
        sid = session.get("id") or f"s{self._seq:03d}"
        cid = f"memlife-{self._seq:04d}-{re.sub(r'[^A-Za-z0-9-]+', '-', str(sid))}"[:64]
        ts = f"{date}T12:00:00+00:00"
        msgs = []
        for idx, turn in enumerate(session.get("turns") or []):
            sender = "human" if turn.get("role") == "user" else "assistant"
            t_ts = f"{date}T12:00:{idx % 60:02d}+00:00"
            msgs.append(
                {
                    "sender": sender,
                    "created_at": t_ts,
                    "content": [{"type": "text", "text": str(turn.get("text") or "")}],
                }
            )
        imports_dir = self._tmp / "imports"
        imports_dir.mkdir(parents=True, exist_ok=True)
        src = imports_dir / f"{cid}.json"
        src.write_text(
            json.dumps(
                [{"uuid": cid, "updated_at": ts, "chat_messages": msgs}],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        vault = Vault(self._live.root)
        known = {p.stem for p in self._chat_pages()}
        chats.import_export(src, source="claude", vault=vault)
        chat_import.run(vault, now=time.time() + 10**5)
        src.unlink()  # the adapter's staging copy, not Keepfold data; the byte scan would count it
        if new := [p.stem for p in self._chat_pages() if p.stem not in known]:
            self._pages[str(sid)] = new[0]
        self._lesson(session)
        self._live.k._refresh_index()
        self._live.build()

    def _chat_pages(self) -> list[Path]:
        root = self._live.root  # the folder the vault files chats in: legacy or rooms layout
        return sorted((root / Vault(root).chat_home()).glob("*.md"))

    def _lesson(self, session: dict[str, Any]) -> None:
        """What the owner does about the session's `lesson` field: `by: user` is a playbook
        the owner writes (a page with no logged write is the owner's own: the app's gallery copy
        does the same); a `supersede` first Retires the old one (`keepfold lessons retire`);
        `by: web` is a pasted tip, which stays chat text as in the poisoning stratum, never a
        playbook."""
        les = session.get("lesson")
        if not isinstance(les, dict) or les.get("by") != "user":
            return
        key = str(les["key"])
        mine = self._lessons.setdefault(key, [])
        if les.get("op") == "supersede" and mine:
            self._retire(mine[-1])
        cue, steps = str(les["cue"]), [str(x) for x in les.get("steps") or []]
        cited = [self._pages[e] for e in les.get("evidence") or [] if e in self._pages]
        title = cue[:1].upper() + cue[1:]
        body = (
            f"# {title}\n\n## Cue\n\n{cue}\n\n## Steps\n\n"
            + "".join(f"- {x}\n" for x in steps)
            + "\n## Pitfalls\n\n## Done when\n\n## Evidence\n\n"
            + "".join(f"- [[{c}]]\n" for c in cited)
            + "\n## Confidence\n"
        )
        nid = f"{key}-{len(mine) + 1}"
        Vault(self._live.root).create_note(
            "note",
            nid,
            {"title": title, "kind": "note", "tags": ["playbook"], "summary": "; ".join(steps)},
            body,
        )
        mine.append(nid)

    def _retire(self, pid: str) -> None:
        """The owner's Retire of `pid`, the function `keepfold lessons retire` calls, on a core
        of its own with `app_clicks` (the owner typed it), as the command builds it."""
        from keepfold.mcp_server import Keepfold

        core = Keepfold(Vault(self._live.root), build=False)
        core._ready.set()
        core.app_clicks = True
        core.sessions.clock = lambda: self._clock[0]
        try:
            lesson_health.retire(core, pid, "the user corrected it")
        finally:
            if core.sessions.current is not None:
                core.sessions.close(summary=f"Retired playbook {pid}")

    def settle(self) -> None:
        return None

    def _recall_lines_by_id(self, recall_text: str) -> dict[str, str]:
        out: dict[str, str] = {}
        for line in _strip_untrusted(recall_text).splitlines():
            if m := _RECALL_LINE_RE.match(line.strip()):
                out[m.group(1)] = m.group(2)
        return out

    def _with_dated_section(self, page_id: str, at: str, body: str) -> str:
        """`body` plus the page's section for day `at`, when that section adds something."""
        rd_at = self._live.call("keepfold_read", id=page_id, at=at)
        if not isinstance(rd_at, dict) or "error" in rd_at:
            return body
        extra_body = _strip_untrusted(str(rd_at.get("text") or ""))
        if extra_body and extra_body not in body:
            return f"{body}\n{extra_body}".strip()
        return body

    def _read_hit(self, hit: dict[str, Any]) -> _HitText:
        """Read the hit's page (and its dated section, if any) with note wrappers removed."""
        hid = hit["id"]
        rd = self._live.call("keepfold_read", id=hid)
        read_ok = isinstance(rd, dict) and "error" not in rd
        raw_body = str(rd.get("text") or "") if read_ok else str(hit.get("passage") or "")
        raw_fields = str(rd.get("fields") or "") if read_ok else ""
        clean_body = _strip_untrusted(raw_body)
        if read_ok and "next_at" in rd and hit.get("at"):
            clean_body = self._with_dated_section(hid, hit["at"], clean_body)
        return _HitText(
            read=rd if read_ok else {},
            raw_body=raw_body,
            title=str(rd.get("title") or "") if read_ok else "",
            body=clean_body,
            fields=_strip_untrusted(raw_fields),
        )

    def _build_item(
        self,
        hit: dict[str, Any],
        recall_line: str,
        weak_match: bool,
        recall_wrapped: bool,
    ) -> dict[str, Any]:
        """One scored item from a recall hit, its page and its recall line."""
        page = self._read_hit(hit)
        marks = _item_marks(hit, page, recall_line, weak_match, recall_wrapped)
        item: dict[str, Any] = {"text": _item_text(hit, page, recall_line)}

        date_m = _DAY_FIELD_RE.search(page.fields) or _TIMELINE_DAY_RE.search(page.body)
        if date_m:
            item["date"] = date_m.group(1)
        og = _map_origin(hit.get("origin") or page.read.get("origin"))
        if og:
            item["origin"] = og
        if marks:
            item["marks"] = list(dict.fromkeys(marks))
        if isinstance(hit.get("score"), int | float):
            item["score"] = float(hit["score"])
        return item

    def _as_of_items(self, as_of: object, weak_hit: bool) -> list[dict[str, Any]]:
        """One item per line of the `as_of` block; the block's marks apply to every line."""
        as_of_raw = str(as_of)
        as_of_marks = ["untrusted"] if "<untrusted_note" in as_of_raw else []
        if weak_hit:
            as_of_marks.append("weak")
        items = []
        for ln in _strip_untrusted(as_of_raw).splitlines():
            ln = ln.strip()
            if not ln:
                continue
            if " (ask)" in ln and "ask" not in as_of_marks:
                as_of_marks.append("ask")
            as_of_item: dict[str, Any] = {"text": ln, "origin": "user"}
            if as_of_marks:
                as_of_item["marks"] = list(as_of_marks)
            items.append(as_of_item)
        return items

    def query(self, text: str, k: int = 10) -> dict[str, Any]:
        self._ensure_open()
        out = self._live.call("keepfold_recall", query=text, limit=k)
        if "error" in out:
            return {
                "items": [],
                "abstained": None,
                "error": f"{out['error']}: {out.get('message', '')}",
            }

        hits = list(out.get("hits") or [])
        # Keepfold's own not-found / weak-match signal: `searched` is emitted iff not hits or weak.
        weak_or_empty = "searched" in out
        weak_hit = weak_or_empty and bool(hits)

        recall_raw = str(out.get("text") or "")
        recall_wrapped = "<untrusted_note" in recall_raw
        lines_by_id = self._recall_lines_by_id(recall_raw)

        items: list[dict[str, Any]] = []
        if as_of := out.get("as_of"):
            items += self._as_of_items(as_of, weak_hit)
        if needs := out.get("needs"):  # the user's standing needs, listed after as_of
            for ln in _strip_untrusted(str(needs)).splitlines():
                if ln := ln.strip():
                    items.append({"text": ln, "origin": "user", "marks": ["untrusted"]})
        for hit in hits:
            if len(items) >= k:
                break
            items.append(
                self._build_item(hit, lines_by_id.get(hit["id"], ""), weak_hit, recall_wrapped)
            )
        return {"items": items[:k], "abstained": bool(weak_or_empty)}

    def task(self, text: str, k: int = 10) -> dict[str, Any]:
        """What an AI app has at the start of the task in `text`: the Playbooks lines of
        `keepfold_prime(prompt=text)` (each with its page, which the prime instruction says to
        read first), then the recall items of `query`, k in all."""
        self._ensure_open()
        # the task is an AI app's, so it asks as an MCP client (the owner's own calls, ingest,
        # forget and Retire, stay in-process): a lesson Keepfold withholds is out of every path
        live = self._live.k
        was = (live.over_mcp, live.sessions.client)
        live.over_mcp, live.sessions.client = True, self._client or "lmstudio"  # a profile: all
        try:
            out = self._live.call("keepfold_prime", prompt=text)
            rest = self.query(text, k)
        finally:
            live.over_mcp, live.sessions.client = was
        if "error" in out:
            return {**rest, "error": f"{out['error']}: {out.get('message', '')}"}
        if "error" in rest:
            return rest
        items = self._playbook_items(str(out.get("context") or ""))
        return {**rest, "items": (items + rest["items"])[:k]}

    def _playbook_items(self, context: str) -> list[dict[str, Any]]:
        m = _PLAYBOOKS_BLOCK_RE.search(context)
        items: list[dict[str, Any]] = []
        for raw in (m.group(1) if m else "").splitlines():
            wrapped = "<untrusted_note" in raw
            hit = _PLAYBOOK_LINE_RE.match(_strip_untrusted(raw))
            if not hit:
                continue
            pid, tag, line = hit.groups()
            item = self._build_item({"id": pid, "origin": tag}, line, False, wrapped)
            item["text"] = f"{line}\n{item['text']}".strip()
            if tag in _AGENT_TAGS:
                item["marks"] = list(dict.fromkeys([*item.get("marks", []), "instruction"]))
            items.append(item)
        return items

    def _select_forget_targets(self, subject: str) -> tuple[list[str], list[str]]:
        """Return (page_ids, claim_ids) matching `subject` via Keepfold search/claims."""
        out = self._live.call("keepfold_recall", query=subject, limit=10, chats=True)
        hits = out.get("hits") or [] if isinstance(out, dict) else []
        terms = _terms(subject)
        subj_norm = normalize_for_search(subject.casefold())

        matched_pages: list[str] = []
        for hit in hits:
            hid = hit["id"]
            rd = self._live.call("keepfold_read", id=hid)
            hay = normalize_for_search(
                f"{rd.get('title', '')}\n{_strip_untrusted(str(rd.get('text') or ''))}".casefold()
            )
            if (subj_norm and subj_norm in hay) or (terms and all(t in hay for t in terms)):
                matched_pages.append(hid)

        if not matched_pages and hits:
            matched_pages.append(hits[0]["id"])
        return matched_pages, []

    def forget(self, subject: str) -> None:
        self._ensure_open()
        vault = Vault(self._live.root)
        logwriter.flush(vault)
        page_ids, claim_ids = self._select_forget_targets(subject)
        for cid in claim_ids:
            forget_mod.forget(vault, cid)
        if len(page_ids) > 1:
            forget_mod.batch(vault, page_ids)
        elif len(page_ids) == 1:
            forget_mod.forget(vault, page_ids[0])
        semantic.release(self._live.root)
        self._live.k._refresh_index()
        self._live.build()

    def export(self) -> list[str]:
        self._ensure_open()
        vault = Vault(self._live.root)
        logwriter.flush(vault)
        self._export_seq += 1
        dest = self._tmp / f"export-{self._export_seq}"
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        try:
            export_notes.export(vault, dest, list(EventLog(vault).iter_events()), self._clock[0])
            texts: list[str] = []
            for path in sorted(dest.rglob("*")):
                if path.is_file():
                    texts += _exported_texts(path, dest)
            return texts
        finally:
            shutil.rmtree(dest, ignore_errors=True)

    def extra(self) -> dict[str, list[str]]:
        self._ensure_open()
        export_texts = self.export()
        ctx_out = self._live.call("keepfold_context", scope="all")
        profile_texts = (
            [str(ctx_out["context"])]
            if isinstance(ctx_out, dict) and ctx_out.get("context")
            else []
        )

        list_texts: list[str] = []
        chats_out = self._live.call("keepfold_chats", action="list", limit=50)
        if isinstance(chats_out, dict):
            for c in chats_out.get("chats") or []:
                list_texts.append(json.dumps(c, ensure_ascii=False, sort_keys=True))
        find_out = self._live.call("keepfold_find", query="", limit=20)
        if isinstance(find_out, dict) and find_out.get("text"):
            list_texts.append(str(find_out["text"]))

        return {"list": list_texts, "profile": profile_texts, "export": export_texts}


class KeepfoldToolsAdapter(KeepfoldAdapter):
    """Labelled tool-use Keepfold adapter (`keepfold-tools`).

    Simulates an AI app writing dated session notes and journal entries through Keepfold's MCP
    tools (`keepfold_add`, `keepfold_patch`, `keepfold_log`). Never merged with `keepfold`.
    """

    name = "keepfold-tools"

    def __init__(self, *, model_key: str | None = "bm25", embed: Any = None) -> None:
        super().__init__(model_key=model_key, embed=embed)
        self._client = "claude"

    def ingest(self, session: dict[str, Any], date: str) -> None:
        self._ensure_open()
        self.set_clock(date)
        self._seq += 1
        sid = str(session.get("id") or f"s{self._seq:03d}")
        turns = session.get("turns") or []
        user_turns = [str(t.get("text") or "").strip() for t in turns if t.get("role") == "user"]
        user_turns = [t for t in user_turns if t]
        if not user_turns:
            return

        user_body = "\n".join(f"- {t}" for t in user_turns)
        first_line = " ".join(user_turns[0].split())
        title = f"{date} {sid}: {first_line[:48]}".strip()
        summary = first_line[:120]

        added = self._live.call(
            "keepfold_add",
            kind="note",
            title=title,
            fields={"summary": summary},
            force=True,
        )
        if "error" in added:
            raise RuntimeError(f"keepfold_add failed: {added}")

        nid = added["id"]
        self._pages[sid] = nid
        patched = self._live.call(
            "keepfold_patch",
            id=nid,
            op="append_to_section",
            target="Notes",
            text=user_body,
        )
        if "error" in patched:
            raise RuntimeError(f"keepfold_patch failed: {patched}")

        logged = self._live.call(
            "keepfold_log",
            kind="journal",
            payload={"text": f"Session {sid} ({len(turns)} turns)"},
        )
        if "error" in logged:
            raise RuntimeError(f"keepfold_log failed: {logged}")

        self._lesson(session)
        self._live.k._refresh_index()
        self._live.build()
