import { useTranslation } from '@/i18n';
import { usePermNotOff } from '@/platform/shell/my-permissions';

import type {
  WebArtistCard,
  WebDiscoveryCard,
  WebGenreCard,
  WebPathRow,
} from '../-discover.artist-web.panel';

import { miniStat } from '../-discover.artist-map.panel';
import { webHexToRgba, WEB_DISCOVERY_COLOR } from '../-discover.artist-web';
import { artWebPathSummary } from '../-discover.artist-web';
import { WEB_SHORTCUTS } from '../-discover.artist-web.panel';

/**
 * The Artist Web's side panel and guide.
 *
 * Transcribed from discover.js 7770-7793 (path), 7848-7890 (guide),
 * 7893-7916 (the panel shell), 7974-8028 (artist), 8030-8053 (genre) and
 * 8059-8093 (discovery).
 *
 * The vanilla builds this panel by hand and appends it to the container the
 * first time something is selected; here it is a component that is simply not
 * rendered when nothing is. The consequence worth knowing is that closing it
 * must still stop a running preview — the vanilla routes every close through
 * one function for exactly that reason, and a React unmount has to do the same.
 */

const PANEL_STYLE: React.CSSProperties = {
  position: 'absolute',
  top: 66,
  right: 14,
  width: 300,
  maxHeight: 'calc(100% - 88px)',
  display: 'flex',
  flexDirection: 'column',
  overflow: 'hidden',
  zIndex: 20,
};

/**
 * The panel shell.
 *
 * Note what is NOT here: the vanilla is emphatic that the container must not be
 * given `position: relative`, because `.artist-map-container` is `position:
 * fixed; inset: 0` in CSS and an inline `relative` collapses the fullscreen
 * overlay and displaces the sigma canvas, which freezes clicks. Nothing in this
 * component touches the container's position.
 */
export function ArtWebPanel({ children }: { children: React.ReactNode }) {
  return (
    <div id="artweb-panel" className="artweb-panel" style={PANEL_STYLE}>
      <div id="artweb-panel-body" className="artweb-panel-body">
        {children}
      </div>
    </div>
  );
}

function CloseRow({ onClose, label }: { onClose: () => void; label?: string }) {
  const { t } = useTranslation();
  return (
    <button type="button" className="artweb-panel-close" onClick={onClose}>
      {label ?? t('discover.artistWeb.closeRow', { defaultValue: '✕ Close' })}
    </button>
  );
}

// ── The owned-artist card ────────────────────────────────────────────────────

export interface ArtWebArtistCardProps {
  card: WebArtistCard;
  /** The artist's own photo, once it has resolved. */
  imageUrl?: string | null;
  onClose: () => void;
  onPlayRadio: (key: string) => void;
  onExpand: (key: string) => void;
  onExploreInMap: (label: string) => void;
}

export function ArtWebArtistCard({
  card,
  imageUrl,
  onClose,
  onPlayRadio,
  onExpand,
  onExploreInMap,
}: ArtWebArtistCardProps) {
  const { t } = useTranslation();
  const pop = miniStat(
    t('discover.artistWeb.statPopularity', { defaultValue: 'Popularity' }),
    card.popularity,
    270,
  );
  const conn = miniStat(
    t('discover.artistWeb.statConnections', { defaultValue: 'Connections' }),
    card.connections,
  );
  return (
    <>
      <CloseRow onClose={onClose} />
      <div className="artweb-card-head">
        <div
          id="artweb-avatar"
          className="artweb-avatar"
          style={{
            borderColor: card.color,
            boxShadow: `0 8px 28px ${webHexToRgba(card.color, 0.45)}`,
          }}
        >
          {imageUrl ? (
            <img src={imageUrl} alt="" />
          ) : (
            <span className="artweb-avatar-glyph">♫</span>
          )}
        </div>
        <div className="artweb-card-name">{card.label}</div>
        {card.primaryGenre && (
          <div className="artweb-card-genre" style={{ color: card.color }}>
            {card.primaryGenre}
          </div>
        )}
      </div>

      <div className="artweb-card-stats">
        {[pop, conn].map((s) => (
          <div className="artweb-ministat" key={s.label}>
            <div className="artweb-ministat-value" style={{ color: s.color }}>
              {s.value}
            </div>
            <div className="artweb-ministat-label">{s.label}</div>
          </div>
        ))}
      </div>
      <div className="artweb-card-meter">
        <div style={{ width: `${card.popularity}%`, background: card.color }} />
      </div>

      <div className="artweb-card-actions">
        {card.canPlayRadio && (
          <button
            type="button"
            className="artweb-btn-primary"
            onClick={() => onPlayRadio(card.key)}
          >
            {t('discover.artistWeb.playRadio', { defaultValue: '▶ Play radio' })}
          </button>
        )}
        {card.canExpand && (
          <button
            type="button"
            id="artweb-expand-btn"
            className="artweb-btn-lens"
            style={{ background: card.color }}
            onClick={() => onExpand(card.key)}
          >
            {card.expanded
              ? t('discover.artistWeb.expandExpanded', { defaultValue: 'Expanded ✓' })
              : t('discover.artistWeb.expandConnections', {
                  defaultValue: 'Expand connections ✦',
                })}
          </button>
        )}
        <button
          type="button"
          className={card.canExpand ? 'artweb-btn-ghost' : 'artweb-btn-lens'}
          style={card.canExpand ? undefined : { background: card.color }}
          onClick={() => onExploreInMap(card.label)}
        >
          {t('discover.artistWeb.exploreInMap', { defaultValue: 'Explore in Artist Map →' })}
        </button>
        {card.detailPath && (
          <a className="artweb-btn-link" href={card.detailPath}>
            {t('discover.artistWeb.openArtistPage', {
              defaultValue: 'Open artist page (discography)',
            })}
          </a>
        )}
      </div>
    </>
  );
}

// ── The genre-hub card ───────────────────────────────────────────────────────

export interface ArtWebGenreCardProps {
  card: WebGenreCard;
  onClose: () => void;
  onGoToArtist: (key: string) => void;
}

export function ArtWebGenreCard({ card, onClose, onGoToArtist }: ArtWebGenreCardProps) {
  const { t } = useTranslation();
  return (
    <>
      <CloseRow onClose={onClose} />
      <div className="artweb-card-kicker">
        {t('discover.artistWeb.genreKicker', { defaultValue: 'Genre' })}
      </div>
      <div className="artweb-card-title" style={{ color: card.color }}>
        {card.genre}
      </div>
      {/* The TOTAL, not the thirty listed — a big genre has to read honestly. */}
      <div className="artweb-card-sub">
        {t('discover.artistWeb.genreCount', {
          count: card.total,
          defaultValue: '{{count}} artists in your library',
          defaultValue_one: '{{count}} artist in your library',
        })}
      </div>
      <div className="artweb-card-kicker artweb-card-kicker-spaced">
        {t('discover.artistWeb.genreTopArtists', { defaultValue: 'Top artists' })}
      </div>
      {card.members.length === 0 ? (
        <div className="artweb-card-empty">
          {t('discover.artistWeb.noArtists', { defaultValue: 'No artists' })}
        </div>
      ) : (
        card.members.map((m, i) => (
          <button
            type="button"
            key={m.key}
            className="artweb-member-row"
            onClick={() => onGoToArtist(m.key)}
          >
            <span className="artweb-member-rank">{i + 1}</span>
            <span className="artweb-member-name">{m.label}</span>
          </button>
        ))
      )}
    </>
  );
}

// ── The discovery-candidate card ─────────────────────────────────────────────

export interface ArtWebDiscoveryCardProps {
  card: WebDiscoveryCard;
  /** The preview button's current label — idle, loading, playing or unavailable. */
  previewLabel: string;
  previewBusy?: boolean;
  onClose: () => void;
  onTogglePreview: (key: string) => void;
  onAddToWatchlist: (key: string) => void;
}

export function ArtWebDiscoveryCard({
  card,
  previewLabel,
  previewBusy,
  onClose,
  onTogglePreview,
  onAddToWatchlist,
}: ArtWebDiscoveryCardProps) {
  const { t } = useTranslation();
  // no watchlist part, no add button (#2209)
  const mayWatch = usePermNotOff('music.watchlist');
  const color = WEB_DISCOVERY_COLOR;
  return (
    <>
      <CloseRow onClose={onClose} />
      <div className="artweb-card-head">
        <div
          className="artweb-avatar"
          style={{ borderColor: color, boxShadow: `0 8px 28px ${webHexToRgba(color, 0.45)}` }}
        >
          {card.imageUrl ? (
            <img src={card.imageUrl} alt="" />
          ) : (
            <span className="artweb-avatar-glyph">♫</span>
          )}
        </div>
        <div className="artweb-card-name">{card.label}</div>
        <div className="artweb-card-badge" style={{ color, borderColor: webHexToRgba(color, 0.5) }}>
          {t('discover.artistWeb.notInLibrary', { defaultValue: 'Not in your library' })}
        </div>
      </div>

      {card.genres.length > 0 && (
        <div className="artweb-card-pills">
          {card.genres.map((g) => (
            <span
              key={g}
              className="artweb-card-pill"
              style={{
                background: webHexToRgba(color, 0.16),
                borderColor: webHexToRgba(color, 0.3),
              }}
            >
              {g}
            </span>
          ))}
        </div>
      )}

      <div className="artweb-card-actions">
        {card.canPreview && (
          <button
            type="button"
            id="artweb-preview-btn"
            className="artweb-btn-ghost"
            disabled={previewBusy}
            onClick={() => onTogglePreview(card.key)}
          >
            {previewLabel}
          </button>
        )}
        {/*
          Deliberately NO expand button. similar_artists only has rows for
          artists whose similars SoulSync fetched, so expanding an unowned
          candidate always comes back empty — 0 of 176 on real data.
        */}
        {mayWatch ? (
          <button
            type="button"
            id="artweb-add-btn"
            className="artweb-btn-lens"
            style={{ background: color }}
            onClick={() => onAddToWatchlist(card.key)}
          >
            {t('discover.artistWeb.addToWatchlist', { defaultValue: '+ Add to watchlist' })}
          </button>
        ) : null}
        {card.detailPath && (
          <a className="artweb-btn-link" href={card.detailPath}>
            {t('discover.artistWeb.openArtistPage', {
              defaultValue: 'Open artist page (discography)',
            })}
          </a>
        )}
      </div>
    </>
  );
}

// ── The path card ────────────────────────────────────────────────────────────

export interface ArtWebPathCardProps {
  rows: WebPathRow[];
  onDone: () => void;
  onCameraTo: (key: string) => void;
}

export function ArtWebPathCard({ rows, onDone, onCameraTo }: ArtWebPathCardProps) {
  const { t } = useTranslation();
  const { hops, via } = artWebPathSummary(rows.map((r) => r.key));
  return (
    <>
      <CloseRow
        onClose={onDone}
        label={t('discover.artistWeb.pathDone', { defaultValue: '✕ Done' })}
      />
      <div className="artweb-card-kicker">
        {t('discover.artistWeb.connectionPath', { defaultValue: 'Connection path' })}
      </div>
      <div className="artweb-card-title">
        {t('discover.artistWeb.hopsApart', {
          count: hops,
          defaultValue: '{{count}} hops apart',
          defaultValue_one: '{{count}} hop apart',
        })}
      </div>
      {/* The sentence comes from the summary, not a second copy of the rule. */}
      <div className="artweb-card-sub">{via}</div>
      {rows.map((row, i) => (
        <div key={row.key}>
          <button type="button" className="artweb-path-row" onClick={() => onCameraTo(row.key)}>
            <span
              className="artweb-path-dot"
              style={{
                background: row.color,
                boxShadow: `0 0 0 ${row.tag ? '2px var(--white-a50)' : '0'}`,
              }}
            />
            <span className="artweb-path-name" style={{ fontWeight: row.tag ? 800 : 600 }}>
              {row.label}
            </span>
            {row.tag && <span className="artweb-path-tag">{row.tag}</span>}
          </button>
          {i < rows.length - 1 && <div className="artweb-path-link" />}
        </div>
      ))}
    </>
  );
}

// ── The guide ────────────────────────────────────────────────────────────────

/**
 * The guide modal (7848-7890).
 *
 * The vanilla's button TOGGLES — clicking it while the guide is open removes it
 * — so the page holds the open flag and this is only rendered when it is set.
 */
export function ArtWebHelpModal({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  return (
    <div
      id="artweb-help-overlay"
      className="modal-overlay"
      style={{ zIndex: 10002 }}
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div className="artmap-shortcuts-modal artweb-help-modal">
        <div className="artmap-shortcuts-header">
          <h3>{t('discover.artistWeb.helpTitle', { defaultValue: 'Artist Web — Guide' })}</h3>
          <button
            type="button"
            className="watch-all-close"
            aria-label={t('discover.artistWeb.helpCloseAria', { defaultValue: 'Close' })}
            onClick={onClose}
          >
            ×
          </button>
        </div>
        <div className="artweb-help-body">
          <div className="artweb-help-section">
            <h4>{t('discover.artistWeb.helpThreeLenses', { defaultValue: 'Three lenses' })}</h4>
            <p>
              <b>{t('discover.artistWeb.helpGenreWord', { defaultValue: 'Genre' })}</b>
              {t('discover.artistWeb.helpGenreDesc', {
                defaultValue: ' — your artists grouped by genre. ',
              })}
              <b>{t('discover.artistWeb.helpCommunitiesWord', { defaultValue: 'Communities' })}</b>
              {t('discover.artistWeb.helpCommunitiesDesc', {
                defaultValue:
                  " — clusters found from who's actually similar to whom, named by each cluster's hub artist. ",
              })}
              <b>{t('discover.artistWeb.helpDiscoveryWord', { defaultValue: 'Discovery' })}</b>
              {t('discover.artistWeb.helpDiscoveryDesc', {
                defaultValue:
                  ' — your library (blue) wired to unowned similar artists (amber) you could add.',
              })}
            </p>
          </div>
          <div className="artweb-help-section">
            <h4>{t('discover.artistWeb.helpExplore', { defaultValue: 'Explore' })}</h4>
            <p>
              <b>{t('discover.artistWeb.helpHoverWord', { defaultValue: 'Hover' })}</b>
              {t('discover.artistWeb.helpHoverDesc', { defaultValue: ' to identify a node · ' })}
              <b>{t('discover.artistWeb.helpClickWord', { defaultValue: 'click' })}</b>
              {t('discover.artistWeb.helpClickDesc', {
                defaultValue:
                  ' an artist for details + play. On Discovery, click a candidate to add it to your watchlist, or an owned node to grow its frontier.',
              })}
            </p>
          </div>
          <div className="artweb-help-section">
            <h4>{t('discover.artistWeb.helpTools', { defaultValue: 'Tools' })}</h4>
            <p>
              <b>{t('discover.artistWeb.helpPathWord', { defaultValue: 'Path' })}</b>
              {t('discover.artistWeb.helpPathDesc', {
                defaultValue: ' — click two artists to trace how they connect · ',
              })}
              <b>{t('discover.artistWeb.helpSizeByWord', { defaultValue: 'Size by' })}</b>
              {t('discover.artistWeb.helpSizeByDesc', {
                defaultValue: ' Popular / Links / Influence · ',
              })}
              <b>{t('discover.artistWeb.helpEdgesWord', { defaultValue: 'Edges' })}</b>
              {t('discover.artistWeb.helpEdgesDesc', {
                defaultValue: ' — strong connections only · ',
              })}
              <b>{t('discover.artistWeb.helpFilterWord', { defaultValue: 'Filter' })}</b>
              {t('discover.artistWeb.helpFilterDesc', { defaultValue: ' — by genre. The ' })}
              <b>{t('discover.artistWeb.helpLegendWord', { defaultValue: 'legend' })}</b>
              {t('discover.artistWeb.helpLegendDesc', {
                defaultValue: ' (bottom-left) decodes the colors.',
              })}
            </p>
          </div>
          <div className="artmap-shortcuts-grid">
            {WEB_SHORTCUTS.map((s) => (
              <div className="artmap-shortcut" key={s.action}>
                {s.keys.map((k, i) => (
                  <span key={k}>
                    {i > 0 && ' / '}
                    <kbd>{k}</kbd>
                  </span>
                ))}
                <span>{s.action}</span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

// ── The floating hints ───────────────────────────────────────────────────────

/** The path-mode instruction pill (7803-7817). Its text is already sanitised. */
export function ArtWebPathHint({ html }: { html: string }) {
  return (
    <div
      id="artweb-path-hint"
      className="artweb-hint artweb-path-hint"
      // The hint is composed from constants plus an escaped artist label; the
      // bold markers are the whole point of it, so it is set as HTML.
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}

/** The one-time first-run pill (7825-7845). */
export function ArtWebFirstRunHint({ fading }: { fading: boolean }) {
  const { t } = useTranslation();
  return (
    <div
      id="artweb-firstrun-hint"
      className="artweb-hint artweb-firstrun-hint"
      style={{ opacity: fading ? 0 : 1 }}
    >
      {t('discover.artistWeb.firstRunPrefix', {
        defaultValue: 'Hover to identify · click an artist to explore · ',
      })}
      <b>?</b>
      {t('discover.artistWeb.firstRunSuffix', { defaultValue: ' for the guide' })}
    </div>
  );
}
