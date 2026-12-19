import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { extractFunction, extractVar } from './vanilla-extract';

/**
 * #2715: a request's poster and title open the title's page; #2716: each
 * season badge opens that season. real links (a new tab works), opened in
 * place on a plain click, and Back lands on the same card.
 */

const REQ = readFileSync(resolve(process.cwd(), 'static/video/video-requests.js'), 'utf8');
const DETAIL = readFileSync(resolve(process.cwd(), 'static/video/video-detail.js'), 'utf8');
const SIDE = readFileSync(resolve(process.cwd(), 'static/video/video-side.js'), 'utf8');

function seasons() {
  const body = [
    extractVar('MONITOR_LABELS', REQ),
    extractFunction('esc', REQ),
    extractFunction('detailHref', REQ),
    extractFunction('seasonLink', REQ),
    extractFunction('seasonsHtml', REQ),
  ].join('\n');
  return new Function(`${body}\nreturn { seasonsHtml, detailHref };`)() as {
    seasonsHtml: (g: Record<string, unknown>) => string;
    detailHref: (g: Record<string, unknown>, season: number | null) => string | null;
  };
}

describe('request links (#2715 #2716)', () => {
  it("links a movie and a show to their pages, an episode to its show's season", () => {
    const { detailHref } = seasons();
    expect(detailHref({ kind: 'movie', tmdb_id: 603 }, null)).toBe('/video-detail/tmdb/movie/603');
    expect(detailHref({ kind: 'show', tmdb_id: 42 }, 4)).toBe(
      '/video-detail/tmdb/show/42?season=4',
    );
    expect(detailHref({ kind: 'episode', tmdb_id: 42 }, 2)).toBe(
      '/video-detail/tmdb/show/42?season=2',
    );
    // nothing to open: a YouTube request, or no TMDB id
    expect(detailHref({ kind: 'youtube', tmdb_id: 1 }, null)).toBeNull();
    expect(detailHref({ kind: 'movie' }, null)).toBeNull();
  });

  it('makes each season badge a link to that season, named for a screen reader', () => {
    const { seasonsHtml } = seasons();
    const html = seasonsHtml({
      kind: 'show',
      tmdb_id: 42,
      title: 'Dance Moms',
      requested_seasons: [0, 4],
    });
    const box = document.createElement('div');
    box.innerHTML = html;
    const links = [...box.querySelectorAll('a')];
    expect(links.map((a) => a.getAttribute('href'))).toEqual([
      '/video-detail/tmdb/show/42?season=0',
      '/video-detail/tmdb/show/42?season=4',
    ]);
    expect(links[1].getAttribute('aria-label')).toBe('View Dance Moms season 4');
    expect(links[0].getAttribute('aria-label')).toBe('View Dance Moms specials');
    expect(links[1].textContent).toBe('4');
  });

  it('opens in place on a plain click, leaves a modified click to the browser, and returns to the card', () => {
    expect(REQ).toContain("var open = e.target.closest('[data-vreq-open]')");
    expect(REQ).toContain('e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;');
    expect(REQ).toContain('state.returnTo = og.key;');
    expect(REQ).toContain("back.scrollIntoView({ block: 'center' })");
  });

  it('the show page selects the asked season, from the link or the address', () => {
    expect(DETAIL).toContain('if (asked != null && seasonByNum(asked)) selectedSeason = asked;');
    expect(DETAIL).toContain("new URLSearchParams(window.location.search).get('season')");
    expect(SIDE).toContain("'?season=' + (+d.season)");
  });
});
