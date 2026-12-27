/**
 * The download row's import note (video_downloads.import_note, JSON): how
 * the file went into the library (hardlinked, copied, moved, #2763) and,
 * for a pack, what went where (#2764). Read into the sheet's facts.
 */

import type { TFunction } from 'i18next';

import { t as i18nT } from '@/i18n';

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

function transferWord(kind: string, t: TFunction): string {
  switch (kind) {
    case 'hardlink':
      return t('downloads.vdlImportNote.hardlinked', { defaultValue: 'Hardlinked' });
    case 'copy':
      return t('downloads.vdlImportNote.copied', { defaultValue: 'Copied' });
    case 'move':
      return t('downloads.vdlImportNote.moved', { defaultValue: 'Moved' });
    default:
      return kind;
  }
}

/** "Hardlinked: one file on disk ..." for the Placed fact */
export function vdlTransferLine(note: VdlImportNote | null, t: TFunction = i18nT): string {
  if (!note?.transfer) return '';
  const said = (note.transfer_note || '').trim();
  return said || transferWord(note.transfer, t);
}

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
export function vdlPackFacts(note: VdlImportNote | null, t: TFunction = i18nT): [string, string][] {
  const p = note?.pack;
  if (!p) return [];
  const parts: string[] = [];
  if (p.episodes)
    parts.push(
      t('downloads.vdlImportNote.episodes', {
        count: p.episodes,
        defaultValue_one: '{{count}} episode',
        defaultValue_other: '{{count}} episodes',
      }),
    );
  if (p.specials)
    parts.push(
      t('downloads.vdlImportNote.specials', {
        count: p.specials,
        defaultValue_one: '{{count}} special (season 0)',
        defaultValue_other: '{{count}} specials (season 0)',
      }),
    );
  if (p.movies?.length)
    parts.push(
      t('downloads.vdlImportNote.movies', {
        count: p.movies.length,
        defaultValue_one: '{{count}} movie',
        defaultValue_other: '{{count}} movies',
      }),
    );
  if (p.extras?.length)
    parts.push(
      t('downloads.vdlImportNote.extras', {
        count: p.extras.length,
        defaultValue_one: '{{count}} extra',
        defaultValue_other: '{{count}} extras',
      }),
    );
  const out: [string, string][] = [];
  if (parts.length)
    out.push([
      t('downloads.vdlImportNote.inTheLibrary', { defaultValue: 'In the library' }),
      parts.join(', '),
    ]);
  if (p.movies?.length)
    out.push([
      t('downloads.vdlImportNote.moviesLabel', { defaultValue: 'Movies' }),
      p.movies.map(named).join(' · '),
    ]);
  if (p.extras?.length) {
    const where = p.extras.find((e) => e.dest)?.dest;
    out.push([
      t('downloads.vdlImportNote.extrasLabel', { defaultValue: 'Extras' }),
      where
        ? t('downloads.vdlImportNote.extrasInFolder', {
            count: p.extras.length,
            defaultValue_one: '{{count}} file in {{folder}}',
            defaultValue_other: '{{count}} files in {{folder}}',
            folder: String(where).split(/[\\/]/).slice(-2, -1).join(''),
          })
        : t('downloads.vdlImportNote.files', {
            count: p.extras.length,
            defaultValue_one: '{{count}} file',
            defaultValue_other: '{{count}} files',
          }),
    ]);
  }
  if (p.needs_hand?.length)
    out.push([
      t('downloads.vdlImportNote.needsHand', { defaultValue: 'Needs a hand' }),
      p.needs_hand.map((m) => `${fileName(m.file)}${m.why ? `: ${m.why}` : ''}`).join(' · '),
    ]);
  if (p.not_placed?.length)
    out.push([
      t('downloads.vdlImportNote.notPlaced', { defaultValue: 'Not placed' }),
      p.not_placed.map((m) => `${fileName(m.file)}${m.why ? `: ${m.why}` : ''}`).join(' · '),
    ]);
  if (p.failed)
    out.push([
      t('downloads.vdlImportNote.refused', { defaultValue: 'Refused' }),
      t('downloads.vdlImportNote.files', {
        count: p.failed,
        defaultValue_one: '{{count}} file',
        defaultValue_other: '{{count}} files',
      }),
    ]);
  return out;
}
