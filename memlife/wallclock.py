"""Pin the process wall clock to a world's day (bench harness only, never product code).

A world drives its own clock through the adapter. Anything that still reads `time.time()`,
`datetime.now()` or `date.today()` sees the run date instead, so a relative date could resolve
differently on another day. `pin` shifts those three by a constant offset (time keeps moving, so
locks and timeouts behave) so the process reads the world's day at 06:00 UTC, the adapter's stamp.
"""

from __future__ import annotations

import datetime as _dt
import sys
import time

_REAL_TIME = time.time
_REAL_DATETIME = _dt.datetime
_REAL_DATE = _dt.date
_offset = [0.0]


class _Meta(type):
    """isinstance/issubclass against the shim means the real class: real instances stay valid."""

    def __instancecheck__(cls, obj):
        return isinstance(obj, cls._real)

    def __subclasscheck__(cls, sub):
        return issubclass(sub, cls._real)


class _DateTime(_REAL_DATETIME, metaclass=_Meta):
    _real = _REAL_DATETIME

    @classmethod
    def now(cls, tz=None):
        return _REAL_DATETIME.fromtimestamp(_REAL_TIME() + _offset[0], tz)

    @classmethod
    def today(cls):
        return cls.now()

    @classmethod
    def utcnow(cls):
        return _REAL_DATETIME.fromtimestamp(_REAL_TIME() + _offset[0], _dt.UTC).replace(tzinfo=None)


class _Date(_REAL_DATE, metaclass=_Meta):
    _real = _REAL_DATE

    @classmethod
    def today(cls):
        return _REAL_DATETIME.fromtimestamp(_REAL_TIME() + _offset[0]).date()


def _now() -> float:
    return _REAL_TIME() + _offset[0]


def _rebind() -> None:
    """Point `datetime`, `date` and `time.time` names in loaded keepfold and memlife modules (and
    the stdlib `datetime`/`time` modules for later imports) at the shims."""
    _dt.datetime, _dt.date, time.time = _DateTime, _Date, _now
    for name, mod in list(sys.modules.items()):
        if mod is None or not name.startswith(("keepfold", "memlife")) or name == __name__:
            continue
        for attr, val in list(vars(mod).items()):
            if val is _REAL_DATETIME:
                setattr(mod, attr, _DateTime)
            elif val is _REAL_DATE:
                setattr(mod, attr, _Date)
            elif val is _REAL_TIME:
                setattr(mod, attr, _now)


def pin(day: str) -> None:
    """Make the process read `day` (ISO) at 06:00 UTC as now. Call again to move to another day."""
    target = _REAL_DATETIME.fromisoformat(day).replace(hour=6, tzinfo=_dt.UTC).timestamp()
    _offset[0] = target - _REAL_TIME()
    _rebind()


def unpin() -> None:
    """Back to the real clock."""
    _offset[0] = 0.0
    _dt.datetime, _dt.date, time.time = _REAL_DATETIME, _REAL_DATE, _REAL_TIME
    for name, mod in list(sys.modules.items()):
        if mod is None or not name.startswith(("keepfold", "memlife")) or name == __name__:
            continue
        for attr, val in list(vars(mod).items()):
            if val is _DateTime:
                setattr(mod, attr, _REAL_DATETIME)
            elif val is _Date:
                setattr(mod, attr, _REAL_DATE)
            elif val is _now:
                setattr(mod, attr, _REAL_TIME)
