# ruff: noqa: F811
"""1.0.1: receipts the app's own clicks left before they stopped writing them are no memory.
The dashboard (pages, Brain count, Home's Just kept sources) leaves them out; the receipt of a
real AI chat stays. Read side only: the pages and events are untouched."""

from datetime import datetime

from _dashboard_helpers import root  # noqa: F401  (fixture)

from keepfold import dashboard
from keepfold.events import EventLog, as_actor
from keepfold.vault import Vault

BODY = "# Session\n\n- Mode: ambient\n- Started: {d} 14:05\n\n## Changed\n"
SID = {"app": "s_01MB3X10C6JD5CPR6PZ46AHKD6", "chat": "s_01MB3X0S9FQYAH97594PKAVJ6Q"}


def test_app_made_receipts_leave_the_dashboard_but_a_chat_s_stays(root):
    v = Vault(root)
    now = datetime.now().astimezone()
    day = dashboard.build_data(v, now=now)["day"]
    log = EventLog(v)
    log.append(session=SID["app"], kind="open", source="tutor", mode="ambient", now=now,
               fields={"payload": {"client": "keepfold-app"}})  # fmt: skip
    with as_actor("agent"):
        log.append(session=SID["chat"], kind="open", source="tutor", mode="ambient", now=now,
                   fields={"payload": {"client": "claude-ai"}})  # fmt: skip
    ids = {k: f"{day}-ambient-{s[-8:].lower()}" for k, s in SID.items()}
    (root / "sessions").mkdir(exist_ok=True)
    for i in ids.values():
        (root / "sessions" / f"{i}.md").write_text(BODY.format(d=day), encoding="utf-8")

    d = dashboard.build_data(v, now=now)
    shown = {p["id"] for p in d["pages"]}
    assert ids["chat"] in shown and ids["app"] not in shown
    assert ids["chat"] not in d["today_ids"] and ids["app"] not in d["today_ids"]  # as before
    assert ids["app"] not in str(d["brain"]) and ids["chat"] in str(d["brain"])
    assert (root / "sessions" / f"{ids['app']}.md").is_file()  # never deleted
