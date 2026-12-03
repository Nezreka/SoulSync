/** Coming from Lidarr: look, pick folders (read-only by default) and artists, bring it in */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { LidarrImport } from './library-lidarr-import';

const PREVIEW = {
  success: true,
  roots: [
    { lidarr_path: '/music', name: 'Music', artists: 120, visible: true, already_added: false },
    { lidarr_path: '/data/other', name: 'Other', artists: 3, visible: false, already_added: false },
    { lidarr_path: '/library', name: 'Mine', artists: 9, visible: true, already_added: true },
  ],
  artists: { total: 140, monitored: 100, with_mbid: 139, sample: [] },
  missing_albums: 42,
};

afterEach(() => vi.unstubAllGlobals());

function server(apply: unknown) {
  const bodies: { url: string; body: unknown }[] = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      bodies.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      const data = url.endsWith('/preview') ? PREVIEW : apply;
      return { json: async () => data } as Response;
    }),
  );
  return bodies;
}

describe('Coming from Lidarr', () => {
  it('picks what SoulSync can see and hasn’t got, read-only, and brings it in', async () => {
    const bodies = server({
      success: true,
      folders: { added: [{ path: '/music', read_only: true, new: true }], refused: [] },
      artists: { added: 98, already: 2 },
      scan: true,
    });
    render(<LidarrImport />);
    fireEvent.click(screen.getByRole('button', { name: 'Look at Lidarr' }));
    await waitFor(() =>
      expect(document.getElementById('lidarr-import')!.textContent).toContain('monitored albums'),
    );
    const add = (path: string) =>
      document.querySelector<HTMLInputElement>(`[data-lidarr-root="${path}"]`)!;
    // visible and new: on; not visible: off until a path is typed; already added: off
    expect(add('/music').checked).toBe(true);
    expect(add('/data/other').checked).toBe(false);
    expect(add('/library').checked).toBe(false);
    expect(screen.getByRole('switch', { name: 'Read-only: Music' })).toBeChecked();
    // the docker case: say where soulsync sees it
    fireEvent.click(add('/data/other'));
    fireEvent.change(screen.getByRole('textbox', { name: 'Where SoulSync sees Other' }), {
      target: { value: ' /mnt/other ' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Bring it in' }));
    await waitFor(() => expect(screen.getByRole('status').textContent).toContain('98 artist(s)'));
    expect(screen.getByRole('status').textContent).toContain('scanning now');
    const apply = bodies.find((b) => b.url.endsWith('/apply'))!;
    expect(apply.body).toEqual({
      folders: [
        { path: '/music', read_only: true },
        { path: '/mnt/other', read_only: true },
      ],
      artists: 'monitored',
    });
  });

  it('says what Lidarr answered when it can’t be read', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          ({
            json: async () => ({ success: false, error: 'Lidarr refused the API key.' }),
          }) as Response,
      ),
    );
    render(<LidarrImport />);
    fireEvent.click(screen.getByRole('button', { name: 'Look at Lidarr' }));
    await waitFor(() =>
      expect(screen.getByRole('status').textContent).toBe('Lidarr refused the API key.'),
    );
  });
});
