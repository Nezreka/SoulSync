import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';
import type { ChatMessage, ChatRoomResponse } from '../-chat.types';

import { ChatFailure } from '../-chat.api';
import { resetBeacons } from '../-use-chat';
import { ChatView } from './chat-page';

const status = {
  configured: true,
  room: 'SoulSync',
  can_send: true,
  is_admin: true,
  username: 'me',
  connected: true,
};

function msg(u: string, ts: string, text: string, extra: Partial<ChatMessage> = {}): ChatMessage {
  return { username: u, timestamp: ts, message: text, rich: true, ...extra };
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- a fake's methods take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

function fakeApi(over: Partial<Record<keyof ChatApi, FakeFn>> = {}) {
  let roomBody: ChatRoomResponse = {
    room: 'SoulSync',
    joined: true,
    messages: [
      msg('amy', '2026-12-08T10:00:00', 'hello @me'),
      msg('bob', '2026-12-08T10:01:00', 'in help', { chan: 'help' }),
      msg('me', '2026-12-08T10:02:00', 'my own words'),
    ],
    users: [{ username: 'amy' }, { username: 'bob' }, { username: 'me' }],
    can_send: true,
    protocol: [],
  };
  const api: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => status),
    rooms: vi.fn(async () => ({
      home: 'SoulSync',
      rooms: [{ name: 'SoulSync', home: true }],
      can_manage: false,
    })),
    room: vi.fn(async () => roomBody),
    history: vi.fn(async () => ({ messages: [], done: true })),
    search: vi.fn(async () => ({ messages: [msg('amy', '2026-12-01T10:00:00', 'found it')] })),
    send: vi.fn(async () => ({ ok: true })),
    react: vi.fn(async () => ({ ok: true })),
    protocol: vi.fn(async () => ({ ok: true })),
    conversations: vi.fn(async () => ({
      conversations: [{ username: 'amy', hasUnAcknowledgedMessages: true }],
    })),
    conversation: vi.fn(async () => ({
      username: 'amy',
      messages: [msg('amy', '2026-12-08T09:00:00', 'psst')],
      can_send: true,
    })),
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
    ...over,
  };
  return {
    api: api as unknown as ChatApi,
    raw: api,
    setRoom: (b: Partial<ChatRoomResponse>) => {
      roomBody = { ...roomBody, ...b };
    },
  };
}

function renderChat(f = fakeApi()) {
  render(<ChatView options={{ api: f.api, pollMs: 0 }} />);
  return f;
}

beforeEach(() => {
  localStorage.clear();
  resetBeacons();
  // jsdom has no layout: give the list a size so scroll maths runs
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value() {} });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('ChatView', () => {
  it('opens the home room on #general and hides other channels and thread replies', async () => {
    renderChat();
    expect(await screen.findByText('hello')).toBeTruthy();
    expect(screen.getByText('my own words')).toBeTruthy();
    expect(screen.queryByText('in help')).toBeNull();
    // the mention of us is marked
    expect(document.querySelector('.chat-line--me')).toBeTruthy();
  });

  it('shows an unread count on the channel with news, and clears it on opening', async () => {
    renderChat();
    await screen.findByText('hello');
    const help = screen.getByRole('button', { name: /^#\s*help/ });
    expect(within(help).getByLabelText('1 unread')).toBeTruthy();
    fireEvent.click(help);
    expect(await screen.findByText('in help')).toBeTruthy();
    expect(
      screen.getByRole('button', { name: /^#\s*general/ }).querySelector('.chat-chan-unread'),
    ).toBeNull();
  });

  it('sends on Enter, shows the line at once, keeps Shift+Enter as a newline', async () => {
    const f = renderChat();
    await screen.findByText('hello');
    const box = screen.getByRole('textbox', { name: /Message #general/ }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'line one' } });
    fireEvent.keyDown(box, { key: 'Enter', shiftKey: true });
    expect(f.raw.send).not.toHaveBeenCalled();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(await screen.findByText('line one')).toBeTruthy();
    expect(screen.getByText('sending…')).toBeTruthy();
    expect(box.value).toBe('');
    await waitFor(() => expect(f.raw.send).toHaveBeenCalledTimes(1));
    // #general without "SoulSync only" goes out as plain text
    expect(f.raw.send.mock.calls[0]![0]).toEqual({
      message: 'line one',
      room: 'SoulSync',
      plain: true,
    });
  });

  it('says hello once per room with our avatar, never in plain text or without one', async () => {
    const hellos = (f: ReturnType<typeof fakeApi>) =>
      f.raw.protocol.mock.calls.filter((c) => (c[1] as { k: string }).k === 'hello');
    // plain text (#general, all messages): a hello would be a noise line
    localStorage.setItem('chat_avatar', '3');
    let f = renderChat();
    await screen.findByText('hello');
    expect(hellos(f)).toHaveLength(0);
    cleanup();
    // SoulSync only, with an avatar: once, carrying the face
    localStorage.setItem('chat_ss_only', '1');
    f = renderChat();
    await waitFor(() => expect(hellos(f)).toHaveLength(1));
    expect(hellos(f)[0]).toEqual(['SoulSync', { k: 'hello', av: 3 }]);
    await act(async () => {
      window.dispatchEvent(new Event('visibilitychange'));
    });
    expect(hellos(f)).toHaveLength(1);
    cleanup();
    // no avatar, nothing to announce
    resetBeacons();
    localStorage.removeItem('chat_avatar');
    f = renderChat();
    await screen.findByText('hello');
    expect(hellos(f)).toHaveLength(0);
  });

  it('Enter inside an open ``` fence is a new line, and sends once the fence closes', async () => {
    const f = renderChat();
    await screen.findByText('hello');
    const box = screen.getByRole('textbox', { name: /Message #general/ }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: '```' } });
    const open = fireEvent.keyDown(box, { key: 'Enter' });
    // not prevented: the browser puts the newline in, nothing is sent
    expect(open).toBe(true);
    expect(f.raw.send).not.toHaveBeenCalled();
    expect(box.value).toBe('```');
    fireEvent.change(box, { target: { value: '```\ncode\n```' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(f.raw.send).toHaveBeenCalledTimes(1));
  });

  it('a failed send stays on screen with send again', async () => {
    const f = fakeApi({
      send: vi.fn(async () => {
        throw new ChatFailure('slskd rejected the message', 502);
      }),
    });
    renderChat(f);
    await screen.findByText('hello');
    const box = screen.getByRole('textbox', { name: /Message #general/ });
    fireEvent.change(box, { target: { value: 'oops' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(await screen.findByRole('alert')).toBeTruthy();
    expect(screen.getByText(/slskd rejected the message/)).toBeTruthy();
    f.raw.send = vi.fn(async () => ({ ok: true }));
    (f.api as unknown as { send: unknown }).send = f.raw.send;
    fireEvent.click(screen.getByRole('button', { name: 'send again' }));
    await waitFor(() => expect(f.raw.send).toHaveBeenCalledTimes(1));
    expect(screen.getAllByText('oops')).toHaveLength(1);
  });

  it('in a channel the envelope carries the channel tag, and replies carry the quote', async () => {
    const f = renderChat();
    await screen.findByText('hello');
    fireEvent.click(screen.getByRole('button', { name: /^#\s*help/ }));
    await screen.findByText('in help');
    fireEvent.click(screen.getAllByRole('button', { name: 'Reply' })[0]!);
    expect(screen.getByText(/Replying to/)).toBeTruthy();
    const box = screen.getByRole('textbox', { name: /Message #help/ });
    fireEvent.change(box, { target: { value: 'sure' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(f.raw.send).toHaveBeenCalled());
    expect(f.raw.send.mock.calls[0]![0]).toMatchObject({
      message: 'sure',
      chan: 'help',
      reply: { u: 'bob', x: 'in help' },
    });
    expect(screen.queryByText(/Replying to/)).toBeNull();
  });

  it('Esc cancels a reply', async () => {
    renderChat();
    await screen.findByText('hello');
    fireEvent.click(screen.getAllByRole('button', { name: 'Reply' })[0]!);
    const box = screen.getByRole('textbox', { name: /Message #general/ });
    fireEvent.keyDown(box, { key: 'Escape' });
    expect(screen.queryByText(/Replying to/)).toBeNull();
  });

  it('Up in an empty box edits your last SoulSync message, and the save carries the edit key', async () => {
    const f = renderChat();
    await screen.findByText('my own words');
    const box = screen.getByRole('textbox', { name: /Message #general/ }) as HTMLTextAreaElement;
    fireEvent.keyDown(box, { key: 'ArrowUp' });
    await waitFor(() => expect(box.value).toBe('my own words'));
    expect(screen.getByText(/Editing your message/)).toBeTruthy();
    // #general sends plain text by default, but an edit always rides the envelope
    fireEvent.change(box, { target: { value: 'my better words' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(f.raw.send).toHaveBeenCalled());
    expect(f.raw.send.mock.calls[0]![0]).toMatchObject({
      message: 'my better words',
      edit: 'me|2026-12-08T10:02:00|my own words',
    });
    // an edit doesn't add a second line; the poll folds it in
    expect(screen.queryByText('sending…')).toBeNull();
  });

  it('suggests @names while typing and fills the pick', async () => {
    renderChat();
    await screen.findByText('hello');
    const box = screen.getByRole('textbox', { name: /Message #general/ }) as HTMLTextAreaElement;
    fireEvent.change(box, { target: { value: 'hi @a', selectionStart: 5 } });
    const pop = await screen.findByRole('listbox', { name: 'Mention someone' });
    // by its spoken name: the face beside it is only a picture
    expect(within(pop).getAllByRole('option')).toHaveLength(1);
    expect(within(pop).getByRole('option', { name: '@amy' })).toBeInTheDocument();
    fireEvent.keyDown(box, { key: 'Enter' });
    expect(box.value).toBe('hi @amy ');
  });

  it('a reaction shows at once and is sent with the full text', async () => {
    const f = renderChat();
    await screen.findByText('hello');
    fireEvent.click(screen.getAllByRole('button', { name: 'React with 🔥' })[0]!);
    await waitFor(() =>
      expect(f.raw.react).toHaveBeenCalledWith(
        'SoulSync',
        { user: 'amy', text: 'hello @me' },
        '🔥',
      ),
    );
    // our own chip shows at once, and can't be added twice
    const chip = [...document.querySelectorAll<HTMLButtonElement>('.chat-react-chip')].find((c) =>
      c.textContent?.includes('🔥'),
    );
    expect(chip?.disabled).toBe(true);
  });

  it('opens a DM from the sidebar and sends there without the room envelope', async () => {
    const f = renderChat();
    await screen.findByText('hello');
    fireEvent.click(
      within(document.querySelector('.chat-side') as HTMLElement).getByRole('button', {
        name: /^amy/,
      }),
    );
    expect(await screen.findByText('psst')).toBeTruthy();
    const box = screen.getByRole('textbox', { name: 'Message amy' });
    fireEvent.change(box, { target: { value: 'hey you' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await waitFor(() => expect(f.raw.sendPm).toHaveBeenCalledWith('amy', 'hey you'));
    expect(f.raw.send).not.toHaveBeenCalled();
  });

  it('keeps showing the room through a hiccup, and says so after three failures', async () => {
    const f = fakeApi();
    let fail = false;
    f.raw.room.mockImplementation(async () => {
      if (fail) throw new ChatFailure('slskd is down', 502);
      return {
        room: 'SoulSync',
        joined: true,
        messages: [msg('amy', '2026-12-08T10:00:00', 'hello')],
        users: [],
        can_send: true,
      };
    });
    render(<ChatView options={{ api: f.api, pollMs: 0 }} />);
    await screen.findByText('hello');
    fail = true;
    const refresh = async () => {
      await act(async () => {
        window.dispatchEvent(
          new CustomEvent('ss:chat-room-message', { detail: { room: 'SoulSync', messages: [] } }),
        );
        await Promise.resolve();
      });
    };
    await refresh();
    expect(await screen.findByText('Reconnecting…')).toBeTruthy();
    expect(screen.getByText('hello')).toBeTruthy();
    await refresh();
    await refresh();
    expect(await screen.findByText('slskd is down')).toBeTruthy();
  });

  it('a socket push adds the message without waiting for the poll', async () => {
    renderChat();
    await screen.findByText('hello');
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-message', {
          detail: { room: 'SoulSync', messages: [msg('amy', '2026-12-08T10:05:00', 'live one')] },
        }),
      );
    });
    expect(await screen.findByText('live one')).toBeTruthy();
  });

  it('a push for another room is ignored', async () => {
    renderChat();
    await screen.findByText('hello');
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-message', {
          detail: { room: 'Elsewhere', messages: [msg('x', '2026-12-08T10:05:00', 'not here')] },
        }),
      );
    });
    await new Promise((r) => setTimeout(r, 20));
    expect(screen.queryByText('not here')).toBeNull();
  });

  it('searches the history and goes back to the room', async () => {
    const f = renderChat();
    await screen.findByText('hello');
    fireEvent.click(screen.getByRole('button', { name: "Search this room's history" }));
    const input = screen.getByRole('searchbox', { name: 'Search history' });
    fireEvent.change(input, { target: { value: 'found' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(await screen.findByText('found it')).toBeTruthy();
    expect(f.raw.search).toHaveBeenCalledWith('SoulSync', 'found');
    expect(screen.getByRole('textbox', { name: /Message/ })).toHaveProperty('disabled', true);
    fireEvent.click(screen.getByRole('button', { name: 'Back to the room' }));
    expect(await screen.findByText('hello')).toBeTruthy();
  });

  it('shows our own face and everybody we know by face, before anybody speaks', async () => {
    const face = (root: Element | null, n: number) =>
      root?.querySelector(`img[src="/static/avatar/${n}.png"]`);
    const row = (name: string) =>
      [...document.querySelectorAll('.chat-user')].find((r) => r.textContent?.includes(name)) ??
      null;
    const f = fakeApi();
    f.raw.status.mockResolvedValue({ ...(await f.raw.status()), avatar: 7, badge: 'vinyl' });
    f.setRoom({
      messages: [],
      users: ['me', 'amy', 'bob', 'cat'].map((username) => ({ username })),
      protocol: [
        { username: 'amy', timestamp: '2026-12-08T10:00:00', p: { k: 'hello', av: 12 } },
      ] as never,
    });
    localStorage.setItem('chat_avatar_cache', JSON.stringify({ bob: 9 }));
    renderChat(f);
    await waitFor(() => expect(face(row('amy'), 12)).toBeTruthy());
    expect(face(document.querySelector('.chat-userpanel-av'), 7)).toBeTruthy();
    expect(face(row('me'), 7)).toBeTruthy();
    expect(face(row('bob'), 9)).toBeTruthy();
    expect(row('cat')?.querySelector('img')).toBeNull();
    // the next visit knows them too, and what we send carries our own
    expect(JSON.parse(localStorage.getItem('chat_avatar_cache')!)).toEqual({
      bob: 9,
      amy: 12,
      me: 7,
    });
    expect(localStorage.getItem('chat_avatar')).toBe('7');
    expect(localStorage.getItem('chat_badge')).toBe('vinyl');
    // their card has it as well
    fireEvent.click(row('amy')!);
    expect(face(await screen.findByRole('dialog', { name: "amy's card" }), 12)).toBeTruthy();
  });

  it("draws the creator's reserved face only on its owner, never a forged claim", async () => {
    const f = fakeApi();
    f.setRoom({
      messages: [
        { ...msg('mallory', '2026-12-08T10:00:00', 'i am boulder'), rich: true, av: 100 },
        { ...msg('BoulderBadgeDad', '2026-12-08T10:10:00', 'no you are not'), rich: true, av: 100 },
      ],
    });
    renderChat(f);
    await screen.findByText('no you are not');
    const faces = [...document.querySelectorAll<HTMLImageElement>('img[src*="/avatar/100.png"]')];
    const owners = faces.map(
      (img) => img.closest('.chat-group')?.querySelector('.chat-msg-user')?.textContent,
    );
    expect(owners).toContain('BoulderBadgeDad');
    expect(owners).not.toContain('mallory');
  });

  it('shows the join gate when auto-join is off', async () => {
    const f = fakeApi();
    f.setRoom({ joined: false, messages: [] });
    renderChat(f);
    expect(await screen.findByText(/You're not in SoulSync/)).toBeTruthy();
    // Join turns auto-join back on (chat.js's gate), and the room is fetched again
    const before = f.raw.room.mock.calls.length;
    f.setRoom({ joined: true, messages: [msg('amy', '2026-12-08T10:00:00', 'back in')] });
    fireEvent.click(screen.getByRole('button', { name: 'Join room' }));
    await waitFor(() => expect(f.raw.saveSettings).toHaveBeenCalledWith({ auto_join: true }));
    expect(await screen.findByText('back in')).toBeTruthy();
    expect(f.raw.room.mock.calls.length).toBeGreaterThan(before);
  });

  it('says plainly when chat has no Soulseek', async () => {
    const f = fakeApi({ status: vi.fn(async () => ({ ...status, configured: false })) });
    renderChat(f);
    expect(await screen.findByText('Chat needs Soulseek')).toBeTruthy();
  });

  it('renders remote text as text, never html (without the chat.js renderer)', async () => {
    const f = fakeApi();
    f.setRoom({ messages: [msg('evil', '2026-12-08T10:00:00', '<img src=x onerror=alert(1)>')] });
    renderChat(f);
    expect(await screen.findByText('<img src=x onerror=alert(1)>')).toBeTruthy();
    expect(document.querySelector('.chat-scroll img[src="x"]')).toBeNull();
  });

  it('hides blocked people, and counts them', async () => {
    localStorage.setItem('chat_blocked', JSON.stringify(['amy']));
    renderChat();
    await screen.findByText('my own words');
    expect(screen.queryByText('hello')).toBeNull();
    expect(screen.getByText(/1 message from muted users hidden/)).toBeTruthy();
  });

  it('typing: shows who, and announces ours at most every 20s', async () => {
    const f = renderChat();
    await screen.findByText('hello');
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:chat-room-protocol', {
          detail: {
            room: 'SoulSync',
            events: [{ username: 'amy', timestamp: 'x', p: { k: 'typ' } }],
          },
        }),
      );
    });
    // archive replays in the first moment after opening don't count as typing
    expect(screen.queryByText(/is typing/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /^#\s*help/ }));
    const box = screen.getByRole('textbox', { name: /Message #help/ });
    fireEvent.change(box, { target: { value: 'a' } });
    fireEvent.change(box, { target: { value: 'ab' } });
    await waitFor(() => expect(f.raw.protocol).toHaveBeenCalledTimes(1));
    expect(f.raw.protocol).toHaveBeenCalledWith('SoulSync', { k: 'typ' });
  });
});

describe('the sidebar: mute, close a DM, rooms', () => {
  it('muting a channel takes its badge away, keeps it readable, and is remembered', async () => {
    renderChat();
    await screen.findByText('hello');
    const help = screen.getByRole('button', { name: /^#\s*help/ });
    expect(within(help).getByLabelText('1 unread')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Mute #help' }));
    expect(within(help).queryByLabelText('1 unread')).toBeNull();
    expect(help.className).toMatch(/chat-chan--muted/);
    expect(JSON.parse(localStorage.getItem('chat_chan_muted') ?? '[]')).toEqual(['help']);
    fireEvent.click(help);
    expect(await screen.findByText('in help')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Unmute #help' }));
    expect(localStorage.getItem('chat_chan_muted')).toBe('[]');
  });

  it('closing a DM hides it here; something new brings it back', async () => {
    const f = fakeApi({
      conversations: vi.fn(async () => ({ conversations: [{ username: 'amy' }] })),
    });
    renderChat(f);
    await screen.findByText('hello');
    fireEvent.click(await screen.findByRole('button', { name: 'Close conversation with amy' }));
    expect(screen.queryByRole('button', { name: 'Close conversation with amy' })).toBeNull();
    expect(JSON.parse(localStorage.getItem('chat_hidden_dms') ?? '[]')).toEqual(['amy']);
  });

  it('a closed DM with an unread message is listed again, for good', async () => {
    localStorage.setItem('chat_hidden_dms', JSON.stringify(['amy']));
    renderChat();
    await screen.findByText('hello');
    expect(await screen.findByRole('button', { name: 'Close conversation with amy' })).toBeTruthy();
    await waitFor(() => expect(localStorage.getItem('chat_hidden_dms')).toBe('[]'));
  });

  it('the PM head closes the conversation and goes back to the room', async () => {
    renderChat(
      fakeApi({ conversations: vi.fn(async () => ({ conversations: [{ username: 'amy' }] })) }),
    );
    await screen.findByText('hello');
    fireEvent.click(
      within(document.querySelector('.chat-side') as HTMLElement).getByRole('button', {
        name: /^amy/,
      }),
    );
    expect(await screen.findByText('psst')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '✕ Close Chat' }));
    expect(await screen.findByText('hello')).toBeTruthy();
    expect(JSON.parse(localStorage.getItem('chat_hidden_dms') ?? '[]')).toEqual(['amy']);
  });

  it('an admin browses rooms, joins one and lands in it; leaving asks first', async () => {
    const f = fakeApi({
      rooms: vi.fn(async () => ({
        home: 'SoulSync',
        rooms: [
          { name: 'SoulSync', home: true },
          { name: 'Indie', home: false },
        ],
        can_manage: true,
      })),
      roomsAvailable: vi.fn(async () => ({
        rooms: [
          { name: 'Indie', users: 40 },
          { name: 'Jazz', users: 12 },
          { name: 'hush', users: 2, private: true },
        ],
        joined: ['SoulSync', 'Indie'],
      })),
    });
    const confirm = vi.fn(async () => true);
    (window as { showConfirmDialog?: unknown }).showConfirmDialog = confirm;
    renderChat(f);
    await screen.findByText('hello');
    fireEvent.click(await screen.findByRole('button', { name: 'Browse Soulseek rooms' }));
    const modal = screen.getByRole('dialog', { name: 'Browse Soulseek rooms' });
    expect(await within(modal).findByText('# Jazz')).toBeTruthy();
    expect(within(modal).getByText('joined')).toBeTruthy();
    expect(within(modal).queryByText('# hush')).toBeNull();
    fireEvent.click(within(modal).getByRole('button', { name: 'Join Jazz' }));
    await waitFor(() => expect(f.raw.joinRoom).toHaveBeenCalledWith('Jazz'));
    await waitFor(() => expect(f.raw.room).toHaveBeenCalledWith('Jazz'));
    expect(screen.queryByRole('dialog', { name: 'Browse Soulseek rooms' })).toBeNull();
    // the home room has no leave button; an extra room does, behind a confirm
    expect(screen.queryByRole('button', { name: 'Leave SoulSync' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Leave Indie' }));
    await waitFor(() => expect(f.raw.leaveRoom).toHaveBeenCalledWith('Indie'));
    expect(confirm).toHaveBeenCalled();
    delete (window as { showConfirmDialog?: unknown }).showConfirmDialog;
  });
});
