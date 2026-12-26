import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * #3025: a server that refuses the page's address answers the first request
 * and drops the connection right after. socket.io took that for a connection
 * and began again at one second, so an open tab asked once a second for good.
 * run on the socket.io the page ships, only the network is made up.
 */
const read = (path: string) => readFileSync(resolve(process.cwd(), path), 'utf8');
const CLIENT = read('static/vendor/socket.io.min.js');
const SLOW_DOWN = extractFunction('_slowDownWhenRefused', read('static/core.js'));

let opened: number[];
let welcome: boolean;

/** the first request opens a session, the next is refused or let in */
class Request {
  readyState = 0;
  status = 0;
  responseText = '';
  onreadystatechange: (() => void) | null = null;
  private url = '';
  private method = '';
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  setRequestHeader() {}
  setDisableHeaderCheck() {}
  abort() {}
  send() {
    const first = !this.url.includes('sid=');
    if (first) opened.push(Date.now());
    // let in: the hello of the server, then a poll that stays open
    if (!first && welcome && this.method === 'GET' && this.url.includes('hello')) return;
    const answer = first
      ? [200, '0{"sid":"a","upgrades":[],"pingInterval":25000,"pingTimeout":20000}']
      : welcome
        ? [200, this.method === 'POST' ? 'ok' : '40{"sid":"b"}']
        : [400, '"Not an accepted origin."'];
    setTimeout(() => {
      this.readyState = 4;
      [this.status, this.responseText] = answer as [number, string];
      this.onreadystatechange?.();
    }, 5);
  }
}

// oxlint-disable-next-line typescript/no-explicit-any -- the page's own socket.io
type Live = any;

function connect(slowDown: boolean): Live {
  const scope: Record<string, unknown> = {};
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function('exports', 'module', 'define', `${CLIENT}`).call(
    scope,
    undefined,
    undefined,
    undefined,
  );
  const io = (scope.io ?? (globalThis as Record<string, unknown>).io) as (o: object) => Live;
  const live = io({
    transports: ['polling'],
    reconnectionDelay: 1000,
    reconnectionDelayMax: 10000,
    randomizationFactor: 0,
    forceNew: true,
  });
  if (slowDown)
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    (new Function(`${SLOW_DOWN}\nreturn _slowDownWhenRefused;`)() as (l: Live) => void)(live);
  return live;
}

describe('a page the server refuses', () => {
  beforeEach(() => {
    opened = [];
    welcome = false;
    vi.useFakeTimers();
    vi.stubGlobal('XMLHttpRequest', Request);
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('asks less and less often, a minute apart in the end', async () => {
    const live = connect(true);
    await vi.advanceTimersByTimeAsync(5 * 60_000);
    live.close();
    const gaps = opened.slice(1).map((at, i) => Math.round((at - opened[i]) / 1000));
    expect(gaps.slice(0, 8)).toEqual([1, 2, 4, 8, 16, 32, 60, 60]);
  });

  it('asked every second before', async () => {
    const live = connect(false);
    await vi.advanceTimersByTimeAsync(60_000);
    live.close();
    expect(opened.length).toBeGreaterThan(50);
  });

  it('starts over at one second once it was let in', async () => {
    const live = connect(true);
    await vi.advanceTimersByTimeAsync(20_000);
    expect(live.io.reconnectionDelay()).toBeGreaterThan(4000);
    welcome = true;
    await vi.advanceTimersByTimeAsync(20_000);
    expect(live.connected).toBe(true);
    expect(live.io.reconnectionDelay()).toBe(1000);
    expect(live.io.reconnectionDelayMax()).toBe(10000);
    live.close();
  });

  it('is wired up where the page connects', () => {
    expect(extractFunction('initializeWebSocket', read('static/core.js'))).toContain(
      '_slowDownWhenRefused(socket)',
    );
  });
});
