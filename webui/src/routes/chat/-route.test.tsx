import { createMemoryHistory } from '@tanstack/react-router';
import { act, cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { getShellRouteByPageId } from '@/platform/shell/route-manifest';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

/**
 * /chat is React-owned since the handover. This file pinned the dormant state
 * (the route handing /chat to chat.js); those pins failed the moment the
 * manifest flipped, as they were meant to, and now hold the handover instead:
 * the page renders under the #chat-page id style.css keys off, the permission
 * gate survives, the video side's ?media=video view asks its own permission,
 * and chat.js's app-wide parts (the badge, message-this-user) reach it.
 */

function renderRoute(entries = ['/chat']) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: entries });
  const router = createAppRouter({ history, queryClient });
  return {
    router,
    ...render(<AppRouterProvider router={router} queryClient={queryClient} />),
  };
}

function answer(url: string): unknown {
  const path = new URL(url, 'http://x').pathname;
  if (path.endsWith('/api/chat/status'))
    return {
      configured: true,
      connected: true,
      room: 'SoulSync',
      can_send: true,
      is_admin: false,
      username: 'me',
    };
  if (path.endsWith('/api/chat/rooms')) return { home: 'SoulSync', rooms: [{ name: 'SoulSync' }] };
  if (path.endsWith('/api/chat/room'))
    return {
      room: 'SoulSync',
      joined: true,
      messages: [{ username: 'amy', timestamp: '2026-12-15T10:00:00', message: 'hello room' }],
      users: [],
      can_send: true,
    };
  if (path.endsWith('/api/chat/conversations')) return { conversations: [] };
  if (path.includes('/api/chat/conversations/'))
    return {
      username: decodeURIComponent(path.split('/').pop() ?? ''),
      messages: [{ username: 'zed', timestamp: '2026-12-15T10:00:00', message: 'psst' }],
      can_send: true,
    };
  return {};
}

type ChatPageGlobal = {
  ChatPage?: {
    markRoomSeen?: () => void;
    setRoom?: (room: string | null, canSend: boolean, viewing: boolean) => void;
    setSelfName?: (n: string) => void;
    setPageUp?: (up: boolean) => void;
    takePendingShare?: () => unknown;
  };
  __ssChatOpen?: { room?: string; pm?: string };
};

describe('chat route', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = input instanceof Request ? input.url : String(input);
        return new Response(JSON.stringify(answer(url)), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    delete window.SoulSyncWebShellBridge;
    delete (globalThis as ChatPageGlobal).ChatPage;
    delete (globalThis as ChatPageGlobal).__ssChatOpen;
  });

  it('is owned by React in the manifest', () => {
    expect(getShellRouteByPageId('chat')?.kind).toBe('react');
  });

  it('renders the page under #chat-page instead of handing off to chat.js', async () => {
    renderRoute();
    await screen.findByText('hello room');
    const root = document.getElementById('chat-page');
    expect(root).not.toBeNull();
    // style.css's chat rules are `#chat-page .chat-shell`: the shell must sit
    // inside the id, or the phone layout silently falls away
    expect(root!.querySelector('.chat-shell')).not.toBeNull();
    expect(document.querySelectorAll('#chat-page')).toHaveLength(1);
    expect(window.SoulSyncWebShellBridge!.activateLegacyPath).not.toHaveBeenCalled();
    expect(window.SoulSyncWebShellBridge!.showReactHost).toHaveBeenCalledWith('chat');
  });

  it('still respects the page permission gate', async () => {
    window.SoulSyncWebShellBridge = createShellBridge({ isPageAllowed: vi.fn(() => false) });
    const { router } = renderRoute();
    await waitFor(() => expect(router.state.location.pathname).not.toBe('/chat'));
  });

  it("the video side's /chat?media=video asks that view's permission", async () => {
    const isPageAllowed = vi.fn(() => true);
    window.SoulSyncWebShellBridge = createShellBridge({ isPageAllowed });
    renderRoute(['/chat?media=video']);
    await screen.findByText('hello room');
    expect(isPageAllowed).toHaveBeenCalledWith('chat', '?media=video');
  });

  it("clears the room's share of chat.js's nav badge when it opens", async () => {
    const markRoomSeen = vi.fn();
    (globalThis as ChatPageGlobal).ChatPage = { markRoomSeen };
    renderRoute();
    await screen.findByText('hello room');
    expect(markRoomSeen).toHaveBeenCalled();
  });

  it('tells chat.js who we are, the room it has open, and when that is no longer the view', async () => {
    const setRoom = vi.fn();
    const setSelfName = vi.fn();
    const markRoomSeen = vi.fn();
    const setPageUp = vi.fn();
    (globalThis as ChatPageGlobal).ChatPage = { setRoom, setSelfName, markRoomSeen, setPageUp };
    const { unmount } = renderRoute();
    await screen.findByText('hello room');
    expect(setSelfName).toHaveBeenCalledWith('me');
    // while the page is up it handles its room's bus; chat.js stands down
    expect(setPageUp).toHaveBeenLastCalledWith(true);
    await waitFor(() => expect(setRoom).toHaveBeenLastCalledWith('SoulSync', true, true));
    // a DM: the room stays the bus's, but it isn't the view (presence stops,
    // a mention in the room still toasts, the room badge isn't cleared)
    markRoomSeen.mockClear();
    act(() => {
      (globalThis as ChatPageGlobal).__ssChatOpen = { pm: 'zed' };
      window.dispatchEvent(new CustomEvent('ss:chat-open'));
    });
    expect(await screen.findByText('psst')).toBeTruthy();
    await waitFor(() => expect(setRoom).toHaveBeenLastCalledWith('SoulSync', true, false));
    expect(markRoomSeen).not.toHaveBeenCalled();
    unmount();
    expect(setPageUp).toHaveBeenLastCalledWith(false);
  });

  it("opens the DM chat.js's message-this-user asked for, on boot", async () => {
    (globalThis as ChatPageGlobal).__ssChatOpen = { pm: 'zed' };
    renderRoute();
    expect(await screen.findByText('psst')).toBeTruthy();
    expect(screen.getByRole('textbox', { name: 'Message zed' })).toBeTruthy();
    // taken once: a later visit opens the room again
    expect((globalThis as ChatPageGlobal).__ssChatOpen).toBeUndefined();
  });

  it('opens it in place when the page is already open', async () => {
    renderRoute();
    await screen.findByText('hello room');
    act(() => {
      (globalThis as ChatPageGlobal).__ssChatOpen = { pm: 'zed' };
      window.dispatchEvent(new CustomEvent('ss:chat-open'));
    });
    expect(await screen.findByText('psst')).toBeTruthy();
  });

  it('/chat?pm= opens that DM and /chat?room= that room (links, toasts)', async () => {
    renderRoute(['/chat?pm=zed']);
    expect(await screen.findByText('psst')).toBeTruthy();
    expect(screen.getByRole('textbox', { name: 'Message zed' })).toBeTruthy();
    cleanup();
    renderRoute(['/chat?room=Other']);
    await screen.findByText('hello room');
    const urls = (fetch as unknown as { mock: { calls: unknown[][] } }).mock.calls.map((c) =>
      String(c[0] instanceof Request ? c[0].url : c[0]),
    );
    expect(urls.some((u) => /\/api\/chat\/room\?room=Other/.test(u))).toBe(true);
  });

  it('shows a share offered to us while the page was away, in its room', async () => {
    const takePendingShare = vi.fn(() => ({
      room: 'SoulSync',
      from: 'amy',
      p: { k: 'want.share', to: 'me', t: 'Agaetis byrjun', a: 'Sigur Rós', tr: ['a.flac|10'] },
    }));
    (globalThis as ChatPageGlobal).ChatPage = { takePendingShare };
    renderRoute();
    await screen.findByText('hello room');
    expect(await screen.findByText(/Agaetis byrjun/)).toBeTruthy();
    expect(takePendingShare).toHaveBeenCalledTimes(1);
  });

  it('shows one chat.js kept while the page was on a DM, when the room opens again', async () => {
    const offer = {
      room: 'SoulSync',
      from: 'amy',
      p: { k: 'want.share', to: 'me', t: 'Valtari', a: 'Sigur Rós', tr: ['v.flac|10'] },
    };
    const takePendingShare = vi.fn((): typeof offer | null => null);
    (globalThis as ChatPageGlobal).ChatPage = { takePendingShare };
    renderRoute();
    await screen.findByText('hello room');
    const open = (t: { room?: string; pm?: string }) =>
      act(() => {
        (globalThis as ChatPageGlobal).__ssChatOpen = t;
        window.dispatchEvent(new CustomEvent('ss:chat-open'));
      });
    open({ pm: 'zed' });
    await screen.findByText('psst');
    // on the DM, chat.js had the room's bus and kept the offer
    takePendingShare.mockImplementation(() => offer);
    open({ room: 'SoulSync' });
    expect(await screen.findByText(/Valtari/)).toBeTruthy();
  });

  it('a share pushed while the room is still loading is news, not history', async () => {
    let release: () => void = () => undefined;
    const gate = new Promise<void>((r) => {
      release = r;
    });
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = input instanceof Request ? input.url : String(input);
        if (new URL(url, 'http://x').pathname.endsWith('/api/chat/room')) await gate;
        return new Response(JSON.stringify(answer(url)), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );
    renderRoute();
    // the room view is open (chat.js stood down), its first load not in yet
    await waitFor(() =>
      expect(
        (fetch as unknown as { mock: { calls: unknown[][] } }).mock.calls.some((c) =>
          /\/api\/chat\/room\?/.test(String(c[0] instanceof Request ? c[0].url : c[0])),
        ),
      ).toBe(true),
    );
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-protocol', {
          detail: {
            room: 'SoulSync',
            events: [
              {
                username: 'amy',
                timestamp: '2026-12-16T10:00:00',
                p: { k: 'want.share', to: 'me', t: 'Kveikur', a: 'Sigur Rós', tr: ['k.flac|1'] },
              },
            ],
          },
        }),
      );
    });
    release();
    expect(await screen.findByText(/Kveikur/)).toBeTruthy();
  });

  it('a newer offer wins over one held for another room', async () => {
    const offer = (t: string, at: number) => ({
      room: 'Other',
      from: 'amy',
      p: { k: 'want.share', to: 'me', t, a: 'Sigur Rós', tr: ['x.flac|1'] },
      at,
    });
    const takePendingShare = vi.fn(() => offer('Older one', Date.now() - 5000));
    (globalThis as ChatPageGlobal).ChatPage = { takePendingShare };
    renderRoute();
    await screen.findByText('hello room'); // SoulSync: the offer is held for Other
    takePendingShare.mockImplementation(() => offer('Newer one', Date.now()));
    act(() => {
      (globalThis as ChatPageGlobal).__ssChatOpen = { room: 'Other' };
      window.dispatchEvent(new CustomEvent('ss:chat-open'));
    });
    expect(await screen.findByText(/Newer one/)).toBeTruthy();
    expect(screen.queryByText(/Older one/)).toBeNull();
  });

  it('the url follows the view, replaced in place', async () => {
    const { router } = renderRoute(['/chat?media=video']);
    await screen.findByText('hello room');
    await waitFor(() =>
      expect(router.state.location.search).toEqual({ media: 'video', room: 'SoulSync' }),
    );
    act(() => {
      (globalThis as ChatPageGlobal).__ssChatOpen = { pm: 'zed' };
      window.dispatchEvent(new CustomEvent('ss:chat-open'));
    });
    await screen.findByText('psst');
    await waitFor(() =>
      expect(router.state.location.search).toEqual({ media: 'video', pm: 'zed' }),
    );
    expect(router.history.length).toBe(1);
  });
});
