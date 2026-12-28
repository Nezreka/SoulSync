/** what the pocket player remembers in this browser: its clicker, and your best game */

export interface Kept {
  clicks: boolean;
  best: number;
}

const KEY = 'ss-player:pocket';

export function readKept(): Kept {
  let kept: { clicks?: unknown; best?: unknown } | null = null;
  try {
    kept = JSON.parse(localStorage.getItem(KEY) ?? '{}');
  } catch {
    // not ours, or a private window
  }
  const best = Number(kept?.best);
  return { clicks: kept?.clicks === true, best: best > 0 ? Math.floor(best) : 0 };
}

export function keep(what: Kept) {
  try {
    localStorage.setItem(KEY, JSON.stringify(what));
  } catch {
    // private window: it lasts the visit
  }
}

let ears: { on: AudioContext; tick: AudioBuffer } | null = null;

/** the small click of a wheel, and where there is one the phone's own tick */
export function click() {
  navigator.vibrate?.(5);
  if (typeof AudioContext === 'undefined') return;
  try {
    if (!ears) {
      const on = new AudioContext();
      const tick = on.createBuffer(1, Math.ceil(on.sampleRate * 0.004), on.sampleRate);
      const line = tick.getChannelData(0);
      for (let i = 0; i < line.length; i++)
        line[i] = (Math.random() * 2 - 1) * 0.12 * (1 - i / line.length) ** 3;
      ears = { on, tick };
    }
    const one = ears.on.createBufferSource();
    one.buffer = ears.tick;
    one.connect(ears.on.destination);
    one.start();
  } catch {
    // no sound to be had: it turns all the same
  }
}
