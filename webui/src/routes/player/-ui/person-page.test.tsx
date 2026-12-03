/**
 * the person page: the local half draws first (up next, collaborators,
 * follow) while tmdb is still answering, then the rest fills in: photos,
 * stills, links out, department tabs, the request menu on titles you
 * don't own, and the follow button calling the follow route.
 */

import type { ReactNode } from 'react';

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { Person, PersonLibrary } from '../-player.types';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children }: { children: unknown }) => children,
  createFileRoute: () => (options: { component: unknown }) => ({
    options,
    useParams: () => ({ personId: '287' }),
  }),
}));

vi.mock('./sections', () => ({
  useSections: () => ({ video: true, movies: true, tv: true }),
}));

const state: { person: Person | null; library: PersonLibrary; tmdbWait: boolean } = {
  person: null,
  library: null as unknown as PersonLibrary,
  tmdbWait: false,
};
const follow = vi.fn(async (_id: number, on: boolean) => on);
const request = vi.fn(async () => ({ state: 'got' as const }));

vi.mock('../-player.api', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../-player.api')>()),
  playerSettingsQuery: () => ({
    queryKey: ['player', 'settings-test'],
    queryFn: () => Promise.resolve({ settings: {} }),
  }),
  personQuery: (id: number) => ({
    queryKey: ['player', 'person', id],
    queryFn: () =>
      state.tmdbWait ? new Promise<Person>(() => undefined) : Promise.resolve(state.person),
    retry: false,
  }),
  personLibraryQuery: (id: number) => ({
    queryKey: ['player', 'person-library', id],
    queryFn: () => Promise.resolve(state.library),
    retry: false,
  }),
  requestOptionsQuery: () => ({
    queryKey: ['player', 'request-options'],
    queryFn: () => Promise.resolve({ movie: 'download', show: 'ask' }),
  }),
  followPerson: (...a: [number, boolean]) => follow(...a),
  requestTitle: (...a: unknown[]) => request(...(a as [])),
}));

import { Route } from '../person.$personId';

const library = (): PersonLibrary => ({
  name: 'Brad Pitt',
  photo: 'https://image.tmdb.org/t/p/w185/p.jpg',
  titles: [{ kind: 'movie', library_id: 7, title: 'Fight Club', year: 1999 }],
  up_next: [
    {
      kind: 'movie',
      library_id: 8,
      title: 'Seven',
      year: 1995,
      watch: { state: 'started', progress: 0.5, playable: true },
    },
  ],
  collaborators: [{ tmdb_id: 7467, name: 'David Fincher', shared: 3, job: 'Director' }],
  following: false,
  can_follow: true,
});

const person = (): Person => ({
  name: 'Brad Pitt',
  known_for: 'Acting',
  birthday: '1963-12-18',
  place_of_birth: 'Shawnee, Oklahoma, USA',
  biography: 'First line.\nSecond line.',
  photos: [
    { thumb: 'https://image.tmdb.org/a.jpg', full: 'https://image.tmdb.org/a.jpg' },
    { thumb: 'https://image.tmdb.org/b.jpg', full: 'https://image.tmdb.org/b.jpg' },
  ],
  stills: [
    {
      thumb: 'https://image.tmdb.org/s.jpg',
      full: 'https://image.tmdb.org/s.jpg',
      kind: 'movie',
      tmdb_id: 550,
      title: 'Fight Club',
    },
  ],
  links: [{ site: 'imdb', label: 'IMDb', url: 'https://www.imdb.com/name/nm0000093' }],
  credits: [
    {
      kind: 'movie',
      tmdb_id: 550,
      title: 'Fight Club',
      year: '1999',
      date: '1999-10-15',
      department: 'Acting',
      role: 'Tyler',
      jobs: [
        { department: 'Acting', role: 'Tyler' },
        { department: 'Production', role: 'Producer' },
      ],
      rating: 8.4,
      votes: 30000,
      library_id: 7,
    },
    {
      kind: 'movie',
      tmdb_id: 60308,
      title: 'Moneyball',
      year: '2011',
      date: '2011-09-22',
      department: 'Production',
      role: 'Producer',
      jobs: [{ department: 'Production', role: 'Producer' }],
      rating: 7.2,
      votes: 5000,
    },
    {
      kind: 'movie',
      tmdb_id: 9,
      title: 'Later',
      year: '2099',
      date: '2099-01-01',
      department: 'Acting',
      upcoming: true,
    },
  ],
});

function renderPage() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const Page = (Route as unknown as { options: { component: () => ReactNode } }).options.component;
  return render(
    <QueryClientProvider client={client}>
      <Page />
    </QueryClientProvider>,
  );
}

beforeEach(() => {
  state.person = person();
  state.library = library();
  state.tmdbWait = false;
  follow.mockClear();
  request.mockClear();
});

describe('person page', () => {
  it('draws the local half while tmdb is still answering', async () => {
    state.tmdbWait = true;
    renderPage();
    expect(await screen.findByText('Up next for you')).toBeTruthy();
    expect(screen.getByText('Seven')).toBeTruthy();
    expect(screen.getByText('Works often with')).toBeTruthy();
    expect(screen.getByText('Director · 3 together')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Follow' })).toBeTruthy();
    expect(screen.queryByText('Filmography')).toBeNull();
  });

  it('fills in photos, stills, links, career and department tabs', async () => {
    renderPage();
    expect(await screen.findByText('Filmography')).toBeTruthy();
    expect(screen.getByText('Photos (2)')).toBeTruthy();
    expect(screen.getByText('In their films')).toBeTruthy();
    expect(screen.getByRole('link', { name: 'IMDb' }).getAttribute('href')).toBe(
      'https://www.imdb.com/name/nm0000093',
    );
    expect(screen.getByText('Fight Club (8.4)')).toBeTruthy();
    expect(screen.getByRole('tab', { name: 'Production 2' })).toBeTruthy();
    expect(screen.getAllByText(/Coming .*2099/).length).toBeGreaterThan(0);
    const film = screen.getByRole('region', { name: 'Filmography' });
    expect(within(film).getAllByText('Later').length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole('tab', { name: 'Production 2' }));
    expect(within(film).queryAllByText('Later')).toHaveLength(0);
    // the tab names the job they did in it
    expect(within(film).getAllByText('1999 · Producer').length).toBeGreaterThan(0);
  });

  it('follows through the follow route and says so', async () => {
    renderPage();
    fireEvent.click(await screen.findByRole('button', { name: 'Follow' }));
    await waitFor(() => expect(follow).toHaveBeenCalledWith(287, true, expect.anything()));
    expect(await screen.findByRole('button', { name: 'Following' })).toBeTruthy();
  });

  it('hides follow from a profile that may not', async () => {
    state.library = { ...library(), can_follow: false };
    renderPage();
    await screen.findByText('Filmography');
    expect(screen.queryByRole('button', { name: 'Follow' })).toBeNull();
  });

  it('still shows what you have when tmdb has nothing', async () => {
    state.person = null;
    renderPage();
    expect(await screen.findByText('Up next for you')).toBeTruthy();
    expect(screen.getByText('Brad Pitt')).toBeTruthy();
  });
});
