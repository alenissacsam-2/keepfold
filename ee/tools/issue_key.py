"""Make and sign Keepfold Business license keys. Run on the owner's own machine, never in CI.

  uv run --package keepfold-business python ee/tools/issue_key.py keygen --out <private key file>
  uv run --package keepfold-business python ee/tools/issue_key.py issue --key <private key file> \
      --firm "Acme Ltd" --team t-... --seats 25 --expires 2027-12-31

`keygen` writes the private key (owner-only) outside this repo and prints the kid and the public
key line for src/keepfold_business/keys.json. `issue` prints a KFB1 key; the firm's `team` is the
team id its `keepfold business license status` shows."""

from __future__ import annotations

import argparse
import base64
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from keepfold_business import license as lic

REPO = Path(__file__).resolve().parents[2]


def keygen(out: Path, kid: str) -> str:
    out = out.resolve()
    if out == REPO or REPO in out.parents:
        raise SystemExit(f"Refusing: {out} is inside the repo; give a path outside {REPO}.")
    priv = Ed25519PrivateKey.generate()
    pem = priv.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
    fd = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # never overwrites a key
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    if sys.platform == "win32":  # mode bits mean nothing there: drop inherited access instead
        user = os.environ.get("USERNAME", "")
        r = subprocess.run(
            ["icacls", str(out), "/inheritance:r", "/grant:r", f"{user}:F"],
            capture_output=True,
            check=False,
        )
        if r.returncode:
            print(f"warning: could not restrict {out}; do it by hand.", file=sys.stderr)
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return f'kid: {kid}\nkeys.json line:  "{kid}": "{base64.b64encode(pub).decode()}"'


def issue(key_file: Path, firm: str, team: str, seats: int, expires: str, kid: str) -> str:
    priv = serialization.load_pem_private_key(key_file.read_bytes(), password=None)
    if not isinstance(priv, Ed25519PrivateKey):
        raise SystemExit("That file is not an Ed25519 private key.")
    today = date.today().isoformat()
    return lic.sign(
        {
            "v": 1,
            "kid": kid,
            "firm": firm,
            "team": team,
            "seats": seats,
            "issued": today,
            "expires": expires,
            "plan": "business",
        },
        priv,
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("keygen")
    g.add_argument("--out", type=Path, required=True)
    g.add_argument("--kid", default=f"k{date.today().year}")
    i = sub.add_parser("issue")
    i.add_argument("--key", type=Path, required=True)
    i.add_argument("--kid", default=f"k{date.today().year}")
    i.add_argument("--firm", required=True)
    i.add_argument("--team", required=True)
    i.add_argument("--seats", type=int, required=True)
    i.add_argument("--expires", required=True, help="YYYY-MM-DD, the last day the key is valid")
    a = ap.parse_args(argv)
    if a.cmd == "keygen":
        print(keygen(a.out, a.kid))
    else:
        date.fromisoformat(a.expires)
        print(issue(a.key, a.firm, a.team, a.seats, a.expires, a.kid))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
