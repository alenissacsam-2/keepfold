"""Data the browser page tests share (moved out of the retired test_app_js.py): a hostile note
line, the review and tonight views the screens read, and the old words the learner must never see.
Data only."""

import re

HOSTILE = "<img src=x onerror=alert(1)> [[secret-page]] ![x](http://e.x/a.png)"


def _review_view(**more):
    view = {
        k: []
        for k in (
            "pending",
            "expired",
            "stale",
            "conflicts",
            "rules",
            "decisions",
            "forget",
            "imports",
            "crowded",
            "unused",
            "outside",
            "unsafe",
            "today",
            "chats",
            "night",
        )
    }
    out = {**view, "count": 0, "more": 0, **more}
    # the server's per-group counts (review.tag_groups): chat filing is tidy, the rest about you
    boards = ("pending", "expired", "stale", "conflicts", "contra", "rules", "decisions", "forget")
    boards += ("imports", "unsafe", "outside", "crowded", "unhealthy", "unused", "promote", "night")
    about = sum(len(out.get(k) or ()) for k in boards)
    return {**out, "groups": {"about_you": about, "tidy": len(out["chats"])}, **more}


def _tonight(events):
    return {
        "day": "2026-12-06",
        "hour": 9,
        "pulse": [{"from": f"{i:02d}:00", "to": "", "n": 0, "level": 0} for i in range(24)],
        "night": {
            "title": "Night shift",
            "undo": "Undo last night",
            "day": "2026-12-05",
            "events": events,
        },
        "counts": {"added": 0, "changed": 0, "chat_turns": 0, "recorded": 0, "imported": 0},
        "sources": [],
        "learned": [],
        "tomorrow": [],
        "tomorrow_day": "2026-12-07",
        "studies": False,
        "review": _review_view(),
    }


OLD_WORDS = re.compile(
    r"\bvaults?\b|\blobes?\b|\bclaims?\b|\bharvest\w*|\bleech\w*|X-ray", re.IGNORECASE
)
OLD_PLACES = re.compile(r"\bTonight\b|\bReview\b")  # case matters: "review" is also a plain verb
