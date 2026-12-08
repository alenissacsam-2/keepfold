"""MemLife memory-system adapters."""

from .base import Adapter
from .keepfold import KeepfoldAdapter, KeepfoldToolsAdapter

ADAPTERS: dict[str, type[Adapter]] = {
    "keepfold": KeepfoldAdapter,
    "keepfold-tools": KeepfoldToolsAdapter,
}


def make_adapter(system: str, **kwargs) -> Adapter:
    """Instantiate a registered adapter by name."""
    cls = ADAPTERS.get(system)
    if cls is None:
        known = ", ".join(sorted(ADAPTERS))
        raise ValueError(f"Unknown system {system!r}; expected one of: {known}")
    return cls(**kwargs)


__all__ = ["ADAPTERS", "Adapter", "KeepfoldAdapter", "KeepfoldToolsAdapter", "make_adapter"]
