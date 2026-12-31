import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import type { CatalogEntry } from '../-lib/playlist-catalog';
import type { Conversation } from './-messages.api';

import { setCatalogPublished } from '../-lib/share-links';
import { CatalogSheet } from '../-ui/music/catalog-cards';
import { RulesHost } from '../-ui/rules-host';
import { Conversation as Talk } from './-conversation';
import { PersonMore } from './-safety';

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<object>()),
  useNavigate: () => () => {},
  Link: ({ to, children, activeOptions: _, ...rest }: Record<string, never>) => (
    <a href={to} {...(rest as object)}>
      {children}
    </a>
  ),
}));
const said: string[] = [];
vi.mock('../-ui/notice', () => ({
  notify: (text: string) => said.push(text),
  notifyError: () => () => {},
}));

const RULES = {
  accepted: false,
  version: 1,
  title: 'Before you share',
  intro: 'It reaches people on other servers.',
  rules: ['Be kind.', 'Be yourself.'],
  outro: 'You can report anybody.',
  terms_url: 'https://example.org/terms/',
  reasons: [
    { id: 'spam', words: 'Spam or a scam' },
    { id: 'hate', words: 'Hate' },
  ],
  note_max: 500,
  messages_max: 2,
};
const person = (handle: string) => ({
  profile_id: `p-${handle}`,
  handle,
  display_name: handle.toUpperCase(),
  avatar_data_url: '',
  avatar_color: '#0090ff',
});
const msg = (n: number, text: string, more = {}) => ({
  id: `m${n}`,
  n,
  mine: false,
  kind: 'text' as const,
  text,
  at: 1_800_000_000 + n,
  state: null,
  why_not: null,
  ...more,
});
let overview: Record<string, unknown>;
let talk: Conversation;
let agreed: boolean;
let posts: { path: string; body: Record<string, unknown> }[];
let refuse: Record<string, { status: number; body: object }>;

beforeEach(() => {
  said.length = 0;
  posts = [];
  refuse = {};
  agreed = false;
  overview = {
    configured: true,
    profile: { ...person('me'), enabled: true },
    friends: [],
    household: [],
    blocked: [],
    incoming: [],
    outgoing: [],
  };
  talk = {
    state: 'on',
    words: null,
    read_receipts: true,
    text_max: 4000,
    person: { ...person('owl'), can: 'yes', why_not: null },
    messages: [msg(1, 'first'), msg(2, 'please stop', { mine: true }), msg(3, 'never')],
    more: false,
    safety_code: '1 2 3',
    key_changed_at: null,
  };
  const post = async (request: Request) => {
    const path = new URL(request.url).pathname.replace('/api/', '');
    const body = (await request.json()) as Record<string, unknown>;
    posts.push({ path, body });
    const no = refuse[path];
    if (no) return HttpResponse.json(no.body, { status: no.status });
    if (path === 'social/rules/accept') agreed = true;
    else if (/publish|send/.test(path) && !agreed)
      return HttpResponse.json({ code: 'rules', error: 'Update this app.' }, { status: 409 });
    if (path === 'social/messages/send')
      return HttpResponse.json({
        message: msg(9, String(body.text), { id: body.id, mine: true, state: 'sent' }),
      });
    return HttpResponse.json({ ok: true, catalog: { published: true } });
  };
  server.use(
    http.get('/api/social/overview', () => HttpResponse.json(overview)),
    http.get('/api/social/rules', () => HttpResponse.json(RULES)),
    http.get('/api/social/messages/with/:handle', () => HttpResponse.json(talk)),
    http.get('/api/playlist-catalog/entries/:key', () => HttpResponse.json({}, { status: 404 })),
    http.post('/api/social/*', ({ request }) => post(request)),
    http.post('/api/playlist-catalog/*', ({ request }) => post(request)),
  );
});

const show = (node: React.ReactNode, host = true) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {node}
      {host ? <RulesHost /> : null}
    </QueryClientProvider>,
  );
const paths = () => posts.map((x) => x.path);
const write = async (text: string) => {
  const box = await screen.findByRole('textbox', { name: 'Your message' });
  fireEvent.change(box, { target: { value: text } });
  fireEvent.click(screen.getByRole('button', { name: 'Send' }));
  return box;
};

describe('the rules', () => {
  it('are asked once, and what was sent goes out after the yes', async () => {
    show(<Talk profileId={4} handle="owl" />);
    await write('hello');
    const sheet = await screen.findByRole('dialog', { name: 'Before you share' });
    expect(await within(sheet).findByText('Be kind.')).toBeInTheDocument();
    expect(within(sheet).getByRole('link', { name: 'Read the full terms' })).toHaveAttribute(
      'href',
      'https://example.org/terms/',
    );
    fireEvent.click(within(sheet).getByRole('button', { name: 'I agree' }));
    await waitFor(() => expect(paths()).toHaveLength(3));
    expect(paths()).toEqual([
      'social/messages/send',
      'social/rules/accept',
      'social/messages/send',
    ]);
    expect(posts[1].body).toEqual({ version: 1 });
    // the same message: it can't arrive twice
    expect(posts[2].body).toEqual(posts[0].body);
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull());
    expect(said).toEqual([]);
  });

  it('a no sends nothing and keeps what was written', async () => {
    show(<Talk profileId={4} handle="owl" />);
    const box = await write('hello');
    fireEvent.click(await screen.findByRole('button', { name: 'Not now' }));
    await waitFor(() => expect(box).toHaveValue('hello'));
    expect(paths()).toEqual(['social/messages/send']);
    expect(said).toEqual(['Nothing was shared. It needs a yes to the rules first.']);
  });

  it('that changed in the meantime are shown again', async () => {
    refuse['social/rules/accept'] = { status: 409, body: { error: 'The rules have changed.' } };
    show(<Talk profileId={4} handle="owl" />);
    await write('hello');
    await screen.findByText('Be kind.');
    fireEvent.click(screen.getByRole('button', { name: 'I agree' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('The rules have changed.');
    expect(paths()).toEqual(['social/messages/send', 'social/rules/accept']);
  });

  it('two things at once are one question', async () => {
    show(null);
    const both = Promise.all([setCatalogPublished(1, true), setCatalogPublished(2, true)]);
    await screen.findByText('Be kind.');
    fireEvent.click(screen.getByRole('button', { name: 'I agree' }));
    await expect(both).resolves.toHaveLength(2);
    expect(paths().filter((x) => x === 'social/rules/accept')).toHaveLength(1);
  });

  it('nowhere to ask is the server’s own words, not a wait without an end', async () => {
    show(null, false);
    await expect(setCatalogPublished(1, true)).rejects.toThrow();
  });
});

describe('somebody', () => {
  const more = () => show(<PersonMore profileId={4} handle="owl" className="x" />);
  const open = async () =>
    fireEvent.click(await screen.findByRole('button', { name: 'More about @owl' }));

  it('can be reported, with a reason', async () => {
    more();
    await open();
    fireEvent.click(await screen.findByRole('button', { name: /^Report @owl/ }));
    const sheet = await screen.findByRole('dialog', { name: 'Report @owl' });
    const send = within(sheet).getByRole('button', { name: 'Send report' });
    expect(send).toBeDisabled();
    fireEvent.click(await within(sheet).findByRole('radio', { name: 'Hate' }));
    fireEvent.change(within(sheet).getByRole('textbox'), { target: { value: 'the bio' } });
    fireEvent.click(send);
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      path: 'social/report',
      body: { target_handle: 'owl', reason: 'hate', note: 'the bio' },
    });
    await waitFor(() => expect(said).toHaveLength(1));
    expect(screen.queryByRole('dialog', { name: 'Report @owl' })).toBeNull();
  });

  it('a report that didn’t get there stays open and says so', async () => {
    refuse['social/report'] = { status: 502, body: { error: 'That needs a newer MetaSync.' } };
    more();
    await open();
    fireEvent.click(await screen.findByRole('button', { name: /^Report @owl/ }));
    fireEvent.click(await screen.findByRole('radio', { name: 'Hate' }));
    fireEvent.click(screen.getByRole('checkbox', { name: 'Block @owl too' }));
    fireEvent.click(screen.getByRole('button', { name: 'Send report' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('That needs a newer MetaSync.');
    expect(paths()).toEqual(['social/report']);
    expect(said).toEqual([]);
  });

  it('is blocked after one more question', async () => {
    more();
    await open();
    fireEvent.click(await screen.findByRole('button', { name: /^Block @owl/ }));
    expect(posts).toHaveLength(0);
    const sure = screen.getByRole('dialog', { name: 'Block @owl?' });
    fireEvent.click(within(sure).getByRole('button', { name: 'Block' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      path: 'social/friends/block',
      body: { profile_id: 4, target_handle: 'owl' },
    });
  });

  it('who is blocked can come back', async () => {
    overview.blocked = [{ friendship_id: 'f3', profile: person('owl'), created_at: '' }];
    more();
    await open();
    fireEvent.click(await screen.findByRole('button', { name: /^Unblock @owl/ }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0].body.friendship_id).toBe('f3');
  });

  it('without a profile of your own there is nothing to block with', async () => {
    overview.profile = null;
    more();
    await open();
    expect(await screen.findByRole('button', { name: /^Report @owl/ })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^Block/ })).toBeNull();
  });

  it.each([
    ['from this house', { household: [person('owl')] }],
    ['without MetaSync', { configured: false }],
  ])('%s has no such button', async (_, other) => {
    let asked = 0;
    server.use(
      http.get('/api/social/overview', () => {
        asked += 1;
        return HttpResponse.json({ ...overview, ...other });
      }),
    );
    more();
    await waitFor(() => expect(asked).toBe(1));
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole('button')).toBeNull();
  });
});

describe('messages', () => {
  it('only the ticked ones go along, and no more than there may be', async () => {
    show(<Talk profileId={4} handle="owl" />);
    fireEvent.click(await screen.findByRole('button', { name: 'About this conversation' }));
    fireEvent.click(await screen.findByRole('button', { name: /^Report messages/ }));
    const sheet = await screen.findByRole('dialog', { name: 'Report messages' });
    fireEvent.click(await within(sheet).findByRole('radio', { name: 'Hate' }));
    const send = within(sheet).getByRole('button', { name: 'Send report' });
    expect(send).toBeDisabled();
    // the newest is the first in the list
    const boxes = within(sheet).getAllByRole('checkbox', { name: /first|stop|never/ });
    expect(boxes.map((x) => x.closest('label')?.textContent)).toEqual([
      '@owlnever',
      'Youplease stop',
      '@owlfirst',
    ]);
    fireEvent.click(boxes[0]);
    fireEvent.click(boxes[1]);
    expect(boxes[2]).toBeDisabled();
    fireEvent.click(within(sheet).getByRole('checkbox', { name: 'Block @owl too' }));
    fireEvent.click(send);
    await waitFor(() => expect(posts).toHaveLength(2));
    expect(posts[0]).toEqual({
      path: 'social/messages/report',
      body: { handle: 'owl', ids: ['m3', 'm2'], reason: 'hate', note: '' },
    });
    expect(posts[1].path).toBe('social/friends/block');
  });

  it('escape closes the window on top and leaves the one under it', async () => {
    show(<Talk profileId={4} handle="owl" />);
    fireEvent.click(await screen.findByRole('button', { name: 'About this conversation' }));
    fireEvent.click(await screen.findByRole('button', { name: /^Report messages/ }));
    expect(screen.getAllByRole('dialog')).toHaveLength(2);
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.getByRole('dialog', { name: 'OWL' })).toBeInTheDocument();
    expect(screen.queryByRole('dialog', { name: 'Report messages' })).toBeNull();
    fireEvent.keyDown(document, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
  });
});

describe('a shared playlist', () => {
  const entry = (more = {}) =>
    ({
      key: 'k1',
      catalog_id: 'c1',
      entry_key: 'pl-1',
      publisher_fingerprint: 'f',
      name: 'Rude Songs',
      description: '',
      owner_name: 'Owl',
      server_name: 'Attic',
      mode: 'mirror',
      genres: [],
      user_tags: [],
      track_count: 0,
      tracks: [],
      share_url: 'https://example.org/x',
      published_at: null,
      updated_at: null,
      already_followed: false,
      from_here: false,
      ...more,
    }) as CatalogEntry;

  it('is reported by the catalog’s own name for it', async () => {
    show(<CatalogSheet entry={entry()} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Report this playlist' }));
    const sheet = await screen.findByRole('dialog', { name: 'Report this playlist' });
    fireEvent.click(await within(sheet).findByRole('radio', { name: 'Spam or a scam' }));
    expect(within(sheet).queryByRole('checkbox')).toBeNull();
    fireEvent.click(within(sheet).getByRole('button', { name: 'Send report' }));
    await waitFor(() => expect(posts).toHaveLength(1));
    expect(posts[0]).toEqual({
      path: 'playlist-catalog/report',
      body: { catalog_id: 'c1', reason: 'spam', note: '' },
    });
  });

  it.each([
    ['your own', { playlist_id: 7 }],
    ['one from this server', { from_here: true }],
    ['one from an older server', { catalog_id: '' }],
  ])('%s has no such button', (_, more) => {
    show(<CatalogSheet entry={entry(more)} onClose={() => {}} />);
    expect(screen.queryByRole('button', { name: 'Report this playlist' })).toBeNull();
  });
});
