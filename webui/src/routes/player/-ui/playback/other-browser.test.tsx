/** another browser of yours, seen and driven from this one, and "play on" a paired screen */

import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import type { PlayerState } from '../../-engine/engine';
import type { OtherBrowser, OtherQueue } from '../../-lib/other-browsers';

const h = vi.hoisted(() => ({
  list: [] as unknown[],
  one: null as unknown,
  posts: [] as [string, unknown][],
  refuse: '',
  said: [] as string[],
  room: false,
  gets: [] as string[],
}));
const play = vi.hoisted(() => vi.fn());
const pause = vi.hoisted(() => vi.fn());

vi.mock('@/app/api-client', () => ({
  readJson: async (p: Promise<unknown>) => p,
  apiClient: {
    get: (url: string) => {
      h.gets.push(url);
      const body =
        url === 'player/remote/targets'
          ? { success: true, targets: [{ device_id: '4', name: 'Living room', online: true }] }
          : url === 'player/remote/browsers'
            ? { browsers: h.list }
            : { browser: h.one };
      const answer =
        url.startsWith('player/remote/browsers/') && !h.one
          ? Promise.reject(new Error('gone'))
          : Promise.resolve(body);
      return Object.assign(answer, { json: () => answer });
    },
    post: async (url: string, o: { json: unknown }) => {
      h.posts.push([url, o.json]);
      if (h.refuse) throw new Error(h.refuse);
      return {};
    },
  },
}));
vi.mock('../../-engine/browser', () => ({ screenId: () => 'me' }));
vi.mock('../../-engine/queue-sync', () => ({ deviceKey: () => 'pc' }));
vi.mock('./use-player', () => ({
  playItems: play,
  usePlayer: () => ({ room: h.room }),
  getEngine: () => ({ pause }),
}));
vi.mock('../notice', () => ({ notify: (t: string) => void h.said.push(t) }));

import { ElsewhereBar, openOtherBrowser, OtherBrowserHost, useElsewhere } from './other-browser';
import { PlayOnMenu } from './play-on-menu';

const browser = (more: Partial<OtherBrowser> = {}, now: Partial<OtherBrowser['now']> = {}) => ({
  session: 'home',
  name: 'Chrome on Windows',
  same_browser: false,
  volume: 80,
  muted: false,
  seen: 0,
  ...more,
  now: {
    item_type: 'track' as const,
    item_id: '2',
    title: 'Parabola',
    subtitle: 'Tool',
    artwork: null,
    href: null,
    position: 60,
    duration: 360,
    playing: true,
    live: false,
    ...now,
  },
});
const queue: OtherQueue = {
  items: ['1', '2', '3'].map((id) => ({
    item_type: 'track',
    item_id: id,
    duration: 100,
    missing: id === '3',
    meta: { title: `Song ${id}`, subtitle: 'Tool' },
  })),
  index: 41,
  first: 40,
  total: 90,
  fixed: false,
};

function Page() {
  const elsewhere = useElsewhere();
  return (
    <>
      {elsewhere ? <ElsewhereBar {...elsewhere} /> : null}
      <OtherBrowserHost />
    </>
  );
}
function show(ui: React.ReactNode = <Page />) {
  render(<QueryClientProvider client={createTestQueryClient()}>{ui}</QueryClientProvider>);
}
const told = () => h.posts.map(([, body]) => body);

beforeEach(() => {
  Object.assign(h, { list: [browser()], one: null, refuse: '', room: false });
  h.posts.length = h.said.length = h.gets.length = 0;
  play.mockReset();
  pause.mockReset();
  // the look seven seconds after an order: on a busy machine one from an
  // earlier test went off in the middle of a later one
  const wait = window.setTimeout.bind(window);
  vi.spyOn(window, 'setTimeout').mockImplementation(((fn: () => void, ms?: number) =>
    ms === 7_000 ? 0 : wait(fn, ms)) as typeof window.setTimeout);
});
afterEach(() => {
  act(() => openOtherBrowser(null));
  vi.restoreAllMocks();
});

describe('the bar', () => {
  it('shows what plays there, and drives it', async () => {
    show();
    const bar = await screen.findByRole('region', { name: 'Playing on Chrome on Windows' });
    expect(within(bar).getByText('Parabola')).toBeInTheDocument();
    fireEvent.click(within(bar).getByRole('button', { name: 'Next' }));
    fireEvent.click(within(bar).getByRole('button', { name: 'Pause' }));
    await waitFor(() =>
      expect(h.posts).toEqual([
        ['player/remote/browsers/home/command', { action: 'next' }],
        ['player/remote/browsers/home/command', { action: 'pause' }],
      ]),
    );
    // at once, before that browser says so; and it stays, to play on
    expect(await within(bar).findByRole('button', { name: 'Play' })).toBeInTheDocument();
  });

  it("isn't there for one that was paused all along", async () => {
    h.list = [browser({}, { playing: false })];
    show();
    await waitFor(() => expect(h.gets).toHaveLength(1));
    await act(async () => {});
    expect(screen.queryByRole('region')).toBeNull();
  });

  it('follows when the server says something changed', async () => {
    show();
    await screen.findByText('Parabola');
    h.list = [browser({}, { title: 'Lateralus' })];
    act(() => {
      window.dispatchEvent(
        new CustomEvent('ss:player-remote', { detail: { session: 'home', what: 'changed' } }),
      );
    });
    expect(await screen.findByText('Lateralus')).toBeInTheDocument();
  });

  it("says the server's words when it can't, and shows it as it is", async () => {
    show();
    const bar = await screen.findByRole('region');
    h.refuse = "That browser isn't playing any more.";
    fireEvent.click(within(bar).getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(h.said).toEqual(["That browser isn't playing any more."]));
    expect(await within(bar).findByRole('button', { name: 'Pause' })).toBeInTheDocument();
  });
});

describe('its sheet', () => {
  const open = async () => {
    show();
    act(() => openOtherBrowser('home'));
    return screen.findByRole('dialog', { name: 'Chrome on Windows' });
  };

  it('has its queue, its volume, and jumps where you say', async () => {
    h.one = { ...browser({ same_browser: true }), queue };
    const sheet = await open();
    expect(within(sheet).getByText('Another tab of this browser')).toBeInTheDocument();
    expect(within(sheet).getByText('Next up · 48')).toBeInTheDocument();
    fireEvent.click(within(sheet).getByRole('button', { name: /Song 3/ }));
    const volume = within(sheet).getByLabelText('Volume on Chrome on Windows');
    fireEvent.change(volume, { target: { value: '55' } });
    fireEvent.change(volume, { target: { value: '30' } });
    // one order for a drag, once it's let go
    fireEvent.pointerUp(volume);
    await waitFor(() =>
      expect(told()).toEqual([
        { action: 'jump', args: { index: 42, item_id: '3' } },
        { action: 'volume', args: { percent: 30 } },
      ]),
    );
  });

  it('moves here: it stops there, and plays here from the same moment', async () => {
    h.one = { ...browser({}, { playing: false, position: 61.5 }), queue };
    const sheet = await open();
    fireEvent.click(within(sheet).getByRole('button', { name: 'Move it here' }));
    await waitFor(() => expect(told()).toEqual([{ action: 'stop' }]));
    const [items, index, options] = play.mock.calls[0];
    expect(items.map((x: { id: string }) => x.id)).toEqual(['1', '2', '3']);
    expect(items[2]).toMatchObject({ title: 'Song 3', missing: true });
    expect([index, options]).toEqual([1, { startAt: 61.5 }]);
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it("can't take over a channel or a party", async () => {
    h.one = { ...browser(), queue: { ...queue, fixed: true } };
    const sheet = await open();
    expect(within(sheet).getByText('Next up · 48')).toBeInTheDocument();
    expect(within(sheet).queryByRole('button', { name: 'Move it here' })).toBeNull();
  });

  it("doesn't play over the party this browser is in", async () => {
    h.one = { ...browser(), queue };
    h.room = true;
    const sheet = await open();
    expect(within(sheet).getByText('Next up · 48')).toBeInTheDocument();
    expect(within(sheet).queryByRole('button', { name: 'Move it here' })).toBeNull();
  });

  it('says so when it stopped meanwhile', async () => {
    show();
    act(() => openOtherBrowser('home'));
    expect(await screen.findByText("It isn't playing any more.")).toBeInTheDocument();
  });

  it('says so when that browser never answers', async () => {
    h.one = { ...browser({ seen: 40 }), queue };
    const sheet = await open();
    // the look it takes a while after an order, without the wait
    const later = vi.spyOn(window, 'setTimeout');
    fireEvent.click(within(sheet).getByRole('button', { name: 'Pause' }));
    await waitFor(() => expect(later.mock.calls.map(([, ms]) => ms)).toContain(7_000));
    const look = later.mock.calls.find(([, ms]) => ms === 7_000)![0] as () => void;
    later.mockRestore();
    act(look);
    await waitFor(() => expect(h.said).toEqual(["Chrome on Windows didn't answer"]));
    // one that did since says nothing
    h.said.length = 0;
    h.one = { ...browser({ seen: -1 }), queue };
    const asked = h.gets.length;
    await act(async () => look());
    await waitFor(() => expect(h.gets.length).toBeGreaterThan(asked));
    expect(h.said).toEqual([]);
  });
});

describe('the devices menu', () => {
  const state = {
    item: { type: 'track', id: '9', title: 'Schism', subtitle: 'Tool', parentId: '2' },
    position: 61.4,
  } as unknown as PlayerState;

  it('plays it on a paired screen from this moment, and pauses here', async () => {
    show(<PlayOnMenu state={state} />);
    fireEvent.click(screen.getByRole('button', { name: 'Devices' }));
    fireEvent.click(await screen.findByRole('menuitemradio', { name: /Living room/ }));
    await waitFor(() => expect(pause).toHaveBeenCalledTimes(1));
    expect(h.posts).toEqual([
      [
        'player/remote/4/command',
        {
          action: 'play_item',
          args: {
            item_type: 'track',
            item_id: '9',
            title: 'Schism',
            subtitle: 'Tool',
            artwork: undefined,
            parent_id: '2',
            position_ms: 61400,
          },
        },
      ],
    ]);
  });

  it('says why a screen refused, and plays on here', async () => {
    h.refuse = "That screen isn't available.";
    show(<PlayOnMenu state={state} />);
    fireEvent.click(screen.getByRole('button', { name: 'Devices' }));
    fireEvent.click(await screen.findByRole('menuitemradio', { name: /Living room/ }));
    await waitFor(() => expect(h.said).toEqual(["That screen isn't available."]));
    expect(pause).not.toHaveBeenCalled();
  });

  it('opens another browser of yours', async () => {
    h.one = { ...browser(), queue };
    show(
      <>
        <PlayOnMenu state={state} />
        <OtherBrowserHost />
      </>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Devices' }));
    fireEvent.click(await screen.findByRole('menuitemradio', { name: /Playing Parabola/ }));
    expect(await screen.findByRole('dialog', { name: 'Chrome on Windows' })).toBeInTheDocument();
  });
});
