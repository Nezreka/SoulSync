import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import { LeftOutList } from '../../routes/discover/-ui/left-out-list';
import {
  findLeftOut,
  leftOutToast,
  useLeftOut,
  type LeftOutItem,
  type LeftOutThing,
} from './left-out';

const items: LeftOutItem[] = [
  { id: 1, kind: 'artist', key: 'low', name: 'Low', artist: null },
  { id: 2, kind: 'track', key: 'low|lullaby', name: 'Lullaby', artist: 'Low' },
  { id: 3, kind: 'playlist', key: '12', name: 'Sleep', artist: null },
  { id: 4, kind: 'mix', key: 'mood-sleep', name: 'Sleep Mix', artist: null },
];

let stored: LeftOutItem[];
let asked: unknown[];

beforeEach(() => {
  stored = [];
  asked = [];
  window.showToast = vi.fn();
  server.use(
    http.get('*/api/discover/left-out', () => HttpResponse.json({ success: true, items: stored })),
    http.post('*/api/discover/left-out', async ({ request }) => {
      const body = (await request.json()) as { kind: LeftOutItem['kind']; name: string };
      asked.push(body);
      stored = [{ id: 9, key: 'low', artist: null, ...body }];
      return HttpResponse.json({ success: true, id: 9, plays: 34 });
    }),
    http.delete('*/api/discover/left-out/:id', ({ params }) => {
      asked.push(params.id);
      stored = [];
      return HttpResponse.json({ success: true });
    }),
  );
});

function Item({ what }: { what: LeftOutThing | null }) {
  const taste = useLeftOut(what);
  return taste.offered ? (
    <button type="button" disabled={taste.busy} onClick={() => void taste.toggle()}>
      {taste.label}
    </button>
  ) : (
    <span>not offered</span>
  );
}

function show(node: React.ReactNode, client = true) {
  const queries = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(client ? <QueryClientProvider client={queries}>{node}</QueryClientProvider> : node);
}

describe('finding what is left out', () => {
  it('goes by name, whatever the capitals', () => {
    expect(findLeftOut(items, { kind: 'artist', name: 'LOW ' })?.id).toBe(1);
    expect(findLeftOut(items, { kind: 'track', name: 'lullaby', artist: 'low' })?.id).toBe(2);
    expect(findLeftOut(items, { kind: 'track', name: 'Lullaby', artist: 'Other' })).toBeUndefined();
    expect(findLeftOut(items, { kind: 'artist', name: 'Lullaby' })).toBeUndefined();
  });

  it('goes by id for a playlist and a mix, however the mix key is written', () => {
    expect(findLeftOut(items, { kind: 'playlist', name: 'Renamed', key: 12 })?.id).toBe(3);
    expect(findLeftOut(items, { kind: 'playlist', name: 'Sleep', key: 13 })).toBeUndefined();
    expect(findLeftOut(items, { kind: 'mix', name: 'x', key: 'mood_sleep' })?.id).toBe(4);
  });

  it('says what stays', () => {
    const low: LeftOutThing = { kind: 'artist', name: 'Low' };
    expect(leftOutToast(low, 0)).toBe("Low won't shape your recommendations");
    expect(leftOutToast(low, 1)).toBe(
      "Low won't shape your recommendations. Its 1 play stays in your history",
    );
  });
});

describe('the menu item', () => {
  it('keeps it out, then offers to use it again', async () => {
    show(<Item what={{ kind: 'artist', name: 'Low' }} />);
    const item = await screen.findByRole('button', { name: 'Keep out of my recommendations' });
    await waitFor(() => expect(item).toBeEnabled());
    fireEvent.click(item);
    const back = await screen.findByRole('button', { name: 'Use in my recommendations again' });
    expect(asked).toEqual([{ kind: 'artist', name: 'Low' }]);
    expect(window.showToast).toHaveBeenCalledWith(
      "Low won't shape your recommendations. Its 34 plays stay in your history",
      'success',
    );
    await waitFor(() => expect(back).toBeEnabled());
    fireEvent.click(back);
    await screen.findByRole('button', { name: 'Keep out of my recommendations' });
    expect(asked[1]).toBe('9');
  });

  it("isn't offered where it can't work", async () => {
    server.use(http.get('*/api/discover/left-out', () => new HttpResponse(null, { status: 403 })));
    show(<Item what={{ kind: 'artist', name: 'Low' }} />);
    expect(await screen.findByText('not offered')).toBeInTheDocument();
  });

  it('is quiet with nothing to ask about, or no query client', () => {
    show(<Item what={null} />);
    show(<Item what={{ kind: 'artist', name: 'Low' }} />, false);
    expect(screen.getAllByText('not offered')).toHaveLength(2);
  });

  it('says when it could not be saved', async () => {
    server.use(http.post('*/api/discover/left-out', () => new HttpResponse(null, { status: 500 })));
    show(<Item what={{ kind: 'artist', name: 'Low' }} />);
    const item = await screen.findByRole('button', { name: 'Keep out of my recommendations' });
    await waitFor(() => expect(item).toBeEnabled());
    fireEvent.click(item);
    await waitFor(() =>
      expect(window.showToast).toHaveBeenCalledWith(
        "Couldn't save that. Try again in a moment.",
        'error',
      ),
    );
    expect(item).toHaveTextContent('Keep out of my recommendations');
  });
});

describe('the list', () => {
  it('names each one and puts it back', async () => {
    stored = items;
    show(<LeftOutList />);
    expect(await screen.findByText('Lullaby by Low')).toBeInTheDocument();
    fireEvent.click(
      screen.getByRole('button', { name: 'Use Sleep Mix in my recommendations again' }),
    );
    expect(await screen.findByText('Everything you play counts')).toBeInTheDocument();
    expect(asked).toEqual(['4']);
  });
});
