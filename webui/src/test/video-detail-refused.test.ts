import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * A refused title says why.
 *
 * A member opening a title their profile can't have (its whole kind off, or
 * over their rating cap) got "This show isn't in your library any more", as
 * if it had been deleted. The server answers a refusal with a 403 and says
 * which; the page now reads it and says that instead, with no Try again
 * (trying again can't change a refusal).
 */

const SRC = readFileSync(resolve(process.cwd(), 'static/video/video-detail.js'), 'utf8');

type Refusal = { message?: string; restricted?: boolean };

// read inside each test, so a page without them fails test by test
function loadErrorText(noun: string, why: string, refusal?: Refusal): string {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const f = new Function(`${extractFunction('loadErrorText', SRC)}\nreturn loadErrorText;`)() as (
    n: string,
    w: string,
    r?: Refusal,
  ) => string;
  return f(noun, why, refusal);
}

function detailAnswer(r: { ok: boolean; status: number; json: () => Promise<unknown> }): unknown {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const f = new Function(`${extractFunction('detailAnswer', SRC)}\nreturn detailAnswer;`)() as (
    x: typeof r,
  ) => unknown;
  return f(r);
}

function answer(status: number, body: unknown) {
  return { ok: status < 300, status, json: () => Promise.resolve(body) };
}

describe('a refused title says why', () => {
  it('uses the server’s own words when a whole kind is off', () => {
    const text = loadErrorText('show', 'refused', {
      message: "TV shows isn't part of your profile. Ask an admin if you'd like it.",
    });
    expect(text).toBe("TV shows isn't part of your profile. Ask an admin if you'd like it.");
  });

  it('names the rating when the title is over the cap', () => {
    expect(loadErrorText('movie', 'refused', { restricted: true })).toMatch(
      /rated above what your profile allows/,
    );
  });

  it('never reads as gone', () => {
    for (const r of [{}, { restricted: true }, { message: 'Anime isn’t part of your profile.' }]) {
      expect(loadErrorText('show', 'refused', r)).not.toMatch(/library any more/);
    }
  });

  it('keeps the old words for a title that really is gone, and for offline', () => {
    expect(loadErrorText('show', 'gone')).toMatch(/isn.t in your library any more/);
    expect(loadErrorText('movie', 'offline')).toMatch(/couldn.t reach the server/);
    expect(loadErrorText('channel', 'gone')).toMatch(/YouTube didn.t return this channel/);
  });
});

describe('the loaders tell a refusal from a missing title', () => {
  it('reads a 403 body as a refusal and a 404 as nothing', async () => {
    const body = {
      error: 'not_allowed',
      permission: 'tv.access',
      message: 'TV shows isn’t part of your profile.',
    };
    expect(await detailAnswer(answer(403, body))).toEqual({ _refused: body });
    expect(await detailAnswer(answer(404, { error: 'not found' }))).toBeNull();
    expect(await detailAnswer(answer(200, { id: 3 }))).toEqual({ id: 3 });
  });

  it('a 403 with no json body is still a refusal', async () => {
    const broken = { ok: false, status: 403, json: () => Promise.reject(new Error('not json')) };
    expect(await detailAnswer(broken)).toEqual({ _refused: {} });
  });

  it('both detail loaders go through it and show the refusal', () => {
    for (const fn of ['loadMovie', 'loadShow']) {
      const body = extractFunction(fn, SRC);
      expect(body, `${fn} reads its answer with detailAnswer`).toContain('.then(detailAnswer)');
      expect(body, `${fn} shows a refusal`).toMatch(
        /d\._refused\)[^\n]*showLoadError\('(movie|show)', 'refused'/,
      );
    }
  });

  it('a refusal page says why and has no Try again button', () => {
    const host = document.createElement('div');
    host.innerHTML =
      '<div class="vd-page"><h1 data-vd-title></h1><p data-vd-overview></p>' +
      '<div data-vd-actions></div><div data-vd-library-panel></div></div>';
    (globalThis as Record<string, unknown>).__refusedHost = host;
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    const show = new Function(
      `function esc(s) { return String(s == null ? '' : s); }
       function q(sel) { return globalThis.__refusedHost.querySelector(sel); }
       function root() { return globalThis.__refusedHost.querySelector('.vd-page'); }
       function setText(sel, t) { var n = q(sel); if (n) n.textContent = t || ''; }
       function showLoading() {}
       function renderOverview(t) { q('[data-vd-overview]').textContent = t; }
       ${extractFunction('loadErrorText', SRC)}
       ${extractFunction('showLoadError', SRC)}
       return showLoadError;`,
    )() as (n: string, w: string, u: string | null, r?: Refusal) => void;
    show('show', 'refused', null, {
      message: "Anime isn't part of your profile. Ask an admin if you'd like it.",
    });
    expect(host.querySelector('[data-vd-overview]')?.textContent).toBe(
      "Anime isn't part of your profile. Ask an admin if you'd like it.",
    );
    expect(host.querySelector('[data-vd-act="retry-load"]')).toBeNull();
    show('show', 'gone', null);
    expect(host.querySelector('[data-vd-act="retry-load"]')).not.toBeNull();
  });
});
