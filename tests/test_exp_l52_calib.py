"""The L52 fixture is deterministic and its inline curve is the real one."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import exp_l52_calib as l52


def test_fixture_is_deterministic():
    assert l52.generate_student(2) == l52.generate_student(2)
    assert l52.generate_student(2) != l52.generate_student(3)
    assert l52.run(l52.generate_student(2), "calib") == l52.run(l52.generate_student(2), "calib")
    assert abs(l52.fast_p(5.0, 3.5) - l52.real_p(5.0, 3.5)) < 1e-9
