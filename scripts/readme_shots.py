# ruff: noqa: E501
"""Retake the README's screenshots of the real app on a throwaway demo vault.

    uv run python scripts/readme_shots.py [--only dashboard-home,app-chat] [--keep]

Builds the made-up demo vault (scripts/make_demo_vault.py) in a temp folder with its own
`Path.home` (the real ~/.keepfold is never read or written; HOME and USERPROFILE are left alone,
the browser needs them), serves the app on it, drives headless Chrome through tests/shell_driver.cjs
at 1600x1000 CSS px with a device scale of 2 in the light theme and the day sky, waits until the
motion is over (no rolling digit, no tile still arriving, no finite animation), then shrinks every
shot to 1600 px wide with ffmpeg. Needs node 22+, Chrome or Edge, and ffmpeg on PATH. Output:
docs/images/<name>.png.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = Path(
    os.environ.get("KEEPFOLD_SHOTS_TMP") or Path(tempfile.gettempdir()) / "keepfold-readme-shots"
)
RUN = (
    WORK / f"run-{os.getpid()}"
)  # a new folder each run: a browser profile left by an older run would carry its saved panel states
OUT = ROOT / "docs" / "images"
MAX_BYTES = 450_000
W, H = 1600, 1000
PHONE = (430, 932)

# the browser gets the real environment, captured before this process points anything at the temp home
BROWSER_ENV = dict(os.environ)

# motion is over: no leaving digit, no tile mid-arrival, no spinner, no finite animation still running
SETTLED = (
    "(() => !document.querySelector('.k-roll-out, [data-in], .k-spin, [aria-busy=true]') && "
    "!document.getAnimations().some((a) => a.playState === 'running' && isFinite(a.effect.getComputedTiming().endTime)))()"
)


# the clock reads 10:20 local today (the greeting and the time follow it), the date stays real: the demo's dates are relative to it
MORNING = """(() => { const R = Date, n = new R(); const t = new R(n); t.setHours(10, 20, 0, 0); const off = t - n;
  class D extends R { constructor(...a) { a.length ? super(...a) : super(R.now() + off); } static now() { return R.now() + off; } }
  Date = D; })();"""


def settle(ms: int = 15000) -> list[dict]:
    """Settled for a quarter second in a row (a counter can start rolling a beat after the page shows)."""
    return [
        {"op": "wait", "ms": 2500},  # data lands and counters start to roll after the page shows
        {"op": "until", "js": SETTLED, "ms": ms},
        {"op": "wait", "ms": 300},
        {"op": "until", "js": SETTLED, "ms": ms},
    ]


def page(hash_: str, extra: list[dict] | None = None) -> list[dict]:
    return [
        {"op": "eval", "js": f"location.hash = {json.dumps(hash_)}; 1"},
        *settle(),
        *(extra or []),
    ]


def shot(name: str, steps: list[dict]) -> dict:
    return {"name": name, "steps": steps, "path": str(RUN / "raw" / f"{name}.png")}


def js(code: str) -> dict:
    return {"op": "eval", "js": f"(() => {{ {code} }})()"}


def history_guide() -> list[dict]:
    """Setup's "Add your history" opened on the ChatGPT card's three-step guide, scrolled to the top of the step."""
    return [
        js(
            "const h = [...document.querySelectorAll('#s-setup h2, #s-setup h3')].find((e) => e.textContent.includes('Add your history'));"
            "let n = h; while (n && !n.querySelector('button')) n = n.parentElement;"
            "[...n.querySelectorAll('button')].find((b) => b.textContent.trim() === 'Open').click(); return 1;"
        ),
        {"op": "wait", "ms": 800},
        js(
            "[...document.querySelectorAll('#s-setup button')].filter((b) => b.textContent.trim() === 'Start')[1].click(); return 1;"
        ),
        {"op": "wait", "ms": 600},
        js(
            "const h = [...document.querySelectorAll('#s-setup h2, #s-setup h3')].find((e) => e.textContent.includes('Add your history'));"
            "h.scrollIntoView({ block: 'start' }); window.scrollBy(0, 0); return 1;"
        ),
        *settle(),
    ]


def press(label: str, scope: str = "#brain-stage") -> dict:
    """Click the button whose text starts with `label`."""
    return js(
        f"[...document.querySelectorAll({json.dumps(scope + ' button')})].find((b) => b.textContent.trim().startsWith({json.dumps(label)})).click(); return 1;"
    )


def fold_rails() -> list[dict]:
    """The Brain with its two rails folded away: the brain alone."""
    return [press("What to look at"), press("Key"), *settle()]


def ask(question: str) -> list[dict]:
    """Click one of Chat's starter questions and wait until its answer is written."""
    return [
        js(
            f"[...document.querySelectorAll('#s-chat button')].find((b) => b.textContent.trim() === {json.dumps(question)}).click(); return 1;"
        ),
        {"op": "wait", "ms": 500},
        {"op": "key", "key": "Enter", "code": "Enter", "vk": 13},
        {"op": "wait", "ms": 2500},
    ]


def plans() -> tuple[list[dict], list[dict]]:
    """Every shot: the desktop ones (one browser session, in order) and the phone one."""
    desk = [
        shot("dashboard-home", page("#home")),
        shot("dashboard-study", page("#study")),
        shot("dashboard-rails", page("#brain")),
        shot(
            "dashboard-brain", page("#brain", fold_rails())
        ),  # last Brain shot: the folded rails are remembered
        shot("app-setup", page("#settings/setup")),
        shot("app-status", page("#settings/status")),
        shot("app-import", page("#settings/setup", history_guide())),
        shot("app-privacy", page("#settings/browse")),
        shot("app-chat", page("#chat", ask("What should I study today?"))),
        shot("app-local-model", page("#settings/llm")),
        shot("app-review", page("#review")),
    ]
    return desk, [shot("app-phone", page("#home"))]


def serve(only: set[str] | None):
    """The demo vault and the app on it; returns (server, app, vault)."""
    for old in WORK.glob("run-*"):
        shutil.rmtree(old, ignore_errors=True)  # best effort: a browser still closing may hold one
    home = RUN / "home"
    (RUN / "raw").mkdir(parents=True)
    home.mkdir()
    # patch before keepfold is imported by anything that caches the home
    Path.home = classmethod(lambda cls: home)  # type: ignore[method-assign]
    for var in ("APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME"):
        os.environ[var] = str(home / var)
    for var in ("KEEPFOLD_VAULT", "CLAUDE_PROJECT_DIR", "CODEX_HOME", "GEMINI_CLI_HOME"):
        os.environ.pop(var, None)
    os.environ["KEEPFOLD_NO_BRAIN"] = "0"
    sys.path.insert(0, str(ROOT / "scripts"))
    from keepfold import taint
    from keepfold.app import desktop, server
    from keepfold.cli import _init

    assert taint._config_path().parent.resolve() == (home / ".keepfold").resolve(), (
        "real home in use"
    )
    spec = importlib.util.spec_from_file_location(
        "make_demo_vault", ROOT / "scripts" / "make_demo_vault.py"
    )
    demo = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(demo)
    vault = RUN / "vault"
    vault.mkdir(exist_ok=True)
    _init(vault, layout="legacy")
    demo.main([str(vault), "--force"])  # `init` made it the configured vault of the temp home
    desktop._merge_app(lambda a: {**a, "welcome_done": True})
    fake_machine()
    wait_for_you(vault)
    srv, app = server.make_server(vault)
    threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
    return srv, app, vault


def fake_machine() -> None:
    """Nothing of this computer shows: no AI app, runner or GPU is probed (the same fakes as the app tests),
    except one found AI app so Setup has its Connect button, and a made-up 16 GB laptop."""
    from keepfold import ai_apps, fde, localllm
    from keepfold.app import actions, hardware_probe, server

    def never(*a, **k):
        raise OSError("not in a screenshot")

    ai_apps._which = lambda c: "C:/Program Files/Claude Code/claude.exe" if c == "claude" else None
    ai_apps._run = lambda args, timeout=300: (False, "faked")
    actions._popen = never
    server._open = lambda url: None
    server._obsidian = lambda: True
    localllm._request = never
    localllm._lms_exe = lambda cfg: None
    real_fde = (
        fde.status
    )  # the disk-encryption probe starts PowerShell: give it a runner that answers nothing
    fde.status = lambda path, **k: real_fde(
        path, **{**k, "runner": lambda args, timeout=20: (1, "faked")}
    )
    hardware_probe._ram_gb = lambda: 16.0


def wait_for_you(vault: Path) -> None:
    """Two made-up teaching rules wait under About me (unconfirmed): they fill the Needs you page."""
    from datetime import date

    d = date.today().isoformat()
    (vault / "inbox.md").write_bytes(
        (
            "# Inbox\n\n## About me (unconfirmed)\n"
            f"- Rules: Quiz me once before you explain a new idea (proposed {d}, me/teaching-contract)\n"
            f"- Rules: Keep each explanation to one example (proposed {d}, me/teaching-contract)\n"
        ).encode()
    )


def drive(url: str, shots: list[dict], *, width: int, height: int, mobile: bool = False) -> dict:
    cfg = {
        "browser": find_browser(),
        "profile": str(RUN / f"profile-{width}"),
        "url": url,
        "width": width,
        "height": height,
        "dpr": 2,
        "scheme": "light",
        "init": [MORNING],
        "limit": 240,
        "steps": [s for sh in shots for s in (*sh["steps"], {"op": "shot", "path": sh["path"]})],
    }
    (RUN / f"cfg-{width}.json").write_text(json.dumps(cfg), encoding="utf-8")
    r = subprocess.run(
        ["node", str(ROOT / "tests" / "shell_driver.cjs"), str(RUN / f"cfg-{width}.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=BROWSER_ENV,
        timeout=600,
    )
    out = json.loads(r.stdout.strip().splitlines()[-1])
    if "fatal" in out:
        raise SystemExit(out["fatal"])
    return out


def find_browser() -> str:
    sys.path.insert(0, str(ROOT / "tests"))
    from browser_harness import BROWSER

    if BROWSER is None:
        raise SystemExit("needs Chrome or Edge")
    return BROWSER


def shrink(raw: Path, dest: Path) -> int:
    """1600 px wide, then the smallest PNG ffmpeg makes: plain colour first, then a palette of fewer
    and fewer colours (a dark star field needs 128) until the file is under MAX_BYTES."""
    base = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw)]
    scale = f"scale=min({W}\\,iw):-2:flags=lanczos"  # never up: a phone shot is narrower
    subprocess.run(
        [*base, "-vf", scale, "-compression_level", "9", "-pred", "mixed", str(dest)], check=True
    )
    for colours in (256, 192, 160, 128):
        if dest.stat().st_size <= MAX_BYTES:
            break
        vf = f"{scale},split[a][b];[a]palettegen=max_colors={colours}:stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a"
        subprocess.run([*base, "-vf", vf, "-compression_level", "9", str(dest)], check=True)
    return dest.stat().st_size


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", default="", help="comma list of shot names")
    a = ap.parse_args()
    only = {n for n in a.only.split(",") if n} or None
    srv, app, _vault = serve(only)
    try:
        base = f"http://127.0.0.1:{app.port}/?t={app.token}"
        desktop_shots, phone_shots = plans()
        keep = lambda s: only is None or s["name"] in only  # noqa: E731
        for shots, (w, h) in ((desktop_shots, (W, H)), (phone_shots, PHONE)):
            shots = [s for s in shots if keep(s)]
            if shots:
                drive(base, shots, width=w, height=h)
                for s in shots:
                    size = shrink(Path(s["path"]), OUT / f"{s['name']}.png")
                    print(f"{s['name']}.png {size // 1000} KB")
    finally:
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    main()
