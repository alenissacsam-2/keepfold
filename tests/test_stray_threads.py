"""conftest.end_app_jobs: a test never leaves an app job thread running for the next one."""

import threading
import time

from conftest import end_app_jobs


def test_a_job_thread_ends_before_the_test_is_done_but_the_loops_are_left():
    done, stop = [], threading.Event()
    job = threading.Thread(target=lambda: (time.sleep(0.3), done.append(1)), daemon=True,
                           name="keepfold-app-Some job")
    loop = threading.Thread(target=stop.wait, daemon=True, name="keepfold-app-watch")
    job.start()
    loop.start()
    try:
        t = time.monotonic()
        end_app_jobs(wait_s=10)
        assert done and not job.is_alive()
        assert loop.is_alive() and time.monotonic() - t < 5
    finally:
        stop.set()
        loop.join(5)


def test_the_brains_after_answer_threads_end_too():
    done = []
    for name in ("keepfold-prefetch", "keepfold-brain-warm"):
        threading.Thread(target=lambda: (time.sleep(0.3), done.append(1)), daemon=True,
                         name=name).start()
    end_app_jobs(wait_s=10)
    assert done == [1, 1]
