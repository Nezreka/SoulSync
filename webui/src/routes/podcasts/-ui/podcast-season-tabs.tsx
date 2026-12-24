import { useTranslation } from '@/i18n';

import styles from './podcasts-page.module.css';

interface PodcastSeasonTabsProps {
  seasons: number[];
  selectedSeason: number | null; // null = all
  onSelectSeason: (season: number | null) => void;
  sortOrder: 'newest' | 'oldest';
  onToggleSort: () => void;
  searchFilter: string;
  onSearchFilterChange: (text: string) => void;
  totalEpisodes: number;
  filteredCount: number;
}

export function PodcastSeasonTabs({
  seasons,
  selectedSeason,
  onSelectSeason,
  sortOrder,
  onToggleSort,
  searchFilter,
  onSearchFilterChange,
  totalEpisodes,
  filteredCount,
}: PodcastSeasonTabsProps) {
  const { t } = useTranslation();
  return (
    <div className={styles.episodeFilterBar}>
      <div className={styles.seasonTabs}>
        <button
          type="button"
          className={`${styles.seasonTab} ${selectedSeason === null ? styles.seasonTabActive : ''}`}
          onClick={() => onSelectSeason(null)}
        >
          {t('podcasts.seasons.all', {
            count: totalEpisodes,
            defaultValue: 'All Episodes ({{count}})',
          })}
        </button>

        {seasons.map((s) => {
          const label =
            s >= 1900
              ? String(s)
              : t('podcasts.seasons.season', {
                  count: s,
                  defaultValue: 'Season {{count}}',
                });
          return (
            <button
              key={s}
              type="button"
              className={`${styles.seasonTab} ${selectedSeason === s ? styles.seasonTabActive : ''}`}
              onClick={() => onSelectSeason(s)}
            >
              {label}
            </button>
          );
        })}
      </div>

      <div className={styles.episodeControlsRight}>
        <input
          type="text"
          className={styles.episodeSearchInput}
          placeholder={t('podcasts.seasons.filterPlaceholder', {
            defaultValue: 'Filter episodes…',
          })}
          value={searchFilter}
          onChange={(e) => onSearchFilterChange(e.target.value)}
        />

        <button
          type="button"
          className={styles.sortBtn}
          onClick={onToggleSort}
          title={
            sortOrder === 'newest'
              ? t('podcasts.seasons.sortTitleNewest', {
                  defaultValue: 'Sorting newest first. Click to toggle.',
                })
              : t('podcasts.seasons.sortTitleOldest', {
                  defaultValue: 'Sorting oldest first. Click to toggle.',
                })
          }
        >
          <span>
            {sortOrder === 'newest'
              ? t('podcasts.seasons.sortNewest', { defaultValue: '↓ Newest' })
              : t('podcasts.seasons.sortOldest', { defaultValue: '↑ Oldest' })}
          </span>
        </button>

        {searchFilter && (
          <span style={{ fontSize: 12, color: 'var(--white-a50)' }}>
            {t('podcasts.seasons.matched', {
              count: filteredCount,
              defaultValue: '({{count}} matched)',
            })}
          </span>
        )}
      </div>
    </div>
  );
}
