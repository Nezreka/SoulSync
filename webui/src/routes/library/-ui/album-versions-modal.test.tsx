import { QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import {
  AlbumVersionsModal,
  describeEditionOutcome,
  describeMerge,
  describeVersionPreview,
  versionFacts,
} from './album-versions-modal';
import { changeWords, describeEditionRetag, editionRetagNotes } from './edition-retag-panel';

const VERSION = {
  source: 'musicbrainz',
  id: 'mb-17',
  title: 'Good Time',
  date: '2008-03-04',
  year: 2008,
  track_count: 17,
  label: 'Arista Nashville',
  country: 'US',
  format: 'CD',
  disambiguation: null,
  status: 'Official',
  album_type: 'album',
  image_url: null,
  current: false,
};

const LIST = {
  success: true,
  album: {
    id: 7,
    title: 'Good Time',
    artist_name: 'Alan Jackson',
    track_count: 34,
    release_ids: { spotify: 'sp-34' },
    pinned: null,
  },
  groups: [
    {
      source: 'spotify',
      label: 'Spotify',
      versions: [{ ...VERSION, source: 'spotify', id: 'sp-34', track_count: 34, current: true }],
    },
    { source: 'musicbrainz', label: 'MusicBrainz', versions: [VERSION] },
  ],
};

const PREVIEW = {
  success: true,
  source: 'musicbrainz',
  release_id: 'mb-17',
  track_count_before: 34,
  track_count_after: 17,
  owned_count: 1,
  mapped_count: 1,
  unmapped_count: 0,
  pairings: [
    {
      local_title: 'Good Time',
      local_track_number: 1,
      target_title: 'Good Time',
      target_track_number: 1,
      matched_by: 'position',
      mapped: true,
    },
  ],
  tracks: [{ title: 'Good Time', track_number: 1, disc_number: 1 }],
  held_by: null,
};

const NO_RETAG = {
  success: true,
  album_id: 7,
  source: 'musicbrainz',
  release_id: 'mb-17',
  release_title: 'Good Time',
  release_date: '2008-03-04',
  track_count: 17,
  disc_count: 1,
  release_token: 'r1',
  files: [],
  skipped: [],
  unmatched: [],
  unchanged: 0,
  matched: 0,
  owned: 0,
  hand_tagged: false,
  tags_locked: false,
  notes: [],
};

const RETAG = {
  ...NO_RETAG,
  owned: 3,
  matched: 2,
  files: [
    {
      file_id: 11,
      track_id: 1,
      name: '01 - Good Time.flac',
      title: 'Good Time',
      matched_by: 'recording',
      target: { title: 'Good Time', track_number: 1, disc_number: 1 },
      changes: [
        {
          key: 'MUSICBRAINZ_RELEASE_ID',
          label: 'MusicBrainz release',
          before: 'mb-34',
          after: 'mb-17',
        },
        { key: 'BARCODE', label: 'Barcode', before: '0111', after: '' },
      ],
      token: 'f11',
    },
  ],
  unmatched: [{ track_id: 3, title: 'Bonus', files: ['18 - Bonus.flac'], reason: null }],
  skipped: [
    {
      file_id: 12,
      track_id: 2,
      name: '02 - Song.mp3',
      reason: 'read_only',
      why: 'in a read-only folder',
    },
  ],
  notes: ['hand_set_year'],
};

beforeEach(() => {
  server.use(
    http.post('/api/library/v2/albums/7/edition-retag/preview', () => HttpResponse.json(NO_RETAG)),
  );
});

afterEach(() => {
  delete window.showConfirmDialog;
  delete window.showToast;
});

describe('#2145 other versions', () => {
  it('reads a version the way picard lists it', () => {
    expect(versionFacts(VERSION)).toBe('17 tracks · 2008-03-04 · US · CD · Arista Nashville');
    expect(describeVersionPreview(PREVIEW)).toBe(
      '34 tracks now, 17 on this version. All 1 of your files have a place on it.',
    );
  });

  it('lists versions with track counts, previews one and switches after the confirm', async () => {
    const applied = vi.fn();
    server.use(
      http.get('/api/library/v2/albums/7/versions', () => HttpResponse.json(LIST)),
      http.post('/api/library/v2/albums/7/versions/preview', () => HttpResponse.json(PREVIEW)),
      http.post('/api/library/v2/albums/7/versions/apply', async ({ request }) => {
        applied(await request.json());
        return HttpResponse.json({ success: true });
      }),
    );
    const confirm = vi.fn().mockResolvedValue(true);
    window.showConfirmDialog = confirm;
    const onClose = vi.fn();
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <AlbumVersionsModal
          albumId={7}
          albumTitle="Good Time"
          artistName="Alan Jackson"
          onClose={onClose}
        />
      </QueryClientProvider>,
    );

    expect(await screen.findByText(/34 tracks · 2008-03-04/)).toBeInTheDocument();
    expect(screen.getByText('Current')).toBeInTheDocument();
    // #2178: the current version previews too
    expect(screen.getAllByRole('button', { name: 'Preview' })).toHaveLength(2);

    fireEvent.click(screen.getAllByRole('button', { name: 'Preview' })[1]);
    expect(await screen.findByText(/34 tracks now, 17 on this version/)).toBeInTheDocument();
    expect(applied).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: 'Switch to this version' }));
    await waitFor(() =>
      expect(applied).toHaveBeenCalledWith({
        source: 'musicbrainz',
        release_id: 'mb-17',
        version: { title: 'Good Time', date: '2008-03-04', album_type: 'album', track_count: 17 },
      }),
    );
    expect(confirm).toHaveBeenCalledOnce();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
  });

  it('writes nothing when the confirm is declined', async () => {
    const applied = vi.fn();
    server.use(
      http.get('/api/library/v2/albums/7/versions', () => HttpResponse.json(LIST)),
      http.post('/api/library/v2/albums/7/versions/preview', () => HttpResponse.json(PREVIEW)),
      http.post('/api/library/v2/albums/7/versions/apply', () => {
        applied();
        return HttpResponse.json({ success: true });
      }),
    );
    window.showConfirmDialog = vi.fn().mockResolvedValue(false);
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <AlbumVersionsModal
          albumId={7}
          albumTitle="Good Time"
          artistName="Alan Jackson"
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );
    fireEvent.click((await screen.findAllByRole('button', { name: 'Preview' }))[1]);
    await screen.findByText(/17 on this version/);
    fireEvent.click(screen.getByRole('button', { name: 'Switch to this version' }));
    await waitFor(() => expect(window.showConfirmDialog).toHaveBeenCalled());
    expect(applied).not.toHaveBeenCalled();
  });

  it('#2178: merges the album that already is the version instead of only moving the match', async () => {
    const applied = vi.fn();
    const holder = {
      id: 9,
      title: 'Good Time',
      holds: true,
      owned_count: 12,
      track_count: 17,
      locked: false,
    };
    server.use(
      http.get('/api/library/v2/albums/7/versions', () => HttpResponse.json(LIST)),
      http.post('/api/library/v2/albums/7/versions/preview', () =>
        HttpResponse.json({
          ...PREVIEW,
          held_by: { id: 9, title: 'Good Time' },
          merge_with: [holder],
        }),
      ),
      http.post('/api/library/v2/albums/7/versions/apply', async ({ request }) => {
        applied(await request.json());
        return HttpResponse.json({ success: true, album_id: 9, merged_album_id: 7 });
      }),
    );
    window.showConfirmDialog = vi.fn().mockResolvedValue(true);
    const onMerged = vi.fn();
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <AlbumVersionsModal
          albumId={7}
          albumTitle="(Hot) Good Time"
          artistName="Alan Jackson"
          onClose={vi.fn()}
          onMerged={onMerged}
        />
      </QueryClientProvider>,
    );
    fireEvent.click((await screen.findAllByRole('button', { name: 'Preview' }))[1]);
    expect(
      await screen.findByText(
        "Good Time already is this version (12 files). Merging moves this album's tracks into it.",
      ),
    ).toBeInTheDocument();
    // the merge says it, not "switching moves it here"
    expect(screen.queryByText(/Switching moves it here/)).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Merge with Good Time' }));
    await waitFor(() =>
      expect(applied).toHaveBeenCalledWith(expect.objectContaining({ merge_album_id: 9 })),
    );
    await waitFor(() => expect(onMerged).toHaveBeenCalledWith(9));
  });

  it('says what an edition retag does to the files, in words', () => {
    expect(describeEditionRetag(RETAG)).toBe(
      "1 file gets new tags. 1 track can't be placed on this version for sure and stays as it is. 1 file left alone, see below.",
    );
    expect(describeEditionRetag(NO_RETAG)).toBe("You don't have files for this album yet.");
    expect(changeWords(RETAG.files[0].changes[1])).toBe('Barcode: 0111 → removed');
    expect(editionRetagNotes({ ...RETAG, tags_locked: true })).toEqual([
      'The year you set by hand stays.',
      'This album is locked for tags. Jobs leave it alone; this one is your call.',
    ]);
    expect(
      describeEditionOutcome({
        written: 2,
        skipped: [{ name: 'a', why: 'changed since the preview' }],
      }),
    ).toBe('Wrote 2 files. 1 left alone: changed since the preview.');
  });

  it('previews the tag changes per file, switches and retags after the confirm, and undoes', async () => {
    const calls: string[] = [];
    const bodies: Record<string, unknown> = {};
    let polls = 0;
    server.use(
      http.get('/api/library/v2/albums/7/versions', () => HttpResponse.json(LIST)),
      http.post('/api/library/v2/albums/7/versions/preview', () => HttpResponse.json(PREVIEW)),
      http.post('/api/library/v2/albums/7/edition-retag/preview', async ({ request }) => {
        bodies.preview = await request.json();
        return HttpResponse.json(RETAG);
      }),
      http.post('/api/library/v2/albums/7/versions/apply', () => {
        calls.push('apply');
        return HttpResponse.json({ success: true, album_id: 7, merged_album_id: null });
      }),
      http.post('/api/library/v2/albums/7/edition-retag', async ({ request }) => {
        calls.push('retag');
        bodies.retag = await request.json();
        return HttpResponse.json({ success: true, started: true, job_id: 'j1' });
      }),
      http.get('/api/library/v2/jobs/status', () => {
        polls += 1;
        return HttpResponse.json({
          success: true,
          job_id: 'j1',
          running: polls < 2,
          kind: 'retag',
          current: 1,
          total: 1,
          error: null,
          result: polls < 2 ? null : { written: 1, failed: 0, batch_id: 'edition:1', skipped: [] },
          started_at: 1,
          finished_at: null,
        });
      }),
      http.post('/api/repair/tag-fills/undo-run', async ({ request }) => {
        calls.push('undo');
        bodies.undo = await request.json();
        return HttpResponse.json({ success: true, started: true });
      }),
    );
    const confirm = vi.fn().mockResolvedValue(true);
    window.showConfirmDialog = confirm;
    window.showToast = vi.fn();
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <AlbumVersionsModal
          albumId={7}
          albumTitle="Good Time"
          artistName="Alan Jackson"
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );
    fireEvent.click((await screen.findAllByRole('button', { name: 'Preview' }))[1]);
    expect(await screen.findByText('01 - Good Time.flac')).toBeInTheDocument();
    expect(screen.getByText('MusicBrainz release: mb-34 → mb-17')).toBeInTheDocument();
    expect(screen.getByText(/left alone: in a read-only folder/)).toBeInTheDocument();
    expect(screen.getByText(/stays as it is: no sure place/)).toBeInTheDocument();
    expect(bodies.preview).toEqual({ source: 'musicbrainz', release_id: 'mb-17' });
    expect(calls).toEqual([]);

    fireEvent.click(screen.getByRole('button', { name: 'Switch and retag files' }));
    expect(await screen.findByText('Wrote 1 file.', {}, { timeout: 5000 })).toBeInTheDocument();
    expect(calls).toEqual(['apply', 'retag']);
    expect(bodies.retag).toEqual({ release_token: 'r1', tokens: ['f11'] });
    expect(confirm.mock.calls[0][0]).toMatchObject({ title: 'Switch and retag' });

    fireEvent.click(screen.getByRole('button', { name: 'Undo' }));
    await waitFor(() => expect(calls).toEqual(['apply', 'retag', 'undo']));
    expect(bodies.undo).toEqual({ run: 'edition:1' });
  }, 15000);

  it('writes nothing to the files when the retag confirm is declined', async () => {
    const calls: string[] = [];
    server.use(
      http.get('/api/library/v2/albums/7/versions', () => HttpResponse.json(LIST)),
      http.post('/api/library/v2/albums/7/versions/preview', () => HttpResponse.json(PREVIEW)),
      http.post('/api/library/v2/albums/7/edition-retag/preview', () => HttpResponse.json(RETAG)),
      http.post('/api/library/v2/albums/7/versions/apply', () => {
        calls.push('apply');
        return HttpResponse.json({ success: true });
      }),
      http.post('/api/library/v2/albums/7/edition-retag', () => {
        calls.push('retag');
        return HttpResponse.json({ success: true, job_id: 'j' });
      }),
    );
    window.showConfirmDialog = vi.fn().mockResolvedValue(false);
    render(
      <QueryClientProvider client={createTestQueryClient()}>
        <AlbumVersionsModal
          albumId={7}
          albumTitle="Good Time"
          artistName="Alan Jackson"
          onClose={vi.fn()}
        />
      </QueryClientProvider>,
    );
    fireEvent.click((await screen.findAllByRole('button', { name: 'Preview' }))[1]);
    fireEvent.click(await screen.findByRole('button', { name: 'Switch and retag files' }));
    await waitFor(() => expect(window.showConfirmDialog).toHaveBeenCalled());
    expect(calls).toEqual([]);
  });

  it('#2178: a locked album is named but not merged', () => {
    expect(
      describeMerge('X', {
        id: 1,
        title: 'Y',
        holds: false,
        owned_count: 1,
        track_count: null,
        locked: true,
      }),
    ).toBe("Y is this version too (1 file). It's locked, unlock it to merge.");
  });
});
