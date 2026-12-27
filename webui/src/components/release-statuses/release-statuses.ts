/**
 * #2175: MusicBrainz release statuses a watchlist lets through.
 *
 * Library wide in the watchlist defaults, with an override per artist (null
 * follows the library). Only MusicBrainz has statuses: a release from any
 * other source, or with no status, always gets through. The server is the
 * source of truth (core/release_statuses.py); these mirror its order.
 */

import { t as i18nT } from '@/i18n';

export const RELEASE_STATUSES = [
  'official',
  'promotion',
  'bootleg',
  'pseudo-release',
  'withdrawn',
  'expunged',
  'cancelled',
] as const;

export type ReleaseStatus = (typeof RELEASE_STATUSES)[number];

export const RELEASE_STATUS_COPY: Record<ReleaseStatus, { label: string; hint: string }> = {
  official: {
    get label() {
      return i18nT('common.releaseStatuses.official.label', { defaultValue: 'Official' });
    },
    get hint() {
      return i18nT('common.releaseStatuses.official.hint', {
        defaultValue: 'Released by the artist or their label',
      });
    },
  },
  promotion: {
    get label() {
      return i18nT('common.releaseStatuses.promotion.label', { defaultValue: 'Promotion' });
    },
    get hint() {
      return i18nT('common.releaseStatuses.promotion.hint', {
        defaultValue: 'Promos and giveaways',
      });
    },
  },
  bootleg: {
    get label() {
      return i18nT('common.releaseStatuses.bootleg.label', { defaultValue: 'Bootleg' });
    },
    get hint() {
      return i18nT('common.releaseStatuses.bootleg.hint', { defaultValue: 'Unofficial releases' });
    },
  },
  'pseudo-release': {
    get label() {
      return i18nT('common.releaseStatuses.pseudoRelease.label', {
        defaultValue: 'Pseudo-Release',
      });
    },
    get hint() {
      return i18nT('common.releaseStatuses.pseudoRelease.hint', {
        defaultValue: 'Translated or transliterated track listings',
      });
    },
  },
  withdrawn: {
    get label() {
      return i18nT('common.releaseStatuses.withdrawn.label', { defaultValue: 'Withdrawn' });
    },
    get hint() {
      return i18nT('common.releaseStatuses.withdrawn.hint', {
        defaultValue: 'Released, then pulled',
      });
    },
  },
  expunged: {
    get label() {
      return i18nT('common.releaseStatuses.expunged.label', { defaultValue: 'Expunged' });
    },
    get hint() {
      return i18nT('common.releaseStatuses.expunged.hint', {
        defaultValue: 'Withdrawn and disowned by the artist',
      });
    },
  },
  cancelled: {
    get label() {
      return i18nT('common.releaseStatuses.cancelled.label', { defaultValue: 'Cancelled' });
    },
    get hint() {
      return i18nT('common.releaseStatuses.cancelled.hint', {
        defaultValue: 'Announced but never released',
      });
    },
  },
};

/** A server list as known statuses, in MusicBrainz's order. Nothing usable
 *  reads as every status, which is what the server does too. */
export function normalizeStatuses(value: unknown): ReleaseStatus[] {
  if (!Array.isArray(value)) return [...RELEASE_STATUSES];
  const wanted = new Set(value.map((item) => String(item).trim().toLowerCase()));
  const statuses = RELEASE_STATUSES.filter((status) => wanted.has(status));
  return statuses.length > 0 ? statuses : [...RELEASE_STATUSES];
}

/** An artist's own statuses, or null when it follows the library. */
export function normalizeOverride(value: unknown): ReleaseStatus[] | null {
  if (!Array.isArray(value) || value.length === 0) return null;
  return normalizeStatuses(value);
}

export function toggleStatus(
  current: readonly ReleaseStatus[],
  status: ReleaseStatus,
  on: boolean,
): ReleaseStatus[] {
  const next = new Set(current);
  if (on) next.add(status);
  else next.delete(status);
  return RELEASE_STATUSES.filter((value) => next.has(value));
}

export function allStatuses(statuses: readonly ReleaseStatus[]): boolean {
  return RELEASE_STATUSES.every((status) => statuses.includes(status));
}

/** "every status" or "Official, Promotion": the short form a hint uses. */
export function describeStatuses(statuses: readonly ReleaseStatus[]): string {
  if (allStatuses(statuses))
    return i18nT('common.releaseStatuses.every', { defaultValue: 'every status' });
  return statuses.map((status) => RELEASE_STATUS_COPY[status].label).join(', ');
}
