"""Field rules for an event a caller sends: which fields are allowed and what each may hold.

events.py writes the events; this module only refuses bad input before anything is written.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator

from keepfold.vault import ID_RE, invalid

_ID = ID_RE.pattern[1:-1]
OBJECT_RE = re.compile(
    rf"^(concept|problem|assessment|application|mistake|inbox|area|domain):{_ID}$"
)

SERVER_FIELDS = {
    "id",
    "key",
    "ts",
    "day",
    "session",
    "kind",
    "mode",
    "source",
    "actor",
    "predicted_p",
    "grader",
    "schema",
}
TEXT_LIMIT = 2000
TEXT_LIMITS = {
    "question": TEXT_LIMIT,
    "answer_key": TEXT_LIMIT,
    "learner_answer": TEXT_LIMIT,
    "ref": 300,
    "variant_of": 300,
    "summary": 600,
}
FIELD_ENUMS = {
    "item_type": {"recall", "application", "transfer"},
    "verdict": {"correct", "partial", "wrong"},
    "model_verdict": {"correct", "partial", "wrong"},
}
INT_RANGES = {"confidence": (1, 4), "hints": (0, 3)}
ID_LISTS = {"mistakes", "targets_mistakes"}
CLIENT_FIELDS = (
    set(TEXT_LIMITS)
    | set(FIELD_ENUMS)
    | set(INT_RANGES)
    | ID_LISTS
    | {"object", "problem", "also", "payload"}
)


def _strings(value) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield from _strings(k)
            yield from _strings(v)
    elif isinstance(value, (list, tuple)):
        for v in value:
            yield from _strings(v)


def _check_text(name: str, value, limit: int) -> None:
    if not isinstance(value, str):
        raise invalid(f"{name} must be a string.")
    if len(value) > limit:
        raise invalid(f"{name} is {len(value)} characters; keep it to {limit} or fewer.")


def _check_fields(fields: dict) -> None:
    if not isinstance(fields, dict):
        raise invalid("fields must be an object.")
    for name, value in fields.items():
        _check_field_name(name)
        _check_field_value(name, value)


def _check_field_name(name: str) -> None:
    # Server-stamped fields are set by the server; a caller who sends one is refused outright.
    if name in SERVER_FIELDS:
        raise invalid(f"'{name}' is filled by the server; leave it out.")
    if name not in CLIENT_FIELDS:
        raise invalid(f"Unknown event field '{name}'; allowed: {', '.join(sorted(CLIENT_FIELDS))}.")


def _check_field_value(name: str, value) -> None:
    # Each name has one rule. Order matters: a name listed in two tables takes the first match.
    if name in TEXT_LIMITS:
        _check_text(name, value, TEXT_LIMITS[name])
    elif name in FIELD_ENUMS:
        _check_enum(name, value)
    elif name in INT_RANGES:
        _check_whole_number(name, value)
    elif name in ("object", "problem"):
        _check_object_ref(name, value)
    elif name == "also":
        _check_also(value)
    elif name in ID_LISTS:
        _check_id_list(name, value)
    elif name == "payload":
        _check_payload(value)


def _check_enum(name: str, value) -> None:
    if not isinstance(value, str) or value not in FIELD_ENUMS[name]:
        raise invalid(f"{name} must be one of {', '.join(sorted(FIELD_ENUMS[name]))}.")


def _check_whole_number(name: str, value) -> None:
    lo, hi = INT_RANGES[name]
    # bool is an int subclass in Python, so True would pass as 1 unless refused here.
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        raise invalid(f"{name} must be a whole number from {lo} to {hi}.")


def _check_object_ref(name: str, value) -> None:
    if not isinstance(value, str) or not OBJECT_RE.fullmatch(value):
        raise invalid(f"{name} must look like concept:<id>, problem:<id> or inbox:<slug>.")


def _check_also(value) -> None:
    if not isinstance(value, list) or not all(
        isinstance(v, str) and OBJECT_RE.fullmatch(v) for v in value
    ):
        raise invalid('also must be a list like ["concept:<id>"].')


def _check_id_list(name: str, value) -> None:
    if not isinstance(value, list) or not all(
        isinstance(v, str) and ID_RE.fullmatch(v) for v in value
    ):
        raise invalid(f"{name} must be a list of mistake ids.")


def _check_payload(value) -> None:
    if not isinstance(value, dict):
        raise invalid("payload must be an object.")
    try:  # NaN or Infinity would write a line that is not JSON
        json.dumps(value, allow_nan=False)
    except ValueError, TypeError:
        raise invalid("payload values must be plain JSON (no NaN or Infinity).") from None
    for s in _strings(value):
        _check_text("A payload value", s, TEXT_LIMIT)
