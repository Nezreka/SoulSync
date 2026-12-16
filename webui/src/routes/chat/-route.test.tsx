import { createMemoryHistory } from '@tanstack/react-router';
import { act, render, screen, waitFor } from '@testing-library/react';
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
    setRoom?: (room: string, canSend: boolean) => void;
    setSelfName?: (n: string) => void;
  };
  __ssChatOpenPm?: string;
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
    delete (globalThis as ChatPageGlobal).__ssChatOpenPm;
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

  it('tells chat.js who we are and the room it has open (mentions, now-playing presence)', async () => {
    const setRoom = vi.fn();
    const setSelfName = vi.fn();
    (globalThis as ChatPageGlobal).ChatPage = { setRoom, setSelfName };
    renderRoute();
    await screen.findByText('hello room');
    expect(setSelfName).toHaveBeenCalledWith('me');
    await waitFor(() => expect(setRoom).toHaveBeenCalledWith('SoulSync', true));
  });

  it("opens the DM chat.js's message-this-user asked for, on boot", async () => {
    (globalThis as ChatPageGlobal).__ssChatOpenPm = 'zed';
    renderRoute();
    expect(await screen.findByText('psst')).toBeTruthy();
    expect(screen.getByRole('textbox', { name: 'Message zed' })).toBeTruthy();
    // taken once: a later visit opens the room again
    expect((globalThis as ChatPageGlobal).__ssChatOpenPm).toBeUndefined();
  });

  it('opens it in place when the page is already open', async () => {
    renderRoute();
    await screen.findByText('hello room');
    act(() => {
      (globalThis as ChatPageGlobal).__ssChatOpenPm = 'zed';
      window.dispatchEvent(new CustomEvent('ss:chat-open-pm', { detail: 'zed' }));
    });
    expect(await screen.findByText('psst')).toBeTruthy();
  });
});
