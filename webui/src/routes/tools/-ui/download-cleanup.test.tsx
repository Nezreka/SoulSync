/**
 * Download cleanup (#2502): the ignore list saves one entry a line; Find is
 * a preview; Recycle asks first and sends only what's ticked; Put back posts
 * the recycled entry.
 */

import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { DownloadCleanupCard } from './download-cleanup';

const fetchMock = vi.fn();
let confirm: ReturnType<typeof vi.fn>;

function answer(body: unknown) {
  return Promise.resolve(new Response(JSON.stringify(body), { status: 200 }));
}

const STATE = {
  ignore: { names: ['SPARKS'], trackers: [], categories: [], hashes: [] },
  recycled: [
    { trash_path: '/dl/.soulsync_recycle/x_Old', original: '/dl/Old', at: 1, size_bytes: 9 },
  ],
};

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal('fetch', fetchMock);
  confirm = vi.fn().mockResolvedValue(true);
  window.showConfirmDialog = confirm as unknown as typeof window.showConfirmDialog;
  window.showToast = vi.fn() as unknown as typeof window.showToast;
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function body(url: string) {
  const call = fetchMock.mock.calls.find((c) => c[0] === url);
  return call ? JSON.parse(String(call[1].body)) : null;
}

describe('download cleanup', () => {
  it('saves the ignore list a line an entry', async () => {
    fetchMock.mockImplementation(() => answer(STATE));
    render(<DownloadCleanupCard />);
    const names = (await screen.findByLabelText('Release names')) as HTMLTextAreaElement;
    await waitFor(() => expect(names.value).toBe('SPARKS'));
    fireEvent.change(names, { target: { value: 'SPARKS\n  GROUP2 \n' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save the ignore list' }));
    await waitFor(() =>
      expect(body('/api/video/repair/download-cleanup/ignore')).toEqual({
        names: ['SPARKS', 'GROUP2'],
        trackers: [],
        categories: [],
        hashes: [],
      }),
    );
  });

  it('finds, then recycles only what is ticked, after asking', async () => {
    fetchMock.mockImplementation((url: string) =>
      url.endsWith('/orphans')
        ? answer({
            items: [
              { path: '/dl/A', name: 'A', folder: '/dl', size_bytes: 10, age_days: 30 },
              { path: '/dl/B', name: 'B', folder: '/dl', size_bytes: 20, age_days: 40 },
            ],
          })
        : url.endsWith('/recycle')
          ? answer({ moved: 1, size_bytes: 20, skipped: [] })
          : answer(STATE),
    );
    render(<DownloadCleanupCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Find' }));
    await screen.findByText('A');
    expect(body('/api/video/repair/download-cleanup/orphans')).toEqual({ older_than_days: 14 });
    // nothing starts ticked
    const b = document.querySelector('[data-orphan="B"] input') as HTMLInputElement;
    expect(b.checked).toBe(false);
    fireEvent.click(b);
    fireEvent.click(screen.getByRole('button', { name: /^Recycle 1/ }));
    await waitFor(() =>
      expect(body('/api/video/repair/download-cleanup/orphans/recycle')).toEqual({
        paths: ['/dl/B'],
        older_than_days: 14,
      }),
    );
    expect(confirm).toHaveBeenCalledOnce();
  });

  it('says why nothing was judged', async () => {
    fetchMock.mockImplementation((url: string) =>
      url.endsWith('/orphans')
        ? answer({
            items: [],
            blocked: "Transmission can't be asked what it has, so nothing was judged.",
          })
        : answer(STATE),
    );
    render(<DownloadCleanupCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Find' }));
    expect(await screen.findByText(/Transmission can't be asked/)).toBeTruthy();
    expect(screen.queryByText(/Nothing orphaned/)).toBeNull();
  });

  it('says which folders were not checked and why', async () => {
    fetchMock.mockImplementation((url: string) =>
      url.endsWith('/orphans')
        ? answer({
            items: [],
            shared: ['/downloads'],
            shared_with: { '/downloads': 'Soulseek' },
            missing: ['Lost.Film'],
          })
        : answer(STATE),
    );
    render(<DownloadCleanupCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Find' }));
    expect(
      await screen.findByText('Not checked: /downloads is shared with Soulseek.'),
    ).toBeTruthy();
    expect(screen.getByText(/Lost.Film is missing its files/)).toBeTruthy();
  });

  it('puts a recycled entry back', async () => {
    fetchMock.mockImplementation((url: string) =>
      url.endsWith('/put-back') ? answer({ success: true }) : answer(STATE),
    );
    render(<DownloadCleanupCard />);
    fireEvent.click(await screen.findByRole('button', { name: 'Put back' }));
    await waitFor(() =>
      expect(body('/api/video/repair/download-cleanup/orphans/put-back')).toEqual({
        trash_path: '/dl/.soulsync_recycle/x_Old',
      }),
    );
  });
});
