import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';

// #2720: the movie Get panel says where the movie stands (ready, on the
// wishlist, downloading, failed, in library) and its actions are buttons.
const script = readFileSync(resolve(process.cwd(), 'static/video/video-get-modal.js'), 'utf8');

function movieDialog(canGet = true) {
  const doc = document.implementation.createHTMLDocument();
  const api = { VideoRequests: { canGet: () => canGet } } as unknown as {
    VideoGet: { open: (movie: object) => void };
  };
  const fetch = vi.fn();
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function('window', 'document', 'fetch', script)(api, doc, fetch);
  function open(state: object, wished = false) {
    fetch.mockResolvedValueOnce(Response.json({ tmdb_id: 9, title: 'Heat', owned: false }));
    fetch.mockResolvedValueOnce(
      Response.json({ success: true, movies: wished ? [9] : [], movie_state: state }),
    );
    api.VideoGet.open({ kind: 'movie', source: 'tmdb', id: 9 });
    return doc.body.lastElementChild!;
  }
  return { open, fetch };
}

describe('movie Get panel (#2720)', () => {
  it('has one button that adds to the wishlist, the footer’s (#3007)', async () => {
    const { open, fetch } = movieDialog();
    const dialog = open({ wish: null, download: null });
    const plan = dialog.querySelector('[data-vgm-plan]')!;
    await vi.waitFor(() => expect(plan.textContent).toContain('Ready to get'));
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    expect(plan.querySelector('button, .vgm-plan-metric')).toBeNull();
    const adds = [...dialog.querySelectorAll('button')].filter((b) =>
      /wishlist/i.test(b.textContent),
    );
    expect(adds).toHaveLength(1);
    fetch.mockResolvedValueOnce(Response.json({ success: true }));
    adds[0].click();
    await vi.waitFor(() => expect(fetch.mock.calls[2]?.[0]).toBe('/api/video/wishlist/add'));
  });

  it('shows download progress', async () => {
    const { open } = movieDialog();
    const dialog = open(
      {
        wish: { status: 'downloading', attempts: 1 },
        download: {
          id: 4,
          status: 'downloading',
          progress: 42.4,
          release_title: 'Heat.1995.1080p',
        },
      },
      true,
    );
    await vi.waitFor(() =>
      expect(dialog.querySelector('[data-vgm-plan]')!.textContent).toContain('Downloading'),
    );
    const bar = dialog.querySelector('[role="progressbar"]')!;
    expect(bar.getAttribute('aria-valuenow')).toBe('42');
    expect(dialog.querySelector('[data-vgm-plan]')!.textContent).toContain('Heat.1995.1080p');
  });

  it('offers Retry on a failed download, and only to a profile that can get movies', async () => {
    const failed = {
      wish: { status: 'failed', attempts: 3 },
      download: { id: 7, status: 'failed', error: 'stalled' },
    };
    const { open, fetch } = movieDialog();
    const dialog = open(failed, true);
    const retry = await vi.waitFor(() => {
      const b = dialog.querySelector<HTMLButtonElement>('[data-vgm-plan-retry]');
      expect(b).not.toBeNull();
      return b!;
    });
    expect(dialog.textContent).toContain('stalled');
    fetch.mockResolvedValueOnce(Response.json({ ok: true, status: 'downloading' }));
    fetch.mockResolvedValueOnce(Response.json({ success: true, movies: [9], movie_state: failed }));
    retry.click();
    await vi.waitFor(() => expect(fetch.mock.calls[2]?.[0]).toBe('/api/video/downloads/retry'));
    expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ id: 7 });

    const member = movieDialog(false).open(failed, true);
    await vi.waitFor(() => expect(member.textContent).toContain('Download failed'));
    expect(member.querySelector('[data-vgm-plan-retry]')).toBeNull();
  });
});
