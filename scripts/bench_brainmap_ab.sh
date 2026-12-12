#!/usr/bin/env bash
# R58 T8i: the brain's first layout at 50k pages, the code before T8i (OLD_REV) against the
# working tree, N builds each, alternating (old, new, old, new, ...), 4 BLAS threads, then the
# digests of every run compared (they must all be the same) and the build times printed.
# Run it from the repository root on a quiet machine:
#
#     bash scripts/bench_brainmap_ab.sh            # 7 + 7 builds
#     N=3 WORK=/tmp/keepfold-ab bash scripts/bench_brainmap_ab.sh
#
# The old code is a copy of src/keepfold at OLD_REV under $WORK/old, put first on PYTHONPATH for
# the old runs (nothing in the repository is touched). Synthetic data only.
set -euo pipefail
OLD_REV=${OLD_REV:-e42ab976}
N=${N:-7}
WORK=${WORK:-${TMPDIR:-/tmp}/keepfold-t8i-ab}
mkdir -p "$WORK/old" "$WORK/res" "$WORK/tmp"
git archive "$OLD_REV" src/keepfold | tar -x -C "$WORK/old"
export OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 MKL_NUM_THREADS=4
for i in $(seq 1 "$N"); do
  for side in old new; do
    echo "== $side $i of $N"
    if [ "$side" = old ]; then export PYTHONPATH="$WORK/old/src"; else unset PYTHONPATH; fi
    uv run python scripts/bench_brainmap.py --pages 50000 --tmp "$WORK/tmp" \
      --dump "$WORK/res/$side-$i.json" --note "A/B $side $i of $N, 4 BLAS threads" > "$WORK/res/$side-$i.log"
  done
done
unset PYTHONPATH
WORK="$WORK" uv run python - <<'PY'
import glob, json, os, statistics
work = os.environ["WORK"]
runs = {}
for f in sorted(glob.glob(f"{work}/res/*.json")):
    side = os.path.basename(f).split("-")[0]
    runs.setdefault(side, []).append(json.load(open(f)))
digests = {json.dumps({k: v for k, v in r.items() if k.startswith("digest")}, sort_keys=True)
           for rs in runs.values() for r in rs}
print("digests identical across every run:", len(digests) == 1)
for side, rs in runs.items():
    for k in ("full_s", "edit_s", "restart_s"):
        v = [r[k] for r in rs]
        print(f"{side} {k}: median {statistics.median(v):.2f}  min {min(v):.2f}  max {max(v):.2f}  (n={len(v)})")
PY
