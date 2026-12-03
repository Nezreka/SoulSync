/** Download clients: more than one client, and which library goes where (#2336) */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  DownloadClients,
  newClientId,
  routeFieldsFor,
  routeSummary,
  shownLibraries,
  type Client,
  type LibraryRouting,
} from './download-clients';

const TORRENT: Client[] = [
  {
    id: 'default',
    name: 'Default (qbittorrent)',
    type: 'qbittorrent',
    url: 'http://qbit:8080',
    is_default: true,
  },
  {
    id: 'deluge-4k',
    name: '4K Deluge',
    type: 'deluge',
    url: 'http://deluge:8112',
    has_password: true,
  },
];
const USENET: Client[] = [
  {
    id: 'default',
    name: 'Default (sabnzbd)',
    type: 'sabnzbd',
    url: 'http://sab:8080',
    is_default: true,
  },
];
const LIBS: LibraryRouting[] = [
  { key: 'movies', name: 'Movies', overrides: {} },
  { key: 'tv', name: 'TV Shows', overrides: { torrent_category: 'tv' } },
  { key: 'music', name: 'Music', overrides: {} },
  { key: 'audiobooks', name: 'Audiobooks', overrides: {} },
  { key: 'video_library:2', name: 'Movies 4K', overrides: { torrent_client_id: 'deluge-4k' } },
];

describe('the helpers', () => {
  it('names a new client after itself, uniquely', () => {
    expect(newClientId('4K Deluge', [])).toBe('4k-deluge');
    expect(newClientId('4K Deluge', ['4k-deluge'])).toBe('4k-deluge-2');
    expect(newClientId('Default', [])).toBe('default-2');
    expect(newClientId('!!!', [])).toBe('client');
  });

  it('shows the kind-wide routing only when it holds something', () => {
    const shown = shownLibraries(LIBS).map((l) => l.key);
    expect(shown).toEqual(['tv', 'music', 'audiobooks', 'video_library:2']);
    expect(shownLibraries(LIBS)[0].name).toMatch(/^Every TV library/);
  });

  it('says where a library downloads', () => {
    const clients = { torrent: TORRENT, usenet: USENET };
    expect(routeSummary(LIBS[4], clients)).toBe('Torrents to 4K Deluge');
    expect(routeSummary(LIBS[2], clients)).toBe('The default clients');
    expect(
      routeSummary(
        { key: 'x', name: 'x', overrides: { torrent_category: 'a', usenet_category: 'a' } },
        clients,
      ),
    ).toBe('Category a');
  });

  it('offers only what each library honours', () => {
    expect(routeFieldsFor('music')).toEqual({ category: false, paths: false });
    expect(routeFieldsFor('audiobooks')).toEqual({ category: true, paths: false });
    expect(routeFieldsFor('video_library:2')).toEqual({ category: true, paths: true });
  });
});

describe('Download clients', () => {
  let calls: { url: string; method: string; body: unknown }[];

  beforeEach(() => {
    calls = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const method = init?.method || 'GET';
        calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : null });
        if (url.endsWith('/test'))
          return { json: async () => ({ success: true, connected: true }) } as Response;
        return {
          json: async () => ({ success: true, torrent: TORRENT, usenet: USENET, libraries: LIBS }),
        } as Response;
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    Reflect.deleteProperty(window, 'showConfirmDialog');
    document.body.classList.remove('src-modal-open');
  });

  const ready = async () => {
    render(<DownloadClients />);
    await waitFor(() => expect(document.querySelectorAll('[data-client]')).toHaveLength(3));
  };

  it('lists the clients and the libraries', async () => {
    await ready();
    const four = document.querySelector('[data-client="torrent:deluge-4k"]')!;
    expect(four.textContent).toContain('4K Deluge');
    expect(
      within(four as HTMLElement).getByRole('button', { name: 'Remove 4K Deluge' }),
    ).toBeInTheDocument();
    // the default is set up in its own sheet, never removed here
    const def = document.querySelector('[data-client="torrent:default"]') as HTMLElement;
    expect(within(def).queryByRole('button', { name: /Remove/ })).toBeNull();
    expect(document.querySelector('[data-routing="video_library:2"]')!.textContent).toContain(
      'Torrents to 4K Deluge',
    );
  });

  it('adds a torrent client and tests it', async () => {
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Torrent client' }));
    fireEvent.change(screen.getByLabelText('Name'), { target: { value: 'Stand-up qBit' } });
    fireEvent.change(screen.getByLabelText('Address'), {
      target: { value: ' http://qbit2:8080 ' },
    });
    fireEvent.change(screen.getByLabelText('Save path'), {
      target: { value: '/downloads/standup' },
    });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Add client' }));
    });
    const post = calls.find((c) => c.method === 'POST' && c.url.endsWith('/instances'))!;
    expect(post.body).toEqual({
      kind: 'torrent',
      id: 'stand-up-qbit',
      name: 'Stand-up qBit',
      type: 'qbittorrent',
      url: 'http://qbit2:8080',
      username: '',
      category: '',
      completed_path: '',
      save_path: '/downloads/standup',
      start_torrents: false,
    });
    // no password typed: none sent, so nothing saved is wiped
    expect(post.body).not.toHaveProperty('password');
    await waitFor(() =>
      expect(calls.some((c) => c.url.endsWith('/instances/torrent/stand-up-qbit/test'))).toBe(true),
    );
  });

  // #2409: the activity, bell and help buttons sat on Add client
  it('the floating buttons step off the client sheet and the routing sheet', async () => {
    await ready();
    const on = () => document.body.classList.contains('src-modal-open');
    fireEvent.click(screen.getByRole('button', { name: 'Torrent client' }));
    expect(on()).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(on()).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: 'Change where Movies 4K downloads' }));
    expect(on()).toBe(true);
  });

  it('a client needs a name and an address', async () => {
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Usenet client' }));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Add client' }));
    });
    expect(screen.getByText('A client needs a name and an address.')).toBeInTheDocument();
    expect(calls.some((c) => c.method === 'POST')).toBe(false);
  });

  it('sends a video library to another client', async () => {
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Change where Movies 4K downloads' }));
    expect((screen.getByLabelText('Torrent client') as HTMLSelectElement).value).toBe('deluge-4k');
    fireEvent.change(screen.getByLabelText('Category / label'), { target: { value: 'movies-4k' } });
    fireEvent.change(screen.getByLabelText('Completed path'), { target: { value: '/data/4k' } });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Save' }));
    });
    const put = calls.find((c) => c.method === 'PUT')!;
    expect(put.url).toBe('/api/download-clients/routing/video_library%3A2');
    expect(put.body).toEqual({
      torrent_client_id: 'deluge-4k',
      usenet_client_id: '',
      torrent_category: 'movies-4k',
      usenet_category: '',
      torrent_save_path: '',
      completed_path: '/data/4k',
    });
  });

  it('music picks only its client', async () => {
    await ready();
    fireEvent.click(screen.getByRole('button', { name: 'Change where Music downloads' }));
    expect(screen.getByLabelText('Torrent client')).toBeInTheDocument();
    expect(screen.queryByLabelText('Category / label')).toBeNull();
    expect(screen.queryByLabelText('Completed path')).toBeNull();
    expect(screen.getByText(/Music downloads use the client/)).toBeInTheDocument();
  });

  it('removing a client a library uses puts that library back on the default', async () => {
    await ready();
    window.showConfirmDialog = vi.fn(async () => true);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Remove 4K Deluge' }));
    });
    expect(window.showConfirmDialog).toHaveBeenCalledWith(
      expect.objectContaining({ confirmText: 'Remove', destructive: true }),
    );
    expect(calls.find((c) => c.method === 'DELETE')!.url).toBe(
      '/api/download-clients/instances/torrent/deluge-4k',
    );
    const put = calls.find((c) => c.method === 'PUT')!;
    expect(put.url).toBe('/api/download-clients/routing/video_library%3A2');
    expect(put.body).toEqual({ torrent_client_id: '' });
  });

  it('a removal that is not confirmed does nothing', async () => {
    await ready();
    window.showConfirmDialog = vi.fn(async () => false);
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Remove 4K Deluge' }));
    });
    expect(calls.some((c) => c.method === 'DELETE')).toBe(false);
  });
});
