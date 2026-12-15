import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatMessage } from '../-chat.types';

import { messageCardHtml } from './chat-cards';
import { ChatView } from './chat-page';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

const np: ChatMessage = {
  username: 'amy',
  timestamp: '2026-12-08T10:00:00',
  message: '🎵 Now playing: Hoppípolla, Sigur Rós',
  rich: true,
  np: { t: 'Hoppípolla', a: 'Sigur Rós' },
};
const want: ChatMessage = {
  username: 'bob',
  timestamp: '2026-12-08T10:01:00',
  message: '🔎 Wanted: Ágætis byrjun',
  rich: true,
  want: { t: 'Ágætis byrjun', a: 'Sigur Rós' },
};

function fakePage() {
  return {
    npCardHtml: vi.fn((m: ChatMessage) =>
      m.np
        ? '<div class="chat-np-card" data-np-title="Hoppípolla"><button data-chat-card-stream>▶ Stream</button></div>'
        : null,
    ),
    wantCardHtml: vi.fn((m: ChatMessage) =>
      m.want
        ? '<div class="chat-wanted-card"><button data-chat-wanted-have data-wanted-user="bob" data-wanted-title="Ágætis byrjun" data-wanted-artist="Sigur Rós">I have it</button><button data-chat-wanted-share data-wanted-user="bob">Share</button><button data-chat-card-wishlist>Wishlist</button></div>'
        : null,
    ),
    overlayCardHtml: vi.fn(() => null),
    fileCardHtml: vi.fn(() => '<div class="chat-file-card">FILE</div>'),
    musicCardAction: vi.fn((_target: Element) => true),
  };
}

function api(messages: ChatMessage[]) {
  const a: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => ({
      configured: true,
      room: 'SoulSync',
      can_send: true,
      is_admin: true,
      username: 'me',
    })),
    rooms: vi.fn(async () => ({ home: 'SoulSync', rooms: [] })),
    room: vi.fn(async () => ({
      room: 'SoulSync',
      joined: true,
      messages,
      users: [],
      can_send: true,
    })),
    history: vi.fn(async () => ({ messages: [], done: true })),
    search: vi.fn(async () => ({ messages: [] })),
    send: vi.fn(async () => ({ ok: true })),
    react: vi.fn(async () => ({ ok: true })),
    protocol: vi.fn(async () => ({ ok: true })),
    conversations: vi.fn(async () => ({ conversations: [] })),
    conversation: vi.fn(async () => ({ username: 'bob', messages: [], can_send: true })),
    sendPm: vi.fn(async () => ({ ok: true })),
    user: vi.fn(async () => ({})),
    saveNote: vi.fn(async () => ({ ok: true })),

    resolveShare: vi.fn(async () => ({ found: false })),
    downloadFrom: vi.fn(async () => ({ queued: 0 })),
    shareFolder: vi.fn(async () => ({ files: [] })),
    shares: vi.fn(async () => ({ directories: [] })),
    settings: vi.fn(async () => ({})),
    saveSettings: vi.fn(async () => ({ ok: true })),
    roomsAvailable: vi.fn(async () => ({ rooms: [], joined: [] })),
    joinRoom: vi.fn(async () => ({ ok: true })),
    leaveRoom: vi.fn(async () => ({ ok: true })),
    jukeboxResolve: vi.fn(async () => ({ results: [] })),
    jukeboxRadio: vi.fn(async () => ({ query: null })),
    arcadeBank: vi.fn(async () => ({ balance: 500 })),
    arcadeBankDelta: vi.fn(async () => ({ balance: 500 })),
    watchLibrary: vi.fn(async () => ({ results: [] })),
    watchOwned: vi.fn(async () => ({ owned: {}, art: {} })),
    watchPlayable: vi.fn(async () => ({ verdict: 'yes' })),
    watchGrab: vi.fn(async () => ({ success: true })),
    metaSearch: vi.fn(async () => ({})),
  };
  return a;
}

let toast: ReturnType<typeof vi.fn>;
beforeEach(() => {
  localStorage.clear();
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value() {} });
  toast = vi.fn();
  (globalThis as { showToast?: unknown }).showToast = toast;
});
afterEach(() => {
  delete (globalThis as { ChatPage?: unknown }).ChatPage;
  delete (globalThis as { showToast?: unknown }).showToast;
});

describe('which card a message draws', () => {
  it("now playing, then wanted, then overlay, then file (chat.js's order)", () => {
    const page = fakePage();
    (globalThis as { ChatPage?: unknown }).ChatPage = page;
    expect(messageCardHtml(np)).toContain('chat-np-card');
    expect(messageCardHtml(want)).toContain('chat-wanted-card');
    expect(messageCardHtml({ ...np, np: undefined, file: { n: 'a.flac' } })).toContain(
      'chat-file-card',
    );
    expect(messageCardHtml({ message: 'plain' })).toBeNull();
  });

  it('a builder that throws falls through to text', () => {
    (globalThis as { ChatPage?: unknown }).ChatPage = {
      npCardHtml: () => {
        throw new Error('bad card');
      },
    };
    expect(messageCardHtml(np)).toBeNull();
  });
});

describe('music cards in the room', () => {
  it("a now playing card's buttons run chat.js's own action", async () => {
    const page = fakePage();
    (globalThis as { ChatPage?: unknown }).ChatPage = page;
    render(<ChatView options={{ api: api([np]) as unknown as ChatApi, pollMs: 0 }} />);
    fireEvent.click(await screen.findByText('▶ Stream'));
    expect(page.musicCardAction).toHaveBeenCalledTimes(1);
    expect(
      (page.musicCardAction.mock.calls[0]![0] as Element).hasAttribute('data-chat-card-stream'),
    ).toBe(true);
  });

  it('"I have it" opens a DM with the reply ready', async () => {
    (globalThis as { ChatPage?: unknown }).ChatPage = fakePage();
    const a = api([want]);
    render(<ChatView options={{ api: a as unknown as ChatApi, pollMs: 0 }} />);
    fireEvent.click(await screen.findByText('I have it'));
    await waitFor(() => expect(a.conversation).toHaveBeenCalledWith('bob'));
    const box = (await screen.findByRole('textbox', {
      name: 'Message bob',
    })) as HTMLTextAreaElement;
    expect(box.value).toMatch(/^Hey @bob! I saw your request for "Ágætis byrjun" by Sigur Rós/);
  });

  it("direct share is the page's own (it looks the release up), never chat.js's card action", async () => {
    const page = fakePage();
    (globalThis as { ChatPage?: unknown }).ChatPage = page;
    const fake = api([want]);
    render(<ChatView options={{ api: fake as unknown as ChatApi, pollMs: 0 }} />);
    fireEvent.click(await screen.findByText('Share'));
    await waitFor(() => expect(fake.resolveShare).toHaveBeenCalled());
    expect(page.musicCardAction).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Wishlist'));
    expect(page.musicCardAction).toHaveBeenCalledTimes(1);
  });

  it('a card message gets no link preview', async () => {
    (globalThis as { ChatPage?: unknown }).ChatPage = fakePage();
    const fetcher = vi.fn(async () => null);
    render(
      <ChatView
        options={{
          api: api([{ ...np, message: 'np https://a.org/x' }]) as unknown as ChatApi,
          pollMs: 0,
        }}
        previewFetcher={fetcher}
      />,
    );
    await screen.findByText('▶ Stream');
    await new Promise((r) => setTimeout(r, 20));
    expect(fetcher).not.toHaveBeenCalled();
  });
});

describe('a shared overlay template', () => {
  it("adds through chat.js's own adopt", async () => {
    const page = {
      ...fakePage(),
      adoptOverlay: vi.fn(),
      overlayCardHtml: () =>
        '<div class="chat-overlay-card"><button data-chat-overlay-add="k1">add to my overlays</button></div>',
    };
    (globalThis as { ChatPage?: unknown }).ChatPage = page;
    render(
      <ChatView
        options={{
          api: api([
            {
              username: 'bob',
              timestamp: '2026-12-08T10:02:00',
              message: 'my overlay',
              rich: true,
            },
          ]) as unknown as ChatApi,
          pollMs: 0,
        }}
      />,
    );
    fireEvent.click(await screen.findByText('add to my overlays'));
    expect(page.adoptOverlay).toHaveBeenCalledTimes(1);
  });
});
