/**
 * Browser errors go to the server's log: window errors, unhandled
 * rejections and the router's error boundary, once each, no more than 10 a
 * minute, never a query string or a hash.
 */

import { render, waitFor } from '@testing-library/react';
import { createElement } from 'react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { DefaultErrorComponent } from '@/app/router';
import { HttpResponse, http, server } from '@/test/msw';

import {
  buildReport,
  cutStack,
  installErrorReporting,
  resetErrorReporting,
  sendReport,
  stripQueries,
  uninstallErrorReporting,
} from './error-reporting';

let posts: Record<string, unknown>[];

beforeEach(() => {
  resetErrorReporting();
  posts = [];
  server.use(
    http.post('*/api/help/client-errors', async ({ request }) => {
      posts.push((await request.json()) as Record<string, unknown>);
      return HttpResponse.json({ success: true, logged: true }, { status: 202 });
    }),
  );
  window.history.replaceState(null, '', '/library?token=secret123#frag');
});

afterEach(() => {
  uninstallErrorReporting();
  window.history.replaceState(null, '', '/');
});

describe('what goes', () => {
  it('the kind, the message, the stack and the path, no query or hash anywhere', () => {
    const err = new TypeError('fetch /api/x?api_key=abc failed');
    err.stack =
      'TypeError: fetch /api/x?api_key=abc failed\n    at f (http://h:8008/static/app.js?v=9&token=zz:1:2)';
    const r = buildReport('error', err, 'http://h:8008/static/app.js?v=9:1:2');
    expect(r).toEqual({
      kind: 'error',
      message: 'TypeError: fetch /api/x failed',
      stack: 'TypeError: fetch /api/x failed\n    at f (http://h:8008/static/app.js:1:2)',
      page: '/library',
      source: 'http://h:8008/static/app.js:1:2',
    });
    expect(JSON.stringify(r)).not.toMatch(/secret123|frag|api_key|token=/);
  });

  it('noise the user caused or the browser hides is left out', () => {
    expect(buildReport('error', 'Script error.')).toBeNull();
    expect(buildReport('rejection', new DOMException('aborted', 'AbortError'))).toBeNull();
    expect(
      buildReport('error', 'ResizeObserver loop completed with undelivered notifications.'),
    ).toBeNull();
    expect(buildReport('error', '')).toBeNull();
  });

  it('a stack is cut to 15 frames', () => {
    const stack = [
      'Error: x',
      ...Array.from({ length: 30 }, (_, i) => `    at f${i} (a.js:${i}:1)`),
    ].join('\n');
    const cut = cutStack(stack);
    expect(cut.match(/ at f/g)).toHaveLength(15);
    expect(cut).toContain('15 more frames left out');
  });

  it('stripQueries', () => {
    expect(stripQueries('see https://h/p?x=1#y and /api/a?b=c')).toBe('see https://h/p and /api/a');
  });
});

describe('how often', () => {
  it('the same error once in 5 minutes, then again', async () => {
    const r = buildReport('error', new Error('same'));
    expect(sendReport(r, 1_000)).toBe(true);
    expect(sendReport(r, 2_000)).toBe(false);
    expect(sendReport(r, 1_000 + 5 * 60_000)).toBe(true);
    await waitFor(() => expect(posts).toHaveLength(2));
  });

  it('no more than 10 a minute', () => {
    const sent = Array.from({ length: 12 }, (_, i) =>
      sendReport(buildReport('error', new Error(`err ${i}`)), 10_000 + i),
    );
    expect(sent.filter(Boolean)).toHaveLength(10);
    expect(sendReport(buildReport('error', new Error('later')), 10_000 + 61_000)).toBe(true);
  });
});

describe('where it comes from', () => {
  it('a window error and an unhandled rejection', async () => {
    installErrorReporting();
    // message only: an event carrying an Error is one vitest itself reports as uncaught
    window.dispatchEvent(new ErrorEvent('error', { message: 'boom', filename: 'a.js', lineno: 3 }));
    const rejection = new Event('unhandledrejection') as Event & { reason?: unknown };
    rejection.reason = new Error('nobody caught me');
    window.dispatchEvent(rejection);
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0]).toMatchObject({
      kind: 'error',
      message: 'boom',
      page: '/library',
      source: 'a.js:3:0',
    });
    expect(posts[1]).toMatchObject({ kind: 'rejection', message: 'Error: nobody caught me' });
  });

  it('nothing before it is installed, and once only', async () => {
    window.dispatchEvent(new ErrorEvent('error', { message: 'early' }));
    installErrorReporting();
    installErrorReporting();
    window.dispatchEvent(new ErrorEvent('error', { message: 'late' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].message).toBe('late');
  });

  it("the router's error boundary reports what it caught", async () => {
    render(createElement(DefaultErrorComponent, { error: new Error('render blew up') }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toMatchObject({
      kind: 'react',
      message: 'Error: render blew up',
      page: '/library',
    });
  });
});
