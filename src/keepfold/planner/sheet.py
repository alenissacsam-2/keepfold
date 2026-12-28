"""A problem sheet's progress: the steps of a track that link problem pages, per topic.

A sheet is a track whose `- [ ] [[problem-id]]` steps sit under a heading per topic (what
`keepfold sheet import` writes). Read only, from the track's body and the problems' statuses:
a problem counts as done when its step is ticked or the problem page is solved.
"""

from __future__ import annotations

import re

from keepfold.vault import CHECKED_RE, HEADING_RE, UNCHECKED_RE

LINK_RE = re.compile(r"\[\[([^\]|#^]+)")
NO_TOPIC = "steps"  # the heading every track starts with names no topic


def _step(line: str, problems: dict) -> tuple[str, bool] | None:
    """(problem id, ticked) of a step line that links a page of `problems`, else None."""
    ticked = bool(CHECKED_RE.match(line))
    if not (ticked or UNCHECKED_RE.match(line)):
        return None
    link = LINK_RE.search(line)
    pid = link[1].strip() if link else None
    return (pid, ticked) if pid is not None and pid in problems else None


def fold(body: str, problems: dict[str, str | None]) -> dict | None:
    """{done, total, topics[{topic, done, total}]} over the step lines linking a page of
    `problems` (id -> status), each problem once; None when the track has no such step."""
    seen: set[str] = set()
    topic: str | None = None
    tally: dict[str | None, list[int]] = {}
    for line in body.splitlines():
        if heading := HEADING_RE.match(line):
            named = len(heading[1]) > 1 and heading[2].casefold() != NO_TOPIC
            topic = heading[2] if named else None
        elif (step := _step(line, problems)) and step[0] not in seen:
            seen.add(step[0])
            counts = tally.setdefault(topic, [0, 0])
            counts[0] += step[1] or problems[step[0]] == "solved"
            counts[1] += 1
    if not seen:
        return None
    return {
        "done": sum(c[0] for c in tally.values()),
        "total": len(seen),
        "topics": [
            {"topic": t, "done": c[0], "total": c[1]} for t, c in tally.items() if t is not None
        ],
    }
