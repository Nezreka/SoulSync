import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

// the Request / Get buttons read VideoRequests.mayAsk, which answers from
// loadAccess()'s copy of /api/video/requests/options. init.js learns the
// profile only after /api/setup/status and /api/profiles/current, while
// video-requests.js asks for the modes at DOMContentLoaded. a profile that
// arrives (or changes) while an answer is still out must get its own answer.

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-requests.js'), 'utf8');

type Win = Window & Record<string, unknown>;
const win = window as unknown as Win;
const g = globalThis as Record<string, unknown>;

interface VR {
  mayAsk: (k: string, anime?: boolean) => boolean;
}

const OFF = { movie: 'none', show: 'none', anime: 'none', youtube: 'none' };
const ASK = { movie: 'ask', show: 'ask', anime: 'ask', youtube: 'ask' };

let answers: Array<Record<string, string>>;
let held: Array<() => void>;
let added: Array<[string, EventListenerOrEventListenerObject]>;

function json(data: unknown) {
  return { ok: true, status: 200, json: () => Promise.resolve(data) } as Response;
}

function load(profile: unknown, modes: Array<Record<string, string>>) {
  answers = modes.slice();
  g.currentProfile = profile;
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(JS)(); // readyState is 'complete' in jsdom: init() runs now
}

beforeEach(() => {
  held = [];
  added = [];
  // each /requests/options answer waits until the test lets it go, in call order
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url === '/api/video/requests/options') {
        const modes = answers.shift() || OFF;
        return new Promise<Response>((res) => {
          held.push(() => res(json({ success: true, modes })));
        });
      }
      return Promise.resolve(json({ success: true, pending: 0 }));
    }),
  );
  vi.stubGlobal('requestAnimationFrame', (cb: () => void) => setTimeout(cb, 0));
  // keep this load's window listeners so the next test starts clean
  const add = window.addEventListener.bind(window);
  vi.spyOn(window, 'addEventListener').mockImplementation(
    (type: string, fn: EventListenerOrEventListenerObject, o?: unknown) => {
      added.push([type, fn]);
      add(type, fn, o as AddEventListenerOptions);
    },
  );
});

afterEach(() => {
  vi.restoreAllMocks();
  added.forEach(([type, fn]) => window.removeEventListener(type, fn));
  vi.unstubAllGlobals();
  delete g.currentProfile;
  delete win.VideoRequests;
});

const vr = () => win.VideoRequests as unknown as VR;
const settle = async () => {
  for (let i = 0; i < 4; i++) await new Promise((r) => setTimeout(r, 0));
};

function becomes(profile: unknown) {
  g.currentProfile = profile;
  window.dispatchEvent(new CustomEvent('ss:webui-profile-context-changed'));
}

describe('the modes copy and the profile', () => {
  it('a profile that lands while the boot answer is out gets its own answer', async () => {
    load(null, [OFF, OFF]); // the boot ask goes out before the profile is known
    becomes({ id: 2, is_admin: false });
    held.splice(0).forEach((go) => go());
    await settle();
    expect(vr().mayAsk('movie')).toBe(false);
    expect(vr().mayAsk('show')).toBe(false);
    expect(vr().mayAsk('show', true)).toBe(false);
  });

  it('the boot answer landing first, then the profile, still ends on its answer', async () => {
    load(null, [OFF, OFF]);
    held.splice(0).forEach((go) => go());
    await settle();
    becomes({ id: 2, is_admin: false });
    held.splice(0).forEach((go) => go());
    await settle();
    expect(vr().mayAsk('show')).toBe(false);
  });

  it("switching profiles mid-ask keeps the new profile's answer when the old one lands last", async () => {
    load({ id: 2, is_admin: false }, [ASK, OFF]);
    becomes({ id: 3, is_admin: false });
    const [oldAsk, newAsk] = held.splice(0);
    newAsk();
    await settle();
    oldAsk();
    await settle();
    expect(vr().mayAsk('show')).toBe(false);
  });

  it("switching profiles mid-ask keeps the new profile's answer when the old one lands first", async () => {
    load({ id: 2, is_admin: false }, [ASK, OFF]);
    becomes({ id: 3, is_admin: false });
    const [oldAsk, newAsk] = held.splice(0);
    oldAsk();
    await settle();
    newAsk();
    await settle();
    expect(vr().mayAsk('show')).toBe(false);
  });
});
