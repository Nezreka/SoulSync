/**
 * The playlist picker: source tabs, the card strip, the mode toggle and the
 * build row (_explorerLoadPlaylists :50, explorerRenderPickerCards :102,
 * index.html:4150-4179).
 *
 * Presentational only — every decision it renders comes from
 * `explorerCardView` / `groupPlaylistsBySource`, and every action is a prop.
 */

import { useMemo } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { ExplorerMode, MirroredPlaylist } from '../-explorer.types';

import {
  explorerCardView,
  explorerSourceLabel,
  groupPlaylistsBySource,
  type ExplorerCardView,
} from '../-explorer.core';

/** What the Discover button on a card is currently saying (explorerStartDiscovery :196, :201). */
export type DiscoverButtonState = 'idle' | 'starting' | 'open';

const DISCOVER_LABEL: Record<DiscoverButtonState, () => string> = {
  idle: () => i18nT('sync.explorer.discoverIdle', { defaultValue: 'Identify' }),
  starting: () => i18nT('sync.explorer.discoverStarting', { defaultValue: 'Starting...' }),
  open: () => i18nT('sync.explorer.discoverOpen', { defaultValue: 'Open' }),
};

interface PickerCardProps {
  playlist: MirroredPlaylist;
  view: ExplorerCardView;
  active: boolean;
  /** A live discovery percentage replaces the meta line entirely (initExplorer :37-40). */
  livePercent: number | null;
  discoverState: DiscoverButtonState;
  onSelect: () => void;
  onDiscover: () => void;
}

function PickerCard({
  playlist,
  view,
  active,
  livePercent,
  discoverState,
  onSelect,
  onDiscover,
}: PickerCardProps) {
  const { t } = useTranslation();
  const image = playlist.image_url || '';
  const progress = livePercent !== null ? Math.round(livePercent) : view.pct;
  const source = playlist.source || 'playlist';
  const classes = [
    'explorer-picker-card',
    active ? 'active' : '',
    view.isReady ? '' : 'not-ready',
    view.wasExplored ? 'explored' : '',
  ]
    .filter(Boolean)
    .join(' ');

  return (
    // #1289: the 50% readiness gate is gone as a click block — every card opens.
    // isReady survives as the "thin discovery" warning signal (badge, meta
    // styling, Discover button), not a lock.
    <div
      className={classes}
      data-id={playlist.id}
      onClick={onSelect}
      role="button"
      tabIndex={0}
      onKeyDown={(event) => {
        // ignore keys bubbling up from nested controls (e.g. the Discover button)
        if (event.target !== event.currentTarget) return;
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onSelect();
        }
      }}
      title={
        view.isReady
          ? undefined
          : t('sync.explorer.onlyPctIdentified', {
              defaultValue: 'Only {{pct}}% identified — results may be thin. Explore anyway.',
              pct: view.pct,
            })
      }
    >
      <div className="explorer-picker-card-art">
        {image ? (
          <img src={image} alt="" loading="lazy" />
        ) : (
          <div className="explorer-picker-card-art-placeholder">♫</div>
        )}
        <div className="explorer-picker-card-art-shade" />
        <span className="explorer-picker-card-source">{explorerSourceLabel(source)}</span>
      </div>
      <div className="explorer-picker-card-info">
        <div className="explorer-picker-card-name-row">
          <div className="explorer-picker-card-name">
            {playlist.name || t('sync.explorer.untitled', { defaultValue: 'Untitled' })}
          </div>
          {view.badge ? (
            <div
              className={`explorer-picker-card-badge ${view.badge.kind}`}
              title={view.badge.title}
            >
              {view.badge.text}
            </div>
          ) : null}
        </div>
        <div className="explorer-picker-card-meta">
          {livePercent !== null ? (
            <span className="explorer-discovering-live">
              {t('sync.explorer.discoveringLive', {
                defaultValue: 'Discovering... {{percent}}%',
                percent: Math.round(livePercent),
              })}
            </span>
          ) : (
            <>
              {t('sync.explorer.trackCount', {
                defaultValue: '{{count}} tracks',
                count: view.total,
              })}{' '}
              ·{' '}
              {view.metaClass ? (
                <span className={view.metaClass}>{view.metaText}</span>
              ) : (
                view.metaText
              )}
              {view.statusParts.length > 0 ? (
                <>
                  <br />
                  {view.statusParts.map((part, i) => (
                    <span key={part.className}>
                      {i > 0 ? ' · ' : null}
                      <span className={part.className}>{part.text}</span>
                    </span>
                  ))}
                </>
              ) : null}
            </>
          )}
        </div>
        <div className="explorer-picker-card-progress" aria-hidden="true">
          <span style={{ width: `${Math.max(0, Math.min(100, progress))}%` }} />
        </div>
        <div className="explorer-picker-card-footer">
          <span>
            {t('sync.explorer.identifiedCount', {
              defaultValue: '{{count}} identified',
              count: view.discovered.toLocaleString(),
            })}
          </span>
          {view.showDiscoverButton ? (
            <button
              type="button"
              className="explorer-picker-discover-btn"
              disabled={discoverState === 'starting'}
              title={
                discoverState === 'open'
                  ? t('sync.explorer.discoverReopenTitle', {
                      defaultValue: 'Reopen identification modal',
                    })
                  : t('sync.explorer.discoverStartTitle', { defaultValue: 'Start identification' })
              }
              onClick={(event) => {
                event.stopPropagation();
                onDiscover();
              }}
            >
              {DISCOVER_LABEL[discoverState]()}
            </button>
          ) : (
            <span className="explorer-picker-card-ready">
              {t('sync.explorer.ready', { defaultValue: 'Ready' })}
            </span>
          )}
        </div>
      </div>
    </div>
  );
}

export interface ExplorerPickerProps {
  playlists: MirroredPlaylist[];
  activeSource: string | null;
  onSelectSource: (source: string) => void;
  selectedPlaylistId: number | null;
  onSelectPlaylist: (id: number) => void;
  onStartDiscovery: (id: number) => void;
  discoverStates: Record<number, DiscoverButtonState>;
  liveDiscovery: Record<number, number>;
  mode: ExplorerMode;
  onSetMode: (mode: ExplorerMode) => void;
  building: boolean;
  /** True once a tree has been built, which is when the vanilla's build button
   *  loses its long label for good (explorerBuildTree :373). */
  hasBuilt: boolean;
  onBuild: () => void;
}

export function ExplorerPicker({
  playlists,
  activeSource,
  onSelectSource,
  selectedPlaylistId,
  onSelectPlaylist,
  onStartDiscovery,
  discoverStates,
  liveDiscovery,
  mode,
  onSetMode,
  building,
  hasBuilt,
  onBuild,
}: ExplorerPickerProps) {
  const { t } = useTranslation();
  const {
    groups,
    showTabs,
    activeSource: resolvedSource,
  } = groupPlaylistsBySource(playlists, activeSource);
  const visible = groups.find((group) => group.source === resolvedSource)?.playlists ?? [];
  const selected = playlists.find((playlist) => playlist.id === selectedPlaylistId);
  const stats = useMemo(() => {
    const views = playlists.map(explorerCardView);
    const ready = views.filter((view) => view.isReady).length;
    const explored = views.filter((view) => view.wasExplored).length;
    const totalTracks = views.reduce((sum, view) => sum + view.total, 0);
    return { ready, explored, totalTracks };
  }, [playlists]);

  return (
    <div className="explorer-playlist-picker" id="explorer-playlist-picker">
      <div className="explorer-picker-command">
        <div className="explorer-picker-command-copy">
          <span className="explorer-kicker">
            {t('sync.explorer.identificationMap', { defaultValue: 'Identification map' })}
          </span>
          <h3>
            {t('sync.explorer.pickerHeading', {
              defaultValue: 'Turn a synced playlist into a release graph.',
            })}
          </h3>
        </div>
        <div
          className="explorer-picker-stats"
          aria-label={t('sync.explorer.pickerSummaryAria', {
            defaultValue: 'Explorer playlist summary',
          })}
        >
          <span>
            <strong>{playlists.length.toLocaleString()}</strong>{' '}
            {t('sync.explorer.statPlaylists', { defaultValue: 'playlists' })}
          </span>
          <span>
            <strong>{stats.ready.toLocaleString()}</strong>{' '}
            {t('sync.explorer.statWellIdentified', { defaultValue: 'well identified' })}
          </span>
          <span>
            <strong>{stats.explored.toLocaleString()}</strong>{' '}
            {t('sync.explorer.statExplored', { defaultValue: 'explored' })}
          </span>
          <span>
            <strong>{stats.totalTracks.toLocaleString()}</strong>{' '}
            {t('sync.explorer.statTracks', { defaultValue: 'tracks' })}
          </span>
        </div>
      </div>
      <div className="explorer-picker-top">
        <div
          className="explorer-picker-tabs"
          id="explorer-picker-tabs"
          style={showTabs ? undefined : { display: 'none' }}
        >
          {showTabs
            ? groups.map((group) => (
                <button
                  type="button"
                  key={group.source}
                  className={`explorer-picker-tab${group.source === resolvedSource ? ' active' : ''}`}
                  data-source={group.source}
                  onClick={() => onSelectSource(group.source)}
                >
                  {group.label} <span className="explorer-picker-tab-count">{group.count}</span>
                </button>
              ))
            : null}
        </div>
        <div className="explorer-controls">
          <div className="explorer-mode-toggle">
            <button
              type="button"
              className={`explorer-mode-btn${mode === 'albums' ? ' active' : ''}`}
              data-mode="albums"
              onClick={() => onSetMode('albums')}
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
              >
                <rect x="3" y="3" width="7" height="7" rx="1" />
                <rect x="14" y="3" width="7" height="7" rx="1" />
                <rect x="3" y="14" width="7" height="7" rx="1" />
                <rect x="14" y="14" width="7" height="7" rx="1" />
              </svg>
              {t('sync.explorer.modeAlbums', { defaultValue: 'Albums' })}
            </button>
            <button
              type="button"
              className={`explorer-mode-btn${mode === 'discographies' ? ' active' : ''}`}
              data-mode="discographies"
              onClick={() => onSetMode('discographies')}
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2"
              >
                <line x1="8" y1="6" x2="21" y2="6" />
                <line x1="8" y1="12" x2="21" y2="12" />
                <line x1="8" y1="18" x2="21" y2="18" />
                <line x1="3" y1="6" x2="3.01" y2="6" />
                <line x1="3" y1="12" x2="3.01" y2="12" />
                <line x1="3" y1="18" x2="3.01" y2="18" />
              </svg>
              {t('sync.explorer.modeDiscographies', { defaultValue: 'Full Discog' })}
            </button>
          </div>
        </div>
      </div>

      <div className="explorer-picker-scroll" id="explorer-picker-scroll">
        {playlists.length === 0 ? (
          <div className="explorer-picker-empty">
            {t('sync.explorer.noMirroredPlaylists', {
              defaultValue: 'No mirrored playlists found. Sync a playlist first.',
            })}
          </div>
        ) : (
          visible.map((playlist) => (
            <PickerCard
              key={playlist.id}
              playlist={playlist}
              view={explorerCardView(playlist)}
              active={playlist.id === selectedPlaylistId}
              livePercent={liveDiscovery[playlist.id] ?? null}
              discoverState={discoverStates[playlist.id] ?? 'idle'}
              onSelect={() => onSelectPlaylist(playlist.id)}
              onDiscover={() => onStartDiscovery(playlist.id)}
            />
          ))
        )}
      </div>

      <div className="explorer-build-row">
        <div className="explorer-build-hint" id="explorer-build-hint">
          {selectedPlaylistId === null
            ? t('sync.explorer.selectPlaylistHint', {
                defaultValue: 'Select a playlist above, then explore',
              })
            : selected
              ? t('sync.explorer.readyName', {
                  defaultValue: 'Ready: {{name}}',
                  name: selected.name || t('sync.explorer.untitled', { defaultValue: 'Untitled' }),
                })
              : ''}
        </div>
        <button
          type="button"
          className="explorer-build-btn"
          id="explorer-build-btn"
          disabled={building}
          onClick={onBuild}
        >
          <svg
            width="16"
            height="16"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
          >
            <circle cx="11" cy="11" r="8" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
          </svg>
          {/* The vanilla's finally block reset this to the shorter "Explore"
              rather than the markup's original label, so the button keeps that
              wording for the rest of the session (explorerBuildTree :373). */}
          {building
            ? t('sync.explorer.building', { defaultValue: 'Building...' })
            : hasBuilt
              ? t('sync.explorer.explore', { defaultValue: 'Explore' })
              : t('sync.explorer.exploreSelectedPlaylist', {
                  defaultValue: 'Explore Selected Playlist',
                })}
        </button>
      </div>
    </div>
  );
}
