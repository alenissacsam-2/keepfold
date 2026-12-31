#!/bin/bash
# E-RIV-1 and the 1.0 search gates (search plan, section 12): every step, in order, one log per step.
#
#   scripts/riv1_run.sh OUTDIR BASELINE_SEARCH_JSON
#
# BASELINE_SEARCH_JSON is the search run before the merges (a .bench/results/search-<stamp>.json
# of the same fixture) that bench_compare pairs the new run against.
# Run from the worktree root, where .bench must link to the bench data (.bench/models,
# .bench/longmemeval, .bench/locomo: a git-ignored directory junction).
#
# Set by the caller; no machine path is written in this file:
#   TMP, TEMP, UV_CACHE_DIR   a scratch folder (not the system temp)
#   KEEPFOLD_BENCH_MODELS     the shared model folder (read only)
#   RIV1_SLOTS                the folder holding the bench.lock and bench.lock2 directories
#   RIV1_VAULT                a folder for the 50,000-page synthetic vault (rewritten)
#   RIV1_HOME                 a throwaway home folder for the bench_elat runs
#   RIV1_LME_MODELS           optional; LongMemEval models, default bm25,bge-small
#
# Phases, in order:
#   1. Quality, ONE bench slot held for every step: E-RIV-0 rerun (MemLife, 24 dev and 24
#      held-out worlds, bm25 / Fast / Best), bench_search --paths with the rank dumps, the
#      paired compare against the baseline, LoCoMo, LongMemEval-S (500 questions), abstention
#      (collect, fit on the LongMemEval dev rows, frozen scoring on LoCoMo).
#   2. Timing, BOTH bench slots, EXCLUSIVE use of the machine: nothing else may run while it
#      does (no pytest, no build, no other bench). The 50k vault, bytecode compiled first, the
#      warm build, then three fresh-process rounds of keepfold_prime on the 50 validation queries.
#
# Each step writes OUTDIR/<step>.log; bench results also OUTDIR/<step>.json (or the step's own
# output file). OUTDIR/steps.tsv gets: name, exit code, start, end. Check the outputs with
#   uv run python scripts/riv1_gates.py OUTDIR
# A failing step does not stop the run; the checker reports it.
set -u

: "${TMP:?set TMP to a scratch folder}"
: "${TEMP:?set TEMP to a scratch folder}"
: "${UV_CACHE_DIR:?set UV_CACHE_DIR to a scratch folder}"
: "${KEEPFOLD_BENCH_MODELS:?set KEEPFOLD_BENCH_MODELS to the shared model folder}"
: "${RIV1_SLOTS:?set RIV1_SLOTS to the folder with the bench lock directories}"
: "${RIV1_VAULT:?set RIV1_VAULT to a folder for the 50k vault}"
: "${RIV1_HOME:?set RIV1_HOME to a throwaway home folder}"
export TMP TEMP UV_CACHE_DIR KEEPFOLD_BENCH_MODELS

OUT_ARG=${1:?usage: riv1_run.sh OUTDIR BASELINE_SEARCH_JSON}
BASE_ARG=${2:?usage: riv1_run.sh OUTDIR BASELINE_SEARCH_JSON}
mkdir -p "$OUT_ARG" || exit 2
OUT=$(cd "$OUT_ARG" && pwd) || exit 2
[ -f "$BASE_ARG" ] || { echo "no baseline search json at $BASE_ARG" >&2; exit 2; }
BASE=$(cd "$(dirname "$BASE_ARG")" && pwd)/$(basename "$BASE_ARG")
[ -d .bench/models ] || { echo "no .bench link to the bench data in $(pwd)" >&2; exit 2; }

MAX_WAIT=$(( 10 * 3600 ))
HELD=()

# slot_wait one|both: take one bench slot (quality) or both (timing), re-checking every 60 s.
slot_wait() {
  local end=$(( $(date +%s) + MAX_WAIT ))
  while [ "$(date +%s)" -lt "$end" ]; do
    if [ "$1" = one ]; then
      for s in bench.lock bench.lock2; do
        if mkdir "$RIV1_SLOTS/$s" 2>/dev/null; then HELD+=("$RIV1_SLOTS/$s"); return 0; fi
      done
    elif mkdir "$RIV1_SLOTS/bench.lock" 2>/dev/null; then
      if mkdir "$RIV1_SLOTS/bench.lock2" 2>/dev/null; then
        HELD+=("$RIV1_SLOTS/bench.lock" "$RIV1_SLOTS/bench.lock2")
        return 0
      fi
      rmdir "$RIV1_SLOTS/bench.lock"
    fi
    sleep 60
  done
  echo "gave up waiting for a bench slot at $(date +%T)" >&2
  return 1
}

release() {
  local d
  for d in "${HELD[@]+"${HELD[@]}"}"; do rmdir "$d" 2>/dev/null; done
  HELD=()
}
trap release EXIT

# step NAME COMMAND...: runs one step with stdin closed, logs it, records its exit code.
step() {
  local name=$1
  shift
  local t0
  t0=$(date +%T)
  "$@" > "$OUT/$name.log" 2>&1 < /dev/null
  local rc=$?
  printf '%s\t%s\t%s\t%s\n' "$name" "$rc" "$t0" "$(date +%T)" >> "$OUT/steps.tsv"
  echo "$(date +%T) $name rc=$rc"
}

# bench_step NAME GLOB COMMAND...: as step, and copies the newest result file GLOB matches.
bench_step() {
  local name=$1 glob=$2
  shift 2
  local before after
  before=$(ls -t $glob 2>/dev/null | head -1)
  step "$name" "$@"
  after=$(ls -t $glob 2>/dev/null | head -1)
  if [ -n "$after" ] && [ "$after" != "$before" ]; then cp "$after" "$OUT/$name.json"; fi
}

SEARCH_GLOB='.bench/results/search-????????-??????.json'
LME_GLOB='.bench/results/longmemeval-????????-??????.json'
LME_MODELS=${RIV1_LME_MODELS:-bm25,bge-small}

# ---- phase 1: quality, one slot --------------------------------------------------------------
slot_wait one || exit 1
echo "$(date +%T) quality phase starts"

# E-RIV-0 rerun, exactly the shipped configs: dev (24 worlds) and held-out (24 new worlds)
for split in dev heldout; do
  for key in bm25 bge-small gemma2; do
    step "erv0-$split-$key" uv run python -m memlife run --system keepfold --split "$split" \
      --data-version 5 --runs 5 --ingests 1 --model "$key" --out "$OUT/erv0-$split-$key.jsonl"
  done
done
step erv0-verify uv run python -m memlife verify "$OUT"/erv0-*.jsonl
step erv0-report-dev uv run python -m memlife report "$OUT"/erv0-dev-*.jsonl \
  --data memlife/data/v5/dev --out "$OUT/erv0-report-dev"
step erv0-report-heldout uv run python -m memlife report "$OUT"/erv0-heldout-*.jsonl \
  --data memlife/data/v5/heldout --out "$OUT/erv0-report-heldout"
step erv0-s8-keepfold uv run python -m memlife.adapters.s8_scan keepfold

# search: the --paths run, the rank dumps the gates reproduce, the paired compare
bench_step search-main "$SEARCH_GLOB" \
  uv run python scripts/bench_search.py --models bm25,bge-small,gemma2 --paths
bench_step search-bm25-dump "$SEARCH_GLOB" \
  uv run python scripts/bench_search.py --models bm25 --modes weighted --paths --dump "$OUT/rank-bm25.jsonl"
bench_step search-fake-dump "$SEARCH_GLOB" \
  uv run python scripts/bench_search.py --models fake --modes weighted --paths --dump "$OUT/rank-fake.jsonl"
step compare-all uv run python scripts/bench_compare.py "$BASE" "$OUT/search-main.json" --split all
step compare-heldout uv run python scripts/bench_compare.py "$BASE" "$OUT/search-main.json" \
  --split heldout

# LoCoMo and LongMemEval-S (all 500 questions)
step locomo uv run python scripts/bench_locomo.py --dir .bench/locomo \
  --models bm25,bge-small,gemma2 --out "$OUT/locomo"
bench_step longmemeval "$LME_GLOB" uv run python scripts/bench_longmemeval.py \
  --data .bench/longmemeval/longmemeval_s_cleaned.json --models "$LME_MODELS" \
  --limit 0 --half all --abs all

# abstention: features, then the gates fitted on the LongMemEval dev rows, then LoCoMo once
step abstain-collect uv run python scripts/bench_abstain.py --run lme,locomo \
  --models bm25,bge-small --models-dir "$KEEPFOLD_BENCH_MODELS" \
  --lme .bench/longmemeval/longmemeval_s_cleaned.json --locomo .bench/locomo/locomo10.json \
  --out "$OUT/abstain"
step abstain-fit uv run python scripts/abstain_fit.py --rows "$OUT"/abstain/lme*.jsonl \
  --out "$OUT/abstain-fit.md" --freeze "$OUT/abstain-frozen.json"
step abstain-locomo uv run python scripts/abstain_fit.py --frozen "$OUT/abstain-frozen.json" \
  --locomo "$OUT/abstain/locomo.jsonl"

release
echo "$(date +%T) quality phase done"

# ---- phase 2: timing, both slots, exclusive machine ------------------------------------------
slot_wait both || exit 1
echo "$(date +%T) timing phase starts (exclusive)"
step prime-gen uv run python scripts/bench_elat.py gen --vault "$RIV1_VAULT" --pages 50000
step prime-compile uv run python -m compileall -q src
step prime-build uv run python scripts/bench_elat.py build --vault "$RIV1_VAULT" --home "$RIV1_HOME"
for r in 1 2 3; do
  step "prime-r$r" uv run python scripts/bench_elat.py run --vault "$RIV1_VAULT" \
    --home "$RIV1_HOME" --out "$OUT/prime-r$r.json" --set val
done
release

echo "$(date +%T) done; check with: uv run python scripts/riv1_gates.py $OUT"
