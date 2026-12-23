import { t as i18nT, useTranslation } from '@/i18n';

import {
  albumBadge,
  albumCover,
  yourAlbumsPagination,
  YOUR_ALBUMS_DEFAULT_SORT,
  YOUR_ALBUMS_DEFAULT_STATUS,
} from '../-discover.your-albums';
import { DiscoverAlbumCard } from './album-shelves';
import { DiscoverSection } from './discover-section';
import { GearIcon, RefreshIcon } from './your-artists-shelf';

/**
 * The Your Albums shelf.
 *
 * Transcribed from index.html 4652-4700 for the section, filters and pager.
 *
 * The filters and the pager are BOTH conditionally present in the vanilla, for
 * different reasons: the filters appear once there is a library to filter, and
 * the pager disappears entirely when everything fits on one page — an
 * all-disabled pager is noise, not information.
 */

export interface YourAlbum {
  id?: number | string;
  album_name?: string;
  artist_name?: string;
  image_url?: string;
  in_library?: boolean;
  [key: string]: unknown;
}

export interface YourAlbumsShelfProps {
  albums: YourAlbum[];
  /** The unfiltered total, which drives the pager. */
  total: number;
  page: number;
  loaded: boolean;
  loading?: boolean;
  subtitle: string;
  query: string;
  status: string;
  sort: string;
  /** Shown only when there is something missing to fetch. */
  canDownloadMissing: boolean;
  refreshing?: boolean;
  onRefresh: () => void;
  onConfigureSources: () => void;
  onDownloadMissing: () => void;
  onQueryChange: (query: string) => void;
  onStatusChange: (status: string) => void;
  onSortChange: (sort: string) => void;
  onPrevPage: () => void;
  onNextPage: () => void;
  /** BY INDEX (1468): the download flow resolves the album from its own list. */
  onOpenAlbum: (index: number) => void;
}

const STATUS_OPTIONS = [
  {
    value: 'all',
    get label() {
      return i18nT('discover.yourAlbums.statusAll', { defaultValue: 'All Albums' });
    },
  },
  {
    value: 'missing',
    get label() {
      return i18nT('discover.yourAlbums.statusMissing', { defaultValue: 'Missing' });
    },
  },
  {
    value: 'owned',
    get label() {
      return i18nT('discover.yourAlbums.statusOwned', { defaultValue: 'Owned' });
    },
  },
];

const SORT_OPTIONS = [
  {
    value: 'artist_name',
    get label() {
      return i18nT('discover.yourAlbums.sortArtist', { defaultValue: 'Artist' });
    },
  },
  {
    value: 'album_name',
    get label() {
      return i18nT('discover.yourAlbums.sortAlbum', { defaultValue: 'Album' });
    },
  },
  {
    value: 'release_date',
    get label() {
      return i18nT('discover.yourAlbums.sortReleaseDate', { defaultValue: 'Release Date' });
    },
  },
  {
    value: 'recent',
    get label() {
      return i18nT('discover.yourAlbums.sortDateAdded', { defaultValue: 'Date Added' });
    },
  },
];

export function YourAlbumsShelf({
  albums,
  total,
  page,
  loaded,
  loading,
  subtitle,
  query,
  status,
  sort,
  canDownloadMissing,
  refreshing,
  onRefresh,
  onConfigureSources,
  onDownloadMissing,
  onQueryChange,
  onStatusChange,
  onSortChange,
  onPrevPage,
  onNextPage,
  onOpenAlbum,
}: YourAlbumsShelfProps) {
  const { t } = useTranslation();
  const pager = yourAlbumsPagination(total, page);

  return (
    <DiscoverSection
      id="your-albums-section"
      title={t('discover.yourAlbums.shelfTitle', { defaultValue: 'Your Albums' })}
      subtitle={subtitle}
      // The TOTAL, not the current page/filter: a filter that matches nothing
      // must not hide the whole section — the vanilla keeps it and puts
      // "No albums found" in the grid (1457-1459).
      count={total}
      loaded={loaded}
      actions={
        <>
          <button
            type="button"
            className="btn btn--sm btn--secondary ya-header-btn ya-refresh-btn"
            id="your-albums-refresh-btn"
            title={t('discover.yourAlbums.refreshServices', {
              defaultValue: 'Refresh from services',
            })}
            aria-label={t('discover.yourAlbums.refreshServices', {
              defaultValue: 'Refresh from services',
            })}
            disabled={refreshing}
            onClick={onRefresh}
          >
            <RefreshIcon />
          </button>
          <button
            type="button"
            className="btn btn--sm btn--secondary ya-header-btn ya-settings-btn"
            title={t('discover.yourAlbums.configureSources', {
              defaultValue: 'Configure sources',
            })}
            aria-label={t('discover.yourAlbums.configureSources', {
              defaultValue: 'Configure sources',
            })}
            onClick={onConfigureSources}
          >
            <GearIcon />
          </button>
          {/* Hidden until there IS something missing — a download button that
              always fetches nothing teaches the user to ignore it. */}
          {canDownloadMissing && (
            <button
              type="button"
              className="btn btn--sm btn--secondary ya-header-btn"
              id="your-albums-download-btn"
              title={t('discover.yourAlbums.downloadMissing', {
                defaultValue: 'Download missing albums',
              })}
              aria-label={t('discover.yourAlbums.downloadMissing', {
                defaultValue: 'Download missing albums',
              })}
              onClick={onDownloadMissing}
            >
              <svg
                width="13"
                height="13"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
              >
                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4M7 10l5 5 5-5M12 15V3" />
              </svg>
            </button>
          )}
        </>
      }
    >
      <div className="spotify-library-filters" id="your-albums-filters">
        <input
          type="text"
          className="spotify-library-search"
          id="your-albums-search"
          placeholder={t('discover.yourAlbums.filterPlaceholder', {
            defaultValue: 'Filter your albums…',
          })}
          value={query}
          onChange={(e) => onQueryChange(e.target.value)}
        />
        <select
          id="your-albums-status-filter"
          className="spotify-library-select"
          aria-label={t('discover.yourAlbums.filterByStatus', { defaultValue: 'Filter by status' })}
          value={status || YOUR_ALBUMS_DEFAULT_STATUS}
          onChange={(e) => onStatusChange(e.target.value)}
        >
          {STATUS_OPTIONS.map((o) => (
            <option value={o.value} key={o.value}>
              {o.label}
            </option>
          ))}
        </select>
        <select
          id="your-albums-sort"
          className="spotify-library-select"
          aria-label={t('discover.yourAlbums.sortAlbums', { defaultValue: 'Sort albums' })}
          value={sort || YOUR_ALBUMS_DEFAULT_SORT}
          onChange={(e) => onSortChange(e.target.value)}
        >
          {SORT_OPTIONS.map((o) => (
            <option value={o.value} key={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </div>

      <div className="discover-grid" id="your-albums-grid">
        {loading ? (
          <div className="discover-loading">
            <div className="loading-spinner" />
            <p>
              {t('discover.yourAlbums.loadingYourAlbums', {
                defaultValue: 'Loading your albums...',
              })}
            </p>
          </div>
        ) : albums.length === 0 ? (
          <div className="spotify-library-empty">
            <p>{t('discover.yourAlbums.emptyGrid', { defaultValue: 'No albums found' })}</p>
          </div>
        ) : (
          /* The SAME .ya-card the other album shelves use (1467-1479) — the
             first draft invented a .spotify-album-card family that exists in no
             stylesheet. Ownership rides as a badge on the shared card. */
          albums.map((album, i) => (
            <DiscoverAlbumCard
              key={String(album.id ?? `${album.artist_name}:${album.album_name}`)}
              cover={albumCover(album)}
              albumName={album.album_name ?? ''}
              artistName={album.artist_name ?? ''}
              badge={albumBadge(album)}
              titleAttr={`${album.album_name ?? ''} — ${album.artist_name ?? ''}`}
              onOpen={() => onOpenAlbum(i)}
            />
          ))
        )}
      </div>

      {pager.visible && (
        <div className="spotify-library-pagination" id="your-albums-pagination">
          <button
            type="button"
            className="spotify-library-page-btn"
            disabled={pager.prevDisabled}
            onClick={onPrevPage}
          >
            {t('discover.yourAlbums.prevPage', { defaultValue: '← Previous' })}
          </button>
          <span className="spotify-library-page-info">{pager.label}</span>
          <button
            type="button"
            className="spotify-library-page-btn"
            disabled={pager.nextDisabled}
            onClick={onNextPage}
          >
            {t('discover.yourAlbums.nextPage', { defaultValue: 'Next →' })}
          </button>
        </div>
      )}
    </DiscoverSection>
  );
}
