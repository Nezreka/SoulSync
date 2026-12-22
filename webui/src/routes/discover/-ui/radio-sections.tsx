import { useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { LastfmTrackResult } from '../-discover.lastfm-radio';
import type { LbTabId } from '../-discover.listenbrainz';
import type { DiscoverMix } from '../-discover.mixes';

import { resultSubtitle } from '../-discover.lastfm-radio';
import { lbSubtitle, LB_TABS } from '../-discover.listenbrainz';
import { DiscoverSection } from './discover-section';
import { DiscoverMixCard } from './mix-shelf';

/**
 * The Last.fm Radio and ListenBrainz sections.
 *
 * Transcribed from index.html 5125-5182, discover.js 3250-3300 (the search
 * dropdown) and 3458-3675 (the ListenBrainz tabs, connect state and groups).
 *
 * HISTORY. The first version of both was invented: made-up row classes with no
 * artwork on the Last.fm results, a made-up `.listenbrainz-tab` tab strip with
 * disabled placeholder tabs, and a one-line connect prompt. The vanilla reuses
 * the DECADE tab styling (`.decade-tabs-inner` > `.decade-tab[data-tab]`),
 * renders ONLY tabs that have data, and its connect state is a full
 * `.lb-empty-state` card with an icon, copy, a settings button and a help link.
 */

// ── Last.fm Radio ────────────────────────────────────────────────────────────

export interface LastfmRadioSectionProps {
  query: string;
  results: LastfmTrackResult[];
  dropdownOpen: boolean;
  /** The dropdown shows a mini spinner while the request is in flight (3254). */
  searching?: boolean;
  mixes: DiscoverMix[];
  loaded: boolean;
  generating?: boolean;
  onQueryChange: (query: string) => void;
  onPick: (track: LastfmTrackResult) => void;
  onClear: () => void;
  onDismiss?: () => void;
  onOpenMix: (key: string) => void;
  onPlayMix?: (key: string) => void;
  /** which mix key is currently resolving against the library, if any. */
  playingKey?: string | null;
}

export function LastfmRadioSection({
  query,
  results,
  dropdownOpen,
  searching,
  mixes,
  loaded,
  generating,
  onQueryChange,
  onPick,
  onClear,
  onDismiss,
  onOpenMix,
  onPlayMix,
  playingKey,
}: LastfmRadioSectionProps) {
  const { t } = useTranslation();
  // the vanilla closed the dropdown on any outside click (3387-3394); the
  // port only had Escape, leaving an open panel floating over the page
  const wrapRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    if (!dropdownOpen) return;
    const onPointerDown = (event: PointerEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(event.target as Node))
        (onDismiss ?? onClear)();
    };
    document.addEventListener('pointerdown', onPointerDown);
    return () => document.removeEventListener('pointerdown', onPointerDown);
  }, [dropdownOpen, onClear, onDismiss]);

  return (
    <DiscoverSection
      id="lastfm-radio"
      // The layout KEY is `lastfm-radio`; the vanilla's element is
      // `#lastfm-radio-section`, and style.css targets that.
      domId="lastfm-radio-section"
      title={t('discover.radioSections.lastfmTitle', { defaultValue: '📻 Last.fm Radio' })}
      subtitle={t('discover.radioSections.lastfmSubtitle', {
        defaultValue: 'Search a track to generate a similar-tracks playlist',
      })}
      // This section is its own search UI, so it stays even with no radios yet.
      count={1}
      loaded={loaded}
    >
      <div className="lastfm-radio-search" id="lastfm-radio-search-section">
        <div className="lastfm-radio-search-row">
          <div className="lastfm-radio-input-wrap" ref={wrapRef}>
            <input
              type="text"
              id="lastfm-radio-input"
              placeholder={t('discover.radioSections.lastfmPlaceholder', {
                defaultValue: 'Search a track to generate a radio...',
              })}
              autoComplete="off"
              disabled={generating}
              value={query}
              onChange={(e) => onQueryChange(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') onClear();
              }}
            />
            {dropdownOpen && (
              <div id="lastfm-radio-dropdown" className="lastfm-radio-dropdown">
                {searching ? (
                  <div className="lastfm-radio-searching">
                    <div
                      className="server-search-spinner"
                      style={{ width: 14, height: 14, margin: '0 auto' }}
                    />
                  </div>
                ) : (
                  // index in the key: last.fm returns the same name+artist
                  // for different releases, and duplicate keys shuffle rows
                  results.map((track, index) => (
                    <LastfmResultRow
                      key={`${index}:${track.name ?? ''}:${track.artist ?? ''}`}
                      track={track}
                      onPick={onPick}
                    />
                  ))
                )}
              </div>
            )}
          </div>
        </div>
      </div>

      {generating ? (
        // the vanilla's spinner block (style.css has carried its classes all
        // along); without it a pick looked like nothing happening for up to
        // ten seconds of last.fm round trip
        <div className="lastfm-radio-generating">
          <div className="server-search-spinner" style={{ width: 16, height: 16 }} />
          <span>
            {t('discover.radioSections.buildingRadio', { defaultValue: 'Building your radio…' })}
          </span>
        </div>
      ) : null}
      <div id="lastfm-radio-playlists" className="discover-mixes-grid">
        {mixes.map((mix) => (
          <DiscoverMixCard
            key={mix.key}
            mix={mix}
            onOpen={onOpenMix}
            onPlay={onPlayMix}
            playing={playingKey === mix.key}
          />
        ))}
      </div>
    </DiscoverSection>
  );
}

/**
 * One search hit (3264-3279): artwork, then a meta column of track name and
 * "artist · N listeners". The vanilla computes a separate "Nk listeners" span
 * and never interpolates it — the module records it as dead, and it stays dead
 * here.
 */
function LastfmResultRow({
  track,
  onPick,
}: {
  track: LastfmTrackResult;
  onPick: (track: LastfmTrackResult) => void;
}) {
  const [broken, setBroken] = useState(false);
  return (
    <button type="button" className="lastfm-radio-result" onClick={() => onPick(track)}>
      <div className="lastfm-radio-result-art">
        {track.image_url && !broken ? (
          <img src={track.image_url} alt="" loading="lazy" onError={() => setBroken(true)} />
        ) : (
          <div className="lastfm-radio-art-empty" />
        )}
      </div>
      <div className="lastfm-radio-result-meta">
        <span className="lastfm-radio-result-track">{track.name}</span>
        <span className="lastfm-radio-result-artist">{resultSubtitle(track)}</span>
      </div>
    </button>
  );
}

// ── ListenBrainz ─────────────────────────────────────────────────────────────

export interface ListenBrainzSectionProps {
  username: string | null;
  showsConnect: boolean;
  activeTab: LbTabId;
  /** Which tabs returned playlists — a tab with none is NOT rendered (3462). */
  hasData: Record<string, boolean>;
  mixes: DiscoverMix[];
  loading?: boolean;
  /** The whole tab load failed, which is not the same as "connect". */
  error?: boolean;
  loaded: boolean;
  /** Sub-tab groups WITH their playlist counts — the label reads "Name (N)". */
  groups?: { name: string; count: number }[];
  activeGroup?: string | null;
  onSelectTab: (tab: LbTabId) => void;
  onSelectGroup: (group: string) => void;
  onRefresh: () => void;
  onRetry: () => void;
  refreshing?: boolean;
  refreshError?: string | null;
  /** The connect card's button opens the personal settings (3486). */
  onConnect: () => void;
  onOpenMix: (key: string) => void;
  onPlayMix?: (key: string) => void;
  /** which mix key is currently resolving against the library, if any. */
  playingKey?: string | null;
}

export function ListenBrainzSection({
  username,
  showsConnect,
  activeTab,
  hasData,
  mixes,
  loading,
  error,
  loaded,
  groups,
  activeGroup,
  onSelectTab,
  onSelectGroup,
  onRefresh,
  onRetry,
  refreshing,
  refreshError,
  onConnect,
  onOpenMix,
  onPlayMix,
  playingKey,
}: ListenBrainzSectionProps) {
  const { t } = useTranslation();
  const liveTabs = LB_TABS.filter((tab) => hasData[tab.id]);
  const anyData = liveTabs.length > 0;

  return (
    <DiscoverSection
      id="listenbrainz"
      title={t('discover.radioSections.lbTitle', { defaultValue: '🧠 ListenBrainz Playlists' })}
      subtitle={lbSubtitle(username)}
      count={1}
      loaded={loaded}
      actions={
        showsConnect || (!loaded && !anyData) ? undefined : (
          <button
            type="button"
            className="action-button primary"
            id="listenbrainz-refresh-btn"
            title={t('discover.radioSections.lbRefreshTitle', {
              defaultValue: 'Refresh playlists from ListenBrainz',
            })}
            onClick={onRefresh}
            disabled={refreshing || loading}
          >
            <span className="button-icon">🔄</span>
            <span className="button-text">
              {t('discover.radioSections.lbRefresh', { defaultValue: 'Refresh' })}
            </span>
          </button>
        )
      }
    >
      {error && !loading && (
        <div className="listenbrainz-recovery" role="status">
          <p>
            {anyData
              ? t('discover.radioSections.someFailed', {
                  defaultValue:
                    'Some playlists could not be loaded. Saved playlists remain available.',
                })
              : t('discover.radioSections.loadFailed', {
                  defaultValue: 'Failed to load playlists',
                })}
          </p>
          <button type="button" className="action-button" onClick={onRetry} disabled={loading}>
            {t('discover.radioSections.retryLoading', { defaultValue: 'Retry loading playlists' })}
          </button>
        </div>
      )}
      {refreshError && (
        <p className="listenbrainz-recovery" role="alert">
          {refreshError}
        </p>
      )}
      {loading && anyData && (
        <p className="listenbrainz-notice" role="status">
          {t('discover.radioSections.reloading', {
            defaultValue: 'Reloading playlists. Saved playlists remain available.',
          })}
        </p>
      )}
      <div className="listenbrainz-tabs" id="listenbrainz-tabs">
        {loading && !anyData ? (
          <div className="discover-loading">
            <div className="loading-spinner" />
            <p>
              {t('discover.radioSections.loadingPlaylists', {
                defaultValue: 'Loading playlists...',
              })}
            </p>
          </div>
        ) : !anyData && error ? null : !anyData && !showsConnect ? (
          <div className="discover-empty">
            <p>
              {username
                ? t('discover.radioSections.noPlaylistsFor', {
                    defaultValue:
                      'No ListenBrainz playlists yet. They show up here once ListenBrainz has made some for {{username}}.',
                    username,
                  })
                : t('discover.radioSections.noPlaylists', {
                    defaultValue:
                      'No ListenBrainz playlists yet. Refresh to check for new playlists.',
                  })}
            </p>
          </div>
        ) : !anyData ? (
          /*
            The connect card (3479-3489). Not a one-liner: it says WHY, links the
            settings, and points at where the token lives. "No playlists" and
            "not connected" are different problems with different fixes.
          */
          <div className="lb-empty-state">
            <div className="lb-empty-icon">🧠</div>
            <h3>
              {t('discover.radioSections.connectTitle', { defaultValue: 'Connect ListenBrainz' })}
            </h3>
            <p>
              {t('discover.radioSections.connectBody', {
                defaultValue:
                  'Link your ListenBrainz account to see personalized playlists, recommendations, and collaborative playlists.',
              })}
            </p>
            <button
              type="button"
              className="action-button primary lb-connect-btn"
              onClick={onConnect}
            >
              {t('discover.radioSections.connectTitle', { defaultValue: 'Connect ListenBrainz' })}
            </button>
            <p className="lb-empty-help">
              {t('discover.radioSections.tokenHelp', { defaultValue: 'Get your token from' })}{' '}
              <a href="https://listenbrainz.org/profile/" target="_blank" rel="noreferrer">
                listenbrainz.org/profile
              </a>
            </p>
          </div>
        ) : (
          /* The DECADE tab styling, reused on purpose (3461) — and only tabs
             WITH data exist. Hiding rather than disabling is the vanilla's
             behaviour; a dead tab is simply not offered. */
          <div className="decade-tabs-inner">
            {liveTabs.map((tab) => (
              <button
                type="button"
                key={tab.id}
                className={tab.id === activeTab ? 'decade-tab active' : 'decade-tab'}
                data-tab={tab.id}
                onClick={() => onSelectTab(tab.id)}
              >
                {tab.label}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="listenbrainz-tab-content" id="listenbrainz-tab-content">
        {anyData && (
          <>
            {groups && groups.length > 0 && (
              <div className="decade-tabs-inner" id="lb-subtabs-bar" style={{ marginBottom: 16 }}>
                {groups.map((group) => (
                  <button
                    type="button"
                    key={group.name}
                    className={
                      group.name === activeGroup
                        ? 'decade-tab lb-subtab active'
                        : 'decade-tab lb-subtab'
                    }
                    data-group={group.name}
                    onClick={() => onSelectGroup(group.name)}
                  >
                    {/* The count rides in the label (3710) — "Weekly Jams (4)". */}
                    {group.name} ({group.count})
                  </button>
                ))}
              </div>
            )}
            {/* A plain .discover-grid of mix cards (3634) — no bespoke grid. */}
            <div className="discover-grid">
              {mixes.map((mix) => (
                <DiscoverMixCard
                  key={mix.key}
                  mix={mix}
                  onOpen={onOpenMix}
                  onPlay={onPlayMix}
                  playing={playingKey === mix.key}
                />
              ))}
            </div>
          </>
        )}
      </div>
    </DiscoverSection>
  );
}
