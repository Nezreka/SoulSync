import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it, vi } from 'vitest';

// #2755: a pack parked under Needs a hand could only be placed one file at a
// time, as a season and an episode. Thibs' Vox Machina pack: matching one
// file left the other eleven behind. a pack is now placed whole.
const script = readFileSync(resolve(process.cwd(), 'static/video/video-import.js'), 'utf8');

const PACK = {
  id: 31,
  title: 'The Legend of Vox Machina',
  kind: 'show',
  scope: 'season',
  season: 1,
  episode: null,
  is_pack: true,
  file: '/dl/Vox/The.Legend.of.Vox.Machina.S01E02.MULTi.VF2.1080p.WEB.H265-FW.mkv',
  reason: 'The pack held 12 episodes but none could be imported',
};

function page(item: object) {
  const doc = document.implementation.createHTMLDocument();
  doc.body.setAttribute('data-video-page', 'video-import');
  doc.body.innerHTML = '<div data-vimp-grid></div>';
  const fetch = vi.fn((url: string) => {
    if (url === '/api/video/import/failed')
      return Promise.resolve(Response.json({ success: true, items: [item] }));
    if (url.startsWith('/api/video/import/folder'))
      return Promise.resolve(Response.json({ success: true, items: [] }));
    if (url.startsWith('/api/video/search'))
      return Promise.resolve(
        Response.json({
          results: [
            { kind: 'show', tmdb_id: 74081, title: 'The Legend of Vox Machina', year: 2022 },
          ],
        }),
      );
    if (url.endsWith('/place-pack')) {
      polls += 1;
      return Promise.resolve(
        Response.json(
          polls === 1
            ? { success: true, state: 'running' }
            : { success: true, state: 'done', imported: 12, failed: 0 },
        ),
      );
    }
    return Promise.resolve(Response.json({ success: true, started: true }, { status: 202 }));
  });
  let polls = 0;
  const toasts: string[] = [];
  const noop = () => 0;
  const fast = (fn: () => void) => setTimeout(fn, 0);
  const toast = (m: string) => toasts.push(m);
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function('document', 'fetch', 'setInterval', 'showToast', 'setTimeout', script)(
    doc,
    fetch,
    noop,
    toast,
    fast,
  );
  if (doc.readyState === 'loading') doc.dispatchEvent(new Event('DOMContentLoaded'));
  return { doc, fetch, toasts };
}

async function openPlace(doc: Document) {
  const place = await vi.waitFor(() => {
    const b = doc.querySelector<HTMLButtonElement>('[data-vimp-place]');
    expect(b).not.toBeNull();
    return b!;
  });
  place.click();
  const pick = await vi.waitFor(() => {
    const b = doc.querySelector<HTMLButtonElement>('[data-vimp-pick="0"]');
    expect(b).not.toBeNull();
    return b!;
  });
  pick.click();
}

describe('Needs a hand: place a whole pack (#2755)', () => {
  it('opens a pack on Whole pack and sends every file to its episode', async () => {
    const { doc, fetch, toasts } = page(PACK);
    await openPlace(doc);
    const tab = doc.querySelector<HTMLElement>('[data-vimp-kind="pack"]')!;
    expect(tab.style.display).toBe('');
    expect(tab.classList.contains('vimp-kindtab--on')).toBe(true);
    // no episode to pick: the files say which they are
    const ep = doc.querySelector('[data-vimp-episode]')!.closest<HTMLElement>('label')!;
    expect(ep.style.display).toBe('none');
    const go = doc.querySelector<HTMLButtonElement>('[data-vimp-confirm]')!;
    expect(go.textContent).toBe('Place pack');
    expect(go.disabled).toBe(false);
    go.click();
    await vi.waitFor(() =>
      expect(fetch.mock.calls.some((c) => c[0] === '/api/video/import/31/place')).toBe(true),
    );
    const call = fetch.mock.calls.find((c) => c[0] === '/api/video/import/31/place')!;
    const body = JSON.parse((call as unknown as [string, { body: string }])[1].body);
    expect(body).toEqual({
      scope: 'pack',
      media_id: 74081,
      title: 'The Legend of Vox Machina',
      year: 2022,
      season: 1,
    });
    // it runs on the server: the modal follows it to the outcome
    await vi.waitFor(() =>
      expect(toasts).toContain('Placed 12 episodes of “The Legend of Vox Machina”'),
    );
    expect(fetch.mock.calls.filter((c) => c[0] === '/api/video/import/31/place-pack').length).toBe(
      2,
    );
    expect(doc.querySelector('[data-vimp-modal]')).toBeNull();
  });

  it('a single file is never offered as a pack', async () => {
    const { doc } = page({ ...PACK, is_pack: false, scope: 'episode', episode: 2 });
    await openPlace(doc);
    const tab = doc.querySelector<HTMLElement>('[data-vimp-kind="pack"]')!;
    expect(tab.style.display).toBe('none');
    expect(doc.querySelector('[data-vimp-confirm]')!.textContent).toBe('Place file');
  });
});
