/**
 * Quality > Movies and TV with an anime library (PR 5): a profile can be
 * used for anime, and anime's default (the Anime library card's own, and
 * Anime 4K's while that library is usable) is set from here through the
 * library route. New shows use never offers an anime-only profile. With no
 * anime library the page is as it was.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { VideoQualitySections } from './video-quality';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;
const Q = '/api/video/downloads/quality';
const LIBS = '/api/video/libraries/folders';
let calls: Array<{ url: string; method: string; body?: unknown }>;
let answers: Record<string, { status?: number; data: unknown }>;

const PROFILE = { tiers: [{ key: 'web-1080p', enabled: true }], cutoff_resolution: '1080p' };
const ANIME_CARD = { id: 5, kind: 'show', builtin: 'anime', usable: true, quality_profile_id: 4 };
const ANIME_4K_CARD = {
  id: 6,
  kind: 'show',
  builtin: 'anime4k',
  usable: false,
  quality_profile_id: 0,
};

function libraries(...cards: object[]) {
  answers[`GET ${LIBS}`] = {
    data: {
      libraries: [
        { id: 1, kind: 'show', builtin: 'main', usable: true, quality_profile_id: 0 },
        ...cards,
      ],
      genres: [],
    },
  };
}

beforeEach(() => {
  calls = [];
  answers = {
    [`GET ${Q}/profiles`]: {
      data: {
        profiles: [
          { id: 0, name: 'Default', profile: PROFILE, media_type: null },
          { id: 2, name: 'Movie 1080p', profile: PROFILE, media_type: 'movie' },
          { id: 3, name: 'TV 1080p', profile: PROFILE, media_type: 'tv' },
          { id: 4, name: 'Anime 1080p', profile: PROFILE, media_type: 'anime' },
          { id: 7, name: 'Everything', profile: PROFILE, media_type: null },
        ],
      },
    },
    [`GET ${Q}/defaults`]: { data: { movie: 2, show: 3 } },
    [`GET ${Q}/formats`]: { data: { formats: [] } },
  };
  libraries(ANIME_CARD, ANIME_4K_CARD);
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ url, method, body });
      const a = answers[`${method} ${url}`];
      const status = a?.status ?? 200;
      return Promise.resolve({
        ok: status < 400,
        status,
        json: () => Promise.resolve(a ? a.data : null),
      } as Response);
    }),
  );
  shell.showToast = vi.fn();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete shell.showToast;
});

const q = <T extends HTMLElement = HTMLElement>(sel: string) => document.querySelector(sel) as T;
const sent = (method: string, url: string) =>
  calls.filter((c) => c.method === method && c.url === url).map((c) => c.body);
const choices = (sel: string) =>
  [...q<HTMLSelectElement>(sel).options].map((o) => [o.value, o.textContent]);

async function shown() {
  act(() => {
    document.dispatchEvent(
      new CustomEvent('soulsync:video-page-shown', { detail: 'video-settings' }),
    );
  });
  await waitFor(() => expect(q('[data-vq-kind-default="show"]')).not.toBeNull());
  await waitFor(() => expect(sent('GET', LIBS).length).toBeGreaterThan(0));
}

async function editing(id: number) {
  fireEvent.change(q('[data-vq-profile-select]'), { target: { value: String(id) } });
  await waitFor(() => expect(q('[data-vq-used-for]')).not.toBeNull());
}

describe('Used for: Anime', () => {
  it('is offered while there is an anime library, and saves', async () => {
    answers[`PUT ${Q}/profiles/7/media-type`] = {
      data: { success: true, id: 7, media_type: 'anime' },
    };
    render(<VideoQualitySections />);
    await shown();
    await editing(7);
    await waitFor(() => expect(q('[data-vq-used-for-pick="anime"]')).not.toBeNull());
    expect(document.body.textContent).toContain('for anime, Anime, TV and Both');
    fireEvent.click(q('[data-vq-used-for-pick="anime"]'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Offered only for anime', 'success'),
    );
    expect(sent('PUT', `${Q}/profiles/7/media-type`)[0]).toEqual({ media_type: 'anime' });
  });

  it('is not offered with no anime library', async () => {
    libraries();
    render(<VideoQualitySections />);
    await shown();
    await editing(7);
    expect(q('[data-vq-used-for-pick="tv"]')).not.toBeNull();
    expect(q('[data-vq-used-for-pick="anime"]')).toBeNull();
    expect(document.body.textContent).not.toContain('for anime');
  });

  it('says anime takes TV and Both profiles while there is an anime library, and only then', async () => {
    for (const [id, type] of [
      [4, null],
      [7, 'tv'],
    ] as const) {
      answers[`PUT ${Q}/profiles/${id}/media-type`] = {
        data: { success: true, id, media_type: type },
      };
    }
    const view = render(<VideoQualitySections />);
    await shown();
    await editing(4);
    fireEvent.click(q('[data-vq-used-for-pick="both"]'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Offered for movies, TV and anime', 'success'),
    );
    await editing(7);
    fireEvent.click(q('[data-vq-used-for-pick="tv"]'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Offered for TV and anime', 'success'),
    );
    view.unmount();

    libraries();
    vi.mocked(shell.showToast as () => void).mockClear();
    render(<VideoQualitySections />);
    await shown();
    await editing(4);
    fireEvent.click(q('[data-vq-used-for-pick="both"]'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Offered for movies and TV', 'success'),
    );
    await editing(7);
    fireEvent.click(q('[data-vq-used-for-pick="tv"]'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Offered only for TV', 'success'),
    );
    expect(shell.showToast).not.toHaveBeenCalledWith(expect.stringContaining('anime'), 'success');
  });

  it('stays shown for a profile already on anime after the anime folder goes', async () => {
    libraries();
    render(<VideoQualitySections />);
    await shown();
    await editing(4);
    expect(q('[data-vq-used-for-pick="anime"]')).not.toBeNull();
  });
});

describe('New anime use', () => {
  it("reads the Anime card's default and offers anime, TV and both profiles", async () => {
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() => expect(q('[data-vq-kind-default="anime"]')).not.toBeNull());
    expect(q<HTMLSelectElement>('[data-vq-kind-default="anime"]').value).toBe('4');
    expect(choices('[data-vq-kind-default="anime"]')).toEqual([
      ['0', 'Default for new shows'],
      ['3', 'TV 1080p'],
      ['4', 'Anime 1080p'],
      ['7', 'Everything'],
    ]);
    // Anime 4K's row waits for that library to be usable
    expect(q('[data-vq-kind-default="anime4k"]')).toBeNull();
  });

  it('saves through the library route and says so', async () => {
    answers[`PUT ${LIBS}/5`] = {
      data: { success: true, library: { ...ANIME_CARD, quality_profile_id: 7 } },
    };
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() => expect(q('[data-vq-kind-default="anime"]')).not.toBeNull());
    fireEvent.change(q('[data-vq-kind-default="anime"]'), { target: { value: '7' } });
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('New anime use Everything', 'success'),
    );
    expect(sent('PUT', `${LIBS}/5`)[0]).toEqual({ quality_profile_id: 7 });
    expect(q<HTMLSelectElement>('[data-vq-kind-default="anime"]').value).toBe('7');
    // the shows default is a different setting: untouched
    expect(sent('POST', `${Q}/defaults`)).toHaveLength(0);
  });

  it('a saved default tells the Library tab, a refused one does not', async () => {
    const heard: unknown[] = [];
    const hear = (e: Event) => heard.push((e as CustomEvent).detail);
    document.addEventListener('soulsync:video-library-saved', hear);
    try {
      answers[`PUT ${LIBS}/5`] = {
        data: { success: true, library: { ...ANIME_CARD, quality_profile_id: 7 } },
      };
      render(<VideoQualitySections />);
      await shown();
      await waitFor(() => expect(q('[data-vq-kind-default="anime"]')).not.toBeNull());
      fireEvent.change(q('[data-vq-kind-default="anime"]'), { target: { value: '7' } });
      await waitFor(() => expect(heard).toEqual([{ id: 5 }]));
      answers[`PUT ${LIBS}/5`] = {
        status: 400,
        data: { success: false, error: 'No such quality profile' },
      };
      fireEvent.change(q('[data-vq-kind-default="anime"]'), { target: { value: '3' } });
      await waitFor(() =>
        expect(shell.showToast).toHaveBeenCalledWith('No such quality profile', 'error'),
      );
      expect(heard).toEqual([{ id: 5 }]);
    } finally {
      document.removeEventListener('soulsync:video-library-saved', hear);
    }
  });

  it('a refused save says why and reads the card again', async () => {
    answers[`PUT ${LIBS}/5`] = {
      status: 400,
      data: { success: false, error: 'No such quality profile' },
    };
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() => expect(q('[data-vq-kind-default="anime"]')).not.toBeNull());
    const reads = sent('GET', LIBS).length;
    fireEvent.change(q('[data-vq-kind-default="anime"]'), { target: { value: '3' } });
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('No such quality profile', 'error'),
    );
    await waitFor(() => expect(sent('GET', LIBS)).toHaveLength(reads + 1));
  });

  it('Anime 4K gets its own row while that library is usable', async () => {
    libraries(ANIME_CARD, { ...ANIME_4K_CARD, usable: true });
    answers[`PUT ${LIBS}/6`] = {
      data: { success: true, library: { ...ANIME_4K_CARD, usable: true, quality_profile_id: 4 } },
    };
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() => expect(q('[data-vq-kind-default="anime4k"]')).not.toBeNull());
    expect(q<HTMLSelectElement>('[data-vq-kind-default="anime4k"]').value).toBe('0');
    fireEvent.change(q('[data-vq-kind-default="anime4k"]'), { target: { value: '4' } });
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('New 4K anime use Anime 1080p', 'success'),
    );
    expect(sent('PUT', `${LIBS}/6`)[0]).toEqual({ quality_profile_id: 4 });
  });

  it('is not there with no anime library', async () => {
    libraries();
    render(<VideoQualitySections />);
    await shown();
    expect(q('[data-vq-kind-default="anime"]')).toBeNull();
    expect(q('[data-vq-kind-default="anime4k"]')).toBeNull();
  });
});

describe('New shows use', () => {
  it('never lists an anime-only profile', async () => {
    render(<VideoQualitySections />);
    await shown();
    const shows = choices('[data-vq-kind-default="show"]').map(([v]) => v);
    expect(shows).toEqual(['0', '2', '3', '7']);
    // movies as before: every profile
    expect(choices('[data-vq-kind-default="movie"]').map(([v]) => v)).toEqual([
      '0',
      '2',
      '3',
      '4',
      '7',
    ]);
  });

  it('keeps an anime-only profile already set there listed', async () => {
    answers[`GET ${Q}/defaults`] = { data: { movie: 0, show: 4 } };
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() =>
      expect(q<HTMLSelectElement>('[data-vq-kind-default="show"]').value).toBe('4'),
    );
  });
});
