/**
 * The YouTube, Prowlarr, torrent and usenet source panels on the settings
 * parts: their load and save rules, the "For music" and "For video" groups
 * (the video blocks borrowed without remounting), Prowlarr's own Test, the
 * torrent and usenet lights following the sheet's Test, and the yt-dlp
 * updater. The frozen vanilla markup comparisons went with the markup; the
 * key guard (guard/) holds every id, key and button.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createSettingsStore, type SettingsPayload, type SettingsStore } from '../settings-store';
import { REDACTED_SECRET_SENTINEL } from './parts';
import {
  AudiobookSeedingPolicies,
  AudiobookUsenetPolicy,
  MusicSeedingPolicies,
  MusicUsenetPolicy,
  ProwlarrPanel,
  TorrentPanel,
  TorrentSafetyPolicies,
  UsenetSafetyPolicies,
  UsenetPanel,
  YoutubePanel,
  restingClock,
} from './source-panels-more';
import { createSourcesModel, sourcesModel } from './sources-model';
import { SourceModal } from './sources-tab';
import { videoDownloads } from './video-downloads';
import { VideoSeedingGoals, VideoUsenetBlocks } from './video-source-blocks';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;

let store: SettingsStore;
let posted: SettingsPayload[];
let calls: Array<{ url: string; method: string; body: unknown }>;
let routes: Record<string, (body: unknown) => unknown>;

beforeEach(() => {
  const sink: SettingsPayload[] = [];
  posted = sink;
  store = createSettingsStore({
    post: (body) => {
      sink.push(structuredClone(body));
      return Promise.resolve({ success: true });
    },
    delay: 0,
  });
  calls = [];
  routes = {};
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body = init?.body ? JSON.parse(init.body as string) : undefined;
      calls.push({ url, method, body });
      const route = routes[`${method} ${url}`];
      if (!route) return Promise.reject(new Error('down'));
      return Promise.resolve({ ok: true, json: () => Promise.resolve(route(body)) } as Response);
    }),
  );
  shell.showToast = vi.fn();
  shell.saveSettings = vi.fn(() => Promise.resolve());
});

afterEach(async () => {
  await act(() => store.flush());
  vi.unstubAllGlobals();
  delete shell.showToast;
  delete shell.saveSettings;
  document.getElementById('video-source-blocks')?.remove();
  document.getElementById('source-config-home')?.remove();
});

const input = (id: string) => document.getElementById(id) as HTMLInputElement;
function saved(): SettingsPayload {
  const merged: SettingsPayload = {};
  for (const body of posted)
    for (const [k, v] of Object.entries(body)) merged[k] = { ...merged[k], ...v };
  return merged;
}

describe("the video side's blocks", () => {
  it('show the video downloads config, keep it through the modal, and save it', async () => {
    videoDownloads.reset();
    routes['GET /api/video/downloads/config'] = () => ({
      seed_ratio_goal: 1.5,
      seed_mode: 'client',
      usenet_remove_completed: 'files',
      redownload_failed: false,
    });
    routes['POST /api/video/downloads/config'] = () => ({ success: true });
    document.body.insertAdjacentHTML('beforeend', '<div id="source-config-home" hidden></div>');
    render(
      <>
        <SourceModal />
        <TorrentPanel store={store} />
        <UsenetPanel store={store} />
        <VideoSeedingGoals />
        <VideoUsenetBlocks />
      </>,
    );
    await act(() => videoDownloads.load());
    expect(input('video-seed-ratio').value).toBe('1.5');
    expect((document.getElementById('video-seed-mode') as HTMLSelectElement).value).toBe('client');
    const ratioField = input('video-seed-ratio');
    fireEvent.input(ratioField, { target: { value: '2' } });
    ratioField.dispatchEvent(new Event('change', { bubbles: true }));
    await waitFor(() =>
      expect(calls.filter((c) => c.method === 'POST').at(-1)?.body).toMatchObject({
        seed_ratio_goal: 2,
        seed_mode: 'client',
        usenet_remove_completed: 'files',
        redownload_failed: false,
      }),
    );
    act(() => sourcesModel.closeModal());
    expect(input('video-seed-ratio').value).toBe('2');
    // Policies moved out of the client connection panels (#2415): the usenet
    // panel holds connection & client defaults only; cleanup lives in Policies
    const usenet = document.getElementById('usenet-client-settings-container')!;
    expect(usenet.querySelector('#music-usenet-remove-completed-group')).toBeNull();
    expect(usenet.querySelector('#video-usenet-remove-completed-group')).toBeNull();
    expect(document.getElementById('video-usenet-remove-completed-group')).toBeTruthy();
    expect(document.getElementById('video-redownload-failed')).toBeNull();
  });
});

const RESTING = Math.floor(Date.now() / 1000) + 600;

describe('Prowlarr', () => {
  it('says a rest past midnight is tomorrow', () => {
    const now = new Date(2026, 11, 1, 23, 50);
    const later = new Date(2026, 11, 2, 0, 20).getTime() / 1000;
    expect(restingClock(later, now)).toMatch(/^tomorrow /);
    expect(restingClock(new Date(2026, 11, 1, 23, 59).getTime() / 1000, now)).not.toMatch(
      /tomorrow/,
    );
  });

  it('reads and saves with the old rules; Test saves first and lists the indexers', async () => {
    routes['POST /api/test-connection'] = () => ({ success: true, message: 'Prowlarr 1.2 ok' });
    routes['GET /api/prowlarr/indexers'] = () => ({
      success: true,
      indexers: [
        // Prowlarr's order, not the name's (#2858): Capped sorts last by priority
        {
          id: 9,
          name: 'Capped',
          protocol: 'usenet',
          enable: true,
          resting_until: RESTING,
          priority: 40,
        },
        { id: 7, name: 'NZB', protocol: 'usenet', enable: false },
        {
          id: 3,
          name: 'Tracker',
          protocol: 'torrent',
          privacy: 'private',
          enable: true,
          priority: 1,
        },
      ],
    });
    act(() => store.hydrate({ prowlarr: { search_min_gap_seconds: 0 } }));
    render(<ProwlarrPanel store={store} />);
    expect(input('prowlarr-search-min-gap').value).toBe('0');
    expect(input('prowlarr-max-searches-per-minute').value).toBe('20');
    fireEvent.change(input('prowlarr-search-min-gap'), { target: { value: '' } });
    fireEvent.change(input('prowlarr-max-searches-per-minute'), { target: { value: '5' } });
    fireEvent.click(document.getElementById('prowlarr-test-btn')!);
    const cards = () => [
      ...document.querySelectorAll<HTMLElement>('#prowlarr-indexer-list [data-indexer]'),
    ];
    await waitFor(() => expect(cards()).toHaveLength(3));
    expect(shell.saveSettings).toHaveBeenCalledOnce();
    expect(document.getElementById('prowlarr-connection-status')!.textContent).toBe(
      'Prowlarr 1.2 ok',
    );
    const dot = document.getElementById('prowlarr-status-dot')!;
    expect(dot.className).toBe('ind-status-dot ind-status-dot-connected');
    expect(dot.title).toBe('Connected');
    // a disabled indexer is dimmed; each says its id, name, privacy and kind
    expect(cards()[1].className).toMatch(/itemOff/);
    expect(cards()[0].className).not.toMatch(/itemOff/);
    expect(cards()[0].textContent).toBe('#3TrackerprivateTorrentPriority ');
    expect(cards().map((c) => c.querySelector('input')!.value)).toEqual(['1', '25', '40']);
    // one turned down a download with a 429: it says until when
    expect(cards()[0].querySelector('[data-indexer-resting]')).toBeNull();
    expect(cards()[2].querySelector('[data-indexer-resting]')!.textContent).toBe(
      `resting until ${restingClock(RESTING)}`,
    );
    expect(screen.getByRole('button', { name: 'Test and load indexers' }).id).toBe(
      'prowlarr-test-btn',
    );
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved()).toEqual({
      prowlarr: { search_min_gap_seconds: 2, max_searches_per_minute: 5 },
    });
  });

  it('sets an indexer priority in Prowlarr and reorders the list (#2858)', async () => {
    const sent: unknown[] = [];
    routes['POST /api/test-connection'] = () => ({ success: true, message: 'ok' });
    routes['GET /api/prowlarr/indexers'] = () => ({
      success: true,
      indexers: [
        { id: 3, name: 'Alpha', protocol: 'torrent', enable: true, priority: 10 },
        { id: 4, name: 'Beta', protocol: 'torrent', enable: true, priority: 20 },
      ],
    });
    routes['POST /api/prowlarr/indexers/4/priority'] = (body: unknown) => {
      sent.push(body);
      return { success: true, priority: 5 };
    };
    act(() => store.hydrate({ prowlarr: {} }));
    render(<ProwlarrPanel store={store} />);
    fireEvent.click(document.getElementById('prowlarr-test-btn')!);
    const names = () =>
      [...document.querySelectorAll<HTMLElement>('#prowlarr-indexer-list [data-indexer]')].map(
        (c) => c.textContent!.replace(/^#\d+/, '').split(/(torrent|Torrent)/)[0],
      );
    await waitFor(() => expect(names()).toEqual(['Alpha', 'Beta']));
    const beta = document.querySelectorAll<HTMLInputElement>('#prowlarr-indexer-list input')[1];
    fireEvent.change(beta, { target: { value: '5' } });
    fireEvent.blur(beta);
    await waitFor(() => expect(names()).toEqual(['Beta', 'Alpha']));
    expect(sent).toEqual([{ priority: 5 }]);
  });
});

describe('the torrent client', () => {
  it('reads stored seconds as minutes and saves the old fallbacks', async () => {
    act(() =>
      store.hydrate({
        torrent_client: { password: REDACTED_SECRET_SENTINEL, seed_remove_data: false },
        download_source: { torrent_stall_timeout_seconds: 900, torrent_min_seeders: 0 },
      }),
    );
    render(
      <>
        <TorrentPanel store={store} />
        <TorrentSafetyPolicies store={store} />
        <MusicSeedingPolicies store={store} />
      </>,
    );
    expect(input('torrent-stall-timeout').value).toBe('15');
    expect(input('torrent-min-seeders').value).toBe('0');
    expect(input('torrent-client-category').value).toBe('soulsync');
    expect(input('music-seed-remove-data').checked).toBe(false);
    fireEvent.change(input('torrent-stall-timeout'), { target: { value: '' } });
    fireEvent.change(input('torrent-min-seeders'), { target: { value: '-3' } });
    fireEvent.change(input('torrent-client-category'), { target: { value: '' } });
    // emptied, it stays empty on screen (the next word is typed into it);
    // the default is what is saved
    expect(input('torrent-client-category').value).toBe('');
    fireEvent.change(input('music-seed-ratio'), { target: { value: '1.5' } });
    fireEvent.change(document.getElementById('torrent-stall-action')!, {
      target: { value: 'pause' },
    });
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved()).toEqual({
      download_source: {
        torrent_stall_timeout_seconds: 600,
        torrent_min_seeders: 1,
        torrent_stall_action: 'pause',
      },
      torrent_client: { category: 'soulsync', seed_ratio_goal: 1.5 },
    });
  });

  it("has no Test of its own: the sheet's Test is the same request, and lights the dot", async () => {
    routes['POST /api/test-connection'] = () => ({ success: false, error: 'login refused' });
    const model = createSourcesModel({ store });
    render(<TorrentPanel store={store} model={model} />);
    expect(document.getElementById('torrent-client-test-btn')).toBeNull();
    expect(document.getElementById('torrent-client-connection-status')).toBeNull();
    const dot = document.getElementById('torrent-client-status-dot')!;
    expect(dot.className).toBe('ind-status-dot ind-status-dot-unknown');
    await act(() => model.testOne('torrent'));
    expect(calls[0].body).toEqual({ service: 'torrent_client' });
    expect(dot.className).toBe('ind-status-dot ind-status-dot-error');
    // kept under the tile's id, which the row reads (#2453: it sat under torrent_client)
    expect(model.getState().said.torrent).toBe('login refused');
  });
});

describe('a usenet download that stalls (#3236)', () => {
  it('shows minutes, half an hour when nothing is stored, and keeps 0 as off', async () => {
    act(() => store.hydrate({ download_source: {} }));
    render(<UsenetSafetyPolicies store={store} />);
    expect(input('usenet-stall-timeout').value).toBe('30');
    fireEvent.change(input('usenet-stall-timeout'), { target: { value: '0' } });
    fireEvent.change(document.getElementById('usenet-stall-action')!, {
      target: { value: 'pause' },
    });
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved()).toEqual({
      download_source: { usenet_stall_timeout_seconds: 0, usenet_stall_action: 'pause' },
    });
  });

  it('saves the default when emptied', async () => {
    act(() => store.hydrate({ download_source: { usenet_stall_timeout_seconds: 2400 } }));
    render(<UsenetSafetyPolicies store={store} />);
    expect(input('usenet-stall-timeout').value).toBe('40');
    fireEvent.change(input('usenet-stall-timeout'), { target: { value: '' } });
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved()).toEqual({ download_source: { usenet_stall_timeout_seconds: 1800 } });
  });
});

describe('the usenet client', () => {
  it('shows the key for SABnzbd and the login for NZBGet', async () => {
    act(() => store.hydrate({ usenet_client: {} }));
    render(
      <>
        <UsenetPanel store={store} />
        <MusicUsenetPolicy store={store} />
        <AudiobookSeedingPolicies store={store} />
        <AudiobookUsenetPolicy store={store} />
      </>,
    );
    const shown = (id: string) => !document.getElementById(id)!.hidden;
    expect([
      shown('usenet-apikey-group'),
      shown('usenet-username-group'),
      shown('usenet-password-group'),
    ]).toEqual([true, false, false]);
    fireEvent.change(document.getElementById('usenet-client-type')!, {
      target: { value: 'nzbget' },
    });
    expect([
      shown('usenet-apikey-group'),
      shown('usenet-username-group'),
      shown('usenet-password-group'),
    ]).toEqual([false, true, true]);
    fireEvent.change(document.getElementById('music-usenet-remove-completed')!, {
      target: { value: 'files' },
    });
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved()).toEqual({ usenet_client: { type: 'nzbget', remove_completed: 'files' } });
  });
});

describe('YouTube', () => {
  it('marks the Chromium browsers on Windows and warns when one is picked', () => {
    act(() =>
      store.hydrate({ _environment: { windows: true }, youtube: { cookies_browser: 'chrome' } }),
    );
    render(<YoutubePanel store={store} opened={0} active={false} />);
    const labels = [...document.querySelectorAll('#youtube-cookies-browser option')].map(
      (o) => o.textContent,
    );
    expect(labels).toContain('Chrome (not supported on Windows)');
    expect(labels).toContain('Firefox');
    const warn = document.getElementById('youtube-cookie-abe-warning')!;
    expect(warn.hidden).toBe(false);
    expect(warn.textContent).toContain('Chrome seals its cookies with App-Bound Encryption');
    fireEvent.change(document.getElementById('youtube-cookies-browser')!, {
      target: { value: 'firefox' },
    });
    expect(warn.hidden).toBe(true);
  });

  it('the paste box shows for custom, says when a file is saved, and saves what is pasted', async () => {
    act(() =>
      store.hydrate({ youtube: { cookies_browser: 'custom', cookies_file: '/x/cookies.txt' } }),
    );
    render(<YoutubePanel store={store} opened={0} active={false} />);
    const group = document.getElementById('youtube-cookies-paste-group')!;
    expect(group.hidden).toBe(false);
    const box = document.getElementById('youtube-cookies-paste') as HTMLTextAreaElement;
    expect(box.placeholder).toBe(
      'A cookies.txt is saved. Paste again to replace it, or leave blank to keep it.',
    );
    fireEvent.change(box, { target: { value: '# Netscape HTTP Cookie File\nrow' } });
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved()).toEqual({ youtube: { cookies_paste: '# Netscape HTTP Cookie File\nrow' } });
  });

  it('transcode: options follow the switch, Opus greys out 320 and drops to 256', async () => {
    act(() => store.hydrate({ youtube: {} }));
    render(<YoutubePanel store={store} opened={0} active={false} />);
    const opts = document.getElementById('youtube-transcode-options')!;
    expect(opts.hidden).toBe(false);
    fireEvent.change(document.getElementById('youtube-transcode-codec')!, {
      target: { value: 'opus' },
    });
    expect(input('youtube-transcode-bitrate').value).toBe('256');
    fireEvent.click(input('youtube-transcode'));
    expect(opts.hidden).toBe(true);
    fireEvent.click(input('youtube-album-bundle'));
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved()).toEqual({
      youtube: { transcode_codec: 'opus', transcode_bitrate: '256', transcode: false },
      download_source: { youtube_album_bundle: true },
    });
  });

  it('yt-dlp: read on arrival, a pending restart in amber, an update with its words and toast', async () => {
    let status: Record<string, unknown> = {
      installed: '2026.11.01',
      latest: '2026.11.10',
      behind: true,
    };
    routes['GET /api/ytdlp/status?channel=nightly'] = () => status;
    routes['GET /api/ytdlp/status?channel=stable'] = () => ({
      installed: '2026.10.01',
      latest: '2026.10.01',
    });
    routes['POST /api/ytdlp/update'] = () => ({
      success: true,
      restart_required: true,
      message: 'Installed 2026.11.10',
      detail: 'pip said ok',
    });
    render(<YoutubePanel store={store} opened={1} active />);
    await waitFor(() =>
      expect(document.getElementById('ytdlp-latest')!.textContent).toBe('2026.11.10'),
    );
    expect(document.getElementById('ytdlp-latest')!.dataset.tone).toBe('warn');
    const badge = document.getElementById('ytdlp-hint-badge')!;
    expect(badge.hidden).toBe(false);
    expect(badge.title).toBe('A newer yt-dlp is available');
    status = {
      installed: '2026.11.01',
      on_disk: '2026.11.10',
      restart_pending: true,
      latest: '2026.11.10',
    };
    fireEvent.click(document.getElementById('ytdlp-update-btn')!);
    await waitFor(() =>
      expect(document.getElementById('ytdlp-status')!.textContent).toBe('Installed 2026.11.10'),
    );
    expect(document.getElementById('ytdlp-detail')!.textContent).toBe('pip said ok');
    expect(shell.showToast).toHaveBeenCalledWith(
      'yt-dlp updated. Restart SoulSync to use it',
      'info',
    );
    await waitFor(() =>
      expect(document.getElementById('ytdlp-installed')!.textContent).toBe(
        '2026.11.01 running, 2026.11.10 installed. Restart to finish.',
      ),
    );
    fireEvent.change(document.getElementById('ytdlp-channel')!, { target: { value: 'stable' } });
    await waitFor(() =>
      expect(document.getElementById('ytdlp-installed')!.textContent).toBe('2026.10.01'),
    );
  });

  it('yt-dlp keeps itself up to date on the picked channel, and says when one is ready', async () => {
    routes['GET /api/ytdlp/status?channel=stable'] = () => ({
      installed: '2026.10.01',
      latest: '2026.11.11',
      behind: true,
      staged: '2026.11.11',
    });
    act(() => store.hydrate({ youtube: { ytdlp_channel: 'stable' } }));
    render(<YoutubePanel store={store} opened={1} active />);
    const ready = document.getElementById('ytdlp-staged')!;
    await waitFor(() => expect(ready.hidden).toBe(false));
    expect(ready.textContent).toBe(
      "A newer version is ready (2026.11.11). It's used after the next restart.",
    );
    expect(document.getElementById('ytdlp-hint-badge')!.title).toBe(
      'A newer yt-dlp is ready. Restart SoulSync to use it',
    );
    const auto = input('ytdlp-auto-update');
    expect(auto.checked).toBe(false);
    fireEvent.click(auto);
    routes['GET /api/ytdlp/status?channel=nightly'] = () => ({ installed: '2026.10.01' });
    fireEvent.change(document.getElementById('ytdlp-channel')!, { target: { value: 'nightly' } });
    await waitFor(() => expect(ready.hidden).toBe(true));
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(saved()).toEqual({ youtube: { ytdlp_auto_update: true, ytdlp_channel: 'nightly' } });
  });
});
