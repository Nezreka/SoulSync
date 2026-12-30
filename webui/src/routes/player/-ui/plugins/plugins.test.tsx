import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { MyPlugin, PluginGroup, PluginSection, PluginSongItem } from '../../-lib/plugins';

import { pressedOn } from '../../-lib/plugins';
import { NAV } from '../sections';
import { PluginsSection } from '../settings/plugins';
import { navPlaces } from '../shell';
import { PluginActionHost, pressPlugin } from './action-sheet';
import { PluginButton, PluginRows, Section, songsOf, usePluginHeadings } from './sections';
import { usePluginSongActions } from './song-actions';

const navigate = vi.fn();
vi.mock('@tanstack/react-router', async (load) => ({
  ...(await load<object>()),
  useNavigate: () => navigate,
  Link: ({ to, children }: { to: string; children: React.ReactNode }) => (
    <a href={to}>{children}</a>
  ),
}));
vi.mock('../kit', async (load) => ({
  ...(await load<object>()),
  PlayerLink: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
}));
const notify = vi.fn();
vi.mock('../notice', () => ({
  notify: (...a: unknown[]) => notify(...a),
  notifyError: () => () => undefined,
}));
let may = true;
let place: object | null = null;
vi.mock('@/platform/shell/my-permissions', async (load) => ({
  ...(await load<object>()),
  usePermNotOff: () => may,
}));
vi.mock('@/platform/place', async (load) => ({
  ...(await load<object>()),
  currentPlace: () => place,
}));
const playItems = vi.fn();
const append = vi.fn();
const playNext = vi.fn();
vi.mock('../playback/use-player', async (load) => ({
  ...(await load<object>()),
  playItems: (...a: unknown[]) => playItems(...a),
  getEngine: () => ({ append, playNext }),
}));
const getSong = vi.fn();
vi.mock('../music/get-song', () => ({ getSong: (...a: unknown[]) => getSong(...a) }));
let missingPlays = false;
vi.mock('../../-lib/missing-songs', async (load) => ({
  ...(await load<object>()),
  usePlaysMissing: () => missingPlays,
}));

const OWL: MyPlugin = {
  id: 'owl',
  name: 'Night Owl',
  description: '',
  places: ['home'],
  page: true,
  search: false,
  links: [],
  settings: false,
  actions: [
    { name: 'save', label: 'Save it', on: ['song', 'artist'], confirm: '', form: [] },
    {
      name: 'note',
      label: 'Write a note',
      on: ['album'],
      confirm: 'Sure?',
      form: [{ key: 'text', type: 'text', label: 'Your note' }],
    },
  ],
};
const base = { title: '', subtitle: '', image: '' };
const song = (id: number | null, title: string): PluginSongItem => ({
  ...base,
  kind: 'song',
  id,
  song: { title, artist: 'June Reed', album: 'Night Bus', duration_ms: 1000 },
  album_id: id ? 7 : null,
});
const row = (more: Partial<PluginSection> = {}): PluginSection => ({
  title: 'Tonight',
  subtitle: '',
  text: '',
  style: 'cards',
  items: [],
  buttons: [],
  plugin: 'owl',
  plugin_name: 'Night Owl',
  ...more,
});

let plugins: MyPlugin[];
let rows: { sections: PluginSection[]; later: string[] }[];
let answer: { status: number; body: object };
let groups: PluginGroup[] = [];
let calls: { path: string; method: string; body: unknown }[];

beforeEach(() => {
  plugins = [OWL];
  rows = [{ sections: [row({ items: [song(5, 'Night Shift')] })], later: [] }];
  answer = { status: 200, body: { message: 'Saved', page: '', url: '', playlist: null } };
  calls = [];
  may = true;
  place = null;
  missingPlays = false;
  vi.clearAllMocks();
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = input instanceof Request ? input : new Request(input, init);
      const path = new URL(req.url).pathname.replace(/^.*\/api\//, '');
      const text = await req.clone().text();
      calls.push({ path, method: req.method, body: text ? JSON.parse(text) : null });
      const out =
        path === 'player/plugins'
          ? { status: 200, body: { plugins } }
          : path.endsWith('/rows')
            ? { status: 200, body: rows.length > 1 ? rows.shift()! : rows[0] }
            : path.endsWith('/groups')
              ? { status: 200, body: { groups } }
              : answer;
      return new Response(JSON.stringify(out.body), {
        status: out.status,
        headers: { 'Content-Type': 'application/json' },
      });
    }),
  );
});

const show = (node: React.ReactNode) =>
  render(
    <QueryClientProvider client={new QueryClient()}>
      {node}
      <PluginActionHost />
    </QueryClientProvider>,
  );
const asked = (path: string) => calls.filter((c) => c.path === path);

describe('rows of plugins', () => {
  it('are there with the name of whose they are', async () => {
    show(<PluginRows place="home" />);
    expect(await screen.findByRole('heading', { name: 'Tonight' })).toBeTruthy();
    expect(screen.getByText('Night Owl')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Night Shift' }));
    expect(playItems.mock.calls[0][0].map((x: { id: string }) => x.id)).toEqual(['5']);
  });

  it.each([
    ['no plugin adds any there', () => (plugins = [{ ...OWL, places: ['artist'] }])],
    ['the profile may not use plugins', () => (may = false)],
    ["you're at a friend's", () => (place = {})],
  ])('are not even asked for when %s', async (_why, make) => {
    make();
    show(<PluginRows place="home" />);
    await act(() => new Promise((r) => setTimeout(r, 30)));
    expect(asked('player/plugins/rows')).toHaveLength(0);
  });

  it('are asked for again while one still works on it', async () => {
    rows = [{ sections: [], later: ['owl'] }, rows[0]];
    show(<PluginRows place="home" />);
    await waitFor(() => expect(asked('player/plugins/rows')).toHaveLength(1));
    expect(screen.queryByText('Tonight')).toBeNull();
    expect(await screen.findByRole('heading', { name: 'Tonight' }, { timeout: 4000 })).toBeTruthy();
    await act(() => new Promise((r) => setTimeout(r, 1700)));
    expect(asked('player/plugins/rows')).toHaveLength(2);
  });
});

describe('switching one off for yourself', () => {
  it('asks for nothing of it any more, and it stays there to switch on again', async () => {
    show(
      <>
        <PluginsSection />
        <PluginRows place="home" />
      </>,
    );
    const it = await screen.findByRole('switch', { name: 'Night Owl for you' });
    expect(it.getAttribute('aria-checked')).toBe('true');
    expect(await screen.findByRole('heading', { name: 'Tonight' })).toBeTruthy();
    plugins = [{ ...OWL, places: [], page: false, actions: [], off: true }];
    fireEvent.click(it);
    await waitFor(() => expect(it.getAttribute('aria-checked')).toBe('false'));
    expect(screen.queryByRole('heading', { name: 'Tonight' })).toBeNull();
    expect(asked('player/plugins/owl/settings')).toEqual([
      expect.objectContaining({ method: 'PUT', body: { on: false } }),
    ]);
  });
});

const work = (songs = [song(5, 'Allegro'), song(null, 'Largo')]) => ({
  ...base,
  kind: 'set' as const,
  title: 'Symphony No. 5',
  songs,
});

describe('several songs in one entry', () => {
  it('plays what is here, and says how much that is', () => {
    show(<Section section={row({ style: 'list', items: [work()] })} back="/player" />);
    expect(screen.getByText(/^1 of 2 songs/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Play Symphony No. 5' }));
    expect(playItems.mock.calls[0][0]).toEqual([expect.objectContaining({ id: '5' })]);
    fireEvent.click(screen.getByRole('button', { name: 'Add Symphony No. 5 to the queue' }));
    expect(append.mock.calls[0][0]).toHaveLength(1);
  });

  it('says so when none of it is here', () => {
    show(<Section section={row({ items: [work([song(null, 'Largo')])] })} back="/player" />);
    fireEvent.click(screen.getByRole('button', { name: 'Symphony No. 5' }));
    expect(playItems).not.toHaveBeenCalled();
    expect(notify.mock.calls[0][0]).toContain('in your library');
  });

  it('counts for the play button of a page', () => {
    const all = songsOf([row({ items: [song(1, 'a'), work()] }), row({ items: [song(9, 'b')] })]);
    expect(all.map((x) => x.id)).toEqual([1, 5, null, 9]);
  });
});

describe('a form on the page', () => {
  it('starts with what the plugin gave, and sends what is typed', async () => {
    const form = {
      action: 'find',
      label: 'Find',
      confirm: '',
      about: { tour: 3 },
      form: [
        { key: 'town', type: 'text' as const, label: 'Town', default: 'Graz', required: true },
      ],
    };
    show(
      <Section section={row({ form, facts: [{ label: 'Written', value: '1808' }] })} back="/" />,
    );
    expect(screen.getByText('Written').tagName).toBe('DT');
    const town = screen.getByRole('textbox', { name: 'Town' }) as HTMLInputElement;
    expect(town.value).toBe('Graz');
    fireEvent.change(town, { target: { value: '' } });
    expect(screen.getByRole('button', { name: 'Find' }).hasAttribute('disabled')).toBe(true);
    fireEvent.change(town, { target: { value: 'Linz' } });
    fireEvent.click(screen.getByRole('button', { name: 'Find' }));
    await waitFor(() => expect(asked('player/plugins/owl/action')).toHaveLength(1));
    expect(asked('player/plugins/owl/action')[0].body).toEqual({
      action: 'find',
      on: { about: { tour: 3 } },
      form: { town: 'Linz' },
    });
  });
});

describe('headings in an album', () => {
  const Headings = ({ ids }: { ids: (number | null)[] }) => (
    <>
      {usePluginHeadings(7, ids).map((h, i) => (
        <div key={i}>{h}</div>
      ))}
    </>
  );
  const group = (title: string, songs: number[], page = '') => ({
    title,
    subtitle: '',
    page,
    songs,
    plugin: 'owl',
    plugin_name: 'Night Owl',
  });

  it('stand above the first song of each, and nothing is asked without such a plugin', async () => {
    const { unmount } = show(<Headings ids={[1, 2, null, 3, 4]} />);
    await waitFor(() => expect(asked('player/plugins')).toHaveLength(1));
    expect(asked('player/plugins/groups')).toHaveLength(0);
    unmount();
    plugins = [{ ...OWL, groups: true }];
    groups = [group('Symphony', [1, 2], 'works/5'), group('Quartet', [3])];
    show(<Headings ids={[1, 2, null, 3, 4]} />);
    await screen.findByRole('heading', { name: 'Symphony' });
    expect(screen.getAllByRole('heading').map((h) => h.textContent)).toEqual([
      'Symphony',
      'Quartet',
      'Also on this album',
    ]);
    expect(screen.getByRole('link', { name: 'Symphony' }).getAttribute('href')).toBe(
      '/player/plugins/owl?path=works%2F5',
    );
  });
});

describe('ticked songs', () => {
  it('go to the plugin together', async () => {
    const save = { name: 'save', label: 'Save these', on: ['songs'], confirm: '', form: [] };
    plugins = [{ ...OWL, actions: [save] }];
    const done = vi.fn();
    const Bar = () => (
      <>
        {usePluginSongActions()([5, 6], done).map((a) => (
          <button key={a.label} type="button" onClick={(e) => a.run(e.currentTarget)}>
            {a.label}
          </button>
        ))}
      </>
    );
    show(<Bar />);
    fireEvent.click(await screen.findByRole('button', { name: 'Save these' }));
    await waitFor(() => expect(asked('player/plugins/owl/action')).toHaveLength(1));
    expect(asked('player/plugins/owl/action')[0].body).toMatchObject({
      action: 'save',
      on: { kind: 'songs', ids: [5, 6] },
    });
    expect(done).toHaveBeenCalled();
  });
});

describe('only in some places', () => {
  it('each place and what it hears has a switch', async () => {
    plugins = [{ ...OWL, spots: { home: true, actions: false, playing: true } }];
    show(<PluginsSection />);
    const menus = await screen.findByRole('button', { name: 'Menus' });
    expect(menus.getAttribute('aria-pressed')).toBe('false');
    expect(screen.queryByRole('button', { name: 'Search' })).toBeNull();
    fireEvent.click(menus);
    await waitFor(() => expect(asked('player/plugins/owl/settings')).toHaveLength(1));
    const hears = screen.getByRole('switch', { name: 'Night Owl: Hears what you play' });
    await waitFor(() => expect(hears.hasAttribute('disabled')).toBe(false));
    fireEvent.click(hears);
    await waitFor(() => expect(asked('player/plugins/owl/settings')).toHaveLength(2));
    expect(asked('player/plugins/owl/settings').map((x) => x.body)).toEqual([
      { spots: { actions: true } },
      { spots: { playing: false } },
    ]);
  });

  it('a pinned page is a place of its own after Plugins', () => {
    const at = navPlaces(
      NAV.filter((e) => e.to === '/player/plugins' || e.to === '/player/games'),
      [],
      [OWL],
    );
    expect(at.map((p) => [p.id, p.label])).toEqual([
      ['/player/plugins', 'Plugins'],
      ['plug:owl', 'Night Owl'],
      ['/player/games', 'Games'],
    ]);
  });
});

describe('a section', () => {
  it('a song that is not here is asked for, or plays where missing ones do', () => {
    const items = [song(null, 'Not Here'), song(5, 'Night Shift')];
    const { unmount } = show(<Section section={row({ items })} back="/player" />);
    fireEvent.click(screen.getByRole('button', { name: 'Not Here' }));
    expect(playItems).not.toHaveBeenCalled();
    expect(getSong.mock.calls[0][0]).toMatchObject({ title: 'Not Here', subtitle: 'June Reed' });
    fireEvent.click(screen.getByRole('button', { name: 'Night Shift' }));
    // the missing one isn't in the queue, so this one is the first
    expect(playItems.mock.calls[0][1]).toBe(0);
    unmount();
    missingPlays = true;
    show(<Section section={row({ items })} back="/player" />);
    fireEvent.click(screen.getByRole('button', { name: 'Night Shift' }));
    expect(playItems.mock.calls[1][0]).toHaveLength(2);
    expect(playItems.mock.calls[1][1]).toBe(1);
  });

  it('opens its things where they are', () => {
    show(
      <Section
        section={row({
          style: 'list',
          text: 'Some words',
          items: [
            { ...base, kind: 'album', id: 7, title: 'Night Bus' },
            { ...base, kind: 'page', page: 'shows/5', title: 'More' },
            { ...base, kind: 'url', url: 'https://example.com/x', title: 'Out' },
            { ...base, kind: 'text', title: 'Just words' },
          ],
        })}
        back="/player"
      />,
    );
    const to = (name: string) => screen.getByText(name).closest('a')?.getAttribute('href');
    expect(to('Night Bus')).toBe('/player/music/album/7');
    expect(to('More')).toBe('/player/plugins/owl?path=shows%2F5');
    expect(to('Out')).toBe('https://example.com/x');
    expect(screen.getByText('Out').closest('a')?.rel).toContain('noopener');
    expect(to('Just words')).toBeUndefined();
    expect(screen.getByText('Some words')).toBeTruthy();
  });

  it('shows movies, shows and episodes with their own pictures', () => {
    show(
      <Section
        section={row({
          items: [
            { ...base, kind: 'movie', id: 3, title: 'Paper Boats', here: true },
            { ...base, kind: 'show', id: 4, title: 'Harbor', here: false },
            { ...base, kind: 'episode', id: 6, title: 'Pilot', show_id: 4, show: 'Harbor' },
          ],
        })}
        back="/player"
      />,
    );
    const pictures = Object.fromEntries(
      [...document.querySelectorAll('a')].map((a) => [
        a.getAttribute('href'),
        a.querySelector('img')?.getAttribute('src'),
      ]),
    );
    expect(pictures).toMatchObject({
      '/player/movies/3': expect.stringContaining('/api/video/poster/movie/3'),
      '/player/tv/4': expect.stringContaining('/api/video/poster/show/4'),
      '/player/tv/4/episode/6': expect.stringContaining('/api/video/poster/episode/6'),
    });
    expect(screen.getAllByLabelText('Not in your library')).toHaveLength(1);
  });
});

describe('pressing something a plugin added', () => {
  it('runs at once, and says and opens what it answers', async () => {
    answer.body = { message: 'Made it', page: '', url: '', playlist: 12, refresh: true };
    show(null);
    act(() =>
      pressPlugin('owl', { action: 'save', label: 'Save', confirm: '', form: [] }, { about: 1 }),
    );
    await waitFor(() => expect(navigate).toHaveBeenCalledWith({ to: '/player/music/playlist/12' }));
    expect(asked('player/plugins/owl/action')[0].body).toEqual({
      action: 'save',
      on: { about: 1 },
      form: {},
    });
    expect(notify).toHaveBeenCalledWith('Made it', 'info', null);
  });

  it('asks first when it wants to know something, and keeps what was typed', async () => {
    answer = { status: 409, body: { success: false, error: 'Sign in first' } };
    show(null);
    act(() => pressPlugin('owl', { ...OWL.actions[1], action: 'note' }, { kind: 'album', id: 7 }));
    const sheet = screen.getByRole('dialog');
    expect(within(sheet).getByText('Sure?')).toBeTruthy();
    expect(asked('player/plugins/owl/action')).toHaveLength(0);
    fireEvent.change(within(sheet).getByLabelText('Your note'), { target: { value: 'hello' } });
    fireEvent.click(within(sheet).getByRole('button', { name: 'Write a note' }));
    await waitFor(() => expect(notify).toHaveBeenCalledWith('Sign in first', 'error'));
    expect(within(sheet).getByLabelText('Your note')).toHaveValue('hello');
    answer = { status: 200, body: { message: '', page: 'notes', url: '', playlist: null } };
    fireEvent.click(within(sheet).getByRole('button', { name: 'Write a note' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(asked('player/plugins/owl/action')[1].body).toEqual({
      action: 'note',
      on: { kind: 'album', id: 7 },
      form: { text: 'hello' },
    });
    expect(navigate).toHaveBeenCalledWith({ to: '/player/plugins/owl?path=notes' });
  });

  it('plays what it answers, now or after what plays', async () => {
    const items = [
      { item_type: 'movie', item_id: '3', duration: 60, meta: { title: 'Paper Boats' } },
    ];
    show(null);
    const press = async (how: string) => {
      answer.body = { message: '', page: '', url: '', playlist: null, play: { how, items } };
      const before = calls.length;
      act(() =>
        pressPlugin('owl', { action: 'x', label: 'X', confirm: '', form: [] }, { about: 1 }),
      );
      await waitFor(() => expect(calls.length).toBeGreaterThan(before));
    };
    await press('now');
    await waitFor(() => expect(playItems).toHaveBeenCalledTimes(1));
    expect(playItems.mock.calls[0][0][0]).toMatchObject({
      type: 'movie',
      id: '3',
      title: 'Paper Boats',
    });
    await press('last');
    await waitFor(() => expect(append).toHaveBeenCalledTimes(1));
    await press('next');
    await waitFor(() => expect(playNext).toHaveBeenCalledTimes(1));
    expect(playItems).toHaveBeenCalledTimes(1);
  });

  it('a form with several words and one it needs', async () => {
    show(null);
    const form = [
      { key: 'who', type: 'tags' as const, label: 'Artists', default: ['Halden Vale'] },
      { key: 'name', type: 'text' as const, label: 'Name', required: true },
    ];
    act(() => pressPlugin('owl', { action: 'x', label: 'Go', confirm: '', form }, { about: 1 }));
    const sheet = within(screen.getByRole('dialog'));
    const go = sheet.getByRole('button', { name: 'Go' });
    expect(go).toBeDisabled();
    fireEvent.change(sheet.getByLabelText('Name'), { target: { value: 'Mix' } });
    expect(go).toBeEnabled();
    const type = sheet.getByLabelText('Add to Artists');
    fireEvent.change(type, { target: { value: 'June Reed, Halden Vale' } });
    fireEvent.keyDown(type, { key: 'Enter' });
    fireEvent.click(sheet.getByLabelText('Remove Halden Vale'));
    fireEvent.click(go);
    await waitFor(() =>
      expect(asked('player/plugins/owl/action')[0]?.body).toMatchObject({
        form: { who: ['June Reed'], name: 'Mix' },
      }),
    );
  });

  it('a page has the button only when a plugin does something with it', async () => {
    const { unmount } = show(<PluginButton kind="artist" id={3} title="June Reed" />);
    expect(await screen.findByLabelText('More for June Reed')).toBeTruthy();
    unmount();
    show(<PluginButton kind="playlist" id={3} title="My list" />);
    await waitFor(() => expect(asked('player/plugins')).toHaveLength(2));
    expect(screen.queryByLabelText('More for My list')).toBeNull();
  });
});

describe('what a menu is on, for a plugin', () => {
  it('is one of ours with its number', () => {
    expect(pressedOn({ kind: 'track', id: '5' })).toEqual({ kind: 'song', id: 5 });
    expect(pressedOn({ kind: 'album', id: '7' })).toEqual({ kind: 'album', id: 7 });
    expect(pressedOn({ kind: 'movie', id: '7' })).toEqual({ kind: 'movie', id: 7 });
    expect(pressedOn({ kind: 'episode', id: '7' })).toEqual({ kind: 'episode', id: 7 });
    expect(pressedOn({ kind: 'other', href: '/player/music/artist/3' })).toEqual({
      kind: 'artist',
      id: 3,
    });
    expect(pressedOn({ kind: 'other', href: '/player/music/playlist/9' })).toEqual({
      kind: 'playlist',
      id: 9,
    });
  });
  it("and nothing for what isn't", () => {
    expect(pressedOn({ kind: 'track', id: 'friend:1:5' })).toBeNull();
    expect(pressedOn({ kind: 'album', id: '7', owned: false })).toBeNull();
    expect(pressedOn({ kind: 'season', id: '7' })).toBeNull();
    expect(pressedOn({ kind: 'movie', id: 'tmdb:7' })).toBeNull();
    expect(pressedOn({ kind: 'other', href: '/player/music/discover/flow' })).toBeNull();
  });
});
