import { describe, expect, it } from 'vitest';

import { vdlImportNote, vdlPackFacts, vdlTransferLine } from './-vdl.import-note';

describe('import note (#2763, #2764)', () => {
  it('reads how the file went in', () => {
    const note = vdlImportNote(
      JSON.stringify({ transfer: 'copy', transfer_note: "Copied. Hardlinks aren't possible here" }),
    );
    expect(vdlTransferLine(note)).toBe("Copied. Hardlinks aren't possible here");
    expect(vdlTransferLine(vdlImportNote({ transfer: 'hardlink' }))).toBe('Hardlinked');
    expect(vdlTransferLine(vdlImportNote('not json'))).toBe('');
    expect(vdlTransferLine(null)).toBe('');
  });

  it('says what a pack put where', () => {
    const facts = vdlPackFacts(
      vdlImportNote({
        pack: {
          episodes: 280,
          specials: 3,
          movies: [
            { file: '/dl/Films/sp.mkv', title: 'South Park: Bigger, Longer & Uncut', year: 1999 },
          ],
          extras: [{ file: '/dl/Bonus/a.mkv', dest: '/tv/South Park (1997)/Other/a.mkv' }],
          needs_hand: [{ file: '/dl/Films/Mystery (2003).mkv', why: 'no single TMDB movie' }],
          not_placed: [],
          failed: 1,
        },
      }),
    );
    expect(facts).toEqual([
      ['In the library', '280 episodes, 3 specials (season 0), 1 movie, 1 extra'],
      ['Movies', 'South Park: Bigger, Longer & Uncut (1999)'],
      ['Extras', '1 file in Other'],
      ['Needs a hand', 'Mystery (2003).mkv: no single TMDB movie'],
      ['Refused', '1 file'],
    ]);
    expect(vdlPackFacts(vdlImportNote({ transfer: 'move' }))).toEqual([]);
  });
});
