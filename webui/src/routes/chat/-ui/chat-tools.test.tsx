import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi, ChatMediaApi } from '../-chat.api';
import type { ChatMessage } from '../-chat.types';

import { buildRoomPayload, fileMessageText } from '../-chat.logic';
import { handleCardClick, isFileMessage } from './chat-cards';
import { ChatView } from './chat-page';
import { emojiInsert, fileKind, insertAt, uploadedMeta, wrapSelection } from './chat-tools';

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

function chatApi(messages: ChatMessage[] = []) {
  const api: Record<keyof ChatApi, FakeFn> = {
    status: vi.fn(async () => status),
    rooms: vi.fn(async () => ({ home: 'SoulSync', rooms: [{ name: 'SoulSync', home: true }] })),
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
    conversations: vi.fn(async () => ({ conversations: [{ username: 'amy' }] })),
    conversation: vi.fn(async () => ({ username: 'amy', messages: [], can_send: true })),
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
  return api;
}

function mediaApi() {
  const m: Record<keyof ChatMediaApi, FakeFn> = {
    gifs: vi.fn(async () => ({
      gifs: [{ url: 'https://media.giphy.com/a.gif', preview: 'https://media.giphy.com/a_s.gif' }],
    })),
    upload: vi.fn(async (_f: File, onProgress: (n: number) => void) => {
      onProgress(50);
      return {
        ok: true,
        url: 'https://filepost.dev/f/abc',
        name: 'song.flac',
        size: 2048,
        mime: 'audio/flac',
      };
    }),
    librarySearch: vi.fn(async () => ({
      tracks: [{ id: 7, title: 'Hoppípolla', artist: 'Sigur Rós', size: 1024 }],
    })),
    uploadTrack: vi.fn(async () => ({
      ok: true,
      url: 'https://filepost.dev/f/t7',
      name: 'Hoppipolla.flac',
      size: 1024,
      mime: 'audio/flac',
    })),
    importFile: vi.fn(async () => ({ ok: true, auto_import: true })),
    overlayTemplates: vi.fn(async () => ({
      templates: [{ id: 4, name: 'Lower third', layer_count: 2, kind: 'poster' }],
    })),
    overlayTemplate: vi.fn(async () => ({
      name: 'Lower third',
      definition: { layers: [{ t: 'text' }, { t: 'box' }] },
    })),
  };
  return m;
}

const fakeEmoji = {
  map: { fire: '🔥', heart: '❤️' },
  cats: [
    { slug: 'smileys', icon: '😀', title: 'Smileys', names: ['heart'] },
    { slug: 'symbols', icon: '🔣', title: 'Symbols', names: ['fire'] },
  ],
  animated: { a_fire: { cp: '1f525', u: '🔥', name: 'fire' } },
  search: (q: string) => (q.includes('fi') ? ['fire', 'a_fire'] : []),
  recent: () => [],
  pushRecent: vi.fn(),
  staticUrl: () => 'https://x/128.png',
};

function renderChat(api = chatApi(), media = mediaApi()) {
  render(
    <ChatView
      options={{ api: api as unknown as ChatApi, pollMs: 0 }}
      mediaApi={media as unknown as ChatMediaApi}
    />,
  );
  return { api, media };
}

beforeEach(() => {
  localStorage.clear();
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value() {} });
  (globalThis as { ChatPage?: unknown }).ChatPage = { emoji: fakeEmoji };
});

afterEach(() => {
  delete (globalThis as { ChatPage?: unknown }).ChatPage;
  vi.useRealTimers();
});

describe('helpers', () => {
  it('wraps the selection, or puts the caret between an empty pair', () => {
    expect(wrapSelection('say hi now', 4, 6, ['**', '**'])).toEqual({
      value: 'say **hi** now',
      caret: 10,
    });
    expect(wrapSelection('ab', 1, 1, ['`', '`'])).toEqual({ value: 'a``b', caret: 2 });
    expect(wrapSelection('x', 0, 1, ['> ', ''])).toEqual({ value: '> x', caret: 3 });
  });

  it('inserts at the caret, replacing a selection', () => {
    expect(insertAt('hello world', 6, 11, '🔥')).toEqual({ value: 'hello 🔥', caret: 8 });
  });

  it('an animated emoji goes in as its shortcode, a plain one as the glyph', () => {
    expect(emojiInsert(fakeEmoji, 'a_fire')).toBe(':a_fire: ');
    expect(emojiInsert(fakeEmoji, 'heart')).toBe('❤️');
  });

  it('a file message is the caption then the link', () => {
    expect(fileMessageText('https://f/x', '  look ')).toBe('look\nhttps://f/x');
    expect(fileMessageText('https://f/x', '')).toBe('https://f/x');
    expect(uploadedMeta({ name: 'a.flac', size: 5, mime: 'audio/flac' }, ' hi ')).toEqual({
      n: 'a.flac',
      s: 5,
      m: 'audio/flac',
      textLead: 'hi',
    });
  });

  it('plain text has nowhere to carry a file card', () => {
    const base = {
      text: 'https://f/x',
      room: 'SoulSync',
      channelled: true,
      channel: 'general',
      thread: null,
      replyTo: null,
      editKey: null,
      avatar: 0,
      badge: '',
      file: { n: 'a', s: 1, m: '' },
    };
    expect(buildRoomPayload({ ...base, plain: true })).toEqual({
      message: 'https://f/x',
      room: 'SoulSync',
      plain: true,
    });
    expect(buildRoomPayload({ ...base, plain: false }).file).toEqual({ n: 'a', s: 1, m: '' });
  });

  it('tells audio, video, images and other files apart', () => {
    expect(fileKind('a.FLAC', '')).toBe('audio');
    expect(fileKind('x', 'video/mp4')).toBe('video');
    expect(fileKind('p.webp', '')).toBe('image');
    expect(fileKind('notes.pdf', 'application/pdf')).toBe('file');
  });
});

describe('composer tools', () => {
  /** the box, once the view has loaded and sending is on (the tools need that) */
  async function box(name = /Message #general/) {
    const b = (await screen.findByRole('textbox', { name })) as HTMLTextAreaElement;
    await waitFor(() => expect(b.disabled).toBe(false));
    return b;
  }
  async function openDm() {
    const side = document.querySelector('.chat-side') as HTMLElement;
    fireEvent.click(await within(side).findByRole('button', { name: /^amy/ }));
  }

  it('the format bar wraps what you selected (SoulSync format only, as chat.js)', async () => {
    renderChat();
    const b = await box();
    // #general showing all messages sends plain text: no bar, and the hint says why
    expect(screen.queryByRole('button', { name: 'Bold, **text**' })).toBeNull();
    expect(screen.getByText('Plain text.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'All messages' }));
    expect(screen.queryByText('Plain text.')).toBeNull();
    fireEvent.change(b, { target: { value: 'make this loud' } });
    b.setSelectionRange(10, 14);
    fireEvent.click(screen.getByRole('button', { name: 'Bold, **text**' }));
    expect(b.value).toBe('make this **loud**');
  });

  it('plain text composes like chat.js: no poll or GIF, its own placeholder, a round Send', async () => {
    renderChat();
    const b = await box();
    expect(b.placeholder).toBe('Plain message: everyone in the room can read this…');
    expect(screen.queryByRole('button', { name: 'Start a room poll' })).toBeNull();
    expect(screen.queryByRole('button', { name: 'Send a GIF' })).toBeNull();
    // file sharing works in plain text (a clean link), so the clip stays
    expect(screen.getByRole('button', { name: 'Share a file' })).toBeTruthy();
    const send = screen.getByRole('button', { name: 'Send' });
    expect(send.className).toBe('chat-send-fab');
    expect(send.querySelector('svg')).not.toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'All messages' }));
    expect(b.placeholder).toBe('Message #general…');
    expect(screen.getByRole('button', { name: 'Start a room poll' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Send a GIF' })).toBeTruthy();
  });

  it('there is no format bar in a DM (plain text by nature)', async () => {
    renderChat();
    await box();
    await openDm();
    await box(/Message amy/);
    expect(screen.queryByRole('toolbar', { name: 'Formatting' })).toBeNull();
  });

  it('the emoji picker inserts at the caret and searches', async () => {
    renderChat();
    const b = await box();
    fireEvent.change(b, { target: { value: 'hot ' } });
    b.setSelectionRange(4, 4);
    fireEvent.click(screen.getByRole('button', { name: 'Emoji' }));
    const picker = screen.getByRole('dialog', { name: 'Emoji' });
    fireEvent.click(within(picker).getByRole('button', { name: ':fire:' }));
    expect(b.value).toBe('hot 🔥');
    expect(fakeEmoji.pushRecent).toHaveBeenCalledWith('🔥');
    fireEvent.change(within(picker).getByRole('searchbox', { name: 'Search emoji' }), {
      target: { value: 'fi' },
    });
    expect(within(picker).getByText('Results')).toBeTruthy();
    fireEvent.click(within(picker).getByRole('button', { name: 'fire' }));
    expect(b.value).toContain(':a_fire: ');
  });

  it(':shortcode suggests emoji; Enter puts in the glyph, an animated one goes in as its code', async () => {
    renderChat();
    const b = await box();
    fireEvent.change(b, { target: { value: 'so :fi', selectionStart: 6 } });
    const list = await screen.findByRole('listbox', { name: 'Emoji' });
    const opts = within(list).getAllByRole('option');
    expect(opts.map((o) => o.textContent?.trim())).toEqual(['🔥 :fire:', ':a_fire:']);
    // the animated one shows its picture
    expect(opts[1]!.querySelector('img')?.getAttribute('alt')).toBe('🔥');
    fireEvent.keyDown(b, { key: 'Enter' });
    expect(b.value).toBe('so 🔥 ');
    fireEvent.change(b, { target: { value: ':fi', selectionStart: 3 } });
    await screen.findByRole('listbox', { name: 'Emoji' });
    fireEvent.keyDown(b, { key: 'ArrowDown' });
    fireEvent.keyDown(b, { key: 'Tab' });
    expect(b.value).toBe(':a_fire: ');
    // a time is not a shortcode
    fireEvent.change(b, { target: { value: 'at 10:30', selectionStart: 8 } });
    expect(screen.queryByRole('listbox', { name: 'Emoji' })).toBeNull();
  });

  it('a GIF goes out as its link, without the reply being written', async () => {
    // SoulSync format: plain text would drop a reply anyway and prove nothing
    localStorage.setItem('chat_ss_only', '1');
    const { api, media } = renderChat(
      chatApi([{ username: 'amy', timestamp: '2026-12-08T10:00:00', message: 'hi', rich: true }]),
    );
    await screen.findByText('hi');
    fireEvent.click(screen.getByRole('button', { name: 'Reply' }));
    fireEvent.click(screen.getByRole('button', { name: 'Send a GIF' }));
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search GIFs' }), {
      target: { value: 'cat' },
    });
    const gif = await screen.findByRole('button', { name: 'Send this GIF' }, { timeout: 2000 });
    expect(media.gifs).toHaveBeenCalledWith('cat');
    fireEvent.click(gif);
    await waitFor(() => expect(api.send).toHaveBeenCalled());
    const payload = api.send.mock.calls[0]![0];
    expect(payload.message).toBe('https://media.giphy.com/a.gif');
    expect(payload.reply).toBeUndefined();
    // the reply you were writing is still there
    expect(screen.getByText(/Replying to/)).toBeTruthy();
  });

  it('upload: preview, caption, progress, then a file card message', async () => {
    localStorage.setItem('chat_ss_only', '1'); // envelope, so the card rides along
    const { api, media } = renderChat();
    await box();
    fireEvent.click(screen.getByRole('button', { name: 'Share a file' }));
    const file = new File(['x'], 'song.flac', { type: 'audio/flac' });
    fireEvent.change(screen.getByLabelText('Pick a file to share'), { target: { files: [file] } });
    const modal = screen.getByRole('dialog', { name: 'Upload and share a file' });
    expect(within(modal).getByText('song.flac')).toBeTruthy();
    expect(within(modal).getByText('AUDIO')).toBeTruthy();
    fireEvent.change(within(modal).getByRole('textbox'), { target: { value: 'new mix' } });
    fireEvent.click(within(modal).getByRole('button', { name: 'Upload & share' }));
    await waitFor(() => expect(api.send).toHaveBeenCalled());
    expect(media.upload).toHaveBeenCalledWith(file, expect.any(Function));
    expect(api.send.mock.calls[0]![0]).toMatchObject({
      message: 'new mix\nhttps://filepost.dev/f/abc',
      file: { n: 'song.flac', s: 2048, m: 'audio/flac', textLead: 'new mix' },
    });
    expect(screen.queryByRole('dialog', { name: 'Upload and share a file' })).toBeNull();
  });

  it('a failed upload says why and keeps the file to try again', async () => {
    const media = mediaApi();
    media.upload.mockImplementationOnce(async () => {
      throw new Error('File is too big');
    });
    const { api } = renderChat(chatApi(), media);
    await box();
    fireEvent.click(screen.getByRole('button', { name: 'Share a file' }));
    fireEvent.change(screen.getByLabelText('Pick a file to share'), {
      target: { files: [new File(['x'], 'big.mkv', { type: 'video/x-matroska' })] },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Upload & share' }));
    expect(await screen.findByText('File is too big')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeTruthy();
    expect(api.send).not.toHaveBeenCalled();
  });

  it('dropping a file on the composer opens the same preview', async () => {
    renderChat();
    const b = await box();
    const file = new File(['x'], 'pic.png', { type: 'image/png' });
    fireEvent.drop(b.closest('form')!, { dataTransfer: { files: [file], types: ['Files'] } });
    expect(screen.getByRole('dialog', { name: 'Upload and share a file' })).toBeTruthy();
    expect(screen.getByText('IMAGE')).toBeTruthy();
  });

  it('shares a track from your library', async () => {
    localStorage.setItem('chat_ss_only', '1');
    const { api, media } = renderChat();
    await box();
    fireEvent.click(screen.getByRole('button', { name: 'Share a file' }));
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search your library' }), {
      target: { value: 'hop' },
    });
    const row = await screen.findByRole('button', { name: /Hoppípolla/ }, { timeout: 2000 });
    fireEvent.click(row);
    await waitFor(() => expect(api.send).toHaveBeenCalled());
    expect(media.uploadTrack).toHaveBeenCalledWith(7);
    expect(api.send.mock.calls[0]![0]).toMatchObject({
      message: 'https://filepost.dev/f/t7',
      file: { n: 'Hoppipolla.flac', s: 1024, m: 'audio/flac' },
    });
  });

  it("shares an overlay template as a card, picked by its preview (chat.js's Share an overlay)", async () => {
    localStorage.setItem('chat_ss_only', '1');
    const toast = vi.fn();
    (globalThis as { showToast?: unknown }).showToast = toast;
    const { api, media } = renderChat();
    await box();
    fireEvent.click(screen.getByRole('button', { name: 'Share a file' }));
    fireEvent.click(screen.getByRole('button', { name: 'Share an overlay' }));
    const picker = screen.getByRole('dialog', { name: 'Share an overlay' });
    const pick = await within(picker).findByRole('button', { name: /Lower third/ });
    expect(within(pick).getByText('2 layers')).toBeTruthy();
    expect(pick.querySelector('img')!.getAttribute('src')).toContain(
      '/api/video/overlays/templates/4/thumb',
    );
    fireEvent.click(pick);
    await waitFor(() => expect(api.send).toHaveBeenCalled());
    expect(media.overlayTemplate).toHaveBeenCalledWith(4);
    expect(api.send.mock.calls[0]![0]).toMatchObject({
      message: '',
      room: 'SoulSync',
      overlay: { n: 'Lower third', d: { layers: [{ t: 'text' }, { t: 'box' }] } },
    });
    expect(api.send.mock.calls[0]![0].plain).toBeUndefined();
    expect(screen.queryByRole('dialog', { name: 'Share an overlay' })).toBeNull();
    await waitFor(() => expect(toast).toHaveBeenCalledWith('Shared "Lower third"', 'success'));
    delete (globalThis as { showToast?: unknown }).showToast;
  });

  it('offers no overlay in plain text or a DM, where the card would arrive as nothing', async () => {
    renderChat();
    await box();
    fireEvent.click(screen.getByRole('button', { name: 'Share a file' }));
    expect(screen.queryByRole('button', { name: 'Share an overlay' })).toBeNull();
    await openDm();
    await box(/Message amy/);
    fireEvent.click(screen.getByRole('button', { name: 'Share a file' }));
    expect(screen.queryByRole('button', { name: 'Share an overlay' })).toBeNull();
  });

  it('in a DM a file goes as its plain link (PMs never carry the envelope)', async () => {
    const { api } = renderChat();
    await box();
    await openDm();
    await box(/Message amy/);
    fireEvent.click(screen.getByRole('button', { name: 'Share a file' }));
    fireEvent.change(screen.getByLabelText('Pick a file to share'), {
      target: { files: [new File(['x'], 'song.flac', { type: 'audio/flac' })] },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Upload & share' }));
    await waitFor(() =>
      expect(api.sendPm).toHaveBeenCalledWith('amy', 'https://filepost.dev/f/abc'),
    );
    expect(api.send).not.toHaveBeenCalled();
  });
});

describe('file cards', () => {
  const fileMsg: ChatMessage = {
    username: 'amy',
    timestamp: '2026-12-08T10:00:00',
    message: 'https://filepost.dev/f/abc',
    rich: true,
    file: { n: 'song.flac', s: 2048, m: 'audio/flac' },
  };

  it('a file message draws with chat.js’s card builder', async () => {
    const build = vi.fn(
      () =>
        '<div class="chat-file-card"><button class="chat-card-btn" data-chat-copy-url="https://filepost.dev/f/abc">📋 Copy Link</button><div class="chat-file-slot"></div></div>',
    );
    (globalThis as { ChatPage?: unknown }).ChatPage = { emoji: fakeEmoji, fileCardHtml: build };
    renderChat(chatApi([fileMsg]));
    expect(await screen.findByText('📋 Copy Link')).toBeTruthy();
    expect(build).toHaveBeenCalledWith(expect.objectContaining({ file: fileMsg.file }));
    expect(isFileMessage(fileMsg)).toBe(true);
    expect(isFileMessage({ message: 'x' })).toBe(false);
  });

  it('without the builder a file message is just its text', async () => {
    renderChat(chatApi([fileMsg]));
    expect(await screen.findByText('https://filepost.dev/f/abc')).toBeTruthy();
  });

  function card(html: string): HTMLElement {
    const host = document.createElement('div');
    host.innerHTML = `<div class="chat-file-card">${html}<div class="chat-file-slot"></div></div>`;
    document.body.appendChild(host);
    return host;
  }

  it('Preview mounts an audio player in the slot, only for https links', () => {
    const play = vi
      .spyOn(HTMLMediaElement.prototype, 'play')
      .mockImplementation(async () => undefined);
    const host = card('<button data-chat-file-audio="https://filepost.dev/f/a">▶ Preview</button>');
    expect(handleCardClick(host.querySelector('button'), vi.fn())).toBe(true);
    const audio = host.querySelector('audio')!;
    expect(audio.src).toBe('https://filepost.dev/f/a');
    expect(play).toHaveBeenCalled();
    const bad = card('<button data-chat-file-audio="javascript:alert(1)">▶ Preview</button>');
    handleCardClick(bad.querySelector('button'), vi.fn());
    expect(bad.querySelector('audio')).toBeNull();
    play.mockRestore();
  });

  it('Fullscreen opens the lightbox; Expand toggles the inline preview', () => {
    const open = vi.fn();
    const host = card(
      '<button data-chat-file-lightbox="https://filepost.dev/p.png" data-chat-file-title="p.png">🔍</button>' +
        '<button class="chat-card-btn" data-chat-file-toggle-expand>🖼 Expand Preview</button>' +
        '<div class="chat-file-expanded-preview" hidden></div>',
    );
    handleCardClick(host.querySelector('[data-chat-file-lightbox]'), open);
    expect(open).toHaveBeenCalledWith('https://filepost.dev/p.png', 'p.png');
    const btn = host.querySelector<HTMLElement>('[data-chat-file-toggle-expand]')!;
    handleCardClick(btn, open);
    expect(host.querySelector<HTMLElement>('.chat-file-expanded-preview')!.hidden).toBe(false);
    expect(btn.textContent).toBe('🔼 Collapse Preview');
  });

  it('Save to Library posts the file and says where it went', async () => {
    const media = mediaApi();
    const toast = vi.fn();
    (globalThis as { showToast?: unknown }).showToast = toast;
    const host = card(
      '<button data-chat-file-save="https://filepost.dev/f/a" data-chat-file-name="a.flac" data-chat-file-mime="audio/flac">➕ Save to Library</button>',
    );
    const btn = host.querySelector('button')!;
    await act(async () => {
      handleCardClick(btn, vi.fn(), media as unknown as ChatMediaApi);
    });
    await waitFor(() => expect(btn.textContent).toBe('✓ saved'));
    expect(media.importFile).toHaveBeenCalledWith(
      'https://filepost.dev/f/a',
      'a.flac',
      'audio/flac',
    );
    expect(toast).toHaveBeenCalledWith(expect.stringContaining('auto-import'), 'success');
    delete (globalThis as { showToast?: unknown }).showToast;
  });

  it('a click outside a card is not a card action', () => {
    const host = document.createElement('button');
    expect(handleCardClick(host, vi.fn())).toBe(false);
  });
});
