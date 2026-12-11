"""MemLife memory-system adapters."""

from .base import Adapter
from .basic_memory import BasicMemoryAdapter
from .graphiti import GraphitiAdapter
from .keepfold import KeepfoldAdapter, KeepfoldToolsAdapter
from .mem0_oss import Mem0Adapter
from .mempalace import MemPalaceAdapter

ADAPTERS: dict[str, type[Adapter]] = {
    "keepfold": KeepfoldAdapter,
    "keepfold-tools": KeepfoldToolsAdapter,
    "mempalace": MemPalaceAdapter,
    "basic-memory": BasicMemoryAdapter,
    "mem0": Mem0Adapter,
    "graphiti": GraphitiAdapter,
}


def make_adapter(system: str, **kwargs) -> Adapter:
    """Instantiate a registered adapter by name."""
    cls = ADAPTERS.get(system)
    if cls is None:
        known = ", ".join(sorted(ADAPTERS))
        raise ValueError(f"Unknown system {system!r}; expected one of: {known}")
    return cls(**kwargs)


__all__ = [
    "ADAPTERS",
    "Adapter",
    "BasicMemoryAdapter",
    "GraphitiAdapter",
    "KeepfoldAdapter",
    "KeepfoldToolsAdapter",
    "Mem0Adapter",
    "MemPalaceAdapter",
    "make_adapter",
]
