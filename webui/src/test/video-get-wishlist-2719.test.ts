import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';

const script = readFileSync(resolve(process.cwd(), 'static/video/video-get-modal.js'), 'utf8');

function movieDialog() {
  const doc = document.implementation.createHTMLDocument();
  const api = {} as { VideoGet: { open: (movie: object) => void; close: () => void } };
  const fetch = vi.fn();
  // Run the checked-in modal script against a fresh document for each test.
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function('window', 'document', 'fetch', script)(api, doc, fetch);
  function open(id: number, owned = false) {
    fetch.mockResolvedValueOnce(Response.json({ tmdb_id: id, title: 'Heat', owned }));
    api.VideoGet.open({ kind: 'movie', source: 'tmdb', id });
    return doc.body.lastElementChild!;
  }
  return { open, fetch };
}

describe('movie Get dialog wishlist status (#2719)', () => {
  it('updates the plan with the footer when the lookup resolves', async () => {
    const { open, fetch } = movieDialog();
    const dialog = open(9);
    const lookup = Promise.withResolvers<Response>();
    fetch.mockReturnValueOnce(lookup.promise);
    const plan = dialog.querySelector('[data-vgm-plan]')!;
    const add = dialog.querySelector<HTMLButtonElement>('[data-vgm-wishlist]')!;
    await vi.waitFor(() => expect(plan.textContent).toContain('Ready to get'));
    lookup.resolve(Response.json({ success: true, movies: [9] }));
    await vi.waitFor(() => expect(add.disabled).toBe(true));
    expect(plan.textContent).toContain('On Wishlist');
    expect(plan.textContent).not.toMatch(/add it|wanted/i);
    expect(dialog.querySelector<HTMLButtonElement>('[data-vgm-download]')!.disabled).toBe(false);
  });

  it('keeps the library action for a wishlisted movie that is also owned', async () => {
    const { open, fetch } = movieDialog();
    const dialog = open(9, true);
    fetch.mockResolvedValueOnce(Response.json({ success: true, movies: [9] }));
    await vi.waitFor(() => expect(dialog.textContent).toContain('Library copy'));
    expect(dialog.querySelector('[data-vgm-add-label]')?.textContent).toBe('Re-download');
  });

  it('ignores a previous movie’s late wishlist response', async () => {
    const { open, fetch } = movieDialog();
    open(9);
    const lookup = Promise.withResolvers<Response>();
    fetch.mockReturnValueOnce(lookup.promise);
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(2));
    const dialog = open(10);
    fetch.mockResolvedValueOnce(Response.json({ success: true, movies: [] }));
    await vi.waitFor(() => expect(fetch).toHaveBeenCalledTimes(4));
    lookup.resolve(Response.json({ success: true, movies: [9] }));
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(dialog.querySelector('[data-vgm-plan]')?.textContent).toContain('Ready to get');
    expect(dialog.querySelector<HTMLButtonElement>('[data-vgm-wishlist]')!.disabled).toBe(false);
  });
});
