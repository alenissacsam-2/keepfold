"""Let a package stand in for the one module it replaced.

A package such as `keepfold.brainmap` keeps the import names of the module it grew out of:
`install` copies every name a submodule lists in `__all__` onto the package, and routes a later
write or delete of such a name (`monkeypatch.setattr(brainmap, "N_BRIDGES", 1)`) to the
submodule that owns it. Without that routing the patch would change a copy that no code reads.
Submodules read each other's names as `module.NAME`, so the patched value is the one they see.
Used by the package `__init__` files only; it imports nothing from keepfold.
"""

import sys
import types


def install(package: str, modules: tuple[types.ModuleType, ...]) -> None:
    """Re-export each module's `__all__` names on `package` and forward writes to the owner."""
    pkg = sys.modules[package]
    owner: dict[str, types.ModuleType] = {}
    for module in modules:
        for name in module.__all__:
            assert name not in owner, f"{name} is defined in two {package} modules"
            owner[name] = module
            setattr(pkg, name, getattr(module, name))
    # a submodule named like a public name would be hidden behind that name
    assert not owner.keys() & {m.__name__.rpartition(".")[2] for m in modules}

    class _Package(types.ModuleType):
        def __setattr__(self, name: str, value) -> None:
            if name in owner:
                setattr(owner[name], name, value)
            super().__setattr__(name, value)

        def __delattr__(self, name: str) -> None:  # mock.patch's exit deletes, then sets back
            if name in owner:
                delattr(owner[name], name)
            super().__delattr__(name)

    pkg.__class__ = _Package
