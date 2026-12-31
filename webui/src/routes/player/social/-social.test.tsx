import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { useSyncExternalStore } from 'react';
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
    useSearch: () => useSyncExternalStore(onSearch, () => search),
  }),
  useNavigate: () => (to: { search: typeof search }) => {
    search = to.search;
    for (const tell of searching) tell();
  },
  useRouteContext: () => ({ shell: { profile: { profileId: 4 } } }),
  Link: ({ to, children, 'aria-label': label }: Record<string, never>) => (
    <a href={to} aria-label={label}>
      {children}
    </a>
  ),
}));
const said: string[] = [];
let search: { tab?: 'profile' | 'messages' } = {};
const searching = new Set<() => void>();
const onSearch = (tell: () => void) => {
  searching.add(tell);
  return () => void searching.delete(tell);
};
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
  template_id: 'midnight',
  accent: null,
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
let unread: { on: boolean; unread: number };

beforeEach(() => {
  said.length = 0;
  sent.length = 0;
  allowed = true;
  search = {};
  answer = { ok: true };
  unread = { on: false, unread: 0 };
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
    http.get('/api/social/messages/unread', () => HttpResponse.json(unread)),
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

  it('somebody waiting for an answer comes before everybody else', async () => {
    overview = {
      ...EMPTY,
      profile: OWN,
      friends: [person('owl')],
      incoming: [{ friendship_id: 'f1', profile: person('new'), created_at: '' }],
    };
    show(FriendsRoute);
    const accept = await screen.findByRole('button', { name: 'Accept' });
    const friend = screen.getByText('@owl');
    expect(accept.compareDocumentPosition(friend)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
  });

  it('writing to a friend is offered when both of you have messages on', async () => {
    unread = { on: true, unread: 0 };
    overview = {
      ...EMPTY,
      profile: OWN,
      friends: [person('owl', { enc_public_key: 'abc' }), person('quiet')],
      household: [person('kitchen', { enc_public_key: 'abc' })],
    };
    overview.profile = { ...OWN, enc_public_key: 'abc' } as typeof overview.profile;
    show(FriendsRoute);
    expect(await screen.findByRole('link', { name: 'Message OWL' })).toHaveAttribute(
      'href',
      '/player/social/messages/owl',
    );
    // not somebody without them, not this house, and not yourself
    expect(screen.getAllByRole('link', { name: /^Message / })).toHaveLength(1);
  });

  it('nobody is offered it while your own messages are off', async () => {
    overview = {
      ...EMPTY,
      profile: OWN,
      friends: [person('owl', { enc_public_key: 'abc' })],
    };
    show(FriendsRoute);
    await screen.findByText('@owl');
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole('link', { name: 'Message OWL' })).toBeNull();
  });

  it('without metasync there is no word of messages', async () => {
    overview = { ...EMPTY, configured: false };
    show(FriendsRoute);
    await screen.findByText('Friends on other servers need MetaSync');
    expect(screen.queryByRole('tab', { name: /Messages/ })).toBeNull();
  });

  it("you can't ask yourself: your own name in a search leads to your page", async () => {
    overview = { ...EMPTY, profile: OWN };
    server.use(
      http.get('/api/social/search', () =>
        HttpResponse.json({
          success: true,
          results: [
            { ...person('me'), you: true },
            { ...person('meeple'), you: false },
          ],
        }),
      ),
    );
    show(FriendsRoute);
    fireEvent.change(await screen.findByLabelText('Search by name'), { target: { value: 'me' } });
    expect(await screen.findByText('This is you')).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'See your page' })).toHaveAttribute(
      'href',
      '/player/social/me',
    );
    // one button for the search, one for a friend code: none for yourself
    expect(screen.getAllByRole('button', { name: 'Send request' })).toHaveLength(2);
    expect(screen.getByText('@meeple')).toBeInTheDocument();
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
    expect(await screen.findByRole('link', { name: 'View public profile' })).toHaveAttribute(
      'href',
      '/player/social/me',
    );
  });

  it('is not offered while nothing is shown to anybody', async () => {
    overview = { ...EMPTY, profile: { ...OWN, enabled: false } };
    search = { tab: 'profile' };
    show(FriendsRoute);
    await screen.findByRole('button', { name: 'Save changes' });
    expect(screen.queryByRole('link', { name: 'View public profile' })).toBeNull();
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
    expect(screen.getByRole('link', { name: 'Edit profile' })).toBeInTheDocument();
    expect(screen.getAllByText('Band').length).toBeGreaterThan(0);
    expect(screen.getByRole('region', { name: 'Artists you play most' })).toBeInTheDocument();
    for (const name of ['Make a blend', 'Add friend'])
      expect(screen.queryByRole('button', { name })).toBeNull();
    // nor how close you are to yourself
    expect(screen.queryByRole('region', { name: 'Taste compatibility' })).toBeNull();
    expect(screen.queryByText(/% match|You both play/)).toBeNull();
  });

  it('says when MetaSync is away, and why plays are missing', async () => {
    view = {
      ...view,
      own: { ...own, on_metasync: false, visibility: 'friends_only', show_top_plays: false },
    };
    show(FriendRoute);
    const note = await screen.findByText(/Only your friends see this page\./);
    expect(note).toHaveTextContent('this is what your server would send');
    expect(note).not.toHaveTextContent('the look you picked');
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
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    const line = await screen.findByRole('alert');
    expect(line).toHaveTextContent('Saved here, but not on MetaSync yet: that name is taken.');
  });

  it('the first save keeps its answer on the page', async () => {
    answer = { ok: true, sent: true };
    await open();
    fireEvent.click(screen.getByRole('switch', { name: 'Show my profile' }));
    overview = { ...EMPTY, profile: OWN };
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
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

describe('how your page looks', () => {
  const open = async () => {
    overview = { ...EMPTY, profile: { ...OWN, template_id: 'paper' } };
    search = { tab: 'profile' };
    show(FriendsRoute);
    await screen.findByRole('radiogroup', { name: 'Profile template' });
  };
  const preview = () => screen.getByRole('group', { name: 'Preview of your page' });

  it('shows at once and is only kept with a save', async () => {
    await open();
    expect(screen.getByRole('radio', { name: 'Paper' })).toBeChecked();
    expect(preview()).toHaveAttribute('data-template', 'paper');
    fireEvent.click(screen.getByRole('radio', { name: 'Neon Nights' }));
    fireEvent.click(screen.getByRole('radio', { name: 'Pink' }));
    expect(preview()).toHaveAttribute('data-template', 'neon_nights');
    expect(preview().style.getPropertyValue('--accent')).toBe('rgb(255, 122, 182)');
    expect(sent).toHaveLength(0);

    answer = { ok: true, sent: true };
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].body).toMatchObject({ template_id: 'neon_nights', accent: 'pink' });
    expect(await screen.findByRole('status')).toHaveTextContent('Saved.');
  });

  it('goes back with Discard', async () => {
    await open();
    expect(screen.queryByRole('button', { name: 'Discard' })).toBeNull();
    fireEvent.click(screen.getByRole('radio', { name: 'Midnight' }));
    expect(screen.getByText('You have changes that aren’t saved.')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(preview()).toHaveAttribute('data-template', 'paper');
    expect(sent).toHaveLength(0);
  });

  it('is not lost on the way to the other tab and back', async () => {
    await open();
    fireEvent.click(screen.getByRole('radio', { name: 'Sunset Vinyl' }));
    fireEvent.click(screen.getByRole('tab', { name: 'Friends' }));
    fireEvent.click(screen.getByRole('tab', { name: 'Your profile' }));
    expect(preview()).toHaveAttribute('data-template', 'sunset_vinyl');
  });

  it('says when others can’t see it yet', async () => {
    await open();
    answer = { ok: true, sent: true, look_waits: true };
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }));
    expect(await screen.findByRole('status')).toHaveTextContent(
      'MetaSync doesn’t know page looks yet',
    );
  });

  it('mono takes no colour', async () => {
    await open();
    fireEvent.click(screen.getByRole('radio', { name: 'Mono' }));
    expect(screen.getByRole('radio', { name: 'Pink' })).toBeDisabled();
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

  const artist = (name: string, n: number) => ({ name, play_count: n, artist_id: null });
  const song = {
    position: 1,
    title: 'Harbor Lights',
    artist: 'Glass Harbor',
    album: 'Lighthouse Hours',
    duration_ms: 200_000,
    play_count: 9,
    image_url: null,
    album_id: 5,
    artist_id: 6,
    track_id: 7,
    unplayable: null,
  };
  const page = (more: object, profile: object = {}) => {
    view = {
      ...view,
      ...more,
      profile: { ...view.profile, ...profile } as SocialView['profile'],
    };
    overview = { ...EMPTY, profile: OWN, friends: [person('nightowl')] };
    show(FriendRoute);
  };

  it('wears the look they picked, and midnight for one nobody knows', async () => {
    page({}, { template_id: 'sunset_vinyl', accent: 'nonsense' });
    const name = await screen.findByRole('heading', { level: 1, name: 'NIGHTOWL' });
    expect(name.closest('[data-template]')).toHaveAttribute('data-template', 'sunset_vinyl');
  });

  it('an unknown look is midnight', async () => {
    page({}, { template_id: '<b>', accent: 'url(//e.x)' });
    const name = await screen.findByRole('heading', { level: 1, name: 'NIGHTOWL' });
    const dressed = name.closest('[data-template]') as HTMLElement;
    expect(dressed).toHaveAttribute('data-template', 'midnight');
    expect(dressed.getAttribute('style')).not.toContain('e.x');
  });

  it('who you share is a list you can go through, twelve at first', async () => {
    const shared = Array.from({ length: 15 }, (_, i) => ({
      name: `Band ${i + 1}`,
      mine: 20 - i,
      theirs: 30 - i,
      artist_id: i ? null : 3,
    }));
    page({
      shared,
      shared_genres: ['dream pop'],
      taste_match: 81.6,
      taste_breakdown: { per_period: { period_30d: { artist_overlap: 0.5 } } },
    });
    const taste = within(await screen.findByRole('region', { name: 'Taste compatibility' }));
    expect(taste.getByRole('img', { name: '82% match' })).toBeInTheDocument();
    expect(taste.getAllByRole('listitem')).toHaveLength(12);
    expect(taste.getByRole('link', { name: /Band 1/ })).toHaveAttribute(
      'href',
      '/player/music/artist/3',
    );
    fireEvent.click(taste.getByRole('button', { name: 'Show all 15' }));
    expect(taste.getAllByRole('listitem')).toHaveLength(15);
    // and the short version up top
    expect(screen.getByText('You both play Band 1, Band 2 and Band 3.')).toBeInTheDocument();
  });

  it('the month and the half year are one switch, and only when there are both', async () => {
    const stats_snapshot = {
      period_30d: { play_count: 1, top_artists: [artist('Now', 3)], top_tracks: [song] },
      period_6m: { play_count: 40, top_artists: [artist('Then', 30)] },
      top_albums: [{ title: 'Lighthouse Hours', artist: 'Glass Harbor', play_count: 2 }],
    };
    page({}, { stats_snapshot });
    const songs = within(await screen.findByRole('region', { name: 'Songs they play most' }));
    expect(songs.getByText('Harbor Lights')).toBeInTheDocument();
    expect(songs.getByText('9 plays')).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Albums they play most' })).toBeInTheDocument();
    fireEvent.click(screen.getByRole('tab', { name: 'Last 6 months' }));
    expect(screen.getByRole('region', { name: 'Artists they play most' })).toHaveTextContent(
      'Then',
    );
    expect(screen.queryByRole('region', { name: 'Songs they play most' })).toBeNull();
  });

  it('somebody away for a month shows the half year, without a switch', async () => {
    const stats_snapshot = {
      period_30d: { top_artists: [] },
      period_6m: { top_artists: [artist('Then', 30)] },
    };
    page({}, { stats_snapshot });
    expect(await screen.findByRole('region', { name: 'Artists they play most' })).toHaveTextContent(
      'Then',
    );
    expect(screen.queryByRole('tablist', { name: 'How far back' })).toBeNull();
  });

  it('what they play right now is a card, and gone once it is old', async () => {
    const presence = {
      track_title: 'Harbor Lights',
      artist_name: 'Glass Harbor',
      paused: false,
      updated_at: Date.now() / 1000 - 10,
      duration_ms: 200_000,
      position_ms: 50_000,
      song,
    };
    page({}, { presence });
    const now = within(await screen.findByRole('region', { name: 'Now playing' }));
    expect(now.getByText(/^1:0\d$/)).toBeInTheDocument();
    expect(now.getByRole('button', { name: 'Play it too' })).toBeInTheDocument();
  });

  it('an old one says nothing', async () => {
    page(
      {},
      {
        presence: {
          track_title: 'Harbor Lights',
          artist_name: 'Glass Harbor',
          paused: false,
          updated_at: Date.now() / 1000 - 3600,
        },
      },
    );
    await screen.findByRole('heading', { level: 1 });
    expect(screen.queryByRole('region', { name: 'Now playing' })).toBeNull();
    expect(screen.queryByText(/Listening to/)).toBeNull();
  });
});
