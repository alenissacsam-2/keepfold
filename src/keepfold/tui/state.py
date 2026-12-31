"""What the learner is doing: the page, the input line, the transcript, the overlay, the toast.

`Shell` holds that state and turns one key into a change of it (`handle`) and the state into
one frame (`canvas`). It never touches the terminal: the loop in `app.py` feeds it keys and
shows its canvas. Work that takes time (a child command, a capture) goes through `spawner`, and
its result lands here on the loop's own thread.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from keepfold.tui import cells, chrome, commands, jobs, overlays, study, transcript
from keepfold.tui.boot import OK, Boot, Ctx
from keepfold.tui.canvas import AMBER, FAINT, GREEN, VERM, Canvas, Style
from keepfold.tui.cells import truncate
from keepfold.tui.keys import paste_text
from keepfold.tui.messages import say
from keepfold.tui.pages import F_KEYS, ORDER, PAGES, search
from keepfold.tui.transcript import Entry

MIN_COLUMNS = 40
HISTORY_LIMIT = 100
INPUT_LIMIT = 1000  # characters in the input line (capture.CAPTURE_MAX, the longest thought saved)
CURSOR_MOVES = {  # (cursor, text) -> cursor; Left and Right step a whole cluster
    "LEFT": lambda cur, text: cells.cluster_before(text, cur) if cur > 0 else 0,
    "RIGHT": lambda cur, text: cells.cluster_after(text, cur),
    "HOME": lambda cur, text: 0,
    "END": lambda cur, text: len(text),
}


class Shell:
    def __init__(
        self,
        ctx: Ctx,
        *,
        warm: Boot | None = None,
        motion: str = "full",
        spawner: jobs.Spawner | None = None,
        version: str = "",
        style: Style | None = None,
    ) -> None:
        """`ctx` is the boot's shared record (its fields fill in as the start-up steps finish,
        so the shell reads them as they are); `warm` is the model warm-up's own boot."""
        self.ctx, self.warm, self.motion, self.version = ctx, warm, motion, version
        self.fresh_home: dict | None = None  # Home facts read again after a save
        self.spawner = spawner or jobs.Spawner()
        self.core: jobs.OwnerCore | None = None
        self.page = "home"
        self.today = study.TodayState()
        self.text, self.cur, self.sel = "", 0, 0
        self.history: list[str] = []
        self.history_pos: int | None = None
        self.log: list[Entry] = []
        self.overlay: str | None = None
        self.pal: dict[str, Any] = {"q": "", "sel": 0}  # the Ctrl+K palette: query, row
        self.toast: tuple[str, float] | None = None
        self.actions: list[commands.Suspend] = []
        self.size = (80, 24)
        self.page_state: dict[str, Any] = {}  # one record per page that keeps state, by page name
        # the Settings page: values and choices (None until it has read them), the selected row;
        # `style` is how the loop writes cells (the page changes it, the loop applies it)
        self.style = style
        self.prefs: dict[str, str] | None = None
        self.pref_options: dict[str, tuple[str, ...]] = {}
        self.pref_sel = 0
        self.brain: dict | None = None  # the Brain page's facts, read each time the page opens
        self.brain_sel = 0  # the selected topic on the Brain map

    @property
    def root(self) -> Path | None:
        return self.ctx.root

    @property
    def joined(self) -> bool:
        return self.ctx.joined

    @property
    def hub(self) -> dict | None:
        return self.ctx.hub

    @property
    def home(self) -> dict | None:
        return self.fresh_home or self.ctx.home

    @property
    def model_ready(self) -> bool:
        """The meaning model is loaded (the warm-up boot finished with its one step ok)."""
        return bool(self.warm and self.warm.finished and self.warm.steps[0].state == OK)

    @property
    def runner(self) -> jobs.OwnerCore | None:
        """The capture runner for this vault; None when there is no local vault to write to."""
        if self.root is None or self.joined:
            return None
        if self.core is None or self.core.root != self.root:
            self.core = jobs.OwnerCore(self.root)
        return self.core

    @property
    def host(self) -> str:
        """The joined hub's host name, or ''."""
        return self._hub_config().host if self.joined and self._hub_config() else ""

    @property
    def vault_label(self) -> str:
        """The header's name for the vault: the hub's when joined, else the local folder."""
        if self.joined:
            cfg = self._hub_config()
            return f"hub:{cfg.vault}" if cfg and cfg.vault else self.host
        if self.root is None:
            return ""
        label, home = str(self.root), str(Path.home())
        return "~" + label[len(home) :] if label.startswith(home) else label

    def _hub_config(self):
        """The joined server as `boot.step_hub` read it: None until then, or when unusable."""
        return self.ctx.hub_cfg

    # ---------- facts the chrome shows ----------

    def header_status(self) -> tuple[tuple | None, str]:
        """(dot colour or None for a hollow dot, the header's status words)."""
        if self.joined:
            failed = bool((self.hub or {}).get("error"))
            if failed:
                return AMBER, say("hub.unreachable")
            return GREEN, say("hub.header", host=self.host)
        running = ((self.home or {}).get("status") or {}).get("brain", {}).get("running")
        return (GREEN, say("brain.running")) if running else (None, say("brain.off"))

    def due(self) -> int | None:
        return (self.home or {}).get("due")

    def badge(self, page: str) -> str:
        if page == "today":
            return str(self.due() or "")
        if page == "hub":
            return "\u25cf" if self.joined else "\u25cb"
        return ""

    def badge_colour(self, page: str) -> tuple:
        if page == "today":
            return VERM
        return GREEN if self.joined else FAINT

    def columns(self) -> int:
        """The width child output is wrapped to: the transcript's text width."""
        return max(MIN_COLUMNS, self.size[0] - 8)

    # ---------- state changes ----------

    def goto(self, page: str, now: float) -> None:
        if self.page == "search":
            search.forget_index(self)  # the Index lives for one visit
        self.page = page
        self.toast = None  # a toast belongs to the page it was shown on
        self.text, self.cur, self.sel, self.history_pos = "", 0, 0, None
        PAGES[page].enter(self, now)
        if page == "brain":
            self.refresh_brain()
        if page == "today":
            study.visit(self)

    def set_text(self, text: str, now: float) -> None:
        self.text, self.cur, self.sel = text, len(text), 0

    def toast_at(self, text: str, now: float) -> None:
        self.toast = (text, now)

    def begin(self, line: str, now: float) -> Entry:
        """A new transcript entry for `line`; the shell shows Home, where the transcript is."""
        entry = Entry(line)
        self.log.append(entry)
        transcript.trim(self.log)
        if self.page != "home":
            self.goto("home", now)
        return entry

    def after_suspend(self, name: str, code: int, now: float) -> None:
        """The loop gave the terminal back to `name` and has it again: note how it ended."""
        entry = self.begin(name, now)
        if code:
            entry.lines = [transcript.warn_line(say("cmd.exit", code=code))]
        else:
            entry.lines = [transcript.ok_line(say("suspend.done", name=name))]

    def save_thought(self, entry: Entry, text: str, now: float, runner: jobs.OwnerCore) -> None:
        """`/add`: save `text` through `keepfold.capture`; the entry fills in when it is done."""
        entry.busy = say("cmd.busy.add")
        columns = self.columns()

        def work() -> dict:
            from keepfold.capture import capture

            return capture(text, runner)

        def done(result: Any) -> None:
            entry.busy = ""
            if isinstance(result, Exception):
                message = str(result) if isinstance(result, ValueError) else type(result).__name__
                entry.lines = [transcript.warn_line(truncate(message, columns))]
                return
            entry.lines = [transcript.ok_line(say("add.saved", said=result["said"]))]
            self.toast_at("\u2713 " + result["said"], now)
            search.forget_index(self)  # the next search sees the new page
            self.refresh_home()

        self.spawner.spawn(work, done, keep=True)

    def refresh_home(self) -> None:
        """Read the Home facts again (after a save changed them)."""
        root = self.root
        if root is None or self.joined:
            return

        def work() -> dict:
            from keepfold.tui import data

            return data.home(root, datetime.now(UTC))

        def done(result: object) -> None:
            if isinstance(result, dict):
                self.fresh_home = result

        self.spawner.spawn(work, done)

    def tick(self, now: float) -> None:
        """The loop calls this every pass: the showing page may start work."""
        PAGES[self.page].tick(self, now)

    def refresh_brain(self) -> None:
        """Read the Brain page's facts (the map, the counts, the levels) off the draw thread."""
        from keepfold.tui import data

        root = self.root
        if root is None or self.joined:
            self.brain = data.no_brain()
            return

        def work() -> dict:
            return data.brain(root, datetime.now(UTC))

        def done(result: object) -> None:
            self.brain = result if isinstance(result, dict) else data.no_brain()

        self.spawner.spawn(work, done)

    # ---------- keys ----------

    def handle(self, key: str, now: float) -> str | None:
        """One key. Returns `commands.QUIT` to leave."""
        if key == "C-C":
            return commands.QUIT
        if (pasted := paste_text(key)) is not None:
            self.paste(pasted)  # a paste is text for the input line, never a key press
            return None
        if self.overlay:
            return overlays.handle(self, key, now)
        if key in F_KEYS:
            self.goto(F_KEYS[key], now)
        elif key in ("C-LEFT", "C-RIGHT"):
            step = 1 if key == "C-RIGHT" else -1
            self.goto(ORDER[(ORDER.index(self.page) + step) % len(ORDER)], now)
        elif key == "C-K":
            overlays.open_palette(self)
        elif self.text.startswith("/") or not PAGES[self.page].keys(self, key, now):
            return self.input_key(key, now)
        return None

    def input_key(self, key: str, now: float) -> str | None:
        if key == "ENTER":
            return self.submit(now)
        if key == "ESC":
            if self.text:
                self.set_text("", now)
        elif key == "TAB":
            self.complete()
        elif key in ("UP", "DOWN"):
            self.vertical(1 if key == "DOWN" else -1)
        elif key == "?" and not self.text and self.page != "search":
            self.overlay = overlays.KEYS
        elif key in CURSOR_MOVES:
            self.cur = CURSOR_MOVES[key](self.cur, self.text)
        else:
            self._edit(key)
        return None

    def paste(self, text: str) -> None:
        """Pasted text goes into the input line at the cursor, up to INPUT_LIMIT, and is not sent.
        An open overlay and Study (unless a /command is being typed) take no paste."""
        studying = self.page == "today" and self.today.study and not self.text.startswith("/")
        if self.overlay or studying:
            return
        text = text[: max(0, INPUT_LIMIT - len(self.text))]
        self.text = self.text[: self.cur] + text + self.text[self.cur :]
        self.cur, self.sel = self.cur + len(text), 0

    def _edit(self, key: str) -> None:
        """Backspace, delete, or a printable character at the cursor."""
        if key in ("BACKSPACE", "DEL") and self.text:
            lo, hi = self.cur, self.cur
            if key == "BACKSPACE":
                lo = cells.cluster_before(self.text, self.cur)
            else:
                hi = cells.cluster_after(self.text, self.cur)
            self.text, self.cur = self.text[:lo] + self.text[hi:], lo
        elif len(key) == 1 and key.isprintable():
            self.text = self.text[: self.cur] + key + self.text[self.cur :]
            self.cur, self.sel = self.cur + 1, 0

    def vertical(self, step: int) -> None:
        """Up and down: the popup selection while a command is being typed, else the history."""
        if commands.match_cmds(self.text):
            self.sel = max(0, self.sel + step)
        elif self.history:
            pos = len(self.history) if self.history_pos is None else self.history_pos
            self.history_pos = max(0, min(len(self.history), pos + step))
            self.text = (
                self.history[self.history_pos] if self.history_pos < len(self.history) else ""
            )
            self.cur = len(self.text)

    def complete(self) -> list:
        """Tab: finish the selected command's name (and a space when it takes words)."""
        found = commands.match_cmds(self.text)
        if found:
            cmd = found[min(self.sel, len(found) - 1)][0]
            self.text, self.sel = cmd.name + (" " if cmd.arg else ""), 0
            self.cur = len(self.text)
        return found

    def submit(self, now: float) -> str | None:
        found = commands.match_cmds(self.text)
        if found and self.text not in commands.NAMES:
            needs_words = found[min(self.sel, len(found) - 1)][0].arg
            self.complete()
            if needs_words:  # the name is finished; keep typing the words
                return None
        line = self.text.strip()
        self.text, self.cur, self.sel, self.history_pos = "", 0, 0, None
        if not line:
            return None
        self.history.append(line)
        del self.history[:-HISTORY_LIMIT]
        return commands.run(self, line, now)

    # ---------- drawing ----------

    def signature(self, now: float, size: tuple[int, int]) -> tuple:
        """What the time alone can change on screen; the loop draws when this or the state does."""
        toast = (
            int((now - self.toast[1]) * 30)
            if self.toast and now - self.toast[1] < 0.2
            else bool(self.toast)
        )
        spin = int(now * 12) if self.spawner.running else 0
        return (size, chrome.caret_on(now), int(now // 60), toast, spin, int(now % 4.7 < 0.13))

    def canvas(self, width: int, height: int, now: float) -> Canvas:
        """The whole screen for this moment."""
        self.size = (width, height)
        if width < chrome.MIN_W or height < chrome.MIN_H:
            return chrome.too_small(width, height)
        canvas, page = Canvas(width, height), PAGES[self.page]
        grid = chrome.grid(canvas)
        chrome.header(canvas, self, now)
        chrome.tabs(canvas, self)
        head = page.head(self, now)
        if head:
            chrome.page_head(canvas, grid, *head, page.hints(self))
        page.draw(canvas, self, grid, now)
        chrome.input_box(canvas, self, height - 5, page.placeholder(self), now)
        if self.text.startswith("/"):
            chrome.popup(canvas, self, height - 5)
        chrome.status_line(canvas, self)
        overlays.draw_toast(canvas, self, height - 1, now)  # over the hints while it shows
        return overlays.draw(canvas, self) if self.overlay else canvas
