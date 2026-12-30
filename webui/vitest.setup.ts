// Pin the suite to a NON-UTC zone.
//
// The app reads naive SQLite timestamps ("2026-07-27 02:10:37") and must treat
// them as UTC; `new Date(naive)` reads them as local, which skews every
// relative label by the viewer's offset. Under TZ=UTC — what CI runs — local
// and UTC coincide, so that bug is invisible and no test can catch it. Running
// tests at an offset reproduces the condition real users are in.
process.env.TZ = 'America/Los_Angeles';

import { configure } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import '@testing-library/jest-dom/vitest';
import { resolve } from 'node:path';
import { afterAll, afterEach, beforeAll, beforeEach, vi } from 'vitest';

import { HttpResponse, http, server } from './src/test/msw';

// The vanilla scripts (init.js, folder-check.js) call __t directly. In the
// browser i18n.js defines window.__t; here the vanilla tests load those files
// on their own, and some (via vanilla-extract) even run the functions in a bare
// new Function() where the file's own top-level `var __t` is out of scope. Give
// both slots the same fallback i18n.js would, so an extracted function finds a
// __t no matter how it is loaded. English passes through unchanged: no test
// should depend on a Russian string.
function testT(key: string, fallback?: string, params?: Record<string, unknown>): string {
  const text = fallback === undefined ? key : String(fallback);
  if (!params) return text;
  return text.replace(/\{\{?\s*(\w+)\s*\}?\}/g, (match, name: string) =>
    Object.prototype.hasOwnProperty.call(params, name) ? String(params[name]) : match,
  );
}
(globalThis as unknown as { __t: typeof testT }).__t = testT;
(window as unknown as { __t: typeof testT }).__t = testT;

// every page has whenPageReady before any script of its own (static/page-ready.js),
// and tests load those scripts one by one
// eslint-disable-next-line no-eval
(0, eval)(readFileSync(resolve(process.cwd(), 'static/page-ready.js'), 'utf8'));

// findBy/waitFor give up after 1s by default. a route test on the 4-core ci
// runner can take longer than that to render, and failed at random on
// branches that never touched it. a missing element still fails, just later.
configure({ asyncUtilTimeout: 5000 });

// Node 26 exposes a global `localStorage` slot whose value may be undefined.
// Use jsdom's implementation where available and a spec-shaped in-memory
// fallback otherwise. Keep one stable instance across tests in the worker.
function createMemoryStorage(): Storage {
  const values = new Map<string, string>();
  return {
    get length() {
      return values.size;
    },
    clear: () => values.clear(),
    getItem: (key) => values.get(String(key)) ?? null,
    key: (index) => Array.from(values.keys())[index] ?? null,
    removeItem: (key) => {
      values.delete(String(key));
    },
    setItem: (key, value) => {
      values.set(String(key), String(value));
    },
  };
}

const testLocalStorage = window.localStorage ?? createMemoryStorage();

function restoreLocalStorage() {
  Object.defineProperty(globalThis, 'localStorage', {
    configurable: true,
    value: testLocalStorage,
  });
}

restoreLocalStorage();

beforeAll(() => {
  server.listen({ onUnhandledRequest: 'error' });
});

// a mirrored playlist remembers its sort and status filter (#2511): one
// test's pick must never open the next test's playlist pre-sorted or
// pre-filtered. only those keys go, nothing else a test keeps there.
function forgetPlaylistViewMemory() {
  for (const store of [window.localStorage, window.sessionStorage]) {
    if (!store) continue;
    for (let i = store.length - 1; i >= 0; i -= 1) {
      const key = store.key(i);
      if (key?.startsWith('soulsync.mirrored.')) store.removeItem(key);
    }
  }
}

beforeEach(() => {
  restoreLocalStorage();
  forgetPlaylistViewMemory();
  server.use(
    http.get('/status', () =>
      HttpResponse.json({ media_server: { type: 'plex', connected: true } }),
    ),
    // Shell chrome, not page data: the nav's Issues badge fetches this on every
    // page render, so without a default handler EVERY route test logs an
    // unhandled-request error and vitest warns that unhandled errors "might
    // cause false positive tests". A test that cares about the badge overrides
    // this with its own handler.
    http.get('/api/issues/counts', () => HttpResponse.json({ success: true, counts: {} })),
    // #2213: the library's recognition badges ask which servers are set up.
    // an empty list hides nothing, so a test only sets it up to test that.
    http.get('/api/media-servers', () => HttpResponse.json({ active: null, servers: [] })),
    // note sonar asks whether song recognition is there whenever the search
    // field renders. unavailable hides its button; its own tests say otherwise.
    http.get('/api/listen/status', () =>
      HttpResponse.json({ success: true, available: false, reason: 'not in tests' }),
    ),
    // a page that hits its error boundary reports it to the server's log
    // (platform/error-reporting.ts); its own tests check what goes
    http.post('*/api/help/client-errors', () =>
      HttpResponse.json({ success: true, logged: true }, { status: 202 }),
    ),
  );
});

afterEach(() => {
  server.resetHandlers();
});

afterAll(() => {
  server.close();
});

Object.defineProperty(window, 'scrollTo', {
  value: vi.fn(),
  writable: true,
});
