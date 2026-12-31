/**
 * Library > Folders, Video (settings-bic phase 4): the load (once, the first time the Library tab or the
 * video settings page is shown, with a retry when it fails), each folder
 * saved whole into the video downloads config when it is left, the extra
 * folders, the 4K switches and their locks, and the Docker lines. The cases
 * settings-video-library-load.test.ts ran against video-settings.js.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  VideoFoldersPanel,
  composeLines,
  drivePrefix,
  queuedCheck,
  streamSummary,
  videoFoldersSummary,
} from './library-video-folders';
import { videoDownloads } from './video-downloads';

const CONFIG = {
  download_path: '/downloads',
  movies_path: '/movies',
  tv_path: '/tv',
  anime_path: '/anime',
  movies_additional_paths: ['/movies2'],
  tv_additional_paths: ['/tv2'],
  youtube_path: '/youtube',
  movies_4k_enabled: true,
  movies_4k_path: '/movies-4k',
  tv_4k_enabled: false,
  tv_4k_path: '/tv-4k',
  seed_ratio_goal: 1.5,
  seed_overrides: { '4': { ratio: 2 } },
  usenet_remove_completed: 'history',
};

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;
let calls: Array<{ url: string; method: string; body?: Record<string, unknown> }>;
let answers: Record<string, unknown>;

beforeEach(() => {
  videoDownloads.reset();
  calls = [];
  answers = { 'GET /api/video/downloads/config': CONFIG };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      const body =
        typeof init?.body === 'string'
          ? (JSON.parse(init.body) as Record<string, unknown>)
          : undefined;
      calls.push({ url, method, body });
      const key = `${method} ${url}`;
      if (key in answers && answers[key] === 503)
        return Promise.resolve({
          ok: false,
          status: 503,
          json: () => Promise.resolve(null),
        } as Response);
      const data = key in answers ? answers[key] : { success: true };
      return Promise.resolve({ ok: true, json: () => Promise.resolve(data) } as Response);
    }),
  );
  shell.showToast = vi.fn();
  shell.SoulSyncFolderCheck = {
    refresh: vi.fn(),
    environment: () => Promise.resolve({ docker: true }),
  };
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete shell.showToast;
  delete shell.SoulSyncFolderCheck;
});

const el = (id: string) => document.getElementById(id) as HTMLInputElement;
const lockOf = (id: string) =>
  el(id).parentElement!.querySelector<HTMLButtonElement>('[data-lock]')!;
const posts = () =>
  calls
    .filter((c) => c.method === 'POST' && c.url === '/api/video/downloads/config')
    .map((c) => c.body!);
/** the browser's change event: a field left after typing in it */
function typeAndLeave(input: HTMLInputElement, value: string) {
  fireEvent.input(input, { target: { value } });
  input.dispatchEvent(new Event('change', { bubbles: true }));
}
const panel = () => render(<VideoFoldersPanel hidden={false} docker={null} />);
async function shown() {
  act(() => {
    document.dispatchEvent(new CustomEvent('soulsync:library-settings-shown'));
  });
  await waitFor(() => expect(el('video-movies-path').value).toBe('/movies'));
  await waitFor(() => expect(el('video-movies-path').disabled).toBe(false));
}

describe('the deployment guides', () => {
  it('follow the deployment; both show until the settings load', () => {
    const guide = (k: string) =>
      (document.querySelector(`#folders-video-panel [data-paths-guide="${k}"]`) as HTMLElement)
        .hidden;
    const { rerender } = render(<VideoFoldersPanel hidden={false} docker={null} />);
    expect([guide('docker'), guide('native')]).toEqual([false, false]);
    rerender(<VideoFoldersPanel hidden={false} docker={false} />);
    expect([guide('docker'), guide('native')]).toEqual([true, false]);
    rerender(<VideoFoldersPanel hidden={false} docker />);
    expect([guide('docker'), guide('native')]).toEqual([false, true]);
  });
});

describe('the load', () => {
  it('loads once, the first time the Library tab is shown, and keeps what was typed', async () => {
    panel();
    expect(calls).toEqual([]);
    act(() => {
      document.dispatchEvent(new CustomEvent('soulsync:library-settings-shown'));
      document.dispatchEvent(new CustomEvent('soulsync:library-settings-shown'));
    });
    expect(el('video-movies-path').disabled).toBe(true);
    expect(document.querySelector('#folders-video-panel [role="status"]')!.textContent).toBe(
      'Loading saved video settings...',
    );
    await shown();
    expect(document.body.textContent).not.toContain('Loading saved video settings...');
    expect(el('video-download-path').value).toBe('/downloads');
    expect(document.querySelector('#folders-video-panel')!.getAttribute('aria-busy')).toBe('false');
    expect(calls.filter((c) => c.url === '/api/video/downloads/config')).toHaveLength(1);
    // the libraries, the quality profiles for their defaults, the drive map
    expect(calls.map((c) => c.url)).toEqual(
      expect.arrayContaining([
        '/api/video/libraries/folders',
        '/api/video/downloads/quality/profiles',
        '/api/video/libraries/drives',
      ]),
    );
    fireEvent.input(el('video-movies-path'), { target: { value: '/unsaved' } });
    act(() => {
      document.dispatchEvent(
        new CustomEvent('soulsync:video-page-shown', { detail: 'video-settings' }),
      );
    });
    expect(calls.filter((c) => c.url === '/api/video/downloads/config')).toHaveLength(1);
    expect(el('video-movies-path').value).toBe('/unsaved');
  });

  it('a failed load keeps the controls off and offers a retry', async () => {
    answers['GET /api/video/downloads/config'] = 503;
    panel();
    act(() => {
      document.dispatchEvent(new CustomEvent('soulsync:library-settings-shown'));
    });
    await waitFor(() => expect(document.querySelector('.stg-library-retry')).not.toBeNull());
    expect(document.querySelector('#folders-video-panel [role="status"]')!.textContent).toBe(
      'Could not load saved video settings. Retry',
    );
    expect(el('video-movies-path').disabled).toBe(true);
    answers['GET /api/video/downloads/config'] = CONFIG;
    fireEvent.click(document.querySelector('.stg-library-retry')!);
    await waitFor(() => expect(el('video-movies-path').disabled).toBe(false));
    expect(el('video-movies-path').value).toBe('/movies');
  });
});

describe('the folders', () => {
  it('a folder saves the whole config when it is left', async () => {
    panel();
    await shown();
    typeAndLeave(el('video-anime-path'), '/media/anime');
    await waitFor(() => expect(posts()).toHaveLength(1));
    expect(posts()[0]).toEqual({
      download_path: '/downloads',
      movies_path: '/movies',
      tv_path: '/tv',
      anime_path: '/media/anime',
      movies_additional_paths: ['/movies2'],
      tv_additional_paths: ['/tv2'],
      youtube_path: '/youtube',
      movies_4k_enabled: true,
      movies_4k_path: '/movies-4k',
      tv_4k_enabled: false,
      tv_4k_path: '/tv-4k',
      anime_4k_enabled: false,
      anime_4k_path: '',
      seed_ratio_goal: 1.5,
      seed_time_goal_hours: 0,
      seed_remove_data: true,
      seed_mode: 'soulsync',
      seed_overrides: { '4': { ratio: 2 } },
      usenet_remove_completed: 'history',
      redownload_failed: true,
      block_unsafe_files: true,
      slow_min_kbps: 0,
      slow_max_eta_hours: 0,
    });
  });

  it('extra folders: edit, add and remove', async () => {
    panel();
    await shown();
    const movies = () =>
      document.querySelectorAll<HTMLInputElement>('#video-movies-additional-paths input');
    expect(movies()[0].value).toBe('/movies2');
    expect(
      document.querySelector<HTMLInputElement>('#video-tv-additional-paths input')!.value,
    ).toBe('/tv2');
    fireEvent.click(document.querySelector('[data-video-add-path="movies"]')!);
    expect(movies()).toHaveLength(2);
    typeAndLeave(movies()[1], '/movies3');
    await waitFor(() =>
      expect(posts().at(-1)?.movies_additional_paths).toEqual(['/movies2', '/movies3']),
    );
    expect(posts().at(-1)?.tv_additional_paths).toEqual(['/tv2']);
    fireEvent.click(
      document.querySelector(
        '#video-movies-additional-paths button[aria-label="Remove /movies2"]',
      )!,
    );
    await waitFor(() => expect(posts().at(-1)?.movies_additional_paths).toEqual(['/movies3']));
  });

  it("removing a folder takes its own row and check, not the last one's", async () => {
    answers['GET /api/video/downloads/config'] = {
      ...CONFIG,
      movies_additional_paths: ['/a', '/b', '/c'],
    };
    panel();
    await shown();
    const list = document.getElementById('video-movies-additional-paths')!;
    // folder-check.js tells each row its answer; the row draws it
    for (const input of list.querySelectorAll<HTMLInputElement>('input')) {
      act(() => {
        input.dispatchEvent(
          new CustomEvent('ss:folder-check', {
            detail: { tone: 'ok', text: `status ${input.value}` },
          }),
        );
      });
    }
    fireEvent.click(list.querySelector('[data-folder-row] button')!);
    await waitFor(() => expect(list.querySelectorAll('[data-folder-row]')).toHaveLength(2));
    // each row still shows its own check
    expect(
      [...list.querySelectorAll('[data-folder-row]')].map((row) => [
        (row.querySelector('input') as HTMLInputElement).value,
        row.querySelector('[data-folder-line]')?.textContent,
      ]),
    ).toEqual([
      ['/b', 'status /b'],
      ['/c', 'status /c'],
    ]);
  });

  it('a 4K folder shows only while its switch is on; switched off it keeps its path', async () => {
    panel();
    await shown();
    const row = (k: string) => document.querySelector<HTMLElement>(`[data-video-4k-row="${k}"]`)!;
    expect(row('movies').hidden).toBe(false);
    expect(row('tv').hidden).toBe(true);
    fireEvent.click(el('video-tv-4k-enabled'));
    expect(row('tv').hidden).toBe(false);
    await waitFor(() =>
      expect(posts().at(-1)).toMatchObject({ tv_4k_enabled: true, movies_4k_enabled: true }),
    );
    // a folder already set stays locked
    expect(el('video-tv-4k-path').readOnly).toBe(true);
    fireEvent.click(el('video-movies-4k-enabled'));
    expect(row('movies').hidden).toBe(true);
    await waitFor(() =>
      expect(posts().at(-1)).toMatchObject({
        movies_4k_enabled: false,
        movies_4k_path: '/movies-4k',
      }),
    );
  });

  it('every folder is locked; a 4K switch with no folder yet opens its lock', async () => {
    answers['GET /api/video/downloads/config'] = { ...CONFIG, tv_4k_path: '' };
    panel();
    for (const id of [
      'download',
      'movies',
      'tv',
      'anime',
      'youtube',
      'movies-4k',
      'tv-4k',
      'anime-4k',
    ]) {
      expect(el(`video-${id}-path`).readOnly).toBe(true);
      expect(lockOf(`video-${id}-path`).textContent).toBe('Unlock');
    }
    await shown();
    fireEvent.click(el('video-tv-4k-enabled'));
    expect(el('video-tv-4k-path').readOnly).toBe(false);
    expect(lockOf('video-tv-4k-path').textContent).toBe('Lock');
  });

  it('Anime 4K needs the anime folder: greyed without it, a 4K switch with it', async () => {
    answers['GET /api/video/downloads/config'] = {
      ...CONFIG,
      anime_path: '',
      anime_4k_enabled: true,
      anime_4k_path: '/anime-4k',
    };
    panel();
    await shown();
    const row = () => document.querySelector<HTMLElement>('[data-video-4k-row="anime"]')!;
    // switched on with a folder, but no anime folder: off, and can't be switched
    expect(el('video-anime-4k-enabled').checked).toBe(false);
    expect(el('video-anime-4k-enabled').disabled).toBe(true);
    expect(row().hidden).toBe(true);
    expect(el('video-anime-4k-enabled').closest('[data-row]')!.textContent).toContain(
      'Set the anime folder above first.',
    );
    typeAndLeave(el('video-anime-path'), '/anime');
    await waitFor(() => expect(el('video-anime-4k-enabled').disabled).toBe(false));
    expect(el('video-anime-4k-enabled').checked).toBe(true);
    expect(row().hidden).toBe(false);
    fireEvent.click(el('video-anime-4k-enabled'));
    await waitFor(() =>
      expect(posts().at(-1)).toMatchObject({
        anime_path: '/anime',
        anime_4k_enabled: false,
        anime_4k_path: '/anime-4k',
      }),
    );
    expect(row().hidden).toBe(true);
  });

  it('lists a Docker volume line for each folder that is set', async () => {
    panel();
    await shown();
    const pre = el('video-compose-lines');
    await waitFor(() => expect(pre.textContent).toContain('/movies-4k'));
    expect(document.querySelector<HTMLElement>('[data-video-compose]')!.hidden).toBe(false);
    expect(pre.textContent).toContain('      - /path/on/your/machine/movies:/movies');
    expect(pre.textContent).toContain('/path/on/your/machine/downloads:/downloads');
    expect(pre.textContent).toContain('/path/on/your/machine/movies2:/movies2');
    // the TV 4K folder is off, so it has no line
    expect(pre.textContent).not.toContain('tv-4k');
  });

  it('a library folder left empty says so on its own row, once the settings loaded', async () => {
    answers['GET /api/video/downloads/config'] = { ...CONFIG, tv_path: '' };
    panel();
    const row = (id: string) => el(id).closest('[data-row]')!.textContent;
    // not while loading: nothing is known yet
    expect(row('video-tv-path')).not.toContain('No TV folder is set yet.');
    await shown();
    expect(row('video-tv-path')).toContain('No TV folder is set yet.');
    expect(row('video-movies-path')).not.toContain('No movies folder is set yet.');
  });

  it('the video minimum free disk space sits beside the download folder', () => {
    panel();
    const row = el('vo-min-free').closest('[data-row]')!;
    expect(row.textContent).toContain('Minimum free disk space');
    expect(row.parentElement!.contains(el('video-download-path'))).toBe(true);
  });
});

describe('the rules', () => {
  it("the summary, the Docker lines and a drive's neighbours", () => {
    expect(videoFoldersSummary({})).toBe('no libraries set yet');
    expect(videoFoldersSummary({ movies_path: '/m', tv_additional_paths: ['/t2', ' '] })).toBe(
      '1 of 3 libraries set · 1 additional',
    );
    expect(composeLines(['/a/', '/a', ''])).toBe(
      '    volumes:\n      - /path/on/your/machine/a:/a',
    );
    expect(composeLines([])).toBe('Set a folder above to see its line.');
    expect(
      drivePrefix('/mnt/easystore3/PLEX/TV SHOWS', '\\\\nas\\easystore3\\PLEX\\TV SHOWS'),
    ).toEqual({
      server: '/mnt/easystore3',
      local: '\\\\nas\\easystore3',
      sep: '\\',
    });
    expect(drivePrefix('/a/b', '/x/y')).toBeNull();
  });
});

describe('drive checks', () => {
  it('run two at a time, so they never hold every connection the browser has', async () => {
    let running = 0;
    let most = 0;
    const releases: Array<() => void> = [];
    const settle = async () => {
      for (let i = 0; i < 10; i++) await Promise.resolve();
    };
    const all = Array.from({ length: 9 }, () =>
      queuedCheck(async () => {
        running++;
        most = Math.max(most, running);
        await new Promise<void>((resolve) => releases.push(resolve));
        running--;
      }),
    );
    try {
      await settle();
      expect(running).toBe(2);
      // each one finishing lets exactly one more start
      for (let done = 0; done < 7; done++) {
        releases[done]();
        await settle();
        expect(running).toBe(2);
      }
      releases[7]();
      releases[8]();
      await Promise.all(all);
      expect(most).toBe(2);
    } finally {
      releases.forEach((release) => release());
    }
  });
});

describe('the import folder (#2129)', () => {
  const URL = '/api/video/import/folder/settings';
  const sent = () => calls.filter((c) => c.method === 'POST' && c.url === URL).map((c) => c.body);

  it('loads with the downloads config, and saves both fields when one changes', async () => {
    answers[`GET ${URL}`] = { path: '/imports', auto: true };
    panel();
    await shown();
    await waitFor(() => expect(el('video-import-folder-path').value).toBe('/imports'));
    expect(el('video-import-folder-auto').checked).toBe(true);
    expect(el('video-import-folder-path').readOnly).toBe(true);
    // its own endpoint, never the downloads config
    expect(posts()).toEqual([]);
    fireEvent.click(lockOf('video-import-folder-path'));
    expect(el('video-import-folder-path').readOnly).toBe(false);
    typeAndLeave(el('video-import-folder-path'), '/drop');
    await waitFor(() => expect(sent()).toEqual([{ path: '/drop', auto: true, adopt: false }]));
    expect(shell.showToast).toHaveBeenCalledWith('Import folder saved', 'success');
    fireEvent.click(el('video-import-folder-auto'));
    await waitFor(() => expect(sent()).toHaveLength(2));
    expect(sent()[1]).toEqual({ path: '/drop', auto: false, adopt: false });
    expect(el('video-import-folder-auto').checked).toBe(false);
    expect(posts()).toEqual([]);
    // #2570: torrents added to the client by hand, saved with the rest
    expect(el('video-adopt-client').checked).toBe(false);
    fireEvent.click(el('video-adopt-client'));
    await waitFor(() => expect(sent()[2]).toEqual({ path: '/drop', auto: false, adopt: true }));
  });

  it('a failed save says so', async () => {
    answers[`GET ${URL}`] = { path: '', auto: false };
    answers[`POST ${URL}`] = 503;
    panel();
    await shown();
    fireEvent.click(el('video-import-folder-auto'));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith('Couldn\u2019t save the import folder', 'error'),
    );
  });
});

describe('a suggested folder', () => {
  const NEW = '/mnt/easystore3/PLEX/4K MOVIES';
  const WANT = '\\\\192.168.86.36\\easystore3\\PLEX\\4K MOVIES';
  const row = () => document.querySelector(`[data-server="${NEW}"]`) as HTMLElement;
  const drivePosts = () =>
    calls.filter((c) => c.method === 'POST' && c.url === '/api/video/libraries/drives');

  it('is offered with Use this, never saved until it is clicked', async () => {
    answers['GET /api/video/libraries/drives'] = {
      folders: [
        {
          server: '/mnt/sdb/PLEX/MOVIES',
          kind: 'movie',
          library: 'Movies',
          files: 10,
          local: '\\\\192.168.86.36\\sdb\\PLEX\\MOVIES',
        },
        {
          server: NEW,
          kind: 'movie',
          library: '4K Movies',
          files: 1240,
          local: '',
          suggest: { local: WANT, message: '10 of 10 sample files found' },
        },
      ],
    };
    answers['POST /api/video/libraries/drives'] = { success: true, map: [{}, {}], folders: [] };
    panel();
    await shown();
    await waitFor(() => expect(row()).not.toBeNull());
    const offer = row().querySelector('[data-drive-suggest]') as HTMLElement;
    expect(offer.getAttribute('data-drive-suggest')).toBe(WANT);
    expect(offer.textContent).toContain('10 of 10 sample files found');
    // shown only, the box stays empty and nothing is saved
    expect((row().querySelector('.video-drive-local') as HTMLInputElement).value).toBe('');
    expect(drivePosts()).toEqual([]);
    fireEvent.click(
      [...offer.querySelectorAll('button')].find((b) => b.textContent === 'Use this')!,
    );
    await waitFor(() => expect(drivePosts()).toHaveLength(1));
    expect(drivePosts()[0].body!.map).toEqual([
      { server: '/mnt/easystore3/PLEX/4K MOVIES', kind: 'movie', local: WANT },
      {
        server: '/mnt/sdb/PLEX/MOVIES',
        kind: 'movie',
        local: '\\\\192.168.86.36\\sdb\\PLEX\\MOVIES',
      },
    ]);
  });

  it('a folder with no suggestion offers nothing', async () => {
    answers['GET /api/video/libraries/drives'] = {
      folders: [{ server: NEW, kind: 'movie', files: 3, local: '' }],
    };
    panel();
    await shown();
    await waitFor(() => expect(row()).not.toBeNull());
    expect(row().querySelector('[data-drive-suggest]')).toBeNull();
  });
});

// #2565: stream folders, .strm files and links to a streaming mount
describe('stream folders', () => {
  it('says what the last read found', () => {
    expect(streamSummary(undefined)).toBe('Nothing found yet.');
    expect(streamSummary({ ok: 1 })).toBe('1 title plays from a stream.');
    expect(streamSummary({ ok: 3, empty: 1, unmatched: 2 })).toBe(
      "3 titles play from a stream, 3 can't play yet.",
    );
  });

  it("loads the folders and what can't play, and saves a removed folder", async () => {
    answers['GET /api/video/stream-folders'] = {
      success: true,
      paths: ['/mnt/streams', '/mnt/other'],
      counts: { ok: 4, empty: 1 },
      problems: [
        { path: '/mnt/streams/Heat.strm', state: 'empty', error: 'The .strm file is empty' },
      ],
    };
    answers['PUT /api/video/stream-folders'] = {
      success: true,
      paths: ['/mnt/other'],
      counts: {},
      problems: [],
    };
    panel();
    await shown();
    await waitFor(() =>
      expect(document.querySelector('[data-stream-summary]')?.textContent).toBe(
        "4 titles play from a stream, 1 can't play yet.",
      ),
    );
    expect(document.body.textContent).toContain('Heat.strm: The .strm file is empty');
    const list = document.querySelector('[data-video-stream-paths]')!;
    const remove = list.querySelector<HTMLButtonElement>('button[aria-label^="Remove"]');
    expect(remove).toBeTruthy();
    fireEvent.click(remove!);
    await waitFor(() =>
      expect(calls.some((c) => c.method === 'PUT' && c.url === '/api/video/stream-folders')).toBe(
        true,
      ),
    );
    const put = calls.find((c) => c.method === 'PUT')!;
    expect(put.body).toEqual({ paths: ['/mnt/other'] });
  });
});
