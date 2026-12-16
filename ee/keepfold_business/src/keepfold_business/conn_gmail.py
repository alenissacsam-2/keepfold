"""The Gmail connector (R49, plan 2.5): the mailboxes an admin lists, read through a service account
with domain-wide delegation (`conn_google.Google`), mirrored under the mailbox's own sharing (its
owner and the delegates the owner accepted), failing closed.

What it mirrors: one item per thread, key `thread:<Directory user id>:<threadId>`, scope
`mbox:<Directory user id>` (the mailbox). Only the mailboxes in `mailboxes` (1 to 50 email
addresses); one that the Directory does not list as an active user is not mirrored and its items go.
At most `max_threads` threads per mailbox (the newest). A thread that has ANY message labelled
SPAM, TRASH, DRAFT or CHAT is not mirrored (a thread that gains such a label is deleted), nor one
that lost all its messages. Text comes from `text/plain` parts; an HTML-only part is reduced to its
text; attachments are never read. Every item's origin is `external`: a `From` header can be forged.

Who may read a mailbox (the ACL): `u:<Directory user id>` of the owner, plus each delegate from
`users.settings.delegates.list` whose `verificationStatus` is exactly `accepted` and whose email is
an active user of the Directory snapshot (an external, pending, rejected, expired or unknown
delegate grants nothing; Gmail allows 1000 delegates and `delegates.list` has no paging, so a
longer list is refused as not one Gmail sends). Admin access to a mailbox is not mirrored.
`public` is never set. A delegate removed upstream loses the mail at the next ACL pass; a mailbox
removed from config is gone (the scopes pass) and its items are deleted.

Auth: the helper's service account, one delegated token per mailbox (the subject is its owner).
Reads use `gmail.readonly`. The delegate list asks for `gmail.readonly` first; only when Gmail
refuses that does it ask for `gmail.settings.basic` (the one scope the helper allows that is not
read-only, used for no other call and never with a method but GET). Nothing is written upstream.

Sync: the scopes pass lists the resolved mailboxes. Changes: per mailbox, a first pass lists the
newest threads (`threads.list`, spam and trash left out) while the `historyId` taken BEFORE the
listing is kept, then `history.list` from it (messageAdded, messageDeleted, labelAdded,
labelRemoved). The cursor is JSON, one entry per mailbox. A history id that is too old (Gmail
answers 404) starts that mailbox over with a new listing: it never means the mailbox is gone, and
nothing is deleted by it (the daily reconcile removes what the listing no longer holds). A history
page that names more threads than a changes page holds starts the mailbox over too. Every thread a
change names is fetched again, so a trash, a delete or a new label deletes the item at once.
Reconcile: a mailbox's key list is its newest `max_threads` threads (not spam or trash).

Rate limits: Gmail answers with a 429 or a 403 whose body names a rate reason (X2,
`conn_google.limited`). `getProfile` returns no immutable id, so ids come from the Directory.

shortcut: a changes page costs one `threads.get` per thread; a mailbox of 2000 threads takes
about four 600-request turns, during which the ACL pass waits.
shortcut: history is "typically" kept a week; a mailbox idle longer is listed again, and a thread
trashed meanwhile is removed by the next reconcile (default daily), not at once.

Gmail's docs read for this module (10 Dec 2026):
- https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.threads/list
- https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.threads/get
- https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.history/list
- https://developers.google.com/workspace/gmail/api/reference/rest/v1/users.settings.delegates/list
- https://developers.google.com/workspace/gmail/api/guides/sync
- https://developers.google.com/workspace/gmail/api/auth/scopes
- https://developers.google.com/workspace/gmail/api/reference/quota

Every upstream string is untrusted: the framework strips and caps it. Errors are reason words; this
module never logs and never formats a URL, a token, an address or an answer into a message."""

from __future__ import annotations

import base64
import binascii
import codecs
import json
import re
from datetime import UTC, datetime
from email.utils import parseaddr
from html.parser import HTMLParser
from urllib.parse import quote, urlencode

from keepfold_business import conn, conn_google
from keepfold_business.conn_answer import digest_of, json_object, load_cursor
from keepfold_business.conn_google import Google
from keepfold_business.conn_sync import Denied, NotFound, SyncError

API = "https://gmail.googleapis.com/gmail/v1/users/me"
HOSTS = (*conn_google.HOSTS, "gmail.googleapis.com")
LIST_PAGE = 500  # threads.list's largest page
MAX_PAGES = 200  # a list longer than this many pages is an error, never a silent cut
MAX_DELEGATES = 1000  # Gmail's cap since Jan 2021 (the API guide still says 25); no paging
EXCLUDED = frozenset({"SPAM", "TRASH", "DRAFT", "CHAT"})
HISTORY_TYPES = ("messageAdded", "messageDeleted", "labelAdded", "labelRemoved")
MAX_PARTS, MAX_DEPTH = 200, 20  # a MIME tree this big is cut: only its text parts matter
MSG_CAP, BODY_CAP = 100_000, 400_000  # characters kept per message and per thread

BOX_RE = re.compile(r"mbox:([A-Za-z0-9._@+=\-]{1,128})")
KEY_RE = re.compile(r"thread:([A-Za-z0-9._@+=\-]{1,128}):([A-Za-z0-9_\-]{1,64})")
THREAD_RE = re.compile(r"[A-Za-z0-9_\-]{1,64}")
HID_RE = re.compile(r"\d{1,20}")
TOKEN_RE = re.compile(r"[\x21-\x7e]{1,512}")
CHARSET_RE = re.compile(r"charset=\"?([A-Za-z0-9_.:\-]{1,40})", re.IGNORECASE)


# ---- config ------------------------------------------------------------------------------------

OWN = conn_google.ACCOUNT_KEYS | {"mailboxes", "max_threads"}


def check(rest: dict) -> dict:
    """The kind's own keys: the service account (`conn_google.check_account`), `mailboxes` (1 to 50
    email addresses, required: no mailbox listed, nothing mirrored) and `max_threads` (up to 20000
    per mailbox)."""
    if set(rest) - OWN:
        raise ValueError("unknown setting")
    out = conn_google.check_account(
        {k: v for k, v in rest.items() if k in conn_google.ACCOUNT_KEYS}
    )
    boxes = rest.get("mailboxes")
    if (
        not isinstance(boxes, list)
        or not 1 <= len(boxes) <= 50
        or not all(isinstance(b, str) and conn_google.EMAIL_RE.fullmatch(b.lower()) for b in boxes)
    ):
        raise ValueError("mailboxes is a list of 1 to 50 email addresses")
    out["mailboxes"] = sorted({b.lower() for b in boxes})
    out["max_threads"] = conn._int("max_threads", rest.get("max_threads", 2000), 1, 20_000)
    return out


def make(cfg: dict) -> Gmail:
    return Gmail(cfg)


# ---- small parsers -------------------------------------------------------------------------------


def _hid(v) -> str:
    if not isinstance(v, str) or not HID_RE.fullmatch(v):
        raise SyncError("bad_answer")
    return v


def _tid(v) -> str:
    if not isinstance(v, str) or not THREAD_RE.fullmatch(v):
        raise SyncError("bad_answer")
    return v


def _mailbox_place(v: dict) -> dict | None:
    """One mailbox's saved place (a history id and page token, or the id taken before a listing
    with the page token and the count so far), or None when it is not one."""
    h, i, t, n = v.get("h"), v.get("i"), v.get("t"), v.get("n")
    t = t if isinstance(t, str) and TOKEN_RE.fullmatch(t) else ""
    if isinstance(h, str) and HID_RE.fullmatch(h):
        return {"h": h, "t": t}
    if isinstance(i, str) and HID_RE.fullmatch(i):
        return {
            "i": i,
            "t": t,
            "n": n if isinstance(n, int) and not isinstance(n, bool) and n >= 0 else 0,
        }
    return None


def _cursor(raw, boxes) -> dict:
    """`{"p": position in this round, "m": {mailbox: {"h": history id, "t": page token} | {"i":
    history id taken before the listing, "t": page token, "n": threads listed so far}}}`. Anything
    odd is dropped, which only starts that mailbox over."""
    d = load_cursor(raw)
    out: dict = {}
    for k, v in (d["m"] if isinstance(d.get("m"), dict) else {}).items():
        if k in boxes and isinstance(v, dict) and (place := _mailbox_place(v)) is not None:
            out[k] = place
    return {
        "p": d["p"] if isinstance(d.get("p"), int) and not isinstance(d["p"], bool) else 0,
        "m": out,
    }


class _Html(HTMLParser):
    """An HTML-only part reduced to its text: no script or style, a line break at a block."""

    BLOCK = frozenset(
        {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "table"}
    )

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def _html_text(s: str) -> str:
    p = _Html()
    p.feed(s[: MSG_CAP * 2])
    p.close()
    text = re.sub(r"[ \t\r\f\v]+", " ", "".join(p.out))
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _header(part: dict, name: str) -> str:
    rows = part.get("headers")
    for h in rows if isinstance(rows, list) else ():
        if (
            isinstance(h, dict)
            and isinstance(h.get("name"), str)
            and h["name"].lower() == name
            and isinstance(h.get("value"), str)
        ):
            return h["value"]
    return ""


def _decode(part: dict) -> str | None:
    """A leaf's text: its base64url body in the part's charset (utf-8 when unknown), else None."""
    body = part.get("body")
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, str):
        return None
    try:
        raw = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    except binascii.Error, ValueError:
        return None
    m = CHARSET_RE.search(_header(part, "content-type"))
    try:
        enc = codecs.lookup(m[1]).name if m else "utf-8"
    except LookupError:
        enc = "utf-8"
    return raw.decode(enc, "replace")[:MSG_CAP]


def _texts(part, budget: list[int], depth: int = 0) -> list[str]:
    """The text of a MIME tree: `text/plain` leaves, an HTML leaf only when its
    `multipart/alternative` has no plain text, attachments never."""
    budget[0] -= 1
    if not isinstance(part, dict) or depth > MAX_DEPTH or budget[0] < 0:
        return []
    mime = part.get("mimeType")
    body = part.get("body")
    if part.get("filename") or (isinstance(body, dict) and body.get("attachmentId")):
        return []  # an attachment
    kids = part.get("parts")
    if isinstance(kids, list):
        got = [_texts(k, budget, depth + 1) for k in kids]
        if mime == "multipart/alternative":
            return _pick_alternative(kids, got)
        return [t for g in got for t in g]
    return _leaf_text(part, mime)


def _pick_alternative(kids: list, got: list[list[str]]) -> list[str]:
    """The text of a `multipart/alternative`: its plain leaves, else the first text of the rest."""
    plain = [
        g
        for k, g in zip(kids, got, strict=False)
        if isinstance(k, dict) and k.get("mimeType") == "text/plain" and g
    ]
    if plain:
        return [t for g in plain for t in g]
    return [t for g in got for t in g[:1]][:1] if any(got) else []


def _leaf_text(part: dict, mime) -> list[str]:
    """The text of a `text/plain` or `text/html` leaf (HTML reduced to text); nothing for others."""
    if mime == "text/plain":
        t = _decode(part)
    elif mime == "text/html":
        t = _decode(part)
        t = _html_text(t) if t is not None else None
    else:
        t = None
    return [t] if t and t.strip() else []


def _thread_parts(msgs: list) -> tuple[list[str], str] | None:
    """`("From: ..." text of each message, newest time)` of a thread; None when any message may
    not be mirrored (unreadable, or labelled spam, trash, draft or chat)."""
    parts, when, budget = [], "", [MAX_PARTS]
    for msg in msgs:
        labels = msg.get("labelIds", []) if isinstance(msg, dict) else None
        if (
            not isinstance(labels, list)
            or not all(isinstance(x, str) for x in labels)
            or EXCLUDED & set(labels)
        ):
            return None
        pl = msg.get("payload")
        texts = _texts(pl, budget) if isinstance(pl, dict) else []
        sender = parseaddr(_header(pl, "from") if isinstance(pl, dict) else "")[1]
        parts.append(f"From: {sender}\n" + "\n".join(texts))
        when = max(when, _when(msg.get("internalDate")))
    return parts, when


def _when(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError, TypeError, OverflowError, OSError:
        return ""


# ---- the connector ---------------------------------------------------------------------------


class Gmail(conn_google.GoogleHooks):  # no `members`: a Gmail ACL has no group grant
    kind = "gmail"

    def __init__(self, cfg: dict):
        self.cid, self.g = cfg["cid"], Google(cfg)
        self.mailboxes = tuple(sorted(cfg["mailboxes"]))
        self.max_threads = cfg.get("max_threads", 2000)

    def hosts(self) -> tuple[str, ...]:
        return HOSTS

    # -- calls

    def _boxes(self, http) -> tuple[object, dict[str, str]]:
        """The Directory snapshot and the listed mailboxes it knows as active users, by Directory
        user id. A mailbox it does not know is simply not here: nothing of it is mirrored."""
        snap = self.g.snapshot(http)
        return snap, {i: e for e in self.mailboxes if (i := snap.user_id(e))}

    def _get(self, http, email: str, path: str, q: list | dict, scopes=conn_google.GMAIL_READ):
        url = f"{API}/{path}" + (f"?{urlencode(q, doseq=True)}" if q else "")
        return self.g.request(http, url, scopes=scopes, subject=email)[2]

    def _threads(self, http, email: str, token: str, size: int) -> tuple[list[str], str]:
        """One page of `threads.list`, newest first, no spam or trash, none with a draft or a
        chat: its thread ids and the next page token ("" at the end)."""
        q = {
            "maxResults": size,
            "includeSpamTrash": "false",
            "q": "-in:drafts -in:chats",
            "fields": "nextPageToken,threads(id)",
            **({"pageToken": token} if token else {}),
        }
        d = json_object(self._get(http, email, "threads", q))
        rows = d.get("threads", [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise SyncError("bad_answer")
        nxt = d.get("nextPageToken") or ""
        if nxt and not (isinstance(nxt, str) and TOKEN_RE.fullmatch(nxt)):
            raise SyncError("bad_answer")
        return [_tid(r.get("id")) for r in rows], nxt

    # -- the mailboxes

    def scopes(self, http) -> list[tuple[str, bool]]:
        return [(f"mbox:{i}", False) for i in sorted(self._boxes(http)[1])]

    def _box(self, http, scope: str) -> tuple[str, str]:
        """`(Directory user id, email)` of a listed mailbox, else the scope is gone."""
        m = BOX_RE.fullmatch(scope) if isinstance(scope, str) else None
        email = self._boxes(http)[1].get(m[1]) if m else None
        if email is None:
            raise NotFound
        return m[1], email

    def keys(self, http, scope: str) -> list[str]:
        dirid, email = self._box(http, scope)
        out: list[str] = []
        token = ""
        for _ in range(MAX_PAGES):
            ids, token = self._threads(http, email, token, LIST_PAGE)
            out += [f"thread:{dirid}:{t}" for t in ids]
            if not token or len(out) >= self.max_threads:
                return out[: self.max_threads]
        raise SyncError("too_many_pages")

    # -- who may read

    def acl(self, http, scope: str, etag: str | None) -> conn.Acl:
        dirid, email = self._box(http, scope)
        snap = self._boxes(http)[0]
        readers = {conn.principal(self.cid, "u", dirid)}
        rows = self._delegates(http, email)
        for r in rows:
            if (
                isinstance(r, dict)
                and r.get("verificationStatus") == "accepted"
                and (uid := snap.user_id(r.get("delegateEmail")))
            ):
                readers.add(conn.principal(self.cid, "u", uid))
        digest = digest_of(*sorted(readers))
        if digest == etag:
            raise conn.Unchanged
        return conn.Acl(scope, frozenset(readers), False, digest)

    def _delegates(self, http, email: str) -> list:
        """The mailbox's delegates, or the call raises. `gmail.readonly` first; Gmail's refusal of
        it (a 403) is the only reason to ask for `gmail.settings.basic`, and then only for this
        one GET."""
        try:
            raw = self._get(http, email, "settings/delegates", {}, conn_google.GMAIL_READ)
        except Denied as e:
            if e.reason != "denied":
                raise
            raw = self._get(http, email, "settings/delegates", {}, conn_google.GMAIL_SETTINGS)
        rows = json_object(raw).get("delegates", [])
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise SyncError("bad_answer")
        if len(rows) > MAX_DELEGATES:
            raise SyncError("too_many_delegates")
        return rows

    # -- changes

    def changes(self, http, cursor: str | None, limit: int):
        """One step of one mailbox per call, mailboxes in id order: its first listing, a page of
        its history, or a restart. The cursor is JSON, see `_cursor`."""
        boxes = self._boxes(http)[1]
        order = sorted(boxes)
        st = _cursor(cursor, boxes)
        if not order:
            return [], json.dumps({"p": 0, "m": {}}), False
        pos = st["p"] if 0 <= st["p"] < len(order) else 0
        dirid = order[pos]
        email, ms = boxes[dirid], st["m"].setdefault(dirid, {})
        if "h" in ms:
            got, done = self._tail(http, dirid, email, ms, limit)
        elif "i" in ms:
            got, done = self._first(http, dirid, email, ms, limit)
        else:  # the history id comes BEFORE the listing, so a change in between is replayed
            d = json_object(self._get(http, email, "profile", {"fields": "historyId"}))
            ms.update(i=_hid(d.get("historyId")), t="", n=0)
            got, done = [], False
        pos += done
        more = pos < len(order)
        st["p"] = pos if more else 0
        return got, json.dumps(st, separators=(",", ":"), sort_keys=True), more

    def _first(self, http, dirid: str, email: str, ms: dict, limit: int):
        room = self.max_threads - ms["n"]
        ids, nxt = self._threads(http, email, ms["t"], max(1, min(LIST_PAGE, limit, room)))
        ids = ids[:room]
        out = [conn.Change(f"thread:{dirid}:{t}", f"mbox:{dirid}") for t in ids]
        ms["n"] += len(ids)
        if nxt and ms["n"] < self.max_threads:
            ms["t"] = nxt
            return out, False
        h = ms["i"]
        ms.clear()
        ms["h"], ms["t"] = h, ""
        return out, True

    def _tail(self, http, dirid: str, email: str, ms: dict, limit: int):
        q = [
            ("startHistoryId", ms["h"]),
            ("maxResults", limit),
            *(("historyTypes", t) for t in HISTORY_TYPES),
            (
                "fields",
                "nextPageToken,historyId,history(messages(threadId),"
                "messagesAdded(message(threadId)),messagesDeleted(message(threadId)),"
                "labelsAdded(message(threadId)),labelsRemoved(message(threadId)))",
            ),
        ]
        if ms["t"]:
            q.append(("pageToken", ms["t"]))
        try:
            d = json_object(self._get(http, email, "history", q))
        except NotFound:  # the history id is too old: list the mailbox again, delete nothing
            ms.clear()
            return [], False
        threads = self._named(d.get("history", []))
        if len(threads) > limit:  # more than a changes page holds: a new listing covers them
            ms.clear()
            return [], False
        nxt = d.get("nextPageToken")
        if nxt:
            if not (isinstance(nxt, str) and TOKEN_RE.fullmatch(nxt)):
                raise SyncError("bad_answer")
            ms["t"] = nxt
            done = False
        else:
            ms["h"], ms["t"], done = _hid(d.get("historyId")), "", True
        return [conn.Change(f"thread:{dirid}:{t}", f"mbox:{dirid}") for t in threads], done

    @staticmethod
    def _named(rows) -> list[str]:
        """Every thread id a page of history records names, sorted."""
        if not isinstance(rows, list):
            raise SyncError("bad_answer")
        out: set[str] = set()
        for r in rows:
            if not isinstance(r, dict):
                raise SyncError("bad_answer")
            msgs = list(r.get("messages") or [])
            for k in ("messagesAdded", "messagesDeleted", "labelsAdded", "labelsRemoved"):
                msgs += [e.get("message") if isinstance(e, dict) else None for e in r.get(k) or []]
            out.update(_tid(m.get("threadId") if isinstance(m, dict) else None) for m in msgs)
        return sorted(out)

    # -- one item

    def text(self, http, key: str) -> conn.ItemText | None:
        m = KEY_RE.fullmatch(key) if isinstance(key, str) else None
        email = self._boxes(http)[1].get(m[1]) if m else None
        if email is None:
            return None  # not a listed mailbox of this connector: not mirrored
        d = json_object(
            self._get(http, email, f"threads/{quote(m[2], safe='')}", {"format": "full"})
        )
        msgs = d.get("messages")
        if d.get("id") != m[2] or not isinstance(msgs, list) or not msgs:
            return None  # a thread with no messages is gone
        thread = _thread_parts(msgs)
        if thread is None:
            return None  # a message that cannot be read, or is spam, trash, a draft or a chat
        parts, when = thread
        first = msgs[0].get("payload")
        title = (_header(first, "subject") if isinstance(first, dict) else "") or "(no subject)"
        return conn.ItemText(
            key,
            f"mbox:{m[1]}",
            "thread",
            title,
            "\n\n".join(parts)[:BODY_CAP],
            f"https://mail.google.com/mail/u/0/#all/{m[2]}",
            "",
            "external",
            when,
        )


conn.register("gmail", check, make)
