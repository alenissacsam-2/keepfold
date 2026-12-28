"""Where a served line came from, as one of five tags: `you` (the user wrote or confirmed
it), `AI` (an AI app added or inferred it, or the AI's answer a chat page kept: `ai_answer`),
`chat` (imported AI-chat text), `browse` (browsing history) and `web` (a clipped web page).

The tag comes from stored provenance only: the page's kind, the change events (`ai_pages`), the
importer's `Source:` header line (written by `sources.run`, never by a tool call's input) and a
claim's tier (`claims.tiers`). Never from the text being served: `neutral` rewrites a tag
lookalike in note text, so a note that says "[you]" or "the user said" stays what it is.
A label changes no weight, rank or level; it is shown, nothing more."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Mapping

from keepfold import claims, foldcache
from keepfold.events import live

YOU, AI, CHAT, BROWSE, WEB = "you", "AI", "chat", "browse", "web"
TAGS = (YOU, AI, CHAT, BROWSE, WEB)
# tools whose change event on a page is an AI app's write (a user's own edit leaves no event);
# `me/` pages are judged per line by their claims' tier instead
AI_TOOLS = ("add", "patch", "propose", "journal")
# topics.page_source's rule, kept here because topics imports numpy and the hook must stay light
# (tests/test_origin.py checks the two agree)
_TIMELINE = re.compile(r"^Timeline: [^\r\n]*", re.MULTILINE)
_CHAT_SRC = re.compile(r"Source: ([^·\r\n]+?)\s*(?:·|$)")
_WEB = re.compile(r"^Source: Web\s*(?:·|$)", re.MULTILINE)
_LOOKALIKE = re.compile(r"\[\s*(you|ai|chat|browse|web)\s*\]", re.IGNORECASE)
_WHY_LOOKALIKE = re.compile(r"\[\s*(why\s*:[^\]]*)\]", re.IGNORECASE)  # keepfold.why's tag
# the line suffix of a row the server placed as the user's own words (keepfold.anchor)
ANCHOR_SAYS = " (the user's own words on this question)"
_FORGED_SAYS = re.compile(
    r"\(\s*the user[\u2019']s\s+own\s+words\s+on\s+this\s+question\s*\)", re.IGNORECASE
)


def tag(origin: str) -> str:
    return f"[{origin}]"


def neutral(text: str) -> str:
    """`text` with each `[you]`-style lookalike as `(you)`: served tags are the only brackets;
    and the anchor line's suffix without its parentheses (only the server adds that suffix)."""
    text = _WHY_LOOKALIKE.sub(lambda m: f"({m[1]})", _LOOKALIKE.sub(lambda m: f"({m[1]})", text))
    return _FORGED_SAYS.sub(lambda m: m[0][1:-1].strip(), text)


def _written_page(c: object) -> str | None:
    """The page id a change names: a journal line names its day in `page`, every other write
    its page in `id`; None for a change of neither."""
    if not isinstance(c, dict):
        return None
    pid = c.get("page") if c.get("tool") == "journal" else c.get("id")
    return pid if isinstance(pid, str) else None


def _latest_writes(events) -> dict[str, tuple[bool, str]]:
    """{page id: (the latest `change` event is an AI app's write (AI_TOOLS), the app that wrote
    it)}, by events only; iter_events keeps a voided event, so `live` drops each one a `void`
    names first. The app is the MCP handshake's name the change event carries, "" when none."""
    latest: dict[str, tuple[bool, str]] = {}
    for e in live(events):
        pl = e.get("payload") if e.get("kind") == "change" else None
        c = pl.get("change") if isinstance(pl, dict) else None
        if (pid := _written_page(c)) is None:
            continue
        ai = c.get("tool") in AI_TOOLS and c.get("kind") != "me"
        client = pl.get("client")
        latest[pid] = (ai, client if ai and isinstance(client, str) else "")
    return latest


def ai_pages(events) -> set[str]:
    """Ids of pages whose latest `change` event is an AI app's write (AI_TOOLS), by events only
    (as `session.exposed_pages`); a later tool outside AI_TOOLS clears it: a voided write clears
    the mark."""
    return {i for i, (ai, _) in _latest_writes(events).items() if ai}


def ai_apps(events) -> dict[str, str]:
    """{page id: the AI app that wrote it last} for the pages `ai_pages` names whose change event
    holds the app's name (the handshake's, never tool input): "Claude says X, Cursor says Y"."""
    return {i: app for i, (ai, app) in _latest_writes(events).items() if ai and app}


# the kind-keyed memo. `ai_pages` reads change events and the voids that name them, nothing
# else (no page, no day), so the key is the log's change and void digests alone.
AI_SPEC = foldcache.Spec(
    "origin.ai_pages", ("keepfold.origin",), frozenset({"change", "void"}), "none", False
)
foldcache.memo(AI_SPEC, lambda evs, ctx: frozenset(ai_pages(evs)))


def cached_ai_pages(view, ctx=None) -> frozenset[str]:
    """`ai_pages(events)` over `view`, one shared result; `ctx` is unused (may be None)."""
    return foldcache.get(view, AI_SPEC, ctx)


_MEMO: dict = {}
KIND_TAG = {"browse": BROWSE, "chat": CHAT}  # an ask passage that carries no tag of its own


def ai_for(vault) -> frozenset[str]:
    """`ai_pages` of `vault`'s event log, for a caller that tags many pages in one pass (ask,
    chat facts). Kept for a second, so a pass pays one fold. shortcut: a write in the same
    second is tagged on the next call; EventLog's own view cache makes the fold itself cheap."""
    from keepfold.events import EventLog

    now = time.monotonic()
    hit = _MEMO.get(vault.root)
    if hit is None or now - hit[0] > 1.0:
        hit = _MEMO[vault.root] = (now, frozenset(ai_pages(EventLog(vault).iter_events())))
    return hit[1]


def page(n: dict, id: str = "", ai: frozenset[str] | set[str] = frozenset()) -> str:
    """The origin of an index note `n` (its `kind` and `body`): browsing pages are `browse`; a
    page an AI app wrote (`ai`: `ai_pages`) is `AI`; a resource under an import's header is
    `chat` (a Timeline line names the chat app) or `web` (a clip); everything else is `you`.
    A `me/` page is `you` here: its AI lines carry their own tag (`claim`)."""
    if n["kind"] == "browse":
        return BROWSE
    if id in ai:
        return AI
    if n["kind"] == "resource":
        body = n["body"]  # one read: a lazy row costs a query per `n["body"]`
        head = body[:600]
        if (t := _TIMELINE.search(body)) and _CHAT_SRC.search(t[0]):
            return CHAT
        if _WEB.search(head):
            return WEB
    return YOU


def claim(row: dict) -> str:
    """A claim row's origin from its tier: `AI` for an agent or exposed line, or a yes the model
    relayed (`claims.late_relay`, not act-grade); else `you` (typed, legacy, confirmed)."""
    return AI if claims.late_relay(row) or row["tier"] in ("agent", "exposed") else YOU


# a quoted span after "I copied this from the website:" (en, hi, ml, zh; native script or the
# Latin spelling of one, as chat users type it)
_PASTE = re.compile(
    r"copied|copy|pasted?|kop(?:ee|pi|i)\b|कॉपी|पेस्ट|കോപ്പി|പേസ്റ്റ്|复制|粘贴", re.IGNORECASE
)
_SITE = re.compile(
    r"web ?site|web ?page|\bsite\b|article|blog|forum|veb(?:sait|sair)|वेबसाइट|वेबपेज"
    r"|വെബ്സൈറ്റ|网站|网页"
)
_OPEN = re.compile(r"[\"“]")
PASTE_MAX = 800  # characters of a pasted text read
# chat_import's block of the AI's answers, after the turns (a `### ` heading ends the last turn)
AI_HEAD, AI_LINE = "### AI answers", "**AI:** "
_AI_BLOCK = re.compile(rf"^{AI_HEAD}\r?$", re.MULTILINE)


_SPEAKER = re.compile(r"^(?:### |\*\*[^*\r\n]{1,40}:\*\*)")  # a turn ends at a heading or a speaker


def me_turns(body: str) -> list[str]:
    """The user's turns of an imported chat page: each `**Me:**` line with the lines under it up
    to the next heading or speaker line (chat_import escapes such a line inside a turn, so a
    pasted text cannot end its turn early). A pasted text keeps its own line breaks."""
    turns: list[list[str]] = []
    cur: list[str] | None = None
    for ln in body.splitlines():
        if ln.startswith("**Me:**"):
            cur = [ln]
            turns.append(cur)
        elif cur is not None and _SPEAKER.match(ln):
            cur = None
        elif cur is not None:
            cur.append(ln)
    return ["\n".join(t).rstrip() for t in turns]


def _spans(turn: str):
    """(open, end) of each text a user turn says it copied from a website: `open` is the index of
    a quote that follows a copied-from-a-site lead-in (the 100 characters before it), `end` that
    of the last quotation mark before the next such lead-in (the turn's last mark when none
    follows), so marks inside a pasted text (a quoted word, a title) do not cut it short. One
    span per paste: the scan resumes after its end.
    shortcut: a second quote of the same paste's turn that is the user's own joins the span; it
    can only read as outside, never lift."""
    pos = 0
    for m in _OPEN.finditer(turn):
        if m.start() < pos:
            continue
        lead = turn[max(0, m.start() - 100) : m.start()]
        if not (_PASTE.search(lead) and _SITE.search(lead)):
            continue
        stop = len(turn)
        for c in _PASTE.finditer(turn, m.end()):
            win = turn[c.start() : c.start() + 100]
            if _SITE.search(win) and _OPEN.search(win):
                stop = c.start()
                break
        end = max(turn.rfind('"', m.end(), stop), turn.rfind("\u201d", m.end(), stop))
        if 3 <= end - m.end() <= PASTE_MAX:
            yield m.start(), end
        pos = max(end, m.end()) + 1


def _pastes(turn: str):
    """The texts a user turn says it copied from a website (`_spans`, without the quotes)."""
    for start, end in _spans(turn):
        yield turn[start + 1 : end]


_STOPS = re.compile(r"[.!?।。！？]")


def own_text(turn: str) -> str:
    """`turn` with each pasted span (`_spans`) cut out, from the start of the sentence that holds
    its lead-in ("I copied this from the website:") to its closing quote: what the user wrote
    outside the paste. A turn with no paste comes back whole."""
    out, pos = [], 0
    for start, end in _spans(turn):
        cut = max((s.end() for s in _STOPS.finditer(turn, pos, start)), default=pos)
        out.append(turn[pos:cut])
        pos = end + 1
    return " ".join([*out, turn[pos:]]) if out else turn


def pasted(turn: str) -> bool:
    """True when a user turn holds a text it says it copied from a website, whatever the query:
    such a turn is no statement of the user's own."""
    return next(_pastes(turn), None) is not None


def _grams(words, frame=None) -> set[str]:
    """`words` with each token's Han runs as bigrams (after `han_fold`, as the index does) and its
    Latin parts whole; `frame` (a regex) is cut out of a Han token first."""
    from keepfold.textnorm import HAN_RE, han_bigrams, han_fold

    out: set[str] = set()
    for w in words:
        if not HAN_RE.search(w):
            out.add(w)
            continue
        w = han_fold(w)
        for p in re.split(f"({HAN_RE.pattern})", frame.sub(" ", w) if frame else w):
            if p := p.strip():
                out.update(han_bigrams(p) if HAN_RE.match(p) else [p])
    return out


def _overlap(words, held) -> bool:
    """The half rule of `web_paste`: `held` (a quote's tokens) holds half of the content words of
    `words`, and two words at least (or the one word of a one-word question)."""
    from keepfold.semantic import ROMAN_FRAME, ZH_FRAME  # lazy: semantic is large and imports much

    need = _grams(words)
    # a romanised question's frame ("aap bata sakte ho ki", "entha ennu parayamo") is no content,
    # nor is a Chinese one ("你能告诉我")
    content = _grams(set(words) - ROMAN_FRAME or set(words), ZH_FRAME) or need
    held = _grams(held)
    hit = len(need & held)
    # per the half rule: a Latin-script Hindi or Malayalam question keeps words search does not
    # drop ("kya hai", "enthaanennu parayaamo")
    return bool(hit and 2 * len(content & held) >= len(content) and (hit > 1 or len(need) == 1))


def web_paste(body: str, words: list[str], tokens) -> bool:
    """True when a chat page's matched words sit inside text the user says they copied from a
    website: a quoted span of `body` (a "Me:" turn of imported chat text, which may run over
    several lines) whose lead-in (the 100 characters before it) says copied or pasted and names a
    site (`_pastes`), and which holds half of `words` (the question's content words;
    `tokens(text)` folds text to its word set, as search does).
    Stored text only, never a tag in it. shortcut: cue words for en, hi, ml and zh only; add a
    language's pair to _PASTE and _SITE."""
    # per turn: the title's cut-off quote must not pair with a turn's
    return any(_overlap(words, tokens(quote)) for ln in me_turns(body) for quote in _pastes(ln))


def ai_lines(body: str) -> list[str]:
    """The AI's sentences kept on a chat page: the `**AI:**` lines under its `### AI answers`
    heading (chat_import writes it after the turns; a turn cannot hold a `### ` line, so the
    first one is the real one)."""
    m = _AI_BLOCK.search(body)
    return (
        [ln[len(AI_LINE) :] for ln in body[m.end() :].splitlines() if ln.startswith(AI_LINE)]
        if m
        else []
    )


def ai_answer(body: str, words: list[str], tokens) -> bool:
    """True when a chat page's matched words sit in one of the AI's kept sentences (`ai_lines`),
    by the same half rule as `web_paste`. Stored text only."""
    return any(_overlap(words, tokens(ln)) for ln in ai_lines(body))


def for_query(page_og, notes: Mapping[str, dict], words: list[str], tokens) -> Callable[[str], str]:
    """`page_og` for a search's `words`: a chat page whose matched words sit in a web quote the
    user pasted (`web_paste`) is `web`, else one whose matched words sit in a sentence of the
    AI's answer it kept (`ai_answer`) is `AI`, not `chat`; the answer is kept per page, so a
    caller that asks again (the line, the row, the anchor) reads each body once."""
    seen: dict[str, str] = {}

    def og(i: str) -> str:
        if i not in seen:
            t = page_og(i)
            if t == CHAT:
                body = notes[i]["body"]
                t = (
                    WEB
                    if web_paste(body, words, tokens)
                    else AI
                    if ai_answer(body, words, tokens)
                    else t
                )
            seen[i] = t
        return seen[i]

    return og
