import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * Manual search, season packs (#2395).
 *
 * Thibs: "When you do a manual search, season packs doesn't show metadata
 * (quality, tracker, codec)". A single release's card has a spec line (source,
 * codec, audio, tracker, group) and #2261 fills the gaps from the name. A pack
 * card had none of it: just a resolution read raw and the size.
 *
 * The real video-download-view.js runs here, in jsdom, against a stubbed fetch.
 */

const VIEW = readFileSync(resolve(process.cwd(), 'static/video/video-download-view.js'), 'utf8');

type Row = Record<string, unknown>;
let rows: Row[] = [];

interface VD {
  manualSearch: (opts: Record<string, unknown>) => void;
}

function load(): VD {
  new Function(VIEW)();
  return (window as unknown as { VideoDownload: VD }).VideoDownload;
}

const flush = () => new Promise((r) => setTimeout(r, 0));
async function settle() {
  for (let i = 0; i < 6; i++) await flush();
}

beforeEach(() => {
  rows = [];
  document.body.innerHTML = '';
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      const json = (d: unknown) =>
        Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(d) });
      if (url.startsWith('/api/video/downloads/config')) return json({ download_mode: 'torrent' });
      if (url.startsWith('/api/video/downloads/search/start')) {
        return json({ id: null, live: true, complete: true, results: rows });
      }
      return json(null);
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  document.body.innerHTML = '';
});

const PACK: Row = {
  title: 'Sirens.Kiss.S01.1080p.WEB-DL.DDP5.1.H.264-GRP',
  resolution: '1080p',
  source: 'web-dl',
  codec: 'h264',
  audio: 'ddp5.1',
  hdr: null,
  group: 'GRP',
  size_gb: 12.3,
  size_bytes: 12.3 * 1024 ** 3,
  seeders: 42,
  username: 'YggTorrent',
  accepted: true,
  is_season_pack: true,
  season: 1,
  episode: null,
  files: [],
};

async function search(results: Row[]) {
  rows = results;
  load().manualSearch({ title: 'Sirens Kiss', scope: 'season', season: 1, mediaId: 5 });
  await settle();
}

describe('a season pack in manual search', () => {
  it('says its source, codec, audio, tracker and group like a single release', async () => {
    await search([PACK]);
    const card = document.querySelector('.vdl-pack') as HTMLElement;
    expect(card).not.toBeNull();
    const spec = card.querySelector('.vdl-pack-spec')?.textContent || '';
    for (const bit of ['WEB-DL', 'H264', 'DDP5.1', 'YggTorrent', 'GRP']) {
      expect(spec).toContain(bit);
    }
    // the head already says the size, the spec line doesn't say it twice
    expect(spec).not.toContain('GB');
  });

  it('reads the quality from the name when the indexer left it out', async () => {
    await search([
      {
        ...PACK,
        title: 'Sirens.Kiss.S01.2160p.WEB.x265.Atmos-GRP',
        resolution: null,
        codec: null,
        audio: null,
        source: null,
      },
    ]);
    const card = document.querySelector('.vdl-pack') as HTMLElement;
    expect(card.querySelector('.vdl-r-q')?.textContent).toBe('4K');
    const spec = card.querySelector('.vdl-pack-spec')?.textContent || '';
    expect(spec).toContain('HEVC');
    expect(spec).toContain('ATMOS');
  });

  it('a single release keeps its spec line, size and all', async () => {
    await search([
      {
        ...PACK,
        title: 'Sirens.Kiss.S01E02.1080p.WEB-DL.H.264-GRP',
        is_season_pack: false,
        episode: 2,
      },
    ]);
    const l2 = document.querySelector('.vdl-res:not(.vdl-pack) .vdl-r-l2')?.textContent || '';
    expect(l2).toContain('YggTorrent');
    expect(l2).toContain('12.3 GB');
  });
});
