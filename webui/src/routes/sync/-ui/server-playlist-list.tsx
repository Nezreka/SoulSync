/**
 * The Server Manager tab's playlist list (loadServerPlaylists, pages-extra.js
 * 12-156) and its disambiguation modal (_showServerDisambig, 185-245).
 *
 * Slice A of the server tab. The compare EDITOR is slice B and does not exist
 * yet, so opening a card raises the choice it resolves and hands the caller the
 * ids — the tab's own state machine, not a mount-site prop, will own the swap.
 *
 * Every class here is transcribed from the vanilla and already exists in
 * style.css; the skeleton, the two section headers and the card body are
 * structural, so they are asserted as literals in the test.
 */

import type { CSSProperties, ReactElement } from 'react';

import { useCallback, useLayoutEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { useMyPermissions } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';

import type {
  MirroredMatch,
  ServerPlaylist,
  ServerPlaylistGroup,
  ServerPlaylistScope,
} from '../-sync.server';

import { recordServerLink } from '../-sync.api';
import { timeAgo } from '../-sync.mirrored';
import {
  fetchMirroredMatches,
  fetchMirroredPlaylistById,
  fetchServerPlaylistData,
  serverCardHue,
  serverTabTitle,
  splitServerPlaylists,
} from '../-sync.server';
import { PlaylistSearch, noMatchText, playlistNameMatches } from './playlist-search';

const SERVER_SETTINGS = '/settings?tab=connections&view=services';

/** The three server icons, verbatim from 86-90. */
const SERVER_ICONS: Readonly<Record<string, ReactElement>> = {
  plex: (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor">
      <path d="M11.643 0H4.68l7.679 12L4.68 24h6.963L19.32 12z" />
    </svg>
  ),
  jellyfin: (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor">
      <path d="M12 2C8.5 2 6 5.1 6 9c0 2.4 1.2 5.5 3.3 8.7.7 1 1.5 2 2.2 2.9.2.3.4.3.5.4.1 0 .3-.1.5-.4.7-.9 1.5-1.9 2.2-2.9C16.8 14.5 18 11.4 18 9c0-3.9-2.5-7-6-7z" />
    </svg>
  ),
  navidrome: (
    <svg viewBox="0 0 24 24" width="18" height="18" fill="currentColor">
      <path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5" />
    </svg>
  ),
};

/** 91: an unrecognised server type falls back to the Plex mark. */
function serverIcon(serverType: string | undefined): ReactElement {
  return SERVER_ICONS[serverType ?? ''] ?? SERVER_ICONS.plex;
}

function SkeletonGrid() {
  return (
    <div className="server-pl-grid">
      {Array.from({ length: 6 }, (_, i) => (
        <div
          key={i}
          className="server-pl-card server-pl-skeleton"
          style={{ animationDelay: `${i * 0.06}s` }}
        >
          <div className="server-pl-card-top">
            <div className="skeleton-box" style={{ width: 44, height: 44, borderRadius: 12 }} />
            <div className="skeleton-box" style={{ width: 28, height: 28, borderRadius: 8 }} />
          </div>
          <div className="server-pl-card-body">
            {/* The vanilla randomises this width per card (30); a fixed width
                keeps the render deterministic and the shimmer identical. */}
            <div
              className="skeleton-box"
              style={{ width: '75%', height: 14, borderRadius: 4, marginBottom: 8 }}
            />
            <div className="skeleton-box" style={{ width: '40%', height: 11, borderRadius: 4 }} />
          </div>
          <div
            className="server-pl-card-footer"
            style={{ borderTop: '1px solid var(--white-a05)', paddingTop: 12 }}
          >
            <div className="skeleton-box" style={{ width: 60, height: 10, borderRadius: 3 }} />
          </div>
        </div>
      ))}
    </div>
  );
}

function PlaylistCard({
  playlist,
  index,
  isSynced,
  icon,
  onOpen,
}: {
  playlist: ServerPlaylist;
  index: number;
  isSynced: boolean;
  icon: ReactElement;
  onOpen: () => void;
}) {
  const { t } = useTranslation();
  return (
    <div
      className={isSynced ? 'server-pl-card' : 'server-pl-card server-pl-unsynced'}
      style={
        {
          animationDelay: `${index * 0.04}s`,
          '--card-hue': serverCardHue(index),
        } as CSSProperties
      }
      onClick={onOpen}
    >
      <div className="server-pl-card-glow" />
      <div className="server-pl-card-top">
        <div className="server-pl-card-icon-wrap">
          <div className="server-pl-card-bars">
            <span />
            <span />
            <span />
            <span />
          </div>
        </div>
        <div className="server-pl-card-badge">{icon}</div>
      </div>
      <div className="server-pl-card-body">
        <div className="server-pl-card-name">{playlist.name}</div>
        <div className="server-pl-card-meta">
          <span className="server-pl-track-count">{playlist.track_count}</span>{' '}
          {t('sync.server.tracksWord', {
            count: playlist.track_count,
            defaultValue_one: 'track',
            defaultValue_other: 'tracks',
          })}
          {isSynced ? (
            <span className="server-pl-synced-badge">
              {t('sync.server.syncedBadge', { defaultValue: 'Synced' })}
            </span>
          ) : null}
        </div>
      </div>
      <div className="server-pl-card-footer">
        <span className="server-pl-card-action">
          {isSynced
            ? t('sync.server.openEditor', { defaultValue: 'Open Editor' })
            : t('sync.server.viewTracks', { defaultValue: 'View Tracks' })}
        </span>
        <span className="server-pl-card-arrow">
          <svg
            width="14"
            height="14"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="2.5"
            strokeLinecap="round"
            strokeLinejoin="round"
          >
            <path d="M5 12h14M12 5l7 7-7 7" />
          </svg>
        </span>
      </div>
    </div>
  );
}

function Section({
  className,
  icon,
  title,
  playlists,
  startIndex,
  isSynced,
  serverType,
  onOpen,
}: {
  className: string;
  icon: string;
  title: string;
  playlists: ServerPlaylist[];
  startIndex: number;
  isSynced: boolean;
  serverType: string | undefined;
  onOpen: (playlist: ServerPlaylist) => void;
}) {
  return (
    <div className={className}>
      <div className="server-pl-section-header">
        <span className="server-pl-section-icon">{icon}</span>
        <span className="server-pl-section-title">{title}</span>
        <span className="server-pl-section-count">{playlists.length}</span>
      </div>
      <div className="server-pl-grid">
        {playlists.map((pl, i) => (
          <PlaylistCard
            key={pl.id}
            playlist={pl}
            // 145: the Other grid continues the synced grid's numbering, so the
            // hue and the stagger never restart.
            index={startIndex + i}
            isSynced={isSynced}
            icon={serverIcon(serverType)}
            onOpen={() => onOpen(pl)}
          />
        ))}
      </div>
    </div>
  );
}

const SERVER_NAMES: Readonly<Record<string, string>> = {
  plex: 'Plex',
  jellyfin: 'Jellyfin',
  navidrome: 'Navidrome',
};

/** what a profile links to be itself on each server (#1265) */
const SERVER_IDENTITY: Readonly<Record<string, string>> = {
  get plex() {
    return i18nT('sync.server.identityPlex', { defaultValue: 'Plex Home user' });
  },
  get jellyfin() {
    return i18nT('sync.server.identityJellyfin', { defaultValue: 'Jellyfin user' });
  },
  get navidrome() {
    return i18nT('sync.server.identityNavidrome', { defaultValue: 'Navidrome login' });
  },
};

/**
 * #1414: a profile on the shared app account. the server can't tell its
 * playlists from anyone else's, so it sees only the ones its own mirrors made,
 * and the one thing worth doing is linking its own server user.
 */
export function LinkServerUserPrompt({ serverType }: { serverType: string | undefined }) {
  const { t } = useTranslation();
  const server =
    SERVER_NAMES[serverType ?? ''] ??
    t('sync.server.mediaServerFallback', { defaultValue: 'media server' });
  const identity =
    SERVER_IDENTITY[serverType ?? ''] ??
    t('sync.server.serverLoginFallback', { defaultValue: 'server login' });
  return (
    <div className="server-pl-link-prompt">
      <div className="server-pl-link-prompt-text">
        <div className="server-pl-link-prompt-title">
          {t('sync.server.linkPromptTitle', {
            defaultValue: 'Link your {{identity}} to see your playlists',
            identity,
          })}
        </div>
        <div className="server-pl-link-prompt-body">
          {t('sync.server.linkPromptBody', {
            defaultValue:
              "Until then your synced playlists are made on the shared account, so {{server}} can't tell they're yours. Link it once in Personal Settings and they're yours on {{server}}.",
            server,
          })}
        </div>
      </div>
      <button
        type="button"
        className="server-pl-link-prompt-btn"
        onClick={() => void window.openPersonalSettings?.()}
      >
        {t('sync.server.linkPromptButton', {
          defaultValue: 'Link {{identity}}',
          identity,
        })}
      </button>
    </div>
  );
}

/** the admin's view of everyone else's playlists, one group per owner (#1414) */
export function OtherOwnersBlock({
  groups,
  startIndex,
  serverType,
  onOpen,
  title,
  note,
}: {
  groups: ServerPlaylistGroup[];
  startIndex: number;
  serverType: string | undefined;
  onOpen: (playlist: ServerPlaylist) => void;
  title?: string;
  note?: string;
}) {
  const { t } = useTranslation();
  const resolvedTitle = title ?? t('sync.server.everyoneElse', { defaultValue: 'Everyone else' });
  const resolvedNote =
    note ??
    t('sync.server.othersNote', {
      defaultValue:
        "Other people's playlists on this server. Editing or deleting one changes it for them.",
    });
  const total = groups.reduce((n, g) => n + g.playlists.length, 0);
  let index = startIndex;
  return (
    <div className="server-pl-section server-pl-others">
      <div className="server-pl-section-header">
        <span className="server-pl-section-title">{resolvedTitle}</span>
        <span className="server-pl-section-count">{total}</span>
        <span className="server-pl-admin-only">
          {t('sync.server.adminOnly', { defaultValue: 'Admin only' })}
        </span>
      </div>
      <p className="server-pl-others-note">{resolvedNote}</p>
      {groups.map((group) => {
        const first = index;
        index += group.playlists.length;
        return (
          <div className="server-pl-owner-group" key={group.owner}>
            <div className="server-pl-owner-chip">
              {t('sync.server.ownerChip', {
                defaultValue: '{{profile}} · {{owner}}',
                profile:
                  group.profile ??
                  t('sync.server.noSoulsyncProfile', { defaultValue: 'No SoulSync profile' }),
                owner: group.owner,
              })}
            </div>
            <div className="server-pl-grid">
              {group.playlists.map((pl, i) => (
                <PlaylistCard
                  key={pl.id}
                  playlist={pl}
                  index={first + i}
                  isSynced={false}
                  icon={serverIcon(serverType)}
                  onOpen={() => onOpen(pl)}
                />
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
}

type ServerListView = {
  synced: ServerPlaylist[];
  unsynced: ServerPlaylist[];
  serverAdmin: ServerPlaylistGroup[];
  others: ServerPlaylistGroup[];
};

/** narrow every section by name; owner groups the search empties drop out. */
export function filterServerList<T extends ServerListView>(view: T, query: string): T {
  if (!query.trim()) return view;
  const keep = (pls: ServerPlaylist[]) => pls.filter((pl) => playlistNameMatches([pl.name], query));
  const keepGroups = (groups: ServerPlaylistGroup[]) =>
    groups
      .map((g) => ({ ...g, playlists: keep(g.playlists) }))
      .filter((g) => g.playlists.length > 0);
  return {
    ...view,
    synced: keep(view.synced),
    unsynced: keep(view.unsynced),
    serverAdmin: keepGroups(view.serverAdmin),
    others: keepGroups(view.others),
  };
}

function serverListEmpty(view: ServerListView): boolean {
  return (
    view.synced.length + view.unsynced.length + view.serverAdmin.length + view.others.length === 0
  );
}

export interface ServerPlaylistListProps {
  /**
   * Resolved by the name lookup: exactly one mirrored match, none (server-only)
   * or several (after the user has picked one). Slice B renders the compare
   * view from this.
   */
  onOpenCompare: (playlist: ServerPlaylist, mirrored: MirroredMatch | null) => void;
}

export function ServerPlaylistList({ onOpenCompare }: ServerPlaylistListProps) {
  const { t } = useTranslation();
  const [state, setState] = useState<{
    synced: ServerPlaylist[];
    unsynced: ServerPlaylist[];
    serverAdmin: ServerPlaylistGroup[];
    others: ServerPlaylistGroup[];
    scope?: ServerPlaylistScope;
    serverType?: string;
  } | null>(null);
  const [placeholder, setPlaceholder] = useState<string | null>(null);
  const [notConnected, setNotConnected] = useState(false);
  const { isAdmin } = useMyPermissions();
  /** Held in a ref so `openCompare` stays stable across loads. */
  const serverTypeRef = useRef<string | undefined>(undefined);
  const [refreshing, setRefreshing] = useState(false);
  const [query, setQuery] = useState('');
  /** The several-matches case (183): pick one before the compare view opens. */
  /**
   * Every path that resolves "this server playlist IS that mirror" ends at
   * onOpenCompare, so recording the link here covers the single-match case,
   * the no-match case and the disambiguation the user just answered — without
   * going anywhere near the sync path.
   *
   * Write only: nothing reads it yet.
   */
  const openCompare = useCallback(
    (playlist: ServerPlaylist, mirrored: MirroredMatch | null): void => {
      if (mirrored && serverTypeRef.current) {
        recordServerLink(mirrored.id, playlist.id, serverTypeRef.current);
      }
      onOpenCompare(playlist, mirrored);
    },
    [onOpenCompare],
  );

  const [disambig, setDisambig] = useState<{
    playlist: ServerPlaylist;
    candidates: MirroredMatch[];
  } | null>(null);

  const load = useCallback(async () => {
    setState(null);
    setPlaceholder(null);
    setNotConnected(false);
    setRefreshing(true);
    try {
      const { data, mirroredNames, historyNames } = await fetchServerPlaylistData();
      if (!data.success || !data.playlists) {
        setPlaceholder(
          data.error ||
            t('sync.server.couldNotLoadServerPlaylists', {
              defaultValue: 'Could not load server playlists',
            }),
        );
        setNotConnected(Boolean(data.not_connected));
        return;
      }
      const { synced, unsynced } = splitServerPlaylists(
        data.playlists,
        mirroredNames,
        historyNames,
      );
      const others = data.others ?? [];
      const serverAdmin = data.server_admin ?? [];
      // a shared-account profile with nothing synced yet still gets the link prompt
      if (
        synced.length === 0 &&
        unsynced.length === 0 &&
        serverAdmin.length === 0 &&
        others.length === 0 &&
        data.scope !== 'shared'
      ) {
        setPlaceholder(
          t('sync.server.noPlaylistsFound', {
            defaultValue: 'No playlists found on your media server.',
          }),
        );
        return;
      }
      serverTypeRef.current = data.server_type;
      setState({
        synced,
        unsynced,
        serverAdmin,
        others,
        scope: data.scope,
        serverType: data.server_type,
      });
    } catch (error) {
      setPlaceholder(
        t('sync.server.errorLine', {
          defaultValue: 'Error: {{message}}',
          message:
            error instanceof Error
              ? error.message
              : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
        }),
      );
    } finally {
      setRefreshing(false);
    }
  }, [t]);

  useLayoutEffect(() => {
    void load();
  }, [load]);

  /** selectDisambigPlaylist (234-243) — re-fetch, then open. */
  const pickMirrored = useCallback(
    async (playlist: ServerPlaylist, mirroredId: number) => {
      try {
        openCompare(playlist, await fetchMirroredPlaylistById(mirroredId));
      } catch (error) {
        window.showToast?.(
          t('sync.server.failedToLoadMirrored', {
            defaultValue: 'Failed to load mirrored playlist: {{message}}',
            message:
              error instanceof Error
                ? error.message
                : t('sync.server.unknownError', { defaultValue: 'unknown error' }),
          }),
          'error',
        );
      }
    },
    [openCompare, t],
  );

  /** openServerPlaylistEditor's three-way branch (172-183). */
  const openPlaylist = useCallback(
    async (playlist: ServerPlaylist) => {
      const matches = await fetchMirroredMatches(playlist.name, playlist.id);
      if (matches.length === 1) openCompare(playlist, matches[0]);
      else if (matches.length === 0) openCompare(playlist, null);
      else setDisambig({ playlist, candidates: matches });
    },
    [openCompare],
  );

  const shown = state && filterServerList(state, query);

  return (
    <div>
      <div className="playlist-header">
        <h3 id="server-tab-title">{serverTabTitle(state?.serverType)}</h3>
        {state && !serverListEmpty(state) && <PlaylistSearch value={query} onChange={setQuery} />}
        <button
          type="button"
          className="refresh-button"
          id="server-refresh-btn"
          disabled={refreshing}
          onClick={() => void load()}
        >
          {refreshing
            ? t('sync.server.refreshLoading', { defaultValue: '🔄 Loading...' })
            : t('sync.server.refreshButton', { defaultValue: '🔄 Refresh' })}
        </button>
      </div>
      <div id="server-playlist-container">
        {refreshing && !state ? (
          <SkeletonGrid />
        ) : placeholder ? (
          <div className="playlist-placeholder">
            {placeholder}
            {notConnected && isAdmin ? (
              <>
                {' '}
                <a href={appURL(SERVER_SETTINGS)}>
                  {t('sync.server.openServerSettings', { defaultValue: 'Media server settings' })}
                </a>
              </>
            ) : null}
          </div>
        ) : shown ? (
          <>
            {query.trim() && serverListEmpty(shown) && (
              <div className="playlist-placeholder">{noMatchText(query)}</div>
            )}
            {shown.scope === 'shared' && <LinkServerUserPrompt serverType={shown.serverType} />}
            {shown.synced.length > 0 && (
              <Section
                className="server-pl-section"
                icon="🔗"
                title={
                  shown.scope === 'shared'
                    ? t('sync.server.syncedForYou', { defaultValue: 'Synced for You' })
                    : t('sync.server.syncedPlaylists', { defaultValue: 'Synced Playlists' })
                }
                playlists={shown.synced}
                startIndex={0}
                isSynced
                serverType={shown.serverType}
                onOpen={(pl) => void openPlaylist(pl)}
              />
            )}
            {shown.unsynced.length > 0 && (
              <Section
                className="server-pl-section server-pl-section-unsynced"
                icon="🎵"
                title={t('sync.server.otherServerPlaylists', {
                  defaultValue: 'Other Server Playlists',
                })}
                playlists={shown.unsynced}
                startIndex={shown.synced.length}
                isSynced={false}
                serverType={shown.serverType}
                onOpen={(pl) => void openPlaylist(pl)}
              />
            )}
            {shown.serverAdmin.length > 0 && (
              <OtherOwnersBlock
                groups={shown.serverAdmin}
                startIndex={shown.synced.length + shown.unsynced.length}
                serverType={shown.serverType}
                title={t('sync.server.serverAdmin', { defaultValue: 'Server admin' })}
                note={t('sync.server.serverAdminNote', {
                  defaultValue:
                    'Playlists owned by other server admins. Editing or deleting one changes it for them.',
                })}
                // never matched to a mirror by name: the admin's own mirror of
                // the same name is not this person's playlist
                onOpen={(pl) => openCompare(pl, null)}
              />
            )}
            {shown.others.length > 0 && (
              <OtherOwnersBlock
                groups={shown.others}
                startIndex={
                  shown.synced.length +
                  shown.unsynced.length +
                  shown.serverAdmin.reduce((n, g) => n + g.playlists.length, 0)
                }
                serverType={shown.serverType}
                title={t('sync.server.everyoneElse', { defaultValue: 'Everyone else' })}
                note={t('sync.server.othersNote', {
                  defaultValue:
                    "Other people's playlists on this server. Editing or deleting one changes it for them.",
                })}
                // never matched to a mirror by name: the admin's own mirror of
                // the same name is not this person's playlist
                onOpen={(pl) => openCompare(pl, null)}
              />
            )}
          </>
        ) : null}
      </div>
      {disambig && (
        <ServerDisambigModal
          playlistName={disambig.playlist.name}
          candidates={disambig.candidates}
          now={Date.now()}
          onClose={() => setDisambig(null)}
          onPick={(candidate) => {
            const playlist = disambig.playlist;
            setDisambig(null);
            // 234-243: the picked row is only a LIST entry — the compare view
            // gets the full mirrored playlist, re-fetched by id.
            void pickMirrored(playlist, candidate.id);
          }}
        />
      )}
    </div>
  );
}

/* ── Disambiguation (_showServerDisambig 185-223) ─────────────────────────── */

/**
 * 193 — this tab's OWN icon table, and it is not the mirrored tab's. Spotify is
 * a green circle here and a musical note there; deezer is purple here; `file`
 * exists here and qobuz does not. Do not share a table between them.
 */
const DISAMBIG_SOURCE_ICONS: Readonly<Record<string, string>> = {
  spotify: '🟢',
  tidal: '🌊',
  youtube: '▶️',
  beatport: '🎛️',
  deezer: '🟣',
  file: '📄',
};

/** How many DISTINCT sources the candidates span (#1219). */
export function distinctSources(candidates: { source?: string }[]): number {
  return new Set((candidates ?? []).map((c) => (c.source ?? '').toLowerCase())).size;
}

/** Whether any two candidates show the same name AND source — i.e. the list
    gives the user nothing to choose on. */
export function hasIndistinguishable(
  candidates: { name?: string; display_name?: string; source?: string }[],
): boolean {
  const seen = new Set<string>();
  for (const c of candidates ?? []) {
    const key = `${((c.display_name || c.name) ?? '').trim().toLowerCase()}::${(c.source ?? '').toLowerCase()}`;
    if (seen.has(key)) return true;
    seen.add(key);
  }
  return false;
}

/** The tail of a source reference — enough to tell two mirrors apart without
    printing a full URL into a card. */
export function shortRef(candidate: { source_ref?: string; id?: number }): string {
  const ref = String(candidate.source_ref ?? '').trim();
  if (!ref) return `#${candidate.id ?? '?'}`;
  const tail = ref.split(/[/:]/).filter(Boolean).pop() ?? ref;
  return tail.length > 14 ? `…${tail.slice(-12)}` : tail;
}

export function ServerDisambigModal({
  playlistName,
  candidates,
  now,
  onClose,
  onPick,
}: {
  playlistName: string;
  candidates: MirroredMatch[];
  /** One clock read, as the vanilla calls timeAgo once per card build. */
  now: number;
  onClose: () => void;
  onPick: (candidate: MirroredMatch) => void;
}) {
  const { t } = useTranslation();
  // 221-222 parks the handler on window._disambigEsc and removes it in
  // closeServerDisambig. Register before paint so an immediately pressed
  // Escape isn't lost while the visible overlay waits for passive effects.
  useLayoutEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  // Two candidates the user cannot tell apart: same shown name, same source.
  const ambiguous = hasIndistinguishable(candidates);
  const sourceCount = distinctSources(candidates);

  return (
    <div
      id="server-disambig-overlay"
      className="server-disambig-overlay visible"
      // 220 — backdrop only.
      onClick={(event) => {
        if (event.target === event.currentTarget) onClose();
      }}
    >
      <div className="server-disambig-modal" id="server-disambig-modal">
        {/* index.html 3243-3249. The port opened straight onto the subtitle, so
            this modal had NO TITLE and NO CLOSE BUTTON, and the subtitle
            carried its id but not its class — meaning default size and colour
            instead of the 12px muted line. Only the backdrop and Esc dismissed
            it. The header is `display: flex; justify-content: space-between`
            (61012), which is what puts the × opposite the title. */}
        <div className="server-disambig-header">
          <div>
            <h3 className="server-disambig-title">
              {t('sync.server.multipleSourcesTitle', { defaultValue: 'Multiple Sources Found' })}
            </h3>
            {/* #1219: this said "found on N sources" no matter what, so four
                mirrors of four same-named TIDAL playlists read as "4 sources"
                — and the reporter quite reasonably said "they are all the same
                source". Count the sources actually present. */}
            <p className="server-disambig-subtitle" id="server-disambig-subtitle">
              {sourceCount > 1
                ? t('sync.server.subtitleSources', {
                    defaultValue:
                      '“{{name}}” was found on {{count}} sources. Which one do you want to compare against?',
                    name: playlistName,
                    count: sourceCount,
                  })
                : t('sync.server.subtitleMirrors', {
                    defaultValue:
                      '“{{name}}” matches {{count}} mirrored playlists. Which one do you want to compare against?',
                    name: playlistName,
                    count: candidates.length,
                  })}
            </p>
          </div>
          {/* 3248 — `onclick="closeServerDisambig()"`, the same close the
              backdrop and Esc already call here. */}
          <button type="button" className="server-disambig-close" onClick={onClose}>
            ×
          </button>
        </div>
        {ambiguous ? (
          <p className="server-disambig-hint">
            {t('sync.server.disambigHint', {
              defaultValue:
                'These share a name. You can rename a mirror from the Mirrored tab (card menu → Rename) to tell them apart here.',
            })}
          </p>
        ) : null}
        <div className="server-disambig-list" id="server-disambig-list">
          {candidates.map((candidate, i) => (
            <div
              key={candidate.id}
              className="server-disambig-card"
              style={{ animationDelay: `${i * 0.06}s` }}
              onClick={() => onPick(candidate)}
            >
              <div className="server-disambig-icon">
                {DISAMBIG_SOURCE_ICONS[candidate.source ?? ''] ?? '📋'}
              </div>
              <div className="server-disambig-info">
                {/* display_name is the user's alias when they have renamed
                    this mirror. Rename exists (Mirrored tab → card menu) but
                    this modal showed the raw upstream name, so renaming to tell
                    two same-named playlists apart changed nothing HERE — the
                    one screen where you need them told apart. */}
                <div className="server-disambig-name">
                  {candidate.display_name || candidate.name}
                </div>
                <div className="server-disambig-details">
                  <span className="source-badge">{candidate.source}</span>
                  <span>
                    {t('sync.server.tracksCount', {
                      count: candidate.track_count || 0,
                      defaultValue: '{{count}} tracks',
                    })}
                  </span>
                  {candidate.owner ? (
                    <span>
                      {t('sync.server.byOwner', {
                        defaultValue: 'by {{owner}}',
                        owner: candidate.owner,
                      })}
                    </span>
                  ) : null}
                  {/* When two candidates share a name AND a source, everything
                      above is identical and there is nothing to choose on. The
                      source reference is the one thing that differs. */}
                  {ambiguous ? (
                    <span className="server-disambig-ref" title={candidate.source_ref}>
                      {shortRef(candidate)}
                    </span>
                  ) : null}
                  {/* 197: mirrored_at FIRST here. The mirrored tab's card reads
                      the same two fields in the OPPOSITE order (527). */}
                  <span>
                    {t('sync.server.mirroredWhen', {
                      defaultValue: 'Mirrored {{when}}',
                      when: timeAgo(candidate.mirrored_at || candidate.updated_at, now),
                    })}
                  </span>
                </div>
              </div>
              <div className="server-disambig-arrow">
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M5 12h14M12 5l7 7-7 7" />
                </svg>
              </div>
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
