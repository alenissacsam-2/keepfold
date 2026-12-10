"""Merge the chart's team.yaml (ConfigMap) into the one on the volume.

The ConfigMap's keys win. Every other key stays as it is, because the server writes some itself
(`backup_recovery` from `backup-setup`) and a plain copy would erase them. With no target file, the
ConfigMap's file is the start. The result is written to a temp file in the same folder, then
os.replace'd, so a stop never leaves half a file.

shortcut: top-level keys only (a nested map is replaced whole), and a key dropped from the
ConfigMap stays in the volume's file; edit the file by hand to remove it.

Usage: merge_team_yaml.py <configmap team.yaml> <volume team.yaml>
"""

import os
import sys
import tempfile
from pathlib import Path

from ruamel.yaml import YAML


def _load(path: Path) -> dict:
    data = YAML(typ="safe").load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(data, dict):
        raise SystemExit(f"{path} is not `key: value` lines")
    return data


def merge(source: Path, target: Path) -> None:
    merged = _load(target) if target.exists() else {}
    merged.update(_load(source))
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".team.yaml.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            YAML(typ="safe").dump(merged, f)
        os.replace(tmp, target)
    except BaseException:
        os.unlink(tmp)
        raise


if __name__ == "__main__":
    merge(Path(sys.argv[1]), Path(sys.argv[2]))
