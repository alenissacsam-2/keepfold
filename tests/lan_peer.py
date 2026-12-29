"""A LAN peer in a process of its own, for test_sync_lan_two_process.py:

    lan_peer.py <home> <vault> <relay>

Runs as the device whose keys are in <home> (a temp home with the file credential store, patched
in as `Path.home`; never the real one), listens on 127.0.0.1 with a free port and prints `PORT <n>`.
Then reads one command per line on stdin and answers each with `OK` or `ERR <code>`:
    window                  open the pairing window
    responder               answer pair probes on 127.0.0.1 (the app's look finds this peer)
    idle                    wait until no round of this vault is running
    code <kid>              print the session code shown for a guest
    approve <kid> <code>    approve a waiting device (`pairing.approve`); `OK <joined code>` for a
                            guest of a LAN session (the code the person types on the new computer)
    approve-any             wait for a guest's session, approve it with its own code
    revoke <kid>            revoke a device (`pairing.revoke`)
    quit                    stop"""

import sys
import time
from pathlib import Path


def main(home: Path, vault_path: Path, relay_path: Path) -> None:
    Path.home = classmethod(lambda cls: home)  # type: ignore[method-assign]
    from keepfold import credstore
    from keepfold.sync import engine, pairing, relay
    from keepfold.sync.lan import server as srv
    from keepfold.vault import Vault, VaultError

    credstore.use(None)
    assert credstore.is_file()
    srv.ROUND_DELAY = 0.3  # the round after a visit, quick
    srv.GUEST_GAP = 0.0  # the test pairs a guest in a few steps
    vault = Vault(vault_path)
    server = srv.Server(vault, port=0, host="127.0.0.1", folder=relay_path).start()
    print(f"PORT {server.port}", flush=True)
    done: dict = {}
    responders: list = []
    for line in sys.stdin:
        cmd, *args = line.split()
        try:
            if cmd == "window":
                server.open_pair_window()
            elif cmd == "responder":  # answer pair probes, on loopback only (never a broadcast)
                from keepfold.sync.lan import discover

                responders.append(
                    discover.Responder(server, bind="127.0.0.1", pair_only=True).start()
                )
            elif cmd == "idle":  # wait until no round of this vault is running
                with vault.job_lock(engine.LOCK, 120.0, "busy"):
                    pass
            elif cmd == "code":  # the code the first computer's screen shows for this guest
                print(f"CODE {server.guest_codes[args[0]]}", flush=True)
                continue
            elif cmd == "approve-any":  # what a person does with the code on the two screens
                # the code shows (guest_codes) a moment before the guest's request is merged in the
                # relay and its session bound (its DONE): approve only once both are there
                for _ in range(300):
                    if server.guest_codes:
                        kid = next(iter(server.guest_codes))
                        if relay.pending_path(relay_path, kid).is_file() and pairing.lan_bound(
                            kid, time.time()
                        ):
                            break
                    time.sleep(0.1)
                kid, shown = next(iter(server.guest_codes.items()))
                done = pairing.approve(vault, relay_path, kid, shown)
            elif cmd == "approve":
                done = pairing.approve(vault, relay_path, args[0], args[1])
            elif cmd == "revoke":
                pairing.revoke(vault, relay_path, args[0])
            elif cmd == "quit":
                print("OK", flush=True)
                break
            print(f"OK {done['joined_code']}" if "joined_code" in done else "OK", flush=True)
            done = {}
        except VaultError as e:
            print(f"ERR {e.code}", flush=True)
    for r in responders:
        r.stop()
    server.stop()


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]))
