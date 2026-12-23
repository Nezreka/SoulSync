import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { RepairFinding } from '../-tools.types';

import { FindingDetail } from './finding-detail';

afterEach(cleanup);

/** A duplicate finding shaped the way the detector writes it. */
const duplicateFinding = (over: Record<string, unknown> = {}): RepairFinding =>
  ({
    id: 1,
    finding_type: 'duplicate_tracks',
    severity: 'info',
    entity_type: 'track',
    entity_id: '1',
    title: 'Duplicate: Creep by Radiohead',
    description: '2 copies found with similar title/artist',
    details: {
      count: 2,
      tracks: [
        {
          id: 1,
          title: 'Creep',
          artist: 'Radiohead',
          album: 'Pablo Honey',
          // MILLISECONDS, as stored in the tracks table
          duration: 238000,
          bitrate: 985,
          file_path: 'Radiohead/Pablo Honey/01-02 - Creep.flac',
        },
        {
          id: 2,
          title: 'Creep',
          artist: 'Radiohead',
          album: 'Pablo Honey',
          duration: 238000,
          bitrate: 900,
          file_path: 'Radiohead/Pablo Honey/01-02 - Creep (1).flac',
        },
      ],
    },
    ...over,
  }) as unknown as RepairFinding;

describe('FindingDetail duplicate rows', () => {
  it('shows the duration as a real time, not raw milliseconds (#1210)', () => {
    const { container } = render(
      <FindingDetail
        finding={duplicateFinding()}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
      />,
    );
    const text = container.textContent ?? '';
    // 238000ms is 3:58. It read "238000s" in the report screenshot.
    expect(text).toContain('3:58');
    expect(text).not.toContain('238000s');
  });

  it('still shows the bitrate beside it', () => {
    const { container } = render(
      <FindingDetail
        finding={duplicateFinding()}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
      />,
    );
    expect(container.textContent).toContain('985 kbps');
  });

  it('marks the copy a playlist points at, and keeps it over the better one (jadux)', () => {
    const base = duplicateFinding();
    const tracks = (base.details as { tracks: Record<string, unknown>[] }).tracks;
    const finding = duplicateFinding({
      details: {
        count: 2,
        tracks: [tracks[0], { ...tracks[1], playlists: ['Road Trip', 'Gym'] }],
      },
    });
    const { container } = render(
      <FindingDetail finding={finding} onKeepDuplicate={vi.fn()} onApplyCoverArt={vi.fn()} />,
    );
    const rows = container.querySelectorAll('.repair-detail-subitem');
    expect(rows[0].querySelector('.repair-in-playlist')).toBeNull();
    expect(rows[0].textContent).toContain('REMOVE');
    expect(rows[1].querySelector('.repair-in-playlist')?.textContent).toBe(
      'In playlist: Road Trip, Gym',
    );
    expect(rows[1].textContent).toContain('KEEP');
  });

  it('an old 3.6.1 duplicate finding is read-only and points at the Duplicate Detector', () => {
    // third #1062 review G16-3: its fixer is gone, so "keep this version"
    // opened a destructive confirm the server could only refuse
    const onKeep = vi.fn();
    const { container } = render(
      <FindingDetail
        finding={duplicateFinding()}
        onKeepDuplicate={onKeep}
        onApplyCoverArt={vi.fn()}
      />,
    );
    fireEvent.click(container.querySelectorAll('.repair-detail-subitem')[0]);
    expect(onKeep).not.toHaveBeenCalled();
    expect(container.textContent).toContain('Run the Duplicate Detector');
  });
});

const nativeFinding = (requiresConfirmation = false): RepairFinding =>
  duplicateFinding({
    finding_type: 'native_duplicate_tracks',
    entity_id: 'lib2:7',
    details: {
      schema: 'native_duplicate_review/v1',
      recommended_file_id: 102,
      requires_recording_confirmation: requiresConfirmation,
      tracks: [
        {
          id: 101,
          file_id: 101,
          track_id: 7,
          title: 'Song',
          artist: 'Artist',
          file_path: '/music/Song.flac',
          bitrate: 900,
          protected_reasons: ['manual_primary'],
        },
        {
          id: 102,
          file_id: 102,
          track_id: 7,
          title: 'Song',
          artist: 'Artist',
          file_path: '/music/Song.mp3',
          bitrate: 320,
          protected_reasons: [],
        },
        {
          id: 103,
          file_id: 103,
          track_id: 8,
          title: 'Song',
          artist: 'Artist',
          file_path: '/music/companion.mp3',
          protected_reasons: ['intentional_format', 'playlist_reference'],
          playlists: ['Road Trip'],
        },
      ],
    },
  });

describe('Native duplicate review', () => {
  it('uses the native recommendation, keeps protected copies, and selects an exact file', async () => {
    // no plan from the server: the scan's own view stands
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{}', { status: 500 })),
    );
    const select = vi.fn();
    const { container } = render(
      <FindingDetail
        finding={nativeFinding()}
        onKeepDuplicate={select}
        onApplyCoverArt={vi.fn()}
      />,
    );
    const rows = container.querySelectorAll('.repair-detail-subitem');
    expect(rows).toHaveLength(3);
    expect(rows[0].textContent).toContain('PROTECTED');
    expect(rows[1].textContent).toContain('KEEP');
    expect(rows[2].textContent).toContain('PROTECTED');
    expect(rows[2].textContent).toContain('Road Trip');
    expect(container.textContent).not.toContain('REMOVE');
    fireEvent.click(screen.getAllByRole('button', { name: 'Keep this file' })[1]);
    await waitFor(() => expect(select).toHaveBeenCalledWith(1, 'file-102', undefined));
    vi.unstubAllGlobals();
  });

  it('requires explicit same-recording confirmation before choosing a fuzzy copy', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{}', { status: 500 })),
    );
    const select = vi.fn();
    render(
      <FindingDetail
        finding={nativeFinding(true)}
        onKeepDuplicate={select}
        onApplyCoverArt={vi.fn()}
      />,
    );
    const pick = screen.getAllByRole('button', { name: 'Keep this file' })[1];
    expect(pick).toBeDisabled();
    fireEvent.click(pick);
    expect(select).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('checkbox', { name: /same recording/i }));
    fireEvent.click(pick);
    await waitFor(() => expect(select).toHaveBeenCalledWith(1, 'file-102:confirmed', undefined));
    fireEvent.click(screen.getByRole('button', { name: 'Keep Best' }));
    await waitFor(() =>
      expect(select).toHaveBeenLastCalledWith(1, 'keep_best:confirmed', undefined),
    );
    vi.unstubAllGlobals();
  });
});

const catalogueFinding = (eligible = true): RepairFinding =>
  duplicateFinding({
    finding_type: 'native_duplicate_releases',
    entity_type: 'album',
    entity_id: 'lib2:995',
    details: {
      schema: 'native_duplicate_releases/v1',
      merge_eligible: eligible,
      blocked_reasons: eligible ? [] : ['An acquisition is still active.'],
      albums: [995, 1125].map((album_id, index) => ({
        album_id,
        title: 'Ark',
        artist_name: 'Star Party',
        release_date: '2016-02-04',
        file_count: 0,
        provider_ids: { spotify: 'release-' + index },
        tracks: [
          {
            id: index + 1,
            title: 'Ark',
            duration: 180800,
            isrc: 'GB2LD2010147',
            evidence_source: 'cache:spotify:track-' + index,
          },
        ],
      })),
    },
  });

describe('Catalogue duplicate review', () => {
  it('compares fileless releases and selects the exact surviving album', () => {
    const choose = vi.fn();
    const { container } = render(
      <FindingDetail
        finding={catalogueFinding()}
        onKeepDuplicate={choose}
        onApplyCoverArt={vi.fn()}
      />,
    );
    expect(container.textContent).toContain('GB2LD2010147');
    expect(container.textContent).toContain('3:01');
    expect(container.textContent).toContain('release-1');
    fireEvent.click(screen.getByRole('button', { name: 'Merge into release #1125' }));
    expect(choose).toHaveBeenCalledWith(1, 'merge-1125');
    expect(container.textContent).not.toContain('quarantine');
    expect(container.textContent).not.toContain("Can't merge yet");
  });

  it('says up front why a blocked pair cannot be merged (#2146)', () => {
    // the buttons were disabled with the reasons as loose lines, so they read
    // as live buttons that did nothing
    const { container } = render(
      <FindingDetail
        finding={catalogueFinding(false)}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
      />,
    );
    const note = screen.getByRole('note');
    expect(note.textContent).toContain("Can't merge yet");
    expect(note.textContent).toContain('An acquisition is still active.');
    expect(note.textContent).toContain('run the Duplicate Detector again');
    expect(container.textContent).not.toContain('Select the release group to keep');
    expect(screen.getByRole('button', { name: 'Merge into release #1125' })).toHaveAttribute(
      'title',
      "Can't merge yet, the reason is above",
    );
  });

  it('explains an active-download blocker and disables merging', () => {
    render(
      <FindingDetail
        finding={catalogueFinding(false)}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
      />,
    );
    expect(screen.getByRole('note')).toHaveTextContent('An acquisition is still active.');
    expect(screen.getByRole('button', { name: 'Merge into release #995' })).toBeDisabled();
  });
});

describe('Library re-tag checks (Storm)', () => {
  const retag = {
    id: 9,
    finding_type: 'library_retag',
    severity: 'info',
    entity_type: 'track',
    entity_id: 'lib2:1',
    title: 'Tags out of date',
    description: '',
    details: {
      validation: { checks: { album: 'correct', albumartist: 'mismatch', genre: 'unknown' } },
      diff: [
        { file_key: 'album', file_value: 'Views', db_value: 'Views' },
        { file_key: 'album_artist', file_value: 'Jim O’Rourke', db_value: 'Jim O Rourke' },
      ],
    },
  } as unknown as RepairFinding;

  it('a genre or year that only differs is shown as left alone, not as a fault', () => {
    const quiet = {
      ...retag,
      details: {
        validation: {
          checks: { genre: 'differs', year: 'differs', total_discs: 'missing' },
          reference: { genres: ['Electronic'], year: 1996 },
        },
      },
    } as unknown as RepairFinding;
    const { container } = render(
      <FindingDetail finding={quiet} onKeepDuplicate={vi.fn()} onApplyCoverArt={vi.fn()} />,
    );
    const text = container.textContent ?? '';
    expect(text).toContain('differs from the library, which has Electronic. Left as it is');
    expect(text).toContain('differs from the library, which has 1996. Left as it is');
    // never the raw state word, and never dressed as something to fix
    expect(text).not.toMatch(/Genre\s*differs$/);
    expect(text).toContain('missing from the file');
  });

  it('says what the file has and what SoulSync would write for a mismatch', () => {
    const { container } = render(
      <FindingDetail finding={retag} onKeepDuplicate={vi.fn()} onApplyCoverArt={vi.fn()} />,
    );
    const text = container.textContent ?? '';
    expect(text).toContain('mismatch: file "Jim O’Rourke", SoulSync "Jim O Rourke"');
    // a correct field stays a single word
    expect(text).not.toContain('correct: file');
  });

  it('lists every field Apply Tags writes, source ids, siblings and hand edits too', () => {
    // third #1062 review G16-2: the checks grid has no row for these, so a
    // finding whose only drift was an id said every check was correct
    const finding = {
      ...retag,
      details: {
        validation: { checks: { title: 'correct' } },
        diff: [
          {
            field: 'MusicBrainz Recording ID',
            file_key: 'musicbrainz_recording_id',
            file_value: '',
            db_value: 'mb-1',
            changed: true,
          },
          { field: 'Title (song.mp3)', file_value: 'Old', db_value: 'New', changed: true },
          { field: 'Genre', file_value: 'Rock', db_value: 'Pop', changed: true, manual: true },
        ],
      },
    } as unknown as RepairFinding;
    const { container } = render(
      <FindingDetail finding={finding} onKeepDuplicate={vi.fn()} onApplyCoverArt={vi.fn()} />,
    );
    const text = container.textContent ?? '';
    expect(text).toContain('Apply Tags will write');
    expect(text).toContain('MusicBrainz Recording ID');
    expect(text).toContain('∅   →   mb-1');
    expect(text).toContain('Title (song.mp3)');
    expect(text).toContain('Rock   →   Pop   (set by hand)');
    // the checks still show, below
    expect(text).toContain('Tag checks');
  });
});

describe('FindingDetail split artists correction (#2150)', () => {
  const credit = 'K/DA; League Of Legends; Mimi Webb';
  const splitFinding = (status = 'pending'): RepairFinding =>
    ({
      id: 7,
      finding_type: 'comma_artist_split',
      severity: 'warning',
      status,
      entity_type: 'artist',
      entity_id: 'lib2:1',
      title: `Combined artist: ${credit}`,
      description: '',
      details: {
        combined_name: credit,
        split_artists: ['K', 'DA', 'League Of Legends', 'Mimi Webb'],
        new_display_artist: 'K; DA; League Of Legends; Mimi Webb',
        primary_artist: 'K',
      },
    }) as unknown as RepairFinding;

  it('sends the hand-edited split as the fix', () => {
    const onFixAction = vi.fn();
    render(
      <FindingDetail
        finding={splitFinding()}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
        onFixAction={onFixAction}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Edit split' }));
    const input = screen.getByLabelText('Split artists') as HTMLInputElement;
    expect(input.value).toBe('K; DA; League Of Legends; Mimi Webb');
    fireEvent.change(input, { target: { value: 'K/DA; League Of Legends; Mimi Webb' } });
    fireEvent.click(screen.getByRole('button', { name: 'Apply this split' }));
    expect(onFixAction).toHaveBeenCalledWith(
      expect.objectContaining({ id: 7 }),
      'split:K/DA; League Of Legends; Mimi Webb',
    );
  });

  it('asks before keeping the whole credit as one artist', async () => {
    const onFixAction = vi.fn();
    const confirm = vi.fn().mockResolvedValue(true);
    window.showConfirmDialog = confirm as typeof window.showConfirmDialog;
    render(
      <FindingDetail
        finding={splitFinding()}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
        onFixAction={onFixAction}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'One artist' }));
    await vi.waitFor(() => expect(onFixAction).toHaveBeenCalled());
    expect(confirm).toHaveBeenCalledTimes(1);
    expect(onFixAction).toHaveBeenCalledWith(expect.objectContaining({ id: 7 }), 'keep_whole');
  });

  it('offers no correction on a finding that is already settled', () => {
    render(
      <FindingDetail
        finding={splitFinding('resolved')}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
        onFixAction={vi.fn()}
      />,
    );
    expect(screen.queryByRole('button', { name: 'Edit split' })).toBeNull();
  });
});

describe('#2794: a re-tag finding can go the other way', () => {
  const retag = (status = 'pending') =>
    ({
      id: 11,
      job_id: 'library_retag',
      finding_type: 'library_retag',
      severity: 'info',
      status,
      entity_type: 'track',
      entity_id: 'lib2:5',
      title: 'Tags behind: Pink',
      description: '',
      details: {},
    }) as unknown as RepairFinding;

  it('asks, then sends use_file_tags', async () => {
    const onFixAction = vi.fn();
    const confirm = vi.fn().mockResolvedValue(true);
    window.showConfirmDialog = confirm as typeof window.showConfirmDialog;
    render(
      <FindingDetail
        finding={retag()}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
        onFixAction={onFixAction}
      />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Use file tags instead' }));
    await vi.waitFor(() => expect(onFixAction).toHaveBeenCalled());
    expect(String(confirm.mock.calls[0][0].message)).toContain('The file is not changed');
    expect(onFixAction).toHaveBeenCalledWith(expect.objectContaining({ id: 11 }), 'use_file_tags');
  });

  it('is not offered on a settled finding', () => {
    render(
      <FindingDetail
        finding={retag('resolved')}
        onKeepDuplicate={vi.fn()}
        onApplyCoverArt={vi.fn()}
        onFixAction={vi.fn()}
      />,
    );
    expect(screen.queryByRole('button', { name: 'Use file tags instead' })).toBeNull();
  });
});
