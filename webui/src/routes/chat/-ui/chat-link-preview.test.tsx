import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { ChatApi, ChatLinkPreview } from '../-chat.api';
import type { ChatMessage } from '../-chat.types';

import {
  clearPreviewCache,
  FRAME_PATIENCE_MS,
  LinkPreviews,
  MAX_PREVIEWS,
  previewFor,
  previewLinks,
} from './chat-link-preview';
import { ChatView } from './chat-page';

// eslint-disable-next-line @typescript-eslint/no-explicit-any -- fakes take any shape
type FakeFn = ReturnType<typeof vi.fn<(...args: any[]) => Promise<any>>>;

const preview: ChatLinkPreview = {
  url: 'https://example.org/post',
  title: '<b>Big</b> news',
  description: 'what happened',
  image: 'https://example.org/p.jpg',
  site_name: 'Example',
  theme_color: 'red;background:url(x)',
};

beforeEach(() => {
  clearPreviewCache();
  localStorage.clear();
  Object.defineProperty(HTMLElement.prototype, 'scrollTo', { configurable: true, value() {} });
});

describe('which links get a card', () => {
  it('https pages only; not images, not what the renderer embeds, not twice, at most two', () => {
    expect(
      previewLinks(
        'see https://example.org/post, https://example.org/post and http://plain.org/x ' +
          'https://i.example.org/cat.png https://youtu.be/abc https://open.spotify.com/track/1 ' +
          'https://filepost.dev/f/a https://a.org/1 https://b.org/2',
      ),
    ).toEqual(['https://example.org/post', 'https://a.org/1']);
    expect(MAX_PREVIEWS).toBe(2);
  });

  it('a link is fetched once however many messages have it', async () => {
    const f = vi.fn(async () => preview);
    await Promise.all([previewFor('https://x.org/a', f), previewFor('https://x.org/a', f)]);
    expect(f).toHaveBeenCalledTimes(1);
  });
});

describe('the card', () => {
  it('shows site, title and blurb as text, never html, and can be dismissed', async () => {
    render(<LinkPreviews text="look https://example.org/post" fetcher={async () => preview} />);
    expect(await screen.findByText('<b>Big</b> news')).toBeTruthy();
    expect(screen.getByText('what happened')).toBeTruthy();
    expect(screen.getByText('Example')).toBeTruthy();
    const card = document.querySelector<HTMLElement>('.chat-unfurl-card')!;
    // a colour that isn't a plain hex never reaches the style
    expect(card.style.getPropertyValue('--unfurl-color')).toBe('var(--accent-light)');
    expect(card.querySelector('img')!.getAttribute('src')).toBe('https://example.org/p.jpg');
    fireEvent.click(screen.getByRole('button', { name: 'Dismiss preview' }));
    expect(document.querySelector('.chat-unfurl-card')).toBeNull();
  });

  it('a non-https page or picture from the preview is left out', async () => {
    render(
      <LinkPreviews
        text="https://example.org/post"
        fetcher={async () => ({ ...preview, image: 'http://evil/x.jpg', theme_color: '#123abc' })}
      />,
    );
    await screen.findByText('what happened');
    const card = document.querySelector<HTMLElement>('.chat-unfurl-card')!;
    expect(card.querySelector('img')).toBeNull();
    expect(card.style.getPropertyValue('--unfurl-color')).toBe('#123abc');
  });

  it('no preview (the server had nothing) draws nothing', async () => {
    const f = vi.fn(async () => null);
    const { container } = render(<LinkPreviews text="https://example.org/post" fetcher={f} />);
    await waitFor(() => expect(f).toHaveBeenCalled());
    expect(container.innerHTML).toBe('');
  });
});

describe('in the room', () => {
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
      metaSearch: vi.fn(async () => ({})),
    };
    return a as unknown as ChatApi;
  }

  it('a message with a link gets its card; a file message and a sending one do not', async () => {
    const fetcher = vi.fn(async (u: string) => ({ ...preview, url: u, title: `title of ${u}` }));
    render(
      <ChatView
        options={{
          api: api([
            {
              username: 'amy',
              timestamp: '2026-12-08T10:00:00',
              message: 'read https://a.org/1',
              rich: true,
            },
            {
              username: 'amy',
              timestamp: '2026-12-08T10:01:00',
              message: 'https://b.org/file.flac',
              rich: true,
              file: { n: 'file.flac', m: 'audio/flac' },
            },
          ]),
          pollMs: 0,
        }}
        previewFetcher={fetcher}
      />,
    );
    expect(await screen.findByText('title of https://a.org/1')).toBeTruthy();
    expect(fetcher).toHaveBeenCalledTimes(1);
    const box = screen.getByRole('textbox', { name: /Message #/ });
    await waitFor(() => expect((box as HTMLTextAreaElement).disabled).toBe(false));
    fireEvent.change(box, { target: { value: 'mine https://c.org/3' } });
    fireEvent.keyDown(box, { key: 'Enter' });
    await screen.findByText('sending…');
    expect(fetcher).not.toHaveBeenCalledWith('https://c.org/3');
  });
});

describe('the inline preview', () => {
  const page = { ...preview, theme_color: undefined };
  const show = async (p: ChatLinkPreview = page) => {
    render(<LinkPreviews text={`look ${p.url}`} fetcher={async () => p} />);
    await screen.findByText('Example');
  };

  it('opens the page in a sandboxed frame that sends no referrer', async () => {
    await show();
    fireEvent.click(screen.getByRole('button', { name: '👁 Preview' }));
    const frame = screen.getByTitle('Preview of example.org') as HTMLIFrameElement;
    expect(frame.getAttribute('src')).toBe('https://example.org/post');
    expect(frame.getAttribute('sandbox')).toBe(
      'allow-scripts allow-same-origin allow-forms allow-popups',
    );
    expect(frame.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(screen.getByText('Loading preview…')).toBeTruthy();
    fireEvent.load(frame);
    expect(screen.queryByText('Loading preview…')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '✕ Close' }));
    expect(screen.queryByTitle('Preview of example.org')).toBeNull();
  });

  it('a page that never loads gets the new-tab offer', async () => {
    await show();
    vi.useFakeTimers();
    try {
      fireEvent.click(screen.getByRole('button', { name: '👁 Preview' }));
      act(() => {
        vi.advanceTimersByTime(FRAME_PATIENCE_MS + 10);
      });
      expect(screen.getByRole('link', { name: 'Open in New Tab ↗' }).getAttribute('href')).toBe(
        'https://example.org/post',
      );
    } finally {
      vi.useRealTimers();
    }
  });

  it('a site the server says refuses framing gets no Preview button', async () => {
    await show({ ...page, frameable: false });
    expect(screen.queryByRole('button', { name: '👁 Preview' })).toBeNull();
  });

  it('expands onto the page body, and Escape closes it', async () => {
    await show();
    fireEvent.click(screen.getByRole('button', { name: '👁 Preview' }));
    fireEvent.click(screen.getByRole('button', { name: 'Expand preview' }));
    const modal = screen.getByRole('dialog', { name: 'Web preview' });
    expect(modal.closest('.chat-web-modal-overlay')?.parentElement).toBe(document.body);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByRole('dialog', { name: 'Web preview' })).toBeNull();
  });
});
