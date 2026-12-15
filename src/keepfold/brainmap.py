"""Brain v3, the neural network look: geometry and page layout.

Python owns the geometry and the layout; `assets/brain3d.js` only draws them. One implicit
brain volume (`inside`): a smooth union of two overlapping hemispheres, a temporal lobe per
side, a tucked cerebellum and a brainstem stub, with a shallow groove on top and gentle folds,
meshed once. Lobes (the dashboard clusters) get 3-D sites by classical MDS of 1 - affinity and
round regions by a centroidal capacity-constrained power diagram over seeded samples of the
volume (volume ~ count^0.65), with an empty gap at region borders. Pages sit in their region
by a PCA + kNN relaxation of their vectors in 3-D, partly transported to fill it (a hub shows
by its size, not its place); unsorted chats form a thick band under the brain. Each lobe takes
one of 8 validated colour slots (`_slots`), chosen so touching regions are as far apart as the
fixed SLOT_DE table allows; the names identify the topics, the colours only separate neighbours.
A big lobe splits into groups by meaning when they are stable over seeds, named by their titles'
words and kept a little apart in a full layout. Fibres are the wikilinks, the closest mutual
neighbours by meaning (CSLS) and a few bridges (each pair of lobes' closest pages), at most
MAX_AUTO automatic ones a page, as quadratic Béziers bundled toward the regions' centres. The
layout persists in `.keepfold/brain-layout.json` and grows incrementally; the app's last blob
in `.keepfold/brain-blob.json`, read back by a cold start whose inputs are the same, and what
its build kept between builds in `.keepfold/brain-memo.json`, for that process's next. It only
reads the vector cache: it never embeds and never downloads a model.

Builder choices (measured on the real vault, see the report of 17 Nov 2026):
- the mesh is surface nets (dual marching cubes, no case table): one vertex per crossed cell,
  projected onto the surface by two Newton steps, lit by the field's gradient;
- the affinity's shared-parent term is "same lobe kind";
- MDS axes go to front-back, left-right, up-down; the coordinates are whitened and each lobe
  set at its radius rank before the push apart (plain MDS crowded most lobes into the centre
  and made slab-shaped regions); then damped Lloyd moves round the regions while each lobe's
  two most affine lobes are pulled back toward touching it (fixed sites left 14 of 40 real
  regions as slabs; plain Lloyd lost the fixture's families); the cerebellum is its own pool
  when a routine lobe exists;
- the in-lobe relaxation repels by negative sampling (UMAP-style), is fitted to its region by
  mean and covariance, then moved 40 % of the way to its sliced optimal transport onto the
  region (closes the gaps between clumps; 40 % keeps in-lobe preservation near 0.7);
- hubs are no longer pulled into a nucleus at the lobe's centre (3 Dec, the owner's vault:
  meaning kept 0.552 -> 0.582, trustworthiness T(10) 0.853 -> 0.863, continuity C(10)
  0.907 -> 0.913 without the pull);
- a lobe's centre is the mean of its region's interior samples, its anchor the interior
  sample nearest that centre, its normal the anchor's direction from the brain's centre;
- a page new since the last layout goes to the similarity-weighted mean of its 3 nearest
  placed pages (one block matmul for all of them), so a near-duplicate lands by its twin;
  then new pages are pushed ROOM x their region's spacing off every other page (a grid hash),
  so points never stack; a stored layout without the "room" mark has its pages closer than
  REPAIR x spacing moved the same way, once;
- the layout's `added` holds when each page first entered it (`_now`), kept through rewrites
  and relayouts; a first layout and an old layout's pages have none, so an upgrade is never a
  burst of new pages; the blob's `nodes.added` carries the last ADDED_DAYS days of them for
  the app's growth moment;
- touching regions are lobes whose samples share a voxel or two face-adjacent ones of a
  32-cube grid; each lobe wants the hue of its site's circular order around the vertical axis
  spread evenly over the wheel; touching lobes get hues 60 degrees apart by colouring the
  touching graph with six hues (DSatur, backtracking), then each moves toward its wanted hue
  as far as its gaps allow; lobes that share a hex colour step 0.03 darker;
- `nodes.weight` (0-1, for the renderer's node size) is 0.6 log link degree + 0.25 log
  similar-fibre degree (each scaled by the vault's maximum) + 0.15 recency of `updated`
  (e-folding RECENT days before the newest page);
- a lobe that appears between relayouts is a guest in its most affine lobe's region; a
  region's spacing is its volume over every page in it, guests' pages included;
- a stored page also records whether it had a vector: pages new, moved or embedded since
  the last layout count toward the 20 % relayout threshold;
- the ring takes no tracts; `tracts` stay for the lobe inspector's "Strongest connections".
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import sqlite3
import time
from collections import Counter
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np

from keepfold import seams, semantic, vecmap, vecstore
from keepfold.browse import lists
from keepfold.events import EventLog
from keepfold.index import STOPWORDS
from keepfold.textnorm import WORD_RE
from keepfold.vault import VaultError

log = logging.getLogger(__name__)

VERSION = 3
REVISION = 2  # of the layout code: a bump relays every vault out once
LAYOUT = ".keepfold/brain-layout.json"
LEGEND = (
    "a colour separates the topics that touch, and the names tell them apart (eight "
    "colours serve every topic, so two far apart may share one); "
    "position = similar meaning (nearby points are related, distances "
    "are approximate); volume grows slower than the page count; counts are exact in "
    "text; bright fibres = your links; faint fibres = similar meaning; warm white "
    "fibres = bridges, the closest pages of two topics."
)

# the volume: ellipsoids as (centre, radii x, y above the centre, y below it, z)
HEMI = ((0.24, 0.0, 0.0), (0.44, 0.55, 0.40, 0.86))  # the right one; the left is its mirror
TEMPORAL = ((0.40, -0.25, 0.12), (0.22, 0.18, 0.18, 0.42))  # likewise
CEREBELLUM = ((0.0, -0.38, -0.55), (0.40, 0.17, 0.17, 0.26))
STEM = ((0.0, -0.30, -0.25), (0.0, -0.74, -0.36), 0.085)  # a capsule: two ends, a radius
SMOOTH = 0.08  # polynomial smooth-min width
GROOVE = (0.04, 0.06)  # depth and half-width of the longitudinal groove on top
FOLD = (0.015, 12.0)  # fold amplitude and wave number
BOX = ((-0.78, -0.88, -0.98), (0.78, 0.68, 0.98))  # holds the volume with a margin
GRID = 64  # mesh cells along the longest side of BOX
SAMPLES, MARGIN = 60000, 0.02  # volume samples, each at least MARGIN inside the surface
GAP = 0.02  # pages and region samples keep this far from a region border
AREA_EXP = 0.65
SPREAD = 0.3  # minimum site spacing, a share of the sum of two region radii
LLOYD, LLOYD_STEP = 10, 0.5  # site moves toward their cell's centroid, and how far each goes
TIES, TIE_PULL, TOUCH = 2, 1.0, 0.5  # each lobe's most affine lobes, pulled back toward
# TOUCH x the sum of the two regions' radii
FILL = 0.8  # sites stay inside this share of their pool's extent
FIT = 0.9  # a lobe's layout fills this share of its region's spread
FILL_OT = 0.7  # then goes this share of the way to filling its region evenly
RING_Y, RING_R, RING_W = -0.62, 0.75, 0.07  # the unsorted chats' band: height, radius, thickness
KNN, NEG, EPOCHS = 6, 5, 100  # in-lobe relaxation: attracting neighbours, repelling samples
N_NEAR, N_TRACTS, N_BEACONS, N_SIMILAR = 8, 150, 3, 5
SIMILAR_Q = 0.6  # similar fibres: mutual N_SIMILAR nearest, at least this quantile of their cosines
# bridges: each lobe pair's closest page pair, at least BRIDGE_MIN in cosine, the best N_BRIDGES
# (3 Dec, the owner's 1,431 lobe pairs: 45 bridges at 0.86, 60 at 0.85, 9 at 0.9)
BRIDGE_MIN, N_BRIDGES = 0.86, 60
# CSLS (2 cos - r(a) - r(b), r a page's mean cosine to its CSLS_K nearest) ranks similar pairs and
# bridges, so a generic page is not in every list (3 Dec, the owner's vault: k-occurrence skew
# 1.62 by cosine, 0.98 by CSLS); a page draws at most MAX_AUTO of them, the strongest
CSLS_K, MAX_AUTO = 10, 3
# a non-ring lobe of GROUP_MIN+ embedded pages splits in two (spherical k-means, GROUP_ROUNDS at
# most), and so does each half of GROUP_MIN+ pages, up to GROUP_MAX groups; a full layout keeps
# pages of two groups GROUP_GAP x the room of one group apart, so the groups read as patches
# (3 Dec, the owner's 85 groups: a page's nearest page in its group 0.83 -> 0.95 at 1.3, 0.96 at
# 1.5; the bench's meaning kept 0.551 -> 0.550 at 1.3, 0.549 at 1.5, 0.544 at 1.8)
GROUP_MIN, GROUP_MAX, GROUP_ROUNDS, GROUP_GAP = 60, 8, 30, 1.3
# ... a split only where both halves hold across GROUP_SEEDS seeded runs, a mean best-match
# Jaccard of GROUP_JACCARD or more, and a page stays in its half only when it follows it in
# GROUP_AGREE of the runs; the rest stays ungrouped (4 Dec, the owner's 24 big lobes: whole-
# partition agreement, a mean ARI of 0.8 over a sqrt(n / 15)-way split, split 2 into 4 groups;
# this splits 15 into 39, in 1.3 s)
GROUP_SEEDS, GROUP_JACCARD, GROUP_AGREE = 10, 0.75, 0.8
RECENT = 30  # days: a node's weight for recency falls by e for each RECENT days older
PULL, JITTER = 0.35, 0.02  # fibre control points: toward the regions' centres, seeded jitter
# the 8 lobe colour slots, validated 12 Dec: paper (light) and stage (dark, what a blob's `color`
# carries) hexes; SLOT_DE[a][b] = the worst case over both sets and normal, deutan, protan and
# tritan vision of the OKLab x100 distance (diagonal 0). A touching pair aims at SLOT_GOAL and keeps
# SLOT_FLOOR where it can; SLOT_RING is the tie-break order of the slots (1 2 3 4 5 6 8 7)
LIGHT = ("#3d73b6", "#48823b", "#945798", "#767700", "#007fa6", "#966800", "#00887b", "#7163b2")
DARK = ("#6295d4", "#6da361", "#b47ab7", "#969841", "#32a0c5", "#b58a3a", "#20a89b", "#9186d1")
SLOT_DE = (
    (0, 17.6, 5.4, 20.9, 2.5, 21.3, 9.4, 0.7),
    (17.6, 0, 12.2, 3.3, 14.8, 4.4, 7.9, 16.9),
    (5.4, 12.2, 0, 15.8, 2.7, 16.7, 3.9, 4.0),
    (20.9, 3.3, 15.8, 0, 18.0, 0.6, 11.4, 20.4),
    (2.5, 14.8, 2.7, 18.0, 0, 18.6, 6.9, 1.8),
    (21.3, 4.4, 16.7, 0.6, 18.6, 0, 12.4, 21.3),
    (9.4, 7.9, 3.9, 11.4, 6.9, 12.4, 0, 8.7),
    (0.7, 16.9, 4.0, 20.4, 1.8, 21.3, 8.7, 0),
)
SLOT_GOAL, SLOT_FLOOR, SLOT_RING, SLOT_BUDGET = 8, 6, (0, 1, 2, 3, 4, 5, 7, 6), 20000
SLOT_ROUNDS = 8  # the most rounds of the lobes under the goal choosing again
RELAYOUT_SHARE = 0.2
# a region's pages placed by their links or by chance (no vector): from CROWD_MIN of them they are
# spread over its samples rank for rank (`_level`). Placed by the mean of their neighbours they
# pile up, at 50k in 7% of the region, and the push rounds below cannot open them in time
CROWD_MIN = 20_000
ROOM, ROOM_ROUNDS = 0.35, 10  # new points keep ROOM x their region's spacing apart; push rounds
# a full layout pushes every page RELAX x its region's spacing from the rest: clumps open and
# gaps fill (3 Dec, the owner's 6,331 pages: median nearest page 0.38 -> 0.69 of the even
# spacing, the volume over 1.5 spacing from any page 4.1% -> 0.1%; with FILL_OT 0.7)
RELAX, RELAX_ROUNDS = 0.7, 30
# no two pages' discs overlap at rest (4 Dec, the owner's ask): a page's disc as brain3d.js draws
# it in the default style, DOT = node scale, base px, amplitude px (x the importance percentile
# ^ 20), a hub's scale (a hub: the top HUB_SHARE of its lobe by weight, 2+ links), smallest and
# largest px; DRAWN_PX layout units a CSS px at the home camera (an 800-px-tall stage framing
# the brain, a lobe drawn 1 - TIGHT of its layout size: 0.00347, rounded up; framing the stem's
# sites too it is 0.0059, which cost meaning kept 0.58 -> 0.52 on the owner's brain);
# APART_ROUNDS pushes at most, each APART_SLACK past the contact; a page pushed out of its
# region takes the clearest of its APART_SPOTS nearest region samples
DOT, HUB_SHARE, DRAWN_PX, TIGHT = (0.9, 3.0, 20.8, 1.5, 1.5, 36.0), 0.05, 0.0035, 0.3
APART_ROUNDS, APART_SLACK, APART_SPOTS = 60, 0.1, 24
REPAIR = 0.15  # once per stored layout (no "room" mark): its points this close to another move
ADDED_DAYS = 30  # the blob carries the `added` stamps of this many days (the app's growth moment)
ROUTINES = {"journal", "you", "sessions", "placements", "browsing"}  # group lobes in the cerebellum
FRONTAL = {"projects", "people"}  # group lobes pinned to the frontal pole
ARCHIVE = {"chats"}  # group lobes on the basal ring (plus any lobe of kind "archive")
PARTS = ("cerebrum", "cerebellum")
PARAMS_HASH = hashlib.sha256(
    json.dumps(
        [
            VERSION,
            REVISION,
            HEMI,
            TEMPORAL,
            CEREBELLUM,
            STEM,
            SMOOTH,
            GROOVE,
            FOLD,
            BOX,
            SAMPLES,
            MARGIN,
            GAP,
            AREA_EXP,
            SPREAD,
            LLOYD,
            LLOYD_STEP,
            TIES,
            TIE_PULL,
            TOUCH,
            FILL,
            FIT,
            FILL_OT,
            RING_Y,
            RING_R,
            RING_W,
            KNN,
            NEG,
            EPOCHS,
            RELAX,
            RELAX_ROUNDS,
            GROUP_MIN,
            GROUP_MAX,
            GROUP_ROUNDS,
            GROUP_GAP,
            GROUP_SEEDS,
            GROUP_JACCARD,
            GROUP_AGREE,
            DOT,
            HUB_SHARE,
            DRAWN_PX,
            TIGHT,
            APART_ROUNDS,
            APART_SLACK,
            APART_SPOTS,
        ]
    ).encode()
).hexdigest()[:16]
# the last blob the app's home built and a digest of everything it was built from (inputs,
# constants, this file, the release), so a cold start whose digest matches reads it instead
# of building again (a view cache, as LAYOUT is)
BLOB = ".keepfold/brain-blob.json"
# what that build kept in `memo` (the lobe geometry, each lobe's groups, the nearest pages), under
# the same digest: the process that read the blob reads it back for its next build (a view cache)
MEMO = ".keepfold/brain-memo.json"
try:
    _CODE = [hashlib.sha256(Path(__file__).read_bytes()).hexdigest(), version("keepfold")]
except OSError, PackageNotFoundError:  # a frozen build: the constants and inputs still count
    _CODE = []


@lru_cache(maxsize=1 << 16)  # read-only arrays (frombuffer of bytes), so sharing them is safe
def _u(key: str, k: int = 4) -> np.ndarray:
    """k uniforms in [0, 1) from a stable hash of `key`."""
    d = hashlib.blake2b(key.encode(), digest_size=4 * k).digest()
    return np.frombuffer(d, "<u4") / 2.0**32


def _unit(x: np.ndarray) -> np.ndarray:
    return x / np.maximum(np.linalg.norm(x, axis=-1, keepdims=True), 1e-12)


# ---- the volume ----------------------------------------------------------------------------


def _len3(a: np.ndarray, b: np.ndarray, c: np.ndarray) -> np.ndarray:
    """The length of the vectors (a, b, c), by columns: `np.linalg.norm(..., axis=1)`'s sums in
    its order, without a reduce over each row of three."""
    return np.sqrt(a * a + b * b + c * c)


def _ellipsoids(p: np.ndarray, c: np.ndarray, r: np.ndarray) -> np.ndarray:
    """About the signed distance (M x N) to each of M ellipsoids (centres `c`, M x 3; radii `r`,
    M x 4) whose lower half has its own height: all at once, a column a coordinate."""
    q = [p[:, a] - c[:, a, None] for a in range(3)]
    rad = [r[:, 0, None], np.where(q[1] >= 0, r[:, 1, None], r[:, 2, None]), r[:, 3, None]]
    k0 = _len3(*(q[a] / rad[a] for a in range(3)))
    k1 = _len3(*(q[a] / (rad[a] * rad[a]) for a in range(3)))
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where(k1 > 1e-9, k0 * (k0 - 1) / k1, -r.min(1)[:, None])


def _capsule(p: np.ndarray, a, b, r: float) -> np.ndarray:
    a, ba = np.asarray(a), np.subtract(b, a)
    t = np.clip((p - a) @ ba / (ba @ ba), 0, 1)
    v = p - a - t[:, None] * ba
    return _len3(v[:, 0], v[:, 1], v[:, 2]) - r


@lru_cache
def _waves() -> tuple[np.ndarray, np.ndarray]:
    u = np.array([_u(f"fold:{k}", 3) for k in range(6)])
    z, a = 2 * u[:, 0] - 1, 2 * np.pi * u[:, 1]
    r = np.sqrt(1 - z * z)
    return np.stack([r * np.cos(a), r * np.sin(a), z], 1) * FOLD[1], 2 * np.pi * u[:, 2]


def _parts(p: np.ndarray) -> np.ndarray:
    """Distance to each part: hemispheres (left, right), temporal lobes (left, right),
    cerebellum, brainstem."""
    m = np.array([-1.0, 1.0, 1.0])
    (hc, hr), (tc, tr), (cc, cr) = HEMI, TEMPORAL, CEREBELLUM
    e = _ellipsoids(
        p,
        np.array([np.multiply(hc, m), hc, np.multiply(tc, m), tc, cc]),
        np.array([hr, hr, tr, tr, cr]),
    )
    return np.concatenate([e, _capsule(p, *STEM)[None]]).T


def _field(p: np.ndarray, d: np.ndarray | None = None) -> np.ndarray:
    """The brain's implicit function: negative inside, about the distance to the surface."""
    d = _parts(p) if d is None else d
    f = d[:, 0]
    for k in range(1, d.shape[1]):  # polynomial smooth min
        h = np.maximum(SMOOTH - np.abs(f - d[:, k]), 0) / SMOOTH
        f = np.minimum(f, d[:, k]) - h * h * SMOOTH / 4
    depth, width = GROOVE
    f = f + depth * np.exp(-((p[:, 0] / width) ** 2)) * np.clip(p[:, 1] / 0.25, 0, 1)
    k, ph = _waves()
    return f + FOLD[0] * np.sin(p @ k.T + ph).sum(1) / math.sqrt(3)


def _field_in(pts: np.ndarray, cuts) -> np.ndarray:
    """`_field(pts)` where `pts` is several parts one after another (part i is
    `pts[cuts[i]:cuts[i + 1]]`) and each part must get what `_field` of it alone gives: a batch
    and a smaller one may differ in the last bits, so a part with a row within 1e-9 of the edge
    of the margin (-MARGIN / 2) takes all its values from a call of its own."""
    fld = _field(pts)
    sg = np.repeat(np.arange(len(cuts) - 1), np.diff(cuts))
    for i in np.unique(sg[np.abs(fld + MARGIN / 2) < 1e-9]).tolist():
        fld[cuts[i] : cuts[i + 1]] = _field(pts[cuts[i] : cuts[i + 1]])
    return fld


def _lower(pts: np.ndarray) -> np.ndarray:
    """`pts` (N x 3) with each height lowered by MARGIN until the point is clear of the brain's
    field (`_field` at least MARGIN): a batch decides the points well clear, and the rest go one
    at a time (a batch and a single point may differ in the last bits)."""
    for t in np.flatnonzero(_field(pts) < MARGIN + 1e-9):
        while _field(pts[t : t + 1])[0] < MARGIN:
            pts[t, 1] -= MARGIN
    return pts


def inside(p) -> np.ndarray:
    """Whether each point (N x 3) is inside the brain volume."""
    return _field(np.atleast_2d(np.asarray(p, float))) < 0


def _grad(p: np.ndarray, h: float = 1e-4) -> np.ndarray:
    return np.stack([_field(p + e) - _field(p - e) for e in np.eye(3) * h], 1) / (2 * h)


@lru_cache(maxsize=1)
def _samples() -> tuple[np.ndarray, np.ndarray, float]:
    """SAMPLES seeded points at least MARGIN inside the volume (none in the brainstem), which
    of them are cerebellum, and the volume each stands for."""
    rng = np.random.default_rng(3)
    lo, hi = np.array(BOX[0]), np.array(BOX[1])
    pts, cb, drawn = [], [], 0
    while sum(map(len, pts)) < SAMPLES:
        p = lo + (hi - lo) * rng.random((1 << 16, 3))
        d = _parts(p)
        part = np.argmin(d, 1)
        ok = (_field(p, d) < -MARGIN) & (part != 5)
        pts.append(p[ok])
        cb.append(part[ok] == 4)
        drawn += len(p)
    kept = sum(map(len, pts))
    return (
        np.concatenate(pts)[:SAMPLES],
        np.concatenate(cb)[:SAMPLES],
        float(np.prod(hi - lo)) * kept / drawn / SAMPLES,
    )


def _pool(cb: np.ndarray, part: str, split: bool) -> np.ndarray:
    """Which of the points flagged cerebellum-or-not belong to `part`'s partition: the
    cerebellum is its own pool only when a lobe lives there."""
    return cb == (part == "cerebellum") if split else np.full(len(cb), part == "cerebrum")


@lru_cache(maxsize=1)
def _mesh() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Surface nets over a grid of GRID cells along BOX's longest side: one vertex per cell
    the surface crosses (the mean of its edge crossings, then projected onto the surface), one
    quad per crossed grid edge, counter-clockwise seen from outside; gradient normals."""
    lo, hi = np.array(BOX[0]), np.array(BOX[1])
    h = float((hi - lo).max()) / GRID
    n = np.ceil((hi - lo) / h).astype(int) + 1
    g = np.stack(np.meshgrid(*(lo[a] + h * np.arange(n[a]) for a in range(3)), indexing="ij"), -1)
    f = _field(g.reshape(-1, 3)).reshape(*n)
    ins = f < 0
    cs = tuple(int(x) for x in n - 1)
    acc, cnt, quads = np.zeros((*cs, 3)), np.zeros(cs), []
    for a in range(3):
        b, c = (a + 1) % 3, (a + 2) % 3
        s0, s1 = [slice(None)] * 3, [slice(None)] * 3
        s0[a], s1[a] = slice(0, -1), slice(1, None)
        f0, f1 = f[tuple(s0)], f[tuple(s1)]
        x = ins[tuple(s0)] != ins[tuple(s1)]
        t = np.where(x, f0 / np.where(x, f0 - f1, 1), 0)
        pt = (g[tuple(s0)] + (t * h)[..., None] * np.eye(3)[a]) * x[..., None]
        for db in (0, 1):  # an edge along a belongs to the 4 cells around it
            for dc in (0, 1):
                s = [slice(None)] * 3
                s[b], s[c] = slice(db, db + cs[b]), slice(dc, dc + cs[c])
                acc += pt[tuple(s)]
                cnt += x[tuple(s)]
        e = np.argwhere(x)
        e = e[(e[:, b] >= 1) & (e[:, b] < cs[b]) & (e[:, c] >= 1) & (e[:, c] < cs[c])]
        corners = []
        for ob, oc in ((0, 0), (1, 0), (1, 1), (0, 1)):  # counter-clockwise about +a
            k = e.copy()
            k[:, b] += ob - 1
            k[:, c] += oc - 1
            corners.append(np.ravel_multi_index(tuple(k.T), cs))
        q = np.stack(corners, 1)
        quads.append(np.where(ins[tuple(e.T)][:, None], q, q[:, ::-1]))  # inside below: faces +a
    act = cnt.ravel() > 0
    vid = np.cumsum(act) - 1
    v = acc.reshape(-1, 3)[act] / cnt.ravel()[act, None]
    for _ in range(2):  # onto the surface: Newton steps of at most half a cell
        gr = _grad(v)
        step = (_field(v) / np.maximum((gr * gr).sum(1), 1e-9))[:, None] * gr
        v = (
            v
            - step
            * np.minimum(1, 0.5 * h / np.maximum(np.linalg.norm(step, axis=1), 1e-12))[:, None]
        )
    q = vid[np.concatenate(quads)]
    return v, _unit(_grad(v)), np.concatenate([q[:, [0, 1, 2]], q[:, [0, 2, 3]]])


# ---- partition -----------------------------------------------------------------------------


def _assign(p: np.ndarray, s: np.ndarray, w: np.ndarray):
    """Power-diagram cell of each point and its distance to the nearest border (inf with one
    site); cell -1 with no site."""
    n, k = len(p), len(s)
    if k < 2:
        return np.full(n, 0 if k else -1), np.full(n, np.inf)
    d = p[:, None, 0] - s[None, :, 0]  # ((p - s) ** 2).sum(2) bit for bit, no N x k x 3 temp
    cost = d * d
    for c in (1, 2):
        d = p[:, None, c] - s[None, :, c]
        cost += d * d
    cost -= w
    r = np.arange(n)
    a = np.argmin(cost, axis=1)
    c1 = cost[r, a]
    cost[r, a] = np.inf
    a2 = np.argmin(cost, axis=1)
    return a, (cost[r, a2] - c1) / (2 * np.linalg.norm(s[a] - s[a2], axis=1) + 1e-9)


NEAR_DENSE = 1 << 21  # points x samples below which _nearest scans each point against every sample


def _scan(q: np.ndarray, p: np.ndarray) -> np.ndarray:
    """`_nearest` by scanning every sample for each point: `((q - x) ** 2).sum(1).argmin()`, the
    same sums in the same order, by columns (numpy sums a length-3 axis slowly)."""
    q0, q1, q2 = (np.ascontiguousarray(q[:, i]) for i in range(3))
    out = np.empty(len(p), np.int64)
    for k, (x, y, z) in enumerate(p):
        d = q0 - x
        d *= d
        e = q1 - y
        e *= e
        d += e
        e = q2 - z
        e *= e
        d += e
        out[k] = d.argmin()
    return out


def _nearest(q: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Index in `q` (M x 3) of the row nearest each row of `p` (a lower index on a tie). The
    samples are grouped by a coarse grid (about 64 a group, each with its bounding box): a point
    scans the group whose box is nearest, then only the groups whose box is nearer than what it
    found. (A dense `p x q` distance matrix was GBs, and most of the build's time, at 3k pages:
    a 60,000 sample region, with the points it snaps often far from it.)"""
    q, p = np.asarray(q, float), np.asarray(p, float)
    if len(p) * len(q) <= NEAR_DENSE:  # a few points (most settle calls snap one): the grid costs
        return _scan(q, p)  # more than a scan
    lo, ext = q.min(0), q.max(0) - q.min(0)
    side = max(float(np.prod(np.maximum(ext, 1e-9)) * 64 / len(q)) ** (1 / 3), 1e-9)
    dims = np.floor(ext / side).astype(np.int64) + 1
    c = np.floor((q - lo) / side).astype(np.int64)
    key = (c[:, 0] * dims[1] + c[:, 1]) * dims[2] + c[:, 2]
    order = np.argsort(key, kind="stable")  # a group's samples stay in index order
    start = np.unique(key[order], return_index=True)[1]
    end = np.append(start[1:], len(q))
    qs = q[order]
    gl, gh = np.minimum.reduceat(qs, start, axis=0), np.maximum.reduceat(qs, start, axis=0)
    best, arg = np.full(len(p), np.inf), np.zeros(len(p), np.int64)

    def scan(g: int, rows: np.ndarray) -> None:
        idx = order[start[g] : end[g]]
        d = ((qs[start[g] : end[g]][None] - p[rows][:, None]) ** 2).sum(2)
        k = d.argmin(1)
        dk, ik = d[np.arange(len(rows)), k], idx[k]
        win = (dk < best[rows]) | ((dk == best[rows]) & (ik < arg[rows]))
        best[rows[win]], arg[rows[win]] = dk[win], ik[win]

    for a in range(0, len(p), 256):
        rows = np.arange(a, min(a + 256, len(p)))
        gap = np.maximum(np.maximum(gl[None] - p[rows][:, None], p[rows][:, None] - gh[None]), 0)
        lb = (gap * gap).sum(2)  # squared distance from each point to each group's box
        first = lb.argmin(1)
        for g in np.unique(first):
            scan(g, rows[first == g])
        for g in range(len(start)):
            todo = np.flatnonzero((lb[:, g] <= best[rows]) & (first != g))
            if len(todo):
                scan(g, rows[todo])
    return arg


def _grid(x: np.ndarray, per: float):
    """A hash of the points `x` by cubic cells of about `per` points each, as (lo, side, dims,
    order, start): the points of cell c are `order[start[c]:start[c + 1]]`."""
    lo, ext = x.min(0), np.maximum(x.max(0) - x.min(0), 1e-9)
    side = max(float(np.prod(ext) * per / len(x)) ** (1 / 3), 1e-9)
    dims = np.floor(ext / side).astype(np.int64) + 1
    c = np.floor((x - lo) / side).astype(np.int64)
    key = (c[:, 0] * dims[1] + c[:, 1]) * dims[2] + c[:, 2]
    order = np.argsort(key, kind="stable")
    return lo, side, dims, order, np.searchsorted(key[order], np.arange(int(dims.prod()) + 1))


def _cells(g, y: np.ndarray, reach: int = 1):
    """The points of the grid `g` in the cell of each row of `y` and the cells within `reach` of
    it (the nearest cell of the grid, for a row outside it): (row, point) pairs, the rows
    ascending, and each row's count. Every point within `reach` cell sides of a row is among its
    row's."""
    lo, side, dims, order, start = g
    c = np.clip(np.floor((y - lo) / side).astype(np.int64), 0, dims - 1)
    r = range(-reach, reach + 1)
    off = np.array([(a, b, d) for a in r for b in r for d in r])
    cc = c[:, None] + off[None]  # S x cells x 3
    ok = ((cc >= 0) & (cc < dims)).all(2)
    cc = np.clip(cc, 0, dims - 1)
    key = (cc[..., 0] * dims[1] + cc[..., 1]) * dims[2] + cc[..., 2]
    cnt = np.where(ok, start[key + 1] - start[key], 0).ravel()
    at = np.repeat(np.arange(cnt.size), cnt)
    within = np.arange(cnt.sum()) - np.repeat(np.cumsum(cnt) - cnt, cnt)
    return (
        at // len(off),
        order[start[key.ravel()[at]] + within],
        cnt.reshape(-1, len(off)).sum(1),
    )


def _near2(c: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Squared distances from each row of `c` (S x 3) to each column of `x` (3 x M), S x M, the
    sum of squares in the order `.sum(2)` of the S x M x 3 differences took."""
    d = (c[:, 0, None] - x[0]) ** 2
    d += (c[:, 1, None] - x[1]) ** 2
    d += (c[:, 2, None] - x[2]) ** 2
    return d


def _spots(q: np.ndarray, gq, x: np.ndarray, k: int = APART_SPOTS) -> np.ndarray:
    """The `k` rows of `q` (`gq` its grid) nearest each row of `x`, as indices, nearest first:
    from the cells within 1, then 2, then 4 cell sides of a row while some of the `k` may lie
    farther, and then from all of `q`."""
    out = np.empty((len(x), k), np.int64)
    if len(q) > k and len(x) * (25 + 0.02 * len(q)) < 1000:  # a few rows: every sample for each
        qc = np.ascontiguousarray(q.T)  # (the grid below costs 0.4 ms to walk; the sums are
        for t in range(len(x)):  # `.sum(1)`'s, in its order)
            d2 = (qc[0] - x[t, 0]) ** 2
            d2 += (qc[1] - x[t, 1]) ** 2
            d2 += (qc[2] - x[t, 2]) ** 2
            cut = np.flatnonzero(d2 <= np.partition(d2, k - 1)[k - 1])
            out[t] = cut[np.argsort(d2[cut], kind="stable")][:k]
        return out
    todo = np.arange(len(x))
    for reach in (1, 2, 4, 0):
        if not len(todo):
            break
        if not reach:  # the few left: every sample
            for t in todo:
                out[t] = np.argsort(((q - x[t]) ** 2).sum(1), kind="stable")[:k]
            break
        r, i, cnt = _cells(gq, x[todo], reach)
        at = np.arange(len(r)) - (np.cumsum(cnt) - cnt)[r]  # a column in the row's
        d2 = np.full((len(todo), max(int(cnt.max(initial=0)), k)), np.inf)
        ids = np.full(d2.shape, -1)
        d2[r, at], ids[r, at] = ((q[i] - x[todo][r]) ** 2).sum(1), i
        top = np.argpartition(d2, k - 1, axis=1)[:, :k]
        top = np.take_along_axis(
            top, np.argsort(np.take_along_axis(d2, top, 1), axis=1, kind="stable"), 1
        )
        got = np.take_along_axis(d2, top, 1)
        sure = got[:, -1] <= (reach * gq[1]) ** 2
        out[todo[sure]] = np.take_along_axis(ids, top, 1)[sure]
        todo = todo[~sure]
    return out


def _clearest(q: np.ndarray, gq, cur: np.ndarray, own: np.ndarray, x: np.ndarray) -> np.ndarray:
    """For each row of `x` (a page pushed out of its region) the one of its APART_SPOTS nearest
    samples in `q` (`gq` its grid) farthest from the pages `cur` (all the rows but its own, `own`
    its index), up to one cell of a grid of `cur` (about a page's room) away, and no two on the
    same sample: all the pages at once, where a one at a time search measures every page."""
    nn = _spots(q, gq, x)  # S x k
    c = q[nn]  # S x k x 3
    gp = _grid(cur, 1.0)
    flat, who = c.reshape(-1, 3), np.repeat(own, c.shape[1])
    clear = np.full(len(flat), gp[1] ** 2)  # no page in its cells: this clear
    for a in range(0, len(flat), 4000):
        r, i, cnt = _cells(gp, flat[a : a + 4000])
        d2 = np.where(
            i == who[a : a + 4000][r], np.inf, ((cur[i] - flat[a : a + 4000][r]) ** 2).sum(1)
        )
        some = np.flatnonzero(cnt)
        clear[a + some] = np.minimum(
            np.minimum.reduceat(d2, (np.cumsum(cnt) - cnt)[some]), clear[a + some]
        )
    taken, out = set(), np.empty((len(x), 3))
    for t, rank in enumerate(np.argsort(-clear.reshape(c.shape[:2]), axis=1, kind="stable")):
        j = next((j for j in rank if nn[t, j] not in taken), rank[0])  # no two on one sample
        taken.add(nn[t, j])
        out[t] = c[t, j]
    return out


def _level(p: np.ndarray, q: np.ndarray) -> np.ndarray:
    """The points `p` moved onto samples `q`, rank for rank in a walk of each along a Z-order
    curve: a pile of points opens to the density of the samples, and points near each other
    mostly stay so. About one sample a point (a sample twice if there are more points)."""
    lo, span = q.min(0), np.maximum(q.max(0) - q.min(0), 1e-12)

    def walk(x):
        c = np.clip((x - lo) / span * 1023, 0, 1023).astype(np.uint64)
        z = np.zeros(len(x), np.uint64)
        for b in range(10):
            for a in range(3):
                z |= ((c[:, a] >> np.uint64(b)) & np.uint64(1)) << np.uint64(3 * b + a)
        return np.argsort(z, kind="stable")

    out = np.empty((len(p), 3))
    out[walk(p)] = q[walk(q)][((np.arange(len(p)) + 0.5) * len(q) // len(p)).astype(np.int64)]
    return out


def _capacity(
    p: np.ndarray,
    s: np.ndarray,
    target: np.ndarray,
    r2: np.ndarray,
    wt: np.ndarray | None = None,
    rounds: int = 60,
) -> np.ndarray:
    """Power weights until each site's cell holds about its target count of samples."""
    wt, target = np.zeros(len(s)) if wt is None else wt, np.maximum(target, 1)
    d = _near2(p, s.T)
    for _ in range(rounds):
        got = np.bincount(np.argmin(d - wt, axis=1), minlength=len(s))
        wt = wt + 0.5 * r2 * np.clip((target - got) / target, -1, 1)
    return wt


def _lloyd(
    q: np.ndarray, x: np.ndarray, share: np.ndarray, r: np.ndarray, aff: np.ndarray
) -> np.ndarray:
    """A centroidal capacity-constrained power diagram, on every k-th sample: LLOYD rounds of
    capacity weights, then each site LLOYD_STEP of the way to its cell's centroid (round cells
    instead of the slabs that fixed, crowded sites cut), and each lobe and its TIES most affine
    lobes pulled TIE_PULL of the way back to touching (r_i + r_j apart) when the moves part them
    (plain Lloyd spread the fixture's families of related lobes apart)."""
    sub = q[:: max(1, len(q) // 12000)]
    k = len(x)
    a = aff - 2 * np.eye(k)
    near = np.argsort(-a, axis=1, kind="stable")[:, : min(TIES, k - 1)]
    i, j = np.repeat(np.arange(k), near.shape[1]), near.ravel()
    wt = None
    for _ in range(LLOYD):
        wt = _capacity(sub, x, share * len(sub), r**2, wt, 20)
        cell = np.argmin(_near2(sub, x.T) - wt, axis=1)
        cnt = np.bincount(cell, minlength=k)
        cen = np.stack([np.bincount(cell, sub[:, c], k) for c in range(3)], 1)
        x = np.where(cnt[:, None] > 0, x + LLOYD_STEP * (cen / np.maximum(cnt, 1)[:, None] - x), x)
        d = x[j] - x[i]
        dist = np.linalg.norm(d, axis=1)
        far = np.maximum(dist - TOUCH * (r[i] + r[j]), 0)
        mv = (TIE_PULL / 2 * far / np.maximum(dist, 1e-9))[:, None] * d
        dx = np.zeros_like(x)
        np.add.at(dx, i, mv)
        np.add.at(dx, j, -mv)
        x = x + dx / np.maximum(np.bincount(np.concatenate([i, j]), minlength=k), 1)[:, None]
    return x


def _mds(dist: np.ndarray, dim: int = 3) -> np.ndarray:
    k = len(dist)
    out = np.zeros((k, dim))
    if k < 2:
        return out
    j = np.eye(k) - 1 / k
    val, vec = np.linalg.eigh(-0.5 * j @ dist**2 @ j)
    top = np.argsort(val)[::-1][:dim]
    out[:, : len(top)] = vec[:, top] * np.sqrt(np.maximum(val[top], 0))
    return out


def _spread(
    x: np.ndarray, r: np.ndarray, pinned: list[int], c: np.ndarray, ext: np.ndarray
) -> np.ndarray:
    """Push sites apart toward SPREAD x the sum of their region radii, inside FILL of the
    pool's extent `ext` around its centre `c`."""
    free = np.ones(len(x), bool)
    free[pinned] = False
    need = SPREAD * (r[:, None] + r[None])
    np.fill_diagonal(need, 0)
    for _ in range(60):
        d = x[:, None] - x[None]
        dist = np.linalg.norm(d, axis=2)
        np.fill_diagonal(dist, 1)
        push = np.clip(need - dist, 0, None) / dist
        x = x + 0.25 * free[:, None] * (push[..., None] * d).sum(1)
        e = (x - c) / ext
        x = c + ext * e * np.minimum(1, FILL / np.maximum(np.linalg.norm(e, axis=1), 1e-9))[:, None]
    return x


def _sites(clusters: list[dict], base: list, ring: np.ndarray, aff: np.ndarray) -> dict:
    """A full relayout of the lobes: {id: {body, site, w}} ({body: "ring"} on the ring)."""
    ids, size = [c["id"] for c in clusters], [c["count"] for c in clusters]
    out = {ids[k]: {"body": "ring"} for k in range(len(ids)) if ring[k]}
    rest = [k for k in range(len(ids)) if not ring[k]]
    groups = {
        "cerebrum": [k for k in rest if base[k] not in ROUTINES],
        "cerebellum": [k for k in rest if base[k] in ROUTINES],
    }
    p, cb, vol = _samples()
    for part, ks in groups.items():
        if not ks:
            continue
        q = p[_pool(cb, part, bool(groups["cerebellum"]))]
        ks = sorted(ks, key=lambda k: (-size[k], ids[k]))
        area = np.array([size[k] for k in ks], float) ** AREA_EXP
        share = area / area.sum()
        dist = 1 - aff[np.ix_(ks, ks)]
        np.fill_diagonal(dist, 0)
        x = _mds(dist)[:, [1, 2, 0]]  # the widest spread front to back, then across, then up
        x = x * np.where(x[0] < 0, -1, 1)  # the biggest lobe toward the front, top and right
        # whitened, then each lobe at its radius rank (uniform in the ball): MDS's few far
        # lobes would otherwise crowd the rest into the centre, and its main axis into slabs
        u = x - x.mean(0)
        u = u / np.maximum(u.std(0), 1e-9)
        rank = np.argsort(np.argsort(np.linalg.norm(u, axis=1), kind="stable"), kind="stable")
        x = _unit(u) * np.cbrt((rank + 0.5) / len(x))[:, None]
        x = x + (np.array([_u(f"site:{ids[k]}", 3) for k in ks]) - 0.5) * 1e-3  # exact ties
        pinned = [j for j, k in enumerate(ks) if base[k] in FRONTAL]
        for t, j in enumerate(pinned):
            x[j] = (0.35 * (t - (len(pinned) - 1) / 2), 0.1, 0.85)
        c, ext = q.mean(0), math.sqrt(5) * q.std(0)  # a uniform ellipsoid's semi-axes
        r = (3 * share * len(q) * vol / (4 * np.pi)) ** (1 / 3)
        x = _lloyd(q, _spread(c + x * ext * FILL, r, pinned, c, ext), share, r, aff[np.ix_(ks, ks)])
        wt = _capacity(q, x, share * len(q), r**2)
        for j, k in enumerate(ks):
            out[ids[k]] = {
                "body": part,
                "site": np.round(x[j], 5).tolist(),
                "w": round(float(wt[j]), 6),
            }
    return out


def _regions(lobes: dict, lid: list[str]):
    """Each pool's (samples, its sited lobe ids, sites, weights, cell of each sample, border
    distance) from the stored sites, and every sample's lobe index (-1 for none)."""
    p, cb, _ = _samples()
    split = any(e["body"] == "cerebellum" for e in lobes.values())
    li = {c: k for k, c in enumerate(lid)}
    geo, lab = {}, np.full(len(p), -1)
    for part in PARTS:
        m = _pool(cb, part, split)
        own = sorted(i for i, e in lobes.items() if e["body"] == part and "site" in e)
        s = np.array([lobes[i]["site"] for i in own], float).reshape(-1, 3)
        wt = np.array([lobes[i]["w"] for i in own], float)
        cell, gap = _assign(p[m], s, wt)
        geo[part] = (p[m], own, s, wt, cell, gap)
        if own:
            lab[m] = np.array([li.get(i, -1) for i in own])[cell]
    return geo, lab


def _adjacent(lab: np.ndarray, nl: int) -> np.ndarray:
    """Lobe pairs whose regions touch: their samples share a voxel, or two face-adjacent
    voxels, of a 32-cube grid over BOX."""
    p = _samples()[0]
    lo, hi = np.array(BOX[0]), np.array(BOX[1])
    g = np.minimum(((p - lo) / (hi - lo) * 32).astype(int), 31)
    ok = lab >= 0
    m = np.zeros((32, 32, 32, nl), np.float32)
    m[g[ok, 0], g[ok, 1], g[ok, 2], lab[ok]] = 1
    a = m.reshape(-1, nl).T @ m.reshape(-1, nl)
    for ax in range(3):
        x = np.moveaxis(m, ax, 0)
        t = x[:-1].reshape(-1, nl).T @ x[1:].reshape(-1, nl)
        a += t + t.T
    np.fill_diagonal(a, 0)
    return a >= 2


# ---- colour --------------------------------------------------------------------------------


def _shade(light: float, chroma: float, hue: float, used: list[str]) -> str:
    """The lobe's colour, a shade darker per clash with `used` (a hue shared by lobes that do
    not touch). Below lightness -1 every shade is black, so the search stops there and the
    colour may repeat; without that stop, many grey lobes never ended the build."""
    c = _hex(light, chroma, hue)
    while c in used and light > -1:
        light -= 0.03
        c = _hex(light, chroma, hue)
    return c


@lru_cache(maxsize=1 << 12)  # a recolour after a lobe reorder asks again for the same shades
def _hex(light: float, chroma: float, hue: float) -> str:
    """OKLCH to an sRGB hex colour; chroma is reduced until it fits the gamut."""
    a, b = chroma * math.cos(math.radians(hue)), chroma * math.sin(math.radians(hue))
    for _ in range(60):
        lms = (
            np.array(
                [
                    [1, 0.3963377774, 0.2158037573],
                    [1, -0.1055613458, -0.0638541728],
                    [1, -0.0894841775, -1.2914855480],
                ]
            )
            @ (light, a, b)
        ) ** 3
        rgb = (
            np.array(
                [
                    [4.0767416621, -3.3077115913, 0.2309699292],
                    [-1.2684380046, 2.6097574011, -0.3413193965],
                    [-0.0041960863, -0.7034186147, 1.7076147010],
                ]
            )
            @ lms
        )
        if rgb.min() >= 0 and rgb.max() <= 1:
            break
        a, b = 0.95 * a, 0.95 * b
    rgb = np.clip(rgb, 0, 1)
    s = np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * rgb ** (1 / 2.4) - 0.055)
    return "#" + "".join(f"{round(float(x) * 255):02x}" for x in s)


_D = np.array(SLOT_DE, float)


def _slots(
    adj: np.ndarray, order: list[int], stored: dict[int, int], improve: bool = True
) -> dict[int, int]:
    """`_slots_once`; a colouring from nothing is polished by `_slots_once` again on its own
    result while that finds a strictly better one, so that a layout's stored slots are a fixed
    point: a rebuild from them (a restart) changes nothing. Each step gains on `_worth`, so it
    ends; SLOT_ROUNDS is only a guard. (With slots stored the one pass stands: lobes held at the
    floor must not move.)"""
    slot = _slots_once(adj, order, stored, improve)
    for _ in range(0 if stored else SLOT_ROUNDS):
        again = _slots_once(adj, order, slot, improve)
        if again == slot:
            break
        slot = again
    return slot


def _slots_once(
    adj: np.ndarray, order: list[int], stored: dict[int, int], improve: bool = True
) -> dict[int, int]:
    """A slot (0-7) for each lobe of `order` (the angle order, the first-pass preference: lobe
    number t starts its ring order at slot SLOT_RING[t % 8]), so that touching lobes are as far
    apart as SLOT_DE allows. With nothing `stored` (the lobe's slot in the layout), a search
    with backtracking (fewest slots left first) looks for every touching pair at SLOT_GOAL or more,
    then at SLOT_FLOOR (no search with a 4-clique among the lobes: the pairs at 6 or more have
    none). Failing that, or with slots stored, a greedy pass in DSatur order gives each new lobe
    the slot of the best worst distance to its touching lobes; then lobes under the goal choose
    again, till none moves, but a stored slot holds while it scores SLOT_FLOOR or more. Ties: the
    stored slot, the ring order, the least used slot. Last (unless `improve` is off) `_improve`
    moves single lobes and swaps pairs while the whole map gets strictly better."""
    rank = {k: t for t, k in enumerate(order)}
    near = {k: [j for j in order if j != k and adj[k, j]] for k in order}
    slot = dict(stored)

    def score(k, s):
        return min((_D[s, slot[j]] for j in near[k] if j in slot), default=np.inf)

    def best(k):
        used = Counter(slot.values())
        ring = [SLOT_RING[(rank[k] + i) % 8] for i in range(8)]
        return max(ring, key=lambda s: (score(k, s), s == stored.get(k), -ring.index(s), -used[s]))

    def dsatur(left):  # most distinct slots among touching lobes, then most touching, then `order`
        return max(
            left,
            key=lambda k: (len({slot[j] for j in near[k] if j in slot}), len(near[k]), -rank[k]),
        )

    steps = [0]

    def narrow(k, s, comp, dom, saved):  # arc consistency over the lobes left; False: one has none
        saved.setdefault(k, dom[k])
        dom[k] = 1 << s
        queue = [k]
        while queue:
            u = queue.pop()
            sup = 0
            for t in range(8):
                if dom[u] >> t & 1:
                    sup |= comp[t]
            for v in near[u]:
                if v not in slot and (new := dom[v] & sup) != dom[v]:
                    saved.setdefault(v, dom[v])
                    dom[v] = new
                    if not new:
                        return False
                    queue.append(v)
        return True

    # shortcut: depth = lobe count (fine below ~900); a goal colouring needing over SLOT_BUDGET
    # steps is missed and the floor holds; `dom` = bit mask of the slots a lobe may still take
    def search(left, comp, dom):
        if not left:
            return True
        k = min(left, key=lambda k: (dom[k].bit_count(), -len(near[k]), rank[k]))  # fewest first
        rest = [j for j in left if j != k]
        for i in range(8):
            s = SLOT_RING[(rank[k] + i) % 8]
            if not dom[k] >> s & 1:
                continue
            steps[0] += 1
            if steps[0] > SLOT_BUDGET:
                return False
            slot[k], saved = s, {}
            if narrow(k, s, comp, dom, saved) and search(rest, comp, dom):
                return True
            dom.update(saved)
            del slot[k]
        return False

    left = [k for k in order if k not in slot]
    clique = any(
        adj[np.ix_(c, c)].any()
        for a in order
        for b in near[a]
        if a < b
        if len(c := [j for j in near[a] if j in near[b]]) > 1
    )
    if not stored and not clique:
        for goal in (SLOT_GOAL, SLOT_FLOOR):
            steps[0] = 0
            slot.clear()  # a search that ran out of budget leaves lobes placed
            comp = [sum(1 << t for t in range(8) if _D[u, t] >= goal) for u in range(8)]
            if search(left, comp, dict.fromkeys(order, 255)):
                return slot
    slot = dict(stored)
    while left:
        k = dsatur(left)
        left.remove(k)
        slot[k] = best(k)
    # a stored lobe at the floor once the new lobes are in stays as it is, whatever moves around it
    held = {k for k in stored if score(k, slot[k]) >= SLOT_FLOOR}
    for _ in range(SLOT_ROUNDS):  # the lobes under the goal choose again, till none moves
        moved = False
        for k in order:
            cur = score(k, slot[k])
            if cur < SLOT_GOAL and k not in held:
                s = best(k)
                if score(k, s) > cur:
                    slot[k], moved = s, True
        if not moved:
            break
    slot = _improve(near, order, held, slot) if improve else slot
    # a complete stored colouring stays unless the new one is strictly better: the greedy rounds
    # can trade a pair for a worse map, and rebuilding from the stored slots then flip-flopped
    if all(k in stored for k in order) and _worth(near, order, slot) <= _worth(near, order, stored):
        return dict(stored)
    return slot


def _worth(near, order, slot) -> tuple:
    """A colouring's (worst touching distance, minus the pairs under SLOT_FLOOR, minus those
    under SLOT_GOAL, sum of distances): the tuple `_improve` climbs."""
    d = [_D[slot[k], slot[j]] for k in order for j in near[k] if k < j]
    if not d:
        return (np.inf, 0, 0, 0.0)
    return (min(d), -sum(x < SLOT_FLOOR for x in d), -sum(x < SLOT_GOAL for x in d), sum(d))


def _improve(near, order, held, slot) -> dict[int, int]:
    """Hill climbing on the whole map's (worst touching distance, minus the pairs under
    SLOT_FLOOR, minus those under SLOT_GOAL, sum of distances), compared as a tuple: a lobe takes
    another slot, or two lobes swap slots, only for a strict gain, so the worst pair never gets
    worse. A lobe in `held` (stored, at SLOT_FLOOR or more) never moves. At most SLOT_BUDGET
    moves tried, in a fixed order: no randomness."""
    a = np.array([k for k in order for j in near[k] if k < j])
    b = np.array([j for k in order for j in near[k] if k < j])
    if not len(a):
        return slot
    at = {k: t for t, k in enumerate(order)}
    sl = np.array([slot[k] for k in order])
    ea, eb = (np.array([at[x] for x in e]) for e in (a, b))
    mine = [np.flatnonzero((ea == t) | (eb == t)) for t in range(len(order))]

    def value():
        d = _D[sl[ea], sl[eb]]
        return d.min(), -(d < SLOT_FLOOR).sum(), -(d < SLOT_GOAL).sum(), d.sum()

    def free(t):
        return order[t] not in held

    cur, tries, gain = value(), 0, True
    while gain and tries < SLOT_BUDGET:
        gain = False
        for t in range(len(order)):
            if not mine[t].size or not free(t):
                continue
            was, win = sl[t], None
            for i in range(1, 8):  # the ring order from the slot after its own
                s = SLOT_RING[(SLOT_RING.index(was) + i) % 8]
                sl[t], tries = s, tries + 1
                if (v := value()) > cur:
                    cur, win = v, s
            sl[t] = was if win is None else win
            gain |= win is not None
        for t in range(len(order)):
            for u in range(t + 1, len(order)):
                if (
                    sl[t] == sl[u]
                    or tries >= SLOT_BUDGET
                    or not (mine[t].size or mine[u].size)
                    or not (free(t) and free(u))
                ):
                    continue
                sl[t], sl[u], tries = sl[u], sl[t], tries + 1
                if (v := value()) > cur:
                    cur, gain = v, True
                else:
                    sl[t], sl[u] = sl[u], sl[t]
    return {k: int(sl[t]) for t, k in enumerate(order)}


# ---- vectors, affinity, in-lobe layout -----------------------------------------------------


def _stamp(path) -> tuple[int, int] | None:
    try:
        st = path.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _heads(root, key) -> tuple[list[str], np.ndarray]:
    """`semantic.heads(root)`: the mapped float32 file's first rows when it holds the store as
    of stamp `key` (no float16 blob is read or widened: R58 T6), else the store's."""
    if key is not None and seams.allowed(root, "read"):
        try:
            p = root / semantic.store_rel(semantic.CACHE, semantic.active_model(root))
            with closing(vecstore.connect(p, create=False)) as con:
                dim = (vecstore.get_meta(con, "settings") or {}).get("dim")
            got = vecmap.Matrix.open(p, dim).heads(key[1], key[2]) if dim else None
            if got is not None:
                return got
        except sqlite3.Error, OSError:
            pass  # the file is a cache: the store answers
    return semantic.heads(root)


def _vectors(root, ids: list[str], memo: dict | None = None) -> tuple[np.ndarray, np.ndarray, bool]:
    """Unit page vectors (each page's head chunk) from the semantic cache, a has-vector mask,
    and whether the cache was readable. `memo` keeps the loaded vectors while the store is
    unchanged."""
    n = len(ids)
    try:
        key = semantic.stamp(root)
        hit = memo.get("vectors") if memo is not None else None
        if hit is None or hit[0] != key or key is None:
            vid, unit = _heads(root, key)  # FileNotFoundError when there is none
            norm = np.linalg.norm(unit, axis=1)
            ok = np.isfinite(norm) & (norm > 0)
            unit[ok] /= norm[ok, None]
            unit[~ok] = 0
            hit = (key, {str(i): k for k, i in enumerate(vid)}, unit, ok)
            if memo is not None:
                memo["vectors"] = hit
        _, row, unit, ok = hit
        g = np.array([row.get(i, -1) for i in ids], dtype=np.int64)
        has = g >= 0
        has[has] = ok[g[has]]
        out = np.zeros((n, unit.shape[1]), np.float32)
        out[has] = unit[g[has]]
    except Exception as e:  # a disposable cache: lay the brain out by links instead
        if not isinstance(e, FileNotFoundError):
            log.warning("brain: vector cache unreadable, laying out by links: %s", e)
        return np.zeros((n, 0), np.float32), np.zeros(n, bool), False
    return out, has, True


def _knn_rows(
    x: np.ndarray, rows: np.ndarray, k: int, block: int = 1024, until=None, part: dict | None = None
) -> tuple[np.ndarray, np.ndarray] | None:
    """For each of `rows` (None: every row, read as slices of `x`, so the dot products are the
    ones a dense `x @ x.T` gives to the last bit), its k nearest other rows of `x` by dot
    product, best first, a tie by index (argmax takes the first of equals): one block matmul
    per `block` rows, then k argmax passes (4 times faster than argpartition for a small k).
    `k` is at most len(x) - 1. With `until` (a time.monotonic() deadline) and `part` (a dict the
    caller keeps), a search that
    runs out of time keeps its finished blocks in `part` and returns None; given the same
    `part` again it goes on from there."""
    nrows = len(x) if rows is None else len(rows)
    idx, sim, at = (
        (part["idx"], part["sim"], part["at"])
        if part
        else (np.zeros((nrows, k), np.int64), np.zeros((nrows, k), np.float32), 0)
    )
    for s in range(at, nrows, block):
        if until is not None and time.monotonic() >= until:
            if part is not None:
                part.update(idx=idx, sim=sim, at=s)
            return None
        r = np.arange(s, min(s + block, nrows)) if rows is None else rows[s : s + block]
        m = (x[s : s + block] if rows is None else x[r]) @ x.T
        q = np.arange(len(r))
        m[q, r] = -np.inf
        idx[s + q], sim[s + q] = _best(m, k)
    return idx, sim


CHUNK = 512  # columns a chunk of `_best`'s first pass


def _best(m: np.ndarray, k: int) -> tuple[np.ndarray, np.ndarray]:
    """Each row of `m`'s k largest entries, best first, a tie by the lower column: k argmax passes,
    each of them over the whole row. Over a wide row the k best are searched in the k chunks with
    the largest maxima (a tie of maxima to the lower chunk) and the short last one: an entry
    outside them has k chunks' best before it, whatever the tie. `m` is changed."""
    rows, wide = len(m), m.shape[1]
    q = np.arange(rows)
    if wide < 8 * k * CHUNK:
        got, val = np.zeros((rows, k), np.int64), np.zeros((rows, k), m.dtype)
        for t in range(k):
            j = m.argmax(1)
            got[:, t], val[:, t] = j, m[q, j]
            m[q, j] = -np.inf
        return got, val
    whole = wide // CHUNK  # the short chunk after the whole ones is always searched
    cut = m[:, : whole * CHUNK].reshape(rows, whole, CHUNK)
    top = cut.max(2)
    pick = np.zeros((rows, k), np.int64)
    for t in range(k):
        j = top.argmax(1)
        pick[:, t] = j
        top[q, j] = -np.inf
    pick.sort(1)  # the chunks in column order
    sub = np.concatenate([cut[q[:, None], pick].reshape(rows, -1), m[:, whole * CHUNK :]], 1)
    tail = np.arange(whole * CHUNK, wide)
    col = np.concatenate(
        [
            (pick[:, :, None] * CHUNK + np.arange(CHUNK)).reshape(rows, -1),
            np.broadcast_to(tail, (rows, len(tail))),
        ],
        1,
    )
    j, val = _best(sub, k)
    return col[q[:, None], j], val


def _knn(
    x: np.ndarray, k: int, block: int = 1024, until=None, part: dict | None = None
) -> tuple[np.ndarray, np.ndarray] | None:
    """Each row's k nearest other rows by dot product, best first (ties by index); `until` and
    `part` as `_knn_rows`."""
    n = len(x)
    k = max(0, min(k, n - 1))
    if not k:
        return np.zeros((n, 0), np.int64), np.zeros((n, 0), np.float32)
    return _knn_rows(x, None, k, block, until, part)


def _top(a: np.ndarray, b: np.ndarray, k: int, block: int = 1024) -> tuple[np.ndarray, np.ndarray]:
    """Each row of `a`'s k best rows of `b` by dot product, best first (ties by index), and
    those dot products: one block matmul per `block` rows, then k argmax passes (for a small k,
    4 times faster than argpartition, and argmax already breaks ties by index)."""
    k = min(k, len(b))
    idx, sim = np.zeros((len(a), k), np.int64), np.zeros((len(a), k), np.float32)
    for s in range(0, len(a), block):
        m = a[s : s + block] @ b.T
        r = np.arange(len(m))
        for t in range(k):
            j = m.argmax(1)
            idx[s + r, t], sim[s + r, t] = j, m[r, j]
            m[r, j] = -np.inf
    return idx, sim


def _hashed(p: np.ndarray, w: float, stable: bool = True):
    """A hash of the points `p` by cubic cells of side `w`: (key of each point's cell, the points
    sorted by it, each cell's first index in that order (None where there are too many cells for
    a lookup: then the sorted keys), the cell counts a side plus 2, the columns of `p`)."""
    cols = np.ascontiguousarray(p.T)  # by rows of coordinates, and in float (whole numbers
    c = np.floor(cols / w)  # below 2^53 are exact: the same keys as int64 sums, in a third
    c -= c.min(1)[:, None] - 1  # of the time)
    dim = c.max(1).astype(np.int64) + 2
    key = ((c[0] * dim[1] + c[1]) * dim[2] + c[2]).astype(np.int64)
    o = np.argsort(key, kind="stable" if stable else "quicksort")
    cells = int(dim.prod())
    first = sk = None
    if cells <= 1 << 22:  # where each cell's first index is a lookup, not a search
        first = np.zeros(cells + 1, np.int64)
        np.cumsum(np.bincount(key, minlength=cells), out=first[1:])
    else:
        sk = key[o]
    return key, o, first, sk, dim, cols


def _pairs(
    p: np.ndarray,
    h: float,
    q: np.ndarray,
    cache: dict | None = None,
    cell: float | None = None,
    stable: bool = True,
):
    """Pairs (a, b) of distinct points of `p` closer than `h`, a among the indices `q`, and
    p[a] - p[b]: a grid hash of cells h, each a searched in its 27 cells. With `cell` (h or
    more) the cells are that big (a few queries among many points: one hash serves several `h`),
    and with `cache` (a dict the caller keeps while `p` stays the same) a hash is made once a
    cell size. The same pairs either way; their order follows the cells, and a hash that is not
    `stable` orders a cell's points by chance."""
    w = h if cell is None else cell
    g = cache.get(w) if cache is not None else None
    if g is None:
        g = _hashed(p, w, stable)
        if cache is not None:
            cache[w] = g
    key, o, first, sk, dim, cols = g
    look = first is not None
    # a cell and its two neighbours along z are consecutive keys: nine ranges, not 27
    off = np.array([(x * dim[1] + y) * dim[2] for x in (-1, 0, 1) for y in (-1, 0, 1)])
    out = []
    # in blocks of queries: the candidates of a crowded cell grow as n^2 (GBs at 50k pages)
    for s in range(0, max(len(q), 1), 1024):
        qs = q[s : s + 1024]
        nk = key[qs][:, None] + off
        if look:
            lo, cnt = first[nk - 1].ravel(), (first[nk + 2] - first[nk - 1]).ravel()
        else:
            lo = np.searchsorted(sk, nk - 1).ravel()
            cnt = np.searchsorted(sk, nk + 2).ravel() - lo
        a = np.repeat(qs, cnt.reshape(-1, 9).sum(1))
        b = o[np.repeat(lo - np.cumsum(cnt) + cnt, cnt) + np.arange(cnt.sum())]
        d = [x[a] - x[b] for x in cols]  # the squares summed in the order `.sum(1)` took
        m = (a != b) & (d[0] * d[0] + d[1] * d[1] + d[2] * d[2] < h * h)
        out.append((a[m], b[m], np.stack([x[m] for x in d], 1)))
    return tuple(np.concatenate(x) for x in zip(*out, strict=True))


def _hashed_seg(p: np.ndarray, seg: np.ndarray, w: np.ndarray, stable: bool = True):
    """`_hashed` for several point sets at once: `seg` (non-decreasing, so each set is a run of
    rows) names each point's set and `w` is the cell side a set. A set's cells are a block of
    keys of its own (its own minimum, counts and base), so a cell never mixes two sets. Returns
    (key, order, first, sorted keys, each point's cell counts along y and z, columns of `p`)."""
    cols = np.ascontiguousarray(p.T)
    c = np.floor(cols / w[seg])  # the same quotient as the scalar divide of `_hashed`
    starts = np.r_[0, np.flatnonzero(seg[1:] != seg[:-1]) + 1]
    gid = np.repeat(np.arange(len(starts)), np.diff(np.r_[starts, len(seg)]))
    c -= (np.minimum.reduceat(c, starts, axis=1) - 1)[:, gid]
    dim = np.maximum.reduceat(c, starts, axis=1).astype(np.int64) + 2
    cells = dim.prod(0)
    base = np.cumsum(cells) - cells
    d1, d2 = dim[1][gid], dim[2][gid]
    key = ((c[0] * d1 + c[1]) * d2 + c[2]).astype(np.int64) + base[gid]
    o = np.argsort(key, kind="stable" if stable else "quicksort")
    total = int(cells.sum())
    first = sk = None
    if total <= 1 << 22:
        first = np.zeros(total + 1, np.int64)
        np.cumsum(np.bincount(key, minlength=total), out=first[1:])
    else:
        sk = key[o]
    return key, o, first, sk, d1, d2, cols


_NX, _NY = np.repeat([-1, 0, 1], 3), np.tile([-1, 0, 1], 3)


def _pairs_seg(
    p: np.ndarray, seg: np.ndarray, w: np.ndarray, h: np.ndarray, q: np.ndarray, stable: bool = True
):
    """`_pairs` over several point sets at once (`seg` as in `_hashed_seg`; `w` the cell side and
    `h` the search radius a set, `w >= h`): per set the pairs (a, b) of `_pairs(p of the set, h,
    its queries, cell=w)`, in `q` order (query by query, each one's 9 ranges in turn), and none
    across sets. `q` lists the sets' queries one set after another."""
    if not len(q):
        return np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros((0, 3))
    key, o, first, sk, d1, d2, cols = _hashed_seg(p, seg, w, stable)
    out = []
    for s in range(0, len(q), 1024):
        qs = q[s : s + 1024]
        nk = key[qs][:, None] + (_NX * d1[qs][:, None] + _NY) * d2[qs][:, None]
        if first is not None:
            lo, cnt = first[nk - 1].ravel(), (first[nk + 2] - first[nk - 1]).ravel()
        else:
            lo = np.searchsorted(sk, nk - 1).ravel()
            cnt = np.searchsorted(sk, nk + 2).ravel() - lo
        a = np.repeat(qs, cnt.reshape(-1, 9).sum(1))
        b = o[np.repeat(lo - np.cumsum(cnt) + cnt, cnt) + np.arange(cnt.sum())]
        d = [x[a] - x[b] for x in cols]
        hq = h[seg[a]]
        m = (a != b) & (d[0] * d[0] + d[1] * d[1] + d[2] * d[2] < hq * hq)
        out.append((a[m], b[m], np.stack([x[m] for x in d], 1)))
    return tuple(np.concatenate(x) for x in zip(*out, strict=True))


def _room(
    p: np.ndarray,
    move,
    h: float,
    keys: list[str],
    keep,
    rounds: int = ROOM_ROUNDS,
    group: np.ndarray | None = None,
    gap: float = 1.0,
) -> np.ndarray:
    """`_room_many` for one set of points."""
    return _room_many(
        p,
        np.array([0, len(p)]),
        move,
        np.array([h]),
        keys,
        keep,
        rounds,
        group,
        None if group is None else np.ones(1, bool),
        gap,
    )


def _room_many(
    p: np.ndarray,
    off: np.ndarray,
    move,
    h: np.ndarray,
    keys: list[str],
    keep,
    rounds: int = ROOM_ROUNDS,
    group: np.ndarray | None = None,
    grouped: np.ndarray | None = None,
    gap: float = 1.0,
) -> np.ndarray:
    """`p` (N x 3), the points of several sets one after another (set j is the rows
    `off[j]:off[j + 1]`; they never meet), with the points `move` (rows of `p`, set by set, each
    set's in the order `_room` takes them) pushed until none is within its set's `h[j]` of
    another: off a fixed point by the whole overlap, off another moving point by half (it moves
    the other half); a zero distance takes a direction seeded by both page ids (`keys`). After
    each round `keep(pts, idx)` returns the pushed points put back where they may be; at most
    `rounds` rounds. In a `grouped` set `group` (one label a point, -1 for none) keeps two
    points of different groups `gap` x `h` apart. A set with nothing left to push stops: every
    set goes as if it ran alone, and its pushes are added in the order `_room` adds them."""
    p = np.array(p, float)
    n, sets = len(p), len(off) - 1
    h = np.asarray(h, float)
    seg = np.repeat(np.arange(sets), np.diff(off))
    gs = np.zeros(sets, bool) if grouped is None else np.asarray(grouped, bool)
    w = np.where(gs, max(gap, 1) * h, h)  # the search radius, and the cell side
    move = np.asarray(move, np.int64)
    moving = np.zeros(n, bool)
    moving[move] = True
    ask = move
    live = np.zeros(sets, bool)
    live[seg[ask]] = True
    for _ in range(rounds):
        if not len(ask):
            break
        act = np.flatnonzero(live[seg])  # a finished set is left out of the hash
        a, b, d = _pairs_seg(p[act], seg[act], w, w, np.searchsorted(act, ask))
        a, b = act[a], act[b]  # a new overlap has a point pushed last round in it
        need = h[seg[a]]
        if gs.any():
            need = np.where(
                gs[seg[a]] & (group[a] >= 0) & (group[b] >= 0) & (group[a] != group[b]),
                gap * h[seg[a]],
                need,
            )
            m = ~gs[seg[a]] | ((d * d).sum(1) < need * need)
            a, b, d, need = a[m], b[m], d[m], need[m]
        if not len(a):
            break
        live = np.zeros(sets, bool)
        live[seg[a]] = True
        asked = np.zeros(n, bool)
        asked[ask] = True
        m = moving[b] & ~asked[b]  # the other half, for a moving point not asked this round
        a, b, d = np.concatenate([a, b[m]]), np.concatenate([b, a[m]]), np.concatenate([d, -d[m]])
        need = np.concatenate([need, need[m]])
        dist = np.linalg.norm(d, axis=1)
        u = d / np.maximum(dist, 1e-12)[:, None]
        z = np.flatnonzero(dist < 1e-9)
        if len(z):
            u[z] = _unit(
                np.array([_u(f"room:{keys[i]}", 3) for i in a[z]])
                - np.array([_u(f"room:{keys[i]}", 3) for i in b[z]])
            )
        dp = np.zeros_like(p)
        np.add.at(dp, a, ((need - dist) * np.where(moving[b], 0.5, 1.0))[:, None] * u)
        ask = np.unique(a)
        p[ask] = keep(p[ask] + dp[ask], ask)
    return p


def _radii(weight: np.ndarray, deg: np.ndarray, pl: np.ndarray) -> np.ndarray:
    """Each page's drawn radius in layout units, as brain3d.js's sizeOf draws it with DOT: its
    importance the percentile of its float32 `weight` (ties at their mean rank), a hub the top
    HUB_SHARE of its lobe by weight (ties by index) with 2+ links."""
    n = len(weight)
    w = np.clip(weight, 0, 1).astype(np.float32)
    o = np.lexsort((np.arange(n), w))
    _, first, cnt = np.unique(w[o], return_index=True, return_counts=True)
    q = np.empty(n)
    q[o] = np.repeat(first + (cnt - 1) / 2, cnt) / max(n - 1, 1)
    hub = np.zeros(n, bool)
    o = np.lexsort((np.arange(n), -w, pl))
    _, first, cnt = np.unique(pl[o], return_index=True, return_counts=True)
    for f, c in zip(first.tolist(), cnt.tolist(), strict=True):
        top = o[f : f + math.ceil(c * HUB_SHARE)]
        hub[top[deg[top] >= 2]] = True
    sc, base, amp, hk, lo, hi = DOT
    s = sc * (base + amp * q**20)
    s = np.where(hub, np.maximum(s, sc * base * (1.6 + 0.4 * q)) * hk, s)
    return np.clip(s, lo, hi) / 2 * DRAWN_PX


def _apart(
    p: np.ndarray,
    rad: np.ndarray,
    keys: list[str],
    keep,
    still: np.ndarray | None = None,
    h: float = 0.0,
    rounds: int = APART_ROUNDS,
) -> np.ndarray:
    """`_apart_many` for one set of points."""
    return _apart_many(p, np.array([0, len(p)]), rad, keys, keep, still, np.array([h]), rounds)


def _apart_many(
    p: np.ndarray,
    off: np.ndarray,
    rad: np.ndarray,
    keys: list[str],
    keep,
    still: np.ndarray | None = None,
    h: np.ndarray | None = None,
    rounds: int = APART_ROUNDS,
) -> np.ndarray:
    """`p` (N x 3), the points of several sets one after another (set j is the rows
    `off[j]:off[j + 1]`; they never meet), each pushed until no two points are closer than the
    sum of their radii `rad`, and none closer than its `h[j]` to a point not `still` (plus 2e-5,
    so 5-decimal rounding keeps them apart): each of a pair moves its share of the overlap and
    APART_SLACK more, the other's radius over both (a small page moves off a hub), except that
    a `still` point moves only off another still one; a zero distance takes a direction seeded
    by both page ids (`keys`). After each round `keep(pts, idx)` returns the pushed points
    (rows `idx` of `p`, the sets one after another) put back where they may be; at most
    `rounds` rounds. A set with no pair overlapping stops, and is never searched or pushed
    again: every set goes as if it ran alone. Pairs come from grid searches: a point within
    twice the 90th-percentile radius (or `h`) of another (`t` the quantile or `h` / 2); a
    bigger page ("big", over `t`) out to its own radius plus `t`, in tiers of radius doubling,
    and among the bigs out to twice the largest. After the first round only the points in a
    pair that still overlapped are searched from (a pair that did not overlap and whose points
    did not move cannot now), and every big is searched from, since its partner may be a point
    that moved."""
    p = np.array(p, float)
    n, sets = len(p), len(off) - 1
    h = np.zeros(sets) if h is None else np.asarray(h, float)
    seg = np.repeat(np.arange(sets), np.diff(off))
    still_ = np.zeros(n, bool) if still is None else still
    live = np.zeros(sets, bool)
    t, r2, hk = np.zeros(sets), np.zeros(sets), {}
    brow, btier = [], []
    for j in range(sets):  # per set, the numbers `_apart` took from the set alone
        lo, hi = int(off[j]), int(off[j + 1])
        if hi - lo < 2 or rad[lo:hi].max() <= 0:
            continue
        live[j], rj = True, rad[lo:hi]
        t[j] = max(float(np.quantile(rj, 0.9)), h[j] / 2)
        big = np.flatnonzero(rj > t[j])
        tier = np.ceil(np.log2(rj[big] / t[j])).astype(int)
        for k in np.unique(tier):
            hk[j, k] = float(rj[big[tier == k]].max()) + t[j] + 4e-5
        brow.append(lo + big)
        btier.append(tier)
        r2[j] = 2 * float(rj.max()) + 4e-5
    brow = np.concatenate(brow) if brow else np.zeros(0, np.int64)
    btier = np.concatenate(btier) if btier else np.zeros(0, int)
    main = 2 * t + 4e-5
    taus = {}
    for tau in np.unique(btier).tolist():  # a set without the tier has a cell side of its own
        taus[tau] = main.copy()
    for (j, tau), v in hk.items():
        taus[tau][j] = v
    r2 = np.where(live, r2, main)
    ask = np.flatnonzero(live[seg])
    for _ in range(rounds):
        if not len(ask):
            break
        act = np.flatnonzero(live[seg])  # a finished set is left out of every hash
        pa, sa = p[act], seg[act]
        x, y, d = _pairs_seg(pa, sa, main, main, np.searchsorted(act, ask), False)
        found = [(act[x], act[y], d)]
        moving = np.zeros(n, bool)
        moving[ask] = True
        bs = brow[live[seg[brow]]]
        for tau, hw in taus.items():
            mem = brow[(btier == tau) & live[seg[brow]]]
            mov = mem[moving[mem]]
            if len(mov):  # a big in `ask`: every page near it
                x, y, d = _pairs_seg(pa, sa, hw, hw, np.searchsorted(act, mov), False)
                found.append((act[x], act[y], d))
            rest = mem[~moving[mem]]
            if len(rest):  # a big that did not move: the pages in `ask` near it
                s = np.sort(np.concatenate([ask, rest]))
                x, y, d = _pairs_seg(p[s], seg[s], hw, hw, np.searchsorted(s, rest), False)
                found.append((s[x], s[y], d))
        if moving[bs].any():  # bigs next to bigs, out to twice the largest
            x, y, d = _pairs_seg(p[bs], seg[bs], r2, r2, np.flatnonzero(moving[bs]), False)
            found.append((bs[x], bs[y], d))
        keep_pairs = []
        for x, y, d in found:  # the pairs that may overlap (a hair loose; exact test below)
            need = rad[x] + rad[y]
            if h.any():
                need = np.where(still_[x] & still_[y], need, np.maximum(need, h[seg[x]]))
            m = (d * d).sum(1) < ((need + 2e-5) * (1 + 1e-9)) ** 2
            keep_pairs.append((x[m], y[m]))
        a, b = (np.concatenate(c) for c in zip(*keep_pairs, strict=True))
        lo, hi = np.divmod(np.unique(np.minimum(a, b) * n + np.maximum(a, b)), n)
        d = p[lo] - p[hi]
        dist = np.linalg.norm(d, axis=1)
        need = rad[lo] + rad[hi]
        if h.any():
            need = np.where(still_[lo] & still_[hi], need, np.maximum(need, h[seg[lo]]))
        need = need + 2e-5
        m = dist < need
        lo, hi, d, dist, need = lo[m], hi[m], d[m], dist[m], need[m]
        live = np.zeros(sets, bool)
        live[seg[lo]] = True  # a set with no overlap stops, as `_apart` broke off
        if not len(lo):
            break
        ask = np.unique(np.concatenate([lo, hi]))
        u = d / np.maximum(dist, 1e-12)[:, None]
        z = np.flatnonzero(dist < 1e-9)
        if len(z):
            u[z] = _unit(
                np.array([_u(f"room:{keys[i]}", 3) for i in lo[z]])
                - np.array([_u(f"room:{keys[i]}", 3) for i in hi[z]])
            )
        share = rad[hi] / np.maximum(rad[lo] + rad[hi], 1e-12)
        if still is not None:  # a still point stays put off a moving one
            share = np.where(still[lo] == still[hi], share, still[hi].astype(float))
        over = need * (1 + APART_SLACK) - dist  # past the contact: a size that grows a little
        dp = np.zeros_like(p)  # later moves nothing
        np.add.at(dp, lo, (over * share)[:, None] * u)
        np.add.at(dp, hi, -(over * (1 - share))[:, None] * u)
        mv = np.flatnonzero(dp.any(1))
        p[mv] = keep(p[mv] + dp[mv], mv)
    return p


def _digests(x: np.ndarray) -> np.ndarray:
    """Each row's 16-byte digest (N x 16 uint8): MEMO keeps these in place of the rows. Two
    sums of the row's 32-bit words times seeded odd numbers, modulo 2^64: a changed row keeps
    both with odds of about 2^-66 (a blake2b a row took 7 µs, this 0.5)."""
    w = np.ascontiguousarray(x).view(np.uint32).astype(np.uint64)
    mix = np.random.default_rng(7).integers(0, 1 << 63, (w.shape[1], 2), np.uint64) * 2 + 1
    return np.ascontiguousarray(w @ mix).astype("<u8").view(np.uint8).reshape(-1, 16)


def _patch(old: tuple, keys: list[str], x: np.ndarray, dig: np.ndarray, k: int):
    """`_knn(x, k)` from the table `old` (k, keys, row digests, indices, dot products) of an
    earlier call, when few rows came, went or changed vector: only those rows and the rows
    that lost a neighbour are searched again, every other row merges its old neighbours with
    the changed rows. None when so many changed that a full search is as cheap."""
    n = len(keys)
    oi = {key: i for i, key in enumerate(old[1])}
    com = np.array([oi.get(key, -1) for key in keys], np.int64)
    same = com >= 0
    same[same] = (old[2][com[same]] == dig[same]).all(1)
    fresh = np.flatnonzero(~same)
    if len(fresh) + len(old[1]) - int(same.sum()) > max(8, n // 50):
        return None
    to_new = np.full(len(old[1]), -1, np.int64)
    to_new[com[same]] = np.flatnonzero(same)
    oidx = to_new[old[3][com[same]]]  # the kept rows' old neighbours, renumbered
    lost = (oidx < 0).any(1)
    rows = np.flatnonzero(same)
    redo = np.concatenate([fresh, rows[lost]]).astype(np.int64)
    if len(redo) > max(8, n // 4):
        return None
    idx, sim = np.zeros((n, k), np.int64), np.zeros((n, k), np.float32)
    merge = rows[~lost]
    if len(merge):
        ci = np.concatenate([oidx[~lost], np.broadcast_to(fresh, (len(merge), len(fresh)))], 1)
        cs = np.concatenate([old[4][com[merge]], (x @ x[fresh].T)[merge]], 1)
        o = np.lexsort((ci, -cs), axis=1)[:, :k]
        idx[merge], sim[merge] = np.take_along_axis(ci, o, 1), np.take_along_axis(cs, o, 1)
    if len(redo):
        idx[redo], sim[redo] = _knn_rows(x, redo, k)
    return idx, sim


def _near(
    memo: dict | None, keys: list[str], x: np.ndarray, k: int, until=None, part: dict | None = None
) -> tuple[np.ndarray, np.ndarray] | None:
    """_knn's indices and dot products for rows named `keys`. With `memo` (`memo["knn"]`: k,
    keys, each row's digest, indices, dot products), when only a few rows came, went or changed
    vector since the last call, only those and the rows that lost a neighbour are searched
    again (`_patch`); a row is the same while its key and digest are. Ties are by index in both,
    and a near-tie may order differently from a full search (the dot products come from a
    different matrix product, equal only to the last bit or so). `until` and `part` as
    `_knn_rows`: None when a full search ran out of time."""
    n = len(keys)
    k = max(0, min(k, n - 1))
    dig = _digests(x) if n else np.zeros((0, 16), np.uint8)
    old = memo.get("knn") if memo is not None else None
    got = None
    if old is not None and old[0] == k and k:
        if old[1] == keys and np.array_equal(old[2], dig):
            return old[3], old[4]  # nothing came, went or moved
        got = _patch(old, keys, x, dig, k)
    if got is None:
        got = _knn(x, k, until=until, part=part)
        if got is None:
            return None
    if memo is not None:
        memo["knn"] = (k, list(keys), dig, *got)
    return got


def _affinity(cent, hasc, links: np.ndarray, pl: np.ndarray, clusters: list[dict]) -> np.ndarray:
    """A = 0.65 cos(centroids) + 0.25 cross-links / max + 0.10 shared parent (same lobe kind)."""
    n = len(clusters)
    cos = cent @ cent.T if cent.shape[1] else np.zeros((n, n))
    known = np.outer(hasc, hasc)
    off = known & ~np.eye(n, dtype=bool)
    cos = np.where(known, cos, cos[off].mean() if off.any() else 0.0)
    x = np.zeros((n, n))
    if len(links):
        la, lb = pl[links[:, 0]], pl[links[:, 1]]
        m = la != lb
        np.add.at(x, (la[m], lb[m]), 1)
        x = x + x.T
    x = x / x.max() if x.max(initial=0) else x
    fam = [
        {"topic": -1, "domain": -2, "group": -3}.get(c["kind"], k) for k, c in enumerate(clusters)
    ]  # unfiled and archive share no parent
    return 0.65 * cos + 0.25 * x + 0.10 * np.equal.outer(fam, fam)


def _embed(v: np.ndarray, key: str) -> np.ndarray:
    """`_embed_many` for one lobe."""
    return _embed_many([v], [key])[0]


def _embed_many(vs: list[np.ndarray], keys: list[str]) -> list[np.ndarray]:
    """Each lobe's pages in 3-D: PCA of their vectors, then EPOCHS rounds of relaxation in which
    each page is pulled toward its KNN nearest by cosine (weighted by it) and pushed from NEG
    seeded random pages (UMAP-style). The lobes' relaxations run in one array: a lobe's pages
    and links are a block of it, its random pages come from a generator of its own seeded by
    its `key`, so each gets what it would alone."""
    out: list = [None] * len(vs)
    todo = []
    for t, (v, key) in enumerate(zip(vs, keys, strict=True)):
        n = len(v)
        if n < 4:
            out[t] = np.eye(3)[:n]
            continue
        x = v - v.mean(0)
        if n < x.shape[1]:  # PCA scores from the smaller Gram matrix: eigh of 384 x 384 is slow
            val, vec = np.linalg.eigh(x @ x.T)
            y = vec[:, -3:] * np.sqrt(np.maximum(val[-3:], 0))
        else:
            y = x @ np.linalg.eigh(x.T @ x)[1][:, -3:]
        y = (y - y.mean(0)) / (y.std() or 1) * 3
        nb, sim = _knn(v, KNN)
        w = np.maximum(sim.ravel(), 0)
        w = w / (w.max() or 1)
        rng = np.random.default_rng(
            int.from_bytes(hashlib.blake2b(key.encode(), digest_size=8).digest(), "little")
        )
        todo.append(
            (
                t,
                n,
                y,
                np.repeat(np.arange(n), nb.shape[1]),
                nb.ravel(),
                w,
                np.repeat(np.arange(n), NEG),
                rng,
                nb.shape[1],
            )
        )
    if not todo:
        return out
    size = np.array([e[1] for e in todo])
    at = np.cumsum(size) - size
    total = int(size.sum())
    i = np.concatenate([e[3] + o for e, o in zip(todo, at, strict=True)])
    j = np.concatenate([e[4] + o for e, o in zip(todo, at, strict=True)])
    w = np.concatenate([e[5] for e in todo])
    ii = np.concatenate([e[6] + o for e, o in zip(todo, at, strict=True)])
    per = np.repeat([float(e[8]) for e in todo], size)  # a lobe's KNN, each of its pages
    # a column a coordinate (the sums are the ones `.sum(1)` took, in its order; a length-3
    # axis sums slowly)
    y = [np.ascontiguousarray(np.concatenate([e[2][:, c] for e in todo])) for c in range(3)]
    for e in range(EPOCHS):
        d = [c[i] - c[j] for c in y]
        f = -2 * w / (1 + (d[0] * d[0] + d[1] * d[1] + d[2] * d[2]))
        jj = np.concatenate(
            [e_[7].integers(0, e_[1], len(e_[6])) + o for e_, o in zip(todo, at, strict=True)]
        )
        dn = [c[ii] - c[jj] for c in y]
        d2 = dn[0] * dn[0] + dn[1] * dn[1] + dn[2] * dn[2]
        f2 = 2 / ((0.001 + d2) * (1 + d2))
        diff = ii != jj
        for c in range(3):
            g = np.clip(f * d[c], -4, 4)
            dy = (
                np.bincount(i, g, total)
                - np.bincount(j, g, total)
                + np.bincount(ii, np.clip(f2 * dn[c], -4, 4) * diff, total)
            )
            y[c] = y[c] + (1 - e / EPOCHS) * dy / per
    for (t, n, *_), o in zip(todo, at, strict=True):
        out[t] = np.stack([c[o : o + n] for c in y], 1)
    return out


def _msqrt(c: np.ndarray, p: float) -> np.ndarray:
    val, vec = np.linalg.eigh(c)
    return vec @ np.diag(np.maximum(val, 1e-12) ** p) @ vec.T


def _fit(y: np.ndarray, q: np.ndarray) -> np.ndarray:
    """Map a 3-D page layout into a region's samples `q` by matching FIT of their spread
    (mean and covariance): affine, so neighbours stay neighbours; settle() snaps the few
    pages left outside. (Filling the region by radius rank was measured on the real vault:
    0.65 of the 5 nearest kept, against 0.68 for this.)"""
    mq = q.mean(0)
    if len(y) < 4 or len(q) < 4:
        return mq + (y - y.mean(0)) * 1e-2
    yc = y - y.mean(0)
    return mq + FIT * yc @ _msqrt(np.cov(yc.T), -0.5) @ _msqrt(np.cov((q - mq).T), 0.5)


def _fill(y: np.ndarray, q: np.ndarray, key: str) -> np.ndarray:
    """Move a fitted layout FILL_OT of the way to its sliced optimal transport onto the
    region's samples `q` (seeded rotations; each axis matched by rank to q's quantiles): the
    gaps between the relaxation's clumps close and the lobe fills its round region, while
    neighbours mostly stay neighbours."""
    n = len(y)
    if n < 4 or len(q) < 4:
        return y
    rng = np.random.default_rng(
        int.from_bytes(hashlib.blake2b(f"fill:{key}".encode(), digest_size=8).digest(), "little")
    )
    at = ((np.arange(n) + 0.5) / n * len(q)).astype(int)
    z = y.copy()
    for _ in range(40):
        rot = np.linalg.qr(rng.normal(size=(3, 3)))[0]
        pz, pq = z @ rot, q @ rot
        o = np.argsort(pz, axis=0, kind="stable")
        dz = np.empty_like(pz)
        np.put_along_axis(dz, o, np.sort(pq, axis=0)[at] - np.take_along_axis(pz, o, 0), 0)
        z = z + dz @ rot.T
    return y + FILL_OT * (z - y)


def _kmeans(v: np.ndarray, g: int, key: str) -> np.ndarray:
    """Each unit row's group of `g` by spherical k-means (k-means++ seeded by `key`), at most
    GROUP_ROUNDS rounds; groups numbered largest first (ties by their first row), an empty one
    left out."""
    n = len(v)
    rng = np.random.default_rng(
        int.from_bytes(hashlib.blake2b(f"group:{key}".encode(), digest_size=8).digest(), "little")
    )
    c = [int(rng.integers(n))]
    d = 1 - v @ v[c[0]]
    for _ in range(1, g):  # a squared chord is 2 (1 - cos)
        w = np.maximum(d, 0).astype(np.float64)
        c.append(int(rng.choice(n, p=w / w.sum())) if w.sum() > 0 else int(rng.integers(n)))
        d = np.minimum(d, 1 - v @ v[c[-1]])
    cen, lab = v[c].copy(), None
    for _ in range(GROUP_ROUNDS):
        new = np.argmax(v @ cen.T, axis=1)
        if lab is not None and (new == lab).all():
            break
        lab = new
        for t in range(g):
            if (m := lab == t).any():
                cen[t] = _unit(v[m].sum(0))
    cnt = np.bincount(lab, minlength=g)
    first = [int(np.argmax(lab == t)) if cnt[t] else n for t in range(g)]
    rank = np.empty(g, np.int64)
    rank[sorted(range(g), key=lambda t: (-cnt[t], first[t]))] = np.arange(g)
    return rank[lab]


def _stable(v: np.ndarray, g: int, key: str) -> np.ndarray | None:
    """The groups of `g` that hold across GROUP_SEEDS seeded `_kmeans` runs (`key`, `key#1`,
    ...), the best run by k-means' objective the reference: a kept group's best-match
    Jaccard with the other runs' groups, averaged over them, is GROUP_JACCARD or more, and a
    page stays in it only when it follows it (lands in its best match) in GROUP_AGREE of the
    other runs. Kept groups are numbered largest first; any other page gets -1. None when
    fewer than 2 groups hold."""
    runs = [_kmeans(v, g, key if s == 0 else f"{key}#{s}") for s in range(GROUP_SEEDS)]

    v64 = v.astype(np.float64)  # the matmul below took this copy on every call

    def fit(lab):  # spherical k-means' objective: the length of each group's summed vector
        return float(np.linalg.norm(np.eye(g)[lab].T @ v64, axis=1).sum())

    best = max(range(len(runs)), key=lambda s: (fit(runs[s]), -s))
    ref, n, others = runs[best], len(v), max(len(runs) - 1, 1)
    size = np.bincount(ref, minlength=g)
    jac, agree = np.zeros(g), np.zeros(n)
    for s, r in enumerate(runs):
        if s == best:
            continue
        inter = np.bincount(ref * g + r, minlength=g * g).reshape(g, g)
        j = inter / (size[:, None] + np.bincount(r, minlength=g)[None] - inter).clip(1)
        jac += j.max(1)
        agree += r == j.argmax(1)[ref]  # the page follows its group in this run
    kept = (jac / others >= GROUP_JACCARD) & (size > 0)
    lab = np.where(kept[ref] & (agree >= GROUP_AGREE * others - 1e-9), ref, -1)
    cnt = np.bincount(lab[lab >= 0], minlength=g)
    if (cnt > 0).sum() < 2:
        return None
    first = [int(np.argmax(lab == t)) for t in range(g)]
    order = sorted(np.flatnonzero(cnt).tolist(), key=lambda t: (-cnt[t], first[t]))
    rank = np.full(g + 1, -1)
    rank[order] = np.arange(len(order))
    return rank[lab]


def _groups(v: np.ndarray, key: str) -> np.ndarray | None:
    """A lobe's groups of its unit rows `v`: it splits in two where `_stable(v, 2, key)` holds,
    then each half of GROUP_MIN+ pages the same way (seeded `key/0`, `key/1`, ...), breadth
    first, up to GROUP_MAX groups; a page a split left out gets -1. Groups numbered largest
    first (ties by their first row); None when the lobe stays whole."""
    leaves, queue = [], [(np.arange(len(v)), key)]
    while queue:
        idx, k = queue.pop(0)
        got = (
            _stable(v[idx], 2, k)
            if len(idx) >= GROUP_MIN and len(leaves) + len(queue) + 2 <= GROUP_MAX
            else None
        )
        if got is None:
            leaves.append(idx)
        else:
            queue += [(idx[got == t], f"{k}/{t}") for t in (0, 1)]
    if len(leaves) < 2:
        return None
    lab = np.full(len(v), -1)
    for t, a in enumerate(sorted(leaves, key=lambda a: (-len(a), int(a[0])))):
        lab[a] = t
    return lab


def _words(title: str) -> set[str]:
    """A title's words as the index splits them, lower case: no stopword, none shorter than 3
    characters, no pure number."""
    return {
        w
        for w in WORD_RE.findall(str(title).casefold())
        if len(w) >= 3 and not w.isdigit() and w not in STOPWORDS
    }


def _labels(docs: list[list[str]]) -> list[str]:
    """Each group's label from `docs` (its pages' titles): its top 2 words by class TF-IDF (a
    group's titles are one document; smoothed idf), "word1, word2"."""
    bags = [Counter(w for t in titles for w in _words(t)) for titles in docs]
    df = Counter(w for b in bags for w in b)
    idf = {w: math.log((1 + len(bags)) / (1 + c)) + 1 for w, c in df.items()}
    return [", ".join(sorted(b, key=lambda w: (-b[w] * idf[w], w))[:2]) for b in bags]


def _bridge_hits(x: np.ndarray, seg: np.ndarray, ends: np.ndarray, d: float):
    """Every pair of rows (i, j) of `x` in different lobes, i in the earlier one, with a dot
    product of at least BRIDGE_MIN - d: the later lobes' rows against each lobe's, in blocks."""
    hits = [(np.zeros(0, np.int64), np.zeros(0, np.int64), np.zeros(0, np.float32))]
    for a in range(len(seg)):
        for c in range(seg[a], ends[a], 1024):
            for s in range(ends[a], len(x), 8192):
                m = x[s : s + 8192] @ x[c : min(c + 1024, ends[a])].T
                f = np.flatnonzero(m >= BRIDGE_MIN - d)  # (a 2-D nonzero was 8 times slower)
                j, i = np.divmod(f, m.shape[1])
                hits.append((i + c, j + s, m.ravel()[f]))
    return tuple(np.concatenate(h) for h in zip(*hits, strict=True))


def _bridge_hits_kept(
    memo: dict | None,
    keys: list[str],
    lobes: np.ndarray,
    x: np.ndarray,
    lab: np.ndarray,
    seg: np.ndarray,
    ends: np.ndarray,
    d: float,
):
    """`_bridge_hits`, from the pairs of the last call (`memo["bhits"]`) when few rows came,
    went, changed vector or changed lobe: a pair between two rows that stayed is kept, and only
    the changed rows are searched again, each against every row."""
    nr = len(keys)
    dig = _digests(x) if nr else np.zeros((0, 16), np.uint8)
    old = memo.get("bhits") if memo is not None else None
    got = None
    if old is not None:
        if old[0] == keys:
            com = np.arange(nr)
        else:
            oi = {key: i for i, key in enumerate(old[0])}
            com = np.array([oi.get(key, -1) for key in keys], np.int64)
        same = com >= 0
        same[same] = (old[1][com[same]] == dig[same]).all(1) & (old[2][com[same]] == lobes[same])
        fresh = np.flatnonzero(~same)
        if old[0] == keys and not len(fresh):
            got = old[3:6]  # nothing came, went, changed vector or lobe
        elif len(fresh) + len(old[0]) - int(same.sum()) <= max(8, nr // 50):
            to_new = np.full(len(old[0]), -1, np.int64)
            to_new[com[same]] = np.flatnonzero(same)
            i, j, v = to_new[old[3]], to_new[old[4]], old[5]
            ok = (i >= 0) & (j >= 0)
            i, j, v = i[ok], j[ok], v[ok]
            i, j = np.where(lab[i] < lab[j], i, j), np.where(lab[i] < lab[j], j, i)  # lobes moved
            if len(fresh):
                m = x[fresh] @ x.T
                r, c = np.nonzero(m >= BRIDGE_MIN - d)
                keep = (r_ := fresh[r]) != c
                keep &= lab[r_] != lab[c]
                r_, c, w = r_[keep], c[keep], m[r, c][keep]
                lo = np.where(lab[r_] < lab[c], r_, c)
                hi = np.where(lab[r_] < lab[c], c, r_)
                _, u = np.unique(lo * nr + hi, return_index=True)  # both ends changed: twice
                i, j, v = (
                    np.concatenate([i, lo[u]]),
                    np.concatenate([j, hi[u]]),
                    np.concatenate([v, w[u]]),
                )
            got = i, j, v
    if got is None:
        got = _bridge_hits(x, seg, ends, d)
    if memo is not None:
        memo["bhits"] = (list(keys), dig, lobes, *got)
    return got


def _bridges(
    vec: np.ndarray,
    rows: np.ndarray,
    pl: np.ndarray,
    links: np.ndarray,
    n: int,
    r10: np.ndarray,
    memo: dict | None = None,
    names: list[str] | None = None,
    lobes: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Each pair of lobes' best page pair by CSLS (2 cos - r10(a) - r10(b), `r10` by page)
    across them that is not a link (`rows`: the pages that may take part, in lobe order), among
    pairs of cosine BRIDGE_MIN or more; the N_BRIDGES best: (a, b, CSLS), best first. A matmul
    of the later lobes' rows against each lobe's (the upper triangle in wide blocks: one dense
    matmul of 1024-row blocks and a CSLS matrix was 3-4x slower at 20k pages), only the entries
    near BRIDGE_MIN or above scored; the result is the dense one's to the bit."""
    x, nr, rr = vec[rows], len(rows), r10[rows].astype(np.float32)
    new = np.r_[True, np.diff(pl[rows]) != 0] if nr else np.zeros(0, bool)
    seg, lab = np.flatnonzero(new), np.cumsum(new) - 1  # each lobe's first row; each row's lobe
    ends, ns = np.r_[seg[1:], nr], len(seg)
    at = np.full(n, -1, np.int64)
    at[rows] = np.arange(nr)
    la, lb = at[links[:, 0]], at[links[:, 1]]
    ok = (la >= 0) & (lb >= 0)
    la, lb = np.concatenate([la[ok], lb[ok]]), np.concatenate([lb[ok], la[ok]])
    # a float32 cosine of unit rows moves by less than `d` with the matmul's shape (its sum order),
    # a CSLS by less than `big`: a lobe pair whose best row could move with it is settled by the
    # dense 1024-row blocks' own cosines, as before (tests/test_brain_groups.py's _old_bridges)
    d = 4 * x.shape[1] * 2.0**-24
    big = 2 * d + 1e-6
    i, j, v = (
        _bridge_hits(x, seg, ends, d)
        if names is None
        else _bridge_hits_kept(memo, names, lobes, x, lab, seg, ends, d)
    )
    keep = ~np.isin(i * max(nr, 1) + j, la * max(nr, 1) + lb)
    i, j, v = i[keep], j[keep], v[keep]
    pair, score = lab[i] * ns + lab[j], 2 * v - rr[i] - rr[j]
    o = np.lexsort((i, -score, pair))  # each pair's entries, best first
    pair, i, v, score = pair[o], i[o], v[o], score[o]
    first = np.r_[True, pair[1:] != pair[:-1]] if len(o) else np.zeros(0, bool)
    top, g = np.flatnonzero(first), np.cumsum(first) - 1  # each pair's best entry; each entry's
    near = (i != i[top][g]) & (score >= score[top][g] - big)  # another row as good, give or take
    sure = v[top] >= BRIDGE_MIN + d
    if len(top):
        sure &= ~np.logical_or.reduceat(near, top)
    best = dict(zip(pair[top][sure].tolist(), i[top][sure].tolist(), strict=True))
    u, alt, s = ~sure[g], {}, -1
    for r, p in sorted(set(zip(i[u].tolist(), pair[u].tolist(), strict=True))):
        if r // 1024 * 1024 != s:
            s = r // 1024 * 1024
            m = x[s : s + 1024] @ x.T
            hit = (la >= s) & (la < s + len(m))
            m[la[hit] - s, lb[hit]] = -np.inf
        c = m[r - s, seg[p % ns] : ends[p % ns]]
        c = np.where(c >= BRIDGE_MIN, 2 * c - rr[r] - rr[seg[p % ns] : ends[p % ns]], -np.inf)
        if c.max() > alt.get(p, (-np.inf,))[0]:  # rows in order: ties, the first row
            alt[p] = (c.max(), r)
    best.update((p, r) for p, (_, r) in alt.items())
    out = []
    for p, r in sorted(best.items()):
        b = p % ns
        c = x[seg[b] : ends[b]] @ x[r]
        c = np.where(c >= BRIDGE_MIN, 2 * c - rr[r] - rr[seg[b] : ends[b]], -np.inf)
        mine = lb[la == r]
        c[mine[(mine >= seg[b]) & (mine < ends[b])] - seg[b]] = -np.inf
        j = int(np.argmax(c))
        out.append((-float(c[j]), int(rows[r]), int(rows[seg[b] + j])))
    out = sorted(out)[:N_BRIDGES]
    return (
        np.array([a for _, a, _ in out], np.int64),
        np.array([b for _, _, b in out], np.int64),
        np.array([-c for c, _, _ in out]),
    )


# ---- persistence ---------------------------------------------------------------------------


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _read_layout(root, memo: dict | None = None) -> tuple[str, dict | None]:
    """The stored layout's text, and the layout when it is valid for these parameters.
    `memo` keeps the parsed layout while its file is unchanged; callers get a copy whose
    `pages` and `lobes` they may change."""
    key = _stamp(root / LAYOUT)
    hit = memo.get("layout") if memo is not None else None
    if hit is None or hit[0] != key or key is None:
        hit = (key, *_parse_layout(root))
        if memo is not None:
            memo["layout"] = hit
    text, st = hit[1], hit[2]
    return text, st and {**st, "pages": dict(st["pages"]), "lobes": dict(st["lobes"])}


def _parse_layout(root) -> tuple[str, dict | None]:
    try:
        text = (root / LAYOUT).read_text(encoding="utf-8")
        st = json.loads(text)
    except OSError, ValueError:
        return "", None
    ok = (
        isinstance(st, dict)
        and st.get("version") == VERSION
        and st.get("params_hash") == PARAMS_HASH
        and isinstance(st.get("pages"), dict)
        and isinstance(st.get("lobes"), dict)
        and all(
            isinstance(v, list)
            and len(v) == 5
            and all(map(_num, v[:3]))
            and isinstance(v[3], str)
            and v[4] in (0, 1)
            for v in st["pages"].values()
        )
        and all(isinstance(e, dict) for e in st["lobes"].values())
    )
    sited = ok and {
        i: e["body"]
        for i, e in st["lobes"].items()
        if e.get("body") in PARTS
        and isinstance(e.get("site"), list)
        and len(e["site"]) == 3
        and all(map(_num, e["site"]))
        and _num(e.get("w"))
    }
    ok = ok and all(
        e.get("body") == "ring"
        or i in sited
        or (isinstance(e.get("host"), str) and sited.get(e["host"]) == e.get("body"))
        for i, e in st["lobes"].items()
    )
    return text, st if ok else None


def _blob_key(inputs: tuple, pages: list[dict]) -> str:
    """The digest of what a blob is built from: `build`'s memo inputs, the pages' titles and
    dates (group names, a new page's day), every public constant here (a test may change one)
    and `_CODE`."""
    consts = {
        k: v
        for k, v in globals().items()
        if k.isupper() and not k.startswith("_") and isinstance(v, (int, float, str, tuple, set))
    }
    return hashlib.sha256(
        json.dumps(
            [_CODE, consts, inputs, [(p["title"], p.get("date")) for p in pages]],
            sort_keys=True,
            default=sorted,
        ).encode()
    ).hexdigest()


def _read_blob(root, key: str) -> dict | None:
    """The stored blob when its digest is `key`: its `added` cut to the last ADDED_DAYS days
    now, and no relayout (its layout is stored); None otherwise."""
    try:
        got = json.loads((root / BLOB).read_text(encoding="utf-8"))
        if not isinstance(got, dict) or got.get("key") != key:
            return None
        out = got["out"]
        return {
            **out,
            "nodes": {**out["nodes"], "added": _recent(got["added"])},
            "stats": {**out["stats"], "relayout": False},
        }
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        return None


def _write_blob(vault, key: str, out: dict, added: dict) -> None:
    try:
        vault.write_text(
            vault.root / BLOB,
            json.dumps({"key": key, "added": added, "out": out}, separators=(",", ":")),
        )
    except (VaultError, OSError) as e:  # a view cache: the next cold start builds the brain
        log.warning("brain blob not saved: %s", e)


def _memo_text(data) -> str:
    return json.dumps(data, separators=(",", ":"))


def _knn_json(knn: tuple) -> list:
    k, keys, dig, idx, sim = knn
    return [k, keys, _b64(dig, "u1"), _b64(idx, "<u4"), _b64(sim, "<f4")]


def _knn_load(data: list, keys: list[str] | None = None) -> tuple:
    """`memo["knn"]` from its stored form (the older form has no keys: they are `keys`). Shapes
    and indices are checked: a file is never trusted to be the size it says."""

    def arr(s, dtype, *shape):
        return np.frombuffer(base64.b64decode(s), dtype).reshape(*shape).astype(dtype.lstrip("<"))

    k, *rest = data
    if len(rest) == 4:
        keys = rest[0]
    elif keys is None or len(rest) != 3:
        raise ValueError("nearest-page table without its keys")
    dig, idx, sim = rest[-3:]
    if not isinstance(k, int) or not isinstance(keys, list) or k < 0 or len(set(keys)) != len(keys):
        raise ValueError("nearest-page table")
    n = len(keys)
    out = (
        k,
        keys,
        arr(dig, "u1", n, 16),
        arr(idx, "<u4", n, k).astype(np.int64),
        arr(sim, "<f4", n, k),
    )
    if n and k and (out[3].max() >= n or not np.isfinite(out[4]).all()):
        raise ValueError("nearest-page table out of range")
    return out


def _write_memo(vault, key: str, memo: dict) -> None:
    """MEMO for the blob stored under `key`: `memo`'s lobe geometry (its mesh is the blob's),
    each lobe's groups and nearest-page search (its keys and rows' digests), and a digest of all
    that, so a file changed since (a forget's sweep) is not read."""
    regions, centre, anchor, normal, area, _, color, vol = memo["geometry"][1]
    body = {b: [_b64(s, "<f8"), _b64(wt, "<f8")] for b, _, s, wt, _ in regions.values()}
    _put_memo(
        vault,
        key,
        {
            "geometry": [
                memo["geometry"][0],
                body,
                [[r, b, j, _b64(q, "<f8")] for r, (b, j, _, _, q) in regions.items()],
                *(_b64(a, "<f8") for a in (centre, anchor, normal, area)),
                color,
                vol,
            ],
            "groups": [
                [i, d.hex(), None if g is None else _b64(g, "<i8")]
                for (i, d), g in memo["groups"].items()
            ],
            "knn": _knn_json(memo["knn"]),
        },
    )


def _put_memo(vault, key: str, data: dict) -> None:
    text = _memo_text(data)
    try:
        vault.write_text(
            vault.root / MEMO,
            f'{{"key":"{key}","sum":"{hashlib.sha256(text.encode()).hexdigest()}","memo":{text}}}',
        )
    except (VaultError, OSError) as e:  # a view cache: the next first build computes them
        log.warning("brain memo not saved: %s", e)


def _read_memo(root, memo: dict, knn_only: bool = False) -> None:
    """MEMO back into `memo` when it is unchanged since it was written. Its geometry, groups
    and nearest pages only when it was stored with the blob this process read (`memo["blob"]`,
    `memo["out"]`); with `knn_only`, just the nearest-page table, which is a function of the
    vectors alone (every row is checked by its digest when it is used): the first build of a
    process whose stored blob is stale (a page changed while the app was closed)."""

    def arr(s, dtype, *shape):
        return np.frombuffer(base64.b64decode(s), dtype).reshape(*shape).astype(dtype.lstrip("<"))

    try:
        got = json.loads((root / MEMO).read_text(encoding="utf-8"))
        data = got["memo"]
        if got["sum"] != hashlib.sha256(_memo_text(data).encode()).hexdigest():
            return
        same = not knn_only and got["key"] == memo["blob"]
        if same:
            nodes = memo["out"]["nodes"]
            has = np.frombuffer(base64.b64decode(nodes["embedded"]), "u1").astype(bool).tolist()
            keys = [i for i, h in zip(nodes["ids"], has, strict=True) if h]
        elif len(data["knn"]) < 5:
            return  # the older form needs the blob's ids
        else:
            keys = None
        knn = _knn_load(data["knn"], keys)
        if same:
            gkey, body, regs, centre, anchor, normal, area, color, vol = data["geometry"]
            sw = {b: (arr(s, "<f8", -1, 3), arr(w, "<f8", -1)) for b, (s, w) in body.items()}
            regions = {r: (b, j, *sw[b], arr(q, "<f8", -1, 3)) for r, b, j, q in regs}
            geometry = (
                gkey,
                (
                    regions,
                    *(arr(a, "<f8", -1, 3) for a in (centre, anchor, normal)),
                    arr(area, "<f8", -1),
                    memo["out"]["mesh"],
                    color,
                    vol,
                ),
            )
            groups = {
                (i, bytes.fromhex(d)): None if g is None else arr(g, "<i8", -1)
                for i, d, g in data["groups"]
            }
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        if not isinstance(e, FileNotFoundError):
            log.warning("brain memo unreadable, computing it again: %s", e)
        return
    if same:
        memo["geometry"], memo["groups"] = geometry, groups
    memo["knn"] = knn


def _memo_knn(root) -> tuple | None:
    """The nearest-page table MEMO holds (new form only), when the file is intact."""
    try:
        got = json.loads((root / MEMO).read_text(encoding="utf-8"))
        data = got["memo"]
        if (
            got["sum"] == hashlib.sha256(_memo_text(data).encode()).hexdigest()
            and len(data["knn"]) == 5
        ):
            return _knn_load(data["knn"])
    except OSError, ValueError, KeyError, TypeError, AttributeError:
        pass
    return None


def _if_current(vault, key, *writes) -> bool:
    """Run `writes` only while the vector store's stamp is still `key`, checked under the vault
    lock a forget holds while it deletes vectors and sweeps the caches: a build or a pass that
    read the vectors before a forget must not write the forgotten page's id back. A vault that
    refuses writes (made by a newer Keepfold, or its format file unreadable) keeps no view cache:
    the next build draws it again."""
    try:
        with vault.lock():
            if semantic.stamp(vault.root) != key:
                return False
            for w in writes:
                w()
    except VaultError as e:
        log.warning("brain view cache not saved: %s", e)
        return False
    return True


_PART: dict = {}  # vault root -> (stamp, rows, the unfinished full search of the last tick)


def refresh(root, until: float) -> dict:
    """The night pass `brain` (R58 T6): bring MEMO's nearest-page table up to the vectors, so
    the app's next build after a restart patches it instead of searching every page against
    every page (minutes at 50,000 pages). A few changed pages are patched; a table that is
    missing or far behind is searched in full, a block of pages at a time, and a tick that runs
    out of time (`until`, a time.monotonic() deadline) goes on from its finished blocks at the
    next one. Counts only: `pages`, `left` (1: unfinished), `saved` (1: MEMO rewritten)."""
    from keepfold.vault import Vault

    key = semantic.stamp(root)
    if key is None:
        return {"pages": 0, "left": 0, "saved": 0}
    from keepfold import dashboard

    vault = Vault(root)
    shown = dashboard.open_ids(vault, datetime.now(UTC))  # a build's rows: no private, no hidden
    ids, unit = _heads(root, key)
    norm = np.linalg.norm(unit, axis=1)
    ok = np.isfinite(norm) & (norm > 0) & np.array([str(i) in shown for i in ids], bool)
    unit[ok] /= norm[ok, None]
    keys, x = [str(i) for i, g in zip(ids, ok.tolist(), strict=True) if g], unit[ok]
    old = _memo_knn(root)
    memo = {"knn": old} if old is not None else {}
    k = max(N_NEAR, CSLS_K)
    sig = (key, len(keys))
    held = _PART.get(str(root))
    part = held[1] if held and held[0] == sig else {}
    got = _near(memo, keys, x, k, until, part)
    if got is None:
        _PART[str(root)] = (sig, part)
        return {"pages": len(keys), "left": 1, "saved": 0}
    _PART.pop(str(root), None)
    new, wrote = memo["knn"], False
    if new is not old:
        try:
            data = json.loads((root / MEMO).read_text(encoding="utf-8"))
            tag, body = data["key"], data["memo"]
            if data["sum"] != hashlib.sha256(_memo_text(body).encode()).hexdigest():
                raise ValueError("changed")
        except OSError, ValueError, KeyError, TypeError, AttributeError:
            tag, body = "", {}
        wrote = _if_current(
            vault, key, lambda: _put_memo(vault, tag, {**body, "knn": _knn_json(new)})
        )
    return {"pages": len(keys), "left": 0, "saved": int(wrote)}


def _now() -> str:
    """An `added` stamp: UTC to the millisecond, as JavaScript's toISOString writes it."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _recent(added: dict) -> dict:
    """The `added` stamps of the last ADDED_DAYS days, for the blob."""
    cut = (datetime.now(UTC) - timedelta(days=ADDED_DAYS)).strftime("%Y-%m-%dT%H:%M:%S")
    return {i: v for i, v in added.items() if v >= cut}


def _day(s) -> int:
    """A date string's day number; 0 when it has none."""
    try:
        return date.fromisoformat(str(s)[:10]).toordinal()
    except ValueError:
        return 0


BORN0 = date(2000, 1, 1).toordinal() - 1  # `born` counts days from 2000-01-01 as 1; u2 holds it


def _born_days(raw) -> dict[str, int]:
    """The valid stamped `born` days of a layout's `born` map."""
    return (
        {i: v for i, v in raw.items() if type(v) is int and 1 <= v <= 65535}
        if isinstance(raw, dict)
        else {}
    )


def _first_seen(vault, want: set[str]) -> dict[str, int]:
    """The day number of the first event naming each of `want`: its object, or a page a payload
    lists (`note`, `concept`, `problem`, `resource`, `ids`, `pages`, `chats`). One pass."""
    out: dict[str, int] = {}
    for ev in EventLog(vault).iter_events():  # in time order: a page's first sighting is its day
        day = _day(ev.get("day") or ev.get("ts"))
        pay = ev.get("payload") if isinstance(ev.get("payload"), dict) else {}
        names = [
            str(ev.get("object") or "").partition(":")[2],
            *(pay.get(k) for k in ("note", "concept", "problem", "resource")),
        ]
        for k in ("ids", "pages", "chats"):
            names += pay[k] if isinstance(pay.get(k), list) else []
        for n in names:
            if day and isinstance(n, str) and n in want and n not in out:
                out[n] = day
        if len(out) == len(want):
            break
    return out


def _stamp_born(vault, pages: list[dict], had: dict[str, int]) -> dict[str, int]:
    """Each page's `born` day: the one stamped before, else the earliest of its date (a chat's
    start is its date), the first event naming it and its file's day. Never changes once stamped;
    a page that left the vault drops out."""
    born = {p["id"]: had[p["id"]] for p in pages if p["id"] in had}
    new = [p for p in pages if p["id"] not in born]
    seen = _first_seen(vault, {p["id"] for p in new}) if new else {}
    for p in new:
        days = [d for d in (_day(p.get("date")), seen.get(p["id"], 0), _day(p.get("updated"))) if d]
        born[p["id"]] = max(1, min(65535, min(days, default=date.today().toordinal()) - BORN0))
    return born


def _b64(a, dtype: str) -> str:
    return base64.b64encode(np.ascontiguousarray(a, dtype=dtype).tobytes()).decode("ascii")


def _r(v, nd=4) -> list[float]:
    return [round(float(x), nd) for x in v]


@lru_cache(maxsize=1)
def _mesh_b64() -> tuple[str, str, str]:
    vp, vn, tri = _mesh()
    return _b64(vp, "<f4"), _b64(vn, "<f4"), _b64(tri, "<u4")


def _sited(lobes: dict, memo: dict | None = None):
    """What the sites alone decide, whatever the lobes' order: `_regions` over every stored
    lobe id (sorted), each pool's cell of every mesh vertex, which lobes touch, and a dict that
    `_geometry` fills with each lobe's own region and centre. `memo` keeps it while the stored
    lobes stay the same (a lobe's page count reorders the lobes)."""
    key = json.dumps(
        {i: {f: v for f, v in e.items() if f != "slot"} for i, e in lobes.items()}, sort_keys=True
    )  # a slot is a colour: the sites do not depend on it
    hit = memo.get("sited") if memo is not None else None
    if hit is None or hit[0] != key:
        ids = sorted(lobes)
        geo, lab = _regions(lobes, ids)
        vp = _mesh()[0]
        split = any(e["body"] == "cerebellum" for e in lobes.values())
        vcb = np.argmin(_parts(vp), 1) == 4
        cells = {}
        for part in PARTS:
            _, own, s, wt, _, _ = geo[part]
            m = _pool(vcb, part, split)
            if own and m.any():
                cells[part] = (m, _assign(vp[m], s, wt)[0])
        touch = _adjacent(lab, len(ids)) if ids else np.zeros((0, 0), bool)
        hit = (key, {i: k for k, i in enumerate(ids)}, geo, cells, touch, {})
        if memo is not None:
            memo["sited"] = hit
    return hit[1:]


def _geometry(lobes: dict, lid: list[str], kind: list[str], memo: dict | None = None):
    """What the stored lobes alone decide: each sited lobe's region (pool, cell index, the
    pool's sites and weights, interior samples), the lobes' centres, anchors, normals and areas,
    the mesh (each vertex takes the lobe of its region in its pool), the lobe colours and the
    volume a sample stands for."""
    nl = len(lid)
    li = {c: k for k, c in enumerate(lid)}
    ring = np.array([lobes[i]["body"] == "ring" for i in lid], bool)
    at, geo, cells, touch, own_part = _sited(lobes, memo)

    def placed(i):  # a sited lobe's region, centre, anchor, normal and area, whatever the order
        if i not in own_part:
            e = lobes[i]
            q, own, s, wt, cell, gap = geo[e["body"]]
            j = own.index(e.get("host", i))
            m = cell == j
            inner = m & (gap >= GAP)
            q = q[inner if inner.any() else m]
            q = q if len(q) else s[j : j + 1]
            c = np.asarray(q.mean(0), float)
            a = np.asarray(q[np.argmin(((q - c) ** 2).sum(1))], float)
            own_part[i] = (
                (e["body"], j, s, wt, q),
                c,
                a,
                _unit(a),
                0 if "host" in e else (cell == j).sum() / SAMPLES,
            )
        return own_part[i]

    regions = {k: placed(lid[k])[0] for k in range(nl) if not ring[k]}
    centre, anchor, normal, area = (
        np.zeros((nl, 3)),
        np.zeros((nl, 3)),
        np.zeros((nl, 3)),
        np.zeros(nl),
    )
    for k in range(nl):
        if ring[k]:
            centre[k], anchor[k], normal[k] = (0, RING_Y, 0), (0, RING_Y, RING_R), (0, 0, 1)
            continue
        _, centre[k], anchor[k], normal[k], area[k] = placed(lid[k])

    vl = np.full(len(_mesh()[0]), 65535)
    for part, (m, cell) in cells.items():
        vl[m] = np.array([li.get(i, 65535) for i in geo[part][1]])[cell]
    pos, nrm, idx = _mesh_b64()
    mesh = [{"name": "brain", "pos": pos, "nrm": nrm, "idx": idx, "lobe": _b64(vl, "<u2")}]

    # colours: a slot per tinted lobe, far apart where regions touch; the site's direction round
    # the vertical axis is the first-pass preference
    perm = [at[i] for i in lid]  # touching is pairwise: the stored lobes' matrix, in lid order
    adj = touch[np.ix_(perm, perm)] if nl else np.zeros((0, 0), bool)
    for k in range(nl):  # a guest touches its host and the host's neighbours
        h = li.get(lobes[lid[k]].get("host"))
        if h is not None:
            adj[k] |= adj[h]
            adj[:, k] |= adj[:, h]
            adj[k, h] = adj[h, k] = True
            adj[k, k] = False
    tinted = [k for k in range(nl) if not ring[k] and kind[k] in ("topic", "domain", "group")]
    angle, mid = {}, {}
    for k in tinted:
        e = lobes[lid[k]]
        if e["body"] not in mid:
            mid[e["body"]] = geo[e["body"]][0].mean(0)
        site, c = np.array(lobes[e.get("host", lid[k])]["site"]), mid[e["body"]]
        angle[k] = (
            math.degrees(math.atan2(site[2] - c[2], site[0] - c[0])) + (1e-3 if "host" in e else 0)
        ) % 360
    order = sorted(tinted, key=lambda k: (angle[k], k))
    stored = {k: s - 1 for k in tinted if type(s := lobes[lid[k]].get("slot")) is int and 0 < s < 9}
    slot = _slots(adj, order, stored)
    color: list[str] = []
    for k in range(nl):
        if k in slot:
            lobes[lid[k]]["slot"] = slot[k] + 1  # the layout keeps it: a lobe's colour holds
            color.append(DARK[slot[k]])
        else:
            lobes[lid[k]].pop("slot", None)
            color.append(_shade(0.55 if ring[k] else 0.70, 0, 0, color))
    return regions, centre, anchor, normal, area, mesh, color, _samples()[2]


# ---- the blob ------------------------------------------------------------------------------


def build(
    vault,
    pages: list[dict],
    clusters: list[dict],
    relayout: bool = False,
    auto_relayout: bool = True,
    memo: dict | None = None,
) -> dict:
    """The dashboard's `brain` key for build_data's pages and
    lobes; reads and, when it changed, rewrites `.keepfold/brain-layout.json`.
    `auto_relayout=False` (the app's live home) never lays the brain out again by itself,
    however much changed: placed pages keep their place and new ones join their neighbours;
    `relayout` still does. `memo` is a dict the caller keeps between builds: the same inputs
    then give the same blob object, and the vector cache, the parsed layout, the lobe geometry,
    each lobe's groups and the nearest-page search are reused while their inputs stay the same.
    With `memo` the blob is also stored in BLOB under a digest of its inputs (`_blob_key`),
    and a process's first build returns the stored one when the digests match; the memo's
    geometry, groups and nearest-page search go to MEMO with it, and come back for the next
    build of the process that read the blob."""
    root, n, nl = vault.root, len(pages), len(clusters)
    inputs = None
    if memo is not None and not relayout:
        inputs = (
            auto_relayout,
            json.dumps(clusters, sort_keys=True),
            [(p["id"], p["cluster"], p["updated"], p["links"]) for p in pages],
            semantic.stamp(root),
            _stamp(root / LAYOUT),
        )
        if memo.get("inputs") == inputs:
            return memo["out"]
        if "out" not in memo:  # this process's first build: the stored blob, if it is this one
            key = _blob_key(inputs, pages)
            if (got := _read_blob(root, key)) is not None:
                memo["inputs"], memo["out"], memo["blob"] = inputs, got, key
                memo["restore"] = True  # MEMO, read by the next build that needs it
                return got
    if memo is not None and memo.pop("restore", False):
        _read_memo(root, memo)
    elif memo is not None and "knn" not in memo:  # a stale blob's table still serves
        _read_memo(root, memo, knn_only=True)
    ids = [p["id"] for p in pages]
    at = {i: k for k, i in enumerate(ids)}
    lid = [c["id"] for c in clusters]
    li = {c: k for k, c in enumerate(lid)}
    pl = np.array([li[p["cluster"]] for p in pages], dtype=np.int64)
    vec, has, vec_ok = _vectors(root, ids, memo)
    ea = np.array(
        [(a, at[x]) for a, p in enumerate(pages) for x in p["links"] if x in at], dtype=np.int64
    ).reshape(-1, 2)
    links = np.unique(np.sort(ea[ea[:, 0] != ea[:, 1]], axis=1), axis=0).reshape(-1, 2)
    deg = np.bincount(links.ravel(), minlength=n)
    nbrs: list[list[int]] = [[] for _ in range(n)]
    for a, b in links.tolist():
        nbrs[a].append(b)
        nbrs[b].append(a)
    base = [c["id"].removesuffix("-group") if c["kind"] == "group" else None for c in clusters]
    ring = np.array(
        [c["kind"] == "archive" or b in ARCHIVE for c, b in zip(clusters, base, strict=True)], bool
    )
    hr = np.flatnonzero(has)
    hr = hr[np.argsort(pl[hr], kind="stable")]
    # a lobe's sum depends only on its pages' vectors in page order: `memo` keeps it by lobe id
    stamp = vec_ok and memo["vectors"][0] if memo is not None else None
    was, sums = (memo.get("cent", {}) if memo is not None else {}), {}
    cent = np.zeros((nl, vec.shape[1]), np.float32)
    lk, cut = np.unique(pl[hr], return_index=True)
    ends = [*cut.tolist(), len(hr)]
    for j, k in enumerate(lk.tolist()):  # in page order, bit for bit as np.add.at summed
        rows = hr[ends[j] : ends[j + 1]]
        key = (stamp, [ids[r] for r in rows])
        got = was.get(lid[k])
        if got is None or got[0] != key:
            got = (key, np.cumsum(vec[rows], axis=0)[-1])
        sums[lid[k]] = got
        cent[k] = got[1]
    if memo is not None:
        memo["cent"] = sums
    hasc = np.linalg.norm(cent, axis=1) > 0
    cent = _unit(cent) * hasc[:, None]
    aff = _affinity(cent, hasc, links, pl, clusters)

    old_text, st = _read_layout(root, memo)
    # when each page first entered the layout: none for an old layout's pages or a first layout
    had = set(st["pages"]) if st is not None else None
    was_added = st.get("added") if st is not None else None
    if not isinstance(was_added, dict):
        was_added = {}
    was_added = {i: v for i, v in was_added.items() if isinstance(v, str)}
    # `born` outlives a relayout and a parameter change: it is read from the old text too
    try:
        was_born = _born_days((st if st is not None else json.loads(old_text or "{}")).get("born"))
    except ValueError, AttributeError:
        was_born = {}
    # a lobe's colour slot outlives a relayout and a parameter change too, by lobe id
    try:
        was_slot = {
            i: e["slot"]
            for i, e in (st if st is not None else json.loads(old_text or "{}"))
            .get("lobes", {})
            .items()
            if type(e.get("slot")) is int
        }
    except ValueError, AttributeError, TypeError:
        was_slot = {}
    plid = [lid[k] for k in pl.tolist()]  # each page's lobe id
    hasl = has.tolist()
    changed = (
        n
        if st is None
        else sum(
            1
            for k, i in enumerate(ids)
            if (s := st["pages"].get(i)) is None or s[3] != plid[k] or (hasl[k] and not s[4])
        )
    )
    full = relayout or st is None or (auto_relayout and changed > RELAYOUT_SHARE * n)
    if full:
        st = {
            "version": VERSION,
            "params_hash": PARAMS_HASH,
            "pages": {},
            "lobes": _sites(clusters, base, ring, aff),
        }
    else:
        st["pages"] = {
            i: s for k, i in enumerate(ids) if (s := st["pages"].get(i)) and s[3] == plid[k]
        }
    lobes = st["lobes"]
    for k in range(nl):  # a lobe new since the last layout: a guest in its most affine region
        if lid[k] in lobes:
            continue
        owners = [h for h in range(nl) if "site" in lobes.get(lid[h], {})]
        sited = sorted(i for i, e in lobes.items() if "site" in e)
        if ring[k] or not sited:
            lobes[lid[k]] = {"body": "ring"}
        else:
            host = lid[max(owners, key=lambda h: (aff[k, h], -h))] if owners else sited[0]
            lobes[lid[k]] = {"body": lobes[host]["body"], "host": host}
    if full:  # stored for `_slots`, which holds each while it scores SLOT_FLOOR or more
        for i, v in was_slot.items():
            if i in lobes:
                lobes[i]["slot"] = v
    ring_k = ring  # the lobe's kind; where it sits is the stored body
    ring = np.array([lobes[i]["body"] == "ring" for i in lid], bool)
    # groups inside each big lobe, by meaning; a page with no vector joins its most linked
    # embedded neighbour's in the lobe
    grp = np.full(n, -1, np.int64)
    # `memo` keeps each lobe's groups by its id and its rows' vectors: an embedding saved in
    # one lobe redoes only that lobe's seeded runs
    was_g, by_g = (memo.get("groups", {}) if memo is not None else {}), {}
    for k in range(nl):
        rows = np.flatnonzero((pl == k) & has)
        if ring[k] or len(rows) < GROUP_MIN:
            continue
        gk = (lid[k], hashlib.blake2b(vec[rows].tobytes(), digest_size=16).digest())
        got = by_g[gk] = was_g[gk] if gk in was_g else _groups(vec[rows], lid[k])
        if got is None:
            continue
        grp[rows] = got
        for r in np.flatnonzero((pl == k) & ~has).tolist():
            nb = [x for x in nbrs[r] if pl[x] == k and has[x]]
            if nb:
                grp[r] = grp[max(nb, key=lambda x: (deg[x], -x))]
    if memo is not None:
        memo["groups"] = by_g
    kind = [c["kind"] for c in clusters]
    gkey = json.dumps([lobes, lid, kind], sort_keys=True)
    hit = memo.get("geometry") if memo is not None else None
    if hit is None or hit[0] != gkey:
        hit = (None, _geometry(lobes, lid, kind, memo))
        hit = (json.dumps([lobes, lid, kind], sort_keys=True), hit[1])  # now with the slots
        if memo is not None:
            memo["geometry"] = hit
    regions, centre, anchor, normal, area, mesh, color, vol = hit[1]

    # place every page that has no stored position
    pos = np.full((n, 3), np.nan)
    if st["pages"]:
        pos[[at[i] for i in st["pages"]]] = [s[:3] for s in st["pages"].values()]
    fresh = np.isnan(pos[:, 0])
    regs: dict = {}  # each region's lobes: a sited lobe and its guests share one
    for k in range(nl):
        if not ring[k]:
            regs.setdefault(regions[k][:2], []).append(k)

    def jitter(rows, tag, size):
        return (np.array([_u(f"{tag}:{ids[r]}", 3) for r in rows]).reshape(-1, 3) - 0.5) * size

    grids = {}  # each region's sample grid, for a crowd

    def grid(k):
        if k not in grids:
            grids[k] = _grid(regions[k][4], 16)
        return grids[k]

    def settle_rows(ks, pts, rows, cuts, crowds):
        """Into their regions: points outside it, near a border or near the surface snap to its
        nearest interior sample. Region i is lobe `ks[i]`'s, its points `pts[cuts[i]:cuts[i +
        1]]`, pages `rows` of them; `crowds[i]` is whether it is a crowd. Every region gets what
        it would alone (a point's cell, border distance and field come from its row alone)."""
        pts = np.array(pts, float)
        rows = np.asarray(rows)
        sg = np.repeat(np.arange(len(ks)), np.diff(cuts))
        cell, gap = np.empty(len(pts), np.int64), np.empty(len(pts))
        for body in {regions[k][0] for k in ks}:  # a part's regions share its sites
            mine = [i for i, k in enumerate(ks) if regions[k][0] == body]
            sel = np.isin(sg, mine)
            _, _, s, wt, _ = regions[ks[mine[0]]]
            cell[sel], gap[sel] = _assign(pts[sel], s, wt)
        fld = _field_in(pts, cuts)
        j = np.array([regions[k][1] for k in ks])[sg]
        bad = np.flatnonzero((cell != j) | (gap < GAP / 2) | (fld > -MARGIN / 2))
        if len(bad):
            sb = sg[bad]
            at = np.r_[0, np.flatnonzero(sb[1:] != sb[:-1]) + 1, len(bad)]
            to = np.empty((len(bad), 3))
            for a, b in zip(at[:-1].tolist(), at[1:].tolist(), strict=True):
                i = int(sb[a])
                q = regions[ks[i]][4]
                x = pts[bad[a:b]]
                near = _spots(q, grid(ks[i]), x, 1)[:, 0] if crowds[i] else _nearest(q, x)
                to[a:b] = q[near]
            pts[bad] = to + jitter(rows[bad], "snap", 0.6 * GAP)
        pos[rows] = np.round(pts, 5)

    def settle(k, pts, rows, crowd=False):
        settle_rows([k], pts, rows, [0, len(pts)], [crowd])
        return pos[rows]

    def runs(off, idx):  # the sets (by `off`) the rows `idx` fall in, and where each one starts
        if not len(idx):
            return [], np.zeros(1, np.int64)
        sg = np.searchsorted(off, idx, "right") - 1
        cut = np.r_[0, np.flatnonzero(sg[1:] != sg[:-1]) + 1, len(idx)]
        return sg[cut[:-1]].tolist(), cut

    def spacing(k):  # the region's volume over every page in it, a guest's pages included
        ks = regs[regions[k][:2]]
        a = max(area[h] for h in ks) or len(regions[k][4]) / SAMPLES  # a guest of a gone host
        return (max(a * SAMPLES * vol, 1e-6) / max(sum(clusters[h]["count"] for h in ks), 1)) ** (
            1 / 3
        )

    cand = [
        k
        for k in range(nl)
        if not ring[k] and hasc[k] and clusters[k]["kind"] in ("topic", "domain")
    ] or [k for k in range(nl) if not ring[k] and hasc[k]]

    beaconed: dict = {}  # (a ring page's beacons are asked for twice)

    def beacons(r):
        if not has[r] or not cand:
            return []
        if r not in beaconed:
            sims = cent[cand] @ vec[r]
            beaconed[r] = [
                cand[t] for t in sorted(range(len(cand)), key=lambda t: (-sims[t], t))[:N_BEACONS]
            ]
        return beaconed[r]

    fresh_lobes = []  # (a lobe's own pages are placed by its own turn below, and no other's)
    for k in range(nl):
        emb = [r for r in np.flatnonzero((pl == k) & np.isnan(pos[:, 0])).tolist() if has[r]]
        if (
            not ring[k]
            and emb
            and "host" not in lobes[lid[k]]
            and not ((pl == k) & has & ~np.isnan(pos[:, 0])).any()
        ):
            fresh_lobes.append((k, emb))
    maps = dict(
        zip(
            (k for k, _ in fresh_lobes),  # the maps of every fresh lobe, in one array
            _embed_many([vec[emb] for _, emb in fresh_lobes], [lid[k] for k, _ in fresh_lobes]),
            strict=True,
        )
    )

    later = []
    for k in range(nl):
        rows = np.flatnonzero((pl == k) & np.isnan(pos[:, 0])).tolist()
        if not rows:
            continue
        if ring[k]:
            pts = []
            for r in rows:
                u = _u(f"ring:{ids[r]}", 4)
                bl = beacons(r)
                if bl:
                    wgt = np.exp(20 * (cent[bl] @ vec[r] - 1))
                    a = math.atan2(float(wgt @ anchor[bl, 0]), float(wgt @ anchor[bl, 2]))
                else:
                    a = 2 * math.pi * u[3]
                a += (u[0] - 0.5) * 0.3
                rho, phi = RING_W * math.sqrt(u[1]), 2 * math.pi * u[2]  # in the band's section
                rr, y = RING_R + rho * math.cos(phi), RING_Y + rho * math.sin(phi)
                pts.append((rr * math.sin(a), y, rr * math.cos(a)))
            pos[rows] = np.round(_lower(np.array(pts)), 5)  # clear of the cerebellum
            continue
        emb = [r for r in rows if has[r]]
        later += [r for r in rows if not has[r]]
        own_placed = ((pl == k) & has & ~np.isnan(pos[:, 0])).any()
        if emb and "host" not in lobes[lid[k]] and not own_placed:
            q = regions[k][4]  # a fresh region: the lobe's map, filling it
            settle(k, _fill(_fit(maps[k], q), q, lid[k]), emb)
            continue
        if not emb:
            continue
        host = li.get(lobes[lid[k]].get("host"), k)
        # next to its 3 nearest placed neighbours by vector, inside its lobe (its host's at first)
        pool = np.flatnonzero((pl == k) & has & ~np.isnan(pos[:, 0]))
        if not len(pool):
            pool = np.flatnonzero((pl == host) & has & ~np.isnan(pos[:, 0]))
        if not len(pool):
            later += emb
            continue
        best, sims = _top(vec[emb], vec[pool], 3)
        wgt = np.exp(50 * (sims - sims[:, :1]))  # the closest in meaning weighs most
        pt = (wgt[..., None] * pos[pool[best]]).sum(1) / wgt.sum(1, keepdims=True)
        settle(k, pt + jitter(emb, "new", 0.3 * spacing(k)), emb)
    crowd = set()  # the lobes of a region with a crowd: its pages are settled together below
    if len(later) >= CROWD_MIN:
        for ks in regs.values():
            if np.isin(pl[later], ks).sum() >= CROWD_MIN:
                crowd.update(ks)
    for r in sorted(later, key=lambda r: (-deg[r], ids[r])):  # by links, else a seeded spot
        k = pl[r]
        placed = [x for x in nbrs[r] if not np.isnan(pos[x, 0])]
        if placed:
            pt = pos[placed].mean(0) + jitter([r], "link", 0.5 * spacing(k))[0]
        else:
            q = regions[k][4]
            pt = q[int(_u(f"seed:{ids[r]}", 1)[0] * len(q))] + jitter([r], "seed", 0.5 * GAP)[0]
        if k in crowd:  # (a place to sort by: `_level` and the settle below take it from here)
            pos[r] = np.round(pt, 5)
        else:
            settle(k, pt[None], [r])
    if len(later) >= CROWD_MIN:
        rows = np.array(sorted(later))
        for ks in regs.values():
            rr = rows[np.isin(pl[rows], ks)]
            if len(rr) >= CROWD_MIN:
                q = regions[ks[0]][4]
                settle(
                    ks[0], _level(pos[rr], q) + jitter(rr, "level", 0.5 * spacing(ks[0])), rr, True
                )

    wide = n >= 65535
    none = 0xFFFFFFFF if wide else 65535
    near = np.full((n, N_NEAR), none, np.int64)
    emb = np.flatnonzero(has)
    nb, ns = _near(memo, [ids[r] for r in emb], vec[emb], max(N_NEAR, CSLS_K))
    near[emb, : min(N_NEAR, nb.shape[1])] = emb[nb[:, :N_NEAR]]
    r10 = np.zeros(n, np.float32)  # each page's mean cosine to its CSLS_K nearest
    if ns.shape[1]:
        r10[emb] = ns[:, :CSLS_K].mean(1)

    # fibres: every link; similar pairs, each among the other's N_SIMILAR best by CSLS of its
    # N_NEAR nearest, not a link, the top 1 - SIMILAR_Q of them by CSLS; bridges
    # between lobes; then at most MAX_AUTO similar fibres and bridges a page, the strongest
    sh = nb[:, :N_NEAR]
    sc = 2 * ns[:, :N_NEAR] - r10[emb][:, None] - r10[emb[sh]]
    top = np.take_along_axis(sh, np.argsort(-sc, axis=1, kind="stable")[:, :N_SIMILAR], 1)
    ra, rb = np.repeat(np.arange(len(emb)), top.shape[1]), top.ravel()
    m = (ra < rb) & (top[rb] == ra[:, None]).any(1) if len(ra) else np.zeros(0, bool)
    sa, sb = emb[ra[m]], emb[rb[m]]
    keep = ~np.isin(sa * max(n, 1) + sb, links[:, 0] * max(n, 1) + links[:, 1])
    sa, sb = sa[keep], sb[keep]
    ss = 2 * (vec[sa] * vec[sb]).sum(1) - r10[sa] - r10[sb]
    if len(ss):
        keep = ss >= np.quantile(ss, SIMILAR_Q)
        sa, sb, ss = sa[keep], sb[keep], ss[keep]
    rows = emb[~ring[pl[emb]]]
    rows = rows[np.argsort(pl[rows], kind="stable")]
    # a full matmul: `memo` keeps the bridges while the vectors, their lobes and the links stay
    key = (stamp, [ids[r] for r in rows], pl[rows].tobytes(), links.tobytes(), r10.tobytes())
    hit = memo.get("bridges") if memo is not None else None
    if not stamp or hit is None or hit[0] != key:
        hit = (
            key,
            _bridges(
                vec,
                rows,
                pl,
                links,
                n,
                r10,
                memo,
                [ids[r] for r in rows],
                np.array([lid[k] for k in pl[rows]]),
            ),
        )
        if memo is not None:
            memo["bridges"] = hit
    ba, bb, bs = hit[1]
    ca, cb = np.concatenate([ba, sa]), np.concatenate([bb, sb])
    cs, ck = np.concatenate([bs, ss]), np.r_[np.full(len(ba), 2), np.ones(len(sa))]
    _, first = np.unique(np.minimum(ca, cb) * max(n, 1) + np.maximum(ca, cb), return_index=True)
    cnt, pick = np.zeros(n, np.int64), []  # a pair both kinds chose stays a bridge
    for t in sorted(first.tolist(), key=lambda t: (-cs[t], t)):
        if cnt[ca[t]] < MAX_AUTO and cnt[cb[t]] < MAX_AUTO:
            cnt[ca[t]] += 1
            cnt[cb[t]] += 1
            pick.append(t)
    ca, cb, ck = ca[pick].astype(np.int64), cb[pick].astype(np.int64), ck[pick].astype(np.int64)
    sa, sb = ca[ck == 1], cb[ck == 1]

    # node weight for the renderer's size: links, similar-meaning fibres, recency of `updated`
    sdeg = np.bincount(np.concatenate([sa, sb]).astype(np.int64), minlength=n)
    day = np.array([_day(p.get("updated")) for p in pages], float)
    recent = np.exp((day - day.max()) / RECENT) if n else day
    weight = (
        0.6 * np.log1p(deg) / max(math.log1p(deg.max(initial=0)), 1e-9)
        + 0.25 * np.log1p(sdeg) / max(math.log1p(sdeg.max(initial=0)), 1e-9)
        + 0.15 * recent
    )

    # room: a full layout relaxes every page RELAX x spacing apart; later new pages keep ROOM x
    # spacing apart; once per stored layout, its stacked pages move
    repair, moved, todo = st.get("room") != 1, set(), []
    for ks in regs.values():
        rr = np.flatnonzero(np.isin(pl, ks))
        if not len(rr):
            continue
        s, mv = spacing(ks[0]), fresh[rr].copy()
        if repair and (~mv).any():  # stored pages too close to another stored page
            o = np.flatnonzero(~mv)
            mv[o[_pairs(pos[rr[o]], REPAIR * s, np.arange(len(o)))[0]]] = True
            moved.update(rr[mv & ~fresh[rr]].tolist())
        g = np.where(grp[rr] >= 0, pl[rr] * GROUP_MAX + grp[rr], -1)
        if mv.any():
            todo.append((ks[0], rr, np.flatnonzero(mv), s, g if full and (g >= 0).any() else None))
    if todo:  # every region in one array
        all_rr = np.concatenate([rr for _, rr, *_ in todo])
        at = np.r_[0, np.cumsum([len(rr) for _, rr, *_ in todo])]

        def keep_room(pts, idx):
            us, cut = runs(at, idx)
            settle_rows(
                [todo[i][0] for i in us],
                pts,
                all_rr[idx],
                cut,
                [len(todo[i][1]) >= CROWD_MIN for i in us],
            )
            return pos[all_rr[idx]]

        grouped = [g is not None for *_, g in todo]
        moves = np.concatenate([o + t[2] for o, t in zip(at, todo, strict=False)])
        _room_many(
            pos[all_rr],
            at,
            moves,
            (RELAX if full else ROOM) * np.array([t[3] for t in todo]),
            [ids[r] for r in all_rr],
            keep_room,
            RELAX_ROUNDS if full else ROOM_ROUNDS,
            np.concatenate(
                [g if g is not None else np.full(len(rr), -1) for _, rr, _, _, g in todo]
            )
            if any(grouped)
            else None,
            np.array(grouped),
            GROUP_GAP,
        )

    def ring_keep(pts, idx, rr):  # back into the ring's band, clear of the cerebellum
        pts = np.array(pts, float)
        rho = np.maximum(np.hypot(pts[:, 0], pts[:, 2]), 1e-9)
        sec = np.c_[rho - RING_R, pts[:, 1] - RING_Y]
        sec *= np.minimum(1, RING_W / np.maximum(np.linalg.norm(sec, axis=1), 1e-12))[:, None]
        pts[:, 0] *= (RING_R + sec[:, 0]) / rho
        pts[:, 2] *= (RING_R + sec[:, 0]) / rho
        pts[:, 1] = RING_Y + sec[:, 1]
        pos[rr[idx]] = np.round(_lower(pts), 5)
        return pos[rr[idx]]

    def snap_back(k, pts, idx, rr):  # a page `settle_rows` snapped takes the clearest spot near
        crowd = len(rr) >= CROWD_MIN
        out = pos[rr[idx]]  # (a snap lands on the same spot: no way out)
        q = regions[k][4]
        snapped = np.flatnonzero(_len3(*(out - pts).T) > 2e-5).tolist()
        if not snapped:
            return
        if crowd:  # a crowd: the snapped pages together, not one after another
            pos[rr[idx[snapped]]] = np.round(
                _clearest(q, grid(k), pos[rr], idx[snapped], pts[snapped]), 5
            )
            return
        # a column a coordinate: an N x 3 sum over the short axis is several times slower
        cur, reach = pos[rr], 4 * spacing(k)  # `cur` follows `pos`: each snap moves one page
        cc = np.ascontiguousarray(cur.T)
        # the APART_SPOTS nearest samples of every snapped page at once (a lower index on a
        # tie), from the grid of the samples: they do not depend on the pages moved below
        nn = _spots(q, grid(k), pts[snapped]) if len(q) > APART_SPOTS else None
        for s, t in enumerate(snapped):
            # (with fewer samples than spots: all of them, nearest first)
            c = (
                q[nn[s]]
                if nn is not None
                else q[np.argsort(((q - pts[t]) ** 2).sum(1), kind="stable")]
            )
            # each one's distance to the nearest other page, from the pages in a box round the
            # spots: exact where under 0.99 x `reach`, and more than that where not (when two
            # are, the pages are all measured)
            lo, hi = c.min(0) - reach, c.max(0) + reach
            box = (
                (cc[0] >= lo[0])
                & (cc[0] <= hi[0])
                & (cc[1] >= lo[1])
                & (cc[1] <= hi[1])
                & (cc[2] >= lo[2])
                & (cc[2] <= hi[2])
            )
            box[idx[t]] = False
            clear = _near2(c, cc[:, box]).min(1, initial=np.inf)
            far = clear > (0.99 * reach) ** 2
            if far.sum() > 1:
                clear = _near2(c, cc)
                clear[:, idx[t]] = np.inf
                clear = clear.min(1)
            elif far.any():
                clear = far.astype(float)
            cur[idx[t]] = cc[:, idx[t]] = pos[rr[idx[t]]] = np.round(c[int(np.argmax(clear))], 5)

    # apart: no two drawn discs overlap at rest, a hub's included; in each region, and on the ring;
    # a new page moves off a placed one, and placed pages move only off each other (a page's
    # importance, so its size, changed)
    rad = _radii(weight, deg, pl)
    # a stored layout the last overlap pass saw with these pages at these sizes, and no new page
    # and none `room` moved: it stays as that pass left it (at 50k pages a pass of 60 rounds can
    # leave a few discs touching, and a rebuild would start the 60 again)
    seen = hashlib.sha256("\n".join(ids).encode() + rad.astype(np.float32).tobytes()).hexdigest()
    settled = not (full or fresh.any() or moved) and st.get("apart") == seen[:16]
    if not settled:
        sets = [
            (ks, rr)
            for ks in regs.values()
            for rr in [np.flatnonzero(np.isin(pl, ks))]
            if len(rr) >= 2
        ]
        if sets:  # all the regions in one array: no page ever meets another region's
            rows = np.concatenate([rr for _, rr in sets])
            off = np.r_[0, np.cumsum([len(rr) for _, rr in sets])]
            lobe = [ks[0] for ks, _ in sets]
            was_at = pos[rows].copy()

            def keep_regions(pts, idx):
                us, cut = runs(off, idx)
                settle_rows(
                    [lobe[i] for i in us],
                    pts,
                    rows[idx],
                    cut,
                    [len(sets[i][1]) >= CROWD_MIN for i in us],
                )
                for a, b, i in zip(cut[:-1].tolist(), cut[1:].tolist(), us, strict=True):
                    snap_back(lobe[i], pts[a:b], idx[a:b] - off[i], sets[i][1])
                return pos[rows[idx]]

            # and no new page nearer than ROOM x spacing to another, as `_room` left it
            _apart_many(
                pos[rows],
                off,
                rad[rows],
                [ids[r] for r in rows],
                keep_regions,
                ~fresh[rows],
                ROOM * np.array([spacing(k) for k in lobe]),
            )
            moved.update(rows[(pos[rows] != was_at).any(1) & ~fresh[rows]].tolist())
        rr = np.flatnonzero(ring[pl])
        if len(rr) >= 2:
            was_at = pos[rr].copy()
            _apart(
                pos[rr],
                rad[rr],
                [ids[r] for r in rr],
                lambda pts, i, rr=rr: ring_keep(pts, i, rr),
                ~fresh[rr],
            )
            moved.update(rr[(pos[rr] != was_at).any(1) & ~fresh[rr]].tolist())
        # then every two pages as drawn, each lobe TIGHT of the way to its centre: a page at
        # pos + TIGHT / (1 - TIGHT) x its lobe's centre is where it is drawn, over 1 - TIGHT
        reg_of, regl = np.full(n, -1), list(regs.values())
        for j, ks in enumerate(regl):
            reg_of[np.isin(pl, ks)] = j
        cer = np.flatnonzero(reg_of >= 0)
        shift = TIGHT / (1 - TIGHT) * np.round(centre[pl[cer]], 4)

        in_reg: dict = {}  # a region's pages, once

        def keep_all(pts, idx):
            rows = cer[idx]
            pts = pts - shift[idx]
            reg = reg_of[rows]
            by = np.argsort(reg, kind="stable")  # the regions one after another, each in order
            js, cut = np.unique(reg[by], return_index=True)
            js = js.tolist()
            for j in js:
                if j not in in_reg:
                    in_reg[j] = np.flatnonzero(reg_of == j)
            settle_rows(
                [regl[j][0] for j in js],
                pts[by],
                rows[by],
                np.r_[cut, len(rows)],
                [len(in_reg[j]) >= CROWD_MIN for j in js],
            )
            for j in js:
                m = reg == j
                snap_back(regl[j][0], pts[m], np.searchsorted(in_reg[j], rows[m]), in_reg[j])
            return pos[rows] + shift[idx]

        if len(cer) > 1:
            was_at = pos[cer].copy()
            _apart(pos[cer] + shift, rad[cer], [ids[r] for r in cer], keep_all, ~fresh[cer])
            moved.update(cer[(pos[cer] != was_at).any(1) & ~fresh[cer]].tolist())
    st["room"], st["apart"] = 1, seen[:16]

    for k, i in enumerate(ids):
        s = st["pages"].get(i)
        if s is None or k in moved:
            st["pages"][i] = [
                *(float(x) for x in pos[k]),
                lid[pl[k]],
                int(has[k]) if s is None else s[4],
            ]
    now = _now() if had is not None and any(i not in had for i in ids) else None
    st["added"] = {
        i: v
        for i in ids
        if (v := was_added.get(i) or (now if had is not None and i not in had else None))
    }
    born = st["born"] = _stamp_born(vault, pages, was_born)
    text = json.dumps(st, sort_keys=True, separators=(",", ":"))
    if text != old_text:
        try:
            vault.write_text(root / LAYOUT, text)
            if memo is not None:  # what was just written is what the next build reads
                memo["layout"] = (_stamp(root / LAYOUT), text, st)
        except (VaultError, OSError) as e:  # a view cache: the next build lays it out again
            log.warning("brain layout not saved: %s", e)

    # depth inside the surface as placed; 0 on the ring
    dep = np.zeros(n)
    keepfold = ~ring[pl] if n else np.zeros(0, bool)
    if keepfold.any():
        dep[keepfold] = np.maximum(-_field(pos[keepfold]), 0)

    fa = np.concatenate([links[:, 0], ca]).astype(np.int64)
    fb = np.concatenate([links[:, 1], cb]).astype(np.int64)
    home = np.where(ring[pl][:, None], pos, centre[pl]) if n else pos  # ring ends: no pull
    mid = (pos[fa] + pos[fb]) / 2
    seed = np.array([_u(f"fibre:{i}", 6) for i in ids]).reshape(-1, 6)  # a pair's: both ends'
    ctrl = (
        mid
        + PULL * ((home[fa] + home[fb]) / 2 - mid)
        + ((seed[fa, :3] + seed[fb, 3:]) % 1 - 0.5) * 2 * JITTER
    )
    fibres = {
        "a": _b64(fa, "<u4"),
        "b": _b64(fb, "<u4"),
        "c": _b64(ctrl, "<f4"),
        "k": _b64([0] * len(links) + ck.tolist(), "u1"),
    }

    # groups: each page's within its lobe (255: none), and each group's lobe, label, centre, count
    groups, docs = [], []
    for k in range(nl):
        for t in range(int(grp[pl == k].max(initial=-1)) + 1):
            m = (pl == k) & (grp == t)
            groups.append({"lobe": lid[k], "centre": _r(pos[m].mean(0)), "count": int(m.sum())})
            docs.append([pages[r]["title"] or "" for r in np.flatnonzero(m).tolist()])
    for g, label in zip(groups, _labels(docs), strict=True):
        g["label"] = label

    cross: dict = {}
    for la, lb in np.sort(pl[links], axis=1).tolist():
        if la != lb and not ring[la] and not ring[lb]:
            cross[la, lb] = cross.get((la, lb), 0) + 1
    tracts = []
    for (a, b), cnt in sorted(cross.items(), key=lambda t: (-t[1], t[0]))[:N_TRACTS]:
        if cnt < 2:
            break
        p1, p2 = (anchor[a] + (anchor[b] - anchor[a]) * t for t in (1 / 3, 2 / 3))
        tracts.append(
            {
                "a": a,
                "b": b,
                "n": cnt,
                "p": [_r(anchor[a]), _r(0.55 * p1), _r(0.55 * p2), _r(anchor[b])],
            }
        )  # 45 % toward the centre

    out = {
        "version": VERSION,
        "legend": LEGEND,
        "nodes": {
            "ids": ids,
            "xyz": _b64(pos, "<f4"),
            "lobe": _b64(pl, "<u2"),
            "depth": _b64(dep, "<f4"),
            "embedded": _b64(has, "u1"),
            "weight": _b64(np.clip(weight, 0, 1), "<f4"),
            "added": _recent(st["added"]),
            "born": _b64([born[i] for i in ids], "<u2"),
            "group": _b64(np.where(grp >= 0, grp, 255), "u1"),
        },
        "groups": groups,
        "lobes": [
            {
                "id": c["id"],
                "title": c["title"],
                "kind": c["kind"],
                "count": c["count"],
                "anchor": _r(anchor[k]),
                "normal": _r(normal[k]),
                "centre": _r(centre[k]),
                "color": color[k],
                "slot": lobes[lid[k]].get("slot", 0),
                "archive": bool(ring_k[k]),
                "area": round(float(area[k]), 4),
            }
            for k, c in enumerate(clusters)
        ],
        "mesh": mesh,
        "fibres": fibres,
        "tracts": tracts,
        "near": {"ids": _b64(near, "<u4" if wide else "<u2")},
        "beacons": {str(r): bl for r in np.flatnonzero(ring[pl]).tolist() if (bl := beacons(r))},
        "stats": {
            "embedded": int(has.sum()),
            "unembedded": int(n - has.sum()),
            "relayout": bool(full),
            "vectors": vec_ok,
        },
    }
    if inputs is not None:  # the layout as it is now on disk: this build may have written it
        memo["inputs"], memo["out"] = (*inputs[:4], _stamp(root / LAYOUT)), out
        key = _blob_key(memo["inputs"], pages)
        if memo.get("blob") != key and _if_current(
            vault,
            inputs[3],
            lambda: _write_blob(vault, key, out, st["added"]),
            lambda: _write_memo(vault, key, memo),
        ):
            memo["blob"] = key
    return out


# ---- the brain stem: the owner's websites (the app's live home only) ----------------------

STEM_COL, STEM_R = ((0.0, -0.92, -0.36), (0.0, -1.66, -0.36)), 0.05  # the sites' column below
# the shell (top: first seen, bottom: newest) and their farthest distance from its axis
STEM_TUBE = ((0.0, -0.70, -0.36), (0.0, -1.74, -0.36), 0.085, 0.06)  # the faint tube drawn
# round them: from inside the stem capsule down past the column's end; top and bottom radii
STEM_LINKS, HUB_SITES = 3, 10  # fibres per site at most; sites tied to one topic hub page at most
_CATS = (*lists.SITE_CATEGORIES, *lists.CATEGORIES)


@lru_cache(maxsize=64)
def site_color(category: str | None) -> str:
    """A site category's colour: a golden-angle hue by its place in the category lists, so
    neighbouring categories differ; "other" and unknown ones are grey."""
    if category not in _CATS or category == "other":
        return _hex(0.70, 0, 0)
    return _hex(0.74, 0.15, (_CATS.index(category) * 137.508 + 20) % 360)


def stem_order(rows: list[dict], placed: dict) -> None:
    """Give each site of `rows` ({site, first}) missing from `placed` its share (0-1) of the
    stem's axis, ordered by first seen: with nothing placed, its rank among `rows`; after
    that, interpolated between the placed sites by its first visit, so nothing placed moves
    (a site newer than all sits at the newest end). `placed`: {site: (first, share)}."""
    new = [r for r in rows if r["site"] not in placed]
    if not new:
        return
    if not placed:
        order = sorted(new, key=lambda r: (r["first"] or 0, r["site"]))
        placed.update(
            {r["site"]: (r["first"] or 0, (k + 0.5) / len(order)) for k, r in enumerate(order)}
        )
        return
    have = sorted(placed.values())
    xs, ts = np.array([f for f, _ in have], float), np.array([t for _, t in have])
    for r in new:
        placed[r["site"]] = (r["first"] or 0, float(np.interp(r["first"] or 0, xs, ts)))


def stem_xyz(sites: list[str], share: list[float]) -> np.ndarray:
    """Each site's point in the stem's column (STEM_COL) below the shell: down the axis by
    its share, round it at a seeded angle and radius (even over the cross-section)."""
    a, b = np.array(STEM_COL[0]), np.array(STEM_COL[1])
    ax = _unit(b - a)
    e1 = _unit(np.cross(ax, (1.0, 0.0, 0.0)))
    e2 = np.cross(ax, e1)
    u = np.array([_u(f"stem:{s}", 3) for s in sites]).reshape(-1, 3)
    s = np.clip(np.asarray(share, float) + (u[:, 2] - 0.5) * 0.01, 0, 1)
    axis = a + s[:, None] * (b - a)
    ang, rad = 2 * np.pi * u[:, 1], STEM_R * np.sqrt(u[:, 0])
    return axis + rad[:, None] * (np.cos(ang)[:, None] * e1 + np.sin(ang)[:, None] * e2)


@lru_cache(maxsize=1)
def stem_tube() -> dict:
    """The mesh body (`build`'s mesh format, named "stem", no lobe) of the tube round the
    stem's column: a tapered cylinder (STEM_TUBE) with a rounded bottom and an open top
    inside the stem capsule."""
    a, b, r0, r1 = np.array(STEM_TUBE[0]), np.array(STEM_TUBE[1]), *STEM_TUBE[2:]
    around, length = 24, float(np.linalg.norm(b - a))
    prof = [(t * length, r0 + (r1 - r0) * t) for t in np.linspace(0, 1, 14)]  # (depth, radius)
    prof += [(length + r1 * math.sin(q), r1 * math.cos(q)) for q in np.linspace(0.3, 1.35, 5)]
    ax = _unit(b - a)
    e1 = _unit(np.cross(ax, (1.0, 0.0, 0.0)))
    e2 = np.cross(ax, e1)
    ang = 2 * np.pi * np.arange(around) / around
    rim = np.cos(ang)[:, None] * e1 + np.sin(ang)[:, None] * e2  # unit, round the axis
    pos, nrm = [], []
    for k, (d, r) in enumerate(prof):
        d0, ra = prof[max(k - 1, 0)]
        d1, rb = prof[min(k + 1, len(prof) - 1)]
        tn = np.array([d1 - d0, ra - rb])  # the profile's outward normal: (out, along)
        tn /= np.linalg.norm(tn)
        pos.append(a + ax * d + rim * r)
        nrm.append(rim * tn[0] + ax * tn[1])
    pos.append((a + ax * (length + r1))[None])
    nrm.append(ax[None])
    idx = []
    for k in range(len(prof) - 1):
        for j in range(around):
            p, q = k * around + j, k * around + (j + 1) % around
            idx += [p, q + around, q, p, p + around, q + around]
    pole, base = len(prof) * around, (len(prof) - 1) * around
    for j in range(around):
        idx += [base + j, pole, base + (j + 1) % around]
    vp = np.concatenate(pos)
    return {
        "name": "stem",
        "pos": _b64(vp, "<f4"),
        "nrm": _b64(np.concatenate(nrm), "<f4"),
        "idx": _b64(np.array(idx), "<u4"),
        "lobe": _b64(np.full(len(vp), 65535), "<u2"),
    }


def _stem_links(sites: list[dict], hub_at: dict[str, int], first: int) -> list[tuple[int, int]]:
    """The stem's fibres as node pairs (sites are `first` + their index): first each site up
    to its biggest topic hub's page (a hub takes its HUB_SITES most visited sites), then
    between similar sites: the related ones the store keeps, then the neighbours in
    first-seen order that share its biggest hub, then its category. Most visited sites
    choose first; no site gets more than STEM_LINKS."""
    n = len(sites)
    deg, pairs, out, per_hub = [0] * n, set(), [], {}
    order = sorted(range(n), key=lambda k: (-sites[k]["visits"], sites[k]["site"]))
    for k in order:
        hub = next((h for h, _ in sites[k]["hubs"] if h in hub_at), None)
        if hub is not None and per_hub.get(hub, 0) < HUB_SITES:
            per_hub[hub] = per_hub.get(hub, 0) + 1
            deg[k] += 1
            out.append((first + k, hub_at[hub]))
    at = {r["site"]: k for k, r in enumerate(sites)}
    cand: list[list[int]] = [[at[s] for s in r["related"] if s in at] for r in sites]
    for key in (lambda r: r["hubs"][0][0] if r["hubs"] else None, lambda r: r["category"]):
        groups: dict = {}
        for k, r in enumerate(sites):  # node order is first-seen order
            if (g := key(r)) is not None:
                groups.setdefault(g, []).append(k)
        for ks in groups.values():
            for t, k in enumerate(ks):
                cand[k] += ks[max(t - 1, 0) : t] + ks[t + 1 : t + 2]
    for k in order:
        for j in cand[k]:
            if deg[k] >= STEM_LINKS:
                break
            p = (min(j, k), max(j, k))
            if j == k or deg[j] >= STEM_LINKS or p in pairs:
                continue
            pairs.add(p)
            deg[k] += 1
            deg[j] += 1
            out.append((first + p[0], first + p[1]))
    return out


def with_stem(brain: dict, sites: list[dict], placed: dict, total: int) -> dict:
    """`brain` (a `build` blob) with the websites as a stem below the lobes: one node per site
    (`site:<site>`) after the pages, outside every lobe (lobe 65535), weighted by visits; their
    fibres (`_stem_links`, as similar-meaning fibres); and `stem` {first, total, shown, sites:
    [[site, category, visits, first day, last day, private]], colors: {category: hex}}.
    The mesh gains the faint tube round them (`stem_tube`).
    `sites`: site_rows records in node order, each with `first_day`, `last_day` and
    `private`; `placed` holds their axis shares (`stem_order`). The blob's other parts are
    shared, not copied."""
    nd = brain["nodes"]
    n0, m = len(nd["ids"]), len(sites)
    n = n0 + m

    def col(k, t, w=1):
        return np.frombuffer(base64.b64decode(nd[k]), t).reshape(-1, w)

    xyz = stem_xyz([r["site"] for r in sites], [placed[r["site"]][1] for r in sites])
    visits = np.maximum(np.array([r["visits"] or 0 for r in sites], float), 0)
    weight = np.log1p(visits) / max(math.log1p(visits.max(initial=0)), 1e-9)
    nodes = {
        "ids": [*nd["ids"], *(f"site:{r['site']}" for r in sites)],
        "xyz": _b64(np.concatenate([col("xyz", "<f4", 3), xyz]), "<f4"),
        "lobe": _b64(np.concatenate([col("lobe", "<u2")[:, 0], np.full(m, 65535)]), "<u2"),
        "depth": _b64(
            np.concatenate([col("depth", "<f4")[:, 0], np.maximum(-_field(xyz), 0) if m else []]),
            "<f4",
        ),
        "embedded": _b64(np.concatenate([col("embedded", "u1")[:, 0], np.zeros(m)]), "u1"),
        "weight": _b64(np.concatenate([col("weight", "<f4")[:, 0], weight]), "<f4"),
        "added": nd.get("added", {}),  # pages only: a site is never a growth
        "born": nd.get("born", ""),  # likewise: shorter than ids, a site has no birth day
        "group": nd.get("group", ""),
    }  # and no group
    old_none, none = (0xFFFFFFFF if n0 >= 65535 else 65535), (0xFFFFFFFF if n >= 65535 else 65535)
    near = (
        np.frombuffer(base64.b64decode(brain["near"]["ids"]), "<u4" if n0 >= 65535 else "<u2")
        .astype(np.int64)
        .reshape(-1, N_NEAR)
    )
    near = np.where(near == old_none, none, near)
    near = np.concatenate([near, np.full((m, N_NEAR), none, np.int64)])
    fb = brain["fibres"]
    links = np.array(
        _stem_links(sites, {i: k for k, i in enumerate(nd["ids"])}, n0), np.int64
    ).reshape(-1, 2)
    allp = np.concatenate([col("xyz", "<f4", 3), xyz])
    fibres = {
        "a": _b64(
            np.concatenate([np.frombuffer(base64.b64decode(fb["a"]), "<u4"), links[:, 0]]), "<u4"
        ),
        "b": _b64(
            np.concatenate([np.frombuffer(base64.b64decode(fb["b"]), "<u4"), links[:, 1]]), "<u4"
        ),
        "c": _b64(
            np.concatenate(
                [
                    np.frombuffer(base64.b64decode(fb["c"]), "<f4"),
                    ((allp[links[:, 0]] + allp[links[:, 1]]) / 2).ravel(),
                ]
            ),
            "<f4",
        ),
        "k": _b64(
            np.concatenate([np.frombuffer(base64.b64decode(fb["k"]), "u1"), np.ones(len(links))]),
            "u1",
        ),
    }
    return {
        **brain,
        "nodes": nodes,
        "near": {"ids": _b64(near, "<u4" if n >= 65535 else "<u2")},
        "fibres": fibres,
        "mesh": [*brain["mesh"], stem_tube()],
        "stem": {
            "first": n0,
            "total": total,
            "shown": m,
            "sites": [
                [
                    r["site"],
                    r["category"] or "other",
                    r["visits"],
                    r["first_day"],
                    r["last_day"],
                    int(r["private"]),
                ]
                for r in sites
            ],
            "colors": {c: site_color(c) for c in sorted({r["category"] or "other" for r in sites})},
        },
    }


def preservation(
    xyz: np.ndarray,
    vec: np.ndarray,
    has: np.ndarray,
    lobe: np.ndarray,
    skip=(),
    sample: int = 50,
    k3: int = 5,
    kv: int = 20,
) -> float:
    """The in-lobe check: for `sample` pages (seeded), the share of their k3 nearest same-lobe
    points in 3D that are among their kv nearest same-lobe pages by vector."""
    rows = [
        r
        for r in range(len(xyz))
        if has[r] and lobe[r] not in skip and (has & (lobe == lobe[r])).sum() > kv
    ]
    rows = sorted(rows, key=lambda r: _u(f"sample:{r}", 1)[0])[:sample]
    got = []
    for r in rows:
        m = np.flatnonzero(has & (lobe == lobe[r]))
        m = m[m != r]
        a = m[np.argsort(np.linalg.norm(xyz[m] - xyz[r], axis=1), kind="stable")[:k3]]
        b = m[np.argsort(-(vec[m] @ vec[r]), kind="stable")[:kv]]
        got.append(len(set(a) & set(b)) / k3)
    return float(np.mean(got)) if got else 1.0
