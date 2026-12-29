/** Many playlist files, a zip of them, and the watched folder (#3156). */
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlaylistFolder } from '../-sync.files';

import { ImportFileTab } from './import-file-tab';

let admin = false;
vi.mock('@/platform/shell/my-permissions', async (load) => ({
  ...(await load<object>()),
  useMyPermissions: () => ({ isAdmin: admin }),
}));

const song = { track_name: 'A', artist_name: 'B', album_name: '', duration_ms: 0 };
const list = (id: string, name: string, tracks = [song]) => ({
  id,
  file: `${name}.csv`,
  name,
  track_count: tracks.length,
  tracks,
});

let answers: Record<string, unknown>;
let calls: { url: string; body: unknown }[];
const toast = vi.fn();

beforeEach(() => {
  admin = false;
  answers = {};
  calls = [];
  toast.mockClear();
  window.showToast = toast as typeof window.showToast;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const body = init?.body;
      calls.push({ url, body: typeof body === 'string' ? JSON.parse(body) : body });
      const answer = answers[url] ?? { success: true };
      const value = typeof answer === 'function' ? (answer as () => unknown)() : answer;
      return value instanceof Response ? value : new Response(JSON.stringify(value));
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as { showToast?: unknown }).showToast;
});

function choose(...files: File[]): void {
  fireEvent.change(document.querySelector('#import-file-input')!, { target: { files } });
}
const file = (name: string, text = 'x') => new File([text], name);
const mirrors = () =>
  calls.filter((c) => c.url === '/api/mirror-playlist').map((c) => c.body as { name: string });

describe('many files at once', () => {
  it('reads them on the server, and imports the ticked ones one by one', async () => {
    answers['/api/import/playlist-files'] = {
      playlists: [list('file-1', 'Gym'), list('file-2', 'Drive'), list('file-3', 'Empty', [])],
      unreadable: [{ file: 'bad.csv', error: 'its first row has no column for the artist' }],
    };
    const onImported = vi.fn();
    render(<ImportFileTab onImported={onImported} />);
    choose(file('Gym.csv'), file('Drive.csv'), file('bad.csv'), file('cover.jpg'));
    expect(await screen.findByText('3 playlists found')).toBeInTheDocument();
    // the picture isn't even sent
    expect((calls[0].body as FormData).getAll('file')).toHaveLength(3);
    expect(screen.getByText("2 files couldn't be read")).toBeInTheDocument();
    expect(screen.getByText('its first row has no column for the artist')).toBeInTheDocument();
    expect(screen.getByLabelText('Import Empty')).toBeDisabled();
    fireEvent.click(screen.getByLabelText('Import Drive'));
    fireEvent.click(screen.getByRole('button', { name: 'Import 1 playlist' }));
    await waitFor(() => expect(onImported).toHaveBeenCalled());
    expect(mirrors()).toEqual([
      expect.objectContaining({ source: 'file', source_playlist_id: 'file-1', name: 'Gym' }),
    ]);
    expect(toast).toHaveBeenCalledWith('Imported 1 playlist', 'success');
  });

  it('ticks and unticks all', async () => {
    answers['/api/import/playlist-files'] = {
      playlists: [list('file-1', 'Gym'), list('file-2', 'Drive')],
    };
    render(<ImportFileTab onImported={() => undefined} />);
    choose(file('all.zip'));
    const all = await screen.findByLabelText('All playlists');
    expect(all).toBeChecked();
    fireEvent.click(all);
    expect(screen.getByRole('button', { name: 'Import 0 playlists' })).toBeDisabled();
    fireEvent.click(all);
    expect(screen.getByRole('button', { name: 'Import 2 playlists' })).toBeEnabled();
  });

  it('keeps the ones that failed for another try', async () => {
    let first = true;
    answers['/api/import/playlist-files'] = {
      playlists: [list('file-1', 'Gym'), list('file-2', 'Drive')],
    };
    answers['/api/mirror-playlist'] = () => {
      const bad = first;
      first = false;
      return bad ? { success: false, error: 'locked' } : { success: true };
    };
    const onImported = vi.fn();
    render(<ImportFileTab onImported={onImported} />);
    choose(file('Gym.csv'), file('Drive.csv'));
    fireEvent.click(await screen.findByRole('button', { name: 'Import 2 playlists' }));
    await waitFor(() => expect(toast).toHaveBeenCalledWith("Couldn't import: Gym", 'error'));
    expect(onImported).not.toHaveBeenCalled();
    fireEvent.click(await screen.findByRole('button', { name: 'Import 1 playlist' }));
    await waitFor(() => expect(onImported).toHaveBeenCalled());
    expect(mirrors().map((m) => m.name)).toEqual(['Gym', 'Drive', 'Gym']);
  });

  it('one table with several playlists in it goes the same way', async () => {
    answers['/api/import/playlist-files'] = {
      playlists: [list('file-1', 'Gym'), list('file-2', 'Drive')],
    };
    render(<ImportFileTab onImported={() => undefined} />);
    choose(file('all.csv', 'Track name,Artist name,Playlist name\nA,B,Gym\nC,D,Drive\n'));
    expect(await screen.findByText('2 playlists found')).toBeInTheDocument();
  });

  it('says what the server said when it could not read them', async () => {
    answers['/api/import/playlist-files'] = () =>
      new Response(JSON.stringify({ error: 'no file uploaded' }), { status: 400 });
    render(<ImportFileTab onImported={() => undefined} />);
    choose(file('all.zip'));
    expect(await screen.findByText('no file uploaded')).toBeInTheDocument();
  });
});

describe('the watched folder', () => {
  const folder = (more: Partial<PlaylistFolder> = {}): PlaylistFolder => ({
    on: false,
    path: '',
    folder: '/app/data/playlist-files',
    default: '/app/data/playlist-files',
    problem: null,
    waiting: 0,
    done: 0,
    failed: [],
    now: null,
    ...more,
  });
  const URL_ = '/api/import/playlist-folder';

  it('is only there for admins', async () => {
    answers[URL_] = folder();
    const { unmount } = render(<ImportFileTab onImported={() => undefined} />);
    expect(calls).toEqual([]);
    unmount();
    admin = true;
    render(<ImportFileTab onImported={() => undefined} />);
    expect(await screen.findByRole('switch', { name: 'Watched folder' })).not.toBeChecked();
    // the empty field names the folder it means
    expect(screen.getByPlaceholderText('/app/data/playlist-files')).toHaveValue('');
  });

  it('turns on with the path that was typed, and says how it goes', async () => {
    admin = true;
    answers[URL_] = folder();
    render(<ImportFileTab onImported={() => undefined} />);
    fireEvent.change(await screen.findByLabelText('Folder on the server'), {
      target: { value: '/lists' },
    });
    answers[URL_] = folder({
      on: true,
      path: '/lists',
      waiting: 3,
      done: 97,
      failed: [{ file: 'bad.csv', error: 'it is empty', at: 1 }],
    });
    fireEvent.click(screen.getByRole('switch', { name: 'Watched folder' }));
    expect(await screen.findByText('3 files waiting · 97 imported')).toBeInTheDocument();
    expect(calls.at(-1)).toEqual({ url: URL_, body: { on: true, path: '/lists' } });
    expect(screen.getByText("1 file couldn't be read")).toBeInTheDocument();
    answers[`${URL_}/look`] = answers[URL_];
    fireEvent.click(screen.getByRole('button', { name: 'Look now' }));
    await waitFor(() => expect(calls.at(-1)!.url).toBe(`${URL_}/look`));
  });

  it('says why a folder is refused and stays off', async () => {
    admin = true;
    answers[URL_] = folder();
    render(<ImportFileTab onImported={() => undefined} />);
    const toggle = await screen.findByRole('switch', { name: 'Watched folder' });
    answers[URL_] = () =>
      new Response(JSON.stringify({ error: "That's inside your music library." }), { status: 400 });
    fireEvent.click(toggle);
    expect(await screen.findByRole('alert')).toHaveTextContent("That's inside your music library.");
    expect(toggle).not.toBeChecked();
  });
});
