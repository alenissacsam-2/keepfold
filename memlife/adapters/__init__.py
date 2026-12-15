"""MemLife memory-system adapters.

`ADAPTERS` maps a system name to its adapter class and `make_adapter` builds one. Keepfold's
adapters are the headline rows; the rivals (MemPalace, Basic Memory, Mem0, Graphiti) are driven
through JSON-lines drivers in their own virtual environments, never in Keepfold's. Importing
this package must stay cheap: no adapter loads its memory system until it is used.
"""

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
