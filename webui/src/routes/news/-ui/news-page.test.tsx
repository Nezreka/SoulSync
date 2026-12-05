import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import type { NewsFeed, NewsStory } from '../-news.api';

import { ago, failingLine, reasonLabel } from '../-news.api';
import discoverPageSource from '../../discover/-ui/discover-page.tsx?raw';
import { feedHealth } from './feeds-panel';
import { NewsPage } from './news-page';
import { NewsShelf } from './news-shelf';
import { artistPath } from './story-card';

const HOUR = 3_600_000;

const story = (id: number, over: Partial<NewsStory> = {}): NewsStory => ({
  id,
  title: `Story ${id}`,
  link: `https://site.test/${id}`,
  summary: `Summary ${id}`,
  image: id === 1 ? '/api/image-cache/abc' : null,
  published: new Date(Date.now() - id * HOUR).toISOString(),
  source: { id: 7, name: 'Pitchfork', group: 'major' },
  artists: [],
  saved: false,
  ...over,
});

const FEED: NewsFeed = {
  id: 3,
  url: 'https://www.pitchfork.com/feed',
  name: 'Pitchfork',
  group: 'major',
  group_label: 'Major',
  enabled: true,
  builtin: true,
  state: 'ok',
  fails: 0,
  error: null,
  checked_at: null,
  ok_at: new Date(Date.now() - 2 * HOUR).toISOString(),
  stories: 29,
};

let asked: URL[] = [];
let saves: string[] = [];
let puts: { url: string; body: unknown }[] = [];
let posts: { url: string; body: unknown }[] = [];
let deletes: string[] = [];

function stub(over: Record<string, unknown> = {}, byMode: Record<string, NewsStory[]> = {}) {
  server.use(
    http.get('*/api/discover/news', ({ request }) => {
      const url = new URL(request.url);
      asked.push(url);
      const mode = url.searchParams.get('mode') ?? 'for-you';
      return HttpResponse.json({
        success: true,
        mode,
        group: url.searchParams.get('group') ?? '',
        stories: byMode[mode] ?? [],
        has_more: false,
        groups: [
          { id: 'major', label: 'Major', feeds: 12 },
          { id: 'metal', label: 'Metal', feeds: 7 },
        ],
        failing: [],
        enabled: true,
        refreshing: false,
        last_run: new Date(Date.now() - 20 * 60_000).toISOString(),
        admin: false,
        ...over,
      });
    }),
    http.post('*/api/discover/news/:id/save', ({ params }) => {
      saves.push(String(params.id));
      return HttpResponse.json({ success: true });
    }),
    http.get('*/api/discover/news/feeds', () =>
      HttpResponse.json({
        success: true,
        feeds: [
          FEED,
          {
            ...FEED,
            id: 4,
            name: 'My Zine',
            url: 'https://zine.test/rss',
            builtin: false,
            group: 'custom',
            group_label: 'Added by you',
            stories: 1,
          },
          {
            ...FEED,
            id: 5,
            name: 'Broken',
            url: 'https://broken.test/feed',
            state: 'failing',
            fails: 3,
            error: 'It answered 404',
            group: 'metal',
            group_label: 'Metal',
          },
        ],
        groups: [
          { id: 'major', label: 'Major', feeds: 1, enabled: 1 },
          { id: 'metal', label: 'Metal', feeds: 1, enabled: 1 },
          { id: 'custom', label: 'Added by you', feeds: 1, enabled: 1 },
        ],
        all_groups: [
          { id: 'major', label: 'Major' },
          { id: 'metal', label: 'Metal' },
          { id: 'custom', label: 'Added by you' },
        ],
        enabled: true,
        refreshing: false,
        last_run: null,
      }),
    ),
    http.put('*/api/discover/news/*', async ({ request }) => {
      puts.push({ url: new URL(request.url).pathname, body: await request.json() });
      return HttpResponse.json({ success: true, changed: 1, enabled: false });
    }),
    http.post('*/api/discover/news/feeds', async ({ request }) => {
      posts.push({ url: new URL(request.url).pathname, body: await request.json() });
      return HttpResponse.json({ success: true, feed: { ...FEED, id: 9 } });
    }),
    http.post('*/api/discover/news/refresh', () => {
      posts.push({ url: '/api/discover/news/refresh', body: null });
      return HttpResponse.json({ success: true, started: true });
    }),
    http.delete('*/api/discover/news/feeds/:id', ({ params }) => {
      deletes.push(String(params.id));
      return HttpResponse.json({ success: true });
    }),
  );
}

function mount(ui: React.ReactElement) {
  render(<QueryClientProvider client={createTestQueryClient()}>{ui}</QueryClientProvider>);
}

beforeEach(() => {
  asked = [];
  saves = [];
  puts = [];
  posts = [];
  deletes = [];
  window.showToast = vi.fn();
  window.showConfirmDialog = vi.fn(async () => true);
});

afterEach(() => cleanup());

describe('the helpers', () => {
  it('says how long ago, plainly', () => {
    const now = Date.parse('2026-12-02T12:00:00Z');
    expect(ago('2026-12-02T11:59:30Z', now)).toBe('just now');
    expect(ago('2026-12-02T11:30:00Z', now)).toBe('30 min ago');
    expect(ago('2026-12-02T07:00:00Z', now)).toBe('5 h ago');
    expect(ago('2026-12-01T10:00:00Z', now)).toBe('yesterday');
    expect(ago('2026-11-28T12:00:00Z', now)).toBe('4 days ago');
    expect(ago(null, now)).toBe('');
  });

  it('names failing feeds and says what is shown', () => {
    expect(failingLine([])).toBe('');
    expect(failingLine(['NME'])).toBe("NME didn't answer last time. Showing cached stories.");
    expect(failingLine(['NME', 'SPIN'])).toBe(
      "NME and SPIN didn't answer last time. Showing cached stories.",
    );
    expect(failingLine(['a', 'b', 'c', 'd'])).toBe(
      "4 feeds didn't answer last time. Showing cached stories.",
    );
  });

  it('uses the Watchlist word, and links an artist where we know where it lives', () => {
    expect(reasonLabel('watchlist')).toBe('On your Watchlist');
    expect(artistPath({ name: 'Tool', reason: 'library', artist_id: 12 })).toContain('artist=12');
    expect(artistPath({ name: 'Tool', reason: 'watchlist', spotify_artist_id: 'sp1' })).toContain(
      'discover=spotify%3Asp1',
    );
    expect(artistPath({ name: 'Tool', reason: 'played' })).toBe('');
  });

  it("tells a feed's health in words", () => {
    expect(feedHealth(FEED)).toBe('29 stories · answered 2 h ago');
    expect(feedHealth({ ...FEED, state: 'failing', fails: 3, error: 'It answered 404' })).toBe(
      "Didn't answer 3 times: It answered 404",
    );
    expect(feedHealth({ ...FEED, state: 'off', enabled: false })).toBe('Off');
    expect(feedHealth({ ...FEED, state: 'waiting', ok_at: null })).toBe('Not checked yet');
  });
});

describe('the news page', () => {
  it('leads with a story that has a picture, links out, and shows your artists', async () => {
    stub(
      {},
      {
        'for-you': [
          story(2, { artists: [{ name: 'Tool', reason: 'watchlist', artist_id: 5 }] }),
          story(1, { artists: [{ name: 'Low', reason: 'library', artist_id: 6 }] }),
        ],
      },
    );
    mount(<NewsPage />);
    const cards = await screen.findAllByTestId('news-story');
    // the one with a picture leads, even though it's older
    expect(within(cards[0]).getByRole('link', { name: 'Story 1' }).getAttribute('href')).toBe(
      'https://site.test/1',
    );
    expect(within(cards[0]).getByRole('link', { name: 'Story 1' }).getAttribute('target')).toBe(
      '_blank',
    );
    const tool = within(cards[1]).getByRole('link', { name: 'Tool' });
    expect(tool.getAttribute('title')).toBe('On your Watchlist');
    expect(tool.getAttribute('href')).toContain('artist=5');
    // no admin, no feeds button
    expect(screen.queryByRole('button', { name: 'Feeds' })).toBeNull();
    expect(asked[0]?.searchParams.get('mode')).toBe('for-you');
  });

  it('switches to top stories and narrows to a group', async () => {
    stub({}, { top: [story(3)] });
    mount(<NewsPage />);
    await screen.findByText('Nothing about your artists in the last 30 days.');
    fireEvent.click(screen.getByRole('button', { name: 'See top stories' }));
    await screen.findByRole('link', { name: 'Story 3' });
    fireEvent.click(screen.getByRole('button', { name: 'Metal' }));
    await waitFor(() => expect(asked.at(-1)?.searchParams.get('group')).toBe('metal'));
    expect(asked.at(-1)?.searchParams.get('mode')).toBe('top');
  });

  it('says which feeds are showing cached stories', async () => {
    stub({ failing: ['NME', 'SPIN'] }, { 'for-you': [story(2)] });
    mount(<NewsPage />);
    expect(
      await screen.findByText("NME and SPIN didn't answer last time. Showing cached stories."),
    ).toBeTruthy();
  });

  it('saves a story to the inbox', async () => {
    stub({}, { 'for-you': [story(2)] });
    mount(<NewsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Save Story 2 to your inbox' }));
    await waitFor(() => expect(saves).toEqual(['2']));
    expect(window.showToast).toHaveBeenCalledWith('Saved to your inbox', 'success');
  });

  it('a saved story says so and cannot be saved twice', async () => {
    stub({}, { 'for-you': [story(2, { saved: true })] });
    mount(<NewsPage />);
    const button = await screen.findByRole('button', { name: 'Saved: Story 2' });
    expect(button.getAttribute('aria-pressed')).toBe('true');
    expect((button as HTMLButtonElement).disabled).toBe(true);
  });

  it('news off: a member is told, an admin can turn it on', async () => {
    stub({ enabled: false });
    mount(<NewsPage />);
    expect(await screen.findByText('Music news is off.')).toBeTruthy();
    expect(screen.getByText('An admin can turn it on.')).toBeTruthy();
    cleanup();
    stub({ enabled: false, admin: true });
    mount(<NewsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Turn it on' }));
    await waitFor(() =>
      expect(puts).toContainEqual({ url: '/api/discover/news/settings', body: { enabled: true } }),
    );
  });
});

describe('the feeds panel', () => {
  async function openPanel() {
    stub({ admin: true }, { 'for-you': [story(2)] });
    mount(<NewsPage />);
    fireEvent.click(await screen.findByRole('button', { name: 'Feeds' }));
    return screen.findByRole('dialog');
  }

  it('shows each feed with its health, by group', async () => {
    const dialog = await openPanel();
    expect(await within(dialog).findByText("Didn't answer 3 times: It answered 404")).toBeTruthy();
    expect(within(dialog).getByText('29 stories · answered 2 h ago')).toBeTruthy();
    expect(within(dialog).getByRole('region', { name: 'Metal' })).toBeTruthy();
  });

  it('turns a feed and a group off, and checks now', async () => {
    const dialog = await openPanel();
    fireEvent.click(await within(dialog).findByRole('switch', { name: 'Broken' }));
    await waitFor(() =>
      expect(puts).toContainEqual({ url: '/api/discover/news/feeds/5', body: { enabled: false } }),
    );
    fireEvent.click(within(dialog).getByRole('switch', { name: 'All Metal feeds' }));
    await waitFor(() =>
      expect(puts).toContainEqual({
        url: '/api/discover/news/groups/metal',
        body: { enabled: false },
      }),
    );
    fireEvent.click(within(dialog).getByRole('button', { name: 'Check now' }));
    await waitFor(() => expect(posts.map((p) => p.url)).toContain('/api/discover/news/refresh'));
  });

  it('a built-in feed has no Remove, an added one asks first', async () => {
    const dialog = await openPanel();
    const removes = await within(dialog).findAllByRole('button', { name: 'Remove' });
    expect(removes).toHaveLength(1);
    fireEvent.click(removes[0]);
    await waitFor(() => expect(deletes).toEqual(['4']));
    expect(window.showConfirmDialog).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Remove My Zine?', destructive: true }),
    );
  });

  it('adds a feed', async () => {
    const dialog = await openPanel();
    fireEvent.change(await within(dialog).findByLabelText('Feed address'), {
      target: { value: 'https://new.test/rss' },
    });
    fireEvent.change(within(dialog).getByLabelText('Group'), { target: { value: 'metal' } });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Add feed' }));
    await waitFor(() =>
      expect(posts).toContainEqual({
        url: '/api/discover/news/feeds',
        body: { url: 'https://new.test/rss', name: '', group: 'metal' },
      }),
    );
  });
});

describe('the Discover shelf', () => {
  it('shows your stories and the way to all news', async () => {
    stub({}, { 'for-you': [story(1), story(2)] });
    mount(<NewsShelf />);
    expect(await screen.findAllByTestId('news-story')).toHaveLength(2);
    expect(screen.getByRole('link', { name: 'All news' }).getAttribute('href')).toBe('/news');
    expect(asked[0]?.searchParams.get('limit')).toBe('4');
  });

  it('falls back to top stories, and says so', async () => {
    stub({}, { 'for-you': [], top: [story(3)] });
    mount(<NewsShelf />);
    expect(await screen.findByRole('link', { name: 'Story 3' })).toBeTruthy();
    expect(
      screen.getByText('Nothing about your artists yet, so here are the top stories'),
    ).toBeTruthy();
  });
});

describe('the wiring', () => {
  it('Discover renders the shelf for its layout id', () => {
    // the layout knows music-news; this is the page actually drawing it
    expect(discoverPageSource).toMatch(/case 'music-news':\s*return <NewsShelf \/>;/);
    expect(discoverPageSource).toMatch(/if \(id === 'music-news'\) return true;/);
  });
});
