import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatMessage } from '../-chat.types';

import { inList, toggleInList } from '../-chat.logic';
import { ChatView } from './chat-page';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

const status = {
  configured: true,
  room: 'SoulSync',
  can_send: true,
  is_admin: true,
  username: 'me',
  connected: true,
};
const msgs: ChatMessage[] = [
  { username: 'amy', timestamp: '2026-12-08T10:00:00', message: 'hi @bob', rich: true },
  { username: 'bob', timestamp: '2026-12-08T10:01:00', message: 'yo', rich: true },
  { username: 'me', timestamp: '2026-12-08T10:02:00', message: 'hey all', rich: true },
];

function fakeApi() {
  const api: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => status),
    rooms: vi.fn(async () => ({ home: 'SoulSync', rooms: [{ name: 'SoulSync', home: true }] })),
    room: vi.fn(async () => ({
      room: 'SoulSync',
      joined: true,
      messages: msgs,
      users: ['amy', 'bob', 'me'].map((username) => ({ username })),
      can_send: true,
    })),
    history: vi.fn(async () => ({ messages: [], done: true })),
    search: vi.fn(async () => ({ messages: [] })),
    send: vi.fn(async () => ({ ok: true })),
    react: vi.fn(async () => ({ ok: true })),
    protocol: vi.fn(async () => ({ ok: true })),
    conversations: vi.fn(async () => ({ conversations: [] })),
    conversation: vi.fn(async () => ({ username: 'amy', messages: [], can_send: true })),
    sendPm: vi.fn(async () => ({ ok: true })),
    user: vi.fn(async () => ({
      status: { presence: 'Online' },
      info: { description: 'jazz rips', uploadSlots: 3, hasFreeUploadSlot: true },
      history: {
        downloads: 12,
        success_rate: 92,
        total_bytes: 3 * 1024 ** 3,
        last_download: '2026-12-01T09:00:00',
      },
      note: 'great rips',
      note_editable: true,
    })),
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
  return api;
}

function renderChat(api = fakeApi()) {
  render(<ChatView options={{ api: api as unknown as ChatApi, pollMs: 0 }} />);
  return api;
}

async function openCard(name: string) {
  await screen.findByText('yo');
  const group = [...document.querySelectorAll<HTMLButtonElement>('.chat-msg-user')].find(
    (b) => b.textContent === name,
  )!;
  fireEvent.click(group);
  return screen.findByRole('dialog', { name: `${name}'s card` });
}

beforeEach(() => {
  localStorage.clear();
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value() {} });
});

describe('people lists', () => {
  it('friends, blocks and bookmarks match any case; mute is exact', () => {
    expect(toggleInList(['Amy'], 'amy', true)).toEqual({ list: [], on: false });
    expect(toggleInList(['Amy'], 'amy', false)).toEqual({ list: ['Amy', 'amy'], on: true });
    expect(inList(['BOB'], 'bob', true)).toBe(true);
    expect(inList(['BOB'], 'bob', false)).toBe(false);
  });
});

describe('user card', () => {
  it("a dev's card and DM wear the dev tag, as chat.js's did; nobody else's do", async () => {
    const api = renderChat(
      (() => {
        const a = fakeApi();
        a.room.mockResolvedValue({
          room: 'SoulSync',
          joined: true,
          messages: [
            ...msgs,
            { username: 'ezra9', timestamp: '2026-12-08T10:03:00', message: 'shipped', rich: true },
          ],
          users: ['amy', 'bob', 'me', 'ezra9'].map((username) => ({ username })),
          can_send: true,
        });
        a.conversation.mockResolvedValue({ username: 'ezra9', messages: [], can_send: true });
        return a;
      })(),
    );
    const plain = await openCard('amy');
    expect(plain.querySelector('.chat-dev-badge')).toBeNull();
    fireEvent.keyDown(plain, { key: 'Escape' });
    await waitFor(() => expect(screen.queryByRole('dialog', { name: "amy's card" })).toBeNull());
    const card = await openCard('ezra9');
    const tag = card.querySelector('.chat-card-head .chat-dev-badge');
    expect(tag?.className).toBe('chat-dev-badge chat-dev-badge--lg');
    expect(tag?.textContent).toContain('DEV');
    expect(tag?.textContent).not.toContain('LEAD');
    fireEvent.click(within(card).getByRole('button', { name: 'Message' }));
    await waitFor(() => expect(api.conversation).toHaveBeenCalledWith('ezra9'));
    const head = await waitFor(() => {
      const t = document.querySelector('.chat-head .chat-head-title');
      expect(t?.textContent).toContain('ezra9');
      return t!;
    });
    expect(head.querySelector('.chat-dev-badge')?.getAttribute('title')).toBe('SoulSync Developer');
  });

  it('a name opens their card: presence, info, our history with them, the note', async () => {
    const api = renderChat();
    const card = await openCard('amy');
    expect(api.user).toHaveBeenCalledWith('amy');
    expect(await within(card).findByText('Online')).toBeTruthy();
    expect(within(card).getByText('jazz rips')).toBeTruthy();
    expect(within(card).getByText('12')).toBeTruthy();
    expect(within(card).getByText('92%')).toBeTruthy();
    expect(within(card).getByText('3.0 GB')).toBeTruthy();
    expect(
      (within(card).getByRole('textbox', { name: 'Private note about amy' }) as HTMLTextAreaElement)
        .value,
    ).toBe('great rips');
  });

  it('the note saves only after a change', async () => {
    const api = renderChat();
    const card = await openCard('amy');
    const note = await within(card).findByRole('textbox', { name: 'Private note about amy' });
    expect(within(card).queryByRole('button', { name: 'Save note' })).toBeNull();
    fireEvent.change(note, { target: { value: 'best jazz rips' } });
    fireEvent.click(within(card).getByRole('button', { name: 'Save note' }));
    await waitFor(() => expect(api.saveNote).toHaveBeenCalledWith('amy', 'best jazz rips'));
  });

  it('blocking hides their messages at once, and is kept where chat.js reads it', async () => {
    renderChat();
    const card = await openCard('bob');
    fireEvent.click(within(card).getByRole('button', { name: '🚫 Block' }));
    expect(JSON.parse(localStorage.getItem('chat_blocked')!)).toEqual(['bob']);
    expect(within(card).getByRole('button', { name: 'Unblock' })).toBeTruthy();
    expect(screen.queryByText('yo')).toBeNull();
    fireEvent.click(within(card).getByRole('button', { name: 'Unblock' }));
    expect(await screen.findByText('yo')).toBeTruthy();
  });

  it('a friend moves to the Friends list', async () => {
    renderChat();
    const card = await openCard('bob');
    fireEvent.click(within(card).getByRole('button', { name: '⭐ Add Friend' }));
    const people = screen.getByRole('complementary', { name: 'People in the room' });
    expect(within(people).getByText(/Friends · 1/)).toBeTruthy();
    expect(within(card).getByText('⭐ Friend')).toBeTruthy();
  });

  it('mute hides them in the room only', async () => {
    renderChat();
    const card = await openCard('bob');
    fireEvent.click(within(card).getByRole('button', { name: 'Mute' }));
    expect(JSON.parse(localStorage.getItem('chat_ignored')!)).toEqual(['bob']);
    expect(screen.queryByText('yo')).toBeNull();
  });

  it("mute matches the name exactly (chat.js's rule), block matches any case", async () => {
    localStorage.setItem('chat_ignored', JSON.stringify(['BOB']));
    localStorage.setItem('chat_blocked', JSON.stringify(['AMY']));
    renderChat();
    const card = await openCard('bob');
    expect(within(card).getByRole('button', { name: 'Mute' })).toBeTruthy();
    fireEvent.keyDown(card, { key: 'Escape' });
    // amy is blocked, so open her card from the member list
    const people = screen.getByRole('complementary', { name: 'People in the room' });
    fireEvent.click(within(people).getByRole('button', { name: 'amy' }));
    const amy = await screen.findByRole('dialog', { name: "amy's card" });
    expect(within(amy).getByRole('button', { name: 'Unblock' })).toBeTruthy();
  });

  it('Message opens the DM', async () => {
    const api = renderChat();
    const card = await openCard('amy');
    fireEvent.click(within(card).getByRole('button', { name: 'Message' }));
    await waitFor(() => expect(api.conversation).toHaveBeenCalledWith('amy'));
    expect(screen.queryByRole('dialog', { name: "amy's card" })).toBeNull();
  });

  it('your own card has no block, mute, friend or message', async () => {
    renderChat();
    const card = await openCard('me');
    expect(within(card).queryByRole('button', { name: '🚫 Block' })).toBeNull();
    expect(within(card).queryByRole('button', { name: 'Message' })).toBeNull();
    expect(within(card).getByRole('button', { name: '⭐ Bookmark' })).toBeTruthy();
  });

  it('a member in the list and an @mention open cards too', async () => {
    renderChat();
    await screen.findByText('yo');
    const people = screen.getByRole('complementary', { name: 'People in the room' });
    fireEvent.click(within(people).getByRole('button', { name: 'amy' }));
    expect(await screen.findByRole('dialog', { name: "amy's card" })).toBeTruthy();
    fireEvent.keyDown(screen.getByRole('dialog', { name: "amy's card" }), { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: "amy's card" })).toBeNull();
    // chat.js's renderer marks mentions with data-chat-user; the fallback here doesn't,
    // so stand one in the list the way the renderer would
    const line = document.querySelector('.chat-scroll .chat-line')!;
    const span = document.createElement('span');
    span.setAttribute('data-chat-user', 'bob');
    span.textContent = '@bob';
    line.appendChild(span);
    fireEvent.click(span);
    expect(await screen.findByRole('dialog', { name: "bob's card" })).toBeTruthy();
  });

  it("a card that can't load still offers the lists", async () => {
    const api = fakeApi();
    api.user.mockImplementation(async () => {
      throw new Error('offline');
    });
    renderChat(api);
    const card = await openCard('bob');
    expect(await within(card).findByText('No info available')).toBeTruthy();
    expect(within(card).getByRole('button', { name: '🚫 Block' })).toBeTruthy();
  });
});
