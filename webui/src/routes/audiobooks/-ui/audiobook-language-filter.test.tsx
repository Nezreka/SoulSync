import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { AudiobookItem, AudiobookSearchResult } from '../-audiobooks.types';

import { searchAudiobooks } from '../-audiobooks.api';
import { matchesLanguage, recallLanguage } from './audiobook-language';
import { AudiobooksBrowsePage } from './audiobooks-page';

vi.mock('@tanstack/react-router', () => ({
  Link: ({ children, className }: { children: React.ReactNode; className?: string }) => (
    <a className={className}>{children}</a>
  ),
  useSearch: () => ({ q: 'hail mary' }),
  useNavigate: () => vi.fn(),
}));

const profile = vi.hoisted(() => ({ id: 7 }));

vi.mock('@/platform/shell/bridge', () => ({
  getShellProfileContext: () => ({ profileId: profile.id }),
}));

vi.mock('@/platform/shell/my-permissions', () => ({
  useMyPermissions: () => ({ isAdmin: false }),
  usePermMode: () => 'view',
}));

vi.mock('./audiobook-context', () => ({
  useAudiobookContext: () => ({ wishlistCounts: { total: 0 } }),
}));

vi.mock('./audiobook-card', () => ({
  AudiobookCard: ({ book }: { book: AudiobookItem }) => <div data-testid="card">{book.title}</div>,
}));

vi.mock('./audiobook-people-row', () => ({ AudiobookPeopleRow: () => null }));
vi.mock('./audiobook-back-button', () => ({ AudiobookBackButton: () => null }));
vi.mock('./audiobook-genre-nav', () => ({ AudiobookGenreNav: () => null }));

vi.mock('../-audiobooks.api', () => ({
  fetchAudiobookHome: vi.fn(async () => ({ hero: null, shelves: [] })),
  fetchCategories: vi.fn(async () => []),
  fetchBrowse: vi.fn(async () => []),
  searchAudiobooks: vi.fn(),
}));

function book(asin: string, title: string, key: string): AudiobookItem {
  return {
    asin,
    title,
    subtitle: '',
    authors: [],
    narrators: [],
    author_names: [],
    narrator_names: [],
    series: [],
    publisher: '',
    summary: '',
    short_summary: '',
    runtime_formatted: '',
    genres: [],
    language: key,
    language_key: key,
    format_type: 'unabridged',
    is_adult: false,
    source: 'audible',
  };
}

// the server answers the same mixed set whatever is asked, so what the grid
// shows is down to the page's own filter
const MIXED: AudiobookSearchResult = {
  results: [
    book('E1', 'Project Hail Mary', 'en'),
    book('G1', 'Der Astronaut', 'de'),
    book('S1', 'Proyecto Hail Mary', 'es'),
    book('G2', 'Der Marsianer', 'de'),
  ],
  source: 'audible',
  languages: [
    { key: 'de', label: 'German', count: 2 },
    { key: 'en', label: 'English', count: 1 },
    { key: 'es', label: 'Spanish', count: 1 },
  ],
  languageApplies: true,
  storefront: 'us',
  languageStorefronts: [],
  complete: true,
};

const search = vi.mocked(searchAudiobooks);

function titles(): string[] {
  return screen.queryAllByTestId('card').map((node) => node.textContent ?? '');
}

function languageGroup() {
  return within(screen.getByRole('group', { name: 'Language' }));
}

beforeEach(() => {
  profile.id = 7;
  window.localStorage.clear();
  search.mockReset();
  search.mockResolvedValue(MIXED);
});

afterEach(() => {
  window.localStorage.clear();
});

describe('audiobook search language filter', () => {
  it('lists Any and the languages present, with their counts', async () => {
    render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(4));
    const pills = languageGroup().getAllByRole('button');
    expect(pills.map((pill) => pill.textContent)).toEqual([
      'Any',
      'German2',
      'English1',
      'Spanish1',
    ]);
    expect(languageGroup().getByRole('button', { name: 'Any' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('filters the results by each book’s language and asks the server for it', async () => {
    render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(4));
    fireEvent.click(languageGroup().getByRole('button', { name: /German/ }));
    await waitFor(() => expect(titles()).toEqual(['Der Astronaut', 'Der Marsianer']));
    expect(search).toHaveBeenLastCalledWith('hail mary', 'keywords', 40, 'de');
    expect(screen.getByText('2 results')).toBeInTheDocument();
  });

  it('remembers the choice for this profile and uses it on the next visit', async () => {
    const first = render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(4));
    fireEvent.click(languageGroup().getByRole('button', { name: /Spanish/ }));
    await waitFor(() => expect(titles()).toEqual(['Proyecto Hail Mary']));
    expect(recallLanguage()).toBe('es');
    first.unmount();

    render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toEqual(['Proyecto Hail Mary']));
    expect(search).toHaveBeenLastCalledWith('hail mary', 'keywords', 40, 'es');
  });

  it('Any clears the filter and forgets the choice', async () => {
    window.localStorage.setItem(
      'soulsync.audiobooks.searchLanguage.v1',
      JSON.stringify({ 'profile:7': 'de' }),
    );
    render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(2));
    fireEvent.click(languageGroup().getByRole('button', { name: 'Any' }));
    await waitFor(() => expect(titles()).toHaveLength(4));
    expect(search).toHaveBeenCalledWith('hail mary', 'keywords', 40, '');
    expect(recallLanguage()).toBe('');
  });

  it('a language the results lack can be picked from More languages', async () => {
    render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(4));
    fireEvent.change(screen.getByRole('combobox', { name: 'More languages' }), {
      target: { value: 'fr' },
    });
    await waitFor(() => expect(search).toHaveBeenLastCalledWith('hail mary', 'keywords', 40, 'fr'));
    expect(await screen.findByText('Nothing in this language')).toBeInTheDocument();
  });

  it('points at the storefront that sells a language the current one does not', async () => {
    search.mockResolvedValue({ ...MIXED, languageStorefronts: ['de'] });
    window.localStorage.setItem(
      'soulsync.audiobooks.searchLanguage.v1',
      JSON.stringify({ 'profile:7': 'de' }),
    );
    render(<AudiobooksBrowsePage />);
    expect(await screen.findByText(/sold on Audible Germany/)).toBeInTheDocument();
  });

  it('leaves Apple results alone and says the filter is off', async () => {
    search.mockResolvedValue({
      ...MIXED,
      results: [{ ...book('A1', 'Apple Book', ''), source: 'apple' }],
      source: 'apple',
      languages: [{ key: 'de', label: 'German', count: 0 }],
      languageApplies: false,
    });
    window.localStorage.setItem(
      'soulsync.audiobooks.searchLanguage.v1',
      JSON.stringify({ 'profile:7': 'de' }),
    );
    render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toEqual(['Apple Book']));
    expect(screen.getByText(/language filter is off/)).toBeInTheDocument();
  });
});

describe('audiobook search language filter, server side', () => {
  it('shows what the server kept for the language it was asked for', async () => {
    // a server that filters: the deeper read finds a German book the Any
    // search never returned, and the page shows it
    search.mockImplementation(async (_q, _type, _limit, language = '') =>
      language === 'de'
        ? {
            ...MIXED,
            results: [book('G1', 'Der Astronaut', 'de'), book('G9', 'Tief im Katalog', 'de')],
            languages: [
              { key: 'en', label: 'English', count: 9 },
              { key: 'de', label: 'German', count: 2 },
            ],
          }
        : MIXED,
    );
    render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(4));
    fireEvent.click(languageGroup().getByRole('button', { name: /German/ }));
    await waitFor(() => expect(titles()).toEqual(['Der Astronaut', 'Tief im Katalog']));
  });

  it('says the catalogue was only partly read instead of nothing in this language', async () => {
    search.mockResolvedValue({ ...MIXED, results: [], complete: false });
    window.localStorage.setItem(
      'soulsync.audiobooks.searchLanguage.v1',
      JSON.stringify({ 'profile:7': 'fr' }),
    );
    render(<AudiobooksBrowsePage />);
    expect(await screen.findByText('Couldn’t read the whole catalogue')).toBeInTheDocument();
    expect(screen.queryByText('Nothing in this language')).not.toBeInTheDocument();
  });

  it('keeps a separate saved language for each profile', async () => {
    const first = render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(4));
    fireEvent.click(languageGroup().getByRole('button', { name: /German/ }));
    await waitFor(() => expect(recallLanguage()).toBe('de'));
    first.unmount();

    profile.id = 8;
    expect(recallLanguage()).toBe('');
    const second = render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(4));
    expect(search).toHaveBeenCalledWith('hail mary', 'keywords', 40, '');
    fireEvent.click(languageGroup().getByRole('button', { name: /Spanish/ }));
    await waitFor(() => expect(recallLanguage()).toBe('es'));
    second.unmount();

    profile.id = 7;
    expect(recallLanguage()).toBe('de');
  });
});

describe('audiobook search language counts under Any', () => {
  it('paints from one page at once, then fills in the counts for the whole window', async () => {
    let answerWindow: (value: AudiobookSearchResult) => void = () => undefined;
    search.mockImplementation(async (_q, _type, _limit, _language = '', facets = false) =>
      facets
        ? new Promise<AudiobookSearchResult>((resolve) => {
            answerWindow = resolve;
          })
        : MIXED,
    );
    render(<AudiobooksBrowsePage />);
    // the first page is on screen while the window is still out
    await waitFor(() => expect(titles()).toHaveLength(4));
    expect(search).toHaveBeenNthCalledWith(1, 'hail mary', 'keywords', 40, '');
    expect(search).toHaveBeenNthCalledWith(2, 'hail mary', 'keywords', 40, '', true);
    expect(languageGroup().getByRole('button', { name: /German/ }).textContent).toBe('German2');

    answerWindow({
      ...MIXED,
      languages: [
        { key: 'en', label: 'English', count: 120 },
        { key: 'de', label: 'German', count: 12 },
      ],
    });
    await waitFor(() =>
      expect(languageGroup().getByRole('button', { name: /German/ }).textContent).toBe('German12'),
    );
    // the cards are still the first page's
    expect(titles()).toHaveLength(4);
  });

  it('a chosen language asks once, with no separate counts request', async () => {
    window.localStorage.setItem(
      'soulsync.audiobooks.searchLanguage.v1',
      JSON.stringify({ 'profile:7': 'de' }),
    );
    render(<AudiobooksBrowsePage />);
    await waitFor(() => expect(titles()).toHaveLength(2));
    expect(search).toHaveBeenCalledTimes(1);
  });
});

describe('matchesLanguage', () => {
  it('a regional edition counts as the bare language, not the reverse', () => {
    expect(matchesLanguage('pt-br', 'pt')).toBe(true);
    expect(matchesLanguage('pt', 'pt-br')).toBe(false);
    expect(matchesLanguage('', 'en')).toBe(false);
    expect(matchesLanguage('de', '')).toBe(true);
  });
});
