"""Background jobs: one long action at a time with a progress line (`Job`), and the holder that
starts them on a thread and reports Busy while one runs (`Jobs`)."""

from __future__ import annotations

import threading
import time

from keepfold.app import status
from keepfold.app.routes._common import Busy
from keepfold.secret_rules import log_exc as _log_exc

__all__ = (
    "Job",
    "Jobs",
)


class Job:
    def __init__(self, name: str, section: str, cancellable: bool):
        self.name, self.section, self.cancellable = name, section, cancellable
        self.lines: list[str] = []
        self.result = self.error = None
        # monotonic: durations only, so a clock change mid-import never shows negative seconds
        self.running, self.started, self.ended = True, time.monotonic(), None
        self.cancelled = threading.Event()
        self.proc = None
        self.steps: dict | None = None  # a stepped job's place (`progress`)

    def progress(self, step: int, steps: int, done: int, total: int, label: str) -> None:
        """Where a stepped job is: step `step` of `steps`, named `label`, `done` of `total` in
        it. The overall share never goes back."""
        frac = min(max(done / total, 0.0), 1.0) if total else 0.0
        overall = ((step - 1) + frac) / steps if steps else 0.0
        if self.steps is not None:
            overall = max(overall, self.steps["overall"])
        self.steps = {
            "step": step,
            "steps": steps,
            "label": label,
            "done": done,
            "total": total,
            "pct": round(frac * 100),
            "overall": overall,
            "at": time.monotonic(),
        }

    def say(self, line) -> None:
        self.lines.append(str(line)[:400])
        del self.lines[:-300]

    def cancel(self) -> None:
        self.cancelled.set()
        if self.proc is not None:
            try:
                self.proc.terminate()
            except OSError:
                pass

    def view(self) -> dict:
        out = {
            "name": self.name,
            "section": self.section,
            "running": self.running,
            "cancellable": self.cancellable,
            "line": self.lines[-1] if self.lines else "",
            "seconds": round((self.ended or time.monotonic()) - self.started, 1),
            "result": self.result,
            "error": self.error,
        }
        if (s := self.steps) is not None:
            took, overall = s["at"] - self.started, s["overall"]
            # time left from the pace so far, once there is a pace to go by
            eta = took * (1 - overall) / overall if overall >= 0.02 and took >= 2 else None
            out["progress"] = {
                **{k: s[k] for k in ("step", "steps", "label", "done", "total", "pct")},
                "overall": round(overall * 100),
                "eta_s": None if eta is None else round(eta),
            }
        return out


class Jobs:
    def __init__(self):
        self.lock = threading.Lock()
        self.cur: Job | None = None
        self.seq = 0
        self.on_end = None  # called with each job once it ends (the desktop app's notifier)

    def start(
        self, name: str, section: str, fn, *, cancellable: bool = False, quiet_errors: bool = False
    ) -> dict:
        """Run `fn(job)` on a thread; Busy while another job runs. `quiet_errors` reports an
        unexpected error by type only (browse jobs: a message could quote a page)."""
        with self.lock:
            if self.cur is not None and self.cur.running:
                raise Busy(f"Wait: {self.cur.name} is still running.")
            job = self.cur = Job(name, section, cancellable)
            self.seq += 1

        def body():
            try:
                job.result = fn(job)
            except Exception as e:  # noqa: BLE001  (reported on the page, never a traceback)
                from keepfold.vault import VaultError  # its messages are written for users

                job.error = (
                    type(e).__name__
                    if quiet_errors and not isinstance(e, ValueError | VaultError)
                    else str(e)[:500] or type(e).__name__
                )
                if not quiet_errors and not isinstance(e, ValueError | VaultError):  # refusals
                    _log_exc()
            finally:
                job.running, job.ended = False, time.monotonic()
                status.forget()  # a job may have changed what Status shows
                if self.on_end is not None:
                    try:
                        self.on_end(job)
                    except Exception:  # noqa: BLE001  (a notification never fails the job)
                        _log_exc()

        threading.Thread(target=body, daemon=True, name=f"keepfold-app-{name}").start()
        return {"job": name, "seq": self.seq}

    def view(self) -> dict:
        return {"job": self.cur.view() if self.cur else None, "seq": self.seq}

    def running(self) -> bool:
        return self.cur is not None and self.cur.running
