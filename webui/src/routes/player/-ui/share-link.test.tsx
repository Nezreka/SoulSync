import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import { leftWords, shareLinkFor } from '../-lib/share-links';
import { sectionsFor } from './settings/catalog';
import { ShareLinksSection } from './settings/share-links';
import { openShareLink, ShareLinkHost } from './share-link';

const denied = vi.hoisted(() => new Set<string>());
vi.mock('@/platform/shell/my-permissions', async (load) => ({
  ...(await load<object>()),
  usePermOn: (id: string) => !denied.has(id),
}));

const NOW = Date.now() / 1000;
const LINK = {
  id: 4,
  kind: 'movie',
  title: 'Up',
  subtitle: '2009',
  count: 1,
  state: 'waiting',
  created_at: NOW,
  open_by: NOW + 86_400,
  opened_at: null,
  watch_until: null,
  art: null,
  playing: null,
};

let made: Record<string, unknown>;
let links: unknown[];
let sent: [string, string, unknown][];

beforeEach(() => {
  denied.clear();
  made = { link: LINK, url: 'https://me.example/share/abc', reach: 'anywhere', no_login: false };
  links = [LINK];
  sent = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: Request | string, init?: RequestInit) => {
      const req = typeof input === 'string' ? null : input;
      const method = init?.method ?? req?.method ?? 'GET';
      const path = new URL(req?.url ?? String(input), 'http://x').pathname;
      const body = init?.body ?? (method === 'POST' && req ? await req.clone().text() : null);
      if (method !== 'GET') sent.push([method, path, body ? JSON.parse(String(body)) : null]);
      const parsed = body ? JSON.parse(String(body)) : null;
      const reply =
        method === 'GET'
          ? { links }
          : path.endsWith('/playlist-catalog/publish')
            ? {
                success: true,
                catalog: {
                  published: Boolean(parsed?.published),
                  last_error: null,
                  user_tags: parsed?.user_tags ?? [],
                },
              }
            : { success: true, ...made };
      return new Response(JSON.stringify(reply), {
        status: method === 'POST' ? 201 : 200,
        headers: { 'content-type': 'application/json' },
      });
    }),
  );
});
afterEach(() => vi.unstubAllGlobals());

const wrap = (ui: React.ReactNode) =>
  render(<QueryClientProvider client={createTestQueryClient()}>{ui}</QueryClientProvider>);

describe('Share a one-time link', () => {
  it('makes one only when asked, and copies it', async () => {
    const writeText = vi.fn(async () => {});
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } });
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'season', id: '3', season: 2, title: 'Show · Season 2' }));
    expect(sent).toEqual([]);
    fireEvent.click(screen.getByRole('button', { name: 'Make the link' }));
    expect(await screen.findByDisplayValue('https://me.example/share/abc')).toBeTruthy();
    expect(sent).toEqual([['POST', '/api/share-links', { kind: 'season', id: '3', season: 2 }]]);
    fireEvent.click(screen.getByRole('button', { name: 'Copy the link' }));
    expect(await screen.findByText('Copied')).toBeTruthy();
    expect(writeText).toHaveBeenCalledWith('https://me.example/share/abc');
    expect(screen.queryByRole('status')).toBeNull();
  });

  it('leaves no timer behind when it closes right after the copy', async () => {
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText: async () => {} } });
    const timers = vi.spyOn(window, 'setTimeout');
    const view = wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'movie', id: '1', title: 'Up' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Make the link' }));
    fireEvent.click(await screen.findByRole('button', { name: 'Copy the link' }));
    await screen.findByText('Copied');
    const hides = timers.mock.results[timers.mock.calls.findIndex(([, ms]) => ms === 2500)].value;
    const cleared = vi.spyOn(window, 'clearTimeout');
    view.unmount();
    expect(cleared).toHaveBeenCalledWith(hides);
  });

  it('says when it only opens at home, was never tried, or has no sign-in behind it', async () => {
    made = { ...made, reach: 'home', no_login: true };
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'movie', id: '1', title: 'Up' }));
    fireEvent.click(screen.getByRole('button', { name: 'Make the link' }));
    expect(await screen.findByText(/only opens on your home network/)).toBeTruthy();
    expect(screen.getByText(/doesn't ask anyone to sign in/)).toBeTruthy();
  });

  it('is offered for what can be shared', () => {
    const at = (t: object) => shareLinkFor({ kind: 'movie', id: '1', title: 'T', ...t });
    expect(at({})).toMatchObject({ kind: 'movie', id: '1' });
    expect(at({ kind: 'season', id: '88', href: '/player/tv/3?season=0' })).toMatchObject({
      kind: 'season',
      id: '3',
      season: 0,
    });
    for (const no of [
      { owned: false },
      { kind: 'audiobook' },
      { kind: 'youtube', id: 'abc' },
      { id: null },
      { kind: 'season', href: null },
    ])
      expect(at(no)).toBeNull();
  });
});

describe('Share a playlist link', () => {
  it('asks which kind, mirror unless said, and makes a standing link', async () => {
    wrap(<ShareLinkHost />);
    act(() =>
      openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix', subtitle: '4 songs' }),
    );
    expect(await screen.findByText('Share this playlist')).toBeTruthy();
    expect(screen.getByRole('radio', { name: /List only/ })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Make the link' }));
    expect(await screen.findByDisplayValue('https://me.example/share/abc')).toBeTruthy();
    expect(sent).toEqual([
      ['POST', '/api/share-links', { kind: 'playlist', id: '9', mode: 'mirror' }],
    ]);
  });

  it('sends stream when that kind is picked', async () => {
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix' }));
    fireEvent.click(await screen.findByRole('radio', { name: /Play from here/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Make the link' }));
    expect(await screen.findByDisplayValue('https://me.example/share/abc')).toBeTruthy();
    expect(sent).toEqual([
      ['POST', '/api/share-links', { kind: 'playlist', id: '9', mode: 'stream' }],
    ]);
    expect(screen.getByText(/Each person who opens it gets 24 hours/)).toBeTruthy();
  });
});

describe('Let them download the files', () => {
  const box = () => screen.queryByRole('checkbox', { name: /Let them download the files/ });

  it('is off until it is ticked, and goes along with the new link', async () => {
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'album', id: '3', title: 'An album' }));
    expect((box() as HTMLInputElement).checked).toBe(false);
    fireEvent.click(box()!);
    fireEvent.click(screen.getByRole('button', { name: 'Make the link' }));
    await screen.findByDisplayValue('https://me.example/share/abc');
    expect(sent).toEqual([['POST', '/api/share-links', { kind: 'album', id: '3', files: true }]]);
  });

  it('is not there for a film, for a list, or without the right', async () => {
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'movie', id: '3', title: 'Up' }));
    expect(box()).toBeNull();
    links = [];
    act(() => openShareLink({ kind: 'playlist', id: '3', title: 'Mix' }));
    expect(await screen.findByRole('button', { name: 'Make the link' })).toBeTruthy();
    expect(box()).toBeNull();
    denied.add('share.files');
    act(() => openShareLink({ kind: 'album', id: '3', title: 'An album' }));
    expect(box()).toBeNull();
  });

  it('can be taken back from a link that is out', async () => {
    links = [{ ...LINK, kind: 'album', title: 'An album', files: true }];
    wrap(<ShareLinksSection />);
    expect(await screen.findByText(/files can be downloaded/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'No more downloads from An album' }));
    await waitFor(() =>
      expect(sent).toEqual([['POST', '/api/share-links/4/files', { on: false }]]),
    );
  });
});

describe('Shared links', () => {
  it('lists them with what became of each, and ends one', async () => {
    links = [
      LINK,
      {
        ...LINK,
        id: 5,
        title: 'Heat',
        state: 'open',
        watch_until: NOW + 3 * 3600,
        playing: 'Heat',
        by: 'Ada',
      },
      { ...LINK, id: 6, title: 'Old', state: 'ended' },
    ];
    wrap(<ShareLinksSection />);
    expect(await screen.findByText(/Not opened yet · 24 h left/)).toBeTruthy();
    expect(screen.getByText('Playing Heat · ends in 3 h · from Ada')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'End the link to Old' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'End the link to Heat' }));
    await waitFor(() => expect(sent).toEqual([['DELETE', '/api/share-links/5', null]]));
  });

  it('shows a standing playlist link with its kind, and swaps it for a new one', async () => {
    links = [
      {
        ...LINK,
        id: 7,
        kind: 'playlist',
        title: 'Admin Mix',
        subtitle: '4 songs',
        state: 'live',
        mode: 'mirror',
        persistent: true,
      },
    ];
    wrap(<ShareLinksSection />);
    expect(await screen.findByText(/Live · list only, nothing plays from here/)).toBeTruthy();
    links = [{ ...(links[0] as object), id: 8 }];
    made = { ...made, link: links[0] };
    fireEvent.click(screen.getByRole('button', { name: 'New link to Admin Mix' }));
    await waitFor(() => expect(sent).toEqual([['POST', '/api/share-links/7/rotate', null]]));
    // the server hands back a new link in its place, and the address is under that one
    expect(await screen.findByDisplayValue('https://me.example/share/abc')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'End the link to Admin Mix' }));
    await waitFor(() => expect(sent[1]).toEqual(['DELETE', '/api/share-links/8', null]));
  });

  it('says when only one server can follow a playlist, and opens it to all again', async () => {
    links = [
      {
        ...LINK,
        id: 7,
        kind: 'playlist',
        title: 'Admin Mix',
        subtitle: '4 songs',
        state: 'live',
        mode: 'stream',
        persistent: true,
        claim: { fingerprint: 'abc123def456', at: NOW },
      },
    ];
    wrap(<ShareLinksSection />);
    expect(await screen.findByText(/only server abc123def456 can follow it/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Let any server follow Admin Mix' }));
    await waitFor(() => expect(sent).toEqual([['POST', '/api/share-links/7/clear-claim', null]]));
  });

  it('copies the address of its own row when two were turned, on plain http too', async () => {
    const row = { ...LINK, kind: 'playlist', state: 'live', mode: 'mirror', persistent: true };
    links = [
      { ...row, id: 7, title: 'One' },
      { ...row, id: 8, title: 'Two' },
    ];
    vi.stubGlobal('navigator', { ...navigator, clipboard: undefined });
    let copied: string | undefined;
    document.execCommand = vi.fn(() => {
      copied = (document.activeElement as HTMLInputElement).value;
      return true;
    });
    wrap(<ShareLinksSection />);
    for (const [title, id] of [
      ['One', 7],
      ['Two', 8],
    ] as const) {
      made = { ...made, link: { ...row, id, title }, url: `https://me.example/share/${title}` };
      fireEvent.click(await screen.findByRole('button', { name: `New link to ${title}` }));
      await screen.findByDisplayValue(`https://me.example/share/${title}`);
    }
    fireEvent.click(screen.getAllByRole('button', { name: 'Copy the link' })[1]);
    await waitFor(() => expect(copied).toBe('https://me.example/share/Two'));
  });

  it('is a section only for people who may share', () => {
    const ids = (admin: boolean, can?: boolean) => sectionsFor(admin, can).map((x) => x.id);
    expect(ids(false)).not.toContain('share-links');
    expect(ids(false, true)).toContain('share-links');
    expect(ids(true)).toContain('share-links');
  });

  it('says what is left in hours, or minutes near the end', () => {
    expect(leftWords(NOW + 7200, NOW)).toBe('2 h');
    expect(leftWords(NOW + 600, NOW)).toBe('10 min');
    expect(leftWords(NOW - 5, NOW)).toBe('1 min');
  });
});

describe('Publish to the catalog', () => {
  it('offers the toggle on a standing playlist link and flips it', async () => {
    const plink = {
      ...LINK,
      id: 7,
      kind: 'playlist',
      title: 'Admin Mix',
      mode: 'mirror',
      persistent: true,
      state: 'live',
      ref_id: 9,
      catalog: { published: false, last_error: null },
    };
    links = [plink];
    made = { link: plink, url: 'https://me.example/share/abc', reach: 'anywhere', no_login: false };
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix' }));
    const box = (await screen.findByLabelText(
      /Publish to the MetaSync catalog/,
    )) as HTMLInputElement;
    expect(box.checked).toBe(false);
    fireEvent.click(box);
    await waitFor(() =>
      expect(sent).toContainEqual([
        'POST',
        '/api/playlist-catalog/publish',
        { playlist_id: 9, published: true },
      ]),
    );
  });

  it('says the catalog cap in its own words, not as a reachability failure', async () => {
    const cap =
      'this server already has 10 playlists in the catalog, the most one server can have. Unpublish one to make room';
    const plink = {
      ...LINK,
      id: 7,
      kind: 'playlist',
      title: 'Admin Mix',
      mode: 'mirror',
      persistent: true,
      state: 'live',
      ref_id: 9,
      catalog: { published: true, last_error: cap, user_tags: [] },
    };
    links = [plink];
    made = { link: plink, url: 'https://me.example/share/abc', reach: 'anywhere', no_login: false };
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix' }));
    expect((await screen.findByRole('status')).textContent).toBe(
      `It isn't in the catalog yet: ${cap}. SoulSync tries again every day.`,
    );
    expect(screen.queryByText(/could not be reached/)).toBeNull();
  });

  it('cannot add a second tag while a tag save is still in flight', async () => {
    const plink = {
      ...LINK,
      id: 7,
      kind: 'playlist',
      title: 'Admin Mix',
      mode: 'mirror',
      persistent: true,
      state: 'live',
      ref_id: 9,
      catalog: { published: true, last_error: null, user_tags: [] },
    };
    links = [plink];
    made = { link: plink, url: 'https://me.example/share/abc', reach: 'anywhere', no_login: false };
    // the publish endpoint hangs on a tags save: the save stays pending
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request | string, init?: RequestInit) => {
        const req = typeof input === 'string' ? null : input;
        const method = init?.method ?? req?.method ?? 'GET';
        const path = new URL(req?.url ?? String(input), 'http://x').pathname;
        const body = init?.body ?? (method === 'POST' && req ? await req.clone().text() : null);
        const parsed = body ? JSON.parse(String(body)) : null;
        if (method !== 'GET') sent.push([method, path, parsed]);
        if (method === 'POST' && path.endsWith('/playlist-catalog/publish') && parsed?.user_tags)
          return new Promise<Response>(() => {});
        const reply =
          method === 'GET'
            ? { links }
            : path.endsWith('/playlist-catalog/publish')
              ? {
                  success: true,
                  catalog: {
                    published: Boolean(parsed?.published),
                    last_error: null,
                    user_tags: parsed?.user_tags ?? [],
                  },
                }
              : { success: true, ...made };
        return new Response(JSON.stringify(reply), {
          status: method === 'POST' ? 201 : 200,
          headers: { 'content-type': 'application/json' },
        });
      }),
    );
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix' }));
    const input = (await screen.findByLabelText('Add a tag')) as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'one' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add tag' }));
    await waitFor(() => expect(sent).toHaveLength(1));
    // while that save is pending the field can't be typed in, and Enter on it
    // (or a click that slips through) sends nothing more
    expect(input.readOnly).toBe(true);
    fireEvent.change(input, { target: { value: 'two' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(sent).toHaveLength(1);
  });

  it('adds the next tag to the one just saved, and keeps one that is refused', async () => {
    let tags: string[] = [];
    let refuse = false;
    const row = () => ({
      ...LINK,
      id: 7,
      kind: 'playlist',
      title: 'Admin Mix',
      mode: 'mirror',
      persistent: true,
      state: 'live',
      ref_id: 9,
      catalog: { published: false, last_error: null, user_tags: tags },
    });
    const saves: string[][] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request) => {
        const answer = (status: number, body: object) =>
          new Response(JSON.stringify(body), {
            status,
            headers: { 'content-type': 'application/json' },
          });
        if (input.method === 'GET') {
          // the list comes back a moment after the save has
          await new Promise((r) => setTimeout(r, 30));
          return answer(200, { links: [row()] });
        }
        const asked = JSON.parse(await input.clone().text()) as { user_tags?: string[] };
        if (!asked.user_tags)
          return answer(201, {
            link: row(),
            url: 'https://me.example/share/abc',
            reach: 'anywhere',
            no_login: false,
          });
        saves.push(asked.user_tags);
        if (refuse) return answer(400, { error: 'bad_tags', message: 'Up to 24 characters.' });
        tags = asked.user_tags;
        return answer(200, { catalog: row().catalog });
      }),
    );
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix' }));
    const field = (await screen.findByLabelText('Add a tag')) as HTMLInputElement;
    const enter = async (tag: string) => {
      await waitFor(() => expect(field.readOnly).toBe(false));
      fireEvent.change(field, { target: { value: tag } });
      fireEvent.keyDown(field, { key: 'Enter' });
    };
    await enter('one');
    await waitFor(() => expect(saves).toHaveLength(1));
    await enter('two');
    await waitFor(() => expect(saves).toEqual([['one'], ['one', 'two']]));
    refuse = true;
    await enter('far too long');
    expect((await screen.findByRole('alert')).textContent).toContain('Up to 24 characters.');
    expect(field.value).toBe('far too long');
  });

  it('shows the saved tags, and adds and removes them through the publish endpoint', async () => {
    const plink = {
      ...LINK,
      id: 7,
      kind: 'playlist',
      title: 'Admin Mix',
      mode: 'mirror',
      persistent: true,
      state: 'live',
      ref_id: 9,
      catalog: { published: true, last_error: null, user_tags: ['workout'] },
    };
    links = [plink];
    made = { link: plink, url: 'https://me.example/share/abc', reach: 'anywhere', no_login: false };
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix' }));
    expect(await screen.findByText('workout')).toBeTruthy();
    expect(screen.getByText(/Up to 8 tags, 24 characters each/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Add a tag'), { target: { value: 'Christmas' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add tag' }));
    await waitFor(() =>
      expect(sent).toContainEqual([
        'POST',
        '/api/playlist-catalog/publish',
        { playlist_id: 9, user_tags: ['workout', 'christmas'] },
      ]),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Remove tag workout' }));
    await waitFor(() =>
      expect(sent).toContainEqual([
        'POST',
        '/api/playlist-catalog/publish',
        { playlist_id: 9, user_tags: [] },
      ]),
    );
  });

  const plink = (more: object) => ({
    ...LINK,
    id: 7,
    kind: 'playlist',
    title: 'Admin Mix',
    mode: 'mirror',
    persistent: true,
    state: 'live',
    ref_id: 9,
    catalog: { published: false, last_error: null },
    ...more,
  });

  it('shows a link just made as published once it is', async () => {
    links = [];
    made = {
      link: plink({}),
      url: 'https://me.example/share/abc',
      reach: 'anywhere',
      no_login: false,
    };
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix' }));
    fireEvent.click(await screen.findByText('Make the link'));
    const box = () => screen.getByLabelText<HTMLInputElement>(/Publish to the MetaSync catalog/);
    await waitFor(() => expect(box().checked).toBe(false));
    links = [plink({ catalog: { published: true, last_error: null } })];
    fireEvent.click(box());
    await waitFor(() => expect(sent.at(-1)?.[1]).toBe('/api/playlist-catalog/publish'));
    await waitFor(() => {
      expect(box().disabled).toBe(false);
      expect(box().checked).toBe(true);
    });
  });

  it('says who can listen, and when a listing is not gone yet', async () => {
    links = [
      plink({
        mode: 'stream',
        catalog: { published: false, last_error: "MetaSync didn't answer" },
      }),
    ];
    wrap(<ShareLinkHost />);
    act(() => openShareLink({ kind: 'playlist', id: '9', title: 'Admin Mix' }));
    expect(await screen.findByText(/can listen from your server/)).toBeTruthy();
    expect(screen.getByRole('status').textContent).toMatch(
      /may still be in the catalog: MetaSync didn't answer/,
    );
  });
});
