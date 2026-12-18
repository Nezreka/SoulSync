/**
 * What was Library > Video Preferences (settings-bic phase 4): autoplay and
 * the region on Appearance, "Video pages" (read from the enrichment config,
 * saved together), and Monitor Specials on Downloads > Behaviour, Video (read
 * from the video downloads config, posted alone).
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createSettingsStore } from '../settings-store';
import { AppearanceTab } from './appearance-tab';
import { MonitorSpecialsRow, VideoPagesCard, VideoTitlesCard } from './library-video-prefs';
import { videoDownloads } from './video-downloads';
import { videoPrefs } from './video-prefs';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;
let calls: Array<{ url: string; method: string; body?: Record<string, unknown> }>;
let answers: Record<string, unknown>;

beforeEach(() => {
  videoPrefs.reset();
  videoDownloads.reset();
  calls = [];
  answers = {
    'GET /api/video/enrichment/config': {
      billboard_autoplay: true,
      watch_region: 'JP',
      tmdb_api_key: 'k',
    },
    'GET /api/video/downloads/config': { monitor_specials: false, movies_path: '/m' },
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
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete shell.showToast;
  document.body.removeAttribute('data-side');
});

const el = (id: string) => document.getElementById(id) as HTMLInputElement;
const section = () =>
  render(
    <>
      <VideoPagesCard />
      <VideoTitlesCard />
      <MonitorSpecialsRow />
    </>,
  );
const posts = (url: string) =>
  calls.filter((c) => c.method === 'POST' && c.url === url).map((c) => c.body);

describe('Video pages and Monitor Specials', () => {
  it('Appearance draws the video pages card, on the video side only', () => {
    const store = createSettingsStore({ post: () => Promise.resolve({ success: true }) });
    render(<AppearanceTab store={store} part="page" opened={0} active={false} />);
    // settings-bic phase 5: a card of the Appearance page
    expect(el('video-watch-region').closest('[data-stg-new="appearance"]')).not.toBeNull();
    const card = el('video-watch-region').closest('[data-video-only]')!;
    expect(card.textContent).toContain('Video pages');
    // which title the library shows moved to Library > Naming (#2407)
    expect(el('video-library-title')).toBeNull();
  });

  it('reads both configs the first time the Library tab is shown', async () => {
    section();
    expect(el('video-monitor-specials').checked).toBe(true);
    act(() => {
      document.dispatchEvent(new CustomEvent('soulsync:library-settings-shown'));
    });
    await waitFor(() => expect(el('video-watch-region').value).toBe('JP'));
    expect(el('video-billboard-autoplay').checked).toBe(true);
    await waitFor(() => expect(el('video-monitor-specials').checked).toBe(false));
  });

  it('autoplay and the region save together, with a toast', async () => {
    section();
    fireEvent.change(el('video-watch-region'), { target: { value: 'DE' } });
    await waitFor(() => expect(posts('/api/video/enrichment/config')).toHaveLength(1));
    expect(posts('/api/video/enrichment/config')[0]).toEqual({
      billboard_autoplay: false,
      watch_region: 'DE',
    });
    fireEvent.click(el('video-billboard-autoplay'));
    await waitFor(() => expect(posts('/api/video/enrichment/config')).toHaveLength(2));
    expect(posts('/api/video/enrichment/config')[1]).toEqual({
      billboard_autoplay: true,
      watch_region: 'DE',
    });
    expect(shell.showToast).toHaveBeenCalledWith('Preferences saved', 'success');
  });

  it('which title the library shows (#2367): read first, then saved with the rest', async () => {
    answers['GET /api/video/enrichment/config'] = {
      billboard_autoplay: false,
      watch_region: 'US',
      library_title: 'FR',
    };
    section();
    // unread, it can't post a default over what was saved
    expect(el('video-library-title').disabled).toBe(true);
    await act(() => videoPrefs.load());
    expect(el('video-library-title').value).toBe('FR');
    fireEvent.change(el('video-library-title'), { target: { value: 'original' } });
    await waitFor(() => expect(posts('/api/video/enrichment/config')).toHaveLength(1));
    expect(posts('/api/video/enrichment/config')[0]).toEqual({
      billboard_autoplay: false,
      watch_region: 'US',
      library_title: 'original',
    });
  });

  it('Monitor Specials posts its one key to the downloads config', async () => {
    section();
    await act(() => videoDownloads.load());
    fireEvent.click(el('video-monitor-specials'));
    await waitFor(() => expect(posts('/api/video/downloads/config')).toHaveLength(1));
    expect(posts('/api/video/downloads/config')[0]).toEqual({ monitor_specials: true });
    expect(el('video-monitor-specials').checked).toBe(true);
    expect(shell.showToast).toHaveBeenCalledWith('Specials monitored', 'success');
  });

  it('the video side save button posts the preferences quietly', async () => {
    section();
    const button = document.createElement('button');
    button.id = 'save-settings';
    document.body.append(button);
    document.body.setAttribute('data-side', 'video');
    fireEvent.click(button);
    await waitFor(() => expect(posts('/api/video/enrichment/config')).toHaveLength(1));
    expect(shell.showToast).not.toHaveBeenCalledWith('Preferences saved', 'success');
    button.remove();
  });

  it('reverts Monitor Specials and toasts an error when the server returns 500 or 400', async () => {
    section();
    await act(() => videoDownloads.load());
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 500,
          json: () => Promise.resolve({}),
        } as Response),
      ),
    );
    fireEvent.click(el('video-monitor-specials'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Could not save Monitor Specials', 'error'),
    );
    expect(shell.showToast).not.toHaveBeenCalledWith('Specials monitored', 'success');
    expect(el('video-monitor-specials').checked).toBe(false);
    expect(videoDownloads.get().config?.monitor_specials).toBe(false);

    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 400,
          json: () => Promise.resolve({ error: 'Specials policy rejected' }),
        } as Response),
      ),
    );
    fireEvent.click(el('video-monitor-specials'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Specials policy rejected', 'error'),
    );
    expect(el('video-monitor-specials').checked).toBe(false);
  });

  it('reverts Video pages preferences on HTTP 500, HTTP 400, and network failure', async () => {
    section();
    await act(() => videoPrefs.load());
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 500,
          json: () => Promise.resolve({}),
        } as Response),
      ),
    );
    fireEvent.change(el('video-watch-region'), { target: { value: 'DE' } });
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Could not save preferences', 'error'),
    );
    expect(shell.showToast).not.toHaveBeenCalledWith('Preferences saved', 'success');
    expect(el('video-watch-region').value).toBe('JP');
    expect(videoPrefs.get().region).toBe('JP');

    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 400,
          json: () => Promise.resolve({ error: 'Invalid region' }),
        } as Response),
      ),
    );
    fireEvent.change(el('video-watch-region'), { target: { value: 'FR' } });
    await waitFor(() => expect(shell.showToast).toHaveBeenCalledWith('Invalid region', 'error'));
    expect(el('video-watch-region').value).toBe('JP');

    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('Network down'))),
    );
    fireEvent.click(el('video-billboard-autoplay'));
    await waitFor(() => expect(shell.showToast).toHaveBeenCalledWith('Network down', 'error'));
    expect(el('video-billboard-autoplay').checked).toBe(true);
    expect(videoPrefs.get().autoplay).toBe(true);
  });

  it('reverts videoDownloads.change on HTTP 500, HTTP 400, and network failure', async () => {
    answers['GET /api/video/downloads/config'] = {
      redownload_failed: true,
      movies_path: '/m',
    };
    await act(() => videoDownloads.load());

    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 500,
          json: () => Promise.resolve({}),
        } as Response),
      ),
    );
    await act(() => videoDownloads.change({ redownload_failed: false }));
    expect(videoDownloads.get().config?.redownload_failed).toBe(true);
    expect(shell.showToast).toHaveBeenCalledWith('Could not save video download settings', 'error');

    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 400,
          json: () => Promise.resolve({ error: 'movies_additional_paths must be strings' }),
        } as Response),
      ),
    );
    await act(() => videoDownloads.change({ movies_path: '/bad' }));
    expect(videoDownloads.get().config?.movies_path).toBe('/m');
    expect(shell.showToast).toHaveBeenCalledWith(
      'movies_additional_paths must be strings',
      'error',
    );

    vi.stubGlobal(
      'fetch',
      vi.fn(() => Promise.reject(new Error('Server unreachable'))),
    );
    await act(() => videoDownloads.change({ redownload_failed: false }));
    expect(videoDownloads.get().config?.redownload_failed).toBe(true);
    expect(shell.showToast).toHaveBeenCalledWith('Server unreachable', 'error');
  });

  it('reverts videoDownloads.commit back to the last saved config when POST fails', async () => {
    answers['GET /api/video/downloads/config'] = {
      movies_path: '/m',
      slow_min_kbps: 100,
    };
    await act(() => videoDownloads.load());
    const initialLoads = videoDownloads.get().loads;
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 400,
          json: () => Promise.resolve({ error: 'Bad path list' }),
        } as Response),
      ),
    );
    act(() => videoDownloads.edit({ movies_path: '/rejected' }));
    await act(() => videoDownloads.commit());
    expect(videoDownloads.get().config?.movies_path).toBe('/m');
    expect(videoDownloads.get().loads).toBe(initialLoads + 1);
    expect(shell.showToast).toHaveBeenCalledWith('Bad path list', 'error');
  });

  it('toasts an error when the shared video Save Settings button gets HTTP 500', async () => {
    section();
    await act(() => videoDownloads.load());
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: false,
          status: 500,
          json: () => Promise.resolve({}),
        } as Response),
      ),
    );
    const button = document.createElement('button');
    button.id = 'save-settings';
    document.body.append(button);
    document.body.setAttribute('data-side', 'video');
    fireEvent.click(button);
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith(
        'Some video settings could not be saved',
        'error',
      ),
    );
    button.remove();
  });
});
