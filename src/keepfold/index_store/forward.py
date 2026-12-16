"""Make a package that was one module behave like it: a patch on the package reaches the code.

`keepfold.index_store` and `keepfold.index` each used to be a single module that tests patch
(`monkeypatch.setattr(index_store, "BATCH", 8)`). The names now live in submodules that read each
other as `consts.BATCH`, so `forward_names` copies every exported name into the package, and
makes a later write or delete of one reach the submodule that owns it. Without that, the patch
would change a copy no code reads and the test would pass while testing nothing.
"""

from __future__ import annotations

import types


class _ForwardingModule(types.ModuleType):
    """The package's module class: a write or delete of an exported name goes to its owner too."""

    def __setattr__(self, name: str, value) -> None:
        owner = self.__dict__["_OWNER"].get(name)
        if owner is not None:
            setattr(owner, name, value)
        super().__setattr__(name, value)

    def __delattr__(self, name: str) -> None:  # mock.patch's exit deletes, then sets the old value
        owner = self.__dict__["_OWNER"].get(name)
        if owner is not None:
            delattr(owner, name)
        super().__delattr__(name)


def forward_names(package: types.ModuleType, modules: tuple[types.ModuleType, ...]) -> None:
    """Export every name in the `__all__` of `modules` from `package`, and forward writes to it.
    Each module imports only the ones before it, and no name is exported by two of them."""
    owner: dict[str, types.ModuleType] = {}
    namespace = vars(package)
    for module in modules:
        for name in module.__all__:
            assert name not in owner, f"{name} is defined in two {package.__name__} modules"
            owner[name] = module
            namespace[name] = getattr(module, name)
    namespace["_OWNER"] = owner
    package.__class__ = _ForwardingModule
