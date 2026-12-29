import { QueryClientProvider } from '@tanstack/react-query';
import { createEvent, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import { candidateQuality, tagValue } from '../-library-v2.slot-move';
import { lib2Track } from '../-library-v2.test-fixtures';
import pageStyles from './library-v2-page.module.css';
import { OwnedTrackMoreMenu } from './owned-artist-track-actions';
import { isIdTag } from './use-file-modal';
import modalCss from './use-file-modal.module.css?raw';

// use a file I have (was move a track here, #2193): a missing album track
// takes a file you already have. a library track is relinked (its file
// moves, nothing is copied), a folder file is imported, and every pick is
// fingerprinted and previewed first.

function wrap(node: React.ReactNode) {
  return render(<QueryClientProvider client={createTestQueryClient()}>{node}</QueryClientProvider>);
}

const song = {
  id: 41,
  track_id: 41,
  file_ids: [77],
  file_id: 77,
  title: 'Punkrocker (radio edit)',
  artist_name: 'Teddybears',
  artist_id: 3,
  album_id: 12,
  album_title: 'Punkrocker (radio edit)',
  track_number: 32,
  duration: 166000,
  bitrate: 246,
  sample_rate: 48000,
  bit_depth: null,
  format: 'MP3',
  file_path: '/music/Teddybears/Punkrocker (radio edit)/32 Punkrocker (radio edit).mp3',
  play_count: 3,
  copies: 1,
};

const preview = {
  success: true,
  source: {
    id: 41,
    title: 'Punkrocker (radio edit)',
    track_number: 32,
    disc_number: 1,
    album_id: 12,
    album_title: 'Punkrocker (radio edit)',
    album_type: 'single',
    artist_name: 'Teddybears',
    files: [{ file_id: 77, path: song.file_path, format: 'MP3' }],
  },
  target: {
    id: 90,
    title: 'Punkrocker',
    track_number: 32,
    disc_number: 1,
    album_id: 50,
    album_title: 'The Crabjoys',
    album_type: 'album',
    artist_name: 'OST',
  },
  tags: {
    changes: [
      { field: 'Title', from: 'Punkrocker (radio edit)', to: 'Punkrocker' },
      { field: 'Album', from: 'Punkrocker (radio edit)', to: 'The Crabjoys' },
    ],
  },
  path: {
    current: 'Teddybears/Punkrocker (radio edit)/32 Punkrocker (radio edit).mp3',
    new: 'OST/The Crabjoys/32 - Punkrocker.mp3',
  },
  organize: true,
  source_album_left_empty: true,
};

function checkOf(move: unknown, extra: Record<string, unknown> = {}) {
  return {
    success: true,
    plan: 'relink',
    read_only: false,
    folder: 'Library',
    verdict: 'match',
    heard: { title: 'Punkrocker', artist: 'Teddybears', score: 0.96 },
    needs_override: false,
    source_track_id: 41,
    target: {
      id: 90,
      title: 'Punkrocker',
      artist: 'OST',
      album_title: 'The Crabjoys',
      duration_ms: 166000,
    },
    file: {
      path: song.file_path,
      name: '32 Punkrocker (radio edit).mp3',
      format: 'MP3',
      bitrate: 246,
      duration_ms: 165000,
      size: 5_000_000,
    },
    duration: { delta_s: -1, close: true },
    move,
    ...extra,
  };
}

function tagRows(panel: HTMLElement): string[][] {
  const table = within(panel).getByRole('table', { name: 'Tags that change' });
  return [...table.querySelectorAll('tbody tr')].map((row) =>
    [...row.children].map((cell) => cell.textContent ?? ''),
  );
}

function openMove(trackId: number | null = 90) {
  const track = lib2Track({ id: trackId, title: 'Punkrocker', track_number: 32, file: null });
  wrap(
    <OwnedTrackMoreMenu track={track} albumId={50} albumTitle="The Crabjoys" artistName="OST" />,
  );
  fireEvent.click(screen.getByRole('button', { name: 'More for Punkrocker' }));
  fireEvent.click(screen.getByRole('menuitem', { name: 'Use a file I have…' }));
}

describe('use a file I have: from the library (#2193)', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    window.showToast = vi.fn();
  });
  afterEach(() => {
    window.SoulSyncWebShellBridge = undefined;
  });

  it('is offered on a missing row, not on a track with a file', () => {
    const owned = lib2Track({ id: 5, title: 'Roads' });
    wrap(<OwnedTrackMoreMenu track={owned} albumId={9} albumTitle="Dummy" artistName="P" />);
    fireEvent.click(screen.getByRole('button', { name: 'More for Roads' }));
    expect(screen.queryByRole('menuitem', { name: 'Use a file I have…' })).not.toBeInTheDocument();
  });

  it('searches the library prefilled with the missing title and shows each candidate', async () => {
    let searched = '';
    server.use(
      http.get('/api/library/v2/songs', ({ request }) => {
        searched = new URL(request.url).searchParams.get('search') ?? '';
        return HttpResponse.json({ success: true, songs: [song] });
      }),
    );
    openMove();
    expect(await screen.findByText(song.file_path)).toBeInTheDocument();
    expect(searched).toBe('Punkrocker');
    expect(screen.getByLabelText('Search your library')).toHaveValue('Punkrocker');
    expect(screen.getByText('Teddybears · Punkrocker (radio edit)')).toBeInTheDocument();
    expect(screen.getByText('MP3 · 246 kbps')).toBeInTheDocument();
    expect(screen.getByText('2:46')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Use this file' })).toBeDisabled();
  });

  it('previews what moves and which tags change, then moves on confirm', async () => {
    const posts: { url: string; body: unknown }[] = [];
    const onMove = vi.fn();
    server.use(
      http.get('/api/library/v2/songs', () => HttpResponse.json({ success: true, songs: [song] })),
      http.post('/api/library/v2/tracks/90/use-file/check', async ({ request }) => {
        posts.push({ url: request.url, body: await request.json() });
        return HttpResponse.json(checkOf(preview));
      }),
      http.post('/api/library/v2/tracks/90/use-file', async ({ request }) => {
        posts.push({ url: request.url, body: await request.json() });
        onMove();
        return HttpResponse.json({
          success: true,
          plan: 'relink',
          read_only: false,
          track_id: 90,
          removed_track_id: 41,
          moved_file_ids: [77],
          source_album: 'deleted',
          tags: { written: 1 },
          organize: { queued: true },
        });
      }),
    );
    openMove();
    fireEvent.click(await screen.findByText(song.file_path));
    const panel = await screen.findByTestId('move-track-preview');
    expect(within(panel).getByTestId('move-track-file')).toHaveTextContent(
      'From' + preview.path.current + 'To' + preview.path.new,
    );
    expect(tagRows(panel)).toEqual([
      ['Title', 'Punkrocker (radio edit)→Punkrocker'],
      ['Album', 'Punkrocker (radio edit)→The Crabjoys'],
    ]);
    expect(panel).toHaveTextContent('leaves your library');
    expect(onMove).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Move here' }));
    await waitFor(() => expect(onMove).toHaveBeenCalled());
    expect(posts.map((p) => p.body)).toEqual([
      { source_track_id: 41 },
      { source_track_id: 41, use_anyway: false, keep_original: false },
    ]);
    await waitFor(() =>
      expect(window.showToast).toHaveBeenCalledWith(
        expect.stringContaining('Moved "Punkrocker (radio edit)" into The Crabjoys'),
        'success',
      ),
    );
    expect(screen.queryByTestId('move-track-preview')).not.toBeInTheDocument();
  });

  it('shows a refusal from the preview and never moves', async () => {
    const onMove = vi.fn();
    server.use(
      http.get('/api/library/v2/songs', () => HttpResponse.json({ success: true, songs: [song] })),
      http.post('/api/library/v2/tracks/90/use-file/check', () =>
        HttpResponse.json(
          { success: false, error: 'This album is locked. Unlock it to move a track' },
          { status: 423 },
        ),
      ),
      http.post('/api/library/v2/tracks/90/use-file', () => {
        onMove();
        return HttpResponse.json({ success: true });
      }),
    );
    openMove();
    fireEvent.click(await screen.findByText(song.file_path));
    expect(await screen.findByRole('alert')).toHaveTextContent('This album is locked');
    expect(screen.getByRole('button', { name: 'Use this file' })).toBeDisabled();
    expect(onMove).not.toHaveBeenCalled();
  });

  it('gives a slot only the tracklist knows a row before moving into it', async () => {
    let materialized: unknown = null;
    let previewed = '';
    server.use(
      http.post('/api/library/v2/albums/50/missing-tracks/materialize', async ({ request }) => {
        materialized = await request.json();
        return HttpResponse.json({ success: true, track_id: 91, created: true });
      }),
      http.get('/api/library/v2/songs', () => HttpResponse.json({ success: true, songs: [song] })),
      http.post('/api/library/v2/tracks/:id/use-file/check', ({ params }) => {
        previewed = String(params.id);
        return HttpResponse.json(checkOf(preview));
      }),
    );
    openMove(null);
    fireEvent.click(await screen.findByText(song.file_path));
    await screen.findByTestId('move-track-preview');
    expect(materialized).toEqual(expect.objectContaining({ track_number: 32 }));
    expect(previewed).toBe('91');
  });
});

// #2241: the dialog mounted inside the album table's actions cell and took
// its right align and nowrap and the missing row's italic, and the What
// happens block used a class no sheet defined. long lines ran off the edge.
describe('use a file I have layout (#2241)', () => {
  const longPath =
    '/app/Transfer/Compilations/Mercury - Acts 1 & 2/Disc 1/01 - Enemy (from the series Arcane League of Legends).flac';
  const withIds = {
    ...preview,
    tags: {
      changes: [
        ...preview.tags.changes,
        { field: 'DEEZER TRACK ID', from: '919319', to: '3984403641' },
        { field: 'MUSICBRAINZ RELEASE ID', from: '9760e4be', to: 'b81c17a4' },
      ],
    },
  };

  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    window.showToast = vi.fn();
    server.use(
      http.get('/api/library/v2/songs', () =>
        HttpResponse.json({ success: true, songs: [{ ...song, file_path: longPath }] }),
      ),
      http.post('/api/library/v2/tracks/90/use-file/check', () =>
        HttpResponse.json(checkOf(withIds)),
      ),
    );
  });
  afterEach(() => {
    window.SoulSyncWebShellBridge = undefined;
  });

  function openInTable() {
    const track = lib2Track({ id: 90, title: 'Punkrocker', track_number: 32, file: null });
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <table>
          <tbody>
            <tr className={pageStyles.missingRow}>
              <td className={pageStyles.trackActions} data-testid="actions-cell">
                <OwnedTrackMoreMenu
                  track={track}
                  albumId={50}
                  albumTitle="The Crabjoys"
                  artistName="OST"
                />
              </td>
            </tr>
          </tbody>
        </table>
      </QueryClientProvider>,
    );
    fireEvent.click(screen.getByRole('button', { name: 'More for Punkrocker' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Use a file I have…' }));
  }

  it('renders outside the album table, so the row and cell styles cannot reach it', async () => {
    openInTable();
    const dialog = await screen.findByRole('dialog', { name: 'Use a file I have' });
    expect(dialog.closest('td, tr, table')).toBeNull();
    expect(screen.getByTestId('actions-cell')).not.toContainElement(dialog);
  });

  it('sets its own left aligned, upright, wrapping text', async () => {
    openInTable();
    const dialog = await screen.findByRole('dialog', { name: 'Use a file I have' });
    const style = getComputedStyle(dialog);
    expect(style.textAlign).toBe('left');
    expect(style.fontStyle).toBe('normal');
    expect(style.whiteSpace).toBe('normal');
    // and the sheet says so, whatever jsdom computes
    const block = modalCss.match(/\.dialog\s*\{([^}]*)\}/)?.[1] ?? '';
    expect(block).toMatch(/text-align:\s*left/);
    expect(block).toMatch(/font-style:\s*normal/);
    expect(block).toMatch(/white-space:\s*normal/);
  });

  it('cuts long paths and titles with an ellipsis and keeps the full text in a tooltip', async () => {
    openInTable();
    const path = await screen.findByText(longPath);
    expect(path).toHaveAttribute('title', longPath);
    for (const el of [path, screen.getByText(song.title)]) {
      const style = getComputedStyle(el);
      expect(style.overflow).toBe('hidden');
      expect(style.textOverflow).toBe('ellipsis');
      expect(style.whiteSpace).toBe('nowrap');
    }
    // the move's From and To wrap instead of running off the edge
    expect(modalCss).toMatch(/\.move dd\s*\{[^}]*overflow-wrap:\s*anywhere/);
    expect(modalCss).toMatch(/\.tags td\s*\{[^}]*overflow-wrap:\s*anywhere/);
  });

  it('every class it uses is defined, so nothing falls back to a parent', async () => {
    openInTable();
    fireEvent.click(await screen.findByText(longPath));
    const dialog = await screen.findByRole('dialog', { name: 'Use a file I have' });
    await within(dialog).findByTestId('move-track-preview');
    const used = new Set(
      [dialog, ...dialog.querySelectorAll('*')].flatMap((el) => [...el.classList]),
    );
    const globals = new Set(['btn', 'btn--sm', 'btn--primary', 'btn--secondary', 'btn--danger']);
    for (const name of used) {
      if (globals.has(name)) continue;
      // css modules hash each class as _<name>_<hash>
      const local = /^_([A-Za-z]+)_[a-z0-9]+$/.exec(name)?.[1];
      expect(local, `class ${name} is not from the dialog's module`).toBeTruthy();
      expect(modalCss).toMatch(new RegExp(`\\.${local}\\b`));
    }
  });

  it('shows the tag changes as a table and keeps the ids behind "and N ids"', async () => {
    openInTable();
    fireEvent.click(await screen.findByText(longPath));
    const panel = await screen.findByTestId('move-track-preview');
    expect(tagRows(panel).map(([field]) => field)).toEqual(['Title', 'Album']);
    fireEvent.click(within(panel).getByRole('button', { name: 'and 2 ids' }));
    expect(tagRows(panel).map(([field]) => field)).toEqual([
      'Title',
      'Album',
      'DEEZER TRACK ID',
      'MUSICBRAINZ RELEASE ID',
    ]);
    fireEvent.click(within(panel).getByRole('button', { name: 'Hide the ids' }));
    expect(tagRows(panel)).toHaveLength(2);
  });

  it('tells an id tag from a named one', () => {
    expect(isIdTag('MUSICBRAINZ ARTIST ID')).toBe(true);
    expect(isIdTag('Deezer track id')).toBe(true);
    expect(isIdTag('Title')).toBe(false);
    expect(isIdTag('Track #')).toBe(false);
    expect(isIdTag('Lyrics')).toBe(false);
  });
});

describe('slot move helpers', () => {
  it('reads quality and tag values', () => {
    expect(candidateQuality({ ...song, format: 'FLAC', bit_depth: 24, sample_rate: 96000 })).toBe(
      'FLAC · 24/96',
    );
    expect(tagValue(['a', 'b'])).toBe('a, b');
    expect(tagValue('')).toBe('—');
  });
});

describe('use a file I have: from your folders', () => {
  const roots = [
    { key: 'library', label: 'Library', path: '/music', name: 'music', read_only: false },
    { key: 'import', label: 'Import', path: '/import', name: 'import', read_only: false },
    { key: 'music1', label: 'Music folder', path: '/nas', name: 'nas', read_only: true },
  ];
  const loose = { name: 'punkrocker.flac', path: '/import/rips/punkrocker.flac', size: 31_000_000 };

  function folderCheck(extra: Record<string, unknown> = {}) {
    return {
      success: true,
      plan: 'import',
      read_only: false,
      folder: 'Import',
      verdict: 'match',
      heard: { title: 'Punkrocker', artist: 'Teddybears', score: 0.97 },
      needs_override: false,
      target: {
        id: 90,
        title: 'Punkrocker',
        artist: 'OST',
        album_title: 'The Crabjoys',
        duration_ms: 166000,
      },
      file: {
        path: loose.path,
        name: loose.name,
        format: 'FLAC',
        bit_depth: 16,
        sample_rate: 44100,
        duration_ms: 166500,
        size: loose.size,
      },
      duration: { delta_s: 0, close: true },
      ...extra,
    };
  }

  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    window.showToast = vi.fn();
    server.use(
      http.get('/api/library/v2/songs', () => HttpResponse.json({ success: true, songs: [] })),
      http.get('/api/library/v2/use-file/browse', ({ request }) => {
        const path = new URL(request.url).searchParams.get('path');
        if (!path)
          return HttpResponse.json({
            success: true,
            roots,
            path: null,
            parent: null,
            dirs: [],
            files: [],
          });
        if (path === '/import')
          return HttpResponse.json({
            success: true,
            roots,
            path: '/import',
            parent: null,
            read_only: false,
            dirs: [{ name: 'rips', path: '/import/rips' }],
            files: [],
          });
        return HttpResponse.json({
          success: true,
          roots,
          path: '/import/rips',
          parent: '/import',
          read_only: false,
          dirs: [],
          files: [loose],
        });
      }),
    );
  });
  afterEach(() => {
    window.SoulSyncWebShellBridge = undefined;
    window.showConfirmDialog = undefined;
  });

  async function openFolderFile() {
    openMove();
    fireEvent.click(await screen.findByRole('tab', { name: 'Your folders' }));
    expect(await screen.findByText('Music folder')).toBeInTheDocument();
    expect(screen.getByText('read-only')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Import/ }));
    fireEvent.click(await screen.findByRole('button', { name: /rips/ }));
    fireEvent.click(await screen.findByText(loose.path));
  }

  it('browses the folders, checks the pick and imports it on confirm', async () => {
    const posts: unknown[] = [];
    server.use(
      http.post('/api/library/v2/tracks/90/use-file/check', async ({ request }) => {
        posts.push(await request.json());
        return HttpResponse.json(folderCheck());
      }),
      http.post('/api/library/v2/tracks/90/use-file', async ({ request }) => {
        posts.push(await request.json());
        return HttpResponse.json({
          success: true,
          plan: 'import',
          track_id: 90,
          read_only: false,
          kept_original: true,
        });
      }),
    );
    await openFolderFile();
    const panel = await screen.findByTestId('use-file-check');
    expect(panel).toHaveTextContent("It's this song");
    expect(panel).toHaveTextContent('AcoustID heard "Punkrocker" by Teddybears');
    expect(panel).toHaveTextContent('FLAC · 16/44');
    expect(panel).toHaveTextContent('imported like a download');
    fireEvent.click(within(panel).getByRole('checkbox', { name: /Keep the original/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Import here' }));
    await waitFor(() =>
      expect(window.showToast).toHaveBeenCalledWith(
        expect.stringContaining('Imported "punkrocker.flac" as "Punkrocker"'),
        'success',
      ),
    );
    expect(posts).toEqual([
      { path: loose.path },
      { path: loose.path, use_anyway: false, keep_original: true },
    ]);
  });

  it('names what it heard on a mismatch and links only after "use it anyway"', async () => {
    const links: unknown[] = [];
    const confirm = vi.fn().mockResolvedValueOnce(false).mockResolvedValueOnce(true);
    window.showConfirmDialog = confirm;
    server.use(
      http.post('/api/library/v2/tracks/90/use-file/check', () =>
        HttpResponse.json(
          folderCheck({
            verdict: 'mismatch',
            needs_override: true,
            heard: { title: 'Cobrastyle', artist: 'Teddybears' },
          }),
        ),
      ),
      http.post('/api/library/v2/tracks/90/use-file', async ({ request }) => {
        links.push(await request.json());
        return HttpResponse.json({
          success: true,
          plan: 'import',
          track_id: 90,
          read_only: false,
          overridden: true,
        });
      }),
    );
    await openFolderFile();
    const panel = await screen.findByTestId('use-file-check');
    expect(panel).toHaveTextContent('Sounds like another song');
    expect(panel).toHaveTextContent('AcoustID heard "Cobrastyle" by Teddybears, not "Punkrocker"');
    const button = screen.getByRole('button', { name: 'Use it anyway…' });
    fireEvent.click(button);
    await waitFor(() => expect(confirm).toHaveBeenCalledTimes(1));
    expect(confirm.mock.calls[0][0]).toEqual(
      expect.objectContaining({ confirmText: 'Use it anyway', destructive: true }),
    );
    expect(links).toEqual([]);
    fireEvent.click(button);
    await waitFor(() => expect(links).toHaveLength(1));
    expect(links[0]).toEqual(expect.objectContaining({ use_anyway: true }));
  });

  it('says a read-only file is linked where it is', async () => {
    server.use(
      http.post('/api/library/v2/tracks/90/use-file/check', () =>
        HttpResponse.json(
          folderCheck({ plan: 'link_in_place', read_only: true, folder: 'Music folder' }),
        ),
      ),
    );
    await openFolderFile();
    const panel = await screen.findByTestId('use-file-check');
    expect(panel).toHaveTextContent("It's in a read-only folder, so it's linked where it is");
    expect(within(panel).queryByRole('checkbox')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Link here' })).toBeEnabled();
  });

  it('shows a refusal (outside the folders) and links nothing', async () => {
    server.use(
      http.post('/api/library/v2/tracks/90/use-file/check', () =>
        HttpResponse.json(
          { success: false, error: "That's outside your music folders" },
          { status: 403 },
        ),
      ),
    );
    await openFolderFile();
    expect(await screen.findByRole('alert')).toHaveTextContent("That's outside your music folders");
    expect(screen.getByRole('button', { name: 'Use this file' })).toBeDisabled();
  });

  it('searches the folders by file name', async () => {
    let asked = '';
    server.use(
      http.get('/api/library/v2/use-file/search', ({ request }) => {
        asked = new URL(request.url).searchParams.get('q') ?? '';
        return HttpResponse.json({
          success: true,
          files: [{ ...loose, folder: 'Import' }],
          truncated: false,
        });
      }),
    );
    openMove();
    fireEvent.click(await screen.findByRole('tab', { name: 'Your folders' }));
    const input = await screen.findByLabelText('Search your folders by file name');
    fireEvent.change(input, { target: { value: 'punkrocker' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(await screen.findByText(loose.path)).toBeInTheDocument();
    expect(asked).toBe('punkrocker');
  });
});

// a file from the computer you sit at: sent in pieces, checked, then imported.
// and the same for a track that has a file, whose old one makes room
describe('use a file I have: from this computer', () => {
  const sentAs: Record<string, string>[] = [];
  const posts: { url: string; body: unknown }[] = [];
  const dropped: string[] = [];
  let answers: (() => Response)[] = [];
  const upCheck = (extra: Record<string, unknown> = {}) =>
    checkOf(undefined, {
      plan: 'import',
      folder: 'This computer',
      source_track_id: undefined,
      file: { path: 'My Song.flac', name: 'song My Song.flac', format: 'FLAC', size: 10 },
      ...extra,
    });

  beforeEach(() => {
    sentAs.length = 0;
    posts.length = 0;
    dropped.length = 0;
    answers = [];
    window.SoulSyncWebShellBridge = createShellBridge();
    window.showToast = vi.fn();
    window.showConfirmDialog = vi.fn(async () => true);
    vi.stubGlobal(
      'URL',
      Object.assign(URL, { createObjectURL: () => 'blob:mine', revokeObjectURL: vi.fn() }),
    );
    server.use(
      http.get('/api/library/v2/songs', () => HttpResponse.json({ success: true, songs: [song] })),
      http.post('/api/library/v2/use-file/upload', async ({ request }) => {
        // read as text: newer nodes trip over jsdom's File in formData()
        const form = await request.text();
        sentAs.push(
          Object.fromEntries(
            ['upload', 'name', 'size', 'offset'].map((key) => [
              key,
              new RegExp(`name="${key}"\\r\\n\\r\\n(.*)\\r\\n`).exec(form)?.[1] ?? '',
            ]),
          ),
        );
        const answer = answers.shift();
        return answer ? answer() : HttpResponse.json({ success: true, received: 10, done: true });
      }),
      http.delete('/api/library/v2/use-file/upload/:upload', ({ params }) => {
        dropped.push(String(params.upload));
        return HttpResponse.json({ success: true });
      }),
      http.post('/api/library/v2/tracks/90/use-file/check', async ({ request }) => {
        posts.push({ url: 'check', body: await request.json() });
        return HttpResponse.json(upCheck());
      }),
      http.post('/api/library/v2/tracks/90/use-file', async ({ request }) => {
        posts.push({ url: 'link', body: await request.json() });
        return HttpResponse.json({
          success: true,
          plan: 'import',
          read_only: false,
          track_id: 90,
          kept_original: true,
          replaced: false,
        });
      }),
    );
  });
  afterEach(() => {
    window.SoulSyncWebShellBridge = undefined;
    vi.unstubAllGlobals();
  });

  const mine = (name = 'My Song.flac') => new File(['0123456789'], name, { type: '' });
  const choose = (file: File) =>
    fireEvent.change(screen.getByTestId('use-file-input'), { target: { files: [file] } });

  function openReplace() {
    const track = lib2Track({ id: 90, title: 'Punkrocker' });
    wrap(
      <OwnedTrackMoreMenu track={track} albumId={50} albumTitle="The Crabjoys" artistName="O" />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'More for Punkrocker' }));
    fireEvent.click(screen.getByRole('menuitem', { name: 'Use my own file instead…' }));
  }

  it('sends the file, checks it and imports it', async () => {
    openMove();
    fireEvent.click(screen.getByRole('tab', { name: 'This computer' }));
    choose(mine());
    const panel = await screen.findByTestId('use-file-check');
    expect(panel).toHaveTextContent('The file on this computer stays as it is.');
    expect(within(panel).queryByRole('checkbox')).not.toBeInTheDocument();
    expect(sentAs).toEqual([
      {
        upload: expect.stringMatching(/^[0-9a-f]{24}$/),
        name: 'My Song.flac',
        size: '10',
        offset: '0',
      },
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Import here' }));
    await waitFor(() => expect(window.showToast).toHaveBeenCalled());
    const { upload } = sentAs[0]!;
    expect(posts).toEqual([
      { url: 'check', body: { upload } },
      { url: 'link', body: { upload, use_anyway: false, keep_original: false } },
    ]);
    expect(window.showConfirmDialog).not.toHaveBeenCalled();
    // the server has let go of it by itself
    expect(dropped).toEqual([]);
  });

  it('takes a file dropped anywhere in the window', async () => {
    openMove();
    const dialog = await screen.findByRole('dialog', { name: 'Use a file I have' });
    const carry = { types: ['Files'], files: [mine('Dropped.mp3')], dropEffect: 'none' };
    for (const kind of ['dragEnter', 'drop'] as const) {
      const event = createEvent[kind](dialog);
      Object.defineProperty(event, 'dataTransfer', { value: carry });
      fireEvent(dialog, event);
    }
    expect(await screen.findByText('Dropped.mp3')).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'This computer' })).toHaveAttribute(
      'aria-selected',
      'true',
    );
    await screen.findByTestId('use-file-check');
  });

  it('sends smaller pieces when a proxy refuses the size', async () => {
    const big = new File([new Uint8Array(2 * 1024 * 1024)], 'Big.flac');
    answers = [() => new Response('too large', { status: 413 })];
    openMove();
    fireEvent.click(screen.getByRole('tab', { name: 'This computer' }));
    choose(big);
    await screen.findByTestId('use-file-check');
    expect(sentAs.map((s) => Number(s.offset))).toEqual([0, 0, 900 * 1024, 1800 * 1024]);
  });

  it("says what the server refused, and doesn't send what isn't music", async () => {
    openMove();
    fireEvent.click(screen.getByRole('tab', { name: 'This computer' }));
    choose(mine('holiday.jpg'));
    expect(await screen.findByRole('alert')).toHaveTextContent("isn't an audio file");
    expect(sentAs).toEqual([]);
    answers = [
      () => HttpResponse.json({ success: false, error: 'There is no room' }, { status: 507 }),
    ];
    choose(mine());
    expect(await screen.findByText('There is no room')).toBeInTheDocument();
    expect(screen.getByTestId('use-file-computer')).toHaveTextContent('Not sent');
    expect(posts).toEqual([]);
    expect(screen.getByRole('button', { name: 'Use this file' })).toBeDisabled();
  });

  it('throws the sent file away when the window closes without using it', async () => {
    openMove();
    fireEvent.click(screen.getByRole('tab', { name: 'This computer' }));
    choose(mine());
    await screen.findByTestId('use-file-check');
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await waitFor(() => expect(dropped).toEqual([sentAs[0]!.upload]));
  });

  it('plays the file from here before anything is decided', async () => {
    const play = vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue();
    window.pauseLibraryPlayback = vi.fn();
    openMove();
    fireEvent.click(screen.getByRole('tab', { name: 'This computer' }));
    choose(mine());
    fireEvent.click(await screen.findByRole('button', { name: 'Listen to this file' }));
    expect(play).toHaveBeenCalledOnce();
    expect(window.pauseLibraryPlayback).toHaveBeenCalled();
    play.mockRestore();
    window.pauseLibraryPlayback = undefined;
  });

  it('asks before the file a track has is replaced, and says where it goes', async () => {
    const had = { path: 'x', name: 'x.mp3', format: 'MP3', bitrate: 320, size: 5e6, better: false };
    server.use(
      http.post('/api/library/v2/tracks/90/use-file/check', async ({ request }) => {
        posts.push({ url: 'check', body: await request.json() });
        return HttpResponse.json(upCheck({ replaces: had }));
      }),
    );
    openReplace();
    expect(screen.queryByRole('tab', { name: 'Your library' })).not.toBeInTheDocument();
    choose(mine());
    const panel = await screen.findByTestId('use-file-check');
    expect(panel).toHaveTextContent('You have');
    expect(panel).toHaveTextContent('MP3 · 320 kbps');
    expect(panel).toHaveTextContent("doesn't rank this file above");
    vi.mocked(window.showConfirmDialog!).mockResolvedValueOnce(false);
    fireEvent.click(screen.getByRole('button', { name: 'Replace it…' }));
    await waitFor(() => expect(window.showConfirmDialog).toHaveBeenCalledOnce());
    expect(posts.map((p) => p.url)).toEqual(['check']);
    fireEvent.click(screen.getByRole('button', { name: 'Replace it…' }));
    await waitFor(() => expect(posts.map((p) => p.url)).toEqual(['check', 'link']));
    expect(posts.every((p) => (p.body as { replace?: boolean }).replace === true)).toBe(true);
    expect(vi.mocked(window.showConfirmDialog!).mock.calls[0]![0]!.message).toContain(
      'recycle bin',
    );
  });

  it('finds out by itself that the track has a file by now', async () => {
    server.use(
      http.post('/api/library/v2/tracks/90/use-file/check', async ({ request }) => {
        const body = (await request.json()) as { replace?: boolean };
        posts.push({ url: 'check', body });
        if (!body.replace)
          return HttpResponse.json(
            { success: false, error: 'This track already has a file', code: 'has_file' },
            { status: 409 },
          );
        return HttpResponse.json(upCheck({ replaces: { path: 'x', name: 'x', format: 'MP3' } }));
      }),
    );
    openMove();
    fireEvent.click(screen.getByRole('tab', { name: 'This computer' }));
    choose(mine());
    expect(await screen.findByRole('button', { name: 'Replace it…' })).toBeEnabled();
    expect(screen.getByRole('dialog', { name: 'Use my own file instead' })).toBeInTheDocument();
    expect(posts).toHaveLength(2);
  });
});
