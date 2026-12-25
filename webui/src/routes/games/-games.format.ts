/**
 * Pure presentation logic for the games pages: the owned verdict's
 * words, completeness, player counts, genre parsing. Kept free of
 * React and fetching so it unit-tests directly.
 */

import { stampText } from '@/lib/server-time';

import type {
  GamesLibraryItem,
  GamesMetadata,
  GamesSavesResponse,
  GamesSaveStateRecord,
} from './-games.types';

export type OwnedState = 'owned' | 'partial' | 'missing';

/**
 * The three states a catalog game can be in. Owned means the full rom
 * set is filed (the server's verdict); a game with some roms filed is
 * partial — in progress, never owned, never plain missing.
 */
export function ownedState(
  item: Pick<GamesLibraryItem, 'owned' | 'roms_owned' | 'roms_total'>,
): OwnedState {
  if (item.owned) return 'owned';
  if (item.roms_owned > 0 && item.roms_total > 0) return 'partial';
  return 'missing';
}

export function ownedLabel(
  item: Pick<GamesLibraryItem, 'owned' | 'roms_owned' | 'roms_total'> &
    Partial<Pick<GamesLibraryItem, 'disc_count' | 'discs_owned'>>,
): string {
  switch (ownedState(item)) {
    case 'owned':
      return item.disc_count && item.disc_count > 1 ? `Owned · ${item.disc_count} discs` : 'Owned';
    case 'partial':
      // a multi-disc game counts its discs, not their rom files
      return item.disc_count && item.disc_count > 1
        ? `${item.discs_owned ?? 0} of ${item.disc_count} discs`
        : `${item.roms_owned} of ${item.roms_total} roms`;
    default:
      return 'Missing';
  }
}

/** 0..1 completeness as a whole percent, the dashboard's headline. */
export function completenessPct(completeness: number): string {
  return `${Math.round(completeness * 100)}%`;
}

/** The metadata's genres: stored as a JSON array string; anything else reads as none. */
export function parseGenres(genres: string | null | undefined): string[] {
  if (!genres) return [];
  try {
    const parsed: unknown = JSON.parse(genres);
    if (Array.isArray(parsed)) return parsed.filter((g): g is string => typeof g === 'string');
  } catch {
    /* not JSON: fall through to the plain-string reading */
  }
  return genres.trim() ? [genres.trim()] : [];
}

/**
 * The player-count line for the detail page: the offline/online maxima
 * IGDB reports, plus the co-op and splitscreen flags when set.
 */
export function playersLabel(metadata: GamesMetadata | null): string | null {
  if (!metadata) return null;
  const parts: string[] = [];
  const offline = metadata.max_players_offline ?? 0;
  const online = metadata.max_players_online ?? 0;
  const max = Math.max(offline, online);
  if (max === 1) parts.push('1 player');
  else if (max > 1) parts.push(`Up to ${max} players`);
  if (metadata.coop) parts.push('Co-op');
  if (metadata.splitscreen) parts.push('Splitscreen');
  return parts.length ? parts.join(' · ') : null;
}

/** The art placeholder's mark: the title's initials, never the full name twice. */
export function initialsFor(name: string): string {
  // a dat name's (USA) or [b] isn't a word of the title
  const title = name.replace(/\([^)]*\)|\[[^\]]*\]/g, ' ');
  const words = title.match(/[\p{L}\p{N}][^\s]*/gu) ?? name.match(/\S+/g) ?? ['?'];
  return (words.length > 1 ? words[0][0] + words[1][0] : words[0].slice(0, 2)).toUpperCase();
}

/** a save state by the name the player knows it: their quick saves are #1 to #4 */
export function stateName(st: Pick<GamesSaveStateRecord, 'kind' | 'slot' | 'label'>): string {
  if (st.kind === 'instant_resume') return 'Instant Resume';
  // a slot is saved under its number from 0 ("Slot 0")
  if (!st.label || /^Slot \d+$/.test(st.label)) return `Slot ${st.slot + 1}`;
  return st.label;
}

/** what a game's own save is called on its console */
export function saveName(saves: Pick<GamesSavesResponse, 'kind'>): string {
  if (saves.kind === 'console') return 'In-game saves';
  return saves.kind === 'card' ? 'Memory card' : 'Battery save';
}

/** the line under it: when it was last written, or why there's nothing to show */
export function saveText(saves: Pick<GamesSavesResponse, 'kind' | 'note' | 'sram'>): string {
  if (saves.sram)
    return `Last saved ${stampText(saves.sram.updated_at)} · ${formatBytes(saves.sram.size)}`;
  if (saves.kind === 'console') return saves.note;
  return 'Nothing yet. Save inside the game and it shows up here.';
}

/** Bytes as the rom list shows them: exact under a KB, else one decimal. */
export function formatBytes(size: number | null | undefined): string {
  if (size === null || size === undefined) return '—';
  if (size < 1024) return `${size} B`;
  const units = ['KB', 'MB', 'GB'];
  let value = size / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(1)} ${units[unit]}`;
}
