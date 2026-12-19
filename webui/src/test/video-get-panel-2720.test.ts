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
  it('offers Add as a real button that keeps the dialog open', async () => {
    const { open, fetch } = movieDialog();
    const dialog = open({ wish: null, download: null });
    const add = await vi.waitFor(() => {
      const b = dialog.querySelector<HTMLButtonElement>('[data-vgm-plan-add]');
      expect(b).not.toBeNull();
      return b!;
    });
    expect(add.tagName).toBe('BUTTON');
    fetch.mockResolvedValueOnce(Response.json({ success: true }));
    fetch.mockResolvedValueOnce(
      Response.json({
        success: true,
        movies: [9],
        movie_state: { wish: { status: 'wanted', attempts: 0 } },
      }),
    );
    add.click();
    await vi.waitFor(() =>
      expect(dialog.querySelector('[data-vgm-plan]')!.textContent).toContain('On Wishlist'),
    );
    expect(fetch.mock.calls[2][0]).toBe('/api/video/wishlist/add');
    expect(dialog.isConnected).toBe(true);
    expect(dialog.querySelector('[data-vgm-plan-add]')).toBeNull();
    expect(dialog.querySelector<HTMLButtonElement>('[data-vgm-wishlist]')!.disabled).toBe(true);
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
    expect(member.querySelector('[data-vgm-plan-add]')).toBeNull();
  });
});
