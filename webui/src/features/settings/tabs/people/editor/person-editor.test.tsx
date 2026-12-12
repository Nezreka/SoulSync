/**
 * The person editor (#2166-#2168, plan 8.2) against the real P0 payloads:
 * __fixtures__/permissions.json is built by core.permissions itself
 * (catalogue_payload, explain, summarize) for Maya, who follows Teen with
 * four changes under a policy that keeps 4K, Import and Sample Studio for
 * admins (scrap/pe/make_fixture.py).
 */

import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import type { ProfilePermissions } from './types';

import FIX from './__fixtures__/permissions.json';
import { PersonEditorHost, closePersonEditor, openPersonEditor } from './index';

type Body = Record<string, unknown>;
let puts: Body[] = [];
let profilePuts: Body[] = [];
// how Maya signs in, as /api/profiles says (#2166)
let signin: string | undefined;
// what /api/profiles/7/features says she follows
let lookDefault: Record<string, unknown> = { off: [], locked: false };
let featurePosts: Body[] = [];
let permGets = 0;
let perms: ProfilePermissions;

const FEATURES = {
  success: true,
  features: [
    { id: 'discover', label: 'Discover', desc: 'Picks.', group: 'music', pages: ['discover'] },
    { id: 'stats', label: 'Stats', desc: 'Charts.', group: 'music', pages: ['stats'] },
  ],
  groups: [{ id: 'music', label: 'Music' }],
  presets: [
    { id: 'full', label: 'Everything', desc: 'All of it.', off: [] },
    { id: 'simple', label: 'Simple', desc: 'Less.', off: ['stats'] },
  ],
  off: [],
  set_off: [],
  locked: false,
  admin_set: false,
  follows_default: true,
  own_off: null,
  default: { off: [], locked: false },
};

function useApi(payload: ProfilePermissions = FIX.maya as unknown as ProfilePermissions) {
  perms = payload;
  server.use(
    http.get('/api/permissions/catalogue', () => HttpResponse.json(FIX.catalogue)),
    http.get('/api/permissions/templates', () => HttpResponse.json(FIX.templates)),
    http.get('/api/permissions/quality-options', () => HttpResponse.json(FIX.quality)),
    http.get('/api/profiles', () =>
      HttpResponse.json({
        success: true,
        profiles: [
          { id: 1, name: 'Boulder', is_admin: true },
          { id: 3, name: 'Sam', is_admin: true },
          {
            id: 7,
            name: 'Maya',
            is_admin: false,
            has_password: true,
            avatar_color: '#ec4899',
            signin: signin,
          },
          { id: 9, name: 'Odd', is_admin: false },
          { id: 11, name: 'Guest', is_admin: false, is_guest: true },
        ],
      }),
    ),
    http.get('/api/profiles/:id/permissions', () => {
      permGets += 1;
      return HttpResponse.json(perms);
    }),
    http.put('/api/profiles/:id/permissions', async ({ request }) => {
      const body = (await request.json()) as Body;
      puts.push(body);
      return HttpResponse.json({
        ...perms,
        changes: [{ id: 'movies.get', before: 'ask', after: 'download' }],
      });
    }),
    http.put('/api/profiles/:id', async ({ request }) => {
      profilePuts.push((await request.json()) as Body);
      return HttpResponse.json({ success: true });
    }),
    http.get('/api/profiles/:id/features', () =>
      HttpResponse.json({ ...FEATURES, default: lookDefault }),
    ),
    http.post('/api/profiles/:id/features', async ({ request }) => {
      featurePosts.push((await request.json()) as Body);
      return HttpResponse.json(FEATURES);
    }),
  );
}

async function open(id = 7, category?: Parameters<typeof openPersonEditor>[1]) {
  render(<PersonEditorHost />);
  act(() => {
    openPersonEditor(id, category);
  });
  await screen.findByRole('tablist', { name: 'Categories' });
}

const tab = (name: RegExp | string) => screen.getByRole('tab', { name });
const row = (id: string) => document.querySelector(`[data-row="${id}"]`) as HTMLElement;
const count = () => screen.getByTestId('change-count').textContent;
const footStatus = () => document.querySelector('[data-state]') as HTMLElement;
const sentence = () => screen.getByTestId('summary-sentence').textContent;

async function save() {
  fireEvent.click(screen.getByRole('button', { name: 'Save' }));
  await waitFor(() => expect(footStatus()).toHaveTextContent(/^Saved\./));
}

beforeEach(() => {
  puts = [];
  profilePuts = [];
  signin = undefined;
  lookDefault = { off: [], locked: false };
  featurePosts = [];
  permGets = 0;
  window.SoulSyncWebShellBridge = undefined;
  useApi();
});

afterEach(() => {
  act(() => closePersonEditor());
  cleanup();
});

describe('where each value comes from', () => {
  it('marks template rows "From Teen" and changes with the template value and a reset', async () => {
    await open();
    expect(screen.getByRole('dialog', { name: /Maya/ })).toBeInTheDocument();
    expect(count()).toBe('4 changes from Teen');
    // the rail's green dots: movies (quality and her movie limit) and music
    for (const c of ['movies', 'music']) {
      expect(document.querySelector(`[data-dot="${c}"]`)).not.toBeNull();
    }
    expect(document.querySelector('[data-dot="tv"]')).toBeNull();
    expect(document.querySelector('[data-dot="requests"]')).toBeNull();

    fireEvent.click(tab(/^Music/));
    const music = row('music.get');
    expect(music).toHaveAttribute('data-changed');
    expect(within(music).getByText('Changed for Maya')).toBeInTheDocument();
    expect(within(music).getByText('Teen: Require approval')).toBeInTheDocument();
    expect(
      within(music).getByRole('button', { name: 'Reset Music requests to Teen' }),
    ).toBeInTheDocument();
    expect(within(row('music.hide_explicit')).getByText('From Teen')).toBeInTheDocument();
  });

  it('shows the policy lock on capped rows and keeps them from being turned on', async () => {
    await open();
    fireEvent.click(tab(/^Music/));
    const imp = row('music.import');
    expect(imp).toHaveAttribute('data-capped');
    expect(within(imp).getByText(/Global policy keeps this for admins\./)).toBeInTheDocument();
    expect(within(imp).getByRole('switch')).toHaveAttribute('aria-checked', 'false');
    expect(within(imp).getByRole('switch')).toHaveAttribute('data-disabled');

    fireEvent.click(tab(/^Movies/));
    const k4 = screen.getByRole('checkbox', { name: 'Movie 4K Quality' });
    expect(k4).toBeDisabled();
    expect(k4).not.toBeChecked();
    const q4 = document.querySelector('[data-q="3"]') as HTMLElement;
    expect(within(q4).getByText(/Global policy keeps this for admins\./)).toBeInTheDocument();
    // the one allowed profile is the default and the menu goes away
    expect(screen.getByRole('checkbox', { name: 'Movie 1080p Quality' })).toBeChecked();
    expect(
      within(document.querySelector('[data-q="2"]') as HTMLElement).getByText('Starts here'),
    ).toBeInTheDocument();
    expect(screen.getByText(/always use/)).toHaveTextContent(
      "Maya's movie requests always use Movie 1080p Quality.",
    );
  });

  it('a mode row capped by the policy only offers what the policy allows', async () => {
    const maya = structuredClone(FIX.maya) as unknown as ProfilePermissions;
    maya.rows = maya.rows.map((r) => (r.id === 'tv.get' ? { ...r, ceiling: 'ask' } : r));
    useApi(maya);
    await open(7, { category: 'tv' });
    const tv = row('tv.get');
    expect(within(tv).getByRole('button', { name: 'Auto-approve' })).toBeDisabled();
    expect(within(tv).getByRole('button', { name: 'Require approval' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(tv).getByText(/Global policy: up to Require approval\./)).toBeInTheDocument();
  });
});

describe('editing', () => {
  it('a change marks the row, bumps the count, lights the dot and updates the summary', async () => {
    await open(7, { category: 'tv' });
    expect(document.querySelector('[data-dot="tv"]')).toBeNull();
    // each kind's own limit: her movie change, and tv held to the policy's 20
    expect(sentence()).toMatch(
      /Asks you for movies and shows, up to PG-13\. Up to 5 movie asks a week and 20 TV asks a week\./,
    );
    const tv = row('tv.get');
    fireEvent.click(within(tv).getByRole('button', { name: 'Auto-approve' }));
    expect(tv).toHaveAttribute('data-changed');
    expect(within(tv).getByText('Teen: Require approval')).toBeInTheDocument();
    expect(count()).toBe('5 changes from Teen');
    expect(document.querySelector('[data-dot="tv"]')).not.toBeNull();
    expect(sentence()).toMatch(/Movies: asks first, shows: downloads/);
    // downloads are never capped: only the movie limit is left
    expect(sentence()).toMatch(/Up to 5 movie asks a week\.$/);
    const tvLine = document.querySelector('[data-sum="tv"]') as HTMLElement;
    expect(tvLine).toHaveTextContent('Downloads');
    expect(screen.getByTestId('announce')).toHaveTextContent(
      'TV show requests: Auto-approve. 5 changes from Teen.',
    );
    // setting it back to the template value is no change at all
    fireEvent.click(within(tv).getByRole('button', { name: 'Require approval' }));
    expect(tv).not.toHaveAttribute('data-changed');
    expect(count()).toBe('4 changes from Teen');
  });

  it('resets one row, one category and everything', async () => {
    await open(7, { category: 'movies' });
    // category: movies.quality, quality_default and the movie limit go back
    fireEvent.click(screen.getByRole('button', { name: 'Reset Movies' }));
    expect(count()).toBe('1 change from Teen');
    expect(document.querySelector('[data-dot="movies"]')).toBeNull();
    expect(screen.getByRole('checkbox', { name: 'Movie 4K Quality' })).not.toBeChecked();
    expect(screen.getByRole('checkbox', { name: 'Default' })).toBeChecked();

    // row
    fireEvent.click(tab(/^Music/));
    fireEvent.click(screen.getByRole('button', { name: 'Reset Music requests to Teen' }));
    expect(count()).toBe('Follows Teen exactly');
    expect(
      within(row('music.get')).getByRole('button', { name: 'Require approval' }),
    ).toHaveAttribute('aria-pressed', 'true');

    // all: a fresh change, then everything back
    fireEvent.click(tab(/^TV shows/));
    fireEvent.click(within(row('tv.get')).getByRole('button', { name: 'Auto-approve' }));
    expect(count()).toBe('1 change from Teen');
    fireEvent.click(screen.getByRole('button', { name: /Back to Teen/ }));
    expect(count()).toBe('Follows Teen exactly');
    expect(document.querySelector('[data-dot]')).toBeNull();
    // following Teen exactly: nothing to go back to, so no Back to Teen (#2190)
    expect(screen.queryByRole('button', { name: /Back to Teen/ })).toBeNull();
  });

  it('shows the value the policy enforces, and what the template says apart (#2189)', async () => {
    const maya = FIX.maya as unknown as ProfilePermissions;
    useApi({
      ...maya,
      rows: maya.rows.map((r) =>
        r.id === 'movies.get' ? { ...r, ceiling: 'none', value: 'none', capped: true } : r,
      ),
    });
    await open(7, { category: 'movies' });
    const movies = row('movies.get');
    expect(within(movies).getByRole('button', { name: 'Requests off' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(within(movies).getByRole('button', { name: 'Require approval' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(movies).toHaveTextContent(
      'Teen says Require approval. The policy holds it back for now.',
    );
  });

  it('explains a dependent row instead of hiding it', async () => {
    await open(7, { category: 'books' });
    const books = row('books.get');
    fireEvent.click(within(row('books.access')).getByRole('switch'));
    expect(within(books).getByText('Turn on Audiobooks first.')).toBeInTheDocument();
    for (const b of within(books).getAllByRole('button')) expect(b).toBeDisabled();
    expect(books).toHaveAttribute('data-dep');
    // the video pages need movies OR tv
    fireEvent.click(tab(/^Movies/));
    fireEvent.click(within(row('movies.access')).getByRole('switch'));
    expect(within(row('video.discover')).queryByText(/first\./)).toBeNull();
    fireEvent.click(tab(/^TV shows/));
    fireEvent.click(within(row('tv.access')).getByRole('switch'));
    expect(
      within(row('video.discover')).getByText('Turn on Movies or TV shows first.'),
    ).toBeInTheDocument();
    expect(screen.getByTestId('summary-sentence')).toHaveTextContent(
      'Listens and downloads music right away.',
    );
  });

  it('keeps movies and tv access apart, and the shared pages say so', async () => {
    await open(7, { category: 'movies' });
    expect(within(row('movies.access')).getByText('Movies')).toBeInTheDocument();
    expect(within(row('video.calendar')).getByText(/Shared with TV shows\./)).toBeInTheDocument();
    fireEvent.click(within(row('movies.access')).getByRole('switch'));
    expect(document.querySelector('[data-sum="movies"]')).toHaveTextContent('Off');
    expect(document.querySelector('[data-sum="tv"]')).not.toHaveTextContent('Off');
    fireEvent.click(tab(/^TV shows/));
    expect(row('tv.access')).not.toBeNull();
    expect(within(row('video.calendar')).getByText(/Shared with Movies\./)).toBeInTheDocument();
    expect(within(row('tv.get')).queryByText(/first\./)).toBeNull();
  });

  it('has the moderator row, and the header and summary say it', async () => {
    await open(7, { category: 'requests' });
    const mod = row('requests.moderate');
    expect(within(mod).getByText('Moderator')).toBeInTheDocument();
    expect(
      within(mod).getByText(/Approve, decline and manage other people's requests/),
    ).toBeInTheDocument();
    fireEvent.click(within(mod).getByRole('switch'));
    expect(screen.getByText(/Member · Moderator/)).toBeInTheDocument();
    expect(document.querySelector('[data-sum="requests"]')).toHaveTextContent('moderator');
    expect(within(row('requests.cancel_own')).getByText('Always')).toBeInTheDocument();
  });

  it('the Admin switch hides every other category', async () => {
    await open(7);
    fireEvent.click(tab(/^General/));
    expect(screen.getAllByRole('tab')).toHaveLength(8);
    fireEvent.click(within(row('account.admin')).getByRole('switch'));
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['General & account']);
    expect(
      screen.getByText('Admins can use everything, including settings and people.'),
    ).toBeInTheDocument();
    expect(sentence()).toBe('Can use everything, including settings and people.');
    expect(screen.queryByLabelText('Follows')).toBeNull();
    await save();
    // one call: the admin switch rides the permissions PUT (#2166)
    expect(profilePuts).toEqual([]);
    expect(puts).toEqual([{ set: {}, reset: [], is_admin: true }]);
  });

  it('switching template keeps the changes that still differ', async () => {
    await open(7, { category: 'music' });
    fireEvent.change(screen.getByLabelText('Follows'), { target: { value: '1' } });
    // Adult already downloads music, so that change folds away; the rest stay
    expect(count()).toBe('3 changes from Adult');
    expect(row('music.get')).not.toHaveAttribute('data-changed');
    expect(within(row('music.get')).getByText('From Adult')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Follows'), { target: { value: '3' } });
    expect(count()).toBe('3 changes from Kids');
    // Kids asks for music and hides explicit: Maya's music change came back? no, it folded at Adult
    expect(within(row('music.hide_explicit')).getByRole('switch')).toHaveAttribute(
      'aria-checked',
      'true',
    );
    await save();
    expect(puts).toEqual([{ template_id: 3, set: {}, reset: ['music.get'] }]);
  });
});

describe('saving', () => {
  it('sends exactly the differences and says what changed', async () => {
    await open(7, { category: 'movies' });
    fireEvent.click(within(row('movies.get')).getByRole('button', { name: 'Auto-approve' }));
    fireEvent.click(tab(/^Music/));
    fireEvent.click(screen.getByRole('button', { name: 'Reset Music requests to Teen' }));
    expect(screen.getByText(/2 unsaved changes/)).toBeInTheDocument();
    await save();
    expect(puts).toEqual([{ set: { 'movies.get': 'download' }, reset: ['music.get'] }]);
    expect(footStatus()).toHaveTextContent(
      'Saved. Movie requests: Require approval to Auto-approve.',
    );
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled();
  });

  it('Back to Teen saves as reset all', async () => {
    await open();
    fireEvent.click(screen.getByRole('button', { name: /Back to Teen/ }));
    await save();
    expect(puts).toEqual([{ set: {}, reset: 'all' }]);
  });

  it('a quality pick and Needs my OK save as set values', async () => {
    await open(7, { category: 'tv' });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Default' }));
    fireEvent.click(
      screen.getByRole('switch', { name: 'TV Show 720p/1080p EXTENDED needs my OK' }),
    );
    expect(screen.getByText(/2 allowed, so Maya picks from a short menu\./)).toHaveTextContent(
      'TV Show 720p/1080p EXTENDED always comes to you first.',
    );
    await save();
    expect(puts).toEqual([{ set: { 'tv.quality': [5, 6], 'tv.quality_ask': [6] }, reset: [] }]);
  });

  it('sidebar & look saves through the features call and the home page', async () => {
    await open(7, { category: 'look' });
    await screen.findByText('Let Maya change it');
    fireEvent.click(screen.getByRole('button', { name: 'Simple' }));
    fireEvent.click(screen.getByRole('switch', { name: 'Let Maya change it' }));
    await save();
    expect(featurePosts).toEqual([{ off: ['stats'], locked: true }]);
    expect(puts).toEqual([]);
  });

  it('names the template a follower gets their sidebar from', async () => {
    lookDefault = { off: ['stats'], locked: false, template: 'Teen', template_id: 2 };
    await open(7, { category: 'look' });
    expect(await screen.findByText('From Teen')).toBeInTheDocument();
    expect(screen.queryByText('Follows what new profiles see')).toBeNull();
  });

  it('asks before throwing away unsaved changes', async () => {
    await open(7, { category: 'tv' });
    fireEvent.click(within(row('tv.get')).getByRole('button', { name: 'Auto-approve' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(screen.getByRole('alert')).toHaveTextContent('Leave without saving 1 change?');
    fireEvent.click(screen.getByRole('button', { name: 'Keep editing' }));
    expect(screen.getByRole('dialog')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(puts).toEqual([]);
  });
});

describe('who gets it', () => {
  it("a member can't open it: nothing drawn, nothing fetched", async () => {
    window.SoulSyncWebShellBridge = {
      getCurrentProfileContext: () => ({ profileId: 7, isAdmin: false }),
    } as unknown as typeof window.SoulSyncWebShellBridge;
    render(<PersonEditorHost />);
    let opened = true;
    act(() => {
      opened = openPersonEditor(9);
    });
    expect(opened).toBe(false);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(permGets).toBe(0);
  });

  it('a refusal from the server is a calm message, not a broken sheet', async () => {
    server.use(
      http.get('/api/profiles/:id/permissions', () =>
        HttpResponse.json({ success: false, error: 'Admin access required' }, { status: 403 }),
      ),
    );
    render(<PersonEditorHost />);
    act(() => {
      openPersonEditor(7);
    });
    expect(await screen.findByText('Admins only')).toBeInTheDocument();
    expect(screen.getByText('Only admins can change what people can do.')).toBeInTheDocument();
  });

  it('an admin profile shows only General & account', async () => {
    useApi(FIX.admin as unknown as ProfilePermissions);
    await open(3);
    expect(screen.getAllByRole('tab').map((t) => t.textContent)).toEqual(['General & account']);
    expect(within(row('account.admin')).getByRole('switch')).toHaveAttribute(
      'aria-checked',
      'true',
    );
  });

  it('turning an admin into a member starts them on the sign-up template', async () => {
    useApi(FIX.admin as unknown as ProfilePermissions);
    await open(3);
    fireEvent.click(within(row('account.admin')).getByRole('switch'));
    expect(screen.getAllByRole('tab')).toHaveLength(8);
    expect((screen.getByLabelText('Follows') as HTMLSelectElement).value).toBe('4');
    await save();
    expect(profilePuts).toEqual([]);
    expect(puts).toEqual([{ template_id: 4, set: {}, reset: 'all', is_admin: false }]);
  });

  it('a profile on its own settings needs a look, and picking a template carries them over', async () => {
    useApi(FIX.legacy as unknown as ProfilePermissions);
    await open(9);
    expect(screen.getByText('Needs a look.')).toBeInTheDocument();
    expect(screen.getByText('On their own settings')).toBeInTheDocument();
    fireEvent.click(tab(/^Music/));
    expect(within(row('music.get')).getByText('Their own setting')).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText('Follows'), { target: { value: '2' } });
    expect(screen.queryByText('Needs a look.')).toBeNull();
    await save();
    expect(puts[0].template_id).toBe(2);
    expect(puts[0].reset).toBe('all');
  });
});

describe('deleting a person (#2543)', () => {
  let deletes: string[] = [];
  beforeEach(() => {
    deletes = [];
    server.use(
      http.delete('/api/profiles/:id', ({ params }) => {
        deletes.push(String(params.id));
        return HttpResponse.json({ success: true });
      }),
    );
    window.showToast = vi.fn();
  });
  afterEach(() => {
    window.showConfirmDialog = undefined;
    window.showToast = undefined;
  });

  async function openGeneral(id: number) {
    await open(id);
    fireEvent.click(tab(/^General/));
  }

  const deleteButton = () => screen.queryByRole('button', { name: /^Delete: Delete this profile/ });

  it('asks, then deletes for good and tells the list to reload', async () => {
    const ask = vi.fn(async () => true);
    window.showConfirmDialog = ask;
    const reloaded = vi.fn();
    window.addEventListener('ss:person-permissions-saved', reloaded);
    await openGeneral(7);
    fireEvent.click(deleteButton()!);
    await waitFor(() => expect(deletes).toEqual(['7']));
    expect(ask).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Delete Maya?', confirmText: 'Delete', destructive: true }),
    );
    expect(window.showToast).toHaveBeenCalledWith('Maya is deleted', 'success');
    expect(reloaded).toHaveBeenCalled();
    // the editor closed: it was for someone who isn't there any more
    expect(screen.queryByRole('tablist', { name: 'Categories' })).toBeNull();
    window.removeEventListener('ss:person-permissions-saved', reloaded);
  });

  it('a no at the confirm sends nothing', async () => {
    window.showConfirmDialog = vi.fn(async () => false);
    await openGeneral(7);
    fireEvent.click(deleteButton()!);
    await waitFor(() => expect(window.showConfirmDialog).toHaveBeenCalled());
    await new Promise((r) => setTimeout(r, 20));
    expect(deletes).toEqual([]);
  });

  it("a refusal (say, confirm it's you was cancelled) says why", async () => {
    window.showConfirmDialog = vi.fn(async () => true);
    server.use(
      http.delete('/api/profiles/:id', () =>
        HttpResponse.json(
          { success: false, error: 'reauth_required', message: "Confirm it's you to do this." },
          { status: 403 },
        ),
      ),
    );
    await openGeneral(7);
    fireEvent.click(deleteButton()!);
    await waitFor(() =>
      expect(window.showToast).toHaveBeenCalledWith("Confirm it's you to do this.", 'error'),
    );
  });

  it('is not offered for the owner, yourself or the Guest', async () => {
    useApi(FIX.admin as unknown as ProfilePermissions);
    await openGeneral(1);
    expect(deleteButton()).toBeNull();
    act(() => closePersonEditor());
    cleanup();

    window.SoulSyncWebShellBridge = {
      getCurrentProfileContext: () => ({ profileId: 3, isAdmin: true }),
    } as unknown as typeof window.SoulSyncWebShellBridge;
    await openGeneral(3);
    expect(deleteButton()).toBeNull();
    act(() => closePersonEditor());
    cleanup();

    window.SoulSyncWebShellBridge = undefined;
    useApi();
    await openGeneral(11);
    expect(deleteButton()).toBeNull();
  });

  it('is offered for another admin', async () => {
    useApi(FIX.admin as unknown as ProfilePermissions);
    await openGeneral(3);
    expect(deleteButton()).not.toBeNull();
  });
});

describe('the header', () => {
  it.each([
    ['plex', 'Signs in with Plex'],
    ['oidc', 'Signs in with OIDC'],
    ['pin', 'Opens with a PIN'],
    [undefined, 'Signs in with a password'],
  ])('says how they sign in (%s)', async (how, words) => {
    signin = how;
    await open(7);
    expect(await screen.findByText(words)).toBeInTheDocument();
  });
});

describe('keyboard and roles', () => {
  it('the rail is a tablist the arrow keys walk, and the panel is labelled by its tab', async () => {
    await open(7, { category: 'general' });
    const list = screen.getByRole('tablist', { name: 'Categories' });
    fireEvent.keyDown(list, { key: 'ArrowDown' });
    expect(tab(/^Movies/)).toHaveAttribute('aria-selected', 'true');
    expect(screen.getByRole('tabpanel')).toHaveAccessibleName(/Movies/);
    fireEvent.keyDown(list, { key: 'End' });
    expect(tab(/^Sidebar & look/)).toHaveAttribute('aria-selected', 'true');
    fireEvent.keyDown(list, { key: 'Home' });
    expect(tab(/^General/)).toHaveAttribute('aria-selected', 'true');
  });
});
