// What the window tells the local crash log (~/.keepfold/logs/crash.log) when its page breaks: the error's type and the
// file:line it came from, never its message (a message can quote a note).
const AT = /([\w.-]+\.(?:js|tsx?))(?:\?[^:\s)]*)?:(\d+)/; // the first frame of a stack, as Chrome and Firefox write it

export function crashFields(e: unknown): { type: string; where: string } {
  const type = e instanceof Error && /^[A-Za-z]\w{0,39}$/.test(e.name) ? e.name : 'Error';
  const m = e instanceof Error ? AT.exec(e.stack ?? '') : null;
  return { type, where: m ? `${m[1]}:${m[2]}` : 'unknown' };
}

/** One POST, fire and forget: a crash log that cannot be written must not make the fallback fail too. */
export function reportCrash(e: unknown, send: (path: string, body: unknown) => Promise<unknown>) {
  void send('/api/crashlog', crashFields(e)).catch(() => {});
}
