/**
 * The live tv guide's own filters (#2695), beside All / Favorites / ...:
 * the lineup's groups (every one this profile may see, searchable, with
 * pinned ones as one-tap chips), a genre from the feed's categories, and the
 * feed's marks (LIVE, NEW, REPEAT, PREMIERE, HD). A channel passes when it is
 * in any picked group and something on it in the window matches the genre
 * and marks. Kept per profile on this device; the grid and On now read the
 * same selection.
 */

import { useEffect, useRef, useState } from 'react';

import type { LiveGroup } from '../-lib/live';

import {
  BADGE_LABEL,
  BADGE_WORDS,
  NO_LIVE_FILTERS,
  liveFiltersActive,
  type LiveBadge,
  type LiveFilters,
} from '../-lib/live-marks';
import s from './live-guide-filters.module.css';

const MARKS: LiveBadge[] = ['live', 'new', 'repeat', 'premiere', 'hd'];

interface Saved {
  filters: LiveFilters;
  pinned: string[];
}

const storeKey = (profileId: number) => `soulsync.guide.live-filters.${profileId}`;

export function readLiveFilters(profileId: number): Saved {
  try {
    const raw = JSON.parse(
      window.localStorage.getItem(storeKey(profileId)) || 'null',
    ) as Partial<Saved> | null;
    const f = (raw?.filters ?? {}) as Partial<LiveFilters>;
    return {
      filters: {
        groups: Array.isArray(f.groups) ? f.groups.filter((g) => typeof g === 'string') : [],
        genre: typeof f.genre === 'string' ? f.genre : '',
        marks: Array.isArray(f.marks)
          ? f.marks.filter((m): m is LiveBadge => MARKS.includes(m as LiveBadge))
          : [],
      },
      pinned: Array.isArray(raw?.pinned) ? raw.pinned.filter((g) => typeof g === 'string') : [],
    };
  } catch {
    return { filters: NO_LIVE_FILTERS, pinned: [] };
  }
}

export function useLiveFilters(profileId: number) {
  const [saved, setSaved] = useState<Saved>(() => readLiveFilters(profileId));
  useEffect(() => setSaved(readLiveFilters(profileId)), [profileId]);
  const update = (next: Saved) => {
    setSaved(next);
    try {
      window.localStorage.setItem(storeKey(profileId), JSON.stringify(next));
    } catch {
      /* private mode: kept for the visit */
    }
  };
  return {
    filters: saved.filters,
    pinned: saved.pinned,
    setFilters: (filters: LiveFilters) => update({ ...saved, filters }),
    setPinned: (pinned: string[]) => update({ ...saved, pinned }),
    reset: () => update({ ...saved, filters: NO_LIVE_FILTERS }),
  };
}

const lower = (x: string) => x.toLowerCase();

export function LiveGuideFilters({
  groups,
  genres,
  filters,
  pinned,
  onChange,
  onPin,
}: {
  groups: readonly LiveGroup[];
  genres: readonly string[];
  filters: LiveFilters;
  pinned: readonly string[];
  onChange: (next: LiveFilters) => void;
  onPin: (next: string[]) => void;
}) {
  const [open, setOpen] = useState(false);
  const [find, setFind] = useState('');
  const pop = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (pop.current && !pop.current.contains(e.target as Node)) setOpen(false);
    };
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setOpen(false);
    document.addEventListener('mousedown', away);
    document.addEventListener('keydown', esc);
    return () => {
      document.removeEventListener('mousedown', away);
      document.removeEventListener('keydown', esc);
    };
  }, [open]);

  const picked = new Set(filters.groups.map(lower));
  const toggleGroup = (name: string) =>
    onChange({
      ...filters,
      groups: picked.has(lower(name))
        ? filters.groups.filter((g) => lower(g) !== lower(name))
        : [...filters.groups, name],
    });
  const togglePin = (name: string) =>
    onPin(
      pinned.some((p) => lower(p) === lower(name))
        ? pinned.filter((p) => lower(p) !== lower(name))
        : [...pinned, name],
    );
  const toggleMark = (m: LiveBadge) =>
    onChange({
      ...filters,
      marks: filters.marks.includes(m)
        ? filters.marks.filter((x) => x !== m)
        : [...filters.marks, m],
    });
  const named = groups.filter((g) => g.name);
  const shownGroups = named.filter((g) => lower(g.name).includes(lower(find.trim())));
  const pinnedHere = pinned.filter((p) => named.some((g) => lower(g.name) === lower(p)));
  const active = liveFiltersActive(filters);

  return (
    <div className={s.bar} role="group" aria-label="Live TV filters">
      {named.length ? (
        <div className={s.groupPick} ref={pop}>
          <button
            type="button"
            className={s.chip}
            aria-haspopup="dialog"
            aria-expanded={open}
            aria-pressed={filters.groups.length > 0}
            onClick={() => setOpen((o) => !o)}
            data-nav
          >
            Groups{filters.groups.length ? ` · ${filters.groups.length}` : ''}
          </button>
          {open ? (
            <div className={s.pop} role="dialog" aria-label="Channel groups">
              <input
                type="search"
                className={s.find}
                placeholder="Find a group"
                aria-label="Find a group"
                value={find}
                onChange={(e) => setFind(e.target.value)}
                autoFocus
              />
              <div className={s.list}>
                {shownGroups.map((g) => {
                  const on = picked.has(lower(g.name));
                  const isPinned = pinned.some((p) => lower(p) === lower(g.name));
                  return (
                    <div key={g.name} className={s.row}>
                      <label className={s.check}>
                        <input type="checkbox" checked={on} onChange={() => toggleGroup(g.name)} />
                        <span className={s.name}>{g.name}</span>
                        <span className={s.count}>{g.channels}</span>
                      </label>
                      <button
                        type="button"
                        className={s.pin}
                        aria-pressed={isPinned}
                        aria-label={isPinned ? `Unpin ${g.name}` : `Pin ${g.name}`}
                        title={isPinned ? 'Unpin' : 'Pin as a shortcut'}
                        onClick={() => togglePin(g.name)}
                      >
                        {isPinned ? '★' : '☆'}
                      </button>
                    </div>
                  );
                })}
                {!shownGroups.length ? <p className={s.none}>No group called that.</p> : null}
              </div>
              {filters.groups.length ? (
                <button
                  type="button"
                  className={s.clear}
                  onClick={() => onChange({ ...filters, groups: [] })}
                >
                  Clear all
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
      ) : null}
      {pinnedHere.map((name) => (
        <button
          key={name}
          type="button"
          className={s.chip}
          aria-pressed={picked.has(lower(name))}
          onClick={() => toggleGroup(name)}
          data-nav
        >
          {name}
        </button>
      ))}
      {genres.length ? (
        <select
          className={s.genre}
          aria-label="Genre"
          value={filters.genre}
          onChange={(e) => onChange({ ...filters, genre: e.target.value })}
          data-nav
        >
          <option value="">Any genre</option>
          {genres.map((g) => (
            <option key={g} value={g}>
              {g}
            </option>
          ))}
        </select>
      ) : null}
      {MARKS.map((m) => (
        <button
          key={m}
          type="button"
          className={s.chip}
          aria-pressed={filters.marks.includes(m)}
          title={BADGE_WORDS[m]}
          onClick={() => toggleMark(m)}
          data-nav
        >
          {BADGE_LABEL[m]}
        </button>
      ))}
      {active ? (
        <button
          type="button"
          className={s.reset}
          onClick={() => onChange(NO_LIVE_FILTERS)}
          data-nav
        >
          Reset
        </button>
      ) : null}
    </div>
  );
}
