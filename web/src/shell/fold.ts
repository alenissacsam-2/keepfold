// The rail's fold is remembered; until the learner chooses, a wide window is open and a narrow one is folded.
export const FOLD = 'keepfold-rail';
export const readFold = (): 'open' | 'folded' | null => {
  try {
    const v = localStorage.getItem(FOLD);
    return v === 'open' || v === 'folded' ? v : null;
  } catch {
    return null; /* storage off */
  }
};

/** Before React draws the real page: the static shell in index.html / dash.html takes the width the learner chose, so the rail does not jump. */
export function paintStaticShell() {
  if (readFold() ? readFold() === 'folded' : !matchMedia('(min-width: 1100px)').matches) document.querySelectorAll('[data-static-shell], .ks-side').forEach((e) => e.setAttribute('data-folded', ''));
}
