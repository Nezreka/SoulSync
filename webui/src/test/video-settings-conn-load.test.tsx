import { act, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  VideoServerConnection as Card,
  VideoServerFields,
  useVideoServerState,
} from '@/features/settings/tabs/connections-video-server';
import { videoServer } from '@/features/settings/tabs/video-server';

/**
 * Issue #3173: saving or testing the video server connection before its GET
 * has answered (or after it failed) posted four blank fields, which the server
 * reads as "clear every override". Save and Test must wait for a good load.
 */

const saved = {
  plex: { base_url: 'http://plex:32400', has_token: true, token: 'tok', inherited: false },
  jellyfin: { base_url: 'http://jf:8096', has_key: true, api_key: 'jk', inherited: false },
};

type Call = { url: string; method: string; body?: Record<string, unknown> };
let calls: Call[];

function response(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status });
}

function stubFetch(config: () => Promise<Response> | Response) {
  calls = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body =
        typeof init?.body === 'string'
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : undefined;
      calls.push({ url, method, body });
      if (url === '/api/video/server-config') {
        if (method === 'GET') return Promise.resolve(config());
        return Promise.resolve(response({ success: true }));
      }
      if (url === '/api/video/server-config/test')
        return Promise.resolve(response({ success: true, message: 'Connected' }));
      if (url === '/api/video/server') return Promise.resolve(response({ server: 'plex' }));
      if (url === '/api/video/libraries')
        return Promise.resolve(response({ movies: [], tv: [], selected: {} }));
      if (url === '/api/video/server/links')
        return Promise.resolve(response({ success: true, enabled: false, other: null }));
      if (url === '/api/video/jellyfin/users')
        return Promise.resolve(response({ success: true, users: [], selected: '' }));
      return Promise.resolve(response({ success: true }));
    }),
  );
}

const posts = (url: string) =>
  calls.filter((c) => c.method === 'POST' && c.url === url).map((c) => c.body!);
const shell = window as unknown as { showToast: ReturnType<typeof vi.fn> };

function State() {
  const state = useVideoServerState();
  return <output data-testid="state">{`${state.tone}: ${state.text}`}</output>;
}

function VideoServerConnection() {
  return (
    <>
      <Card onView={() => undefined} />
      <VideoServerFields />
      <State />
    </>
  );
}

beforeEach(() => {
  videoServer.reset();
  shell.showToast = vi.fn();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as unknown as { showToast?: unknown }).showToast;
});

describe('video server connection before its load succeeds', () => {
  it('Save before the load answers does not post blanks or claim it saved', async () => {
    let release: ((r: Response) => void) | undefined;
    let gets = 0;
    stubFetch(() => {
      gets += 1;
      if (gets === 1) return new Promise<Response>((resolve) => (release = resolve));
      return response(saved);
    });
    render(<VideoServerConnection />);
    await act(async () => {
      videoServer.load();
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(gets).toBe(1);

    const ok = await act(() => videoServer.saveConn());
    expect(ok).toBe(false);
    expect(posts('/api/video/server-config')).toEqual([]);
    expect(shell.showToast).not.toHaveBeenCalledWith('Connection saved', 'success');
    expect(shell.showToast).toHaveBeenCalledWith(
      expect.stringContaining("Couldn't save the connection"),
      'error',
    );

    await act(async () => {
      release?.(response(saved));
      await new Promise((r) => setTimeout(r, 0));
    });
  });

  it('Save after the load returned a 500 does not post blanks and says the load failed', async () => {
    stubFetch(() => response({}, 500));
    render(<VideoServerConnection />);
    await act(async () => {
      videoServer.load();
      await new Promise((r) => setTimeout(r, 0));
    });

    const ok = await act(() => videoServer.saveConn());
    expect(ok).toBe(false);
    expect(posts('/api/video/server-config')).toEqual([]);
    expect(shell.showToast).not.toHaveBeenCalledWith('Connection saved', 'success');
    expect(shell.showToast).toHaveBeenCalledWith(
      expect.stringContaining("Couldn't save the connection"),
      'error',
    );
    // the page says the saved fields did not load, instead of showing blanks
    // as if the connection were empty
    expect(document.querySelector('[data-video-conn-note="plex"]')!.textContent).toContain(
      "Couldn't load the saved connection",
    );
    expect(document.querySelector('[data-video-conn-note="jellyfin"]')!.textContent).toContain(
      "Couldn't load the saved connection",
    );
    expect(document.querySelector('[data-testid="state"]')!.textContent).toContain(
      "Couldn't load connection",
    );
  });

  it('Test before the load answers posts neither the blank config nor a test request', async () => {
    let release: ((r: Response) => void) | undefined;
    let gets = 0;
    stubFetch(() => {
      gets += 1;
      if (gets === 1) return new Promise<Response>((resolve) => (release = resolve));
      return response(saved);
    });
    render(<VideoServerConnection />);
    await act(async () => {
      videoServer.load();
      await new Promise((r) => setTimeout(r, 0));
    });
    expect(gets).toBe(1);

    await act(() => videoServer.test('plex'));
    expect(posts('/api/video/server-config')).toEqual([]);
    expect(posts('/api/video/server-config/test')).toEqual([]);
    expect(shell.showToast).not.toHaveBeenCalledWith(
      expect.stringContaining('connection successful'),
      'success',
    );

    await act(async () => {
      release?.(response(saved));
      await new Promise((r) => setTimeout(r, 0));
    });
  });

  it('after a good load Save posts the stored values and Test still runs', async () => {
    stubFetch(() => response(saved));
    render(<VideoServerConnection />);
    await act(async () => {
      videoServer.load();
      await new Promise((r) => setTimeout(r, 0));
    });
    await waitFor(() =>
      expect(
        (document.querySelector('[data-video-conn="plex-url"]') as HTMLInputElement).value,
      ).toBe('http://plex:32400'),
    );

    const ok = await act(() => videoServer.saveConn());
    expect(ok).toBe(true);
    expect(posts('/api/video/server-config')).toEqual([
      {
        plex: { base_url: 'http://plex:32400', token: 'tok' },
        jellyfin: { base_url: 'http://jf:8096', api_key: 'jk' },
      },
    ]);
    expect(shell.showToast).toHaveBeenCalledWith('Connection saved', 'success');

    await act(() => videoServer.test('plex'));
    expect(posts('/api/video/server-config')).toHaveLength(2);
    expect(posts('/api/video/server-config/test')).toEqual([{ server: 'plex' }]);
    expect(document.querySelector('[data-testid="state"]')!.textContent).toBe('ok: Connected');
  });
});
