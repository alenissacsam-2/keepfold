"""`keepfold/appdata.py` (stdlib only), the module that lists and removes Keepfold's data folders.

The setup modules that need it import `appdata` from here: build.py bundles the file beside the
exe, and a checkout (tests, `python installer/setup_app.py`) finds it in `src/keepfold`.
"""

import sys
from pathlib import Path

try:  # keepfold/appdata.py, stdlib only: build.py bundles it beside this file
    import appdata
except ImportError:  # from a checkout (tests, `python installer/setup_app.py`)
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "keepfold"))
    import appdata

__all__ = ["appdata"]
