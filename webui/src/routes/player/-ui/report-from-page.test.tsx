/**
 * Report an issue from a title page, without playing it: the movie, show,
 * season and episode pages' ⋯ open the same sheet playback opens, and the
 * report goes to the same list (player/issues) with the title and, for a
 * title with more than one file, the copy it's about.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { VideoFile } from '../-player.types';

const posts: { path: string; json: Record<string, unknown> }[] = [];

vi.mock('@/app/api-client', () => ({
  refusalText: async (_e: unknown, fallback: string) => fallback,
  readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
  apiClient: {
    get: () => ({ json: async () => ({}) }),
    post: (path: string, opts?: { json?: Record<string, unknown> }) => {
      posts.push({ path, json: opts?.json ?? {} });
      return { ok: true, status: 201, json: async () => ({ success: true, issue: { id: 1 } }) };
    },
  },
}));
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));

const FILES: VideoFile[] = [
  { id: 4, resolution: '1080', video_codec: 'h264', size_bytes: 8e9 } as VideoFile,
  { id: 9, resolution: '2160', dynamic_range: 'HDR10', video_codec: 'hevc' } as VideoFile,
];

const playerPosts = () => posts.filter((p) => p.path === 'player/issues').map((p) => p.json);

afterEach(async () => {
  const { closeContextMenu } = await import('./context-menu');
  act(() => closeContextMenu());
  posts.length = 0;
});

async function openPageMenu(label: string, target: () => Record<string, unknown>) {
  const { ContextMenuHost, MoreButton } = await import('./context-menu');
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <MoreButton
        label={label}
        heroClassName="btn"
        target={target as Parameters<typeof MoreButton>[0]['target']}
      />
      <ContextMenuHost />
    </QueryClientProvider>,
  );
  fireEvent.click(screen.getByRole('button', { name: `More for ${label}` }));
  fireEvent.click(
    within(screen.getByRole('menu')).getByRole('menuitem', { name: 'Report an issue' }),
  );
}

describe('the report a page builds', () => {
  it('a movie with two files offers both, the page’s pick first', async () => {
    const { titleReport } = await import('./report-issue');
    const picked = titleReport('movie', 5, 'Heat', FILES, null, '1995');
    // nothing picked: the best copy, the one play uses
    expect(picked.part).toBe(9);
    expect(picked.copies?.map((c) => c.id)).toEqual([9, 4]);
    expect(titleReport('movie', 5, 'Heat', FILES, 4).part).toBe(4);
    // one file: nothing to ask
    const one = titleReport('movie', 5, 'Heat', [FILES[0]]);
    expect(one.part).toBe(4);
    expect(one.copies).toBeUndefined();
  });

  it('a season is named by its show and number', async () => {
    const { seasonReport } = await import('./report-issue');
    expect(seasonReport(3, 'Severance', 2)).toEqual({
      entityType: 'season',
      entityId: '3:2',
      title: 'Severance · Season 2',
    });
    expect(seasonReport(3, 'Severance', 0).title).toBe('Severance · Specials');
  });
});

describe('Report an issue from a page’s ⋯', () => {
  it('a movie: the sheet carries the title and the copy picked in it', async () => {
    const { titleReport } = await import('./report-issue');
    await openPageMenu('Heat', () => ({
      kind: 'movie',
      page: true,
      id: '5',
      title: 'Heat',
      report: titleReport('movie', 5, 'Heat', FILES, null, '1995'),
    }));
    const sheet = await screen.findByRole('dialog', { name: 'Report an issue with Heat' });
    const copies = within(sheet).getByRole('group', { name: 'Which copy' });
    const buttons = within(copies).getAllByRole('button');
    expect(buttons.map((b) => b.getAttribute('aria-pressed'))).toEqual(['true', 'false']);
    fireEvent.click(buttons[1]);
    fireEvent.click(within(sheet).getByRole('button', { name: 'Submit issue' }));
    await waitFor(() => expect(playerPosts()).toHaveLength(1));
    expect(playerPosts()[0]).toMatchObject({
      item_type: 'movie',
      item_id: '5',
      title: 'Heat',
      subtitle: '1995',
      part: '4',
    });
  });

  it('an episode with one file sends that file and asks nothing', async () => {
    const { titleReport } = await import('./report-issue');
    await openPageMenu('Pilot', () => ({
      kind: 'episode',
      page: true,
      id: '70',
      title: 'Severance · Pilot',
      report: titleReport('episode', 70, 'Severance · Pilot', [FILES[0]]),
    }));
    const sheet = await screen.findByRole('dialog', {
      name: 'Report an issue with Severance · Pilot',
    });
    expect(within(sheet).queryByRole('group', { name: 'Which copy' })).toBeNull();
    fireEvent.click(within(sheet).getByRole('button', { name: 'Submit issue' }));
    await waitFor(() => expect(playerPosts()).toHaveLength(1));
    expect(playerPosts()[0]).toMatchObject({ item_type: 'episode', item_id: '70', part: '4' });
  });

  it('a show lands in the same list as playback’s reports', async () => {
    await openPageMenu('Severance', () => ({
      kind: 'show',
      page: true,
      id: '3',
      title: 'Severance',
      report: { entityType: 'show', entityId: 3, title: 'Severance' },
    }));
    const sheet = await screen.findByRole('dialog', { name: 'Report an issue with Severance' });
    fireEvent.click(within(sheet).getByRole('button', { name: 'Submit issue' }));
    await waitFor(() => expect(playerPosts()).toHaveLength(1));
    expect(playerPosts()[0]).toMatchObject({ item_type: 'show', item_id: '3', title: 'Severance' });
  });

  it('a season, from the season’s own ⋯', async () => {
    const { seasonReport } = await import('./report-issue');
    await openPageMenu('Season 2', () => ({
      kind: 'season',
      page: true,
      id: '31',
      title: 'Severance · Season 2',
      report: seasonReport(3, 'Severance', 2),
    }));
    const sheet = await screen.findByRole('dialog', {
      name: 'Report an issue with Severance · Season 2',
    });
    expect(within(sheet).getByRole('button', { name: 'Missing episodes or seasons' })).toBeTruthy();
    fireEvent.click(within(sheet).getByRole('button', { name: 'Submit issue' }));
    await waitFor(() => expect(playerPosts()).toHaveLength(1));
    expect(playerPosts()[0]).toMatchObject({
      item_type: 'season',
      item_id: '3:2',
      title: 'Severance · Season 2',
    });
  });
});

describe('every title page puts it in its ⋯', () => {
  it('movie, show, season, episode row and episode page', async () => {
    const movie = (await import('../movies/$movieId.tsx?raw')).default;
    const show = (await import('../tv/$showId.tsx?raw')).default;
    const episode = (await import('../tv/$showId_.episode.$episodeId.tsx?raw')).default;
    // the copy the page picked goes with it
    expect(movie).toMatch(
      /report:\s*titleReport\(\s*'movie',[^)]*files\.data\?\.files,\s*version,/,
    );
    expect(episode).toMatch(
      /report:\s*titleReport\(\s*'episode',[^)]*epFiles,\s*activeFile\?\.id,/,
    );
    expect(show).toMatch(/report:\s*titleReport\('episode', episode\.id, epIssueTitle, files\)/);
    expect(show).toMatch(/report:\s*\{\s*entityType:\s*'show'/);
    expect(show).toMatch(/kind:\s*'season',[\s\S]{0,400}report:\s*seasonReport\(id, show\.title/);
  });
});

describe('the thank you', () => {
  async function sent() {
    const { ReportIssueDialog } = await import('./report-issue');
    const onClose = vi.fn();
    const view = render(
      <ReportIssueDialog entityType="movie" entityId={5} title="Heat" onClose={onClose} />,
    );
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fireEvent.click(screen.getByRole('button', { name: /submit|send/i }));
    await waitFor(() => expect(playerPosts()).toHaveLength(1));
    await act(async () => {});
    return { onClose, view };
  }
  afterEach(() => vi.useRealTimers());

  it('closes itself after a moment', async () => {
    const { onClose } = await sent();
    act(() => void vi.advanceTimersByTime(1200));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('closed by hand, it closes nothing later', async () => {
    const { onClose, view } = await sent();
    view.unmount();
    act(() => void vi.advanceTimersByTime(1200));
    expect(onClose).not.toHaveBeenCalled();
  });
});
