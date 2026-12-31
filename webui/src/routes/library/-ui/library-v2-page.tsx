import { Tooltip } from '@base-ui/react/tooltip';
import {
  useInfiniteQuery,
  useMutation,
  useQuery,
  useQueryClient,
  type UseQueryResult,
} from '@tanstack/react-query';
import {
  getRouteApi,
  useRouter,
  useNavigate as useRouterNavigate,
  type UseNavigateResult,
} from '@tanstack/react-router';
import {
  type CSSProperties,
  type InputHTMLAttributes,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
  createContext,
  Fragment,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { createPortal } from 'react-dom';

import {
  CardSizeSlider,
  cardGridStyle,
  useCardSize,
  type CardSizeRange,
} from '@/components/card-size';
import { DialogFrame, DialogHeader } from '@/components/dialog';
import {
  describeStatuses,
  normalizeOverride,
  normalizeStatuses,
  RELEASE_STATUS_COPY,
  RELEASE_STATUSES,
  toggleStatus,
} from '@/components/release-statuses';
import {
  routedNamesQueryOptions,
  useAudiobookFolderConfigured,
  useSetAudiobookRoute,
} from '@/features/audiobook-routes/audiobook-routes.queries';
import { useLeftOut } from '@/features/left-out/left-out';
import { SearchProblem, SearchProblemText } from '@/features/match-search/search-problem';
import { AddToPlaylistButton } from '@/features/playlists/add-to-playlist';
import { t as i18nT, useTranslation } from '@/i18n';
import { thumb } from '@/platform/artwork-thumb';
import { getShellBridge } from '@/platform/shell/bridge';
import { useMusicGet } from '@/platform/shell/download-rights';
import { artistNavigationOrigin } from '@/platform/shell/last-navigation';
import { usePermNotOff } from '@/platform/shell/my-permissions';
import { useProfile, useReactPageShell } from '@/platform/shell/route-controllers';

import type {
  ArtistAboutSource,
  ArtistDetailResponse,
} from '../../artist-detail/-artist-detail.types';

import { bitrateKbps, formatBitrate, formatQuality, qualityParts } from '../-bitrate';
import { catalogueAbout } from '../-library-v2.about';
import {
  analyzeLibraryV2TrackReplayGain,
  blacklistLibraryV2Source,
  fetchArtistDiscographyGapFill,
  fetchArtistHeroStats,
  fetchArtistTopTracks,
  fetchLibraryV2DiscoveryTrackStatus,
  monitorLibraryV2DiscoveryTrack,
  type ArtistTopTrack,
  type LibraryV2ArtistSettingsResponse,
  type ProviderRelease,
  bulkMonitorLibraryV2Releases,
  clearLibraryV2EntityMatch,
  deleteLibraryV2Entity,
  deleteLibraryV2Files,
  editTrackFileTag,
  toggleTrackFileTagLock,
  enrichLibraryV2Entity,
  fetchLibraryV2AlbumHistory,
  fetchLibraryV2ArtistDeletePreview,
  fetchLibraryV2ArtistHistory,
  fetchLibraryV2ArtistSettings,
  fetchLibraryV2MatchArtistReleases,
  fetchLibraryV2Artists,
  fetchLibraryV2ArtistPlaybackFiles,
  fetchLibraryV2ArtistTrackFiles,
  fetchLibraryV2Duplicates,
  fetchLibraryV2FileDeletePreview,
  fetchLibraryV2JobStatus,
  fillLibraryV2TagGaps,
  fetchLibraryV2TrackHistory,
  fetchLibraryV2TrackLyrics,
  generateLibraryV2TrackLyrics,
  fetchLibraryV2TrackVersions,
  LIBRARY_V2_ALBUM_TYPES,
  LIBRARY_V2_QUERY_KEY,
  RENAME_CHECK_QUERY_KEY,
  libraryScopesQueryOptions,
  libraryV2EnhanceQueryOptions,
  invalidateLibraryV2,
  isLibraryV2ImportAlreadyCompleted,
  libraryV2AlbumMatchStatusQueryOptions,
  libraryV2AlbumQueryOptions,
  libraryV2ArtistAliasesQueryOptions,
  libraryV2ArtistMatchStatusQueryOptions,
  libraryV2ArtistQueryOptions,
  libraryV2AlbumsListQueryOptions,
  libraryV2ArtistsListQueryOptions,
  libraryV2EnabledQueryOptions,
  libraryV2ImportStatusQueryOptions,
  libraryV2MirrorStatusQueryOptions,
  libraryV2QualityProfilesQueryOptions,
  libraryV2UnmatchedQueryOptions,
  type LibraryV2UnmatchedTrack,
  libraryV2QueueStatusQueryOptions,
  libraryV2TrackFileTagsQueryOptions,
  libraryV2TrackSourceInfoQueryOptions,
  libraryV2UiPreferencesQueryOptions,
  libraryV2WantedQueryOptions,
  linkLibraryV2ArtistAlias,
  manualMatchLibraryV2Entity,
  materializeLibraryV2MissingTrack,
  moveLibraryV2TrackFile,
  processWishlist,
  removeLibraryV2FileRecords,
  searchLibraryV2MatchService,
  refreshLibraryV2,
  startLibraryV2DiscographyRefresh,
  reconcileUnmappedArtists,
  reconcileWishlist,
  retryLibraryV2Mirror,
  runRepairJob,
  setLibraryV2Monitored,
  setLibraryV2PrimaryTrackFile,
  setLibraryV2QualityProfile,
  startLibraryV2AlbumReplayGain,
  unwantLibraryV2AlbumMissing,
  startLibraryV2Enhance,
  startLibraryV2Import,
  startLibraryV2ScopedSearch,
  startLibraryV2ArtistServerSync,
  startLibraryV2UpgradeScan,
  unlinkLibraryV2ArtistAlias,
  unlinkLibraryV2Duplicate,
  getLibraryV2OverrideWriteJob,
  updateLibraryV2MetadataOverrides,
  updateLibraryV2ArtistSettings,
  updateLibraryV2UiPreferences,
  writeLibraryV2Tags,
  type Lib2EntityRef,
  type LibraryV2AlbumType,
  type LibraryV2ArtistTrackFile,
  type LibraryV2HistoryCategory,
  type LibraryV2MatchRelease,
  type LibraryV2MetadataEntity,
  type LibraryV2MatchSearchResult,
} from '../-library-v2.api';
import { rememberIndex } from '../-library-v2.index-memory';
import { useLibraryChanged, useMaintenanceChanged } from '../-library-v2.live';
import { albumQueueRows, artistQueueRows, playlistTrack, queueableRows } from '../-library-v2.play';
import { copiesNote, releaseLeads, withoutShadowEntries } from '../-library-v2.releases';
import { getServiceUrl } from '../-library-v2.service-links';
import {
  fetchSongsToPlay,
  type LibrarySearch,
  type LibrarySong,
  librarySongsListQueryOptions,
  PLAY_ALL_LIMIT,
  readSongsResponse,
  songFilters,
  songQueueTrack,
} from '../-library-v2.songs';
import {
  ARTIST_TOOLBAR_BUTTONS,
  type ArtistToolbarButton,
  LIBRARY_VIEW_SECTIONS,
  type LibraryViewSection,
  LIBRARY_V2_WANTED_KINDS,
  type LibraryV2ArtistPageHeader,
  type LibraryV2AlbumDetail,
  type LibraryV2AlbumListItem,
  type LibraryV2AlbumSort,
  type LibraryV2AlbumSummary,
  type LibraryV2ArtistAliasMember,
  type LibraryV2ArtistDetail,
  type LibraryV2ArtistSettings,
  type LibraryV2ArtistSummary,
  type LibraryV2ArtistTableColumns,
  type LibraryV2FileTags,
  type LibraryV2ImportState,
  type LibraryV2DiscographyStats,
  type LibraryV2JobState,
  type LibraryV2ManualSkip,
  type LibraryV2MatchService,
  type LibraryV2Pagination,
  type LibraryV2QualityProfileSource,
  type LibraryV2QueueStatusAlbum,
  type LibraryV2QueueStatusEntry,
  type LibraryV2Search,
  type LibraryV2SongSort,
  type LibraryV2Track,
  type LibraryV2TrackFile,
  type LibraryV2TrackTableColumns,
  type LibraryV2UiPreferences,
  type LibraryV2WantedKind,
  type LibraryV2WantedRow,
} from '../-library-v2.types';
import { computeTrackEditValues } from '../-metadata-edit';
import {
  artistDetailQueryOptions,
  watchlistIdentity,
} from '../../artist-detail/-artist-detail.api';
import { ensurePageOrigin, pushArtistOrigin } from '../../artist-detail/-artist-detail.back-label';
import { announceWatchlistFollow } from '../../artist-detail/-artist-detail.enrich-match';
import { gapSameRelease, gapSourceLabel } from '../../artist-detail/-artist-detail.gap-fill';
import { syncResultMessage } from '../../artist-detail/-artist-detail.meta';
import { popularTracksTitle } from '../../artist-detail/-artist-detail.top-tracks';
import {
  checkWatchlistRequest,
  toggleWatchlistRequest,
} from '../../artist-detail/-artist-detail.watchlist-button';
import { AboutSourceNote } from '../../artist-detail/-ui/about-source-note';
import { ActionMenu } from '../../artist-detail/-ui/action-menu';
import { AppearsOnSection } from '../../artist-detail/-ui/appears-on-section';
import { ArtistVideosSection } from '../../artist-detail/-ui/artist-videos-section';
import { ConcertsSection } from '../../artist-detail/-ui/concerts-section';
import { ConnectionsSection } from '../../artist-detail/-ui/connections-section';
import { DiscographyModal } from '../../artist-detail/-ui/discography-modal';
import { NewsSection } from '../../artist-detail/-ui/news-section';
import { ReassignModal } from '../../artist-detail/-ui/reassign-modal';
import { ReidentifyModal } from '../../artist-detail/-ui/reidentify-modal';
import { SimilarArtistsSection } from '../../artist-detail/-ui/similar-artists-section';
import { WatchlistAddModal } from '../../artist-detail/-ui/watchlist-add-modal';
import { AlbumCredits } from './album-credits';
import { AlbumVersionsModal } from './album-versions-modal';
import { AlbumArtPickerModal, ArtistImagePickerModal } from './art-picker-modal';
import { ArtistHeroVideo } from './artist-hero-video';
import { ArtistNamingSetting } from './artist-naming-setting';
import { ArtistPageLibraryProvider, ReleaseMonitorButton } from './artist-page-release-actions';
import { ArtistYourPlays } from './artist-your-plays';
import { parseArtworkTarget, watchPendingArtwork } from './artwork-pending';
import { cardFadeIn } from './card-fade';
import { ComingReleases } from './coming-releases';
import {
  applyMusicBrainzDeclutter,
  classifyReleaseContent,
  DEFAULT_DISCOGRAPHY_FILTERS,
  BASE_SECTIONS,
  DISCOGRAPHY_SECTIONS,
  groupReleases,
  SECTION_LABELS,
  type DiscographySection,
  passesDiscographyFilters,
  type DiscographyFilterState,
  type DiscographyOwnership,
} from './discography-filters';
import { EnhanceQualityModal } from './enhance-quality-modal';
import { ExportArtistsModal } from './export-modal';
import { FilePathCellBody } from './file-path-cell';
import { floatingMenuPlacement } from './floating-menu-placement';
import { HistoryEventList, HistorySteps, HistoryTree } from './history-event-list';
import {
  groupHistoryEvents,
  historySteps,
  historyTree,
  summarizeRecentHistory,
} from './history-groups';
import { HolidayFlag } from './holiday-flag';
import { InteractiveSearchModal } from './interactive-search';
import { ArtistBulkBar, SelectBox, useArtistSelection, type ArtistSelection } from './library-bulk';
import bulkStyles from './library-bulk.module.css';
import classic from './library-classic-cards.module.css';
import {
  ArtistSortControl,
  CollectionMeter,
  ShowMissingProvider,
  LibraryOverview,
  OverviewToggle,
  useIndexScrollMemory,
  useOverviewOpen,
} from './library-collection';
import { LibraryCover } from './library-cover';
import {
  AlbumCardPlayButton,
  ArtistCardPlayButton,
  ClassicCardBadges,
  LibraryActiveFilters,
  LibraryAlphabetBar,
  LibraryRadioButton,
  LibraryRecycleBinButton,
  LibrarySearchFallback,
  LibrarySearchInput,
  LibraryFilterMenu,
  useUpgradableCounts,
} from './library-index-extras';
import extrasStyles from './library-index-extras.module.css';
import {
  ChipCheck,
  ChoiceCard,
  SettingsGroup,
  SettingsPills,
  SwitchRow,
  TrackTablePreview,
  ls,
} from './library-settings-parts';
import {
  LibrarySongList,
  LibrarySongSkeleton,
  LibrarySongsStrip,
  songsStripQueryOptions,
} from './library-songs';
import styles from './library-v2-page.module.css';
import { LineIcon } from './line-icon';
import { WatchlistIcon, WishlistIcon } from './list-icons';
import { flattenUnique, LoadMore, useKeepRowInPlace, windowRange } from './load-more';
import { MediaServerRecognitionBadges } from './media-server-badges';
import { AlbumUpgradeButton } from './owned-album-upgrade';
import { useArtistBack } from './owned-artist-back';
import {
  OwnedArtistDiscographyButton,
  preferredProviderIdentity,
  useReadOnlyProviderDiscography,
} from './owned-artist-discography';
import { OwnedArtistHeroExtras } from './owned-artist-hero-extras';
import { openProviderRelease, ReleaseCardExtras } from './owned-artist-release-cards';
import { OwnedArtistReorganizeQueue } from './owned-artist-reorganize-queue';
import { OwnedTopTrackActions, OwnedTopTracksDownloadAll } from './owned-artist-top-tracks';
import {
  AlbumUnlockMenuItem,
  OwnedTrackMoreMenu,
  leftoverSlotKeepers,
} from './owned-artist-track-actions';
import { QualityProfilePicker } from './quality-profile-modal';
import { reassignSubject } from './reassign';
import { AlbumRenameBadge, renameHintTitle, useRenameCheck } from './rename-hint';
import { AlbumReorganizeModal, ArtistRenamePreviewModal } from './reorganize-modal';
import { RetagModal } from './retag-modal';
import { ReviewLockButton, lockedPresence, useLockedIds } from './review-lock';
import { StatusNotice } from './status-notice';
import { StrayTracksModal } from './stray-tracks-modal';
import { LibraryToolDialog } from './tool-dialog';
import { UnmatchedReviewModal } from './unmatched-review-modal';
import { releaseLibraryFileTagValues, UseFileTagsModal } from './use-file-tags-modal';
import { WatchAllModal } from './watch-all-modal';

// not the route module: it imports this page, and the cycle only held while nothing
// read the route at import time
const Route = getRouteApi('/library');

/** Row/toolbar action dispatch: the label drives the behaviour, the optional
 *  entity ref carries WHICH lib2 track/album the action is for so grabs keep
 *  their entity + quality-profile context (audit P1-16/P1-17). */
type ActionHandler = (action: string, entity?: Lib2EntityRef) => void;

/** genres and label the library doesn't have and MetaSync does */
function FromNetwork({ genres, label }: { genres?: string[]; label?: string }) {
  const { t } = useTranslation();
  const known = [...(genres ?? []), ...(label ? [label] : [])];
  if (!known.length) return null;
  return (
    <p
      className={styles.genres}
      title={t('library.page.fromNetwork.title', {
        defaultValue: 'Your library has nothing here. This is what MetaSync knows, it isn’t saved.',
      })}
    >
      {t('library.page.fromNetwork.line', {
        defaultValue: '{{what}} (from MetaSync)',
        what: known.join(', '),
      })}
    </p>
  );
}

function trackProgress(present: number, total: number): string {
  return `${present}/${total}`;
}

function TrackPresence({
  present,
  total,
  className = '',
  locked = false,
}: {
  present: number;
  total: number;
  className?: string;
  /** #2119: a reviewed and locked album reads as finished */
  locked?: boolean;
}) {
  const { t } = useTranslation();
  const shown = lockedPresence(present, total, locked);
  const description = shown.locked
    ? t('library.page.trackPresence.locked', {
        count: present,
        defaultValue_one: '{{count}} track, reviewed and locked',
        defaultValue_other: '{{count}} tracks, reviewed and locked',
      }) +
      (total > present
        ? ` (${t('library.page.trackPresence.onRelease', {
            defaultValue: '{{count}} on the release',
            count: total,
          })})`
        : '')
    : t('library.page.trackPresence.inLibrary', {
        defaultValue: '{{present}} of {{total}} tracks in your library',
        present,
        total,
      });
  return (
    <span
      className={`${styles.trackPresence} ${className}`}
      data-presence={
        shown.total === 0
          ? 'unknown'
          : shown.present >= shown.total
            ? 'complete'
            : shown.present > 0
              ? 'partial'
              : 'empty'
      }
      data-locked={shown.locked ? '' : undefined}
      title={description}
      aria-label={description}
    >
      {trackProgress(shown.present, shown.total)}
    </span>
  );
}

function qualityProfileSourceLabel(source?: LibraryV2QualityProfileSource): string {
  if (source === 'track') {
    return i18nT('library.page.qualityProfileSource.track', { defaultValue: 'Track' });
  }
  if (source === 'album') {
    return i18nT('library.page.qualityProfileSource.album', { defaultValue: 'Album' });
  }
  if (source === 'artist') {
    return i18nT('library.page.qualityProfileSource.artist', { defaultValue: 'Artist' });
  }
  return i18nT('library.page.qualityProfileSource.appDefault', { defaultValue: 'App default' });
}

function profileLabel(name: string, source?: LibraryV2QualityProfileSource): string {
  if (source !== 'track' && source !== 'album' && source !== 'artist') {
    return name;
  }
  return `${name} (${qualityProfileSourceLabel(source)})`;
}

/** Single clamp for every derived progress percent (P2-20): counters can
 *  exceed their nominal total under races/consolidation, and must never
 *  render as a >100% or negative bar/label. */
export function clampPercent(value: number | null | undefined): number {
  if (value == null || Number.isNaN(value)) return 0;
  return Math.max(0, Math.min(100, Math.round(value)));
}

/** `duration` travels in milliseconds (`lib2_tracks.duration`) end to end. */
function formatDuration(ms: number | null | undefined): string {
  if (ms == null || ms <= 0) return '—';
  const totalSeconds = Math.round(ms / 1000);
  const minutes = Math.floor(totalSeconds / 60);
  const seconds = totalSeconds % 60;
  return `${minutes}:${String(seconds).padStart(2, '0')}`;
}

function formatFileSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let value = bytes / 1024;
  let unit = units[0];
  for (let i = 1; i < units.length && value >= 1024; i += 1) {
    value /= 1024;
    unit = units[i];
  }
  return `${value.toFixed(value >= 10 ? 1 : 2)} ${unit}`;
}

export function AlbumSizeBadge({ bytes }: { bytes: number }) {
  const { t } = useTranslation();
  return (
    <span
      className={styles.albumSizeBadge}
      title={t('library.page.albumSizeBadge.sizeOnDisk', { defaultValue: 'Size on disk' })}
    >
      <SvgIcon name="folder" />
      {formatFileSize(bytes)}
    </span>
  );
}

/** Release dates from library-origin metadata sometimes carry a full
 *  timestamp (e.g. "1982-11-29T08:00:00Z" or "1994-06-21 00:00:00"); the UI
 *  only ever wants the calendar date. */
function formatReleaseDate(value: string | number | null | undefined): string | null {
  if (value === null || value === undefined || value === '') return null;
  const str = String(value);
  return str.length >= 10 ? str.slice(0, 10) : str;
}

/** Only "Interactive Search" opens the manual results window. */
const INTERACTIVE_RE = /^Interactive Search\b/;
/** "Automatic Search" (any scope) / per-track "Search" / "Grab Release" all
 *  route to the scoped server-side search (deep-dive C1) — the entity ref
 *  carried alongside the action string decides artist/album/track scope. */
const SCOPED_SEARCH_RE = /^(Automatic Search|Search|Grab Release)\b/;

/** An untitled track's display label falls back to "Track <n>"/"Track ?"
 *  (see the track-row `label` in `TrackRow`) — that placeholder makes a
 *  guaranteed-empty search query, so it must never be sent to search. */
const PLACEHOLDER_TRACK_LABEL_RE = /^Track\s+(\?|\d+)$/;

/** Strips a trailing `(...)` group from `s`, matching parens by depth instead
 *  of a flat `[^)]*` regex — an album/track title with its own parens (e.g.
 *  "Freed from Desire (feat. Indiiana)") would otherwise hide the true end of
 *  the wrapping "(album)" context group, so the regex found no match at all
 *  and left the ENTIRE tail — track title and duplicated album context —
 *  in the query. Returns the group's inner text (or null if the string
 *  doesn't end in a balanced parenthesized group) plus the remaining prefix. */
function splitTrailingParenGroup(s: string): {
  rest: string;
  group: string | null;
} {
  const trimmed = s.replace(/\s+$/, '');
  if (!trimmed.endsWith(')')) return { rest: s.trim(), group: null };
  let depth = 0;
  for (let i = trimmed.length - 1; i >= 0; i -= 1) {
    if (trimmed[i] === ')') depth += 1;
    else if (trimmed[i] === '(') {
      depth -= 1;
      if (depth === 0) {
        return {
          rest: trimmed.slice(0, i).trim(),
          group: trimmed.slice(i + 1, -1).trim(),
        };
      }
    }
  }
  return { rest: s.trim(), group: null }; // unbalanced — leave untouched
}

/** Build a source-search query from an artist name + an action label.
 *
 *  Track-scoped labels carry an appended album context — "Title (Album)" — and
 *  that context has to come back off, or the query repeats the album name.
 *  Album-scoped labels are just "Album", where a trailing parenthesized group
 *  is *part of the title* ("OK Computer (OKNOTOK 1997 2017)", "Definitely
 *  Maybe (Remastered)"). dd28-35: stripping unconditionally threw away exactly
 *  the edition words that pick the right release. ``entity`` disambiguates —
 *  only a track-scoped search has a trackId, so only it gets the strip.
 *
 *  Falls back to the album context (iss27-01) when the title is really just
 *  the untitled-track placeholder.
 *
 *  dd28-36: a title that is *entirely* one parenthesized group ("(Untitled)")
 *  would otherwise reduce to the bare artist name — or, with no artist, to an
 *  empty query the search silently refuses to send. Keep the original tail
 *  whenever removing the group would leave nothing behind. */
export function buildSearchQuery(
  artistName: string,
  action: string,
  entity?: Lib2EntityRef,
): string {
  const idx = action.indexOf(': ');
  if (idx === -1) return artistName; // artist-level search
  const tail = action.slice(idx + 2);
  const trackScoped = entity?.trackId !== undefined;
  const { rest: withoutAlbum, group: album } = trackScoped
    ? splitTrailingParenGroup(tail)
    : { rest: tail.trim(), group: null };
  const stripped = withoutAlbum.replace(/\s*-\s*missing\s*$/i, '').trim();
  const rest = stripped || tail.replace(/\s*-\s*missing\s*$/i, '').trim();
  const finalRest = album && PLACEHOLDER_TRACK_LABEL_RE.test(rest) ? album : rest;
  return `${artistName} ${finalRest}`.trim();
}

const BOOKMARK_PATH = 'M5 3.5A1.5 1.5 0 0 1 6.5 2h11A1.5 1.5 0 0 1 19 3.5V22l-7-4.2L5 22V3.5z';

const ICON_PATHS = {
  back: 'M15 18l-6-6 6-6M9 12h12',
  refresh: 'M21 12a9 9 0 0 1-15.3 6.4M3 12A9 9 0 0 1 18.3 5.6M18 3v5h-5M6 21v-5h5',
  search: 'M11 19a8 8 0 1 1 5.7-2.3L21 21',
  interactive: 'M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2 M12 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8z',
  automatic: 'M11 19a8 8 0 1 1 5.7-2.3L21 21',
  organize: 'M4 7h16M7 7v12M17 7v12M4 19h16',
  retag: 'M20 10l-8.5 8.5a2 2 0 0 1-2.8 0L4 13.8V4h9.8L20 10zM8 8h.01',
  tracks: 'M9 18V5l10-2v13M9 18a3 3 0 1 1-2-2.8M19 16a3 3 0 1 1-2-2.8',
  history: 'M3 12a9 9 0 1 0 3-6.7M3 4v5h5M12 7v5l3 2',
  import: 'M12 3v12M8 11l4 4 4-4M4 21h16',
  monitor: BOOKMARK_PATH,
  edit: 'M4 20h4L19 9a2.8 2.8 0 0 0-4-4L4 16v4zM13 7l4 4',
  delete: 'M4 7h16M9 7V4h6v3M8 7l1 13h6l1-13',
  expand: 'M8 3H3v5M16 3h5v5M8 21H3v-5M21 16v5h-5',
  chevronDown: 'M6 9l6 6 6-6',
  collapse: 'M9 3v6H3M15 3v6h6M9 21v-6H3M15 21v-6h6',
  download: 'M12 3v12M8 11l4 4 4-4M5 21h14',
  eye: 'M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12z M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z',
  quality: 'M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z',
  star: 'M12 2l3.09 6.26L22 9.27l-5 4.87 1.18 6.88L12 17.77l-6.18 3.25L7 14.14 2 9.27l6.91-1.01L12 2z',
  userProfile:
    'M224 256A128 128 0 1 0 224 0a128 128 0 1 0 0 256zm-45.7 48C79.8 304 0 383.8 0 482.3C0 498.7 13.3 512 29.7 512l388.6 0c16.4 0 29.7-13.3 29.7-29.7C448 383.8 368.2 304 269.7 304l-91.4 0z',
  folder: 'M3 6h7l2 2h9v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6z',
  close: 'M6 6l12 12M18 6L6 18',
  info: 'M12 21a9 9 0 1 1 0-18 9 9 0 0 1 0 18zM12 16v-4M12 8h.01',
  gain: 'M3 12h3l2-7 3 15 3-11 2 5h5',
  play: 'M8 5l11 7-11 7V5z',
  radio: 'M4 10h16v10H4zM7 10l10-5M8.5 15h.01M13 14h4M13 17h4',
  cover: 'M4 4h16v16H4z M4 16l4-4 3 3 5-6 4 5',
  server:
    'M5 4h14a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2z M5 13h14a2 2 0 0 1 2 2v3a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-3a2 2 0 0 1 2-2z M7 7h.01 M7 16h.01 M11 7h7 M11 16h7',
  more: 'M3.4,12 a1.6,1.6 0 1,0 3.2,0 a1.6,1.6 0 1,0 -3.2,0 M10.4,12 a1.6,1.6 0 1,0 3.2,0 a1.6,1.6 0 1,0 -3.2,0 M17.4,12 a1.6,1.6 0 1,0 3.2,0 a1.6,1.6 0 1,0 -3.2,0',
  settings:
    'M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z',
} as const;

type IconName = keyof typeof ICON_PATHS;
type IconRenderMode = 'stroke' | 'fill';

function SvgIcon({
  name,
  filled,
  renderMode = 'stroke',
}: {
  name: IconName;
  filled?: boolean;
  renderMode?: IconRenderMode;
}) {
  const isFillIcon = renderMode === 'fill' || name === 'userProfile';
  return (
    <svg viewBox={isFillIcon ? '0 0 512 512' : '0 0 24 24'} aria-hidden="true">
      <path
        d={ICON_PATHS[name]}
        fill={isFillIcon || filled ? 'currentColor' : 'none'}
        stroke={!isFillIcon && !filled ? 'currentColor' : 'none'}
        strokeLinecap={!isFillIcon ? 'round' : undefined}
        strokeLinejoin={!isFillIcon ? 'round' : undefined}
      />
    </svg>
  );
}

/** One compact quality badge assembled from the user's enabled details. */
function retentionQualityInfo(file: LibraryV2TrackFile): { label: string; title: string } | null {
  if (!file.acquired_quality_json || !file.retention_json) return null;
  try {
    const acquired = JSON.parse(file.acquired_quality_json) as {
      format?: string;
      bitrate?: number | null;
      sample_rate?: number | null;
      bit_depth?: number | null;
    };
    const transforms = JSON.parse(file.retention_json) as Array<{
      type?: string;
      source_replaced?: boolean;
    }>;
    const destructive = transforms.find((step) => step?.source_replaced === true);
    if (!destructive) return null;
    const acquiredParts = [
      acquired.format?.toUpperCase(),
      acquired.bit_depth ? `${acquired.bit_depth}bit` : null,
      acquired.sample_rate
        ? `${Number((acquired.sample_rate / 1000).toFixed(acquired.sample_rate % 1000 === 0 ? 0 : 1))}kHz`
        : null,
      acquired.bitrate ? `${bitrateKbps(acquired.bitrate, acquired.format)} kbps` : null,
    ].filter(Boolean);
    if (acquiredParts.length === 0) return null;
    const transformLabel =
      destructive.type === 'downsample_hires_flac'
        ? i18nT('library.page.retentionQuality.transformDownsample', {
            defaultValue: 'downsampled by retention policy',
          })
        : destructive.type === 'lossy_copy'
          ? i18nT('library.page.retentionQuality.transformLossy', {
              defaultValue: 'converted by retention policy',
            })
          : i18nT('library.page.retentionQuality.transformOther', {
              defaultValue: 'transformed by retention policy',
            });
    return {
      label: i18nT('library.page.retentionQuality.label', {
        defaultValue: 'acquired {{quality}}',
        quality: acquiredParts.join(' · '),
      }),
      title: i18nT('library.page.retentionQuality.title', {
        defaultValue:
          '{{quality}} was acquired and intentionally {{transform}}. Upgrade cutoff uses the acquired quality, while the main badge shows the file retained on disk.',
        quality: acquiredParts.join(' · '),
        transform: transformLabel,
      }),
    };
  } catch {
    return null;
  }
}

function QualityDisplay({ file }: { file: LibraryV2Track['file'] | null | undefined }) {
  const prefsQuery = useQuery(libraryV2UiPreferencesQueryOptions());
  if (!file) {
    return <span className={styles.qualityPlaceholderDash}>—</span>;
  }

  // An Opus/AAC bitrate is an average, not a setting — printed like a CBR
  // number it invites "this Opus is worse than that MP3", which is the
  // opposite of what it says.
  const quality = formatQuality(file, qualityParts(prefsQuery.data));

  if (!quality.label) return null;
  const retention = retentionQualityInfo(file);

  return (
    <span className={styles.qualityDisplay}>
      <span className={styles.qualityTag} title={quality.title}>
        {quality.label}
      </span>
      {retention ? (
        <span className={styles.retentionQualityBadge} title={retention.title}>
          {retention.label}
        </span>
      ) : null}
    </span>
  );
}

// --- shared building blocks --------------------------------------------------

function useNavigate(): UseNavigateResult<'/library'> {
  return useRouterNavigate({ from: '/library' });
}

const LOCAL_ARTWORK_PREFIX = '/api/library/v2/artwork/';

/** Set (never duplicate) the `v` cache-bust parameter on an artwork URL. */
function withCacheBust(url: string, version: number): string {
  const [path, query = ''] = url.split('?');
  const params = new URLSearchParams(query);
  params.set('v', String(version));
  return `${path}?${params.toString()}`;
}

/** Cover/poster image with a graceful placeholder when no artwork resolves.
 *  ``thumb`` requests the small resized variant for fast list rendering. */
export function Artwork({
  src,
  alt,
  className,
  thumb: useThumbnail,
  remote,
  fallback,
}: {
  src: string;
  alt: string;
  className: string;
  thumb?: boolean;
  /** what shows when there's no picture at all; the small note by default */
  fallback?: ReactNode;
  /** ldp-07: the provider CDN cover for this entity. Painted instead of the
   *  placeholder while a cold local build is still running, so a first visit
   *  shows real artwork at CDN speed exactly like the legacy page did. */
  remote?: string | null;
}) {
  // Only SoulSync's artwork endpoint understands ``size=thumb``. Appending it
  // to Spotify/Deezer/CDN URLs (the previous behavior) can invalidate signed
  // URLs; it also produced ``...?v=123?size=thumb`` for cache-busted local art.
  const sized = useThumbnail ? thumb(src, 'card') : src;
  const local = Boolean(sized) && sized.startsWith(LOCAL_ARTWORK_PREFIX);
  const base =
    sized && useThumbnail && local ? `${sized}${sized.includes('?') ? '&' : '?'}size=thumb` : sized;
  // rev25-12: this state is keyed to the base it belongs to and reset the
  // instant `base` changes — during render, not in a `[base]` effect. An
  // effect fires only after this render already committed, so a src change
  // (e.g. a list refetch landing a fresh `?v=`) used to commit one frame that
  // still carried the previous base's cache-bust suffix on the new URL,
  // forcing every such change to load the image twice. Adjusting state during
  // render (React's documented pattern for this) means the corrected value is
  // what actually gets painted, never a transient wrong one.
  const [state, setState] = useState({
    base,
    failed: false,
    remoteFailed: false,
    version: 0,
  });
  if (state.base !== base) setState({ base, failed: false, remoteFailed: false, version: 0 });
  const failed = state.base === base && state.failed;
  const remoteFailed = state.base === base && state.remoteFailed;
  const version = state.base === base ? state.version : 0;
  // A falsy `base` must stay falsy: `''` plus a suffix produces the truthy
  // string `'?v=1'`, which `<img>` resolves against the current document — a
  // broken-image flash — instead of the placeholder. `v` is *replaced*, not
  // appended: the list response already ships one for cached covers.
  const url = base && version ? withCacheBust(base, version) : base;
  // rev25-02: a cold cover 404s while the server builds it in the background.
  // An `<img>` cannot read `X-Artwork-Pending`, so the wait is driven by the
  // server: subscribe until the build is reported ready (render it) or
  // unavailable (the placeholder is final), instead of a fixed retry ladder
  // that expired before slow builds finished.
  // a cdn stand-in that already painted stays for this view: swapping it
  // for the freshly built local copy flashed a second, different picture
  // under the user. the local copy is what the next load shows.
  const remotePainted = useRef(false);
  useEffect(() => {
    if (!failed || !local) return;
    const target = parseArtworkTarget(base);
    if (!target) return;
    return watchPendingArtwork(target.kind, target.id, (readyVersion) => {
      if (readyVersion == null || remotePainted.current) return;
      setState((current) =>
        current.base === base
          ? {
              base,
              failed: false,
              remoteFailed: current.remoteFailed,
              version: readyVersion,
            }
          : current,
      );
    });
  }, [failed, local, base]);
  // The local copy stays the long-term truth (a manual cover pick, an embedded
  // cover, offline/NAS); the CDN url only stands in for the wait. Its own
  // failure is tracked separately, or falling back would re-trigger itself.
  const usingRemote = failed && !remoteFailed && Boolean(remote) && remote !== url;
  const shown = usingRemote ? (remote as string) : url;
  // dev's grid: the picture eases in from the dark tile once its bytes have
  // arrived instead of popping. a cached image can be complete before onLoad
  // is wired, so it's read off the element too.
  const [loadedSrc, setLoadedSrc] = useState<string | null>(null);
  const imgRef = useRef<HTMLImageElement | null>(null);
  useEffect(() => {
    const el = imgRef.current;
    if (el && el.complete && el.naturalWidth > 0) setLoadedSrc(shown);
  }, [shown]);
  const handleError = () => {
    const field = usingRemote ? 'remoteFailed' : 'failed';
    setState((current) => (current.base === base ? { ...current, [field]: true } : current));
  };
  if (!shown || (failed && !usingRemote)) {
    if (fallback) return <>{fallback}</>;
    return (
      <div className={`${className} ${styles.artPlaceholder}`} aria-label={alt}>
        ♪
      </div>
    );
  }
  return (
    <img
      ref={imgRef}
      className={`${className} ${styles.artFade}`}
      data-loaded={loadedSrc === shown ? 'true' : 'false'}
      src={shown}
      alt={alt}
      loading="lazy"
      referrerPolicy="no-referrer"
      onLoad={() => {
        if (usingRemote) remotePainted.current = true;
        setLoadedSrc(shown);
      }}
      onError={handleError}
    />
  );
}

function useMonitorMutation() {
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWish();
  const canWatch = useLibraryV2CanWatch();
  return useMutation({
    mutationFn: async (v: {
      entity: 'artists' | 'albums' | 'tracks';
      id: number | null;
      monitored: boolean;
      albumId?: number;
      trackNumber?: number;
      discNumber?: number;
      title?: string;
    }) => {
      if (!canWrite) {
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      }
      if (v.entity === 'artists' && !canWatch) {
        throw new Error(
          i18nT('library.page.monitorToggle.watchlistNotInProfile', {
            defaultValue: "The Watchlist isn't part of your profile",
          }),
        );
      }
      let targetId = v.id;
      if (targetId == null && v.entity === 'tracks') {
        if (v.albumId == null || v.trackNumber == null) {
          throw new Error(
            i18nT('library.page.monitorToggle.trackNotWishlistable', {
              defaultValue: 'This track cannot go on your Wishlist yet',
            }),
          );
        }
        const created = await materializeLibraryV2MissingTrack(v.albumId, {
          track_number: v.trackNumber,
          disc_number: v.discNumber ?? 1,
          title: v.title,
        });
        targetId = created.track_id;
      }
      if (targetId != null) {
        return setLibraryV2Monitored(v.entity, targetId, v.monitored);
      }
    },
    onSettled: () => queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY }),
  });
}

function mutationErrorMessage(error: unknown, fallback: string): string {
  return error instanceof Error && error.message.trim() ? error.message : fallback;
}

function QueryFailure({
  error,
  fallback,
  retry,
}: {
  error: unknown;
  fallback: string;
  retry: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.searchError} role="alert">
      {mutationErrorMessage(error, fallback)}{' '}
      <button type="button" className={styles.inlineRetry} onClick={retry}>
        {t('library.page.queryFailure.tryAgain', { defaultValue: 'Try again' })}
      </button>
    </div>
  );
}

/** Lidarr-style monitor toggle (filled bookmark = monitored). */
/** dev's words: an artist is on the Watchlist, an album or a track on the
 *  Wishlist. Library v2 called both "monitoring" behind one bookmark */
export function listToggleLabel(
  entity: 'artists' | 'albums' | 'tracks',
  on: boolean,
  pending = false,
): string {
  const list =
    entity === 'artists'
      ? i18nT('library.page.listToggleLabel.watchlist', { defaultValue: 'Watchlist' })
      : i18nT('library.page.listToggleLabel.wishlist', { defaultValue: 'Wishlist' });
  if (pending) {
    return i18nT('library.page.listToggleLabel.updating', {
      defaultValue: 'Updating your {{list}}',
      list,
    });
  }
  return on
    ? i18nT('library.page.listToggleLabel.remove', {
        defaultValue: 'Remove from {{list}}',
        list,
      })
    : i18nT('library.page.listToggleLabel.add', {
        defaultValue: 'Add to {{list}}',
        list,
      });
}

export function MonitorToggle({
  entity,
  id,
  monitored,
  albumId,
  trackNumber,
  discNumber,
  title,
  prominent = false,
  owned = false,
}: {
  entity: 'artists' | 'albums' | 'tracks';
  id: number | null;
  monitored: boolean;
  albumId?: number;
  trackNumber?: number;
  discNumber?: number;
  title?: string;
  prominent?: boolean;
  /** #2551: the track has its file. kept, not waiting on the Wishlist */
  owned?: boolean;
}) {
  const { t } = useTranslation();
  const mutation = useMonitorMutation();
  const canWish = useLibraryV2CanWish();
  // #2209: an artist's toggle is the Watchlist's. a profile without one
  // never sees it: its eye would show a list it can't open
  const canWatch = useLibraryV2CanWatch();
  const canWrite = entity === 'artists' ? canWatch : canWish;
  if (entity === 'artists' && !canWatch) return null;
  const nextMonitored = !monitored;
  // #2551: a song you have isn't waiting on the Wishlist. the heart says it's
  // kept (got again if the file goes, upgraded if its profile wants better)
  const kept = entity === 'tracks' && owned && monitored;
  const listLabel =
    entity === 'artists'
      ? t('library.page.listToggleLabel.watchlist', { defaultValue: 'Watchlist' })
      : t('library.page.listToggleLabel.wishlist', { defaultValue: 'Wishlist' });
  return (
    <span className={styles.monitorControl} onClick={(e) => e.stopPropagation()}>
      <button
        type="button"
        className={`${styles.monitorBtn} ${monitored ? styles.monitorOn : ''} ${kept ? styles.monitorKept : ''} ${prominent ? styles.monitorProminent : ''}`}
        data-kept={kept ? '' : undefined}
        aria-pressed={monitored}
        aria-label={
          kept && !mutation.isPending
            ? t('library.page.monitorToggle.stopKeeping', {
                defaultValue: 'Stop keeping this song',
              })
            : listToggleLabel(entity, monitored, mutation.isPending)
        }
        title={
          mutation.isError
            ? t('library.page.monitorToggle.updateFailedTitle', {
                defaultValue: 'Could not update your {{list}}. Click to try again',
                list: listLabel,
              })
            : entity === 'artists' && monitored
              ? t('library.page.monitorToggle.removeArtistHint', {
                  defaultValue:
                    'On your Watchlist. Click to remove this artist (files and wishlisted tracks stay as they are)',
                })
              : entity === 'artists'
                ? t('library.page.monitorToggle.addArtistHint', {
                    defaultValue: 'Add this artist to your Watchlist',
                  })
                : kept
                  ? t('library.page.monitorToggle.keptHint', {
                      defaultValue:
                        "Kept. You have this song, so it isn't on your Wishlist. SoulSync gets it again if the file goes missing, and upgrades it only if its quality profile allows upgrades. Click to stop keeping it",
                    })
                  : monitored && entity === 'albums'
                    ? t('library.page.monitorToggle.removeAlbumHint', {
                        defaultValue:
                          'On your Wishlist. SoulSync gets the songs it is missing. Click to remove it',
                      })
                    : monitored
                      ? t('library.page.monitorToggle.removeHint', {
                          defaultValue: 'On your Wishlist. Click to remove it',
                        })
                      : t('library.page.monitorToggle.addHint', {
                          defaultValue: 'Add to your Wishlist. SoulSync gets it, then keeps it',
                        })
        }
        data-requires-write=""
        disabled={mutation.isPending || !canWrite}
        onClick={() => {
          if (!canWrite) return;
          mutation.mutate({
            entity,
            id,
            monitored: nextMonitored,
            albumId,
            trackNumber,
            discNumber,
            title,
          });
        }}
      >
        {entity === 'artists' ? <WatchlistIcon on={monitored} /> : <WishlistIcon on={monitored} />}
      </button>
      {mutation.isError ? (
        <span
          className={styles.monitorError}
          role="alert"
          title={mutationErrorMessage(
            mutation.error,
            t('library.page.monitorToggle.updateFailed', {
              defaultValue: 'Could not update your {{list}}',
              list: listLabel,
            }),
          )}
        >
          {t('library.page.monitorToggle.updateFailedLabel', {
            defaultValue: 'Update failed. Click to try again',
          })}
        </span>
      ) : null}
    </span>
  );
}

/**
 * Whether this profile may mutate the catalogue (iss29-C10).
 *
 * `_guard` in api/library_v2.py rejects EVERY non-GET from a non-admin profile
 * — the lib2 monitored columns are global, so a second profile's write would
 * overwrite the admin's state (P0-02). The UI knew nothing about that, so a
 * read-only profile was offered the full toolbar and every button answered 403
 * on click. Missing capability data must fail closed.
 */
export const LibraryV2CanWriteContext = createContext(false);
/** E-13: monitor and Automatic Search -- the admin anywhere, a profile in a
 *  library of its own. Everything else stays behind LibraryV2CanWriteContext. */
export const LibraryV2CanWishContext = createContext(false);

export function useLibraryV2CanWrite(): boolean {
  return useContext(LibraryV2CanWriteContext);
}

export function useLibraryV2CanWish(): boolean {
  return useContext(LibraryV2CanWishContext) || useContext(LibraryV2CanWriteContext);
}

/** #2209: the server's can_watch: may follow artists on its own Watchlist */
export const LibraryV2CanWatchContext = createContext(false);

/**
 * #2209: following an artist is the Watchlist's. a member whose profile has
 * no Watchlist page gets no Add to / Remove from Watchlist here either (the
 * server refuses them). the live permission map follows an admin's change
 * without a reload. the admin always may.
 */
export function useLibraryV2CanWatch(): boolean {
  const canWrite = useContext(LibraryV2CanWriteContext);
  const canWish = useLibraryV2CanWish();
  const server = useContext(LibraryV2CanWatchContext);
  const live = usePermNotOff('music.watchlist');
  return canWrite || (canWish && server && live);
}

/** #2210: the server's can_tag: tags and ReplayGain into files of its own */
export const LibraryV2CanTagContext = createContext(false);

/** #2210: write tags / ReplayGain into files. the admin, or a profile in a
 *  library of its own (the server checks each file is its own). a member of
 *  the shared library may wish there but never touches its files. */
export function useLibraryV2CanTag(): boolean {
  return useContext(LibraryV2CanWriteContext) || useContext(LibraryV2CanTagContext);
}

/** the server's can_download: a wish that downloads right away is allowed */
export const LibraryV2CanDownloadContext = createContext(false);
/** the server's can_grab: a pick from Interactive Search may name a library row */
export const LibraryV2CanGrabContext = createContext(false);

/**
 * #2173: Automatic Search, Enhance Quality and Upgrade start a download. a
 * profile that asks first (or can't get music) never sees them: its way in
 * is the Wishlist, which turns into a request. the server says it on
 * /enabled (can_download); the live permission map follows an admin's
 * change without a reload. the admin always may.
 */
export function useLibraryV2CanSearch(): boolean {
  const canWrite = useContext(LibraryV2CanWriteContext);
  const canWish = useLibraryV2CanWish();
  const server = useContext(LibraryV2CanDownloadContext) || canWrite;
  const live = useMusicGet().mode === 'download';
  return canWish && server && live;
}

/** Interactive Search grabs straight into a library row: the admin, or a
 *  profile in a library of its own that may download (can_grab). */
export function useLibraryV2CanGrab(): boolean {
  const canSearch = useLibraryV2CanSearch();
  const canWrite = useContext(LibraryV2CanWriteContext);
  const grab = useContext(LibraryV2CanGrabContext) || canWrite;
  return canSearch && grab;
}

/** a search action's own rule: 'search' runs one, 'grab' picks a result */
type DownloadNeed = 'search' | 'grab';

function useMayDownload(need: DownloadNeed | undefined): boolean {
  const canSearch = useLibraryV2CanSearch();
  const canGrab = useLibraryV2CanGrab();
  if (!need) return true;
  return need === 'grab' ? canGrab : canSearch;
}

export function ActionButton({
  icon,
  label,
  onClick,
  title,
  busy,
  disabled,
  requiresWrite = true,
  requiresWish = false,
  requiresDownload,
  tone = 'default',
  primary = false,
}: {
  icon: IconName;
  label: ReactNode;
  onClick: () => void;
  title?: string;
  busy?: boolean;
  disabled?: boolean;
  requiresWrite?: boolean;
  /** E-13: monitor/search -- also a profile in a library of its own */
  requiresWish?: boolean;
  /** #2173: it starts a download. not drawn at all for a profile that can't */
  requiresDownload?: DownloadNeed;
  tone?: 'default' | 'danger';
  /** the one filled action on a toolbar */
  primary?: boolean;
}) {
  const canWrite = useLibraryV2CanWrite();
  const canWish = useLibraryV2CanWish();
  const mayDownload = useMayDownload(requiresDownload);
  const writeBlocked = requiresWish ? !canWish : requiresWrite && !canWrite;
  // #2210: a profile is never offered what it may not do (it read as a
  // control that answered "require the admin profile" on click)
  if (!mayDownload || writeBlocked) return null;
  return (
    <button
      type="button"
      className={`${styles.toolButton} ${tone === 'danger' ? styles.toolDanger : ''} ${primary ? styles.toolPrimary : ''}`}
      data-requires-write={requiresWrite && !requiresWish ? '' : undefined}
      data-requires-wish={requiresWish ? '' : undefined}
      disabled={busy || disabled}
      title={title}
      onClick={onClick}
    >
      <SvgIcon name={busy ? 'refresh' : icon} />
      <span>{label}</span>
    </button>
  );
}

/** Enhance Quality (#1062 review, point 2): how many of this artist's files
 *  the quality profile would still upgrade, monitored or not. Hidden at zero;
 *  the picks go to `onEnhance`, which monitors and searches them. */
function EnhanceQualityButton({
  artistId,
  artistName,
  busy,
  onEnhance,
}: {
  artistId: number;
  artistName: string;
  busy: boolean;
  onEnhance: (trackIds: number[], targetProfileId: number | null) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const canWrite = useLibraryV2CanWrite();
  // #2173: enhancing searches and downloads; a profile that asks first
  // never gets the button, so it never asks the server for the list either
  const canSearch = useLibraryV2CanSearch();
  const tracks =
    useQuery({ ...libraryV2EnhanceQueryOptions('artists', artistId), enabled: canSearch }).data
      ?.tracks ?? [];
  if (!canSearch || tracks.length === 0) return null;
  return (
    <>
      <ActionButton
        icon="quality"
        label={t('library.page.enhanceQualityButton.label', {
          defaultValue: 'Enhance Quality ({{count}})',
          count: tracks.length,
        })}
        requiresWish
        requiresDownload="search"
        title={t('library.page.enhanceQualityButton.title', {
          defaultValue: 'Files below their quality profile — pick which to upgrade',
        })}
        busy={busy}
        onClick={() => setOpen(true)}
      />
      {open ? (
        <EnhanceQualityModal
          title={artistName}
          tracks={tracks}
          scope={{ entity: 'artists', id: artistId }}
          canChooseTarget={canWrite}
          onClose={() => setOpen(false)}
          onEnhance={(trackIds, targetProfileId) => {
            setOpen(false);
            onEnhance(trackIds, targetProfileId);
          }}
        />
      ) : null}
    </>
  );
}

function IconActionButton({
  icon,
  title,
  onClick,
  disabled,
  requiresWrite = false,
  requiresWish = false,
  requiresDownload,
  tone = 'default',
}: {
  icon: IconName;
  title: string;
  onClick: () => void;
  disabled?: boolean;
  requiresWrite?: boolean;
  /** E-13: monitor/search -- also a profile in a library of its own */
  requiresWish?: boolean;
  /** #2173: it starts a download. not drawn at all for a profile that can't */
  requiresDownload?: DownloadNeed;
  tone?: 'default' | 'danger';
}) {
  const canWrite = useLibraryV2CanWrite();
  const canWish = useLibraryV2CanWish();
  const mayDownload = useMayDownload(requiresDownload);
  const writeBlocked = requiresWish ? !canWish : requiresWrite && !canWrite;
  // #2210: a profile is never offered what it may not do (it read as a
  // control that answered "require the admin profile" on click)
  if (!mayDownload || writeBlocked) return null;
  return (
    <button
      type="button"
      className={`${styles.iconAction} ${tone === 'danger' ? styles.toolDanger : ''}`}
      aria-label={title}
      title={title}
      data-requires-write={requiresWrite && !requiresWish ? '' : undefined}
      data-requires-wish={requiresWish ? '' : undefined}
      disabled={disabled}
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
    >
      <SvgIcon name={icon} />
    </button>
  );
}

/** What a finished "Refresh & Scan" actually did, in one line.
 *
 *  Without this the button was indistinguishable from a no-op: the report
 *  that started this work was "no matter how often I press it, nothing
 *  happens" — and for the two files in question nothing did, silently. A scan
 *  that repointed a renamed file or retired a deleted one has to say so.
 */
function refreshSummary(result: LibraryV2JobState['result']): string {
  const count = (key: string) => Number(result?.[key] ?? 0) || 0;
  const parts = [
    i18nT('library.page.refreshSummary.filesScanned', {
      count: count('scanned'),
      defaultValue_one: '{{count}} file scanned',
      defaultValue_other: '{{count}} files scanned',
    }),
  ];
  if (result?.metadata_issues != null)
    parts.push(
      i18nT('library.page.refreshSummary.metadataIssues', {
        defaultValue: '{{count}} metadata issues',
        count: count('metadata_issues'),
      }),
      i18nT('library.page.refreshSummary.incompletelyChecked', {
        defaultValue: '{{count}} incompletely checked',
        count: count('metadata_unknown'),
      }),
    );
  if (count('path_repointed'))
    parts.push(
      i18nT('library.page.refreshSummary.renamedFileRelinked', {
        defaultValue: '{{count}} renamed file relinked',
        count: count('path_repointed'),
      }),
    );
  if (count('recovered'))
    parts.push(
      i18nT('library.page.refreshSummary.recovered', {
        defaultValue: '{{count}} back',
        count: count('recovered'),
      }),
    );
  if (count('missing_confirmed'))
    parts.push(
      i18nT('library.page.refreshSummary.nowMissing', {
        defaultValue: '{{count}} now missing',
        count: count('missing_confirmed'),
      }),
    );
  if (count('missing_suspected'))
    parts.push(
      i18nT('library.page.refreshSummary.unverified', {
        defaultValue: '{{count}} unverified',
        count: count('missing_suspected'),
      }),
    );
  if (count('leftover_tracks_folded'))
    parts.push(
      i18nT('library.page.refreshSummary.leftoverFolded', {
        count: count('leftover_tracks_folded'),
        defaultValue_one: '{{count}} leftover row with no file folded',
        defaultValue_other: '{{count}} leftover rows with no file folded',
      }),
    );
  if (count('tracks_renumbered'))
    parts.push(
      i18nT('library.page.refreshSummary.trackNumbersFixed', {
        count: count('tracks_renumbered'),
        defaultValue_one: '{{count}} track number fixed from the file',
        defaultValue_other: '{{count}} track numbers fixed from the file',
      }),
    );
  const drifting = count('path_drift') - count('path_repointed');
  if (drifting > 0)
    parts.push(
      i18nT('library.page.refreshSummary.needingReview', {
        defaultValue: '{{count}} needing review in Stale Index Paths',
        count: drifting,
      }),
    );
  return i18nT('library.page.refreshSummary.result', {
    defaultValue: 'Refresh & Scan: {{parts}}.',
    parts: parts.join(', '),
  });
}

export function ArtistRefreshButton({ artistId }: { artistId: number }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: async () => {
      const jobId = await refreshLibraryV2('artists', artistId);
      const state = await awaitBulkJobState(queryClient, jobId);
      if (state.error) throw new Error(state.error);
      return state;
    },
    // the job poll already refreshed the library when the job settled
    onSuccess: (state) => {
      window.showToast?.(refreshSummary(state.result), 'success');
    },
  });

  return (
    <span className={styles.toolbarMutationControl}>
      <ActionButton
        icon="refresh"
        label={
          mutation.isPending
            ? t('library.page.artistRefreshButton.refreshing', { defaultValue: 'Refreshing...' })
            : mutation.isError
              ? t('library.page.artistRefreshButton.retry', {
                  defaultValue: 'Retry Refresh & Scan',
                })
              : t('library.page.artistRefreshButton.label', { defaultValue: 'Refresh & Scan' })
        }
        title={t('library.page.artistRefreshButton.title', {
          defaultValue:
            'Re-read files on disk: existence, audio quality and embedded tags. Provider metadata is unchanged.',
        })}
        busy={mutation.isPending}
        onClick={() => mutation.mutate()}
      />
      {mutation.isError ? (
        <span className={styles.toolbarMutationError} role="alert">
          {mutationErrorMessage(
            mutation.error,
            t('library.page.artistRefreshButton.failed', {
              defaultValue: 'Refresh & Scan failed',
            }),
          )}
        </span>
      ) : null}
    </span>
  );
}

function ModalShell({
  title,
  description,
  className,
  wide,
  detail,
  match,
  settings,
  onClose,
  children,
}: {
  title: string;
  description?: ReactNode;
  className?: string;
  wide?: boolean;
  /** Fixed width+height (tab body scrolls internally) so tabbed content
   *  (track/album detail modals) doesn't resize/jump when switching tabs. */
  detail?: boolean;
  /** Roomier matching surface for identity cards + release context. */
  match?: boolean;
  /** Viewport-bound, vertically scrolling table-settings surface. */
  settings?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <DialogFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      className={`${styles.modal} ${styles.modalFramed} ${className ?? ''} ${wide ? styles.modalWorkspace : ''} ${detail ? styles.modalDetail : ''} ${match ? styles.modalMatch : ''} ${settings ? styles.modalSettings : ''}`}
    >
      <DialogHeader
        title={title}
        closeLabel={t('common.action.close', { defaultValue: 'Close' })}
        compact
        className={styles.dialogHead}
      >
        {description ? <span className={styles.toolDescription}>{description}</span> : null}
      </DialogHeader>
      <div className={styles.modalContent}>{children}</div>
    </DialogFrame>
  );
}

// --- metadata match chips (legacy Enhanced-View parity) ---------------------

function matchChipClass(status: string): string {
  if (status === 'matched') return styles.matchMatched;
  if (status === 'not_found' || status === 'cleared') return styles.matchNotFound;
  return styles.matchPending;
}

/** P2B-3: what the workers last heard, in words (3.6.1 said "not found") */
export function matchStatusText(status: string): string {
  if (status === 'not_found') {
    return i18nT('library.page.matchStatus.notFound', { defaultValue: 'not found' });
  }
  if (status === 'cleared') {
    return i18nT('library.page.matchStatus.cleared', {
      defaultValue: 'cleared, match it by hand',
    });
  }
  if (status === 'error') {
    return i18nT('library.page.matchStatus.lookupFailed', {
      defaultValue: 'lookup failed, will retry',
    });
  }
  if (status === 'pending') {
    return i18nT('library.page.matchStatus.notTried', { defaultValue: 'not tried yet' });
  }
  return status;
}

/** §52.5/§56.2: only Spotify/Deezer artist search results and the live
 *  artist_stats lookup carry these — the shared backend convention treats 0
 *  as "not provided", not a real value, so this returns null rather than
 *  printing "0 followers". */
function formatMatchStat(result: { followers?: number; popularity?: number }): string | null {
  const parts: string[] = [];
  if (result.followers)
    parts.push(
      i18nT('library.page.matchStat.followers', {
        defaultValue: '{{followers}} followers',
        followers: formatCompactNumber(result.followers),
      }),
    );
  if (result.popularity)
    parts.push(
      i18nT('library.page.matchStat.popularity', {
        defaultValue: '{{count}} popularity',
        count: result.popularity,
      }),
    );
  return parts.length ? parts.join(' · ') : null;
}

function formatCompactNumber(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1).replace(/\.0$/, '')}M`;
  if (value >= 1_000) return `${(value / 1_000).toFixed(1).replace(/\.0$/, '')}K`;
  return value.toLocaleString('en-US');
}

function matchOriginLabel(origin?: LibraryV2MatchService['match_origin']): string | null {
  if (origin === 'manual') {
    return i18nT('library.page.matchOrigin.manual', { defaultValue: 'Manual match' });
  }
  if (origin === 'automatic') {
    return i18nT('library.page.matchOrigin.automatic', { defaultValue: 'Automatic match' });
  }
  if (origin === 'legacy') {
    return i18nT('library.page.matchOrigin.legacy', { defaultValue: 'Legacy match' });
  }
  return null;
}

const WATCHLIST_MATCH_PROVIDERS = new Set([
  'spotify',
  'itunes',
  'deezer',
  'discogs',
  'amazon',
  'musicbrainz',
]);

function MatchReleaseStrip({ albums }: { albums: LibraryV2MatchRelease[] }) {
  const { t } = useTranslation();
  if (!albums.length) return null;
  return (
    <div
      className={styles.matchReleaseStrip}
      aria-label={t('library.page.matchReleaseStrip.aria', {
        defaultValue: 'Albums from this artist match',
      })}
    >
      {albums.map((album, index) => (
        <div key={album.id || `${album.title}-${index}`} className={styles.matchReleaseCard}>
          <Artwork src={album.image || ''} alt={album.title} className={styles.matchReleaseCover} />
          <span className={styles.matchReleaseTitle} title={album.title}>
            {album.title}
          </span>
          <span className={styles.matchReleaseMeta}>
            {[album.album_type, formatReleaseDate(album.release_date)]
              .filter(Boolean)
              .join(' · ') ||
              t('library.page.matchReleaseStrip.release', { defaultValue: 'Release' })}
          </span>
        </div>
      ))}
    </div>
  );
}

function MatchArtistReleaseContext({
  result,
  service,
  autoLoad,
}: {
  result: LibraryV2MatchSearchResult;
  service: string;
  autoLoad: boolean;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(autoLoad);
  const provider = result.provider || service;
  const query = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'match-release-preview', provider, result.id],
    queryFn: () =>
      fetchLibraryV2MatchArtistReleases({
        service: provider,
        artist_id: result.id,
        artist_name: result.name,
        limit: 6,
      }),
    enabled: open,
    staleTime: 10 * 60 * 1000,
    retry: false,
  });

  if (!open) {
    return (
      <button type="button" className={styles.matchReleaseToggle} onClick={() => setOpen(true)}>
        {t('library.page.matchArtistReleaseContext.preview', { defaultValue: 'Preview albums' })}
      </button>
    );
  }
  if (query.isLoading) {
    return (
      <span className={styles.matchReleaseHint}>
        {t('library.page.matchArtistReleaseContext.loading', {
          defaultValue: 'Loading album context…',
        })}
      </span>
    );
  }
  if (query.isError) {
    return (
      <span className={styles.matchReleaseHint}>
        {t('library.page.matchArtistReleaseContext.unavailable', {
          defaultValue: 'Album context unavailable right now.',
        })}
      </span>
    );
  }
  if (query.data?.supported === false) {
    return (
      <span className={styles.matchReleaseHint}>
        {t('library.page.matchArtistReleaseContext.noPreview', {
          defaultValue: 'This provider has no album preview.',
        })}
      </span>
    );
  }
  if (!query.data?.albums.length) {
    return (
      <span className={styles.matchReleaseHint}>
        {t('library.page.matchArtistReleaseContext.noAlbums', {
          defaultValue: 'No albums returned for this identity.',
        })}
      </span>
    );
  }
  return <MatchReleaseStrip albums={query.data.albums} />;
}

/** The metadata providers this page names, in display order: the chip
 *  abbreviation and the colour of the enrichment ring and the Enrich menu dot. */
const PROVIDERS: { key: string; label: string; abbr?: string; color?: string }[] = [
  { key: 'spotify', label: 'Spotify', abbr: 'SP', color: '#1db954' },
  { key: 'musicbrainz', label: 'MusicBrainz', abbr: 'MB', color: '#ba55d3' },
  { key: 'deezer', label: 'Deezer', abbr: 'Dz', color: '#a238ff' },
  { key: 'itunes', label: 'iTunes', abbr: 'iT', color: '#fc3c44' },
  { key: 'audiodb', label: 'AudioDB', abbr: 'ADB', color: '#1a9fff' },
  { key: 'discogs', label: 'Discogs', color: '#D4A574' },
  { key: 'lastfm', label: 'Last.fm', abbr: 'LFM', color: '#d51007' },
  { key: 'genius', label: 'Genius', abbr: 'Gen', color: '#ffff64' },
  { key: 'tidal', label: 'Tidal', color: '#00ffff' },
  { key: 'qobuz', label: 'Qobuz', color: '#4285f4' },
  { key: 'amazon', label: 'Amazon', abbr: 'Amz' },
  { key: 'jiosaavn', label: 'JioSaavn', abbr: 'JS' },
  { key: 'bandcamp', label: 'Bandcamp', abbr: 'BC', color: '#1da0c3' },
];
const PROVIDER_BY_KEY = new Map(PROVIDERS.map((p) => [p.key, p]));

function getServiceAbbreviation(service: string): string {
  return PROVIDER_BY_KEY.get(service.toLowerCase())?.abbr ?? service.substring(0, 3);
}

/** A row of provider match chips. Clicking a chip opens the manual-match modal
 *  (reuses the app-wide match endpoints via the legacy entity id). */
export function MatchChips({
  entityType,
  entityName,
  services,
  abbreviated = false,
  showAll = false,
  entityImage,
  artistReleases = [],
  watchlistRowId,
}: {
  entityType: 'artist' | 'album' | 'track';
  entityName: string;
  services: LibraryV2MatchService[];
  abbreviated?: boolean;
  /** B5 opt-in override: show every provider chip, including ones this
   *  instance never configured (A8's default hides those as noise). */
  showAll?: boolean;
  entityImage?: string | null;
  artistReleases?: LibraryV2AlbumSummary[];
  watchlistRowId?: number;
}) {
  const { t } = useTranslation();
  const canWrite = useLibraryV2CanWrite();
  const prefsQuery = useQuery(libraryV2UiPreferencesQueryOptions());
  const [active, setActive] = useState<LibraryV2MatchService | null>(null);
  // A8: hide chips for providers nobody configured on this instance — a
  // permanently grey Tidal/Qobuz/… row was pure noise. `available` is
  // `undefined` for older cached responses, which reads as available.
  // Also support manual exclusion via visible_match_providers preference.
  const visibleProviders = prefsQuery.data?.track_table.visible_match_providers ?? {};
  const visible = services.filter((s) => {
    if (visibleProviders[s.service] === false) return false;
    return showAll ? true : s.available !== false;
  });
  if (!visible.length) return null;
  return (
    <div className={abbreviated ? styles.trackMatchChips : styles.matchChips}>
      {visible.map((s) => {
        const details = [
          s.external_id
            ? t('library.page.matchChips.id', { defaultValue: 'id: {{id}}', id: s.external_id })
            : t('library.page.matchChips.noId', { defaultValue: 'no id' }),
          s.last_attempted
            ? t('library.page.matchChips.lastAttempted', {
                defaultValue: 'last: {{at}}',
                at: s.last_attempted.slice(0, 16).replace('T', ' '),
              })
            : null,
          s.library_v2_entity_id != null
            ? t('library.page.matchChips.clickToMatch', { defaultValue: 'click to (re)match' })
            : null,
          matchOriginLabel(s.match_origin),
        ]
          .filter(Boolean)
          .join(' · ');
        const tip = t('library.page.matchChips.tip', {
          defaultValue: '{{label}}: {{status}} ({{details}})',
          label: s.label,
          status: matchStatusText(s.status),
          details,
        });
        return (
          <button
            key={s.service}
            type="button"
            className={`${styles.matchChip} ${abbreviated ? styles.trackMatchChip : ''} ${matchChipClass(s.status)}`}
            // review 4 R4-E-4: everyone reads why a chip says what it says
            title={
              canWrite
                ? tip
                : t('library.page.matchChips.adminOnly', {
                    defaultValue: "{{tip}}. Matching is the admin's",
                    tip,
                  })
            }
            data-requires-write=""
            disabled={!canWrite || s.library_v2_entity_id == null}
            onClick={() => {
              if (canWrite) setActive(s);
            }}
          >
            <span>{abbreviated ? getServiceAbbreviation(s.service) : s.label}</span>
          </button>
        );
      })}
      {active && active.library_v2_entity_id != null ? (
        <ManualMatchModal
          entityType={entityType}
          entityName={entityName}
          service={active}
          entityImage={entityImage}
          artistReleases={artistReleases}
          watchlistRowId={watchlistRowId}
          onClose={() => setActive(null)}
        />
      ) : null}
    </div>
  );
}

/** iss28-01: compact effective Check summary. Human approval wins over the
 * raw AcoustID skip because it explains why the technical check was bypassed. */
export function TrackCheckBadge({ file }: { file: LibraryV2TrackFile | null }) {
  const { t } = useTranslation();
  if (!file) return <span className={styles.muted}>—</span>;
  if (file.check_findings?.length)
    return (
      <span
        className={styles.statusWarn}
        title={file.check_findings.map((f) => f.last_error || f.title).join('\n')}
      >
        {t('library.page.trackCheckBadge.checkIssues', {
          defaultValue: '{{count}} check issues',
          count: file.check_findings.length,
        })}
      </span>
    );
  const detail = file.pipeline_result?.acoustid_message;
  if (file.file_state === 'missing_confirmed' || file.file_state === 'deleted') {
    // Nothing can fingerprint a file that is not there. "Not scanned" here
    // reads as a failure of the scanner rather than the state of the file.
    return (
      <span
        className={`${styles.verificationBadge} ${styles.verificationUnverified}`}
        title={t('library.page.trackCheckBadge.missingTitle', {
          defaultValue: 'The file is no longer on disk, so no check can run against it',
        })}
      >
        {t('library.page.trackCheckBadge.fileMissing', { defaultValue: 'File missing' })}
      </span>
    );
  }
  if (file.verification_status === 'human_verified') {
    return (
      <span
        className={`${styles.verificationBadge} ${styles.verificationHuman}`}
        title={
          detail
            ? t('library.page.trackCheckBadge.humanVerifiedDetail', {
                defaultValue: 'Human verified; AcoustID detail: {{detail}}',
                detail,
              })
            : t('library.page.trackCheckBadge.humanVerifiedHint', {
                defaultValue: 'Human verified: this file was explicitly approved',
              })
        }
      >
        {t('library.page.trackCheckBadge.humanVerified', { defaultValue: 'Human verified' })}
      </span>
    );
  }
  if (file.acoustid_status === 'fail') {
    return (
      <span
        className={`${styles.verificationBadge} ${styles.verificationMismatch}`}
        title={
          detail
            ? t('library.page.trackCheckBadge.mismatchDetail', {
                defaultValue: 'AcoustID says this is a different recording: {{detail}}',
                detail,
              })
            : t('library.page.trackCheckBadge.mismatchHint', {
                defaultValue: 'The audio fingerprint matches a different recording',
              })
        }
      >
        {t('library.page.trackCheckBadge.mismatch', { defaultValue: 'Mismatch' })}
      </span>
    );
  }
  if (file.acoustid_status === 'pass') {
    return (
      <span
        className={`${styles.verificationBadge} ${styles.verificationVerified}`}
        title={
          detail
            ? t('library.page.trackCheckBadge.passedDetail', {
                defaultValue: 'AcoustID check passed: {{detail}}',
                detail,
              })
            : t('library.page.trackCheckBadge.passedHint', {
                defaultValue: 'AcoustID fingerprint check passed',
              })
        }
      >
        {t('library.page.trackCheckBadge.verified', { defaultValue: 'Verified' })}
      </span>
    );
  }
  // Administrative bypass — the check never ran. Kept distinct from the
  // branch below (ran, but couldn't confirm): the previous "Verification"
  // column separated these as "Bypassed" vs "Unverified", and collapsing
  // both into one "Skipped" word lost exactly the distinction a reader
  // needs to tell "we didn't check" from "we checked and don't know".
  if (file.verification_status === 'force_imported') {
    return (
      <span
        className={`${styles.verificationBadge} ${styles.verificationForced}`}
        title={
          detail
            ? t('library.page.trackCheckBadge.skippedDetail', {
                defaultValue: 'Check skipped: {{detail}}',
                detail,
              })
            : t('library.page.trackCheckBadge.skippedHint', {
                defaultValue: 'Check skipped by force/retry import',
              })
        }
      >
        {t('library.page.trackCheckBadge.skipped', { defaultValue: 'Skipped' })}
      </span>
    );
  }
  // approved by its id while AcoustID had no entry for it (#2963, opt-in): not
  // "Verified", nothing listened to it, and nothing to review either
  if (file.verification_status === 'id_matched') {
    return (
      <span
        className={`${styles.verificationBadge} ${styles.verificationHuman}`}
        title={
          detail ||
          t('library.page.trackCheckBadge.matchedByIdHint', {
            defaultValue:
              'AcoustID has no entry for this song. Its MusicBrainz recording and length match',
          })
        }
      >
        {t('library.page.trackCheckBadge.matchedById', { defaultValue: 'Matched by ID' })}
      </span>
    );
  }
  if (file.acoustid_status === 'skip') {
    return (
      <span
        className={`${styles.verificationBadge} ${styles.verificationUnverified}`}
        title={
          detail
            ? t('library.page.trackCheckBadge.unverifiedDetail', {
                defaultValue: 'AcoustID could not confirm this file: {{detail}}',
                detail,
              })
            : t('library.page.trackCheckBadge.unverifiedHint', {
                defaultValue:
                  'AcoustID ran but found no confident match — a low fingerprint score, an ambiguous cover/collab, or no match in its database',
              })
        }
      >
        {t('library.page.trackCheckBadge.unverified', { defaultValue: 'Unverified' })}
      </span>
    );
  }
  if (file.verification_status === 'verified') {
    // No fingerprint verdict of its own, but the verification pipeline did
    // accept this file. Every file the AcoustID scanner verified before it
    // started recording `acoustid_status` looks like this, and calling those
    // "Not scanned" is what made a fully scanned library read as untouched.
    return (
      <span
        className={`${styles.verificationBadge} ${styles.verificationVerified}`}
        title={
          detail
            ? t('library.page.trackCheckBadge.importVerifiedDetail', {
                defaultValue: 'Verified at import; AcoustID detail: {{detail}}',
                detail,
              })
            : t('library.page.trackCheckBadge.importVerifiedHint', {
                defaultValue:
                  'Verified — no separate fingerprint verdict is recorded for this file',
              })
        }
      >
        {t('library.page.trackCheckBadge.verified', { defaultValue: 'Verified' })}
      </span>
    );
  }
  return (
    <span
      className={`${styles.verificationBadge} ${styles.verificationUnverified}`}
      title={
        detail
          ? t('library.page.trackCheckBadge.notScannedDetail', {
              defaultValue: 'Not scanned: {{detail}}',
              detail,
            })
          : t('library.page.trackCheckBadge.notScannedHint', {
              defaultValue: 'No completed AcoustID check is recorded for this file',
            })
      }
    >
      {t('library.page.trackCheckBadge.notScanned', { defaultValue: 'Not scanned' })}
    </span>
  );
}

const QUALITY_FALLBACK_LABELS: Record<string, string> = {
  downsample: i18nT('library.page.qualityFallback.downsample', {
    defaultValue: 'Hi-Res downsampled',
  }),
  lossy_copy: i18nT('library.page.qualityFallback.lossyCopy', {
    defaultValue: 'Lossy copy created',
  }),
};

function ManualMatchModal({
  entityType,
  entityName,
  service,
  entityImage,
  artistReleases,
  watchlistRowId,
  onClose,
}: {
  entityType: 'artist' | 'album' | 'track';
  entityName: string;
  service: LibraryV2MatchService;
  entityImage?: string | null;
  artistReleases: LibraryV2AlbumSummary[];
  watchlistRowId?: number;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const [query, setQuery] = useState(entityName);
  const entityLabel =
    entityType === 'artist'
      ? t('library.page.manualMatch.entityArtist', { defaultValue: 'artist' })
      : entityType === 'album'
        ? t('library.page.manualMatch.entityAlbum', { defaultValue: 'album' })
        : t('library.page.manualMatch.entityTrack', { defaultValue: 'track' });
  const search = useMutation({
    mutationFn: () => {
      if (!canWrite)
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      return searchLibraryV2MatchService({
        service: service.service,
        entity_type: entityType,
        query,
      });
    },
  });
  const apply = useMutation({
    mutationFn: (result: LibraryV2MatchSearchResult) => {
      if (!canWrite)
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      const resultService = result.provider || service.service;
      return manualMatchLibraryV2Entity({
        entity_type: entityType,
        library_v2_entity_id: service.library_v2_entity_id,
        service: resultService,
        service_id: result.id,
        ...(entityType === 'artist' &&
        watchlistRowId &&
        WATCHLIST_MATCH_PROVIDERS.has(resultService)
          ? { watchlist_row_id: watchlistRowId }
          : {}),
      });
    },
    onSuccess: async (outcome) => {
      const note = announceWatchlistFollow({ updatedData: null, ...outcome }, service.service);
      if (note)
        window.showToast?.(
          t('library.page.manualMatch.matched', { defaultValue: 'Matched{{note}}', note }),
          'success',
        );
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      onClose();
    },
  });
  const clear = useMutation({
    mutationFn: () => {
      if (!canWrite)
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      return clearLibraryV2EntityMatch({
        entity_type: entityType,
        library_v2_entity_id: service.library_v2_entity_id,
        service: service.service,
        ...(entityType === 'artist' &&
        watchlistRowId &&
        WATCHLIST_MATCH_PROVIDERS.has(service.service)
          ? { watchlist_row_id: watchlistRowId }
          : {}),
      });
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      onClose();
    },
  });
  const results = search.data ?? [];
  const currentUrl = service.external_id
    ? getServiceUrl(service.service, entityType, service.external_id)
    : null;
  const currentReleases: LibraryV2MatchRelease[] = artistReleases.slice(0, 6).map((album) => ({
    id: String(album.id),
    title: album.title,
    image: album.image_url,
    release_date: album.release_date,
    album_type: album.album_type,
    total_tracks: album.track_count,
  }));
  return (
    <ModalShell
      title={t('library.page.manualMatch.title', {
        defaultValue: 'Match {{entity}} on {{service}}',
        entity: entityLabel,
        service: service.label,
      })}
      match
      onClose={onClose}
    >
      {service.status === 'matched' && service.external_id ? (
        <section className={styles.currentMatchCard}>
          <Artwork
            src={entityImage || ''}
            alt={entityName}
            className={`${styles.currentMatchImage} ${entityType === 'artist' ? styles.matchArtistImage : ''}`}
          />
          <div className={styles.currentMatchBody}>
            <div className={styles.currentMatchEyebrow}>
              {t('library.page.manualMatch.currentIdentity', {
                defaultValue: 'Current {{service}} identity',
                service: service.label,
              })}
              {matchOriginLabel(service.match_origin) ? (
                <span className={styles.matchProvenancePill} data-origin={service.match_origin}>
                  {matchOriginLabel(service.match_origin)}
                </span>
              ) : null}
            </div>
            <strong className={styles.currentMatchName}>{entityName}</strong>
            <button
              type="button"
              className={styles.matchIdButton}
              title={t('library.page.manualMatch.copyProviderId', {
                defaultValue: 'Copy provider ID',
              })}
              onClick={() => void navigator.clipboard?.writeText(service.external_id || '')}
            >
              {service.external_id}
              <span>{t('library.page.manualMatch.copy', { defaultValue: 'Copy' })}</span>
            </button>
            {currentUrl ? (
              <a
                className={styles.currentMatchLink}
                href={currentUrl}
                target="_blank"
                rel="noreferrer noopener"
                aria-label={t('library.page.manualMatch.openAria', {
                  defaultValue: 'Open this {{entity}} on {{service}}',
                  entity: entityLabel,
                  service: service.label,
                })}
              >
                {t('library.page.manualMatch.openOn', {
                  defaultValue: 'Open on {{service}}',
                  service: service.label,
                })}
              </a>
            ) : null}
            {entityType === 'artist' && currentReleases.length ? (
              <div className={styles.currentMatchReleases}>
                <span>
                  {t('library.page.manualMatch.releaseContext', {
                    defaultValue: 'Library release context',
                  })}
                </span>
                <MatchReleaseStrip albums={currentReleases} />
              </div>
            ) : null}
          </div>
          <button
            type="button"
            className={styles.btnDangerGhost}
            data-requires-write=""
            disabled={clear.isPending || !canWrite}
            onClick={() => {
              if (
                window.confirm(
                  t('library.page.manualMatch.clearConfirm', {
                    defaultValue: 'Clear the current {{service}} match?',
                    service: service.label,
                  }),
                )
              )
                clear.mutate();
            }}
          >
            {clear.isPending
              ? t('library.page.manualMatch.clearing', { defaultValue: 'Clearing…' })
              : t('library.page.manualMatch.clearMatch', { defaultValue: 'Clear match' })}
          </button>
        </section>
      ) : (
        <div className={styles.matchNoCurrent}>
          {t('library.page.manualMatch.noCurrent', {
            defaultValue: 'Not matched on {{service}} yet.',
            service: service.label,
          })}
        </div>
      )}
      <div className={styles.matchSearchRow}>
        <input
          className={styles.searchInput}
          value={query}
          disabled={apply.isPending}
          placeholder={t('library.page.manualMatch.searchPlaceholder', {
            defaultValue: 'Search {{service}}…',
            service: service.label,
          })}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && canWrite) search.mutate();
          }}
        />
        <button
          type="button"
          className={styles.btnPrimary}
          data-requires-write=""
          disabled={search.isPending || !query.trim() || !canWrite}
          onClick={() => {
            if (canWrite) search.mutate();
          }}
        >
          {search.isPending
            ? t('library.page.manualMatch.searching', { defaultValue: 'Searching…' })
            : t('common.action.search', { defaultValue: 'Search' })}
        </button>
      </div>
      {search.isError ? (
        <div className={styles.searchError}>
          {search.error instanceof SearchProblem ? (
            <SearchProblemText problem={search.error} />
          ) : (
            mutationErrorMessage(
              search.error,
              t('library.page.manualMatch.searchFailed', {
                defaultValue: 'Provider search failed',
              }),
            )
          )}
        </div>
      ) : null}
      {apply.isError ? (
        <div className={styles.searchError}>
          {mutationErrorMessage(
            apply.error,
            t('library.page.manualMatch.matchFailed', { defaultValue: 'Manual match failed' }),
          )}
        </div>
      ) : null}
      {clear.isError ? (
        <div className={styles.searchError}>
          {mutationErrorMessage(
            clear.error,
            t('library.page.manualMatch.clearFailed', { defaultValue: 'Clear match failed' }),
          )}
        </div>
      ) : null}
      <div className={styles.matchResults}>
        {search.isSuccess && results.length === 0 ? (
          <div className={styles.inlineLoading}>
            {t('library.page.manualMatch.noResults', {
              defaultValue: 'No results — try a different search.',
            })}
          </div>
        ) : null}
        {results.map((r, index) => {
          const resultProvider = r.provider || service.service;
          const isCurrent =
            resultProvider === service.service &&
            String(r.id) === String(service.external_id || '');
          return (
            <div
              key={`${resultProvider}:${r.id}`}
              className={`${styles.matchResultRow} ${isCurrent ? styles.matchResultCurrent : ''}`}
            >
              <Artwork
                src={r.image || ''}
                alt={r.name || t('library.page.manualMatch.unknown', { defaultValue: 'Unknown' })}
                className={`${styles.matchResultImage} ${entityType === 'artist' ? styles.matchArtistImage : ''}`}
              />
              <div className={styles.matchResultInfo}>
                <span className={styles.matchResultHeading}>
                  <span className={styles.matchResultName}>
                    {r.name || t('library.page.manualMatch.unknown', { defaultValue: 'Unknown' })}
                  </span>
                  <span className={styles.matchProviderPill}>{resultProvider}</span>
                  {isCurrent ? (
                    <span className={styles.matchCurrentPill}>
                      {t('library.page.manualMatch.current', { defaultValue: 'Current' })}
                    </span>
                  ) : null}
                </span>
                {r.extra ? <span className={styles.matchResultExtra}>{r.extra}</span> : null}
                {formatMatchStat(r) ? (
                  <span className={styles.matchResultExtra}>{formatMatchStat(r)}</span>
                ) : null}
                <button
                  type="button"
                  className={styles.matchResultId}
                  title={t('library.page.manualMatch.copyProviderId', {
                    defaultValue: 'Copy provider ID',
                  })}
                  onClick={() => void navigator.clipboard?.writeText(r.id)}
                >
                  {t('library.page.manualMatch.id', {
                    defaultValue: 'ID: {{id}}',
                    id: r.id,
                  })}
                </button>
                {entityType === 'artist' ? (
                  <MatchArtistReleaseContext
                    result={r}
                    service={service.service}
                    autoLoad={index < 3}
                  />
                ) : null}
              </div>
              <button
                type="button"
                className={styles.btnPrimary}
                data-requires-write=""
                disabled={apply.isPending || isCurrent || !canWrite}
                onClick={() => apply.mutate(r)}
              >
                {isCurrent
                  ? t('library.page.manualMatch.current', { defaultValue: 'Current' })
                  : apply.isPending
                    ? t('library.page.manualMatch.matching', { defaultValue: 'Matching…' })
                    : t('library.page.manualMatch.useThisMatch', {
                        defaultValue: 'Use this match',
                      })}
              </button>
            </div>
          );
        })}
      </div>
    </ModalShell>
  );
}

/** Providers each entity type supports for Enrich (docs §44) — mirrors
 *  ``core.library2.match_status.SERVICES``' per-entity-type column map
 *  (Genius has no album column, Discogs has no track column, Bandcamp has
 *  no artist column), which the backend re-validates regardless. */
const ENRICH_UNSUPPORTED = { artists: 'bandcamp', albums: 'genius', tracks: 'discogs' };

function enrichServices(entity: 'artists' | 'albums' | 'tracks') {
  return PROVIDERS.filter((p) => p.key !== ENRICH_UNSUPPORTED[entity]);
}

/** Legacy Enrich-dropdown parity (docs §44): pick one provider, re-query it
 *  for this single entity. Delegates to the same worker the legacy Enhanced
 *  View uses; the lib2 row is resynced server-side so the refreshed fields
 *  (genres/bio/label/etc.) show up without a full re-import. */
function EnrichDropdown({
  entity,
  entityId,
  entityName,
  insideRefs,
  onClose,
  align = 'left',
  submenu = false,
}: {
  entity: 'artists' | 'albums' | 'tracks';
  entityId: number;
  entityName: string;
  /** presses in these count as inside: the menu that holds this list. the
   *  album menu is portaled to the body, so its "..." button alone was not
   *  enough (review 5 W3-TL-1) */
  insideRefs: React.RefObject<HTMLElement | null>[];
  onClose: () => void;
  align?: 'left' | 'right';
  submenu?: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const mutation = useMutation({
    mutationFn: async (service: string) => {
      if (!canWrite)
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      if (service === 'all') {
        const services = enrichServices(entity);
        window.showToast?.(
          t('library.page.enrichDropdown.enrichingAll', {
            defaultValue: 'Enriching {{name}} from all services...',
            name: entityName,
          }),
          'info',
        );
        let resynced = false;
        // a failure per service was only logged, so a run where every one
        // refused still read as a green "nothing new" (review 5 W3-TL-2)
        const failed: { label: string; message: string }[] = [];
        for (const s of services) {
          try {
            const res = await enrichLibraryV2Entity(entity, entityId, s.key);
            if (res.resynced) resynced = true;
          } catch (e) {
            console.error(`Bulk enrich failed for ${s.key}:`, e);
            failed.push({
              label: s.label,
              message: mutationErrorMessage(
                e,
                t('library.page.enrichDropdown.failed', { defaultValue: 'failed' }),
              ),
            });
          }
        }
        if (failed.length && failed.length === services.length) {
          const reasons = [...new Set(failed.map((f) => f.message))].join('; ');
          throw new Error(
            t('library.page.enrichDropdown.allFailed', {
              defaultValue: 'Enrichment failed on every service: {{reasons}}',
              reasons,
            }),
          );
        }
        return { resynced, failed: failed.map((f) => f.label) };
      }
      window.showToast?.(
        t('library.page.enrichDropdown.enrichingOne', {
          defaultValue: 'Enriching {{name}} from {{service}}...',
          name: entityName,
          service,
        }),
        'info',
      );
      return enrichLibraryV2Entity(entity, entityId, service);
    },
    onSuccess: (data) => {
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      const failed = 'failed' in data ? data.failed : [];
      if (failed.length) {
        const done = data.resynced
          ? t('library.page.enrichDropdown.enrichedRefreshed', {
              defaultValue: 'Enriched and refreshed',
            })
          : t('library.page.enrichDropdown.enrichedNothingNew', {
              defaultValue: 'Enriched (nothing new found)',
            });
        window.showToast?.(
          t('library.page.enrichDropdown.partialFailed', {
            defaultValue: '{{done}}, but {{failed}} failed.',
            done,
            failed: failed.join(', '),
          }),
          'warning',
        );
      } else if (data?.resynced) {
        window.showToast?.(
          t('library.page.enrichDropdown.enrichedRefreshedToast', {
            defaultValue: 'Enriched and refreshed.',
          }),
          'success',
        );
      } else {
        window.showToast?.(
          t('library.page.enrichDropdown.enrichedNothingNewToast', {
            defaultValue: 'Enriched (nothing new found).',
          }),
          'success',
        );
      }
    },
    onError: (error) => {
      window.showToast?.(
        mutationErrorMessage(
          error,
          t('library.page.enrichDropdown.enrichFailed', { defaultValue: 'Enrichment failed' }),
        ),
        'error',
      );
    },
  });

  const rootRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    function handleClickOutside(event: MouseEvent) {
      // its own items are inside too: closing on their mousedown unmounted the
      // list before the click landed, so no enrich ever ran (review 5 W3-TL-1)
      const target = event.target as Node;
      if (rootRef.current?.contains(target)) return;
      if (insideRefs.some((ref) => ref.current?.contains(target))) return;
      onClose();
    }
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, [onClose, insideRefs]);

  return (
    <div
      ref={rootRef}
      className={`${styles.enrichDropdownMenu} ${align === 'right' ? styles.alignRight : styles.alignLeft} ${
        submenu ? styles.enrichDropdownSubmenu : ''
      }`}
    >
      <button
        type="button"
        className={styles.enrichDropdownItem}
        data-requires-write=""
        disabled={mutation.isPending || !canWrite}
        onClick={(e) => {
          e.stopPropagation();
          mutation.mutate('all');
          onClose();
        }}
      >
        <SvgIcon name="refresh" />
        <span className={styles.enrichDropdownLabel}>
          {t('library.page.enrichDropdown.enrichWithAll', { defaultValue: 'Enrich with all' })}
        </span>
      </button>
      <div className={styles.enrichDivider} />
      {enrichServices(entity).map((s) => (
        <button
          key={s.key}
          type="button"
          className={styles.enrichDropdownItem}
          data-requires-write=""
          disabled={mutation.isPending || !canWrite}
          onClick={(e) => {
            e.stopPropagation();
            mutation.mutate(s.key);
            onClose();
          }}
        >
          <span
            className={styles.enrichDropdownDot}
            style={s.color ? { background: s.color } : undefined}
          />
          <span className={styles.enrichDropdownLabel}>{s.label}</span>
        </button>
      ))}
    </div>
  );
}

/** Fetches an artist's provider match chips and carries the rich local context
 * into the current-match card. */
function ArtistMatchChips({
  artist,
  watchlistRowId,
  abbreviated,
}: {
  artist: LibraryV2ArtistDetail;
  watchlistRowId?: number;
  /** ldp-05: the rich hero puts these in the legacy badge row under the
   *  name, where short service codes read like the logo row they replace. */
  abbreviated?: boolean;
}) {
  const query = useQuery(libraryV2ArtistMatchStatusQueryOptions(artist.id));
  if (!query.data?.services.length) return null;
  return (
    <MatchChips
      entityType="artist"
      entityName={artist.name}
      entityImage={artist.image_url}
      artistReleases={[...artist.albums, ...(artist.eps ?? []), ...artist.singles]}
      services={query.data.services}
      watchlistRowId={watchlistRowId}
      abbreviated={abbreviated}
    />
  );
}

/** §40: alias-group chips on the artist header + a "Link alias" action.
 *  ``artistId`` is always the CANONICAL id here (get_artist redirects an
 *  alias id's detail response to its canonical — see docs §24.4), so the
 *  rendered chips are exactly its linked aliases. Deliberately minimal (no
 *  suggestion/recovery UX) — that is §41's separate, larger scope. */
export function ArtistAliases({
  artistId,
  artistName,
  onPreviewRetag,
  onPreviewRename,
}: {
  artistId: number;
  artistName: string;
  onPreviewRetag?: () => void;
  onPreviewRename?: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const [linking, setLinking] = useState<LibraryV2ArtistAliasMember | boolean>(false);
  const query = useQuery(libraryV2ArtistAliasesQueryOptions(artistId));
  const unlink = useMutation({
    mutationFn: (aliasId: number) => {
      if (!canWrite)
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      return unlinkLibraryV2ArtistAlias(aliasId);
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    },
  });
  const aliases = (query.data?.aliases ?? []).filter((m) => m.id !== artistId);
  return (
    <div className={styles.aliasChips}>
      {aliases.map((m) => (
        <span
          key={m.id}
          className={styles.aliasChip}
          title={
            m.music_moved
              ? t('library.page.artistAliases.musicFiledAs', {
                  defaultValue: 'Music under {{alias}} is filed as {{artist}}',
                  alias: m.name,
                  artist: artistName,
                })
              : undefined
          }
        >
          {m.name}
          {canWrite && !m.music_moved ? (
            <button
              type="button"
              className={styles.aliasChipRemove}
              title={t('library.page.artistAliases.moveMusicTitle', {
                defaultValue: 'Move the music of {{alias}} to {{artist}}',
                alias: m.name,
                artist: artistName,
              })}
              onClick={() => setLinking(m)}
            >
              {t('library.page.artistAliases.moveMusic', { defaultValue: 'Move music' })}
            </button>
          ) : null}
          {canWrite ? (
            <button
              type="button"
              className={styles.aliasChipRemove}
              title={
                m.music_moved
                  ? t('library.page.artistAliases.unlinkWithAlbums', {
                      defaultValue:
                        'Unlink {{alias}} (it becomes a standalone artist again, with its albums)',
                      alias: m.name,
                    })
                  : t('library.page.artistAliases.unlink', {
                      defaultValue: 'Unlink {{alias}} (it becomes a standalone artist again)',
                      alias: m.name,
                    })
              }
              disabled={unlink.isPending}
              onClick={() => unlink.mutate(m.id)}
            >
              ✕
            </button>
          ) : null}
        </span>
      ))}
      {unlink.isError ? (
        <span className={styles.mutationError} role="alert">
          <span>
            {mutationErrorMessage(
              unlink.error,
              t('library.page.artistAliases.unlinkFailed', { defaultValue: 'Unlink failed' }),
            )}
          </span>
          <button
            type="button"
            className={styles.inlineRetry}
            data-requires-write=""
            disabled={unlink.isPending || unlink.variables == null || !canWrite}
            onClick={() => {
              if (unlink.variables != null) unlink.mutate(unlink.variables);
            }}
          >
            {t('common.action.retry', { defaultValue: 'Retry' })}
          </button>
        </span>
      ) : null}
      {/* #2210: linking is the admin's; a member reads the aliases */}
      {canWrite ? (
        <button
          type="button"
          className={styles.aliasLinkButton}
          title={t('library.page.artistAliases.linkTitle', {
            defaultValue:
              'Link another artist row in your library as an alias of this one (same real artist, different provider identity)',
          })}
          onClick={() => setLinking(true)}
        >
          {t('library.page.artistAliases.linkAlias', { defaultValue: '+ Link alias' })}
        </button>
      ) : null}
      {linking ? (
        <LinkArtistAliasModal
          artistId={artistId}
          artistName={artistName}
          linked={typeof linking === 'object' ? linking : undefined}
          onPreviewRetag={onPreviewRetag}
          onPreviewRename={onPreviewRename}
          onClose={() => setLinking(false)}
        />
      ) : null}
    </div>
  );
}

/** Search the local library for the OTHER artist row to link as an alias —
 *  reuses the existing artist search endpoint (no new search infra).
 *  #2948: the alias keeps its own albums, or its music moves here; what moved
 *  still says the old name in its files, so the window goes on to the Retag
 *  and Organize previews. ``linked``: an alias already there, only to move. */
function LinkArtistAliasModal({
  artistId,
  artistName,
  linked,
  onPreviewRetag,
  onPreviewRename,
  onClose,
}: {
  artistId: number;
  artistName: string;
  linked?: LibraryV2ArtistAliasMember;
  onPreviewRetag?: () => void;
  onPreviewRename?: () => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const [query, setQuery] = useState('');
  const [moveMusic, setMoveMusic] = useState(Boolean(linked));
  const [moved, setMoved] = useState<{ name: string; albums: number } | null>(null);
  const search = useMutation({
    mutationFn: (q: string) =>
      fetchLibraryV2Artists({ q, sort: 'name', page: 1, monitored: 'all' }),
  });
  // The row picked here becomes the alias; this artist stays canonical. The
  // reverse made this artist the alias, so a second link failed with "already
  // has aliases of its own".
  const link = useMutation({
    mutationFn: (alias: { id: number; name: string }) => {
      if (!canWrite)
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      return linkLibraryV2ArtistAlias(alias.id, artistId, moveMusic);
    },
    onSuccess: async (albums, alias) => {
      if (moveMusic) setMoved({ name: alias.name, albums });
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      if (!moveMusic) onClose();
    },
  });
  const results = (search.data?.artists ?? []).filter((a) => a.id !== artistId);
  if (moved) {
    const next = (open?: () => void) => () => {
      onClose();
      open?.();
    };
    return (
      <ModalShell
        title={t('library.page.linkAliasModal.movedTitle', {
          defaultValue: '{{alias}} is now {{artist}}',
          alias: moved.name,
          artist: artistName,
        })}
        onClose={onClose}
      >
        <p>
          {moved.albums > 0
            ? t('library.page.linkAliasModal.albumsMoved', {
                count: moved.albums,
                defaultValue_one: '{{count}} album moved here. ',
                defaultValue_other: '{{count}} albums moved here. ',
              })
            : t('library.page.linkAliasModal.noAlbumsMoved', {
                defaultValue: 'There were no albums to move. ',
              })}
          {t('library.page.linkAliasModal.futureImports', {
            defaultValue:
              'New downloads and imports under {{alias}} are filed as {{artist}} from now on.',
            alias: moved.name,
            artist: artistName,
          })}
        </p>
        {moved.albums > 0 ? (
          <p className={styles.aliasNextStep}>
            {t('library.page.linkAliasModal.filesStillSay', {
              defaultValue:
                'The files still say {{alias}} in their tags and folders. Preview what would change before anything is written.',
              alias: moved.name,
            })}
          </p>
        ) : null}
        <div className={styles.modalActions}>
          {moved.albums > 0 && onPreviewRename ? (
            <button type="button" className={styles.btnGhost} onClick={next(onPreviewRename)}>
              {t('library.page.linkAliasModal.previewFolders', { defaultValue: 'Preview folders' })}
            </button>
          ) : null}
          {moved.albums > 0 && onPreviewRetag ? (
            <button type="button" className={styles.btnGhost} onClick={next(onPreviewRetag)}>
              {t('library.page.linkAliasModal.previewTags', { defaultValue: 'Preview tags' })}
            </button>
          ) : null}
          <button type="button" className={styles.btnPrimary} onClick={onClose}>
            {t('library.page.linkAliasModal.done', { defaultValue: 'Done' })}
          </button>
        </div>
      </ModalShell>
    );
  }
  if (linked) {
    return (
      <ModalShell
        title={t('library.page.linkAliasModal.moveTitle', {
          defaultValue: 'Move the music of {{alias}}?',
          alias: linked.name,
        })}
        onClose={onClose}
      >
        <p>
          {t('library.page.linkAliasModal.moveBody', {
            defaultValue:
              'Its albums become {{artist}}’s, and so does everything that comes in under {{alias}} from now on. No file is changed yet, and unlinking brings the albums back.',
            artist: artistName,
            alias: linked.name,
          })}
        </p>
        {link.isError ? (
          <div className={styles.searchError}>
            {mutationErrorMessage(
              link.error,
              t('library.page.linkAliasModal.moveFailed', { defaultValue: 'Move failed' }),
            )}
          </div>
        ) : null}
        <div className={styles.modalActions}>
          <button type="button" className={styles.btnGhost} onClick={onClose}>
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            className={styles.btnPrimary}
            data-requires-write=""
            disabled={link.isPending || !canWrite}
            onClick={() => link.mutate(linked)}
          >
            {link.isPending
              ? t('library.page.linkAliasModal.moving', { defaultValue: 'Moving…' })
              : t('library.page.artistAliases.moveMusic', { defaultValue: 'Move music' })}
          </button>
        </div>
      </ModalShell>
    );
  }
  return (
    <ModalShell
      title={t('library.page.linkAliasModal.linkTitle', {
        defaultValue: 'Link an alias of {{artist}}',
        artist: artistName,
      })}
      onClose={onClose}
    >
      <div
        className={styles.aliasModes}
        role="radiogroup"
        aria-label={t('library.page.linkAliasModal.musicModeAria', {
          defaultValue: 'What happens to its music',
        })}
      >
        <label
          className={`${styles.fileRemovalChoice} ${moveMusic ? '' : styles.fileRemovalChoiceActive}`}
        >
          <input
            type="radio"
            name="alias-music"
            checked={!moveMusic}
            disabled={link.isPending}
            onChange={() => setMoveMusic(false)}
          />
          <span>
            <strong>
              {t('library.page.linkAliasModal.onlyShowTogether', {
                defaultValue: 'Only show them together',
              })}
            </strong>
            <small>
              {t('library.page.linkAliasModal.onlyShowTogetherHint', {
                defaultValue: 'Both names keep their own albums, folders and tags.',
              })}
            </small>
          </span>
        </label>
        <label
          className={`${styles.fileRemovalChoice} ${moveMusic ? styles.fileRemovalChoiceActive : ''}`}
        >
          <input
            type="radio"
            name="alias-music"
            checked={moveMusic}
            disabled={link.isPending}
            onChange={() => setMoveMusic(true)}
          />
          <span>
            <strong>
              {t('library.page.linkAliasModal.moveHere', { defaultValue: 'Move the music here' })}
            </strong>
            <small>
              {t('library.page.linkAliasModal.moveHereHint', {
                defaultValue:
                  'Its albums become {{artist}}’s, and new music under that name is filed here too. Unlinking brings the albums back.',
                artist: artistName,
              })}
            </small>
          </span>
        </label>
      </div>
      <div className={styles.matchSearchRow}>
        <input
          className={styles.searchInput}
          value={query}
          disabled={link.isPending}
          placeholder={t('library.page.linkAliasModal.searchPlaceholder', {
            defaultValue: 'Search your library for the other artist row…',
          })}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') search.mutate(query);
          }}
        />
        <button
          type="button"
          className={styles.btnPrimary}
          disabled={search.isPending || !query.trim()}
          onClick={() => search.mutate(query)}
        >
          {search.isPending
            ? t('library.page.manualMatch.searching', { defaultValue: 'Searching…' })
            : t('common.action.search', { defaultValue: 'Search' })}
        </button>
      </div>
      {search.isError ? (
        <div className={styles.searchError}>
          {mutationErrorMessage(
            search.error,
            t('library.page.linkAliasModal.searchFailed', { defaultValue: 'Search failed' }),
          )}
        </div>
      ) : null}
      {link.isError ? (
        <div className={styles.searchError}>
          {mutationErrorMessage(
            link.error,
            t('library.page.linkAliasModal.linkFailed', { defaultValue: 'Link failed' }),
          )}
        </div>
      ) : null}
      <div className={styles.matchResults}>
        {search.isSuccess && results.length === 0 ? (
          <div className={styles.inlineLoading}>
            {t('library.page.linkAliasModal.noArtists', {
              defaultValue: 'No matching artists in your library.',
            })}
          </div>
        ) : null}
        {results.map((a) => (
          <div key={a.id} className={styles.matchResultRow}>
            <div className={styles.matchResultInfo}>
              <span className={styles.matchResultName}>{a.name}</span>
              <span className={styles.matchResultId}>
                {t('library.page.manualMatch.id', { defaultValue: 'ID: {{id}}', id: a.id })}
              </span>
            </div>
            <button
              type="button"
              className={styles.btnPrimary}
              data-requires-write=""
              disabled={link.isPending || !canWrite}
              onClick={() => {
                if (canWrite) link.mutate(a);
              }}
            >
              {link.isPending
                ? t('library.page.linkAliasModal.linking', { defaultValue: 'Linking…' })
                : moveMusic
                  ? t('library.page.linkAliasModal.linkAndMove', { defaultValue: 'Link and move' })
                  : t('library.page.linkAliasModal.link', { defaultValue: 'Link' })}
            </button>
          </div>
        ))}
      </div>
    </ModalShell>
  );
}

/** §52.3/§52.4: one Artist Settings surface over the existing Watchlist row,
 * in the same workspace as the library tools (Retag, Organize). Quality and
 * audiobook filing apply at once and exist for every artist; the Watchlist's
 * future-release settings (saved together) and the existing-release actions
 * only for a monitored one. */
export function ArtistSettingsModal({
  artist,
  onClose,
  onPreviewRename,
  onPreviewRetag,
}: {
  artist: LibraryV2ArtistDetail;
  onClose: () => void;
  /** #2165: the naming setting's way to bring existing files in line */
  onPreviewRename?: () => void;
  onPreviewRetag?: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  // the watchlist part is the profile's own row: anyone who has the
  // Watchlist saves it (3.6.1's watchlist config, #2209); the rest of the
  // sheet is the admin's
  const canSaveWatchlist = useLibraryV2CanWatch();
  const settingsQuery = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'artist-settings', artist.id],
    queryFn: () => fetchLibraryV2ArtistSettings(artist.id),
    enabled: artist.monitored,
  });
  const [draft, setDraft] = useState<LibraryV2ArtistSettings | null>(null);
  const [bulkBusy, setBulkBusy] = useState<string | null>(null);
  const [bulkMessage, setBulkMessage] = useState<{
    tone: 'ok' | 'error';
    text: string;
  } | null>(null);

  useEffect(() => {
    if (settingsQuery.data?.settings) setDraft(settingsQuery.data.settings);
  }, [settingsQuery.data?.settings]);

  const save = useMutation({
    mutationFn: (value: LibraryV2ArtistSettings) => {
      if (!canSaveWatchlist)
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      return updateLibraryV2ArtistSettings(artist.id, value);
    },
    onSuccess: async (response) => {
      setDraft(response.settings);
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    },
  });

  async function applyExistingReleaseStrategy(
    scope: 'all' | 'missing',
    monitored: boolean,
    label: string,
  ) {
    if (!canWrite) return;
    setBulkBusy(label);
    setBulkMessage(null);
    try {
      const jobId = await bulkMonitorLibraryV2Releases(artist.id, scope, monitored);
      const error = await awaitBulkJob(queryClient, jobId);
      if (error) throw new Error(error);
      setBulkMessage({
        tone: 'ok',
        text: t('library.page.artistSettings.bulkApplied', {
          defaultValue: '{{label}} applied.',
          label,
        }),
      });
    } catch (caught) {
      setBulkMessage({
        tone: 'error',
        text: mutationErrorMessage(
          caught,
          t('library.page.artistSettings.updateWishlistFailed', {
            defaultValue: 'Could not update your Wishlist',
          }),
        ),
      });
    } finally {
      setBulkBusy(null);
    }
  }

  function setBoolean(field: keyof LibraryV2ArtistSettings, checked: boolean) {
    setDraft((current) => (current ? { ...current, [field]: checked } : current));
  }

  const sourceOptions = settingsQuery.data?.metadata_sources ?? [];
  const watchlist = artist.monitored ? draft : null;
  // #2175: the artist's own MusicBrainz statuses, null = the library's
  const libraryStatuses = normalizeStatuses(watchlist?.library_release_statuses);
  const ownStatuses = normalizeOverride(watchlist?.release_statuses);
  function setOwnStatuses(statuses: LibraryV2ArtistSettings['release_statuses']) {
    setDraft((current) => (current ? { ...current, release_statuses: statuses } : current));
  }

  return (
    <LibraryToolDialog
      title={t('library.page.artistSettings.title', { defaultValue: 'Artist Settings' })}
      description={
        artist.monitored
          ? t('library.page.artistSettings.descOnWatchlist', {
              defaultValue: '{{name}} · on your Watchlist',
              name: artist.name,
            })
          : t('library.page.artistSettings.descNotOnWatchlist', {
              defaultValue: '{{name}} · not on your Watchlist',
              name: artist.name,
            })
      }
      onClose={onClose}
      footer={
        <div className={styles.modalActions}>
          <span className={styles.modalActionsText}>
            {save.isError ? (
              <span className={styles.mutationError} role="alert">
                {mutationErrorMessage(
                  save.error,
                  t('library.page.artistSettings.saveFailed', {
                    defaultValue: 'Artist settings could not be saved',
                  }),
                )}
              </span>
            ) : save.isSuccess ? (
              <span className={styles.mutationSuccess} role="status">
                {t('library.page.artistSettings.saved', {
                  defaultValue: 'Watchlist Artist Settings saved.',
                })}
              </span>
            ) : (
              <span className={styles.muted}>
                {watchlist
                  ? t('library.page.artistSettings.applyNoteFuture', {
                      defaultValue:
                        'Quality and audiobook filing apply at once; future-release settings when saved.',
                    })
                  : t('library.page.artistSettings.applyNotePlain', {
                      defaultValue: 'Quality and audiobook filing apply at once.',
                    })}
              </span>
            )}
          </span>
          <button type="button" className={styles.btnGhost} onClick={onClose}>
            {t('common.action.close', { defaultValue: 'Close' })}
          </button>
          {watchlist && canSaveWatchlist ? (
            <button
              type="button"
              className={styles.btnPrimary}
              disabled={save.isPending}
              onClick={() => {
                if (canSaveWatchlist) save.mutate(watchlist);
              }}
            >
              {save.isPending
                ? t('library.page.artistSettings.saving', { defaultValue: 'Saving…' })
                : t('library.page.artistSettings.saveFuture', {
                    defaultValue: 'Save future-release settings',
                  })}
            </button>
          ) : null}
        </div>
      }
    >
      <div className={ls.sheetTool}>
        <ArtistSettingsHero
          artist={artist}
          stats={settingsQuery.data?.artist_stats}
          watchlist={watchlist}
        />
        <div className={ls.split}>
          <div className={ls.stack}>
            <SettingsGroup
              title={t('library.page.artistSettings.qualityProfile', {
                defaultValue: 'Quality profile',
              })}
              hint={t('library.page.artistSettings.qualityProfileHint', {
                defaultValue:
                  'What this artist’s downloads and upgrades must meet. It does not add anything to the Wishlist.',
              })}
            >
              <fieldset className={ls.plain} disabled={!canWrite}>
                <QualityProfilePicker
                  entity="artists"
                  id={artist.id}
                  currentProfileId={artist.quality_profile?.id ?? 1}
                  currentProfileSource={artist.quality_profile_source}
                  currentProfileExplicit={artist.quality_profile_explicit}
                  readOnly={!canWrite}
                />
              </fieldset>
            </SettingsGroup>

            {/* #2209: the future-release part is the Watchlist's */}
            {!canSaveWatchlist ? null : !artist.monitored ? (
              <SettingsGroup
                title={t('library.page.artistSettings.futureReleases', {
                  defaultValue: 'Future releases',
                })}
              >
                <div className={ls.empty}>
                  {canWrite
                    ? t('library.page.artistSettings.futureEmptyThe', {
                        defaultValue:
                          'Add the artist to the Watchlist: then new releases are discovered here, with release types, lookback and auto-download set in this dialog.',
                      })
                    : t('library.page.artistSettings.futureEmptyYour', {
                        defaultValue:
                          'Add the artist to your Watchlist: then new releases are discovered here, with release types, lookback and auto-download set in this dialog.',
                      })}
                </div>
              </SettingsGroup>
            ) : settingsQuery.isError ? (
              <div className={styles.mutationError} role="alert">
                {mutationErrorMessage(
                  settingsQuery.error,
                  t('library.page.artistSettings.loadFailed', {
                    defaultValue: 'Artist settings could not be loaded',
                  }),
                )}
              </div>
            ) : !watchlist ? (
              <div className={styles.inlineLoading}>
                {t('library.page.artistSettings.loading', {
                  defaultValue: 'Loading Watchlist Artist Settings…',
                })}
              </div>
            ) : (
              <>
                <SettingsGroup
                  title={t('library.page.artistSettings.futureReleases', {
                    defaultValue: 'Future releases',
                  })}
                  hint={t('library.page.artistSettings.futureHint', {
                    defaultValue:
                      'The Watchlist scanner’s settings: what is discovered, and whether new releases enter the download pipeline.',
                  })}
                >
                  <div className={ls.rows}>
                    <SwitchRow
                      label={t('library.page.artistSettings.autoDownload', {
                        defaultValue: 'Auto-download new releases',
                      })}
                      sub={t('library.page.artistSettings.autoDownloadHint', {
                        defaultValue:
                          'Off means follow/discover only; releases are not added to Wanted.',
                      })}
                      checked={watchlist.auto_download}
                      onChange={(checked) => setBoolean('auto_download', checked)}
                    />
                  </div>
                  <fieldset className={ls.group}>
                    <legend className={ls.groupHint}>
                      {t('library.page.artistSettings.releaseTypes', {
                        defaultValue: 'Release types',
                      })}
                    </legend>
                    <div className={ls.chips}>
                      {(
                        [
                          [
                            'include_albums',
                            t('library.page.artistSettings.typeAlbums', {
                              defaultValue: 'Albums',
                            }),
                          ],
                          [
                            'include_eps',
                            t('library.page.artistSettings.typeEps', { defaultValue: 'EPs' }),
                          ],
                          [
                            'include_singles',
                            t('library.page.artistSettings.typeSingles', {
                              defaultValue: 'Singles',
                            }),
                          ],
                          [
                            'include_live',
                            t('library.page.artistSettings.typeLiveAlbums', {
                              defaultValue: 'Live albums',
                            }),
                          ],
                          [
                            'include_live_tracks',
                            t('library.page.artistSettings.typeLiveTracks', {
                              defaultValue: 'Live tracks',
                            }),
                          ],
                          [
                            'include_remixes',
                            t('library.page.artistSettings.typeRemixes', {
                              defaultValue: 'Remixes',
                            }),
                          ],
                          [
                            'include_acoustic',
                            t('library.page.artistSettings.typeAcoustic', {
                              defaultValue: 'Acoustic',
                            }),
                          ],
                          [
                            'include_compilations',
                            t('library.page.artistSettings.typeCompilations', {
                              defaultValue: 'Compilations',
                            }),
                          ],
                          [
                            'include_instrumentals',
                            t('library.page.artistSettings.typeInstrumentals', {
                              defaultValue: 'Instrumentals',
                            }),
                          ],
                          [
                            'include_other_artists',
                            t('library.page.artistSettings.typeOtherArtists', {
                              defaultValue: 'Other artists',
                            }),
                          ],
                        ] as const
                      ).map(([field, label]) => (
                        <ChipCheck
                          key={field}
                          label={label}
                          checked={watchlist[field]}
                          onChange={(checked) => setBoolean(field, checked)}
                        />
                      ))}
                    </div>
                  </fieldset>
                  <fieldset className={ls.group}>
                    <legend className={ls.groupHint}>
                      {t('library.page.artistSettings.releaseStatus', {
                        defaultValue: 'Release status',
                      })}
                    </legend>
                    <div className={ls.rows}>
                      <SwitchRow
                        label={t('library.page.artistSettings.useLibraryStatuses', {
                          defaultValue: "Use the library's statuses",
                        })}
                        sub={t('library.page.artistSettings.useLibraryStatusesHint', {
                          defaultValue:
                            'Grabbing {{statuses}}. Statuses come from MusicBrainz; a release without one always gets through.',
                          statuses: describeStatuses(ownStatuses ?? libraryStatuses),
                        })}
                        checked={ownStatuses === null}
                        onChange={(checked) =>
                          setOwnStatuses(checked ? null : [...libraryStatuses])
                        }
                      />
                    </div>
                    <div
                      className={ls.chips}
                      role="group"
                      aria-label={t('library.page.artistSettings.releaseStatusesAria', {
                        defaultValue: 'Release statuses',
                      })}
                    >
                      {RELEASE_STATUSES.map((status) => {
                        const shown = ownStatuses ?? libraryStatuses;
                        const on = shown.includes(status);
                        return (
                          <ChipCheck
                            key={status}
                            label={RELEASE_STATUS_COPY[status].label}
                            title={RELEASE_STATUS_COPY[status].hint}
                            checked={on}
                            disabled={ownStatuses === null || (on && shown.length === 1)}
                            onChange={(checked) =>
                              setOwnStatuses(toggleStatus(shown, status, checked))
                            }
                          />
                        );
                      })}
                    </div>
                  </fieldset>
                  <div className={ls.fields}>
                    <label className={ls.field}>
                      <span>
                        {t('library.page.artistSettings.discoveryLookback', {
                          defaultValue: 'Discovery lookback',
                        })}
                      </span>
                      <select
                        className={styles.select}
                        value={
                          watchlist.lookback_days == null ? '' : String(watchlist.lookback_days)
                        }
                        onChange={(event) =>
                          setDraft((current) =>
                            current
                              ? {
                                  ...current,
                                  lookback_days:
                                    event.target.value === '' ? null : Number(event.target.value),
                                }
                              : current,
                          )
                        }
                      >
                        <option value="">
                          {t('library.page.artistSettings.lookbackGlobal', {
                            defaultValue: 'Use global setting',
                          })}
                        </option>
                        <option value="0">
                          {t('library.page.artistSettings.lookbackNow', {
                            defaultValue: 'From now on',
                          })}
                        </option>
                        <option value="7">
                          {t('library.page.artistSettings.lookback7', {
                            defaultValue: 'Last 7 days',
                          })}
                        </option>
                        <option value="30">
                          {t('library.page.artistSettings.lookback30', {
                            defaultValue: 'Last 30 days',
                          })}
                        </option>
                        <option value="90">
                          {t('library.page.artistSettings.lookback90', {
                            defaultValue: 'Last 90 days',
                          })}
                        </option>
                        <option value="365">
                          {t('library.page.artistSettings.lookbackYear', {
                            defaultValue: 'Last year',
                          })}
                        </option>
                      </select>
                    </label>
                    <label className={ls.field}>
                      <span>
                        {t('library.page.artistSettings.preferredProvider', {
                          defaultValue: 'Preferred metadata provider',
                        })}
                      </span>
                      <select
                        className={styles.select}
                        value={watchlist.preferred_metadata_source ?? ''}
                        onChange={(event) =>
                          setDraft((current) =>
                            current
                              ? {
                                  ...current,
                                  preferred_metadata_source: event.target.value || null,
                                }
                              : current,
                          )
                        }
                      >
                        <option value="">
                          {t('library.page.artistSettings.appDefault', {
                            defaultValue: 'App default',
                          })}
                          {settingsQuery.data?.global_metadata_source
                            ? ` (${settingsQuery.data.global_metadata_source})`
                            : ''}
                        </option>
                        {sourceOptions.map((source) => (
                          <option key={source} value={source}>
                            {source.charAt(0).toUpperCase() + source.slice(1)}
                          </option>
                        ))}
                      </select>
                    </label>
                    {/* the discography rule is the artist row's, which every
                        library shares: the admin's (#2210) */}
                    {canWrite ? (
                      <label className={ls.field}>
                        <span>
                          {t('library.page.artistSettings.discographyRule', {
                            defaultValue: 'Discography rule',
                          })}
                        </span>
                        <select
                          className={styles.select}
                          value={watchlist.monitor_new_items}
                          onChange={(event) =>
                            setDraft((current) =>
                              current
                                ? {
                                    ...current,
                                    monitor_new_items: event.target.value as 'all' | 'new' | 'none',
                                  }
                                : current,
                            )
                          }
                        >
                          <option value="all">
                            {t('library.page.artistSettings.ruleAll', {
                              defaultValue: 'Add newly found releases to Wishlist',
                            })}
                          </option>
                          <option value="new">
                            {t('library.page.artistSettings.ruleNew', {
                              defaultValue: 'Only releases newer than the last sync',
                            })}
                          </option>
                          <option value="none">
                            {t('library.page.artistSettings.ruleNone', {
                              defaultValue: "Don't add newly found releases to Wishlist",
                            })}
                          </option>
                        </select>
                      </label>
                    ) : null}
                  </div>
                </SettingsGroup>

                {canWrite ? (
                  <SettingsGroup
                    title={t('library.page.artistSettings.existingReleases', {
                      defaultValue: 'Existing releases and tracks',
                    })}
                    hint={t('library.page.artistSettings.existingReleasesHint', {
                      defaultValue:
                        'Change Wanted for what the Library already shows. Applies at once; the Watchlist and the quality profile stay as they are.',
                    })}
                  >
                    <div className={ls.chips}>
                      {(
                        [
                          [
                            'all',
                            true,
                            t('library.page.artistSettings.existingAddAllTitle', {
                              defaultValue: 'Add all existing releases to Wishlist',
                            }),
                            t('library.page.artistSettings.wishlistAll', {
                              defaultValue: 'Wishlist all',
                            }),
                            '',
                          ],
                          [
                            'missing',
                            true,
                            t('library.page.artistSettings.existingAddMissingTitle', {
                              defaultValue: 'Add missing releases to Wishlist',
                            }),
                            t('library.page.artistSettings.wishlistMissing', {
                              defaultValue: 'Wishlist missing only',
                            }),
                            '',
                          ],
                          [
                            'all',
                            false,
                            t('library.page.artistSettings.existingRemoveAllTitle', {
                              defaultValue: 'Remove existing releases from Wishlist',
                            }),
                            t('library.page.artistSettings.removeAllWishlist', {
                              defaultValue: 'Remove all from Wishlist',
                            }),
                            ls.capsuleDanger,
                          ],
                        ] as const
                      ).map(([scope, monitored, label, text, tone]) => (
                        <button
                          key={label}
                          type="button"
                          className={`${ls.capsule} ${tone}`}
                          title={label}
                          data-requires-write=""
                          disabled={bulkBusy !== null || !canWrite}
                          onClick={() => void applyExistingReleaseStrategy(scope, monitored, label)}
                        >
                          {bulkBusy === label
                            ? t('library.page.artistSettings.applying', {
                                defaultValue: 'Applying…',
                              })
                            : text}
                        </button>
                      ))}
                    </div>
                    {bulkMessage ? (
                      <div
                        className={
                          bulkMessage.tone === 'ok' ? styles.mutationSuccess : styles.mutationError
                        }
                        role={bulkMessage.tone === 'ok' ? 'status' : 'alert'}
                      >
                        {bulkMessage.text}
                      </div>
                    ) : null}
                  </SettingsGroup>
                ) : null}
              </>
            )}
          </div>

          <aside className={ls.stack}>
            <ArtistNamingSetting
              artistId={artist.id}
              canWrite={canWrite}
              onPreviewRename={onPreviewRename}
              onPreviewRetag={onPreviewRetag}
            />
            <ArtistSettingsIdentity artist={artist} watchlist={watchlist} />
            {canWrite ? (
              <div className={styles.metadataEditGrid}>
                <HolidayFlag entity="artist" id={artist.id} />
              </div>
            ) : null}
            <TasteSetting name={artist.name} />
            <AudiobookRouteSetting name={artist.name} />
          </aside>
        </div>
      </div>
    </LibraryToolDialog>
  );
}

/** Whose settings these are, leading the sheet: the artist's photo and name,
 *  what the Watchlist knows of it, and every id it goes by. */
function ArtistSettingsHero({
  artist,
  stats,
  watchlist,
}: {
  artist: LibraryV2ArtistDetail;
  stats?: LibraryV2ArtistSettingsResponse['artist_stats'];
  watchlist: LibraryV2ArtistSettings | null;
}) {
  const { t } = useTranslation();
  const name = stats?.name || watchlist?.watchlist_name || artist.name;
  const genres = stats?.genres?.length ? stats.genres : artist.genres;
  const matchStat = stats ? formatMatchStat(stats) : null;
  const providerIds = Object.entries(watchlist?.provider_ids ?? artist.provider_ids ?? {}).filter(
    (entry): entry is [string, string] => Boolean(entry[1]),
  );
  return (
    <>
      <div className={ls.hero}>
        <Artwork
          src={artist.image_url || stats?.image_url || watchlist?.watchlist_image_url || ''}
          alt={name}
          className={ls.heroPhoto}
          thumb
        />
        <div className={ls.heroWho}>
          <strong className={ls.heroName}>{name}</strong>
          {genres.length > 0 ? (
            <span className={ls.heroSub} title={genres.join(' · ')}>
              {genres.join(' · ')}
            </span>
          ) : null}
          {matchStat ? <span className={ls.heroSub}>{matchStat}</span> : null}
        </div>
        <span className={`${ls.state} ${artist.monitored ? '' : ls.stateOff}`}>
          {artist.monitored
            ? t('library.page.artistSettingsHero.onWatchlist', {
                defaultValue: 'On your Watchlist',
              })
            : t('library.page.artistSettingsHero.notOnWatchlist', {
                defaultValue: 'Not on your Watchlist',
              })}
        </span>
      </div>
      {providerIds.length > 0 ? (
        <div className={ls.ids}>
          {providerIds.map(([provider, id]) => {
            // A service with no artist page (Amazon) keeps the copy button.
            const url = getServiceUrl(provider, 'artist', id);
            return url ? (
              <a
                key={provider}
                className={ls.idChip}
                href={url}
                target="_blank"
                rel="noreferrer noopener"
                title={t('library.page.artistSettingsHero.openOn', {
                  defaultValue: 'Open on {{provider}}: {{id}}',
                  provider,
                  id,
                })}
              >
                <strong>{provider}</strong>
                <span>{id}</span>
                <small>{t('library.page.artistSettingsHero.open', { defaultValue: 'Open' })}</small>
              </a>
            ) : (
              <button
                type="button"
                key={provider}
                className={ls.idChip}
                title={t('library.page.artistSettingsHero.copyId', {
                  defaultValue: 'Copy {{provider}} ID: {{id}}',
                  provider,
                  id,
                })}
                onClick={() => void navigator.clipboard?.writeText(id)}
              >
                <strong>{provider}</strong>
                <span>{id}</span>
                <small>{t('library.page.manualMatch.copy', { defaultValue: 'Copy' })}</small>
              </button>
            );
          })}
        </div>
      ) : null}
    </>
  );
}

/** Who these settings are for, as Library v2 and, when monitored, the
 *  Watchlist know it: its matches and a few of its releases. */
function ArtistSettingsIdentity({
  artist,
  watchlist,
}: {
  artist: LibraryV2ArtistDetail;
  watchlist: LibraryV2ArtistSettings | null;
}) {
  const { t } = useTranslation();
  // each release once: an album held twice is not two of the four shown
  const releases = releaseLeads([...artist.albums, ...(artist.eps ?? []), ...artist.singles]);
  return (
    <>
      <SettingsGroup
        title={
          watchlist
            ? t('library.page.artistSettingsIdentity.watchlistIdentity', {
                defaultValue: 'Watchlist identity',
              })
            : t('library.page.artistSettingsIdentity.artist', { defaultValue: 'Artist' })
        }
        hint={
          watchlist
            ? t('library.page.artistSettingsIdentity.linked', {
                defaultValue: 'Linked to your Watchlist.',
              })
            : t('library.page.artistSettingsIdentity.notLinked', {
                defaultValue: 'Not on your Watchlist.',
              })
        }
      >
        <ArtistMatchChips
          artist={artist}
          watchlistRowId={watchlist?.watchlist_row_id ?? undefined}
        />
      </SettingsGroup>
      {releases.length ? (
        <SettingsGroup
          title={t('library.page.artistSettingsIdentity.releasesInLibrary', {
            defaultValue: 'Releases in your Library',
          })}
        >
          <div className={ls.context}>
            <MatchReleaseStrip
              albums={releases.slice(0, 4).map((album) => ({
                id: String(album.id),
                title: album.title,
                image: album.image_url,
                release_date: album.release_date,
                album_type: album.album_type,
                total_tracks: album.track_count,
              }))}
            />
          </div>
        </SettingsGroup>
      ) : null}
    </>
  );
}

function historyCategoryLabel(category: LibraryV2HistoryCategory): string {
  switch (category) {
    case 'grabbed':
      return i18nT('library.page.history.categoryGrabbed', { defaultValue: 'Grabbed' });
    case 'imported':
      return i18nT('library.page.history.categoryImported', { defaultValue: 'Imported' });
    case 'failed':
      return i18nT('library.page.history.categoryFailed', { defaultValue: 'Failed' });
    case 'quarantined':
      return i18nT('library.page.history.categoryQuarantined', { defaultValue: 'Quarantined' });
    case 'blocklist':
      return i18nT('library.page.history.categoryBlocklist', { defaultValue: 'Blocklist' });
    case 'moved':
      return i18nT('library.page.history.categoryMoved', { defaultValue: 'Moved' });
    case 'deleted':
      return i18nT('library.page.history.categoryDeleted', { defaultValue: 'Deleted' });
    case 'override':
      return i18nT('library.page.history.categoryOverride', { defaultValue: 'Override' });
    case 'maintenance':
      return i18nT('library.page.history.categoryMaintenance', { defaultValue: 'Maintenance' });
    case 'info':
      return i18nT('library.page.history.categoryInfo', { defaultValue: 'Info' });
  }
  return category;
}

/** Merged pipeline history for one artist or album — grabs, imports,
 *  quarantine, catalog moves and physical deletes, not just raw downloads
 *  (§A6/C3 artist scope; §52.9 album scope reuses the same resolver). */
export function HistoryModal({
  scope,
  entityId,
  onClose,
}: {
  scope: 'artist' | 'album';
  entityId: number;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const maxLimit = 500;
  const [byTrack, setByTrack] = useState(true);
  // a track's row needs its whole story, not the newest 50 events of the artist
  const [pageLimit, setLimit] = useState(50);
  const limit = byTrack ? maxLimit : pageLimit;
  const historyQuery = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'history', scope, entityId, limit],
    queryFn: () =>
      scope === 'album'
        ? fetchLibraryV2AlbumHistory(entityId, limit)
        : fetchLibraryV2ArtistHistory(entityId, limit),
    placeholderData: (previous) => previous,
  });
  const [category, setCategory] = useState<LibraryV2HistoryCategory | 'all'>('all');
  const [filter, setFilter] = useState('');
  const allRows = historyQuery.data ?? [];
  const availableCategories = Array.from(new Set(allRows.map((h) => h.category)));
  const rows = allRows.filter(
    (h) =>
      (category === 'all' || h.category === category) &&
      `${h.title ?? h.event_type} ${h.detail ?? ''} ${h.source ?? ''} ${h.track_title ?? ''} ${h.album_title ?? ''} ${h.status ?? ''}`
        .toLowerCase()
        .includes(filter.trim().toLowerCase()),
  );
  return (
    <LibraryToolDialog
      title={t('library.page.history.title', { defaultValue: 'History' })}
      onClose={onClose}
      description={t('library.page.history.description', {
        defaultValue:
          'One row per track: what it went through. Expand it for every retry and check.',
      })}
      footer={
        <div className={styles.modalActions}>
          <span className={styles.previewQuiet}>
            {t('library.page.history.summary', {
              defaultValue: '{{shown}} of {{total}} loaded events · Newest first · Local time',
              shown: rows.length,
              total: allRows.length,
            })}
            {allRows.length >= maxLimit
              ? ` · ${t('library.page.history.latest', {
                  defaultValue: 'Latest {{limit}} events',
                  limit: maxLimit,
                })}`
              : ''}
            {allRows.some((row) => row.status_basis === 'current_file') ? (
              <span className={styles.historyFootnote}>
                {t('library.page.history.olderChecksNote', {
                  defaultValue:
                    'Older checks show current file status; the original verdict was not recorded.',
                })}
              </span>
            ) : null}
          </span>
          {allRows.length >= limit && limit < maxLimit ? (
            <button
              type="button"
              className={styles.btnGhost}
              disabled={historyQuery.isFetching}
              onClick={() => setLimit((current) => Math.min(maxLimit, current + 50))}
            >
              {historyQuery.isFetching
                ? t('library.page.history.loading', { defaultValue: 'Loading…' })
                : t('library.page.history.loadOlder', { defaultValue: 'Load older events' })}
            </button>
          ) : null}
        </div>
      }
    >
      <div className={styles.previewToolbar}>
        <input
          className={styles.searchInput}
          aria-label={t('library.page.history.searchAria', { defaultValue: 'Search history' })}
          placeholder={t('library.page.history.searchPlaceholder', {
            defaultValue: 'Search track, release, event or result…',
          })}
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <select
          className={styles.select}
          aria-label={t('library.page.history.filterAria', { defaultValue: 'Filter history' })}
          value={category}
          onChange={(e) => setCategory(e.target.value as LibraryV2HistoryCategory | 'all')}
        >
          <option value="all">
            {t('library.page.history.allEvents', { defaultValue: 'All events' })}
          </option>
          {availableCategories.map((c) => (
            <option key={c} value={c}>
              {historyCategoryLabel(c)}
            </option>
          ))}
        </select>
        <label className={styles.checkOption}>
          <input type="checkbox" checked={byTrack} onChange={(e) => setByTrack(e.target.checked)} />
          {t('library.page.history.groupByTrack', { defaultValue: 'Group by track' })}
        </label>
      </div>
      <div className={styles.historyList}>
        {historyQuery.isLoading ? (
          <div className={styles.inlineLoading}>
            {t('library.page.history.loadingHistory', { defaultValue: 'Loading history…' })}
          </div>
        ) : historyQuery.isError ? (
          <div role="alert" className={styles.searchError}>
            {mutationErrorMessage(
              historyQuery.error,
              t('library.page.history.loadFailed', {
                defaultValue: 'History could not be loaded.',
              }),
            )}
            <button
              type="button"
              className={styles.btnGhost}
              onClick={() => void historyQuery.refetch()}
            >
              {t('library.page.queryFailure.tryAgain', { defaultValue: 'Try again' })}
            </button>
          </div>
        ) : rows.length === 0 ? (
          <div className={styles.inlineLoading}>
            {allRows.length
              ? t('library.page.history.noMatch', {
                  defaultValue: 'No events match these filters.',
                })
              : scope === 'album'
                ? t('library.page.history.emptyAlbum', {
                    defaultValue: 'No recorded history for this album yet.',
                  })
                : t('library.page.history.emptyArtist', {
                    defaultValue: 'No recorded history for this artist yet.',
                  })}
          </div>
        ) : byTrack ? (
          <HistoryTree nodes={historyTree(rows)} />
        ) : (
          <HistoryEventList groups={groupHistoryEvents(rows)} />
        )}
      </div>
    </LibraryToolDialog>
  );
}

/** Artist/album delete shortcuts use the same two-mode file-removal dialog
 * as Manage Tracks. Whole-entity removal happens only after the selected
 * file command succeeds, so a partial disk failure never orphans live files. */
function DeleteConfirmModal({
  entity,
  id,
  title,
  onDone,
  onClose,
}: {
  entity: 'artists' | 'albums';
  id: number;
  title: string;
  onDone: () => void;
  onClose: () => void;
}) {
  return (
    <UnifiedFileRemovalDialog
      entity={entity}
      eid={id}
      title={title}
      removeWholeEntity
      onDone={onDone}
      onCancel={onClose}
    />
  );
}
/** Correct effective release metadata without rewriting provider baselines. */
type EditableAlbumMetadata = Pick<
  LibraryV2AlbumSummary | LibraryV2AlbumDetail,
  | 'id'
  | 'title'
  | 'year'
  | 'album_type'
  | 'release_date'
  | 'explicit'
  | 'label'
  | 'style'
  | 'mood'
  | 'user_overrides'
>;

/** Album/EP/single detail, consolidated behind one Edit button (same pattern
 *  as the per-track detail modal, per user request — keep it uniform across
 *  album/EP/single; artist-level Quality Profile / Edit stay separate). */
interface AlbumDetailTarget extends EditableAlbumMetadata {
  quality_profile_id: number;
  quality_profile_source?: LibraryV2QualityProfileSource;
  quality_profile_explicit?: boolean;
  /** Context for the reassign modal — who this album is filed under today,
   *  and its cover for the modal hero. Optional: the menu works without them. */
  artist_name?: string | null;
  image_url?: string | null;
  /** Whether the album owns any files. A discography row owns none, and
   *  reassign has nothing to move — offering it there only ever ends in
   *  "That album has no files on disk to reassign". */
  owns_files?: boolean;
}

type AlbumDetailTab = 'quality' | 'metadata';

function AlbumDetailModal({ album, onClose }: { album: AlbumDetailTarget; onClose: () => void }) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<AlbumDetailTab>('quality');
  // #2316: a profile change keeps the window open (to go on to the metadata),
  // so the profile shown is the album's own, read fresh after each save
  const fresh = useQuery(libraryV2AlbumQueryOptions(album.id, { resolve: true })).data;
  const profileId = fresh?.quality_profile?.id ?? album.quality_profile_id;
  const profileSource = fresh?.quality_profile_source ?? album.quality_profile_source;
  const profileExplicit = fresh?.quality_profile_explicit ?? album.quality_profile_explicit;
  const [savedNote, setSavedNote] = useState(false);
  // #2210: a member reads the album's details; changing them is the admin's
  const canWrite = useLibraryV2CanWrite();
  return (
    <ModalShell
      title={album.title}
      className={`${styles.metadataEditorDialog} ${styles.albumEditorDialog}`}
      detail
      settings
      onClose={onClose}
    >
      <div className={styles.detailTabs}>
        {(['quality', 'metadata'] as const).map((tabId) => (
          <button
            key={tabId}
            type="button"
            className={`${styles.detailTab} ${tab === tabId ? styles.detailTabActive : ''}`}
            aria-pressed={tab === tabId}
            onClick={() => setTab(tabId)}
          >
            {tabId === 'quality'
              ? t('library.page.albumDetail.tabQuality', { defaultValue: 'Quality' })
              : t('library.page.albumDetail.tabMetadata', { defaultValue: 'Metadata' })}
          </button>
        ))}
      </div>
      <div className={styles.tabBody}>
        {tab === 'quality' ? (
          <>
            <QualityProfilePicker
              entity="albums"
              id={album.id}
              currentProfileId={profileId}
              currentProfileSource={profileSource}
              currentProfileExplicit={profileExplicit}
              onSaved={() => setSavedNote(true)}
              readOnly={!canWrite}
            />
            {savedNote ? (
              <p className={styles.muted} role="status">
                {t('library.page.albumDetail.savedNote', {
                  defaultValue: 'Saved. The window stays open so you can check the metadata too.',
                })}
              </p>
            ) : null}
          </>
        ) : null}
        {tab === 'metadata' ? (
          canWrite ? (
            <AlbumMetadataForm album={album} onSaved={onClose} />
          ) : (
            <ReadOnlyFields
              fields={[
                [t('library.page.metadataForm.title', { defaultValue: 'Title' }), album.title],
                [t('library.page.metadataForm.label', { defaultValue: 'Label' }), album.label],
                [t('library.page.metadataForm.year', { defaultValue: 'Year' }), album.year],
                [
                  t('library.page.metadataForm.releaseDate', { defaultValue: 'Release date' }),
                  album.release_date,
                ],
                [
                  t('library.page.metadataForm.releaseType', { defaultValue: 'Release type' }),
                  album.album_type,
                ],
                [
                  t('library.page.metadataForm.explicit', { defaultValue: 'Explicit' }),
                  explicitText(album.explicit),
                ],
                [t('library.page.metadataForm.style', { defaultValue: 'Style' }), album.style],
                [t('library.page.metadataForm.mood', { defaultValue: 'Mood' }), album.mood],
              ]}
            />
          )
        ) : null}
      </div>
    </ModalShell>
  );
}

function explicitText(value: boolean | null | undefined): string | null {
  return value === true
    ? i18nT('library.page.metadataForm.explicit', { defaultValue: 'Explicit' })
    : value === false
      ? i18nT('library.page.metadataForm.clean', { defaultValue: 'Clean' })
      : null;
}

/** #2210: a row's metadata for a profile that may not change it: the values
 *  as text, no inputs, nothing to save. */
function ReadOnlyFields({
  fields,
}: {
  fields: ReadonlyArray<readonly [string, string | number | null | undefined]>;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.sourceInfoBody} data-testid="read-only-metadata">
      {fields.map(([label, value]) => (
        <SourceInfoRow
          key={label}
          label={label}
          value={value === null || value === undefined || value === '' ? '—' : String(value)}
        />
      ))}
      <p className={styles.muted}>
        {t('library.page.readOnlyFields.adminNote', {
          defaultValue: 'Library changes are up to the admin.',
        })}
      </p>
    </div>
  );
}

function pollOverrideWriteJob(jobId: string) {
  window.showToast?.(
    i18nT('library.page.overrideWrite.writing', {
      defaultValue: 'Writing metadata changes to audio files in the background...',
    }),
    'info',
  );
  let attempts = 0;
  const maxAttempts = 60;
  const timer = window.setInterval(() => {
    attempts += 1;
    void getLibraryV2OverrideWriteJob(jobId)
      .then((job) => {
        if (job.status === 'completed') {
          window.clearInterval(timer);
          const count = job.applied_files ?? 0;
          window.showToast?.(
            i18nT('library.page.overrideWrite.updated', {
              count,
              defaultValue_one: 'Updated {{count}} file. Undo anytime from Retag.',
              defaultValue_other: 'Updated {{count}} files. Undo anytime from Retag.',
            }),
            'success',
          );
        } else if (job.status === 'failed') {
          window.clearInterval(timer);
          window.showToast?.(
            job.error ||
              i18nT('library.page.overrideWrite.failed', {
                defaultValue: 'Could not write metadata to audio files.',
              }),
            'error',
          );
        } else if (attempts >= maxAttempts) {
          window.clearInterval(timer);
        }
      })
      .catch(() => {
        if (attempts >= maxAttempts) window.clearInterval(timer);
      });
  }, 1000);
}

function OverrideWriteOptions({
  idPrefix,
  writeToFiles,
  autoLock,
  disabled,
  onWriteToFiles,
  onAutoLock,
}: {
  idPrefix: string;
  writeToFiles: boolean;
  autoLock: boolean;
  disabled: boolean;
  onWriteToFiles: (next: boolean) => void;
  onAutoLock: (next: boolean) => void;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.overrideWriteOptions}>
      <label htmlFor={`${idPrefix}-write-to-files`} className={styles.overrideWriteCheck}>
        <input
          id={`${idPrefix}-write-to-files`}
          type="checkbox"
          checked={writeToFiles}
          disabled={disabled}
          onChange={(e) => {
            const next = e.target.checked;
            onWriteToFiles(next);
            if (!next) onAutoLock(false);
          }}
        />
        <span>
          {t('library.page.overrideWriteOptions.writeToFiles', {
            defaultValue: 'Also write changes to audio files',
          })}
        </span>
      </label>
      {writeToFiles ? (
        <>
          <label htmlFor={`${idPrefix}-auto-lock`} className={styles.overrideWriteCheck}>
            <input
              id={`${idPrefix}-auto-lock`}
              type="checkbox"
              checked={autoLock}
              disabled={disabled}
              onChange={(e) => onAutoLock(e.target.checked)}
            />
            <span>
              {t('library.page.overrideWriteOptions.autoLock', {
                defaultValue: 'Lock edited fields against automatic re-tagging',
              })}
            </span>
          </label>
          <p className={styles.overrideWriteHint}>
            {t('library.page.overrideWriteOptions.hint', {
              defaultValue:
                'Writes run in the background and can be undone in one click from Retag.',
            })}
          </p>
        </>
      ) : null}
    </div>
  );
}

/** Save or clear user overrides on one row, then refresh the page. */
function useOverrideSave(
  kind: LibraryV2MetadataEntity,
  id: number | null | undefined,
  onSaved: () => void,
) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [writeToFiles, setWriteToFiles] = useState(false);
  const [autoLock, setAutoLock] = useState(false);
  async function save(values: Record<string, unknown>, clear: string[] = []) {
    if (!id) return;
    setBusy(true);
    setError(null);
    try {
      const opts =
        writeToFiles && Object.keys(values).length > 0
          ? {
              writeToFiles: true,
              autoLock,
              onWriteJob: (jobId: string) => pollOverrideWriteJob(jobId),
            }
          : undefined;
      await updateLibraryV2MetadataOverrides(kind, id, values, clear, opts);
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      onSaved();
    } catch (caught) {
      setError(
        caught instanceof Error
          ? caught.message
          : i18nT('library.page.overrideWrite.saveFailed', { defaultValue: 'Edit failed' }),
      );
      setBusy(false);
    }
  }
  return { busy, error, save, writeToFiles, setWriteToFiles, autoLock, setAutoLock };
}

/** A labelled text field of the metadata edit forms. */
function EditInput({
  id,
  label,
  width,
  onChange,
  ...input
}: Omit<InputHTMLAttributes<HTMLInputElement>, 'onChange' | 'width'> & {
  id: string;
  label: string;
  width?: 'half' | 'full';
  onChange: (value: string) => void;
}) {
  const size = width === 'half' ? styles.editHalf : width === 'full' ? styles.editFull : null;
  return (
    <div className={size ? `${styles.editRow} ${size}` : styles.editRow}>
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        className={styles.searchInput}
        onChange={(event) => onChange(event.target.value)}
        {...input}
      />
    </div>
  );
}

function ExplicitSelect({
  id,
  value,
  disabled,
  onChange,
}: {
  id: string;
  value: '' | 'yes' | 'no';
  disabled: boolean;
  onChange: (value: '' | 'yes' | 'no') => void;
}) {
  const { t } = useTranslation();
  return (
    <div className={styles.editRow}>
      <label htmlFor={id}>
        {t('library.page.metadataForm.explicit', { defaultValue: 'Explicit' })}
      </label>
      <select
        id={id}
        className={styles.select}
        value={value}
        disabled={disabled}
        onChange={(e) => onChange(e.target.value as '' | 'yes' | 'no')}
      >
        <option value="">
          {t('library.page.metadataForm.unknown', { defaultValue: 'Unknown' })}
        </option>
        <option value="yes">
          {t('library.page.metadataForm.explicit', { defaultValue: 'Explicit' })}
        </option>
        <option value="no">
          {t('library.page.metadataForm.clean', { defaultValue: 'Clean' })}
        </option>
      </select>
    </div>
  );
}

function AlbumMetadataForm({
  album,
  onSaved,
}: {
  album: EditableAlbumMetadata;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const { busy, error, save, writeToFiles, setWriteToFiles, autoLock, setAutoLock } =
    useOverrideSave('release_group', album.id, onSaved);
  const [title, setTitle] = useState(album.title);
  const [year, setYear] = useState(album.year === null ? '' : String(album.year));
  const [releaseDate, setReleaseDate] = useState(album.release_date ?? '');
  const [albumType, setAlbumType] = useState<LibraryV2AlbumType>(
    (LIBRARY_V2_ALBUM_TYPES as readonly string[]).includes(album.album_type)
      ? (album.album_type as LibraryV2AlbumType)
      : 'album',
  );
  const [explicitFlag, setExplicitFlag] = useState<'' | 'yes' | 'no'>(
    album.explicit === true ? 'yes' : album.explicit === false ? 'no' : '',
  );
  const [label, setLabel] = useState(album.label ?? '');
  const [style, setStyle] = useState(album.style ?? '');
  const [mood, setMood] = useState(album.mood ?? '');
  const normalizedTitle = title.trim();
  const normalizedYear = year.trim() === '' ? null : Number(year);
  const normalizedReleaseDate = releaseDate.trim();
  const normalizedLabel = label.trim();
  const normalizedStyle = style.trim();
  const normalizedMood = mood.trim();
  const normalizedExplicit = explicitFlag === '' ? null : explicitFlag === 'yes';
  const initialExplicit = album.explicit === true ? 'yes' : album.explicit === false ? 'no' : '';
  const values: Record<string, unknown> = {};
  if (normalizedTitle !== album.title) values.title = normalizedTitle;
  if (normalizedYear !== album.year) values.year = normalizedYear;
  if (albumType !== album.album_type) values.album_type = albumType;
  if (normalizedReleaseDate !== (album.release_date ?? '')) {
    values.release_date = normalizedReleaseDate || null;
  }
  if (explicitFlag !== initialExplicit) values.explicit = normalizedExplicit;
  if (normalizedLabel !== (album.label ?? '')) values.label = normalizedLabel || null;
  if (normalizedStyle !== (album.style ?? '')) values.style = normalizedStyle || null;
  if (normalizedMood !== (album.mood ?? '')) values.mood = normalizedMood || null;
  const resettable = [
    'title',
    'year',
    'album_type',
    'release_date',
    'explicit',
    'label',
    'style',
    'mood',
  ].filter((field) => field in album.user_overrides);

  return (
    <div className={styles.metadataEditGrid}>
      <EditInput
        id="lib2-album-title"
        label={t('library.page.metadataForm.title', { defaultValue: 'Title' })}
        width="half"
        value={title}
        disabled={busy}
        onChange={setTitle}
      />
      <EditInput
        id="lib2-album-label"
        label={t('library.page.metadataForm.label', { defaultValue: 'Label' })}
        width="half"
        value={label}
        disabled={busy}
        onChange={setLabel}
      />
      <EditInput
        id="lib2-album-year"
        label={t('library.page.metadataForm.year', { defaultValue: 'Year' })}
        type="number"
        min={0}
        max={9999}
        value={year}
        disabled={busy}
        onChange={setYear}
      />
      <EditInput
        id="lib2-album-release-date"
        label={t('library.page.metadataForm.releaseDate', { defaultValue: 'Release date' })}
        type="text"
        placeholder="YYYY-MM-DD"
        value={releaseDate}
        disabled={busy}
        onChange={setReleaseDate}
      />
      <div className={styles.editRow}>
        <label htmlFor="lib2-album-type">
          {t('library.page.metadataForm.releaseType', { defaultValue: 'Release type' })}
        </label>
        <select
          id="lib2-album-type"
          className={styles.select}
          value={albumType}
          disabled={busy}
          onChange={(e) => setAlbumType(e.target.value as LibraryV2AlbumType)}
        >
          {LIBRARY_V2_ALBUM_TYPES.map((typeValue) => (
            <option key={typeValue} value={typeValue}>
              {typeValue.charAt(0).toUpperCase() + typeValue.slice(1)}
            </option>
          ))}
        </select>
      </div>
      <ExplicitSelect
        id="lib2-album-explicit"
        value={explicitFlag}
        disabled={busy}
        onChange={setExplicitFlag}
      />
      <EditInput
        id="lib2-album-style"
        label={t('library.page.metadataForm.style', { defaultValue: 'Style' })}
        width="half"
        value={style}
        disabled={busy}
        onChange={setStyle}
      />
      <EditInput
        id="lib2-album-mood"
        label={t('library.page.metadataForm.mood', { defaultValue: 'Mood' })}
        width="half"
        value={mood}
        disabled={busy}
        onChange={setMood}
      />
      <OverrideWriteOptions
        idPrefix="lib2-album"
        writeToFiles={writeToFiles}
        autoLock={autoLock}
        disabled={busy}
        onWriteToFiles={setWriteToFiles}
        onAutoLock={setAutoLock}
      />
      {error ? (
        <div className={styles.searchError} role="alert">
          {error}
        </div>
      ) : null}
      <div className={styles.modalActions}>
        {resettable.length > 0 ? (
          <button
            type="button"
            className={styles.btnGhost}
            disabled={busy}
            onClick={() => void save({}, resettable)}
          >
            {t('library.page.metadataForm.restoreProvider', {
              defaultValue: 'Restore provider values',
            })}
          </button>
        ) : null}
        <button
          type="button"
          className={styles.btnPrimary}
          disabled={
            busy ||
            !normalizedTitle ||
            (normalizedYear !== null &&
              (!Number.isInteger(normalizedYear) || normalizedYear < 0 || normalizedYear > 9999)) ||
            Object.keys(values).length === 0
          }
          onClick={() => void save(values)}
        >
          {busy
            ? t('library.page.artistSettings.saving', { defaultValue: 'Saving…' })
            : t('common.action.save', { defaultValue: 'Save' })}
        </button>
      </div>
      <HolidayFlag entity="album" id={album.id} disabled={busy} />
    </div>
  );
}

/** B1/B2/B4: the consolidated "…" overflow menu for album actions — details,
 *  retag, ReplayGain, reorganize, cover, enrich, delete. Used by both the
 *  collapsed album row (AlbumBlock) and the album deep-link header
 *  (AlbumDetailView), so both surfaces offer the identical action set
 *  instead of the row alone owning everything and the detail view almost
 *  nothing. `onDeleted` lets the deep-link view navigate back to the artist
 *  after a successful delete; the row doesn't need it (it just disappears
 *  once the query invalidates). */
/** where a floating menu sits (floatingMenuPlacement: under its button, right
 *  edges lined up, kept on the screen). it closes on scroll and resize instead
 *  of drifting away from the button it belongs to */
// measured at the top left corner with right let go (.overflowMenu pins
// right: 0, which with left: 0 stretches it across the screen), so its width
// is its natural width
const MENU_MEASURE: CSSProperties = { visibility: 'hidden', top: 0, left: 0, right: 'auto' };

function useFloatingMenuPosition(
  anchorRef: { current: HTMLElement | null },
  menuRef: { current: HTMLElement | null },
  open: boolean,
  close: () => void,
): { style: CSSProperties; inlineSubmenu: boolean } {
  const [position, setPosition] = useState<{ style: CSSProperties; inlineSubmenu: boolean }>({
    style: MENU_MEASURE,
    inlineSubmenu: false,
  });
  useLayoutEffect(() => {
    if (!open) {
      setPosition({ style: MENU_MEASURE, inlineSubmenu: false });
      return;
    }
    const anchor = anchorRef.current?.getBoundingClientRect();
    const menu = menuRef.current;
    if (!anchor || !menu) return;
    const place = floatingMenuPlacement(
      anchor,
      { width: menu.offsetWidth, height: menu.offsetHeight },
      { width: window.innerWidth, height: window.innerHeight },
    );
    setPosition({
      style: {
        top: place.top,
        left: place.left,
        right: 'auto',
        maxWidth: place.maxWidth,
        maxHeight: place.maxHeight,
        overflowY: place.maxHeight !== undefined ? 'auto' : undefined,
      },
      inlineSubmenu: place.inlineSubmenu,
    });
  }, [open, anchorRef, menuRef]);
  useEffect(() => {
    if (!open) return;
    const onMove = (event: Event) => {
      if (
        menuRef.current &&
        event.target instanceof Node &&
        menuRef.current.contains(event.target)
      ) {
        return;
      }
      close();
    };
    window.addEventListener('scroll', onMove, true);
    window.addEventListener('resize', onMove);
    return () => {
      window.removeEventListener('scroll', onMove, true);
      window.removeEventListener('resize', onMove);
    };
  }, [open, menuRef, close]);
  return position;
}

export function AlbumOverflowMenu({
  album,
  onDeleted,
  onMerged,
  onOpenPage,
}: {
  album: AlbumDetailTarget;
  onDeleted?: () => void;
  /** #2178: Other versions merged this album into `keptId` */
  onMerged?: (keptId: number) => void;
  /** the album's own page; left out on that page itself */
  onOpenPage?: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const router = useRouter();
  const copyLink = () => {
    const href = router.buildLocation({ to: '/library', search: { album: album.id } }).href;
    const url = new URL(href, window.location.origin).toString();
    void navigator.clipboard
      ?.writeText(url)
      .then(() =>
        window.showToast?.(
          t('library.page.albumOverflow.linkCopied', { defaultValue: 'Album link copied' }),
          'success',
        ),
      )
      .catch(() =>
        window.showToast?.(
          t('library.page.albumOverflow.copyLinkFailed', {
            defaultValue: 'Could not copy the link',
          }),
          'error',
        ),
      );
  };
  const canWrite = useLibraryV2CanWrite();
  // tags and loudness touch files only: a profile may in a library of its own
  // (the server checks every file is its own); never a shared-library member
  const canTag = useLibraryV2CanTag();
  const [open, setOpen] = useState(false);
  const [showSubmenu, setShowSubmenu] = useState(false);
  const [showRetag, setShowRetag] = useState(false);
  const [showUseFileTags, setShowUseFileTags] = useState(false);
  const [showReorganize, setShowReorganize] = useState(false);
  const [showReassign, setShowReassign] = useState(false);
  const [showVersions, setShowVersions] = useState(false);
  const [showStrays, setShowStrays] = useState(false);
  const [showArtPicker, setShowArtPicker] = useState(false);
  const [showDetails, setShowDetails] = useState(false);
  const [showDelete, setShowDelete] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);
  const replaygain = useMutation({
    mutationFn: async () => {
      // own-library files are their owner's to analyze, like the menu says
      if (!canTag)
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      const jobId = await startLibraryV2AlbumReplayGain(album.id);
      const jobError = await awaitBulkJob(queryClient, jobId);
      if (jobError) throw new Error(jobError);
    },
    onSuccess: () => {
      window.showToast?.(
        t('library.page.albumOverflow.replayGainDone', {
          defaultValue: 'Album ReplayGain analyzed and written.',
        }),
        'success',
      );
    },
    onError: (error) => {
      window.showToast?.(
        mutationErrorMessage(
          error,
          t('library.page.albumOverflow.replayGainFailed', {
            defaultValue: 'ReplayGain analysis failed',
          }),
        ),
        'error',
      );
    },
  });

  async function stopWantingMissing() {
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: t('library.page.albumOverflow.stopWantingTitle', {
            defaultValue: 'Stop wanting the missing songs',
          }),
          message: t('library.page.albumOverflow.stopWantingMessage', {
            defaultValue:
              "The songs of {{album}} you don't have come off your Wishlist and stay off: scans, new releases and the Watchlist leave them alone. Your files and the artist's Watchlist don't change. The album's heart wants them again.",
            album:
              album.title ||
              t('library.page.albumOverflow.thisAlbum', { defaultValue: 'this album' }),
          }),
          confirmText: t('library.page.albumOverflow.stopWantingConfirm', {
            defaultValue: 'Stop wanting them',
          }),
        })
      : false;
    if (!ok) return;
    try {
      const n = await unwantLibraryV2AlbumMissing(album.id);
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      window.showToast?.(
        n
          ? t('library.page.albumOverflow.unwanted', {
              count: n,
              defaultValue_one: '{{count}} song no longer wanted.',
              defaultValue_other: '{{count}} songs no longer wanted.',
            })
          : t('library.page.albumOverflow.nothingWanted', {
              defaultValue: 'Nothing on this album was wanted.',
            }),
        'success',
      );
    } catch (error) {
      window.showToast?.(
        mutationErrorMessage(
          error,
          t('library.page.albumOverflow.changeWantedFailed', {
            defaultValue: "Couldn't change what's wanted",
          }),
        ),
        'error',
      );
    }
  }

  const menuRef = useRef<HTMLDivElement>(null);
  const menuPlace = useFloatingMenuPosition(wrapRef, menuRef, open, () => setOpen(false));
  // the provider list opening in place inside a scrolling menu starts below
  // the fold: bring Enrich to the top of the menu so the list shows
  const enrichRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const menu = menuRef.current;
    const at = enrichRef.current;
    if (!showSubmenu || !menuPlace.inlineSubmenu || !menu || !at) return;
    if (menu.scrollHeight > menu.clientHeight) menu.scrollTop = at.offsetTop;
  }, [showSubmenu, menuPlace.inlineSubmenu]);

  useEffect(() => {
    if (!open) return;
    function onDocClick(e: MouseEvent) {
      const target = e.target as Node;
      if (wrapRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    }
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [open]);

  return (
    <span ref={wrapRef} className={styles.overflowWrap} onClick={(e) => e.stopPropagation()}>
      <IconActionButton
        icon="more"
        title={t('library.page.albumOverflow.moreActions', { defaultValue: 'More actions' })}
        onClick={() => setOpen((v) => !v)}
      />
      {open
        ? createPortal(
            // on the page's top level: inside a card or a hero it was clipped by
            // their overflow, half the menu cut off
            <div
              ref={menuRef}
              className={`${styles.overflowMenu} ${styles.overflowMenuFloating}${
                menuPlace.inlineSubmenu ? ` ${styles.overflowMenuInlineSub}` : ''
              }`}
              style={menuPlace.style}
              onClick={(e) => e.stopPropagation()}
            >
              {onOpenPage ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  onClick={() => {
                    setOpen(false);
                    onOpenPage();
                  }}
                >
                  {t('library.page.albumOverflow.openAlbumPage', {
                    defaultValue: 'Open album page',
                  })}
                </button>
              ) : null}
              <button
                type="button"
                className={styles.overflowMenuItem}
                onClick={() => {
                  setOpen(false);
                  copyLink();
                }}
              >
                {t('library.page.albumOverflow.copyLink', { defaultValue: 'Copy link' })}
              </button>
              {album.owns_files ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  onClick={() => {
                    setOpen(false);
                    void window.startSetRadio?.(
                      'album',
                      album.id,
                      album.title ||
                        t('library.page.albumOverflow.thisAlbum', { defaultValue: 'this album' }),
                    );
                  }}
                >
                  {t('library.page.albumOverflow.startRadio', { defaultValue: 'Start radio' })}
                </button>
              ) : null}
              <button
                type="button"
                className={styles.overflowMenuItem}
                onClick={() => {
                  setShowDetails(true);
                  setOpen(false);
                }}
              >
                {t('library.page.albumOverflow.albumDetails', { defaultValue: 'Album details' })}
              </button>
              {canWrite ? (
                <AlbumUnlockMenuItem
                  albumId={album.id}
                  className={styles.overflowMenuItem}
                  onDone={() => setOpen(false)}
                />
              ) : null}
              {canTag ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  onClick={() => {
                    if (!canTag) return;
                    setShowRetag(true);
                    setOpen(false);
                  }}
                >
                  {t('library.page.albumOverflow.previewRetag', { defaultValue: 'Preview Retag' })}
                </button>
              ) : null}
              {/* #2070: the other direction, the Library takes what the files say.
                  that changes the catalogue every library shares: the admin's */}
              {canWrite ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  onClick={() => {
                    if (!canWrite) return;
                    setShowUseFileTags(true);
                    setOpen(false);
                  }}
                >
                  {t('library.page.albumOverflow.useFileTags', { defaultValue: 'Use File Tags' })}
                </button>
              ) : null}
              {canTag ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  disabled={replaygain.isPending}
                  onClick={() => {
                    if (!canTag) return;
                    replaygain.mutate();
                    setOpen(false);
                  }}
                >
                  {replaygain.isPending
                    ? t('library.page.albumOverflow.analyzingReplayGain', {
                        defaultValue: 'Analyzing ReplayGain…',
                      })
                    : t('library.page.albumOverflow.analyzeReplayGain', {
                        defaultValue: 'Analyze ReplayGain',
                      })}
                </button>
              ) : null}
              {canWrite ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  onClick={() => {
                    if (!canWrite) return;
                    setShowReorganize(true);
                    setOpen(false);
                  }}
                >
                  {t('library.page.albumOverflow.previewRename', {
                    defaultValue: 'Preview Rename / Organize',
                  })}
                </button>
              ) : null}
              {canWrite ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  disabled={album.owns_files === false}
                  title={
                    album.owns_files === false
                      ? t('library.page.albumOverflow.reassignNothing', {
                          defaultValue:
                            'Nothing to reassign — this release has no files in your library',
                        })
                      : t('library.page.albumOverflow.reassignTitle', {
                          defaultValue: 'Move this album’s files to a different artist',
                        })
                  }
                  onClick={() => {
                    if (!canWrite || album.owns_files === false) return;
                    setShowReassign(true);
                    setOpen(false);
                  }}
                >
                  {t('library.page.albumOverflow.reassign', {
                    defaultValue: 'Reassign to another artist…',
                  })}
                </button>
              ) : null}
              {/* #2145: picard's "other versions": point the album at the right edition */}
              {canWrite ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  title={t('library.page.albumOverflow.otherVersionsTitle', {
                    defaultValue:
                      'Pick which edition this album is (deluxe, remaster, a release with more tracks)',
                  })}
                  onClick={() => {
                    if (!canWrite) return;
                    setShowVersions(true);
                    setOpen(false);
                  }}
                >
                  {t('library.page.albumOverflow.otherVersions', {
                    defaultValue: 'Other versions…',
                  })}
                </button>
              ) : null}
              {/* leftovers from earlier matches beside the release's own tracks */}
              {canWrite ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  title={t('library.page.albumOverflow.cleanTracklistTitle', {
                    defaultValue:
                      "Remove songs this album holds that its release doesn't, left from earlier matches",
                  })}
                  onClick={() => {
                    if (!canWrite) return;
                    setShowStrays(true);
                    setOpen(false);
                  }}
                >
                  {t('library.page.albumOverflow.cleanTracklist', {
                    defaultValue: 'Clean up the tracklist…',
                  })}
                </button>
              ) : null}
              {/* #2594: keep only the songs you like */}
              {canWrite ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  title={t('library.page.albumOverflow.stopWantingHint', {
                    defaultValue:
                      "Take the songs you don't have off your Wishlist, and keep them off. The album's heart wants them again",
                  })}
                  onClick={() => {
                    if (!canWrite) return;
                    setOpen(false);
                    void stopWantingMissing();
                  }}
                >
                  {t('library.page.albumOverflow.stopWanting', {
                    defaultValue: 'Stop wanting the missing songs…',
                  })}
                </button>
              ) : null}
              {canWrite ? (
                <button
                  type="button"
                  className={styles.overflowMenuItem}
                  onClick={() => {
                    if (!canWrite) return;
                    setShowArtPicker(true);
                    setOpen(false);
                  }}
                >
                  {t('library.page.albumOverflow.changeCover', { defaultValue: 'Change Cover' })}
                </button>
              ) : null}
              <button
                type="button"
                className={styles.overflowMenuItem}
                onClick={() => {
                  setShowHistory(true);
                  setOpen(false);
                }}
              >
                {t('library.page.albumOverflow.history', { defaultValue: 'History' })}
              </button>
              <button
                type="button"
                className={styles.overflowMenuItem}
                onClick={() => {
                  window.showReportIssueModal?.(
                    'album',
                    album.id,
                    album.title,
                    String(album.artist_name || ''),
                  );
                  setOpen(false);
                }}
              >
                {t('library.page.albumOverflow.reportProblem', {
                  defaultValue: 'Report a Problem…',
                })}
              </button>
              <div
                ref={enrichRef}
                className={styles.submenuContainer}
                // hover opens it for a mouse only: a tap sends a mouseenter
                // just before its click, so the list opened and the click's
                // toggle shut it again, Enrich did nothing on a phone (#2183)
                onPointerEnter={(e) => {
                  if (e.pointerType === 'mouse' && canWrite) setShowSubmenu(true);
                }}
                onPointerLeave={(e) => {
                  if (e.pointerType === 'mouse') setShowSubmenu(false);
                }}
              >
                {canWrite ? (
                  <button
                    type="button"
                    className={styles.overflowMenuItem}
                    onClick={(e) => {
                      e.stopPropagation();
                      if (!canWrite) return;
                      setShowSubmenu((v) => !v);
                    }}
                  >
                    {t('library.page.albumOverflow.enrich', { defaultValue: 'Enrich…' })}{' '}
                    <span className={styles.submenuChevron}>›</span>
                  </button>
                ) : null}
                {showSubmenu ? (
                  <EnrichDropdown
                    entity="albums"
                    entityId={album.id}
                    entityName={album.title}
                    insideRefs={[wrapRef, menuRef]}
                    align="right"
                    submenu
                    onClose={() => {
                      setShowSubmenu(false);
                      setOpen(false);
                    }}
                  />
                ) : null}
              </div>
              {canWrite ? (
                <button
                  type="button"
                  className={`${styles.overflowMenuItem} ${styles.overflowMenuItemDanger}`}
                  onClick={() => {
                    if (!canWrite) return;
                    setShowDelete(true);
                    setOpen(false);
                  }}
                >
                  {t('common.action.delete', { defaultValue: 'Delete' })}
                </button>
              ) : null}
            </div>,
            document.body,
          )
        : null}
      {replaygain.isError ? (
        <span className={styles.mutationError} role="alert">
          <span>
            {mutationErrorMessage(
              replaygain.error,
              t('library.page.albumOverflow.replayGainFailed', {
                defaultValue: 'ReplayGain analysis failed',
              }),
            )}
          </span>
          <button
            type="button"
            className={styles.inlineRetry}
            data-requires-write=""
            disabled={replaygain.isPending || !canTag}
            onClick={() => {
              if (canTag) replaygain.mutate();
            }}
          >
            {t('common.action.retry', { defaultValue: 'Retry' })}
          </button>
        </span>
      ) : null}
      {showHistory ? (
        <HistoryModal scope="album" entityId={album.id} onClose={() => setShowHistory(false)} />
      ) : null}
      {showRetag ? (
        <RetagModal
          entity="albums"
          id={album.id}
          title={album.title}
          onClose={() => setShowRetag(false)}
        />
      ) : null}
      {showUseFileTags ? (
        <UseFileTagsModal
          entity="albums"
          id={album.id}
          title={album.title}
          onClose={() => setShowUseFileTags(false)}
        />
      ) : null}
      {showReorganize ? (
        <AlbumReorganizeModal
          albumId={album.id}
          albumTitle={album.title}
          onClose={() => setShowReorganize(false)}
        />
      ) : null}
      {showReassign ? (
        <ReassignModal
          albumId={reassignSubject(album.id)}
          albumTitle={album.title}
          currentArtist={
            album.artist_name ||
            t('library.page.albumOverflow.itsCurrentArtist', { defaultValue: 'its current artist' })
          }
          imageUrl={album.image_url ?? undefined}
          onClose={() => setShowReassign(false)}
          // Nothing has moved yet — the files are staged with a hint and the
          // import pipeline does the rest. Refresh anyway: the album's own
          // rows change the moment that import lands, and a stale view here
          // is what makes a user click Reassign a second time.
          onApplied={() => {
            void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
          }}
        />
      ) : null}
      {showVersions ? (
        <AlbumVersionsModal
          albumId={album.id}
          albumTitle={album.title}
          artistName={String(album.artist_name || '')}
          onClose={() => setShowVersions(false)}
          onMerged={onMerged}
        />
      ) : null}
      {showStrays ? (
        <StrayTracksModal
          albumId={album.id}
          albumTitle={album.title}
          onClose={() => setShowStrays(false)}
          onRemoved={() => {
            void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
          }}
        />
      ) : null}
      {showArtPicker ? (
        <AlbumArtPickerModal
          albumId={album.id}
          albumTitle={album.title}
          onClose={() => setShowArtPicker(false)}
        />
      ) : null}
      {showDetails ? (
        <AlbumDetailModal album={album} onClose={() => setShowDetails(false)} />
      ) : null}
      {showDelete ? (
        <DeleteConfirmModal
          entity="albums"
          id={album.id}
          title={album.title}
          onDone={() => {
            setShowDelete(false);
            onDeleted?.();
          }}
          onClose={() => setShowDelete(false)}
        />
      ) : null}
    </span>
  );
}

function EditArtistModal({
  artist,
  onClose,
}: {
  artist: LibraryV2ArtistDetail;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const { busy, error, save, writeToFiles, setWriteToFiles, autoLock, setAutoLock } =
    useOverrideSave('artist', artist.id, onClose);
  const [name, setName] = useState(artist.name);
  const [genres, setGenres] = useState(artist.genres.join(', '));
  const [summary, setSummary] = useState(artist.summary ?? '');
  const [style, setStyle] = useState(artist.style ?? '');
  const [mood, setMood] = useState(artist.mood ?? '');
  const [label, setLabel] = useState(artist.label ?? '');
  const normalizedName = name.trim();
  const normalizedSummary = summary.trim();
  const normalizedStyle = style.trim();
  const normalizedMood = mood.trim();
  const normalizedLabel = label.trim();
  const normalizedGenres = genres
    .split(',')
    .map((genre) => genre.trim())
    .filter(Boolean);
  const values: Record<string, unknown> = {};
  if (normalizedName !== artist.name) values.name = normalizedName;
  if (normalizedSummary !== (artist.summary ?? '')) values.summary = normalizedSummary || null;
  if (normalizedStyle !== (artist.style ?? '')) values.style = normalizedStyle || null;
  if (normalizedMood !== (artist.mood ?? '')) values.mood = normalizedMood || null;
  if (normalizedLabel !== (artist.label ?? '')) values.label = normalizedLabel || null;
  if (normalizedGenres.join('\u0000') !== artist.genres.join('\u0000')) {
    values.genres = normalizedGenres;
  }
  const resettable = ['name', 'genres', 'summary', 'style', 'mood', 'label'].filter(
    (field) => field in artist.user_overrides,
  );

  return (
    <ModalShell
      title={t('library.page.editArtist.title', {
        defaultValue: 'Edit Metadata — {{name}}',
        name: artist.name,
      })}
      settings
      onClose={onClose}
    >
      <EditInput
        id="lib2-artist-name"
        label={t('library.page.editArtist.name', { defaultValue: 'Artist name' })}
        value={name}
        disabled={busy}
        onChange={setName}
      />
      <EditInput
        id="lib2-artist-genres"
        label={t('library.page.editArtist.genres', { defaultValue: 'Genres' })}
        value={genres}
        disabled={busy}
        placeholder={t('library.page.editArtist.genresPlaceholder', { defaultValue: 'Pop, Soul' })}
        onChange={setGenres}
      />
      <div className={styles.editRow}>
        <label htmlFor="lib2-artist-summary">
          {t('library.page.editArtist.biography', { defaultValue: 'Biography' })}
        </label>
        <textarea
          id="lib2-artist-summary"
          className={styles.searchInput}
          rows={4}
          value={summary}
          disabled={busy}
          placeholder={t('library.page.editArtist.biographyPlaceholder', {
            defaultValue: 'Short biography / summary',
          })}
          onChange={(event) => setSummary(event.target.value)}
        />
      </div>
      <EditInput
        id="lib2-artist-style"
        label={t('library.page.metadataForm.style', { defaultValue: 'Style' })}
        value={style}
        disabled={busy}
        onChange={setStyle}
      />
      <EditInput
        id="lib2-artist-mood"
        label={t('library.page.metadataForm.mood', { defaultValue: 'Mood' })}
        value={mood}
        disabled={busy}
        onChange={setMood}
      />
      <EditInput
        id="lib2-artist-label"
        label={t('library.page.metadataForm.label', { defaultValue: 'Label' })}
        value={label}
        disabled={busy}
        onChange={setLabel}
      />
      <OverrideWriteOptions
        idPrefix="lib2-artist"
        writeToFiles={writeToFiles}
        autoLock={autoLock}
        disabled={busy}
        onWriteToFiles={setWriteToFiles}
        onAutoLock={setAutoLock}
      />
      {error ? <div className={styles.searchError}>{error}</div> : null}
      <div className={styles.modalActions}>
        {resettable.length > 0 ? (
          <button
            type="button"
            className={styles.btnGhost}
            disabled={busy}
            onClick={() => void save({}, resettable)}
          >
            {t('library.page.metadataForm.restoreProvider', {
              defaultValue: 'Restore provider values',
            })}
          </button>
        ) : null}
        <button type="button" className={styles.btnGhost} disabled={busy} onClick={onClose}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          type="button"
          className={styles.btnPrimary}
          disabled={busy || !normalizedName || Object.keys(values).length === 0}
          onClick={() => void save(values)}
        >
          {busy
            ? t('library.page.artistSettings.saving', { defaultValue: 'Saving…' })
            : t('common.action.save', { defaultValue: 'Save' })}
        </button>
      </div>
    </ModalShell>
  );
}

/** Existing repair workers exposed with explicit user-facing scope. */
const MAINTENANCE_JOBS: Array<{
  id: string;
  label: string;
  desc: string;
  scope: 'artist' | 'library';
}> = [
  {
    id: 'metadata_gap_filler',
    label: i18nT('library.page.maintenanceJobs.findMissingMetadata.label', {
      defaultValue: 'Find Missing Metadata',
    }),
    desc: i18nT('library.page.maintenanceJobs.findMissingMetadata.desc', {
      defaultValue: 'Find missing identifiers and metadata fields for this artist’s tracks.',
    }),
    scope: 'artist',
  },
  {
    id: 'album_tag_consistency',
    label: i18nT('library.page.maintenanceJobs.checkAlbumTags.label', {
      defaultValue: 'Check Album Tags',
    }),
    desc: i18nT('library.page.maintenanceJobs.checkAlbumTags.desc', {
      defaultValue: 'Find inconsistent album artist, year and artwork tags for this artist.',
    }),
    scope: 'artist',
  },
  // #2004: the cleanup checks, run against this artist's files instead of a
  // multi-terabyte library. each one only files findings to review.
  {
    id: 'dead_file_cleaner',
    label: i18nT('library.page.maintenanceJobs.findDeadFilePaths.label', {
      defaultValue: 'Find Dead File Paths',
    }),
    desc: i18nT('library.page.maintenanceJobs.findDeadFilePaths.desc', {
      defaultValue:
        'Check that every file linked to this artist still exists. A file missed on two runs in a row becomes a finding; approve it to drop the dead reference.',
    }),
    scope: 'artist',
  },
  {
    id: 'path_drift_reconcile',
    label: i18nT('library.page.maintenanceJobs.findRenamedFiles.label', {
      defaultValue: 'Find Renamed Files',
    }),
    desc: i18nT('library.page.maintenanceJobs.findRenamedFiles.desc', {
      defaultValue:
        'Find this artist’s tracks whose stored path no longer exists because the file was renamed in its folder, and propose the new path. Nothing on disk changes.',
    }),
    scope: 'artist',
  },
  {
    id: 'native_duplicate_detector',
    label: i18nT('library.page.maintenanceJobs.findDuplicates.label', {
      defaultValue: 'Find Duplicates',
    }),
    desc: i18nT('library.page.maintenanceJobs.findDuplicates.desc', {
      defaultValue:
        'Find duplicate releases and duplicate files for this artist, to review and merge.',
    }),
    scope: 'artist',
  },
  // No "Find Quality Upgrades" entry: queueing a track that sits below its
  // profile cutoff is not a job you run, it is what the wanted projection does
  // continuously (Monitoring List Reconcile mirrors the result into the
  // Wishlist). The Automatic Search button is still there for "do it now".
];

async function awaitMaintenanceResult(
  jobId: string,
): Promise<Record<string, number | string | null>> {
  for (let i = 0; i < 900; i += 1) {
    const state = await fetchLibraryV2JobStatus(jobId);
    if (!state.running) {
      if (state.error) throw new Error(state.error);
      if (!state.result) {
        throw new Error(
          i18nT('library.page.maintenance.jobNoResult', {
            defaultValue: 'Job finished without a result',
          }),
        );
      }
      return state.result;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw new Error(
    i18nT('library.page.maintenance.jobTimeout', {
      defaultValue: 'Timed out waiting for the job',
    }),
  );
}

export function MaintenanceModal({
  artistId,
  artistName,
  onClose,
}: {
  artistId: number;
  artistName: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const [state, setState] = useState<Record<string, 'queued' | 'error'>>({});
  const [reconcile, setReconcile] = useState<'idle' | 'running' | 'done' | 'error'>('idle');
  const [reconcileResult, setReconcileResult] = useState<string | null>(null);
  const [wishlist, setWishlist] = useState<'idle' | 'running' | 'done' | 'error'>('idle');
  const [wishlistResult, setWishlistResult] = useState<string | null>(null);

  const runReconcile = () => {
    if (!canWrite) return;
    setReconcile('running');
    setReconcileResult(null);
    void reconcileUnmappedArtists()
      .then(awaitMaintenanceResult)
      .then((r) => {
        setReconcile('done');
        // The repair half of this pass is what the user notices — identities
        // taken back from guests who inherited them, guest rows that only a
        // browsed release ever credited, and provider "no photo" placeholders
        // stored as portraits. Reporting only the match counts made a run that
        // fixed dozens of rows look like it had done nothing.
        const repaired = [
          Number(r.identities_released ?? 0) > 0
            ? t('library.page.maintenance.identitiesReleased', {
                defaultValue: '{{count}} borrowed identities released',
                count: r.identities_released,
              })
            : null,
          Number(r.browse_only_pruned ?? 0) > 0
            ? t('library.page.maintenance.browseOnlyPruned', {
                defaultValue: '{{count}} browse-only artists removed',
                count: r.browse_only_pruned,
              })
            : null,
          Number(r.placeholder_images_cleared ?? 0) > 0
            ? t('library.page.maintenance.placeholderImagesCleared', {
                defaultValue: '{{count}} placeholder photos cleared',
                count: r.placeholder_images_cleared,
              })
            : null,
          Number(r.borrowed_portraits_dropped ?? 0) > 0
            ? t('library.page.maintenance.borrowedPortraitsDropped', {
                defaultValue: '{{count}} borrowed portraits dropped',
                count: r.borrowed_portraits_dropped,
              })
            : null,
        ].filter(Boolean);
        setReconcileResult(
          [
            t('library.page.maintenance.reconcileSummary', {
              defaultValue:
                'Scanned {{scanned}} · matched {{matched}} · split {{split}} · still unmatched {{unmatched}}',
              scanned: r.scanned ?? 0,
              matched: r.matched ?? 0,
              split: r.split ?? 0,
              unmatched: r.unmatched ?? 0,
            }),
            ...repaired,
          ].join(' · '),
        );
        void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      })
      .catch((e) => {
        setReconcile('error');
        setReconcileResult(
          e instanceof Error
            ? e.message
            : t('library.page.maintenance.reconcileFailed', {
                defaultValue: 'Reconcile failed',
              }),
        );
      });
  };

  const runWishlistReconcile = () => {
    if (!canWrite) return;
    setWishlist('running');
    setWishlistResult(null);
    void reconcileWishlist()
      .then(awaitMaintenanceResult)
      .then((r) => {
        setWishlist('done');
        setWishlistResult(
          t('library.page.maintenance.wishlistSummary', {
            defaultValue: '{{wanted}} wanted · {{wishlisted}} in wishlist · {{mirrored}} synced',
            wanted: r.wanted ?? 0,
            wishlisted: r.wishlisted ?? 0,
            mirrored: r.mirrored ?? 0,
          }),
        );
        void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      })
      .catch((e) => {
        setWishlist('error');
        setWishlistResult(
          e instanceof Error
            ? e.message
            : t('library.page.maintenance.reconcileFailed', {
                defaultValue: 'Reconcile failed',
              }),
        );
      });
  };

  return (
    <ModalShell
      title={t('library.page.maintenance.title', { defaultValue: 'Library Health & Repair' })}
      wide
      onClose={onClose}
    >
      <p className={styles.qpSubtitle}>
        {t('library.page.maintenance.introLead', {
          defaultValue:
            'Review and repair catalog links, Watchlist and Wishlist state and file metadata. Every tool states whether it is limited to ',
        })}
        <strong>{artistName}</strong>
        {t('library.page.maintenance.introTail', {
          defaultValue:
            ' or scans the entire library. Progress remains visible under Stats → Repair jobs.',
        })}
      </p>
      <div className={styles.maintenanceGrid}>
        <section className={styles.maintenanceSection}>
          <div className={styles.maintenanceSectionHeader}>
            <div>
              <strong>
                {t('library.page.maintenance.catalogSection', {
                  defaultValue: 'Catalog & Wishlist',
                })}
              </strong>
              <span>
                {t('library.page.maintenance.catalogSectionHint', {
                  defaultValue: 'Repair cross-system identities and acquisition intent.',
                })}
              </span>
            </div>
            <span className={styles.maintenanceScopeBadge}>
              {t('library.page.maintenance.scopeEntire', { defaultValue: 'Entire library' })}
            </span>
          </div>
          <div className={styles.qpList}>
            <button
              type="button"
              className={styles.qpOption}
              data-requires-write=""
              disabled={reconcile === 'running' || !canWrite}
              onClick={runReconcile}
            >
              <span className={styles.qpName}>
                {t('library.page.maintenance.matchUnmapped', {
                  defaultValue: 'Match Unmapped Artists',
                })}
                {reconcile === 'running' ? (
                  <span className={styles.statusOk}>
                    {t('library.page.maintenance.statusRunning', { defaultValue: 'running…' })}
                  </span>
                ) : null}
                {reconcile === 'done' ? (
                  <span className={styles.statusOk}>
                    {t('library.page.maintenance.statusDone', { defaultValue: 'done' })}
                  </span>
                ) : null}
                {reconcile === 'error' ? (
                  <span className={styles.statusWarn}>
                    {t('library.page.maintenance.statusFailed', { defaultValue: 'failed' })}
                  </span>
                ) : null}
              </span>
              <span className={styles.qpDesc}>
                {t('library.page.maintenance.matchUnmappedHint', {
                  defaultValue:
                    'Resolve provider identities and split genuine collaboration names into their real artists. Also takes back identities a guest inherited from the release they appear on, removes artists that only a browsed release ever credited, and drops provider “no photo” placeholders stored as portraits.',
                })}
                {reconcileResult ? ` — ${reconcileResult}` : ''}
              </span>
            </button>
            <button
              type="button"
              className={styles.qpOption}
              data-requires-write=""
              disabled={wishlist === 'running' || !canWrite}
              onClick={runWishlistReconcile}
            >
              <span className={styles.qpName}>
                {t('library.page.maintenance.syncWishlist', {
                  defaultValue: 'Synchronize Wanted & Wishlist',
                })}
                {wishlist === 'running' ? (
                  <span className={styles.statusOk}>
                    {t('library.page.maintenance.statusRunning', { defaultValue: 'running…' })}
                  </span>
                ) : null}
                {wishlist === 'done' ? (
                  <span className={styles.statusOk}>
                    {t('library.page.maintenance.statusDone', { defaultValue: 'done' })}
                  </span>
                ) : null}
                {wishlist === 'error' ? (
                  <span className={styles.statusWarn}>
                    {t('library.page.maintenance.statusFailed', { defaultValue: 'failed' })}
                  </span>
                ) : null}
              </span>
              <span className={styles.qpDesc}>
                {t('library.page.maintenance.syncWishlistHint', {
                  defaultValue:
                    'Re-add wanted missing tracks, prune tracks no longer wanted and preserve deliberate cancels.',
                })}
                {wishlistResult ? ` — ${wishlistResult}` : ''}
              </span>
            </button>
          </div>
        </section>

        {(['artist', 'library'] as const)
          // a scope without a job is not drawn: an empty card read as broken
          .filter((scope) => MAINTENANCE_JOBS.some((job) => job.scope === scope))
          .map((scope) => (
            <section key={scope} className={styles.maintenanceSection}>
              <div className={styles.maintenanceSectionHeader}>
                <div>
                  <strong>
                    {scope === 'artist'
                      ? t('library.page.maintenance.artistScopeTitle', {
                          defaultValue: 'Artist files & tags',
                        })
                      : t('library.page.maintenance.libraryScopeTitle', {
                          defaultValue: 'Library-wide scans',
                        })}
                  </strong>
                  <span>
                    {scope === 'artist'
                      ? t('library.page.maintenance.artistScopeHint', {
                          defaultValue: 'Only files linked to {{name}}.',
                          name: artistName,
                        })
                      : t('library.page.maintenance.libraryScopeHint', {
                          defaultValue: 'Potentially checks every catalog entry on your Wishlist.',
                        })}
                  </span>
                </div>
                <span
                  className={`${styles.maintenanceScopeBadge} ${
                    scope === 'artist' ? styles.maintenanceScopeArtist : ''
                  }`}
                >
                  {scope === 'artist'
                    ? t('library.page.maintenance.scopeArtist', { defaultValue: 'This artist' })
                    : t('library.page.maintenance.scopeEntire', {
                        defaultValue: 'Entire library',
                      })}
                </span>
              </div>
              <div className={styles.qpList}>
                {MAINTENANCE_JOBS.filter((job) => job.scope === scope).map((job) => (
                  <button
                    key={job.id}
                    type="button"
                    className={styles.qpOption}
                    data-requires-write=""
                    disabled={state[job.id] === 'queued' || !canWrite}
                    onClick={() => {
                      if (!canWrite) return;
                      void runRepairJob(
                        job.id,
                        job.scope === 'artist' ? { id: artistId, name: artistName } : undefined,
                      )
                        .then(() => setState((s) => ({ ...s, [job.id]: 'queued' })))
                        .catch(() => setState((s) => ({ ...s, [job.id]: 'error' })));
                    }}
                  >
                    <span className={styles.qpName}>
                      {job.label}
                      {state[job.id] === 'queued' ? (
                        <span className={styles.statusOk}>
                          {t('library.page.maintenance.statusQueued', { defaultValue: 'queued' })}
                        </span>
                      ) : null}
                      {state[job.id] === 'error' ? (
                        <span className={styles.statusWarn}>
                          {t('library.page.maintenance.statusQueueFailed', {
                            defaultValue: 'failed to queue',
                          })}
                        </span>
                      ) : null}
                    </span>
                    <span className={styles.qpDesc}>{job.desc}</span>
                  </button>
                ))}
              </div>
            </section>
          ))}
      </div>
    </ModalShell>
  );
}

type ManageTracksTab = 'duplicates' | 'files';

/** Manage Tracks: "Duplicates" (single↔album pairs, unchanged) plus a new
 *  "File versions" tab grouping every physical representation by recording
 *  for primary selection + ADR-05 delete. */
function ManageTracksModal({ artistId, onClose }: { artistId: number; onClose: () => void }) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<ManageTracksTab>('files');
  return (
    <LibraryToolDialog
      title={t('library.page.manageTracks.title', { defaultValue: 'Manage Tracks' })}
      onClose={onClose}
    >
      <div className={styles.detailTabs}>
        {(['files', 'duplicates'] as const).map((tabId) => (
          <button
            key={tabId}
            type="button"
            className={`${styles.detailTab} ${tab === tabId ? styles.detailTabActive : ''}`}
            onClick={() => setTab(tabId)}
          >
            {tabId === 'files'
              ? t('library.page.manageTracks.fileVersions', { defaultValue: 'File versions' })
              : t('library.page.manageTracks.recordingDuplicates', {
                  defaultValue: 'Recording duplicates',
                })}
          </button>
        ))}
      </div>
      <div className={`${styles.tabBody} ${tab === 'files' ? styles.fileManagerBody : ''}`}>
        {tab === 'duplicates' ? <ManageTracksDuplicatesTab artistId={artistId} /> : null}
        {tab === 'files' ? <ArtistFilesTab artistId={artistId} /> : null}
      </div>
    </LibraryToolDialog>
  );
}

export function ManageTracksDuplicatesTab({ artistId }: { artistId: number }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const dupesQuery = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'duplicates', artistId],
    queryFn: () => fetchLibraryV2Duplicates(artistId),
  });
  const pairs = dupesQuery.data ?? [];
  const [busyTracks, setBusyTracks] = useState<Set<number>>(new Set());
  const [rowError, setRowError] = useState<string | null>(null);

  function withBusy(trackId: number, action: Promise<unknown>) {
    setRowError(null);
    setBusyTracks((s) => new Set(s).add(trackId));
    void action
      .then(() => queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY }))
      .catch((e) =>
        setRowError(
          e instanceof Error
            ? e.message
            : t('library.page.duplicates.actionFailed', { defaultValue: 'Action failed' }),
        ),
      )
      .finally(() =>
        setBusyTracks((s) => {
          const next = new Set(s);
          next.delete(trackId);
          return next;
        }),
      );
  }

  function unlink(trackId: number) {
    if (!canWrite) return;
    withBusy(trackId, unlinkLibraryV2Duplicate(trackId));
  }

  function moveFile(fromTrackId: number, toTrackId: number) {
    if (!canWrite) return;
    withBusy(fromTrackId, moveLibraryV2TrackFile(fromTrackId, toTrackId));
  }

  function fileText(side: { file: { format: string | null; bitrate: number | null } | null }) {
    if (!side.file) return t('library.page.duplicates.noFile', { defaultValue: 'no file' });
    const fmt = (side.file.format ?? '').toUpperCase();
    const rate = formatBitrate(side.file.bitrate, side.file.format);
    return (
      [fmt, rate.label].filter(Boolean).join(' / ') ||
      t('library.page.duplicates.file', { defaultValue: 'file' })
    );
  }

  function playlistHint(side: { playlists?: string[] }) {
    const names = side.playlists ?? [];
    if (names.length === 0) return null;
    return (
      <span
        className={styles.muted}
        title={t('library.page.duplicates.playlistHintTitle', {
          defaultValue: "Removing this version's file drops it from these media-server playlists",
        })}
      >
        {' '}
        ·{' '}
        {t('library.page.duplicates.inPlaylist', {
          defaultValue: 'In playlist: {{names}}',
          names: names.join(', '),
        })}
      </span>
    );
  }

  return (
    <>
      <p className={styles.qpSubtitle}>
        {t('library.page.duplicates.intro', {
          defaultValue:
            "The same recording released as a single and on an album. Take the version you don't want kept up to date off the Wishlist; ",
        })}
        <strong>{t('library.page.duplicates.moveFileWord', { defaultValue: 'Move file' })}</strong>
        {t('library.page.duplicates.afterMoveFile', {
          defaultValue:
            ' re-homes all source file links onto the other version (disk untouched — run Rename / Organize after). Physical files you no longer need can then be removed from the ',
        })}
        <strong>{t('library.page.duplicates.filesWord', { defaultValue: 'Files' })}</strong>
        {t('library.page.duplicates.afterFiles', { defaultValue: ' tab.' })}
      </p>
      {rowError ? <div className={styles.searchError}>{rowError}</div> : null}
      <div className={styles.resultsWrap}>
        {dupesQuery.isLoading ? (
          <div className={styles.inlineLoading}>
            {t('library.page.duplicates.scanning', { defaultValue: 'Scanning for duplicates…' })}
          </div>
        ) : dupesQuery.isError ? (
          <QueryFailure
            error={dupesQuery.error}
            fallback={t('library.page.duplicates.checkFailed', {
              defaultValue: 'Could not check for duplicate tracks.',
            })}
            retry={() => void dupesQuery.refetch()}
          />
        ) : pairs.length === 0 ? (
          <div className={styles.inlineLoading}>
            {t('library.page.duplicates.noDuplicates', {
              defaultValue: 'No single↔album duplicates found for this artist.',
            })}
          </div>
        ) : (
          <table className={styles.trackTable}>
            <thead>
              <tr>
                <th>{t('library.page.metadataForm.title', { defaultValue: 'Title' })}</th>
                <th>
                  {t('library.page.duplicates.singleVersion', { defaultValue: 'Single version' })}
                </th>
                <th
                  className={styles.colMonitor}
                  title={t('library.page.duplicates.wishlistTitle', {
                    defaultValue: 'On the Wishlist',
                  })}
                >
                  {t('library.page.duplicates.wish', { defaultValue: 'Wish' })}
                </th>
                <th>
                  {t('library.page.duplicates.albumVersion', { defaultValue: 'Album version' })}
                </th>
                <th
                  className={styles.colMonitor}
                  title={t('library.page.duplicates.wishlistTitle', {
                    defaultValue: 'On the Wishlist',
                  })}
                >
                  {t('library.page.duplicates.wish', { defaultValue: 'Wish' })}
                </th>
                <th className={styles.colActions}></th>
              </tr>
            </thead>
            <tbody>
              {pairs.map((p, i) => (
                <tr key={`${p.single.track_id}-${i}`}>
                  <td>{p.title ?? '—'}</td>
                  <td className={styles.qualityText}>
                    {p.single.album_title ?? '—'}
                    <span className={styles.muted}> · {fileText(p.single)}</span>
                    {playlistHint(p.single)}
                  </td>
                  <td>
                    <MonitorToggle
                      entity="tracks"
                      id={p.single.track_id}
                      monitored={p.single.monitored}
                      owned={Boolean(p.single.file)}
                    />
                  </td>
                  <td className={styles.qualityText}>
                    {p.album.album_title ?? '—'}
                    <span className={styles.muted}> · {fileText(p.album)}</span>
                    {playlistHint(p.album)}
                  </td>
                  <td>
                    <MonitorToggle
                      entity="tracks"
                      id={p.album.track_id}
                      monitored={p.album.monitored}
                      owned={Boolean(p.album.file)}
                    />
                  </td>
                  <td className={styles.trackActions}>
                    {p.single.file && !p.album.file ? (
                      <button
                        type="button"
                        className={styles.toolButton}
                        data-requires-write=""
                        disabled={busyTracks.has(p.single.track_id) || !canWrite}
                        title={t('library.page.duplicates.moveToAlbumTitle', {
                          defaultValue:
                            "Attach the single's file to the album version instead (file stays on disk; the single stops being wanted)",
                        })}
                        onClick={() => moveFile(p.single.track_id, p.album.track_id)}
                      >
                        {busyTracks.has(p.single.track_id)
                          ? '…'
                          : t('library.page.duplicates.moveToAlbum', {
                              defaultValue: 'Move → album',
                            })}
                      </button>
                    ) : null}
                    {p.album.file && !p.single.file ? (
                      <button
                        type="button"
                        className={styles.toolButton}
                        data-requires-write=""
                        disabled={busyTracks.has(p.album.track_id) || !canWrite}
                        title={t('library.page.duplicates.moveToSingleTitle', {
                          defaultValue:
                            "Attach the album's file to the single version instead (file stays on disk; the album track stops being wanted)",
                        })}
                        onClick={() => moveFile(p.album.track_id, p.single.track_id)}
                      >
                        {busyTracks.has(p.album.track_id)
                          ? '…'
                          : t('library.page.duplicates.moveToSingle', {
                              defaultValue: 'Move → single',
                            })}
                      </button>
                    ) : null}
                    <button
                      type="button"
                      className={styles.toolButton}
                      data-requires-write=""
                      disabled={busyTracks.has(p.single.track_id) || !canWrite}
                      title={t('library.page.duplicates.unlinkTitle', {
                        defaultValue:
                          'Not the same recording? Unlink the pair — the single becomes independent again',
                      })}
                      onClick={() => unlink(p.single.track_id)}
                    >
                      {busyTracks.has(p.single.track_id)
                        ? '…'
                        : t('library.page.duplicates.unlink', { defaultValue: 'Unlink' })}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>
    </>
  );
}

/** C2 (Manage Track Files): paginated physical files grouped by recording —
 *  bulk-delete goes through the same
 *  ADR-05 preview/execute contract as the single-entity delete flow
 *  (`DeleteConfirmModal`), scoped to the checked file ids. */
export function ArtistFilesTab({ artistId }: { artistId: number }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const [rowError, setRowError] = useState<string | null>(null);

  const filesQuery = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'track-files', artistId, search, page],
    queryFn: () => fetchLibraryV2ArtistTrackFiles(artistId, { search, page, limit: 100 }),
  });
  const files = filesQuery.data?.files ?? [];
  const pagination = filesQuery.data?.pagination;
  const allOnPageSelected = files.length > 0 && files.every((f) => selected.has(f.file_id));
  const groupedFiles = useMemo(() => {
    const groups = new Map<
      number,
      { track: LibraryV2ArtistTrackFile; files: LibraryV2ArtistTrackFile[] }
    >();
    for (const file of files) {
      const group = groups.get(file.track_id);
      if (group) group.files.push(file);
      else groups.set(file.track_id, { track: file, files: [file] });
    }
    return [...groups.values()];
  }, [files]);
  const primaryMutation = useMutation({
    mutationFn: ({ trackId, fileId }: { trackId: number; fileId: number }) =>
      setLibraryV2PrimaryTrackFile(trackId, fileId),
    onMutate: () => setRowError(null),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY }),
    onError: (error) =>
      setRowError(
        error instanceof Error
          ? error.message
          : t('library.page.artistFiles.primaryFailed', {
              defaultValue: 'Primary file could not be changed',
            }),
      ),
  });

  function toggle(fileId: number) {
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(fileId)) next.delete(fileId);
      else next.add(fileId);
      return next;
    });
  }

  function toggleAllOnPage() {
    setSelected((s) => {
      const next = new Set(s);
      for (const f of files) {
        if (allOnPageSelected) next.delete(f.file_id);
        else next.add(f.file_id);
      }
      return next;
    });
  }

  function qualityText(f: LibraryV2ArtistTrackFile) {
    const parts = [(f.format ?? '').toUpperCase() || null];
    if (f.bit_depth && f.sample_rate) {
      parts.push(`${f.bit_depth}/${Math.round(f.sample_rate / 1000)}kHz`);
    }
    // bitrate is stored inconsistently (bps for some sources, already kbps
    // for others) — same heuristic as QualityDisplay/fileText elsewhere, and
    // the same `~` on a codec whose number is an average.
    const rate = formatBitrate(f.bitrate, f.format);
    if (rate.label) parts.push(rate.label.replace(' kbps', 'kbps'));
    return parts.filter(Boolean).join(' · ') || '—';
  }

  return (
    <>
      <div className={styles.fileManagerToolbar}>
        <p className={styles.fileVersionLegend}>
          <span>
            <strong>
              {t('library.page.artistFiles.legendPrimary', { defaultValue: 'Primary' })}
            </strong>
            {t('library.page.artistFiles.legendPrimaryHint', {
              defaultValue: ' · playback & quality',
            })}
          </span>
          <span>
            <strong>
              {t('library.page.artistFiles.legendMaster', { defaultValue: 'Master' })}
            </strong>
            {t('library.page.artistFiles.legendMasterHint', {
              defaultValue: ' · retained source',
            })}
          </span>
          <span>
            <strong>
              {t('library.page.artistFiles.legendDerivative', { defaultValue: 'Derivative' })}
            </strong>
            {t('library.page.artistFiles.legendDerivativeHint', {
              defaultValue: ' · converted copy',
            })}
          </span>
        </p>
        <input
          className={styles.searchInput}
          type="text"
          placeholder={t('library.page.artistFiles.filterPlaceholder', {
            defaultValue: 'Filter by track or album…',
          })}
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setPage(1);
          }}
        />
      </div>
      {rowError ? <div className={styles.searchError}>{rowError}</div> : null}
      {filesQuery.isLoading ? (
        <div className={styles.inlineLoading}>
          {t('library.page.artistFiles.loading', { defaultValue: 'Loading files…' })}
        </div>
      ) : filesQuery.isError ? (
        <QueryFailure
          error={filesQuery.error}
          fallback={t('library.page.artistFiles.loadFailed', {
            defaultValue: 'Could not load artist files.',
          })}
          retry={() => void filesQuery.refetch()}
        />
      ) : files.length === 0 ? (
        <div className={styles.inlineLoading}>
          {t('library.page.artistFiles.noFiles', { defaultValue: 'No files found.' })}
        </div>
      ) : (
        <>
          <div className={styles.fileTableWrap}>
            <table className={`${styles.trackTable} ${styles.fileManagerTable}`}>
              <thead>
                <tr>
                  <th>
                    <input
                      type="checkbox"
                      aria-label={t('library.page.artistFiles.selectAllOnPage', {
                        defaultValue: 'Select all files on this page',
                      })}
                      checked={allOnPageSelected}
                      onChange={toggleAllOnPage}
                    />
                    <span className={styles.fileTableSelectionLabel}>
                      {t('library.page.artistFiles.selectAllOnPage', {
                        defaultValue: 'Select all files on this page',
                      })}
                    </span>
                  </th>
                  <th>{t('library.page.artistFiles.colTrack', { defaultValue: 'Track' })}</th>
                  <th>{t('library.page.artistFiles.colAlbum', { defaultValue: 'Album' })}</th>
                  <th>{t('library.page.artistFiles.colVersion', { defaultValue: 'Version' })}</th>
                  <th>{t('library.page.artistFiles.colQuality', { defaultValue: 'Quality' })}</th>
                  <th>{t('library.page.artistFiles.colSize', { defaultValue: 'Size' })}</th>
                  <th>{t('library.page.artistFiles.colState', { defaultValue: 'State' })}</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {groupedFiles.flatMap((group) =>
                  group.files.map((f, index) => (
                    <tr
                      key={f.file_id}
                      className={index === 0 ? styles.fileVersionGroupStart : undefined}
                    >
                      <td>
                        <input
                          type="checkbox"
                          checked={selected.has(f.file_id)}
                          aria-label={t('library.page.artistFiles.selectFile', {
                            defaultValue: 'Select file {{id}}: {{title}}',
                            id: f.file_id,
                            title:
                              f.track_title ||
                              t('library.page.artistFiles.untitled', { defaultValue: 'Untitled' }),
                          })}
                          onChange={() => toggle(f.file_id)}
                        />
                      </td>
                      {index === 0 ? (
                        <td rowSpan={group.files.length} className={styles.fileVersionTrack}>
                          {f.track_number != null ? `${f.track_number}. ` : ''}
                          {f.track_title ?? '—'}
                          <span className={styles.fileVersionCount}>
                            {t('library.page.artistFiles.versions', {
                              count: group.files.length,
                              defaultValue_one: '{{count}} version',
                              defaultValue_other: '{{count}} versions',
                            })}
                          </span>
                        </td>
                      ) : null}
                      {index === 0 ? (
                        <td
                          data-label={t('library.page.artistFiles.colAlbum', {
                            defaultValue: 'Album',
                          })}
                          rowSpan={group.files.length}
                          className={styles.qualityText}
                        >
                          {f.album_title ?? '—'}
                        </td>
                      ) : null}
                      <td>
                        <div className={styles.fileVersionBadges}>
                          <span
                            className={styles.fileRoleBadge}
                            data-role={f.file_role ?? 'master'}
                          >
                            {f.file_role ?? 'master'}
                          </span>
                          {f.is_primary ? (
                            <span className={styles.filePrimaryBadge}>
                              {f.primary_manual
                                ? t('library.page.artistFiles.primaryManual', {
                                    defaultValue: 'primary · manual',
                                  })
                                : t('library.page.artistFiles.primary', {
                                    defaultValue: 'primary',
                                  })}
                            </span>
                          ) : null}
                        </div>
                        <FilePathCellBody path={f.path} display={f.path.split(/[\\/]/).pop()} />
                      </td>
                      <td className={styles.qualityText}>{qualityText(f)}</td>
                      <td>{formatFileSize(f.size ?? 0)}</td>
                      <td className={styles.muted}>{f.file_state}</td>
                      <td className={styles.trackActions}>
                        {!f.is_primary && f.file_state === 'active' ? (
                          <button
                            type="button"
                            className={styles.toolButton}
                            data-requires-write=""
                            disabled={!canWrite || primaryMutation.isPending}
                            onClick={() =>
                              primaryMutation.mutate({ trackId: f.track_id, fileId: f.file_id })
                            }
                          >
                            {t('library.page.artistFiles.makePrimary', {
                              defaultValue: 'Make primary',
                            })}
                          </button>
                        ) : null}
                      </td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
          {pagination && pagination.total_pages > 1 ? (
            <div className={styles.pagination}>
              <button
                type="button"
                disabled={!pagination.has_prev}
                onClick={() => setPage((p) => p - 1)}
              >
                ←
              </button>
              <span>
                {t('library.page.artistFiles.pageOf', {
                  defaultValue: 'Page {{page}} of {{total}}',
                  page: pagination.page,
                  total: pagination.total_pages,
                })}
              </span>
              <button
                type="button"
                disabled={!pagination.has_next}
                onClick={() => setPage((p) => p + 1)}
              >
                →
              </button>
            </div>
          ) : null}
        </>
      )}
      <div className={styles.modalActions}>
        <span className={styles.modalActionsText}>
          {t('library.page.artistFiles.selectedCount', {
            defaultValue: '{{count}} selected',
            count: selected.size,
          })}
        </span>
        <button
          type="button"
          className={styles.btnDanger}
          data-requires-write=""
          disabled={selected.size === 0 || !canWrite}
          onClick={() => setConfirming(true)}
        >
          {t('library.page.artistFiles.deleteSelected', { defaultValue: 'Delete selected…' })}
        </button>
      </div>
      {confirming ? (
        <FilesDeleteConfirm
          entity="artists"
          eid={artistId}
          fileIds={[...selected]}
          onDone={() => {
            setSelected(new Set());
            setConfirming(false);
            void queryClient.invalidateQueries({
              queryKey: LIBRARY_V2_QUERY_KEY,
            });
          }}
          onCancel={() => setConfirming(false)}
        />
      ) : null}
    </>
  );
}

/** Shared §52.11 dialog used by Manage Tracks and artist/album shortcuts. */
function FilesDeleteConfirm({
  entity,
  eid,
  fileIds,
  onDone,
  onCancel,
}: {
  entity: 'artists' | 'albums';
  eid: number;
  fileIds: number[];
  onDone: () => void;
  onCancel: () => void;
}) {
  return (
    <UnifiedFileRemovalDialog
      entity={entity}
      eid={eid}
      fileIds={fileIds}
      onDone={onDone}
      onCancel={onCancel}
    />
  );
}

function middleEllipsis(path: string, max = 76): string {
  if (path.length <= max) return path;
  const side = Math.floor((max - 1) / 2);
  return `${path.slice(0, side)}…${path.slice(-side)}`;
}

const SERVER_NAMES: Record<string, string> = {
  plex: 'Plex',
  jellyfin: 'Jellyfin',
  navidrome: 'Navidrome',
  emby: 'Emby',
};

/** A media-server artist removed from the database only comes back on that
 *  server's next sync, files and all (3.6.1 said so after the delete; this
 *  says it before you confirm). */
export function returnsOnRescanNotice(name: string, servers: string[]): string {
  const named = servers.map((s) => SERVER_NAMES[s.toLowerCase()] ?? s);
  const who =
    name || i18nT('library.page.rescanNotice.thisArtist', { defaultValue: 'This artist' });
  const tail = i18nT('library.page.rescanNotice.tail', {
    defaultValue: ' To keep it out, remove it there too, or choose Delete files.',
  });
  if (named.length > 1) {
    const list = i18nT('library.page.rescanNotice.list', {
      defaultValue: '{{first}} and {{last}}',
      first: named.slice(0, -1).join(', '),
      last: named[named.length - 1],
    });
    return i18nT('library.page.rescanNotice.multi', {
      defaultValue:
        '{{who}} is in your {{list}} libraries, so their next sync adds it back.{{tail}}',
      who,
      list,
      tail,
    });
  }
  const server =
    named[0] || i18nT('library.page.rescanNotice.mediaServer', { defaultValue: 'media server' });
  return i18nT('library.page.rescanNotice.single', {
    defaultValue:
      '{{who}} is in your {{server}} library, so the next {{server}} sync adds it back.{{tail}}',
    who,
    server,
    tail,
  });
}

export function UnifiedFileRemovalDialog({
  entity,
  eid,
  fileIds,
  title,
  removeWholeEntity = false,
  onDone,
  onCancel,
}: {
  entity: 'artists' | 'albums';
  eid: number;
  fileIds?: number[];
  title?: string;
  removeWholeEntity?: boolean;
  onDone: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [mode, setMode] = useState<'database_only' | 'permanent'>('database_only');
  const [confirmed, setConfirmed] = useState(false);
  const [noRedownload, setNoRedownload] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [revealedPaths, setRevealedPaths] = useState<Set<string>>(() => new Set());
  const entityImpact = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'delete-preview', entity, eid],
    queryFn: () => fetchLibraryV2ArtistDeletePreview(eid),
    enabled: removeWholeEntity && entity === 'artists',
  });
  const preview = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'file-delete-preview', entity, eid, fileIds],
    queryFn: () => fetchLibraryV2FileDeletePreview(entity, eid, fileIds),
  });
  const physical = preview.data;
  const trackCount = new Set((physical?.files ?? []).flatMap((file) => file.track_ids ?? [])).size;
  const physicalReady = Boolean(
    physical &&
    physical.file_count > 0 &&
    physical.unsafe_count === 0 &&
    !physical.shared_reference_count,
  );
  const canExecute = Boolean(
    physical && !busy && (mode === 'database_only' || (physicalReady && confirmed)),
  );

  async function execute() {
    if (!physical) return;
    setBusy(true);
    setError(null);
    try {
      if (mode === 'database_only') {
        if (physical.file_count > 0) {
          await removeLibraryV2FileRecords(entity, eid, fileIds, noRedownload);
        }
        if (removeWholeEntity) {
          await deleteLibraryV2Entity(entity, eid);
        }
      } else {
        const operation = await deleteLibraryV2Files(
          entity,
          eid,
          physical.preview_token,
          fileIds,
          noRedownload,
        );
        if (operation.status !== 'completed') {
          throw new Error(
            t('library.page.removeDialog.deleteStatusFailed', {
              defaultValue: 'Deleting the files {{status}}; the library entry was kept for review.',
              status: operation.status,
            }),
          );
        }
        if (removeWholeEntity) {
          await deleteLibraryV2Entity(entity, eid);
        }
      }
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      // #2194: kept apart from the key above, so a removal has to say so: the
      // "to rename" count still held the removed files
      void queryClient.invalidateQueries({ queryKey: RENAME_CHECK_QUERY_KEY });
      onDone();
    } catch (caught) {
      setError(
        mutationErrorMessage(
          caught,
          t('library.page.removeDialog.removalFailed', { defaultValue: 'File removal failed' }),
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  const heading = removeWholeEntity
    ? entity === 'artists'
      ? t('library.page.removeDialog.headingRemoveArtist', { defaultValue: 'Remove artist' })
      : t('library.page.removeDialog.headingRemoveAlbum', { defaultValue: 'Remove album' })
    : t('library.page.removeDialog.headingRemoveFiles', {
        defaultValue: 'Remove selected files',
      });
  const subject =
    title ||
    physical?.title ||
    t('library.page.removeDialog.selectedFiles', {
      defaultValue: '{{count}} selected files',
      count: fileIds?.length ?? 0,
    });

  return (
    <ModalShell title={heading} className={styles.fileRemovalDialog} onClose={onCancel}>
      <p>
        {t('library.page.removeDialog.chooseLead', {
          defaultValue: 'Choose what should happen to ',
        })}
        <strong>{subject}</strong>
        {t('library.page.removeDialog.chooseTail', {
          defaultValue:
            '. Wishlisted tracks that lose their file are downloaded again unless you tick "Don\'t download again".',
        })}
      </p>
      {preview.isLoading ? (
        <p className={styles.muted}>
          {t('library.page.removeDialog.buildingSummary', {
            defaultValue: 'Building file summary…',
          })}
        </p>
      ) : null}
      {preview.isError ? (
        <div className={styles.mutationError} role="alert">
          {mutationErrorMessage(
            preview.error,
            t('library.page.removeDialog.summaryFailed', {
              defaultValue: 'File summary could not be loaded',
            }),
          )}
        </div>
      ) : null}
      {physical ? (
        <>
          <div className={styles.fileRemovalSummary}>
            <span>
              <strong>{trackCount}</strong>
              {removeWholeEntity
                ? t('library.page.removeDialog.fileLinkedTracks', {
                    defaultValue: ' file-linked tracks',
                  })
                : t('library.page.removeDialog.tracks', { defaultValue: ' tracks' })}
            </span>
            <span>
              <strong>{physical.file_count}</strong>{' '}
              {t('library.page.removeDialog.files', { defaultValue: 'files' })}
            </span>
            <span>
              <strong>{formatFileSize(physical.total_size)}</strong>{' '}
              {t('library.page.removeDialog.total', { defaultValue: 'total' })}
            </span>
          </div>
          {physical.files.length > 0 ? (
            <details className={styles.fileRemovalPaths}>
              <summary>
                {t('library.page.removeDialog.reviewPaths', {
                  defaultValue: 'Review paths ({{count}})',
                  count: physical.files.length,
                })}
              </summary>
              <ul className={styles.fileDeleteList}>
                {physical.files.map((file) => {
                  const path =
                    file.path ??
                    file.stored_paths[0] ??
                    t('library.page.removeDialog.unresolvedFile', {
                      defaultValue: 'Unresolved file',
                    });
                  const pathRevealed = revealedPaths.has(path);
                  return (
                    <li key={path || file.file_ids.join('-')}>
                      <span className={styles.fileRemovalPathRow}>
                        <span
                          className={pathRevealed ? styles.fileRemovalPathRevealed : undefined}
                          title={path}
                        >
                          {pathRevealed ? path : middleEllipsis(path)}
                        </span>
                        <button
                          type="button"
                          className={styles.pathCopyButton}
                          title={
                            pathRevealed
                              ? t('library.page.removeDialog.collapsePath', {
                                  defaultValue: 'Collapse full path',
                                })
                              : t('library.page.removeDialog.revealPath', {
                                  defaultValue: 'Reveal full path',
                                })
                          }
                          aria-label={
                            pathRevealed
                              ? t('library.page.removeDialog.collapsePath', {
                                  defaultValue: 'Collapse full path',
                                })
                              : t('library.page.removeDialog.revealPath', {
                                  defaultValue: 'Reveal full path',
                                })
                          }
                          onClick={() =>
                            setRevealedPaths((current) => {
                              const next = new Set(current);
                              if (next.has(path)) next.delete(path);
                              else next.add(path);
                              return next;
                            })
                          }
                        >
                          {pathRevealed
                            ? t('library.page.removeDialog.hide', { defaultValue: 'Hide' })
                            : t('library.page.removeDialog.reveal', { defaultValue: 'Reveal' })}
                        </button>
                        <button
                          type="button"
                          className={styles.pathCopyButton}
                          title={t('library.page.removeDialog.copyPath', {
                            defaultValue: 'Copy full path',
                          })}
                          aria-label={t('library.page.removeDialog.copyPath', {
                            defaultValue: 'Copy full path',
                          })}
                          onClick={() => void navigator.clipboard?.writeText(path)}
                        >
                          {t('library.page.manualMatch.copy', { defaultValue: 'Copy' })}
                        </button>
                      </span>
                      <small>
                        {file.album_title ? `${file.album_title} · ` : ''}
                        {formatFileSize(file.size ?? 0)}
                        {!file.deletable
                          ? ` · ${t('library.page.removeDialog.deleteBlocked', {
                              defaultValue: 'permanent delete blocked: {{reason}}',
                              reason:
                                file.reason === 'shared_file_references'
                                  ? t('library.page.removeDialog.blockedShared', {
                                      defaultValue: 'also used by unselected tracks',
                                    })
                                  : file.reason,
                            })}`
                          : ''}
                      </small>
                    </li>
                  );
                })}
              </ul>
            </details>
          ) : (
            <p className={styles.muted}>
              {t('library.page.removeDialog.noLinkedFiles', {
                defaultValue: 'No linked files remain. Database removal is still safe.',
              })}
            </p>
          )}
        </>
      ) : null}
      {entityImpact.data ? (
        <p className={styles.muted}>
          {t('library.page.removeDialog.entityImpact', {
            defaultValue: 'Removing the artist also removes {{albums}} and {{tracks}}.',
            albums: t('library.page.removeDialog.ownedReleases', {
              count: entityImpact.data.albums,
              defaultValue_one: '{{count}} owned release',
              defaultValue_other: '{{count}} owned releases',
            }),
            tracks: t('library.page.removeDialog.catalogTracks', {
              count: entityImpact.data.tracks,
              defaultValue_one: '{{count}} catalog track',
              defaultValue_other: '{{count}} catalog tracks',
            }),
          })}
          {entityImpact.data.detached_albums > 0
            ? ` ${t('library.page.removeDialog.detachedAlbums', {
                count: entityImpact.data.detached_albums,
                defaultValue_one: '{{count}} featured appearance stays in the library.',
                defaultValue_other: '{{count}} featured appearances stay in the library.',
              })}`
            : ''}
        </p>
      ) : null}
      {entityImpact.data?.returns_on_rescan && mode === 'database_only' ? (
        <div className={styles.mutedNotice} role="note">
          {returnsOnRescanNotice(entityImpact.data.artist, entityImpact.data.media_servers ?? [])}
        </div>
      ) : null}

      <div className={styles.fileRemovalChoices}>
        <label
          className={`${styles.fileRemovalChoice} ${
            mode === 'database_only' ? styles.fileRemovalChoiceActive : ''
          }`}
        >
          <input
            type="radio"
            name="file-removal-mode"
            checked={mode === 'database_only'}
            onChange={() => {
              setMode('database_only');
              setConfirmed(false);
            }}
          />
          <span>
            <strong>
              {t('library.page.removeDialog.removeDbOnly', {
                defaultValue: 'Remove from library database only',
              })}
            </strong>
            <small>
              {t('library.page.removeDialog.removeDbOnlyHint', {
                defaultValue: 'Keep every physical file on disk.',
              })}
            </small>
          </span>
        </label>
        <label
          className={`${styles.fileRemovalChoice} ${
            mode === 'permanent' ? styles.fileRemovalChoiceDanger : ''
          }`}
        >
          <input
            type="radio"
            name="file-removal-mode"
            checked={mode === 'permanent'}
            disabled={!physicalReady}
            onChange={() => setMode('permanent')}
          />
          <span>
            <strong>
              {t('library.page.removeDialog.deleteFiles', { defaultValue: 'Delete files' })}
            </strong>
            <small>
              {t('library.page.removeDialog.permanentHint', {
                defaultValue:
                  'Remove the library records and move the files to the deleted-files folder, where they can be restored until it is emptied.',
              })}
            </small>
          </span>
        </label>
      </div>
      {physical?.shared_reference_count ? (
        <p role="alert" className={styles.mutationError}>
          {t('library.page.removeDialog.sharedWarning', {
            defaultValue:
              'These files are also used by tracks you have not selected. Select all references to delete the files, or remove only the selected database references.',
          })}
        </p>
      ) : null}
      {physical && physical.unsafe_count > 0 ? (
        <div className={styles.mutationError} role="alert">
          {t('library.page.removeDialog.unsafeBlocked', {
            count: physical.unsafe_count,
            defaultValue_one:
              'Deleting is blocked for {{count}} file that is outside your library folders, or whose storage is not reachable right now. Check Settings → Music Library Paths, or use database-only removal.',
            defaultValue_other:
              'Deleting is blocked for {{count}} files that are outside your library folders, or whose storage is not reachable right now. Check Settings → Music Library Paths, or use database-only removal.',
          })}
        </div>
      ) : null}
      {physical && (physical.missing_count ?? 0) > 0 ? (
        <div className={styles.mutedNotice}>
          {t('library.page.removeDialog.missingGone', {
            count: physical.missing_count,
            defaultValue_one:
              '{{count}} file is already gone from disk — its entry will be removed with the rest.',
            defaultValue_other:
              '{{count}} files are already gone from disk — their entries will be removed with the rest.',
          })}
        </div>
      ) : null}
      <label className={styles.fileDeleteConfirm}>
        <input
          type="checkbox"
          checked={noRedownload}
          disabled={busy}
          onChange={(event) => setNoRedownload(event.target.checked)}
        />
        {t('library.page.removeDialog.noRedownload', {
          defaultValue: "Don't download again (unmonitor what is removed)",
        })}
      </label>
      {mode === 'permanent' ? (
        <label className={styles.fileDeleteConfirm}>
          <input
            type="checkbox"
            checked={confirmed}
            disabled={!physicalReady || busy}
            onChange={(event) => setConfirmed(event.target.checked)}
          />
          {t('library.page.removeDialog.understand', {
            defaultValue: 'I understand this removes the selected files from the library folders.',
          })}
        </label>
      ) : null}
      {error ? (
        <div className={styles.mutationError} role="alert">
          {error}
        </div>
      ) : null}
      <div className={styles.modalActions}>
        <button type="button" className={styles.btnGhost} disabled={busy} onClick={onCancel}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          type="button"
          className={mode === 'permanent' ? styles.btnDanger : styles.btnPrimary}
          disabled={!canExecute}
          onClick={() => void execute()}
        >
          {busy
            ? t('library.page.removeDialog.working', { defaultValue: 'Working…' })
            : mode === 'permanent'
              ? t('library.page.removeDialog.deleteFiles', { defaultValue: 'Delete files' })
              : t('library.page.removeDialog.removeDb', {
                  defaultValue: 'Remove from library database',
                })}
        </button>
      </div>
    </ModalShell>
  );
}

// --- page root ---------------------------------------------------------------

export function LibraryV2Page() {
  const { t } = useTranslation();
  useReactPageShell('library');
  useLibraryChanged();
  useMaintenanceChanged();
  const search = Route.useSearch();
  const enabledQuery = useQuery(libraryV2EnabledQueryOptions());

  if (enabledQuery.isError) {
    return (
      <div className={styles.page}>
        <div className={styles.emptyState} role="alert">
          <h2>
            {t('library.page.libraryV2Page.availabilityUnverified', {
              defaultValue: 'Library availability could not be verified',
            })}
          </h2>
          <p>
            {mutationErrorMessage(
              enabledQuery.error,
              t('library.page.libraryV2Page.availabilityCheckFailed', {
                defaultValue: 'The availability check failed.',
              }),
            )}
          </p>
          <button type="button" onClick={() => void enabledQuery.refetch()}>
            {t('library.page.queryFailure.tryAgain', { defaultValue: 'Try again' })}
          </button>
        </div>
      </div>
    );
  }

  if (enabledQuery.data?.enabled === false) {
    return (
      <div className={styles.page}>
        <div className={styles.emptyState}>
          <h2>
            {t('library.page.libraryV2Page.unavailable', {
              defaultValue: 'Library is unavailable',
            })}
          </h2>
          <p>
            {t('library.page.libraryV2Page.unavailableHint', {
              defaultValue:
                'This profile does not have Library access, or the server is still starting.',
            })}
          </p>
        </div>
      </div>
    );
  }

  const canWrite = enabledQuery.data?.canWrite === true;
  const canWish = enabledQuery.data?.canWish === true;
  const canDownload = enabledQuery.data?.canDownload === true;
  const canGrab = enabledQuery.data?.canGrab === true;
  const canWatch = enabledQuery.data?.canWatch === true;
  const canTag = enabledQuery.data?.canTag === true;

  return (
    <LibraryV2CanWriteContext.Provider value={canWrite}>
      <LibraryV2CanWishContext.Provider value={canWish}>
        <LibraryV2CanWatchContext.Provider value={canWatch}>
          <LibraryV2CanTagContext.Provider value={canTag}>
            <LibraryV2CanDownloadContext.Provider value={canDownload}>
              <LibraryV2CanGrabContext.Provider value={canGrab}>
                {/* no box of its own: it only tells mobile.css this page sizes its own buttons */}
                <div className={styles.libraryRoot} data-library-v2="">
                  <MirrorStatusBanner />
                  {!canWrite ? <LibraryAccessNote canWish={canWish} /> : null}
                  {search.album ? (
                    <AlbumDetailView albumId={search.album} />
                  ) : search.artist ? (
                    <ArtistDetailView artistId={search.artist} />
                  ) : providerArtist(search.discover) ? (
                    <ProviderArtistView
                      {...(providerArtist(search.discover) as {
                        source: string;
                        providerId: string;
                      })}
                      name={search.discoverName ?? ''}
                    />
                  ) : search.section === 'wanted' ? (
                    <WantedIndexView />
                  ) : search.section === 'songs' ? (
                    <SongIndexView />
                  ) : search.section === 'albums' ? (
                    <AlbumIndexView />
                  ) : (
                    <ArtistIndexView />
                  )}
                </div>
              </LibraryV2CanGrabContext.Provider>
            </LibraryV2CanDownloadContext.Provider>
          </LibraryV2CanTagContext.Provider>
        </LibraryV2CanWatchContext.Provider>
      </LibraryV2CanWishContext.Provider>
    </LibraryV2CanWriteContext.Provider>
  );
}

/** what a member may do here, in one line. a profile that asks first wishes
 *  and an admin approves; it isn't told it can search (#2173). */
function LibraryAccessNote({ canWish }: { canWish: boolean }) {
  const { t } = useTranslation();
  const canSearch = useLibraryV2CanSearch();
  return (
    <div className={styles.accessNote} role="note">
      {!canWish
        ? t('library.page.libraryAccessNote.readOnly', {
            defaultValue: 'Read-only: library changes require the admin profile.',
          })
        : canSearch
          ? t('library.page.libraryAccessNote.watchlistWishlistSearch', {
              defaultValue:
                'Your library: you can use your Watchlist and Wishlist and search here; other changes are up to the admin.',
            })
          : t('library.page.libraryAccessNote.wishlistApproval', {
              defaultValue:
                'Your library: add what you want to your Wishlist and an admin approves it. Other changes are up to the admin.',
            })}
    </div>
  );
}

/** Split-brain guard (audit P0-04): monitor changes mirror into the legacy
 *  wishlist through a transactional outbox. When ops are stuck or failed,
 *  say so — the UI must not show "monitored" while the pipeline never
 *  learned about it. */
export function MirrorStatusBanner() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const statusQuery = useQuery(libraryV2MirrorStatusQueryOptions());
  const retry = useMutation({
    mutationFn: () => {
      if (!canWrite) {
        throw new Error(
          t('library.page.mirrorStatusBanner.adminRequired', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      }
      return retryLibraryV2Mirror();
    },
    onSettled: () =>
      queryClient.invalidateQueries({
        queryKey: [...LIBRARY_V2_QUERY_KEY, 'mirror-status'],
      }),
  });
  const s = statusQuery.data;
  if (!s || (s.pending === 0 && s.failed === 0)) return null;
  const label =
    s.failed > 0
      ? t('library.page.mirrorStatusBanner.failed', {
          count: s.failed,
          defaultValue_one:
            '{{count}} wishlist sync operation failed, so the Wishlist shown here may not match what the pipeline searches.',
          defaultValue_other:
            '{{count}} wishlist sync operations failed, so the Wishlist shown here may not match what the pipeline searches.',
        })
      : t('library.page.mirrorStatusBanner.pending', {
          count: s.pending,
          defaultValue_one: '{{count}} wishlist sync operation pending…',
          defaultValue_other: '{{count}} wishlist sync operations pending…',
        });
  return (
    <StatusNotice tone={s.failed > 0 ? 'err' : 'busy'} text={label}>
      {retry.isError ? (
        <span className={styles.mirrorRetryError} role="alert">
          {mutationErrorMessage(
            retry.error,
            t('library.page.mirrorStatusBanner.retryFailed', {
              defaultValue: 'Mirror retry failed',
            }),
          )}
        </span>
      ) : null}
      {canWrite ? (
        <button
          type="button"
          className={styles.grabBannerClose}
          disabled={retry.isPending}
          onClick={() => retry.mutate()}
        >
          {retry.isPending
            ? t('library.page.mirrorStatusBanner.retrying', { defaultValue: 'Retrying…' })
            : retry.isError
              ? t('library.page.mirrorStatusBanner.retryAgain', { defaultValue: 'Retry again' })
              : t('common.action.retry', { defaultValue: 'Retry' })}
        </button>
      ) : null}
    </StatusNotice>
  );
}

// --- artist overview ---------------------------------------------------------

/**
 * The "you have tracks nobody could identify" strip (#1202).
 *
 * A file that imports with unreadable tags gets parked under a made-up
 * "Unknown Artist" as its own one-track album. Re-identify could always re-file
 * it, but it lives on an artist page, which is the last place you would look
 * for a track whose missing field IS the artist. So the library says so out
 * loud and links straight there.
 *
 * Renders nothing at all when the count is 0 or the query failed. A banner that
 * says "0 tracks" or "could not load" is worse than no banner.
 *
 * The link goes to the Library-v2 artist view (`?artist=<id>`), not upstream's
 * `/artist-detail/library/<id>` — that page does not exist on this branch, and
 * the id it would carry is a v2 id either way.
 */
function UnmatchedImportsBanner() {
  const { t } = useTranslation();
  // matching an import is the admin's work, and the summary counts every
  // library: a profile would be sent to files it cannot touch (#1199)
  const canWrite = useLibraryV2CanWrite();
  const { data } = useQuery({
    ...libraryV2UnmatchedQueryOptions(),
    retry: false,
    enabled: canWrite,
  });
  // the review, and the search it steps aside for: two dialogs never stack
  const [reviewing, setReviewing] = useState(false);
  const [identifying, setIdentifying] = useState<LibraryV2UnmatchedTrack | null>(null);
  const queryClient = useQueryClient();
  const count = data?.count ?? 0;
  const ready = Math.min(data?.ready ?? 0, count);
  if (count <= 0 && !identifying && !reviewing) return null;

  return (
    <>
      {count > 0 ? (
        <div className="library-unmatched-banner" role="status">
          <span className="library-unmatched-icon" aria-hidden="true">
            ?
          </span>
          <div className="library-unmatched-text">
            <strong>
              {t('library.page.unmatchedImportsBanner.needsMatch', {
                count,
                defaultValue_one: '{{count}} track needs a match',
                defaultValue_other: '{{count}} tracks need a match',
              })}
            </strong>
            <span>
              {ready > 0
                ? ready === count
                  ? count === 1
                    ? t('library.page.unmatchedImportsBanner.readyOne', {
                        defaultValue:
                          'It has a strong match ready, found by listening to the audio.',
                      })
                    : t('library.page.unmatchedImportsBanner.readyAll', {
                        defaultValue:
                          'All have a strong match ready, found by listening to the audio.',
                      })
                  : t('library.page.unmatchedImportsBanner.readySome', {
                      count: ready,
                      defaultValue_one:
                        '{{count}} has a strong match ready, found by listening to the audio.',
                      defaultValue_other:
                        '{{count}} have a strong match ready, found by listening to the audio.',
                    })
                : t('library.page.unmatchedImportsBanner.listening', {
                    count,
                    defaultValue_one:
                      'SoulSync couldn’t tell what it is from the tags, so it’s listening to the audio to find out.',
                    defaultValue_other:
                      'SoulSync couldn’t tell what they are from the tags, so it’s listening to the audio to find out.',
                  })}
            </span>
          </div>
          <button
            type="button"
            className="library-unmatched-btn"
            onClick={() => setReviewing(true)}
          >
            {t('library.page.unmatchedImportsBanner.review', { defaultValue: 'Review' })}
          </button>
        </div>
      ) : null}
      {reviewing ? (
        <UnmatchedReviewModal
          onClose={() => {
            setReviewing(false);
            // what was accepted or removed changes the banner's counts
            void queryClient.invalidateQueries({
              queryKey: [...LIBRARY_V2_QUERY_KEY, 'unmatched'],
            });
          }}
          onFindMatch={(track) => {
            setReviewing(false);
            setIdentifying(track);
          }}
        />
      ) : null}
      {identifying ? (
        <ReidentifyModal
          trackId={identifying.track_id}
          trackTitle={identifying.guess.title || identifying.title}
          artistName={identifying.guess.artist ?? ''}
          albumTitle={identifying.guess.album ?? ''}
          imageUrl=""
          initialQuery={identifying.guess.query}
          onApplied={(message) => {
            window.showToast?.(message, 'success');
            void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
          }}
          onClose={() => {
            setIdentifying(null);
            setReviewing(true);
          }}
        />
      ) : null}
    </>
  );
}

/** #2548: the server's list page; a page that arrives as you scroll fades in
 *  from its own first card instead of waiting out the whole stagger */
const LIST_PAGE_SIZE = 75;

/** #2108: the grids' card sizes; base is what their css picks on a desktop */
const ARTIST_CARD_SIZES: CardSizeRange = { min: 130, max: 360, base: 200 };
const ALBUM_CARD_SIZES: CardSizeRange = { min: 110, max: 320, base: 160 };

function ArtistIndexView() {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const navigate = useNavigate();
  const canWrite = useLibraryV2CanWrite();
  const canWish = useLibraryV2CanWish();
  const canSearch = useLibraryV2CanSearch();
  const canWatch = useLibraryV2CanWatch();
  // #2209: picking artists is for the bar's actions; with none of them
  // there is nothing to pick for
  const canPick = canWrite || canWatch || canSearch;
  // Debounce the filter box: navigating per keystroke fires a request each key.
  const artistFilter = useUrlSyncedFilter(
    search.q,
    (value) => void navigate({ search: (prev) => ({ ...prev, q: value, page: 1 }), replace: true }),
  );

  // Only fetched for the table view (D6) — the card grid doesn't use either.
  const isTableView = search.view === 'table';
  const profilesQuery = useQuery({
    ...libraryV2QualityProfilesQueryOptions(),
    enabled: isTableView,
  });
  const prefsQuery = useQuery({
    ...libraryV2UiPreferencesQueryOptions(),
    enabled: isTableView,
  });
  const profileNameById = new Map((profilesQuery.data ?? []).map((p) => [p.id, p.name]));
  const artistTableColumns = prefsQuery.data?.artist_table.columns ?? {
    quality_profile: false,
    genres: false,
    added: false,
    size: false,
  };
  const artistColumnOrder = mergeColumnOrder<keyof LibraryV2ArtistTableColumns>(
    prefsQuery.data?.artist_table.column_order,
    ['quality_profile', 'genres', 'added', 'size'],
  );

  // rev25-06/rev25-11: the size roll-up is requested explicitly by whichever
  // view can actually render it, not derived from the preference server-side
  // — so toggling the column is part of the query key and refetches, instead
  // of rendering "—" from an already-cached total_size_bytes: 0 payload.
  // #2548: no page numbers, the next page loads as the list nears its end
  const artistsQuery = useInfiniteQuery(
    libraryV2ArtistsListQueryOptions({
      q: search.q,
      sort: search.sort,
      monitored: search.monitored,
      includeSize: isTableView && Boolean(artistTableColumns.size),
      letter: search.letter,
      source: search.source,
      quality: search.quality,
      review: search.review,
      dir: search.dir,
      completion: search.completion,
      missingMin: search.missingMin,
      missingMax: search.missingMax,
      pctMin: search.pctMin,
      pctMax: search.pctMax,
      credit: search.credit,
    }),
  );

  const artists = useMemo(
    () => flattenUnique(artistsQuery.data?.pages, (p) => p.artists, (a) => a.id),
    [artistsQuery.data],
  );
  // #2109: pick several artists, run one action on them all. shift-click
  // ranges follow the list's order
  const pageOrder = useMemo(() => artists.map((a) => a.id), [artists]);
  const selection = useArtistSelection(pageOrder);
  // #2108: each grid keeps its own card size, through a trip to the table
  const [cardSize, setCardSize] = useCardSize(
    'soulsync:library-card-size:artists',
    ARTIST_CARD_SIZES,
  );
  // #2107: the overview is optional and stays how you left it
  const [overviewOpen, setOverviewOpen] = useOverviewOpen();
  // #2107: the next plain visit to the Library opens this list the same way
  const profileId = useProfile()?.profileId;
  useEffect(() => {
    rememberIndex(profileId, search);
  }, [profileId, search]);
  // ...and the trip to an artist and back lands where you were
  const scrollAnchor = useIndexScrollMemory(
    JSON.stringify([search.view, search.sort, search.dir, search.q]),
    !artistsQuery.isLoading && artists.length > 0,
  );
  const pagination = artistsQuery.data?.pages[0]?.pagination;
  // a later page or a refresh failing keeps the list; only nothing to show is an error
  const listFailed = artistsQuery.isError && !artistsQuery.data;
  // a window with no rows but more pages either side is still loading them
  const morePages = artistsQuery.hasNextPage || artistsQuery.hasPreviousPage;
  const artistRange = windowRange(
    artistsQuery.data?.pageParams[0] as number | undefined,
    pagination?.limit ?? LIST_PAGE_SIZE,
    artists.length,
  );
  const hasActiveArtistFilters =
    Boolean(search.q.trim()) ||
    search.monitored !== 'all' ||
    search.letter !== 'all' ||
    Boolean(search.source) ||
    search.quality === 'upgradable' ||
    Boolean(search.review) ||
    Boolean(search.completion) ||
    search.missingMin !== undefined ||
    search.missingMax !== undefined ||
    search.pctMin !== undefined ||
    search.pctMax !== undefined ||
    Boolean(search.credit);
  const hasNoArtistResults =
    !artistsQuery.isLoading &&
    !listFailed &&
    !morePages &&
    artists.length === 0 &&
    (hasActiveArtistFilters || (pagination?.total_count ?? 0) > 0);
  // iss29-C03: a FAILED fetch is not an empty library. `retry: 1` means that
  // after the retry `isLoading` is false and `data` undefined, which used to
  // render "Your library is empty — Import library" to a user with 900 artists
  // and offer them a full re-import. `AlbumDetailView` already reads `isError`;
  // this was the inconsistency, not the house style.
  // review 5 R5-L-2: empty means the library has no artists at all. a filter
  // (watched, letter, source, could be better) with no hits, or a page past
  // the end, is "no artists match", not "import your library"
  const isEmpty =
    !artistsQuery.isLoading &&
    !listFailed &&
    !morePages &&
    artists.length === 0 &&
    !hasActiveArtistFilters &&
    (pagination?.total_count ?? 0) === 0;

  // showLibraryDownloadsSection (shared-helpers.js) renders the per-artist
  // download bubbles on the library page. It is bound to `artistDownloadBubbles`
  // — module state in core.js, fed by download events, not by page load — so it
  // cannot move in here. It appends into this host, which is rendered with NO
  // React children so the vanilla function owns the subtree outright and React
  // never reconciles it away. Kept from the vanilla library page that this page
  // replaced; tests/test_artist_bubble_hydrate_hardening.py guards the seam.
  const downloadsHost = useRef<HTMLDivElement>(null);
  useEffect(() => {
    window.showLibraryDownloadsSection?.();
  }, []);

  // #2548: a page dropped or added above the screen never moves what you see
  const pageRef = useRef<HTMLDivElement>(null);
  useKeepRowInPlace(pageRef, '[data-artist-id], tbody tr', artistsQuery.data?.pageParams[0]);

  return (
    <div className={styles.page} ref={pageRef}>
      <header className={`${styles.header} library-header`}>
        <div>
          <h1 className={styles.title}>
            {t('library.page.artistIndex.title', { defaultValue: 'Library' })}
          </h1>
          <p className={styles.subtitle}>
            {pagination
              ? hasActiveArtistFilters
                ? t('library.page.artistIndex.matchCount', {
                    count: pagination.total_count,
                    formatted: pagination.total_count.toLocaleString(),
                    defaultValue_one: '{{formatted}} match',
                    defaultValue_other: '{{formatted}} matches',
                  })
                : t('library.page.artistIndex.artistCount', {
                    count: pagination.total_count,
                    formatted: pagination.total_count.toLocaleString(),
                    defaultValue_one: '{{formatted}} artist',
                    defaultValue_other: '{{formatted}} artists',
                  })
              : t('library.page.artistIndex.subtitle', {
                  defaultValue: 'Browse your complete music collection',
                })}
          </p>
        </div>
        <div className={styles.headerActions}>
          <LibraryRadioButton />
          {canWrite ? <LibraryRecycleBinButton /> : null}
          <LibraryMoreMenu />
          <ImportButton
            hasArtists={
              artists.length > 0 || hasActiveArtistFilters || (pagination?.total_count ?? 0) > 0
            }
          />
        </div>
      </header>

      <UnmatchedImportsBanner />

      <div className={styles.toolbar}>
        <LibraryScopePicker />
        <LibrarySectionTabs />
        <LibrarySearchInput
          label={t('library.page.artistIndex.filterLabel', { defaultValue: 'Filter artists' })}
          id="library-search-input"
          placeholder={t('library.page.artistIndex.filterPlaceholder', {
            defaultValue: 'Filter artists…',
          })}
          value={artistFilter.value}
          onChange={artistFilter.onChange}
        />
        <ArtistSortControl />
        <LibraryFilterMenu />
        <div className={styles.viewToggle} id="library-view-toggle">
          <button
            type="button"
            className={search.view === 'cards' ? styles.viewActive : ''}
            onClick={() => void navigate({ search: (p) => ({ ...p, view: 'cards' }) })}
          >
            {t('library.page.artistIndex.cardsView', { defaultValue: 'Cards' })}
          </button>
          <button
            type="button"
            className={search.view === 'table' ? styles.viewActive : ''}
            onClick={() => void navigate({ search: (p) => ({ ...p, view: 'table' }) })}
          >
            {t('library.page.artistIndex.tableView', { defaultValue: 'Table' })}
          </button>
        </div>
        {isTableView ? (
          <ArtistTableOptionsMenu columns={artistTableColumns} columnOrder={artistColumnOrder} />
        ) : (
          <CardSizeSlider
            label={t('library.page.artistIndex.cardSize', { defaultValue: 'Artist card size' })}
            size={cardSize}
            range={ARTIST_CARD_SIZES}
            onChange={setCardSize}
          />
        )}
        <OverviewToggle open={overviewOpen} onToggle={() => setOverviewOpen(!overviewOpen)} />
      </div>

      {overviewOpen ? <LibraryOverview /> : null}

      <LibraryActiveFilters count={pagination?.total_count} />

      <ArtistBulkBar
        selection={selection}
        pageArtists={artists}
        totalMatching={pagination?.total_count ?? 0}
        canWrite={canWrite}
        canWish={canWish}
        canWatch={canWatch}
        canSearch={canSearch}
        filters={{
          q: search.q,
          sort: search.sort,
          monitored: search.monitored,
          letter: search.letter,
          source: search.source,
          quality: search.quality,
          review: search.review,
          dir: search.dir,
          completion: search.completion,
          missingMin: search.missingMin,
          missingMax: search.missingMax,
          pctMin: search.pctMin,
          pctMax: search.pctMax,
          credit: search.credit,
        }}
      />

      <LibraryAlphabetBar />

      <div ref={scrollAnchor} aria-hidden="true" />

      {/* Host for the vanilla download bubbles — see the note above. Sits
          directly above the artist list, where the vanilla page put it. */}
      <div ref={downloadsHost} data-library-downloads-host="" />

      <SongMatchesStrip />

      {/* #2548: the window's top dropped off as you scrolled; this brings it back */}
      {listFailed ? null : (
        <LoadMore
          query={artistsQuery}
          direction="previous"
          total={pagination?.total_count ?? artists.length}
          noun="artists"
          className={styles.pagination}
        />
      )}

      {artistsQuery.isLoading ? (
        <div className={styles.loading}>
          {t('library.page.artistIndex.loading', { defaultValue: 'Loading…' })}
        </div>
      ) : listFailed ? (
        // iss29-C03: say the list could not be loaded. Anything else here is a
        // statement about the user's library derived from a failed request.
        <div className={styles.emptyState}>
          <h2>
            {t('library.page.artistIndex.loadFailed', {
              defaultValue: 'Could not load your library',
            })}
          </h2>
          <p>
            {mutationErrorMessage(
              artistsQuery.error,
              t('library.page.artistIndex.loadFailedDetail', {
                defaultValue: 'The library list failed to load.',
              }),
            )}
          </p>
          <button type="button" onClick={() => void artistsQuery.refetch()}>
            {t('library.page.queryFailure.tryAgain', { defaultValue: 'Try again' })}
          </button>
        </div>
      ) : isEmpty ? (
        <LibraryEmptyState />
      ) : hasNoArtistResults ? (
        <div className={styles.emptyState}>
          <h2>
            {t('library.page.artistIndex.emptyFiltered', {
              defaultValue: 'No artists match this view',
            })}
          </h2>
          <p>
            {hasActiveArtistFilters
              ? t('library.page.artistIndex.emptyFilteredHint', {
                  defaultValue: 'Try a different name or reset the filters.',
                })
              : t('library.page.artistIndex.emptyNoArtists', {
                  defaultValue: 'There are no artists to show.',
                })}
          </p>
          <SongMatchesNote />
          <button
            type="button"
            className={styles.btnGhost}
            onClick={() => {
              artistFilter.onChange('');
              void navigate({
                search: (previous) => ({
                  ...previous,
                  q: '',
                  monitored: 'all' as const,
                  letter: 'all',
                  source: '',
                  quality: '' as const,
                  review: '' as const,
                  completion: '' as const,
                  missingMin: undefined,
                  missingMax: undefined,
                  pctMin: undefined,
                  pctMax: undefined,
                  credit: '' as const,
                  page: 1,
                }),
              });
            }}
          >
            {hasActiveArtistFilters
              ? t('library.page.artistIndex.resetFilters', { defaultValue: 'Reset filters' })
              : t('library.page.artistIndex.startOver', { defaultValue: 'Start over' })}
          </button>
          <LibrarySearchFallback noun="artists" />
        </div>
      ) : (
        <ShowMissingProvider>
          {search.view === 'table' ? (
            <ArtistTable
              artists={artists}
              columns={artistTableColumns}
              columnOrder={artistColumnOrder}
              profileNameById={profileNameById}
              selection={canPick ? selection : undefined}
            />
          ) : (
            <ArtistCards
              artists={artists}
              cardSize={cardSize}
              selection={canPick ? selection : undefined}
            />
          )}
        </ShowMissingProvider>
      )}

      {listFailed ? null : (
        <LoadMore
          query={artistsQuery}
          {...artistRange}
          total={pagination?.total_count ?? artists.length}
          noun="artists"
          className={styles.pagination}
        />
      )}
    </div>
  );
}

const ALBUM_SORT_LABELS: Record<LibraryV2AlbumSort, string> = {
  title: i18nT('library.page.albumSort.title', { defaultValue: 'Title' }),
  year_desc: i18nT('library.page.albumSort.newest', { defaultValue: 'Newest' }),
  year_asc: i18nT('library.page.albumSort.oldest', { defaultValue: 'Oldest' }),
  added: i18nT('library.page.albumSort.recentlyAdded', { defaultValue: 'Recently added' }),
};

/** The library by release (upstream's album browse, A07). A card opens the
 *  album; its artist name opens the artist. */
function AlbumIndexView() {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const navigate = useNavigate();
  // #2108: its own size: smaller artist cards and bigger covers can coexist
  const [albumCardSize, setAlbumCardSize] = useCardSize(
    'soulsync:library-card-size:albums',
    ALBUM_CARD_SIZES,
  );
  const openArtist = useOpenArtist();
  const canWrite = useLibraryV2CanWrite();
  const albumFilter = useUrlSyncedFilter(
    search.q,
    (value) => void navigate({ search: (prev) => ({ ...prev, q: value, page: 1 }), replace: true }),
  );
  // #2548: no page numbers, the next page loads as the list nears its end
  const albumsQuery = useInfiniteQuery(
    libraryV2AlbumsListQueryOptions({
      q: search.q,
      albumSort: search.albumSort,
      monitored: search.monitored,
      letter: search.letter,
      source: search.source,
      review: search.review,
      holiday: search.holiday,
    }),
  );
  const albums = useMemo(
    () => flattenUnique(albumsQuery.data?.pages, (p) => p.albums, (a) => a.id),
    [albumsQuery.data],
  );
  const pagination = albumsQuery.data?.pages[0]?.pagination;
  const listFailed = albumsQuery.isError && !albumsQuery.data;
  const morePages = albumsQuery.hasNextPage || albumsQuery.hasPreviousPage;
  const albumRange = windowRange(
    albumsQuery.data?.pageParams[0] as number | undefined,
    pagination?.limit ?? LIST_PAGE_SIZE,
    albums.length,
  );
  // the trip to an album and back lands where you were, as artists do
  const scrollAnchor = useIndexScrollMemory(
    JSON.stringify([
      'albums',
      search.albumSort,
      search.q,
      search.monitored,
      search.letter,
      search.source,
      search.review,
      search.holiday,
    ]),
    !albumsQuery.isLoading && albums.length > 0,
  );
  const filtered =
    Boolean(search.q.trim()) ||
    search.monitored !== 'all' ||
    search.letter !== 'all' ||
    Boolean(search.source) ||
    Boolean(search.review) ||
    Boolean(search.holiday);

  // #2548: a page dropped or added above the screen never moves what you see
  const pageRef = useRef<HTMLDivElement>(null);
  useKeepRowInPlace(pageRef, '[data-album-id]', albumsQuery.data?.pageParams[0]);

  return (
    <div className={styles.page} ref={pageRef}>
      <header className={`${styles.header} library-header`}>
        <div>
          <h1 className={styles.title}>
            {t('library.page.albumIndex.title', { defaultValue: 'Library' })}
          </h1>
          <p className={styles.subtitle}>
            {pagination
              ? filtered
                ? t('library.page.albumIndex.matchCount', {
                    count: pagination.total_count,
                    formatted: pagination.total_count.toLocaleString(),
                    defaultValue_one: '{{formatted}} match',
                    defaultValue_other: '{{formatted}} matches',
                  })
                : t('library.page.albumIndex.albumCount', {
                    count: pagination.total_count,
                    formatted: pagination.total_count.toLocaleString(),
                    defaultValue_one: '{{formatted}} album',
                    defaultValue_other: '{{formatted}} albums',
                  })
              : t('library.page.albumIndex.subtitle', {
                  defaultValue: 'Albums across all artists',
                })}
          </p>
        </div>
        <div className={styles.headerActions}>
          <LibraryRadioButton />
          {canWrite ? <LibraryRecycleBinButton /> : null}
        </div>
      </header>

      <div className={styles.toolbar}>
        <LibraryScopePicker />
        <LibrarySectionTabs />
        <LibrarySearchInput
          label={t('library.page.albumIndex.filterLabel', { defaultValue: 'Filter albums' })}
          id="library-search-input"
          placeholder={t('library.page.albumIndex.filterPlaceholder', {
            defaultValue: 'Filter albums or artists…',
          })}
          value={albumFilter.value}
          onChange={albumFilter.onChange}
        />
        <select
          aria-label={t('library.page.albumIndex.sortLabel', { defaultValue: 'Sort albums' })}
          className={styles.select}
          value={search.albumSort}
          onChange={(e) =>
            void navigate({
              search: (p) => ({ ...p, albumSort: e.target.value as LibraryV2AlbumSort, page: 1 }),
            })
          }
        >
          {(Object.keys(ALBUM_SORT_LABELS) as LibraryV2AlbumSort[]).map((value) => (
            <option key={value} value={value}>
              {ALBUM_SORT_LABELS[value]}
            </option>
          ))}
        </select>
        <LibraryFilterMenu albums />
        <CardSizeSlider
          label={t('library.page.albumIndex.cardSize', { defaultValue: 'Album card size' })}
          size={albumCardSize}
          range={ALBUM_CARD_SIZES}
          onChange={setAlbumCardSize}
        />
      </div>

      <LibraryActiveFilters albums count={pagination?.total_count} />

      <LibraryAlphabetBar />

      <div ref={scrollAnchor} aria-hidden="true" />

      <SongMatchesStrip />

      {listFailed ? null : (
        <LoadMore
          query={albumsQuery}
          direction="previous"
          total={pagination?.total_count ?? albums.length}
          noun="albums"
          className={styles.pagination}
        />
      )}

      {albumsQuery.isLoading ? (
        <div className={styles.loading}>
          {t('library.page.albumIndex.loading', { defaultValue: 'Loading albums…' })}
        </div>
      ) : listFailed ? (
        <div className={styles.emptyState}>
          <h2>
            {t('library.page.albumIndex.loadFailed', {
              defaultValue: 'Could not load your albums',
            })}
          </h2>
          <p>
            {mutationErrorMessage(
              albumsQuery.error,
              t('library.page.albumIndex.loadFailedDetail', {
                defaultValue: 'The album list failed to load.',
              }),
            )}
          </p>
          <button type="button" onClick={() => void albumsQuery.refetch()}>
            {t('library.page.queryFailure.tryAgain', { defaultValue: 'Try again' })}
          </button>
        </div>
      ) : albums.length === 0 && morePages ? null : albums.length === 0 ? (
        <div className={styles.emptyState}>
          <h2>
            {filtered
              ? t('library.page.albumIndex.emptyFiltered', {
                  defaultValue: 'No albums match this view',
                })
              : t('library.page.albumIndex.empty', { defaultValue: 'No albums yet' })}
          </h2>
          <SongMatchesNote />
          <LibrarySearchFallback noun="albums" />
        </div>
      ) : (
        <div
          className="library-artists-grid"
          id="library-albums-grid"
          style={cardGridStyle(albumCardSize)}
        >
          {albums.map((album, index) => (
            <AlbumListCard
              key={album.id}
              index={index % LIST_PAGE_SIZE}
              album={album}
              onOpen={() => void navigate({ search: (p) => ({ ...p, album: album.id }) })}
              onOpenArtist={openArtist}
            />
          ))}
        </div>
      )}

      {listFailed ? null : (
        <LoadMore
          query={albumsQuery}
          {...albumRange}
          total={pagination?.total_count ?? albums.length}
          noun="albums"
          className={styles.pagination}
        />
      )}
    </div>
  );
}

/** dev's card frame: the classes its css styles, the fade-in it animated with */
const CARD_FRAME = {
  position: 'relative',
  display: 'block',
  textDecoration: 'none',
  color: 'inherit',
} as const;

/** "123 tracks", or nothing for none */
function tracksLabel(count: number | undefined | null): string {
  if (!count) return '';
  return i18nT('library.page.albumListCard.tracksCount', {
    count,
    formatted: count.toLocaleString(),
    defaultValue_one: '{{formatted}} track',
    defaultValue_other: '{{formatted}} tracks',
  });
}

function AlbumListCard({
  album,
  index = 0,
  onOpen,
}: {
  album: LibraryV2AlbumListItem;
  index?: number;
  onOpen: () => void;
  onOpenArtist?: (artistId: number) => void;
}) {
  const { t } = useTranslation();
  // dev's album tile (it wears the artist card's classes), with the monitor
  // toggle on top. the open button and the toggle stay siblings, never nested
  return (
    <article
      className="library-artist-card library-album-card"
      data-album-id={String(album.id)}
      style={{
        ...CARD_FRAME,
        animation: cardFadeIn(index),
      }}
    >
      <button
        type="button"
        className={classic.open}
        aria-label={t('library.page.albumListCard.openAlbum', {
          title: album.title,
          defaultValue: 'Open {{title}}',
        })}
        onClick={onOpen}
      >
        <div className="library-artist-image">
          <Artwork
            src={album.image_url ?? ''}
            remote={album.remote_image_url}
            alt={album.title}
            className=""
            thumb
            fallback={
              <div className="library-artist-image-fallback" aria-label={album.title}>
                💿
              </div>
            }
          />
        </div>
        <div className="library-artist-info">
          <h3 className="library-artist-name" title={album.title}>
            {album.title}
          </h3>
          <div className="library-artist-stats">
            {album.artist_name ? (
              <span className="library-artist-stat">{album.artist_name}</span>
            ) : null}
            {album.year ? <span className="library-artist-stat">{album.year}</span> : null}
            {album.tracks_present ? (
              <span className="library-artist-stat">{tracksLabel(album.tracks_present)}</span>
            ) : null}
          </div>
        </div>
      </button>
      <ClassicCardBadges ids={album.provider_ids} entity="album" />
      <AlbumCardPlayButton album={album} className={`library-artist-play-btn ${classic.play}`} />
      <span className={`${styles.cardMonitor} ${classic.monitor}`}>
        <MonitorToggle entity="albums" id={album.id} monitored={album.monitored} />
      </span>
    </article>
  );
}

/** the page numbers to draw: the first, the last, two either side of the
 *  current one, and null for a gap ("1 … 6 7 8 9 10 … 42") */
export function pageWindow(page: number, total: number, around = 2): (number | null)[] {
  const keep = new Set<number>([1, total]);
  for (let p = page - around; p <= page + around; p += 1) if (p >= 1 && p <= total) keep.add(p);
  const sorted = [...keep].sort((a, b) => a - b);
  const out: (number | null)[] = [];
  sorted.forEach((p, i) => {
    const prev = sorted[i - 1];
    if (prev !== undefined && p - prev === 2) out.push(prev + 1);
    else if (prev !== undefined && p - prev > 2) out.push(null);
    out.push(p);
  });
  return out;
}

/** ← 1 … 6 7 [8] 9 10 … 42 → under a paged list; nothing for a single page. */
function PageNav({
  pagination,
  id,
  onStep,
  onGo,
}: {
  pagination: LibraryV2Pagination | null | undefined;
  id?: string;
  onStep: (step: 1 | -1) => void;
  /** jump to a page; without it only the arrows show */
  onGo?: (page: number) => void;
}) {
  const { t } = useTranslation();
  if (!pagination || pagination.total_pages <= 1) return null;
  const { page, total_pages: total } = pagination;
  return (
    <nav
      className={styles.pagination}
      id={id}
      aria-label={t('library.page.pageNav.pages', { defaultValue: 'Pages' })}
    >
      <button
        type="button"
        disabled={!pagination.has_prev}
        onClick={() => onStep(-1)}
        aria-label={t('library.page.pageNav.previous', { defaultValue: 'Previous page' })}
      >
        ←
      </button>
      {onGo ? (
        pageWindow(page, total).map((p, i) =>
          p === null ? (
            <span key={`gap-${i}`} className={styles.pageGap} aria-hidden="true">
              …
            </span>
          ) : (
            <button
              key={p}
              type="button"
              className={p === page ? styles.pageCurrent : undefined}
              aria-current={p === page ? 'page' : undefined}
              aria-label={t('library.page.pageNav.pageAria', {
                page: p,
                defaultValue: 'Page {{page}}',
              })}
              onClick={() => p !== page && onGo(p)}
            >
              {p}
            </button>
          ),
        )
      ) : (
        <span>
          {t('library.page.pageNav.pageOf', {
            page,
            total,
            defaultValue: 'Page {{page}} of {{total}}',
          })}
        </span>
      )}
      <button
        type="button"
        disabled={!pagination.has_next}
        onClick={() => onStep(1)}
        aria-label={t('library.page.pageNav.next', { defaultValue: 'Next page' })}
      >
        →
      </button>
    </nav>
  );
}

// --- songs (upstream #1906) ---------------------------------------------------

const SONG_SORT_LABELS: Record<LibraryV2SongSort, string> = {
  title: i18nT('library.page.songSort.az', { defaultValue: 'A–Z' }),
  artist: i18nT('library.page.songSort.artist', { defaultValue: 'Artist' }),
  album: i18nT('library.page.songSort.album', { defaultValue: 'Album' }),
  year: i18nT('library.page.songSort.newestFirst', { defaultValue: 'Newest first' }),
  recent: i18nT('library.page.songSort.recentlyAdded', { defaultValue: 'Recently added' }),
};

/** The page's search as the songs list asks for it. */
function songSearch(search: LibraryV2Search): LibrarySearch {
  return {
    q: search.q,
    // the alphabet bar filters songs too, as on 3.6.1's library page
    letter: search.letter || 'all',
    page: search.page,
    sort: search.songSort === 'title' ? '' : search.songSort,
    dupes: search.dupes,
    quality: search.quality,
  };
}

/** The best song matches above an artist or album search, so a song's name
 *  finds it whichever section you're in; "See all" opens Songs with it. */
function SongMatchesStrip() {
  const search = Route.useSearch();
  const navigate = useNavigate();
  const canWrite = useLibraryV2CanWrite();
  return (
    <LibrarySongsStrip
      profileId={useProfile()?.profileId ?? 0}
      search={songSearch(search)}
      isAdmin={canWrite}
      onSeeAll={() =>
        void navigate({
          search: (p) => ({ ...librarySectionSearch(p, 'songs'), q: p.q }),
        })
      }
    />
  );
}

/** An empty artist or album search whose songs matched is still in the library. */
function SongMatchesNote() {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const { data } = useQuery({
    ...songsStripQueryOptions(useProfile()?.profileId ?? 0, songSearch(search)),
    enabled: search.q.trim().length >= 2,
  });
  return search.q.trim().length >= 2 && (data?.songs?.length ?? 0) > 0 ? (
    <p>{t('library.page.songMatchesNote.matches', { defaultValue: 'The songs above match.' })}</p>
  ) : null;
}

function SongIndexView() {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const navigate = useNavigate();
  const canWrite = useLibraryV2CanWrite();
  const profileId = useProfile()?.profileId ?? 0;
  const songFilter = useUrlSyncedFilter(
    search.q,
    (value) => void navigate({ search: (prev) => ({ ...prev, q: value, page: 1 }) }),
  );
  const asked = songSearch(search);
  // #2548: no page numbers, the next page loads as the list nears its end
  const songsQuery = useInfiniteQuery(librarySongsListQueryOptions(profileId, asked));
  const pagination = songsQuery.data?.pages[0]?.pagination;
  // the last filter's list, shown while this one loads: its first page only,
  // never an old window, and nothing more is asked for under it
  const placeholder = songsQuery.isPlaceholderData;
  const { songs, unreadable } = useMemo(() => {
    const pages = songsQuery.data?.pages ?? [];
    try {
      return {
        songs: flattenUnique(
          placeholder ? pages.slice(0, 1) : pages,
          (p) => readSongsResponse(p).songs,
          (s) => s.id,
        ),
        unreadable: false,
      };
    } catch {
      return { songs: [] as LibrarySong[], unreadable: true };
    }
  }, [songsQuery.data, placeholder]);
  const failed = (songsQuery.isError && !songsQuery.data) || unreadable;
  const morePages = !placeholder && (songsQuery.hasNextPage || songsQuery.hasPreviousPage);
  const songRange = windowRange(
    songsQuery.data?.pageParams[0] as number | undefined,
    pagination?.limit ?? LIST_PAGE_SIZE,
    songs.length,
  );
  // the trip to a song's album and back lands where you were
  const songScroll = useIndexScrollMemory(
    JSON.stringify(['songs', asked]),
    !songsQuery.isPending && songs.length > 0,
  );
  const q = search.q.trim();
  const filtered =
    Boolean(q) || search.dupes || Boolean(search.quality) || (search.letter || 'all') !== 'all';
  const setSongs = (patch: Partial<Pick<LibraryV2Search, 'songSort' | 'dupes' | 'quality'>>) =>
    void navigate({ search: (p) => ({ ...p, ...patch, page: 1 }) });

  /** Play all: the first PLAY_ALL_LIMIT songs of what's shown, in order.
   *  Shuffle: all of what's shown, the queue fills up as it runs low. */
  const [queueing, setQueueing] = useState(false);
  const playSongs = async (shuffle: boolean) => {
    if (queueing) return;
    setQueueing(true);
    try {
      const name = q
        ? t('library.page.songIndex.songsMatching', {
            query: q,
            defaultValue: 'Songs matching "{{query}}"',
          })
        : t('library.page.songIndex.yourSongs', { defaultValue: 'Your songs' });
      if (shuffle) {
        const played = await window.shuffleLibraryView?.(songFilters(asked), name);
        if (played?.status === 'empty')
          window.showToast?.(
            t('library.page.songIndex.nothingToPlay', { defaultValue: 'Nothing here to play' }),
            'info',
          );
        return;
      }
      const list = (await fetchSongsToPlay(asked)).filter((s) => s.file_path);
      if (!list.length) {
        window.showToast?.(
          t('library.page.songIndex.nothingToPlay', { defaultValue: 'Nothing here to play' }),
          'info',
        );
        return;
      }
      await window.playTrackList?.(list.map(songQueueTrack), name);
      if ((pagination?.total_count ?? 0) > PLAY_ALL_LIMIT || pagination?.total_capped) {
        window.showToast?.(
          t('library.page.songIndex.playingFirst', {
            limit: PLAY_ALL_LIMIT,
            defaultValue: 'Playing the first {{limit}} songs',
          }),
          'info',
        );
      }
    } catch {
      window.showToast?.(
        t('library.page.songIndex.loadToPlayFailed', {
          defaultValue: "Couldn't load the songs to play",
        }),
        'error',
      );
    } finally {
      setQueueing(false);
    }
  };

  const toggles = [
    {
      label: t('library.page.songIndex.duplicates', { defaultValue: 'Duplicates' }),
      on: search.dupes,
      title: t('library.page.songIndex.duplicatesTitle', {
        defaultValue: 'Songs you have more than one copy of',
      }),
      patch: { dupes: !search.dupes },
    },
    {
      label: t('library.page.songIndex.lossless', { defaultValue: 'Lossless' }),
      on: search.quality === 'lossless',
      title: t('library.page.songIndex.losslessTitle', {
        defaultValue: 'FLAC, WAV, AIFF and other lossless files',
      }),
      patch: { quality: search.quality === 'lossless' ? '' : 'lossless' },
    },
    {
      label: t('library.page.songIndex.couldBeBetter', { defaultValue: 'Could be better' }),
      on: search.quality === 'upgradable',
      title: t('library.page.songIndex.couldBeBetterTitle', {
        defaultValue: 'Wishlisted songs below their quality profile (Wanted → Cutoff Unmet)',
      }),
      patch: { quality: search.quality === 'upgradable' ? '' : 'upgradable' },
    },
  ] as const;

  // #2548: a page dropped or added above the screen never moves what you see
  const pageRef = useRef<HTMLDivElement>(null);
  useKeepRowInPlace(pageRef, '[data-song-id]', songsQuery.data?.pageParams[0]);

  return (
    <div className={styles.page} ref={pageRef}>
      <header className={`${styles.header} library-header`}>
        <div>
          <h1 className={styles.title}>
            {t('library.page.songIndex.title', { defaultValue: 'Library' })}
          </h1>
          <p className={styles.subtitle}>
            {pagination
              ? filtered
                ? t('library.page.songIndex.matchCount', {
                    count: pagination.total_count,
                    formatted: `${pagination.total_count.toLocaleString()}${pagination.total_capped ? '+' : ''}`,
                    defaultValue_one: '{{formatted}} match',
                    defaultValue_other: '{{formatted}} matches',
                  })
                : t('library.page.songIndex.songCount', {
                    count: pagination.total_count,
                    formatted: `${pagination.total_count.toLocaleString()}${pagination.total_capped ? '+' : ''}`,
                    defaultValue_one: '{{formatted}} song',
                    defaultValue_other: '{{formatted}} songs',
                  })
              : t('library.page.songIndex.subtitle', {
                  defaultValue: 'Songs across all artists',
                })}
          </p>
        </div>
        <div className={styles.headerActions}>
          <LibraryRadioButton />
          {canWrite ? <LibraryRecycleBinButton /> : null}
        </div>
      </header>

      <div className={styles.toolbar}>
        <LibraryScopePicker />
        <LibrarySectionTabs />
        <LibrarySearchInput
          label={t('library.page.songIndex.filterLabel', { defaultValue: 'Filter songs' })}
          placeholder={t('library.page.songIndex.filterPlaceholder', {
            defaultValue: 'Filter songs or artists…',
          })}
          value={songFilter.value}
          onChange={songFilter.onChange}
        />
        <select
          aria-label={t('library.page.songIndex.sortLabel', { defaultValue: 'Sort songs' })}
          className={styles.select}
          value={search.songSort}
          onChange={(e) => setSongs({ songSort: e.target.value as LibraryV2SongSort })}
        >
          {(Object.keys(SONG_SORT_LABELS) as LibraryV2SongSort[]).map((value) => (
            <option key={value} value={value}>
              {SONG_SORT_LABELS[value]}
            </option>
          ))}
        </select>
        <div
          className={styles.viewToggle}
          role="group"
          aria-label={t('library.page.songIndex.filtersGroup', { defaultValue: 'Song filters' })}
        >
          {toggles.map((toggle) => (
            <button
              key={toggle.label}
              type="button"
              className={toggle.on ? styles.viewActive : ''}
              aria-pressed={toggle.on}
              title={toggle.title}
              onClick={() => setSongs(toggle.patch)}
            >
              {toggle.label}
            </button>
          ))}
        </div>
        <div
          className={styles.viewToggle}
          role="group"
          aria-label={t('library.page.songIndex.playGroup', { defaultValue: 'Play songs' })}
        >
          <button
            type="button"
            disabled={queueing || songs.length === 0}
            title={t('library.page.songIndex.playAllTitle', {
              limit: PLAY_ALL_LIMIT,
              defaultValue: 'Play these songs in order (up to {{limit}})',
            })}
            onClick={() => void playSongs(false)}
          >
            <span aria-hidden="true">▶ </span>
            <span>{t('library.page.songIndex.playAll', { defaultValue: 'Play all' })}</span>
          </button>
          <button
            type="button"
            disabled={queueing || songs.length === 0}
            title={
              filtered
                ? t('library.page.songIndex.shuffleFilteredTitle', {
                    defaultValue: 'Shuffle all of these songs',
                  })
                : t('library.page.songIndex.shuffleTitle', {
                    defaultValue: 'Shuffle your whole library',
                  })
            }
            onClick={() => void playSongs(true)}
          >
            {t('library.page.songIndex.shuffle', { defaultValue: 'Shuffle' })}
          </button>
        </div>
      </div>

      <LibraryAlphabetBar />

      <div ref={songScroll} aria-hidden="true" />

      {failed || placeholder ? null : (
        <LoadMore
          query={songsQuery}
          direction="previous"
          total={pagination?.total_count ?? songs.length}
          noun="songs"
          className={styles.pagination}
        />
      )}

      {songsQuery.isPending ? (
        <LibrarySongSkeleton />
      ) : failed ? (
        <div className={styles.emptyState}>
          <h2>
            {t('library.page.songIndex.loadFailed', { defaultValue: 'Could not load your songs' })}
          </h2>
          <p>
            {mutationErrorMessage(
              songsQuery.error,
              t('library.page.songIndex.loadFailedDetail', {
                defaultValue: 'The song list failed to load.',
              }),
            )}
          </p>
          <button type="button" onClick={() => void songsQuery.refetch()}>
            {t('library.page.queryFailure.tryAgain', { defaultValue: 'Try again' })}
          </button>
        </div>
      ) : songs.length === 0 && morePages ? null : songs.length === 0 ? (
        <div className={styles.emptyState}>
          <h2>
            {filtered
              ? t('library.page.songIndex.emptyFiltered', {
                  defaultValue: 'No songs match this view',
                })
              : t('library.page.songIndex.empty', { defaultValue: 'No songs yet' })}
          </h2>
          <LibrarySearchFallback noun="songs" />
        </div>
      ) : (
        <LibrarySongList
          songs={songs}
          isAdmin={canWrite}
          query={q}
          context={
            q
              ? t('library.page.songIndex.songsMatching', {
                  query: q,
                  defaultValue: 'Songs matching "{{query}}"',
                })
              : t('library.page.songIndex.yourSongs', { defaultValue: 'Your songs' })
          }
          stale={songsQuery.isPlaceholderData}
          search={asked}
          totalCount={pagination?.total_count ?? songs.length}
          onChanged={() => void songsQuery.refetch()}
        />
      )}

      {failed || placeholder ? null : (
        <LoadMore
          query={songsQuery}
          {...songRange}
          total={pagination?.total_count ?? songs.length}
          noun="songs"
          capped={pagination?.total_capped === true}
          className={styles.pagination}
        />
      )}
    </div>
  );
}

// --- Library sections -------------------------------------------------------

/** The search a section switch produces.
 *
 * UI-02: the two sections page independently, so a section switch has to reset
 * paging. Only the Wanted button did. "Wanted page 2 → Artists" therefore asked
 * for page 2 of a one-page artist list: the API returned no rows, the empty
 * state read "Your library is empty / Import library", and the pagination that
 * would have led back is hidden when there is only one page — reloading the URL
 * did not help either. One function so both buttons cannot drift again.
 */
export function librarySectionSearch<T extends Record<string, unknown>>(
  previous: T,
  section: 'artists' | 'albums' | 'songs' | 'wanted',
): T & { section: string; q: string; artist: undefined; album: undefined; page: number } {
  // duplicates and lossless are song filters; "could be better" means
  // something to the artists too
  const songOnly =
    section !== 'songs'
      ? { dupes: false, quality: previous.quality === 'upgradable' ? 'upgradable' : '' }
      : {};
  return {
    ...previous,
    ...songOnly,
    section,
    // G15-8: "beatles" on Artists, then Songs, finds the Beatles' songs, as
    // 3.6.1's switchView did. Wanted has no search of its own
    q: section === 'wanted' ? '' : typeof previous.q === 'string' ? previous.q : '',
    artist: undefined,
    album: undefined,
    page: 1,
  };
}

/** Which library the page is showing (#1199): its name, whenever it is not
 *  the shared one. Switching lives in one place -- the sidebar, for an admin
 *  -- so there is one control and one code path for it. On an install with
 *  one library nothing is drawn and the toolbar is what it was.
 */
function LibraryScopePicker() {
  const { t } = useTranslation();
  const { data } = useQuery(libraryScopesQueryOptions());
  if (!data?.separated || data.current === 'shared') return null;
  return (
    <span
      className={styles.scopeBadge}
      title={
        data.switchable
          ? t('library.page.libraryScopePicker.switchHint', {
              defaultValue: 'Switch libraries in the sidebar',
            })
          : t('library.page.libraryScopePicker.currentHint', {
              defaultValue: 'The library you are looking at',
            })
      }
    >
      {data.currentName}
    </span>
  );
}

function LibrarySectionTabs() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const search = Route.useSearch();
  return (
    <div
      className={styles.viewToggle}
      aria-label={t('library.page.librarySectionTabs.group', { defaultValue: 'Library section' })}
    >
      <button
        type="button"
        className={search.section === 'artists' ? styles.viewActive : ''}
        onClick={() =>
          void navigate({
            search: (previous) => librarySectionSearch(previous, 'artists'),
          })
        }
      >
        {t('library.page.librarySectionTabs.artists', { defaultValue: 'Artists' })}
      </button>
      <button
        type="button"
        className={search.section === 'albums' ? styles.viewActive : ''}
        onClick={() =>
          void navigate({
            search: (previous) => librarySectionSearch(previous, 'albums'),
          })
        }
      >
        {t('library.page.librarySectionTabs.albums', { defaultValue: 'Albums' })}
      </button>
      <button
        type="button"
        className={search.section === 'songs' ? styles.viewActive : ''}
        onClick={() =>
          void navigate({
            search: (previous) => librarySectionSearch(previous, 'songs'),
          })
        }
      >
        {t('library.page.librarySectionTabs.songs', { defaultValue: 'Songs' })}
      </button>
      {/* what's missing is worked through on the Wishlist, so it isn't a fourth
          way to browse here. the list still opens from a missing count (an
          artist's, or the one on top), and shows its tab while you're on it. */}
      {search.section === 'wanted' ? (
        <button type="button" className={styles.viewActive} aria-current="page">
          {t('library.page.librarySectionTabs.missingTracks', { defaultValue: 'Missing tracks' })}
        </button>
      ) : null}
    </div>
  );
}

// --- wanted (§64 I2; library-wide Missing / Cutoff Unmet, Lidarr-style) ----

const WANTED_KIND_LABELS: Record<LibraryV2WantedKind, string> = {
  missing: i18nT('library.page.wantedKind.missing', { defaultValue: 'Missing' }),
  cutoff_unmet: i18nT('library.page.wantedKind.cutoffUnmet', { defaultValue: 'Cutoff Unmet' }),
};

/** Same format/resolution summary as `QualityDisplay`, standalone — a wanted
 *  row's `file` only carries the handful of quality fields the backend
 *  evaluated against, not the full `LibraryV2TrackFile` shape. */
export function formatWantedFileQuality(file: LibraryV2WantedRow['file']): string | null {
  if (!file) return null;
  const fmt = (file.format ?? '').toUpperCase() || null;
  const bitDepth = file.bit_depth ? `${file.bit_depth}bit` : null;
  const sampleRate = file.sample_rate
    ? `${Number((file.sample_rate / 1000).toFixed(file.sample_rate % 1000 === 0 ? 0 : 1))}kHz`
    : null;
  const bitrate =
    !bitDepth && !sampleRate && file.bitrate ? `${Math.round(file.bitrate)}kbps` : null;
  const resolution = [bitDepth, sampleRate, bitrate].filter(Boolean).join('/');
  return [fmt, resolution || null].filter(Boolean).join(' · ') || null;
}

function WantedIndexView() {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const canWish = useLibraryV2CanWish();
  const canSearch = useLibraryV2CanSearch();
  const search = Route.useSearch();
  const wantedFilter = useUrlSyncedFilter(
    search.q,
    (value) => void navigate({ search: (p) => ({ ...p, q: value, page: 1 }) }),
  );
  // dd28-16: one shared banner + a run-sequence guard, so a slower earlier
  // search can no longer overwrite a newer one's result.
  const { banner, setBanner, busy: searchBusy, runScoped } = useScopedSearchBanner();
  const wantedQuery = useQuery(
    libraryV2WantedQueryOptions({
      q: search.q,
      page: search.page,
      wantedKind: search.wantedKind,
      wantedArtist: search.wantedArtist,
    }),
  );
  const rows = wantedQuery.data?.tracks ?? [];
  const pagination = wantedQuery.data?.pagination;
  // #2106: one artist's missing tracks (from their count on the list), with
  // what the download queue is doing with each
  const artistQueue = useQuery({
    ...libraryV2QueueStatusQueryOptions('artists', search.wantedArtist ?? 0),
    enabled: Boolean(search.wantedArtist),
  });
  const queueTracks = artistQueue.data?.tracks ?? {};
  const showQueue = Boolean(search.wantedArtist);

  function setKind(kind: LibraryV2WantedKind) {
    void navigate({ search: (p) => ({ ...p, wantedKind: kind, page: 1 }) });
  }

  function runSearch(trackId: number) {
    if (searchBusy || !canWish || !canSearch) return;
    runScoped('tracks', trackId);
  }

  return (
    <div className={styles.page}>
      <header className={`${styles.header} library-header`}>
        <div>
          <h1 className={styles.title}>
            {t('library.page.wantedIndex.title', { defaultValue: 'Library' })}
          </h1>
          <p className={styles.subtitle}>
            {pagination
              ? search.wantedKind === 'cutoff_unmet'
                ? t('library.page.wantedIndex.cutoffCount', {
                    count: pagination.total_count,
                    defaultValue_one: '{{count}} cutoff unmet track',
                    defaultValue_other: '{{count}} cutoff unmet tracks',
                  })
                : t('library.page.wantedIndex.missingCount', {
                    count: pagination.total_count,
                    defaultValue_one: '{{count}} missing track',
                    defaultValue_other: '{{count}} missing tracks',
                  })
              : t('library.page.wantedIndex.subtitle', {
                  defaultValue: 'Missing tracks across the whole library',
                })}
          </p>
        </div>
      </header>

      {banner ? (
        <StatusNotice tone={banner.tone} text={banner.text} onDismiss={() => setBanner(null)} />
      ) : null}

      <div className={styles.toolbar}>
        <LibraryScopePicker />
        <LibrarySectionTabs />
        <div
          className={styles.viewToggle}
          aria-label={t('library.page.wantedIndex.kindGroup', { defaultValue: 'Wanted kind' })}
        >
          {LIBRARY_V2_WANTED_KINDS.map((kind) => (
            <button
              key={kind}
              type="button"
              className={search.wantedKind === kind ? styles.viewActive : ''}
              onClick={() => setKind(kind)}
            >
              {WANTED_KIND_LABELS[kind]}
            </button>
          ))}
        </div>
        <input
          className={styles.searchInput}
          type="text"
          placeholder={t('library.page.wantedIndex.filterPlaceholder', {
            defaultValue: 'Filter by track, album or artist…',
          })}
          value={wantedFilter.value}
          onChange={(e) => wantedFilter.onChange(e.target.value)}
        />
      </div>

      {search.wantedArtist ? (
        <div className={extrasStyles.chips}>
          <button
            type="button"
            className={extrasStyles.chip}
            aria-label={t('library.page.wantedIndex.artistFilterAria', {
              name:
                search.wantedArtistName ??
                t('library.page.wantedIndex.thisOne', { defaultValue: 'this one' }),
              defaultValue: 'Show every artist again, not only {{name}}',
            })}
            onClick={() =>
              void navigate({
                search: (p) => ({
                  ...p,
                  wantedArtist: undefined,
                  wantedArtistName: undefined,
                  page: 1,
                }),
              })
            }
          >
            {t('library.page.wantedIndex.onlyArtist', {
              name:
                search.wantedArtistName ??
                t('library.page.wantedIndex.thisArtist', { defaultValue: 'this artist' }),
              defaultValue: 'Only {{name}}',
            })}
            <span aria-hidden="true">×</span>
          </button>
        </div>
      ) : null}

      {wantedQuery.isLoading ? (
        <div className={styles.loading}>
          {t('library.page.wantedIndex.loading', { defaultValue: 'Loading…' })}
        </div>
      ) : wantedQuery.isError ? (
        // iss29-C05: this screen is consulted to decide whether Automatic
        // Search has anything to do. Claiming "everything you want is already
        // on disk" off the back of a failed request is a factual statement
        // about the library derived from no data at all.
        <div className={styles.emptyState}>
          <h2>
            {t('library.page.wantedIndex.loadFailed', { defaultValue: 'Could not load this list' })}
          </h2>
          <p>
            {mutationErrorMessage(
              wantedQuery.error,
              t('library.page.wantedIndex.loadFailedDetail', {
                defaultValue: 'The wanted list failed to load.',
              }),
            )}
          </p>
          <button type="button" onClick={() => void wantedQuery.refetch()}>
            {t('library.page.queryFailure.tryAgain', { defaultValue: 'Try again' })}
          </button>
        </div>
      ) : rows.length === 0 ? (
        <div className={styles.emptyState}>
          <h2>{t('library.page.wantedIndex.empty', { defaultValue: 'Nothing here' })}</h2>
          <p>
            {search.wantedKind === 'missing'
              ? t('library.page.wantedIndex.emptyMissing', {
                  defaultValue: 'Every track on your Wishlist is already on disk.',
                })
              : t('library.page.wantedIndex.emptyCutoff', {
                  defaultValue: 'Every Wishlist track on disk already meets its quality profile.',
                })}
          </p>
        </div>
      ) : (
        <div
          className={styles.libraryTableResponsive}
          role="region"
          aria-label={t('library.page.wantedIndex.tableLabel', { defaultValue: 'Wanted tracks' })}
        >
          <table className={`${styles.trackTable} ${styles.wantedTable}`}>
            <thead>
              <tr>
                <th>{t('library.page.wantedIndex.colArtist', { defaultValue: 'Artist' })}</th>
                <th>{t('library.page.wantedIndex.colAlbum', { defaultValue: 'Album' })}</th>
                <th>{t('library.page.wantedIndex.colTrack', { defaultValue: 'Track' })}</th>
                {search.wantedKind === 'cutoff_unmet' ? (
                  <th>{t('library.page.wantedIndex.colQuality', { defaultValue: 'Quality' })}</th>
                ) : null}
                {showQueue ? (
                  <th>{t('library.page.wantedIndex.colStatus', { defaultValue: 'Status' })}</th>
                ) : null}
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map((row: LibraryV2WantedRow) => (
                <tr key={row.track_id}>
                  <td>
                    <button
                      type="button"
                      className={styles.linkButton}
                      onClick={() =>
                        void navigate({
                          search: (p) => ({
                            ...p,
                            artist: row.artist.id,
                            album: undefined,
                            releases: undefined,
                          }),
                        })
                      }
                    >
                      {row.artist.name}
                    </button>
                  </td>
                  <td>
                    <button
                      type="button"
                      className={styles.linkButton}
                      onClick={() =>
                        void navigate({
                          search: (p) => ({ ...p, album: row.album.id }),
                        })
                      }
                    >
                      {row.album.title}
                    </button>
                  </td>
                  <td>{row.title}</td>
                  {search.wantedKind === 'cutoff_unmet' ? (
                    <td>{formatWantedFileQuality(row.file) ?? '—'}</td>
                  ) : null}
                  {showQueue ? (
                    <td>
                      {queueTracks[row.track_id] ? (
                        <QueueStatusBadge status={queueTracks[row.track_id]} />
                      ) : (
                        <span className={styles.wantedIdle}>
                          {t('library.page.wantedIndex.notSearching', {
                            defaultValue: 'Not searching',
                          })}
                        </span>
                      )}
                    </td>
                  ) : null}
                  <td className={styles.trackActions}>
                    <IconActionButton
                      icon="automatic"
                      title={t('library.page.wantedIndex.searchTrack', {
                        defaultValue: 'Search this track',
                      })}
                      requiresWish
                      requiresDownload="search"
                      // dd28-16: one banner is shared by every row, so a second
                      // search must not start until the first has reported.
                      disabled={searchBusy}
                      onClick={() => runSearch(row.track_id)}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <PageNav
        pagination={pagination}
        onStep={(step) => void navigate({ search: (p) => ({ ...p, page: p.page + step }) })}
        onGo={(to) => void navigate({ search: (p) => ({ ...p, page: to }) })}
      />
    </div>
  );
}

export function ArtistCard({
  artist,
  index = 0,
  onOpen,
  upgradable,
  selection,
}: {
  artist: LibraryV2ArtistSummary;
  index?: number;
  onOpen: (artistId: number) => void;
  /** tracks that could be better, once counted */
  upgradable?: number;
  /** #2109: the list's multi-select, when it has one */
  selection?: ArtistSelection;
}) {
  const { t } = useTranslation();
  const picked = selection?.selected.has(artist.id) ?? false;
  // dev's artist tile, with nick's monitor toggle and the media-server tag on
  // top. the open button and the toggle stay siblings, never nested
  const better = upgradable ?? artist.upgradable_count;
  return (
    <article
      className="library-artist-card"
      data-artist-id={String(artist.id)}
      data-artist-name={artist.name}
      data-collection=""
      data-selected={picked ? '' : undefined}
      style={{
        ...CARD_FRAME,
        animation: cardFadeIn(index),
      }}
    >
      <button
        type="button"
        className={classic.open}
        aria-label={t('library.page.artistCard.openArtist', {
          name: artist.name,
          defaultValue: 'Open {{name}}',
        })}
        onClick={() => onOpen(artist.id)}
      >
        <div className="library-artist-image">
          <Artwork
            src={artist.image_url ?? ''}
            remote={artist.remote_image_url}
            alt={artist.name}
            className=""
            thumb
            fallback={
              // dev's tile: the note centred on the dark card, not a small one up top
              <div className="library-artist-image-fallback" aria-label={artist.name}>
                🎵
              </div>
            }
          />
        </div>
        <div className="library-artist-info">
          <h3 className="library-artist-name" title={artist.name}>
            {artist.name}
          </h3>
          <div className="library-artist-stats">
            {better ? (
              <span
                className="library-artist-stat library-artist-upgradable"
                title={t('library.page.artistCard.upgradableTitle', {
                  defaultValue: 'Tracks below their quality profile',
                })}
              >
                {t('library.page.artistCard.couldBeBetter', {
                  better,
                  defaultValue: '{{better}} could be better',
                })}
              </span>
            ) : null}
          </div>
        </div>
      </button>
      {/* #2106: outside the open button, so its missing count can be a link */}
      <CollectionMeter artist={artist} variant="card" />
      {selection ? (
        <SelectBox
          className={bulkStyles.cardCheck}
          checked={picked}
          label={t('library.page.artistCard.selectArtist', {
            name: artist.name,
            defaultValue: 'Select {{name}}',
          })}
          onToggle={(shift) => selection.toggle(artist.id, shift)}
        />
      ) : null}
      <ClassicCardBadges ids={artist.provider_ids} entity="artist" />
      <ArtistCardPlayButton artist={artist} className={`library-artist-play-btn ${classic.play}`} />
      <span className={`${styles.cardMonitor} ${classic.monitor}`}>
        <MonitorToggle entity="artists" id={artist.id} monitored={artist.monitored} />
      </span>
      {/* #2213: beside the toggle, its own logo per server */}
      <MediaServerRecognitionBadges sources={artist.media_server_sources} variant="card" />
    </article>
  );
}

function ArtistCards({
  artists,
  cardSize = null,
  selection,
}: {
  artists: LibraryV2ArtistSummary[];
  cardSize?: number | null;
  selection?: ArtistSelection;
}) {
  const openArtist = useOpenArtist();
  const upgradable = useUpgradableCounts(artists);
  return (
    <div
      className="library-artists-grid"
      id="library-artists-grid"
      style={cardGridStyle(cardSize)}
      data-selecting={selection && selection.selected.size > 0 ? '' : undefined}
    >
      {artists.map((artist, index) => (
        <ArtistCard
          key={artist.id}
          index={index % LIST_PAGE_SIZE}
          artist={artist}
          upgradable={upgradable.get(artist.id)}
          selection={selection}
          onOpen={openArtist}
        />
      ))}
    </div>
  );
}

function ArtistTable({
  artists,
  columns,
  columnOrder,
  profileNameById,
  selection,
}: {
  artists: LibraryV2ArtistSummary[];
  columns: LibraryV2ArtistTableColumns;
  columnOrder: (keyof LibraryV2ArtistTableColumns)[];
  profileNameById: Map<number, string>;
  selection?: ArtistSelection;
}) {
  const { t } = useTranslation();
  const openArtist = useOpenArtist();

  const defaultOrder: (keyof LibraryV2ArtistTableColumns)[] = [
    'quality_profile',
    'genres',
    'added',
    'size',
  ];
  const orderedKeys = Array.from(
    new Set([
      ...columnOrder.filter(
        (key) => key === 'quality_profile' || key === 'genres' || key === 'added' || key === 'size',
      ),
      ...defaultOrder,
    ]),
  ) as (keyof LibraryV2ArtistTableColumns)[];

  const renderHeaderCell = (key: keyof LibraryV2ArtistTableColumns) => {
    if (!columns[key]) return null;
    switch (key) {
      case 'quality_profile':
        return (
          <th key="quality_profile" className={styles.artistOptionalColumn}>
            {t('library.page.artistTable.colQualityProfile', { defaultValue: 'Quality Profile' })}
          </th>
        );
      case 'genres':
        return (
          <th key="genres" className={styles.artistOptionalColumn}>
            {t('library.page.artistTable.colGenre', { defaultValue: 'Genre' })}
          </th>
        );
      case 'added':
        return (
          <th key="added" className={styles.artistOptionalColumn}>
            {t('library.page.artistTable.colAdded', { defaultValue: 'Added' })}
          </th>
        );
      case 'size':
        return (
          <th key="size" className={`${styles.colNum} ${styles.artistOptionalColumn}`}>
            {t('library.page.artistTable.colSize', { defaultValue: 'Size' })}
          </th>
        );
      default:
        return null;
    }
  };

  const fieldLabels = {
    quality_profile: t('library.page.artistTable.fieldQualityProfile', {
      defaultValue: 'Quality profile',
    }),
    genres: t('library.page.artistTable.colGenre', { defaultValue: 'Genre' }),
    added: t('library.page.artistTable.colAdded', { defaultValue: 'Added' }),
    size: t('library.page.artistTable.colSize', { defaultValue: 'Size' }),
  };
  const fieldValue = (artist: LibraryV2ArtistSummary, key: keyof LibraryV2ArtistTableColumns) => {
    switch (key) {
      case 'quality_profile':
        return profileNameById.has(artist.quality_profile_id)
          ? profileLabel(
              profileNameById.get(artist.quality_profile_id)!,
              artist.quality_profile_source,
            )
          : '—';
      case 'genres':
        return artist.genres.join(', ') || '—';
      case 'added':
        return formatReleaseDate(artist.added_at) ?? '—';
      case 'size':
        return artist.total_size_bytes > 0 ? formatFileSize(artist.total_size_bytes) : '—';
    }
  };
  const renderBodyCell = (artist: LibraryV2ArtistSummary, key: keyof LibraryV2ArtistTableColumns) =>
    columns[key] ? (
      <td
        key={key}
        className={`${styles.artistOptionalColumn} ${key === 'size' ? styles.colNum : ''}`}
      >
        {fieldValue(artist, key)}
      </td>
    ) : null;

  return (
    <div
      className={styles.libraryTableResponsive}
      role="region"
      aria-label={t('library.page.artistTable.tableLabel', { defaultValue: 'Artists table' })}
    >
      <table className={`${styles.table} ${styles.artistTable}`} id="library-artists-grid">
        <thead>
          <tr>
            {selection ? (
              <th className={styles.colSelect}>
                <SelectBox
                  checked={artists.length > 0 && artists.every((a) => selection.selected.has(a.id))}
                  label={t('library.page.artistTable.selectAll', {
                    defaultValue: 'Select every artist shown',
                  })}
                  onToggle={() =>
                    selection.setMany(
                      artists.map((a) => a.id),
                      !artists.every((a) => selection.selected.has(a.id)),
                    )
                  }
                />
              </th>
            ) : null}
            <th
              className={styles.colMonitor}
              title={t('library.page.artistTable.wishTitle', { defaultValue: 'On the Wishlist' })}
            >
              {t('library.page.artistTable.wish', { defaultValue: 'Wish' })}
            </th>
            <th>{t('library.page.artistTable.colArtist', { defaultValue: 'Artist' })}</th>
            <th className={`${styles.colNum} ${styles.colReleaseCount}`}>
              {t('library.page.artistTable.colAlbums', { defaultValue: 'Albums' })}
            </th>
            <th className={`${styles.colNum} ${styles.colReleaseCount}`}>
              {t('library.page.artistTable.colSingles', { defaultValue: 'Singles' })}
            </th>
            <th className={styles.colCollection}>
              {t('library.page.artistTable.colCollection', { defaultValue: 'Collection' })}
            </th>
            {orderedKeys.map(renderHeaderCell)}
          </tr>
        </thead>
        <tbody>
          {artists.map((artist) => (
            <tr
              key={artist.id}
              className={styles.tableRow}
              data-selected={selection?.selected.has(artist.id) ? '' : undefined}
              onClick={() => openArtist(artist.id)}
            >
              {selection ? (
                <td className={styles.colSelect}>
                  <SelectBox
                    checked={selection.selected.has(artist.id)}
                    label={t('library.page.artistCard.selectArtist', {
                      name: artist.name,
                      defaultValue: 'Select {{name}}',
                    })}
                    onToggle={(shift) => selection.toggle(artist.id, shift)}
                  />
                </td>
              ) : null}
              <td>
                <MonitorToggle entity="artists" id={artist.id} monitored={artist.monitored} />
              </td>
              <td>
                <span className={styles.cellArtist}>
                  <Artwork
                    src={artist.image_url ?? ''}
                    remote={artist.remote_image_url}
                    alt={artist.name}
                    className={styles.rowThumb}
                    thumb
                  />
                  <span className={styles.artistTableIdentity}>
                    <span title={artist.name}>{artist.name}</span>
                    <span className={styles.artistTableFacts}>
                      {orderedKeys
                        .filter((key) => columns[key])
                        .map((key) => (
                          <span key={key} title={fieldLabels[key]}>
                            {fieldValue(artist, key)}
                          </span>
                        ))}
                    </span>
                    <span className={styles.artistTableReleaseCounts}>
                      {t('library.page.artistTable.releaseCounts', {
                        albums: artist.album_count,
                        singles: artist.single_count,
                        defaultValue: '{{albums}} albums · {{singles}} singles',
                      })}
                    </span>
                  </span>
                  <MediaServerRecognitionBadges
                    sources={artist.media_server_sources}
                    variant="compact"
                  />
                </span>
              </td>
              <td className={`${styles.colNum} ${styles.colReleaseCount}`}>{artist.album_count}</td>
              <td className={`${styles.colNum} ${styles.colReleaseCount}`}>
                {artist.single_count}
              </td>
              <td className={styles.colCollection}>
                <CollectionMeter artist={artist} variant="row" />
              </td>
              {orderedKeys.map((key) => renderBodyCell(artist, key))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

// --- artist detail (Lidarr-style: expandable album/single tables) ------------

const RELEASE_KIND_LABELS: Record<string, string> = {
  album: i18nT('library.page.releaseKind.album', { defaultValue: 'Album' }),
  ep: i18nT('library.page.releaseKind.ep', { defaultValue: 'EP' }),
  single: i18nT('library.page.releaseKind.single', { defaultValue: 'Single' }),
  compilation: i18nT('library.page.releaseKind.compilation', { defaultValue: 'Compilation' }),
};

interface AlbumTagHealthData {
  success: boolean;
  album_id: number;
  score: number;
  grade: string;
  badge: string;
  missing: string[];
  open_findings: string[];
}

export function AlbumTagHealthBadge({
  albumId,
  canTag,
  pollIntervalMs = 1000,
}: {
  albumId: number;
  canTag: boolean;
  pollIntervalMs?: number;
}) {
  const { t } = useTranslation();
  const [health, setHealth] = useState<AlbumTagHealthData | null>(null);
  const [busy, setBusy] = useState(false);
  const [pendingApply, setPendingApply] = useState<{ changed: number; total: number } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const aliveRef = useRef(true);
  const pollTimerRef = useRef<number | null>(null);

  useEffect(() => {
    aliveRef.current = true;
    return () => {
      aliveRef.current = false;
      if (pollTimerRef.current !== null) {
        window.clearInterval(pollTimerRef.current);
        pollTimerRef.current = null;
      }
    };
  }, []);

  const loadHealth = useCallback(async () => {
    try {
      const resp = await fetch(`/api/library/v2/albums/${albumId}/tag-health`);
      if (!resp.ok) return;
      const data = (await resp.json()) as AlbumTagHealthData;
      if (aliveRef.current && data?.success) setHealth(data);
    } catch {
      // Non-fatal if endpoint unavailable.
    }
  }, [albumId]);

  useEffect(() => {
    setPendingApply(null);
    setNotice(null);
    void loadHealth();
  }, [loadHealth]);

  async function previewAlbumPerfect() {
    setBusy(true);
    setNotice(null);
    try {
      const resp = await fetch('/api/library/v2/make-it-perfect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope: 'album', entity_id: albumId, dry_run: true, limit: 200 }),
      });
      const data = (await resp.json()) as {
        success?: boolean;
        total_tracks?: number;
        kept_ids?: number;
        previews?: Array<{ changes?: Array<{ changed: boolean }> }>;
        error?: string;
      };
      if (!resp.ok || !data.success) {
        setNotice(
          data.error ||
            t('library.page.albumTagHealth.previewFailed', { defaultValue: 'Preview failed' }),
        );
        return;
      }
      const changed = (data.previews ?? []).filter((p) => p.changes?.some((c) => c.changed)).length;
      if (changed === 0) {
        setNotice(
          t('library.page.albumTagHealth.tagsAlreadyMatch', { defaultValue: 'Tags already match' }),
        );
        setPendingApply(null);
      } else {
        setPendingApply({ changed, total: data.total_tracks ?? changed });
      }
      if (data.kept_ids) {
        // one of the two is wrong, and only a person can tell which
        setNotice(
          t('library.page.albumTagHealth.keptArtistId', {
            count: data.kept_ids,
            defaultValue_one:
              '{{count}} track names another MusicBrainz artist than the library and keeps it. Check the artist’s match.',
            defaultValue_other:
              '{{count}} tracks name another MusicBrainz artist than the library and keep it. Check the artist’s match.',
          }),
        );
      }
    } catch {
      setNotice(t('library.page.albumTagHealth.previewFailed', { defaultValue: 'Preview failed' }));
    } finally {
      if (aliveRef.current) setBusy(false);
    }
  }

  async function applyAlbumPerfect() {
    setBusy(true);
    setNotice(null);
    try {
      const resp = await fetch('/api/library/v2/make-it-perfect', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ scope: 'album', entity_id: albumId, dry_run: false }),
      });
      const data = (await resp.json()) as { success?: boolean; run_id?: string; error?: string };
      if (!resp.ok || !data.success || !data.run_id) {
        setNotice(
          data.error ||
            t('library.page.albumTagHealth.couldNotStart', {
              defaultValue: 'Could not start Make it perfect',
            }),
        );
        setBusy(false);
        return;
      }
      setPendingApply(null);
      setNotice(t('library.page.albumTagHealth.running', { defaultValue: 'Running...' }));
      const runId = data.run_id;
      if (pollTimerRef.current !== null) window.clearInterval(pollTimerRef.current);
      const timer = window.setInterval(
        () => {
          void (async () => {
            try {
              const st = await fetch(
                `/api/library/v2/make-it-perfect/runs/${encodeURIComponent(runId)}`,
              );
              if (!st.ok) return;
              const stData = (await st.json()) as {
                success?: boolean;
                run?: { status: string; updated_files: number; error?: string | null };
              };
              const run = stData?.run;
              if (!run) return;
              if (run.status === 'completed') {
                window.clearInterval(timer);
                pollTimerRef.current = null;
                if (aliveRef.current) {
                  setBusy(false);
                  setNotice(
                    t('library.page.albumTagHealth.updatedFiles', {
                      files: run.updated_files,
                      defaultValue: 'Updated {{files}} files (undo in Retag)',
                    }),
                  );
                  void loadHealth();
                }
              } else if (run.status === 'stopped') {
                window.clearInterval(timer);
                pollTimerRef.current = null;
                if (aliveRef.current) {
                  setBusy(false);
                  setNotice(
                    t('library.page.albumTagHealth.stopped', {
                      files: run.updated_files,
                      defaultValue: 'Stopped ({{files}} files updated)',
                    }),
                  );
                  void loadHealth();
                }
              } else if (run.status === 'failed') {
                window.clearInterval(timer);
                pollTimerRef.current = null;
                if (aliveRef.current) {
                  setBusy(false);
                  setNotice(
                    run.error ||
                      t('library.page.albumTagHealth.failed', {
                        defaultValue: 'Make it perfect failed',
                      }),
                  );
                }
              }
            } catch {
              // Retry on next tick.
            }
          })();
        },
        Math.max(10, pollIntervalMs),
      );
      pollTimerRef.current = timer;
    } catch {
      setNotice(
        t('library.page.albumTagHealth.couldNotStart', {
          defaultValue: 'Could not start Make it perfect',
        }),
      );
      setBusy(false);
    }
  }

  if (!health) return null;

  const missingTip =
    health.missing.length > 0
      ? t('library.page.albumTagHealth.missingTip', {
          items: health.missing.join(', '),
          defaultValue: 'Missing: {{items}}',
        })
      : t('library.page.albumTagHealth.allChecksPassing', {
          defaultValue: 'All checks passing',
        });

  return (
    <span className={styles.detailLabel} title={missingTip}>
      <span>
        {t('library.page.albumTagHealth.tagHealth', {
          score: health.score,
          grade: health.grade,
          defaultValue: 'Tag health: {{score}} ({{grade}})',
        })}
      </span>
      {canTag && health.score < 100 && !pendingApply ? (
        <button
          type="button"
          className={`${styles.btnGhost} ${styles.fileTagLockBtn}`}
          disabled={busy}
          onClick={() => void previewAlbumPerfect()}
        >
          {busy
            ? t('library.page.albumTagHealth.working', { defaultValue: 'Working...' })
            : t('library.page.albumTagHealth.makeItPerfect', { defaultValue: 'Make it perfect' })}
        </button>
      ) : null}
      {canTag && pendingApply ? (
        <button
          type="button"
          className={`${styles.btnPrimary} ${styles.fileTagLockBtn}`}
          disabled={busy}
          onClick={() => void applyAlbumPerfect()}
        >
          {t('library.page.albumTagHealth.applyToTracks', {
            count: pendingApply.changed,
            defaultValue_one: 'Apply to {{count}} track',
            defaultValue_other: 'Apply to {{count}} tracks',
          })}
        </button>
      ) : null}
      {notice ? <span className={styles.fileTagChipInline}>{notice}</span> : null}
    </span>
  );
}

function AlbumDetailView({ albumId }: { albumId: number }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const canWish = useLibraryV2CanWish();
  const canSearch = useLibraryV2CanSearch();
  const canGrab = useLibraryV2CanGrab();
  const canTag = useLibraryV2CanTag();
  const previousArtist = Route.useSearch().artist;
  const openTrackArtist = useOpenTrackArtist();
  const lockedIds = useLockedIds();
  // `resolve` materializes the provider tracklist for a release that has no
  // track rows yet. The inline expand always did this; opening the same
  // release as its own page did not, so a discography-only release (a
  // compilation nobody owns) rendered an empty track list. The server-side
  // guard makes it a no-op for every release that already has tracks.
  const albumQuery = useQuery(libraryV2AlbumQueryOptions(albumId, { resolve: true }));
  const album = albumQuery.data;
  const [modalAction, setModalAction] = useState<{
    action: string;
    entity?: Lib2EntityRef;
  } | null>(null);
  // dd28-16: see useScopedSearchBanner.
  const {
    banner: grabBanner,
    setBanner: setGrabBanner,
    busy: searchBusy,
    runScoped,
  } = useScopedSearchBanner();

  function handleAction(action: string, entity?: Lib2EntityRef) {
    if (!canWish) return;
    if (INTERACTIVE_RE.test(action)) {
      if (!canGrab) return;
      setModalAction({ action, entity });
      return;
    }
    if (!SCOPED_SEARCH_RE.test(action)) return;
    if (searchBusy || !canSearch) return;
    const scope = entity?.trackId
      ? { entity: 'tracks' as const, id: entity.trackId }
      : { entity: 'albums' as const, id: albumId };
    runScoped(scope.entity, scope.id);
  }

  // Back must return to the view you left: the artist page the album was
  // opened from with its view settings (Discover View, the header), or the
  // library list it was picked from (Albums, Songs, Wanted). A guest spot or
  // a collaboration is filed under someone else: back to its main artist was
  // a page you were never on, in the library's header instead of yours, and
  // so was the album's own artist after picking it from a list.
  const guestAlbum = previousArtist != null && previousArtist !== album?.primary_artist?.id;
  const fromArtistName = useQuery({
    ...libraryV2ArtistQueryOptions(previousArtist ?? 0),
    enabled: guestAlbum,
  }).data?.name;
  const goBack = () => navigate({ search: (previous) => ({ ...previous, album: undefined }) });

  return (
    <div className={`${styles.page} ${styles.detailView}`}>
      <BackLink onClick={() => void goBack()}>
        ←{' '}
        {(previousArtist != null && (guestAlbum ? fromArtistName : album?.primary_artist?.name)) ||
          t('library.page.albumDetailView.back', { defaultValue: 'Library' })}
      </BackLink>
      {albumQuery.isError ? (
        <div className={styles.emptyState}>
          {t('library.page.albumDetailView.notFound', { defaultValue: 'Album not found.' })}
        </div>
      ) : albumQuery.isLoading || !album ? (
        <ArtistViewSkeleton />
      ) : (
        <>
          {grabBanner ? (
            <StatusNotice
              tone={grabBanner.tone}
              text={grabBanner.text}
              transient={grabBanner.transient}
              onDismiss={() => setGrabBanner(null)}
            />
          ) : null}
          <header className={styles.detailHeader}>
            {album.image_url ? (
              <div
                className={styles.heroBackdrop}
                style={{ backgroundImage: `url("${album.image_url.replace(/"/g, '%22')}")` }}
                aria-hidden="true"
              />
            ) : null}
            <Artwork src={album.image_url ?? ''} alt={album.title} className={styles.detailThumb} />
            <div className={styles.detailMeta}>
              <p className={styles.heroEyebrow}>
                <span className={styles.heroEyebrowDot} aria-hidden="true" />
                {RELEASE_KIND_LABELS[album.album_type] ??
                  t('library.page.albumDetailView.releaseKindFallback', {
                    defaultValue: 'Release',
                  })}
              </p>
              <div className={styles.detailTitleRow}>
                <MonitorToggle
                  entity="albums"
                  id={album.id}
                  monitored={album.monitored}
                  prominent
                />
                <h1 className={styles.title} title={album.title}>
                  {album.title}
                </h1>
                {/* #2046: reviewed and locked. only for what is on disk */}
                {album.tracks_present > 0 ? (
                  <ReviewLockButton
                    entity="album"
                    id={album.id}
                    name={album.title}
                    artistId={album.primary_artist?.id}
                    variant="hero"
                    onOpenAlbum={(next) =>
                      void navigate({ search: (previous) => ({ ...previous, album: next }) })
                    }
                  />
                ) : null}
                {/* #2287: the album's files below their quality profile, from
                    the album's own page too */}
                {album.tracks_present > 0 ? (
                  <AlbumUpgradeButton albumId={album.id} albumTitle={album.title} />
                ) : null}
                <AlbumOverflowMenu
                  album={{
                    id: album.id,
                    title: album.title,
                    year: album.year,
                    album_type: album.album_type,
                    release_date: album.release_date,
                    explicit: album.explicit,
                    label: album.label,
                    style: album.style,
                    mood: album.mood,
                    user_overrides: album.user_overrides,
                    quality_profile_id: album.quality_profile?.id ?? 1,
                    quality_profile_source: album.quality_profile_source,
                    quality_profile_explicit: album.quality_profile_explicit,
                    artist_name: album.primary_artist?.name,
                    image_url: album.image_url,
                    owns_files: album.tracks_present > 0,
                  }}
                  onDeleted={goBack}
                  onMerged={(kept) =>
                    void navigate({ search: (previous) => ({ ...previous, album: kept }) })
                  }
                />
              </div>
              <p className={styles.subtitle}>
                {[
                  album.primary_artist?.name,
                  album.album_type,
                  formatReleaseDate(album.release_date) ?? album.year,
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
              <div className={styles.detailLabels}>
                <span className={`${styles.detailLabel} ${styles.labelProfile}`}>
                  <SvgIcon name="star" />
                  {album.quality_profile
                    ? profileLabel(album.quality_profile.name, album.quality_profile_source)
                    : t('library.page.albumDetailView.noQualityProfile', {
                        defaultValue: 'No quality profile',
                      })}
                </span>
                <TrackPresence
                  present={album.tracks_present}
                  total={album.track_count}
                  locked={lockedIds.albums.has(album.id)}
                />

                {album.total_size_bytes > 0 ? (
                  <span className={styles.detailLabel}>
                    <SvgIcon name="folder" />
                    {formatFileSize(album.total_size_bytes)}
                  </span>
                ) : null}
                {album.tracks_present > 0 ? (
                  <AlbumTagHealthBadge albumId={album.id} canTag={canTag} />
                ) : null}
              </div>
              {album.genres.length > 0 ? (
                <p className={styles.genres}>{album.genres.join(', ')}</p>
              ) : null}
              <FromNetwork {...album.from_network} />
            </div>
          </header>
          {/* the page's own query: one request, and the table sees the
              tracklist build state (notice + polling) the page asked for */}
          <AlbumTrackTable
            albumId={album.id}
            resolve
            onAction={handleAction}
            currentArtistId={previousArtist}
            onOpenArtist={openTrackArtist}
          />
          <AlbumCredits albumId={album.id} />
          {modalAction && INTERACTIVE_RE.test(modalAction.action) ? (
            <InteractiveSearchModal
              initialQuery={buildSearchQuery(
                album.primary_artist?.name ?? '',
                modalAction.action,
                modalAction.entity,
              )}
              qualityProfile={album.quality_profile}
              entity={modalAction.entity}
              canWrite={canWish}
              onClose={() => setModalAction(null)}
            />
          ) : null}
        </>
      )}
    </div>
  );
}

/**
 * A debounced filter box that stays in step with the URL (iss29-B09).
 *
 * The inputs used to be uncontrolled (`defaultValue`), so React never touched
 * them again after mount: a browser Back — or any other navigation that changed
 * `q` — updated the results while the box kept showing the old text, and the
 * next keystroke re-applied that stale text. Local state keeps typing
 * responsive; the effect resyncs whenever the URL moves on its own.
 */
function useUrlSyncedFilter(
  urlValue: string | undefined,
  apply: (value: string) => void,
  delayMs = 300,
): { value: string; onChange: (next: string) => void } {
  const [value, setValue] = useState(urlValue ?? '');
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    setValue(urlValue ?? '');
  }, [urlValue]);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  return {
    value,
    onChange: (next: string) => {
      setValue(next);
      window.clearTimeout(timer.current);
      timer.current = window.setTimeout(() => apply(next), delayMs);
    },
  };
}

/** Filter for the release toggle: "My Library" keeps owned or wanted releases;
 *  "All Releases" shows the full provider discography. */
/** ldp-05: which artist view you land on depends on where you came from.
 *  Opening an artist from inside Library V2 always starts in the V2 shape —
 *  My Library, rich header, with discovery back on its cards default, regardless of what the previous
 *  artist's URL happened to carry. Coming from search is the opposite case
 *  and is set by the artist-detail route. */
function openArtistSearch<T extends Record<string, unknown>>(
  previous: T,
  artistId: number,
  header: LibraryV2ArtistPageHeader = 'rich',
) {
  return {
    ...previous,
    artist: artistId,
    album: undefined,
    releases: 'library' as const,
    releaseView: undefined,
    header,
  };
}

/** Open an artist from inside the library, in the header this profile picked
 *  for that (Tools → Customize Artist Page). */
function useOpenArtist() {
  const navigate = useNavigate();
  const header = useQuery(libraryV2UiPreferencesQueryOptions()).data?.artist_page?.header;
  return (artistId: number) =>
    void navigate({ search: (p) => openArtistSearch(p, artistId, header) });
}

function visibleReleases(
  entries: LibraryV2AlbumSummary[],
  mode: 'library' | 'all',
): LibraryV2AlbumSummary[] {
  // Discovery is the discography: a release held twice is one release
  if (mode === 'all') return releaseLeads(entries);
  // Guide §5: "My Library" is `origin='library' OR monitored`. A wanted TRACK
  // counts as much as a monitored release — bookmarking one top track used to
  // write a wishlist row the user could then not find anywhere in the library.
  return withoutShadowEntries(entries).filter(
    (e) => e.origin !== 'discography' || e.monitored || (e.monitored_tracks ?? 0) > 0,
  );
}

/** Decides whether the "All Releases" tab should trigger a discography
 *  fetch. Shared by both the explicit toggle click and the mount-time case
 *  (URL already has `releases=all`, e.g. from a bookmark/back-navigation) so
 *  the fetch isn't tied to a click event that may never fire. `alreadyAttempted`
 *  is a per-mode-switch guard: without it, a genuinely-empty provider
 *  discography (count stays 0 after a completed fetch) would re-trigger on
 *  every `discographyBusy` false-transition — an infinite fetch loop. */
/** A walked discography older than this is re-checked for new releases when
 *  All Releases / Discovery opens (e.g. an artist found through Search). */
export const DISCOGRAPHY_STALE_MS = 6 * 60 * 60 * 1000;

export function shouldAutoFetchDiscography(params: {
  discographyCount: number | undefined;
  discographyBusy: boolean;
  alreadyAttempted: boolean;
  /** the artist's `discography_synced_at` (UTC, SQLite format) */
  syncedAt?: string | null;
  now?: number;
}): boolean {
  const { discographyCount, discographyBusy, alreadyAttempted } = params;
  if (alreadyAttempted || discographyBusy || discographyCount === undefined) return false;
  if (discographyCount === 0) return true;
  // never walked, or long enough ago that new releases may be out
  const synced = params.syncedAt ? Date.parse(`${params.syncedAt.replace(' ', 'T')}Z`) : NaN;
  return Number.isNaN(synced) || (params.now ?? Date.now()) - synced > DISCOGRAPHY_STALE_MS;
}

/** B4: artist-toolbar decluttering — Preview Retag/Reorganize All/repair tools/
 *  Manual Import/Enrich are secondary "files & tools" actions, tucked behind
 *  one dropdown instead of five separate buttons next to the Lidarr-core
 *  primary bar (Refresh & Scan/Automatic Search/Interactive Search/Update
 *  Discography). */
/** The ui-preference sections each profile keeps for itself (the server's
 *  PROFILE_SECTIONS); a profile may change those without admin rights. */
const PROFILE_SECTIONS = new Set(['artist_toolbar', 'artist_page']);

/** The toolbar buttons that only show now and then, and when. */
const TOOLBAR_BUTTON_NOTES: Partial<Record<ArtistToolbarButton, string>> = {
  enhance_quality: i18nT('library.page.toolbarButtonNotes.enhanceQuality', {
    defaultValue: 'when files can be upgraded',
  }),
  review_lock: i18nT('library.page.toolbarButtonNotes.reviewLock', {
    defaultValue: 'for admins, or once locked',
  }),
  rename_hint: i18nT('library.page.toolbarButtonNotes.renameHint', {
    defaultValue: 'when files would move',
  }),
};

/** what a section is, under its name in View Settings */
const SECTION_HINTS: Partial<Record<LibraryViewSection, string>> = {
  your_plays: i18nT('library.page.sectionHints.yourPlays', {
    defaultValue: 'Your plays of this artist, month by month',
  }),
  most_played: i18nT('library.page.sectionHints.mostPlayed', {
    defaultValue: 'Their songs you play most',
  }),
  connections: i18nT('library.page.sectionHints.connections', {
    defaultValue: 'Who is in the band, and the bands they are in',
  }),
};

/** View Settings' artist page part, kept per profile: which toolbar buttons
 *  show, which header an artist opens with, which sections My Library and
 *  Discovery show and whether tracks offer Add to playlist. Each pick saves
 *  at once. */
function ArtistPageOptions({ prefs }: { prefs: LibraryV2UiPreferences | undefined }) {
  const { t } = useTranslation();
  const mutation = useUiPreferencesMutation();
  const addToPlaylist = prefs?.artist_page?.add_to_playlist !== false;
  const sectionGroup = (
    view: 'library_sections' | 'discovery_sections',
    title: string,
    hint: string,
  ) => (
    <SettingsGroup title={title} hint={hint}>
      <div
        className={ls.rows}
        role="group"
        aria-label={t('library.page.artistPageOptions.sectionsAria', {
          defaultValue: '{{title}} sections',
          title,
        })}
      >
        {Object.entries(LIBRARY_VIEW_SECTIONS).map(([key, label]) => {
          const checked = prefs?.artist_page?.[view]?.[key as LibraryViewSection] !== false;
          return (
            <SwitchRow
              key={key}
              label={label}
              sub={SECTION_HINTS[key as LibraryViewSection]}
              checked={checked}
              onChange={() => mutation.mutate({ artist_page: { [view]: { [key]: !checked } } })}
            />
          );
        })}
      </div>
    </SettingsGroup>
  );
  const headerChoice = (key: 'header' | 'header_elsewhere', label: string) => {
    const current = prefs?.artist_page?.[key] ?? 'rich';
    return (
      <div className={ls.stack}>
        <p className={ls.groupHint}>{label}</p>
        <div className={ls.choices} role="radiogroup" aria-label={label}>
          {(
            [
              [
                'rich',
                t('library.page.artistPageOptions.richHeader', { defaultValue: 'Rich header' }),
                t('library.page.artistPageOptions.richHeaderText', {
                  defaultValue: 'Photo, bio and top tracks.',
                }),
              ],
              [
                'compact',
                t('library.page.artistPageOptions.compactHeader', {
                  defaultValue: 'Compact header',
                }),
                t('library.page.artistPageOptions.compactHeaderText', {
                  defaultValue: 'A slim bar, straight to the releases.',
                }),
              ],
            ] as const
          ).map(([value, title, text]) => (
            <ChoiceCard
              key={value}
              name={`artist-page-${key}`}
              picture={value}
              title={title}
              text={text}
              checked={current === value}
              onChange={() => mutation.mutate({ artist_page: { [key]: value } })}
            />
          ))}
        </div>
      </div>
    );
  };
  return (
    <>
      <SettingsGroup
        title={t('library.page.artistPageOptions.toolbarTitle', { defaultValue: 'Artist toolbar' })}
        hint={t('library.page.artistPageOptions.toolbarHint', {
          defaultValue: 'The buttons this profile sees on an artist page. Tools always stays.',
        })}
      >
        {/* the page's own row of buttons: press one to hide it */}
        <div className={ls.toolbar}>
          {Object.entries(ARTIST_TOOLBAR_BUTTONS).map(([key, label]) => {
            const checked = prefs?.artist_toolbar?.[key as ArtistToolbarButton] !== false;
            const note = TOOLBAR_BUTTON_NOTES[key as ArtistToolbarButton];
            return (
              <ChipCheck
                key={key}
                label={label}
                note={note}
                title={
                  note
                    ? t('library.page.artistPageOptions.shownNote', {
                        defaultValue: 'Shown {{note}}',
                        note,
                      })
                    : undefined
                }
                checked={checked}
                onChange={() => mutation.mutate({ artist_toolbar: { [key]: !checked } })}
              />
            );
          })}
          <span
            className={`${ls.chip} ${ls.chipKeep}`}
            title={t('library.page.artistPageOptions.toolsAlways', {
              defaultValue: 'Tools always stays',
            })}
          >
            {t('library.page.artistPageOptions.tools', { defaultValue: 'Tools' })}
          </span>
        </div>
      </SettingsGroup>
      <SettingsGroup
        title={t('library.page.artistPageOptions.headerTitle', { defaultValue: 'Artist header' })}
      >
        <div className={ls.cols2}>
          {headerChoice(
            'header',
            t('library.page.artistPageOptions.headerFromLibrary', {
              defaultValue: 'Opening an artist from the library',
            }),
          )}
          {headerChoice(
            'header_elsewhere',
            t('library.page.artistPageOptions.headerElsewhere', {
              defaultValue: 'From Search, Discover and elsewhere',
            }),
          )}
        </div>
      </SettingsGroup>
      <div className={ls.cols2}>
        {sectionGroup(
          'library_sections',
          t('library.page.artistPageOptions.myLibraryTitle', { defaultValue: 'My Library' }),
          t('library.page.artistPageOptions.myLibraryHint', {
            defaultValue: "What an artist's My Library view shows.",
          }),
        )}
        {sectionGroup(
          'discovery_sections',
          t('library.page.artistPageOptions.discoveryTitle', { defaultValue: 'Discovery' }),
          t('library.page.artistPageOptions.discoveryHint', {
            defaultValue: 'What the Discovery view shows.',
          }),
        )}
      </div>
      <SettingsGroup
        title={t('library.page.artistPageOptions.trackActionsTitle', {
          defaultValue: 'Track actions',
        })}
        hint={t('library.page.artistPageOptions.trackActionsHint', {
          defaultValue: "The buttons next to search in the track table's Actions column.",
        })}
      >
        <div className={ls.rows}>
          <SwitchRow
            label={t('library.page.artistPageOptions.addToPlaylist', {
              defaultValue: 'Add to playlist',
            })}
            checked={addToPlaylist}
            onChange={() => mutation.mutate({ artist_page: { add_to_playlist: !addToPlaylist } })}
          />
        </div>
      </SettingsGroup>
    </>
  );
}

/** Tools → View Settings: the track table's gear dialog, opened without a
 *  table. A profile without admin rights changes only its artist page part
 *  (the table layout is the admin's), so that is all it gets. */
function ViewSettingsDialog({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const canWrite = useLibraryV2CanWrite();
  const prefs = useQuery(libraryV2UiPreferencesQueryOptions()).data;
  const mutation = useUiPreferencesMutation();
  if (!canWrite) {
    return (
      <ModalShell
        title={t('library.page.viewSettings.title', { defaultValue: 'View Settings' })}
        description={t('library.page.viewSettings.description', {
          defaultValue:
            'Applies across the whole Library, on every artist and album, for this profile.',
        })}
        onClose={onClose}
      >
        <div className={ls.sheetShell}>
          <div className={ls.pane}>
            <ArtistPageOptions prefs={prefs} />
          </div>
        </div>
      </ModalShell>
    );
  }
  const table = prefs?.track_table;
  const columnWidths = table?.column_widths ?? DEFAULT_TRACK_TABLE_COLUMN_WIDTHS;
  return (
    <TrackTableOptionsMenu
      onClose={onClose}
      columns={{ ...(table?.columns ?? DEFAULT_TRACK_TABLE_COLUMNS), title: true }}
      columnOrder={mergeTrackColumnOrder(table?.column_order, TRACK_COLUMN_ORDER)}
      showAllProviders={table?.show_all_match_providers ?? false}
      columnWidths={columnWidths}
      onResetColumnWidths={() =>
        mutation.mutate({
          track_table: {
            column_widths: Object.fromEntries(Object.keys(columnWidths).map((key) => [key, null])),
          },
        })
      }
    />
  );
}

function ArtistToolsMenu({
  artistId,
  artistName,
  onRetag,
  onUseFileTags,
  onReorganizeAll,
  onMaintenance,
  onManualImport,
  onEditMetadata,
  onPhoto,
  onManageTracks,
  onUpdateDiscography,
  onServerSync,
  onDelete,
  onViewSettings,
  discographyBusy,
}: {
  artistId: number;
  artistName: string;
  onRetag: () => void;
  /** #2070: the Library takes what the artist's files say */
  onUseFileTags: () => void;
  onReorganizeAll: () => void;
  onMaintenance: () => void;
  onManualImport: () => void;
  onEditMetadata: () => void;
  onPhoto: () => void;
  onManageTracks: () => void;
  onUpdateDiscography: () => void;
  onServerSync?: () => void;
  onDelete: () => void;
  onViewSettings: () => void;
  discographyBusy: boolean;
}) {
  const { t } = useTranslation();
  const canWrite = useLibraryV2CanWrite();
  const [open, setOpen] = useState(false);
  const [showSubmenu, setShowSubmenu] = useState(false);
  const [showExport, setShowExport] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);
  // Enrich unfolds to the left of the panel, a submenu like any other; the
  // panel scrolls, so inside it the list could only open in place. Where the
  // screen has no room on the left (a phone) it still does
  const panelRef = useRef<HTMLDivElement>(null);
  const enrichRef = useRef<HTMLButtonElement>(null);
  const flyoutRef = useRef<HTMLDivElement>(null);
  const [flyoutAt, setFlyoutAt] = useState<CSSProperties | 'inline' | null>(null);
  useLayoutEffect(() => {
    const [wrap, panel, button, flyout] = [wrapRef, panelRef, enrichRef, flyoutRef].map((ref) =>
      ref.current?.getBoundingClientRect(),
    );
    if (!showSubmenu || !wrap || !panel || !button || !flyout) return setFlyoutAt(null);
    if (panel.left - flyout.width - 6 < 8) return setFlyoutAt('inline');
    const top = Math.max(8, Math.min(button.top - 7, window.innerHeight - 8 - flyout.height));
    setFlyoutAt({ top: top - wrap.top, right: wrap.right - panel.left + 6 });
  }, [showSubmenu]);
  const enrich = (
    <EnrichDropdown
      entity="artists"
      entityId={artistId}
      entityName={artistName}
      insideRefs={[wrapRef]}
      onClose={() => {
        setOpen(false);
        setShowSubmenu(false);
      }}
    />
  );
  useEffect(() => {
    if (!open) return;
    function onDocClick(e: MouseEvent) {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
        setShowSubmenu(false);
      }
    }
    document.addEventListener('mousedown', onDocClick);
    return () => document.removeEventListener('mousedown', onDocClick);
  }, [open]);
  const item = (
    label: string,
    icon: IconName,
    action: () => void,
    write = true,
    danger = false,
    busy = false,
  ) =>
    // #2210: what a member can't do isn't offered to them
    write && !canWrite ? null : (
      <button
        type="button"
        className={`${styles.overflowMenuItem} ${danger ? styles.overflowMenuItemDanger : ''}`}
        disabled={busy}
        onClick={() => {
          action();
          setOpen(false);
          setShowSubmenu(false);
        }}
      >
        <SvgIcon name={icon} />
        {label}
      </button>
    );
  return (
    <span
      ref={wrapRef}
      className={styles.overflowWrap}
      onClick={(e) => e.stopPropagation()}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          setOpen(false);
          setShowSubmenu(false);
          wrapRef.current?.querySelector('button')?.focus();
        }
      }}
    >
      <button
        type="button"
        className={styles.toolButton}
        aria-expanded={open}
        aria-controls="artist-tools-panel"
        onClick={() => {
          setOpen((v) => !v);
          setShowSubmenu(false);
        }}
      >
        <SvgIcon name="organize" />
        <span>{t('library.page.artistToolsMenu.tools', { defaultValue: 'Tools' })}</span>
        <span aria-hidden="true">⌄</span>
      </button>
      {open ? (
        <div
          id="artist-tools-panel"
          ref={panelRef}
          className={`${styles.overflowMenu} ${styles.artistToolsPanel} ${styles.alignRight}`}
          onScroll={() => setShowSubmenu(false)}
        >
          {canWrite ? (
            <div className={styles.toolMenuHeading}>
              {t('library.page.artistToolsMenu.filesHeading', { defaultValue: 'Files' })}
            </div>
          ) : null}
          {/* #2210: managing an artist's files and duplicates is the admin's */}
          {item(
            t('library.page.artistToolsMenu.manageTracks', { defaultValue: 'Manage Tracks' }),
            'tracks',
            onManageTracks,
          )}
          {item(
            t('library.page.artistToolsMenu.previewRetag', { defaultValue: 'Preview Retag' }),
            'edit',
            onRetag,
          )}
          {item(
            t('library.page.artistToolsMenu.useFileTags', { defaultValue: 'Use File Tags' }),
            'edit',
            onUseFileTags,
          )}
          {item(
            t('library.page.artistToolsMenu.previewRename', {
              defaultValue: 'Preview Rename / Organize',
            }),
            'organize',
            onReorganizeAll,
          )}
          {item(
            t('library.page.artistToolsMenu.manualImport', { defaultValue: 'Manual Import' }),
            'download',
            onManualImport,
          )}
          {onServerSync
            ? item(
                t('library.page.artistToolsMenu.syncFromMediaServer', {
                  defaultValue: 'Sync from media server',
                }),
                'refresh',
                onServerSync,
              )
            : null}
          {canWrite ? (
            <div className={styles.toolMenuHeading}>
              {t('library.page.artistToolsMenu.metadataHeading', { defaultValue: 'Metadata' })}
            </div>
          ) : null}
          {item(
            t('library.page.artistToolsMenu.editMetadata', { defaultValue: 'Edit Metadata' }),
            'edit',
            onEditMetadata,
          )}
          {item(
            t('library.page.artistToolsMenu.changePhoto', { defaultValue: 'Change Photo' }),
            'cover',
            onPhoto,
          )}
          {item(
            discographyBusy
              ? t('library.page.artistToolsMenu.updatingDiscography', {
                  defaultValue: 'Updating Discography…',
                })
              : t('library.page.artistToolsMenu.updateDiscography', {
                  defaultValue: 'Update Discography',
                }),
            'refresh',
            onUpdateDiscography,
            true,
            false,
            discographyBusy,
          )}
          {canWrite ? (
            <div className={styles.submenuContainer}>
              <button
                ref={enrichRef}
                type="button"
                className={styles.overflowMenuItem}
                aria-expanded={showSubmenu}
                onClick={() => setShowSubmenu((v) => !v)}
              >
                <SvgIcon name="refresh" />
                {t('library.page.artistToolsMenu.enrich', { defaultValue: 'Enrich…' })}{' '}
                <span className={styles.submenuChevron}>{flyoutAt === 'inline' ? '⌄' : '‹'}</span>
              </button>
              {showSubmenu && flyoutAt === 'inline' ? enrich : null}
            </div>
          ) : null}
          <div className={styles.toolMenuHeading}>
            {t('library.page.artistToolsMenu.maintenanceHeading', { defaultValue: 'Maintenance' })}
          </div>
          {item(
            t('library.page.artistToolsMenu.libraryHealth', {
              defaultValue: 'Library Health & Repair',
            }),
            'settings',
            onMaintenance,
          )}
          {item(
            t('library.page.artistToolsMenu.exportArtists', { defaultValue: 'Export Artists…' }),
            'download',
            () => setShowExport(true),
            false,
          )}
          {/* anyone may report (upstream's library-artist Report button); the
              issue names this Library v2 row, which api/issues snapshots */}
          {item(
            t('library.page.artistToolsMenu.reportProblem', { defaultValue: 'Report a Problem…' }),
            'info',
            () => window.showReportIssueModal?.('artist', artistId, artistName, ''),
            false,
          )}
          <div className={styles.toolMenuHeading}>
            {t('library.page.artistToolsMenu.pageHeading', { defaultValue: 'Page' })}
          </div>
          {item(
            t('library.page.artistToolsMenu.viewSettings', { defaultValue: 'View Settings…' }),
            'settings',
            onViewSettings,
            false,
          )}
          {canWrite ? <div className={styles.toolMenuDivider} /> : null}
          {item(
            t('library.page.artistToolsMenu.deleteArtist', { defaultValue: 'Delete Artist…' }),
            'delete',
            onDelete,
            true,
            true,
          )}
        </div>
      ) : null}
      {open && showSubmenu && flyoutAt !== 'inline' ? (
        <div
          ref={flyoutRef}
          className={styles.toolsFlyout}
          style={flyoutAt ?? { visibility: 'hidden' }}
        >
          {enrich}
        </div>
      ) : null}
      {showExport ? (
        <ExportArtistsModal initialScope="library" onClose={() => setShowExport(false)} />
      ) : null}
    </span>
  );
}

// --- ldp-01…ldp-07: legacy artist hero, card grid and discovery mode --------
//
// Ported, not re-imagined (issues §28.5). The markup and every class name come
// straight from the legacy artist page (`webui/index.html:4565-4655` and
// `4676ff`) so `style.css` — which the React app already loads, unscoped —
// dresses these components exactly as it dressed the originals. What changes
// is only the plumbing: DOM mutation becomes React state, `getElementById`
// becomes props/queries, and legacy action names become V2 semantics.

function releaseYear(releaseDate: string | null | undefined, year: number | null | undefined) {
  const fromDate = /^(\d{4})/.exec(String(releaseDate ?? ''))?.[1];
  const parsed = Number(fromDate ?? year ?? 0);
  return parsed > 1900 && parsed <= new Date().getFullYear() + 1 ? String(parsed) : '';
}

/** One card, in the shape both sources can produce: a catalogue release and a
 *  provider-only release from the discovery endpoint. */
interface DiscographyCard {
  key: string;
  /** Only a catalogue release has one; a provider-only release does not. */
  albumId?: number;
  providerId?: string;
  monitored: boolean;
  /** #1067: set only on a "+ Other sources" card — the source that lists it. */
  gapSource?: string;
  /** #2050: with "+ Other sources" on, a release you don't own says which
   *  source lists it, so a page of mixed sources reads the same on every card */
  listedOn?: string;
  title: string;
  albumType: string;
  year: string;
  imageUrl: string;
  /** the provider's cover, painted while a cold local one is built */
  remoteImageUrl?: string | null;
  explicit: boolean;
  /** `null` while ownership is undetermined — legacy's "checking" state. */
  owned: boolean | null;
  ownedTracks: number;
  totalTracks: number;
  releaseDate?: string | null;
  musicbrainzId?: string | null;
  /** "2 copies": the release is in the library more than once */
  copies?: string;
}

function catalogueCard(album: LibraryV2AlbumSummary): DiscographyCard {
  return {
    key: `lib2-${album.id}`,
    albumId: album.id,
    monitored: album.monitored,
    title: album.title,
    albumType: album.album_type,
    year: releaseYear(album.release_date, album.year),
    // ldp-07: a pure discography row already carries the provider CDN url
    // here; an owned release carries its local cached cover.
    imageUrl: album.image_url ?? album.remote_image_url ?? '',
    remoteImageUrl: album.remote_image_url ?? null,
    explicit: album.explicit === true,
    owned: album.tracks_present > 0,
    ownedTracks: album.tracks_present,
    totalTracks: album.track_count,
    musicbrainzId: album.musicbrainz_id ?? null,
    copies: copiesNote(album),
  };
}

function providerCard(release: ProviderRelease): DiscographyCard {
  const completion = release.track_completion ?? null;
  return {
    key: `provider-${release.id}`,
    providerId: String(release.id),
    monitored: false,
    title: release.title || release.name || '',
    albumType: release.album_type || 'album',
    year: releaseYear(release.release_date, release.year),
    imageUrl: release.image_url ?? '',
    explicit: release.explicit === true,
    owned: release.owned ?? null,
    ownedTracks: completion?.owned_tracks ?? 0,
    totalTracks: completion?.total_tracks ?? 0,
    releaseDate: release.release_date,
    musicbrainzId: release.musicbrainz_release_id ?? null,
  };
}

/** The completion badge pinned to a card's corner (`library.js:2181-2220`). */
export function completionOverlay(
  card: Pick<DiscographyCard, 'owned' | 'ownedTracks' | 'totalTracks'>,
  locked = false,
): {
  cls: string;
  label: string;
} {
  if (card.owned === null)
    return {
      cls: 'checking',
      label: i18nT('library.page.completionOverlay.checking', { defaultValue: 'Checking…' }),
    };
  // #2119: locked means done, so it reads like a finished album
  if (locked && card.ownedTracks > 0)
    return { cls: 'completed', label: `${card.ownedTracks}/${card.ownedTracks}` };
  if (card.totalTracks === 0)
    return {
      cls: card.owned ? 'completed' : 'missing',
      label: card.owned
        ? i18nT('library.page.completionOverlay.owned', { defaultValue: 'Owned' })
        : i18nT('library.page.completionOverlay.missing', { defaultValue: 'Missing' }),
    };
  return {
    cls:
      card.ownedTracks >= card.totalTracks
        ? 'completed'
        : card.ownedTracks > 0
          ? 'partial'
          : 'missing',
    label: `${card.ownedTracks}/${card.totalTracks}`,
  };
}

/** ldp-03: the legacy tile grid, as the alternative to the V2 track table. */
function ReleaseCardGrid({
  cards,
  onOpen,
  openTitle,
  extras,
}: {
  cards: DiscographyCard[];
  onOpen?: (card: DiscographyCard) => void;
  openTitle?: string;
  /** play button and musicbrainz link, dev's release card extras */
  extras?: (card: DiscographyCard) => ReactNode;
}) {
  const { t } = useTranslation();
  const lockedIds = useLockedIds();
  if (cards.length === 0) return null;
  return (
    <div className="releases-grid">
      {cards.map((card, index) => {
        const flags = classifyReleaseContent({
          title: card.title,
          album_type: card.albumType,
        });
        const overlay = completionOverlay(card, lockedIds.albums.has(card.albumId ?? -1));
        const state = card.owned ? '' : card.owned === null ? ' checking' : ' missing';
        return (
          <div
            key={card.key}
            className={`release-card album-card${state}`}
            data-is-live={String(flags.isLive)}
            data-is-compilation={String(flags.isCompilation)}
            data-is-featured={String(flags.isFeatured)}
            title={onOpen ? openTitle : card.title}
            style={{ animation: cardFadeIn(index) }}
            onClick={onOpen ? () => onOpen(card) : undefined}
          >
            {/* an img, not legacy's lazy css background: a cover still being
                built answers 404, and a background can't notice, so the tile
                stayed empty for good */}
            <div className="album-card-image">
              {card.imageUrl ? (
                <LibraryCover
                  src={card.imageUrl}
                  remote={card.remoteImageUrl}
                  className={styles.releaseCardCover}
                  fallback={null}
                />
              ) : null}
            </div>
            {card.albumId ? (
              <div className={styles.cardMonitor} onClick={(e) => e.stopPropagation()}>
                <MonitorToggle entity="albums" id={card.albumId} monitored={card.monitored} />
              </div>
            ) : null}
            {overlay ? (
              <div
                className={`completion-overlay ${overlay.cls} ${styles.releasePresence}`}
                title={
                  card.totalTracks > 0
                    ? t('library.page.releaseCardGrid.overlayTitle', {
                        owned: card.ownedTracks,
                        count: card.totalTracks,
                        defaultValue_one: '{{owned}} of {{count}} track in your library',
                        defaultValue_other: '{{owned}} of {{count}} tracks in your library',
                      })
                    : overlay.label
                }
              >
                <span className="completion-status">{overlay.label}</span>
              </div>
            ) : null}
            <div className="album-card-content">
              <div className="album-card-name" title={card.title}>
                {card.title}
                {card.explicit ? <span className="explicit-badge">E</span> : null}
              </div>
              {card.year || card.copies ? (
                <div
                  className="album-card-year"
                  title={
                    card.copies
                      ? t('library.page.releaseCardGrid.copiesTitle', {
                          copies: card.copies,
                          defaultValue:
                            'You have this release as {{copies}}. My Library shows each one.',
                        })
                      : undefined
                  }
                >
                  {[card.year, card.copies].filter(Boolean).join(' · ')}
                </div>
              ) : null}
            </div>
            {card.gapSource ? (
              <div
                className="gapfill-source-badge"
                title={t('library.page.releaseCardGrid.onlyListedTitle', {
                  source: gapSourceLabel(card.gapSource),
                  defaultValue: 'Only listed on {{source}}: opens and downloads from there',
                })}
              >
                {gapSourceLabel(card.gapSource)}
              </div>
            ) : card.listedOn ? (
              <div
                className="gapfill-source-badge"
                title={t('library.page.releaseCardGrid.listedTitle', {
                  source: gapSourceLabel(card.listedOn),
                  defaultValue: 'Listed on {{source}}',
                })}
              >
                {gapSourceLabel(card.listedOn)}
              </div>
            ) : null}
            {extras?.(card)}
          </div>
        );
      })}
    </div>
  );
}

/** The legacy section wrapper — and it is load-bearing, not decoration:
 *  `.release-card` carries a fixed `height: 300px` that only
 *  `.discography-sections .release-card { height: fit-content }` cancels.
 *  Rendering the cards outside this ancestry left every card 300px tall while
 *  `.album-card`'s `aspect-ratio: 1` fought it, so the covers overlapped. */
function DiscographySections({ children }: { children: ReactNode }) {
  return <div className="discography-sections">{children}</div>;
}

function DiscographySection({
  title,
  stats,
  children,
}: {
  title: string;
  stats?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="discography-section">
      <div className="section-header">
        <h3>{title}</h3>
        {stats ? <div className="section-stats">{stats}</div> : null}
      </div>
      {children}
    </div>
  );
}

const CONTENT_LABELS = {
  featured: i18nT('library.page.contentLabels.featured', { defaultValue: 'Featured' }),
} as const;

/** How a release card reads to the section sorter. */
function describeCard(card: DiscographyCard) {
  return { title: card.title, album_type: card.albumType };
}

/** The Show pills: Albums, EPs and Singles always, and each further kind the
 *  artist has a release of (#2055). */
function shownSections(counts: Readonly<Record<DiscographySection, number>>) {
  return DISCOGRAPHY_SECTIONS.filter(
    (section) => (BASE_SECTIONS as readonly string[]).includes(section) || counts[section] > 0,
  );
}
const OWNERSHIP_LABELS = {
  all: i18nT('library.page.ownershipLabels.all', { defaultValue: 'All' }),
  owned: i18nT('library.page.ownershipLabels.owned', { defaultValue: 'Owned' }),
  missing: i18nT('library.page.ownershipLabels.missing', { defaultValue: 'Missing' }),
} as const;

/** ldp-04: Show / Include / Status, straight from `index.html:4676ff`. */
function DiscographyFilterBar({
  state,
  onChange,
  counts,
  otherSources,
  onToggleOtherSources,
  otherSourcesBusy,
}: {
  state: DiscographyFilterState;
  onChange: (next: DiscographyFilterState) => void;
  /** how many releases each section holds, before any filter */
  counts: Readonly<Record<DiscographySection, number>>;
  /** #1067 "+ Other sources": omitted when there is no provider id to ask
   *  with, because the endpoint refuses to name-search on purpose. */
  otherSources?: boolean;
  onToggleOtherSources?: () => void;
  otherSourcesBusy?: boolean;
}) {
  const { t } = useTranslation();
  return (
    <div className="discography-filters">
      <div className="filter-group">
        <span className="filter-label">
          {t('library.page.discographyFilterBar.show', { defaultValue: 'Show' })}
        </span>
        {shownSections(counts).map((key) => (
          <button
            key={key}
            type="button"
            className={`discography-filter-btn${state.categories[key] ? ' active' : ''}`}
            aria-pressed={state.categories[key]}
            data-section={key}
            onClick={() =>
              onChange({
                ...state,
                categories: {
                  ...state.categories,
                  [key]: !state.categories[key],
                },
              })
            }
          >
            {SECTION_LABELS[key]}
            {counts[key] > 0 ? (
              <span className="filter-count" aria-hidden="true">
                {counts[key]}
              </span>
            ) : null}
          </button>
        ))}
      </div>
      <div className="filter-divider" />
      <div className="filter-group">
        <span className="filter-label">
          {t('library.page.discographyFilterBar.include', { defaultValue: 'Include' })}
        </span>
        {(Object.keys(CONTENT_LABELS) as (keyof typeof CONTENT_LABELS)[]).map((key) => (
          <button
            key={key}
            type="button"
            className={`discography-filter-btn${state.content[key] ? ' active' : ''}`}
            onClick={() =>
              onChange({
                ...state,
                content: { ...state.content, [key]: !state.content[key] },
              })
            }
          >
            {CONTENT_LABELS[key]}
          </button>
        ))}
      </div>
      <div className="filter-divider" />
      <div className="filter-group">
        <span className="filter-label">
          {t('library.page.discographyFilterBar.status', { defaultValue: 'Status' })}
        </span>
        {(Object.keys(OWNERSHIP_LABELS) as DiscographyOwnership[]).map((key) => (
          <button
            key={key}
            type="button"
            className={`discography-filter-btn${state.ownership === key ? ' active' : ''}`}
            onClick={() => onChange({ ...state, ownership: key })}
          >
            {OWNERSHIP_LABELS[key]}
          </button>
        ))}
      </div>
      {onToggleOtherSources ? (
        <>
          <div className="filter-divider" />
          <div className="filter-group">
            <span className="filter-label">
              {t('library.page.discographyFilterBar.sources', { defaultValue: 'Sources' })}
            </span>
            <button
              type="button"
              className={`discography-filter-btn${otherSources ? ' active' : ''}`}
              title={t('library.page.discographyFilterBar.otherSourcesTitle', {
                defaultValue:
                  'Also list releases your other metadata sources know about — each is marked with the source that has it (#1067)',
              })}
              onClick={onToggleOtherSources}
            >
              {otherSourcesBusy
                ? t('library.page.discographyFilterBar.loading', { defaultValue: 'Loading…' })
                : t('library.page.discographyFilterBar.otherSources', {
                    defaultValue: '+ Other sources',
                  })}
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}

/** ldp-05/ldp-06: the legacy hero's Top Tracks column. The row action is
 *  Bookmark with V2 monitoring semantics — never legacy's "Add to Wishlist"
 *  and never "Download": bookmarking states intent, the pipeline decides when
 *  to act on it (guide §2.2). */
type BookmarkState = { status: 'busy' | 'done' } | { status: 'error'; message: string };

function TopTracksSidebar({
  artistName,
  providerId,
  source,
}: {
  artistName: string;
  providerId: string | null;
  source: string;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [bookmarked, setBookmarked] = useState<Record<string, BookmarkState>>({});
  const [bulk, setBulk] = useState<{ done: number; total: number } | null>(null);
  const topTracks = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'top-tracks', providerId, artistName],
    queryFn: () => fetchArtistTopTracks({ providerId, name: artistName }),
    enabled: Boolean(artistName),
    staleTime: 5 * 60_000,
  });
  const tracks = topTracks.data?.tracks ?? [];
  // Legacy offered its row action only on the provider pass, and for a real
  // reason: a Last.fm row is a name and a playcount, with no album and no
  // ids. Bookmarking one of those invented an album named after the track
  // that matched nothing, so its tracklist could never resolve. Those rows
  // stay display-only here too.
  // and only for a profile that may wish: the add answers 403 otherwise
  const canWish = useLibraryV2CanWish();
  const bookmarkable = topTracks.data?.kind === 'provider' && canWish;
  // Identify against the provider that actually answered, not against the id
  // namespace the artist row happens to carry.
  const trackSource = topTracks.data?.source || source;
  const trackArtistId = topTracks.data?.resolvedArtistId ?? providerId;
  const titles = tracks.map((track) => track.name);
  // The tick is a fact about the library, not about this component's
  // lifetime: without this the bookmark looked applied until the next reload.
  const status = useQuery({
    queryKey: [
      ...LIBRARY_V2_QUERY_KEY,
      'top-track-status',
      trackSource,
      trackArtistId,
      artistName,
      titles,
    ],
    queryFn: () =>
      fetchLibraryV2DiscoveryTrackStatus({
        source: trackSource,
        artistName,
        artistProviderId: trackArtistId,
        titles,
      }),
    enabled: bookmarkable && titles.length > 0,
  });
  if (topTracks.isLoading || tracks.length === 0) return null;

  function stateOf(track: ArtistTopTrack): BookmarkState | undefined {
    const local = bookmarked[track.name];
    if (local) return local;
    return status.data?.[track.name]?.monitored ? { status: 'done' } : undefined;
  }

  async function bookmark(track: ArtistTopTrack) {
    setBookmarked((s) => ({ ...s, [track.name]: { status: 'busy' } }));
    try {
      await monitorLibraryV2DiscoveryTrack({
        source: trackSource,
        artistName,
        artistProviderId: trackArtistId,
        trackTitle: track.name,
        trackProviderId: track.id ?? null,
        albumTitle: track.album?.name ?? null,
        albumProviderId: track.album?.id ?? null,
      });
      setBookmarked((s) => ({ ...s, [track.name]: { status: 'done' } }));
      // Not awaited: refreshing the whole Library V2 cache is a page-wide refetch, and blocking
      // the tick on it made bookmarking a top-ten list feel like ten page loads. The rows are
      // independent, so the next bookmark can start immediately.
      void invalidateLibraryV2(queryClient);
    } catch (error) {
      setBookmarked((s) => ({
        ...s,
        [track.name]: {
          status: 'error',
          message: mutationErrorMessage(
            error,
            t('library.page.topTracksSidebar.addFailed', {
              defaultValue: 'Could not add it to your Wishlist',
            }),
          ),
        },
      }));
    }
  }

  // Monitor All: every top track not wanted yet, one after another through
  // the same bookmark as the row buttons (each may materialize its album).
  const unmonitored = tracks.filter((track) => {
    const state = stateOf(track)?.status;
    return state !== 'done' && state !== 'busy';
  });
  async function monitorAll() {
    const todo = unmonitored;
    setBulk({ done: 0, total: todo.length });
    for (const [index, track] of todo.entries()) {
      await bookmark(track);
      setBulk({ done: index + 1, total: todo.length });
    }
    setBulk(null);
  }

  return (
    <div className="artist-hero-right">
      <div className="hero-sidebar-title">
        {topTracks.data?.kind === 'lastfm'
          ? popularTracksTitle(topTracks.data.source)
          : t('library.page.topTracksSidebar.topTracks', { defaultValue: 'Top Tracks' })}
      </div>
      <div className="hero-top-tracks">
        {tracks.map((track, index) => {
          const state = stateOf(track);
          return (
            <div className="hero-top-track" key={`${track.name}-${index}`}>
              <span className="hero-top-track-num">{index + 1}</span>
              <span className="hero-top-track-name" title={track.name}>
                {track.name}
              </span>
              <OwnedTopTrackActions
                track={track}
                artistName={artistName}
                artistId={trackArtistId}
                downloadable={bookmarkable}
              />
              {track.playcount ? (
                <span className="hero-top-track-plays">{formatCompactNumber(track.playcount)}</span>
              ) : null}
              {bookmarkable ? (
                <button
                  type="button"
                  className="hero-top-track-download"
                  disabled={state?.status === 'busy' || state?.status === 'done'}
                  title={
                    state?.status === 'error'
                      ? state.message
                      : state?.status === 'done'
                        ? t('library.page.topTracksSidebar.onWishlist', {
                            defaultValue: 'On your Wishlist',
                          })
                        : t('library.page.topTracksSidebar.addToWishlist', {
                            defaultValue: 'Add to Wishlist',
                          })
                  }
                  onClick={(e) => {
                    e.stopPropagation();
                    void bookmark(track);
                  }}
                >
                  <WishlistIcon on={state?.status === 'done'} />
                </button>
              ) : null}
            </div>
          );
        })}
      </div>
      {bookmarkable ? (
        <div className={styles.topTracksBulk}>
          <button
            type="button"
            className={`hero-top-tracks-download-all ${styles.topTracksMonitorAll}`}
            disabled={bulk !== null || unmonitored.length === 0}
            title={t('library.page.topTracksSidebar.addAllTitle', {
              defaultValue: 'Add every top track to your Wishlist',
            })}
            onClick={(e) => {
              e.stopPropagation();
              void monitorAll();
            }}
          >
            {bulk
              ? t('library.page.topTracksSidebar.adding', {
                  done: bulk.done,
                  total: bulk.total,
                  defaultValue: 'Adding… {{done}}/{{total}}',
                })
              : unmonitored.length === 0
                ? t('library.page.topTracksSidebar.allOnWishlist', {
                    defaultValue: 'All on Wishlist',
                  })
                : t('library.page.topTracksSidebar.addAll', {
                    defaultValue: 'Add All to Wishlist',
                  })}
          </button>
          <OwnedTopTracksDownloadAll
            tracks={tracks}
            source={trackSource}
            artistName={artistName}
            artistId={trackArtistId}
          />
        </div>
      ) : null}
    </div>
  );
}

/** ldp-05: the legacy hero's enrichment rings — per provider, the share of
 *  this artist's tracks that actually carry that provider's id. Ported from
 *  `renderArtistEnrichmentCoverage` (`library.js:1188`) including its class
 *  names and SVG geometry, so `style.css` renders it identically. */
const ENRICH_SERVICES_COVERAGE =
  'spotify musicbrainz deezer lastfm itunes audiodb discogs genius tidal qobuz bandcamp'
    .split(' ')
    .flatMap((key) => PROVIDER_BY_KEY.get(key) ?? []);

const RING_RADIUS = 20;
const RING_CIRCUMFERENCE = 2 * Math.PI * RING_RADIUS;

function EnrichmentCoverage({ coverage }: { coverage: Record<string, number> }) {
  const { t } = useTranslation();
  // the services that know this artist lead, strongest first. a row of zeros
  // said nothing and was the loudest thing in the hero, so they wait behind
  // one quiet toggle.
  const [showUnmatched, setShowUnmatched] = useState(false);
  if (!coverage.total_tracks) return null;
  const scored = ENRICH_SERVICES_COVERAGE.map((service) => ({
    service,
    pct: coverage[service.key] ?? 0,
  }));
  const matched = scored.filter((entry) => entry.pct > 0).sort((a, b) => b.pct - a.pct);
  const unmatched = scored.filter((entry) => entry.pct <= 0);
  const shown = showUnmatched ? [...matched, ...unmatched] : matched;
  return (
    <div className="artist-enrichment-coverage">
      <div className="artist-enrich-title">
        {t('library.page.enrichmentCoverage.title', { defaultValue: 'Enrichment Coverage' })}
        <span className={styles.enrichSummary}>
          {matched.length
            ? t('library.page.enrichmentCoverage.matchedCount', {
                matched: matched.length,
                count: scored.length,
                defaultValue_one: '{{matched}} of {{count}} service',
                defaultValue_other: '{{matched}} of {{count}} services',
              })
            : t('library.page.enrichmentCoverage.noneMatched', {
                defaultValue: 'no service has matched yet',
              })}
        </span>
      </div>
      {shown.length ? (
        <div className="artist-enrich-grid">
          {shown.map(({ service, pct }) => {
            const offset = RING_CIRCUMFERENCE - (RING_CIRCUMFERENCE * pct) / 100;
            return (
              <div
                className={`artist-enrich-circle${pct > 0 ? '' : ` ${styles.enrichUnmatched}`}`}
                key={service.key}
                title={t('library.page.enrichmentCoverage.serviceTracksTitle', {
                  service: service.label,
                  percent: Math.round(pct),
                  defaultValue: "{{service}}: {{percent}}% of this artist's tracks",
                })}
              >
                <div className="artist-enrich-ring">
                  <svg viewBox="0 0 48 48">
                    <circle className="ring-bg" cx="24" cy="24" r={RING_RADIUS} />
                    <circle
                      className="ring-fill"
                      cx="24"
                      cy="24"
                      r={RING_RADIUS}
                      stroke={service.color}
                      strokeDasharray={RING_CIRCUMFERENCE.toFixed(1)}
                      strokeDashoffset={offset.toFixed(1)}
                    />
                  </svg>
                  <span className="ring-pct">{Math.round(pct)}</span>
                </div>
                <span className="artist-enrich-label">{service.label}</span>
              </div>
            );
          })}
        </div>
      ) : null}
      {unmatched.length ? (
        <button
          type="button"
          className={styles.enrichToggle}
          aria-expanded={showUnmatched}
          onClick={() => setShowUnmatched((v) => !v)}
        >
          {showUnmatched
            ? t('library.page.enrichmentCoverage.hideUnmatched', { defaultValue: 'Hide unmatched' })
            : t('library.page.enrichmentCoverage.moreUnmatched', {
                count: unmatched.length,
                defaultValue_one: '+ {{count}} unmatched',
                defaultValue_other: '+ {{count}} unmatched',
              })}
        </button>
      ) : null}
    </div>
  );
}

/** ldp-05: the legacy hero, structurally identical to
 *  `index.html:4565-4655` — image column, info column, top-tracks column —
 *  because that is what `style.css` lays out. Only the plumbing differs.
 *  A catalogue artist (`header=rich`) and a discovery artist share it, so the
 *  two look the same to a user arriving from search.
 *
 *  The image is deliberately NOT the plain 160px `.artist-image`: legacy
 *  overrode that with `#artist-hero-section #artist-detail-image { width:100% }`
 *  so the portrait fills its `max-width: min(38%, 460px)` column. An id
 *  selector cannot be reused here, so `styles.heroImage` reproduces it.
 *
 *  `styles.heroImageBox` gives that column a width of its own. Without one it
 *  took the photo's intrinsic width, so the header's proportions changed from
 *  artist to artist depending on what the provider shipped. */
/** how long a name reads, for the hero's type size: a short name stands
 *  large, a long one steps down rather than being cut */
function nameLength(name: string): 'short' | 'long' | 'longest' {
  const n = name.trim().length;
  return n > 28 ? 'longest' : n > 16 ? 'long' : 'short';
}

function LegacyArtistHero({
  name,
  imageUrl,
  remoteImageUrl,
  genres,
  bio,
  bioSource,
  bioUrl,
  listeners,
  playcount,
  numbersSource,
  followers,
  fans,
  sections,
  providerId,
  source,
  badges,
  actions,
  coverage,
  titleActions,
  titleLeading,
  onPickImage,
  eyebrow,
  facts,
  collectionNote,
  video = true,
}: {
  /** the backdrop clip, looked up on YouTube: only for the rich header */
  video?: boolean;
  /** the quiet line above the name */
  eyebrow?: ReactNode;
  /** one line under the collection meters */
  collectionNote?: string | null;
  /** what the library holds for this artist (catalogue artists only) */
  facts?: ReactNode;
  name: string;
  imageUrl: string;
  remoteImageUrl?: string | null;
  genres: string[];
  bio: string | null;
  /** a free source the bio came from (wikipedia, theaudiodb): a quiet note
   *  under it says so. null for last.fm and the media server's summary */
  bioSource?: ArtistAboutSource | null;
  bioUrl?: string | null;
  listeners: number | null;
  playcount: number | null;
  /** whose listeners/plays these are. listenbrainz numbers say so in their
   *  labels; last.fm's keep the plain ones */
  numbersSource?: ArtistAboutSource | null;
  /** Provider follower count — the one figure that still resolves on an
   *  instance with no Last.fm key. Shares the existing stat row, so the
   *  header does not grow vertically. */
  followers?: number | null;
  /** deezer fans stored by enrichment, when no live follower count came */
  fans?: number | null;
  sections: Array<{ label: string; owned: number; total: number }>;
  providerId: string | null;
  source: string;
  /** Provider chips — the V2 equivalent of legacy's service logo row. */
  badges?: ReactNode;
  actions?: ReactNode;
  coverage?: Record<string, number>;
  titleActions?: ReactNode;
  titleLeading?: ReactNode;
  onPickImage?: () => void;
}) {
  const { t } = useTranslation();
  const [expandedBio, setExpandedBio] = useState(false);
  const bioRef = useRef<HTMLDivElement | null>(null);
  /** Has the bio been MEASURED to fit inside the collapsed box? Starts false,
   *  so an unmeasurable environment offers the toggle rather than hiding a
   *  reader's only way into a truncated bio. */
  const [bioFits, setBioFits] = useState(false);
  // Legacy shipped the bio as raw HTML with Last.fm's trailing link; strip the
  // markup rather than render it — an artist bio is not a trusted template.
  const cleanBio = (bio ?? '')
    .replace(/<a\b[^>]*>.*?<\/a>/gi, '')
    .replace(/<[^>]+>/g, '')
    .trim();

  /**
   * Measure the collapsed bio so the toggle only offers what it can deliver.
   *
   * Re-measured on bio change AND on resize: the box is a fixed height but its
   * WIDTH is fluid, so the same text wraps to more lines in a narrow column and
   * a bio that fit at 1920 overflows on a laptop.
   */
  useEffect(() => {
    const el = bioRef.current;
    if (!el || !cleanBio) {
      setBioFits(false);
      return;
    }
    const measure = () => {
      const node = bioRef.current;
      if (!node) return;
      // Measure the COLLAPSED height — while expanded the box grew to fit, so
      // scrollHeight equals clientHeight and would report "it fits", then hide
      // the Show less button the reader needs to get back.
      const wasExpanded = node.classList.contains('expanded');
      if (wasExpanded) node.classList.remove('expanded');
      // the premier hero clamps the text itself to four lines; the legacy
      // box clips the whole container. whichever clips is what's measured
      const text = node.querySelector<HTMLElement>('.bio-text');
      const clipped =
        text && text.scrollHeight - text.clientHeight > node.scrollHeight - node.clientHeight
          ? text
          : node;
      const { scrollHeight, clientHeight } = clipped;
      if (wasExpanded) node.classList.add('expanded');
      // An environment that cannot measure reports 0/0 — that is "unknown",
      // never "it fits".
      setBioFits(clientHeight > 0 && scrollHeight - clientHeight <= 4);
    };
    measure();
    if (typeof ResizeObserver === 'undefined') return;
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, [cleanBio]);
  const backdrop = imageUrl || remoteImageUrl || '';
  const hasNumbers = Boolean(listeners || playcount || followers || fans);
  const fromListenBrainz = numbersSource === 'listenbrainz';
  return (
    <>
      <section className={`artist-hero-section ${styles.premierHero}`}>
        {/* discover's billboard: the photo bleeds in from the right under a
            scrim, sharp, not a blurred wash */}
        {backdrop ? (
          <div
            className={styles.billboardPhoto}
            style={{ backgroundImage: `url("${backdrop.replace(/"/g, '%22')}")` }}
            aria-hidden="true"
          />
        ) : (
          <div className={styles.billboardGlow} aria-hidden="true" />
        )}
        {video ? <ArtistHeroVideo name={name} providerId={providerId} /> : null}
        <div className={styles.billboardScrim} aria-hidden="true" />
        <div className="artist-hero-content">
          <div
            className={`artist-image-container ${styles.heroImageBox}`}
            title={
              onPickImage
                ? t('library.page.legacyArtistHero.changePhotoTitle', {
                    defaultValue: 'Change artist photo',
                  })
                : undefined
            }
            onClick={onPickImage}
          >
            <Artwork
              src={imageUrl}
              remote={remoteImageUrl}
              alt={name}
              className={`artist-image ${styles.heroImage}`}
            />
            {onPickImage ? (
              <div className={`artist-image-edit-overlay ${styles.heroImageOverlay}`}>
                <SvgIcon name="cover" />
                <span>
                  {t('library.page.legacyArtistHero.changePhoto', { defaultValue: 'Change photo' })}
                </span>
              </div>
            ) : null}
          </div>
          <div className="artist-info">
            <div className="artist-hero-identity">
              {eyebrow ? (
                <p className={styles.heroEyebrow}>
                  <span className={styles.heroEyebrowDot} aria-hidden="true" />
                  {eyebrow}
                </p>
              ) : null}
              <div className={styles.detailTitleRow}>
                {titleLeading}
                <h1 className="artist-name" data-length={nameLength(name)}>
                  {name}
                </h1>
                {titleActions}
              </div>
              {genres.length > 0 ? (
                <div className="artist-genres-container">{genres.join(' · ')}</div>
              ) : null}
              {facts ? <div className={styles.heroFacts}>{facts}</div> : null}
              {badges ? <div className="artist-hero-badges">{badges}</div> : null}
            </div>
            {actions ? <div className="artist-hero-actions">{actions}</div> : null}
            {cleanBio ? (
              <div ref={bioRef} className={`artist-hero-bio${expandedBio ? ' expanded' : ''}`}>
                <span className="bio-text">{cleanBio}</span>
                {bioFits ? null : (
                  <span
                    className="artist-hero-bio-toggle"
                    onClick={() => setExpandedBio((v) => !v)}
                    role="button"
                    onKeyDown={(e) => e.key === 'Enter' && setExpandedBio((v) => !v)}
                  >
                    {expandedBio
                      ? t('library.page.legacyArtistHero.showLess', { defaultValue: 'Show less' })
                      : t('library.page.legacyArtistHero.readMore', { defaultValue: 'Read more' })}
                  </span>
                )}
              </div>
            ) : null}
            {cleanBio ? <AboutSourceNote bioSource={bioSource} bioUrl={bioUrl} /> : null}
          </div>
        </div>
      </section>
      {/* under the billboard, discover's card band: what's popular, and what
          you hold */}
      <div className={styles.heroBand}>
        <div className={styles.bandPopular}>
          <TopTracksSidebar artistName={name} providerId={providerId} source={source} />
        </div>
        <div className={styles.bandCollection}>
          <p className={styles.bandEyebrow}>
            {t('library.page.legacyArtistHero.yourCollection', { defaultValue: 'Your collection' })}
          </p>
          <div className="collection-overview">
            {sections.map((section) => (
              <div className="collection-category" key={section.label}>
                <span className="category-label">{section.label}</span>
                <div className="completion-bar">
                  <div
                    className="completion-fill"
                    style={{
                      width: `${section.total ? clampPercent((section.owned / section.total) * 100) : 0}%`,
                    }}
                  />
                </div>
                <span className="category-stats">
                  {section.owned}/{section.total}
                </span>
              </div>
            ))}
          </div>
          {collectionNote ? <p className={styles.collectionNote}>{collectionNote}</p> : null}
          {hasNumbers ? (
            <div className="artist-hero-numbers">
              {listeners ? (
                <div className="artist-hero-stat">
                  <span className="hero-stat-value">{formatCompactNumber(listeners)}</span>
                  <span className="hero-stat-label">
                    {fromListenBrainz
                      ? t('library.page.legacyArtistHero.listenbrainzListeners', {
                          defaultValue: 'ListenBrainz listeners',
                        })
                      : t('library.page.legacyArtistHero.listeners', { defaultValue: 'listeners' })}
                  </span>
                </div>
              ) : null}
              {playcount ? (
                <div className="artist-hero-stat">
                  <span className="hero-stat-value">{formatCompactNumber(playcount)}</span>
                  <span className="hero-stat-label">
                    {fromListenBrainz
                      ? t('library.page.legacyArtistHero.listenbrainzListens', {
                          defaultValue: 'ListenBrainz listens',
                        })
                      : t('library.page.legacyArtistHero.plays', { defaultValue: 'plays' })}
                  </span>
                </div>
              ) : null}
              {followers ? (
                <div className="artist-hero-stat">
                  <span className="hero-stat-value">{formatCompactNumber(followers)}</span>
                  <span className="hero-stat-label">
                    {t('library.page.legacyArtistHero.followers', { defaultValue: 'followers' })}
                  </span>
                </div>
              ) : fans ? (
                <div className="artist-hero-stat">
                  <span className="hero-stat-value">{formatCompactNumber(fans)}</span>
                  <span className="hero-stat-label">
                    {t('library.page.legacyArtistHero.deezerFans', { defaultValue: 'Deezer fans' })}
                  </span>
                </div>
              ) : null}
            </div>
          ) : null}
          {coverage ? <EnrichmentCoverage coverage={coverage} /> : null}
        </div>
      </div>
    </>
  );
}

/** The source an unowned catalogue release is listed on, for its badge. */
function listedSource(ids: Record<string, string> | undefined): string | undefined {
  return ['spotify', 'deezer', 'itunes', 'musicbrainz'].find((source) => ids?.[source]);
}

/** #1067 "+ Other sources": releases only OTHER configured metadata sources
 *  list, appended to the normal sections with a source badge. Opt-in and
 *  lazy — it costs one provider round trip per extra source. */
function useOtherSources(input: {
  providerId: string | null;
  artistName: string;
  baseSource?: string | null;
  /** the Library artist page names its artist: the releases are then worked
   *  out against the catalogue the page lists, not a provider's live list */
  libraryArtistId?: number | null;
  /** what the page already shows. the last word on a duplicate (#2050): a
   *  release on the page is never added again, whatever the server compared */
  rendered?: ReadonlyArray<{ title?: string | null; year?: unknown; release_date?: unknown }>;
}) {
  const [enabled, setEnabled] = useState(false);
  const query = useQuery({
    queryKey: [
      ...LIBRARY_V2_QUERY_KEY,
      'gap-fill',
      input.providerId,
      input.artistName,
      input.libraryArtistId ?? null,
    ],
    queryFn: () =>
      fetchArtistDiscographyGapFill({
        providerId: input.providerId ?? '',
        artistName: input.artistName,
        baseSource: input.baseSource,
        libraryArtistId: input.libraryArtistId,
      }),
    enabled: enabled && Boolean(input.providerId) && Boolean(input.artistName),
    staleTime: 10 * 60_000,
  });
  const rendered = input.rendered ?? [];
  const byBucket = (bucket: 'album' | 'ep' | 'single'): DiscographyCard[] =>
    enabled
      ? (query.data ?? [])
          .filter((r) => r._bucket === bucket)
          .filter((r) => !rendered.some((shown) => gapSameRelease(r, shown)))
          .map((r) => ({ ...providerCard(r), gapSource: r.gap_source }))
      : [];
  return {
    available: Boolean(input.providerId) && Boolean(input.artistName),
    enabled,
    busy: query.isFetching,
    toggle: () => setEnabled((v) => !v),
    byBucket,
  };
}

/** Everything the two "All Releases" render modes share: one filter bar, one
 *  set of visible releases (ldp-03/ldp-04 both apply in either mode). */
export function useDiscographyFilters(source?: string | null) {
  // a MusicBrainz discography starts with the non-studio releases hidden
  const [filters, setFilters] = useState<DiscographyFilterState>(() =>
    applyMusicBrainzDeclutter(DEFAULT_DISCOGRAPHY_FILTERS, source),
  );
  // review 4 R4-E-2: one provider artist to another in place (no remount)
  // kept the first one's filters: Deezer to MusicBrainz showed the whole MB
  // catalogue, MusicBrainz to Deezer read flags Deezer releases don't have
  const shownSource = useRef(source);
  useEffect(() => {
    if (shownSource.current === source) return;
    shownSource.current = source;
    setFilters(applyMusicBrainzDeclutter(DEFAULT_DISCOGRAPHY_FILTERS, source));
  }, [source]);
  return { filters, setFilters };
}

/** ldp-05: the rich hero for an artist that IS in the catalogue. Same layout
 *  as the discovery hero — that is the point, a user arriving from search
 *  must not be able to tell which of the two they are looking at. Bio and
 *  stats come from the same Last.fm lookup the legacy hero used; the V2 match
 *  chips stay (ldp-08) instead of legacy's metadata-source panel. */
function CatalogueArtistHero({
  artist,
  onPickImage,
  headerToggle,
  facts,
  otherSourceCounts,
  filePreviews,
}: {
  artist: LibraryV2ArtistDetail;
  filePreviews: { onPreviewRetag: () => void; onPreviewRename: () => void };
  onPickImage: () => void;
  headerToggle: ReactNode;
  facts?: ReactNode;
  /** #2012: releases "+ Other sources" adds to the page count in the total */
  otherSourceCounts?: { album: number; ep: number; single: number };
}) {
  const { t } = useTranslation();
  const matchStatus = useQuery(libraryV2ArtistMatchStatusQueryOptions(artist.id));
  const canWish = useLibraryV2CanWish();
  const [discographyOpen, setDiscographyOpen] = useState(false);
  const providerIds = artist.provider_ids ?? {};
  const info = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'hero-stats', artist.name],
    queryFn: () =>
      fetchArtistHeroStats({
        name: artist.name,
        spotifyId: providerIds.spotify,
        deezerId: providerIds.deezer,
      }),
    enabled: Boolean(artist.name),
    staleTime: 30 * 60_000,
  });
  // Only Spotify and Deezer expose a popularity ranking at all; for anything
  // else the sidebar falls through to Last.fm by name, exactly like legacy.
  const source = providerIds.spotify ? 'spotify' : providerIds.deezer ? 'deezer' : '';
  // releases, not rows: an album held twice is one album owned
  const countOwned = (label: string, rows: LibraryV2AlbumSummary[], extra = 0) => {
    const entries = releaseLeads(rows);
    return {
      label,
      owned: entries.filter((e) => e.tracks_present > 0).length,
      total: entries.length + extra,
    };
  };
  return (
    <LegacyArtistHero
      name={artist.name}
      imageUrl={artist.image_url ?? ''}
      remoteImageUrl={artist.remote_image_url}
      genres={artist.genres}
      {...catalogueAbout(artist, info.data)}
      sections={[
        countOwned(
          t('library.page.catalogueArtistHero.albums', { defaultValue: 'Albums' }),
          artist.albums,
          otherSourceCounts?.album,
        ),
        countOwned(
          t('library.page.catalogueArtistHero.eps', { defaultValue: 'EPs' }),
          artist.eps ?? [],
          otherSourceCounts?.ep,
        ),
        countOwned(
          t('library.page.catalogueArtistHero.singles', { defaultValue: 'Singles' }),
          artist.singles,
          otherSourceCounts?.single,
        ),
      ]}
      providerId={providerIds.spotify ?? providerIds.deezer ?? null}
      source={source}
      onPickImage={onPickImage}
      eyebrow={artistEyebrow(artist)}
      titleActions={headerToggle}
      titleLeading={
        canWish ? (
          <MonitorToggle entity="artists" id={artist.id} monitored={artist.monitored} prominent />
        ) : (
          <ProfileWatchlistButton
            watchlist={(() => {
              const identity = preferredProviderIdentity(artist.provider_ids);
              return identity
                ? { id: identity.id, name: artist.name, source: identity.source }
                : null;
            })()}
            imageUrl={artist.image_url ?? ''}
            onDownloadExisting={() => setDiscographyOpen(true)}
          />
        )
      }
      // ldp-08 stays: the V2 match chips are the metadata-source display, not
      // legacy's panel. The enrichment rings underneath are the part the user
      // asked for on top — they answer a different question (how many of this
      // artist's TRACKS a provider actually knows).
      badges={<ArtistMatchChips artist={artist} />}
      facts={facts}
      collectionNote={guestCollectionNote(artist)}
      coverage={matchStatus.data?.enrichmentCoverage}
      actions={
        <>
          <ArtistPlayButton artistId={artist.id} artistName={artist.name} primary />
          <button
            type="button"
            className={`library-artist-radio-btn ${styles.heroSecondary}`}
            onClick={() => void window.startSetRadio?.('artist', artist.id, artist.name)}
          >
            <SvgIcon name="radio" />
            {t('library.page.catalogueArtistHero.artistRadio', { defaultValue: 'Artist Radio' })}
          </button>
          <OwnedArtistDiscographyButton
            artistId={artist.id}
            artistName={artist.name}
            imageUrl={artist.image_url ?? ''}
            providerIds={artist.provider_ids}
            open={discographyOpen}
            onOpenChange={setDiscographyOpen}
          />
          <ArtistAliases artistId={artist.id} artistName={artist.name} {...filePreviews} />
          <OwnedArtistHeroExtras
            artistId={artist.id}
            artistName={artist.name}
            genres={artist.genres}
            about={artist.about}
          />
        </>
      }
    />
  );
}

/** the quiet line the hero sets above the artist's name */
type ArtistStanding = 'inLibrary' | 'featured' | 'onWatchlist' | 'onWishlist' | 'notInLibrary';

/** what the library holds of an artist. compare this, never its words: those
 *  are translated */
function artistStanding(artist: LibraryV2ArtistDetail): ArtistStanding {
  const ownMusic = [...artist.albums, ...(artist.eps ?? []), ...artist.singles].some(
    (a) => a.tracks_present > 0,
  );
  if (ownMusic) return 'inLibrary';
  // only guest verses on other artists' music (jpegmafia on 6 releases):
  // they are in the library, but none of their own music is
  if ((artist.guest_track_count ?? 0) > 0) return 'featured';
  // nothing on disk yet, but a wishlisted release or a watch of its own: the
  // library is waiting for it, and its quality profile applies
  const ownIntent =
    artist.monitored ||
    [...artist.albums, ...(artist.eps ?? []), ...artist.singles].some(
      (a) => a.monitored || (a.monitored_tracks ?? 0) > 0,
    );
  if (artist.in_library && ownIntent) return artist.monitored ? 'onWatchlist' : 'onWishlist';
  // in only through a wanted track of another artist's (Rockwell on a
  // Michael Jackson compilation): appears on lists it
  if (artist.in_library) return 'featured';
  return 'notInLibrary';
}

function artistEyebrow(artist: LibraryV2ArtistDetail): string {
  switch (artistStanding(artist)) {
    case 'inLibrary':
      return i18nT('library.page.artistEyebrow.inLibrary', { defaultValue: 'In your library' });
    case 'featured':
      return i18nT('library.page.artistEyebrow.featured', {
        defaultValue: 'Featured in your library',
      });
    case 'onWatchlist':
      return i18nT('library.page.artistEyebrow.onWatchlist', { defaultValue: 'On your Watchlist' });
    case 'onWishlist':
      return i18nT('library.page.artistEyebrow.onWishlist', { defaultValue: 'On your Wishlist' });
    default:
      return i18nT('library.page.artistEyebrow.notInLibrary', {
        defaultValue: 'Not in your library',
      });
  }
}

/** "Plus 62 tracks on 40 releases by other artists" under the collection
 *  meters: those count only the artist's own releases, so a featured
 *  artist read 0/19 with 62 of their tracks in the library */
function guestCollectionNote(artist: LibraryV2ArtistDetail): string | null {
  const tracks = artist.guest_track_count ?? 0;
  const releases = artist.guest_release_count ?? 0;
  if (tracks === 0) return null;
  return i18nT('library.page.guestCollectionNote.text', {
    count: tracks,
    releases: i18nT('library.page.guestCollectionNote.releases', {
      count: releases,
      defaultValue_one: '{{count}} release',
      defaultValue_other: '{{count}} releases',
    }),
    defaultValue_one: 'Plus {{count}} track on {{releases}} by other artists',
    defaultValue_other: 'Plus {{count}} tracks on {{releases}} by other artists',
  });
}

/** Upstream da5c61779 "Treat as audiobook": file the artist's downloads in the
 *  audiobook library. A setting of the artist, so it lives in Artist Settings,
 *  not as a button in the header. Applies at once, like the quality profile. */
function AudiobookRouteSetting({ name }: { name: string }) {
  const { t } = useTranslation();
  const canWrite = useLibraryV2CanWrite();
  const query = useQuery(routedNamesQueryOptions([name]));
  const toggle = useSetAudiobookRoute(name);
  const routed = (query.data ?? []).includes(name);
  // switching off always works; switching on needs a folder to file into
  const noFolder = !useAudiobookFolderConfigured() && !routed;
  // #2210: a member reads where it is filed; the switch is the admin's
  if (!canWrite) {
    return routed ? (
      <SettingsGroup
        title={t('library.page.audiobookRouteSetting.groupTitle', {
          defaultValue: 'Audiobook library',
        })}
      >
        <p className={styles.muted}>
          {t('library.page.audiobookRouteSetting.filedNote', {
            defaultValue: 'Filed in the audiobook library.',
          })}
        </p>
      </SettingsGroup>
    ) : null;
  }
  return (
    <SettingsGroup
      title={t('library.page.audiobookRouteSetting.groupTitle', {
        defaultValue: 'Audiobook library',
      })}
    >
      <div className={ls.rows}>
        <SwitchRow
          label={t('library.page.audiobookRouteSetting.treatAsAudiobook', {
            defaultValue: 'Treat as audiobook',
          })}
          sub={
            noFolder
              ? t('library.page.audiobookRouteSetting.noFolder', {
                  defaultValue: 'Set the audiobook folder first (Settings > Library > Folders).',
                })
              : t('library.page.audiobookRouteSetting.hint', {
                  defaultValue:
                    'File downloads by this artist in the audiobook library instead of the music library, for spoken-word releases.',
                })
          }
          checked={routed}
          disabled={!canWrite || query.isPending || query.isError || noFolder || toggle.isPending}
          onChange={(checked) => toggle.mutate(checked)}
        />
      </div>
    </SettingsGroup>
  );
}

/** whether what you play by them shapes your recommendations. each person's own */
function TasteSetting({ name }: { name: string }) {
  const { t } = useTranslation();
  const taste = useLeftOut({ kind: 'artist', name });
  if (!taste.offered) return null;
  return (
    <SettingsGroup
      title={t('library.page.tasteSetting.groupTitle', { defaultValue: 'Recommendations' })}
    >
      <div className={ls.rows}>
        <SwitchRow
          label={taste.label}
          sub={t('library.page.tasteSetting.hint', {
            defaultValue:
              "What you play by them still counts in your history, stats and scrobbles. It doesn't shape your mixes, radio or recommendations.",
          })}
          checked={taste.out}
          disabled={taste.busy}
          onChange={() => void taste.toggle()}
        />
      </div>
    </SettingsGroup>
  );
}

/** The element that scrolls `el`: the shell's `.main-content`, or the page. */
function scrollParentOf(el: HTMLElement): HTMLElement | null {
  for (let node = el.parentElement; node; node = node.parentElement) {
    const { overflowY } = getComputedStyle(node);
    if ((overflowY === 'auto' || overflowY === 'scroll') && node.scrollHeight > node.clientHeight) {
      return node;
    }
  }
  return null;
}

/** True once `ref` has scrolled up past the top of the view.
 *
 *  It compares the scroll position with where `ref` sits while the answer is
 *  still false. It used to ask an IntersectionObserver whether `ref` was on
 *  screen, but the answer changes the toolbar above it (the name tag wraps
 *  it to a second row), which moved `ref` back on screen, which took the tag
 *  away again: measured, 9 to 11 flips across one slow pass over the hero on
 *  every width, and the page jumping up and down on phones. The position it
 *  is compared with is only taken while false, so the tag can't move it, and
 *  the browser's scroll anchoring moves the scroll the same way as the
 *  answer. Without layout (jsdom) it stays false. */
function useScrolledPast(ref: { current: HTMLElement | null }, key: unknown) {
  const [past, setPast] = useState(false);
  const pastRef = useRef(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const scroller = scrollParentOf(el);
    const target: HTMLElement | Window = scroller ?? window;
    const scrollTop = () => (scroller ? scroller.scrollTop : window.scrollY);
    const topOf = () =>
      el.getBoundingClientRect().top -
      (scroller ? scroller.getBoundingClientRect().top : 0) +
      scrollTop();
    let edge = topOf();
    let frame = 0;
    const update = () => {
      frame = 0;
      if (!pastRef.current) edge = topOf();
      const next = el.getBoundingClientRect().height >= 0 && scrollTop() > edge;
      if (next !== pastRef.current) {
        pastRef.current = next;
        setPast(next);
      }
    };
    const onScroll = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    target.addEventListener('scroll', onScroll, { passive: true });
    window.addEventListener('resize', onScroll);
    update();
    return () => {
      target.removeEventListener('scroll', onScroll);
      window.removeEventListener('resize', onScroll);
      if (frame) cancelAnimationFrame(frame);
    };
  }, [ref, key]);
  return past;
}

/** the artist page's shape while it loads, so nothing jumps when it lands */
function ArtistViewSkeleton() {
  const { t } = useTranslation();
  return (
    <div
      className={styles.skeletonArtist}
      role="status"
      aria-label={t('library.page.artistViewSkeleton.loadingArtist', {
        defaultValue: 'Loading artist',
      })}
    >
      <span className={styles.srOnly}>
        {t('library.page.artistViewSkeleton.loading', { defaultValue: 'Loading…' })}
      </span>
      <div className={styles.skeletonToolbar}>
        <span className={styles.skeletonBlock} />
        <span className={styles.skeletonBlock} />
        <span className={styles.skeletonBlock} />
      </div>
      <div className={styles.skeletonHero}>
        <span className={`${styles.skeletonBlock} ${styles.skeletonArt}`} />
        <div className={styles.skeletonLines}>
          <span className={`${styles.skeletonBlock} ${styles.skeletonEyebrow}`} />
          <span className={`${styles.skeletonBlock} ${styles.skeletonTitle}`} />
          <span className={`${styles.skeletonBlock} ${styles.skeletonLine}`} />
          <span className={`${styles.skeletonBlock} ${styles.skeletonLineShort}`} />
        </div>
      </div>
      {[0, 1, 2].map((row) => (
        <span key={row} className={`${styles.skeletonBlock} ${styles.skeletonRow}`} />
      ))}
    </div>
  );
}

/** ldp-05: one switch, in both header shapes, on every artist page. The rich
 *  hero is the default; compact is the opt-in for a denser page. */
function HeaderToggle({ mode }: { mode: LibraryV2ArtistPageHeader }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  return (
    <IconActionButton
      icon={mode === 'rich' ? 'collapse' : 'expand'}
      title={
        mode === 'rich'
          ? t('library.page.headerToggle.compact', { defaultValue: 'Compact header' })
          : t('library.page.headerToggle.rich', {
              defaultValue: 'Rich header — bio, listeners, plays and top tracks',
            })
      }
      onClick={() =>
        void navigate({
          replace: true,
          search: (p) => ({ ...p, header: mode === 'rich' ? 'compact' : 'rich' }),
        })
      }
    />
  );
}

/** `deezer:1518490` from ?discover= */
function providerArtist(discover: string | undefined) {
  const split = (discover ?? '').indexOf(':');
  if (split <= 0) return null;
  return { source: discover!.slice(0, split), providerId: discover!.slice(split + 1) };
}

/** An artist the library has no row for, on the same page as every other
 *  artist. dev had one artist page for everyone; Library v2 sent an artist
 *  you don't have to the old provider page, with its own look and a back
 *  button that only knew "Back to Library". Nothing is written by opening it:
 *  the header and the discography are read from the provider, and a row only
 *  comes into being when you act (watch, monitor, download). With nothing in
 *  the library there is no My Library view, only the discography. */
function ProviderArtistView({
  source,
  providerId,
  name,
}: {
  source: string;
  providerId: string;
  name: string;
}) {
  const { t } = useTranslation();
  const search = Route.useSearch();
  const detail = useQuery({
    ...artistDetailQueryOptions(source, providerId, name),
    staleTime: 10 * 60_000,
  });
  const payload = detail.data;
  const info = payload?.artist;
  const artistName = String(info?.name || name || '');
  const back = useArtistBack(artistName || undefined);
  // reached from search or discover: the header this profile picked for
  // arrivals from elsewhere, compact or the rich hero with its video, bio and
  // stats. nothing rich is shown (or looked up) before that is known
  const prefs = useQuery(libraryV2UiPreferencesQueryOptions());
  const heroHeader =
    search.header ??
    (prefs.isSuccess ? (prefs.data?.artist_page?.header_elsewhere ?? 'rich') : undefined);
  const { filters, setFilters } = useDiscographyFilters(source);
  const providerIds = { [source]: providerId };
  const discography = useReadOnlyProviderDiscography({
    enabled: true,
    artistName,
    providerIds,
    catalogueTitles: [],
  });
  const otherSources = useOtherSources({ providerId, artistName });
  const releaseCardArtist = {
    id: providerId,
    name: artistName,
    imageUrl: String(info?.image_url || ''),
    source,
  };
  const heroStats = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'hero-stats', artistName],
    queryFn: () =>
      fetchArtistHeroStats({
        name: artistName,
        spotifyId: source === 'spotify' ? providerId : undefined,
        deezerId: source === 'deezer' ? providerId : undefined,
      }),
    enabled: Boolean(artistName) && heroHeader === 'rich',
    staleTime: 30 * 60_000,
  });
  // only once the page has rendered: the name is known from the URL before
  // the provider answers, and the loader found no section to fill
  const pageReady = Boolean(payload) && payload?.success !== false;
  useEffect(() => {
    if (!artistName || !pageReady) return;
    window.loadSimilarArtists?.(artistName);
    return () => window.cancelSimilarArtistsLoad?.();
  }, [artistName, pageReady]);

  // a provider ?album= link opens that release once the page is up
  const openedAlbum = useRef<string | null>(null);
  useEffect(() => {
    const album = search.discoverAlbum ?? '';
    const split = album.indexOf(':');
    const albumId = split > 0 ? album.slice(split + 1) : '';
    if (!albumId || !artistName || openedAlbum.current === albumId) return;
    openedAlbum.current = albumId;
    void openProviderRelease(
      { key: `provider-${albumId}`, providerId: albumId, title: '', albumType: 'album' } as never,
      releaseCardArtist,
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search.discoverAlbum, artistName]);

  // #2055: live records, soundtracks and the rest get sections of their own
  const describeRelease = (release: ProviderRelease) => ({
    title: release.title,
    album_type: release.album_type,
    secondary_types: release.secondary_types,
  });
  const releasesBySection = groupReleases(
    {
      albums: discography.releasesFor('albums'),
      eps: discography.releasesFor('eps'),
      singles: discography.releasesFor('singles'),
    },
    describeRelease,
    Boolean(filters.musicbrainz),
  );
  const otherBySection = groupReleases(
    {
      albums: otherSources.byBucket('album'),
      eps: otherSources.byBucket('ep'),
      singles: otherSources.byBucket('single'),
    },
    describeCard,
  );
  const sectionCounts = Object.fromEntries(
    DISCOGRAPHY_SECTIONS.map((s) => [s, releasesBySection[s].length + otherBySection[s].length]),
  ) as Record<DiscographySection, number>;
  const buckets = DISCOGRAPHY_SECTIONS.map((bucket) => ({
    bucket,
    title: SECTION_LABELS[bucket],
    others: otherBySection[bucket].filter((card) =>
      passesDiscographyFilters(describeCard(card), filters, card.owned === true, bucket),
    ),
    cards: releasesBySection[bucket]
      .filter((release) =>
        passesDiscographyFilters(describeRelease(release), filters, release.owned === true, bucket),
      )
      .map(providerCard),
  }));
  const watchlist = payload ? watchlistIdentity(payload, source) : null;

  return (
    <ArtistPageLibraryProvider source={source} id={providerId} name={artistName}>
      <div className={`${styles.page} ${styles.detailView}`}>
        <BackLink onClick={back.onBack}>{back.label}</BackLink>
        {detail.isError || payload?.success === false ? (
          <div className={styles.emptyState}>
            <h2>
              {t('library.page.providerArtistView.notFound', { defaultValue: 'Artist not found' })}
            </h2>
            <p>
              {payload?.error ||
                mutationErrorMessage(
                  detail.error,
                  t('library.page.providerArtistView.loadFailed', {
                    defaultValue: 'This artist could not be loaded.',
                  }),
                )}
            </p>
          </div>
        ) : detail.isLoading || !payload ? (
          <ArtistViewSkeleton />
        ) : (
          <>
            {heroHeader === 'rich' ? (
              <LegacyArtistHero
                titleActions={<HeaderToggle mode="rich" />}
                name={artistName}
                imageUrl={String(info?.image_url || '')}
                genres={(info?.genres ?? []).map(String)}
                bio={heroStats.data?.bio || (info?.lastfm_bio as string | undefined) || null}
                listeners={heroStats.data?.listeners ?? null}
                playcount={heroStats.data?.playcount ?? null}
                followers={heroStats.data?.followers ?? null}
                // the collection card counts by release type, as the library
                // artist's does: a live album is still one of the albums
                sections={BASE_SECTIONS.map((bucket) => ({
                  label: SECTION_LABELS[bucket],
                  owned: discography.releasesFor(bucket).filter((r) => r.owned).length,
                  // #2012: "+ Other sources" releases are on the page, so in the total
                  total:
                    discography.releasesFor(bucket).length +
                    otherSources.byBucket(
                      ({ albums: 'album', eps: 'ep', singles: 'single' } as const)[bucket],
                    ).length,
                }))}
                providerId={providerId}
                source={source}
                eyebrow={t('library.page.providerArtistView.notInLibrary', {
                  defaultValue: 'Not in your library',
                })}
                actions={<ProviderArtistActions payload={payload} watchlist={watchlist} />}
              />
            ) : (
              <header className={styles.detailHeader}>
                {info?.image_url ? (
                  <div
                    className={styles.heroBackdrop}
                    style={{
                      backgroundImage: `url("${String(info.image_url).replace(/"/g, '%22')}")`,
                    }}
                    aria-hidden="true"
                  />
                ) : null}
                <Artwork
                  src={String(info?.image_url || '')}
                  alt={artistName}
                  className={styles.detailThumb}
                />
                <div className={styles.detailMeta}>
                  <p className={styles.heroEyebrow}>
                    <span className={styles.heroEyebrowDot} aria-hidden="true" />
                    {t('library.page.providerArtistView.notInLibrary', {
                      defaultValue: 'Not in your library',
                    })}
                  </p>
                  <div className={styles.detailTitleRow}>
                    <h1 className={styles.title} title={artistName}>
                      {artistName}
                    </h1>
                    <HeaderToggle mode="compact" />
                  </div>
                  {info?.genres?.length ? (
                    <p className={styles.genres}>{info.genres.map(String).join(', ')}</p>
                  ) : null}
                  <div className={styles.detailLabels}>
                    <ProviderArtistActions payload={payload} watchlist={watchlist} />
                  </div>
                </div>
              </header>
            )}

            <div className={styles.releasesBar}>
              <div className={styles.releasesToggle}>
                <button type="button" className={styles.viewActive} aria-pressed="true">
                  {t('library.page.providerArtistView.discovery', { defaultValue: 'Discovery' })}
                </button>
              </div>
              <span className={styles.releasesHint}>
                {t('library.page.providerArtistView.discographyHint', {
                  defaultValue:
                    'Full discography from the metadata provider. Wishlist or download a release to add it to your library.',
                })}
              </span>
            </div>

            <DiscographyFilterBar
              state={filters}
              onChange={setFilters}
              counts={sectionCounts}
              otherSources={otherSources.enabled}
              otherSourcesBusy={otherSources.busy}
              onToggleOtherSources={otherSources.available ? otherSources.toggle : undefined}
            />

            <DiscographySections>
              {buckets.map(({ bucket, title, cards, others }) => {
                const all = [...cards, ...others];
                if (all.length === 0) return null;
                return (
                  <DiscographySection
                    key={bucket}
                    title={title}
                    stats={
                      <>
                        <span>
                          {t('library.page.providerArtistView.ownedCount', {
                            defaultValue: '{{count}} owned',
                            count: cards.filter((c) => c.owned).length,
                          })}
                        </span>
                        <span>
                          {t('library.page.providerArtistView.missingCount', {
                            defaultValue: '{{count}} missing',
                            count: cards.filter((c) => !c.owned).length,
                          })}
                        </span>
                      </>
                    }
                  >
                    <ReleaseCardGrid
                      cards={all}
                      openTitle={t('library.page.providerArtistView.openRelease', {
                        defaultValue: 'Open release',
                      })}
                      onOpen={(card) =>
                        card.providerId
                          ? void openProviderRelease(card, releaseCardArtist)
                          : undefined
                      }
                      extras={(card) => (
                        <>
                          {card.providerId ? (
                            // dev's bookmark: monitors the release, writing the
                            // artist's row then and only then
                            <ReleaseMonitorButton
                              release={{
                                id: card.providerId,
                                title: card.title,
                                album_type: card.albumType,
                                release_date: card.releaseDate ?? undefined,
                                image_url: card.imageUrl || undefined,
                                track_count: card.totalTracks || undefined,
                                ...(card.gapSource ? { _gap_source: card.gapSource } : {}),
                              }}
                            />
                          ) : null}
                          <ReleaseCardExtras card={card} artist={releaseCardArtist} />
                        </>
                      )}
                    />
                  </DiscographySection>
                );
              })}
            </DiscographySections>
            {discography.busy ? (
              <div className={styles.loading}>
                {t('library.page.providerArtistView.loadingDiscography', {
                  defaultValue: 'Loading discography…',
                })}
              </div>
            ) : null}

            <div className={styles.musicVideosPanel}>
              <ArtistVideosSection artistName={artistName} />
            </div>
            <ConnectionsSection
              artistName={artistName}
              mbid={String(info?.musicbrainz_id || (source === 'musicbrainz' ? providerId : ''))}
            />
            <SimilarArtistsSection />
            <ConcertsSection
              artistName={artistName}
              mbid={String(info?.musicbrainz_id || (source === 'musicbrainz' ? providerId : ''))}
            />
            <NewsSection artistName={artistName} />
          </>
        )}
      </div>
    </ArtistPageLibraryProvider>
  );
}

/** the provider artist's hero buttons: dev's watchlist button and Download
 *  Discography, the two things there are to do for an artist you don't have */
/**
 * A household member's Watchlist button. It writes the member's OWN watchlist
 * (the per-profile list 3.6.1's artist page used), not Library v2's monitored
 * flag, which is global and the admin's. Without it a member saw no way to
 * watch an artist on its page.
 */
export function ProfileWatchlistButton({
  watchlist,
  imageUrl,
  onDownloadExisting,
}: {
  watchlist: { id: string; name: string; source?: string } | null;
  imageUrl: string;
  onDownloadExisting: () => void;
}) {
  const { t } = useTranslation();
  const [watching, setWatching] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  // #2209: no Watchlist in the profile, no button (the server refuses it)
  const mayWatch = usePermNotOff('music.watchlist');
  const { cantRequest } = useMusicGet();
  const watchlistId = mayWatch ? (watchlist?.id ?? null) : null;
  const watchlistSource = watchlist?.source;
  useEffect(() => {
    setWatching(null);
    if (!watchlistId) return;
    let cancelled = false;
    void checkWatchlistRequest(watchlistId, watchlistSource).then((state) => {
      if (!cancelled) setWatching(state);
    });
    return () => {
      cancelled = true;
    };
  }, [watchlistId, watchlistSource]);
  if (!watchlist || !mayWatch) return null;
  const toggle = async () => {
    if (busy) return;
    if (!watching) {
      setAdding(true);
      return;
    }
    setBusy(true);
    try {
      const { watching: next, message } = await toggleWatchlistRequest(
        watchlist.id,
        watchlist.name,
        watchlist.source,
      );
      setWatching(next);
      window.showToast?.(message, 'success');
    } catch (error) {
      window.showToast?.(
        t('library.page.profileWatchlistButton.error', {
          defaultValue: 'Error: {{message}}',
          message: (error as Error).message,
        }),
        'error',
      );
    }
    setBusy(false);
  };
  return (
    <>
      <button
        type="button"
        className={`${watching ? 'library-artist-watchlist-btn watching' : 'library-artist-watchlist-btn'} ${styles.heroSecondary}`}
        disabled={busy}
        onClick={() => void toggle()}
      >
        <SvgIcon name="eye" />
        {busy
          ? t('library.page.profileWatchlistButton.loading', { defaultValue: 'Loading…' })
          : watching
            ? t('library.page.profileWatchlistButton.watching', { defaultValue: 'Watching' })
            : t('library.page.profileWatchlistButton.addToWatchlist', {
                defaultValue: 'Add to Watchlist',
              })}
      </button>
      {adding ? (
        <WatchlistAddModal
          artist={{ id: watchlist.id, name: watchlist.name, source: watchlist.source, imageUrl }}
          onClose={() => setAdding(false)}
          onWatched={() => setWatching(true)}
          onDownloadExisting={cantRequest ? undefined : onDownloadExisting}
        />
      ) : null}
    </>
  );
}

function ProviderArtistActions({
  payload,
  watchlist,
}: {
  payload: ArtistDetailResponse;
  watchlist: { id: string; name: string; source?: string } | null;
}) {
  const [watching, setWatching] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const { t } = useTranslation();
  const [downloading, setDownloading] = useState(false);
  // ask first says Request; can't request (#2166) has no button at all
  const musicGet = useMusicGet();
  // #2209: no Watchlist in the profile, no Watchlist button
  const mayWatch = usePermNotOff('music.watchlist');
  const watchlistId = mayWatch ? (watchlist?.id ?? null) : null;
  const watchlistSource = watchlist?.source;
  useEffect(() => {
    setWatching(null);
    if (!watchlistId) return;
    let cancelled = false;
    void checkWatchlistRequest(watchlistId, watchlistSource).then((state) => {
      if (!cancelled) setWatching(state);
    });
    return () => {
      cancelled = true;
    };
  }, [watchlistId, watchlistSource]);
  const artist = payload.artist ?? {};
  const image = String(artist.image_url || '');
  const toggle = async () => {
    if (!watchlist || busy) return;
    if (!watching) {
      setAdding(true);
      return;
    }
    setBusy(true);
    try {
      const { watching: next, message } = await toggleWatchlistRequest(
        watchlist.id,
        watchlist.name,
        watchlist.source,
      );
      setWatching(next);
      window.showToast?.(message, 'success');
    } catch (error) {
      window.showToast?.(
        t('library.page.providerArtistActions.error', {
          defaultValue: 'Error: {{message}}',
          message: (error as Error).message,
        }),
        'error',
      );
    }
    setBusy(false);
  };
  return (
    <>
      {watchlist && mayWatch ? (
        <button
          type="button"
          className={`${watching ? 'library-artist-watchlist-btn watching' : 'library-artist-watchlist-btn'} ${styles.heroSecondary}`}
          disabled={busy}
          onClick={() => void toggle()}
        >
          <SvgIcon name="eye" />
          {busy
            ? t('library.page.providerArtistActions.loading', { defaultValue: 'Loading…' })
            : watching
              ? t('library.page.providerArtistActions.watching', { defaultValue: 'Watching' })
              : t('library.page.providerArtistActions.addToWatchlist', {
                  defaultValue: 'Add to Watchlist',
                })}
        </button>
      ) : null}
      {payload.discography && !musicGet.cantRequest ? (
        <button
          type="button"
          className={`library-artist-download-btn ${styles.heroSecondary}`}
          onClick={() => setDownloading(true)}
        >
          <SvgIcon name="download" />
          {musicGet.asksFirst
            ? t('library.page.providerArtistActions.requestDiscography', {
                defaultValue: 'Request Discography',
              })
            : t('library.page.providerArtistActions.downloadDiscography', {
                defaultValue: 'Download Discography',
              })}
        </button>
      ) : null}
      {downloading && payload.discography ? (
        <DiscographyModal
          libraryArtistId={artist.id}
          artistName={String(artist.name || '')}
          artistImage={image}
          discography={payload.discography}
          onClose={() => setDownloading(false)}
          watchlistIdentity={watchlist}
        />
      ) : null}
      {adding && watchlist ? (
        <WatchlistAddModal
          artist={{
            id: watchlist.id,
            name: watchlist.name,
            source: watchlist.source,
            imageUrl: image,
          }}
          onClose={() => setAdding(false)}
          onWatched={() => setWatching(true)}
          onDownloadExisting={
            payload.discography && !musicGet.cantRequest ? () => setDownloading(true) : undefined
          }
        />
      ) : null}
    </>
  );
}

function ArtistDetailView({ artistId }: { artistId: number }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const canWish = useLibraryV2CanWish();
  // a member's discography refresh is upkeep the page does for them, not
  // something they asked for: said, never kept in their notifications (#2191)
  const upkeepIsTransient = !useLibraryV2CanWrite();
  const canSearch = useLibraryV2CanSearch();
  const canGrab = useLibraryV2CanGrab();
  const search = Route.useSearch();
  const releasesMode = search.releases;
  // ldp-03/ldp-04/ldp-05: how `All Releases` renders and how rich the header
  // is are view settings, carried in the URL next to `releases` and `view`
  // like every other Library V2 view setting.
  const releaseView = search.releaseView;
  // a header the url names stays; any other way in from inside the library
  // (a link that names none) opens in the one this profile picked for it.
  // nothing rich, and so no lookup, before that is known
  const viewPrefs = useQuery(libraryV2UiPreferencesQueryOptions());
  const headerMode =
    search.header ??
    (viewPrefs.isPending ? 'compact' : (viewPrefs.data?.artist_page?.header ?? 'rich'));
  // the toolbar picks up a small name tag once the hero scrolls away
  const artistTopRef = useRef<HTMLDivElement>(null);
  const heroSentinelRef = useRef<HTMLDivElement>(null);
  // the artist tools stay visible on arrival from an artist page, the way dev
  // showed them. immersive only remembers where the visit started.
  const { filters, setFilters } = useDiscographyFilters();
  const artistQuery = useQuery(libraryV2ArtistQueryOptions(artistId));
  const toolbarStuck = useScrolledPast(heroSentinelRef, artistQuery.data?.id);
  const artistProviderIds = artistQuery.data?.provider_ids ?? {};
  // any source the artist is known on can answer: an artist with only a
  // MusicBrainz or iTunes id had no "+ Other sources" at all (#2050)
  const otherSources = useOtherSources({
    providerId:
      artistProviderIds.spotify ??
      artistProviderIds.deezer ??
      artistProviderIds.itunes ??
      artistProviderIds.musicbrainz ??
      null,
    artistName: artistQuery.data?.name ?? '',
    libraryArtistId: artistId,
    rendered: [
      ...(artistQuery.data?.albums ?? []),
      ...(artistQuery.data?.eps ?? []),
      ...(artistQuery.data?.singles ?? []),
    ],
  });
  // the provider identity a "+ other sources" card opens and plays under
  const releaseCardArtist = {
    id: artistProviderIds.spotify ?? artistProviderIds.deezer ?? null,
    name: artistQuery.data?.name ?? '',
    imageUrl: artistQuery.data?.image_url ?? '',
    source: artistProviderIds.spotify ? 'spotify' : artistProviderIds.deezer ? 'deezer' : null,
  };
  // a read-only profile cannot fetch the discography into the catalogue, so
  // it reads the provider's list directly, writing nothing. neither does an
  // artist the library doesn't hold (a guest credit, one opened from a
  // search): looking at them must not write their discography in
  const heldHere = artistQuery.data?.in_library !== false;
  const writesDiscography = canWish && heldHere;
  // the provider's list is drawn as cards only: for an artist read from it,
  // Table View listed nothing at all
  const tableView = releaseView === 'table' && heldHere;
  const readOnlyDiscography = useReadOnlyProviderDiscography({
    enabled: !writesDiscography && releasesMode === 'all',
    artistName: artistQuery.data?.name ?? '',
    providerIds: artistProviderIds,
    catalogueTitles: [
      ...(artistQuery.data?.albums ?? []),
      ...(artistQuery.data?.eps ?? []),
      ...(artistQuery.data?.singles ?? []),
    ].map((a) => a.title),
  });
  const queueStatusQuery = useQuery(libraryV2QueueStatusQueryOptions('artists', artistId));
  useRefreshLibraryWhenQueueDrains(Object.keys(queueStatusQuery.data?.tracks ?? {}).length);
  const artist = artistQuery.data;
  const back = useArtistBack(artist?.name);
  const openArtist = useOpenArtist();
  // each view shows what View Settings leaves on for it. A section waits for
  // the preferences, it was loaded and then taken away
  const sectionsKey = releasesMode === 'all' ? 'discovery_sections' : 'library_sections';
  const showSection = (key: LibraryViewSection) =>
    !viewPrefs.isPending && viewPrefs.data?.artist_page?.[sectionsKey]?.[key] !== false;
  const showSimilar = showSection('similar_artists');
  // in both views, the way dev's artist page always ended on similar artists.
  // it runs once the page is up: the loader fills a section it finds in the DOM
  useEffect(() => {
    if (!artist?.name || !showSimilar) return;
    window.loadSimilarArtists?.(artist.name);
    return () => window.cancelSimilarArtistsLoad?.();
  }, [artist?.name, releasesMode, showSimilar]);
  // My Library is there for an artist in the library, the way dev offered
  // its library view only for an artist in the library: files here, or a
  // watch or wish of its own. one only looked at opens on its discography
  const inLibrary = artist ? artistStanding(artist) !== 'notInLibrary' : true;
  useEffect(() => {
    if (artist && !inLibrary && releasesMode !== 'all') {
      void navigate({ search: (p) => ({ ...p, releases: 'all' }), replace: true });
    }
  }, [artist, inLibrary, releasesMode, navigate]);
  const [discographyBusy, setDiscographyBusy] = useState(false);
  const [modalAction, setModalAction] = useState<{
    action: string;
    entity?: Lib2EntityRef;
  } | null>(null);
  const [showArtistSettings, setShowArtistSettings] = useState(false);
  const [showViewSettings, setShowViewSettings] = useState(false);
  const toolbarButtons = useQuery(libraryV2UiPreferencesQueryOptions()).data?.artist_toolbar;
  const [showHistory, setShowHistory] = useState(false);
  const [showMaintenance, setShowMaintenance] = useState(false);
  const [showManageTracks, setShowManageTracks] = useState(false);
  const [showReorganizeAll, setShowReorganizeAll] = useState(false);
  // what the alias window goes on to once it moved an artist's music (#2948)
  const filePreviews = {
    onPreviewRename: () => setShowReorganizeAll(true),
    onPreviewRetag: () =>
      setRetagTarget({ entity: 'artists', id: artistId, title: artist?.name ?? '' }),
  };
  // after the page is up: it plans every album, so it never races the page itself
  const renameCheck = useRenameCheck(
    artistQuery.data && artistQuery.data.in_library !== false ? artistId : 0,
  );
  const [showEditArtist, setShowEditArtist] = useState(false);
  const [showArtPicker, setShowArtPicker] = useState(false);
  // Album-scoped retag/delete now live inside each album's own
  // AlbumOverflowMenu (B1/B2) — this state is only for the artist-level
  // toolbar's own Preview Retag / Delete buttons.
  const [useFileTagsTarget, setUseFileTagsTarget] = useState<{ id: number; title: string } | null>(
    null,
  );
  const [retagTarget, setRetagTarget] = useState<{
    entity: 'artists';
    id: number;
    title: string;
  } | null>(null);
  const [deleteTarget, setDeleteTarget] = useState<{
    entity: 'artists';
    id: number;
    title: string;
  } | null>(null);
  // dd28-16: the discography refresh writes into the SAME banner as the
  // scoped searches, so it has to share their run-sequence guard too.
  const {
    banner: grabBanner,
    setBanner: setGrabBanner,
    busy: searchBusy,
    run: runBannerTask,
    publish: publishBanner,
    runScoped,
  } = useScopedSearchBanner();
  const queryClient = useQueryClient();
  const artistName = artist?.name ?? '';
  const attemptedDiscographyFetchRef = useRef(false);

  /** `recheck`: the discography is there but stale; the page shows it while
   *  the walk looks for releases that came out since. */
  async function updateDiscography(recheck = false) {
    if (!canWish) return; // a read-only profile browses what is there
    setDiscographyBusy(true);
    await runBannerTask(async ({ sequence }) => {
      publishBanner(sequence, {
        tone: 'busy',
        text: recheck
          ? t('library.page.artistDetailView.checkingNewReleases', {
              defaultValue: 'Checking {{name}} for new releases…',
              name:
                artistName ||
                t('library.page.artistDetailView.thisArtist', { defaultValue: 'this artist' }),
            })
          : t('library.page.artistDetailView.fetchingDiscography', {
              defaultValue: 'Fetching full discography…',
            }),
      });
      try {
        // A provider catalogue walk runs as a background job: polling it means
        // a slow provider shows as "still running" instead of a timeout on
        // work the server is going to finish anyway.
        const jobId = await startLibraryV2DiscographyRefresh(artistId);
        const state = await awaitBulkJobState(queryClient, jobId);
        if (state.error) throw new Error(state.error);
        const stats = (state.result ?? {}) as Partial<LibraryV2DiscographyStats>;
        publishBanner(sequence, {
          tone: 'ok',
          text: t('library.page.artistDetailView.discographyUpdated', {
            defaultValue:
              'Discography updated from {{source}}: {{added}} new, {{enriched}} matched.',
            source:
              stats.source ??
              t('library.page.artistDetailView.providerFallback', { defaultValue: 'provider' }),
            added: stats.added ?? 0,
            enriched: stats.enriched ?? 0,
          }),
          transient: upkeepIsTransient,
        });
      } catch (e) {
        publishBanner(sequence, {
          tone: 'err',
          text:
            e instanceof Error
              ? e.message
              : t('library.page.artistDetailView.discographyRefreshFailed', {
                  defaultValue: 'Discography refresh failed',
                }),
          transient: upkeepIsTransient,
        });
      }
    });
    setDiscographyBusy(false);
  }

  // a view switch is the same page: it replaces the history entry, so back
  // (the browser's too) leaves the artist instead of undoing each switch
  function setReleasesMode(mode: 'library' | 'all') {
    void navigate({
      replace: true,
      search: (p) => ({
        ...p,
        releases: mode,
        artistView: 'releases',
        immersive: mode === 'library' ? false : p.immersive,
      }),
    });
  }

  /** ldp-04: the filter bar governs `All Releases` in BOTH render modes, so
   *  switching Table ↔ Legacy never silently changes which releases are on
   *  screen. `My Library` is untouched by it, exactly as specified. */
  const describeAlbum = (album: LibraryV2AlbumSummary) => ({
    title: album.title,
    album_type: album.album_type,
    release_types: album.release_types,
  });
  // #2055: live records, soundtracks and the rest get sections of their own,
  // on both tabs and in both render modes
  const artistReleases = artistQuery.data;
  const albumsBySection = groupReleases(
    {
      albums: visibleReleases(artistReleases?.albums ?? [], releasesMode),
      eps: visibleReleases(artistReleases?.eps ?? [], releasesMode),
      singles: visibleReleases(artistReleases?.singles ?? [], releasesMode),
    },
    describeAlbum,
  );
  function releasesOf(category: DiscographySection): LibraryV2AlbumSummary[] {
    const base = albumsBySection[category];
    if (releasesMode !== 'all') return base;
    return base.filter((album) =>
      passesDiscographyFilters(describeAlbum(album), filters, album.tracks_present > 0, category),
    );
  }
  const describeProviderRelease = (release: ProviderRelease) => ({
    title: release.title,
    album_type: release.album_type,
    secondary_types: release.secondary_types,
  });
  const readOnlyBySection = groupReleases(
    {
      albums: readOnlyDiscography.releasesFor('albums'),
      eps: readOnlyDiscography.releasesFor('eps'),
      singles: readOnlyDiscography.releasesFor('singles'),
    },
    describeProviderRelease,
    Boolean(filters.musicbrainz),
  );
  const otherBySection = groupReleases(
    {
      albums: otherSources.byBucket('album'),
      eps: otherSources.byBucket('ep'),
      singles: otherSources.byBucket('single'),
    },
    describeCard,
  );
  const sectionCounts = Object.fromEntries(
    DISCOGRAPHY_SECTIONS.map((s) => [
      s,
      albumsBySection[s].length + readOnlyBySection[s].length + otherBySection[s].length,
    ]),
  ) as Record<DiscographySection, number>;

  /** a release you have opens its own page; one you don't opens dev's
   *  Download Missing Tracks modal, the way the provider page did, from the
   *  release's id in the artist's source */
  function openReleaseCard(card: DiscographyCard) {
    if (card.albumId) {
      const release = [
        ...(artist?.albums ?? []),
        ...(artist?.eps ?? []),
        ...(artist?.singles ?? []),
      ].find((a) => a.id === card.albumId);
      // the first source both the release and the artist are known to: a
      // discography row can carry only a deezer id while the artist's
      // identity here is spotify
      const shared = ['spotify', 'deezer', 'itunes', 'musicbrainz', 'tidal', 'qobuz'].find(
        (source) => release?.provider_ids?.[source] && artistProviderIds[source],
      );
      // the download modal unless the release is complete: a part-owned
      // album (1 of 22) went to its album page, with no way to fetch the
      // rest from there. the album page stays on My Library
      const complete = card.totalTracks > 0 && card.ownedTracks >= card.totalTracks;
      if (!complete && shared) {
        void openProviderRelease(
          { ...card, providerId: release!.provider_ids![shared] },
          { ...releaseCardArtist, id: artistProviderIds[shared] ?? null, source: shared },
        );
        return;
      }
      void navigate({ search: (p) => ({ ...p, album: card.albumId }) });
      return;
    }
    if (card.providerId) void openProviderRelease(card, releaseCardArtist);
  }

  // Auto-fetches the discography for "All Releases" — on an explicit toggle
  // click AND on mount when the URL already has `releases=all` (bookmark,
  // back-navigation), which a click-only handler would never see.
  useEffect(() => {
    if (releasesMode !== 'all') {
      attemptedDiscographyFetchRef.current = false;
      return;
    }
    if (
      writesDiscography &&
      shouldAutoFetchDiscography({
        discographyCount: artist?.discography_count,
        discographyBusy,
        alreadyAttempted: attemptedDiscographyFetchRef.current,
        syncedAt: artist?.discography_synced_at,
      })
    ) {
      attemptedDiscographyFetchRef.current = true;
      void updateDiscography((artist?.discography_count ?? 0) > 0);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    releasesMode,
    writesDiscography,
    artist?.discography_count,
    artist?.discography_synced_at,
    discographyBusy,
  ]);

  /** Route a toolbar/row action: Interactive Search opens the window;
   *  Automatic Search (any scope) / per-track Search run the scoped
   *  server-side search (deep-dive C1) — the entity ref decides whether it
   *  searches this one track, this one album, or the whole artist. */
  function handleAction(action: string, entity?: Lib2EntityRef) {
    if (!canWish) return;
    if (INTERACTIVE_RE.test(action)) {
      if (!canGrab) return;
      setModalAction({ action, entity });
      return;
    }
    if (SCOPED_SEARCH_RE.test(action)) {
      if (searchBusy || !canSearch) return;
      const scope = resolveSearchScope(entity, artistId);
      runScoped(scope.entity, scope.id);
    }
  }

  async function syncFromMediaServer() {
    if (!canWish || searchBusy) return;
    await runBannerTask(async ({ sequence }) => {
      publishBanner(sequence, {
        tone: 'busy',
        text: t('library.page.artistDetailView.syncingArtist', {
          defaultValue: 'Syncing artist from media server…',
        }),
      });
      try {
        const jobId = await startLibraryV2ArtistServerSync(artistId);
        const state = await awaitBulkJobState(queryClient, jobId);
        if (state.error) throw new Error(state.error);
        const result = syncResultMessage((state.result ?? {}) as Record<string, unknown>);
        publishBanner(sequence, {
          tone: result.tone === 'warning' ? 'err' : 'ok',
          text: result.message,
        });
        await invalidateLibraryV2(queryClient);
      } catch (error) {
        publishBanner(sequence, {
          tone: 'err',
          text: mutationErrorMessage(
            error,
            t('library.page.artistDetailView.mediaServerSyncFailed', {
              defaultValue: 'Media-server sync failed',
            }),
          ),
        });
      }
    });
  }

  /** what this library holds for the artist: profile, releases, size, which
   *  media servers know it, what's queued. both header shapes show it. */
  const libraryFacts = artist ? (
    <>
      <span className={`${styles.detailLabel} ${styles.labelProfile}`}>
        <SvgIcon name="star" />
        {artist.quality_profile
          ? profileLabel(artist.quality_profile.name, artist.quality_profile_source)
          : t('library.page.artistDetailView.noQualityProfile', {
              defaultValue: 'No quality profile',
            })}
      </span>
      <span className={styles.detailLabel}>
        <SvgIcon name="tracks" />
        {t('library.page.artistDetailView.releaseCount', {
          defaultValue: '{{count}} releases',
          count: releaseLeads([...artist.albums, ...(artist.eps ?? []), ...artist.singles]).length,
        })}
      </span>
      {artist.total_size_bytes > 0 ? (
        <span className={styles.detailLabel}>
          <SvgIcon name="folder" />
          {formatFileSize(artist.total_size_bytes)}
        </span>
      ) : null}
      <MediaServerRecognitionBadges sources={artist.media_server_sources} variant="header" />
      <ArtistQueueSummary tracks={queueStatusQuery.data?.tracks ?? {}} />
    </>
  ) : null;

  const headerToggle = <HeaderToggle mode={headerMode} />;

  return (
    <div ref={artistTopRef} className={`${styles.page} ${styles.detailView}`}>
      <BackLink onClick={back.onBack}>{back.label}</BackLink>
      {artistQuery.isError ? (
        // iss29-C04: without this branch `isLoading` false + `artist` undefined
        // fell through to "Loading…" forever — a stale bookmark to a deleted
        // artist (404) span the page for good, with no message and no retry.
        <div className={styles.emptyState}>
          <h2>
            {t('library.page.artistDetailView.notFound', { defaultValue: 'Artist not found' })}
          </h2>
          <p>
            {mutationErrorMessage(
              artistQuery.error,
              t('library.page.artistDetailView.loadFailed', {
                defaultValue: 'This artist could not be loaded.',
              }),
            )}
          </p>
        </div>
      ) : artistQuery.isLoading || !artist ? (
        <ArtistViewSkeleton />
      ) : (
        <>
          {
            <div className={`${styles.pageToolbar} ${toolbarStuck ? styles.pageToolbarStuck : ''}`}>
              {toolbarStuck ? (
                <button
                  type="button"
                  className={styles.toolbarIdentity}
                  title={t('library.page.artistDetailView.backToTop', {
                    defaultValue: 'Back to the top',
                  })}
                  onClick={() =>
                    artistTopRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
                  }
                >
                  <Artwork
                    src={artist.image_url ?? ''}
                    remote={artist.remote_image_url}
                    alt=""
                    className={styles.toolbarIdentityArt}
                    thumb
                  />
                  <span className={styles.toolbarIdentityName}>{artist.name}</span>
                </button>
              ) : null}
              <div className={styles.toolbarGroup}>
                {/* The bar as named actions: View Settings (in Tools) picks
                    which of them show. Tools itself always stays. */}
                {(
                  [
                    [
                      'automatic_search',
                      <ActionButton
                        icon="automatic"
                        label={t('library.page.artistDetailView.automaticSearch', {
                          defaultValue: 'Automatic Search',
                        })}
                        primary
                        requiresWish
                        requiresDownload="search"
                        title={t('library.page.artistDetailView.automaticSearchTitle', {
                          defaultValue: 'Search missing/upgradable tracks for this artist',
                        })}
                        // dd28-16: a double click double-POSTed; the server answered
                        // 409 (job already running) and the client rendered that as
                        // "Search failed" over a search that was in fact running.
                        busy={searchBusy}
                        onClick={() => handleAction('Automatic Search')}
                      />,
                    ],
                    [
                      'interactive_search',
                      <ActionButton
                        icon="interactive"
                        label={t('library.page.artistDetailView.interactiveSearch', {
                          defaultValue: 'Interactive Search',
                        })}
                        requiresWish
                        requiresDownload="grab"
                        title={t('library.page.artistDetailView.interactiveSearchTitle', {
                          defaultValue:
                            'Manually select from search results across all configured sources',
                        })}
                        onClick={() => handleAction('Interactive Search')}
                      />,
                    ],
                    [
                      'enhance_quality',
                      <EnhanceQualityButton
                        artistId={artistId}
                        artistName={artist.name}
                        busy={searchBusy}
                        onEnhance={(trackIds, targetProfileId) =>
                          runScoped('artists', artistId, () =>
                            startLibraryV2Enhance('artists', artistId, trackIds, targetProfileId),
                          )
                        }
                      />,
                    ],
                  ] as const
                )
                  .filter(([id]) => toolbarButtons?.[id] !== false)
                  .map(([id, action]) => (
                    <Fragment key={id}>{action}</Fragment>
                  ))}
              </div>
              <div className={styles.toolbarGroup}>
                {(
                  [
                    ['refresh_scan', <ArtistRefreshButton artistId={artistId} />],
                    [
                      'history',
                      <ActionButton
                        icon="history"
                        label={t('library.page.artistDetailView.history', {
                          defaultValue: 'History',
                        })}
                        title={t('library.page.artistDetailView.historyTitle', {
                          defaultValue: 'Recent activity for this artist',
                        })}
                        requiresWrite={false}
                        onClick={() => setShowHistory(true)}
                      />,
                    ],
                    [
                      'artist_settings',
                      <ActionButton
                        icon="settings"
                        label={t('library.page.artistDetailView.artistSettings', {
                          defaultValue: 'Artist Settings',
                        })}
                        title={t('library.page.artistDetailView.artistSettingsTitle', {
                          defaultValue:
                            'Folder and tag name, quality profile, Watchlist, new releases and audiobook filing',
                        })}
                        requiresWrite={false}
                        onClick={() => setShowArtistSettings(true)}
                      />,
                    ],
                    [
                      'review_lock',
                      <ReviewLockButton
                        entity="artist"
                        id={artistId}
                        name={artist.name}
                        variant="toolbar"
                      />,
                    ],
                    [
                      'rename_hint',
                      // #2141: what Preview rename would change, without opening it
                      renameCheck.total > 0 ? (
                        <ActionButton
                          icon="folder"
                          label={t('library.page.artistDetailView.toRename', {
                            defaultValue: '{{count}} to rename',
                            count: renameCheck.total,
                          })}
                          title={renameHintTitle(renameCheck.total)}
                          onClick={() => setShowReorganizeAll(true)}
                        />
                      ) : null,
                    ],
                  ] as const
                )
                  .filter(([id]) => toolbarButtons?.[id] !== false)
                  .map(([id, action]) => (
                    <Fragment key={id}>{action}</Fragment>
                  ))}
                <ArtistToolsMenu
                  onViewSettings={() => setShowViewSettings(true)}
                  artistId={artistId}
                  artistName={artistName}
                  onRetag={() =>
                    setRetagTarget({ entity: 'artists', id: artistId, title: artist.name })
                  }
                  onUseFileTags={() => setUseFileTagsTarget({ id: artistId, title: artist.name })}
                  onReorganizeAll={() => setShowReorganizeAll(true)}
                  onMaintenance={() => setShowMaintenance(true)}
                  onManualImport={() => void navigate({ to: '/import' })}
                  onEditMetadata={() => setShowEditArtist(true)}
                  onPhoto={() => setShowArtPicker(true)}
                  onManageTracks={() => setShowManageTracks(true)}
                  onUpdateDiscography={() => void updateDiscography()}
                  onServerSync={
                    artist.media_server_sources?.length
                      ? () => void syncFromMediaServer()
                      : undefined
                  }
                  discographyBusy={discographyBusy}
                  onDelete={() =>
                    setDeleteTarget({ entity: 'artists', id: artistId, title: artist.name })
                  }
                />
              </div>
            </div>
          }

          <OwnedArtistReorganizeQueue artistId={artistId} />
          {grabBanner ? (
            <StatusNotice
              tone={grabBanner.tone}
              text={grabBanner.text}
              transient={grabBanner.transient}
              onDismiss={() => setGrabBanner(null)}
            />
          ) : null}

          {headerMode === 'rich' ? (
            <CatalogueArtistHero
              artist={artist}
              onPickImage={() => setShowArtPicker(true)}
              headerToggle={headerToggle}
              facts={libraryFacts}
              filePreviews={filePreviews}
              otherSourceCounts={{
                album: otherSources.byBucket('album').length,
                ep: otherSources.byBucket('ep').length,
                single: otherSources.byBucket('single').length,
              }}
            />
          ) : (
            <header className={styles.detailHeader}>
              {artist.image_url || artist.remote_image_url ? (
                <div
                  className={styles.heroBackdrop}
                  style={{
                    backgroundImage: `url("${(artist.image_url || artist.remote_image_url || '').replace(/"/g, '%22')}")`,
                  }}
                  aria-hidden="true"
                />
              ) : null}
              <Artwork
                src={artist.image_url ?? ''}
                remote={artist.remote_image_url}
                alt={artist.name}
                className={styles.detailThumb}
              />
              <div className={styles.detailMeta}>
                <p className={styles.heroEyebrow}>
                  <span className={styles.heroEyebrowDot} aria-hidden="true" />
                  {artistEyebrow(artist)}
                </p>
                <div className={styles.detailTitleRow}>
                  <MonitorToggle
                    entity="artists"
                    id={artist.id}
                    monitored={artist.monitored}
                    prominent
                  />
                  <h1 className={styles.title} title={artist.name}>
                    {artist.name}
                  </h1>
                  {headerToggle}
                </div>
                <p className={styles.subtitle}>
                  {t('library.page.artistDetailView.albumSinglesCount', {
                    defaultValue: '{{albums}} albums · {{singles}} singles',
                    albums: artist.album_count,
                    singles: artist.single_count,
                  })}
                </p>
                <div className={styles.detailLabels}>{libraryFacts}</div>
                {artist.genres.length > 0 ? (
                  <p className={styles.genres}>{artist.genres.join(', ')}</p>
                ) : null}
                <FromNetwork {...artist.from_network} />
                <div className={styles.artistLinkedMetadata}>
                  <ArtistMatchChips artist={artist} />
                  <ArtistAliases artistId={artist.id} artistName={artist.name} {...filePreviews} />
                </div>
              </div>
            </header>
          )}

          <ArtistYourPlays
            artistId={artistId}
            artistName={artist.name}
            plays={showSection('your_plays')}
            mostPlayed={showSection('most_played')}
          />
          <ComingReleases releases={artist.coming} />

          <div ref={heroSentinelRef} className={styles.heroSentinel} aria-hidden="true" />
          <div className={styles.releasesBar}>
            <div className={styles.releasesToggle}>
              {inLibrary ? (
                <button
                  type="button"
                  className={releasesMode === 'library' ? styles.viewActive : ''}
                  aria-pressed={releasesMode === 'library'}
                  onClick={() => setReleasesMode('library')}
                >
                  {t('library.page.artistDetailView.myLibrary', { defaultValue: 'My Library' })}
                </button>
              ) : null}
              <button
                type="button"
                className={releasesMode === 'all' ? styles.viewActive : ''}
                aria-pressed={releasesMode === 'all'}
                onClick={() => setReleasesMode('all')}
              >
                {t('library.page.artistDetailView.discovery', { defaultValue: 'Discovery' })}
                {artist.discography_count > 0 ? (
                  <span className={styles.sectionCount}>{artist.discography_count}</span>
                ) : null}
              </button>
            </div>
            {releasesMode === 'all' && heldHere ? (
              <div className={styles.releasesToggle}>
                <button
                  type="button"
                  className={releaseView === 'table' ? styles.viewActive : ''}
                  aria-pressed={releaseView === 'table'}
                  onClick={() =>
                    void navigate({
                      replace: true,
                      search: (p) => ({ ...p, releaseView: 'table' }),
                    })
                  }
                >
                  {t('library.page.artistDetailView.tableView', { defaultValue: 'Table View' })}
                </button>
                <button
                  type="button"
                  className={releaseView === 'cards' ? styles.viewActive : ''}
                  aria-pressed={releaseView === 'cards'}
                  onClick={() =>
                    void navigate({
                      replace: true,
                      search: (p) => ({ ...p, releaseView: 'cards' }),
                    })
                  }
                >
                  {t('library.page.artistDetailView.discoverView', {
                    defaultValue: 'Discover View',
                  })}
                </button>
              </div>
            ) : null}
            <span className={styles.releasesHint}>
              {releasesMode === 'all'
                ? t('library.page.artistDetailView.discographyHint', {
                    defaultValue:
                      'Full discography from the metadata provider. Add a release to your Wishlist to get it.',
                  })
                : t('library.page.artistDetailView.libraryHint', {
                    defaultValue: 'Releases in your library, plus the ones on your Wishlist.',
                  })}
            </span>
          </div>

          {releasesMode === 'all' ? (
            <DiscographyFilterBar
              state={filters}
              onChange={setFilters}
              counts={sectionCounts}
              otherSources={otherSources.enabled}
              otherSourcesBusy={otherSources.busy}
              onToggleOtherSources={otherSources.available ? otherSources.toggle : undefined}
            />
          ) : null}

          {releasesMode === 'all' && !tableView ? (
            <DiscographySections>
              {DISCOGRAPHY_SECTIONS.map((section) => {
                const title = SECTION_LABELS[section];
                const entries = releasesOf(section);
                const cards = [
                  ...entries.map((entry) => ({
                    ...catalogueCard(entry),
                    listedOn:
                      otherSources.enabled && entry.tracks_present === 0
                        ? listedSource(entry.provider_ids)
                        : undefined,
                  })),
                  ...readOnlyBySection[section]
                    .filter((release) =>
                      passesDiscographyFilters(
                        describeProviderRelease(release),
                        filters,
                        release.owned === true,
                        section,
                      ),
                    )
                    .map(providerCard),
                  ...otherBySection[section].filter((card) =>
                    passesDiscographyFilters(
                      describeCard(card),
                      filters,
                      card.owned === true,
                      section,
                    ),
                  ),
                ];
                if (cards.length === 0) return null;
                return (
                  <DiscographySection
                    key={section}
                    title={title}
                    stats={
                      <>
                        <span>
                          {t('library.page.artistDetailView.ownedCount', {
                            defaultValue: '{{count}} owned',
                            count: entries.filter((e) => e.tracks_present > 0).length,
                          })}
                        </span>
                        <span>
                          {t('library.page.artistDetailView.missingCount', {
                            defaultValue: '{{count}} missing',
                            count: entries.filter((e) => e.tracks_present === 0).length,
                          })}
                        </span>
                      </>
                    }
                  >
                    <ReleaseCardGrid
                      cards={cards}
                      openTitle={t('library.page.artistDetailView.openRelease', {
                        defaultValue: 'Open release',
                      })}
                      onOpen={openReleaseCard}
                      extras={(card) => (
                        <ReleaseCardExtras card={card} artist={releaseCardArtist} />
                      )}
                    />
                  </DiscographySection>
                );
              })}
            </DiscographySections>
          ) : (
            <>
              {DISCOGRAPHY_SECTIONS.map((section) => (
                <AlbumGroup
                  key={section}
                  title={SECTION_LABELS[section]}
                  albums={releasesOf(section)}
                  artistId={artistId}
                  artistName={artist.name}
                  // a section that is not a release type of its own acts on
                  // exactly the releases it lists (the route takes the ids)
                  scope={
                    section === 'albums' || section === 'eps' || section === 'singles'
                      ? section
                      : 'all'
                  }
                  queueStatusByAlbum={queueStatusQuery.data?.albums ?? {}}
                  queueStatusTracks={queueStatusQuery.data?.tracks ?? {}}
                  onAction={handleAction}
                />
              ))}
              <ReleasesEmptyState
                hidden={
                  DISCOGRAPHY_SECTIONS.some((section) => releasesOf(section).length > 0) ||
                  // only guest spots here, on disk or wanted: Appears On below lists them
                  (releasesMode !== 'all' && artistStanding(artist) === 'featured')
                }
                mode={releasesMode}
                onShowAll={() => setReleasesMode('all')}
              />
            </>
          )}
          {releasesMode === 'all' ? (
            <div className={styles.musicVideosPanel}>
              <ArtistVideosSection artistName={artist.name} />
            </div>
          ) : null}
          {/* in both views: the artist's tracks on other artists' releases are
              in the library too, a featured artist's My Library was empty */}
          <AppearsOnSection
            artistId={artist.id}
            artistName={artist.name}
            onOpenAlbum={(a) => void navigate({ search: (p) => ({ ...p, album: Number(a.id) }) })}
            onOpenArtist={(id) => openArtist(Number(id))}
          />
          {showSection('connections') ? (
            <ConnectionsSection
              artistName={artist.name}
              mbid={String(artist.provider_ids?.musicbrainz ?? '')}
            />
          ) : null}
          {showSimilar ? <SimilarArtistsSection /> : null}
          {showSection('concerts') ? (
            <ConcertsSection
              artistName={artist.name}
              mbid={String(artist.provider_ids?.musicbrainz ?? '')}
            />
          ) : null}
          {showSection('concerts') ? <NewsSection artistName={artist.name} /> : null}
          {modalAction && INTERACTIVE_RE.test(modalAction.action) ? (
            <InteractiveSearchModal
              initialQuery={buildSearchQuery(artist.name, modalAction.action, modalAction.entity)}
              qualityProfile={artist.quality_profile}
              entity={modalAction.entity}
              canWrite={canWish}
              onClose={() => setModalAction(null)}
            />
          ) : null}
          {showArtistSettings ? (
            <ArtistSettingsModal
              artist={artist}
              onClose={() => setShowArtistSettings(false)}
              onPreviewRename={() => {
                setShowArtistSettings(false);
                setShowReorganizeAll(true);
              }}
              onPreviewRetag={() => {
                setShowArtistSettings(false);
                setRetagTarget({ entity: 'artists', id: artistId, title: artist.name });
              }}
            />
          ) : null}
          {showViewSettings ? (
            <ViewSettingsDialog onClose={() => setShowViewSettings(false)} />
          ) : null}
          {showHistory ? (
            <HistoryModal
              scope="artist"
              entityId={artistId}
              onClose={() => setShowHistory(false)}
            />
          ) : null}
          {showMaintenance ? (
            <MaintenanceModal
              artistId={artist.id}
              artistName={artist.name}
              onClose={() => setShowMaintenance(false)}
            />
          ) : null}
          {showManageTracks ? (
            <ManageTracksModal artistId={artistId} onClose={() => setShowManageTracks(false)} />
          ) : null}
          {showReorganizeAll ? (
            <ArtistRenamePreviewModal
              albums={[...artist.albums, ...(artist.eps ?? []), ...artist.singles]}
              artistId={artistId}
              artistName={artist.name}
              onClose={() => setShowReorganizeAll(false)}
            />
          ) : null}

          {showEditArtist ? (
            <EditArtistModal artist={artist} onClose={() => setShowEditArtist(false)} />
          ) : null}
          {showArtPicker ? (
            <ArtistImagePickerModal
              artistId={artist.id}
              artistName={artist.name}
              onClose={() => setShowArtPicker(false)}
            />
          ) : null}
          {retagTarget ? (
            <RetagModal
              entity={retagTarget.entity}
              id={retagTarget.id}
              title={retagTarget.title}
              onClose={() => setRetagTarget(null)}
            />
          ) : null}
          {useFileTagsTarget ? (
            <UseFileTagsModal
              entity="artists"
              id={useFileTagsTarget.id}
              title={useFileTagsTarget.title}
              onClose={() => setUseFileTagsTarget(null)}
            />
          ) : null}
          {deleteTarget ? (
            <DeleteConfirmModal
              entity={deleteTarget.entity}
              id={deleteTarget.id}
              title={deleteTarget.title}
              onDone={() => {
                setDeleteTarget(null);
                void navigate({ search: (p) => ({ ...p, artist: undefined }) });
              }}
              onClose={() => setDeleteTarget(null)}
            />
          ) : null}
        </>
      )}
    </div>
  );
}

/** Poll the background bulk-job status until it settles, then refresh. */
async function awaitBulkJobState(
  queryClient: ReturnType<typeof useQueryClient>,
  jobId: string,
  isCurrent?: () => boolean,
): Promise<LibraryV2JobState> {
  let polls = 0;
  for (;;) {
    // §27 side finding: without this the poll loop kept running after the user
    // navigated away mid-refresh. A leak rather than a data risk, but there is
    // no reason to keep asking once nobody is listening.
    if (isCurrent && !isCurrent()) {
      return { running: false } as LibraryV2JobState;
    }
    const state = await fetchLibraryV2JobStatus(jobId);
    if (!state.running) {
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      return state;
    }
    polls += 1;
    // A long-running server job stays running. After five minutes back off to
    // reduce traffic, but never manufacture a terminal failure client-side.
    const delayMs = polls < 300 ? 1000 : 5000;
    await new Promise((r) => setTimeout(r, delayMs));
  }
}

/** Poll the background bulk-job status until it settles, then refresh. */
async function awaitBulkJob(
  queryClient: ReturnType<typeof useQueryClient>,
  jobId: string,
): Promise<string | null> {
  const state = await awaitBulkJobState(queryClient, jobId);
  return state.error;
}

/** Deep-dive C1: run the scoped Automatic Search endpoint for exactly one
 *  artist/album/track and report a banner-ready outcome. Replaces the old
 *  client-side best-pick heuristic (A4) — the server does the searching,
 *  candidate-walking and grabbing through the normal wishlist pipeline.
 *  `start` swaps in another way to start that same job (Enhance Quality). */
async function runScopedSearch(
  queryClient: ReturnType<typeof useQueryClient>,
  entity: 'artists' | 'albums' | 'tracks',
  id: number,
  isCurrent?: () => boolean,
  start: () => Promise<string> = () => startLibraryV2ScopedSearch(entity, id),
): Promise<{ tone: 'ok' | 'err'; text: string }> {
  try {
    const jobId = await start();
    const state = await awaitBulkJobState(queryClient, jobId, isCurrent);
    if (state.error)
      return {
        tone: 'err',
        text: i18nT('library.page.runScopedSearch.searchFailedWith', {
          defaultValue: 'Search failed: {{error}}',
          error: state.error,
        }),
      };
    const dispatchError = state.result?.dispatch_error;
    if (dispatchError)
      return {
        tone: 'err',
        text: i18nT('library.page.runScopedSearch.searchFailedWith', {
          defaultValue: 'Search failed: {{error}}',
          error: dispatchError,
        }),
      };
    return {
      tone: 'ok',
      text: i18nT('library.page.runScopedSearch.searchStarted', {
        defaultValue:
          'Search started for the missing and upgradable Wishlist tracks in scope. Progress is on the Downloads page.',
      }),
    };
  } catch (e) {
    return {
      tone: 'err',
      text:
        e instanceof Error
          ? e.message
          : i18nT('library.page.runScopedSearch.searchFailed', {
              defaultValue: 'Search failed',
            }),
    };
  }
}

type ScopedSearchBanner = {
  tone: 'busy' | 'ok' | 'err';
  text: string;
  /** not kept in the notification panel (#2191) */
  transient?: boolean;
} | null;

/** Shared owner of the scoped-search banner (dd28-16).
 *
 *  Every "Automatic Search"/"Search" button wrote into one shared banner via a
 *  bare `void runScopedSearch(...).then(setBanner)`. Searching track A and then
 *  track B meant A's slower result landed last and overwrote B's — the user
 *  read the wrong outcome, up to an "ok" sitting over a real failure. The
 *  buttons were not disabled while a request was in flight either, so a double
 *  click double-POSTed; the server is idempotent (409 from the job registry)
 *  but the client rendered that 409 as "Search failed: …" over a search that
 *  was in fact running.
 *
 *  Interactive Search already solved this with a run-sequence ref; this is the
 *  same guard, shared by every scoped-search caller (and by the discography
 *  refresh, which writes into the same banner).
 */
function useScopedSearchBanner() {
  const queryClient = useQueryClient();
  const [banner, setBanner] = useState<ScopedSearchBanner>(null);
  const [busy, setBusy] = useState(false);
  const runSequenceRef = useRef(0);
  const mountedRef = useRef(true);
  useEffect(
    () => () => {
      mountedRef.current = false;
    },
    [],
  );

  /** Publish a banner only if this is still the newest run and we're mounted. */
  function publish(sequence: number, next: ScopedSearchBanner) {
    if (!mountedRef.current || sequence !== runSequenceRef.current) return;
    setBanner(next);
  }

  async function run<T>(
    task: (signal: { sequence: number; isCurrent: () => boolean }) => Promise<T>,
  ): Promise<void> {
    const sequence = ++runSequenceRef.current;
    setBusy(true);
    try {
      await task({
        sequence,
        isCurrent: () => mountedRef.current && sequence === runSequenceRef.current,
      });
    } finally {
      if (mountedRef.current && sequence === runSequenceRef.current) setBusy(false);
    }
  }

  function runScoped(
    entity: 'artists' | 'albums' | 'tracks',
    id: number,
    start?: () => Promise<string>,
  ) {
    void run(async ({ sequence, isCurrent }) => {
      publish(sequence, {
        tone: 'busy',
        text: i18nT('library.page.scopedSearchBanner.searching', { defaultValue: 'Searching…' }),
      });
      const result = await runScopedSearch(queryClient, entity, id, isCurrent, start);
      publish(sequence, result);
    });
  }

  return { banner, setBanner, busy, run, publish, runScoped };
}

/** Resolve the scope a fired "Automatic Search" / "Search" action targets:
 *  the entity ref's most specific id wins (track > album), falling back to
 *  the artist the action originated from. */
function resolveSearchScope(
  entity: Lib2EntityRef | undefined,
  fallbackArtistId: number,
): { entity: 'artists' | 'albums' | 'tracks'; id: number } {
  if (entity?.trackId) return { entity: 'tracks', id: entity.trackId };
  if (entity?.albumId) return { entity: 'albums', id: entity.albumId };
  return { entity: 'artists', id: fallbackArtistId };
}

/** Lidarr-style album list: each album is a block whose header expands to reveal
 *  its track table — contained in the block (no fragile nested-table colspans). */
export function SectionBulkMonitorButton({
  artistId,
  scope,
  title,
  allMonitored,
  albumIds,
}: {
  artistId: number;
  scope: 'albums' | 'eps' | 'singles' | 'all';
  title: string;
  allMonitored: boolean;
  albumIds: number[];
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWish = useLibraryV2CanWish();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const targetMonitored = !allMonitored;

  async function apply() {
    if (!canWish) return;
    setBusy(true);
    setError(null);
    try {
      const jobId = await bulkMonitorLibraryV2Releases(artistId, scope, targetMonitored, albumIds);
      const jobError = await awaitBulkJob(queryClient, jobId);
      if (jobError) throw new Error(jobError);
    } catch (caught) {
      setError(
        mutationErrorMessage(
          caught,
          t('library.page.sectionBulkMonitorButton.updateFailed', {
            defaultValue: 'Could not update {{title}}',
            title: title.toLowerCase(),
          }),
        ),
      );
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    } finally {
      setBusy(false);
    }
  }

  return (
    <span className={styles.sectionBulkControl}>
      <button
        type="button"
        className={styles.sectionBulk}
        data-requires-write=""
        disabled={busy || !canWish}
        title={
          allMonitored
            ? t('library.page.sectionBulkMonitorButton.removeAllTitle', {
                defaultValue: 'Remove all {{title}} from your Wishlist',
                title: title.toLowerCase(),
              })
            : t('library.page.sectionBulkMonitorButton.addAllTitle', {
                defaultValue: 'Add all {{title}} to your Wishlist',
                title: title.toLowerCase(),
              })
        }
        onClick={() => void apply()}
      >
        <WishlistIcon on={allMonitored} />
        {busy
          ? t('library.page.sectionBulkMonitorButton.working', { defaultValue: 'Working…' })
          : allMonitored
            ? t('library.page.sectionBulkMonitorButton.removeAll', {
                defaultValue: 'Remove all from Wishlist',
              })
            : t('library.page.sectionBulkMonitorButton.addAll', {
                defaultValue: 'Add all to Wishlist',
              })}
      </button>
      {error ? (
        <span className={styles.sectionBulkError} role="alert">
          <span>{error}</span>
          <button type="button" className={styles.inlineRetry} onClick={() => void apply()}>
            {t('common.action.retry', { defaultValue: 'Retry' })}
          </button>
        </span>
      ) : null}
    </span>
  );
}

/** Shown when every release group renders nothing. An artist with no releases used to leave the
 *  area below the tabs blank — no explanation, no next step. The two ways out differ by which tab
 *  you are on, so the copy does too: on My Library the catalogue may still have releases to adopt,
 *  while on All Releases an empty result means the discography was never fetched (or filtered out). */
function ReleasesEmptyState({
  hidden,
  mode,
  onShowAll,
}: {
  hidden: boolean;
  mode: 'library' | 'all';
  onShowAll: () => void;
}) {
  const { t } = useTranslation();
  if (hidden) return null;

  return (
    <section className={styles.releasesEmpty}>
      {mode === 'library' ? (
        <>
          <p className={styles.releasesEmptyTitle}>
            {t('library.page.releasesEmptyState.libraryTitle', {
              defaultValue: 'No releases in your library yet',
            })}
          </p>
          <p className={styles.releasesEmptyBody}>
            {t('library.page.releasesEmptyState.libraryBody', {
              defaultValue:
                'Nothing here is owned or on your Wishlist. Check the full discography to pick releases to wishlist, or run Refresh & Scan if the files are already on disk.',
            })}
          </p>
          <button type="button" className={styles.releasesEmptyAction} onClick={onShowAll}>
            {t('library.page.releasesEmptyState.showAll', { defaultValue: 'Show all releases' })}
          </button>
        </>
      ) : (
        <>
          <p className={styles.releasesEmptyTitle}>
            {t('library.page.releasesEmptyState.allTitle', { defaultValue: 'No releases match' })}
          </p>
          <p className={styles.releasesEmptyBody}>
            {t('library.page.releasesEmptyState.allBody', {
              defaultValue:
                'The discography is either empty for this artist or every release is filtered out. Clear the release-type filters, or run Refresh & Scan to fetch it again.',
            })}
          </p>
        </>
      )}
    </section>
  );
}

function AlbumGroup({
  title,
  albums,
  artistId,
  artistName,
  scope,
  queueStatusByAlbum,
  queueStatusTracks,
  onAction,
}: {
  title: string;
  albums: LibraryV2AlbumSummary[];
  artistId: number;
  artistName: string;
  scope: 'albums' | 'eps' | 'singles' | 'all';
  queueStatusByAlbum: Record<number, LibraryV2QueueStatusAlbum>;
  queueStatusTracks: Record<number, LibraryV2QueueStatusEntry>;
  onAction: ActionHandler;
}) {
  if (albums.length === 0) return null;
  const allMonitored = albums.every((a) => a.monitored);

  return (
    <section className={styles.section}>
      <h2 className={styles.sectionTitle}>
        {title} <span className={styles.sectionCount}>{albums.length}</span>
        <SectionBulkMonitorButton
          artistId={artistId}
          scope={scope}
          title={title}
          allMonitored={allMonitored}
          albumIds={albums.map((album) => album.id)}
        />
      </h2>
      <div className={styles.albumList}>
        {albums.map((album) => (
          <AlbumBlock
            key={album.id}
            album={album}
            artistId={artistId}
            artistName={artistName}
            queueRollup={queueStatusByAlbum[album.id]}
            queueStatusTracks={queueStatusTracks}
            onAction={onAction}
          />
        ))}
      </div>
    </section>
  );
}

function AlbumBlock({
  album,
  artistId,
  artistName,
  queueRollup,
  onAction,
  queueStatusTracks,
}: {
  album: LibraryV2AlbumSummary;
  artistId: number;
  /** Who the album is filed under today — the reassign modal says so, and the
   *  summary row itself has no artist on it. */
  artistName: string;
  /** Undefined when nothing of this album is in flight. */
  queueRollup: LibraryV2QueueStatusAlbum | undefined;
  onAction: ActionHandler;
  queueStatusTracks: Record<number, LibraryV2QueueStatusEntry>;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const router = useRouter();
  const pageSearch = Route.useSearch();
  const openTrackArtist = useOpenTrackArtist();
  const lockedIds = useLockedIds();
  const rename = useRenameCheck(artistId);
  const [open, setOpen] = useState(false);
  // Browser `dblclick` can span changing descendants (title, cover, empty row space) and its click
  // counter carries surprising state across rerenders. A timestamp owned by THIS album makes the
  // intent local and deterministic: only two clicks on the same album within this window.
  const lastAlbumClickAt = useRef<number | null>(null);
  const profilesQuery = useQuery(libraryV2QualityProfilesQueryOptions());
  const profileName =
    (profilesQuery.data ?? []).find((p) => p.id === album.quality_profile_id)?.name ?? null;
  const releaseDate =
    formatReleaseDate(album.release_date) || (album.year ? String(album.year) : null);
  const openAlbumDetail = () => {
    void navigate({
      search: (previous) => ({ ...previous, album: album.id }),
    });
  };
  // #2204: the title is a real link to the album page, so a middle click or
  // "open in new tab" works; the rest of the row still expands
  const albumHref = router.buildLocation({
    to: '/library',
    search: { ...pageSearch, album: album.id },
  }).href;
  const handleAlbumClick = () => {
    const now = Date.now();
    const previous = lastAlbumClickAt.current;
    if (previous != null && now - previous >= 0 && now - previous <= 300) {
      lastAlbumClickAt.current = null;
      openAlbumDetail();
      return;
    }
    lastAlbumClickAt.current = now;
    setOpen((current) => !current);
  };
  return (
    <div className={`${styles.albumBlock} ${open ? styles.albumBlockOpen : ''}`}>
      <div
        className={styles.albumHead}
        title={t('library.page.albumBlock.expandHint', {
          defaultValue: 'Click to expand or collapse · Double-click to open the album page',
        })}
        onClick={handleAlbumClick}
      >
        <MonitorToggle entity="albums" id={album.id} monitored={album.monitored} />
        <Artwork
          src={album.image_url ?? ''}
          remote={album.remote_image_url}
          alt={album.title}
          className={styles.albumHeadThumb}
          thumb
        />
        <div className={styles.albumHeadMeta}>
          <a
            href={albumHref}
            className={styles.albumHeadTitleButton}
            title={t('library.page.albumBlock.openAlbumPage', {
              defaultValue: 'Open the album page',
            })}
            onClick={(event) => {
              event.stopPropagation();
              // a modified or non-primary click is the browser's: new tab, new window
              if (
                event.button !== 0 ||
                event.metaKey ||
                event.ctrlKey ||
                event.shiftKey ||
                event.altKey
              ) {
                return;
              }
              event.preventDefault();
              openAlbumDetail();
            }}
          >
            {album.title}
          </a>
          <AlbumQueuePill rollup={queueRollup} />
          <div className={styles.albumHeadFacts}>
            <AlbumSizeBadge bytes={album.total_size_bytes} />
            <span
              className={styles.albumDateBadge}
              title={t('library.page.albumBlock.releaseDate', { defaultValue: 'Release date' })}
            >
              {releaseDate || '—'}
            </span>
            <span
              className={styles.qualityProfileBadge}
              title={t('library.page.albumBlock.qualityProfileTitle', {
                defaultValue: 'Quality profile: {{name}}',
                name:
                  profileName ||
                  t('library.page.albumBlock.defaultProfile', { defaultValue: 'Default' }),
              })}
            >
              <SvgIcon name="star" />
              {profileName ||
                t('library.page.albumBlock.defaultProfile', { defaultValue: 'Default' })}
            </span>
            {album.tracks_present > 0 ? (
              <AlbumRenameBadge artistId={artistId} albumId={album.id} albumTitle={album.title} />
            ) : null}
          </div>
        </div>
        {/* Sonarr's season toggle: in the middle of the row, out of the way of
            the wishlist heart at its start */}
        <button
          type="button"
          className={`${styles.albumExpand} ${open ? styles.albumExpandOpen : ''}`}
          aria-expanded={open}
          aria-label={
            open
              ? t('library.page.albumBlock.hideTracksOf', {
                  defaultValue: 'Hide the tracks of {{title}}',
                  title: album.title,
                })
              : t('library.page.albumBlock.showTracksOf', {
                  defaultValue: 'Show the tracks of {{title}}',
                  title: album.title,
                })
          }
          title={
            open
              ? t('library.page.albumBlock.hideTracks', { defaultValue: 'Hide tracks' })
              : t('library.page.albumBlock.showTracks', { defaultValue: 'Show tracks' })
          }
          onClick={(event) => {
            event.stopPropagation();
            setOpen((current) => !current);
          }}
        >
          <SvgIcon name="chevronDown" />
        </button>
        <TrackPresence
          className={styles.albumTrackCount}
          present={album.tracks_present}
          total={album.track_count}
          locked={lockedIds.albums.has(album.id)}
        />
        <span className={styles.albumActions}>
          <AlbumPlayButton
            albumId={album.id}
            albumTitle={album.title}
            artistName={artistName}
            tracksPresent={album.tracks_present}
          />
          <AlbumUpgradeButton albumId={album.id} albumTitle={album.title} />
          {/* #2143: no "Lock and next" here. it opened the next album's page,
              and on the artist page you lock one row after another in place */}
          {album.tracks_present > 0 ? (
            <ReviewLockButton entity="album" id={album.id} name={album.title} artistId={artistId} />
          ) : null}
          <IconActionButton
            icon="automatic"
            title={t('library.page.albumBlock.automaticSearchHint', {
              defaultValue: 'Automatic Search — search missing/upgradable tracks on this album',
            })}
            requiresWish
            requiresDownload="search"
            onClick={() =>
              onAction(`Automatic Search: ${album.title}`, {
                albumId: album.id,
                qualityProfileId: album.quality_profile_id,
              })
            }
          />
          <IconActionButton
            icon="interactive"
            title={t('library.page.albumBlock.interactiveSearch', {
              defaultValue: 'Interactive Search',
            })}
            requiresWish
            requiresDownload="grab"
            onClick={() =>
              onAction(`Interactive Search: ${album.title}`, {
                albumId: album.id,
                qualityProfileId: album.quality_profile_id,
              })
            }
          />
          <AlbumOverflowMenu
            album={{
              id: album.id,
              title: album.title,
              year: album.year,
              album_type: album.album_type,
              release_date: album.release_date,
              explicit: album.explicit,
              label: album.label,
              style: album.style,
              mood: album.mood,
              user_overrides: album.user_overrides,
              quality_profile_id: album.quality_profile_id,
              quality_profile_source: album.quality_profile_source,
              quality_profile_explicit: album.quality_profile_explicit,
              artist_name: artistName,
              image_url: album.image_url,
              owns_files: album.tracks_present > 0,
            }}
            onOpenPage={openAlbumDetail}
          />
        </span>
      </div>
      {/* Always ask; the server decides. Tying this to `unowned` meant a
          release the user owns nothing of but that is flagged origin='library'
          — every release a track bookmark created — never fetched its
          tracklist, so it stayed a one-track album. The endpoint's own guard
          is a single row read and only calls a provider when the tracklist is
          genuinely incomplete. */}
      {open ? (
        <AlbumTrackTable
          albumId={album.id}
          resolve
          onAction={onAction}
          queueStatusTracks={queueStatusTracks}
          currentArtistId={artistId}
          onOpenArtist={openTrackArtist}
          renameTrackIds={rename.tracks}
        />
      ) : null}
    </div>
  );
}

/** B5 defaults, mirroring core/library2/ui_preferences.py's
 *  DEFAULT_PREFERENCES — used only until the real preferences query lands
 *  (it's cached/fast, so this is a brief flash at most). */
const DEFAULT_TRACK_TABLE_COLUMNS: LibraryV2TrackTableColumns = {
  title: true,
  disc: false,
  artists: false,
  duration: true,
  bpm: false,
  match: false,
  media_server: false,
  quality: true,
  profile: false,
  features: false,
  metadata: true,
  acoustid: true,
  file_size: true,
  file_path: false,
  play: false,
};

const TRACK_TABLE_COLUMN_LABELS: Record<keyof LibraryV2TrackTableColumns, string> = {
  title: i18nT('library.page.trackTableColumnLabels.title', { defaultValue: 'Title' }),
  disc: i18nT('library.page.trackTableColumnLabels.disc', { defaultValue: 'Disc #' }),
  artists: i18nT('library.page.trackTableColumnLabels.artists', { defaultValue: 'Artists' }),
  duration: i18nT('library.page.trackTableColumnLabels.duration', { defaultValue: 'Duration' }),
  bpm: i18nT('library.page.trackTableColumnLabels.bpm', { defaultValue: 'BPM' }),
  match: i18nT('library.page.trackTableColumnLabels.match', { defaultValue: 'Match' }),
  media_server: i18nT('library.page.trackTableColumnLabels.mediaServer', {
    defaultValue: 'Media server',
  }),
  quality: i18nT('library.page.trackTableColumnLabels.quality', { defaultValue: 'Quality' }),
  profile: i18nT('library.page.trackTableColumnLabels.profile', { defaultValue: 'Profile' }),
  features: i18nT('library.page.trackTableColumnLabels.features', { defaultValue: 'Features' }),
  metadata: i18nT('library.page.trackTableColumnLabels.metadata', { defaultValue: 'Metadata' }),
  acoustid: i18nT('library.page.trackTableColumnLabels.acoustid', { defaultValue: 'Check' }),
  file_size: i18nT('library.page.trackTableColumnLabels.fileSize', { defaultValue: 'File size' }),
  file_path: i18nT('library.page.trackTableColumnLabels.filePath', { defaultValue: 'File path' }),
  play: i18nT('library.page.trackTableColumnLabels.play', { defaultValue: 'Play button' }),
};

const TRACK_TABLE_LOCKED_COLUMNS: ReadonlySet<keyof LibraryV2TrackTableColumns> = new Set([
  'title',
]);

type TrackSortKey = 'number' | 'title' | 'duration' | 'bpm' | 'file_size';
type TrackSort = { key: TrackSortKey; dir: 'asc' | 'desc' };

/** Clientside-only (B6) — every field is already in the fetched payload, so
 *  there's no reason to round-trip a sort choice through the server. */
function sortTracks(tracks: LibraryV2Track[], sort: TrackSort | null): LibraryV2Track[] {
  if (!sort) return tracks;
  const dir = sort.dir === 'asc' ? 1 : -1;
  const value = (t: LibraryV2Track): number | string => {
    switch (sort.key) {
      case 'number':
        return t.track_number ?? Number.MAX_SAFE_INTEGER;
      case 'title':
        return (t.title ?? '').toLowerCase();
      case 'duration':
        return t.duration ?? -1;
      case 'bpm':
        return t.bpm ?? -1;
      case 'file_size':
        return t.file?.size ?? -1;
    }
  };
  return [...tracks].sort((a, b) => {
    const av = value(a);
    const bv = value(b);
    if (av < bv) return -1 * dir;
    if (av > bv) return 1 * dir;
    return 0;
  });
}

const MIN_COLUMN_WIDTH = 1;
const LEGACY_PIXEL_WIDTH_THRESHOLD = 100;
const CHECKBOX_COLUMN_WIDTH = 24;
const MONITOR_COLUMN_WIDTH = 28;
const TRACK_NUMBER_COLUMN_WIDTH = 32;
/** Search, interactive search and the more menu, add-to-playlist unless View
 *  Settings hides it, and the edit pencil unless the title opens the editor:
 *  26px a button. One too many and the cell cuts the first one off, and moves
 *  under the pointer, which closes the menu that was just opened. */
const trackActionColumnWidth = (editViaTitle: boolean, addToPlaylist: boolean) =>
  80 + (addToPlaylist ? 26 : 0) + (editViaTitle ? 0 : 26);
const UTILITY_COLUMN_WIDTH_BASE =
  CHECKBOX_COLUMN_WIDTH + MONITOR_COLUMN_WIDTH + TRACK_NUMBER_COLUMN_WIDTH;

const DEFAULT_TRACK_TABLE_COLUMN_WIDTHS: Record<string, number> = {
  number: 2.532,
  title: 13.62,
  disc: 5.93,
  artists: 6.488,
  duration: 5.154,
  bpm: 3.357,
  match: 28.79,
  media_server: 6.495,
  // Format, resolution and bitrate share one compact, single-line badge.
  quality: 12.283,
  profile: 50.496,
  features: 7.089,
  metadata: 7.149,
  acoustid: 7.624,
  file_size: 56.792,
};

const DEFAULT_COLUMN_WEIGHTS: Record<string, number> = {
  ...DEFAULT_TRACK_TABLE_COLUMN_WIDTHS,
  // These opt-in columns had no saved width in the reference layout.
  play: 5,
  file_path: 20,
};

/** A saved width is the user's preferred share of the table, not permission
 * to crush a compact value below the space it needs. Text-heavy columns stay
 * deliberately flexible because titles, artist names and paths can be
 * arbitrarily long; fixed-format values and controls get a readable floor.
 * The floor only affects the current render and is never persisted. */
const RESPONSIVE_COLUMN_MIN_WIDTHS: Record<string, number> = {
  number: 42,
  title: 120,
  play: 48,
  disc: 62,
  artists: 96,
  // "DURATION" with its sort arrow
  duration: 100,
  bpm: 58,
  // The complete configured provider set still fits in at most two compact
  // rows. Unlike the other text columns Match must never be squeezed below
  // this floor by either a drag or a narrow viewport.
  match: 264,
  media_server: 108,
  // Keep the combined Quality badge readable before it needs clipping.
  quality: 164,
  profile: 112,
  features: 100,
  metadata: 104,
  acoustid: 112,
  file_size: 86,
  file_path: 128,
};

const DEFAULT_RESPONSIVE_COLUMN_MIN_WIDTH = 72;
const TRACK_CELL_HORIZONTAL_PADDING = 24;
const APPROXIMATE_MATCH_CHIP_STEP = 34;

/** iss28-02: clamp a relative weight, not a CSS-pixel width. The old
 * preference values remain usable because normalization treats any positive
 * number as a weight. */
export function clampColumnWidth(width: number): number {
  if (!Number.isFinite(width)) return MIN_COLUMN_WIDTH;
  return Math.max(MIN_COLUMN_WIDTH, Math.round(width * 1000) / 1000);
}

export function normalizeColumnWidths(
  keys: string[],
  stored: Record<string, number | null> = {},
): Record<string, number> {
  const uniqueKeys = Array.from(new Set(keys));
  if (uniqueKeys.length === 0) return {};
  if (uniqueKeys.length === 1) return { [uniqueKeys[0]]: 100 };
  const legacyPixels = uniqueKeys.some(
    (key) =>
      typeof stored[key] === 'number' &&
      Number.isFinite(stored[key]) &&
      (stored[key] as number) > LEGACY_PIXEL_WIDTH_THRESHOLD,
  );
  const storedValuesAreComplete =
    uniqueKeys.every(
      (key) =>
        typeof stored[key] === 'number' &&
        Number.isFinite(stored[key]) &&
        (stored[key] as number) > 0,
    ) && !legacyPixels;
  const defaultNumberWidth =
    uniqueKeys.includes('number') && !storedValuesAreComplete
      ? Math.min(DEFAULT_COLUMN_WEIGHTS.number, 100 - MIN_COLUMN_WIDTH * (uniqueKeys.length - 1))
      : null;
  const raw = Object.fromEntries(
    uniqueKeys.map((key) => {
      const saved = stored[key];
      return [
        key,
        typeof saved === 'number' && Number.isFinite(saved) && saved > 0
          ? saved
          : (DEFAULT_COLUMN_WEIGHTS[key] ?? 10) * (legacyPixels ? 10 : 1),
      ];
    }),
  );
  const result: Record<string, number> = {};
  let remainingKeys = uniqueKeys.filter((key) => key !== 'number' || defaultNumberWidth == null);
  let remainingWeight = 100 - (defaultNumberWidth ?? 0);
  if (defaultNumberWidth != null) result.number = defaultNumberWidth;

  // Lower-bounded proportional allocation ("water filling"). There is no
  // artificial maximum: a user may give any column all space that remains
  // after its neighbours reach their minimum.
  while (remainingKeys.length > 0) {
    if (remainingKeys.length === 1) {
      result[remainingKeys[0]] = remainingWeight;
      break;
    }
    const rawTotal = remainingKeys.reduce((sum, key) => sum + raw[key], 0);
    let constrained: { key: string; weight: number } | null = null;
    for (const key of remainingKeys) {
      const candidate = (raw[key] / rawTotal) * remainingWeight;
      if (candidate < MIN_COLUMN_WIDTH) {
        constrained = { key, weight: MIN_COLUMN_WIDTH };
        break;
      }
    }
    if (!constrained) {
      for (const key of remainingKeys) {
        result[key] = (raw[key] / rawTotal) * remainingWeight;
      }
      break;
    }
    result[constrained.key] = constrained.weight;
    remainingWeight -= constrained.weight;
    remainingKeys = remainingKeys.filter((key) => key !== constrained.key);
  }

  const rounded = Object.fromEntries(
    uniqueKeys.map((key) => [key, Math.round(result[key] * 1000) / 1000]),
  );
  const roundedTotal = Object.values(rounded).reduce((sum, weight) => sum + weight, 0);
  const correction = Math.round((100 - roundedTotal) * 1000) / 1000;
  const correctionKey =
    uniqueKeys.find((key) =>
      correction >= 0 ? true : rounded[key] + correction >= MIN_COLUMN_WIDTH,
    ) ?? uniqueKeys[uniqueKeys.length - 1];
  rounded[correctionKey] = Math.round((rounded[correctionKey] + correction) * 1000) / 1000;
  return rounded;
}

export function resizeColumnWidths(
  widths: Record<string, number>,
  keys: string[],
  key: string,
  delta: number,
  minimumWidths: Record<string, number> = {},
): Record<string, number> {
  const index = keys.indexOf(key);
  if (index < 0 || index >= keys.length - 1 || !Number.isFinite(delta)) return widths;
  const neighbour = keys[index + 1];
  const pairTotal = widths[key] + widths[neighbour];
  const requestedCurrentMinimum = Math.max(MIN_COLUMN_WIDTH, minimumWidths[key] ?? 0);
  const requestedNeighbourMinimum = Math.max(MIN_COLUMN_WIDTH, minimumWidths[neighbour] ?? 0);
  if (requestedCurrentMinimum + requestedNeighbourMinimum > pairTotal + 0.001) return widths;
  const nextCurrent = Math.max(
    requestedCurrentMinimum,
    Math.min(pairTotal - requestedNeighbourMinimum, widths[key] + delta),
  );
  return {
    ...widths,
    [key]: Math.round(nextCurrent * 1000) / 1000,
    [neighbour]: Math.round((pairTotal - nextCurrent) * 1000) / 1000,
  };
}

/** Resolve the preferred percentages against the current data area.
 *
 * With enough room the result is the exact saved proportion. As the table
 * narrows, columns that would hide a fixed-format value stop shrinking at
 * their semantic pixel minimum. The remaining room is redistributed across
 * columns that still have slack, preserving their relative preference. If a
 * viewport is narrower than all minima combined, the table keeps those real
 * minima and becomes horizontally scrollable instead of crushing every cell. */
export function resolveResponsiveColumnWidths(
  keys: string[],
  weights: Record<string, number>,
  availableWidth: number,
  minimumWidths: Record<string, number> = RESPONSIVE_COLUMN_MIN_WIDTHS,
): Record<string, number> {
  const uniqueKeys = Array.from(new Set(keys));
  if (uniqueKeys.length === 0) return {};
  if (!Number.isFinite(availableWidth) || availableWidth <= 0) {
    return Object.fromEntries(uniqueKeys.map((key) => [key, 0]));
  }
  if (uniqueKeys.length === 1) {
    const key = uniqueKeys[0];
    return {
      [key]: Math.max(availableWidth, minimumWidths[key] ?? DEFAULT_RESPONSIVE_COLUMN_MIN_WIDTH),
    };
  }

  const rawWeights = Object.fromEntries(
    uniqueKeys.map((key) => {
      const weight = weights[key];
      return [
        key,
        typeof weight === 'number' && Number.isFinite(weight) && weight > 0 ? weight : 1,
      ];
    }),
  );
  const rawMinimums = Object.fromEntries(
    uniqueKeys.map((key) => [key, minimumWidths[key] ?? DEFAULT_RESPONSIVE_COLUMN_MIN_WIDTH]),
  );
  const minimumTotal = Object.values(rawMinimums).reduce((sum, width) => sum + width, 0);
  const layoutWidth = Math.max(availableWidth, minimumTotal);

  const result: Record<string, number> = {};
  let remainingKeys = [...uniqueKeys];
  let remainingWidth = layoutWidth;

  // Pixel-space water filling: pin every column whose proportional target is
  // below its readable floor, then repeat with the columns that still flex.
  while (remainingKeys.length > 0) {
    if (remainingKeys.length === 1) {
      result[remainingKeys[0]] = remainingWidth;
      break;
    }
    const weightTotal = remainingKeys.reduce((sum, key) => sum + rawWeights[key], 0);
    const constrainedKey = remainingKeys.find(
      (key) => (rawWeights[key] / weightTotal) * remainingWidth < rawMinimums[key],
    );
    if (constrainedKey == null) {
      for (const key of remainingKeys) {
        result[key] = (rawWeights[key] / weightTotal) * remainingWidth;
      }
      break;
    }
    result[constrainedKey] = rawMinimums[constrainedKey];
    remainingWidth -= rawMinimums[constrainedKey];
    remainingKeys = remainingKeys.filter((key) => key !== constrainedKey);
  }

  const rounded = Object.fromEntries(
    uniqueKeys.map((key) => [key, Math.round(result[key] * 1000) / 1000]),
  );
  const roundedTotal = Object.values(rounded).reduce((sum, width) => sum + width, 0);
  const correction = Math.round((layoutWidth - roundedTotal) * 1000) / 1000;
  const correctionKey =
    uniqueKeys.find((key) => rounded[key] + correction >= rawMinimums[key] - 0.001) ??
    uniqueKeys[uniqueKeys.length - 1];
  rounded[correctionKey] = Math.round((rounded[correctionKey] + correction) * 1000) / 1000;
  return rounded;
}

function pixelWidthsToWeights(
  keys: string[],
  widths: Record<string, number>,
): Record<string, number> {
  const total = keys.reduce((sum, key) => sum + Math.max(0, widths[key] ?? 0), 0);
  if (!Number.isFinite(total) || total <= 0) return normalizeColumnWidths(keys);
  const result = Object.fromEntries(
    keys.map((key) => [
      key,
      Math.round((Math.max(0, widths[key] ?? 0) / total) * 100 * 1000) / 1000,
    ]),
  );
  const roundedTotal = Object.values(result).reduce((sum, width) => sum + width, 0);
  const correction = Math.round((100 - roundedTotal) * 1000) / 1000;
  const correctionKey = keys.find((key) => result[key] + correction > 0) ?? keys.at(-1);
  if (correctionKey) {
    result[correctionKey] = Math.round((result[correctionKey] + correction) * 1000) / 1000;
  }
  return result;
}

/** Resize the boundary between two columns from the pixels actually on
 * screen, then convert that exact layout back to persisted relative weights.
 * Resolving from the old weights after each pointer move made every pinned
 * column participate in the redistribution, so distant columns visibly
 * jumped even though their divider had never been touched. */
export function resizeResponsiveColumnWidths(
  widths: Record<string, number>,
  keys: string[],
  key: string,
  deltaPixels: number,
  availableWidth: number,
  minimumWidths: Record<string, number> = RESPONSIVE_COLUMN_MIN_WIDTHS,
): Record<string, number> {
  if (!Number.isFinite(deltaPixels) || !Number.isFinite(availableWidth) || availableWidth <= 0) {
    return widths;
  }
  const renderedWidths = resolveResponsiveColumnWidths(keys, widths, availableWidth, minimumWidths);
  const resizedPixels = resizeColumnWidths(renderedWidths, keys, key, deltaPixels, minimumWidths);
  return pixelWidthsToWeights(keys, resizedPixels);
}

function dataColumnWidth(
  key: string,
  weight: number,
  responsiveWidths: Record<string, number> | null,
): string {
  const responsiveWidth = responsiveWidths?.[key];
  return responsiveWidth == null ? `${weight}%` : `${responsiveWidth}px`;
}

function measureTrackTableWidth(element: HTMLDivElement | null): number | null {
  if (!element) return null;
  const rectWidth = element.getBoundingClientRect().width;
  const borderBoxWidth = element.clientWidth || rectWidth;
  if (!Number.isFinite(borderBoxWidth) || borderBoxWidth <= 0) return null;
  const style = window.getComputedStyle(element);
  const paddingLeft = Number.parseFloat(style.paddingLeft) || 0;
  const paddingRight = Number.parseFloat(style.paddingRight) || 0;
  const contentWidth = borderBoxWidth - paddingLeft - paddingRight;
  return contentWidth > 0 ? contentWidth : null;
}

/** Preference lists are leaf values in the JSON merge. When a new column is
 * introduced, an older stored list therefore does not contain it. Append all
 * missing defaults exactly once so new columns remain discoverable. */
export function mergeColumnOrder<K extends string>(stored: K[] | undefined, defaults: K[]): K[] {
  const allowed = new Set(defaults);
  return Array.from(new Set([...(stored ?? []).filter((key) => allowed.has(key)), ...defaults]));
}

/** Title used to be a fixed cell outside `column_order`. Insert it at its old
 * visual position for existing preferences, then persist its chosen position
 * naturally as soon as the user reorders anything. */
export function mergeTrackColumnOrder(
  stored: (keyof LibraryV2TrackTableColumns)[] | undefined,
  defaults: (keyof LibraryV2TrackTableColumns)[],
): (keyof LibraryV2TrackTableColumns)[] {
  const merged = mergeColumnOrder(stored, defaults);
  if (stored?.includes('title')) return merged;
  return ['title', ...merged.filter((key) => key !== 'title')];
}

function ResizableHeaderCell({
  columnKey,
  resizeLabel = columnKey,
  resizeKey = columnKey,
  handleSide = 'right',
  onResizeStart,
  onResize,
  onResizeReset,
  onKeyboardResize,
  resizable = true,
  className,
  children,
}: {
  columnKey: string;
  resizeLabel?: string;
  resizeKey?: string;
  handleSide?: 'left' | 'right';
  onResizeStart: (key: string) => void;
  onResize: (key: string, deltaPixels: number, phase: 'preview' | 'commit' | 'cancel') => void;
  onResizeReset: () => void;
  onKeyboardResize: (key: string, deltaPercent: number) => void;
  resizable?: boolean;
  className?: string;
  children: ReactNode;
}) {
  const { t } = useTranslation();
  const drag = useRef<{
    pointerId: number;
    startX: number;
  } | null>(null);

  function finishResize(event: ReactPointerEvent<HTMLSpanElement>, phase: 'commit' | 'cancel') {
    const active = drag.current;
    if (!active || active.pointerId !== event.pointerId) return;
    drag.current = null;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    onResize(resizeKey, event.clientX - active.startX, phase);
  }

  return (
    <th className={className}>
      <span className={styles.resizableHeaderContent}>{children}</span>
      {resizable ? (
        <span
          role="separator"
          aria-label={t('library.page.resizableHeaderCell.resizeAria', {
            defaultValue: 'Resize {{label}} column',
            label: resizeLabel,
          })}
          aria-orientation="vertical"
          className={`${styles.columnResizeHandle} ${
            handleSide === 'left' ? styles.columnResizeHandleLeft : ''
          }`}
          onDoubleClick={(event) => {
            event.preventDefault();
            event.stopPropagation();
            drag.current = null;
            onResizeReset();
          }}
          onPointerDown={(event) => {
            if (event.button !== 0) return;
            event.preventDefault();
            event.stopPropagation();
            drag.current = {
              pointerId: event.pointerId,
              startX: event.clientX,
            };
            onResizeStart(resizeKey);
            event.currentTarget.setPointerCapture?.(event.pointerId);
          }}
          onPointerMove={(event) => {
            const active = drag.current;
            if (!active || active.pointerId !== event.pointerId) return;
            onResize(resizeKey, event.clientX - active.startX, 'preview');
          }}
          onPointerUp={(event) => finishResize(event, 'commit')}
          onPointerCancel={(event) => finishResize(event, 'cancel')}
          onKeyDown={(event) => {
            if (event.key !== 'ArrowLeft' && event.key !== 'ArrowRight') return;
            event.preventDefault();
            onKeyboardResize(resizeKey, event.key === 'ArrowRight' ? 1 : -1);
          }}
          title={t('library.page.resizableHeaderCell.resizeHint', {
            defaultValue: 'Drag to resize adjacent columns · double-click to reset layout',
          })}
        />
      ) : null}
    </th>
  );
}

function SortableHeader({
  label,
  sortKey,
  sort,
  onSort,
  onResizeStart,
  onResize,
  onResizeReset,
  onKeyboardResize,
  resizable,
  resizeKey,
  handleSide,
  className,
}: {
  label: string;
  sortKey: TrackSortKey;
  sort: TrackSort | null;
  onSort: (key: TrackSortKey) => void;
  onResizeStart: (key: string) => void;
  onResize: (key: string, deltaPixels: number, phase: 'preview' | 'commit' | 'cancel') => void;
  onResizeReset: () => void;
  onKeyboardResize: (key: string, deltaPercent: number) => void;
  resizable?: boolean;
  resizeKey?: string;
  handleSide?: 'left' | 'right';
  className?: string;
}) {
  const active = sort?.key === sortKey;
  return (
    <ResizableHeaderCell
      columnKey={sortKey}
      onResizeStart={onResizeStart}
      onResize={onResize}
      onResizeReset={onResizeReset}
      onKeyboardResize={onKeyboardResize}
      resizable={resizable}
      resizeKey={resizeKey}
      handleSide={handleSide}
      className={className}
    >
      <button type="button" className={styles.sortableHeader} onClick={() => onSort(sortKey)}>
        {label}
        {active ? (
          <span aria-hidden="true" className={styles.sortIndicator}>
            {sort?.dir === 'asc' ? '▲' : '▼'}
          </span>
        ) : null}
      </button>
    </ResizableHeaderCell>
  );
}

/** B5: gear popover to pick which optional columns show and whether to show
 *  every match-provider chip (vs. A8's default of only configured
 *  providers). Persisted server-side so picks survive a reload. */
function useUiPreferencesMutation() {
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  // dd28-45: column resizing fires one mutation per drag settle, and the
  // responses are not ordered. Writing whatever arrives last into the cache
  // meant a slower older response could overwrite a newer one — the column
  // width visibly "sprang back". Stamp each request and ignore any answer that
  // is not the newest one this component instance issued.
  const sequenceRef = useRef(0);
  const key = [...LIBRARY_V2_QUERY_KEY, 'ui-preferences'];
  // a profile's own artist page is its to change; the shared layout is the admin's
  const refused = (patch: object) =>
    !canWrite && Object.keys(patch).some((section) => !PROFILE_SECTIONS.has(section));
  return useMutation({
    // the pick shows at once (a dragged column lands where it was dropped);
    // the server's answer, or the refetch after an error, settles it
    onMutate: async (patch) => {
      if (refused(patch)) return;
      await queryClient.cancelQueries({ queryKey: key });
      queryClient.setQueryData<LibraryV2UiPreferences>(key, (prefs) =>
        prefs ? mergePreferences(prefs, patch) : prefs,
      );
    },
    mutationFn: async (patch: Parameters<typeof updateLibraryV2UiPreferences>[0]) => {
      if (refused(patch)) {
        throw new Error(
          i18nT('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      }
      const sequence = ++sequenceRef.current;
      const preferences = await updateLibraryV2UiPreferences(patch);
      return { sequence, preferences };
    },
    onSuccess: ({ sequence, preferences }) => {
      if (sequence !== sequenceRef.current) return;
      queryClient.setQueryData(key, preferences);
    },
    /**
     * iss29-C09: no consumer of this mutation renders `error`, so a rejected
     * write vanished completely — the toggle stayed where the user put it,
     * nothing was persisted, and the next page load quietly reverted it. M-12
     * is documented as implemented, which is what made the silence
     * indistinguishable from success.
     *
     * These are preferences, not library state, so a toast is the right
     * weight: it says the choice did not stick without interrupting the work.
     * Refetching restores what the server actually holds, so the UI stops
     * showing a value that only exists on this client.
     */
    onError: (error) => {
      const message = mutationErrorMessage(
        error,
        i18nT('library.page.uiPreferences.saveFailed', {
          defaultValue: 'Could not save your view preferences',
        }),
      );
      if (typeof window !== 'undefined' && typeof window.showToast === 'function') {
        window.showToast(message, 'error');
      } else {
        console.error('[library-v2] ui preferences update failed:', message);
      }
      void queryClient.invalidateQueries({ queryKey: key });
    },
  });
}

/** The server's merge (ui_preferences._merge_section): objects merge key by
 *  key, anything else replaces. */
function mergePreferences<T>(base: T, patch: unknown): T {
  const isObject = (v: unknown): v is Record<string, unknown> =>
    typeof v === 'object' && v !== null && !Array.isArray(v);
  if (!isObject(base) || !isObject(patch)) return patch as T;
  const merged: Record<string, unknown> = { ...base };
  for (const [k, v] of Object.entries(patch))
    if (v !== undefined) merged[k] = mergePreferences(merged[k], v);
  return merged as T;
}

/** Shared gear-popover column-visibility menu (B5 pattern) — one generic body
 *  reused by both the track table and the artist-overview table (round 5,
 *  D6) instead of two near-identical popovers. `extra` renders additional
 *  non-column toggles (e.g. the track table's "show all match providers"). */
function ColumnsOptionsMenu<K extends string>({
  title,
  columnLabels,
  columns,
  onToggle,
  columnOrder,
  onReorder,
  lockedColumns,
  preview,
  beside,
  panes,
  columnsFooter,
  workspace = false,
  description,
  onClose,
}: {
  title: string;
  description?: ReactNode;
  columnLabels: Record<K, string>;
  columns: Record<K, boolean>;
  onToggle: (key: K) => void;
  columnOrder?: K[];
  onReorder?: (newOrder: K[]) => void;
  lockedColumns?: ReadonlySet<K>;
  /** Above the columns: the table as these settings make it. */
  preview?: ReactNode;
  /** Beside the column list: the table's other settings. */
  beside?: ReactNode;
  /** A second pane behind a pill, for settings that are not the table's. */
  panes?: {
    first: { label: string; note?: string };
    second: { label: string; note?: string };
    content: ReactNode;
  };
  /** Under the column list, e.g. resetting the column widths. */
  columnsFooter?: ReactNode;
  /** The size of the other library workspaces (Preview Retag, Rename,
   *  History), sections side by side, so nothing needs scrolling. */
  workspace?: boolean;
  /** Opened from elsewhere (Tools → View Settings): no gear, open until closed. */
  onClose?: () => void;
}) {
  const { t } = useTranslation();
  const [gearOpen, setOpen] = useState(false);
  const [pane, setPane] = useState<'first' | 'second'>('first');
  const open = Boolean(onClose) || gearOpen;
  const [dragKey, setDragKey] = useState<K | null>(null);
  // while a row is dragged the others make room under the pointer; the order
  // is saved once, on the drop (Escape or a drop outside the list puts it back)
  const [dragOrder, setDragOrder] = useState<K[] | null>(null);

  const columnKeys = dragOrder ?? columnOrder ?? (Object.keys(columnLabels) as K[]);
  const reorderable = Boolean(onReorder && columnOrder);

  const moved = (order: K[], key: K, toIndex: number) => {
    const next = order.filter((k) => k !== key);
    next.splice(toIndex, 0, key);
    return next;
  };
  const endDrag = (dropped: boolean) => {
    if (dropped && dragOrder && dragOrder.join() !== columnOrder?.join()) onReorder?.(dragOrder);
    setDragKey(null);
    setDragOrder(null);
  };

  return (
    <span className={styles.overflowWrap} onClick={(e) => e.stopPropagation()}>
      {onClose ? null : (
        <IconActionButton
          icon="settings"
          title={title}
          requiresWrite
          onClick={() => setOpen((v) => !v)}
        />
      )}
      {open ? (
        <ModalShell
          title={title}
          description={description}
          settings={!workspace}
          wide={workspace}
          className={workspace ? styles.toolWorkspace : undefined}
          onClose={onClose ?? (() => setOpen(false))}
        >
          <div className={ls.sheetShell}>
            {panes ? (
              <div className={ls.band}>
                <SettingsPills
                  label={t('library.page.columnsOptionsMenu.whatToChange', {
                    defaultValue: 'What to change',
                  })}
                  pills={[
                    { key: 'first', ...panes.first },
                    { key: 'second', ...panes.second },
                  ]}
                  value={pane}
                  onChange={setPane}
                />
                <span className={ls.bandNote}>
                  {t('library.page.columnsOptionsMenu.eachPickSaves', {
                    defaultValue: 'Each pick saves at once.',
                  })}
                </span>
              </div>
            ) : null}
            {panes && pane === 'second' ? (
              <div className={ls.pane} key="second">
                {panes.content}
              </div>
            ) : (
              <div className={ls.pane} key="first">
                {preview}
                <div className={beside ? ls.cols2 : undefined}>
                  <SettingsGroup
                    title={t('library.page.columnsOptionsMenu.visibleColumns', {
                      defaultValue: 'Visible columns',
                    })}
                    hint={
                      reorderable
                        ? t('library.page.columnsOptionsMenu.reorderHint', {
                            defaultValue: 'Drag a row to change the column order, left to right.',
                          })
                        : undefined
                    }
                  >
                    <div
                      className={ls.rows}
                      onDragOver={dragKey ? (e) => e.preventDefault() : undefined}
                      onDrop={dragKey ? (e) => e.preventDefault() : undefined}
                    >
                      {columnKeys.map((key, index) => {
                        const locked = lockedColumns?.has(key) ?? false;
                        const shown = locked || columns[key];
                        return (
                          <div
                            key={key}
                            className={`${ls.row} ${reorderable ? ls.rowDraggable : ''} ${dragKey === key ? ls.rowDragging : ''} ${shown ? '' : ls.rowOff}`}
                            draggable={reorderable}
                            onDragStart={
                              reorderable
                                ? (e) => {
                                    e.dataTransfer.effectAllowed = 'move';
                                    // Firefox starts no drag without data
                                    e.dataTransfer.setData('text/plain', key);
                                    setDragKey(key);
                                    setDragOrder(columnOrder!);
                                  }
                                : undefined
                            }
                            onDragOver={
                              dragKey && dragOrder && dragOrder[index] !== dragKey
                                ? () => setDragOrder(moved(dragOrder, dragKey, index))
                                : undefined
                            }
                            onDragEnd={
                              reorderable
                                ? (e) => endDrag(e.dataTransfer.dropEffect !== 'none')
                                : undefined
                            }
                          >
                            {reorderable ? (
                              <span
                                className={ls.grip}
                                title={t('library.page.columnsOptionsMenu.dragToReorder', {
                                  defaultValue: 'Drag to reorder',
                                })}
                                aria-label={t('library.page.columnsOptionsMenu.dragToReorderAria', {
                                  defaultValue: 'Drag to reorder {{column}}',
                                  column: columnLabels[key],
                                })}
                              >
                                ⠿
                              </span>
                            ) : null}
                            {reorderable ? (
                              <div className={ls.move}>
                                <button
                                  type="button"
                                  title={t('library.page.columnsOptionsMenu.moveUp', {
                                    defaultValue: 'Move up',
                                  })}
                                  aria-label={t('library.page.columnsOptionsMenu.moveUpAria', {
                                    defaultValue: 'Move {{column}} up',
                                    column: columnLabels[key],
                                  })}
                                  disabled={index === 0}
                                  onClick={() => onReorder!(moved(columnOrder!, key, index - 1))}
                                  className={ls.moveBtn}
                                >
                                  ▲
                                </button>
                                <button
                                  type="button"
                                  title={t('library.page.columnsOptionsMenu.moveDown', {
                                    defaultValue: 'Move down',
                                  })}
                                  aria-label={t('library.page.columnsOptionsMenu.moveDownAria', {
                                    defaultValue: 'Move {{column}} down',
                                    column: columnLabels[key],
                                  })}
                                  disabled={index === columnKeys.length - 1}
                                  onClick={() => onReorder!(moved(columnOrder!, key, index + 1))}
                                  className={ls.moveBtn}
                                >
                                  ▼
                                </button>
                              </div>
                            ) : null}
                            <label
                              className={ls.rowLabel}
                              title={
                                locked
                                  ? t('library.page.columnsOptionsMenu.alwaysVisibleTitle', {
                                      defaultValue: '{{column}} is always visible',
                                      column: columnLabels[key],
                                    })
                                  : undefined
                              }
                            >
                              <span className={ls.rowText}>{columnLabels[key]}</span>
                              {locked ? (
                                <span className={ls.rowNote}>
                                  {t('library.page.columnsOptionsMenu.alwaysVisible', {
                                    defaultValue: 'Always visible',
                                  })}
                                </span>
                              ) : null}
                              <input
                                type="checkbox"
                                className={ls.switch}
                                checked={shown}
                                disabled={locked}
                                onChange={() => onToggle(key)}
                              />
                            </label>
                          </div>
                        );
                      })}
                    </div>
                    {columnsFooter}
                  </SettingsGroup>
                  {beside}
                </div>
              </div>
            )}
          </div>
        </ModalShell>
      ) : null}
    </span>
  );
}

function TrackTableOptionsMenu({
  columns,
  columnOrder,
  showAllProviders,
  availableProviders,
  columnWidths,
  onResetColumnWidths,
  onClose,
}: {
  columns: LibraryV2TrackTableColumns;
  columnOrder: (keyof LibraryV2TrackTableColumns)[];
  showAllProviders: boolean;
  availableProviders?: Set<string> | null;
  columnWidths: Record<string, number | null>;
  onResetColumnWidths: () => void;
  onClose?: () => void;
}) {
  const { t } = useTranslation();
  const mutation = useUiPreferencesMutation();
  const prefsQuery = useQuery(libraryV2UiPreferencesQueryOptions());
  const visibleProviders = prefsQuery.data?.track_table.visible_match_providers ?? {};
  const qualityShowFormat = prefsQuery.data?.track_table.quality_show_format ?? true;
  const qualityShowResolution = prefsQuery.data?.track_table.quality_show_resolution ?? true;
  const qualityShowBitrate = prefsQuery.data?.track_table.quality_show_bitrate ?? true;
  const editViaTitle = prefsQuery.data?.track_table.edit_via_title ?? true;

  const shownProviders = PROVIDERS.filter(
    (provider) => !availableProviders || availableProviders.has(provider.key),
  );

  return (
    <ColumnsOptionsMenu
      title={t('library.page.viewSettings.title', { defaultValue: 'View Settings' })}
      description={t('library.page.trackTableOptionsMenu.description', {
        defaultValue:
          "Applies across the whole Library, on every artist and album. The table layout is shared by all profiles, the artist page settings are this profile's own.",
      })}
      onClose={onClose}
      columnLabels={TRACK_TABLE_COLUMN_LABELS}
      columns={columns}
      onToggle={(key) => {
        if (key === 'title') return;
        mutation.mutate({ track_table: { columns: { [key]: !columns[key] } } });
      }}
      columnOrder={columnOrder}
      onReorder={(newOrder) => mutation.mutate({ track_table: { column_order: newOrder } })}
      lockedColumns={TRACK_TABLE_LOCKED_COLUMNS}
      workspace
      panes={{
        first: {
          label: t('library.page.trackTableOptionsMenu.trackTable', {
            defaultValue: 'Track table',
          }),
          note: t('library.page.trackTableOptionsMenu.allProfiles', {
            defaultValue: 'all profiles',
          }),
        },
        second: {
          label: t('library.page.trackTableOptionsMenu.artistPage', {
            defaultValue: 'Artist page',
          }),
          note: t('library.page.trackTableOptionsMenu.thisProfile', {
            defaultValue: 'this profile',
          }),
        },
        // the artist page's own part, kept per profile
        content: <ArtistPageOptions prefs={prefsQuery.data} />,
      }}
      preview={
        <TrackTablePreview
          columns={columnOrder.filter((key) => key === 'title' || columns[key])}
          labels={TRACK_TABLE_COLUMN_LABELS}
          quality={[
            qualityShowFormat ? 'FLAC' : '',
            qualityShowResolution ? '16bit/44.1kHz' : '',
            qualityShowBitrate ? '1411 kbps' : '',
          ].filter(Boolean)}
          providers={shownProviders
            .filter((provider) => showAllProviders || (visibleProviders[provider.key] ?? true))
            .map((provider) => ({
              key: provider.key,
              abbr: provider.abbr ?? provider.label.slice(0, 3),
              color: provider.color,
            }))}
        />
      }
      columnsFooter={
        <button
          type="button"
          className={`${ls.capsule} ${ls.capsuleQuiet}`}
          disabled={!Object.values(columnWidths).some((width) => width != null)}
          onClick={onResetColumnWidths}
        >
          {t('library.page.trackTableOptionsMenu.resetColumnWidths', {
            defaultValue: 'Reset column widths',
          })}
        </button>
      }
      beside={
        <div className={ls.stack}>
          <SettingsGroup
            title={t('library.page.trackTableOptionsMenu.qualityColumn', {
              defaultValue: 'Quality column',
            })}
            hint={t('library.page.trackTableOptionsMenu.qualityColumnHint', {
              defaultValue: 'What the Quality badge of each file shows.',
            })}
          >
            <div className={ls.rows}>
              {(
                [
                  [
                    'quality_show_format',
                    qualityShowFormat,
                    t('library.page.trackTableOptionsMenu.format', { defaultValue: 'Format' }),
                    'FLAC, MP3, Opus',
                  ],
                  [
                    'quality_show_resolution',
                    qualityShowResolution,
                    t('library.page.trackTableOptionsMenu.resolution', {
                      defaultValue: 'Resolution',
                    }),
                    '16bit/44.1kHz',
                  ],
                  [
                    'quality_show_bitrate',
                    qualityShowBitrate,
                    t('library.page.trackTableOptionsMenu.bitrate', { defaultValue: 'Bitrate' }),
                    '1411 kbps',
                  ],
                ] as const
              ).map(([key, checked, label, example]) => (
                <SwitchRow
                  key={key}
                  label={label}
                  note={example}
                  checked={checked}
                  onChange={() => mutation.mutate({ track_table: { [key]: !checked } })}
                />
              ))}
            </div>
          </SettingsGroup>

          <SettingsGroup
            title={t('library.page.trackTableOptionsMenu.trackEditor', {
              defaultValue: 'Track editor',
            })}
            hint={t('library.page.trackTableOptionsMenu.trackEditorHint', {
              defaultValue: "How a track's metadata, tags, lyrics and quality profile open.",
            })}
          >
            <div
              className={ls.choices}
              role="radiogroup"
              aria-label={t('library.page.trackTableOptionsMenu.trackEditor', {
                defaultValue: 'Track editor',
              })}
            >
              {(
                [
                  [
                    true,
                    'title',
                    t('library.page.trackTableOptionsMenu.editViaTitle', {
                      defaultValue: 'Click the title (default)',
                    }),
                    t('library.page.trackTableOptionsMenu.editViaTitleHint', {
                      defaultValue:
                        'The underlined track title opens the editor. The Actions column stays narrow.',
                    }),
                  ],
                  [
                    false,
                    'pencil',
                    t('library.page.trackTableOptionsMenu.editViaPencil', {
                      defaultValue: 'Pencil button',
                    }),
                    t('library.page.trackTableOptionsMenu.editViaPencilHint', {
                      defaultValue:
                        'An edit button in the Actions column, next to search and add to playlist.',
                    }),
                  ],
                ] as const
              ).map(([viaTitle, picture, label, text]) => (
                <ChoiceCard
                  key={label}
                  name="track-edit-via"
                  picture={picture}
                  title={label}
                  text={text}
                  checked={editViaTitle === viaTitle}
                  onChange={() => mutation.mutate({ track_table: { edit_via_title: viaTitle } })}
                />
              ))}
            </div>
          </SettingsGroup>

          <SettingsGroup
            title={t('library.page.trackTableOptionsMenu.matchProviders', {
              defaultValue: 'Match providers',
            })}
            hint={t('library.page.trackTableOptionsMenu.matchProvidersHint', {
              defaultValue: 'Which provider chips the Match column shows.',
            })}
          >
            <div className={ls.rows}>
              <SwitchRow
                label={t('library.page.trackTableOptionsMenu.showEveryProvider', {
                  defaultValue: 'Show every provider',
                })}
                checked={showAllProviders}
                onChange={() =>
                  mutation.mutate({
                    track_table: { show_all_match_providers: !showAllProviders },
                  })
                }
              />
            </div>
            <div className={ls.chips}>
              {shownProviders.map((provider) => {
                const isVisible = visibleProviders[provider.key] ?? true;
                return (
                  <ChipCheck
                    key={provider.key}
                    label={provider.label}
                    dot={provider.color ?? ''}
                    checked={isVisible}
                    onChange={() =>
                      mutation.mutate({
                        track_table: {
                          visible_match_providers: {
                            ...visibleProviders,
                            [provider.key]: !isVisible,
                          },
                        },
                      })
                    }
                  />
                );
              })}
            </div>
          </SettingsGroup>
        </div>
      }
    />
  );
}

/** Round 5 (deep-dive D6): same gear pattern for the artist-overview table's
 *  optional Quality Profile/Genre/Added columns. */
const ARTIST_TABLE_COLUMN_LABELS: Record<keyof LibraryV2ArtistTableColumns, string> = {
  quality_profile: i18nT('library.page.artistTable.colQualityProfile', {
    defaultValue: 'Quality Profile',
  }),
  genres: i18nT('library.page.artistTable.colGenre', { defaultValue: 'Genre' }),
  added: i18nT('library.page.artistTable.colAdded', { defaultValue: 'Added' }),
  size: i18nT('library.page.artistTable.colSize', { defaultValue: 'Size' }),
};

function ArtistTableOptionsMenu({
  columns,
  columnOrder,
}: {
  columns: LibraryV2ArtistTableColumns;
  columnOrder: (keyof LibraryV2ArtistTableColumns)[];
}) {
  const { t } = useTranslation();
  const mutation = useUiPreferencesMutation();
  return (
    <ColumnsOptionsMenu
      title={t('library.page.artistTableOptionsMenu.title', {
        defaultValue: 'Table options — columns',
      })}
      columnLabels={ARTIST_TABLE_COLUMN_LABELS}
      columns={columns}
      onToggle={(key) => mutation.mutate({ artist_table: { columns: { [key]: !columns[key] } } })}
      columnOrder={columnOrder}
      onReorder={(newOrder) => mutation.mutate({ artist_table: { column_order: newOrder } })}
    />
  );
}

/** B6 bulk action bar for the track table's row-selection checkboxes.
 *  Deliberate reuse-first: Monitor/ReplayGain fan out the existing
 *  single-track mutations with Promise.all (no new backend), Write Tags
 *  calls the already-multi-track /tags/write job, and Delete reuses the
 *  same ADR-05 file_ids-scoped flow C2 built for the artist Files tab —
 *  just scoped to this album's selected tracks instead of the whole artist. */
export function TrackTableBulkBar({
  albumId,
  tracks,
  onClear,
}: {
  albumId: number;
  tracks: LibraryV2Track[];
  onClear: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const canWish = useLibraryV2CanWish();
  // #2210: tags and ReplayGain go into files: a shared-library member's
  // aren't theirs, so they never see those
  const canTag = useLibraryV2CanTag();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [retry, setRetry] = useState<{
    label: string;
    ids: number[];
    apply: (id: number) => Promise<unknown>;
  } | null>(null);
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const [showBulkEdit, setShowBulkEdit] = useState(false);
  // dev's bulk write tags showed the diff first
  const [showTagPreview, setShowTagPreview] = useState(false);

  const trackIds = tracks.filter((t) => t.id != null).map((t) => t.id as number);
  const fileIds = tracks.map((t) => t.file?.file_id).filter((id): id is number => id != null);
  const bulkProfilesQuery = useQuery(libraryV2QualityProfilesQueryOptions());

  // The busy/retry labels are action identities (the retry gate tests them),
  // so they stay English and only the text shown to the user is translated.
  const bulkActionTitles: Record<string, string> = {
    'Add to Wishlist': t('library.page.trackTableBulkBar.addToWishlist', {
      defaultValue: 'Add to Wishlist',
    }),
    'Remove from Wishlist': t('library.page.trackTableBulkBar.removeFromWishlist', {
      defaultValue: 'Remove from Wishlist',
    }),
    'Quality profile': t('library.page.trackTableBulkBar.qualityProfile', {
      defaultValue: 'Quality profile',
    }),
  };

  function bulkActionTitle(label: string): string {
    const title = bulkActionTitles[label];
    if (title) return title;
    if (label.startsWith('Retry ')) {
      return t('library.page.trackTableBulkBar.retryAction', {
        defaultValue: 'Retry {{action}}',
        action: bulkActionTitle(label.slice('Retry '.length)),
      });
    }
    return label;
  }

  function actionFailedMessage(label: string): string {
    return t('library.page.trackTableBulkBar.actionFailed', {
      defaultValue: '{{action}} failed',
      action: bulkActionTitle(label),
    });
  }

  type Settled = {
    succeeded: number[];
    failed: Array<{ id: number; error: string }>;
  };

  async function run(label: string, fn: () => Promise<void | Settled>) {
    // each button below is gated by what it needs; monitoring is a wish (E-13)
    if (!canWish) return;
    setBusy(label);
    setError(null);
    try {
      const result = await fn();
      if (!result || result.succeeded.length > 0) {
        await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      }
      if (result?.failed.length) {
        const failedIds = result.failed.map(({ id }) => id);
        setError(
          t('library.page.trackTableBulkBar.partialFailure', {
            defaultValue: '{{succeeded}} succeeded; {{failed}} failed (track IDs: {{ids}}).',
            succeeded: result.succeeded.length,
            failed: failedIds.length,
            ids: failedIds.join(', '),
          }),
        );
      } else {
        setRetry(null);
      }
    } catch (e) {
      setError(mutationErrorMessage(e, actionFailedMessage(label)));
    } finally {
      setBusy(null);
    }
  }

  /**
   * Fan a per-track mutation out over the selection and report what actually
   * happened (iss29-C07).
   *
   * `Promise.all` rejects on the FIRST failure, so one unwritable track made
   * the bar say "Monitor failed" even though the other 39 had been applied —
   * and the user's only cue to re-check was the row state itself. It also
   * abandoned the remaining calls mid-flight. `allSettled` runs them all and
   * the message distinguishes total from partial failure.
   */
  async function fanOut(
    label: string,
    ids: number[],
    apply: (id: number) => Promise<unknown>,
  ): Promise<Settled> {
    // four at a time: a hundred selected tracks were a hundred simultaneous
    // requests (ReplayGain runs ffmpeg inside each one) on one SQLite writer
    const outcomes: PromiseSettledResult<unknown>[] = [];
    for (let start = 0; start < ids.length; start += 4) {
      outcomes.push(...(await Promise.allSettled(ids.slice(start, start + 4).map(apply))));
    }
    const failed = outcomes.flatMap((outcome, index) =>
      outcome.status === 'rejected'
        ? [
            {
              id: ids[index]!,
              error: mutationErrorMessage(
                outcome.reason,
                t('library.page.trackTableBulkBar.unknownError', {
                  defaultValue: 'unknown error',
                }),
              ),
            },
          ]
        : [],
    );
    const succeeded = ids.filter((_, index) => outcomes[index]?.status === 'fulfilled');
    setRetry(failed.length ? { label, ids: failed.map(({ id }) => id), apply } : null);
    return { succeeded, failed };
  }

  return (
    <div className={styles.bulkBar}>
      <span className={styles.bulkBarCount}>
        {t('library.page.trackTableBulkBar.selectedCount', {
          count: tracks.length,
          defaultValue_one: '{{count}} selected',
          defaultValue_other: '{{count}} selected',
        })}
      </span>
      <button
        type="button"
        className={styles.bulkBarButton}
        data-requires-write=""
        disabled={busy !== null || !canWish}
        onClick={() =>
          void run('Add to Wishlist', () =>
            fanOut('Add to Wishlist', trackIds, (id) => setLibraryV2Monitored('tracks', id, true)),
          )
        }
      >
        {busy === 'Add to Wishlist'
          ? t('library.page.trackTableBulkBar.adding', { defaultValue: 'Adding…' })
          : t('library.page.trackTableBulkBar.addToWishlist', {
              defaultValue: 'Add to Wishlist',
            })}
      </button>
      <button
        type="button"
        className={styles.bulkBarButton}
        data-requires-write=""
        disabled={busy !== null || !canWish}
        onClick={() =>
          void run('Remove from Wishlist', () =>
            fanOut('Remove from Wishlist', trackIds, (id) =>
              setLibraryV2Monitored('tracks', id, false),
            ),
          )
        }
      >
        {busy === 'Remove from Wishlist'
          ? t('library.page.trackTableBulkBar.removing', { defaultValue: 'Removing…' })
          : t('library.page.trackTableBulkBar.removeFromWishlist', {
              defaultValue: 'Remove from Wishlist',
            })}
      </button>
      {canTag ? (
        <button
          type="button"
          className={styles.bulkBarButton}
          disabled={busy !== null || trackIds.length === 0}
          onClick={() => setShowTagPreview(true)}
        >
          {t('library.page.trackTableBulkBar.writeTags', { defaultValue: 'Write Tags' })}
        </button>
      ) : null}
      {showTagPreview ? (
        <RetagModal
          entity="albums"
          id={albumId}
          title={t('library.page.trackTableBulkBar.selectedTracksTitle', {
            count: trackIds.length,
            defaultValue_one: '{{count}} selected track',
            defaultValue_other: '{{count}} selected tracks',
          })}
          trackIds={trackIds}
          onClose={() => setShowTagPreview(false)}
        />
      ) : null}
      {canTag ? (
        <button
          type="button"
          className={styles.bulkBarButton}
          disabled={busy !== null || trackIds.length === 0}
          onClick={() =>
            void run('ReplayGain', () =>
              fanOut('ReplayGain', trackIds, (id) => analyzeLibraryV2TrackReplayGain(id)),
            )
          }
        >
          {busy === 'ReplayGain'
            ? t('library.page.trackTableBulkBar.analyzing', { defaultValue: 'Analyzing…' })
            : 'ReplayGain'}
        </button>
      ) : null}
      {/* UI-04 / iss29-C08: bulk quality-profile assignment. The backend and
          the single-track path both existed; the bulk bar was simply missing
          the control, so assigning a profile to 40 selected tracks meant 40
          trips through the per-row picker. "Inherit" posts `inherit: true`,
          the same payload the picker's inherit option sends. */}
      {canWrite ? (
        <label className={styles.bulkBarSelect}>
          <span className={styles.srOnly}>
            {t('library.page.trackTableBulkBar.qualityProfile', {
              defaultValue: 'Quality profile',
            })}
          </span>
          <select
            aria-label={t('library.page.trackTableBulkBar.qualityProfileAria', {
              defaultValue: 'Quality profile for the selected tracks',
            })}
            disabled={busy !== null || trackIds.length === 0}
            value=""
            onChange={(event) => {
              const raw = event.target.value;
              event.target.value = '';
              if (!raw) return;
              const profileId = raw === 'inherit' ? null : Number(raw);
              void run('Quality profile', () =>
                // A track has no children to cascade to, and §52.3 keeps the
                // profile choice orthogonal to wanted/monitoring intent.
                fanOut('Quality profile', trackIds, (id) =>
                  setLibraryV2QualityProfile('tracks', id, profileId, false, false),
                ),
              );
            }}
          >
            <option value="">
              {busy === 'Quality profile'
                ? t('library.page.trackTableBulkBar.applying', { defaultValue: 'Applying…' })
                : t('library.page.trackTableBulkBar.qualityProfileOption', {
                    defaultValue: 'Quality profile…',
                  })}
            </option>
            <option value="inherit">
              {t('library.page.trackTableBulkBar.inheritFromAlbum', {
                defaultValue: 'Inherit from album',
              })}
            </option>
            {(bulkProfilesQuery.data ?? []).map((profile) => (
              <option key={profile.id} value={profile.id}>
                {profile.name}
              </option>
            ))}
          </select>
        </label>
      ) : null}
      {canWrite ? (
        <>
          <button
            type="button"
            className={styles.bulkBarButton}
            disabled={busy !== null || trackIds.length === 0}
            onClick={() => setShowBulkEdit(true)}
          >
            {t('library.page.trackTableBulkBar.bulkEdit', { defaultValue: 'Bulk edit…' })}
          </button>
          <button
            type="button"
            className={`${styles.bulkBarButton} ${styles.bulkBarButtonDanger}`}
            disabled={busy !== null || fileIds.length === 0}
            onClick={() => setConfirmingDelete(true)}
          >
            {t('library.page.trackTableBulkBar.deleteFiles', { defaultValue: 'Delete files…' })}
          </button>
        </>
      ) : null}
      <button type="button" className={styles.bulkBarClear} onClick={onClear}>
        {t('library.page.trackTableBulkBar.clear', { defaultValue: 'Clear' })}
      </button>
      {error ? (
        <span className={styles.bulkBarError} role="alert">
          {error}
          {retry ? (
            <button
              type="button"
              className={styles.inlineRetry}
              // a retry needs what the action it retries needed
              disabled={
                busy !== null ||
                !(/^(Add to|Remove from) Wishlist$/.test(retry.label)
                  ? canWish
                  : retry.label === 'ReplayGain'
                    ? canTag
                    : canWrite)
              }
              onClick={() =>
                void run(`Retry ${retry.label}`, () => fanOut(retry.label, retry.ids, retry.apply))
              }
            >
              {t('library.page.trackTableBulkBar.retryFailed', {
                defaultValue: 'Retry failed {{count}}',
                count: retry.ids.length,
              })}
            </button>
          ) : null}
        </span>
      ) : null}
      {confirmingDelete ? (
        <FilesDeleteConfirm
          entity="albums"
          eid={albumId}
          fileIds={fileIds}
          onDone={() => {
            setConfirmingDelete(false);
            onClear();
            void queryClient.invalidateQueries({
              queryKey: LIBRARY_V2_QUERY_KEY,
            });
          }}
          onCancel={() => setConfirmingDelete(false)}
        />
      ) : null}
      {showBulkEdit ? (
        <BulkEditTracksModal
          trackIds={trackIds}
          onClose={() => setShowBulkEdit(false)}
          onSaved={() => {
            setShowBulkEdit(false);
            onClear();
          }}
        />
      ) : null}
    </div>
  );
}

/** §48 (Rich-Metadata-Edit rest): apply the same style/mood/bpm/explicit
 *  value to every selected track in one go. Unlike the per-track form, there
 *  is no single shared baseline to diff against across a multi-track
 *  selection — so each field is opt-in via its own checkbox ("apply this to
 *  all selected tracks") rather than computed as a diff. Reuses the existing
 *  per-field override endpoint (one PATCH per track per field), the same one
 *  the single-track metadata form already calls — no new backend endpoint. */
export function BulkEditTracksModal({
  trackIds,
  onClose,
  onSaved,
}: {
  trackIds: number[];
  onClose: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const [applyStyle, setApplyStyle] = useState(false);
  const [style, setStyle] = useState('');
  const [applyMood, setApplyMood] = useState(false);
  const [mood, setMood] = useState('');
  const [applyBpm, setApplyBpm] = useState(false);
  const [bpm, setBpm] = useState('');
  const [applyExplicit, setApplyExplicit] = useState(false);
  const [explicitFlag, setExplicitFlag] = useState<'yes' | 'no'>('yes');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pendingTrackIds, setPendingTrackIds] = useState(trackIds);

  const parsedBpm = bpm.trim() === '' ? null : Number(bpm);
  const bpmValid =
    !applyBpm || (parsedBpm !== null && Number.isFinite(parsedBpm) && parsedBpm >= 0);
  const nothingSelected = !applyStyle && !applyMood && !applyBpm && !applyExplicit;

  async function save() {
    if (!canWrite) return;
    setBusy(true);
    setError(null);
    const values: Record<string, unknown> = {};
    if (applyStyle) values.style = style.trim() || null;
    if (applyMood) values.mood = mood.trim() || null;
    if (applyBpm) values.bpm = parsedBpm;
    if (applyExplicit) values.explicit = explicitFlag === 'yes';
    const outcomes = await Promise.allSettled(
      pendingTrackIds.map((id) => updateLibraryV2MetadataOverrides('track', id, values)),
    );
    const failedIds = pendingTrackIds.filter((_, index) => outcomes[index]?.status === 'rejected');
    const succeededIds = pendingTrackIds.filter(
      (_, index) => outcomes[index]?.status === 'fulfilled',
    );
    if (succeededIds.length) {
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    }
    if (failedIds.length) {
      setPendingTrackIds(failedIds);
      setError(
        t('library.page.bulkEditTracksModal.partialFailure', {
          defaultValue:
            'Updated {{succeeded}} track(s){{succeededIds}}; failed {{failed}} ({{failedIds}}). Retry only sends the failed tracks.',
          succeeded: succeededIds.length,
          succeededIds: succeededIds.length ? ` (${succeededIds.join(', ')})` : '',
          failed: failedIds.length,
          failedIds: failedIds.join(', '),
        }),
      );
      setBusy(false);
      return;
    }
    onSaved();
  }

  return (
    <ModalShell
      title={t('library.page.bulkEditTracksModal.title', {
        count: trackIds.length,
        defaultValue_one: 'Bulk edit — {{count}} track',
        defaultValue_other: 'Bulk edit — {{count}} tracks',
      })}
      onClose={onClose}
    >
      <div className={styles.editRow}>
        <label>
          <input
            type="checkbox"
            checked={applyStyle}
            disabled={busy}
            onChange={(e) => setApplyStyle(e.target.checked)}
          />{' '}
          {t('library.page.bulkEditTracksModal.style', { defaultValue: 'Style' })}
        </label>
        <input
          className={styles.searchInput}
          aria-label={t('library.page.bulkEditTracksModal.styleValue', {
            defaultValue: 'Style value',
          })}
          value={style}
          disabled={busy || !applyStyle}
          onChange={(event) => setStyle(event.target.value)}
        />
      </div>
      <div className={styles.editRow}>
        <label>
          <input
            type="checkbox"
            checked={applyMood}
            disabled={busy}
            onChange={(e) => setApplyMood(e.target.checked)}
          />{' '}
          {t('library.page.bulkEditTracksModal.mood', { defaultValue: 'Mood' })}
        </label>
        <input
          className={styles.searchInput}
          aria-label={t('library.page.bulkEditTracksModal.moodValue', {
            defaultValue: 'Mood value',
          })}
          value={mood}
          disabled={busy || !applyMood}
          onChange={(event) => setMood(event.target.value)}
        />
      </div>
      <div className={styles.editRow}>
        <label>
          <input
            type="checkbox"
            checked={applyBpm}
            disabled={busy}
            onChange={(e) => setApplyBpm(e.target.checked)}
          />{' '}
          BPM
        </label>
        <input
          className={styles.searchInput}
          aria-label={t('library.page.bulkEditTracksModal.bpmValue', {
            defaultValue: 'BPM value',
          })}
          type="number"
          min={0}
          step="0.1"
          value={bpm}
          disabled={busy || !applyBpm}
          onChange={(event) => setBpm(event.target.value)}
        />
      </div>
      <div className={styles.editRow}>
        <label>
          <input
            type="checkbox"
            checked={applyExplicit}
            disabled={busy}
            onChange={(e) => setApplyExplicit(e.target.checked)}
          />{' '}
          {t('library.page.metadataForm.explicit', { defaultValue: 'Explicit' })}
        </label>
        <select
          className={styles.select}
          aria-label={t('library.page.bulkEditTracksModal.explicitValue', {
            defaultValue: 'Explicit value',
          })}
          value={explicitFlag}
          disabled={busy || !applyExplicit}
          onChange={(e) => setExplicitFlag(e.target.value as 'yes' | 'no')}
        >
          <option value="yes">
            {t('library.page.metadataForm.explicit', { defaultValue: 'Explicit' })}
          </option>
          <option value="no">
            {t('library.page.metadataForm.clean', { defaultValue: 'Clean' })}
          </option>
        </select>
      </div>
      {error ? (
        <div className={styles.searchError} role="alert">
          {error}
        </div>
      ) : null}
      <div className={styles.modalActions}>
        <button type="button" className={styles.btnGhost} disabled={busy} onClick={onClose}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          type="button"
          className={styles.btnPrimary}
          data-requires-write=""
          disabled={busy || nothingSelected || !bpmValid || !canWrite}
          onClick={() => void save()}
        >
          {busy
            ? t('library.page.bulkEditTracksModal.saving', { defaultValue: 'Saving…' })
            : pendingTrackIds.length < trackIds.length
              ? t('library.page.bulkEditTracksModal.retryCount', {
                  count: pendingTrackIds.length,
                  defaultValue_one: 'Retry {{count}} track',
                  defaultValue_other: 'Retry {{count}} tracks',
                })
              : t('library.page.bulkEditTracksModal.applyToCount', {
                  count: pendingTrackIds.length,
                  defaultValue_one: 'Apply to {{count}} track',
                  defaultValue_other: 'Apply to {{count}} tracks',
                })}
        </button>
      </div>
    </ModalShell>
  );
}

/** The track table's columns in their default order. */
const TRACK_COLUMN_ORDER: (keyof LibraryV2TrackTableColumns)[] = [
  'title',
  'disc',
  'artists',
  'duration',
  'bpm',
  'match',
  'profile',
  'file_size',
  'quality',
  'acoustid',
  'metadata',
  'features',
  'play',
  'file_path',
  'media_server',
];

export function AlbumTrackTable({
  albumId,
  resolve,
  onAction,
  queueStatusTracks,
  currentArtistId,
  onOpenArtist,
  renameTrackIds,
}: {
  albumId: number;
  /** Discography-only releases materialize their provider tracklist on expand. */
  resolve?: boolean;
  onAction: ActionHandler;
  /**
   * find22-15 / iss29-C06: the per-track queue map, handed down from the ONE
   * artist-scope poll. Every expanded album on an artist page used to mount its
   * own 3s poll — six open blocks came to ~140 requests/min, each running
   * `entity_track_ids` plus a queue scan against the single-writer SQLite
   * database that is this project's known bottleneck — for tracks the
   * artist-wide response already contained. Absent (the standalone album page,
   * which has no artist-scope query) this component still polls for itself.
   */
  queueStatusTracks?: Record<number, LibraryV2QueueStatusEntry>;
  /** Artist page this table belongs to; that artist stays plain text. */
  currentArtistId?: number;
  /** Supplied by route-owned pages; omitted in standalone table surfaces. */
  onOpenArtist?: OpenTrackArtist;
  /** #2141: tracks whose file Preview rename would move (the artist page's check) */
  renameTrackIds?: ReadonlySet<number>;
}) {
  const { t } = useTranslation();
  const canWrite = useLibraryV2CanWrite();
  const albumQuery = useQuery(libraryV2AlbumQueryOptions(albumId, { resolve }));
  const matchQuery = useQuery(libraryV2AlbumMatchStatusQueryOptions(albumId));
  const profilesQuery = useQuery(libraryV2QualityProfilesQueryOptions());
  const prefsQuery = useQuery(libraryV2UiPreferencesQueryOptions());
  const ownQueueStatusQuery = useQuery({
    ...libraryV2QueueStatusQueryOptions('albums', albumId),
    enabled: queueStatusTracks === undefined && albumId > 0,
  });
  const queueTracks = queueStatusTracks ?? ownQueueStatusQuery.data?.tracks ?? {};
  const preferencesMutation = useUiPreferencesMutation();
  // a table fed by its artist view leaves the drain refresh to that view:
  // every expanded album refreshing the whole library at once was a storm
  useRefreshLibraryWhenQueueDrains(queueStatusTracks ? 0 : Object.keys(queueTracks).length);
  const album = albumQuery.data;
  const [sort, setSort] = useState<TrackSort | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const columns: LibraryV2TrackTableColumns = {
    ...(prefsQuery.data?.track_table.columns ?? DEFAULT_TRACK_TABLE_COLUMNS),
    // Title can move, but it must never disappear — including when an old or
    // manually edited preference blob contains `title: false`.
    title: true,
  };
  const showAllProviders = prefsQuery.data?.track_table.show_all_match_providers ?? false;
  const editViaTitle = prefsQuery.data?.track_table.edit_via_title ?? true;
  const addToPlaylist = prefsQuery.data?.artist_page?.add_to_playlist !== false;
  const actionColumnWidth = trackActionColumnWidth(editViaTitle, addToPlaylist);
  const utilityColumnWidth = UTILITY_COLUMN_WIDTH_BASE + actionColumnWidth;
  const columnWidths =
    prefsQuery.data?.track_table.column_widths ?? DEFAULT_TRACK_TABLE_COLUMN_WIDTHS;
  const orderedKeys = mergeTrackColumnOrder(
    prefsQuery.data?.track_table.column_order,
    TRACK_COLUMN_ORDER,
  );
  const visibleColumnKeys = orderedKeys.filter((key) => columns[key]);
  const visibleMatchProviderPreferences =
    prefsQuery.data?.track_table.visible_match_providers ?? {};
  const maximumVisibleTrackProviders = Object.values(matchQuery.data?.tracks ?? {}).reduce(
    (maximum, services) =>
      Math.max(
        maximum,
        services.filter(
          (service) =>
            visibleMatchProviderPreferences[service.service] !== false &&
            (showAllProviders || service.available !== false),
        ).length,
      ),
    0,
  );
  const responsiveMinimumWidths = {
    ...RESPONSIVE_COLUMN_MIN_WIDTHS,
    match: Math.max(
      RESPONSIVE_COLUMN_MIN_WIDTHS.match,
      TRACK_CELL_HORIZONTAL_PADDING +
        Math.ceil(maximumVisibleTrackProviders / 2) * APPROXIMATE_MATCH_CHIP_STEP,
    ),
  };
  const visibleColumnsSignature = visibleColumnKeys.join('|');
  const persistedWidthsSignature = visibleColumnKeys
    .map((key) => `${key}:${columnWidths[key] ?? ''}`)
    .join('|');
  const [columnWeights, setColumnWeights] = useState<Record<string, number>>(() =>
    normalizeColumnWidths(visibleColumnKeys, columnWidths),
  );
  const [tableWrapElement, setTableWrapElement] = useState<HTMLDivElement | null>(null);
  const [tableWidth, setTableWidth] = useState<number | null>(null);
  const resizeSnapshot = useRef<{
    key: string;
    widths: Record<string, number>;
    availableWidth: number;
    minimumWidths: Record<string, number>;
  } | null>(null);

  useLayoutEffect(() => {
    const element = tableWrapElement;
    if (!element) return;
    const measure = () => {
      const next = measureTrackTableWidth(element);
      setTableWidth((current) => (current === next ? current : next));
    };
    measure();
    const observer =
      typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(() => measure());
    observer?.observe(element);
    window.addEventListener('resize', measure);
    return () => {
      observer?.disconnect();
      window.removeEventListener('resize', measure);
    };
  }, [tableWrapElement]);

  useEffect(() => {
    if (resizeSnapshot.current) return;
    setColumnWeights(normalizeColumnWidths(visibleColumnKeys, columnWidths));
    // Signatures deliberately represent the leaf preference values. Arrays
    // and merged preference objects are recreated while queries settle.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visibleColumnsSignature, persistedWidthsSignature]);

  const responsiveColumnWidths =
    tableWidth != null && tableWidth > utilityColumnWidth
      ? resolveResponsiveColumnWidths(
          visibleColumnKeys,
          columnWeights,
          tableWidth - utilityColumnWidth,
          responsiveMinimumWidths,
        )
      : null;
  const renderedTableWidth =
    responsiveColumnWidths == null
      ? null
      : utilityColumnWidth +
        Object.values(responsiveColumnWidths).reduce((sum, width) => sum + width, 0);

  const stackedTable =
    tableWidth != null && renderedTableWidth != null && renderedTableWidth > tableWidth + 1;

  const availableProviders = useMemo(() => {
    if (!matchQuery.data) return null;
    const set = new Set<string>();
    for (const s of matchQuery.data.album) {
      if (s.available !== false) set.add(s.service);
    }
    for (const trackServices of Object.values(matchQuery.data.tracks)) {
      for (const s of trackServices) {
        if (s.available !== false) set.add(s.service);
      }
    }
    return set;
  }, [matchQuery.data]);
  if (albumQuery.isError) {
    // iss29-C04: an expanded album whose fetch failed used to sit on
    // "Loading tracks…" permanently, because `isLoading` is false once the
    // retry is spent and `album` stays undefined.
    return (
      <div className={styles.inlineLoading}>
        {mutationErrorMessage(
          albumQuery.error,
          t('library.page.albumTrackTable.loadFailed', {
            defaultValue: 'Tracks could not be loaded.',
          }),
        )}
      </div>
    );
  }
  if (albumQuery.isLoading || !album) {
    return (
      <div className={styles.inlineLoading}>
        {t('library.page.albumTrackTable.loadingTracks', { defaultValue: 'Loading tracks…' })}
      </div>
    );
  }
  const albumMatch = matchQuery.data?.album ?? [];
  const trackMatch = matchQuery.data?.tracks ?? {};
  const profileNameById = new Map((profilesQuery.data ?? []).map((p) => [p.id, p.name]));

  const sortedTracks = sortTracks(album.tracks, sort);
  const slotKeepers = leftoverSlotKeepers(album.tracks);
  const selectableIds = album.tracks.filter((t) => t.id != null).map((t) => t.id as number);
  const allSelected = selectableIds.length > 0 && selectableIds.every((id) => selected.has(id));
  const selectedTracks = album.tracks.filter((t) => t.id != null && selected.has(t.id as number));

  function toggleSort(key: TrackSortKey) {
    setSort((s) => {
      if (!s || s.key !== key) return { key, dir: 'asc' };
      if (s.dir === 'asc') return { key, dir: 'desc' };
      return null;
    });
  }

  function toggleSelected(id: number) {
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  function persistColumnWidths(widths: Record<string, number>) {
    preferencesMutation.mutate({
      track_table: {
        column_widths: {
          ...columnWidths,
          ...widths,
        },
      },
    });
  }

  function startColumnResize(key: string) {
    const liveTableWidth = measureTrackTableWidth(tableWrapElement) ?? tableWidth ?? 1;
    resizeSnapshot.current = {
      key,
      widths: columnWeights,
      availableWidth: Math.max(1, liveTableWidth - utilityColumnWidth),
      minimumWidths: responsiveMinimumWidths,
    };
  }

  function resizeColumn(key: string, deltaPixels: number, phase: 'preview' | 'commit' | 'cancel') {
    const snapshot = resizeSnapshot.current;
    if (!snapshot || snapshot.key !== key) return;
    if (phase === 'cancel') {
      setColumnWeights(snapshot.widths);
      resizeSnapshot.current = null;
      return;
    }
    const next = resizeResponsiveColumnWidths(
      snapshot.widths,
      visibleColumnKeys,
      key,
      deltaPixels,
      snapshot.availableWidth,
      snapshot.minimumWidths,
    );
    setColumnWeights(next);
    if (phase === 'commit') {
      resizeSnapshot.current = null;
      persistColumnWidths(next);
    }
  }

  function resizeColumnByKeyboard(key: string, deltaPercent: number) {
    const liveTableWidth = measureTrackTableWidth(tableWrapElement) ?? tableWidth ?? 1;
    const availableWidth = Math.max(1, liveTableWidth - utilityColumnWidth);
    const deltaPixels = (deltaPercent / 100) * availableWidth;
    const next = resizeResponsiveColumnWidths(
      columnWeights,
      visibleColumnKeys,
      key,
      deltaPixels,
      availableWidth,
      responsiveMinimumWidths,
    );
    setColumnWeights(next);
    persistColumnWidths(next);
  }

  function resetColumnLayout() {
    const next = normalizeColumnWidths(visibleColumnKeys);
    resizeSnapshot.current = null;
    setColumnWeights(next);
    preferencesMutation.mutate({
      track_table: {
        column_widths: Object.fromEntries(
          Array.from(new Set([...Object.keys(columnWidths), ...visibleColumnKeys])).map((key) => [
            key,
            null,
          ]),
        ),
      },
    });
  }

  function headerResizeProps(key: keyof LibraryV2TrackTableColumns) {
    const index = visibleColumnKeys.indexOf(key);
    const last = index === visibleColumnKeys.length - 1;
    return {
      onResizeStart: startColumnResize,
      onResize: resizeColumn,
      onResizeReset: resetColumnLayout,
      onKeyboardResize: resizeColumnByKeyboard,
      resizable: canWrite && visibleColumnKeys.length > 1,
      resizeKey: last ? visibleColumnKeys[index - 1] : key,
      handleSide: (last ? 'left' : 'right') as 'left' | 'right',
    };
  }

  const renderHeaderCell = (key: keyof LibraryV2TrackTableColumns) => {
    if (!columns[key]) return null;
    switch (key) {
      case 'title':
        return (
          <SortableHeader
            key="title"
            label={t('library.page.trackTableColumnLabels.title', { defaultValue: 'Title' })}
            sortKey="title"
            sort={sort}
            onSort={toggleSort}
            {...headerResizeProps('title')}
          />
        );
      case 'disc':
        return (
          <ResizableHeaderCell
            key="disc"
            columnKey="disc"
            {...headerResizeProps('disc')}
            className={styles.colDisc}
          >
            {t('library.page.albumTrackTable.discColumn', { defaultValue: 'Disc' })}
          </ResizableHeaderCell>
        );
      case 'artists':
        return (
          <ResizableHeaderCell key="artists" columnKey="artists" {...headerResizeProps('artists')}>
            {t('library.page.trackTableColumnLabels.artists', { defaultValue: 'Artists' })}
          </ResizableHeaderCell>
        );
      case 'duration':
        return (
          <SortableHeader
            key="duration"
            className={styles.colDuration}
            label={t('library.page.trackTableColumnLabels.duration', {
              defaultValue: 'Duration',
            })}
            sortKey="duration"
            sort={sort}
            onSort={toggleSort}
            {...headerResizeProps('duration')}
          />
        );
      case 'bpm':
        return (
          <SortableHeader
            key="bpm"
            className={styles.colBpm}
            label={t('library.page.trackTableColumnLabels.bpm', { defaultValue: 'BPM' })}
            sortKey="bpm"
            sort={sort}
            onSort={toggleSort}
            {...headerResizeProps('bpm')}
          />
        );
      case 'match':
        return (
          <ResizableHeaderCell key="match" columnKey="match" {...headerResizeProps('match')}>
            {t('library.page.trackTableColumnLabels.match', { defaultValue: 'Match' })}
          </ResizableHeaderCell>
        );
      case 'media_server':
        return (
          <ResizableHeaderCell
            key="media_server"
            columnKey="media_server"
            {...headerResizeProps('media_server')}
          >
            {t('library.page.trackTableColumnLabels.mediaServer', { defaultValue: 'Media server' })}
          </ResizableHeaderCell>
        );
      case 'quality':
        return (
          <ResizableHeaderCell key="quality" columnKey="quality" {...headerResizeProps('quality')}>
            {t('library.page.trackTableColumnLabels.quality', { defaultValue: 'Quality' })}
          </ResizableHeaderCell>
        );
      case 'profile':
        return (
          <ResizableHeaderCell key="profile" columnKey="profile" {...headerResizeProps('profile')}>
            {t('library.page.trackTableColumnLabels.profile', { defaultValue: 'Profile' })}
          </ResizableHeaderCell>
        );
      case 'features':
        return (
          <ResizableHeaderCell
            key="features"
            columnKey="features"
            {...headerResizeProps('features')}
            className={styles.colFeatures}
          >
            {t('library.page.trackTableColumnLabels.features', { defaultValue: 'Features' })}
          </ResizableHeaderCell>
        );
      case 'metadata':
        return (
          <ResizableHeaderCell
            key="metadata"
            columnKey="metadata"
            {...headerResizeProps('metadata')}
          >
            {t('library.page.trackTableColumnLabels.metadata', { defaultValue: 'Metadata' })}
          </ResizableHeaderCell>
        );
      case 'acoustid':
        return (
          <ResizableHeaderCell
            key="acoustid"
            columnKey="acoustid"
            resizeLabel={t('library.page.trackTableColumnLabels.acoustid', {
              defaultValue: 'Check',
            })}
            {...headerResizeProps('acoustid')}
          >
            {t('library.page.trackTableColumnLabels.acoustid', { defaultValue: 'Check' })}
          </ResizableHeaderCell>
        );
      case 'file_size':
        return (
          <SortableHeader
            key="file_size"
            label={t('library.page.trackTableColumnLabels.fileSize', { defaultValue: 'File size' })}
            sortKey="file_size"
            sort={sort}
            onSort={toggleSort}
            {...headerResizeProps('file_size')}
          />
        );
      case 'file_path':
        return (
          <ResizableHeaderCell
            key="file_path"
            columnKey="file_path"
            {...headerResizeProps('file_path')}
          >
            {t('library.page.albumTrackTable.fileColumn', { defaultValue: 'File' })}
          </ResizableHeaderCell>
        );
      case 'play':
        return (
          <ResizableHeaderCell
            key="play"
            columnKey="play"
            {...headerResizeProps('play')}
            className={styles.colPlay}
          >
            <span className={styles.srOnly}>
              {t('library.page.albumTrackTable.playColumn', { defaultValue: 'Play' })}
            </span>
          </ResizableHeaderCell>
        );
      default:
        return null;
    }
  };

  const tracklistStatus = album.tracklist_sync?.status;
  return (
    <div ref={setTableWrapElement} className={styles.trackTableWrap}>
      {/* the provider tracklist is fetched in the background; the table polls
          and fills in as soon as it lands, without reopening the album */}
      {tracklistStatus === 'pending' ? (
        <StatusNotice
          tone="busy"
          text={t('library.page.albumTrackTable.loadingTracklist', {
            defaultValue: 'Loading the tracklist of {{title}}…',
            title: album.title,
          })}
        />
      ) : tracklistStatus === 'failed' && album.tracks.every((t) => !t.title) ? (
        <StatusNotice
          tone="err"
          text={t('library.page.albumTrackTable.noSourceTracklist', {
            defaultValue: 'No source had the tracklist of {{title}}.',
            title: album.title,
          })}
        />
      ) : null}
      <div className={styles.trackTableToolbar}>
        {albumMatch.length > 0 ? (
          <div className={styles.albumMatchRow}>
            <span className={styles.albumMatchLabel}>
              {t('library.page.albumTrackTable.matchedVia', { defaultValue: 'Matched via' })}
            </span>
            <MatchChips
              entityType="album"
              entityName={album.title}
              entityImage={album.image_url}
              services={albumMatch}
              showAll={showAllProviders}
            />
          </div>
        ) : (
          <span />
        )}
        <TrackTableOptionsMenu
          columns={columns}
          columnOrder={orderedKeys}
          showAllProviders={showAllProviders}
          availableProviders={availableProviders}
          columnWidths={columnWidths}
          onResetColumnWidths={resetColumnLayout}
        />
      </div>
      {selected.size > 0 ? (
        <TrackTableBulkBar
          albumId={albumId}
          tracks={selectedTracks}
          onClear={() => setSelected(new Set())}
        />
      ) : null}
      {stackedTable ? (
        <div className={styles.stackedTrackControls}>
          <label className={styles.checkOption}>
            <input
              type="checkbox"
              checked={allSelected}
              onChange={() => setSelected(allSelected ? new Set() : new Set(selectableIds))}
            />
            {t('library.page.albumTrackTable.selectAllTracks', {
              defaultValue: 'Select all tracks',
            })}
          </label>
        </div>
      ) : null}
      <table
        className={`${styles.trackTable} ${stackedTable ? styles.trackTableStacked : ''}`}
        style={
          renderedTableWidth == null || stackedTable
            ? undefined
            : { minWidth: `${renderedTableWidth}px` }
        }
      >
        <colgroup>
          <col style={{ width: `${CHECKBOX_COLUMN_WIDTH}px` }} />
          <col style={{ width: `${MONITOR_COLUMN_WIDTH}px` }} />
          <col style={{ width: `${TRACK_NUMBER_COLUMN_WIDTH}px` }} />
          {visibleColumnKeys.map((key) => (
            <col
              key={key}
              style={{
                width: dataColumnWidth(key, columnWeights[key] ?? 0, responsiveColumnWidths),
              }}
            />
          ))}
          <col style={{ width: `${actionColumnWidth}px` }} />
        </colgroup>
        <thead>
          <tr>
            <th className={styles.colCheckbox}>
              <input
                type="checkbox"
                checked={allSelected}
                disabled={selectableIds.length === 0}
                aria-label={t('library.page.albumTrackTable.selectAllTracks', {
                  defaultValue: 'Select all tracks',
                })}
                onChange={() => setSelected(allSelected ? new Set() : new Set(selectableIds))}
              />
            </th>
            <th className={styles.colMonitor}></th>
            <SortableHeader
              className={styles.colNum}
              label="#"
              sortKey="number"
              sort={sort}
              onSort={toggleSort}
              onResizeStart={startColumnResize}
              onResize={resizeColumn}
              onResizeReset={resetColumnLayout}
              onKeyboardResize={resizeColumnByKeyboard}
              resizable={false}
            />
            {orderedKeys.map(renderHeaderCell)}
            <th className={styles.colActions}>
              {t('library.page.albumTrackTable.actions', { defaultValue: 'Actions' })}
            </th>
          </tr>
        </thead>
        <tbody>
          {sortedTracks.map((track, i) => (
            <TrackRow
              key={track.id ?? `missing-${i}`}
              track={track}
              albumTitle={album.title}
              albumImageUrl={album.image_url}
              entityBase={{
                albumId: album.id,
                qualityProfileId: album.quality_profile?.id,
              }}
              matchServices={track.id ? (trackMatch[track.id] ?? []) : []}
              profileName={profileNameById.get(track.quality_profile_id) ?? null}
              columns={columns}
              columnOrder={orderedKeys}
              columnWidths={columnWeights}
              responsiveColumnWidths={responsiveColumnWidths}
              showAllProviders={showAllProviders}
              editViaTitle={editViaTitle}
              addToPlaylist={addToPlaylist}
              selected={track.id != null && selected.has(track.id)}
              onToggleSelect={
                track.id != null ? () => toggleSelected(track.id as number) : undefined
              }
              onAction={onAction}
              queueStatus={track.id != null ? queueTracks[track.id] : undefined}
              currentArtistId={currentArtistId}
              onOpenArtist={onOpenArtist}
              wouldRename={track.id != null && Boolean(renameTrackIds?.has(track.id))}
              slotKeeper={track.id != null ? slotKeepers.get(track.id) : undefined}
            />
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** Keep a page honest when a grab finishes after its search modal was closed.
 * Queue polling is already active on artist/album detail pages; use its
 * active→empty edge to refetch the committed autolink result exactly once. */
function useRefreshLibraryWhenQueueDrains(activeCount: number) {
  const queryClient = useQueryClient();
  const hadActiveQueue = useRef(false);
  useEffect(() => {
    if (activeCount > 0) {
      hadActiveQueue.current = true;
      return;
    }
    if (!hadActiveQueue.current) return;
    hadActiveQueue.current = false;
    void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
  }, [activeCount, queryClient]);
}

/** Mirrors core/library2/status.py EXPECTED_TAGS (order = display order). */
const METADATA_TAG_LABELS: Record<string, string> = {
  title: i18nT('library.page.metadataTagLabels.title', { defaultValue: 'Title' }),
  artist: i18nT('library.page.metadataTagLabels.artist', { defaultValue: 'Artist' }),
  album: i18nT('library.page.metadataTagLabels.album', { defaultValue: 'Album' }),
  albumartist: i18nT('library.page.metadataTagLabels.albumArtist', {
    defaultValue: 'Album Artist',
  }),
  track_number: i18nT('library.page.metadataTagLabels.trackNumber', { defaultValue: 'Track #' }),
  disc_number: i18nT('library.page.metadataTagLabels.discNumber', { defaultValue: 'Disc #' }),
  year: i18nT('library.page.metadataTagLabels.year', { defaultValue: 'Year' }),
  genre: i18nT('library.page.metadataTagLabels.genre', { defaultValue: 'Genre' }),
  cover: i18nT('library.page.metadataTagLabels.coverArt', { defaultValue: 'Cover Art' }),
};
const METADATA_TAG_ORDER = Object.keys(METADATA_TAG_LABELS);

function metadataTagBreakdown(gaps: string[]) {
  const present = METADATA_TAG_ORDER.filter((tag) => !gaps.includes(tag)).map(
    (tag) => METADATA_TAG_LABELS[tag],
  );
  const missing = gaps.map((tag) => METADATA_TAG_LABELS[tag] ?? tag);
  return { present, missing };
}

function MetadataTagsTooltip({
  gaps,
  hint,
  checks,
}: {
  gaps: string[];
  hint: string;
  checks?: Record<string, string>;
}) {
  const { t } = useTranslation();
  const { present, missing } = metadataTagBreakdown(gaps);
  return (
    <Tooltip.Portal>
      <Tooltip.Positioner
        className={styles.metadataTagsTooltipPositioner}
        sideOffset={8}
        collisionPadding={8}
      >
        <Tooltip.Popup role="tooltip" className={styles.metadataTagsTooltip}>
          {checks ? (
            <div className={styles.metadataTagsTooltipGroup}>
              <strong>
                {t('library.page.metadataTagsTooltip.checks', { defaultValue: 'Metadata checks' })}
              </strong>
              <span>
                {Object.entries(checks)
                  .map(([key, status]) => `${METADATA_TAG_LABELS[key] ?? key}: ${status}`)
                  .join(' · ')}
              </span>
            </div>
          ) : null}
          {!checks && present.length > 0 ? (
            <div className={styles.metadataTagsTooltipGroup}>
              <strong>
                {t('library.page.metadataTagsTooltip.presentTags', {
                  defaultValue: 'Present tags',
                })}
              </strong>
              <span className={styles.metadataTagsPresent}>
                {present.map((label) => `✓ ${label}`).join(' · ')}
              </span>
            </div>
          ) : null}
          {missing.length > 0 ? (
            <div className={styles.metadataTagsTooltipGroup}>
              <strong>
                {t('library.page.metadataTagsTooltip.issues', { defaultValue: 'Metadata issues' })}
              </strong>
              <span className={styles.metadataTagsMissing}>
                {missing.map((label) => `✗ ${label}`).join(' · ')}
              </span>
            </div>
          ) : null}
          <span className={styles.metadataTagsTooltipHint}>{hint}</span>
        </Tooltip.Popup>
      </Tooltip.Positioner>
    </Tooltip.Portal>
  );
}

/** LV2-TAG-STATUS-01/02: the tag-gap cell must not claim "tags ✓" before the
 *  canonical tag reader has actually scanned this file — an unscanned or
 *  unreadable file shows an explicit, non-actionable state instead of a
 *  possibly-false empty gap list. Once genuinely scanned, "tags ✓" opens the
 *  Tags detail tab and "N tag gaps" is clickable to write this track's
 *  library metadata into its file tags on the spot (same job/endpoint as
 *  TrackWriteTagsButton, scoped to just this track) — never optimistic; the
 *  cell only shows "tags ✓" again once the server confirms it post-write. */
export function TrackMetadataGapsCell({
  track,
  onOpenTags,
}: {
  track: LibraryV2Track;
  onOpenTags: () => void;
}) {
  const queryClient = useQueryClient();
  const { t } = useTranslation();
  // the repair writes the file: a profile without write access only reads the gaps
  const canWrite = useLibraryV2CanWrite();
  const mutation = useMutation({
    mutationFn: async () => {
      // iss27-02: unlike the plain write-tags button, a tag-gap click first
      // re-queries providers for whatever the catalogue is missing, so a
      // field the catalogue never had (not just one it already had) gets a
      // real chance to be filled before the file write.
      const jobId = await fillLibraryV2TagGaps(track.id as number);
      const state = await awaitBulkJobState(queryClient, jobId);
      if (state.error) throw new Error(state.error);
      return {
        written: Number(state.result?.written ?? 0),
        enrichedFrom: (state.result?.enriched_from as string | null | undefined) ?? null,
      };
    },
    onSuccess: ({ written, enrichedFrom }) => {
      // The endpoint reports success even when it wrote to no file — a gap the
      // catalogue itself cannot fill (no genre stored on the album) leaves
      // nothing to write. Claiming "Tags written" there is what made the same
      // gaps look permanent after an apparently successful click (T-03).
      if (written > 0) {
        window.showToast?.(
          enrichedFrom
            ? t('library.page.trackMetadataGapsCell.refetchedAndWroteTags', {
                defaultValue: 'Refetched from {{source}} and wrote tags to file.',
                source: enrichedFrom,
              })
            : t('library.page.trackMetadataGapsCell.tagsWritten', {
                defaultValue: 'Tags written to file.',
              }),
          'success',
        );
      } else {
        window.showToast?.(
          t('library.page.trackMetadataGapsCell.nothingToWrite', {
            defaultValue: 'Nothing to write — no configured provider has these tags yet.',
          }),
          'info',
        );
      }
    },
    onError: (error) => {
      window.showToast?.(
        mutationErrorMessage(
          error,
          t('library.page.trackMetadataGapsCell.fillGapsFailed', {
            defaultValue: 'Fill tag gaps failed',
          }),
        ),
        'error',
      );
    },
  });

  const scanStatus = track.metadata_scan_status ?? 'scanned';
  const checks = track.metadata_validation?.checks;
  if (scanStatus === 'pending') {
    return (
      <span
        className={styles.muted}
        title={t('library.page.trackMetadataGapsCell.scanPendingTitle', {
          defaultValue: 'File not yet scanned for tags — run Refresh & Scan',
        })}
      >
        {t('library.page.trackMetadataGapsCell.scanPending', { defaultValue: 'scan pending' })}
      </span>
    );
  }
  if (scanStatus === 'unreadable') {
    return (
      <span
        className={styles.statusWarn}
        title={t('library.page.trackMetadataGapsCell.unreadableTitle', {
          defaultValue: "The file's tags could not be read on the last scan",
        })}
      >
        {t('library.page.trackMetadataGapsCell.unreadable', { defaultValue: 'unreadable' })}
      </span>
    );
  }
  if (track.metadata_gaps.length === 0) {
    return (
      <Tooltip.Root>
        <Tooltip.Trigger
          type="button"
          delay={150}
          className={
            track.metadata_validation?.status === 'correct' ? styles.statusOk : styles.statusNeutral
          }
          onClick={(e) => {
            e.stopPropagation();
            onOpenTags();
          }}
        >
          {track.metadata_validation?.status !== 'correct'
            ? t('library.page.trackMetadataGapsCell.partlyChecked', {
                defaultValue: 'partly checked',
              })
            : t('library.page.trackMetadataGapsCell.metadataOk', { defaultValue: 'Metadata ✓' })}
        </Tooltip.Trigger>
        <MetadataTagsTooltip
          gaps={track.metadata_gaps}
          checks={checks}
          hint={t('library.page.trackMetadataGapsCell.inspectHint', {
            defaultValue: 'Click to inspect the file tags.',
          })}
        />
      </Tooltip.Root>
    );
  }
  const hint = mutation.isError
    ? mutationErrorMessage(
        mutation.error,
        t('library.page.trackMetadataGapsCell.writeTagsFailed', {
          defaultValue: 'Write tags failed',
        }),
      )
    : !canWrite
      ? t('library.page.trackMetadataGapsCell.inspectHint', {
          defaultValue: 'Click to inspect the file tags.',
        })
      : checks?.edition === 'unknown'
        ? t('library.page.trackMetadataGapsCell.editionUnknownHint', {
            defaultValue:
              'More than one edition of this release is on record, so track numbers can’t be repaired yet. Pick the release with Re-identify, in this track’s ⋯ menu.',
          })
        : t('library.page.trackMetadataGapsCell.repairHint', {
            defaultValue: 'Click to repair the stored metadata findings and verify the file again.',
          });
  return (
    <Tooltip.Root>
      <Tooltip.Trigger
        type="button"
        delay={150}
        className={styles.statusWarn}
        disabled={mutation.isPending || !track.id}
        onClick={(e) => {
          e.stopPropagation();
          if (!canWrite || checks?.edition === 'unknown') onOpenTags();
          else mutation.mutate();
        }}
      >
        {mutation.isPending
          ? '…'
          : t('library.page.trackMetadataGapsCell.issuesCount', {
              count: track.metadata_gaps.length,
              defaultValue: '{{count}} issues',
            })}
      </Tooltip.Trigger>
      <MetadataTagsTooltip gaps={track.metadata_gaps} checks={checks} hint={hint} />
    </Tooltip.Root>
  );
}

type TrackRowProps = {
  track: LibraryV2Track;
  albumTitle: string;
  /** the album's cover, for Now Playing */
  albumImageUrl?: string | null;
  entityBase: Lib2EntityRef;
  matchServices: LibraryV2MatchService[];
  profileName: string | null;
  columns: LibraryV2TrackTableColumns;
  columnOrder: (keyof LibraryV2TrackTableColumns)[];
  columnWidths: Record<string, number | null>;
  responsiveColumnWidths: Record<string, number> | null;
  showAllProviders: boolean;
  /** Table option: the title opens the track editor instead of a pencil. */
  editViaTitle: boolean;
  /** View Settings: Add to playlist among the actions. */
  addToPlaylist: boolean;
  selected: boolean;
  onToggleSelect: (() => void) | undefined;
  onAction: ActionHandler;
  /** §73/I6: this track's live queue-status entry, if any is in flight. */
  queueStatus?: LibraryV2QueueStatusEntry;
  /** One file of the track, shown as the track itself (a "N versions" row). */
  version?: boolean;
  currentArtistId?: number;
  onOpenArtist?: OpenTrackArtist;
  /** #2141: its file isn't where the naming template puts it */
  wouldRename?: boolean;
  /** #2094: a row with no file, and the row at its position that has the file */
  slotKeeper?: { id: number; title: string };
};

type TrackArtist = { id: number; name: string };
type OpenTrackArtist = (artist: TrackArtist, currentArtistName?: string) => void | Promise<void>;

/** Route-owned artist navigation for track credits. Keeping it outside the
 * reusable table lets previews and unit tests render the table without a
 * TanStack Router provider. */
function useOpenTrackArtist(): OpenTrackArtist {
  const openArtist = useOpenArtist();
  const search = Route.useSearch();
  const router = useRouter();
  const queryClient = useQueryClient();
  return async (artist, currentArtistName) => {
    if (search.album && search.artist) {
      const origin = artistNavigationOrigin();
      if (origin) ensurePageOrigin(origin.pathname, origin.searchStr);
      const previousName =
        currentArtistName ??
        (await queryClient
          .ensureQueryData(libraryV2ArtistQueryOptions(search.artist))
          .then((previous) => previous.name)
          .catch(() => undefined));
      const href = router.buildLocation({
        to: '/library',
        search: { ...search, album: undefined, artist: search.artist },
      }).href;
      pushArtistOrigin(previousName, href);
    }
    openArtist(artist.id);
  };
}

/** A featured (or any other) artist in the Artists column, opening their
 *  library entry. The artist whose page this is stays plain text. */
function TrackArtistLink({
  artist,
  currentArtistId,
  currentArtistName,
  onOpenArtist,
}: {
  artist: TrackArtist;
  currentArtistId?: number;
  currentArtistName?: string;
  onOpenArtist?: OpenTrackArtist;
}) {
  const { t } = useTranslation();
  if (currentArtistId === artist.id || !onOpenArtist) return <>{artist.name}</>;
  return (
    <button
      type="button"
      className={`${styles.linkButton} ${styles.titleEditLink}`}
      title={t('library.page.trackArtistLink.openInLibrary', {
        defaultValue: 'Open {{artist}} in the library',
        artist: artist.name,
      })}
      onClick={(e) => {
        e.stopPropagation();
        void onOpenArtist(artist, currentArtistName);
      }}
    >
      {artist.name}
    </button>
  );
}

/** Columns that describe the recording, not a file: blank on a version row. */
const TRACK_LEVEL_COLUMNS = new Set<keyof LibraryV2TrackTableColumns>([
  'disc',
  'artists',
  'duration',
  'bpm',
  'match',
  'media_server',
]);

function TrackRow(props: TrackRowProps) {
  // #2210: a member opens the track to read it, not to edit it
  const { t } = useTranslation();
  const canWrite = useLibraryV2CanWrite();
  const {
    track,
    albumTitle,
    albumImageUrl,
    entityBase,
    matchServices,
    profileName,
    columns,
    columnOrder,
    columnWidths,
    responsiveColumnWidths,
    showAllProviders,
    editViaTitle,
    addToPlaylist,
    selected,
    onToggleSelect,
    onAction,
    queueStatus,
    version = false,
    currentArtistId,
    onOpenArtist,
    wouldRename = false,
    slotKeeper,
  } = props;
  const [showVersions, setShowVersions] = useState(false);
  const missing = track.file_status === 'missing';
  const label = track.title ?? `Track ${track.track_number ?? '?'}`;
  const entity: Lib2EntityRef = {
    ...entityBase,
    ...(track.id ? { trackId: track.id } : {}),
  };
  const [detailTab, setDetailTab] = useState<TrackDetailTab | null>(null);
  const currentArtistName = track.artists.find((artist) => artist.id === currentArtistId)?.name;
  const widthStyle = (key: string) => {
    const raw = columnWidths[key];
    if (raw == null) return undefined;
    return {
      width: dataColumnWidth(key, raw, responsiveColumnWidths),
    };
  };

  const renderBodyCell = (key: keyof LibraryV2TrackTableColumns) => {
    if (!columns[key]) return null;
    if (version && TRACK_LEVEL_COLUMNS.has(key)) {
      return <td data-column={key} key={key} style={widthStyle(key)} />;
    }
    if (version && key === 'title') {
      return (
        <td data-column="title" key="title" style={widthStyle('title')}>
          <TrackVersionLabel track={track} />
        </td>
      );
    }
    switch (key) {
      case 'title':
        return (
          <td
            data-column="title"
            data-label={TRACK_TABLE_COLUMN_LABELS.title}
            key="title"
            style={widthStyle('title')}
          >
            {/* Legacy parity: present/missing shown inline with the title. */}
            <span className={styles.trackTitleCell}>
              {editViaTitle && track.id ? (
                <button
                  type="button"
                  className={`${styles.linkButton} ${styles.titleEditLink} ${missing ? styles.muted : ''}`}
                  title={
                    canWrite
                      ? t('library.page.trackRow.editTitle', {
                          defaultValue:
                            'Edit track — overview, metadata & tags, lyrics and history',
                        })
                      : t('library.page.trackRow.detailsTitle', {
                          defaultValue:
                            'Track details — overview, metadata & tags, lyrics and history',
                        })
                  }
                  onClick={() => setDetailTab('overview')}
                >
                  {label}
                </button>
              ) : (
                <span className={missing ? styles.muted : undefined}>{label}</span>
              )}
              {track.popular ? <PopularMark source={track.popular_source} /> : null}
              <InlineFileStatus status={track.file_status} linkedFrom={track.linked_from} />
              {/* #2594: a song you don't have and chose not to want says so */}
              {missing && !track.monitored ? (
                <span
                  className={styles.inlineDuplicate}
                  data-not-wanted=""
                  title={t('library.page.trackRow.notWantedHint', {
                    defaultValue:
                      "Not on your Wishlist, so SoulSync won't get it. Its heart wants it again",
                  })}
                >
                  {t('library.page.trackRow.notWanted', { defaultValue: 'not wanted' })}
                </span>
              ) : null}
              {(track.file_count ?? 0) > 1 ? (
                <button
                  type="button"
                  className={`${styles.fileVersionCount} ${styles.fileVersionToggle}`}
                  aria-expanded={showVersions}
                  title={
                    showVersions
                      ? t('library.page.trackRow.hideVersions', {
                          defaultValue: 'Hide the versions',
                        })
                      : t('library.page.trackRow.showVersions', {
                          defaultValue:
                            'Show every file of this track — play, check, edit or delete each one',
                        })
                  }
                  onClick={() => setShowVersions((open) => !open)}
                >
                  {t('library.page.trackRow.versionsCount', {
                    n: track.file_count,
                    defaultValue: '{{n}} versions',
                  })}{' '}
                  {showVersions ? '▴' : '▾'}
                </button>
              ) : null}
              <QueueStatusBadge status={queueStatus} />
            </span>
          </td>
        );
      case 'disc':
        return (
          <td
            data-column="disc"
            data-label={TRACK_TABLE_COLUMN_LABELS.disc}
            key="disc"
            className={styles.colDisc}
            style={widthStyle('disc')}
          >
            {track.disc_number ?? '—'}
          </td>
        );
      case 'artists':
        return (
          <td
            data-column="artists"
            data-label={TRACK_TABLE_COLUMN_LABELS.artists}
            key="artists"
            style={widthStyle('artists')}
          >
            {track.artists.map((a, i) => (
              <Fragment key={a.id}>
                {i > 0 ? ', ' : null}
                <TrackArtistLink
                  artist={a}
                  currentArtistId={currentArtistId}
                  currentArtistName={currentArtistName}
                  onOpenArtist={onOpenArtist}
                />
              </Fragment>
            ))}
          </td>
        );
      case 'duration':
        return (
          <td
            data-column="duration"
            data-label={TRACK_TABLE_COLUMN_LABELS.duration}
            key="duration"
            className={styles.colDuration}
            style={widthStyle('duration')}
          >
            {formatDuration(track.duration)}
          </td>
        );
      case 'bpm':
        return (
          <td
            data-column="bpm"
            data-label={TRACK_TABLE_COLUMN_LABELS.bpm}
            key="bpm"
            className={styles.colBpm}
            style={widthStyle('bpm')}
          >
            {track.bpm ?? '—'}
          </td>
        );
      case 'match':
        return (
          <td
            data-column="match"
            data-label={TRACK_TABLE_COLUMN_LABELS.match}
            key="match"
            style={widthStyle('match')}
          >
            {matchServices.length > 0 ? (
              <MatchChips
                entityType="track"
                entityName={`${track.artists.map((a) => a.name).join(' ')} ${track.title ?? ''}`.trim()}
                services={matchServices}
                abbreviated
                showAll={showAllProviders}
              />
            ) : (
              <span className={styles.muted}>—</span>
            )}
          </td>
        );
      case 'media_server':
        return (
          <td
            data-column="media_server"
            data-label={TRACK_TABLE_COLUMN_LABELS.media_server}
            key="media_server"
            className={styles.mediaServerCell}
            style={widthStyle('media_server')}
          >
            {track.media_server_sources?.length ? (
              <MediaServerRecognitionBadges
                sources={track.media_server_sources}
                variant="compact"
              />
            ) : (
              <span className={styles.muted}>—</span>
            )}
          </td>
        );
      case 'quality': {
        return (
          <td
            data-column="quality"
            data-label={TRACK_TABLE_COLUMN_LABELS.quality}
            key="quality"
            className={styles.qualityText}
            style={widthStyle('quality')}
          >
            {/* The measured quality of a file that is not there any more is not
                this row's quality — it is history, and the detail modal is
                where history belongs. Leaving it in the column made a missing
                track read as a present one at a glance, which is exactly how
                the missing state stayed invisible. Same for the size cell. */}
            <QualityDisplay file={missing ? null : track.file} />
          </td>
        );
      }
      case 'profile': {
        const label = profileName ? profileLabel(profileName, track.quality_profile_source) : null;
        return (
          <td
            data-column="profile"
            data-label={TRACK_TABLE_COLUMN_LABELS.profile}
            key="profile"
            className={styles.profileCell}
            style={widthStyle('profile')}
          >
            {label ? (
              <span
                className={`${styles.qualityProfileBadge} ${
                  track.quality_issue === 'format_not_targeted'
                    ? styles.qpUnknown
                    : track.meets_profile === false
                      ? styles.qpBelow
                      : track.upgrade_candidate === true
                        ? styles.qpUpgrade
                        : track.meets_profile === null && track.file
                          ? styles.qpUnknown
                          : styles.qpDefault
                }`}
                title={
                  track.quality_issue === 'format_not_targeted'
                    ? t('library.page.trackRow.qualityFormatNotTargeted', {
                        label,
                        defaultValue: 'Quality profile: {{label}} · Format not targeted',
                      })
                    : track.meets_profile === false
                      ? t('library.page.trackRow.qualityBelowProfile', {
                          label,
                          defaultValue: 'Quality profile: {{label}} · Below profile',
                        })
                      : track.upgrade_candidate === true
                        ? t('library.page.trackRow.qualityUpgradeCandidate', {
                            label,
                            defaultValue:
                              'Quality profile: {{label}} · Upgrade candidate available',
                          })
                        : track.meets_profile === null && track.file
                          ? t('library.page.trackRow.qualityUnknown', {
                              label,
                              defaultValue:
                                'Quality profile: {{label}} · Quality unknown - scan to evaluate',
                            })
                          : t('library.page.trackRow.qualityMeetsProfile', {
                              label,
                              defaultValue: 'Quality profile: {{label}} · Meets profile',
                            })
                }
              >
                <SvgIcon name="star" />
                {label}
              </span>
            ) : (
              <span className={styles.muted}>—</span>
            )}
          </td>
        );
      }
      case 'features':
        return (
          <td
            data-column="features"
            data-label={TRACK_TABLE_COLUMN_LABELS.features}
            key="features"
            style={widthStyle('features')}
          >
            {!missing && track.file ? (
              <span className={styles.featuresDisplay}>
                <TrackReplayGainBadge track={track} />
                <TrackLyricsBadge track={track} onOpenLyrics={() => setDetailTab('lyrics')} />
              </span>
            ) : (
              <span className={styles.muted}>—</span>
            )}
          </td>
        );
      case 'metadata':
        return (
          <td
            data-column="metadata"
            data-label={TRACK_TABLE_COLUMN_LABELS.metadata}
            key="metadata"
            style={widthStyle('metadata')}
          >
            {track.id && !missing ? (
              <TrackMetadataGapsCell track={track} onOpenTags={() => setDetailTab('tags')} />
            ) : (
              <span className={styles.muted}>—</span>
            )}
          </td>
        );
      case 'acoustid':
        return (
          <td
            data-column="acoustid"
            data-label={TRACK_TABLE_COLUMN_LABELS.acoustid}
            key="acoustid"
            style={widthStyle('acoustid')}
          >
            {missing ? (
              <span className={styles.muted}>—</span>
            ) : (
              <TrackCheckBadge file={track.file} />
            )}
          </td>
        );
      case 'file_path':
        return (
          <td
            data-column="file_path"
            data-label={TRACK_TABLE_COLUMN_LABELS.file_path}
            key="file_path"
            className={styles.filePathCell}
            style={widthStyle('file_path')}
            title={track.file?.path ?? undefined}
          >
            {track.file?.playlists?.length || wouldRename ? (
              <div className={styles.fileVersionBadges}>
                {track.file?.playlists?.map((name) => (
                  <span
                    key={name}
                    className={styles.fileRoleBadge}
                    title={t('library.page.trackRow.savedForPlaylist', {
                      defaultValue: 'Saved for this playlist',
                    })}
                  >
                    {t('library.page.trackRow.playlistName', {
                      name,
                      defaultValue: 'Playlist: {{name}}',
                    })}
                  </span>
                ))}
                {wouldRename ? (
                  <span
                    className={styles.albumRenameBadge}
                    title={t('library.page.trackRow.toRenameHint', {
                      defaultValue:
                        'This file is not where your naming template puts it. Preview Rename / Organize on the album shows where it goes.',
                    })}
                  >
                    {t('library.page.trackRow.toRename', { defaultValue: 'To rename' })}
                  </span>
                ) : null}
              </div>
            ) : null}
            <FilePathCellBody path={track.file?.path} display={track.file?.display_path} />
          </td>
        );
      case 'file_size':
        return (
          <td
            data-column="file_size"
            data-label={TRACK_TABLE_COLUMN_LABELS.file_size}
            key="file_size"
            className={styles.fileSizeCell}
            style={widthStyle('file_size')}
          >
            {missing || track.file?.size == null ? (
              <span className={styles.muted}>—</span>
            ) : (
              formatFileSize(track.file.size)
            )}
          </td>
        );
      case 'play':
        return (
          <td
            data-column="play"
            data-label={TRACK_TABLE_COLUMN_LABELS.play}
            key="play"
            className={styles.colPlay}
            style={widthStyle('play')}
          >
            <TrackPlayButton
              track={track}
              albumTitle={albumTitle}
              albumImageUrl={albumImageUrl}
              artistName={track.artists.map((a) => a.name).join(', ')}
            />
          </td>
        );
      default:
        return null;
    }
  };

  if (version) {
    return (
      <tr className={styles.versionRow}>
        <td className={styles.colCheckbox} />
        <td className={styles.colMonitor} />
        <td className={styles.colNum} />
        {columnOrder.map(renderBodyCell)}
        <td className={styles.trackActions}>
          {entityBase.albumId && track.file ? (
            <TrackFileDeleteButton
              albumId={entityBase.albumId}
              fileId={track.file.file_id}
              compact
              onDone={() => undefined}
            />
          ) : null}
          <TrackDetailButton
            track={track}
            fileId={track.file?.file_id}
            albumId={entityBase.albumId}
            albumTitle={albumTitle}
            openTab={detailTab}
            onOpenTab={setDetailTab}
            onClose={() => setDetailTab(null)}
          />
        </td>
      </tr>
    );
  }

  return (
    <>
      <tr className={missing ? styles.missingRow : styles.staticRow}>
        <td className={styles.colCheckbox}>
          {onToggleSelect ? (
            <input
              type="checkbox"
              checked={selected}
              aria-label={t('library.page.trackRow.selectTrack', {
                label,
                defaultValue: 'Select {{label}}',
              })}
              onChange={onToggleSelect}
            />
          ) : null}
        </td>
        <td className={styles.colMonitor}>
          <MonitorToggle
            entity="tracks"
            id={track.id}
            monitored={track.monitored}
            owned={!missing}
            albumId={entityBase.albumId}
            trackNumber={track.track_number ?? undefined}
            discNumber={track.disc_number ?? undefined}
            title={track.title ?? undefined}
          />
        </td>
        <td className={styles.colNum}>{track.track_number ?? '—'}</td>
        {columnOrder.map(renderBodyCell)}
        <td className={styles.trackActions}>
          <IconActionButton
            icon="automatic"
            title={t('library.page.trackRow.automaticSearchHint', {
              defaultValue: 'Automatic Search — search missing/upgradable for this track',
            })}
            requiresWish
            requiresDownload="search"
            disabled={!track.id}
            onClick={() => onAction(`Search: ${label} (${albumTitle})`, entity)}
          />
          <IconActionButton
            icon="interactive"
            title={t('library.page.trackRow.interactiveSearchHint', {
              defaultValue: 'Interactive Search — pick the source yourself',
            })}
            requiresWish
            requiresDownload="grab"
            disabled={!track.id}
            onClick={() => onAction(`Interactive Search: ${label} (${albumTitle})`, entity)}
          />
          {addToPlaylist ? (
            <AddToPlaylistButton
              track={playlistTrack(track, albumTitle)}
              className={styles.iconAction}
            />
          ) : null}
          <OwnedTrackMoreMenu
            track={track}
            albumId={entityBase.albumId}
            albumTitle={albumTitle}
            artistName={track.artists.map((a) => a.name).join(', ')}
            slotKeeper={slotKeeper}
          />
          {track.id ? (
            <TrackDetailButton
              track={track}
              albumId={entityBase.albumId}
              albumTitle={albumTitle}
              openTab={detailTab}
              onOpenTab={setDetailTab}
              onClose={() => setDetailTab(null)}
              showButton={!editViaTitle}
            />
          ) : null}
        </td>
      </tr>
      {showVersions && track.id ? <TrackVersionRows rowProps={props} /> : null}
    </>
  );
}

/** The rows a track's "N versions" label expands into: every file shown as
 *  the track itself, so each can be played, checked, edited or deleted. */
function TrackVersionRows({ rowProps }: { rowProps: TrackRowProps }) {
  const { t } = useTranslation();
  const trackId = rowProps.track.id as number;
  const query = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'track-versions', trackId],
    queryFn: () => fetchLibraryV2TrackVersions(trackId),
  });
  if (!query.data) {
    const span = rowProps.columnOrder.filter((key) => rowProps.columns[key]).length + 4;
    return (
      <tr className={styles.versionRow}>
        <td colSpan={span}>
          {query.isError ? (
            <QueryFailure
              error={query.error}
              fallback={t('library.page.trackVersionRows.loadFailed', {
                defaultValue: 'Could not load the versions.',
              })}
              retry={() => void query.refetch()}
            />
          ) : (
            <span className={styles.inlineLoading}>
              {t('library.page.trackVersionRows.loading', {
                defaultValue: 'Loading versions…',
              })}
            </span>
          )}
        </td>
      </tr>
    );
  }
  return (
    <>
      {query.data.map((file, i) => (
        <TrackRow
          key={file.file?.file_id ?? i}
          {...rowProps}
          track={file}
          version
          selected={false}
          onToggleSelect={undefined}
        />
      ))}
    </>
  );
}

/** A version row's title: what the file is to the track, and the switch. */
function TrackVersionLabel({ track }: { track: LibraryV2Track }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const file = track.file;
  const primary = useMutation({
    mutationFn: () => setLibraryV2PrimaryTrackFile(track.id as number, file?.file_id as number),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY }),
    onError: (error) =>
      window.showToast?.(
        mutationErrorMessage(
          error,
          t('library.page.trackVersionLabel.primaryChangeFailed', {
            defaultValue: 'Primary file could not be changed',
          }),
        ),
        'error',
      ),
  });
  if (!file) return null;
  return (
    <span className={styles.fileVersionBadges}>
      <span className={styles.fileRoleBadge} data-role={file.file_role ?? 'master'}>
        {file.file_role ?? 'master'}
      </span>
      {file.is_primary ? (
        <span className={styles.filePrimaryBadge}>
          {file.primary_manual
            ? t('library.page.trackVersionLabel.primaryManual', {
                defaultValue: 'primary · manual',
              })
            : t('library.page.trackVersionLabel.primary', { defaultValue: 'primary' })}
        </span>
      ) : file.file_state === 'active' && canWrite ? (
        <button
          type="button"
          className={styles.fileMakePrimary}
          disabled={primary.isPending}
          title={t('library.page.trackVersionLabel.makePrimaryHint', {
            defaultValue: 'Use this file for playback, the quality profile and the track editor',
          })}
          onClick={() => primary.mutate()}
        >
          {t('library.page.trackVersionLabel.makePrimary', { defaultValue: 'Make primary' })}
        </button>
      ) : null}
      <InlineFileStatus status={track.file_status} />
    </span>
  );
}

/** H1: reuses the Legacy player as-is via the shell bridge (`playLibraryTrack`)
 *  instead of building a new player — library-v2 and Legacy share one
 *  `window`/media bar, so this is the same call Legacy's own row play button
 *  makes. Opt-in column (§36), disabled when there's no file to play. */
export function TrackPlayButton({
  track,
  albumTitle,
  albumImageUrl,
  artistName,
}: {
  track: LibraryV2Track;
  albumTitle: string;
  albumImageUrl?: string | null;
  artistName: string;
}) {
  const { t } = useTranslation();
  const trackId = track.id;
  const filePath = track.file?.path ?? null;
  const canPlay = trackId != null && filePath != null;
  return (
    <IconActionButton
      icon="play"
      title={
        canPlay
          ? t('library.page.trackPlayButton.play', { defaultValue: 'Play track' })
          : t('library.page.trackPlayButton.noFile', { defaultValue: 'No file available' })
      }
      disabled={!canPlay}
      onClick={() => {
        if (trackId == null || filePath == null) return;
        void getShellBridge()?.playLibraryTrack(
          {
            id: track.server_track_id ?? track.legacy_track_id ?? null,
            lib2_track_id: trackId,
            legacy_track_id: track.legacy_track_id ?? null,
            server_track_id: track.server_track_id ?? null,
            title: track.title ?? 'Unknown Track',
            file_path: filePath,
            bitrate: track.file?.bitrate ?? null,
            artist_id: null,
            // iss29-B08: the V2 artist, so the player's "Go to artist" can
            // route back into this page instead of staying disabled.
            lib2_artist_id:
              track.artists?.find((a) => a.role === 'primary')?.id ??
              track.artists?.[0]?.id ??
              null,
            // Legacy ids, and library-v2 only holds lib2 ones. Feeding a lib2
            // album id into a legacy slot is the H-14 confusion; the player
            // gets the display strings below instead.
            album_id: null,
            // the player used to take its cover from the title+artist
            // re-resolve, which this v2 row no longer runs (review 5 R5-L-1)
            _stats_image: albumImageUrl ?? null,
          },
          albumTitle,
          artistName,
        );
      }}
    />
  );
}

/** Pages of 100 track-files the artist play button will pull before it stops.
 *  A queue is something you listen to, not an export. */
const ARTIST_PLAY_MAX_PAGES = 10;

/** Play a whole album, the same way TrackPlayButton plays one row: through the
 *  shared Legacy player, not a second one.
 *
 *  The tracks are fetched on click rather than held: an artist page renders
 *  every album block, and pre-loading each one's tracklist to grey out a button
 *  would be dozens of requests for a button most visits never press. The album
 *  summary already says whether anything is playable (`tracks_present`). */
export function AlbumPlayButton({
  albumId,
  albumTitle,
  artistName,
  tracksPresent,
}: {
  albumId: number;
  albumTitle: string;
  artistName: string;
  tracksPresent: number;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [pending, setPending] = useState(false);
  const canPlay = tracksPresent > 0;
  return (
    <IconActionButton
      icon="play"
      title={
        canPlay
          ? t('library.page.albumPlayButton.playAlbum', {
              album: albumTitle,
              defaultValue: 'Play {{album}}',
            })
          : t('library.page.albumPlayButton.noFiles', {
              defaultValue: 'No files in the library for this release',
            })
      }
      disabled={!canPlay || pending}
      onClick={() => {
        if (!canPlay || pending) return;
        setPending(true);
        void (async () => {
          try {
            const album = await queryClient.fetchQuery(libraryV2AlbumQueryOptions(albumId));
            const rows = queueableRows(albumQueueRows(album, artistName));
            if (!rows.length) {
              window.showToast?.(
                t('library.page.albumPlayButton.nothingOnDisk', {
                  defaultValue: 'Nothing on this release is on disk yet',
                }),
                'info',
              );
              return;
            }
            await window.playTrackList?.(
              rows,
              albumTitle ||
                t('library.page.albumPlayButton.albumFallback', { defaultValue: 'Album' }),
            );
          } catch (error) {
            window.showToast?.(
              mutationErrorMessage(
                error,
                t('library.page.albumPlayButton.playFailed', {
                  album: albumTitle,
                  defaultValue: 'Could not play {{album}}',
                }),
              ),
              'error',
            );
          } finally {
            setPending(false);
          }
        })();
      }}
    />
  );
}

/** Play everything the artist owns, album by album.
 *
 *  Reads a flat, credit-scoped file list rather than walking each album: one
 *  request instead of one per release, and it covers the releases the artist
 *  only guests on the same way the page above does. It is paginated, so this
 *  caps at the first pages — a queue is something you listen to, not an
 *  export, and an unbounded fetch on a 900-album artist would stall the click. */
export function ArtistPlayButton({
  artistId,
  artistName,
  primary = false,
}: {
  artistId: number;
  artistName: string;
  primary?: boolean;
}) {
  const { t } = useTranslation();
  const [pending, setPending] = useState(false);
  return (
    <ActionButton
      icon="play"
      primary={primary}
      label={
        pending
          ? t('library.page.artistPlayButton.loading', { defaultValue: 'Loading…' })
          : t('library.page.artistPlayButton.play', { defaultValue: 'Play' })
      }
      title={t('library.page.artistPlayButton.playAll', {
        artist: artistName,
        defaultValue: 'Play everything by {{artist}}',
      })}
      busy={pending}
      // Playing is not a write: a read-only profile may listen to the library.
      requiresWrite={false}
      onClick={() => {
        if (pending) return;
        setPending(true);
        void (async () => {
          try {
            const collected: Awaited<
              ReturnType<typeof fetchLibraryV2ArtistPlaybackFiles>
            >['files'] = [];
            for (let page = 1; page <= ARTIST_PLAY_MAX_PAGES; page += 1) {
              const batch = await fetchLibraryV2ArtistPlaybackFiles(artistId, { page, limit: 100 });
              collected.push(...batch.files);
              if (page >= (batch.pagination?.total_pages ?? 1)) break;
            }
            const rows = queueableRows(artistQueueRows(collected, artistName));
            if (!rows.length) {
              window.showToast?.(
                t('library.page.artistPlayButton.nothingOnDisk', {
                  artist: artistName,
                  defaultValue: 'Nothing by {{artist}} is on disk yet',
                }),
                'info',
              );
              return;
            }
            await window.playTrackList?.(rows, artistName);
          } catch (error) {
            window.showToast?.(
              mutationErrorMessage(
                error,
                t('library.page.artistPlayButton.playFailed', {
                  artist: artistName,
                  defaultValue: 'Could not play {{artist}}',
                }),
              ),
              'error',
            );
          } finally {
            setPending(false);
          }
        })();
      }}
    />
  );
}

/** RG badge (deep-dive B3): always rendered — green when present, grey when
 *  missing and clickable to analyze + write it on the spot. Replaces the
 *  separate ReplayGain action button; a `mutation.isError` note surfaces
 *  inline instead of a silent failed icon. */
export function TrackReplayGainBadge({ track }: { track: LibraryV2Track }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const hasRg = Boolean(track.file?.has_replaygain);
  const mutation = useMutation({
    mutationFn: () => analyzeLibraryV2TrackReplayGain(track.id as number),
    onSuccess: (gainDb) => {
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      const gainStr = gainDb != null ? ` (${gainDb > 0 ? '+' : ''}${gainDb.toFixed(1)} dB)` : '';
      window.showToast?.(
        t('library.page.trackReplayGainBadge.analyzedToast', {
          gain: gainStr,
          defaultValue: 'ReplayGain analyzed and written{{gain}}.',
        }),
        'success',
      );
    },
    onError: (error) => {
      window.showToast?.(
        mutationErrorMessage(
          error,
          t('library.page.trackReplayGainBadge.analysisFailed', {
            defaultValue: 'ReplayGain analysis failed',
          }),
        ),
        'error',
      );
    },
  });
  if (hasRg) {
    return (
      <span
        className={`${styles.featureTag} ${styles.featureRg}`}
        title={t('library.page.trackReplayGainBadge.writtenHint', {
          defaultValue: 'ReplayGain is written to this track',
        })}
      >
        RG
      </span>
    );
  }
  // #2210: a member sees that it's missing, with nothing to run
  if (!canWrite) {
    return (
      <span
        className={`${styles.featureTag} ${styles.featureMissing}`}
        title={t('library.page.trackReplayGainBadge.missingHint', {
          defaultValue: 'No ReplayGain in this track',
        })}
      >
        RG
      </span>
    );
  }
  return (
    <button
      type="button"
      className={`${styles.featureTag} ${styles.featureMissing}`}
      disabled={mutation.isPending || !track.id}
      title={
        mutation.isError
          ? mutationErrorMessage(
              mutation.error,
              t('library.page.trackReplayGainBadge.analysisFailed', {
                defaultValue: 'ReplayGain analysis failed',
              }),
            )
          : t('library.page.trackReplayGainBadge.analyzeHint', {
              defaultValue: 'Analyze + write ReplayGain for this track',
            })
      }
      onClick={(e) => {
        e.stopPropagation();
        if (canWrite) mutation.mutate();
      }}
    >
      {mutation.isPending ? '…' : 'RG'}
    </button>
  );
}

/** LR badge (deep-dive B3): green + present opens the Lyrics tab of the track
 *  detail modal; grey + missing fetches lyrics from LRClib on the spot. */
export function TrackLyricsBadge({
  track,
  onOpenLyrics,
}: {
  track: LibraryV2Track;
  onOpenLyrics: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const hasLyrics = Boolean(track.file?.has_lyrics);
  const mutation = useMutation({
    mutationFn: () => fetchLibraryV2TrackLyrics(track.id as number),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      window.showToast?.(
        t('library.page.trackLyricsBadge.fetchedToast', {
          defaultValue: 'Lyrics fetched and embedded.',
        }),
        'success',
      );
    },
    onError: (error) => {
      window.showToast?.(
        mutationErrorMessage(
          error,
          t('library.page.trackLyricsBadge.fetchFailed', { defaultValue: 'Lyrics fetch failed' }),
        ),
        'error',
      );
    },
  });
  if (hasLyrics) {
    return (
      <button
        type="button"
        className={`${styles.featureTag} ${styles.featureLr}`}
        title={t('library.page.trackLyricsBadge.embeddedHint', {
          defaultValue: 'Lyrics are embedded in this track — click to view',
        })}
        onClick={(e) => {
          e.stopPropagation();
          onOpenLyrics();
        }}
      >
        LR
      </button>
    );
  }
  if (!canWrite) {
    return (
      <span
        className={`${styles.featureTag} ${styles.featureMissing}`}
        title={t('library.page.trackLyricsBadge.missingHint', {
          defaultValue: 'No lyrics in this track',
        })}
      >
        LR
      </span>
    );
  }
  return (
    <button
      type="button"
      className={`${styles.featureTag} ${styles.featureMissing}`}
      disabled={mutation.isPending || !track.id}
      title={
        mutation.isError
          ? mutationErrorMessage(
              mutation.error,
              t('library.page.trackLyricsBadge.fetchFailed', {
                defaultValue: 'Lyrics fetch failed',
              }),
            )
          : t('library.page.trackLyricsBadge.fetchHint', {
              defaultValue: 'Fetch lyrics from LRClib for this track',
            })
      }
      onClick={(e) => {
        e.stopPropagation();
        if (canWrite) mutation.mutate();
      }}
    >
      {mutation.isPending ? '…' : 'LR'}
    </button>
  );
}

/** Legacy parity: present/missing indicator that sits inline after the title. */
/** #2144: plexamp's flame for an album's most played tracks (last.fm plays,
 *  ranked inside the album by the server; listenbrainz listens when last.fm
 *  knows too little). */
export function PopularMark({ source }: { source?: 'lastfm' | 'listenbrainz' | null }) {
  const text = i18nT('library.page.popularMark.label', {
    source: source === 'listenbrainz' ? 'ListenBrainz' : 'Last.fm',
    defaultValue: 'Popular: one of the most played tracks on this album ({{source}})',
  });
  return (
    <span className={styles.popularMark} role="img" aria-label={text} title={text}>
      <LineIcon name="flame" size={13} />
    </span>
  );
}

function InlineFileStatus({
  status,
  linkedFrom,
}: {
  status: LibraryV2Track['file_status'];
  linkedFrom?: LibraryV2Track['linked_from'];
}) {
  const { t } = useTranslation();
  const linkedAlbum =
    linkedFrom?.album_title ??
    t('library.page.inlineFileStatus.anotherRelease', { defaultValue: 'another release' });
  // §49.6(c): the row has no file of its own, but the same recording sits on
  // disk under another release. Naming that release is the whole point — the
  // user has to know where the audio is before deleting or replacing it.
  if (status === 'linked' && linkedFrom)
    return (
      <span
        className={styles.inlineDuplicate}
        title={t('library.page.inlineFileStatus.linkedHint', {
          album: linkedAlbum,
          path: linkedFrom.path,
          defaultValue: 'Same recording as “{{album}}”. One file: {{path}}',
        })}
      >
        {t('library.page.inlineFileStatus.onRelease', {
          album: linkedAlbum,
          defaultValue: 'on “{{album}}”',
        })}
      </span>
    );
  if (status === 'duplicate_single')
    return (
      <span className={styles.inlineDuplicate}>
        {t('library.page.inlineFileStatus.alsoOnAlbum', { defaultValue: 'also on album' })}
      </span>
    );
  if (status === 'missing_suspected')
    return (
      <span
        className={styles.inlineMissingSuspected}
        title={t('library.page.inlineFileStatus.checkingMissingHint', {
          defaultValue:
            'The file was absent during one healthy storage scan. A second scan is required before it is treated as missing.',
        })}
      >
        {t('library.page.inlineFileStatus.checkingMissing', { defaultValue: 'checking missing' })}
      </span>
    );
  return null;
}

/** §73/I6: live download-queue badge for one track row. Active-only —
 *  renders nothing once the track has no in-flight entry, matching the
 *  existing quality/verification badges that already cover completed and
 *  failed outcomes. */
const QUEUE_STATUS_LABELS: Record<LibraryV2QueueStatusEntry['status'], string> = {
  queued: i18nT('library.page.queueStatusBadge.queued', { defaultValue: 'Queued' }),
  searching: i18nT('library.page.queueStatusBadge.searching', { defaultValue: 'Searching' }),
  downloading: i18nT('library.page.queueStatusBadge.downloading', { defaultValue: 'Downloading' }),
  processing: i18nT('library.page.queueStatusBadge.processing', { defaultValue: 'Processing' }),
};

/** Pipeline order, so a mixed album reads "1 downloading · 3 queued" the same
 *  way every time instead of in whatever order the buckets happened to fill. */
const QUEUE_STATUS_ORDER: LibraryV2QueueStatusEntry['status'][] = [
  'downloading',
  'processing',
  'searching',
  'queued',
];

function QueueStatusBadge({ status }: { status: LibraryV2QueueStatusEntry | undefined }) {
  if (!status) return null;
  const label = QUEUE_STATUS_LABELS[status.status];
  const downloading = status.status === 'downloading';
  const text = downloading ? `${label} ${status.progress_pct}%` : label;
  return (
    <span className={styles.queueStatusBadge} title={text}>
      <SvgIcon name="download" />
      {text}
      {/* Only the downloading bucket has a percentage that means anything —
          'queued' is always 0 and 'processing' is a flat 95, so a bar there
          would animate to nothing and read as progress that isn't. */}
      {downloading ? (
        <span
          className={styles.queueStatusBar}
          role="progressbar"
          aria-valuenow={status.progress_pct}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <span
            className={styles.queueStatusBarFill}
            style={{ width: `${Math.min(100, Math.max(0, status.progress_pct))}%` }}
          />
        </span>
      ) : null}
    </span>
  );
}

/** One live-activity pill, shared by the album row and the artist header. Names every bucket it
 *  actually has rather than calling all of them "downloading": an album can be searching for one
 *  track while three others wait, and those are different problems to the person reading the row.
 *  Each segment is its own element so the pill can wrap instead of running off the side — four
 *  segments measure 316 px, which does not fit a 390 px phone on one line. */
function QueuePill({
  counts,
  progressPct,
  title,
}: {
  counts: Partial<Record<LibraryV2QueueStatusEntry['status'], number>>;
  progressPct: number;
  title: string;
}) {
  const parts = QUEUE_STATUS_ORDER.filter((kind) => (counts[kind] ?? 0) > 0).map(
    (kind) => `${counts[kind]} ${QUEUE_STATUS_LABELS[kind].toLowerCase()}`,
  );
  if (parts.length === 0) return null;

  // Amber says "in flight", green says "bytes are moving" — a queue parked
  // behind a busy client should not read as progress.
  const moving = (counts.downloading ?? 0) > 0;
  const clamped = Math.min(100, Math.max(0, progressPct));

  return (
    <span
      className={styles.queueStatusPill}
      data-moving={moving ? 'true' : undefined}
      title={title}
    >
      <SvgIcon name="download" />
      {parts.map((part, index) => (
        <span key={part} className={styles.queuePillPart}>
          {part}
          {/* The separator is a child of the segment it FOLLOWS, so a wrapped
              line can never open with a stray "·". A CSS sibling rule cannot
              do this reliably — the progress bar below is a sibling span too,
              so :last-of-type would leave a dot on the final segment. */}
          {index < parts.length - 1 ? <span className={styles.queuePillSep}>·</span> : null}
        </span>
      ))}
      {moving ? (
        <span
          className={styles.queueStatusBar}
          role="progressbar"
          aria-valuenow={clamped}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <span className={styles.queueStatusBarFill} style={{ width: `${clamped}%` }} />
        </span>
      ) : null}
    </span>
  );
}

/** Artist-wide activity, in the detail header's facts row. Without it the only sign that anything
 *  is happening lives on an album row, and album rows collapse — so an artist with a full queue
 *  behind a closed release looked completely idle. Built from the `tracks` map the header already
 *  polls, so it costs no extra request. */
function ArtistQueueSummary({ tracks }: { tracks: Record<number, LibraryV2QueueStatusEntry> }) {
  const { t } = useTranslation();
  const entries = Object.values(tracks);
  if (entries.length === 0) return null;

  const counts = entries.reduce<Partial<Record<LibraryV2QueueStatusEntry['status'], number>>>(
    (acc, entry) => {
      acc[entry.status] = (acc[entry.status] ?? 0) + 1;
      return acc;
    },
    {},
  );
  const progress = Math.round(
    entries.reduce((sum, entry) => sum + entry.progress_pct, 0) / entries.length,
  );

  return (
    <QueuePill
      counts={counts}
      progressPct={progress}
      title={t('library.page.artistQueueSummary.title', {
        n: entries.length,
        defaultValue: "{{n}} track(s) in this artist's download pipeline",
      })}
    />
  );
}

function AlbumQueuePill({ rollup }: { rollup: LibraryV2QueueStatusAlbum | undefined }) {
  const { t } = useTranslation();
  if (!rollup || rollup.active <= 0) return null;
  return (
    <QueuePill
      counts={rollup}
      progressPct={rollup.progress_pct}
      title={t('library.page.albumQueuePill.title', {
        percent: rollup.progress_pct,
        active: rollup.active,
        defaultValue: '{{percent}}% across {{active}} active track(s)',
      })}
    />
  );
}

/** Per-track details behind one button, opening on the Overview (source, quality profile,
 *  recent activity). Keeps the row from getting an icon per action. ``openTab``/``onOpenTab``
 *  are lifted to the row so the LR badge (B3) can jump straight to the Lyrics tab of the SAME
 *  modal instead of opening a second one. */
function TrackDetailButton({
  track,
  fileId,
  albumId,
  albumTitle,
  openTab,
  onOpenTab,
  onClose,
  showButton = true,
}: {
  track: LibraryV2Track;
  /** A version row's file: the editor reads and writes that file's tags. */
  fileId?: number;
  albumId?: number;
  albumTitle: string;
  openTab: TrackDetailTab | null;
  onOpenTab: (tab: TrackDetailTab) => void;
  onClose: () => void;
  showButton?: boolean;
}) {
  const { t } = useTranslation();
  const canWrite = useLibraryV2CanWrite();
  if (!track.id) return null;
  return (
    <>
      {showButton ? (
        <IconActionButton
          icon={canWrite ? 'edit' : 'info'}
          title={
            canWrite
              ? t('library.page.trackDetailButton.editTitle', {
                  defaultValue: 'Edit track — overview, metadata & tags, lyrics and history',
                })
              : t('library.page.trackDetailButton.detailsTitle', {
                  defaultValue: 'Track details — overview, metadata & tags, lyrics and history',
                })
          }
          onClick={() => onOpenTab('overview')}
        />
      ) : null}
      {openTab ? (
        <TrackDetailModal
          key={openTab}
          track={track}
          fileId={fileId}
          albumId={albumId}
          albumTitle={albumTitle}
          initialTab={openTab}
          onClose={onClose}
        />
      ) : null}
    </>
  );
}

type TrackDetailTab = 'overview' | 'history' | 'tags' | 'lyrics';

const TRACK_DETAIL_TAB_LABELS: Record<TrackDetailTab, string> = {
  overview: i18nT('library.page.trackDetailModal.tabOverview', { defaultValue: 'Overview' }),
  history: i18nT('library.page.trackDetailModal.tabHistory', { defaultValue: 'History' }),
  tags: i18nT('library.page.trackDetailModal.tabTags', { defaultValue: 'Metadata & Tags' }),
  lyrics: i18nT('library.page.trackDetailModal.tabLyrics', { defaultValue: 'Lyrics' }),
};

function TrackDetailModal({
  track,
  fileId,
  albumId,
  albumTitle,
  initialTab = 'overview',
  onClose,
}: {
  track: LibraryV2Track;
  fileId?: number;
  albumId?: number;
  albumTitle: string;
  initialTab?: TrackDetailTab;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [tab, setTab] = useState<TrackDetailTab>(initialTab);
  // #2210: a member reads the track; editing it is the admin's
  const canWrite = useLibraryV2CanWrite();
  const trackId = track.id as number; // TrackDetailButton only renders when track.id is set
  // Tags + Lyrics share one live file read; fetch once, lazily, on first visit
  // to either tab (avoids a mutagen file read for every track detail open).
  const fileTagsQuery = useQuery(
    libraryV2TrackFileTagsQueryOptions(trackId, tab === 'tags' || tab === 'lyrics', fileId),
  );
  const versionNote =
    fileId != null
      ? ` · ${t('library.page.trackDetailModal.versionNote', {
          format:
            (track.file?.format ?? '').toUpperCase() ||
            t('library.page.trackDetailModal.thisFormat', { defaultValue: 'this' }),
          defaultValue: '{{format}} version',
        })}`
      : '';
  return (
    <ModalShell
      title={`${
        canWrite
          ? t('library.page.trackDetailModal.titleEdit', { defaultValue: 'Edit Track' })
          : t('library.page.trackDetailModal.titleTrack', { defaultValue: 'Track' })
      } — ${track.title ?? albumTitle}`}
      description={`${track.artists.map((artist) => artist.name).join(', ')} · ${albumTitle}${versionNote}`}
      className={styles.metadataEditorDialog}
      detail
      onClose={onClose}
    >
      <div className={styles.detailTabs}>
        {(['overview', 'history', 'tags', 'lyrics'] as const).map((tabId) => (
          <button
            key={tabId}
            type="button"
            className={`${styles.detailTab} ${tab === tabId ? styles.detailTabActive : ''}`}
            aria-pressed={tab === tabId}
            onClick={() => setTab(tabId)}
          >
            {TRACK_DETAIL_TAB_LABELS[tabId]}
          </button>
        ))}
        {/* the issue names this Library v2 track, which api/issues snapshots */}
        <button
          type="button"
          className={styles.detailTab}
          onClick={() => {
            onClose();
            window.showReportIssueModal?.(
              'track',
              trackId,
              track.title ?? '',
              track.artists.map((a) => a.name).join(', '),
              albumTitle,
            );
          }}
        >
          {t('library.page.trackDetailModal.reportProblem', { defaultValue: 'Report a Problem…' })}
        </button>
      </div>
      <div className={styles.tabBody}>
        {tab === 'overview' ? (
          <TrackOverviewPanel
            track={track}
            fileId={fileId}
            albumId={albumId}
            albumTitle={albumTitle}
            onClose={onClose}
            onShowHistory={() => setTab('history')}
          />
        ) : null}
        {tab === 'history' ? <TrackHistoryPanel trackId={trackId} /> : null}
        {tab === 'tags' ? (
          <div className={styles.trackTagsTab}>
            {/* the library's values are what a retag writes; the file's are
                what is in it now -- one page, so the two can be compared */}
            <section>
              <h4 className={styles.fileTagGroupTitle}>
                {canWrite
                  ? t('library.page.trackDetailModal.libraryMetadataWritten', {
                      defaultValue: 'Library metadata — written into the file',
                    })
                  : t('library.page.trackDetailModal.libraryMetadata', {
                      defaultValue: 'Library metadata',
                    })}
              </h4>
              {canWrite ? (
                <TrackMetadataForm track={track} onSaved={onClose} />
              ) : (
                <ReadOnlyFields
                  fields={[
                    [
                      t('library.page.trackMetadataForm.title', { defaultValue: 'Title' }),
                      track.title,
                    ],
                    [
                      t('library.page.trackMetadataForm.trackNumber', {
                        defaultValue: 'Track number',
                      }),
                      track.track_number,
                    ],
                    [
                      t('library.page.trackMetadataForm.discNumber', {
                        defaultValue: 'Disc number',
                      }),
                      track.disc_number,
                    ],
                    ['BPM', track.bpm],
                    [
                      t('library.page.trackDetailModal.fieldExplicit', {
                        defaultValue: 'Explicit',
                      }),
                      explicitText(track.explicit),
                    ],
                    [
                      t('library.page.trackMetadataForm.style', { defaultValue: 'Style' }),
                      track.style,
                    ],
                    [
                      t('library.page.trackMetadataForm.mood', { defaultValue: 'Mood' }),
                      track.mood,
                    ],
                  ]}
                />
              )}
            </section>
            <section>
              <h4 className={styles.fileTagGroupTitle}>
                {t('library.page.trackDetailModal.fileTagsNow', {
                  defaultValue: 'File tags — in the file now',
                })}
              </h4>
              <TrackTagsPanel query={fileTagsQuery} trackId={trackId} fileId={fileId} />
            </section>
          </div>
        ) : null}
        {tab === 'lyrics' ? <TrackLyricsPanel query={fileTagsQuery} trackId={trackId} /> : null}
      </div>
    </ModalShell>
  );
}

function TrackMetadataForm({ track, onSaved }: { track: LibraryV2Track; onSaved: () => void }) {
  const { t } = useTranslation();
  const { busy, error, save, writeToFiles, setWriteToFiles, autoLock, setAutoLock } =
    useOverrideSave('track', track.id, onSaved);
  const [title, setTitle] = useState(track.title ?? '');
  const [trackNumber, setTrackNumber] = useState(
    track.track_number === null ? '' : String(track.track_number),
  );
  const [discNumber, setDiscNumber] = useState(
    track.disc_number === null ? '' : String(track.disc_number),
  );
  const [bpm, setBpm] = useState(track.bpm === null ? '' : String(track.bpm));
  const [explicitFlag, setExplicitFlag] = useState<'' | 'yes' | 'no'>(
    track.explicit === true ? 'yes' : track.explicit === false ? 'no' : '',
  );
  const [style, setStyle] = useState(track.style ?? '');
  const [mood, setMood] = useState(track.mood ?? '');

  const { values, valid } = computeTrackEditValues(
    {
      title: track.title,
      track_number: track.track_number,
      disc_number: track.disc_number,
      bpm: track.bpm,
      explicit: track.explicit,
      style: track.style,
      mood: track.mood,
    },
    { title, trackNumber, discNumber, bpm, explicitFlag, style, mood },
  );
  const overrides = track.user_overrides ?? {};
  const resettable = [
    'title',
    'track_number',
    'disc_number',
    'bpm',
    'explicit',
    'style',
    'mood',
  ].filter((field) => field in overrides);

  return (
    <div className={`${styles.metadataEditGrid} ${styles.metadataEditCompact}`}>
      <EditInput
        id="lib2-track-title"
        label={t('library.page.trackMetadataForm.title', { defaultValue: 'Title' })}
        width="full"
        value={title}
        disabled={busy}
        onChange={setTitle}
      />
      <EditInput
        id="lib2-track-number"
        label={t('library.page.trackMetadataForm.trackNumber', { defaultValue: 'Track number' })}
        type="number"
        min={0}
        value={trackNumber}
        disabled={busy}
        onChange={setTrackNumber}
      />
      <EditInput
        id="lib2-track-disc"
        label={t('library.page.trackMetadataForm.discNumber', { defaultValue: 'Disc number' })}
        type="number"
        min={0}
        value={discNumber}
        disabled={busy}
        onChange={setDiscNumber}
      />
      <EditInput
        id="lib2-track-bpm"
        label="BPM"
        type="number"
        min={0}
        step="0.1"
        value={bpm}
        disabled={busy}
        onChange={setBpm}
      />
      <ExplicitSelect
        id="lib2-track-explicit"
        value={explicitFlag}
        disabled={busy}
        onChange={setExplicitFlag}
      />
      <EditInput
        id="lib2-track-style"
        label={t('library.page.trackMetadataForm.style', { defaultValue: 'Style' })}
        width="half"
        value={style}
        disabled={busy}
        onChange={setStyle}
      />
      <EditInput
        id="lib2-track-mood"
        label={t('library.page.trackMetadataForm.mood', { defaultValue: 'Mood' })}
        width="half"
        value={mood}
        disabled={busy}
        onChange={setMood}
      />
      <OverrideWriteOptions
        idPrefix="lib2-track"
        writeToFiles={writeToFiles}
        autoLock={autoLock}
        disabled={busy}
        onWriteToFiles={setWriteToFiles}
        onAutoLock={setAutoLock}
      />
      {error ? <div className={styles.searchError}>{error}</div> : null}
      <div className={styles.modalActions}>
        {track.id && track.file ? <TrackWriteTagsButton trackId={track.id} /> : null}
        {resettable.length > 0 ? (
          <button
            type="button"
            className={styles.btnGhost}
            disabled={busy}
            onClick={() => void save({}, resettable)}
          >
            {t('library.page.trackMetadataForm.restoreProviderValues', {
              defaultValue: 'Restore provider values',
            })}
          </button>
        ) : null}
        <button
          type="button"
          className={styles.btnPrimary}
          disabled={busy || !valid || Object.keys(values).length === 0}
          onClick={() => void save(values)}
        >
          {busy
            ? t('library.page.trackMetadataForm.saving', { defaultValue: 'Saving…' })
            : t('common.action.save', { defaultValue: 'Save' })}
        </button>
      </div>
      {track.id != null ? <HolidayFlag entity="track" id={track.id} disabled={busy} /> : null}
    </div>
  );
}

/** §18.2: write this track's library metadata into its file tags on demand
 *  (legacy `col-writetag` parity). Reuses the same bulk write endpoint +
 *  polling helper as RetagModal, scoped to a single track. */
function TrackWriteTagsButton({ trackId }: { trackId: number }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<string | null>(null);
  const mutation = useMutation({
    mutationFn: async () => {
      setMessage(t('library.page.trackWriteTagsButton.writing', { defaultValue: 'Writing tags…' }));
      const jobId = await writeLibraryV2Tags([trackId]);
      const jobError = await awaitBulkJob(queryClient, jobId);
      if (jobError) throw new Error(jobError);
    },
    onSuccess: () =>
      setMessage(
        t('library.page.trackWriteTagsButton.written', { defaultValue: 'Tags written to file.' }),
      ),
    onError: (err) =>
      setMessage(
        mutationErrorMessage(
          err,
          t('library.page.trackWriteTagsButton.writeFailed', { defaultValue: 'Write failed' }),
        ),
      ),
  });
  return (
    <>
      {message ? (
        <span className={mutation.isError ? styles.sourceInfoError : styles.muted}>{message}</span>
      ) : null}
      <ActionButton
        icon="retag"
        label={
          mutation.isPending
            ? t('library.page.trackWriteTagsButton.writingBusy', { defaultValue: 'Writing…' })
            : t('library.page.trackWriteTagsButton.writeButton', {
                defaultValue: 'Write Tags to File',
              })
        }
        title={t('library.page.trackWriteTagsButton.writeButtonHint', {
          defaultValue: "Write this track's library metadata into the audio file's tags",
        })}
        busy={mutation.isPending}
        onClick={() => mutation.mutate()}
      />
    </>
  );
}

// --- Tags + Lyrics tabs: live embedded-tag inspector (§18.1) ---------------
// Mirrors the legacy Audit Trail modal's tag grid/lyrics render
// (webui/static/wishlist-tools.js: _renderEmbeddedTagsGrid / _renderLyricsBody)
// against the same `read_embedded_tags` shape, ported to React.

const FILE_TAG_LABELS: Record<string, string | (() => string)> = {
  title: () => i18nT('library.page.fileTagLabel.title', { defaultValue: 'Title' }),
  artist: () => i18nT('library.page.fileTagLabel.artist', { defaultValue: 'Artist' }),
  artists: () => i18nT('library.page.fileTagLabel.allArtists', { defaultValue: 'All Artists' }),
  albumartist: () =>
    i18nT('library.page.fileTagLabel.albumArtist', { defaultValue: 'Album Artist' }),
  album_artist: () =>
    i18nT('library.page.fileTagLabel.albumArtist', { defaultValue: 'Album Artist' }),
  album: () => i18nT('library.page.fileTagLabel.album', { defaultValue: 'Album' }),
  date: () => i18nT('library.page.fileTagLabel.date', { defaultValue: 'Date' }),
  year: () => i18nT('library.page.fileTagLabel.year', { defaultValue: 'Year' }),
  originaldate: () =>
    i18nT('library.page.fileTagLabel.originalDate', { defaultValue: 'Original Date' }),
  genre: () => i18nT('library.page.fileTagLabel.genre', { defaultValue: 'Genre' }),
  mood: () => i18nT('library.page.fileTagLabel.mood', { defaultValue: 'Mood' }),
  style: () => i18nT('library.page.fileTagLabel.style', { defaultValue: 'Style' }),
  tracknumber: () => i18nT('library.page.fileTagLabel.trackNumber', { defaultValue: 'Track #' }),
  tracktotal: () =>
    i18nT('library.page.fileTagLabel.totalTracks', { defaultValue: 'Total Tracks' }),
  discnumber: () => i18nT('library.page.fileTagLabel.discNumber', { defaultValue: 'Disc #' }),
  totaldiscs: () => i18nT('library.page.fileTagLabel.totalDiscs', { defaultValue: 'Total Discs' }),
  bpm: 'BPM',
  isrc: 'ISRC',
  barcode: () => i18nT('library.page.fileTagLabel.barcode', { defaultValue: 'Barcode' }),
  catalognumber: () =>
    i18nT('library.page.fileTagLabel.catalogNumber', { defaultValue: 'Catalog #' }),
  asin: 'ASIN',
  copyright: () => i18nT('library.page.fileTagLabel.copyright', { defaultValue: 'Copyright' }),
  publisher: () => i18nT('library.page.fileTagLabel.publisher', { defaultValue: 'Publisher' }),
  language: () => i18nT('library.page.fileTagLabel.language', { defaultValue: 'Language' }),
  script: () => i18nT('library.page.fileTagLabel.script', { defaultValue: 'Script' }),
  media: () => i18nT('library.page.fileTagLabel.media', { defaultValue: 'Media' }),
  releasetype: () =>
    i18nT('library.page.fileTagLabel.releaseType', { defaultValue: 'Release Type' }),
  releasestatus: () =>
    i18nT('library.page.fileTagLabel.releaseStatus', { defaultValue: 'Release Status' }),
  releasecountry: () => i18nT('library.page.fileTagLabel.country', { defaultValue: 'Country' }),
  composer: () => i18nT('library.page.fileTagLabel.composer', { defaultValue: 'Composer' }),
  performer: () => i18nT('library.page.fileTagLabel.performer', { defaultValue: 'Performer' }),
  quality: () => i18nT('library.page.fileTagLabel.quality', { defaultValue: 'Quality' }),
  replaygain_track_gain: () =>
    i18nT('library.page.fileTagLabel.trackGain', { defaultValue: 'Track Gain' }),
  replaygain_track_peak: () =>
    i18nT('library.page.fileTagLabel.trackPeak', { defaultValue: 'Track Peak' }),
  replaygain_album_gain: () =>
    i18nT('library.page.fileTagLabel.albumGain', { defaultValue: 'Album Gain' }),
  replaygain_album_peak: () =>
    i18nT('library.page.fileTagLabel.albumPeak', { defaultValue: 'Album Peak' }),
};

const FILE_TAG_TRACK_KEYS = [
  'title',
  'artist',
  'artists',
  'tracknumber',
  'tracktotal',
  'discnumber',
  'totaldiscs',
  'bpm',
  'isrc',
];
const FILE_TAG_ALBUM_KEYS = [
  'album',
  'album_artist',
  'albumartist',
  'date',
  'year',
  'originaldate',
  'genre',
  'mood',
  'style',
  'copyright',
  'publisher',
  'language',
  'script',
  'media',
  'releasetype',
  'releasestatus',
  'releasecountry',
  'barcode',
  'catalognumber',
  'asin',
];
const FILE_TAG_REPLAYGAIN_KEYS = [
  'replaygain_track_gain',
  'replaygain_track_peak',
  'replaygain_album_gain',
  'replaygain_album_peak',
];
const FILE_TAG_LYRICS_KEYS = ['lyrics', 'unsyncedlyrics'];
const FILE_TAG_DUPLICATE_KEYS = new Set(['quality']);
const FILE_TAG_SOURCE_SERVICES = [
  { name: 'MusicBrainz', prefix: 'musicbrainz_' },
  { name: 'Spotify', prefix: 'spotify_' },
  { name: 'Tidal', prefix: 'tidal_' },
  { name: 'Deezer', prefix: 'deezer_' },
  { name: 'AudioDB', prefix: 'audiodb_' },
  { name: 'iTunes', prefix: 'itunes_' },
  { name: 'JioSaavn', prefix: 'jiosaavn_' },
  { name: 'Genius', prefix: 'genius_' },
  { name: 'Last.fm', prefix: 'lastfm_' },
  { name: 'Beatport', prefix: 'beatport_' },
];

function fileTagLabel(key: string): string {
  const label = FILE_TAG_LABELS[key];
  if (typeof label === 'string') return label;
  if (label) return label();
  return key
    .split('_')
    .map((w) => (w ? w[0].toUpperCase() + w.slice(1) : w))
    .join(' ');
}

function isSourceIdTagKey(key: string): boolean {
  return /(_id|_url)$/.test(key) || key.startsWith('musicbrainz_');
}

type FileTagsQuery = UseQueryResult<LibraryV2FileTags>;

export interface GroupedFileTags {
  track: [string, string][];
  album: [string, string][];
  replaygain: [string, string][];
  source: Record<string, [string, string][]>;
  other: [string, string][];
}

/** Keep the Track Detail tag inspector on the same grouping contract as the
 * quarantine/download-audit inspector. Lyrics have their own tab and values
 * already represented by the file-info strip (currently `quality`) are not
 * repeated as an opaque catch-all row. */
export function groupFileTags(tags: Record<string, string>): GroupedFileTags {
  const buckets: GroupedFileTags = {
    track: [],
    album: [],
    replaygain: [],
    source: {},
    other: [],
  };
  Object.keys(tags)
    .sort()
    .forEach((key) => {
      const value = tags[key];
      if (!value || FILE_TAG_LYRICS_KEYS.includes(key) || FILE_TAG_DUPLICATE_KEYS.has(key)) return;
      if (FILE_TAG_TRACK_KEYS.includes(key)) buckets.track.push([key, value]);
      else if (FILE_TAG_ALBUM_KEYS.includes(key)) buckets.album.push([key, value]);
      else if (FILE_TAG_REPLAYGAIN_KEYS.includes(key)) buckets.replaygain.push([key, value]);
      else if (isSourceIdTagKey(key)) {
        const svc = FILE_TAG_SOURCE_SERVICES.find((s) => key.startsWith(s.prefix));
        const slot = svc ? svc.name : 'Other Sources';
        (buckets.source[slot] ??= []).push([key, value]);
      } else {
        buckets.other.push([key, value]);
      }
    });
  return buckets;
}

function TrackTagsPanel({
  query,
  trackId,
  fileId,
}: {
  query: FileTagsQuery;
  trackId: number;
  fileId?: number;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  // tags are read by everyone, written by a profile that may change the library
  const canWrite = useLibraryV2CanWrite();
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [editingValue, setEditingValue] = useState<string>('');
  const [isAdding, setIsAdding] = useState(false);
  const [newKey, setNewKey] = useState('');
  const [newValue, setNewValue] = useState('');
  const [error, setError] = useState<string | null>(null);

  const editMutation = useMutation({
    mutationFn: ({
      key,
      value,
      overrideLock,
    }: {
      key: string;
      value: string;
      overrideLock?: boolean;
    }) => editTrackFileTag(trackId, key, value, fileId, Boolean(overrideLock)),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: [...LIBRARY_V2_QUERY_KEY, 'track-file-tags', trackId],
      });
      // dd28-46: the track row's tag-gap cell reads `track.metadata_gaps` from
      // the ALBUM query, not from this panel's query — so a successful manual
      // tag write left the row still claiming "N tag gaps" until something
      // else happened to refetch. Invalidating the whole namespace is the same
      // thing every other write in this file does.
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      setEditingKey(null);
      setIsAdding(false);
      setNewKey('');
      setNewValue('');
      setError(null);
    },
    onError: (err) => {
      setError(
        err instanceof Error
          ? err.message
          : t('library.page.trackTagsPanel.saveTagFailed', { defaultValue: 'Failed to save tag' }),
      );
    },
  });

  const lockMutation = useMutation({
    mutationFn: ({ key, action }: { key: string; action: 'lock' | 'unlock' }) =>
      toggleTrackFileTagLock(trackId, key, action, fileId),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: [...LIBRARY_V2_QUERY_KEY, 'track-file-tags', trackId],
      });
      setError(null);
    },
    onError: (err) => {
      setError(
        err instanceof Error
          ? err.message
          : t('library.page.trackTagsPanel.updateLockFailed', {
              defaultValue: 'Failed to update tag lock',
            }),
      );
    },
  });

  if (query.isLoading) {
    return (
      <div className={styles.inlineLoading}>
        {t('library.page.trackTagsPanel.readingTags', { defaultValue: 'Reading tags from file…' })}
      </div>
    );
  }
  if (query.isError) {
    return (
      <p className={styles.sourceInfoError}>
        {query.error instanceof Error
          ? query.error.message
          : t('library.page.trackTagsPanel.readFailed', {
              defaultValue: 'Could not read file tags.',
            })}
      </p>
    );
  }
  const data = query.data;
  if (!data || data.available === false) {
    return (
      <p>
        {data?.reason ||
          t('library.page.trackTagsPanel.tagsUnavailable', {
            defaultValue: 'File tags not available.',
          })}
      </p>
    );
  }
  const tags = data.tags ?? {};
  const provenance = data.provenance ?? {};
  const lockedSet = new Set((data.locked_fields ?? []).map((f) => f.toLowerCase()));
  const buckets = groupFileTags(tags);

  const handleStartEdit = (key: string, value: string) => {
    if (!canWrite) return;
    setEditingKey(key);
    setEditingValue(value);
    setError(null);
  };

  const handleSave = (key: string, value: string) => {
    const k = key.trim();
    if (!k) {
      setError(
        t('library.page.trackTagsPanel.emptyKey', { defaultValue: 'Tag key cannot be empty' }),
      );
      return;
    }
    editMutation.mutate({ key: k, value, overrideLock: lockedSet.has(k.toLowerCase()) });
  };

  const section = (title: string, entries: [string, string][], compact = false) =>
    entries.length === 0 ? null : (
      <section key={title} className={compact ? styles.fileTagSourceCard : styles.fileTagGroup}>
        <h4 className={styles.fileTagGroupTitle}>{title}</h4>
        <div>
          {entries.map(([key, value]) => {
            const isEditing = editingKey === key;
            if (isEditing) {
              return (
                <div key={key} className={styles.tagEditInline}>
                  <div className={styles.tagEditHeader}>
                    <span className={styles.tagEditLabel}>{fileTagLabel(key)}</span>
                  </div>
                  <div className={styles.tagEditForm}>
                    <input
                      type="text"
                      className={styles.tagEditInput}
                      value={editingValue}
                      onChange={(e) => setEditingValue(e.target.value)}
                      disabled={editMutation.isPending}
                      autoFocus
                    />
                    <div className={styles.tagEditActions}>
                      <button
                        type="button"
                        className={styles.btnTagSave}
                        disabled={editMutation.isPending}
                        onClick={() => handleSave(key, editingValue)}
                      >
                        {editMutation.isPending
                          ? t('common.state.saving', { defaultValue: 'Saving…' })
                          : t('common.action.save', { defaultValue: 'Save' })}
                      </button>
                      <button
                        type="button"
                        className={styles.btnTagCancel}
                        disabled={editMutation.isPending}
                        onClick={() => setEditingKey(null)}
                      >
                        {t('common.action.cancel', { defaultValue: 'Cancel' })}
                      </button>
                      <button
                        type="button"
                        className={styles.btnTagDelete}
                        disabled={editMutation.isPending}
                        onClick={() => handleSave(key, '')}
                      >
                        {t('common.action.delete', { defaultValue: 'Delete' })}
                      </button>
                    </div>
                  </div>
                </div>
              );
            }
            const isLocked = lockedSet.has(key.toLowerCase());
            const prov = provenance[key.toLowerCase()] ?? provenance[key];
            return (
              <div
                key={key}
                className={
                  canWrite ? `${styles.fileTagRow} ${styles.tagRowClickable}` : styles.fileTagRow
                }
                title={
                  canWrite
                    ? t('library.page.trackTagsPanel.editHint', {
                        defaultValue: 'Click to edit tag',
                      })
                    : undefined
                }
                onClick={canWrite ? () => handleStartEdit(key, value) : undefined}
              >
                <span className={styles.fileTagKey}>
                  {fileTagLabel(key)}
                  {isLocked ? (
                    <span
                      className={`${styles.fileTagChip} ${styles.fileTagChipInline}`}
                      title={t('library.page.trackTagsPanel.lockedTitle', {
                        defaultValue: 'Locked against overwrites',
                      })}
                    >
                      {t('library.page.trackTagsPanel.locked', { defaultValue: 'Locked' })}
                    </span>
                  ) : null}
                </span>
                <span className={styles.fileTagValue}>
                  {value}
                  {prov?.summary || (prov?.sources?.length ? prov.sources.join(' + ') : '') ? (
                    <span
                      className={`${styles.fileTagChip} ${styles.fileTagChipInline}`}
                      title={t('library.page.trackTagsPanel.sourcesTitle', {
                        defaultValue: 'Sources: {{sources}} ({{confidence}}%)',
                        sources: (prov.sources ?? []).join(', '),
                        confidence: Math.round((prov.confidence ?? 0) * 100),
                      })}
                    >
                      {prov.summary || prov.sources.join(' + ')}
                    </span>
                  ) : null}
                  {canWrite ? (
                    <button
                      type="button"
                      className={`${styles.btnGhost} ${styles.fileTagLockBtn}`}
                      disabled={lockMutation.isPending}
                      aria-label={
                        isLocked
                          ? t('library.page.trackTagsPanel.unlockAria', {
                              defaultValue: 'Unlock {{label}}',
                              label: fileTagLabel(key),
                            })
                          : t('library.page.trackTagsPanel.lockAria', {
                              defaultValue: 'Lock {{label}}',
                              label: fileTagLabel(key),
                            })
                      }
                      onClick={(e) => {
                        e.stopPropagation();
                        lockMutation.mutate({ key, action: isLocked ? 'unlock' : 'lock' });
                      }}
                    >
                      {isLocked
                        ? t('library.page.trackTagsPanel.unlock', { defaultValue: 'Unlock' })
                        : t('library.page.trackTagsPanel.lock', { defaultValue: 'Lock' })}
                    </button>
                  ) : null}
                  {canWrite ? (
                    <span className={styles.editIndicator}>
                      <SvgIcon name="edit" />
                    </span>
                  ) : null}
                </span>
              </div>
            );
          })}
        </div>
      </section>
    );

  const sourceSections = [...FILE_TAG_SOURCE_SERVICES.map((s) => s.name), 'Other Sources']
    .map((name) =>
      section(
        name === 'Other Sources'
          ? t('library.page.trackTagsPanel.otherSources', { defaultValue: 'Other Sources' })
          : name,
        buckets.source[name] ?? [],
        true,
      ),
    )
    .filter(Boolean);

  return (
    <div>
      {error ? (
        <div className={styles.searchError} style={{ margin: '8px 0' }}>
          {error}
        </div>
      ) : null}
      <div
        className={styles.fileTagChips}
        aria-label={t('library.page.trackTagsPanel.fileProperties', {
          defaultValue: 'File properties',
        })}
      >
        {data.format ? <span className={styles.fileTagChip}>{data.format}</span> : null}
        {data.bitrate ? (
          <span className={styles.fileTagChip}>{Math.round(data.bitrate / 1000)} kbps</span>
        ) : null}
        {data.duration ? (
          <span className={styles.fileTagChip}>
            {Math.floor(data.duration / 60)}:
            {String(Math.round(data.duration % 60)).padStart(2, '0')}
          </span>
        ) : null}
        <span className={styles.fileTagChip}>
          {t('library.page.trackTagsPanel.cover', { defaultValue: 'Cover' })}{' '}
          {data.has_picture ? '✓' : '—'}
        </span>
      </div>
      <div className={styles.fileTagGrid}>
        {section(
          t('library.page.trackTagsPanel.sectionTrack', { defaultValue: 'Track' }),
          buckets.track,
        )}
        {section(
          t('library.page.trackTagsPanel.sectionAlbum', { defaultValue: 'Album' }),
          buckets.album,
        )}
        {section('ReplayGain', buckets.replaygain)}
        {section(
          t('library.page.trackTagsPanel.sectionOther', { defaultValue: 'Other' }),
          buckets.other,
        )}
      </div>
      {sourceSections.length > 0 ? (
        <section className={`${styles.fileTagGroup} ${styles.fileTagSources}`}>
          <h4 className={styles.fileTagGroupTitle}>
            {t('library.page.trackTagsPanel.sourceIds', { defaultValue: 'Source IDs' })}
          </h4>
          <div className={styles.fileTagSourceGrid}>{sourceSections}</div>
        </section>
      ) : null}
      {buckets.track.length +
        buckets.album.length +
        buckets.replaygain.length +
        buckets.other.length ===
        0 && Object.keys(buckets.source).length === 0 ? (
        <p className={styles.muted}>
          {t('library.page.trackTagsPanel.noTags', {
            defaultValue: 'No readable tags embedded in this file.',
          })}
        </p>
      ) : null}

      {isAdding ? (
        <div className={styles.tagAddPanel}>
          <div className={styles.tagAddTitle}>
            {t('library.page.trackTagsPanel.addCustomTag', { defaultValue: 'Add Custom Tag' })}
          </div>
          <div className={styles.tagAddInputs}>
            <input
              type="text"
              placeholder={t('library.page.trackTagsPanel.tagNamePlaceholder', {
                defaultValue: 'Tag name (e.g. genre, bpm)',
              })}
              className={`${styles.tagEditInput} ${styles.tagAddInputKey}`}
              value={newKey}
              onChange={(e) => setNewKey(e.target.value)}
              disabled={editMutation.isPending}
            />
            <input
              type="text"
              placeholder={t('library.page.trackTagsPanel.valuePlaceholder', {
                defaultValue: 'Value',
              })}
              className={`${styles.tagEditInput} ${styles.tagAddInputValue}`}
              value={newValue}
              onChange={(e) => setNewValue(e.target.value)}
              disabled={editMutation.isPending}
            />
          </div>
          <div
            className={styles.tagEditActions}
            style={{ justifyContent: 'flex-end', marginTop: '4px' }}
          >
            <button
              type="button"
              className={styles.btnTagSave}
              disabled={editMutation.isPending || !newKey.trim() || !newValue.trim()}
              onClick={() => handleSave(newKey, newValue)}
            >
              {editMutation.isPending
                ? t('library.page.trackTagsPanel.adding', { defaultValue: 'Adding…' })
                : t('library.page.trackTagsPanel.addTag', { defaultValue: 'Add Tag' })}
            </button>
            <button
              type="button"
              className={styles.btnTagCancel}
              disabled={editMutation.isPending}
              onClick={() => {
                setIsAdding(false);
                setError(null);
              }}
            >
              {t('common.action.cancel', { defaultValue: 'Cancel' })}
            </button>
          </div>
        </div>
      ) : !canWrite ? null : (
        <div className={styles.tagAddBtnContainer}>
          <button
            type="button"
            className={styles.btnTagAdd}
            onClick={() => {
              setIsAdding(true);
              setError(null);
            }}
          >
            <span>+</span>{' '}
            {t('library.page.trackTagsPanel.addCustomTag', { defaultValue: 'Add Custom Tag' })}
          </button>
        </div>
      )}
    </div>
  );
}

function TrackLyricsPanel({ query, trackId }: { query: FileTagsQuery; trackId: number | null }) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const [actionError, setActionError] = useState<string | null>(null);

  const fetchMutation = useMutation({
    mutationFn: () => fetchLibraryV2TrackLyrics(trackId as number),
    onMutate: () => setActionError(null),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      void query.refetch();
      window.showToast?.(
        t('library.page.trackLyricsPanel.lyricsFetched', {
          defaultValue: 'Lyrics fetched and embedded.',
        }),
        'success',
      );
    },
    onError: (error) => {
      const msg = mutationErrorMessage(
        error,
        t('library.page.trackLyricsPanel.fetchFailed', { defaultValue: 'Lyrics fetch failed' }),
      );
      setActionError(msg);
      window.showToast?.(msg, 'error');
    },
  });

  const whisperMutation = useMutation({
    mutationFn: () => generateLibraryV2TrackLyrics(trackId as number, { overwrite: true }),
    onMutate: () => setActionError(null),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      void query.refetch();
      const suffix = res.model ? ` (${res.model})` : '';
      if (res.embedded === false) {
        window.showToast?.(
          t('library.page.trackLyricsPanel.whisperEmbedFailed', {
            defaultValue:
              'Synced lyrics saved as .lrc with Whisper{{suffix}}, but embedding into the audio tag failed.',
            suffix,
          }),
          'warning',
        );
      } else {
        window.showToast?.(
          t('library.page.trackLyricsPanel.whisperDone', {
            defaultValue: 'Synced lyrics generated with Whisper{{suffix}}.',
            suffix,
          }),
          'success',
        );
      }
    },
    onError: (error) => {
      const msg = mutationErrorMessage(
        error,
        t('library.page.trackLyricsPanel.whisperFailed', {
          defaultValue: 'Whisper lyrics generation failed',
        }),
      );
      setActionError(msg);
      window.showToast?.(msg, 'error');
    },
  });

  if (query.isLoading) {
    return (
      <div className={styles.inlineLoading}>
        {t('library.page.trackLyricsPanel.readingLyrics', {
          defaultValue: 'Reading lyrics from file…',
        })}
      </div>
    );
  }
  if (query.isError) {
    return (
      <p className={styles.sourceInfoError}>
        {query.error instanceof Error
          ? query.error.message
          : t('library.page.trackTagsPanel.readFailed', {
              defaultValue: 'Could not read file tags.',
            })}
      </p>
    );
  }
  const data = query.data;
  if (!data || data.available === false) {
    return (
      <p>
        {data?.reason ||
          t('library.page.trackTagsPanel.tagsUnavailable', {
            defaultValue: 'File tags not available.',
          })}
      </p>
    );
  }
  const text = data.tags?.lyrics || data.tags?.unsyncedlyrics || '';
  const hasLyrics = Boolean(text.trim());
  const busy = fetchMutation.isPending || whisperMutation.isPending;

  return (
    <div>
      {canWrite && trackId ? (
        <div className={styles.tagEditActions} style={{ marginBottom: '0.75rem' }}>
          {!hasLyrics ? (
            <button
              type="button"
              className={styles.btnTagCancel}
              disabled={busy}
              onClick={() => fetchMutation.mutate()}
            >
              {fetchMutation.isPending
                ? t('library.page.trackLyricsPanel.fetchingFromLrclib', {
                    defaultValue: 'Fetching from LRClib…',
                  })
                : t('library.page.trackLyricsPanel.fetchFromLrclib', {
                    defaultValue: 'Fetch from LRClib',
                  })}
            </button>
          ) : null}
          <button
            type="button"
            className={hasLyrics ? styles.btnTagCancel : styles.btnTagSave}
            disabled={busy}
            onClick={() => whisperMutation.mutate()}
          >
            {whisperMutation.isPending
              ? t('library.page.trackLyricsPanel.transcribing', {
                  defaultValue: 'Transcribing with Whisper…',
                })
              : hasLyrics
                ? t('library.page.trackLyricsPanel.regenerate', {
                    defaultValue: 'Regenerate with Whisper',
                  })
                : t('library.page.trackLyricsPanel.generate', {
                    defaultValue: 'Generate with Whisper',
                  })}
          </button>
        </div>
      ) : null}
      {actionError ? <p className={styles.sourceInfoError}>{actionError}</p> : null}
      {hasLyrics ? (
        <div className={styles.lyricsText}>{text}</div>
      ) : (
        <p className={styles.muted}>
          {t('library.page.trackLyricsPanel.noLyrics', {
            defaultValue: 'No lyrics embedded in this file.',
          })}
        </p>
      )}
    </div>
  );
}

const SOURCE_SERVICE_LABELS: Record<string, string> = {
  soulseek: 'Soulseek',
  youtube: 'YouTube',
  tidal: 'Tidal',
  qobuz: 'Qobuz',
  hifi: 'HiFi',
  deezer: 'Deezer',
  lidarr: 'Lidarr',
  amazon: 'Amazon Music',
  soundcloud: 'SoundCloud',
  usenet: 'Usenet',
};

function sourceServiceLabel(service: string | null): string {
  if (!service)
    return i18nT('library.page.sourceServiceLabel.unknown', { defaultValue: 'Unknown' });
  if (service === 'auto_import')
    return i18nT('library.page.sourceServiceLabel.autoImport', { defaultValue: 'Auto-Import' });
  if (service === 'staging')
    return i18nT('library.page.sourceServiceLabel.staging', { defaultValue: 'Staging' });
  if (service === 'torrent')
    return i18nT('library.page.sourceServiceLabel.torrent', { defaultValue: 'Torrent' });
  return SOURCE_SERVICE_LABELS[service] ?? service;
}

function baseFileName(name: string | null): string {
  if (!name) return i18nT('library.page.sourceServiceLabel.unknown', { defaultValue: 'Unknown' });
  return name.replace(/\\/g, '/').split('/').pop() || name;
}

function SourceInfoRow({
  label,
  value,
  mono,
  danger,
}: {
  label: string;
  value: ReactNode;
  mono?: boolean;
  danger?: boolean;
}) {
  return (
    <div className={styles.sourceInfoRow}>
      <span className={styles.sourceInfoLabel}>{label}</span>
      <span
        className={`${styles.sourceInfoValue} ${mono ? styles.sourceInfoMono : ''}`}
        style={danger ? { color: 'rgb(248, 113, 113)' } : undefined}
      >
        {value}
      </span>
    </div>
  );
}

function manualSkipCheckLabel(check: string): string {
  if (check === 'acoustid') return 'AcoustID';
  if (check === 'quality')
    return i18nT('library.page.trackLifecycleSection.qualityGate', {
      defaultValue: 'Quality gate',
    });
  return check;
}

/** §18.3: what checks this file went through — the Check badge's own tooltip
 *  already spells out the AcoustID pass/skip/bypass result, so this panel
 *  adds the piece the badge can't show: which checks were explicitly,
 *  manually overridden, when, and why. */
function TrackLifecycleSection({
  file,
  manualSkips,
}: {
  file: LibraryV2TrackFile | null | undefined;
  manualSkips: LibraryV2ManualSkip[];
}) {
  const { t } = useTranslation();
  const fallbacks = file?.pipeline_result?.quality_fallback ?? [];
  if (!file && manualSkips.length === 0 && fallbacks.length === 0) {
    return null;
  }
  return (
    <div className={styles.sourceInfoBody}>
      {file ? (
        <SourceInfoRow
          label={t('library.page.trackLifecycleSection.check', { defaultValue: 'Check' })}
          value={<TrackCheckBadge file={file} />}
        />
      ) : null}
      {fallbacks.length > 0 ? (
        <SourceInfoRow
          label={t('library.page.trackLifecycleSection.qualityGate', {
            defaultValue: 'Quality gate',
          })}
          value={fallbacks.map((f) => QUALITY_FALLBACK_LABELS[f] ?? f).join(', ')}
        />
      ) : null}
      {manualSkips.map((skip) => (
        <SourceInfoRow
          key={skip.id}
          label={t('library.page.trackLifecycleSection.manualOverride', {
            defaultValue: 'Manual override',
          })}
          value={t('library.page.trackLifecycleSection.manualOverrideValue', {
            defaultValue: '{{checks}} skipped{{when}}',
            checks:
              skip.skipped_checks.map((c) => manualSkipCheckLabel(c)).join(', ') ||
              t('library.page.trackLifecycleSection.unknownCheck', {
                defaultValue: 'unknown check',
              }),
            when: skip.created_at ? ` — ${skip.created_at.slice(0, 16).replace('T', ' ')}` : '',
          })}
        />
      ))}
    </div>
  );
}

/** §52.9/§44: what one track went through (`core.library2.history_feed.
 *  scoped_history`, scope='track'), read like the album/artist History tree:
 *  the pipeline on top (grabbed → downloaded → imported → metadata written →
 *  the latest check), every event folded by kind underneath, newest first.
 *  Unlike the download-source list, this also surfaces attempts that were
 *  quarantined or failed before ever producing a `lib2_track_files` row, and a
 *  file this track lost to a delete. */
export function TrackPipelineTimeline({ trackId }: { trackId: number }) {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'track-history', trackId],
    queryFn: () => fetchLibraryV2TrackHistory(trackId),
  });
  const rows = query.data ?? [];
  if (query.isLoading) {
    return (
      <div className={styles.inlineLoading}>
        {t('library.page.trackPipelineTimeline.loadingPipeline', {
          defaultValue: 'Loading pipeline history…',
        })}
      </div>
    );
  }
  if (query.isError) {
    return (
      <QueryFailure
        error={query.error}
        fallback={t('library.page.trackPipelineTimeline.loadFailed', {
          defaultValue: 'Could not load pipeline history.',
        })}
        retry={() => void query.refetch()}
      />
    );
  }
  if (rows.length === 0) return null;
  return (
    <div className={styles.trackHistoryWrap}>
      <p className={styles.sourceInfoHistory}>
        {t('library.page.trackPipelineTimeline.events', {
          count: rows.length,
          defaultValue_one: 'Pipeline — {{count}} event',
          defaultValue_other: 'Pipeline — {{count}} events',
        })}
      </p>
      <HistorySteps steps={historySteps(rows)} />
      <div className={styles.historyList}>
        <HistoryEventList groups={groupHistoryEvents(rows, { byKind: true })} nested />
      </div>
    </div>
  );
}

/** The track editor's landing page: what is true right now (file, source,
 *  quality profile) and the last few things that happened to it, with the
 *  two actions people open a track for -- blacklisting the source it came
 *  from and removing its file. The full timeline stays in the History tab. */
function TrackOverviewPanel({
  track,
  fileId,
  albumId,
  albumTitle,
  onClose,
  onShowHistory,
}: {
  track: LibraryV2Track;
  fileId?: number;
  albumId?: number;
  albumTitle: string;
  onClose: () => void;
  onShowHistory: () => void;
}) {
  const { t } = useTranslation();
  const trackId = track.id as number;
  const deleteFileId = track.file?.file_id;
  const canWrite = useLibraryV2CanWrite();
  return (
    <div className={styles.trackOverview}>
      <section className={styles.fileTagGroup}>
        <h4 className={styles.fileTagGroupTitle}>
          {t('library.page.trackOverviewPanel.fileAndSource', { defaultValue: 'File & source' })}
        </h4>
        <div className={styles.trackOverviewBody}>
          <TrackInfoPanel
            trackId={trackId}
            trackTitle={track.title ?? albumTitle}
            trackArtist={track.artists.map((a) => a.name).join(', ')}
            file={track.file}
            fileId={fileId}
            actions={
              albumId && deleteFileId ? (
                <TrackFileDeleteButton albumId={albumId} fileId={deleteFileId} onDone={onClose} />
              ) : null
            }
          />
        </div>
      </section>
      <div className={styles.trackOverviewSide}>
        <section className={styles.fileTagGroup}>
          <h4 className={styles.fileTagGroupTitle}>
            {t('library.page.trackOverviewPanel.qualityProfile', {
              defaultValue: 'Quality profile',
            })}
          </h4>
          <div className={styles.trackOverviewBody}>
            <QualityProfilePicker
              entity="tracks"
              id={trackId}
              currentProfileId={track.quality_profile_id}
              currentProfileSource={track.quality_profile_source}
              currentProfileExplicit={track.quality_profile_explicit}
              onSaved={onClose}
              readOnly={!canWrite}
            />
          </div>
        </section>
        <section className={styles.fileTagGroup}>
          <h4 className={styles.fileTagGroupTitle}>
            {t('library.page.trackOverviewPanel.recentActivity', {
              defaultValue: 'Recent activity',
            })}
          </h4>
          <div className={styles.trackOverviewBody}>
            <TrackRecentActivity trackId={trackId} onShowAll={onShowHistory} />
          </div>
        </section>
      </div>
    </div>
  );
}

/** The same two-mode dialog as the track table's "Delete files…", for this one file. */
function TrackFileDeleteButton({
  albumId,
  fileId,
  compact = false,
  onDone,
}: {
  albumId: number;
  fileId: number;
  /** A version row's icon instead of the Overview's labelled button. */
  compact?: boolean;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  return (
    <>
      {compact ? (
        <IconActionButton
          icon="delete"
          tone="danger"
          title={t('library.page.trackFileDeleteButton.deleteVersionTitle', {
            defaultValue: 'Delete this version — from the library, or from disk too',
          })}
          requiresWrite
          onClick={() => setConfirming(true)}
        />
      ) : (
        <ActionButton
          icon="delete"
          tone="danger"
          label={t('library.page.trackFileDeleteButton.deleteFile', {
            defaultValue: 'Delete File…',
          })}
          title={t('library.page.trackFileDeleteButton.deleteFileTitle', {
            defaultValue: "Remove this track's file from the library, or from disk too",
          })}
          onClick={() => setConfirming(true)}
        />
      )}
      {confirming ? (
        <UnifiedFileRemovalDialog
          entity="albums"
          eid={albumId}
          fileIds={[fileId]}
          onDone={() => {
            setConfirming(false);
            void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
            onDone();
          }}
          onCancel={() => setConfirming(false)}
        />
      ) : null}
    </>
  );
}

/** Newest first, a run of one event folded into a line ("Search failed 10×"). */
function TrackRecentActivity({ trackId, onShowAll }: { trackId: number; onShowAll: () => void }) {
  const { t } = useTranslation();
  const query = useQuery({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'track-history', trackId],
    queryFn: () => fetchLibraryV2TrackHistory(trackId),
  });
  if (query.isLoading)
    return (
      <div className={styles.inlineLoading}>
        {t('library.page.history.loadingHistory', { defaultValue: 'Loading history…' })}
      </div>
    );
  if (query.isError) {
    return (
      <QueryFailure
        error={query.error}
        fallback={t('library.page.trackRecentActivity.loadFailed', {
          defaultValue: 'Could not load history.',
        })}
        retry={() => void query.refetch()}
      />
    );
  }
  const lines = summarizeRecentHistory(query.data ?? []);
  if (lines.length === 0)
    return (
      <p className={styles.muted}>
        {t('library.page.trackRecentActivity.empty', { defaultValue: 'Nothing recorded yet.' })}
      </p>
    );
  return (
    <div className={styles.sourceInfoBody}>
      {lines.map((line, i) => (
        <div key={i} className={styles.recentActivityRow}>
          <span className={styles.sourceBadge} data-tone={line.category}>
            {line.label}
          </span>
          {line.status ? (
            <span className={styles.pipelineStatus} data-status={line.status}>
              {line.status.replaceAll('_', ' ')}
            </span>
          ) : null}
          {line.count > 1 ? <strong>{line.count}×</strong> : null}
          <span className={styles.muted}>
            {line.count > 1
              ? `${t('library.page.trackRecentActivity.last', { defaultValue: 'last' })} `
              : ''}
            {line.last ? line.last.slice(0, 16).replace('T', ' ') : '—'}
          </span>
        </div>
      ))}
      <button type="button" className={styles.linkButton} onClick={onShowAll}>
        {t('library.page.trackRecentActivity.fullHistory', { defaultValue: 'Full history →' })}
      </button>
    </div>
  );
}

/** Overview, "File & source": Check summary + the currently active download
 *  source (with blacklist). Past provenance and pipeline events live in the
 *  History tab (`TrackHistoryPanel`) -- this is about what's true right now. */
export function TrackInfoPanel({
  trackId,
  trackTitle,
  trackArtist,
  file,
  fileId,
  actions,
}: {
  trackId: number;
  trackTitle: string;
  trackArtist: string;
  file: LibraryV2TrackFile | null | undefined;
  /** A version row's file, for its own check-skip history. */
  fileId?: number;
  /** Shown beside "Blacklist This Source" (the Overview's Delete File). */
  actions?: ReactNode;
}) {
  const { t } = useTranslation();
  const query = useQuery(libraryV2TrackSourceInfoQueryOptions(trackId, true, fileId));
  const rows = query.data?.downloads ?? [];
  const manualSkips = query.data?.manual_skips ?? [];
  const dl = rows[0];
  const blacklist = useMutation({
    mutationFn: () =>
      blacklistLibraryV2Source({
        track_title: dl?.track_title || trackTitle,
        track_artist: dl?.track_artist || trackArtist,
        blocked_filename: dl?.source_filename || '',
        blocked_username: dl?.source_username || '',
      }),
  });

  const lifecycle = <TrackLifecycleSection file={file} manualSkips={manualSkips} />;
  // the download blacklist is install-wide, so it's the admin's to change
  const canWrite = useLibraryV2CanWrite();
  const canBlacklist = canWrite && Boolean(dl?.source_username && dl?.source_filename);
  const actionRow =
    canBlacklist || actions ? (
      <div className={styles.modalActions}>
        {actions}
        {canBlacklist ? (
          <ActionButton
            icon="delete"
            tone="danger"
            busy={blacklist.isPending}
            disabled={blacklist.isSuccess}
            label={
              blacklist.isSuccess
                ? t('library.page.trackInfoPanel.blacklisted', { defaultValue: 'Blacklisted' })
                : t('library.page.trackInfoPanel.blacklistSource', {
                    defaultValue: 'Blacklist This Source',
                  })
            }
            title={t('library.page.trackInfoPanel.blacklistTitle', {
              defaultValue: 'Skip this source in future downloads',
            })}
            onClick={() => blacklist.mutate()}
          />
        ) : null}
      </div>
    ) : null;

  if (query.isLoading) {
    return (
      <>
        {lifecycle}
        <div className={styles.inlineLoading}>
          {t('library.page.trackInfoPanel.loadingSource', { defaultValue: 'Loading source info…' })}
        </div>
        {actionRow}
      </>
    );
  }
  if (query.isError) {
    return (
      <>
        {lifecycle}
        <QueryFailure
          error={query.error}
          fallback={t('library.page.trackInfoPanel.loadFailed', {
            defaultValue: 'Could not load download source data.',
          })}
          retry={() => void query.refetch()}
        />
        {actionRow}
      </>
    );
  }
  if (!dl) {
    return (
      <>
        {lifecycle}
        <p>
          {t('library.page.trackInfoPanel.noSourceData', {
            defaultValue:
              'No download source data for this track yet. Source tracking starts with new downloads.',
          })}
        </p>
        {actionRow}
      </>
    );
  }

  const audioParts = [
    dl.bit_depth ? `${dl.bit_depth}-bit` : null,
    dl.sample_rate ? `${(dl.sample_rate / 1000).toFixed(1)} kHz` : null,
    dl.bitrate ? `${Math.round(dl.bitrate / 1000)} kbps` : null,
  ].filter(Boolean);

  return (
    <div className={styles.sourceInfoBody}>
      {lifecycle}
      <SourceInfoRow
        label={t('library.page.trackInfoPanel.service', { defaultValue: 'Service' })}
        value={sourceServiceLabel(dl.source_service)}
      />
      {dl.source_service === 'soulseek' && dl.source_username ? (
        <SourceInfoRow
          label={t('library.page.trackInfoPanel.user', { defaultValue: 'User' })}
          value={dl.source_username}
          mono
        />
      ) : null}
      <SourceInfoRow
        label={t('library.page.trackInfoPanel.originalFile', { defaultValue: 'Original File' })}
        value={baseFileName(dl.source_filename)}
        mono
      />
      {dl.source_size ? (
        <SourceInfoRow
          label={t('library.page.trackInfoPanel.size', { defaultValue: 'Size' })}
          value={`${(dl.source_size / 1048576).toFixed(1)} MB`}
        />
      ) : null}
      {dl.audio_quality ? (
        <SourceInfoRow
          label={t('library.page.trackInfoPanel.quality', { defaultValue: 'Quality' })}
          value={dl.audio_quality}
        />
      ) : null}
      {audioParts.length ? (
        <SourceInfoRow
          label={t('library.page.trackInfoPanel.audio', { defaultValue: 'Audio' })}
          value={audioParts.join(' · ')}
        />
      ) : null}
      {dl.created_at ? (
        <SourceInfoRow
          label={t('library.page.trackInfoPanel.downloaded', { defaultValue: 'Downloaded' })}
          value={dl.created_at.slice(0, 16).replace('T', ' ')}
        />
      ) : null}
      {dl.status && dl.status !== 'completed' ? (
        <SourceInfoRow
          label={t('library.page.trackInfoPanel.status', { defaultValue: 'Status' })}
          value={dl.status}
          danger
        />
      ) : null}
      {actionRow}
      {blacklist.isError ? (
        <p className={styles.sourceInfoError} role="alert">
          {mutationErrorMessage(
            blacklist.error,
            t('library.page.trackInfoPanel.blacklistFailed', {
              defaultValue: 'Failed to blacklist source',
            }),
          )}
        </p>
      ) : null}
    </div>
  );
}

/** History tab: the chronological pipeline (search→grab→quality→quarantine
 *  →import→delete) plus every past download record for this track, newest
 *  first throughout — pulled out of Info (§44/LV2-HIST-01) so a track's own
 *  history reads the same way the album/artist History does, with room to
 *  actually show it instead of being squeezed under the source snapshot. */
export function TrackHistoryPanel({ trackId }: { trackId: number }) {
  const { t } = useTranslation();
  const query = useQuery(libraryV2TrackSourceInfoQueryOptions(trackId, true));
  const rows = query.data?.downloads ?? [];
  return (
    <div className={styles.trackHistoryBody}>
      <TrackPipelineTimeline trackId={trackId} />
      {query.isLoading ? (
        <div className={styles.inlineLoading}>
          {t('library.page.trackHistoryPanel.loadingHistory', {
            defaultValue: 'Loading download history…',
          })}
        </div>
      ) : query.isError ? (
        <QueryFailure
          error={query.error}
          fallback={t('library.page.trackHistoryPanel.loadFailed', {
            defaultValue: 'Could not load download history.',
          })}
          retry={() => void query.refetch()}
        />
      ) : rows.length === 0 ? (
        <p>
          {t('library.page.trackHistoryPanel.noRecords', {
            defaultValue: 'No download records for this track yet.',
          })}
        </p>
      ) : (
        <div className={styles.trackHistoryWrap}>
          <p className={styles.sourceInfoHistory}>
            {t('library.page.trackHistoryPanel.downloadsCount', {
              count: rows.length,
              defaultValue_one: 'Downloads — {{count}} record',
              defaultValue_other: 'Downloads — {{count}} records',
            })}
          </p>
          <table className={styles.trackTable}>
            <thead>
              <tr>
                <th>{t('library.page.trackHistoryPanel.colDate', { defaultValue: 'Date' })}</th>
                <th>
                  {t('library.page.trackHistoryPanel.colService', { defaultValue: 'Service' })}
                </th>
                <th>{t('library.page.trackHistoryPanel.colUser', { defaultValue: 'User' })}</th>
                <th>{t('library.page.trackHistoryPanel.colFile', { defaultValue: 'File' })}</th>
                <th>
                  {t('library.page.trackHistoryPanel.colQuality', { defaultValue: 'Quality' })}
                </th>
                <th>{t('library.page.trackHistoryPanel.colStatus', { defaultValue: 'Status' })}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r, i) => (
                <tr key={r.id ?? i}>
                  <td className={styles.muted}>
                    {r.created_at ? r.created_at.slice(0, 16).replace('T', ' ') : '—'}
                  </td>
                  <td>{sourceServiceLabel(r.source_service)}</td>
                  <td className={styles.sourceInfoMono}>{r.source_username ?? '—'}</td>
                  <td title={r.source_filename ?? undefined}>{baseFileName(r.source_filename)}</td>
                  <td className={styles.qualityText}>
                    {[
                      r.bit_depth ? `${r.bit_depth}-bit` : null,
                      r.sample_rate ? `${(r.sample_rate / 1000).toFixed(1)} kHz` : null,
                      r.bitrate ? `${Math.round(r.bitrate / 1000)} kbps` : null,
                    ]
                      .filter(Boolean)
                      .join(' · ') || '—'}
                  </td>
                  <td>{r.status ?? '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function TrackQualityProfileBadge({ track }: { track: LibraryV2Track }) {
  const { t } = useTranslation();
  if (!track.file) return null;
  if (track.quality_issue === 'format_not_targeted') {
    return (
      <span
        className={styles.qualityStatusDotBlue}
        title={t('library.page.trackQualityProfileBadge.formatNotTargeted', {
          defaultValue: 'Format not targeted by the effective quality profile',
        })}
      />
    );
  }
  if (track.meets_profile === false) {
    return (
      <span
        className={styles.qualityStatusDotRed}
        title={t('library.page.trackQualityProfileBadge.belowProfile', {
          defaultValue: "Below the album's quality profile",
        })}
      />
    );
  }
  if (track.upgrade_candidate === true) {
    return (
      <span
        className={styles.qualityStatusDotOrange}
        title={t('library.page.trackQualityProfileBadge.upgradeCandidate', {
          defaultValue: 'A higher-quality version may be available (upgrade candidate)',
        })}
      />
    );
  }
  if (track.meets_profile === null) {
    return (
      <span
        className={styles.qualityStatusDotBlue}
        title={t('library.page.trackQualityProfileBadge.qualityUnknown', {
          defaultValue: 'Quality unknown (scan the file to evaluate)',
        })}
      />
    );
  }
  return null;
}

/** dev's page-header back button (style.css .back-btn), on the artist and album pages */
function BackLink({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <div className={`page-header ${styles.backHeader}`}>
      <button type="button" className="back-btn" onClick={onClick}>
        <span>{children}</span>
      </button>
    </div>
  );
}

const IMPORT_STAGE_LABELS: Record<string, () => string> = {
  starting: () =>
    i18nT('library.page.importProgress.stageStarting', { defaultValue: 'Starting import' }),
  artists: () =>
    i18nT('library.page.importProgress.stageArtists', { defaultValue: 'Importing artists' }),
  albums: () =>
    i18nT('library.page.importProgress.stageAlbums', { defaultValue: 'Importing albums' }),
  tracks: () =>
    i18nT('library.page.importProgress.stageTracks', { defaultValue: 'Importing tracks' }),
  tracklists: () =>
    i18nT('library.page.importProgress.stageTracklists', { defaultValue: 'Resolving tracklists' }),
  tags: () => i18nT('library.page.importProgress.stageTags', { defaultValue: 'Reading file tags' }),
  artwork: () =>
    i18nT('library.page.importProgress.stageArtwork', { defaultValue: 'Caching artwork' }),
  done: () => i18nT('library.page.importProgress.stageDone', { defaultValue: 'Finishing import' }),
};

export function describeLibraryV2ImportProgress(state: LibraryV2ImportState): string {
  const stageLabel = IMPORT_STAGE_LABELS[state.stage ?? ''];
  const label = stageLabel
    ? stageLabel()
    : i18nT('library.page.importProgress.importingLibrary', { defaultValue: 'Importing library' });
  if (!Number.isFinite(state.total) || state.total <= 0)
    return i18nT('library.page.importProgress.stageOnly', { defaultValue: '{{label}}…', label });
  const total = Math.max(0, Math.round(state.total));
  const current = Math.min(total, Math.max(0, Math.round(state.current)));
  const percent = clampPercent((current / total) * 100);
  return i18nT('library.page.importProgress.stageWithProgress', {
    defaultValue: '{{label}} · {{current}}/{{total}} · {{percent}}%',
    label,
    current,
    total,
    percent,
  });
}

export function describeLibraryV2ImportCompletion(state: LibraryV2ImportState): string {
  const stats = state.stats;
  if (!stats)
    return i18nT('library.page.importCompletion.complete', { defaultValue: 'Import complete.' });
  const counts = [stats.artists, stats.albums, stats.tracks] as const;
  if (counts.some((value) => typeof value !== 'number'))
    return i18nT('library.page.importCompletion.complete', { defaultValue: 'Import complete.' });
  const summary = [
    i18nT('library.page.importCompletion.artistsCount', {
      count: stats.artists,
      defaultValue_one: '{{count}} artist',
      defaultValue_other: '{{count}} artists',
    }),
    i18nT('library.page.importCompletion.albumsCount', {
      count: stats.albums,
      defaultValue_one: '{{count}} album',
      defaultValue_other: '{{count}} albums',
    }),
    i18nT('library.page.importCompletion.tracksCount', {
      count: stats.tracks,
      defaultValue_one: '{{count}} track',
      defaultValue_other: '{{count}} tracks',
    }),
  ].join(' · ');
  return i18nT('library.page.importCompletion.completeWithSummary', {
    defaultValue: 'Import complete — {{summary}}.',
    summary,
  });
}

/** How the automatic migration is doing, or null when it has nothing to say.
 *
 * An upgrading installation migrates itself in the background, so a user can
 * open this page while it is still running. Without this the page would just
 * look empty, and a failed migration would look like an empty library forever.
 */
export function describeLibraryV2Migration(
  state: LibraryV2ImportState | undefined,
): { tone: 'busy' | 'error'; text: string } | null {
  const bootstrap = state?.bootstrap;
  if (!bootstrap) return null;
  if (bootstrap.status === 'running') {
    const stageLabel = IMPORT_STAGE_LABELS[bootstrap.stage ?? ''];
    const label = stageLabel
      ? stageLabel()
      : i18nT('library.page.libraryMigration.migratingLibrary', {
          defaultValue: 'Migrating your library',
        });
    const total = Math.max(0, Math.round(bootstrap.total));
    if (total <= 0)
      return {
        tone: 'busy',
        text: i18nT('library.page.libraryMigration.migrating', {
          defaultValue: '{{label}}…',
          label,
        }),
      };
    const current = Math.min(total, Math.max(0, Math.round(bootstrap.current)));
    const percent = clampPercent((current / total) * 100);
    return {
      tone: 'busy',
      text: i18nT('library.page.libraryMigration.migratingWithProgress', {
        defaultValue: 'Migrating your library · {{label}} · {{current}}/{{total}} · {{percent}}%',
        label,
        current,
        total,
        percent,
      }),
    };
  }
  if (bootstrap.status === 'failed') {
    return {
      tone: 'error',
      text: i18nT('library.page.libraryMigration.failed', {
        defaultValue:
          'Migrating your library failed: {{error}}. It retries on its own; you can also start it here.',
        error:
          bootstrap.last_error ||
          i18nT('library.page.libraryMigration.unknownError', { defaultValue: 'unknown error' }),
      }),
    };
  }
  return null;
}

export function describeLibraryV2ArtworkCacheProgress(state: LibraryV2ImportState): string {
  const cache = state.artwork_cache;
  if (!Number.isFinite(cache.total) || cache.total <= 0) {
    return i18nT('library.page.artworkCacheProgress.caching', {
      defaultValue: 'Library ready to browse · Caching artwork in the background…',
    });
  }
  const total = Math.max(0, Math.round(cache.total));
  const current = Math.min(total, Math.max(0, Math.round(cache.current)));
  const percent = clampPercent((current / total) * 100);
  return i18nT('library.page.artworkCacheProgress.cachingWithProgress', {
    defaultValue:
      'Library ready to browse · Caching artwork in the background · {{current}}/{{total}} · {{percent}}%',
    current,
    total,
    percent,
  });
}

/** F-13 global Automatic Search action. Upgrade candidates must be mirrored first,
 * then the existing Wishlist processor sees one complete missing+upgrade
 * queue. Starting the processor first creates a race where the just-enqueued
 * upgrades can miss the active cycle. */
/** the global Automatic Search run, shared by its button and the header's
 *  More menu (#1909), so both show the same progress line. */
function useGlobalAutomaticSearch() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  async function run() {
    if (!canWrite) return;
    setBusy(true);
    setMessage(
      t('library.page.automaticSearch.finding', {
        defaultValue: 'Finding missing tracks and quality upgrades…',
      }),
    );
    let upgradesQueued = false;
    try {
      const jobId = await startLibraryV2UpgradeScan();
      const error = await awaitBulkJob(queryClient, jobId);
      if (error) throw new Error(error);
      upgradesQueued = true;
      setMessage(
        t('library.page.automaticSearch.upgradesQueued', {
          defaultValue: 'Upgrades queued · starting Wishlist processing…',
        }),
      );
      await processWishlist();
      setMessage(
        t('library.page.automaticSearch.queued', {
          defaultValue:
            'Missing tracks and quality upgrades are queued; Wishlist processing has started.',
        }),
      );
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    } catch (e) {
      const detail =
        e instanceof Error
          ? e.message
          : t('library.page.automaticSearch.failed', { defaultValue: 'Automatic Search failed' });
      setMessage(
        upgradesQueued
          ? t('library.page.automaticSearch.upgradesQueuedFailed', {
              defaultValue: 'Upgrades queued, but Wishlist processing failed: {{detail}}',
              detail,
            })
          : detail,
      );
    } finally {
      setBusy(false);
    }
  }

  return { canWrite, busy, message, run };
}

export function GlobalAutomaticSearchButton() {
  const { t } = useTranslation();
  const { canWrite, busy, message, run } = useGlobalAutomaticSearch();
  // the library-wide search is the admin's: a member never sees it (#2173)
  if (!canWrite) return null;
  return (
    <span className={styles.automaticSearchWrap}>
      <button
        type="button"
        className={`${styles.btnGhost} ${styles.automaticSearchButton}`}
        data-requires-write=""
        disabled={busy || !canWrite}
        title={t('library.page.automaticSearch.title', {
          defaultValue:
            'Search every missing Wishlist track and every file below its quality-profile cutoff',
        })}
        onClick={() => void run()}
      >
        <SvgIcon name="automatic" />
        {t('library.page.automaticSearch.label', { defaultValue: 'Automatic Search' })}
      </button>
      {message ? (
        <span className={styles.automaticSearchMessage} role="status">
          {message}
        </span>
      ) : null}
    </span>
  );
}

/** the library header's More (#1909). Radio stays out front, it's what you
 *  open your library for; the three library-wide jobs live here with a line
 *  each, instead of four equal buttons a new user had to decode. */
export function LibraryMoreMenu() {
  const { t } = useTranslation();
  const search = useGlobalAutomaticSearch();
  // Watch All adds to the caller's own watchlist: anyone who may wish, not
  // only the admin (a household member watches in the shared library)
  // #2209: a profile without the Watchlist gets no Watch All
  const canWatch = useLibraryV2CanWatch();
  const moreQueryClient = useQueryClient();
  const [exporting, setExporting] = useState(false);
  const [watching, setWatching] = useState(false);
  const item = (key: string, name: string, desc: string) => (
    <span className="sync-more-item" data-library-action={key}>
      <span className="sync-more-name">{name}</span>
      <span className="sync-more-desc">{desc}</span>
    </span>
  );
  return (
    <span className={styles.automaticSearchWrap}>
      <ActionMenu
        align="right"
        className="sync-more-menu"
        trigger={(props) => (
          <button
            type="button"
            className={`${styles.btnGhost} ${styles.automaticSearchButton} library-more-btn`}
            aria-label={t('library.page.libraryMoreMenu.actionsAria', {
              defaultValue: 'More library actions',
            })}
            title={
              search.canWrite
                ? t('library.page.libraryMoreMenu.actionsTitleAdmin', {
                    defaultValue: 'Automatic Search, Watch All, Export and file tag values',
                  })
                : t('library.page.libraryMoreMenu.actionsTitle', {
                    defaultValue: 'Watch All and Export',
                  })
            }
            {...props}
          >
            {t('library.page.libraryMoreMenu.more', { defaultValue: 'More' })}
            <svg
              viewBox="0 0 24 24"
              width="14"
              height="14"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden="true"
            >
              <path d="M6 9l6 6 6-6" />
            </svg>
          </button>
        )}
        items={[
          // the library-wide search is the admin's: a member never sees it (#2173)
          ...(search.canWrite
            ? [
                {
                  key: 'automatic-search',
                  label: item(
                    'automatic-search',
                    t('library.page.automaticSearch.label', { defaultValue: 'Automatic Search' }),
                    t('library.page.automaticSearch.menuDesc', {
                      defaultValue: 'Find missing tracks and better copies of what you have.',
                    }),
                  ),
                  disabled: search.busy,
                  title: t('library.page.automaticSearch.title', {
                    defaultValue:
                      'Search every missing Wishlist track and every file below its quality-profile cutoff',
                  }),
                  onSelect: () => void search.run(),
                },
              ]
            : []),
          ...(canWatch
            ? [
                {
                  key: 'watch-all',
                  label: item(
                    'watch-all',
                    t('library.page.libraryMoreMenu.watchAll', { defaultValue: 'Watch All' }),
                    t('library.page.libraryMoreMenu.watchAllDesc', {
                      defaultValue: 'Add every artist in your library to your Watchlist.',
                    }),
                  ),
                  onSelect: () => setWatching(true),
                },
              ]
            : []),
          {
            key: 'export',
            label: item(
              'export',
              t('library.page.libraryMoreMenu.exportArtists', { defaultValue: 'Export artists' }),
              t('library.page.libraryMoreMenu.exportArtistsDesc', {
                defaultValue: 'Save your artist list as JSON, CSV or text.',
              }),
            ),
            onSelect: () => setExporting(true),
          },
          {
            // #2084: what Use File Tags saved is kept as edits, which keeps
            // enrichment and repairs off those fields. this lets go of all of it
            key: 'release-file-tags',
            label: item(
              'release-file-tags',
              t('library.page.libraryMoreMenu.releaseFileTagValues', {
                defaultValue: 'Release file tag values',
              }),
              t('library.page.libraryMoreMenu.releaseFileTagValuesDesc', {
                defaultValue: 'Let metadata sources and repairs update what Use File Tags saved.',
              }),
            ),
            disabled: !search.canWrite,
            onSelect: () => void releaseLibraryFileTagValues(moreQueryClient),
          },
        ]}
      />
      {search.message ? (
        <span className={styles.automaticSearchMessage} role="status">
          {search.message}
        </span>
      ) : null}
      {watching ? <WatchAllModal onClose={() => setWatching(false)} /> : null}
      {exporting ? (
        <ExportArtistsModal initialScope="library" onClose={() => setExporting(false)} />
      ) : null}
    </span>
  );
}

/** What an empty library actually means right now.
 *
 * On an installation that just upgraded, "empty" almost always means "the
 * migration has not reached this table yet" — telling that user to press
 * Import would be wrong (the button is refused while the migration holds the
 * lock) and alarming. Only a library that genuinely has nothing to migrate
 * gets the call to action.
 */
export function LibraryEmptyState({ pollIntervalMs = 1000 }: { pollIntervalMs?: number }) {
  const { t } = useTranslation();
  const importQuery = useQuery(libraryV2ImportStatusQueryOptions(pollIntervalMs));
  const bootstrap = importQuery.data?.bootstrap;
  const migrating = bootstrap?.status === 'running';
  const failed = bootstrap?.status === 'failed';

  // #2062: a new install has no older library. "Import your existing library"
  // sent those users into a migration with nothing to read, which failed and
  // told them everything was paused. They get the two real ways in instead.
  if (importQuery.data?.has_legacy_source === false && !migrating) {
    return (
      <div className={styles.emptyState}>
        <h2>
          {t('library.page.libraryEmptyState.emptyTitle', {
            defaultValue: 'Your library is empty',
          })}
        </h2>
        <p>
          {t('library.page.libraryEmptyState.emptyBody', {
            defaultValue:
              'Find music in Search and download it, or bring in files you already have from the Import page. Both show up here.',
          })}
        </p>
        <span className={styles.importWrap}>
          <button
            type="button"
            className={styles.btnPrimary}
            onClick={() => void window.navigateToPage?.('search')}
          >
            {t('library.page.libraryEmptyState.openSearch', { defaultValue: 'Open Search' })}
          </button>
          <button
            type="button"
            className={styles.btnGhost}
            onClick={() => void window.navigateToPage?.('import')}
          >
            {t('library.page.libraryEmptyState.openImport', { defaultValue: 'Open Import' })}
          </button>
        </span>
      </div>
    );
  }

  return (
    <div className={styles.emptyState}>
      <h2>
        {migrating
          ? t('library.page.libraryEmptyState.migratingTitle', {
              defaultValue: 'Migrating your library…',
            })
          : failed
            ? t('library.page.libraryEmptyState.failedTitle', {
                defaultValue: 'Your library could not be migrated',
              })
            : t('library.page.libraryEmptyState.emptyTitle', {
                defaultValue: 'Your library is empty',
              })}
      </h2>
      <p>
        {migrating
          ? t('library.page.libraryEmptyState.migratingBody', {
              defaultValue:
                'This runs by itself and continues where it left off after a restart. Artists appear here as they are migrated.',
            })
          : failed
            ? t('library.page.libraryEmptyState.failedBody', {
                defaultValue:
                  'It retries on its own, and continues from where it stopped rather than starting over. You can also start it here.',
              })
            : t('library.page.libraryEmptyState.defaultBody', {
                defaultValue: 'Import your existing library to populate the manager.',
              })}
      </p>
      <ImportButton hasArtists={false} prominent />
    </div>
  );
}

export function ImportButton({
  hasArtists,
  prominent,
  pollIntervalMs = 1000,
}: {
  hasArtists: boolean;
  prominent?: boolean;
  pollIntervalMs?: number;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const canWrite = useLibraryV2CanWrite();
  const importQuery = useQuery(libraryV2ImportStatusQueryOptions(pollIntervalMs));
  const observedRunning = useRef(false);
  const [message, setMessage] = useState<string | null>(null);
  // The endpoint refuses a repeat run over a converged library and names
  // `force` as the way through. Nothing here could send it, so that refusal
  // was a dead end for the one user who legitimately needs to re-run: someone
  // whose catalogue is gone but whose bootstrap row still says done. Offer the
  // force it asks for, and only after it has actually asked.
  const [canForce, setCanForce] = useState(false);
  const startImport = useMutation({
    mutationFn: ({ force }: { force: boolean } = { force: false }) => {
      if (!canWrite)
        throw new Error(
          t('library.page.errors.adminProfile', {
            defaultValue: 'Library changes require the admin profile',
          }),
        );
      return startLibraryV2Import(false, force);
    },
    onMutate: () => setMessage(null),
    onSuccess: () => {
      observedRunning.current = true;
      setCanForce(false);
      return queryClient.invalidateQueries({
        queryKey: [...LIBRARY_V2_QUERY_KEY, 'import-status'],
      });
    },
    onError: (error) => {
      setCanForce(isLibraryV2ImportAlreadyCompleted(error));
      setMessage(
        mutationErrorMessage(
          error,
          t('library.page.importButton.importFailed', { defaultValue: 'Import failed' }),
        ),
      );
    },
  });

  const importState = importQuery.data;
  const running = importState?.running === true;
  const artworkRunning = importState?.artwork_cache?.running === true;
  // The persisted migration may be running in a worker this browser session
  // never started, in which case pressing Import would only be refused.
  const migration = describeLibraryV2Migration(importState);
  const migrating = migration?.tone === 'busy';
  const busy = startImport.isPending || running || migrating;

  useEffect(() => {
    if (!importState) return;
    // UI-01: the AUTOMATIC migration reports itself as `bootstrap.running`,
    // never as `importState.running` (that flag belongs to a manual import
    // started from this browser). Watching only the manual flag meant the
    // completion branch below was never reached for a migration: the page kept
    // whatever the first artist query returned — usually nothing — and went on
    // showing "Your library is empty / Import library" after the catalogue had
    // finished importing. Nothing else brought it back either: the artist query
    // does not poll and refetch-on-focus is off globally. Watch both.
    const bootstrapRunning = importState.bootstrap?.status === 'running';
    if (importState.running || bootstrapRunning) {
      observedRunning.current = true;
      return;
    }
    if (!observedRunning.current) return;
    observedRunning.current = false;
    if (importState.error || importState.stage === 'failed') {
      setMessage(
        t('library.page.importButton.failedWithError', {
          defaultValue: 'Failed: {{error}}',
          error:
            importState.error ||
            t('library.page.importButton.importFailed', { defaultValue: 'Import failed' }),
        }),
      );
      return;
    }
    if (importState.bootstrap?.status === 'failed') {
      // The automatic migration reports its own failure through the migration
      // banner and retries on its own; do not overwrite that with a
      // manual-import completion message.
      return;
    }
    setMessage(describeLibraryV2ImportCompletion(importState));
    void invalidateLibraryV2(queryClient);
  }, [importState, queryClient]);

  const statusMessage = running
    ? describeLibraryV2ImportProgress(importState)
    : startImport.isPending
      ? t('library.page.importButton.startingImport', { defaultValue: 'Starting import…' })
      : migration
        ? migration.text
        : artworkRunning && importState
          ? `${message ? `${message} ` : ''}${describeLibraryV2ArtworkCacheProgress(importState)}`
          : importState?.artwork_cache?.error
            ? `${message ? `${message} ` : `${t('library.page.importButton.libraryReady', { defaultValue: 'Library ready to browse.' })} `}${t('library.page.importButton.artworkFailed', { defaultValue: 'Artwork caching failed; covers will load on demand.' })}`
            : message;
  const progress =
    running && importState.total > 0
      ? clampPercent((importState.current / importState.total) * 100)
      : migrating && importState?.bootstrap && importState.bootstrap.total > 0
        ? clampPercent((importState.bootstrap.current / importState.bootstrap.total) * 100)
        : artworkRunning && importState.artwork_cache.total > 0
          ? clampPercent(
              (importState.artwork_cache.current / importState.artwork_cache.total) * 100,
            )
          : null;

  // Once lib2 contains artists it is the live catalogue, not a mirror that
  // needs an ongoing "Re-import" action. Keep this component mounted while an
  // import/migration is active so its progress remains visible, and keep the
  // empty-state trigger below for installations that genuinely have nothing.
  // Completion/artwork/error text may still be useful without presenting a
  // misleading action that starts the legacy bootstrap again. A failed upgrade
  // keeps its button: its text says you can start it here.
  const failed = migration?.tone === 'error';
  const hideImportAction =
    hasArtists && !running && !migrating && !failed && !startImport.isPending;
  const showStatusOnly = hideImportAction && Boolean(statusMessage);

  if (hideImportAction && !showStatusOnly) return null;

  return (
    <span className={styles.importWrap}>
      {!hideImportAction ? (
        <button
          type="button"
          className={prominent ? styles.btnPrimary : styles.btnGhost}
          data-requires-write=""
          disabled={busy || artworkRunning || !canWrite}
          title={
            migrating
              ? t('library.page.importButton.migratingTitle', {
                  defaultValue: 'Your library is being migrated in the background',
                })
              : undefined
          }
          onClick={() => {
            if (canWrite) startImport.mutate({ force: false });
          }}
        >
          {migrating
            ? t('library.page.importButton.migrating', { defaultValue: 'Migrating…' })
            : busy
              ? t('library.page.importButton.importing', { defaultValue: 'Importing…' })
              : failed
                ? t('library.page.importButton.retryNow', { defaultValue: 'Retry now' })
                : t('library.page.importButton.importLibrary', { defaultValue: 'Import library' })}
        </button>
      ) : null}
      {canForce && !hideImportAction ? (
        <button
          type="button"
          className={styles.btnGhost}
          data-requires-write=""
          disabled={busy || artworkRunning || !canWrite}
          title={t('library.page.importButton.forceTitle', {
            defaultValue:
              'Runs the migration again over the existing catalogue. A re-run only fills gaps; it never overwrites what the library has learned since.',
          })}
          onClick={() => {
            if (canWrite) startImport.mutate({ force: true });
          }}
        >
          {t('library.page.importButton.importAnyway', { defaultValue: 'Import anyway' })}
        </button>
      ) : null}
      {statusMessage ? (
        <span className={styles.importStatus} role="status" aria-live="polite">
          <span className={styles.importMsg}>{statusMessage}</span>
          {progress !== null ? (
            <progress
              className={styles.importProgress}
              max={100}
              value={progress}
              aria-label={statusMessage}
            />
          ) : null}
          {(running || artworkRunning) && importQuery.isError ? (
            <span className={styles.importPollError}>
              {t('library.page.importButton.statusUnavailable', {
                defaultValue: 'Status unavailable; retrying…',
              })}
            </span>
          ) : null}
        </span>
      ) : null}
    </span>
  );
}
