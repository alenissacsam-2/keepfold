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

The code lives in the submodules below. Callers and tests keep using `keepfold.brainmap.X`:
reading X gives the owner module's value, and setting or deleting X changes the owner module
(`keepfold.pkgforward`), so a patch on `keepfold.brainmap` reaches the code that reads the name.
"""

import time  # noqa: F401  (tests patch `brainmap.time.monotonic`)
from typing import TYPE_CHECKING

from keepfold import pkgforward, semantic  # noqa: F401  (tests read `brainmap.semantic`)

from . import (
    blob_build,
    blob_out,
    bridges,
    colours,
    inlobe,
    layout_quality,
    lobe_geometry,
    lobe_groups,
    lobe_regions,
    nearest,
    neighbours,
    page_room,
    page_table,
    placement,
    prune,
    seeded,
    settling,
    stem,
    store,
    stored_layout,
    vectors,
    volume,
)

# Each module imports the siblings it reads, so import order does not matter.
_MODULES = (
    seeded,
    volume,
    lobe_regions,
    nearest,
    colours,
    vectors,
    prune,
    neighbours,
    page_room,
    inlobe,
    lobe_groups,
    bridges,
    store,
    lobe_geometry,
    blob_build,
    page_table,
    stored_layout,
    placement,
    settling,
    blob_out,
    stem,
    layout_quality,
)

if TYPE_CHECKING:
    # Static view only: pkgforward.install copies these names in at run time.
    from .blob_build import build  # noqa: F401
    from .blob_out import JITTER, LEGEND, N_TRACTS, PULL, RECENT, assemble, node_weight  # noqa: F401
    from .bridges import (  # noqa: F401
        BRIDGE_MIN,
        CSLS_K,
        MAX_AUTO,
        N_BRIDGES,
        N_NEAR,
        N_SIMILAR,
        SIMILAR_Q,
        NearTable,
        _bridge_hits,
        _bridge_hits_kept,
        _bridges,
        cached_bridges,
        near_table,
        pick_fibres,
        similar_pairs,
    )
    from .colours import (  # noqa: F401
        _D,
        DARK,
        LIGHT,
        SLOT_BUDGET,
        SLOT_DE,
        SLOT_FLOOR,
        SLOT_GOAL,
        SLOT_RING,
        SLOT_ROUNDS,
        _hex,
        _improve,
        _shade,
        _slots,
        _slots_once,
        _worth,
    )
    from .inlobe import (  # noqa: F401
        EPOCHS,
        FILL_OT,
        FIT,
        KNN,
        NEG,
        _affinity,
        _embed,
        _embed_many,
        _fill,
        _fit,
        _msqrt,
    )
    from .layout_quality import preservation  # noqa: F401
    from .lobe_geometry import _b64, _geometry, _mesh_b64, _rounded, _sited, cached_geometry  # noqa: F401
    from .lobe_groups import (  # noqa: F401
        GROUP_AGREE,
        GROUP_GAP,
        GROUP_JACCARD,
        GROUP_MAX,
        GROUP_MIN,
        GROUP_ROUNDS,
        GROUP_SEEDS,
        _groups,
        _kmeans,
        _labels,
        _stable,
        _words,
        page_groups,
    )
    from .lobe_regions import (  # noqa: F401
        ARCHIVE,
        AREA_EXP,
        FILL,
        FRONTAL,
        GAP,
        LLOYD,
        LLOYD_STEP,
        ROUTINES,
        SPREAD,
        TIE_PULL,
        TIES,
        TOUCH,
        _adjacent,
        _assign,
        _capacity,
        _level,
        _lloyd,
        _mds,
        _regions,
        _sites,
        _spread,
    )
    from .nearest import NEAR_DENSE, _cells, _clearest, _grid, _near2, _nearest, _scan, _spots  # noqa: F401
    from .neighbours import CHUNK, _best, _digests, _knn, _knn_rows, _near, _patch, _top  # noqa: F401
    from .page_room import (  # noqa: F401
        _NX,
        _NY,
        APART_ROUNDS,
        APART_SLACK,
        APART_SPOTS,
        CROWD_MIN,
        DOT,
        DRAWN_PX,
        HUB_SHARE,
        RELAX,
        RELAX_ROUNDS,
        REPAIR,
        ROOM,
        ROOM_ROUNDS,
        TIGHT,
        _apart,
        _apart_many,
        _hashed,
        _hashed_seg,
        _pairs,
        _pairs_seg,
        _radii,
        _room,
        _room_many,
    )
    from .page_table import Table, read_table  # noqa: F401
    from .placement import N_BEACONS, Placer  # noqa: F401
    from .seeded import _u, _unit  # noqa: F401
    from .settling import apart_pass, room_pass  # noqa: F401
    from .stem import (  # noqa: F401
        _CATS,
        HUB_SITES,
        STEM_COL,
        STEM_LINKS,
        STEM_R,
        STEM_TUBE,
        _stem_links,
        site_color,
        stem_order,
        stem_tube,
        stem_xyz,
        with_stem,
    )
    from .store import (  # noqa: F401
        _CODE,
        _PART,
        ADDED_DAYS,
        BLOB,
        BORN0,
        LAYOUT,
        MEMO,
        PARAMS_HASH,
        REVISION,
        VERSION,
        _blob_key,
        _born_days,
        _day,
        _first_seen,
        _if_current,
        _knn_json,
        _knn_load,
        _memo_knn,
        _memo_text,
        _now,
        _num,
        _parse_layout,
        _put_memo,
        _read_blob,
        _read_layout,
        _read_memo,
        _recent,
        _stamp_born,
        _write_blob,
        _write_memo,
        refresh,
    )
    from .stored_layout import RELAYOUT_SHARE, Old, read_old, save_layout, start_layout  # noqa: F401
    from .vectors import _heads, _stamp, _vectors  # noqa: F401
    from .volume import (  # noqa: F401
        BOX,
        CEREBELLUM,
        FOLD,
        GRID,
        GROOVE,
        HEMI,
        MARGIN,
        PARTS,
        RING_R,
        RING_W,
        RING_Y,
        SAMPLES,
        SMOOTH,
        STEM,
        TEMPORAL,
        _capsule,
        _ellipsoids,
        _field,
        _field_in,
        _grad,
        _len3,
        _lower,
        _mesh,
        _parts,
        _pool,
        _samples,
        _waves,
        inside,
    )

pkgforward.install(__name__, _MODULES)
