// #3217: one album, one genre in the library and another in its files
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import type { RepairFinding } from '../-tools.types';

import { describeFinding, readApplied } from '../-tools.finding-copy';
import { AlbumGenreFinding } from './album-genre-finding';

const finding = (over: Partial<RepairFinding> = {}): RepairFinding =>
  ({
    id: 5,
    job_id: 'one_genre',
    finding_type: 'album_genre_differs',
    entity_type: 'album',
    entity_id: 'lib2:1',
    status: 'pending',
    title: 'Two genres: Night Bus by The Paper Kites',
    details: {
      album_title: 'Night Bus',
      artist_name: 'The Paper Kites',
      library_genres: ['Metal'],
      file_genres: [
        { genres: ['Nu Metal', 'Rap Rock'], files: 11 },
        { genres: [], files: 1 },
      ],
      new_genres: ['Rapcore'],
    },
    ...over,
  }) as unknown as RepairFinding;

const rows = () =>
  screen.getAllByRole('row').map((row) =>
    Array.from(row.children)
      .filter((cell) => !cell.getAttribute('aria-hidden'))
      .map((cell) => cell.textContent?.trim()),
  );

describe('an album with two genres', () => {
  it('shows what the library and the files say and what both would get', () => {
    render(<AlbumGenreFinding finding={finding()} onUndo={vi.fn()} />);
    expect(rows()).toEqual([
      ['Tag', 'Now', 'New'],
      ['Library', 'Metal', 'Rapcore'],
      ['11 files', 'Nu Metal, Rap Rock', 'Rapcore'],
      ['1 file', 'Empty', 'Rapcore'],
    ]);
    // nothing was applied, so there is nothing to undo
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('says it in words on the card', () => {
    const copy = describeFinding(finding(), 'Use New Genre');
    expect([copy.title, copy.sub]).toEqual(['Night Bus', 'The Paper Kites']);
    expect(copy.problem).toBe('The Library and the files of this album do not say the same genre.');
    expect(copy.fix).toBe('Use New Genre writes Rapcore into both.');
  });

  it('keeps what both said before, each once, with the way back', () => {
    const genre = (before: string) => [{ key: 'genre', label: 'Genre', before, after: 'Rapcore' }];
    const done = finding({
      status: 'resolved',
      details: {
        ...finding().details,
        applied: {
          at: '2027-01-01T10:00:00+00:00',
          changes: [
            { path: '', library: { album_id: 1, genres: '["Metal"]' }, fields: genre('Metal') },
            { path: '/music/a.flac', fields: genre('Rock') },
            { path: '/music/b.flac', fields: genre('Rock') },
          ],
        },
      },
    } as unknown as Partial<RepairFinding>);
    const onUndo = vi.fn();
    render(<AlbumGenreFinding finding={done} onUndo={onUndo} />);
    expect(rows()).toEqual([
      ['Tag', 'Was', 'Now'],
      ['Library', 'Metal', 'Rapcore'],
      ['2 files', 'Rock', 'Rapcore'],
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Undo changes' }));
    expect(onUndo).toHaveBeenCalledWith(done);
    expect(readApplied(done.details)?.files.map((file) => file.library)).toEqual([
      true,
      false,
      false,
    ]);
  });
});
