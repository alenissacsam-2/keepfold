"""web/src/solar.ts against published sun times (web/scripts/solar.test.mjs, run by node's own test
runner, the same command as `npm test` in web/). Skips without node 22+ or without web/node_modules
(some scripts import react; CI runs `npm test` in its web job, which installs them)."""

import shutil
import subprocess
from pathlib import Path

import pytest

WEB = Path(__file__).resolve().parent.parent / "web"
NODE = shutil.which("node")


def _node_ok() -> bool:
    if NODE is None:
        return False
    out = subprocess.run([NODE, "--version"], capture_output=True, text=True, timeout=30).stdout
    return int(out.lstrip("v").split(".")[0]) >= 22


@pytest.mark.skipif(not _node_ok(), reason="needs node 22+")
@pytest.mark.skipif(not (WEB / "node_modules").is_dir(), reason="needs npm ci in web/")
def test_solar_altitude_and_sky_phases_match_the_published_sun_times():
    run = subprocess.run(
        [NODE, "--experimental-strip-types", "--test", "scripts/*.test.mjs"],
        cwd=WEB,
        capture_output=True,
        text=True,
        timeout=120,
    )
    failed = [b for b in run.stdout.split("# Subtest:") if "not ok" in b]  # the failing ones, whole
    assert run.returncode == 0, "".join(failed)[-4000:] or run.stdout[-3000:] + run.stderr[-1500:]
