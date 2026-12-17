"""The setup window's pure parts (KeepfoldSetup.exe, installer/setup_window.py): the step lists,
progress from the log lines install() says and uv prints, and the in-use list in plain words.
Stdlib only, no Tk, so tests run them without a window."""

from __future__ import annotations

import re
from pathlib import PureWindowsPath
from typing import NamedTuple

# where each step sits on the one progress bar: (start, end) as fractions of the whole
SPANS = {
    "update": {
        "wait": (0, 0.05),
        "close": (0.05, 0.08),
        "install": (0.08, 0.92),
        "finish": (0.92, 0.98),
        "open": (0.98, 1),
    },
    "install": {"folder": (0, 0), "install": (0, 0.92), "finish": (0.92, 1), "done": (1, 1)},
}


class State(NamedTuple):
    step: str  # the running step's key (SPANS)
    fraction: float  # the whole bar, 0..1
    status: str  # the line under the bar
    mode: str = "install"  # or "update"
    version: str = ""
    packages: int = 0  # uv's "Resolved N packages"
    started: int = 0  # uv's "Downloading X" lines, after Resolved
    downloaded: int = 0  # and its " Downloaded X" lines


def keepfold(version: str) -> str:
    return f"Keepfold {version}" if version else "Keepfold"


def steps(mode: str, version: str = "") -> list[tuple[str, str]]:
    """(key, label) of each row; the update's "close" row shows only when programs must
    close."""
    v = keepfold(version)
    if mode == "update":
        return [
            ("wait", "Waiting for Keepfold to close"),
            ("close", "Closing programs that use Keepfold"),
            ("install", f"Installing {v}"),
            ("finish", "Finishing up"),
            ("open", "Opening Keepfold"),
        ]
    return [
        ("folder", "Choose a folder"),
        ("install", f"Installing {v} (downloads Python and packages the first time)"),
        ("finish", "Finishing up"),
        ("done", "Done"),
    ]


def start(mode: str, version: str = "") -> State:
    if mode == "update":
        return State("wait", 0.0, "Waiting for Keepfold to close…", mode, version)
    return State(
        "folder", 0.0, "Choose where to install Keepfold, then click Install.", mode, version
    )


def _n(text: str) -> int:
    m = re.search(r"\d+", text)
    return int(m.group()) if m else 0


def _installing(s: State, t: str) -> tuple[dict, float]:
    """The install step starts: the words differ for an update."""
    status = (
        f"Installing {keepfold(s.version)}…"
        if s.mode == "update"
        else "Downloading Python 3.14 and packages (first install only)…"
    )
    return {"step": "install", "status": status}, 0


def _resolved(s: State, t: str) -> tuple[dict, float]:
    """uv knows how many packages it installs."""
    n = _n(t)
    return {"packages": n, "status": f"Installing {n} packages…"}, 0.3


def _download_started(s: State, t: str) -> tuple[dict, float] | None:
    """A package download starts (only after uv said how many there are)."""
    if not s.packages:
        return None
    return {"started": s.started + 1}, 0.3 + 0.4 * s.downloaded / (s.started + 1)


def _download_done(s: State, t: str) -> tuple[dict, float] | None:
    """A package download ends (only after uv said how many there are)."""
    if not s.packages:
        return None
    done = s.downloaded + 1
    return {"downloaded": done}, 0.3 + 0.4 * done / max(s.started, done)


def _updated(s: State, t: str) -> tuple[dict, float]:
    """An update finished; the app opens next."""
    to = s.version or "the new version"
    return {"step": "open", "status": f"Keepfold is updated to {to}. Opening it…"}, 0


def _opened(s: State, t: str) -> tuple[dict, float]:
    """The app is open again."""
    to = s.version or "the new version"
    status = (
        f"Keepfold is updated to {to}. Restart Claude and your other AI apps so they reconnect."
    )
    return {"step": "open", "status": status}, 1


# (how the line is matched, the pattern, what it means). The first rule that matches wins; the
# meaning is (state changes, how far into the step 0..1) or a function of (state, line) that
# returns it, or None when its condition does not hold. Order matters: "Downloading cpython"
# comes before the general "Downloading ".
_RULES: list[tuple[str, str, object]] = [
    (
        "prefix",
        "waiting for process",
        ({"step": "wait", "status": "Waiting for Keepfold to close…"}, 0),
    ),
    (
        "prefix",
        "closing ",
        ({"step": "close", "status": "Closing programs that use Keepfold…"}, 0.5),
    ),
    ("prefix", "Installing Keepfold ", _installing),
    ("prefix", "running: ", ({}, 0.02)),
    ("prefix", "Downloading cpython", ({}, 0.05)),
    ("prefix", "Downloaded cpython", ({}, 0.2)),
    ("prefix", "Installed Python", ({}, 0.25)),
    ("prefix", "Resolved ", _resolved),
    ("prefix", "Downloading ", _download_started),
    ("prefix", "Downloaded ", _download_done),
    ("prefix", "Prepared ", ({}, 0.7)),
    ("prefix", "Uninstalled ", ({}, 0.72)),
    (
        "regex",
        r"Installed \d+ packages? ",
        ({"status": "Getting Keepfold ready for a fast first start…"}, 0.8),
    ),
    ("prefix", "Bytecode compiled", ({}, 0.95)),
    ("regex", r"Installed \d+ executables?", ({}, 1)),
    ("prefix", "app: ", ({"step": "finish", "status": "Making shortcuts…"}, 0.3)),
    ("prefix", "added to your PATH", ({}, 0.5)),
    ("prefix", "shortcut: ", ({}, 0.6)),
    ("prefix", "added to Apps & Features", ({}, 0.9)),
    ("prefix", "Keepfold is updated", _updated),
    ("equal", "opened the Keepfold app", _opened),
    ("equal", "Keepfold is installed.", ({"step": "done", "status": "Keepfold is installed."}, 1)),
]


def _matches(kind: str, pattern: str, text: str) -> bool:
    if kind == "prefix":
        return text.startswith(pattern)
    if kind == "equal":
        return text == pattern
    return re.match(pattern, text) is not None


def _classify(s: State, text: str) -> tuple[dict, float | None]:
    """What one log line means: (state changes, how far into the step 0..1 or None)."""
    for kind, pattern, meaning in _RULES:
        if not _matches(kind, pattern, text):
            continue
        result = meaning(s, text) if callable(meaning) else meaning
        if result is not None:
            return result
    return {}, None


def progress(s: State, line: str) -> State:
    """The state after one log line: the step and the bar never move backwards."""
    new, sub = _classify(s, line.strip())
    new = dict(new)
    order = list(SPANS[s.mode])
    if new.get("step", s.step) not in order:  # install has no "close" row: the words only
        new.pop("step")
        sub = None
    elif order.index(new.get("step", s.step)) < order.index(s.step):
        return s  # a late line from an earlier step changes nothing
    s = s._replace(**new)
    if sub is not None:
        lo, hi = SPANS[s.mode][s.step]
        s = s._replace(fraction=max(s.fraction, lo + (hi - lo) * sub))
    return s


def elapsed(seconds: float) -> str:
    m, sec = divmod(int(seconds), 60)
    return f"{m} min {sec} s" if m else f"{sec} s"


# ---- the programs that keep Keepfold in use -------------------------------------------------

CONNECTION, WINDOW, RECEIVER, OTHER = (
    "Claude's Keepfold connection",
    "The Keepfold window",
    "The browsing receiver",
    "Other Keepfold programs",
)


def kind(path: str) -> str:
    p = PureWindowsPath(path)
    name, parent = p.name.lower(), p.parent.name.lower()
    if name.startswith("cortex"):  # a Cortex (0.6.1 and older) install's programs
        name = "keepfold" + name[len("cortex") :]
    if name == "keepfold-receiver.exe":
        return RECEIVER
    if name == "keepfold-app.exe" or (name == "keepfold.exe" and parent == "app"):
        return WINDOW  # app\Keepfold.exe, or the older bin\keepfold-app.exe launcher
    if name == "keepfold.exe":
        return CONNECTION  # bin\keepfold.exe: `keepfold mcp`, which AI apps start
    return OTHER


def group_in_use(busy: list[tuple[int, str]], parents: dict[int, int]) -> list[str]:
    """`in_use`'s programs in plain words, e.g. "Claude's Keepfold connection (2)": a busy
    process started by another busy one (keepfold.exe's python.exe) counts with its parent."""
    pids = {pid for pid, _ in busy}
    counts: dict[str, int] = {}
    for pid, path in busy:
        if parents.get(pid) not in pids or parents.get(pid) == pid:
            counts[kind(path)] = counts.get(kind(path), 0) + 1
    return [f"{k} ({counts[k]})" for k in (CONNECTION, WINDOW, RECEIVER, OTHER) if k in counts] or (
        [f"{OTHER} ({len(busy)})"] if busy else []
    )  # a pid-reuse loop: still listed
