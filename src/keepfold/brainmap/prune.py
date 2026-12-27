"""Exact pruning of the brain's all-pairs dot-product searches (the nearest-pages table and the
bridges): pages are put into cells by a seeded spherical k-means, and a cell is skipped for a
page when no vector in it can reach what the page needs. A cell has a unit centre and an angle
`rho` to its farthest member, so a member's angle to a page is at least the page's angle to the
centre minus `rho` (the triangle inequality on the sphere), and its dot product at most
|page| x (the cell's largest norm) x cos of that angle. Callers skip a cell only when that
bound is below what they need, so what they find is what a dense search finds (up to the last
bits of a dot product, which depend on the shape of the matrix product). Used by
`neighbours._knn` and `bridges._bridge_hits`; a search that would prune little gives the dense
path back."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

__all__ = [
    "Cells",
    "make_cells",
    "upper",
    "unit_rows",
    "usable",
    "PER_CELL",
    "MAX_CELLS",
    "MIN_CELLS",
]

PER_CELL = 400  # pages a cell holds, about
MIN_CELLS, MAX_CELLS = 16, 128
ROUNDS = 4  # k-means rounds
ANGLE_SLACK = 5e-3  # radians added to every cell radius: the float32 dot products of unit rows
# are off by 1e-6, which near cos = 1 is an angle of 1.4e-3
DOT_SLACK = 1e-4  # of |page| x |largest norm in the cell|, added to every bound
STRAGGLE = 0.05  # share of the rows kept out of the cells' radii
TRAIN = 12_000  # rows the k-means rounds look at
CHUNK = 8192  # rows of one assignment step


@dataclass
class Cells:
    """A partition of the rows of a matrix into cells."""

    label: np.ndarray  # each row's cell
    order: np.ndarray  # the rows by cell, ascending within a cell
    start: np.ndarray  # where each cell's rows begin in `order`
    size: np.ndarray  # how many rows each cell has
    centre: np.ndarray  # (cells, dim) float32, unit
    rho: np.ndarray  # each cell's largest angle from its centre, with the slack (float64)
    big: np.ndarray  # each cell's largest row norm (float64)

    def rows(self, cell: int) -> np.ndarray:
        """The rows of a cell, ascending."""
        return self.order[self.start[cell] : self.start[cell] + self.size[cell]]


def usable(x: np.ndarray) -> bool:
    """Whether the bounds hold for `x`: every entry is a finite number."""
    return bool(np.isfinite(x).all())


def unit_rows(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The rows of `x` divided by their norms (a zero row stays zero), and the norms (float64)."""
    norm = np.linalg.norm(x, axis=1).astype(np.float64)
    safe = np.where(norm > 0, norm, 1.0).astype(np.float32)
    return x / safe[:, None], norm


def _assign(xh: np.ndarray, centre: np.ndarray) -> np.ndarray:
    """Each row's nearest centre by dot product (the lower cell on a tie)."""
    out = np.empty(len(xh), np.int64)
    for s in range(0, len(xh), CHUNK):
        out[s : s + CHUNK] = (xh[s : s + CHUNK] @ centre.T).argmax(1)
    return out


def _centres(xh: np.ndarray, label: np.ndarray, count: int, old: np.ndarray) -> np.ndarray:
    """The unit mean of each cell's rows; an empty cell (or a zero mean) keeps its old centre.
    The sums are one-hot matrix products over blocks of rows (np.add.reduceat over 2-D float64
    was 10 times slower)."""
    mean = np.zeros((count, xh.shape[1]), np.float64)
    for s in range(0, len(xh), CHUNK):
        part = label[s : s + CHUNK]
        hot = np.zeros((count, len(part)), np.float32)
        hot[part, np.arange(len(part))] = 1
        mean += hot @ xh[s : s + CHUNK]
    norm = np.linalg.norm(mean, axis=1)
    ok = norm > 1e-12
    out = old.astype(np.float64).copy()
    out[ok] = mean[ok] / norm[ok, None]
    return out.astype(np.float32)


def make_cells(x: np.ndarray, count: int, seed: int = 0) -> Cells:
    """`count` cells over the rows of `x`: `ROUNDS` rounds of spherical k-means on a seeded sample
    of at most TRAIN rows, then every row to its nearest centre. The same matrix gives the same
    cells."""
    xh, norm = unit_rows(x)
    rng = np.random.default_rng(seed)
    train = xh if len(xh) <= TRAIN else xh[np.sort(rng.choice(len(xh), TRAIN, replace=False))]
    centre = train[rng.choice(len(train), count, replace=False)].copy()
    for _ in range(ROUNDS):
        centre = _centres(train, _assign(train, centre), count, centre)
    label = _assign(xh, centre)
    angle = np.zeros(len(x))
    for s in range(0, len(x), CHUNK):
        r = slice(s, s + CHUNK)
        cos = np.einsum("ij,ij->i", xh[r], centre[label[r]]).astype(np.float64)
        angle[r] = np.where(norm[r] > 0, np.arccos(np.clip(cos, -1, 1)), 0.0)
    # the STRAGGLE share of rows farthest from their centre (outliers, which would stretch the
    # radius of the cell they fell into) go to one last cell that is never skipped
    label[angle > np.quantile(angle, 1 - STRAGGLE)] = count
    return _describe(norm, label, angle, centre, count + 1)


def _describe(norm, label, angle, centre, count: int) -> Cells:
    """The cells of `label`, the last of them the stragglers' (any centre does, its radius is pi):
    members, and the radius and largest norm of each."""
    order = np.argsort(label, kind="stable")
    size = np.bincount(label, minlength=count)
    start = np.cumsum(size) - size
    centre = np.concatenate([centre, centre[:1]])
    rho, big = np.zeros(count), np.zeros(count)
    full = size > 0
    rho[full] = np.maximum.reduceat(angle[order], start[full])
    big[full] = np.maximum.reduceat(norm[order], start[full])
    rho = np.minimum(rho + ANGLE_SLACK, np.pi)
    rho[-1] = np.pi
    return Cells(label, order, start, size, centre, rho, big)


def upper(xh: np.ndarray, norm: np.ndarray, cells: Cells) -> np.ndarray:
    """For each row given (unit rows `xh` of norms `norm`), a number no member of a cell has a dot
    product with it above: (rows, cells) float64."""
    cos = np.clip((xh @ cells.centre.T).astype(np.float64), -1.0, 1.0)
    # cos of (the angle to the centre - rho), or 1 inside the radius, never below 0
    beyond = cos * np.cos(cells.rho) + np.sqrt(1.0 - cos * cos) * np.sin(cells.rho)
    reach = np.maximum(np.where(cos >= np.cos(cells.rho), 1.0, beyond), 0.0)
    return norm[:, None] * cells.big[None, :] * (reach + DOT_SLACK)
