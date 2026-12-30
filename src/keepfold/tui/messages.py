"""Every sentence the shell shows, by id, in English.

One table so a translation pass has a single place to read: `say(id, **values)` fills in the
`{name}` slots. Command names, key names and the wordmark are not sentences and stay in code.
Values that come from the vault (titles, hub names) are passed in as values and drawn through
`Canvas.put`, which strips every control character.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

from keepfold import i18n

STRINGS = {
    # chrome
    "too_small": "Make the window a little bigger ({cols} x {rows})",
    "brain.running": "brain running",
    "brain.off": "brain off",
    "hub.header": "hub {host}",
    "hub.unreachable": "hub unreachable",
    "scope.local": "on this computer only",
    "scope.hub": "on the hub",
    "hint.commands": "commands",
    "hint.palette": "palette",
    "hint.keys": "keys",
    "hint.quit": "quit",
    "input.placeholder": "Ask your memory, or type / for commands",
    # pages
    "page.today": "what is due today",
    "page.search": "search your memory",
    "page.brain": "your topic map",
    "page.hub": "the joined hub",
    "page.settings": "look and feel",
    # tab and page names
    "tab.home": "Home",
    "tab.today": "Today",
    "tab.search": "Search",
    "tab.brain": "Brain",
    "tab.hub": "Hub",
    "tab.settings": "Settings",
    # the intro's boot log
    "intro.label.config": "config",
    "intro.label.hub": "hub over ssh",
    "intro.label.vault": "vault",
    "intro.label.home": "pages",
    "intro.label.index": "search index",
    "intro.label.model": "meaning model",
    "intro.label.brain": "brain",
    "intro.detail.config_unreadable": "config.yaml unreadable, defaults used",
    "intro.detail.hub_down": "the hub did not answer",
    "intro.detail.old_hub": "update keepfold on the hub",
    "intro.detail.not_joined": "this computer has not joined a hub",
    "intro.detail.not_set_up": "no vault yet, /setup",
    "intro.detail.vault_busy": "vault busy, retrying",
    "intro.detail.no_vault": "no vault",
    "intro.detail.not_downloaded": "not downloaded, words only",
    "intro.detail.ready": "ready",
    "intro.detail.running": "running",
    "intro.detail.off": "off",
    "intro.detail.current": "up to date",
    "intro.detail.needs_upgrade": "upgrade needed",
    "intro.detail.upgrading": "upgrading",
    "intro.detail.too_new": "made by a newer Keepfold",
    "intro.detail.unreadable": "unreadable",
    "intro.tagline": "your local second brain",
    "intro.pages": "{n} pages",
    "intro.live.hub": "connecting",
    # home
    "home.morning": "Good morning.",
    "home.afternoon": "Good afternoon.",
    "home.evening": "Good evening.",
    "home.awake": "Your second brain is awake.",
    "home.pages": " pages",
    "home.due": " due today",
    "home.changed": " changed since yesterday",
    "home.changed.short": " changed in 24 h",
    "home.due.title": "Due today",
    "home.due.count": "{n} due",
    "home.due.none": "Nothing to review now.",
    "home.due.some": "Cards are ready to review.",
    "home.due.start": " to start reviewing",
    "home.recent": "Recent",
    "home.recent.none": "No pages yet.",
    "home.no_vault": "No vault yet.",
    "home.no_vault.hint": " to set one up",
    "status.hub": "hub",
    "status.search": "search",
    "status.ai": "ai apps",
    "status.hub.none": "none \u00b7 /hub to join",
    "status.hub.ok": "{host} \u00b7 ssh \u00b7 {ms} ms",
    "status.hub.error": "{host} \u00b7 {problem}",
    "status.search.both": "words + meanings",
    "status.search.words": "words only",
    "status.search.building": "index is building",
    "status.search.absent": "not built yet",
    "status.ai.on": "plugin on",
    "status.ai.off": "none \u00b7 /setup",
    "group.memory": "memory",
    "group.learn": "learn",
    "group.system": "system",
    # ages
    "ago.now": "just now",
    "ago.min": "{n} min ago",
    "ago.hour": "{n} h ago",
    "ago.day": "{n} d ago",
    "ago.week": "{n} w ago",
    # commands
    "cmd.home": "the welcome page",
    "cmd.today": "what is due today",
    "cmd.study": "start reviewing",
    "cmd.search": "search memory",
    "cmd.brain": "your topic map",
    "cmd.hub": "the joined hub",
    "cmd.settings": "look and feel",
    "cmd.recall": "ask in place",
    "cmd.add": "save a thought",
    "cmd.status": "health of your brain",
    "cmd.doctor": "check and fix",
    "cmd.setup": "set up or repair",
    "cmd.app": "open the app",
    "cmd.clear": "clear the transcript",
    "cmd.help": "every key",
    "cmd.quit": "leave keepfold",
    "arg.words": "words",
    "arg.text": "text",
    "cmd.unknown": "Unknown command {name}",
    "cmd.unknown.hint": "  \u00b7  /help lists them",
    "cmd.ask.recall": "What should I look for?",
    "cmd.ask.add": "Add what?",
    "cmd.busy.add": "Saving\u2026",
    "cmd.busy.run": "Running\u2026",
    "cmd.exit": "exited with code {code}",
    "cmd.timeout": "stopped after {seconds} s",
    "cmd.no_output": "(no output)",
    "cmd.no_start": "could not start: {problem}",
    "cmd.doctor.args": "only --fix goes after /doctor",
    "add.saved": "Saved: {said}",
    "add.hub": "Saving on the hub is not in this build yet.",
    "add.novault": "No vault to save into. Run /setup first.",
    "app.opening": "Opening the app\u2026",
    "app.failed": "The app did not start",
    "suspend.back": "Press Enter to return to Keepfold",
    "suspend.done": "{name} finished",
    "quit.finishing": "Finishing the vault upgrade\u2026",
    "quit.line": "Keepfold closed. Run `keepfold` to come back.",
    "boot.waiting": "Opening your vault\u2026",
    "boot.crash": "keepfold shell stopped: {error}. `keepfold doctor` shows the log.",
    # keys overlay
    "keys.title": "Keys",
    "keys.close": "esc to close",
    "keys.pages": "Pages",
    "keys.input": "Input",
    "keys.lists": "Lists",
    "keys.study": "Study",
    "keys.always": "Always",
    "keys.fkeys": "jump to a page",
    "keys.pagenav": "prev / next page",
    "keys.slash": "slash commands",
    "keys.palette": "command palette",
    "keys.this": "this list",
    "keys.enter": "run or search",
    "keys.tab": "complete a command",
    "keys.esc": "clear, or close",
    "keys.updown": "history or popup",
    "keys.move": "move in the line",
    "keys.select": "move the selection",
    "keys.open": "open or change",
    "keys.change": "change a setting",
    "keys.answer": "show the answer",
    "keys.grade": "grade the card",
    "keys.leave": "leave study",
    "keys.quit": "quit",
    # --- search page ---
    "search.placeholder": "Search your memory\u2026",
    "search.hint.select": "select",
    "search.hint.open": "open in the app",
    "search.hint.clear": "clear",
    "search.head.recent": "recent pages",
    "search.head.busy": "searching\u2026",
    "search.head.quick": "{n} quick matches in {ms} ms \u00b7 refining\u2026",
    "search.head.one": "1 match in {ms} ms \u00b7 {how} \u00b7 {scope}",
    "search.head.many": "{n} matches in {ms} ms \u00b7 {how} \u00b7 {scope}",
    "search.none": "No matches for \u201c{q}\u201d.",
    "search.none.hint": "Try fewer words, or ask in a sentence with /recall.",
    "search.empty": "No pages to show yet.",
    "search.empty.hint": "Save something with /add and it shows up here.",
    "search.noindex": "The search index is not built yet.",
    "search.noindex.hint": "It builds itself in the background; try again in a moment.",
    "search.error": "Search did not work ({problem}).",
    "search.hub": "Search on the hub: press Enter",
    "search.opened": "Opened in the app",
    "search.meta": "{kind} \u00b7 updated {when} \u00b7 {links}",
    "search.links.one": "1 link",
    "search.links.many": "{n} links",
    # --- settings page ---
    "settings.summary": "{n} settings \u00b7 saved in ~/.keepfold/config.yaml",
    "settings.loading": "Reading your settings...",
    "settings.failed": "Could not save {name}. It is back to what it was.",
    "settings.hint.choose": "choose",
    "settings.hint.change": "change",
    "settings.hint.next": "next value",
    "settings.app.language": "Language",
    "settings.app.language.about": "The language the screens use. Auto follows this computer.",
    "settings.draft": "draft",
    "settings.app.language.auto": "Follow this computer's language.",
    "settings.edition": "Edition",
    "settings.edition.about": "Which Keepfold you use. It decides which parts are shown.",
    "settings.edition.student": "Keepfold Tutor: for learning and study.",
    "settings.edition.personal": "Keepfold Personal: for your own notes and memory.",
    "settings.edition.business": "Keepfold Teams: for a team that shares a hub.",
    "settings.shell.open": "Start with",
    "settings.shell.open.about": "What typing keepfold alone does. Help prints the commands.",
    "settings.shell.open.shell": "Open this full-screen shell.",
    "settings.shell.open.help": "Print the help, as before.",
    "settings.shell.intro": "Intro",
    "settings.shell.intro.about": "Whether the opening animation plays when the shell starts.",
    "settings.shell.intro.always": "Every time the shell starts.",
    "settings.shell.intro.daily": "The first start of each day only.",
    "settings.shell.intro.never": "Never. Go straight to Home.",
    "settings.shell.motion": "Motion",
    "settings.shell.motion.about": "How much the screen moves. It changes on the next frame.",
    "settings.shell.motion.full": "All animation.",
    "settings.shell.motion.reduced": "Shorter, calmer animation.",
    "settings.shell.motion.off": "No animation.",
    "settings.shell.colour": "Colour",
    "settings.shell.colour.about": "How many colours to draw. NO_COLOR always turns them off.",
    "settings.shell.colour.auto": "Pick the most this terminal shows.",
    "settings.shell.colour.16": "The 16 basic colours.",
    "settings.shell.colour.none": "No colour, only bold and dim.",
    "settings.shell.accent": "Accent",
    "settings.shell.accent.about": "The highlight colour for keys, marks and the selection.",
    "settings.shell.accent.vermilion": "The vermilion red.",
    "settings.shell.accent.ink": "Bold paper white, no red.",
    # --- brain page ---
    "brain.summary": "{topics} topics \u00b7 {pages} pages",
    "brain.hint.select": "select a topic",
    "brain.hint.find": "find a page",
    "brain.placeholder": "Type / for commands",
    "brain.none": "Open the app once to map your brain",
    "brain.empty": "No topics mapped yet",
    "brain.meta": "{n} pages in this topic",
    "brain.kinds": "Pages by kind",
    "brain.growth": "Growth, 30 days",
    "brain.growth.total": "{n} pages added",
    "brain.strong": "Strongest",
    "brain.weak": "Weakest",
    "brain.levels.none": "Nothing studied yet",
    # --- today page ---
    "today.summary": "{n} to do \u00b7 about {minutes} min \u00b7 {due} to review",
    "today.reading": "Reading your plan\u2026",
    "today.error": "Could not read your plan. /doctor checks the vault.",
    "today.none": "Nothing planned for today.",
    "today.nothing": "Nothing to review now.",
    "today.joined": "Study on the hub: keepfold app there",
    "today.sec.check": "Check",
    "today.sec.refresh": "Refresh",
    "today.sec.learn": "Learn",
    "today.sec.more": "More",
    "today.forecast": "Next 7 days",
    "today.forecast.none": "Nothing is due in the next 7 days.",
    "today.minutes": "about {minutes} minutes today",
    "today.day.0": "Mon",
    "today.day.1": "Tue",
    "today.day.2": "Wed",
    "today.day.3": "Thu",
    "today.day.4": "Fri",
    "today.day.5": "Sat",
    "today.day.6": "Sun",
    "today.now": "Today",
    "today.hint.move": "move",
    "today.hint.study": "study from here",
    "today.hint.start": "start",
    "today.hint.grade": "grade",
    "today.hint.reveal": "show the answer",
    "today.hint.leave": "leave",
    "today.hint.back": "back to the list",
    "today.study.head": "Study \u00b7 {done} done \u00b7 {left} left",
    "today.study.done": "Study \u00b7 done",
    "today.study.placeholder": "Study mode: space shows the answer, 1-4 grades, esc leaves",
    "today.reveal": "space shows the answer",
    "today.card": "card {n} of {total}",
    "today.again": "again",
    "today.hard": "hard",
    "today.good": "good",
    "today.easy": "easy",
    "today.reviewed": "{n} reviewed",
    "today.still_due": "{n} still due",
    "today.grade_failed": "Not saved: {problem}",
    "today.not_due": "That card is no longer due.",
    # --- hub page ---
    "page.hub.none": "not joined",
    "hub.page.joined": "{who} \u00b7 {state}",
    "hub.state.checking": "checking",
    "hub.state.ok": "connected \u00b7 {ms} ms",
    "hub.state.down": "unreachable",
    "hub.hint.test": "ping the hub",
    "hub.connection": "Connection",
    "hub.f.host": "host",
    "hub.f.transport": "transport",
    "hub.f.protocol": "protocol",
    "hub.f.version": "version",
    "hub.f.brain": "brain",
    "hub.f.index": "index",
    "hub.f.probe": "reached in",
    "hub.multiplex": "{transport} \u00b7 shared connection",
    "hub.brain.running": "running on the hub",
    "hub.brain.off": "off on the hub",
    "hub.probe.ms": "{ms} ms",
    "hub.devices": "Devices",
    "hub.device.active": "active",
    "hub.device.revoked": "revoked",
    "hub.device.me": "this computer",
    "hub.device.more": "+{n} more",
    "hub.devices.none": "none enrolled yet",
    "hub.devices.hub": "The list is kept on the hub.",
    "hub.devices.damaged": "The device list cannot be read.",
    "hub.config.bad": "The hub settings cannot be read. Run keepfold remote test.",
    "hub.latency": "Latency",
    "hub.now": "now {ms} ms",
    "hub.now.down": "no answer",
    "hub.stats": "min {lo}  \u00b7  avg {avg}  \u00b7  max {hi} ms",
    "hub.stats.failed": "  \u00b7  {n} failed",
    "hub.none.title": "No hub joined",
    "hub.none.about": (
        "A hub keeps your memory on a computer that stays on, so every device sees the same brain."
    ),
    "hub.none.step1": "Pick a computer that stays on: a home server or a small rented one.",
    "hub.none.step2": "Install Keepfold there the same way you did here; it needs ssh access.",
    "hub.none.step3": "Here, run  keepfold remote join <host>",
    "hub.none.foot": "Until then your vault stays on this computer. Nothing is uploaded.",
    # --- command palette (Ctrl+K) ---
    "palette.placeholder": "Jump to a page or run a command",
    "palette.hint": "\u2191\u2193 move   enter go   esc close",
    "palette.none": "Nothing matches",
    "palette.kind.page": "page",
    "palette.kind.command": "command",
    # --- joined mode ---
    "status.hub.old": "update the hub",
    "status.hub.nofacts": "no facts sent",
    "search.hub.old": "The hub is too old to search from here. Update keepfold on the hub.",
    "search.hub.head.one": "1 match in {ms} ms \u00b7 {scope}",
    "search.hub.head.many": "{n} matches in {ms} ms \u00b7 {scope}",
    "search.hint.ask_hub": "ask the hub",
    "search.hub.via": "via {via}",
    "brain.hub": "Your topic map is on the hub: keepfold app there",
}


_SLOT = re.compile(r"\{([A-Za-z]+)\}")


_lang: list[str] = []  # the language in use, read once: the draw loop never reads config.yaml


def reset_language() -> None:
    """Read the language again on the next `say` (the Settings page calls this after a change)."""
    _lang.clear()


@lru_cache(maxsize=16)
def _table(path: Path) -> dict[str, str]:
    """A language's shell strings from its file under assets/i18n/tui; {} when it is missing."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except OSError, ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    return {k: v for k, v in data.items() if k != "@meta" and isinstance(v, str)}


def say(key: str, **values: object) -> str:
    """The text for `key` in the current language, with `{name}` slots filled from `values`.

    Falls back to English when the language has no entry, or when its entry does not carry
    exactly the English `{name}` slots (a translation must not drop or add one).
    """
    text = STRINGS[key]
    try:
        code = _lang[0]
    except IndexError:  # first call, or Settings' worker cleared it a moment ago
        code = i18n.current()
        _lang.append(code)
    if code != "en":
        got = _table(i18n.DIR / "tui" / f"{code}.json").get(key)
        if got is not None and set(_SLOT.findall(got)) == set(_SLOT.findall(text)):
            text = got
    return text.format(**values) if values else text
