import { useMemo } from 'react';

import { Skeleton } from '@/components/primitives';
import { t as i18nT, useTranslation } from '@/i18n';

import type { StudioFilters, StudioTrack, TrackId } from '../-sample-studio.types';

import { QUALITY_TIER_LABEL, qualityTier, tempoBucket } from '../-sample-studio.helpers';
import { DEFAULT_FILTERS } from '../-sample-studio.types';
import styles from './sample-studio-page.module.css';

interface LibraryPanelProps {
  tracks: StudioTrack[];
  isLoading: boolean;
  searchError: boolean;
  query: string;
  onQueryChange: (q: string) => void;
  filters: StudioFilters;
  onFiltersChange: (f: StudioFilters) => void;
  selectedId: TrackId | null;
  onSelect: (track: StudioTrack) => void;
}

const QUALITY_OPTIONS = [
  {
    key: 'all',
    get label() {
      return i18nT('sampleStudio.library.qualityAll', { defaultValue: 'Quality' });
    },
  },
  {
    key: 'hires',
    get label() {
      return QUALITY_TIER_LABEL.hires;
    },
  },
  {
    key: 'lossless',
    get label() {
      return QUALITY_TIER_LABEL.lossless;
    },
  },
  {
    key: 'high',
    get label() {
      return QUALITY_TIER_LABEL.high;
    },
  },
  {
    key: 'other',
    get label() {
      return QUALITY_TIER_LABEL.other;
    },
  },
] as const;

const TEMPO_OPTIONS = [
  {
    key: 'all',
    get label() {
      return i18nT('sampleStudio.library.tempoAll', { defaultValue: 'Tempo' });
    },
  },
  {
    key: 'slow',
    get label() {
      return i18nT('sampleStudio.library.tempoSlow', { defaultValue: 'Under 100 BPM' });
    },
  },
  { key: 'mid', label: '100–120 BPM' },
  { key: 'fast', label: '120–140 BPM' },
  { key: 'fastest', label: '140+ BPM' },
] as const;

const LENGTH_OPTIONS = [
  {
    key: 'all',
    get label() {
      return i18nT('sampleStudio.library.lengthAll', { defaultValue: 'Length' });
    },
  },
  {
    key: 'short',
    get label() {
      return i18nT('sampleStudio.library.lengthShort', { defaultValue: 'Under 2 min' });
    },
  },
  {
    key: 'medium',
    get label() {
      return i18nT('sampleStudio.library.lengthMedium', { defaultValue: '2–5 min' });
    },
  },
  {
    key: 'long',
    get label() {
      return i18nT('sampleStudio.library.lengthLong', { defaultValue: '5+ min' });
    },
  },
] as const;

/** One compact filter: a native select styled as a pill, amber once set. */
function FilterSelect<K extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: K;
  options: readonly { key: K; label: string }[];
  onChange: (key: K) => void;
}) {
  return (
    <select
      className={styles.filterSelect}
      aria-label={label}
      data-active={value !== 'all'}
      value={value}
      onChange={(e) => onChange(e.target.value as K)}
    >
      {options.map((o) => (
        <option key={o.key} value={o.key}>
          {o.label}
        </option>
      ))}
    </select>
  );
}

function lengthBucket(duration: number | null | undefined): 'short' | 'medium' | 'long' | null {
  if (typeof duration !== 'number' || !Number.isFinite(duration) || duration <= 0) return null;
  if (duration < 120) return 'short';
  if (duration < 300) return 'medium';
  return 'long';
}

export function LibraryPanel({
  tracks,
  isLoading,
  searchError,
  query,
  onQueryChange,
  filters,
  onFiltersChange,
  selectedId,
  onSelect,
}: LibraryPanelProps) {
  const { t } = useTranslation();
  const filtersActive =
    filters.quality !== 'all' || filters.tempo !== 'all' || filters.length !== 'all';
  const filtered = useMemo(() => {
    return tracks.filter((t) => {
      if (filters.quality !== 'all') {
        const tier = qualityTier(t.bitrate, t.file_path);
        if (tier !== filters.quality) return false;
      }
      if (filters.tempo !== 'all') {
        // Library BPM column; unknown BPM can't be excluded by a tempo filter.
        const bucket = tempoBucket(t.bpm);
        if (bucket !== null && bucket !== filters.tempo) return false;
      }
      if (filters.length !== 'all' && lengthBucket(t.duration) !== filters.length) {
        return false;
      }
      return true;
    });
  }, [tracks, filters]);

  return (
    <div className={styles.column}>
      <div className={styles.columnHeader}>
        <span>{t('sampleStudio.library.title', { defaultValue: 'Library' })}</span>
        <span className={styles.resultCount}>
          {t('sampleStudio.library.resultCount', {
            count: filtered.length,
            defaultValue: '{{count}} tracks',
          })}
        </span>
      </div>
      <div className={styles.searchRow}>
        <input
          className={styles.searchInput}
          type="search"
          placeholder={t('sampleStudio.library.searchPlaceholder', {
            defaultValue: 'Search your library…',
          })}
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
          aria-label={t('sampleStudio.library.searchAria', { defaultValue: 'Search library' })}
        />
        <div
          className={styles.filterSelects}
          role="group"
          aria-label={t('sampleStudio.library.filters', { defaultValue: 'Filters' })}
        >
          <FilterSelect
            label={t('sampleStudio.library.qualityAll', { defaultValue: 'Quality' })}
            value={filters.quality}
            options={QUALITY_OPTIONS}
            onChange={(quality) => onFiltersChange({ ...filters, quality })}
          />
          <FilterSelect
            label={t('sampleStudio.library.tempoAll', { defaultValue: 'Tempo' })}
            value={filters.tempo}
            options={TEMPO_OPTIONS}
            onChange={(tempo) => onFiltersChange({ ...filters, tempo })}
          />
          <FilterSelect
            label={t('sampleStudio.library.lengthAll', { defaultValue: 'Length' })}
            value={filters.length}
            options={LENGTH_OPTIONS}
            onChange={(length) => onFiltersChange({ ...filters, length })}
          />
          {filtersActive && (
            <button
              type="button"
              className={styles.filterReset}
              onClick={() => onFiltersChange(DEFAULT_FILTERS)}
            >
              {t('sampleStudio.common.reset', { defaultValue: 'Reset' })}
            </button>
          )}
        </div>
      </div>
      <div className={styles.scroll}>
        {isLoading ? (
          <>
            <Skeleton className={styles.shimmer} />
            <Skeleton className={styles.shimmer} />
            <Skeleton className={styles.shimmer} />
          </>
        ) : searchError && !isLoading ? (
          <div className={styles.emptyHint}>
            {t('sampleStudio.library.searchFailed', {
              defaultValue: 'Search failed — check your connection and try again.',
            })}
          </div>
        ) : filtered.length === 0 ? (
          <div className={styles.emptyHint}>
            {query.trim()
              ? t('sampleStudio.library.emptyNoMatch', {
                  defaultValue: 'No tracks match. Try a different search or loosen the filters.',
                })
              : t('sampleStudio.library.emptyHint', {
                  defaultValue:
                    'Type to search your library — or pick from your recently added tracks.',
                })}
          </div>
        ) : (
          filtered.map((track) => {
            const tier = qualityTier(track.bitrate, track.file_path);
            return (
              <button
                key={track.id}
                type="button"
                className={styles.trackRow}
                data-selected={selectedId === track.id}
                onClick={() => onSelect(track)}
              >
                <span className={styles.trackMeta}>
                  <span className={styles.trackTitle}>
                    {track.title || i18nT('common.state.untitled', { defaultValue: 'Untitled' })}
                  </span>
                  <span className={styles.trackSub}>
                    {[track.artist_name, track.album_title].filter(Boolean).join(' · ') ||
                      i18nT('common.state.unknownArtist', { defaultValue: 'Unknown artist' })}
                  </span>
                </span>
                {tier !== 'unknown' && (
                  <span className={styles.qualityBadge} data-tier={tier}>
                    {QUALITY_TIER_LABEL[tier as keyof typeof QUALITY_TIER_LABEL] ?? tier}
                  </span>
                )}
              </button>
            );
          })
        )}
      </div>
    </div>
  );
}
