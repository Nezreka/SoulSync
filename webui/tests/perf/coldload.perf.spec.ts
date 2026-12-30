import type { RequestHandler } from 'msw';

import { expect, test, type CDPSession, type Page } from '@playwright/test';
import { getResponse } from 'msw';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import { extname, resolve } from 'node:path';
import { gzipSync } from 'node:zlib';

import { extraHandlers } from '../theme/theme-fixtures';
import { routeHandlers, shellHandlers } from '../visual/fixtures';
import { renderIndex, staticFile } from '../visual/harness';

/**
 * cold first-load measurement. a real http server (gzip, latency) so the
 * waterfall is real: the visual harness fulfils from page.route, which skips
 * the network and hides every gap. run with `npm run perf` after a build.
 *
 * PERF_API_MS: server time per api call (default 150).
 * PERF_NET: lan (default) | remote (40ms rtt, 30 mbit).
 * PERF_RUNS: runs per page, median reported (default 3).
 * PERF_OUT: write the json report here.
 * PERF_ASSERT=1: fail on a load that wasted an early answer or asked for its
 *   data only after the scripts (ci runs this).
 */

const API_MS = Number(process.env.PERF_API_MS ?? 150);
const NET = process.env.PERF_NET ?? 'lan';
const RUNS = Number(process.env.PERF_RUNS ?? 3);
// PERF_LATENCY=model: the slow first-load endpoints answer about as slowly
// as the live server's "Slow request" log lines say (typical, not worst)
const MODEL: [RegExp, number][] = [
  [/^\/api\/settings$/, 900],
  [/^\/api\/discover\/hero$/, 1500],
  [/^\/api\/discover\/for-you$/, 1500],
  [/^\/api\/discover\/similar-artists$/, 2000],
  [/^\/api\/discover\/personalized\/popular-picks$/, 2000],
  [/^\/api\/library\/v2\/artists$/, 700],
  [/^\/api\/player\/video-catalog$/, 1500],
  [/^\/api\/player\/continue$/, 500],
  [/^\/api\/player\/home-layout$/, 400],
];
function latency(path: string) {
  if (process.env.PERF_LATENCY === 'model') {
    for (const [re, ms] of MODEL) if (re.test(path)) return ms;
  }
  return API_MS;
}

const MIME: Record<string, string> = {
  '.css': 'text/css',
  '.js': 'text/javascript',
  '.json': 'application/json',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2',
};

const PAGES = [
  { name: 'dashboard', path: '/dashboard' },
  { name: 'library', path: '/library' },
  { name: 'discover', path: '/discover' },
  { name: 'player', path: '/player' },
  { name: 'settings', path: '/settings' },
];

let server: Server;
let origin = '';
const gz = new Map<string, Buffer>();

function handlersFor(name: string): RequestHandler[] {
  // with nothing to show the player only says something went wrong
  if (name === 'player')
    return [...extraHandlers['player-home'], ...extraHandlers.shell, ...shellHandlers];
  return [...shellHandlers, ...(routeHandlers[name] ?? [])];
}

let currentHandlers: RequestHandler[] = shellHandlers;

// what flask renders for a signed-in admin: the boot profile and the gate's
// rules (core/security/session_profile.py client_gate_rules). the visual
// harness renders a signed-out page
const BOOT_PROFILE = {
  id: 1,
  is_admin: true,
  allowed_pages: null,
  allowed_sides: 'both',
  can_download: true,
  home_page: null,
};
const GATE_RULES = {
  data_prefixes: ['/api/', '/stream/', '/auth/'],
  open_get: [
    '/api/auth/oidc/available',
    '/api/auth/oidc/callback',
    '/api/auth/oidc/start',
    '/api/auth/plex/available',
    '/api/auth/recovery-question',
    '/api/profiles',
    '/api/profiles/current',
    '/api/setup/status',
  ],
  open_post: ['/api/auth/login', '/api/profiles/select'],
  page_apis: [['/api/import', 'import']],
};

/**
 * PERF_BASELINE=1: the page as it was before early-data.js and the
 * modulepreload links, for an a/b on the same build
 */
function baseline(html: string) {
  if (!process.env.PERF_BASELINE) return html;
  return html
    .replace(/<script>\/\*\*\s*\n\s*\* early data:[\s\S]*?<\/script>/, '')
    .replace(/<link rel="modulepreload"[^>]*>\n?/g, '');
}

function signedIn(html: string) {
  return baseline(html)
    .replace(
      'window.SOULSYNC_BOOT_PROFILE = null;',
      `window.SOULSYNC_BOOT_PROFILE = ${JSON.stringify(BOOT_PROFILE)};`,
    )
    .replace(
      'window.SOULSYNC_PROFILE_GATE = null;',
      `window.SOULSYNC_PROFILE_GATE = ${JSON.stringify(GATE_RULES)};`,
    );
}

async function answerGet(u: string, headers: Record<string, string>) {
  const mocked = await getResponse(currentHandlers, new Request(`http://x${u}`, { headers }));
  if (!mocked) return { status: 200, headers: { 'content-type': 'application/json' }, body: '{}' };
  return {
    status: mocked.status,
    headers: { 'content-type': mocked.headers.get('content-type') ?? 'application/json' },
    body: await mocked.text(),
  };
}

test.beforeAll(async () => {
  server = createServer(async (req, res) => {
    const url = new URL(req.url ?? '/', 'http://x');
    const path = decodeURIComponent(url.pathname);
    if (path.startsWith('/static/')) {
      const file = staticFile(path.slice('/static/'.length));
      try {
        let body = gz.get(file);
        if (!body) {
          body = gzipSync(readFileSync(file), { level: 6 });
          gz.set(file, body);
        }
        res.writeHead(200, {
          'content-type': MIME[extname(file)] ?? 'application/octet-stream',
          'content-encoding': 'gzip',
        });
        res.end(body);
      } catch {
        res.writeHead(404).end();
      }
      return;
    }
    if (path.startsWith('/socket.io/')) {
      res.writeHead(404).end();
      return;
    }
    if (path === '/api/batch') {
      // api/early_batch.py: each url as its own GET, a line as each lands
      // and only as many at a time as it has threads
      res.writeHead(200, { 'content-type': 'application/x-ndjson' });
      const waiting = url.searchParams.getAll('u');
      const threads = url.searchParams.get('slow') ? 3 : 6;
      await Promise.all(
        Array.from({ length: threads }, async () => {
          for (let u = waiting.shift(); u !== undefined; u = waiting.shift()) {
            await new Promise((r) => setTimeout(r, latency(u!.split('?')[0])));
            const answer = await answerGet(u, req.headers as Record<string, string>);
            res.write(`${JSON.stringify({ url: u, ...answer })}\n`);
          }
        }),
      );
      res.end();
      return;
    }
    if (path.startsWith('/api/') || path === '/status' || path === '/sw.js') {
      const chunks: Buffer[] = [];
      for await (const c of req) chunks.push(c as Buffer);
      await new Promise((r) => setTimeout(r, latency(path)));
      const mocked = await getResponse(
        currentHandlers,
        new Request(`http://x${req.url}`, {
          method: req.method,
          headers: req.headers as Record<string, string>,
          body: ['GET', 'HEAD'].includes(req.method ?? 'GET') ? undefined : Buffer.concat(chunks),
        }),
      );
      if (mocked) {
        res.writeHead(mocked.status, Object.fromEntries(mocked.headers));
        res.end(Buffer.from(await mocked.arrayBuffer()));
      } else {
        res.writeHead(200, { 'content-type': 'application/json' }).end('{}');
      }
      return;
    }
    const body = gzipSync(signedIn(renderIndex(path, /^\/player(\/|$)/.test(path))));
    res.writeHead(200, { 'content-type': 'text/html', 'content-encoding': 'gzip' });
    res.end(body);
  });
  await new Promise<void>((r) => server.listen(0, '127.0.0.1', r));
  const addr = server.address();
  origin = `http://127.0.0.1:${typeof addr === 'object' && addr ? addr.port : 0}`;
});

test.afterAll(() => new Promise<void>((r) => server.close(() => r())));

async function throttle(cdp: CDPSession) {
  await cdp.send('Network.enable');
  if (NET === 'remote') {
    await cdp.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: 40,
      downloadThroughput: (30 * 1024 * 1024) / 8,
      uploadThroughput: (10 * 1024 * 1024) / 8,
    });
  }
  await cdp.send('Network.setCacheDisabled', { cacheDisabled: true });
}

interface Sample {
  fcp: number;
  lcp: number;
  dcl: number;
  bundleEnd: number;
  firstApi: number;
  firstPageApi: number;
  settled: number;
  content: number;
  apiCount: number;
  jsBytes: number;
  cssBytes: number;
  apis: { url: string; start: number; end: number }[];
  files: { file: string; start: number; end: number; kb: number }[];
  early: { started: string[]; used: string[]; unused: { url: string; why: string }[] } | null;
}

async function measure(page: Page, path: string): Promise<Sample> {
  await page.addInitScript(() => {
    localStorage.setItem('soulsync_setup_welcome_dismissed', '1');
    localStorage.setItem('soulsync_helper_discovered', '1');
    const w = window as unknown as {
      __perf: { lcp: number; lastMut: number; text: [number, number][] };
    };
    w.__perf = { lcp: 0, lastMut: 0, text: [] };
    // visible text over time: innerText skips display:none, so hidden pages
    // and the boot screen don't count
    const sample = () => {
      // the player lies over the manager: only its own text is on the screen
      const seen = location.pathname.startsWith('/player')
        ? document.querySelector<HTMLElement>('[data-player-root]')
        : document.body;
      if (seen) w.__perf.text.push([performance.now(), seen.innerText.length]);
    };
    const timer = setInterval(sample, 50);
    setTimeout(() => clearInterval(timer), 15_000);
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) w.__perf.lcp = e.startTime;
    }).observe({ type: 'largest-contentful-paint', buffered: true });
    const mo = new MutationObserver(() => {
      w.__perf.lastMut = performance.now();
    });
    document.addEventListener('DOMContentLoaded', () => {
      const main = document.querySelector('.main-content') ?? document.body;
      mo.observe(main, { childList: true, subtree: true, characterData: true });
    });
  });
  // the graph libs come from a cdn; answer them locally, as a warm cdn would
  await page.route(/^https?:\/\/(?!127\.0\.0\.1)/, async (route) => {
    if (route.request().resourceType() === 'script') {
      await new Promise((r) => setTimeout(r, 120));
      return route.fulfill({ body: '', contentType: 'text/javascript' });
    }
    return route.abort();
  });
  await page.goto(origin + path, { waitUntil: 'load' });
  // quiet: no request for 1.5s
  let last = Date.now();
  const bump = () => {
    last = Date.now();
  };
  page.on('request', bump);
  page.on('requestfinished', bump);
  const deadline = Date.now() + 20_000;
  while (Date.now() - last < 1500 && Date.now() < deadline) await page.waitForTimeout(100);
  page.off('request', bump);
  page.off('requestfinished', bump);
  if (process.env.PERF_ASSERT) {
    // a late poller may still be due to ask: wait until every early answer
    // was asked for, dropped or expired (15 s), so the check below is
    // about the page, not about when the network went quiet
    await page.waitForFunction(
      () =>
        (
          window as unknown as { SoulSyncEarlyData?: { pending(): number } }
        ).SoulSyncEarlyData?.pending() === 0,
      undefined,
      { timeout: 25_000, polling: 250 },
    );
  }

  return page.evaluate(() => {
    const w = window as unknown as {
      __perf: { lcp: number; lastMut: number; text: [number, number][] };
    };
    const text = w.__perf.text;
    const finalLen = text.length ? text[text.length - 1][1] : 0;
    const content90 = text.find(([, n]) => n >= finalLen * 0.9)?.[0] ?? 0;
    const nav = performance.getEntriesByType('navigation')[0] as PerformanceNavigationTiming;
    const res = performance.getEntriesByType('resource') as PerformanceResourceTiming[];
    const fcp = performance.getEntriesByName('first-contentful-paint')[0]?.startTime ?? 0;
    const main = res.find((r) => /\/dist\/assets\/main-.*\.js$/.test(r.name));
    const apis = res
      .filter((r) => /^\/(api\/|status$)/.test(new URL(r.name).pathname))
      .map((r) => ({
        url: new URL(r.name).pathname + new URL(r.name).search,
        start: Math.round(r.startTime),
        end: Math.round(r.responseEnd),
      }))
      .sort((a, b) => a.start - b.start);
    const shellOnly =
      /\/api\/(profiles|setup|weather|auth|onboarding|settings\/appearance|system|version|notifications|status)/;
    const files = res
      .filter((r) => /\.(js|css)$/.test(new URL(r.name).pathname))
      .map((r) => ({
        file: new URL(r.name).pathname.replace('/static/', ''),
        start: Math.round(r.startTime),
        end: Math.round(r.responseEnd),
        kb: Math.round(r.encodedBodySize / 1024),
      }));
    const pageApis = apis.filter((a) => !shellOnly.test(a.url));
    const sum = (re: RegExp) =>
      res
        .filter((r) => re.test(new URL(r.name).pathname))
        .reduce((n, r) => n + r.encodedBodySize, 0);
    return {
      fcp: Math.round(fcp),
      lcp: Math.round(w.__perf.lcp),
      dcl: Math.round(nav.domContentLoadedEventEnd),
      bundleEnd: Math.round(main?.responseEnd ?? 0),
      firstApi: apis[0]?.start ?? 0,
      firstPageApi: pageApis[0]?.start ?? 0,
      settled: Math.round(w.__perf.lastMut),
      content: Math.round(content90),
      apiCount: apis.length,
      early:
        (window as unknown as { SoulSyncEarlyData?: { stats: Sample['early'] } }).SoulSyncEarlyData
          ?.stats ?? null,
      jsBytes: sum(/\.js$/),
      cssBytes: sum(/\.css$/),
      apis,
      files,
    };
  });
}

const median = (xs: number[]) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];

test.describe.configure({ mode: 'serial' });

const report: Record<string, unknown> = {};

for (const { name, path } of PAGES) {
  test(`cold load ${name}`, async ({ browser }) => {
    test.setTimeout(180_000);
    currentHandlers = handlersFor(name);
    const samples: Sample[] = [];
    for (let i = 0; i < RUNS; i++) {
      const context = await browser.newContext({
        viewport: { width: 1440, height: 900 },
        serviceWorkers: 'block',
      });
      const page = await context.newPage();
      await throttle(await context.newCDPSession(page));
      samples.push(await measure(page, path));
      await context.close();
    }
    const keys = [
      'fcp',
      'lcp',
      'content',
      'dcl',
      'bundleEnd',
      'firstApi',
      'firstPageApi',
      'settled',
    ] as const;
    const summary: Record<string, number> = {};
    for (const k of keys) summary[k] = median(samples.map((s) => s[k]));
    summary.apiCount = median(samples.map((s) => s.apiCount));
    summary.jsKB = Math.round(samples[0].jsBytes / 1024);
    summary.cssKB = Math.round(samples[0].cssBytes / 1024);
    const early = samples[samples.length - 1].early;
    const { apis, files } = samples[samples.length - 1];
    report[name] = { summary, apis, files, early };
    if (early) console.log(name, 'early', JSON.stringify(early));
    if (process.env.PERF_ASSERT) {
      // the shape of a fast load, not stopwatch times (ci runners vary):
      // every early answer was picked up by the page or dropped by a real
      // write the page made (discover's similar-artists enrich), none left
      // unasked, and the page's first data went out before the scripts
      // finished (DOMContentLoaded)
      for (const sample of samples) {
        expect(sample.early, 'early-data.js did not run').not.toBeNull();
        const early = sample.early!;
        const dropped = early.unused.filter((u) => u.why.startsWith('write ')).map((u) => u.url);
        expect(
          early.unused.filter((u) => !u.why.startsWith('write ')),
          'early answers nobody asked for',
        ).toEqual([]);
        expect([...early.used, ...dropped].sort()).toEqual([...early.started].sort());
        expect(sample.firstPageApi).toBeGreaterThan(0);
        expect(sample.firstPageApi).toBeLessThan(sample.dcl);
      }
    }
    console.log(name, JSON.stringify(summary));
  });
}

test.afterAll(() => {
  if (!process.env.PERF_OUT) return;
  mkdirSync(resolve(process.env.PERF_OUT, '..'), { recursive: true });
  writeFileSync(
    process.env.PERF_OUT,
    JSON.stringify(
      { net: NET, apiMs: API_MS, latency: process.env.PERF_LATENCY ?? 'flat', report },
      null,
      2,
    ),
  );
});
