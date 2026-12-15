/**
 * The download row's import note (video_downloads.import_note, JSON): how
 * the file went into the library (hardlinked, copied, moved, #2763) and,
 * for a pack, what went where (#2764). Read into the sheet's facts.
 */

export interface VdlPackPlaced {
  file?: string;
  title?: string | null;
  year?: number | string | null;
  dest?: string | null;
  why?: string | null;
}

export interface VdlPackNote {
  episodes?: number;
  specials?: number;
  failed?: number;
  movies?: VdlPackPlaced[];
  extras?: VdlPackPlaced[];
  needs_hand?: VdlPackPlaced[];
  not_placed?: VdlPackPlaced[];
}

export interface VdlImportNote {
  transfer?: 'hardlink' | 'copy' | 'move' | string;
  transfer_note?: string;
  pack?: VdlPackNote;
}

export function vdlImportNote(raw: unknown): VdlImportNote | null {
  if (!raw) return null;
  if (typeof raw === 'object') return raw as VdlImportNote;
  try {
    const v = JSON.parse(String(raw)) as unknown;
    return v && typeof v === 'object' ? (v as VdlImportNote) : null;
  } catch {
    return null;
  }
}

const TRANSFER_WORD: Record<string, string> = {
  hardlink: 'Hardlinked',
  copy: 'Copied',
  move: 'Moved',
};

/** "Hardlinked: one file on disk ..." for the Placed fact */
export function vdlTransferLine(note: VdlImportNote | null): string {
  if (!note?.transfer) return '';
  const said = (note.transfer_note || '').trim();
  return said || TRANSFER_WORD[note.transfer] || note.transfer;
}

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function fileName(p: string | undefined): string {
  return String(p || '')
    .split(/[\\/]/)
    .pop() as string;
}

function named(m: VdlPackPlaced): string {
  const t = m.title || fileName(m.file);
  return m.year ? `${t} (${m.year})` : t;
}

/** the pack's facts: what went where, what needs a hand */
export function vdlPackFacts(note: VdlImportNote | null): [string, string][] {
  const p = note?.pack;
  if (!p) return [];
  const parts: string[] = [];
  if (p.episodes) parts.push(plural(p.episodes, 'episode', 'episodes'));
  if (p.specials) parts.push(plural(p.specials, 'special (season 0)', 'specials (season 0)'));
  if (p.movies?.length) parts.push(plural(p.movies.length, 'movie', 'movies'));
  if (p.extras?.length) parts.push(plural(p.extras.length, 'extra', 'extras'));
  const out: [string, string][] = [];
  if (parts.length) out.push(['In the library', parts.join(', ')]);
  if (p.movies?.length) out.push(['Movies', p.movies.map(named).join(' · ')]);
  if (p.extras?.length) {
    const where = p.extras.find((e) => e.dest)?.dest;
    out.push([
      'Extras',
      where
        ? `${plural(p.extras.length, 'file', 'files')} in ${String(where)
            .split(/[\\/]/)
            .slice(-2, -1)
            .join('')}`
        : plural(p.extras.length, 'file', 'files'),
    ]);
  }
  if (p.needs_hand?.length)
    out.push([
      'Needs a hand',
      p.needs_hand.map((m) => `${fileName(m.file)}${m.why ? `: ${m.why}` : ''}`).join(' · '),
    ]);
  if (p.not_placed?.length)
    out.push([
      'Not placed',
      p.not_placed.map((m) => `${fileName(m.file)}${m.why ? `: ${m.why}` : ''}`).join(' · '),
    ]);
  if (p.failed) out.push(['Refused', plural(p.failed, 'file', 'files')]);
  return out;
}
