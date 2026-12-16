"""Levels as pure folds over events.

Nothing here is stored: every state is recomputed from the event log on demand. The package keeps
the old `keepfold.levels` import path: its modules are named for their jobs and `pkgforward`
copies their names here, so a patch on `keepfold.levels` reaches the module that reads the name.
"""

from keepfold import pkgforward

from . import accumulator, cached, cells, facts, folds, items, rating, states

pkgforward.install(__name__, (states, items, rating, facts, cells, accumulator, folds, cached))
