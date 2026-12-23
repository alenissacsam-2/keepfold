/** What the check does when `busy` changes (ProgressBtn): 'show' ends a run in a check, 'reset' means a new run began so any old check goes, null leaves it alone. */
export function doneStep(was: boolean, busy: boolean, ok: boolean): 'show' | 'reset' | null {
  if (busy) return 'reset';
  return was && ok ? 'show' : null;
}
