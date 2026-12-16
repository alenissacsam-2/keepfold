"""The cached level fold is keyed by a hash of the code that computes it. `levels` is a package and
foldcache hashes one file per module name, so every submodule must be named in `levels.SPEC`: an
edit to one that the hash missed would leave stale stored levels after an upgrade."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

from keepfold import foldcache, levels


def _submodules() -> list[str]:
    folder = Path(levels.__file__).parent
    return [f"keepfold.levels.{p.stem}" for p in sorted(folder.glob("[a-z]*.py"))]


def test_every_submodule_of_levels_is_named_in_its_spec():
    assert _submodules()
    assert set(_submodules()) <= set(levels.SPEC.modules)


def test_an_edit_to_any_levels_module_changes_the_code_hash(monkeypatch, tmp_path):
    foldcache.code_hash.cache_clear()
    before = foldcache.code_hash(levels.SPEC.modules)
    real_find_spec = importlib.util.find_spec
    for name in ["keepfold.levels", *_submodules()]:
        edited = tmp_path / f"{name}.py"
        edited.write_bytes(Path(real_find_spec(name).origin).read_bytes() + b"\n# an edit\n")

        def find_spec(module, *args, name=name, edited=edited):
            if module == name:
                return SimpleNamespace(origin=str(edited))
            return real_find_spec(module, *args)

        with monkeypatch.context() as patched:
            patched.setattr(importlib.util, "find_spec", find_spec)
            foldcache.code_hash.cache_clear()
            assert foldcache.code_hash(levels.SPEC.modules) != before, name
    foldcache.code_hash.cache_clear()
    assert foldcache.code_hash(levels.SPEC.modules) == before
