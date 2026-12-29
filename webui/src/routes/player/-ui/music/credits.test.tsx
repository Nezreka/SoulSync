/** who made a record: the album's credits and reviews, one person's page, and picard */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const server = vi.hoisted(() => ({
  answers: {} as Record<string, unknown>,
  posted: [] as { url: string; json: unknown }[],
  admin: true,
}));
vi.mock('@/app/api-client', () => {
  const answer = (url: string) => {
    if (!(url in server.answers)) throw new Error(`no answer for ${url}`);
    return server.answers[url];
  };
  return {
    apiClient: {
      get: async (url: string) => answer(url),
      post: async (url: string, options: { json: unknown }) => {
        server.posted.push({ url, json: options.json });
        return answer(url);
      },
    },
    readJson: async (call: Promise<unknown>) => call,
  };
});
vi.mock('@/platform/shell/my-permissions', async (orig) => ({
  ...(await orig<typeof import('@/platform/shell/my-permissions')>()),
  useMyPermissions: () => ({ isAdmin: server.admin }),
  usePermOn: () => true,
}));
vi.mock('@tanstack/react-router', async (orig) => ({
  ...(await orig<typeof import('@tanstack/react-router')>()),
  createFileRoute: () => (opts: Record<string, unknown>) => ({
    options: opts,
    useParams: () => ({ mbid: 'm1' }),
  }),
  Link: ({ to, params, children }: { to: string; params: object; children: React.ReactNode }) => (
    <a href={Object.entries(params ?? {}).reduce((t, [k, v]) => t.replace(`$${k}`, String(v)), to)}>
      {children}
    </a>
  ),
}));
vi.mock('../kit', async (orig) => ({
  ...(await orig<typeof import('../kit')>()),
  PlayerLink: ({ href, children }: { href: string; children: React.ReactNode }) => (
    <a href={href}>{children}</a>
  ),
  CardRail: ({ cards }: { cards: { key: string; title: string; href: string }[] }) => (
    <>
      {cards.map((x) => (
        <a key={x.key} href={x.href}>
          {x.title}
        </a>
      ))}
    </>
  ),
}));
vi.mock('../sections', () => ({ useSections: () => ({ music: true }) }));
vi.mock('./track-list', () => ({
  TrackList: ({ rows, onPlay }: { rows: { title: string }[]; onPlay: (i: number) => void }) => (
    <>
      {rows.map((r, i) => (
        <button key={r.title} type="button" onClick={() => onPlay(i)}>
          {r.title}
        </button>
      ))}
    </>
  ),
}));
const player = vi.hoisted(() => ({ playItems: vi.fn(), toggleShuffle: vi.fn() }));
vi.mock('../playback/use-player', () => ({
  playItems: player.playItems,
  getEngine: () => ({ toggleShuffle: player.toggleShuffle }),
}));

import { Route } from '../../music/credit.$mbid';
import { creditWords, LinerNotes, OutsideReviews } from './credits';
import { openInPicard, PicardHost, withPort } from './picard-sheet';

const show = (ui: React.ReactNode) =>
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      {ui}
    </QueryClientProvider>,
  );
const person = (n: number, tracks: string[] = [], roles = ['producer']) => ({
  mbid: `m${n}`,
  name: `Person ${n}`,
  roles,
  tracks,
});
const NOTES = 'player/music/albums/9/liner-notes';
const nothing = { samples: [], sampled_by: [], remixes: [], remix_of: [] };

beforeEach(() => {
  server.answers = {};
  server.posted = [];
  server.admin = true;
  localStorage.clear();
  vi.clearAllMocks();
});

describe('creditWords', () => {
  it('says what they did and on how much of the album', () => {
    expect(creditWords(person(1), 12)).toBe('producer');
    expect(creditWords(person(1, ['Airbag'], ['guitar', 'piano']), 12)).toBe(
      'guitar, piano · Airbag',
    );
    expect(creditWords(person(1, ['a', 'b', 'c']), 12)).toBe('producer · 3 songs');
    expect(creditWords(person(1, ['a', 'b']), 2)).toBe('producer');
  });
});

describe('the credits under an album', () => {
  it('links every person, folds a long list and opens a sample you own', async () => {
    server.answers[NOTES] = {
      credits: [
        { group: 'produced', people: [person(1)] },
        { group: 'performed', people: Array.from({ length: 11 }, (_, i) => person(i + 2)) },
      ],
      relations: {
        ...nothing,
        sampled_by: [
          {
            recording_mbid: 'r1',
            title: 'Yours',
            artist: 'A',
            track: 'x',
            track_id: 5,
            album_id: 6,
          },
          { recording_mbid: 'r2', title: 'Theirs', artist: 'B', track: 'x' },
        ],
      },
    };
    show(<LinerNotes albumId={9} title="Blue" songCount={10} />);
    expect((await screen.findByText('Person 1')).closest('a')).toHaveAttribute(
      'href',
      '/player/music/credit/m1',
    );
    expect(screen.getByText('Produced by')).toBeInTheDocument();
    expect(screen.queryByText('Person 12')).toBeNull();
    fireEvent.click(screen.getByText('3 more'));
    expect(screen.getByText('Person 12')).toBeInTheDocument();
    expect(screen.getByText('Yours · A').closest('a')).toHaveAttribute(
      'href',
      '/player/music/album/6?track=5',
    );
    expect(screen.getByText('Theirs · B').closest('a')).toBeNull();
  });

  it('shows nothing when musicbrainz has nothing', async () => {
    server.answers[NOTES] = { credits: [], relations: nothing };
    const { container } = show(<LinerNotes albumId={9} title="Blue" songCount={10} />);
    await act(async () => {});
    expect(container).toBeEmptyDOMElement();
  });

  it('offers picard to admins alone', async () => {
    server.admin = false;
    server.answers[NOTES] = {
      credits: [{ group: 'written', people: [person(1)] }],
      relations: nothing,
    };
    show(<LinerNotes albumId={9} title="Blue" songCount={10} />);
    await screen.findByText('Person 1');
    expect(screen.queryByText('Open in Picard')).toBeNull();
  });
});

describe('reviews from critiquebrainz', () => {
  it('name who wrote them, where and under which licence', async () => {
    server.answers['player/music/critiquebrainz'] = {
      reviews: [
        {
          id: 'r1',
          rating: 5,
          text: 'Great.',
          url: 'https://critiquebrainz.org/review/r1',
          author: 'Jon',
          source: 'BBC',
          licence: 'CC BY-SA 3.0',
          licence_url: 'https://creativecommons.org/licenses/by-sa/3.0/',
        },
      ],
      total: 1,
      rating: 4.5,
      ratings: 2,
      write_url: 'https://critiquebrainz.org/review/write/artist/x/',
    };
    show(<OutsideReviews kind="artist" id={4} />);
    expect(await screen.findByText('Jon, BBC')).toBeInTheDocument();
    expect(screen.getByText('4.5/5')).toBeInTheDocument();
    expect(screen.getByText('CC BY-SA 3.0')).toHaveAttribute(
      'href',
      'https://creativecommons.org/licenses/by-sa/3.0/',
    );
  });
});

describe("one person's page", () => {
  const Page = (Route as unknown as { options: { component: React.ComponentType } }).options
    .component;
  const song = (id: number, title: string) => ({
    track_id: id,
    title,
    artist: 'Radiohead',
    album: 'OK Computer',
    album_id: 1,
    artwork: '',
    duration_ms: 200000,
    roles: ['producer'],
  });

  it('plays your songs once each and lists the rest', async () => {
    server.answers['player/music/credits/m1'] = {
      mbid: 'm1',
      name: 'Nigel Godrich',
      about: 'producer',
      country: 'GB',
      artist_id: 12,
      groups: [
        {
          group: 'produced',
          total: 500,
          songs: [song(1, 'Airbag'), song(2, 'Lucky')],
          albums: [{ album_id: 1, title: 'OK Computer', artist: 'Radiohead', roles: [] }],
          more: [{ kind: 'recording', mbid: 'x', title: 'Lost Cause', artist: 'Beck', roles: [] }],
        },
        { group: 'mixed', total: 1, songs: [song(1, 'Airbag')], albums: [], more: [] },
      ],
    };
    show(<Page />);
    expect(await screen.findByText('Nigel Godrich')).toBeInTheDocument();
    expect(screen.getByText('2 songs in your library')).toBeInTheDocument();
    expect(screen.getByText('Their own music')).toHaveAttribute('href', '/player/music/artist/12');
    expect(screen.getByText('Not in your library (1 of 497)')).toBeInTheDocument();
    fireEvent.click(screen.getByText('Lucky'));
    expect(player.playItems.mock.calls[0][0].map((x: { id: string }) => x.id)).toEqual(['1', '2']);
    expect(player.playItems.mock.calls[0][1]).toBe(1);
    fireEvent.click(screen.getByRole('button', { name: 'Play' }));
    expect(player.playItems.mock.calls[1][0]).toHaveLength(2);
  });

  it('asks again when musicbrainz was down', async () => {
    show(<Page />);
    const again = await screen.findByRole('button', { name: 'Try again' });
    server.answers['player/music/credits/m1'] = {
      mbid: 'm1',
      name: 'Nigel Godrich',
      about: '',
      country: '',
      artist_id: null,
      groups: [],
    };
    fireEvent.click(again);
    expect(await screen.findByText('Nigel Godrich')).toBeInTheDocument();
  });
});

describe('open in picard', () => {
  it('hands over the page for the picard on this computer, with its port', async () => {
    server.answers['player/music/picard/open'] = {
      opened: false,
      port: 8000,
      links: ['https://musicbrainz.org/release/abc?tport=8000'],
    };
    show(<PicardHost />);
    act(() => openInPicard({ title: 'Blue', album_id: 9 }));
    const sheet = await screen.findByRole('dialog', { name: 'Open in Picard' });
    const link = await within(sheet).findByText('Open on MusicBrainz');
    expect(link).toHaveAttribute('href', 'https://musicbrainz.org/release/abc?tport=8000');
    fireEvent.change(within(sheet).getByLabelText("Picard's port"), { target: { value: '8123' } });
    expect(link).toHaveAttribute('href', 'https://musicbrainz.org/release/abc?tport=8123');
    expect(localStorage.getItem('soulsync:picard-port')).toBe('8123');
    expect(server.posted).toEqual([
      { url: 'player/music/picard/open', json: { album_id: 9, port: 8000 } },
    ]);
  });

  it('says so when it opened, and when there is nothing to open', async () => {
    server.answers['player/music/picard/open'] = { opened: true, port: 8000, links: ['x'] };
    const { unmount } = show(<PicardHost />);
    act(() => openInPicard({ title: 'Song', track_ids: [3] }));
    expect(await screen.findByText("It's open in Picard.")).toBeInTheDocument();
    unmount();
    server.answers['player/music/picard/open'] = { opened: false, port: 8000, links: [] };
    show(<PicardHost />);
    act(() => openInPicard({ title: 'Other', album_id: 1 }));
    await waitFor(() =>
      expect(screen.getByText(/MusicBrainz doesn't know this one yet/)).toBeInTheDocument(),
    );
  });

  it('changes only the port', () => {
    expect(withPort('https://musicbrainz.org/release/a?tport=8000', 9)).toBe(
      'https://musicbrainz.org/release/a?tport=9',
    );
  });
});
