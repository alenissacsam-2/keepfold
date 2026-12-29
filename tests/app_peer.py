"""A fresh Keepfold app in a process of its own, for test_app_devices_join_two_process.py:

    app_peer.py <home> <first computer's port>

Serves the app on 127.0.0.1 (a free port) with no notes folder; <home> is a temp home (the file
credential store, patched in as `Path.home`; never the real one). Prints `PORT <n> TOKEN <t>`, then
runs until the test kills it. It reads no stdin: a blocked read of a pipe makes the git processes
of the join (which inherit it) hang on Windows. The new computer's look only probes 127.0.0.1 at
the first computer's port, never a broadcast, and waits 6 s for the answer (a loaded runner
missed the real 1.5 s); the join polls faster than the real 15 s."""

import sys
from functools import partial
from pathlib import Path


def main(home: Path, first_port: int) -> None:
    Path.home = classmethod(lambda cls: home)  # type: ignore[method-assign]
    from keepfold import credstore
    from keepfold.app import server
    from keepfold.sync.lan import discover, joining

    credstore.use(None)
    assert credstore.is_file()
    joining.POLL = 1.0
    real = discover.find_pair_windows
    look = partial(real, targets=["127.0.0.1"], timeout=6.0)
    discover.find_pair_windows = lambda port, **kw: look(first_port)
    srv, app = server.make_server(None)
    print(f"PORT {app.port} TOKEN {app.token}", flush=True)
    srv.serve_forever(poll_interval=0.05)


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]))
