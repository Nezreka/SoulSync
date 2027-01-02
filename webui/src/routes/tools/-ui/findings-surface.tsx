/**
 * The findings surface — library health, the grouped inbox, and the finding
 * list that lives inside whichever group is open.
 *
 * This replaced a flat, paginated wall of rows. What it keeps from that
 * version, deliberately:
 *
 * 1. **Fix All runs in the background.** At library scale a synchronous
 *    fix-all outlives every browser and proxy timeout, and the user was told
 *    it failed while the server quietly kept fixing. The start endpoint
 *    returns immediately, a 2s poll drives the bulk bar, and a reload mid-run
 *    picks the progress back up (`_checkBulkFixResume`).
 * 2. Every per-row behaviour — select, fix (with its per-type prompts),
 *    dismiss, detail expansion, pagination. The open group hosts the SAME
 *    list component, scoped by `finding_type`, so none of it was rebuilt.
 *
 * What it drops, deliberately:
 *
 * - The auto-switch-to-All-Status notice. It existed because an empty pending
 *   list looked like a bug; the status segmented control now shows the count
 *   in every status at all times, so "why is this empty" answers itself and
 *   the filter never changes itself behind the user's back.
 * - The four count pills and the per-job chips. Counts moved into the status
 *   control; per-job counts belong on the job's own card.
 *
 * Bulk scoping is now by finding TYPE rather than by job, which is what makes
 * a one-click group fix safe: `fix_action` means different things per type
 * ('delete' removes a file for an orphan, and names the track to KEEP for a
 * duplicate), so the backend refuses an action that spans more than one type.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { SHELL_LIBRARY_SCOPE_CHANGED_EVENT } from '@/platform/shell/bridge';

import type { FindingAlbumGroup, FindingsQuery, FindingsViewScope } from '../-tools.api';
import type { FindingGroup, FindingTypeInfo } from '../-tools.groups';
import type {
  BulkFixStatus,
  CacheHealthStats,
  RepairFinding,
  RepairJob,
  RepairJobRun,
} from '../-tools.types';
import type { CoverApplyTarget } from './cover-art-finding';

import {
  bulkFindingAction,
  clearFindings,
  dismissFinding,
  dismissFindingType,
  fetchBulkFixStatus,
  fetchCacheHealth,
  fetchFindingCounts,
  fetchFindingGroups,
  fetchFindingTypes,
  fetchKeepBestSummary,
  fetchRepairFindings,
  fetchPathMismatchScope,
  fixFinding,
  reopenFinding,
  undoFinding,
  reopenFindingsBulk,
  setAutoFix,
  startBulkFix,
  stopBulkFix,
} from '../-tools.api';
import {
  bulkFixLoopMessage,
  bulkFixRunMessage,
  cacheHealthLabel,
  cacheHealthScore,
  findingFilePath,
  findingRedownloadTrackId,
  findingRowFixLabel,
  findingStatusBadge,
  findingTypeLabel,
  findingsBulkBarState,
  findingsPagination,
  formatCacheAge,
  MASS_ORPHAN_THRESHOLD,
  normalizeFindingsPageSize,
  REPAIR_DEFAULT_PAGE_SIZE,
  REPAIR_PAGE_SIZE_OPTIONS,
} from '../-tools.core';
import { describeFinding, readApplied, tagChangeLabel } from '../-tools.finding-copy';
import {
  fixAllSafePlan,
  jobFilterOptions,
  safeFixablePending,
  visibleGroups,
} from '../-tools.groups';
import {
  needsYouLine,
  recordingPairs,
  tallyFindings,
  tallySummary,
} from '../-tools.keep-best-bulk';
import { useToolsMedia } from '../-tools.media';
import { keepShelfLifeTitle, shelfLifePhrase, startShelfLifeDelete } from '../-video-tools.api';
import { RedownloadModal } from '../../artist-detail/-ui/redownload-modal';
import { AlbumInspectionTray, groupIdentity } from './album-inspection-tray';
import { FindingArt } from './finding-art';
import { FindingDetail } from './finding-detail';
import {
  ReidentifyFindingModal,
  needsReidentify,
  TYPE_ACOUSTID,
  TYPE_BACKFILL,
  TYPE_DEAD,
  TYPE_ORPHAN,
  TYPE_QUALITY,
  TYPE_RETAG,
  TYPE_SHELF_LIFE,
  useFindingFix,
} from './finding-fix';
import { useFindingPrompts } from './finding-prompts';
import { FindingsAlbumGrid } from './findings-album-grid';
import { FindingsInbox } from './findings-inbox';
import { HealthHero } from './health-hero';
import { ShelfLifeCleanupDialog } from './shelf-life-cleanup';
import { VideoFindingDetail } from './video-finding-detail';

function toast(message: string, type = 'info') {
  window.showToast?.(message, type);
}

// moved to finding-fix, which Simple mode shares (review 5 W3-TT-3)
export { openSuspectAlbum } from './finding-fix';

/** The vanilla's poll interval for a background Fix All run. */
const BULK_FIX_POLL_MS = 2000;

/** how long the undo bar stays after a dismiss. */
const UNDO_MS = 8000;

/** a dialog is up (a confirm, a prompt, the reidentify modal). the shell keeps
 *  hidden and faded dialogs in the page, so presence alone means nothing: the
 *  element and every ancestor must actually be showing and clickable. */
function visibleDialogOpen(): boolean {
  const candidates = document.querySelectorAll<HTMLElement>(
    '[role="dialog"], [aria-modal="true"], .repair-help-overlay',
  );
  for (const el of candidates) {
    let node: HTMLElement | null = el;
    let shown = true;
    while (node && node !== document.body) {
      const style = window.getComputedStyle(node);
      if (
        node.hidden ||
        style.display === 'none' ||
        style.visibility === 'hidden' ||
        style.opacity === '0' ||
        style.pointerEvents === 'none'
      ) {
        shown = false;
        break;
      }
      node = node.parentElement;
    }
    if (shown) return true;
  }
  return false;
}

const PAGE_SIZE_KEY = 'repairFindingsPageSize';

function readStoredPageSize(): number {
  try {
    return normalizeFindingsPageSize(localStorage.getItem(PAGE_SIZE_KEY));
  } catch {
    return REPAIR_DEFAULT_PAGE_SIZE;
  }
}

/** Above this many files, a whole-group orphan DELETE goes through the
 *  type-the-phrase dialog. Same number the filter-wide Fix All has always
 *  used; the group button is that button's successor, so it inherits the
 *  gate rather than inventing a stricter one. */
const GROUP_MASS_DELETE_THRESHOLD = 50;

const STATUS_SEGMENTS = [
  {
    value: 'pending',
    get label() {
      return i18nT('tools.findings.statusSegments.pending', { defaultValue: 'Open' });
    },
  },
  {
    value: 'resolved',
    get label() {
      return i18nT('tools.findings.statusSegments.resolved', { defaultValue: 'Fixed' });
    },
  },
  {
    value: 'dismissed',
    get label() {
      return i18nT('tools.findings.statusSegments.dismissed', { defaultValue: 'Dismissed' });
    },
  },
  {
    value: '',
    get label() {
      return i18nT('tools.findings.statusSegments.all', { defaultValue: 'All' });
    },
  },
] as const;

const VIDEO_SORT_OPTIONS = [
  {
    value: 'newest',
    get label() {
      return i18nT('tools.findings.videoSortOptions.newest', { defaultValue: 'Newest first' });
    },
  },
  {
    value: 'oldest',
    get label() {
      return i18nT('tools.findings.videoSortOptions.oldest', { defaultValue: 'Oldest first' });
    },
  },
  {
    value: 'severity',
    get label() {
      return i18nT('tools.findings.videoSortOptions.severity', { defaultValue: 'Severity' });
    },
  },
  {
    value: 'title',
    get label() {
      return i18nT('tools.findings.videoSortOptions.title', { defaultValue: 'Title' });
    },
  },
  {
    value: 'path',
    get label() {
      return i18nT('tools.findings.videoSortOptions.path', { defaultValue: 'File path' });
    },
  },
] as const;

const SORT_OPTIONS = [
  {
    value: 'newest',
    get label() {
      return i18nT('tools.findings.sortOptions.newest', { defaultValue: 'Newest first' });
    },
  },
  {
    value: 'oldest',
    get label() {
      return i18nT('tools.findings.sortOptions.oldest', { defaultValue: 'Oldest first' });
    },
  },
  {
    value: 'severity',
    get label() {
      return i18nT('tools.findings.sortOptions.severity', { defaultValue: 'Severity' });
    },
  },
  // Severity alone could never order an upgrade backlog - every below-profile
  // track is 'info', so they all tied and fell back to scan order. These two
  // sort on the audio itself.
  {
    value: 'quality',
    get label() {
      return i18nT('tools.findings.sortOptions.quality', { defaultValue: 'Worst quality first' });
    },
  },
  {
    value: 'quality_desc',
    get label() {
      return i18nT('tools.findings.sortOptions.qualityDesc', {
        defaultValue: 'Best quality first',
      });
    },
  },
  {
    value: 'path',
    get label() {
      return i18nT('tools.findings.sortOptions.path', { defaultValue: 'File path' });
    },
  },
] as const;

const TYPE_DUPLICATE_RELEASES = 'native_duplicate_releases';
/** many at once: the server merges the pairs it can prove and leaves the rest */
const MERGE_PROVEN = 'merge-proven';

/** #2179: duplicates a Keep Best all can't act on by itself, first */
const NEEDS_YOU_SORT = {
  value: 'needs_you',
  get label() {
    return i18nT('tools.findings.needsYouSort.needsYouFirst', {
      defaultValue: 'Needs you first',
    });
  },
} as const;

/** the fix action for a bulk Keep Best choice. unticked, moving follows the
 *  job setting: the scan planned each finding with it, so the counts the
 *  prompt showed are the run's */
export function keepBestAction(choice: { move: boolean; confirm: boolean }): string {
  return `keep_best${choice.confirm ? ':confirmed' : ''}${choice.move ? ':move' : ''}`;
}

/**
 * the newest finished run, as a key. the run history reloads when a job
 * finishes (#1144); when this changes, a job just landed findings.
 */
export function latestRunKey(runs: readonly RepairJobRun[]): string {
  let newest: RepairJobRun | null = null;
  for (const run of runs) {
    if (!run.finished_at) continue;
    if (!newest || String(run.finished_at) > String(newest.finished_at)) newest = run;
  }
  return newest ? `${newest.id ?? ''}@${newest.finished_at}` : '';
}

export interface FindingsSurfaceProps {
  /** The job list, for the job filter. */
  jobs: RepairJob[];
  /** Run history — the hero's trend line reads findings-per-run off it. */
  runs: RepairJobRun[];
  /** Library size, for the per-1,000-tracks health normalisation. */
  trackCount: number | null;
  /** What that size is OF, when it isn't tracks ("8,864 movies · 105,472
   *  episodes"). */
  sizeLabel?: string | null;
  /** A jump from the run history: scope the surface to one job's open
   *  findings. The token re-fires the same job. */
  focusJob?: {
    jobId: string;
    token: number;
    query?: string;
    severity?: string;
    findingType?: string;
  } | null;
  /** `updateRepairStatus()` — refresh the pending badge after any mutation. */
  onStatusChanged: () => void;
  /** Default view mode: 'albums' (default for UI) or 'inbox' (default for unit tests). */
  defaultView?: 'albums' | 'inbox' | 'table';
}

export function FindingsSurface({
  jobs,
  runs,
  trackCount,
  sizeLabel,
  focusJob,
  onStatusChanged,
  defaultView,
}: FindingsSurfaceProps) {
  const { t } = useTranslation();
  const media = useToolsMedia();
  const video = media === 'video';
  /** job_id → display name, falling back to a de-underscored id for a job the
   *  list hasn't loaded (or one that has since been removed). */
  const jobLabel = useCallback(
    (jobId: string) =>
      jobs.find((job) => job.job_id === jobId)?.display_name || (jobId || '').replace(/_/g, ' '),
    [jobs],
  );

  const [jobFilter, setJobFilter] = useState('');
  const [severityFilter, setSeverityFilter] = useState('');
  const [statusFilter, setStatusFilter] = useState('pending');
  const [sort, setSort] = useState('newest');
  const [query, setQuery] = useState('');
  const [pageSize, setPageSize] = useState(readStoredPageSize);
  const [page, setPage] = useState(0);

  const [viewMode, setViewMode] = useState<'albums' | 'inbox' | 'table'>(() => {
    // the album grid only holds findings that recorded an album, so as the
    // landing view it hid everything else: 134 orphan files were simply not
    // on screen. issue types shows every finding, so that's where you land,
    // and albums is a lens you pick (music only, video has no albums).
    if (defaultView && !(video && defaultView === 'albums')) return defaultView;
    try {
      const saved = localStorage.getItem('soulsync-findings-view-mode');
      if (saved === 'inbox' || saved === 'table') return saved;
      if (saved === 'albums' && !video) return saved;
    } catch {}
    return 'inbox';
  });

  const changeViewMode = (mode: 'albums' | 'inbox' | 'table') => {
    setViewMode(mode);
    try {
      localStorage.setItem('soulsync-findings-view-mode', mode);
    } catch {}
  };

  const [selectedAlbum, setSelectedAlbum] = useState<FindingAlbumGroup | null>(null);
  /** findings the album grid holds, so the albums view can say how many it
   *  CAN'T show. null until the grid loads, or when the server capped it. */
  const [albumCovered, setAlbumCovered] = useState<number | null>(null);
  const [redownloadFinding, setRedownloadFinding] = useState<RepairFinding | null>(null);
  const redownloadTrackId = redownloadFinding ? findingRedownloadTrackId(redownloadFinding) : null;

  /** Which group is expanded. Exactly one at a time: the open group hosts the
   *  single finding list, which is what lets every row feature survive
   *  unchanged instead of being rebuilt per group. */
  const [openType, setOpenType] = useState('');
  // list | album | artist. Resets whenever a different type is opened, because
  // a grouping that made sense for upgrades rarely does for the next type.
  const [groupView, setGroupView] = useState<'list' | 'album' | 'artist'>('list');
  /** an album or artist card drilled into from the grouped view: the open
   *  type's rows of that one group, by the grid's own key. it used to put the
   *  name in the search box, which escaped the type and listed every type's
   *  rows whose text held the name, for select all and Fix Selected to act
   *  on (review 5 W3-TT-2). */
  const [drill, setDrill] = useState<NonNullable<FindingsQuery['group']> | null>(null);

  const [groups, setGroups] = useState<FindingGroup[]>([]);
  /** the inbox rows: `groups` again, unless a job or severity filter is set,
   *  then counted by the server for those filters. a row's count is what its
   *  Fix all / Dismiss all / Reopen all act on, and only the server knows how
   *  many of a type's rows came from one job (review 5 W3-TT). the hero
   *  keeps the whole library. */
  const [inboxGroups, setInboxGroups] = useState<FindingGroup[]>([]);
  const [groupsLoaded, setGroupsLoaded] = useState(false);
  const [types, setTypes] = useState<FindingTypeInfo[]>([]);
  const [items, setItems] = useState<RepairFinding[] | null>(null);
  const [total, setTotal] = useState(0);
  /**
   * The page the SERVER echoed back, which is what the pagination is built
   * on. It is normally the page we asked for, but if the backend ever clamps
   * an out-of-range request the highlight and the prev/next arithmetic must
   * follow the server, not the ask.
   */
  const [serverPage, setServerPage] = useState(0);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [counts, setCounts] = useState<Awaited<ReturnType<typeof fetchFindingCounts>> | null>(null);
  const [cacheHealth, setCacheHealth] = useState<CacheHealthStats | null>(null);

  const [selected, setSelected] = useState<ReadonlySet<number>>(() => new Set());
  const [expanded, setExpanded] = useState<ReadonlySet<number>>(() => new Set());
  const [busyFix, setBusyFix] = useState<ReadonlySet<number>>(() => new Set());
  const [reidentifyingFinding, setReidentifyingFinding] = useState<RepairFinding | null>(null);

  const [bulkRun, setBulkRun] = useState<BulkFixStatus | null>(null);
  const bulkTimer = useRef<ReturnType<typeof setInterval> | null>(null);

  const prompts = useFindingPrompts();

  /** the last dismiss, offered back for a few seconds. dismiss means "never
   *  raise this again", which is only fair to make one click if it's one
   *  click to take back. */
  const [undo, setUndo] = useState<{ ids: number[]; label: string; token: number } | null>(null);
  /** the Shelf Life cleanup picker: undefined = closed, null = every open
   *  finding, a list = the findings picked in the list */
  const [shelfLifePick, setShelfLifePick] = useState<number[] | null | undefined>(undefined);
  const offerUndo = useCallback((ids: number[], label: string) => {
    setUndo((previous) => ({ ids, label, token: (previous?.token || 0) + 1 }));
  }, []);
  useEffect(() => {
    if (!undo) return;
    const timer = setTimeout(
      () => setUndo((current) => (current?.token === undo.token ? null : current)),
      UNDO_MS,
    );
    return () => clearTimeout(timer);
  }, [undo]);

  /** row lookups from callbacks that shouldn't re-create on every page load */
  const itemsRef = useRef<RepairFinding[] | null>(null);

  const typeMap = useMemo(() => {
    const map = new Map<string, FindingTypeInfo>();
    for (const info of types) map.set(info.type, info);
    return map;
  }, [types]);
  const typeInfo = useCallback((findingType: string) => typeMap.get(findingType), [typeMap]);

  /** the row's fix button label, or null when the row has none. the catalog
   *  decides (it knows every fixable type); the old client list is only the
   *  fallback before the catalog has loaded, and only on music. */
  const rowFixLabel = useCallback(
    (finding: RepairFinding): string | null => {
      const special = findingRowFixLabel(finding);
      if (
        special === i18nT('tools.core.openAlbum', { defaultValue: 'Open album' }) ||
        special === i18nT('tools.core.deleteFile', { defaultValue: 'Delete File' })
      ) {
        return special;
      }
      const info = typeMap.get(finding.finding_type);
      if (info) {
        return info.fixable ? info.verb || t('tools.findings.fix', { defaultValue: 'Fix' }) : null;
      }
      return video ? null : special;
    },
    [t, typeMap, video],
  );
  const rowCanFix = (finding: RepairFinding) => Boolean(rowFixLabel(finding));

  /** A non-empty search escapes the grouping: people search for a path or a
   *  title, not for a category, and making them guess the category first is
   *  the failure the inbox is supposed to remove. */
  const searching = query.trim().length > 0;
  const listType = searching ? '' : openType;
  // "needs you first" is a duplicates sort (#2179): another list goes back
  // to newest rather than show a sort its menu does not have
  const sortMissing = sort === 'needs_you' && listType !== 'native_duplicate_tracks';
  useEffect(() => {
    if (sortMissing) setSort('newest');
  }, [sortMissing]);
  /** a drill-in only narrows the open type's list; a search leaves both */
  const activeDrill = !searching && openType ? drill : null;

  /** what the list shows, sent with Fix Selected / Dismiss Selected so the
   *  server can refuse a row the view no longer lists (review 5 W3-TT) */
  const viewScope = useMemo<FindingsViewScope>(
    () => ({
      jobId: jobFilter,
      status: statusFilter,
      severity: severityFilter,
      findingType: listType,
      q: query.trim(),
      group: activeDrill ?? undefined,
    }),
    [activeDrill, jobFilter, listType, query, severityFilter, statusFilter],
  );
  /** the inbox's filters, for the group-row bulk buttons */
  const groupFilters = useMemo(
    () => ({ jobId: jobFilter || undefined, severity: severityFilter || undefined }),
    [jobFilter, severityFilter],
  );

  // ── Loading ────────────────────────────────────────────────────────────────

  /** Set below, so `loadCounts` can call the watcher without the two
   *  useCallbacks depending on each other in a cycle. */
  const watchBulkFixRef = useRef<() => void>(() => {});

  const loadCounts = useCallback(async () => {
    // `_checkBulkFixResume` runs at the TOP of every dashboard load, not just
    // on open — so a run started from another tab is picked up by the next
    // refresh rather than only by a re-entry into this page.
    void fetchBulkFixStatus().then((status) => {
      if (status?.running) watchBulkFixRef.current();
    });
    try {
      setCounts(await fetchFindingCounts());
    } catch {
      setCounts(null);
      return;
    }
    // the metadata cache is the music side's
    if (!video) setCacheHealth(await fetchCacheHealth());
  }, [video]);

  const groupsToken = useRef(0);
  const loadGroups = useCallback(async () => {
    // a filter changed while an older load was out: the newest wins
    const token = ++groupsToken.current;
    const filtered = Boolean(jobFilter || severityFilter);
    const [all, narrowed] = await Promise.all([
      fetchFindingGroups(),
      filtered ? fetchFindingGroups({ jobId: jobFilter, severity: severityFilter }) : null,
    ]);
    if (token !== groupsToken.current) return;
    setGroups(all);
    setInboxGroups(narrowed ?? all);
    setGroupsLoaded(true);
  }, [jobFilter, severityFilter]);

  const loadFindings = useCallback(async () => {
    // Nothing is open and nothing is being searched: the inbox IS the view,
    // and fetching 30 rows nobody asked to see was most of what made the old
    // page slow to arrive.
    // the flat list is the one view that asks for every finding at once. it
    // sat on "Loading findings..." for good, because this early return only
    // knew about a search and an opened type.
    if (!searching && !openType && viewMode !== 'table') {
      setItems(null);
      setTotal(0);
      return;
    }
    try {
      const data = await fetchRepairFindings({
        jobId: jobFilter,
        severity: severityFilter,
        status: statusFilter,
        findingType: listType,
        sort,
        q: query.trim(),
        group: activeDrill ?? undefined,
        page,
        limit: pageSize,
      });
      setLoadError(null);
      setSelected(new Set());
      setBusyFix(new Set());
      setTotal(data.total);
      setServerPage(data.page);
      itemsRef.current = data.items;
      setItems(data.items);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : String(error));
    }
  }, [
    activeDrill,
    jobFilter,
    listType,
    openType,
    page,
    pageSize,
    query,
    searching,
    severityFilter,
    sort,
    statusFilter,
    viewMode,
  ]);

  const refreshAll = useCallback(() => {
    setSelected(new Set());
    void loadCounts();
    void loadGroups();
    void loadFindings();
    onStatusChanged();
  }, [loadCounts, loadFindings, loadGroups, onStatusChanged]);

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    const changed = () => {
      timer ??= setTimeout(() => {
        timer = undefined;
        void loadCounts();
        void loadGroups();
        if (!selectedCount.current) void loadFindings();
      }, 500);
    };
    window.addEventListener('ss:library-changed', changed);
    return () => {
      window.removeEventListener('ss:library-changed', changed);
      clearTimeout(timer);
    };
  }, [loadCounts, loadGroups, loadFindings]);

  // G16-4: another library picked in the header. every count, group and row
  // was the old library's, and Fix All acted on what was on screen; a
  // selection from the old library is dropped, never carried over
  // review 4 R4-E-1: the album grids load on their own token, and an open
  // album tray is a selection too
  useEffect(() => {
    const switched = () => {
      setSelectedAlbum(null);
      setRefreshToken((token) => token + 1);
      refreshAll();
    };
    window.addEventListener(SHELL_LIBRARY_SCOPE_CHANGED_EVENT, switched);
    return () => window.removeEventListener(SHELL_LIBRARY_SCOPE_CHANGED_EVENT, switched);
  }, [refreshAll]);

  // a job finished: its findings only showed after a page refresh (#1386).
  // any change after the first render counts, even from no runs at all (a
  // fresh install's first job); the history arriving on open costs one
  // extra small reload. scheduled jobs finish in the background too, so the
  // open list only reloads when nothing's ticked: reloading it clears the
  // selection you were building
  const [refreshToken, setRefreshToken] = useState(0);
  const runKey = latestRunKey(runs);
  const seenRunKey = useRef<string | null>(null);
  const selectedCount = useRef(0);
  selectedCount.current = selected.size;
  useEffect(() => {
    const previous = seenRunKey.current;
    seenRunKey.current = runKey;
    if (previous === null || previous === runKey) return;
    void loadCounts();
    void loadGroups();
    if (selectedCount.current === 0) void loadFindings();
    onStatusChanged();
    setRefreshToken((token) => token + 1);
  }, [runKey, loadCounts, loadGroups, loadFindings, onStatusChanged]);

  // ── The background Fix All run ─────────────────────────────────────────────

  const watchBulkFixRun = useCallback(() => {
    if (bulkTimer.current) return; // already watching

    const poll = async () => {
      const status = await fetchBulkFixStatus();
      if (!status) return; // transient — keep polling

      if (status.running) {
        setBulkRun(status);
        return;
      }

      // Finished, or nothing ever ran on this server.
      if (bulkTimer.current) clearInterval(bulkTimer.current);
      bulkTimer.current = null;
      setBulkRun(null);
      if (status.total) {
        const { message, type } = bulkFixRunMessage(status);
        toast(message, type);
      }
      refreshAll();
    };

    bulkTimer.current = setInterval(() => void poll(), BULK_FIX_POLL_MS);
    void poll();
  }, [refreshAll]);

  watchBulkFixRef.current = watchBulkFixRun;

  useEffect(
    () => () => {
      if (bulkTimer.current) clearInterval(bulkTimer.current);
      bulkTimer.current = null;
    },
    [],
  );

  useEffect(() => {
    void loadCounts();
  }, [loadCounts]);

  useEffect(() => {
    void loadGroups();
  }, [loadGroups]);

  useEffect(() => {
    void fetchFindingTypes().then(setTypes);
  }, []);

  useEffect(() => {
    void loadFindings();
  }, [loadFindings]);

  /** Arriving from a run row or Studio Triage Center. Reset everything that could hide
   *  the rows the user just asked for. */
  useEffect(() => {
    if (!focusJob) return;
    setJobFilter(focusJob.jobId || '');
    setStatusFilter('pending');
    setSeverityFilter(focusJob.severity ?? '');
    setQuery(focusJob.query ?? '');
    setOpenType(focusJob.findingType ?? '');
    setPage(0);
  }, [focusJob]);

  // ── Filters ────────────────────────────────────────────────────────────────

  const changePageSize = useCallback((value: string) => {
    const size = normalizeFindingsPageSize(value);
    setPageSize(size);
    try {
      localStorage.setItem(PAGE_SIZE_KEY, String(size));
    } catch {
      // Private-mode storage failures are non-fatal, as in the vanilla.
    }
    setPage(0);
  }, []);

  const toggleOpenGroup = useCallback((findingType: string) => {
    setOpenType((current) => (current === findingType ? '' : findingType));
    setPage(0);
    setSelected(new Set());
  }, []);

  /** A bar segment click opens that group and scrolls it into view. */
  const pickType = useCallback((findingType: string) => {
    setOpenType(findingType);
    // The bar is built from PENDING rows, so a click from it means "show me
    // these" — landing on a group the dismissed filter then hides would look
    // like the click did nothing.
    setStatusFilter('pending');
    setPage(0);
    // Deferred: the group's body only exists after the state lands.
    setTimeout(() => {
      document
        .getElementById(`repair-group-${findingType}`)
        // Optional-called: jsdom has no scrollIntoView, and scrolling is not
        // worth throwing inside a timer nobody is awaiting.
        ?.scrollIntoView?.({ behavior: 'smooth', block: 'nearest' });
    }, 60);
  }, []);

  // ── Selection ──────────────────────────────────────────────────────────────

  const toggleSelect = useCallback((id: number, checked: boolean) => {
    setSelected((current) => {
      const next = new Set(current);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);

  const toggleSelectAll = useCallback(
    (checked: boolean) => {
      setSelected(checked ? new Set((items || []).map((finding) => finding.id)) : new Set());
    },
    [items],
  );

  const toggleDetail = useCallback((id: number) => {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);

  // ── Per-finding actions ────────────────────────────────────────────────────

  const dismissOne = useCallback(
    async (id: number) => {
      try {
        await dismissFinding(id);
      } catch (error) {
        // Was a bare `return`: the row stayed put with no toast and no
        // refresh, so a failed dismiss was indistinguishable from a missed
        // click, and people clicked it again and again.
        toast(
          t('tools.findings.couldNotDismissFinding', {
            error: (error as Error).message,
            defaultValue: 'Could not dismiss finding: {{error}}',
          }),
          'error',
        );
        return;
      }
      const title = itemsRef.current?.find((finding) => finding.id === id)?.title;
      offerUndo(
        [id],
        title
          ? t('tools.findings.dismissedFindingTitle', {
              title,
              defaultValue: 'Dismissed "{{title}}"',
            })
          : t('tools.findings.findingDismissed', { defaultValue: 'Finding dismissed' }),
      );
      refreshAll();
    },
    [offerUndo, refreshAll, t],
  );

  // Shelf Life's Keep: the title is kept for good (by TMDB id), its finding
  // leaves the open list, and the job never flags it while it is kept
  const keepShelfLife = useCallback(
    async (finding: RepairFinding) => {
      const details = finding.details || {};
      const kind = typeof details.kind === 'string' ? details.kind : '';
      const itemId = Number(details.item_id);
      if (!kind || !Number.isFinite(itemId)) return;
      let result: { success?: boolean; error?: string };
      try {
        result = await keepShelfLifeTitle(kind, itemId);
      } catch (error) {
        toast(
          t('tools.findings.couldNotKeepItWithError', {
            error: (error as Error).message,
            defaultValue: 'Could not keep it: {{error}}',
          }),
          'error',
        );
        return;
      }
      if (!result.success) {
        toast(
          result.error || t('tools.findings.couldNotKeepIt', { defaultValue: 'Could not keep it' }),
          'error',
        );
        return;
      }
      const name = typeof details.title === 'string' ? details.title : finding.title;
      toast(
        t('tools.findings.keptShelfLifeTitle', {
          name,
          defaultValue: 'Kept "{{name}}". Shelf Life won\'t flag it while it\'s kept.',
        }),
        'success',
      );
      refreshAll();
    },
    [refreshAll, t],
  );

  const runUndo = useCallback(async () => {
    const current = undo;
    if (!current) return;
    setUndo(null);
    let back = 0;
    for (const id of current.ids) {
      if (await reopenFinding(id)) back += 1;
    }
    toast(
      back
        ? t('tools.findings.broughtBackFindings', {
            count: back,
            formatted: back.toLocaleString(),
            defaultValue_one: 'Brought back {{formatted}} finding',
            defaultValue_other: 'Brought back {{formatted}} findings',
          })
        : t('tools.findings.couldNotUndoThat', { defaultValue: 'Could not undo that' }),
      back ? 'success' : 'error',
    );
    refreshAll();
  }, [refreshAll, t, undo]);

  /** Take back a fix: the old tag values go into the file again. It asks
   *  first, with every value it will write, because it changes the file. */
  const undoOne = useCallback(
    async (finding: RepairFinding) => {
      const applied = readApplied(finding.details);
      if (!applied) return;
      // the files of one album mostly take back the same words: said once
      const lines = [
        ...new Set(
          applied.files.flatMap((file) =>
            file.fields.map(
              (field) =>
                `${tagChangeLabel(field)}: ${field.after || t('tools.findings.emptyValue', { defaultValue: 'empty' })} → ${field.before || t('tools.findings.emptyValue', { defaultValue: 'empty' })}`,
            ),
          ),
        ),
      ];
      const cover = applied.files.some((file) => file.cover);
      const coverNote = cover
        ? t('tools.findings.undoTagsCoverNote', {
            defaultValue: '\n\nThe cover that was embedded stays. The old picture was not kept.',
          })
        : '';
      const confirmed = await window.showConfirmDialog?.({
        title: t('tools.findings.undoTagsTitle', {
          defaultValue: 'Undo these tag changes?',
        }),
        message: t('tools.findings.undoTagsMessage', {
          lines: lines.join('\n'),
          coverNote,
          defaultValue:
            'The old values are written back into the file and this finding reopens.\n\n{{lines}}{{coverNote}}',
        }),
        confirmText: t('tools.findings.undoChanges', { defaultValue: 'Undo changes' }),
        cancelText: t('common.action.cancel', { defaultValue: 'Cancel' }),
      });
      if (!confirmed) return;
      const result = await undoFinding(finding.id);
      if (!result.success) {
        toast(
          result.error ||
            t('tools.findings.couldNotUndoThat', { defaultValue: 'Could not undo that' }),
          'error',
        );
        return;
      }
      toast(
        result.kept?.length
          ? t('tools.findings.oldTagsBackKept', {
              fields: result.kept.join(', '),
              defaultValue: 'Old tags are back. {{fields}} had no value before and stayed.',
            })
          : t('tools.findings.oldTagsBackInFile', {
              defaultValue: 'Old tags are back in the file',
            }),
        'success',
      );
      refreshAll();
    },
    [refreshAll, t],
  );

  /** The undo half of dismiss. Dismiss suppresses that finding forever, which
   *  is only safe to offer freely because this exists. */
  const reopenOne = useCallback(
    async (id: number) => {
      if (await reopenFinding(id)) {
        toast(t('tools.findings.findingReopened', { defaultValue: 'Finding reopened' }), 'success');
        refreshAll();
      } else {
        toast(
          t('tools.findings.couldNotReopenFinding', {
            defaultValue: 'Could not reopen that finding',
          }),
          'error',
        );
      }
    },
    [refreshAll, t],
  );

  /** `fixRepairFinding`, shared with Simple mode's album tray so both ask the
   *  same per-type questions (review 5 W3-TT-3). The per-type prompts run
   *  BEFORE the button is disabled. `override` is a non-default action picked
   *  in the detail panel (the video ghost's Forget); it skips the prompts
   *  because the user just chose. */
  const expandFinding = useCallback((finding: RepairFinding) => {
    setExpanded((current) => new Set([...current, finding.id]));
  }, []);
  const setFixBusy = useCallback((id: number, busy: boolean) => {
    setBusyFix((current) => {
      const next = new Set(current);
      if (busy) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const fixOne = useFindingFix({
    video,
    typeInfo,
    prompts,
    dismiss: dismissOne,
    refresh: refreshAll,
    onExpand: expandFinding,
    onReidentify: setReidentifyingFinding,
    setBusy: setFixBusy,
  });

  const handleInspectRedownload = useCallback((finding: RepairFinding) => {
    setRedownloadFinding(finding);
  }, []);

  /** `selectDuplicateToKeep`. */
  const keepDuplicate = useCallback(
    async (findingId: number, trackId: string, planned?: string) => {
      const catalogue = trackId.startsWith('merge-');
      const native = trackId.startsWith('file-') || trackId.startsWith('keep_best');
      const confirmed = await window.showConfirmDialog?.({
        title: catalogue
          ? t('tools.findings.mergeReleases', { defaultValue: 'Merge Releases' })
          : t('tools.findings.keepThisVersion', { defaultValue: 'Keep This Version' }),
        message: catalogue
          ? t('tools.findings.mergeReleasesMessage', {
              defaultValue:
                'Merge these catalogue entries into the selected release? Both provider editions and all physical audio files are preserved.',
            })
          : native
            ? // #2172: the plan for this keeper, when the finding fetched one
              planned ||
              t('tools.findings.keepThisVersionNativeMessage', {
                defaultValue:
                  'Keep this file and move redundant copies to recoverable quarantine? Protected companions, shared files and playlist copies stay.',
              })
            : t('tools.findings.keepThisVersionMessage', {
                defaultValue: 'Keep this version and remove the other duplicate(s)?',
              }),
        confirmText: catalogue
          ? t('tools.findings.merge', { defaultValue: 'Merge' })
          : t('tools.findings.keep', { defaultValue: 'Keep' }),
        destructive: true,
      });
      if (!confirmed) return;
      try {
        const result = await fixFinding(findingId, trackId);
        toast(
          result.success
            ? result.message ||
                t('tools.findings.duplicateResolved', { defaultValue: 'Duplicate resolved' })
            : result.error ||
                t('tools.findings.failedToResolveDuplicate', {
                  defaultValue: 'Failed to resolve duplicate',
                }),
          result.success ? 'success' : 'error',
        );
        refreshAll();
      } catch {
        toast(
          t('tools.findings.errorResolvingDuplicate', {
            defaultValue: 'Error resolving duplicate',
          }),
          'error',
        );
      }
    },
    [refreshAll, t],
  );

  /** `applyCoverArtTarget` — per-image apply, no confirm. */
  const applyCoverArt = useCallback(
    async (findingId: number, target: CoverApplyTarget) => {
      const kind = target === 'artist' ? 'artist' : 'album';
      try {
        const result = await fixFinding(findingId, target);
        const appliedMessage =
          kind === 'artist'
            ? t('tools.findings.appliedArtistArt', { defaultValue: 'Applied artist art' })
            : t('tools.findings.appliedAlbumArt', { defaultValue: 'Applied album art' });
        const failedMessage =
          kind === 'artist'
            ? t('tools.findings.failedApplyArtistArt', {
                defaultValue: 'Failed to apply artist art',
              })
            : t('tools.findings.failedApplyAlbumArt', {
                defaultValue: 'Failed to apply album art',
              });
        toast(
          result.success ? result.message || appliedMessage : result.error || failedMessage,
          result.success ? 'success' : 'error',
        );
        refreshAll();
      } catch {
        toast(
          t('tools.findings.errorApplyingArt', { defaultValue: 'Error applying art' }),
          'error',
        );
      }
    },
    [refreshAll, t],
  );

  // ── Selection-scoped bulk actions ──────────────────────────────────────────

  const bulkDismiss = useCallback(async () => {
    if (selected.size === 0) return;
    const ids = [...selected];
    try {
      const { updated, refused } = await bulkFindingAction(ids, 'dismiss', viewScope);
      // the server dismissed only what this view still lists
      if (refused) {
        toast(
          t('tools.findings.refusedRows', {
            count: refused,
            formatted: refused.toLocaleString(),
            defaultValue_one:
              '{{formatted}} selected finding is no longer in this list and was left alone',
            defaultValue_other:
              '{{formatted}} selected findings are no longer in this list and were left alone',
          }),
          'info',
        );
      }
      const dismissedCount = updated || ids.length - refused;
      offerUndo(
        ids,
        t('tools.findings.findingsDismissedToast', {
          count: dismissedCount,
          formatted: dismissedCount.toLocaleString(),
          defaultValue: '{{formatted}} findings dismissed',
        }),
      );
      refreshAll();
    } catch {
      toast(
        t('tools.findings.errorUpdatingFindings', { defaultValue: 'Error updating findings' }),
        'error',
      );
    }
  }, [offerUndo, refreshAll, selected, t, viewScope]);

  /** `bulkFixFindings` — ask once per finding KIND, then fix one id at a time. */
  const bulkFix = useCallback(async () => {
    if (selected.size === 0) return;
    const byId = new Map((items || []).map((finding) => [finding.id, finding]));
    const ids = [...selected];
    const typeOf = (id: number) => byId.get(id)?.finding_type;
    const withType = (findingType: string) => ids.filter((id) => typeOf(id) === findingType);

    let orphanAction: string | null = null;
    let deadAction: string | null = null;
    let acoustidAction: string | null = null;
    let backfillAction: string | null = null;
    let qualityAction: string | null = null;
    if (video) {
      const shelfIds = withType(TYPE_SHELF_LIFE);
      if (shelfIds.length) {
        if (shelfIds.length !== ids.length) {
          toast(
            t('tools.findings.shelfLifeApproveOnTheirOwn', {
              defaultValue: 'Shelf Life findings delete whole titles: approve them on their own.',
            }),
            'info',
          );
          return;
        }
        setShelfLifePick(shelfIds);
        return;
      }
      // one question for the whole selection, only when something in it
      // changes a file on disk
      const risky = [...new Set(ids.map(typeOf).filter(Boolean) as string[])].filter(
        (findingType) => typeInfo(findingType)?.destructive,
      );
      if (risky.length) {
        const labels = risky
          .map((findingType) => typeInfo(findingType)?.label || findingType.replace(/_/g, ' '))
          .join(', ');
        const confirmNote = risky.length === 1 ? typeInfo(risky[0])?.confirm || '' : '';
        const confirmed = await window.showConfirmDialog?.({
          title: t('tools.findings.fixFindingsTitle', {
            count: ids.length,
            formatted: ids.length.toLocaleString(),
            defaultValue: 'Fix {{formatted}} findings',
          }),
          message: t('tools.findings.fixFindingsMessage', {
            labels,
            confirmNote,
            defaultValue: 'Some of these change files on disk ({{labels}}). {{confirmNote}}',
          }).trim(),
          confirmText: t('tools.findings.fixSelected', { defaultValue: 'Fix selected' }),
          destructive: true,
        });
        if (!confirmed) return;
      }
    } else {
      const orphanIds = withType(TYPE_ORPHAN);
      if (orphanIds.length > 0) {
        orphanAction = await prompts.promptOrphan();
        if (!orphanAction) return;
        // The scary dialog is for mass DELETION only — staging is reversible.
        if (orphanAction === 'delete' && orphanIds.length > MASS_ORPHAN_THRESHOLD) {
          const hasMassFlag = ids.some((id) => Boolean((byId.get(id)?.details || {}).mass_orphan));
          if (hasMassFlag && !(await prompts.promptWitnessMe(orphanIds.length))) return;
        }
      }

      const deadIds = withType(TYPE_DEAD);
      if (deadIds.length > 0) {
        deadAction = await prompts.promptDeadFile(deadIds.length);
        if (!deadAction) return;
      }

      const acoustidIds = withType(TYPE_ACOUSTID);
      if (acoustidIds.length > 0) {
        acoustidAction = await prompts.promptAcoustid(undefined, acoustidIds.length);
        if (!acoustidAction) return;
      }

      const backfillIds = withType(TYPE_BACKFILL);
      if (backfillIds.length > 0) {
        backfillAction = await prompts.promptBackfill(backfillIds.length);
        if (!backfillAction) return;
      }

      const qualityIds = withType(TYPE_QUALITY);
      if (qualityIds.length > 0) {
        qualityAction = await prompts.promptQuality();
        if (!qualityAction) return;
      }
    }

    const releaseIds = video ? [] : withType(TYPE_DUPLICATE_RELEASES);
    if (releaseIds.length) {
      const confirmed = await window.showConfirmDialog?.({
        title: t('tools.findings.mergeDuplicateReleasesTitle', {
          defaultValue: 'Review Merge Duplicate Releases',
        }),
        message: t('tools.findings.mergeDuplicateReleasesMessage', {
          count: releaseIds.length,
          formatted: releaseIds.length.toLocaleString(),
          note: typeInfo(TYPE_DUPLICATE_RELEASES)?.confirm || '',
          defaultValue: '{{formatted}} selected. {{note}}',
        }).trim(),
        confirmText: t('tools.findings.merge', { defaultValue: 'Merge' }),
        destructive: false,
      });
      if (!confirmed) return;
    }

    // #2179: what goes through and what needs you, before anything runs.
    // differently named pairs are listed, and confirmed only when ticked
    const nativeDuplicateIds = withType('native_duplicate_tracks');
    let nativeDuplicateAction: string | null = null;
    if (nativeDuplicateIds.length) {
      const rows = nativeDuplicateIds
        .map((id) => byId.get(id))
        .filter((finding): finding is RepairFinding => Boolean(finding));
      const choice = await prompts.promptKeepBest(
        (move, confirm) => tallyFindings(rows, { move, confirm }),
        recordingPairs(rows),
      );
      if (!choice) return;
      nativeDuplicateAction = keepBestAction(choice);
    }

    let fixed = 0;
    let failed = 0;
    let skipped = 0;
    let partial = 0;
    let refused = 0;
    let otherArtistSkipped = 0;
    let lastError = '';
    const needsYou: Record<string, number> = {};
    toast(
      t('tools.findings.fixingCount', {
        count: ids.length,
        defaultValue: 'Fixing {{count}} findings...',
      }),
      'info',
    );

    // Backfill "Just Clear" and quality "Ignore" both dismiss rather than
    // fix, so they bypass the fix endpoint entirely. one scoped dismiss, so
    // the server checks them against this view like every other row
    // (review 5 W3-TT).
    const dismissIds = ids.filter(
      (id) =>
        (typeOf(id) === TYPE_BACKFILL && backfillAction === 'dismiss') ||
        (typeOf(id) === TYPE_QUALITY && qualityAction === 'ignore'),
    );
    if (dismissIds.length) {
      try {
        const result = await bulkFindingAction(dismissIds, 'dismiss', viewScope);
        fixed += result.updated;
        refused += result.refused;
        const lost = dismissIds.length - result.updated - result.refused;
        if (lost > 0) {
          failed += lost;
          lastError = t('tools.findings.dismissFailed', { defaultValue: 'dismiss failed' });
        }
      } catch {
        failed += dismissIds.length;
        lastError = t('tools.findings.dismissFailed', { defaultValue: 'dismiss failed' });
      }
    }
    const dismissed = new Set(dismissIds);

    for (const id of ids) {
      if (dismissed.has(id)) continue;
      const findingType = typeOf(id);
      try {
        let fixAction: string | null = null;
        if (findingType === TYPE_ORPHAN && orphanAction) fixAction = orphanAction;
        else if (findingType === TYPE_DEAD && deadAction) fixAction = deadAction;
        else if (findingType === TYPE_ACOUSTID && acoustidAction) fixAction = acoustidAction;
        else if (findingType === TYPE_QUALITY && qualityAction) fixAction = qualityAction;
        else if (findingType === 'native_duplicate_tracks') fixAction = nativeDuplicateAction;
        else if (findingType === TYPE_DUPLICATE_RELEASES) fixAction = MERGE_PROVEN;
        // Backfill "Add to Wishlist" falls through with no action — the fix
        // handler already adds to the wishlist by default.

        // bulk: true — fixing a selection is a bulk run even though it
        // posts one id at a time. Without it every selected finding
        // would count as an explicit single fix, and the album gate
        // would let a select-all wishlist every other artist on every
        // compilation in the selection.
        // scope: the server refuses a row this view no longer lists
        const result = await fixFinding(id, fixAction, { bulk: true, scope: viewScope });
        // Counted even on a successful fix: a partial gate resolves the
        // finding, and without this the held-back tracks are silent here
        // (the background Fix All reports them in its run note).
        otherArtistSkipped += result.other_artist_skipped || 0;
        if (result.needs_you) needsYou[result.needs_you] = (needsYou[result.needs_you] || 0) + 1;
        if (result.refused) refused++;
        // blank tags filled, the tags that differ left on the row: still open
        else if (result.partial) partial++;
        else if (result.success) fixed++;
        else if (result.skipped_by_design) skipped++;
        else {
          failed++;
          lastError =
            result.error || t('tools.findings.unknownError', { defaultValue: 'unknown error' });
        }
      } catch {
        failed++;
      }
    }

    const { message, type } = bulkFixLoopMessage(
      fixed,
      failed,
      lastError,
      skipped,
      otherArtistSkipped,
      partial,
      nativeDuplicateIds.length || releaseIds.length
        ? { needs: needsYou, only: nativeDuplicateIds.length === ids.length }
        : undefined,
    );
    toast(message, type);
    if (refused) {
      toast(
        t('tools.findings.refusedRows', {
          count: refused,
          formatted: refused.toLocaleString(),
          defaultValue_one:
            '{{formatted}} selected finding is no longer in this list and was left alone',
          defaultValue_other:
            '{{formatted}} selected findings are no longer in this list and were left alone',
        }),
        'info',
      );
    }
    refreshAll();
  }, [items, prompts, refreshAll, selected, t, typeInfo, video, viewScope]);

  // ── Group-scoped actions ───────────────────────────────────────────────────

  /**
   * Fix a whole group. Every run is scoped to ONE finding type, which is the
   * only way `fix_action` can mean anything — 'delete' removes the file for
   * an orphan and names the track to KEEP for a duplicate.
   */
  const fixGroup = useCallback(
    async (group: FindingGroup, info: FindingTypeInfo | undefined) => {
      if (video && group.finding_type === TYPE_SHELF_LIFE) {
        // whole titles go: the picker shows them, then one typed phrase
        setShelfLifePick(null);
        return;
      }
      const label = info?.label || group.finding_type.replace(/_/g, ' ');
      const lowerLabel = label.toLowerCase();
      const count = group.pending;
      let fixAction: string | null = null;

      // Everything without a question of its own takes its default action.
      // Destructive types still spell out what happens to files; safe ones
      // just confirm the scale.
      const confirmDefault = () => {
        const verb = info?.verb || t('tools.findings.fix', { defaultValue: 'Fix' });
        return window.showConfirmDialog?.({
          title: t('tools.findings.groupFixTitle', {
            verb,
            label,
            defaultValue: '{{verb}} {{label}}',
          }),
          message: info?.confirm
            ? t('tools.findings.groupFixConfirmWithNote', {
                verb,
                label: lowerLabel,
                count,
                formatted: count.toLocaleString(),
                note: info.confirm,
                defaultValue: 'Apply "{{verb}}" to all {{formatted}} {{label}} findings? {{note}}',
              })
            : info?.destructive
              ? t('tools.findings.groupFixDestructive', {
                  verb,
                  label: lowerLabel,
                  count,
                  formatted: count.toLocaleString(),
                  defaultValue:
                    'Apply "{{verb}}" to all {{formatted}} {{label}} findings? This moves or deletes files on disk and cannot be undone.',
                })
              : t('tools.findings.groupFixSafe', {
                  verb,
                  label: lowerLabel,
                  count,
                  formatted: count.toLocaleString(),
                  defaultValue:
                    'Apply "{{verb}}" to all {{formatted}} {{label}} findings? This only writes metadata — no files are deleted or moved.',
                }),
          confirmText: verb,
          destructive: Boolean(info?.destructive),
        });
      };

      if (video) {
        // the music questions below key on slugs video shares (quality_upgrade)
        // but means something else by. video asks the one catalog question.
        if (!(await confirmDefault())) return;
      } else if (group.finding_type === TYPE_BACKFILL) {
        const choice = await prompts.promptBackfill(count);
        if (!choice) return;
        if (choice === 'dismiss') {
          const confirmed = await window.showConfirmDialog?.({
            title: t('tools.findings.clearAllDiscographyTitle', {
              defaultValue: 'Clear All Discography Findings',
            }),
            message: t('tools.findings.clearAllDiscographyMessage', {
              count,
              formatted: count.toLocaleString(),
              defaultValue:
                'Clear all {{formatted}} discography findings without adding any to the wishlist? Tracks can be re-detected on the next scan.',
            }),
            confirmText: t('tools.findings.clearAll', { defaultValue: 'Clear All' }),
            destructive: false,
          });
          if (!confirmed) return;
          try {
            // Clear DELETES the rows, so the next scan can raise them again —
            // which is what "just clear" has always meant here. Dismiss would
            // suppress them permanently, a different promise entirely. Only
            // safe when the type comes from a single job, which is the real
            // case; otherwise fall back to the honest permanent dismiss.
            const jobIds = group.job_ids || [];
            const result =
              jobIds.length === 1
                ? await clearFindings({
                    jobId: jobIds[0],
                    status: 'pending',
                    // Scope to THIS type. Without it a job that emits several
                    // finding types would lose all of its pending rows when
                    // you cleared one group (the #1142 family).
                    findingType: group.finding_type,
                    // and to the severity the row counted (review 5 W3-TT)
                    severity: groupFilters.severity,
                  })
                : {
                    success: true,
                    deleted: (await dismissFindingType(group.finding_type, groupFilters)).updated,
                  };
            toast(
              result.success
                ? t('tools.findings.clearedFindings', {
                    count: result.deleted || 0,
                    formatted: (result.deleted || 0).toLocaleString(),
                    defaultValue: 'Cleared {{formatted}} findings',
                  })
                : t('tools.findings.clearFailed', { defaultValue: 'Clear failed' }),
              result.success ? 'success' : 'error',
            );
          } catch {
            toast(
              t('tools.findings.errorClearingFindings', {
                defaultValue: 'Error clearing findings',
              }),
              'error',
            );
          }
          refreshAll();
          return;
        }
        // 'add_to_wishlist' falls through with no fix_action.
      } else if (group.finding_type === TYPE_RETAG) {
        // Two requests wear one button: write the library's values, and write
        // them even over the fields this user edited by hand. The count comes
        // with the group so the choice is informed rather than a coin toss.
        fixAction = await prompts.promptRetag(
          count,
          group.manual_conflicts || 0,
          true,
          group.needs_you || 0,
        );
        if (!fixAction) return;
        if (fixAction === 'replace_differences') {
          // the one bulk answer that throws a file's own tag away: asked twice
          const confirmed = await window.showConfirmDialog?.({
            title: t('tools.findings.replaceTagsTitle', {
              defaultValue: 'Replace tags that differ',
            }),
            message: t('tools.findings.replaceTagsMessage', {
              count,
              formatted: count.toLocaleString(),
              defaultValue:
                "Write the library's value over every tag that differs, in up to {{formatted}} files? The file's own genre, year, artist or album is replaced wherever the library says something else, and the library is not always right. Each change is kept on its finding and can be undone there, one finding at a time.",
            }),
            confirmText: t('tools.findings.replaceThem', { defaultValue: 'Replace them' }),
            destructive: true,
          });
          if (!confirmed) return;
        }
        // 'safe' IS the default the handler takes with no action at all;
        // sending it would only add a string nothing reads.
        if (fixAction === 'safe') fixAction = null;
      } else if (group.finding_type === TYPE_DEAD) {
        fixAction = await prompts.promptDeadFile(count);
        if (!fixAction) return;
      } else if (group.finding_type === TYPE_ACOUSTID) {
        fixAction = await prompts.promptAcoustid(undefined, count);
        if (!fixAction) return;
      } else if (group.finding_type === TYPE_QUALITY) {
        fixAction = await prompts.promptQuality();
        if (!fixAction) return;
        if (fixAction === 'ignore') {
          const updated = (await dismissFindingType(group.finding_type, groupFilters)).updated || 0;
          toast(
            t('tools.findings.dismissedQualityFindings', {
              count: updated,
              formatted: updated.toLocaleString(),
              defaultValue: 'Dismissed {{formatted}} quality findings',
            }),
            'success',
          );
          refreshAll();
          return;
        }
      } else if (group.finding_type === TYPE_ORPHAN) {
        fixAction = await prompts.promptOrphan();
        if (!fixAction) return;
        if (fixAction === 'delete' && count > GROUP_MASS_DELETE_THRESHOLD) {
          if (!(await prompts.promptWitnessMe(count))) return;
        } else if (fixAction === 'delete') {
          const confirmed = await window.showConfirmDialog?.({
            title: t('tools.findings.deleteOrphanFilesTitle', {
              defaultValue: 'Delete Orphan Files',
            }),
            message: t('tools.findings.deleteOrphanFilesMessage', {
              count,
              formatted: count.toLocaleString(),
              defaultValue:
                'Permanently delete {{formatted}} orphan files from disk? This cannot be undone.',
            }),
            confirmText: t('common.action.delete', { defaultValue: 'Delete' }),
            destructive: true,
          });
          if (!confirmed) return;
        } else {
          const confirmed = await window.showConfirmDialog?.({
            title: t('tools.findings.moveToStagingTitle', { defaultValue: 'Move to Staging' }),
            message: t('tools.findings.moveToStagingMessage', {
              count,
              formatted: count.toLocaleString(),
              defaultValue:
                'Move {{formatted}} orphan files to the import folder? Files are NOT deleted — you can review and import them.',
            }),
            confirmText: t('tools.findings.moveAllToStaging', {
              defaultValue: 'Move All to Staging',
            }),
            destructive: false,
          });
          if (!confirmed) return;
        }
      } else if (group.finding_type === 'native_duplicate_tracks') {
        // #2179: the whole type is never confirmed as one recording blind;
        // those stay open for you. moving playlist entries is the run's
        // choice, off until ticked
        const summary = await fetchKeepBestSummary(groupFilters);
        const choice = await prompts.promptKeepBest((move) =>
          summary
            ? tallySummary(summary, move)
            : { total: count, ready: count, needs: {}, held: 0 },
        );
        if (!choice) return;
        fixAction = keepBestAction({ move: choice.move, confirm: false });
      } else if (group.finding_type === 'path_mismatch') {
        // #2829: say which folders the files leave and land in before any
        // move. a move between libraries is its own yes
        const scope = await fetchPathMismatchScope(groupFilters);
        if (!scope) {
          toast(
            t('tools.findings.couldNotCheckDestinations', {
              defaultValue: 'Could not check where these files would go',
            }),
            'error',
          );
          return;
        }
        const line = (g: { from: string; to: string; count: number }) =>
          t('tools.findings.moveLine', {
            count: g.count,
            formatted: g.count.toLocaleString(),
            from: g.from,
            to: g.to,
            defaultValue: '{{formatted}}: {{from}} to {{to}}',
          });
        const same = scope.groups.filter((g) => g.kind === 'same');
        const cross = scope.groups.filter((g) => g.kind === 'cross');
        const notes = [
          scope.outside
            ? t('tools.findings.outsideLibrarySkipped', {
                count: scope.outside,
                formatted: scope.outside.toLocaleString(),
                defaultValue:
                  '{{formatted}} would land outside your library folders and are skipped.',
              })
            : '',
          scope.unknown
            ? t('tools.findings.unknownCheckedOneByOne', {
                count: scope.unknown,
                formatted: scope.unknown.toLocaleString(),
                defaultValue: '{{formatted}} are from an old scan and are checked one by one.',
              })
            : '',
        ].filter(Boolean);
        const confirmed = await window.showConfirmDialog?.({
          title: t('tools.findings.reorganizeTitle', {
            label,
            defaultValue: 'Reorganize {{label}}',
          }),
          message: [
            t('tools.findings.moveInsideLibraryQuestion', {
              count: scope.same,
              formatted: scope.same.toLocaleString(),
              defaultValue: 'Move {{formatted}} files inside their own library folder?',
            }),
            ...same.map(line),
            ...(scope.cross
              ? [
                  t('tools.findings.crossLibraryPlanNote', {
                    count: scope.cross,
                    formatted: scope.cross.toLocaleString(),
                    defaultValue:
                      '{{formatted}} would move to another library. Those stay put unless you allow it next.',
                  }),
                ]
              : []),
            ...notes,
            t('tools.findings.eachFileCheckedNote', {
              defaultValue:
                'Each file is checked against your settings right before it moves. Every move is recorded and the run can be undone in Tools > Path Mismatch Moves.',
            }),
          ].join('\n\n'),
          confirmText: scope.same
            ? t('tools.findings.move', { defaultValue: 'Move' })
            : t('tools.findings.next', { defaultValue: 'Next' }),
          destructive: true,
        });
        if (!confirmed) return;
        if (scope.cross) {
          const allow = await window.showConfirmDialog?.({
            title: t('tools.findings.moveBetweenLibrariesTitle', {
              defaultValue: 'Move Between Libraries?',
            }),
            message: [
              t('tools.findings.crossLibraryFilesIntro', {
                count: scope.cross,
                formatted: scope.cross.toLocaleString(),
                defaultValue:
                  'These {{formatted}} files are in one library folder and the plan puts them in another:',
              }),
              ...cross.map(line),
              t('tools.findings.moveThemTooNoKeeps', {
                defaultValue: 'Move them too? No keeps them where they are.',
              }),
            ].join('\n\n'),
            confirmText: t('tools.findings.moveThemToo', { defaultValue: 'Move them too' }),
            cancelText: t('tools.findings.keepThem', { defaultValue: 'Keep them' }),
            destructive: true,
          });
          if (allow) fixAction = 'cross_library';
          else if (!scope.same) return;
        } else if (!scope.same) {
          return;
        }
      } else if (!(await confirmDefault())) {
        return;
      } else if (group.finding_type === TYPE_DUPLICATE_RELEASES) {
        fixAction = MERGE_PROVEN;
      }

      try {
        // the inbox's job / severity filters: the run fixes the rows the
        // row counted, not every row of the type (review 5 W3-TT)
        const result = await startBulkFix({
          findingType: group.finding_type,
          fixAction,
          jobId: groupFilters.jobId,
          severity: groupFilters.severity,
        });
        if (result.started) {
          toast(
            t('tools.findings.fixingTypeInBackground', {
              count: result.total,
              label: lowerLabel,
              defaultValue: 'Fixing {{count}} {{label}} in the background…',
            }),
            'info',
          );
          watchBulkFixRun();
        } else if (result.already_running) {
          toast(
            t('tools.findings.bulkFixAlreadyRunning', {
              defaultValue: 'A bulk fix is already running — showing its progress',
            }),
            'info',
          );
          watchBulkFixRun();
        } else {
          toast(
            result.error ||
              t('tools.findings.bulkFixFailedToStart', {
                defaultValue: 'Bulk fix failed to start',
              }),
            'error',
          );
        }
      } catch {
        toast(
          t('tools.findings.errorStartingBulkFix', { defaultValue: 'Error starting bulk fix' }),
          'error',
        );
      }
    },
    [groupFilters, prompts, refreshAll, t, video, watchBulkFixRun],
  );

  /** one typed phrase for the whole batch ('delete 14 titles'); the server
   *  checks it again, then each title goes through Delete Title in the
   *  ordinary background run. */
  const deleteShelfLife = useCallback(
    async (chosen: number[]) => {
      const phrase = shelfLifePhrase(chosen.length);
      const typed = await prompts.promptTypeToConfirm({
        title: i18nT('tools.findings.deleteTitlesTitle', {
          count: chosen.length,
          formatted: chosen.length.toLocaleString(),
          defaultValue_one: 'Delete {{formatted}} title?',
          defaultValue_other: 'Delete {{formatted}} titles?',
        }),
        message: i18nT('tools.findings.deleteTitlesMessage', {
          defaultValue:
            'Each goes the way Delete Title does it: no profile gets it again, the folder goes to the recycle bin, and it is hidden from Discover.',
        }),
        phrase,
        confirmText: i18nT('common.action.delete', { defaultValue: 'Delete' }),
      });
      if (!typed) return;
      try {
        const result = await startShelfLifeDelete(chosen, typed);
        if (result.started) {
          toast(
            t('tools.findings.deletingTitlesInBackground', {
              count: result.total,
              defaultValue: 'Deleting {{count}} titles in the background…',
            }),
            'info',
          );
          watchBulkFixRun();
        } else if (result.already_running) {
          toast(
            t('tools.findings.bulkFixAlreadyRunning', {
              defaultValue: 'A bulk fix is already running — showing its progress',
            }),
            'info',
          );
          watchBulkFixRun();
        } else {
          toast(
            result.error ||
              t('tools.findings.deleteFailedToStart', {
                defaultValue: 'Delete failed to start',
              }),
            'error',
          );
        }
      } catch {
        toast(
          t('tools.findings.errorStartingDelete', { defaultValue: 'Error starting the delete' }),
          'error',
        );
      }
      refreshAll();
    },
    [prompts, refreshAll, t, watchBulkFixRun],
  );

  const dismissGroup = useCallback(
    async (group: FindingGroup, info: FindingTypeInfo | undefined) => {
      const label = info?.label || group.finding_type.replace(/_/g, ' ');
      const confirmed = await window.showConfirmDialog?.({
        title: t('tools.findings.dismissAllTitle', {
          label,
          defaultValue: 'Dismiss all {{label}}',
        }),
        message: t('tools.findings.dismissAllMessage', {
          count: group.pending,
          formatted: group.pending.toLocaleString(),
          label: label.toLowerCase(),
          defaultValue:
            'Dismiss all {{formatted}} open {{label}} findings? Dismissed findings are never raised again — you can bring one back from the Dismissed view.',
        }),
        confirmText: t('tools.findings.dismissAllConfirm', { defaultValue: 'Dismiss all' }),
        destructive: false,
      });
      if (!confirmed) return;
      try {
        const result = await dismissFindingType(group.finding_type, groupFilters);
        toast(
          result.success
            ? t('tools.findings.dismissedCountToast', {
                count: result.updated || 0,
                formatted: (result.updated || 0).toLocaleString(),
                defaultValue: 'Dismissed {{formatted}} findings',
              })
            : result.error ||
                t('tools.findings.failedToDismiss', { defaultValue: 'Failed to dismiss' }),
          result.success ? 'success' : 'error',
        );
        refreshAll();
      } catch {
        toast(
          t('tools.findings.errorDismissingFindings', {
            defaultValue: 'Error dismissing findings',
          }),
          'error',
        );
      }
    },
    [groupFilters, refreshAll, t],
  );

  /** Reopen all dismissed/resolved findings of one type — the bulk undo for
   *  dismiss. */
  const reopenGroup = useCallback(
    async (group: FindingGroup, info: FindingTypeInfo | undefined) => {
      const label = info?.label || group.finding_type.replace(/_/g, ' ');
      const total = group.dismissed || 0;
      const confirmed = await window.showConfirmDialog?.({
        title: t('tools.findings.reopenAllTitle', {
          label,
          defaultValue: 'Reopen all {{label}}',
        }),
        message: t('tools.findings.reopenAllMessage', {
          count: total,
          formatted: total.toLocaleString(),
          label: label.toLowerCase(),
          defaultValue:
            'Reopen {{formatted}} dismissed {{label}} findings? They will show as pending again.',
        }),
        confirmText: t('tools.findings.reopenAllConfirm', { defaultValue: 'Reopen all' }),
        destructive: false,
      });
      if (!confirmed) return;
      try {
        const count = await reopenFindingsBulk(
          groupFilters.jobId,
          group.finding_type,
          groupFilters.severity,
        );
        toast(
          count > 0
            ? t('tools.findings.reopenedCountToast', {
                count,
                formatted: count.toLocaleString(),
                defaultValue: 'Reopened {{formatted}} findings',
              })
            : t('tools.findings.noFindingsToReopen', { defaultValue: 'No findings to reopen' }),
          count > 0 ? 'success' : 'info',
        );
        refreshAll();
      } catch (e) {
        toast(
          e instanceof Error
            ? e.message
            : t('tools.findings.errorReopeningFindings', {
                defaultValue: 'Error reopening findings',
              }),
          'error',
        );
      }
    },
    [groupFilters, refreshAll, t],
  );

  const safeCount = useMemo(() => safeFixablePending(groups, typeInfo), [groups, typeInfo]);

  /** Every type that fixes itself in one run (#2789: the safe ones unless
   *  switched off, and any download or file type switched on). The backend
   *  picks the same set itself (`safe_only`), so this cannot become "fix
   *  everything" through drift. */
  const fixAllSafe = useCallback(async () => {
    // the question names every kind of finding in the run and what a tag fix
    // writes: one yes here can reach tens of thousands of files
    const plan = fixAllSafePlan(groups, typeInfo, video);
    const confirmed = await window.showConfirmDialog?.({
      title: plan.chosen.length
        ? t('tools.findings.fixAllChosenTitle', { defaultValue: 'Fix all chosen findings?' })
        : t('tools.findings.fixAllSafeTitle', { defaultValue: 'Fix all safe findings?' }),
      message: plan.message,
      confirmText: plan.confirmText,
      cancelText: t('tools.findings.notNow', { defaultValue: 'Not now' }),
      destructive: false,
    });
    if (!confirmed) return;
    try {
      const result = await startBulkFix({ safeOnly: true });
      if (result.started) {
        toast(
          t('tools.findings.fixingFindingsInBackground', {
            count: result.total,
            defaultValue: 'Fixing {{count}} findings in the background…',
          }),
          'info',
        );
        watchBulkFixRun();
      } else if (result.already_running) {
        toast(
          t('tools.findings.bulkFixAlreadyRunning', {
            defaultValue: 'A bulk fix is already running — showing its progress',
          }),
          'info',
        );
        watchBulkFixRun();
      } else {
        toast(
          result.error ||
            t('tools.findings.bulkFixFailedToStart', { defaultValue: 'Bulk fix failed to start' }),
          'error',
        );
      }
    } catch {
      toast(
        t('tools.findings.errorStartingBulkFix', { defaultValue: 'Error starting bulk fix' }),
        'error',
      );
    }
  }, [groups, t, typeInfo, video, watchBulkFixRun]);

  /** #2789: one type's Fix automatically switch. The catalog comes back
   *  whole, so the count, the button and the switch move together. */
  const switchAutoFix = useCallback(
    async (findingType: string, on: boolean) => {
      try {
        // the tag type that goes the other way stops fixing itself: both on
        // would undo each other every run (core/repair_fix_kinds.py)
        const opposite = typeMap.get(findingType)?.auto_fix_opposite;
        const oppositeWasOn = Boolean(on && opposite && typeMap.get(opposite)?.auto_fix);
        const next = await setAutoFix(findingType, on);
        if (next.length) setTypes(next);
        const label = typeMap.get(findingType)?.label || findingType.replace(/_/g, ' ');
        const otherLabel = opposite
          ? typeMap.get(opposite)?.label || opposite.replace(/_/g, ' ')
          : '';
        toast(
          on
            ? t('tools.findings.autoFixOnToast', {
                label,
                defaultValue:
                  '{{label}} now fixes itself with Fix all and the maintenance automation',
              }) +
                (oppositeWasOn
                  ? t('tools.findings.autoFixOppositeStopped', {
                      otherLabel,
                      defaultValue:
                        '. {{otherLabel}} stopped fixing itself: it goes the other way, and the two would undo each other',
                    })
                  : '')
            : t('tools.findings.autoFixOffToast', {
                label,
                defaultValue: '{{label}} now waits for you',
              }),
          'success',
        );
      } catch (e) {
        toast(
          e instanceof Error
            ? e.message
            : t('tools.findings.couldNotChangeAutoFix', {
                defaultValue: 'Could not change Fix automatically',
              }),
          'error',
        );
      }
    },
    [t, typeMap],
  );

  /** `clearRepairFindings` — deletes rows outright, filter-scoped. */
  const clearAll = useCallback(async () => {
    const needle = query.trim();
    const scopeLabel = jobFilter
      ? jobLabel(jobFilter)
      : t('tools.findings.allJobs', { defaultValue: 'all jobs' });
    const statusLabel = statusFilter
      ? t('tools.findings.clearFilterStatusSuffix', {
          status: statusFilter,
          defaultValue: ' ({{status}})',
        })
      : '';
    // Spell out EVERY filter being applied. The button deletes rows for good,
    // and its old message named only the job and status — so a user who had
    // narrowed by severity or search read a prompt describing a far wider
    // delete than they expected, and got one (#1142).
    // a drilled-in card is a filter too: its type and its album or artist
    // (review 5 W3-TT-2)
    const drillType = activeDrill ? typeInfo(listType)?.label || listType.replace(/_/g, ' ') : '';
    const extra = [
      severityFilter
        ? t('tools.findings.clearFilterSeverity', {
            severity: severityFilter,
            defaultValue: 'severity {{severity}}',
          })
        : '',
      needle
        ? t('tools.findings.clearFilterMatching', {
            query: needle,
            defaultValue: 'matching "{{query}}"',
          })
        : '',
      activeDrill
        ? t('tools.findings.clearFilterTypeOnly', {
            type: drillType,
            defaultValue: '{{type}} only',
          })
        : '',
      activeDrill
        ? activeDrill.groupBy === 'album'
          ? t('tools.findings.clearFilterAlbumByArtist', {
              album: activeDrill.album,
              artist: activeDrill.artist,
              defaultValue: 'on "{{album}}" by {{artist}}',
            })
          : t('tools.findings.clearFilterByArtist', {
              artist: activeDrill.artist,
              defaultValue: 'by {{artist}}',
            })
        : '',
    ].filter(Boolean);
    const extraLabel = extra.length ? `, ${extra.join(', ')}` : '';
    const confirmed = await window.showConfirmDialog?.({
      title: t('tools.findings.clearFindingsTitle', { defaultValue: 'Clear Findings' }),
      message: t('tools.findings.clearFindingsMessage', {
        scope: scopeLabel,
        status: statusLabel,
        extra: extraLabel,
        defaultValue:
          'Delete all findings for {{scope}}{{status}}{{extra}}? This cannot be undone.',
      }),
      confirmText: t('tools.findings.clearConfirm', { defaultValue: 'Clear' }),
      destructive: true,
    });
    if (!confirmed) return;
    try {
      const result = await clearFindings({
        jobId: jobFilter,
        status: statusFilter,
        severity: severityFilter,
        q: needle,
        findingType: activeDrill ? listType : undefined,
        group: activeDrill ?? undefined,
      });
      toast(
        result.success
          ? t('tools.findings.clearedCountToast', {
              count: result.deleted || 0,
              defaultValue: 'Cleared {{count}} findings',
            })
          : result.error ||
              t('tools.findings.failedToClearFindings', {
                defaultValue: 'Failed to clear findings',
              }),
        result.success ? 'success' : 'error',
      );
      refreshAll();
    } catch {
      toast(
        t('tools.findings.errorClearingFindings', { defaultValue: 'Error clearing findings' }),
        'error',
      );
    }
  }, [
    activeDrill,
    jobFilter,
    jobLabel,
    listType,
    query,
    refreshAll,
    severityFilter,
    statusFilter,
    t,
    typeInfo,
  ]);

  // ── Keyboard triage ────────────────────────────────────────────────────────
  //
  // j/k move, x selects, enter opens, f fixes, d dismisses, z undoes, / jumps
  // to search. gmail's keys, because working through two hundred findings
  // with a mouse is the slow part of all this. letters only: arrows and space
  // keep scrolling the page like they always did.

  const [cursor, setCursor] = useState(-1);
  const surfaceRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    setCursor(-1);
  }, [items]);

  useEffect(() => {
    if (cursor < 0 || !items?.[cursor]) return;
    document
      .querySelector(`.repair-finding-card[data-id="${items[cursor].id}"]`)
      ?.scrollIntoView?.({ block: 'nearest', behavior: 'smooth' });
  }, [cursor, items]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (target?.closest?.('input, textarea, select, [contenteditable="true"]')) return;
      // the surface is mounted but hidden in simple mode and on the tools tab
      if (!surfaceRef.current || surfaceRef.current.offsetParent === null) return;
      if (visibleDialogOpen()) return;
      const key = event.key;
      if (key === '/') {
        event.preventDefault();
        document.getElementById('repair-findings-search')?.focus();
        return;
      }
      if (key === 'z' && undo) {
        event.preventDefault();
        void runUndo();
        return;
      }
      const rows = items || [];
      if (!rows.length) return;
      if (key === 'j' || key === 'k') {
        event.preventDefault();
        setCursor((current) =>
          key === 'j' ? Math.min(rows.length - 1, current + 1) : Math.max(0, current - 1),
        );
        return;
      }
      const row = rows[cursor];
      if (!row) return;
      if (key === 'x') {
        event.preventDefault();
        toggleSelect(row.id, !selected.has(row.id));
      } else if (key === 'Enter' || key === 'o') {
        event.preventDefault();
        toggleDetail(row.id);
      } else if (key === 'd' && row.status === 'pending') {
        event.preventDefault();
        void dismissOne(row.id);
      } else if (key === 'f' && row.status === 'pending' && rowCanFix(row)) {
        event.preventDefault();
        void fixOne(row);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  });

  // ── Render ─────────────────────────────────────────────────────────────────

  const shown = useMemo(
    () =>
      visibleGroups(inboxGroups, {
        jobId: jobFilter,
        severity: severityFilter,
        status: statusFilter,
      }),
    [inboxGroups, jobFilter, severityFilter, statusFilter],
  );

  /**
   * Fixing a group empties it, and the pending filter then hides it — which
   * would leave `openType` pointing at a row that is no longer on screen and
   * a fetched list with nowhere to render. Fall back to the inbox.
   */
  useEffect(() => {
    if (openType && !shown.some((group) => group.finding_type === openType)) setOpenType('');
  }, [openType, shown]);

  /** one type is open in the inbox: the surface shows that type alone */
  const focused = Boolean(openType) && !searching && viewMode === 'inbox';
  const bar = findingsBulkBarState(selected.size, items?.length || 0, total);
  const pagination = findingsPagination(total, serverPage, pageSize);
  const runningJobs = jobs.filter((job) => job.is_running).length;
  /** the job filter in the list's own words, A to Z, only what has results (#2113) */
  const jobOptions = useMemo(
    () => jobFilterOptions(jobs, groups, types, statusFilter, jobFilter),
    [jobs, groups, types, statusFilter, jobFilter],
  );
  const statusCount = (value: string) => {
    if (!counts) return null;
    if (value === 'pending') return counts.pending || 0;
    if (value === 'resolved') return counts.resolved || 0;
    if (value === 'dismissed') return counts.dismissed || 0;
    if (value === 'auto_fixed') return counts.auto_fixed || 0;
    // The server's own total, not a sum of the four we happen to name — it
    // counts every status row, including any the UI has not learned about.
    return counts.total || 0;
  };
  /** Auto-fixed is its own status: findings the worker dealt with by itself.
   *  The segment only appears once there are any, so a library where nothing
   *  auto-fixes never grows a control that always reads zero. */
  /** only comparable with no narrowing filter, and only for one status (the
   *  album endpoint reads "all statuses" as pending) */
  const albumsUncovered =
    albumCovered !== null && statusFilter && !jobFilter && !severityFilter && !query.trim()
      ? Math.max(0, (statusCount(statusFilter) ?? 0) - albumCovered)
      : 0;

  const statusSegments =
    (counts?.auto_fixed || 0) > 0
      ? [
          ...STATUS_SEGMENTS.slice(0, 3),
          {
            value: 'auto_fixed',
            label: t('tools.findings.statusSegments.autoFixed', { defaultValue: 'Auto-fixed' }),
          },
          STATUS_SEGMENTS[3],
        ]
      : STATUS_SEGMENTS;

  /**
   * A run in flight is surface-level, not list-level. It was inside the list
   * when the list was always on screen; now that the inbox is the default
   * view, a bar that only appears inside an open group would leave a fix the
   * user just started with no visible progress at all.
   */
  const bulkRunBar = bulkRun?.running ? (
    <div className="repair-findings-bulk running" id="repair-findings-bulk">
      <span className="repair-bulk-count" id="repair-bulk-count">
        {t('tools.findings.bulkCountProgress', {
          done: bulkRun.done,
          total: bulkRun.total,
          defaultValue: 'Fixing {{done}} / {{total}}…',
        })}
        {bulkRun.waiting ? ` ${bulkRun.waiting}.` : ''}
      </span>
      <button
        className="btn btn--sm btn--secondary"
        type="button"
        onClick={() => {
          stopBulkFix();
          toast(
            t('tools.findings.stoppingAfterCurrentFix', {
              defaultValue: 'Stopping after the current fix...',
            }),
            'info',
          );
        }}
      >
        {t('tools.findings.stopButton', { defaultValue: 'Stop' })}
      </button>
    </div>
  ) : null;

  /* Opening a different type drops any grouping: "by album" made sense for an
     upgrade backlog and rarely does for the next type along. */
  useEffect(() => {
    setGroupView('list');
    setDrill(null);
  }, [openType]);

  /* The list/album/artist switch. Only offered inside an opened type - grouping
     across every type at once would mix "192kbps" and "missing lyrics" into one
     album card and mean nothing. */
  const viewSwitch =
    openType && !video ? (
      <div
        className="repair-view-switch"
        role="group"
        aria-label={t('tools.findings.groupFindingsByAria', { defaultValue: 'Group findings by' })}
      >
        {(['list', 'album', 'artist'] as const).map((value) => (
          <button
            type="button"
            key={value}
            aria-pressed={groupView === value && !(value === 'list' && activeDrill)}
            onClick={() => {
              setGroupView(value);
              setDrill(null);
              setPage(0);
            }}
          >
            {value === 'list'
              ? t('tools.findings.viewList', { defaultValue: 'List' })
              : value === 'album'
                ? t('tools.findings.viewAlbums', { defaultValue: 'Albums' })
                : t('tools.findings.viewArtists', { defaultValue: 'Artists' })}
          </button>
        ))}
      </div>
    ) : null;

  /* Drilling into a card lists the open type's rows of that one album (or
     artist) by the grid's own key, and every existing control (select all,
     bulk fix, sort) keeps working on exactly those rows. It used to put the
     name in the search box, which dropped the type and listed any finding
     whose text held the name (review 5 W3-TT-2). */
  const groupedView =
    openType && groupView !== 'list' ? (
      <FindingsAlbumGrid
        groupBy={groupView}
        jobId={jobFilter || undefined}
        status={statusFilter}
        findingType={openType}
        refreshToken={refreshToken}
        onOpen={(group) => {
          const identity = groupIdentity(group);
          if (!identity) {
            toast(
              t('tools.findings.cardNoAlbumIdentity', {
                defaultValue:
                  'This card has no artist or album name, so its findings can’t be listed alone',
              }),
              'info',
            );
            return;
          }
          setDrill(identity);
          setGroupView('list');
          setPage(0);
        }}
      />
    ) : null;

  const drillChip = activeDrill ? (
    <span className="repair-drill-chip" data-testid="repair-drill-chip">
      <span className="repair-drill-chip-label">
        {activeDrill.groupBy === 'album' ? (
          <>
            <b>{activeDrill.album}</b> {t('tools.findings.drillBy', { defaultValue: 'by' })}{' '}
            {activeDrill.artist}
          </>
        ) : (
          <>
            {t('tools.findings.drillBy', { defaultValue: 'by' })} <b>{activeDrill.artist}</b>
          </>
        )}
      </span>
      <button
        type="button"
        className="repair-drill-chip-clear"
        aria-label={t('tools.findings.clearDrillLabel', {
          defaultValue: 'Show every finding of this type again',
        })}
        title={t('tools.findings.clearDrillLabel', {
          defaultValue: 'Show every finding of this type again',
        })}
        onClick={() => {
          setDrill(null);
          setPage(0);
        }}
      >
        &times;
      </button>
    </span>
  ) : null;

  const findingList = (
    <>
      {viewSwitch ? (
        <div className="repair-findings-toolbar">
          {viewSwitch}
          {groupView === 'list' ? drillChip : null}
        </div>
      ) : null}
      {groupedView}
      {groupedView ? null : (
        <>
          {bar.showBar ? (
            <div className="repair-findings-bulk" id="repair-findings-selection">
              <span className="repair-bulk-count">{bar.countLabel}</span>
              <button
                className="btn btn--sm btn--primary"
                type="button"
                onClick={() => void bulkFix()}
              >
                {t('tools.findings.fixSelectedButton', { defaultValue: 'Fix Selected' })}
              </button>
              <button
                className="btn btn--sm btn--secondary"
                type="button"
                onClick={() => void bulkDismiss()}
              >
                {t('tools.findings.dismissSelectedButton', { defaultValue: 'Dismiss Selected' })}
              </button>
            </div>
          ) : null}

          <div className="repair-list-controls">
            <label
              className="repair-select-all"
              title={t('tools.findings.selectAllOnPage', {
                defaultValue: 'Select all on this page',
              })}
            >
              <input
                type="checkbox"
                id="repair-select-all-cb"
                checked={bar.selectAllChecked}
                ref={(node) => {
                  if (node) node.indeterminate = bar.selectAllIndeterminate;
                }}
                onChange={(event) => toggleSelectAll(event.target.checked)}
              />
              <span>
                {t('tools.findings.selectAllOnPage', { defaultValue: 'Select all on this page' })}
              </span>
            </label>
            <select
              id="repair-findings-sort"
              title={t('tools.findings.sortTitle', { defaultValue: 'Sort' })}
              value={sort}
              onChange={(event) => {
                setSort(event.target.value);
                setPage(0);
              }}
            >
              {(video
                ? VIDEO_SORT_OPTIONS
                : listType === 'native_duplicate_tracks'
                  ? [...SORT_OPTIONS, NEEDS_YOU_SORT]
                  : SORT_OPTIONS
              ).map((option) => (
                <option value={option.value} key={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <select
              id="repair-page-size-select"
              title={t('tools.findings.findingsPerPageTitle', {
                defaultValue: 'Findings per page',
              })}
              value={String(pageSize)}
              onChange={(event) => changePageSize(event.target.value)}
            >
              {REPAIR_PAGE_SIZE_OPTIONS.map((size) => (
                <option value={String(size)} key={size}>
                  {t('tools.findings.perPageOption', { size, defaultValue: '{{size}} / page' })}
                </option>
              ))}
            </select>
            <span className="repair-kb-hint" aria-hidden="true">
              <kbd>j</kbd>
              <kbd>k</kbd> {t('tools.findings.kbMove', { defaultValue: 'move' })} · <kbd>x</kbd>{' '}
              {t('tools.findings.kbSelect', { defaultValue: 'select' })} · <kbd>f</kbd>{' '}
              {t('tools.findings.kbFix', { defaultValue: 'fix' })} · <kbd>d</kbd>{' '}
              {t('tools.findings.kbDismiss', { defaultValue: 'dismiss' })} · <kbd>z</kbd>{' '}
              {t('tools.findings.kbUndo', { defaultValue: 'undo' })}
            </span>
          </div>

          <div className="repair-findings-list" id="repair-findings-list">
            {loadError !== null ? (
              <div className="repair-empty">
                {t('tools.findings.errorLoadingFindings', {
                  defaultValue: 'Error loading findings',
                })}
                <div style={{ marginTop: 6, fontSize: 12, opacity: 0.75 }}>{loadError}</div>
              </div>
            ) : items === null ? (
              <div className="repair-loading">
                {t('tools.findings.loadingFindings', { defaultValue: 'Loading findings...' })}
              </div>
            ) : items.length === 0 ? (
              <div className="repair-empty">
                {t('tools.findings.nothingMatchesFilters', {
                  defaultValue: 'Nothing here matches your filters.',
                })}
              </div>
            ) : (
              items.map((finding, index) => (
                <FindingCard
                  finding={finding}
                  key={finding.id}
                  video={video}
                  info={typeInfo(finding.finding_type)}
                  fixLabel={rowFixLabel(finding)}
                  active={index === cursor}
                  selected={selected.has(finding.id)}
                  expanded={expanded.has(finding.id)}
                  fixing={busyFix.has(finding.id)}
                  onToggleSelect={toggleSelect}
                  onToggleDetail={toggleDetail}
                  jobLabel={jobLabel}
                  onFix={fixOne}
                  onDismiss={dismissOne}
                  onKeep={keepShelfLife}
                  onReopen={reopenOne}
                  onUndo={(target) => void undoOne(target)}
                  onReidentify={setReidentifyingFinding}
                  onKeepDuplicate={(findingId, trackId, planned) =>
                    void keepDuplicate(findingId, trackId, planned)
                  }
                  onApplyCoverArt={(findingId, target) => void applyCoverArt(findingId, target)}
                  onInspectRedownload={handleInspectRedownload}
                  onChanged={refreshAll}
                />
              ))
            )}
          </div>

          <div className="repair-findings-pagination" id="repair-findings-pagination">
            {items && items.length > 0 && pagination.totalPages > 1 ? (
              <>
                {pagination.showPrev ? (
                  <button
                    className="repair-page-btn"
                    type="button"
                    onClick={() => setPage(serverPage - 1)}
                  >
                    &larr;
                  </button>
                ) : null}
                {pagination.showFirst ? (
                  <button className="repair-page-btn" type="button" onClick={() => setPage(0)}>
                    1
                  </button>
                ) : null}
                {pagination.showFirstEllipsis ? (
                  <span className="repair-page-info">...</span>
                ) : null}
                {pagination.pages.map((index) => (
                  <button
                    className={`repair-page-btn ${index === serverPage ? 'active' : ''}`}
                    type="button"
                    key={index}
                    onClick={() => setPage(index)}
                  >
                    {index + 1}
                  </button>
                ))}
                {pagination.showLastEllipsis ? <span className="repair-page-info">...</span> : null}
                {pagination.showLast ? (
                  <button
                    className="repair-page-btn"
                    type="button"
                    onClick={() => setPage(pagination.totalPages - 1)}
                  >
                    {pagination.totalPages}
                  </button>
                ) : null}
                {pagination.showNext ? (
                  <button
                    className="repair-page-btn"
                    type="button"
                    onClick={() => setPage(serverPage + 1)}
                  >
                    &rarr;
                  </button>
                ) : null}
                <span className="repair-page-info">
                  {t('tools.findings.totalCount', {
                    count: total,
                    formatted: total.toLocaleString(),
                    defaultValue: '{{formatted}} total',
                  })}
                </span>
              </>
            ) : null}
          </div>
        </>
      )}
    </>
  );

  return (
    <div className={`repair-findings-surface${focused ? ' focused' : ''}`} ref={surfaceRef}>
      {/* one type is open: the page is that type now, and the library's
          health is a click back. kept mounted so its numbers don't reload. */}
      <div className="repair-findings-overview" hidden={focused}>
        <HealthHero
          groups={groups}
          typeInfo={typeInfo}
          trackCount={trackCount}
          sizeLabel={sizeLabel}
          loading={!groupsLoaded}
          runs={runs}
          runningJobs={runningJobs}
          safeCount={safeCount}
          onFixAllSafe={() => void fixAllSafe()}
          fixAllBusy={Boolean(bulkRun?.running)}
          onPickType={pickType}
        />
      </div>

      {bulkRunBar}

      {!focused && cacheHealth && (cacheHealth.total_entities || cacheHealth.total_searches) ? (
        <div className="repair-cache-health">
          {/* The modal stays vanilla: `openCacheHealthModal` is reached from
              the Metadata Cache card too, and it opens onward into the
              ~320-line failed-MB-lookups manager. */}
          <div className="repair-cache-health-bar" onClick={() => window.openCacheHealthModal?.()}>
            <span className={`repair-cache-health-dot ${cacheHealthScore(cacheHealth)}`} />
            <span className="repair-cache-health-title">
              {t('tools.findings.metadataCacheTitle', { defaultValue: 'Metadata Cache' })}
            </span>
            <span className="repair-cache-health-summary">
              {t('tools.findings.cacheEntities', {
                count: cacheHealth.total_entities || 0,
                formatted: (cacheHealth.total_entities || 0).toLocaleString(),
                defaultValue: '{{formatted}} entities',
              })}{' '}
              · {cacheHealthLabel(cacheHealthScore(cacheHealth))}
            </span>
            <span className="repair-cache-health-action">
              {t('tools.findings.viewDetails', { defaultValue: 'View Details ›' })}
            </span>
          </div>
        </div>
      ) : null}

      {/* The section anchor lands here rather than on the inbox: the toolbar
          is always present, and the inbox is not (a search replaces it). */}
      <div className="repair-findings-toolbar" id="repair-section-findings">
        <div
          className="repair-status-segments"
          role="group"
          aria-label={t('tools.findings.findingStatusAria', { defaultValue: 'Finding status' })}
        >
          {statusSegments.map((segment) => {
            const count = statusCount(segment.value);
            return (
              <button
                type="button"
                key={segment.value || 'all'}
                className={`repair-status-seg${statusFilter === segment.value ? ' active' : ''}`}
                onClick={() => {
                  setStatusFilter(segment.value);
                  setPage(0);
                }}
              >
                {segment.label}
                {count !== null ? (
                  <span className="repair-status-seg-count">{count.toLocaleString()}</span>
                ) : null}
              </button>
            );
          })}
        </div>

        <input
          type="search"
          className="repair-findings-search"
          id="repair-findings-search"
          placeholder={t('tools.findings.searchPlaceholder', {
            defaultValue: 'Search titles and paths…',
          })}
          value={query}
          onChange={(event) => {
            setQuery(event.target.value);
            setPage(0);
          }}
        />

        {/* inside one type the question is how to group ITS rows (the List /
            Albums / Artists switch below), not which view of everything */}
        {focused ? null : (
          <div
            className="repair-view-mode-tabs"
            role="tablist"
            aria-label={t('tools.findings.viewModeAria', { defaultValue: 'Findings View Mode' })}
          >
            {/* issue types first: it's the view that holds every finding */}
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === 'inbox'}
              className={`repair-view-mode-tab${viewMode === 'inbox' ? ' active' : ''}`}
              onClick={() => changeViewMode('inbox')}
            >
              {t('tools.findings.viewIssueTypes', { defaultValue: 'Issue types' })}
            </button>
            {video ? null : (
              <button
                type="button"
                role="tab"
                aria-selected={viewMode === 'albums'}
                className={`repair-view-mode-tab${viewMode === 'albums' ? ' active' : ''}`}
                onClick={() => changeViewMode('albums')}
              >
                {t('tools.findings.viewAlbums', { defaultValue: 'Albums' })}
              </button>
            )}
            <button
              type="button"
              role="tab"
              aria-selected={viewMode === 'table'}
              className={`repair-view-mode-tab${viewMode === 'table' ? ' active' : ''}`}
              onClick={() => changeViewMode('table')}
            >
              {t('tools.findings.viewFlatList', { defaultValue: 'Flat list' })}
            </button>
          </div>
        )}

        <div className="repair-findings-filters">
          <select
            id="repair-findings-job-filter"
            value={jobFilter}
            onChange={(event) => {
              setJobFilter(event.target.value);
              setPage(0);
            }}
          >
            <option value="">
              {t('tools.findings.filterAllFindings', { defaultValue: 'All findings' })}
            </option>
            {jobOptions.map((option) => (
              <option value={option.value} key={option.value}>
                {option.label}
              </option>
            ))}
          </select>
          <select
            id="repair-findings-severity-filter"
            value={severityFilter}
            onChange={(event) => {
              setSeverityFilter(event.target.value);
              setPage(0);
            }}
          >
            <option value="">
              {t('tools.findings.filterAllSeverity', { defaultValue: 'All Severity' })}
            </option>
            {/* `error` is what the corruption detector emits — the most urgent
                findings in the system, and they had no filter at all. Labelled
                Critical because that is the word the rest of the UI uses. */}
            <option value="error">
              {t('tools.findings.severityCritical', { defaultValue: 'Critical' })}
            </option>
            <option value="warning">
              {t('tools.findings.severityWarning', { defaultValue: 'Warning' })}
            </option>
            <option value="info">
              {t('tools.findings.severityInfo', { defaultValue: 'Info' })}
            </option>
          </select>
        </div>

        {/* deletes rows outright, which is not what dismiss does (dismiss
            remembers, clear forgets and lets the next scan raise them again).
            it sits last and quiet so it isn't mistaken for the triage button. */}
        <button
          className="repair-clear-btn"
          type="button"
          title={t('tools.findings.deleteMatchingTitle', {
            defaultValue:
              'Delete the findings these filters match. The next scan can raise them again. Dismiss is the one that remembers.',
          })}
          onClick={() => void clearAll()}
        >
          {t('tools.findings.deleteMatchingButton', { defaultValue: 'Delete matching…' })}
        </button>
      </div>

      {viewMode === 'albums' && !searching ? (
        <div className="repair-albums-view">
          {selectedAlbum ? (
            <AlbumInspectionTray
              group={selectedAlbum}
              status={statusFilter}
              jobId={jobFilter || undefined}
              findingType={listType || undefined}
              onClose={() => setSelectedAlbum(null)}
              onFixFinding={fixOne}
              onDismissFinding={dismissOne}
              onInspectRedownload={handleInspectRedownload}
              onRefresh={refreshAll}
              onReopenFinding={async (id) => {
                if (await reopenFinding(id)) {
                  refreshAll();
                }
              }}
            />
          ) : null}
          {albumsUncovered > 0 ? (
            <div className="repair-albums-uncovered" role="note">
              <span>
                <strong>{albumsUncovered.toLocaleString()}</strong>{' '}
                {t('tools.findings.albumsUncoveredNote', {
                  count: albumsUncovered,
                  defaultValue_one: 'finding isn’t about an album, so it isn’t in this grid.',
                  defaultValue_other:
                    'findings aren’t about an album, so they aren’t in this grid.',
                })}
              </span>
              <button type="button" onClick={() => changeViewMode('inbox')}>
                {t('tools.findings.seeEveryFindingByType', {
                  defaultValue: 'See every finding by issue type',
                })}
              </button>
            </div>
          ) : null}
          <FindingsAlbumGrid
            groupBy="album"
            jobId={jobFilter || undefined}
            status={statusFilter || undefined}
            findingType={listType || undefined}
            q={query.trim() || undefined}
            selectedGroupKey={selectedAlbum?.key}
            refreshToken={refreshToken}
            onOpen={(group) => setSelectedAlbum(group)}
            onLoaded={(covered, capped) => setAlbumCovered(capped ? null : covered)}
          />
        </div>
      ) : viewMode === 'table' && !searching ? (
        findingList
      ) : searching ? (
        <>
          <div className="repair-search-note">
            {t('tools.findings.searchNoteLead', {
              defaultValue: 'Searching every finding for',
            })}{' '}
            <b>{query.trim()}</b>{' '}
            {t('tools.findings.searchNoteTail', {
              defaultValue: '— clear the search to go back to groups.',
            })}
          </div>
          {findingList}
        </>
      ) : (
        <FindingsInbox
          groups={shown}
          typeInfo={typeInfo}
          status={statusFilter}
          severity={severityFilter}
          openType={openType}
          onToggleOpen={toggleOpenGroup}
          onFixGroup={(group, info) => void fixGroup(group, info)}
          onDismissGroup={(group, info) => void dismissGroup(group, info)}
          onReopenGroup={(group, info) => void reopenGroup(group, info)}
          onSetAutoFix={(findingType, on) => void switchAutoFix(findingType, on)}
          busy={Boolean(bulkRun?.running)}
          loading={!groupsLoaded}
        >
          {findingList}
        </FindingsInbox>
      )}

      {/* the same findings by the record they are on. a shelf, not the whole
          grid: the Albums view is one click away and holds the rest. the
          section only shows once there is an album to show. */}
      {viewMode === 'inbox' && !searching && !focused && !video ? (
        <section className="repair-shelf">
          <div className="tools-section-head">
            <h3 className="tools-section-title">
              {t('tools.findings.albumsWithFindings', { defaultValue: 'Albums with findings' })}
            </h3>
            <span className="tools-section-blurb">
              {t('tools.findings.albumsWithFindingsBlurb', {
                defaultValue: 'Open one to work on it track by track.',
              })}
            </span>
            <button
              type="button"
              className="repair-shelf-all"
              onClick={() => changeViewMode('albums')}
            >
              {t('tools.findings.seeAll', { defaultValue: 'See all' })}
            </button>
          </div>
          <FindingsAlbumGrid
            shelf
            groupBy="album"
            jobId={jobFilter || undefined}
            status={statusFilter || undefined}
            refreshToken={refreshToken}
            onOpen={(group) => {
              setSelectedAlbum(group);
              changeViewMode('albums');
            }}
          />
        </section>
      ) : null}

      {prompts.promptNode}

      {shelfLifePick !== undefined ? (
        <ShelfLifeCleanupDialog
          ids={shelfLifePick}
          resolve={(chosen) => {
            setShelfLifePick(undefined);
            if (chosen?.length) void deleteShelfLife(chosen);
          }}
        />
      ) : null}

      {reidentifyingFinding ? (
        <ReidentifyFindingModal
          finding={reidentifyingFinding}
          onApplied={async () => {
            // a suspect-album finding is settled by the re-identify. a re-tag
            // finding is not: the track is re-filed and the next scan closes
            // it, and a dismiss would silence that file for good
            if (reidentifyingFinding.finding_type !== TYPE_RETAG) {
              await dismissOne(reidentifyingFinding.id);
            }
          }}
          onClose={() => {
            setReidentifyingFinding(null);
            refreshAll();
          }}
        />
      ) : null}

      {/* a finding with no track behind it (a fake-lossless FILE finding) has no
          id to search for; its finding id is not a track id */}
      {redownloadFinding && redownloadTrackId ? (
        <RedownloadModal
          track={{
            id: redownloadTrackId,
            track_id: redownloadTrackId,
            title: String(
              (redownloadFinding.details as Record<string, any>)?.track_title ||
                redownloadFinding.title ||
                '',
            ),
            file_path:
              (redownloadFinding.details as Record<string, any>)?.file_path ||
              redownloadFinding.file_path ||
              '',
            format: (redownloadFinding.details as Record<string, any>)?.format || '',
            bitrate: (redownloadFinding.details as Record<string, any>)?.bitrate || 0,
          }}
          album={{
            id: (redownloadFinding.details as Record<string, any>)?.album_id || '',
            name:
              (redownloadFinding.details as Record<string, any>)?.album_title ||
              (redownloadFinding.details as Record<string, any>)?.album ||
              '',
            title:
              (redownloadFinding.details as Record<string, any>)?.album_title ||
              (redownloadFinding.details as Record<string, any>)?.album ||
              '',
            tracks: [
              {
                id: redownloadTrackId,
                track_id: redownloadTrackId,
                title: String(
                  (redownloadFinding.details as Record<string, any>)?.track_title ||
                    redownloadFinding.title ||
                    '',
                ),
                file_path:
                  (redownloadFinding.details as Record<string, any>)?.file_path ||
                  redownloadFinding.file_path ||
                  '',
              },
            ],
          }}
          artistName={String(
            (redownloadFinding.details as Record<string, any>)?.artist_name ||
              (redownloadFinding.details as Record<string, any>)?.artist ||
              '',
          )}
          upgrade={
            redownloadFinding.finding_type === 'quality_upgrade' ||
            redownloadFinding.finding_type === 'fake_lossless'
          }
          onReload={() => {
            refreshAll();
          }}
          onClose={() => {
            setRedownloadFinding(null);
            refreshAll();
          }}
        />
      ) : null}

      {undo ? (
        <div className="repair-undo-bar" role="status" aria-live="polite">
          <span className="repair-undo-text">{undo.label}</span>
          <button type="button" className="repair-undo-btn" onClick={() => void runUndo()}>
            {t('common.action.undo', { defaultValue: 'Undo' })}
          </button>
          <button
            type="button"
            className="repair-undo-close"
            aria-label={t('common.action.close', { defaultValue: 'Close' })}
            onClick={() => setUndo(null)}
          >
            &times;
          </button>
        </div>
      ) : null}
    </div>
  );
}

// ── A finding card ───────────────────────────────────────────────────────────

/** music types whose fix is a re-download: the row opens the source picker
 *  (RedownloadModal) instead of firing a blind fix. */
const MUSIC_REDOWNLOAD_TYPES = new Set([
  'quality_upgrade',
  'missing_discography_track',
  'fake_lossless',
  'short_preview_track',
  'dead_file',
]);

function FindingCard({
  finding,
  video,
  info,
  fixLabel,
  active,
  selected,
  expanded,
  fixing,
  onToggleSelect,
  onToggleDetail,
  jobLabel,
  onFix,
  onDismiss,
  onKeep,
  onReopen,
  onKeepDuplicate,
  onApplyCoverArt,
  onUndo,
  onReidentify,
  onInspectRedownload,
  onChanged,
}: {
  finding: RepairFinding;
  video?: boolean;
  /** the served catalog row for this type */
  info?: FindingTypeInfo;
  /** the fix button's label, or null for a review-only row */
  fixLabel: string | null;
  /** the keyboard cursor is on this row */
  active?: boolean;
  selected: boolean;
  expanded: boolean;
  fixing: boolean;
  onToggleSelect: (id: number, checked: boolean) => void;
  onToggleDetail: (id: number) => void;
  jobLabel: (jobId: string) => string;
  onFix: (finding: RepairFinding, override?: string) => Promise<void>;
  onDismiss: (id: number) => Promise<void>;
  /** Shelf Life only: keep the title instead of deleting it */
  onKeep?: (finding: RepairFinding) => Promise<void>;
  onReopen: (id: number) => Promise<void>;
  onKeepDuplicate: (findingId: number, trackId: string, message?: string) => void;
  onApplyCoverArt: (findingId: number, target: CoverApplyTarget) => void;
  onUndo: (finding: RepairFinding) => void;
  onReidentify: (finding: RepairFinding) => void;
  onInspectRedownload?: (finding: RepairFinding) => void;
  /** something changed the finding outside a fix (a cover picked for it) */
  onChanged?: () => void;
}) {
  const { t } = useTranslation();
  const details = finding.details || {};
  const filePath = findingFilePath(finding);
  const statusBadge = findingStatusBadge(finding.status, finding.user_action);
  const typeLabel = info?.label || findingTypeLabel(finding.finding_type);
  const age = formatCacheAge(finding.created_at);
  const copy = describeFinding(finding, fixLabel);
  const needsYou = finding.status === 'pending' ? needsYouLine(finding) : null;
  const entityName =
    finding.entity_type || t('tools.findings.entityFallback', { defaultValue: 'item' });
  const fixLabelIsDownload =
    Boolean(fixLabel?.toLowerCase().includes('download')) ||
    fixLabel ===
      i18nT('tools.core.fixLabels.deadFile', { defaultValue: 'Re-download or remove' }) ||
    fixLabel === i18nT('tools.core.fixLabels.shortPreviewTrack', { defaultValue: 'Re-download' }) ||
    fixLabel === i18nT('tools.core.fixLabels.fakeLossless', { defaultValue: 'Re-download' });

  return (
    <div
      className={`repair-finding-card ${finding.severity}${active ? ' kb-active' : ''}${
        expanded ? ' expanded' : ''
      }`}
      data-id={finding.id}
      data-job-id={finding.job_id}
      data-mass-orphan={String(Boolean(details.mass_orphan))}
    >
      <div className="repair-finding-main" onClick={() => onToggleDetail(finding.id)}>
        <div className="repair-finding-select" onClick={(event) => event.stopPropagation()}>
          <input
            type="checkbox"
            checked={selected}
            aria-label={t('tools.findings.selectFindingAria', {
              title: finding.title,
              defaultValue: 'Select {{title}}',
            })}
            onChange={(event) => onToggleSelect(finding.id, event.target.checked)}
          />
        </div>
        <FindingArt
          album={finding.album_thumb_url}
          // #2169: a cover finding with no cover shows an empty tile, never
          // the artist's photo standing in for one
          artist={
            finding.finding_type === 'missing_cover_art'
              ? null
              : finding.finding_type === 'missing_artist_art'
                ? // #2760: the photo it found, so a wrong match shows in the list
                  String(finding.details?.found_artist_url || '') || finding.artist_thumb_url
                : finding.artist_thumb_url
          }
          file={finding.entity_type === 'file' || finding.entity_type === 'folder'}
        />
        <div className="repair-finding-content">
          <div className="repair-finding-title">
            {finding.severity === 'info' ? null : (
              <span
                className={`repair-finding-icon ${finding.severity}`}
                title={finding.severity}
              />
            )}
            <span className="repair-finding-name">{copy.title}</span>
            <span className="repair-finding-type-badge">{typeLabel}</span>
            {statusBadge ? (
              <span className={`repair-finding-status-badge ${finding.status}`}>{statusBadge}</span>
            ) : null}
            {needsYou ? (
              <span className="repair-finding-status-badge needs-you" title={needsYou}>
                {t('tools.findings.needsYouBadge', { defaultValue: 'Needs you' })}
              </span>
            ) : null}
            {finding.locked && finding.status === 'pending' ? (
              <span
                className="repair-finding-status-badge locked"
                title={t('tools.findings.lockedTitle', {
                  entity:
                    finding.locked.entity_type === 'artist'
                      ? t('tools.findings.lockedEntityArtist', { defaultValue: 'artist' })
                      : t('tools.findings.lockedEntityAlbum', { defaultValue: 'album' }),
                  defaultValue:
                    'This {{entity}} is reviewed and locked. Fix all leaves it alone. The button on this row still works.',
                })}
              >
                {t('tools.findings.lockedBadge', { defaultValue: 'Locked' })}
              </span>
            ) : null}
            {finding.status === 'pending' && finding.details?.needs_confirmation ? (
              <span
                className="repair-finding-status-badge locked"
                title={t('tools.findings.needsConfirmationTitle', {
                  defaultValue:
                    'No provider confirms this. Fix all leaves it alone. The button on this row still works.',
                })}
              >
                {t('tools.findings.checkItBadge', { defaultValue: 'Check it' })}
              </span>
            ) : null}
          </div>
          {copy.sub ? <div className="repair-finding-sub">{copy.sub}</div> : null}
          {needsYou ? <div className="repair-finding-needs">{needsYou}</div> : null}
        </div>
        {/* what is wrong, as a sentence, in the middle of the row where a wide
            screen used to leave a gap */}
        <div className="repair-finding-desc">{copy.problem}</div>
        <span className="repair-finding-age">{age === '—' ? '' : age}</span>
        {/* This wrapper swallows clicks so the row toggle doesn't undo them. */}
        <div className="repair-finding-actions" onClick={(event) => event.stopPropagation()}>
          {finding.status === 'pending' ? (
            <>
              {video && finding.finding_type === 'shelf_life' && onKeep ? (
                <button
                  className="repair-finding-btn keep"
                  type="button"
                  title={t('tools.findings.keepShelfLifeHint', {
                    defaultValue: "Keep it. Shelf Life won't flag it again while it's kept",
                  })}
                  aria-label={t('tools.findings.keepFindingAria', {
                    title: finding.title,
                    defaultValue: 'Keep {{title}}',
                  })}
                  onClick={() => void onKeep(finding)}
                >
                  {t('tools.findings.keepTitleButton', { defaultValue: 'Keep' })}
                </button>
              ) : null}
              {fixLabel ? (
                <button
                  className={`repair-finding-btn fix${info?.destructive ? ' destructive' : ''}`}
                  type="button"
                  title={info?.confirm ? `${fixLabel}: ${info.confirm}` : fixLabel}
                  disabled={fixing}
                  onClick={() => {
                    if (
                      !video &&
                      (MUSIC_REDOWNLOAD_TYPES.has(finding.finding_type) || fixLabelIsDownload) &&
                      onInspectRedownload &&
                      findingRedownloadTrackId(finding)
                    ) {
                      onInspectRedownload(finding);
                    } else {
                      void onFix(finding);
                    }
                  }}
                >
                  {fixing ? '...' : fixLabel}
                </button>
              ) : null}
              {/* #2086: a file moved away on purpose has nothing to download.
                  the row's one button opened the re-download picker, so
                  taking the track out was only reachable through Fix Selected */}
              {!video && fixLabel && finding.finding_type === TYPE_DEAD ? (
                <button
                  className="repair-finding-btn alt"
                  type="button"
                  title={t('tools.findings.removeTrackTitle', {
                    defaultValue: 'Take this track out of your library. Nothing is downloaded.',
                  })}
                  disabled={fixing}
                  onClick={() => {
                    // the row comes off the library for good, so it asks once
                    void (async () => {
                      const confirmed = await window.showConfirmDialog?.({
                        title: t('tools.findings.removeFromLibraryTitle', {
                          defaultValue: 'Remove from library',
                        }),
                        message: t('tools.findings.removeFromLibraryMessage', {
                          title: copy.title,
                          defaultValue:
                            'Take "{{title}}" out of your library? Its file is already gone, and nothing is downloaded.',
                        }),
                        confirmText: t('tools.findings.remove', { defaultValue: 'Remove' }),
                        destructive: true,
                      });
                      if (confirmed) await onFix(finding, 'remove');
                    })();
                  }}
                >
                  {t('tools.findings.remove', { defaultValue: 'Remove' })}
                </button>
              ) : null}
              <button
                className="repair-finding-btn dismiss"
                type="button"
                title={t('tools.findings.dismissButtonTitle', {
                  defaultValue:
                    "Dismiss. It won't be raised again (you can undo, or reopen it later)",
                })}
                aria-label={t('tools.findings.dismissFindingAria', {
                  title: finding.title,
                  defaultValue: 'Dismiss {{title}}',
                })}
                onClick={() => void onDismiss(finding.id)}
              >
                <svg
                  width="15"
                  height="15"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  aria-hidden="true"
                >
                  <path d="M6 6l12 12M18 6L6 18" />
                </svg>
              </button>
            </>
          ) : (
            // Dismiss is permanent by design. Offering it freely is only fair
            // if it can be taken back, and this is the only place that undo
            // could live — the row is the thing that was dismissed.
            <button
              className="repair-finding-btn reopen"
              type="button"
              title={t('tools.findings.reopenFindingTitle', {
                defaultValue: 'Reopen — put this finding back in the open list',
              })}
              onClick={() => void onReopen(finding.id)}
            >
              {t('tools.findings.reopenButton', { defaultValue: 'Reopen' })}
            </button>
          )}
          <button
            className={`repair-finding-expand-btn${expanded ? ' open' : ''}`}
            type="button"
            data-finding={finding.id}
            title={
              expanded
                ? t('tools.findings.hideDetailsTitle', { defaultValue: 'Hide details' })
                : t('tools.findings.detailsTitle', { defaultValue: 'Details' })
            }
            aria-expanded={expanded}
            onClick={(event) => {
              // This chevron was decorative — the row body was the only way to
              // expand, so the one control that LOOKS like the expander did
              // nothing. stopPropagation, or the row toggle undoes this click.
              event.stopPropagation();
              onToggleDetail(finding.id);
            }}
          >
            <svg
              width="16"
              height="16"
              viewBox="0 0 24 24"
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
        </div>
      </div>
      {finding.last_error ? (
        // the row's own fix button is the way to try again; a second button
        // here said the same thing in different words
        <div className="repair-finding-error-banner" role="note">
          <span className="repair-finding-error-title">
            {t('tools.findings.lastTryFailed', { defaultValue: 'Last try failed' })}
          </span>
          <span className="repair-finding-error-text">{finding.last_error}</span>
          {/* an error that says "use Re-identify" opens it right here. it used
              to send you to a menu on another page (#2043) */}
          {needsReidentify(finding) ? (
            <button
              type="button"
              className="repair-finding-btn undo"
              onClick={() => onReidentify(finding)}
            >
              {t('tools.findings.reidentifyButton', { defaultValue: 'Re-identify…' })}
            </button>
          ) : null}
        </div>
      ) : null}
      <div
        className={`repair-finding-detail${expanded ? ' open' : ''}`}
        id={`repair-detail-${finding.id}`}
      >
        <div className="repair-finding-detail-inner">
          {/* Mounted ONLY while open. Every collapsed row used to build its
              full 20-branch detail tree and fetch its album/artist art, hidden
              behind max-height:0 — so a 100-row page rendered 100 invisible
              panels and hammered the thumbnail endpoints for them. */}
          {expanded && copy.fix && finding.status === 'pending' ? (
            <p className="repair-finding-fixline">{copy.fix}</p>
          ) : null}
          {expanded ? (
            video ? (
              <VideoFindingDetail
                finding={finding}
                onFixAction={(target, action) => void onFix(target, action)}
              />
            ) : (
              <FindingDetail
                finding={finding}
                onKeepDuplicate={onKeepDuplicate}
                onApplyCoverArt={onApplyCoverArt}
                onUndo={onUndo}
                onFixAction={(target, action) => void onFix(target, action)}
                onChanged={onChanged}
              />
            )
          ) : null}
          {expanded ? (
            <div className="repair-finding-foot">
              {filePath ? <div className="repair-finding-path">{filePath}</div> : null}
              <div className="repair-finding-meta">
                {/* The display name the filter dropdown uses — a row showing the
                    raw snake_case id meant the same job went by two different
                    names on one screen. The entity id is for us, not the user:
                    it lives in the tooltip now. */}
                <span
                  title={
                    finding.entity_id
                      ? t('tools.findings.entityTooltip', {
                          entity: entityName,
                          id: finding.entity_id,
                          defaultValue: '{{entity}} {{id}}',
                        })
                      : undefined
                  }
                >
                  {jobLabel(finding.job_id)}
                </span>
                <span>&middot;</span>
                <span>
                  {age === i18nT('tools.core.age.now', { defaultValue: 'now' })
                    ? t('tools.findings.foundJustNow', { defaultValue: 'found just now' })
                    : age === '—'
                      ? t('tools.findings.foundUnknown', { defaultValue: 'found' })
                      : t('tools.findings.foundAgo', {
                          age,
                          defaultValue: 'found {{age}} ago',
                        })}
                </span>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}
