import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const script = readFileSync(resolve(process.cwd(), 'static/video/video-get-modal.js'), 'utf8');

const show = {
  tmdb_id: 95396,
  title: 'Severance',
  status: 'Returning Series',
  seasons: [
    {
      season_number: 1,
      episodes: [
        { episode_number: 1, title: 'Good News', air_date: '2022-02-18' },
        { episode_number: 2, title: 'Half Loop', air_date: '2022-02-18' },
      ],
    },
  ],
};

async function dialog() {
  const doc = document.implementation.createHTMLDocument();
  const api = {} as { VideoGet: { open: (title: object) => void } };
  const posts: Array<{ url: string; body: Record<string, unknown> }> = [];
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    if (init?.method === 'POST' && url.endsWith('/add'))
      posts.push({ url, body: JSON.parse(String(init.body)) });
    return Promise.resolve(
      Response.json(url.includes('/detail/') ? show : { success: true, results: {}, episodes: [] }),
    );
  });
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function('window', 'document', 'fetch', script)(api, doc, fetch);
  api.VideoGet.open({ kind: 'show', source: 'library', id: 4 });
  const box = await vi.waitFor(() => {
    const el = doc.querySelector<HTMLInputElement>('[data-vgm-add-watch]');
    expect(el).not.toBeNull();
    return el!;
  });
  const add = doc.querySelector<HTMLButtonElement>('[data-vgm-wishlist]')!;
  const label = () => doc.querySelector('[data-vgm-add-label]')!.textContent;
  const tick = (el: HTMLInputElement, on: boolean) => {
    el.checked = on;
    el.dispatchEvent(new Event('change', { bubbles: true }));
  };
  const pickNone = () =>
    doc.querySelectorAll<HTMLInputElement>('[data-vgm-ep]').forEach((cb) => tick(cb, false));
  return { doc, box, add, label, posts, tick, pickNone };
}

describe('the show dialog: wishlist, watchlist or both (#3082)', () => {
  it('both, as it was', async () => {
    const { add, label, posts } = await dialog();
    expect(label()).toBe('+ Add 2 to Wishlist');
    add.click();
    await vi.waitFor(() => expect(posts).toHaveLength(2));
    expect(posts.map((p) => p.url)).toEqual([
      '/api/video/watchlist/add',
      '/api/video/wishlist/add',
    ]);
    expect(posts[1].body).not.toHaveProperty('watch');
  });

  it('only what was picked: the server is told, so it remembers', async () => {
    const { doc, box, add, posts, tick } = await dialog();
    tick(box, false);
    expect(doc.querySelector('[data-vgm-follow-says]')!.textContent).toBe(
      'You only get the episodes you pick here.',
    );
    add.click();
    await vi.waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toBe('/api/video/wishlist/add');
    expect(posts[0].body.watch).toBe(false);
  });

  it('only what comes next: nothing picked, nothing wishlisted', async () => {
    const { box, add, label, posts, tick, pickNone } = await dialog();
    pickNone();
    expect(label()).toBe('Only watch for new episodes');
    expect(add.disabled).toBe(false);
    tick(box, false);
    expect(add.disabled).toBe(true);
    tick(box, true);
    add.click();
    await vi.waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].url).toBe('/api/video/watchlist/add');
  });
});
