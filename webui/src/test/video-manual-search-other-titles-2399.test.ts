import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * Other shows in a show's manual search (#2399).
 *
 * The server leaves out releases named for another title and says how many it
 * left out (`other_titles`). The results say so, so an empty list for a show
 * an indexer answered with other shows reads as that and not as "nothing".
 */

const VIEW = readFileSync(resolve(process.cwd(), 'static/video/video-download-view.js'), 'utf8');

interface VD {
  manualSearch: (opts: Record<string, unknown>) => void;
}

let reply: Record<string, unknown> = {};

function load(): VD {
  new Function(VIEW)();
  return (window as unknown as { VideoDownload: VD }).VideoDownload;
}

const flush = () => new Promise((r) => setTimeout(r, 0));
async function settle() {
  for (let i = 0; i < 6; i++) await flush();
}

beforeEach(() => {
  document.body.innerHTML = '';
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      const json = (d: unknown) =>
        Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(d) });
      if (url.startsWith('/api/video/downloads/config')) return json({ download_mode: 'usenet' });
      if (url.startsWith('/api/video/downloads/search/start')) return json(reply);
      return json(null);
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

function open() {
  load().manualSearch({ title: 'Sirens Kiss', scope: 'season', season: 1, tmdbId: 1, year: 2026 });
}
const text = () => document.querySelector('[data-vms-body]')?.textContent || '';

const ROW = {
  title: 'Sirens.Kiss.2026.S01.1080p.WEB-DL',
  accepted: true,
  username: 'indexer',
  quality_label: '1080p',
  size_gb: 30,
  season: 1,
  is_season_pack: true,
};

describe('releases for other titles', () => {
  it('an empty list says how many were left out', async () => {
    reply = { id: null, live: true, complete: true, results: [], other_titles: 4 };
    open();
    await settle();
    expect(text()).toContain('4 releases named for other titles were left out');
  });

  it('a list with results says it in its header', async () => {
    reply = { id: null, live: true, complete: true, results: [ROW], other_titles: 1 };
    open();
    await settle();
    expect(text()).toContain('1 release for another title left out');
  });

  it('says nothing when nothing was left out', async () => {
    reply = { id: null, live: true, complete: true, results: [], other_titles: 0 };
    open();
    await settle();
    expect(text()).toContain('No matching releases found.');
    expect(text()).not.toContain('left out');
  });
});
