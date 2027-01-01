/**
 * Quality > Movies and TV and Quality > YouTube (SETTINGS_PORT.md, video pass
 * V1; on the settings parts in settings-bic phase 3): the page read back,
 * loading when the video settings page is shown, every
 * edit saved to the profile on screen (the Default or a named one), the
 * custom formats, the kind defaults, YouTube Quality, and the video side's
 * save button.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { VideoQualitySections as Sections, YoutubeQuality } from './video-quality';
import { useVideoShown } from './video-shown';

/** both pills, as the Quality page has them */
function VideoQualitySections() {
  const shown = useVideoShown();
  return (
    <>
      <Sections />
      <YoutubeQuality shown={shown} />
    </>
  );
}

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;
const Q = '/api/video/downloads/quality';
let calls: Array<{ url: string; method: string; body?: unknown }>;
let answers: Record<string, unknown>;

const PROFILE = {
  tiers: [
    { key: 'bluray-1080p', enabled: true },
    { key: 'web-1080p', enabled: true },
    { key: 'hdtv-720p', enabled: false },
  ],
  cutoff_resolution: '1080p',
  rejects: ['cam'],
  prefer_codec: 'hevc',
  prefer_hdr: 'off',
  prefer_audio: 'any',
  audio_language_mode: 'prefer',
  audio_languages: ['fr'],
  max_movie_gb: 40,
  min_format_score: 5,
  format_scores: { '7': 50 },
};

beforeEach(() => {
  calls = [];
  answers = {
    [`GET ${Q}/profiles`]: {
      profiles: [
        { id: 0, name: 'Default', profile: PROFILE },
        { id: 3, name: 'Anime', profile: { ...PROFILE, prefer_codec: 'av1' } },
      ],
    },
    [`GET ${Q}/defaults`]: { movie: 0, show: 3 },
    [`GET ${Q}/formats`]: {
      formats: [{ id: 7, name: 'Trusted', include: ['FLUX'], exclude: [], score: 20 }],
    },
    'GET /api/video/downloads/youtube-quality': {
      max_resolution: '1440p',
      video_codec: 'vp9',
      container: 'mkv',
      prefer_60fps: true,
      allow_hdr: false,
    },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body = typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined;
      calls.push({ url, method, body });
      const key = `${method} ${url}`;
      const data =
        key in answers ? answers[key] : method === 'POST' ? (body ?? { success: true }) : null;
      return Promise.resolve({ ok: true, json: () => Promise.resolve(data) } as Response);
    }),
  );
  shell.showToast = vi.fn();
  shell.showConfirmDialog = vi.fn(() => Promise.resolve(true));
  document.body.removeAttribute('data-side');
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete shell.showToast;
  delete shell.showConfirmDialog;
});

const el = <T extends HTMLElement = HTMLInputElement>(id: string) =>
  document.getElementById(id) as T;
const q = <T extends HTMLElement = HTMLElement>(sel: string) => document.querySelector(sel) as T;
const tierRows = () => [...el('vq-tier-rows').querySelectorAll<HTMLElement>('li[data-id]')];
const on = (sel: string) =>
  q(sel).getAttribute('aria-checked') === 'true' || q(sel).getAttribute('aria-selected') === 'true';
const sent = (method: string, url: string) =>
  calls.filter((c) => c.method === method && c.url === url).map((c) => c.body);

async function shown() {
  act(() => {
    document.dispatchEvent(
      new CustomEvent('soulsync:video-page-shown', { detail: 'video-settings' }),
    );
  });
  await waitFor(() => expect(tierRows()).toHaveLength(3));
  await waitFor(() =>
    expect(el('vq-format-rows').querySelectorAll('[data-vq-fmt]')).toHaveLength(1),
  );
}

describe('the pages', () => {
  it('before the video settings page is shown: every control there, no colon', () => {
    const { container } = render(<VideoQualitySections />);
    for (const id of [
      'vq-profile-select',
      'vq-profile-name',
      'vq-cutoff',
      'vq-rejects',
      'vq-codec',
      'vq-hdr',
      'vq-audio',
      'vq-prefer-repack',
      'vq-lang-mode',
      'vq-untagged',
      'vq-multi',
      'vq-fallback',
      'vq-fallback-subs',
      'vq-lang-first',
      'vq-verify-langs',
      'vq-library',
      'vq-movie-size',
      'vq-episode-size',
      'vq-movie-pref',
      'vq-episode-pref',
      'vq-min-seeders',
      'vq-min-format-score',
      'yq-resolution',
      'yq-codec',
      'yq-container',
      'yq-60fps',
      'yq-hdr',
    ])
      expect(container.querySelectorAll(`#${id}`), id).toHaveLength(1);
    for (const l of container.querySelectorAll('label'))
      expect(l.textContent, l.textContent ?? '').not.toMatch(/:\s*$/);
    expect(container.textContent).not.toMatch(/—/);
  });
});

describe('Video Quality', () => {
  it('shows the Default profile once the video page is shown', async () => {
    render(<VideoQualitySections />);
    await shown();
    expect(tierRows().map((r) => r.dataset.id)).toEqual(['bluray-1080p', 'web-1080p', 'hdtv-720p']);
    expect(tierRows()[0].textContent).toContain('BluRay · 1080p');
    // a quality switched off says so, and its switch is off
    expect(tierRows()[2].textContent).toContain('Switched off');
    expect(q<HTMLInputElement>('[data-vq-tier-toggle="hdtv-720p"]').checked).toBe(false);
    expect(el<HTMLSelectElement>('vq-cutoff').value).toBe('1080p');
    expect(on('[data-vq-reject="cam"]')).toBe(true);
    expect(on('[data-vq-codec="hevc"]')).toBe(true);
    expect(el('vq-langs').closest('[hidden]')).toBeNull();
    expect(on('[data-vq-lang="fr"]')).toBe(true);
    expect(el('vq-movie-label').textContent).toBe('40 GB');
    expect(el('vq-seeders-label').textContent).toBe('At least 1 seeder');
    expect(q<HTMLSelectElement>('[data-vq-kind-default="show"]').value).toBe('3');
    expect(q('[data-vq-profile-name]').closest('[hidden]')).not.toBeNull();
    expect(q<HTMLInputElement>('[data-vq-fmt-f="override"]').value).toBe('50');
    expect(el('vq-min-format-score').value).toBe('5');
  });

  it('each edit saves the Default profile at once', async () => {
    render(<VideoQualitySections />);
    await shown();
    // the ladder is the order list: its row menu moves it
    fireEvent.click(screen.getByRole('button', { name: 'More for WEB-DL · 1080p' }));
    fireEvent.click(screen.getByRole('menuitem', { name: /^Move up/ }));
    expect(sent('POST', Q).at(-1)).toMatchObject({
      tiers: [
        { key: 'web-1080p', enabled: true },
        { key: 'bluray-1080p', enabled: true },
        { key: 'hdtv-720p', enabled: false },
      ],
    });
    fireEvent.click(q('[data-vq-reject="x264"]'));
    expect(sent('POST', Q).at(-1)).toMatchObject({ rejects: ['cam', 'x264'] });
    fireEvent.click(q('[data-vq-tier-toggle="hdtv-720p"]'));
    expect(sent('POST', Q).at(-1)).toMatchObject({
      tiers: [
        { key: 'web-1080p', enabled: true },
        { key: 'bluray-1080p', enabled: true },
        { key: 'hdtv-720p', enabled: true },
      ],
    });
    fireEvent.click(q('[data-vq-lang-mode="off"]'));
    expect(el('vq-langs').closest('[hidden]')).not.toBeNull();
    fireEvent.click(q('[data-vq-library="4k"]'));
    expect(sent('POST', Q).at(-1)).toMatchObject({ audio_language_mode: 'off', library: '4k' });
    expect(shell.showToast).not.toHaveBeenCalled();
  });

  // #2556: the language fallback policy, saved like the rest
  it('the language policy saves, and its subtitle language shows with the fallback', async () => {
    render(<VideoQualitySections />);
    await shown();
    expect(el('vq-fallback-subs').closest('[hidden]')).not.toBeNull();
    fireEvent.click(q('[data-vq-untagged="unknown"]'));
    expect(sent('POST', Q).at(-1)).toMatchObject({ untagged_audio: 'unknown' });
    fireEvent.click(q('[data-vq-multi="unknown"]'));
    expect(sent('POST', Q).at(-1)).toMatchObject({ multi_audio: 'unknown' });
    fireEvent.click(el('vq-fallback'));
    expect(sent('POST', Q).at(-1)).toMatchObject({ audio_fallback: true });
    expect(el('vq-fallback-subs').closest('[hidden]')).toBeNull();
    fireEvent.change(el('vq-fallback-subs'), { target: { value: 'de' } });
    expect(sent('POST', Q).at(-1)).toMatchObject({ fallback_subtitle_language: 'de' });
    fireEvent.click(el('vq-lang-first'));
    fireEvent.click(el('vq-verify-langs'));
    expect(sent('POST', Q).at(-1)).toMatchObject({ language_first: true, verify_languages: true });
  });

  it('a slider shows the drag, and saves on letting go', async () => {
    render(<VideoQualitySections />);
    await shown();
    const before = sent('POST', Q).length;
    // dragging is input events; the change event comes on letting go
    fireEvent.input(el('vq-episode-pref'), { target: { value: '2.5' } });
    expect(el('vq-episode-pref-label').textContent).toBe('Around 2.5 GB');
    expect(sent('POST', Q)).toHaveLength(before);
    // the browser's change event: the slider let go
    el('vq-episode-pref').dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor(() => expect(sent('POST', Q)).toHaveLength(before + 1));
    expect(sent('POST', Q).at(-1)).toMatchObject({ preferred_episode_gb: 2.5 });
  });

  it('a named profile saves through the profiles endpoint, with its name', async () => {
    render(<VideoQualitySections />);
    await shown();
    fireEvent.change(q('[data-vq-profile-select]'), { target: { value: '3' } });
    expect(on('[data-vq-codec="av1"]')).toBe(true);
    expect(q<HTMLInputElement>('[data-vq-profile-name]').value).toBe('Anime');
    expect(q('[data-vq-profile-delete]').closest('[hidden]')).toBeNull();
    fireEvent.click(q('[data-vq-hdr="prefer"]'));
    await waitFor(() => expect(sent('POST', `${Q}/profiles`)).toHaveLength(1));
    expect(sent('POST', `${Q}/profiles`)[0]).toMatchObject({
      id: 3,
      name: 'Anime',
      profile: { prefer_hdr: 'prefer', prefer_codec: 'av1' },
    });
    // Delete asks, then falls back to the Default
    answers[`DELETE ${Q}/profiles/3`] = { success: true };
    fireEvent.click(q('[data-vq-profile-delete]'));
    await waitFor(() => expect(calls.some((c) => c.method === 'DELETE')).toBe(true));
    expect(shell.showConfirmDialog).toHaveBeenCalledWith(
      expect.objectContaining({ title: 'Delete this quality profile?', destructive: true }),
    );
    await waitFor(() => expect(q<HTMLSelectElement>('[data-vq-profile-select]').value).toBe('0'));
  });

  it('a named profile says what it is for; the Default is always both (#2168)', async () => {
    answers[`PUT ${Q}/profiles/3/media-type`] = { success: true, id: 3, media_type: 'tv' };
    render(<VideoQualitySections />);
    await shown();
    expect(q('[data-vq-used-for]')).toBeNull();
    fireEvent.change(q('[data-vq-profile-select]'), { target: { value: '3' } });
    expect(on('[data-vq-used-for-pick="both"]')).toBe(true);
    fireEvent.click(q('[data-vq-used-for-pick="tv"]'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Offered only for TV', 'success'),
    );
    expect(sent('PUT', `${Q}/profiles/3/media-type`)[0]).toEqual({ media_type: 'tv' });
    expect(on('[data-vq-used-for-pick="tv"]')).toBe(true);
    answers[`PUT ${Q}/profiles/3/media-type`] = { success: true, id: 3, media_type: null };
    fireEvent.click(q('[data-vq-used-for-pick="both"]'));
    await waitFor(() =>
      expect(sent('PUT', `${Q}/profiles/3/media-type`)[1]).toEqual({ media_type: null }),
    );
  });

  it("a kind's default saves on its own and says so", async () => {
    answers[`POST ${Q}/defaults`] = { movie: 3, show: 3 };
    render(<VideoQualitySections />);
    await shown();
    fireEvent.change(q('[data-vq-kind-default="movie"]'), { target: { value: '3' } });
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('New movies use Anime', 'success'),
    );
    expect(sent('POST', `${Q}/defaults`)[0]).toEqual({ kind: 'movie', profile_id: 3 });
  });
});

describe('Custom Formats', () => {
  it('a field saves the format when left; the override is the profile', async () => {
    answers[`POST ${Q}/formats`] = {
      success: true,
      id: 7,
      name: 'Trusted+',
      include: ['FLUX'],
      exclude: [],
      score: 20,
    };
    render(<VideoQualitySections />);
    await shown();
    const name = q<HTMLInputElement>('[data-vq-fmt-f="name"]');
    fireEvent.input(name, { target: { value: 'Trusted+' } });
    name.dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor(() => expect(sent('POST', `${Q}/formats`)).toHaveLength(1));
    expect(sent('POST', `${Q}/formats`)[0]).toEqual({
      id: 7,
      name: 'Trusted+',
      include: ['FLUX'],
      exclude: [],
      score: 20,
    });
    const override = q<HTMLInputElement>('[data-vq-fmt-f="override"]');
    fireEvent.input(override, { target: { value: '' } });
    override.dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor(() => expect(sent('POST', Q).at(-1)).toMatchObject({ format_scores: {} }));
  });

  const pick = (id: string) => fireEvent.change(el('vq-profile-select'), { target: { value: id } });
  const override = () => q<HTMLInputElement>('[data-vq-fmt-f="override"]');
  async function editOverride(value: string) {
    fireEvent.input(override(), { target: { value } });
    await act(async () => {
      override().dispatchEvent(new Event('change', { bubbles: true }));
    });
  }
  const named = { ...PROFILE, prefer_codec: 'av1', format_scores: { '7': 50, '8': 9 } };
  function startWithDifferentProfiles() {
    answers[`GET ${Q}/profiles`] = {
      profiles: [
        { id: 0, name: 'Default', profile: { ...PROFILE, format_scores: {} } },
        { id: 3, name: '4K Movies', profile: named },
      ],
    };
    render(<VideoQualitySections />);
    return shown();
  }

  it('keeps each saved override when switching profiles', async () => {
    await startWithDifferentProfiles();
    pick('3');
    await editOverride('35');
    expect(sent('POST', `${Q}/profiles`).at(-1)).toMatchObject({
      id: 3,
      profile: { format_scores: { '7': 35 } },
    });
    pick('0');
    expect(override().value).toBe('');
    await editOverride('10');
    expect(sent('POST', Q).at(-1)).toMatchObject({ format_scores: { '7': 10 } });
    pick('3');
    expect(override().value).toBe('35');
    pick('0');
    expect(override().value).toBe('10');
    expect(q<HTMLInputElement>('[data-vq-fmt-f="score"]').value).toBe('20');
    expect(sent('POST', `${Q}/formats`)).toHaveLength(0);
  });

  it('does not load a delayed named-profile save into Default', async () => {
    const originalFetch = fetch;
    let finishSave!: (response: Response) => void;
    const delayedSave = new Promise<Response>((resolve) => {
      finishSave = resolve;
    });
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string, init?: RequestInit) =>
        url === `${Q}/profiles` && init?.method === 'POST' ? delayedSave : originalFetch(url, init),
      ),
    );
    await startWithDifferentProfiles();
    pick('3');
    await editOverride('35');
    pick('0');
    expect(override().value).toBe('');
    await act(async () => {
      finishSave({
        ok: true,
        json: async () => ({ id: 3, profile: { ...named, format_scores: { '7': 35, '8': 9 } } }),
      } as Response);
    });
    await editOverride('10');
    expect(sent('POST', Q).at(-1)).toMatchObject({ prefer_codec: 'hevc' });
    expect(sent('POST', Q).at(-1)).toHaveProperty('format_scores', { '7': 10 });
    pick('3');
    expect(override().value).toBe('35');
  });

  it('adds and deletes formats', async () => {
    answers[`POST ${Q}/formats`] = {
      success: true,
      id: 9,
      name: 'New format',
      include: ['REPLACE-ME'],
      exclude: [],
      score: 10,
    };
    answers[`DELETE ${Q}/formats/7`] = { success: true };
    render(<VideoQualitySections />);
    await shown();
    fireEvent.click(q('[data-vq-format-add]'));
    await waitFor(() =>
      expect(el('vq-format-rows').querySelectorAll('[data-vq-fmt]')).toHaveLength(2),
    );
    expect(sent('POST', `${Q}/formats`)[0]).toEqual({
      name: 'New format',
      include: ['REPLACE-ME'],
      score: 10,
    });
    fireEvent.click(q('[data-vq-fmt-del="7"]'));
    await waitFor(() =>
      expect(el('vq-format-rows').querySelectorAll('[data-vq-fmt]')).toHaveLength(1),
    );
  });
});

describe('YouTube Quality and the save button', () => {
  it('loads, saves each change, and the video side save button saves both profiles', async () => {
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() => expect(el<HTMLSelectElement>('yq-resolution').value).toBe('1440p'));
    expect(on('[data-yq-codec="vp9"]')).toBe(true);
    expect(el('yq-60fps').checked).toBe(true);
    fireEvent.click(q('[data-yq-container="mp4"]'));
    expect(sent('POST', '/api/video/downloads/youtube-quality').at(-1)).toMatchObject({
      container: 'mp4',
    });
    const before = calls.length;
    const button = document.createElement('button');
    button.id = 'save-settings';
    document.body.append(button);
    button.click();
    expect(calls.length).toBe(before);
    document.body.setAttribute('data-side', 'video');
    button.click();
    await waitFor(() => expect(calls.length).toBe(before + 2));
    expect(
      calls
        .slice(before)
        .map((c) => c.url)
        .sort(),
    ).toEqual([Q, '/api/video/downloads/youtube-quality']);
    button.remove();
  });
});

describe("sizes of anime's own", () => {
  const LIBS = 'GET /api/video/libraries/folders';
  const LIBRARY = { libraries: [{ id: 5, builtin: 'anime', usable: true }] };
  const TV = { max_episode_gb: 3, preferred_episode_gb: 2, max_season_pack_gb: 30 };
  const ids = ['vq-anime-size', 'vq-anime-pref', 'vq-anime-pack-max-size', 'vq-anime-pack-ep-avg'];
  const usedFor = (media_type: string | null, more: object = {}) => {
    answers[`GET ${Q}/profiles`] = {
      profiles: [{ id: 0, name: 'Default', media_type, profile: { ...PROFILE, ...TV, ...more } }],
    };
  };
  const offered = () => el('vq-anime-sizes') !== null;
  const episodeRows = (name: string) => screen.queryAllByText(name).length;

  it('is off, and switching it on starts anime from the TV numbers', async () => {
    answers[LIBS] = LIBRARY;
    usedFor(null);
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() => expect(offered()).toBe(true));
    expect(ids.map((id) => el(id))).toEqual([null, null, null, null]);
    fireEvent.click(el('vq-anime-sizes'));
    await waitFor(() =>
      expect(sent('POST', Q).at(-1)).toMatchObject({
        ...TV,
        anime_sizes: true,
        anime_max_episode_gb: 3,
        anime_preferred_episode_gb: 2,
        anime_max_season_pack_gb: 30,
        anime_max_season_pack_episode_gb: 0,
      }),
    );
    expect(ids.map((id) => el<HTMLInputElement>(id).value)).toEqual(['3', '2', '30', '0']);
    fireEvent.change(el('vq-anime-size'), { target: { value: '1' } });
    fireEvent(el('vq-anime-size'), new Event('change'));
    await waitFor(() =>
      expect(sent('POST', Q).at(-1)).toMatchObject({ max_episode_gb: 3, anime_max_episode_gb: 1 }),
    );
  });

  it("switching it off keeps anime's numbers for next time", async () => {
    answers[LIBS] = LIBRARY;
    usedFor(null, { anime_sizes: true, anime_max_episode_gb: 1 });
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() => expect(el<HTMLInputElement>('vq-anime-size')?.value).toBe('1'));
    fireEvent.click(el('vq-anime-sizes'));
    await waitFor(() =>
      expect(sent('POST', Q).at(-1)).toMatchObject({ anime_sizes: false, anime_max_episode_gb: 1 }),
    );
    expect(el('vq-anime-size')).toBeNull();
  });

  it('is not offered without an anime library, or on a movies profile', async () => {
    usedFor(null, { anime_sizes: true });
    const { unmount } = render(<VideoQualitySections />);
    await shown();
    expect(offered()).toBe(false);
    expect(el('vq-anime-size')).toBeNull();
    unmount();
    answers[LIBS] = LIBRARY;
    usedFor('movie', { anime_sizes: true });
    render(<VideoQualitySections />);
    await shown();
    await waitFor(() => expect(calls.some((c) => c.url === LIBS.slice(4))).toBe(true));
    expect(offered()).toBe(false);
    expect(el('vq-anime-size')).toBeNull();
  });

  it('a profile used only for anime says so, and has no switch', async () => {
    answers[LIBS] = LIBRARY;
    usedFor('anime', { anime_sizes: true, anime_max_episode_gb: 9 });
    render(<VideoQualitySections />);
    await shown();
    expect(offered()).toBe(false);
    expect(el('vq-anime-size')).toBeNull();
    expect([episodeRows('Anime episode'), episodeRows('TV episode')]).toEqual([2, 0]);
    expect(el<HTMLInputElement>('vq-episode-size').value).toBe('3');
  });
});
