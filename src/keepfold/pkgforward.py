"""Make a package of submodules answer to patches as if it were the one module it replaced.

A module that grew into a package keeps its old import path: `__init__` copies every public
name of its submodules, and `install` swaps the package's class so that setting or deleting a
name on the package also sets or deletes it on the submodule that owns (and reads) it.
Without that, `monkeypatch.setattr(package, "NAME", x)` would change a copy no code reads and
the test would pass while testing nothing.

Each submodule lists the names it owns in `__all__`, private ones included. A name a submodule
rebinds with `global` goes in `live`: the package reads and writes the owner's value, never a
copy. Submodules import their siblings as modules (`from . import files`; `files.NAME`) for the
names a patch may replace, so the patch reaches the code that reads them.
"""

import sys
import types


def _live_name(name: str, owner: types.ModuleType) -> property:
    """A property reading `owner.name` live. It has a setter and a deleter, so pytest's
    monkeypatch sees a data descriptor and restores the value by setting it back."""

    def read(_package):
        return getattr(owner, name)

    def write(_package, value):
        setattr(owner, name, value)

    def delete(_package):
        delattr(owner, name)

    return property(read, write, delete)


def install(
    package: str,
    modules: tuple[types.ModuleType, ...],
    live: dict[str, types.ModuleType] | None = None,
) -> None:
    """Copy the submodules' `__all__` names into `package` and forward later writes to them."""
    live = live or {}
    pkg = sys.modules[package]
    owner: dict[str, types.ModuleType] = {}
    for module in modules:
        for name in module.__all__:
            assert name not in owner, f"{name} is defined in two modules of {package}"
            owner[name] = module
            if name not in live:
                pkg.__dict__[name] = getattr(module, name)
    # a submodule name that was also a public name would be hidden by the module itself
    assert not owner.keys() & {m.__name__.rpartition(".")[2] for m in modules}

    class _Package(types.ModuleType):
        """A write or delete of a public name goes to its owner too."""

        def __setattr__(self, name: str, value) -> None:
            home = owner.get(name)
            if home is not None and name not in live:
                setattr(home, name, value)
            super().__setattr__(name, value)

        def __delattr__(self, name: str) -> None:  # mock.patch's exit deletes, then sets back
            home = owner.get(name)
            if home is not None and name not in live:
                delattr(home, name)
            super().__delattr__(name)

    for name, home in live.items():
        setattr(_Package, name, _live_name(name, home))
    pkg.__class__ = _Package
