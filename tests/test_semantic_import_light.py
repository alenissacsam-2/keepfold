"""`import keepfold.semantic` stays light: numpy, the claims/review/reflect fold stack and the
network stack load at first use, not at import (R57b). A fresh process, so no other test's
imports count."""

import subprocess
import sys

DEFERRED = ("numpy", "urllib.request", "keepfold.claims", "keepfold.review", "keepfold.reflect")


def test_semantic_import_defers_heavy_modules():
    code = ("import sys, keepfold.semantic\n"
            f"print([m for m in {DEFERRED!r} if m in sys.modules])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "[]", out.stdout


def test_deferred_names_work_on_first_use():
    code = ("import keepfold.semantic as s, keepfold._proc as p, sys\n"
            "assert 'numpy' not in sys.modules\n"
            "assert s.np.float32 is not None and 'numpy' in sys.modules\n"
            "assert s.np.__name__ == 'numpy'\n"  # rebound to the real module after first use
            "assert p.urllib.request.getproxies is not None\n")
    subprocess.run([sys.executable, "-c", code], check=True)
