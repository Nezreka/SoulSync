import { useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';
import { useFeatureOn } from '@/platform/features';
import { useMusicVideosAllowed } from '@/platform/shell/my-permissions';

import type { SearchControllerState } from '../-search.use-controller';

import { sourceLabel, visibleSources } from '../-search.helpers';
import { SOURCE_LABELS } from '../-search.types';
import { ALL_SOURCES, unifiedMembers, unifiedProgress } from '../-search.unified';
import { CaretIcon, DiscIcon, FileIcon, FilmIcon, LayersIcon } from './search-icons';
import styles from './search.module.css';

/** not metadata providers: each is its own tab */
const MODE_SOURCES = new Set(['youtube_videos', 'soulseek']);

export type SearchMode = 'catalog' | 'videos' | 'files';

export function modeOf(source: string): SearchMode {
  if (source === 'youtube_videos') return 'videos';
  if (source === 'soulseek') return 'files';
  return 'catalog';
}

/** the catalog (metadata) sources, in picker order */
export function catalogSources(state: SearchControllerState): string[] {
  return visibleSources(state.enabledExperimental).filter((s) => !MODE_SOURCES.has(s));
}

/**
 * What to search: Catalog (a metadata source), Videos, Files (basic search).
 *
 * #enh-source-row and the data-source on each tab are load-bearing. the global
 * download widget and the api monitor hand a query over by clicking
 * `#enh-source-row [data-source="soulseek"]`, and the page tour points here.
 * Catalog carries the catalog source it returns to, so a click on it lands
 * back where the user was.
 */
export function ModeTabs({
  state,
  catalogSource,
  onSelect,
}: {
  state: SearchControllerState;
  /** the metadata source Catalog returns to */
  catalogSource: string;
  onSelect: (source: string) => void;
}) {
  const { t } = useTranslation();
  const mode = modeOf(state.activeSource);
  // music videos switched off (#1909): no Videos tab, unless you're on it.
  // not part of this profile (#2166): no tab at all
  const videosAllowed = useMusicVideosAllowed();
  const videosOn = useFeatureOn('music_videos');
  // the hint says what each one searches. "files" alone meant nothing to
  // someone who'd never used soulseek (#1909)
  const tabs: {
    mode: SearchMode;
    source: string;
    label: string;
    hint: string;
    icon: React.ReactNode;
  }[] = [
    {
      mode: 'catalog',
      source: catalogSource,
      label: t('search.modeTabs.catalog', { defaultValue: 'Catalog' }),
      hint: t('search.modeTabs.catalogHint', {
        defaultValue:
          'Artists, albums and tracks from a music catalogue. Downloads arrive tagged and filed.',
      }),
      icon: <DiscIcon />,
    },
    ...(videosAllowed && (videosOn || mode === 'videos')
      ? [
          {
            mode: 'videos' as const,
            source: 'youtube_videos',
            label: t('search.modeTabs.videos', { defaultValue: 'Videos' }),
            hint: t('search.modeTabs.videosHint', { defaultValue: 'Music videos from YouTube.' }),
            icon: <FilmIcon />,
          },
        ]
      : []),
    {
      mode: 'files',
      source: 'soulseek',
      label: t('search.modeTabs.files', { defaultValue: 'Files' }),
      hint: t('search.modeTabs.filesHint', {
        defaultValue: 'Search your download sources directly and pick the exact file.',
      }),
      icon: <FileIcon />,
    },
  ];
  return (
    <div
      className={styles.modes}
      id="enh-source-row"
      role="tablist"
      aria-label={t('search.modeTabs.ariaLabel', { defaultValue: 'What to search' })}
      data-tour="search.modes"
    >
      {tabs.map((tab) => (
        <button
          key={tab.mode}
          type="button"
          role="tab"
          data-source={tab.source}
          title={tab.hint}
          aria-selected={mode === tab.mode}
          onClick={(event) => {
            // the page re-renders on select and detaches this node; stopping
            // here keeps the outside-click dismiss from also firing
            event.stopPropagation();
            onSelect(tab.source);
          }}
        >
          {tab.icon}
          {tab.label}
        </button>
      ))}
    </div>
  );
}

export function SourceLogo({ source }: { source: string }) {
  if (source === ALL_SOURCES) {
    return (
      <span className={styles.sourceLogo} aria-hidden="true">
        <LayersIcon />
      </span>
    );
  }
  const info = SOURCE_LABELS[source];
  return (
    <span className={styles.sourceLogo} aria-hidden="true">
      {info?.logo ? <img src={info.logo} alt="" loading="lazy" /> : (info?.icon ?? '♪')}
    </span>
  );
}

/**
 * The source pill inside the search field, and its menu.
 *
 * a source with no credentials opens Settings instead of becoming the active
 * source: an unconfigured source can only ever show an empty page and blame
 * the provider for it. a source the server answered from somewhere else says
 * so in the menu.
 */
/**
 * "All sources" at the head of the menu (#2051). It asks every source below
 * that is set up, so its note counts them, and while it is searching says how
 * many have answered.
 */
function AllSourcesItem({
  state,
  onSelect,
}: {
  state: SearchControllerState;
  onSelect: () => void;
}) {
  const { t } = useTranslation();
  const members = unifiedMembers(catalogSources(state), state.configuredSources);
  // one source is not "all": there is nothing to bring together
  if (members.length < 2) return null;
  const active = state.activeSource === ALL_SOURCES;
  const progress = unifiedProgress(
    members,
    state.sources,
    state.loadingSources,
    state.failedSources,
  );
  const note =
    active && progress.pending.length
      ? t('search.sourceRow.allSourcesAnswered', {
          defaultValue: '{{answered}} of {{total}} answered',
          answered: progress.answered.length,
          total: progress.total,
        })
      : t('search.sourceRow.allSourcesAtOnce', {
          defaultValue: '{{count}} sources at once',
          count: members.length,
        });
  return (
    <button
      type="button"
      role="menuitemradio"
      aria-checked={active}
      className={styles.menuItem}
      data-source={ALL_SOURCES}
      title={t('search.sourceRow.allSourcesTitle', {
        defaultValue:
          'Ask every source that is set up and bring the answers together. The same release from several sources shows once.',
      })}
      onClick={(event) => {
        event.stopPropagation();
        onSelect();
      }}
    >
      <SourceLogo source={ALL_SOURCES} />
      <span>{sourceLabel(ALL_SOURCES)}</span>
      <span className={styles.menuNote}>{note}</span>
    </button>
  );
}

export function SourcePicker({
  state,
  onSelect,
  onOpenSettings,
}: {
  state: SearchControllerState;
  onSelect: (source: string) => void;
  onOpenSettings: (source: string) => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLDivElement>(null);
  const mode = modeOf(state.activeSource);

  useEffect(() => {
    if (!open) return;
    const onDown = (event: MouseEvent) => {
      if (!wrapRef.current?.contains(event.target as Node)) setOpen(false);
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  if (mode === 'videos') {
    return (
      <span className={styles.source} data-static data-tour="search.source">
        <SourceLogo source="youtube_videos" />
        <span className={styles.sourceLabel}>YouTube</span>
      </span>
    );
  }

  const current = state.activeSource;
  return (
    <div ref={wrapRef} style={{ display: 'contents' }}>
      <button
        type="button"
        className={styles.source}
        data-tour="search.source"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label={t('search.sourceRow.searchWithSource', {
          defaultValue: 'Search with {{source}}',
          source: sourceLabel(current),
        })}
        onClick={(event) => {
          event.stopPropagation();
          setOpen((v) => !v);
        }}
      >
        <SourceLogo source={current} />
        <span className={styles.sourceLabel}>{sourceLabel(current)}</span>
        <CaretIcon className={styles.caret} />
      </button>
      {open ? (
        <div
          className={styles.menu}
          role="menu"
          aria-label={t('search.sourceRow.searchWith', { defaultValue: 'Search with' })}
        >
          <div className={styles.menuHead}>
            {t('search.sourceRow.searchWith', { defaultValue: 'Search with' })}
          </div>
          <AllSourcesItem
            state={state}
            onSelect={() => {
              setOpen(false);
              onSelect(ALL_SOURCES);
            }}
          />
          {catalogSources(state).map((source) => {
            const configured = state.configuredSources[source] !== false;
            const served = state.fallbacks[source];
            const loading = state.loadingSources.has(source);
            const note = !configured
              ? t('search.sourceRow.notSetUp', { defaultValue: 'Not set up' })
              : served
                ? t('search.sourceRow.showingSource', {
                    defaultValue: 'Showing {{source}}',
                    source: sourceLabel(served),
                  })
                : loading
                  ? t('search.sourceRow.searching', { defaultValue: 'Searching…' })
                  : '';
            return (
              <button
                key={source}
                type="button"
                role="menuitemradio"
                aria-checked={source === current}
                className={styles.menuItem}
                data-source={source}
                data-unconfigured={configured ? undefined : true}
                title={
                  configured
                    ? undefined
                    : t('search.sourceRow.notSetUpTitle', {
                        defaultValue: "{{source}} isn't set up. Opens Settings.",
                        source: sourceLabel(source),
                      })
                }
                onClick={(event) => {
                  event.stopPropagation();
                  setOpen(false);
                  if (!configured) {
                    onOpenSettings(source);
                    return;
                  }
                  onSelect(source);
                }}
              >
                <SourceLogo source={source} />
                <span>{sourceLabel(source)}</span>
                <span className={styles.menuNote}>{note}</span>
              </button>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}
