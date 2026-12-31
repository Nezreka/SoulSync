/**
 * The video side's API Configuration (SETTINGS_PORT.md, video pass V3a): the
 * markup it replaced, the keys loaded each time the video settings page is
 * shown, a key saved when left and a switch at once (only what changed,
 * #3173), the Test buttons, and a card opened from its tile (moved
 * in by its wrapper and still heard there).
 */

import { act, cleanup, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { serviceActions, servicesModel, ServicesPart } from './connections-services';
import { VideoApiGroup } from './connections-video-api';
import { testVideoServices, videoKeys } from './video-keys';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;
let calls: Array<{ url: string; method: string; body?: Record<string, unknown> }>;
let answers: Record<string, unknown>;

beforeEach(() => {
  videoKeys.reset();
  servicesModel.reset();
  calls = [];
  answers = {
    'GET /api/video/enrichment/config': {
      tmdb_api_key: 'tmdb-k',
      tvdb_api_key: 'tvdb-k',
      anilist_enabled: false,
      billboard_autoplay: true,
    },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body =
        typeof init?.body === 'string'
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : undefined;
      calls.push({ url, method, body });
      const data = answers[`${method} ${url}`] ?? { success: true };
      return Promise.resolve({ ok: true, json: () => Promise.resolve(data) } as Response);
    }),
  );
  shell.showToast = vi.fn();
  shell.landPendingSettingsSave = vi.fn();
});

afterEach(() => {
  cleanup();
  document.body.innerHTML = '';
  act(() => servicesModel.reset());
  vi.unstubAllGlobals();
  delete shell.showToast;
  delete shell.landPendingSettingsSave;
});

const el = (id: string) => document.getElementById(id) as HTMLInputElement;
const posts = () =>
  calls
    .filter((c) => c.method === 'POST' && c.url === '/api/video/enrichment/config')
    .map((c) => c.body!);
function shown() {
  act(() => {
    document.dispatchEvent(
      new CustomEvent('soulsync:video-page-shown', { detail: 'video-settings' }),
    );
  });
}

describe('the video API Configuration', () => {
  it('every card and its key or switches, on the parts; its Test for the sheet', () => {
    const { container } = render(<VideoApiGroup />);
    expect(
      [...container.querySelectorAll('[data-video-service]')].map((f) =>
        f.getAttribute('data-video-service'),
      ),
    ).toEqual([
      'tmdb',
      'tvdb',
      'omdb',
      'fanart',
      'opensubtitles',
      'subdl',
      'subsource',
      'trakt',
      'mdblist',
      'nokey',
      'ytextras',
    ]);
    for (const k of [
      'tmdb',
      'tvdb',
      'omdb',
      'fanart',
      'opensubtitles',
      'subdl',
      'subsource',
      'trakt',
      'mdblist',
    ])
      expect(el(`${k}-api-key`), k).not.toBeNull();
    for (const k of ['tvmaze', 'anilist', 'wikidata', 'ryd', 'sponsorblock', 'dearrow'])
      expect(el(`video-${k}-enabled`), k).not.toBeNull();
    const frames = [...container.querySelectorAll<HTMLElement>('[data-video-service]')];
    // each says what its Test tests, and gives the sheet that Test
    expect(frames.every((f) => f.dataset.videoTestService)).toBe(true);
    expect(frames.every((f) => serviceActions.get(`video:${f.dataset.videoService}`)?.test)).toBe(
      true,
    );
    // no Test of their own: the sheet's foot has the one
    expect(container.querySelector('.form-group, .test-button')).toBeNull();
    expect(
      [...container.querySelectorAll('button')].filter((b) => /test/i.test(b.textContent ?? '')),
    ).toEqual([]);
    for (const l of container.querySelectorAll('label')) expect(l.textContent).not.toMatch(/:\s*$/);
    // TMDB and TVDB say they are required
    expect(
      frames.filter((f) => f.hasAttribute('data-svc-required')).map((f) => f.dataset.videoService),
    ).toEqual(['tmdb', 'tvdb']);
  });

  it('loads each time the video settings page is shown', async () => {
    render(<VideoApiGroup />);
    expect(el('video-anilist-enabled').checked).toBe(true);
    shown();
    await waitFor(() => expect(el('tmdb-api-key').value).toBe('tmdb-k'));
    expect(el('tvdb-api-key').value).toBe('tvdb-k');
    expect(el('video-anilist-enabled').checked).toBe(false);
    // a key the config does not name keeps what the field held
    expect(el('video-ryd-enabled').checked).toBe(true);
    shown();
    await waitFor(() =>
      expect(calls.filter((c) => c.url === '/api/video/enrichment/config')).toHaveLength(2),
    );
  });

  it('a key saves when left, a switch at once, and only what changed', async () => {
    render(<VideoApiGroup />);
    fireEvent.input(el('omdb-api-key'), { target: { value: 'om' } });
    expect(posts()).toHaveLength(0);
    el('omdb-api-key').dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor(() => expect(posts()).toHaveLength(1));
    // nothing was read yet: the other keys are blank here, not on the server
    expect(posts()[0]).toEqual({ omdb_api_key: 'om' });
    expect(shell.showToast).toHaveBeenCalledWith('API keys saved', 'success');
    fireEvent.click(el('video-dearrow-enabled'));
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(posts()[1]).toEqual({ dearrow_enabled: false });
  });

  it('a key emptied by hand is cleared, one emptied before it was read is not', async () => {
    render(<VideoApiGroup />);
    act(() => videoKeys.type('tmdb', 'x'));
    act(() => videoKeys.type('tmdb', ''));
    await act(() => videoKeys.save());
    expect(posts()).toEqual([]);
    shown();
    await waitFor(() => expect(el('tmdb-api-key').value).toBe('tmdb-k'));
    act(() => videoKeys.type('tmdb', ''));
    await act(() => videoKeys.save());
    expect(posts()).toEqual([{ tmdb_api_key: '' }]);
  });

  it('a load leaves a key alone that is typed and not saved yet', async () => {
    render(<VideoApiGroup />);
    act(() => videoKeys.type('tvdb', 'new'));
    shown();
    await waitFor(() => expect(el('tmdb-api-key').value).toBe('tmdb-k'));
    expect(el('tvdb-api-key').value).toBe('new');
    await act(() => videoKeys.save());
    expect(posts()).toEqual([{ tvdb_api_key: 'new' }]);
  });

  it('a switch flipped twice while the first save is on its way ends as it stands', async () => {
    render(<VideoApiGroup />);
    fireEvent.click(el('video-dearrow-enabled'));
    fireEvent.click(el('video-dearrow-enabled'));
    await waitFor(() => expect(posts()).toHaveLength(2));
    expect(posts()).toEqual([{ dearrow_enabled: false }, { dearrow_enabled: true }]);
  });

  it('Test saves quietly, then tests; a keyless card tests only what is on', async () => {
    answers['POST /api/video/enrichment/tmdb/test'] = { success: true, message: 'TMDB ok' };
    answers['POST /api/video/enrichment/wikidata/test'] = { success: false, error: 'down' };
    render(<VideoApiGroup />);
    void serviceActions.get('video:tmdb')!.test!();
    await waitFor(() => expect(shell.showToast).toHaveBeenCalledWith('TMDB ok', 'success'));
    expect(shell.showToast).not.toHaveBeenCalledWith('API keys saved', 'success');
    fireEvent.click(el('video-anilist-enabled'));
    await act(() => testVideoServices('tvmaze,anilist,wikidata'));
    const tested = calls.filter((c) => c.url.endsWith('/test')).map((c) => c.url);
    expect(tested).toEqual([
      '/api/video/enrichment/tmdb/test',
      '/api/video/enrichment/tvmaze/test',
      '/api/video/enrichment/wikidata/test',
    ]);
    expect(shell.showToast).toHaveBeenCalledWith('Failed: Wikidata: down', 'error');
    for (const k of ['ryd', 'sponsorblock', 'dearrow']) fireEvent.click(el(`video-${k}-enabled`));
    await act(() => testVideoServices('ryd,sponsorblock,dearrow'));
    expect(shell.showToast).toHaveBeenCalledWith(
      'Nothing to test, all of these are switched off',
      'info',
    );
  });

  it('the video side save button posts a changed key quietly', async () => {
    render(<VideoApiGroup />);
    act(() => videoKeys.type('omdb', 'om'));
    const button = document.createElement('button');
    button.id = 'save-settings';
    document.body.append(button);
    document.body.setAttribute('data-side', 'video');
    fireEvent.click(button);
    await waitFor(() => expect(posts()).toEqual([{ omdb_api_key: 'om' }]));
    expect(shell.showToast).not.toHaveBeenCalledWith('API keys saved', 'success');
    // nothing changed since: Save has nothing to send
    fireEvent.click(button);
    await act(() => new Promise((done) => setTimeout(done, 20)));
    expect(posts()).toHaveLength(1);
    button.remove();
    document.body.removeAttribute('data-side');
  });

  it('a tile opens its card in the modal, still heard there, and puts it back', async () => {
    const root = document.createElement('div');
    root.id = 'settings-page';
    root.innerHTML = `
      <div data-stg-react="connections" data-stg-part="services" style="display: contents"></div>
      <div data-stg-react="connections" data-stg-part="api-video" style="display: contents"></div>`;
    document.body.append(root);
    render(<ServicesPart />, {
      container: root.querySelector<HTMLElement>('[data-stg-part="services"]')!,
    });
    render(<VideoApiGroup />, {
      container: root.querySelector<HTMLElement>('[data-stg-part="api-video"]')!,
    });
    act(() => servicesModel.switchKind('video'));
    // no key loaded yet: TMDB is required, and says so in words
    expect(document.querySelector('[data-service-tile="tmdb"] [data-tone]')!.textContent).toBe(
      'Required: no key yet',
    );
    fireEvent.click(document.querySelector('[data-service-tile="trakt"]')!);
    const frame = document.querySelector<HTMLElement>('[data-video-service="trakt"]')!;
    expect(frame.closest('#svc-modal-body')).not.toBeNull();
    fireEvent.input(el('trakt-api-key'), { target: { value: 'tr' } });
    el('trakt-api-key').dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor(() => expect(posts().at(-1)?.trakt_api_key).toBe('tr'));
    fireEvent.click(document.querySelector('#service-config-modal button[aria-label="Close"]')!);
    const group = root.querySelector('[data-svc-legacy]')!;
    expect(frame.closest('[data-svc-legacy]')).toBe(group);
    // back in page order
    expect(
      [...group.querySelectorAll('[data-video-service]')].map((f) =>
        f.getAttribute('data-video-service'),
      ),
    ).toEqual([
      'tmdb',
      'tvdb',
      'omdb',
      'fanart',
      'opensubtitles',
      'subdl',
      'subsource',
      'trakt',
      'mdblist',
      'nokey',
      'ytextras',
    ]);
  });
});
