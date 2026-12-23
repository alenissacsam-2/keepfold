"""The `## About me (unconfirmed)` section's marker and line shapes. A tiny module, so claims,
memwrite and the inbox can read them without loading reflect and the planner behind it."""

from __future__ import annotations

import re

UNCONFIRMED = "## About me (unconfirmed)"
# `(proposed DAY)`, later `(proposed DAY, me/<page>)`: the page the app's Approve writes
_PROPOSED = re.compile(r"\s*\(proposed (\d{4}-\d{2}-\d{2})(?:, me/([a-z-]+))?\)\s*$")
UNCONFIRMED_DAYS = 60
