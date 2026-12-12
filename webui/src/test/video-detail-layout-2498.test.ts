/**
 * #2498: a profile's movie and show page layout. The page's roots carry the
 * choices (the css reads them), picking a look sends that look, and a single
 * part sent on its own makes the layout the profile's own mix. Real
 * functions lifted out of video-detail.js.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-detail.js'), 'utf8').replace(
  /\r\n/g,
  '\n',
);
const CSS = readFileSync(resolve(process.cwd(), 'static/video/video-side.css'), 'utf8');

type Api = {
  applyLayout: () => void;
  onLayoutClick: (e: { target: Element; preventDefault: () => void }) => boolean;
  set: (layout: unknown, kind: string) => void;
};

function load(): Api {
  const names = [
    'layoutFor',
    'applyLayout',
    'saveLayout',
    'layoutPanel',
    'renderLayoutPanel',
    'toggleLayoutPanel',
    'closeLayoutPanel',
    'onLayoutClick',
  ];
  const vars = /var LAYOUT_PARTS = [\s\S]*?var pageLayout = null;/.exec(JS);
  if (!vars) throw new Error('layout vars not found');
  const body = [
    "var currentKind = 'movie';",
    "function root() { return document.querySelector('[data-video-detail=\"' + currentKind + '\"]'); }",
    vars[0],
    ...names.map((n) => extractFunction(n, JS)),
    'return { applyLayout: applyLayout, onLayoutClick: onLayoutClick,',
    '  set: function (l, k) { pageLayout = l; currentKind = k; } };',
  ].join('\n');
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(body)() as Api;
}

describe('the page layout (#2498)', () => {
  let api: Api;
  let sent: unknown[];
  beforeEach(() => {
    document.body.innerHTML =
      '<div class="vd-page" data-video-detail="movie"><button data-vd-customize></button></div>' +
      '<div class="vd-page" data-video-detail="show"></div>';
    sent = [];
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init?: RequestInit) => {
        if (init?.body) sent.push(JSON.parse(String(init.body)));
        return Promise.resolve({ ok: true, json: () => Promise.resolve({}) } as Response);
      }),
    );
    api = load();
  });
  afterEach(() => vi.unstubAllGlobals());

  const attrs = (kind: string) => {
    const el = document.querySelector(`[data-video-detail="${kind}"]`) as HTMLElement;
    return {
      layout: el.dataset.vdLayout,
      backdrop: el.dataset.vdBackdropSize,
      overview: el.dataset.vdOverviewMode,
      details: el.dataset.vdDetails,
    };
  };

  it('is the page as it always was until the profile picks', () => {
    api.applyLayout();
    expect(attrs('movie')).toEqual({
      layout: 'standard',
      backdrop: 'tall',
      overview: 'clamped',
      details: 'shown',
    });
  });

  it('puts each kind on its own root', () => {
    api.set(
      {
        movie: {
          layout: 'compact',
          backdrop: 'short',
          title: 'small',
          overview: 'hidden',
          details: 'hidden',
        },
        show: {
          layout: 'standard',
          backdrop: 'tall',
          title: 'large',
          overview: 'clamped',
          details: 'shown',
        },
      },
      'movie',
    );
    api.applyLayout();
    expect(attrs('movie').backdrop).toBe('short');
    expect(attrs('show').backdrop).toBe('tall');
  });

  it('opens a panel, sends a look as a look and a part as the profile’s own mix', () => {
    api.set(null, 'movie');
    const ev = (el: Element) => ({ target: el, preventDefault: () => {} });
    expect(api.onLayoutClick(ev(document.querySelector('[data-vd-customize]')!))).toBe(true);
    const compact = document.querySelector('[data-vd-layout-preset="compact"]')!;
    api.onLayoutClick(ev(compact));
    expect(sent[0]).toEqual({ movie: { layout: 'compact' } });
    expect(attrs('movie').layout).toBe('compact');
    const story = document.querySelector(
      '[data-vd-layout-part="overview"][data-vd-layout-value="full"]',
    )!;
    api.onLayoutClick(ev(story));
    expect(sent[1]).toEqual({ movie: { overview: 'full' } });
    expect(attrs('movie')).toMatchObject({ layout: 'custom', overview: 'full', backdrop: 'short' });
  });

  it('a mix that lands back on a look is that look', () => {
    api.set(null, 'movie');
    const ev = (el: Element) => ({ target: el, preventDefault: () => {} });
    api.onLayoutClick(ev(document.querySelector('[data-vd-customize]')!));
    const part = (k: string, v: string) =>
      document.querySelector(`[data-vd-layout-part="${k}"][data-vd-layout-value="${v}"]`)!;
    api.onLayoutClick(ev(part('overview', 'full')));
    expect(attrs('movie').layout).toBe('custom');
    api.onLayoutClick(ev(part('overview', 'clamped')));
    expect(attrs('movie').layout).toBe('standard');
  });

  it('opens the panel under the button, fixed to the screen', () => {
    api.set(null, 'movie');
    const btn = document.querySelector('[data-vd-customize]') as HTMLElement;
    btn.getBoundingClientRect = () => ({ bottom: 40, right: 900 }) as DOMRect;
    api.onLayoutClick({ target: btn, preventDefault: () => {} });
    const panel = document.querySelector('[data-vd-layout-panel]') as HTMLElement;
    expect(panel.hidden).toBe(false);
    expect(panel.style.top).toBe('48px');
  });

  it('never hides the subtitles or the admin essentials', () => {
    const rule = /\.vd-page\[data-vd-details="hidden"\][^{]*\{ display: none; \}/.exec(CSS);
    expect(rule?.[0]).toBeTruthy();
    expect(rule?.[0]).not.toContain('vd-subs');
    expect(rule?.[0]).not.toContain('vd-essentials');
  });

  it('the css reads every choice', () => {
    for (const sel of [
      '[data-vd-backdrop-size="short"]',
      '[data-vd-title-size="small"]',
      '[data-vd-overview-mode="hidden"]',
      '[data-vd-details="hidden"]',
    ])
      expect(CSS).toContain(sel);
  });
});
