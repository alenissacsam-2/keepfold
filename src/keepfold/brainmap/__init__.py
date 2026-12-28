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
pkgforward.install(__name__, _MODULES)
