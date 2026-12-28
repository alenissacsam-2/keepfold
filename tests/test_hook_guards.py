"""The prime hook's guards: a deadline that trips says "did not finish", never silence, and no
hook output nears the 10,000-character cap an AI app puts on hook context (P1-09)."""

import json
import time

import pytest

from keepfold import prime_hook

pytestmark = pytest.mark.usefixtures("home")

SID = "019a7c3e-55b1-7d42-9e0a-2f6c1b8d4e21"
HOOK_CAP = 9_500  # Claude Code truncates hook context at 10,000 characters; keep 500 spare


def payload(prompt, cwd, event="UserPromptSubmit", **kw):
    return json.dumps(
        {"session_id": SID, "cwd": str(cwd), "hook_event_name": event, "prompt": prompt, **kw}
    )


def context(out):
    return json.loads(out)["hookSpecificOutput"]["additionalContext"]


@pytest.fixture
def vault(root, monkeypatch):
    prefs = "".join(f"- Rule {i}: " + "word " * 40 + "\n" for i in range(200))
    (root / "me/preferences.md").write_text(
        "# Preferences\n\n## Learning\n" + prefs, encoding="utf-8"
    )
    monkeypatch.setenv("KEEPFOLD_VAULT", str(root))
    return root


def test_a_later_prompt_past_its_deadline_says_it_did_not_finish(vault, tmp_path, monkeypatch):
    assert prime_hook.run(payload("Revise DBMS normalisation please", tmp_path))
    monkeypatch.setattr(prime_hook, "_light", lambda *a, **k: None)  # the deadline tripped
    out = context(prime_hook.run(payload("Write an email to my professor", tmp_path)))
    assert prime_hook.LATE_LINE in out


def test_a_forced_short_budget_logs_the_timing_and_says_it_did_not_finish(
    vault, tmp_path, monkeypatch, home
):
    assert prime_hook.run(payload("Revise DBMS normalisation please", tmp_path))

    def slow_prime(*_a, **_k):  # the prime thread outlives a 0.05 s budget
        time.sleep(0.5)

    monkeypatch.setattr(prime_hook, "_prime_into", slow_prime)
    out = prime_hook.run(payload("Write an email to my professor", tmp_path), budget=0.05)
    assert prime_hook.LATE_LINE in context(out)
    line = (home / ".keepfold/logs/timing.log").read_text(encoding="utf-8")
    assert "prime past its 0.05 s budget after" in line
    assert "client claude-code, stage slow_prime" in line


def test_a_trivial_later_prompt_gets_no_late_line(vault, tmp_path, monkeypatch):
    prime_hook.run(payload("Revise DBMS normalisation please", tmp_path))
    monkeypatch.setattr(prime_hook, "_light", lambda *a, **k: None)
    assert prime_hook.run(payload("thanks", tmp_path)) == ""


def test_no_hook_output_nears_the_context_cap(vault, tmp_path):
    first = prime_hook.run(payload("Revise my rules about words", tmp_path))
    session = prime_hook.run(payload("", tmp_path, "SessionStart", source="resume"))
    sizes = [len(context(o)) for o in (first, session) if o]
    assert sizes and max(sizes) < HOOK_CAP, sizes
