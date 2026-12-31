// The requests page in another language: the tabs and statuses in Russian,
// who asked and how long ago, the empty-state lines, and the page itself
// rendered through the router in Russian.

import { createMemoryHistory } from '@tanstack/react-router';
import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import {
  REQUEST_TABS,
  buildRequestItems,
  emptyText,
  relativeTime,
  statusText,
  tabLabel,
  whoAsked,
} from '../-requests.helpers';

// a page has the language it was opened in
await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/requests.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.requests;
});

const NOW = Date.UTC(2026, 10, 20, 12);
const ago = (ms: number) => new Date(NOW - ms).toISOString();

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

const listPayload = {
  success: true,
  asks_first: false,
  counts: { pending: 1, approved: 1 },
  pending: [
    {
      key: 'album:blue',
      profile_id: 3,
      requester_name: 'Kim',
      kind: 'album',
      title: 'Blue',
      artist: 'Joni Mitchell',
      album: 'Blue',
      image_url: null,
      track_ids: ['1', '2'],
      tracks: [
        { id: '1', title: 'All I Want' },
        { id: '2', title: 'My Old Man' },
      ],
      track_count: 2,
      created_at: '2026-09-24 10:00:00',
      status: 'pending',
    },
  ],
  history: [],
  pendingVideos: [],
  videoHistory: [],
};

describe('the requests page in russian', () => {
  it('names the tabs in russian', () => {
    expect(REQUEST_TABS.map((t) => t.label)).toContain('Ожидает');
    const waiting = REQUEST_TABS.find((t) => t.id === 'waiting')!;
    expect(tabLabel(waiting, 1)).toBe('Ожидает · 1');
    expect(emptyText('waiting', true, false)).toBe(
      'Пока ничего не ожидает. Когда кто-то что-то запросит, это появится здесь.',
    );
  });

  it('says who asked and how long ago', () => {
    const [item] = buildRequestItems(listPayload as never);
    expect(statusText(item)).toBe('Ожидает');
    expect(whoAsked(item, true, NOW, 1)).toContain('Запрос: Kim');
    expect(relativeTime(ago(3 * 3_600_000), NOW)).toBe('3 часа назад');
    expect(relativeTime(ago(5 * 60_000), NOW)).toBe('5 минут назад');
  });
});

describe('a requests page opened in russian', { timeout: 30_000 }, () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge({
      getCurrentProfileContext: vi.fn(() => ({ profileId: 1, isAdmin: true })),
    });
    window.refreshMusicRequestsBadge = vi.fn();
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = input instanceof Request ? input.url : String(input);
        if (url.includes('/api/requests/music')) return json(listPayload);
        if (url.includes('/api/issues/counts'))
          return json({
            success: true,
            counts: { open: 0, in_progress: 0, resolved: 0, dismissed: 0, total: 0 },
          });
        return json({ success: true });
      }),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.SoulSyncWebShellBridge = undefined;
    window.refreshMusicRequestsBadge = undefined;
  });

  it('draws the page in russian', async () => {
    const queryClient = createTestQueryClient();
    const router = createAppRouter({
      history: createMemoryHistory({ initialEntries: ['/requests'] }),
      queryClient,
    });
    render(<AppRouterProvider router={router} queryClient={queryClient} />);
    expect(await screen.findByText('Blue')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Ожидает · 1' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Одобрить' })).toBeInTheDocument();
    expect(screen.getByText(/Запрос: Kim/)).toBeInTheDocument();
    expect(
      screen.getByText('Что просили в вашем доме. Одобрите — и все, кто просил, об этом узнают.'),
    ).toBeInTheDocument();
  });
});
