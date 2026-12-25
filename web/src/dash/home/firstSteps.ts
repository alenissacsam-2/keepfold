// Home's first steps: which of them are still to do. Pure (no DOM, no words), so a unit test runs it in Node.
// A step leaves the strip the moment it is done; when none is left the strip is gone, whatever else the page shows.

export type StepId = 'plan' | 'connect' | 'import' | 'ask';
export type Done = { imported: boolean; connected: boolean; hasPlan: boolean };

/** The steps still to do, in the order they are shown. A student plans first; any other edition ends with "Ask Chat",
 *  which is never "done" (it is a place to go), so that edition's strip ends by the page's own rule (Home.tsx useFirstRun). */
export function stepsLeft(studies: boolean, done: Done): StepId[] {
  const rows: [StepId, boolean][] = studies
    ? [['plan', done.hasPlan], ['connect', done.connected], ['import', done.imported]]
    : [['import', done.imported], ['connect', done.connected], ['ask', false]];
  return rows.filter(([, isDone]) => !isDone).map(([id]) => id);
}

/** What the home data says is done. `get_started.imported` counts every edition; the memory edition's own `imported` is the older field. */
export function doneOf(h: {
  imported?: unknown; connected?: unknown; paths?: unknown[]; get_started?: { imported?: boolean } | null;
}): Done {
  return {
    imported: !!(h.get_started?.imported ?? h.imported),
    connected: h.connected === true,
    hasPlan: (h.paths?.length ?? 0) > 0,
  };
}
