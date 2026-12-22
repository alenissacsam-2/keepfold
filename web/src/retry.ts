// The app's retry and recovery rules, with no imports so a unit test can run them with a fake clock (scripts/retry.test.mjs).

/** Waits before each retry of a failed request: three retries, 2.5 s in all, before the app is called gone. */
export const RETRY_MS = [250, 750, 1500];
/** How often a gone app is asked whether it is back. */
export const WATCH_MS = 5000;

type Sleep = (ms: number) => Promise<void>;

/** Runs `send`; while it throws, waits the next delay and runs it again. `onFail` runs on each failure that will be retried. Throws the last error. */
export async function withRetry<R>(send: () => Promise<R>, sleep: Sleep, delays: number[] = RETRY_MS, onFail?: () => void): Promise<R> {
  for (let i = 0; ; i++) {
    try {
      return await send();
    } catch (e) {
      if (i >= delays.length) throw e;
      onFail?.();
      await sleep(delays[i]!);
    }
  }
}

/** Asks `probe` every `every` ms until it answers true, then calls `onBack` once. Returns a function that stops asking. */
export function watchUntilBack(probe: () => Promise<boolean>, sleep: Sleep, onBack: () => void, every = WATCH_MS): () => void {
  let stopped = false;
  void (async () => {
    for (;;) {
      await sleep(every);
      if (stopped) return;
      if (await probe()) {
        onBack();
        return;
      }
    }
  })();
  return () => {
    stopped = true;
  };
}
