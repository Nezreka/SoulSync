import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import type { Channel } from '../-lib/channels';

import { CHANNEL_COL_MAX, CHANNEL_COL_MIN, GuideGrid } from './guide-grid';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});
beforeEach(() => {
  window.localStorage.clear();
  server.use(
    http.get('*/api/player/presence', () => HttpResponse.json({ sessions: [], sharing: false })),
  );
  // jsdom has no ResizeObserver: the grid measures once and that's enough here
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
});

const chan = (i: number, extra: Partial<Channel> = {}): Channel => ({
  id: `c${i}`,
  name: `Channel ${i}`,
  kind: 'live',
  blurb: '',
  pool: [],
  number: i,
  ...extra,
});

function grid(props: Partial<Parameters<typeof GuideGrid>[0]> = {}) {
  const client = createTestQueryClient();
  const all = {
    groups: [{ kind: 'live', label: 'Live TV', channels: [1, 2, 3].map((i) => chan(i)) }],
    schedules: new Map(),
    from: 0,
    to: 3 * 3_600_000,
    now: 60_000,
    pxPerMinute: 4,
    favorites: new Set<string>(),
    onFavorite: () => {},
    onPick: () => {},
    label: 'Guide',
    ...props,
  };
  return render(
    <QueryClientProvider client={client}>
      <GuideGrid {...all} />
    </QueryClientProvider>,
  );
}

describe('the guide grid (#2709-#2713)', () => {
  it('has Channels and Favorites in its corner, the one showing pressed', () => {
    const onRowsView = vi.fn();
    grid({ rowsView: 'channels', onRowsView });
    const channels = screen.getByRole('button', { name: 'Channels' });
    const favorites = screen.getByRole('button', { name: /Favorites/ });
    expect(channels.getAttribute('aria-pressed')).toBe('true');
    expect(favorites.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(favorites);
    expect(onRowsView).toHaveBeenCalledWith('favorites');
  });

  it("shows a station's number as it gives it, in its own column", () => {
    grid({
      groups: [{ kind: 'live', label: 'Live TV', channels: [chan(2, { numberLabel: '2.10' })] }],
    });
    expect(screen.getByText('2.10')).toBeTruthy();
  });

  it('resizes the channel column from the keyboard, remembers it, and resets', () => {
    const { container } = grid({ columnKey: 'ss.guide.chanWidth.7' });
    const edge = screen.getByRole('separator');
    const box = container.querySelector<HTMLElement>('[role="grid"]')!;
    fireEvent.keyDown(edge, { key: 'ArrowRight' });
    const widened = Number(window.localStorage.getItem('ss.guide.chanWidth.7'));
    expect(widened).toBeGreaterThanOrEqual(CHANNEL_COL_MIN);
    expect(box.style.getPropertyValue('--g-chan-want')).toBe(`${widened}px`);
    // never past the limits
    for (let i = 0; i < 60; i++) fireEvent.keyDown(edge, { key: 'ArrowRight', shiftKey: true });
    expect(Number(window.localStorage.getItem('ss.guide.chanWidth.7'))).toBe(CHANNEL_COL_MAX);
    // Home resets, and so does a double-click on the edge
    fireEvent.keyDown(edge, { key: 'Home' });
    expect(window.localStorage.getItem('ss.guide.chanWidth.7')).toBeNull();
    expect(box.style.getPropertyValue('--g-chan-want')).toBe('');
    fireEvent.keyDown(edge, { key: 'ArrowLeft' });
    fireEvent.doubleClick(edge);
    expect(window.localStorage.getItem('ss.guide.chanWidth.7')).toBeNull();
  });

  it('opens at the width this profile left it', () => {
    window.localStorage.setItem('ss.guide.chanWidth.7', '400');
    const { container } = grid({ columnKey: 'ss.guide.chanWidth.7' });
    expect(
      container
        .querySelector<HTMLElement>('[role="grid"]')!
        .style.getPropertyValue('--g-chan-want'),
    ).toBe('400px');
  });

  it("opens a program's details under its own channel, the other rows left alone (#3190)", () => {
    const onPick = vi.fn();
    const program = (key: string, start: number) => ({
      key,
      title: `Show ${key}`,
      seconds: 3600,
      href: '#',
      kind: 'movie' as const,
      start,
      end: start + 3_600_000,
    });
    const schedules = new Map([
      ['c1', [program('a', 0)]],
      ['c2', [program('b', 0), program('c', 3_600_000)]],
    ]) as never;
    grid({
      schedules,
      onPick,
      open: { channel: 'c2', start: 3_600_000 },
      detail: <p>the details</p>,
    });
    const rows = screen.getAllByRole('row').map((row) => row.textContent ?? '');
    const at = rows.findIndex((text) => text === 'the details');
    expect(rows[at - 1]).toContain('Show c');
    expect(rows[at + 1]).toContain('Channel 3');
    const cell = (name: RegExp) => screen.getByRole('gridcell', { name });
    expect(cell(/Show c/).getAttribute('aria-expanded')).toBe('true');
    expect(cell(/Show b/).getAttribute('aria-expanded')).toBe('false');
    expect(cell(/Show a/).getAttribute('aria-expanded')).toBe('false');
    // a click, then a key: the page knows which, so focus goes along for the key only
    fireEvent.click(cell(/Show b/), { detail: 1 });
    fireEvent.click(cell(/Show b/), { detail: 0 });
    expect(onPick.mock.calls.map((call) => call[2])).toEqual([false, true]);
  });

  it('the line of now goes when the hours are scrolled past it, not over the names', () => {
    const { container } = grid({ now: 30 * 60_000 });
    const box = container.querySelector<HTMLElement>('[role="grid"]')!;
    expect(box).not.toHaveAttribute('data-now-behind');
    box.scrollLeft = 400;
    fireEvent.scroll(box);
    expect(box).toHaveAttribute('data-now-behind');
    box.scrollLeft = 0;
    fireEvent.scroll(box);
    expect(box).not.toHaveAttribute('data-now-behind');
  });

  it('keeps the rows it has mounted when a star adds a channel (#2709)', async () => {
    // every batch of rows comes in at once: the sentinel is always in view
    class Seen {
      constructor(private cb: IntersectionObserverCallback) {}
      observe() {
        queueMicrotask(() =>
          this.cb([{ isIntersecting: true } as IntersectionObserverEntry], this as never),
        );
      }
      disconnect() {}
    }
    vi.stubGlobal('IntersectionObserver', Seen);
    const many = Array.from({ length: 60 }, (_, i) => chan(i + 1));
    const { rerender, container } = grid({
      groups: [{ kind: 'live', label: 'Live TV', channels: many }],
      layoutKey: 'favorites',
    });
    await vi.waitFor(() =>
      expect(container.querySelectorAll('[role="row"]').length).toBeGreaterThan(50),
    );
    const before = container.querySelectorAll('[role="row"]').length;
    // the same view, one more starred channel: nothing starts over
    const client = createTestQueryClient();
    rerender(
      <QueryClientProvider client={client}>
        <GuideGrid
          groups={[{ kind: 'live', label: 'Live TV', channels: [...many, chan(61)] }]}
          schedules={new Map()}
          from={0}
          to={3 * 3_600_000}
          now={60_000}
          pxPerMinute={4}
          favorites={new Set(['c61'])}
          onFavorite={() => {}}
          onPick={() => {}}
          label="Guide"
          layoutKey="favorites"
        />
      </QueryClientProvider>,
    );
    // a reset would drop back to the first 24 and the guide would jump to the top
    expect(container.querySelectorAll('[role="row"]').length).toBeGreaterThanOrEqual(before);
  });
});
