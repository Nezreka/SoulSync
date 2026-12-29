import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import type { SocialOverview, SocialView } from './-social.types';

import { Route as FriendRoute } from './$handle';
import { Route as FriendsRoute } from './index';

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<object>()),
  createFileRoute: () => (options: object) => ({
    options,
    useParams: () => ({ handle: 'nightowl' }),
    useSearch: () => search,
  }),
  useRouteContext: () => ({ shell: { profile: { profileId: 4 } } }),
  Link: ({ to, children }: Record<string, never>) => <a href={to}>{children}</a>,
}));
const said: string[] = [];
let search: { tab?: 'profile' } = {};
let allowed = true;
vi.mock('../-ui/sections', () => ({ useSections: () => ({ friends: allowed }) }));
vi.mock('../-ui/notice', () => ({ notify: (text: string) => said.push(text) }));

const person = (handle: string, more = {}) => ({
  profile_id: `p-${handle}`,
  handle,
  display_name: handle.toUpperCase(),
  bio: '',
  avatar_data_url: '',
  avatar_color: '#0090ff',
  source: 'metasync',
  presence: null,
  taste_match: null,
  stats_snapshot: null,
  ...more,
});
const OWN = {
  ...person('me'),
  enabled: true,
  friend_code: 'SS-AAAA-BBBB',
  visibility: 'code_only' as const,
  show_now_playing: false,
  show_top_plays: true,
  show_playlists: true,
};
const EMPTY: SocialOverview = {
  profile: null,
  household: [],
  friends: [],
  incoming: [],
  outgoing: [],
  blocked: [],
  baselines_telemetry: null,
  listening: 'own',
  configured: true,
  trouble: null,
};
let overview: SocialOverview;
let view: SocialView;
const sent: { path: string; body: Record<string, unknown> }[] = [];
let answer: Record<string, unknown>;

beforeEach(() => {
  said.length = 0;
  sent.length = 0;
  allowed = true;
  search = {};
  answer = { ok: true };
  overview = { ...EMPTY };
  view = {
    profile: person('nightowl') as SocialView['profile'],
    taste_match: null,
    taste_breakdown: null,
    in_their_rotation: [],
    playlists: [],
  };
  server.use(
    http.get('/api/social/overview', () => HttpResponse.json({ success: true, ...overview })),
    http.get('/api/social/view/:handle', () => HttpResponse.json({ success: true, ...view })),
    http.post('/api/social/*', async ({ request }) => {
      sent.push({
        path: new URL(request.url).pathname,
        body: (await request.json()) as Record<string, unknown>,
      });
      return HttpResponse.json(answer);
    }),
  );
});

function show(route: { options: object }) {
  const Page = (route.options as { component: () => React.ReactNode }).component;
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Page />
    </QueryClientProvider>,
  );
}

describe('friends', () => {
  it('a profile without the right is told so, and nothing is asked', async () => {
    allowed = false;
    show(FriendsRoute);
    expect(screen.getByText("Friends aren't part of your profile")).toBeInTheDocument();
    expect(screen.queryByText('Your profile')).toBeNull();
  });

  it('asks for a profile first, and only then offers to find anybody', async () => {
    show(FriendsRoute);
    fireEvent.click(await screen.findByRole('button', { name: 'Make your profile' }));
    expect(screen.getByRole('switch', { name: 'Show my profile' })).toBeInTheDocument();
    expect(screen.queryByText('Find friends')).toBeNull();
  });

  it('says why friends are missing, instead of "no friends yet"', async () => {
    overview = { ...EMPTY, profile: OWN, trouble: "MetaSync didn't answer" };
    show(FriendsRoute);
    expect(await screen.findByText("Reason: MetaSync didn't answer.")).toBeInTheDocument();
    expect(screen.queryByText('No friends yet')).toBeNull();
  });

  it('a match under one percent is not eighty', async () => {
    overview = { ...EMPTY, profile: OWN, friends: [person('owl', { taste_match: 0.8 })] };
    show(FriendsRoute);
    expect(await screen.findByText('1% match')).toBeInTheDocument();
  });

  it('somebody blocked can be let back in', async () => {
    overview = {
      ...EMPTY,
      profile: OWN,
      blocked: [{ friendship_id: 'f3', profile: person('noisy'), created_at: '' }],
    };
    show(FriendsRoute);
    fireEvent.click(await screen.findByRole('button', { name: 'Unblock' }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].path).toBe('/api/social/friends/remove');
    expect(sent[0].body.friendship_id).toBe('f3');
  });
});

describe('your own page', () => {
  const own = {
    on_metasync: true,
    visibility: 'public' as const,
    show_top_plays: true,
    show_playlists: true,
  };

  it('is one button away from the form, once there is one', async () => {
    overview = { ...EMPTY, profile: OWN };
    search = { tab: 'profile' };
    show(FriendsRoute);
    expect(await screen.findByRole('link', { name: 'See your page' })).toHaveAttribute(
      'href',
      '/player/social/me',
    );
  });

  it('is not offered while nothing is shown to anybody', async () => {
    overview = { ...EMPTY, profile: { ...OWN, enabled: false } };
    search = { tab: 'profile' };
    show(FriendsRoute);
    await screen.findByRole('button', { name: 'Save profile' });
    expect(screen.queryByRole('link', { name: 'See your page' })).toBeNull();
  });

  it('says who sees it, and offers no friendship or blend with yourself', async () => {
    const stats_snapshot = { period_30d: { top_artists: [{ name: 'Band', play_count: 3 }] } };
    view = {
      ...view,
      own,
      profile: { ...view.profile, stats_snapshot } as SocialView['profile'],
    };
    overview = { ...EMPTY, profile: OWN };
    show(FriendRoute);
    expect(await screen.findByText(/Anybody can find this page\./)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Edit your profile' })).toBeInTheDocument();
    expect(screen.getAllByText('Band').length).toBeGreaterThan(0);
    for (const name of ['Make a blend', 'Add friend'])
      expect(screen.queryByRole('button', { name })).toBeNull();
  });

  it('says when MetaSync is away, and why plays are missing', async () => {
    view = {
      ...view,
      own: { ...own, on_metasync: false, visibility: 'friends_only', show_top_plays: false },
    };
    show(FriendRoute);
    const note = await screen.findByText(/Only your friends see this page\./);
    expect(note).toHaveTextContent('this is what your server would send');
    expect(screen.getByText('Your plays are hidden')).toBeInTheDocument();
  });
});

describe('your profile', () => {
  const open = async () => {
    show(FriendsRoute);
    fireEvent.click(await screen.findByText('Your profile'));
  };

  it('a save metasync never got is not called saved', async () => {
    overview = { ...EMPTY, profile: OWN };
    answer = { ok: true, sent: false, message: 'that name is taken', code: 'handle_taken' };
    await open();
    fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));
    const line = await screen.findByRole('alert');
    expect(line).toHaveTextContent('Saved here, but not on MetaSync yet: that name is taken.');
  });

  it('the first save keeps its answer on the page', async () => {
    answer = { ok: true, sent: true };
    await open();
    fireEvent.click(screen.getByRole('switch', { name: 'Show my profile' }));
    overview = { ...EMPTY, profile: OWN };
    fireEvent.click(screen.getByRole('button', { name: 'Save profile' }));
    // the page has the saved profile now, and still says so
    expect(await screen.findByText('SS-AAAA-BBBB')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Saved.');
  });

  it("the household's plays can't be switched on as one's own", async () => {
    overview = { ...EMPTY, profile: OWN, listening: 'shared' };
    await open();
    const toggle = screen.getByRole('switch', { name: 'Show what I play most' });
    expect(toggle).toBeDisabled();
    expect(toggle).toHaveAttribute('aria-checked', 'false');
  });

  it('an unknown rank is left out', async () => {
    overview = { ...EMPTY, profile: OWN, baselines_telemetry: { obscurity_percentile: null } };
    await open();
    expect(screen.queryByText('You and everybody else')).toBeNull();
  });
});

describe("a friend's page", () => {
  it('removing a friend takes two clicks and goes by handle', async () => {
    overview = { ...EMPTY, profile: OWN, friends: [person('nightowl')] };
    show(FriendRoute);
    fireEvent.click(await screen.findByRole('button', { name: 'Remove friend' }));
    expect(sent).toHaveLength(0);
    fireEvent.click(screen.getByRole('button', { name: 'Really remove?' }));
    await waitFor(() => expect(said).toEqual(['@nightowl is no longer a friend.']));
    expect(sent[0].body).toEqual({ profile_id: 4, target_handle: 'nightowl' });
  });

  it('no blend without anything to blend', async () => {
    overview = { ...EMPTY, profile: OWN, friends: [person('nightowl')] };
    show(FriendRoute);
    expect(await screen.findByText('They keep their plays to themselves')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Make a blend' })).toBeNull();
  });
});
