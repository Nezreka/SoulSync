import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi } from '../-chat.api';

import protocolSrc from '../../../../static/chat-protocol.js?raw';
import { ChatView } from './chat-page';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

beforeAll(() => {
  new Function(protocolSrc)();
});
afterAll(() => {
  delete (globalThis as { ChatProtocol?: unknown }).ChatProtocol;
});

function renderAs(self: string) {
  const api: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => ({
      configured: true,
      room: 'SoulSync',
      can_send: true,
      is_admin: false,
      username: self,
    })),
    rooms: vi.fn(async () => ({ home: 'SoulSync', rooms: [] })),
    room: vi.fn(async () => ({
      room: 'SoulSync',
      joined: true,
      messages: [{ username: 'amy', timestamp: '2026-12-08T10:00:00', message: 'hi', rich: true }],
      users: [],
      can_send: true,
      protocol: [],
    })),
    history: vi.fn(async () => ({ messages: [], done: true })),
    search: vi.fn(async () => ({ messages: [] })),
    send: vi.fn(async () => ({ ok: true })),
    react: vi.fn(async () => ({ ok: true })),
    protocol: vi.fn(async () => ({ ok: true })),
    conversations: vi.fn(async () => ({ conversations: [] })),
    conversation: vi.fn(async () => ({ username: 'x', messages: [], can_send: true })),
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
    metaSearch: vi.fn(async () => ({
      albums: [
        {
          id: 'h1',
          name: 'Homogenic',
          artist: 'Björk',
          year: '1997',
          image_url: 'https://a/h.jpg',
        },
      ],
    })),
  };
  render(<ChatView options={{ api: api as unknown as ChatApi, pollMs: 0 }} />);
  return api;
}

async function box() {
  const b = (await screen.findByRole('textbox', { name: /Message #/ })) as HTMLTextAreaElement;
  await waitFor(() => expect(b.disabled).toBe(false));
  return b;
}

function type(b: HTMLTextAreaElement, value: string) {
  fireEvent.change(b, { target: { value, selectionStart: value.length } });
}

describe('slash commands, now playing and wanted', () => {
  beforeEach(() => {
    localStorage.clear();
    // SoulSync format: cards ride the envelope
    localStorage.setItem('chat_ss_only', '1');
  });
  afterEach(() => {
    delete (window as { __ssCurrentTrack?: unknown }).__ssCurrentTrack;
  });

  it('typing / lists what can run here; /shrug sends its words with the shrug', async () => {
    const api = renderAs('amy');
    const b = await box();
    type(b, '/');
    const list = screen.getByRole('listbox', { name: 'Commands' });
    const names = within(list)
      .getAllByRole('option')
      .map((o) => o.textContent ?? '');
    expect(names.some((n) => n.startsWith('/np'))).toBe(true);
    // not a moderator: no /pin; the jukebox's own are offered
    expect(names.some((n) => n.startsWith('/pin'))).toBe(false);
    expect(names.some((n) => n.startsWith('/play'))).toBe(true);
    type(b, '/shrug fine');
    fireEvent.keyDown(b, { key: 'Enter' });
    await waitFor(() => expect(api.send).toHaveBeenCalled());
    expect(api.send.mock.calls[0]![0]).toMatchObject({ message: 'fine ¯\\_(ツ)_/¯' });
  });

  it('/topic sets the topic on the room bus', async () => {
    const api = renderAs('amy');
    const b = await box();
    type(b, '/topic new music friday');
    fireEvent.keyDown(b, { key: 'Enter' });
    await waitFor(() =>
      expect(api.protocol).toHaveBeenCalledWith('SoulSync', {
        k: 'topic.set',
        t: 'new music friday',
      }),
    );
    expect(b.value).toBe('');
  });

  it('/np shares the playing track as a card', async () => {
    (window as { __ssCurrentTrack?: unknown }).__ssCurrentTrack = {
      title: 'Hoppípolla',
      artist: 'Sigur Rós',
      album: 'Takk',
      duration_ms: 268000,
      image_url: 'https://a/takk.jpg',
    };
    const api = renderAs('amy');
    const b = await box();
    type(b, '/np');
    fireEvent.keyDown(b, { key: 'Enter' });
    await waitFor(() => expect(api.send).toHaveBeenCalled());
    expect(api.send.mock.calls[0]![0]).toMatchObject({
      message: '🎵 Now Playing: Sigur Rós - Hoppípolla (Takk)',
      np: { t: 'Hoppípolla', a: 'Sigur Rós', img: 'https://a/takk.jpg', dur: 268000 },
    });
    // it had art: no search needed
    expect(api.metaSearch).not.toHaveBeenCalled();
  });

  it('the 🔍 button opens Wanted; a pick posts the card and closes it', async () => {
    const api = renderAs('amy');
    await box();
    fireEvent.click(screen.getByRole('button', { name: 'Post a Wanted card' }));
    const drawer = screen.getByRole('dialog', { name: 'Post a Wanted card' });
    fireEvent.change(within(drawer).getByRole('textbox'), { target: { value: 'homogenic' } });
    fireEvent.click(within(drawer).getByRole('button', { name: 'Deezer' }));
    await waitFor(() => expect(api.metaSearch).toHaveBeenCalledWith('homogenic', 'deezer'), {
      timeout: 2000,
    });
    fireEvent.click(await within(drawer).findByRole('button', { name: '⭐ Post to Chat' }));
    await waitFor(() => expect(api.send).toHaveBeenCalled());
    expect(api.send.mock.calls[0]![0]).toMatchObject({
      message: '🔍 In Search Of: [ALBUM] Björk - Homogenic (1997)',
      want: { t: 'Homogenic', a: 'Björk', ty: 'album', id: 'h1' },
    });
    expect(screen.queryByRole('dialog', { name: 'Post a Wanted card' })).toBeNull();
  });

  it('/want <words> searches at once', async () => {
    const api = renderAs('amy');
    const b = await box();
    type(b, '/want homogenic');
    fireEvent.keyDown(b, { key: 'Enter' });
    expect(screen.getByRole('dialog', { name: 'Post a Wanted card' })).toBeTruthy();
    await waitFor(() => expect(api.metaSearch).toHaveBeenCalledWith('homogenic', 'auto'));
  });

  it('plain text mode offers no cards: no buttons, no /np', async () => {
    localStorage.setItem('chat_ss_only', '0');
    const api = renderAs('amy');
    const b = await box();
    expect(screen.queryByRole('button', { name: 'Post a Wanted card' })).toBeNull();
    expect(screen.queryByRole('button', { name: "Share what you're playing" })).toBeNull();
    type(b, '/np');
    expect(screen.queryByRole('listbox', { name: 'Commands' })).toBeNull();
    // not a command here: it goes as the words typed
    fireEvent.keyDown(b, { key: 'Enter' });
    await waitFor(() => expect(api.send).toHaveBeenCalled());
    expect(api.send.mock.calls[0]![0]).toMatchObject({ message: '/np', plain: true });
  });

  it('/blocklist opens the lists on Blocked', async () => {
    renderAs('amy');
    const b = await box();
    type(b, '/blocklist');
    fireEvent.keyDown(b, { key: 'Enter' });
    const drawer = screen.getByRole('dialog', { name: 'Social & Lists' });
    expect(
      within(drawer)
        .getByRole('tab', { name: /Blocked/ })
        .getAttribute('aria-selected'),
    ).toBe('true');
  });

  it('/gif opens the GIF search with the words in it', async () => {
    renderAs('amy');
    const b = await box();
    type(b, '/gif cats');
    await act(async () => {
      fireEvent.keyDown(b, { key: 'Enter' });
    });
    const pop = screen.getByRole('dialog', { name: 'GIFs' });
    expect((within(pop).getByRole('searchbox') as HTMLInputElement).value).toBe('cats');
  });
});
