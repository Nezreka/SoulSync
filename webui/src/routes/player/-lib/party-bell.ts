/**
 * the room's doorbell (core/player/party_bell.py): one open request that says
 * "something changed", so the room is asked right then and not up to two
 * seconds later. it may not be there (too many are open, an old server, a
 * proxy that keeps it back): then ``working`` says no, and whoever uses it
 * asks as often as before.
 */

export interface Bell {
  /** it was heard a moment ago: a line or the server's "still here" (every 20 s) */
  working: () => boolean;
  close: () => void;
}

const HEARD_MS = 45_000;
/** the line dropped, or there was none for us */
const AGAIN_MS = 15_000;
const NONE_LEFT_MS = 60_000;
/** the server ends a line after ten minutes: that's the next one right away */
const LIVED_MS = 30_000;

const wait = (ms: number, signal: AbortSignal) =>
  new Promise<void>((done) => {
    const timer = window.setTimeout(done, ms);
    signal.addEventListener('abort', () => {
      window.clearTimeout(timer);
      done();
    });
  });

export function hearBell(open: (signal: AbortSignal) => Promise<Response>, rang: () => void): Bell {
  const stop = new AbortController();
  const { signal } = stop;
  let heard = -Infinity;

  const line = async (): Promise<number> => {
    const began = Date.now();
    const answer = await open(signal);
    if (!answer.ok || !answer.body) return NONE_LEFT_MS;
    const reader = answer.body.getReader();
    const words = new TextDecoder();
    let rest = '';
    for (;;) {
      const { done, value } = await reader.read();
      if (done || signal.aborted) break;
      heard = Date.now();
      rest += words.decode(value, { stream: true });
      const lines = rest.split('\n');
      rest = lines.pop() ?? '';
      if (lines.some((l) => l.startsWith('data:'))) rang();
    }
    return Date.now() - began > LIVED_MS ? 0 : AGAIN_MS;
  };

  void (async () => {
    while (!signal.aborted) {
      const rest = await line().catch(() => AGAIN_MS);
      heard = -Infinity;
      await wait(rest, signal);
    }
  })();

  return { working: () => Date.now() - heard < HEARD_MS, close: () => stop.abort() };
}
