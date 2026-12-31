/**
 * What was Library > Video Preferences (settings-bic phase 4): autoplay and
 * the region on Appearance, "Video pages" (read from the enrichment config,
 * the changed one saved), and Monitor Specials on Downloads > Behaviour, Video (read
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

  it('autoplay and the region save when changed, just that one, with a toast', async () => {
    section();
    fireEvent.change(el('video-watch-region'), { target: { value: 'DE' } });
    await waitFor(() => expect(posts('/api/video/enrichment/config')).toHaveLength(1));
    // autoplay wasn't read yet: what the page shows is not what is stored
    expect(posts('/api/video/enrichment/config')[0]).toEqual({ watch_region: 'DE' });
    fireEvent.click(el('video-billboard-autoplay'));
    await waitFor(() => expect(posts('/api/video/enrichment/config')).toHaveLength(2));
    expect(posts('/api/video/enrichment/config')[1]).toEqual({ billboard_autoplay: true });
    expect(shell.showToast).toHaveBeenCalledWith('Preferences saved', 'success');
  });

  it('which title the library shows (#2367): read first, then saved', async () => {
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
    expect(posts('/api/video/enrichment/config')[0]).toEqual({ library_title: 'original' });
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

  it('the video side save button leaves preferences nobody changed alone', async () => {
    section();
    const button = document.createElement('button');
    button.id = 'save-settings';
    document.body.append(button);
    document.body.setAttribute('data-side', 'video');
    fireEvent.click(button);
    await act(() => new Promise((done) => setTimeout(done, 20)));
    // autoplay off and the region US would have been stored over the real ones
    expect(posts('/api/video/enrichment/config')).toEqual([]);
    button.remove();
  });

  it('a refused save puts back what the server has, and it is not sent again', async () => {
    section();
    await act(() => videoPrefs.load());
    answers['POST /api/video/enrichment/config'] = { success: false, error: 'locked' };
    await act(() => videoPrefs.change({ region: 'DE' }));
    expect(el('video-watch-region').value).toBe('JP');
    delete answers['POST /api/video/enrichment/config'];
    await act(() => videoPrefs.save(true));
    expect(posts('/api/video/enrichment/config')).toEqual([{ watch_region: 'DE' }]);
  });
});
