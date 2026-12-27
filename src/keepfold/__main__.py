"""`python -m keepfold`: the same entry as the `keepfold` console script (keepfold.entry.main)."""

import sys

if __name__ == "__main__":
    if sys.argv[1:3] == ["brain", "--vault"] and len(sys.argv) == 4:
        # what brain_client spawns: skip the CLI's imports (seconds), a client waits for the ping
        from pathlib import Path

        from keepfold import brain_host, localstate_move, taint

        taint.cap_blas()
        localstate_move.announce(background=True)  # this brain reads the local-state pointer
        raise SystemExit(brain_host.run(Path(sys.argv[3])))
    from keepfold.entry import main

    main()
