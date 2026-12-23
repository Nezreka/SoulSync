/**
 * The dashboard hero (Sept 2026 redesign): the greeting, the library's size
 * and controls on the left, and the 17 worker orbs + Manage Workers on their
 * own stage on the right. Watchlist/wishlist moved to the rail as tiles
 * (QuickNavTiles). The orb strip is transcribed 1:1 from the old index.html
 * and still pinned by the artefact differential against it.
 *
 * Chrome vs behaviour: the ORB MARKUP is genuinely regular (same shape, per-orb
 * ids/classes/copy), so it is table-driven below — every difference is an
 * explicit field, not a convention. The BEHAVIOUR (state machines, gates,
 * toggle quirks) is one-function-per-provider in -dash.core.ts / -dash.header.ts,
 * per the P0's no-flattening rule.
 *
 * worker-orbs.js contract (it reads this DOM every frame while on the
 * dashboard): `.orb-stage` is its anchor (canvas, nucleus, hover), the
 * container classes below are its WORKER_DEFS anchors, the
 * button's `active` class is its live-state read, and the nodes must STAY
 * MOUNTED — JioSaavn/Hydrabase hide via inline display, never conditional
 * render, so the orb layer's captured element references never go stale.
 */

import type { CSSProperties, ReactNode } from 'react';

import { useEffect, useRef, useState, useSyncExternalStore } from 'react';

import { useTranslation } from '@/i18n';

import type { HeaderPill, HeaderPillId } from '../-dash.header';

import { orbSheetAction, useDashboardHeader } from '../-dash.header';
import { countBusyWorkers, greetingForHour, heroNumbers } from '../-dash.hello';
import { lastDbStats, subscribeDbStats } from '../-dash.library';
import { dateLocale } from '../-dash.locale';
import {
  loadTilePictures,
  type TilePicture,
  useHeroArt,
  useTileFacts,
  useTilePictures,
} from '../-dash.room';
import { useWorkerSheet, WorkerSheet } from './worker-sheet';

interface OrbChrome {
  id: HeaderPillId;
  /** The preceding HTML comment in the vanilla markup — kept as documentation. */
  note: string;
  containerClass: string;
  containerId?: string;
  buttonClass: string;
  buttonId: string;
  buttonTitle: string;
  /** img logo, or the JioSaavn emoji span. `ownLook`: the logo keeps its own
   *  rules (monochrome, emoji, rounded square) instead of the shared
   *  enrich-worker-logo look, so it doesn't get that class. */
  logo: ({ src: string; alt: string } | { emoji: string }) & {
    className: string;
    ownLook?: true;
  };
  spinnerClass: string;
  tooltipClass: string;
  tooltipId: string;
  contentClass: string;
  headerClass: string;
  headerText: string;
  bodyClass: string;
  bodyId: string;
  statusId: string;
  /** Hydrabase has no current/progress rows. */
  currentId?: string;
  progressId?: string;
}

const ORBS: OrbChrome[] = [
  {
    id: 'musicbrainz',
    note: 'MusicBrainz Enrichment Status Icon',
    containerClass: 'mb-button-container',
    buttonClass: 'musicbrainz-button',
    buttonId: 'musicbrainz-button',
    buttonTitle: 'MusicBrainz Library Enrichment',
    logo: { src: '/static/img/brands/musicbrainz.png', alt: 'MusicBrainz', className: 'mb-logo' },
    spinnerClass: 'mb-spinner',
    tooltipClass: 'musicbrainz-tooltip',
    tooltipId: 'musicbrainz-tooltip',
    // MusicBrainz alone uses the GENERIC tooltip classes and the mb- body id.
    contentClass: 'tooltip-content',
    headerClass: 'tooltip-header',
    headerText: '🎵 MusicBrainz Enrichment',
    bodyClass: 'tooltip-body',
    bodyId: 'mb-tooltip-body',
    statusId: 'mb-tooltip-status',
    currentId: 'mb-tooltip-current',
    progressId: 'mb-tooltip-progress',
  },
  {
    id: 'audiodb',
    note: 'AudioDB Enrichment Status Icon',
    containerClass: 'audiodb-button-container',
    buttonClass: 'audiodb-button',
    buttonId: 'audiodb-button',
    buttonTitle: 'AudioDB Artist Enrichment',
    logo: { src: '/static/img/brands/audiodb.png', alt: 'AudioDB', className: 'audiodb-logo' },
    spinnerClass: 'audiodb-spinner',
    tooltipClass: 'audiodb-tooltip',
    tooltipId: 'audiodb-tooltip',
    contentClass: 'audiodb-tooltip-content',
    headerClass: 'audiodb-tooltip-header',
    headerText: '🎶 AudioDB Enrichment',
    bodyClass: 'audiodb-tooltip-body',
    bodyId: 'audiodb-tooltip-body',
    statusId: 'audiodb-tooltip-status',
    currentId: 'audiodb-tooltip-current',
    progressId: 'audiodb-tooltip-progress',
  },
  {
    id: 'deezer',
    note: 'Deezer Enrichment Status Icon',
    containerClass: 'deezer-button-container',
    buttonClass: 'deezer-button',
    buttonId: 'deezer-button',
    buttonTitle: 'Deezer Library Enrichment',
    logo: { src: '/static/img/brands/deezer.png', alt: 'Deezer', className: 'deezer-logo' },
    spinnerClass: 'deezer-spinner',
    tooltipClass: 'deezer-tooltip',
    tooltipId: 'deezer-tooltip',
    contentClass: 'deezer-tooltip-content',
    headerClass: 'deezer-tooltip-header',
    headerText: '🎧 Deezer Enrichment',
    bodyClass: 'deezer-tooltip-body',
    bodyId: 'deezer-tooltip-body',
    statusId: 'deezer-tooltip-status',
    currentId: 'deezer-tooltip-current',
    progressId: 'deezer-tooltip-progress',
  },
  {
    id: 'jiosaavn',
    note: 'JioSaavn Enrichment Status Icon (hidden until experimental flag on)',
    containerClass: 'jiosaavn-button-container',
    buttonClass: 'jiosaavn-button',
    buttonId: 'jiosaavn-button',
    buttonTitle: 'JioSaavn Library Enrichment',
    logo: { emoji: '🎵', className: 'jiosaavn-logo', ownLook: true },
    spinnerClass: 'jiosaavn-spinner',
    tooltipClass: 'jiosaavn-tooltip',
    tooltipId: 'jiosaavn-tooltip',
    contentClass: 'jiosaavn-tooltip-content',
    headerClass: 'jiosaavn-tooltip-header',
    headerText: 'JioSaavn Enrichment',
    bodyClass: 'jiosaavn-tooltip-body',
    bodyId: 'jiosaavn-tooltip-body',
    statusId: 'jiosaavn-tooltip-status',
    currentId: 'jiosaavn-tooltip-current',
    progressId: 'jiosaavn-tooltip-progress',
  },
  {
    id: 'spotify',
    note: 'Spotify Enrichment Status Icon',
    containerClass: 'spotify-enrich-button-container',
    buttonClass: 'spotify-enrich-button',
    buttonId: 'spotify-enrich-button',
    buttonTitle: 'Spotify Library Enrichment',
    logo: {
      src: '/static/img/brands/spotify.png',
      alt: 'Spotify',
      className: 'spotify-enrich-logo',
    },
    spinnerClass: 'spotify-enrich-spinner',
    tooltipClass: 'spotify-enrich-tooltip',
    tooltipId: 'spotify-enrich-tooltip',
    contentClass: 'spotify-enrich-tooltip-content',
    headerClass: 'spotify-enrich-tooltip-header',
    headerText: 'Spotify Enrichment',
    bodyClass: 'spotify-enrich-tooltip-body',
    bodyId: 'spotify-enrich-tooltip-body',
    statusId: 'spotify-enrich-tooltip-status',
    currentId: 'spotify-enrich-tooltip-current',
    progressId: 'spotify-enrich-tooltip-progress',
  },
  {
    id: 'itunes',
    note: 'iTunes Enrichment Status Icon',
    containerClass: 'itunes-enrich-button-container',
    buttonClass: 'itunes-enrich-button',
    buttonId: 'itunes-enrich-button',
    buttonTitle: 'iTunes Library Enrichment',
    logo: { src: '/static/img/brands/itunes.png', alt: 'iTunes', className: 'itunes-enrich-logo' },
    spinnerClass: 'itunes-enrich-spinner',
    tooltipClass: 'itunes-enrich-tooltip',
    tooltipId: 'itunes-enrich-tooltip',
    contentClass: 'itunes-enrich-tooltip-content',
    headerClass: 'itunes-enrich-tooltip-header',
    headerText: 'iTunes Enrichment',
    bodyClass: 'itunes-enrich-tooltip-body',
    bodyId: 'itunes-enrich-tooltip-body',
    statusId: 'itunes-enrich-tooltip-status',
    currentId: 'itunes-enrich-tooltip-current',
    progressId: 'itunes-enrich-tooltip-progress',
  },
  {
    id: 'lastfm',
    note: 'Last.fm Enrichment Status Icon',
    containerClass: 'lastfm-enrich-button-container',
    buttonClass: 'lastfm-enrich-button',
    buttonId: 'lastfm-enrich-button',
    buttonTitle: 'Last.fm Library Enrichment',
    logo: { src: '/static/img/brands/lastfm.png', alt: 'Last.fm', className: 'lastfm-enrich-logo' },
    spinnerClass: 'lastfm-enrich-spinner',
    tooltipClass: 'lastfm-enrich-tooltip',
    tooltipId: 'lastfm-enrich-tooltip',
    contentClass: 'lastfm-enrich-tooltip-content',
    headerClass: 'lastfm-enrich-tooltip-header',
    headerText: 'Last.fm Enrichment',
    bodyClass: 'lastfm-enrich-tooltip-body',
    bodyId: 'lastfm-enrich-tooltip-body',
    statusId: 'lastfm-enrich-tooltip-status',
    currentId: 'lastfm-enrich-tooltip-current',
    progressId: 'lastfm-enrich-tooltip-progress',
  },
  {
    id: 'genius',
    note: 'Genius Enrichment Status Icon',
    containerClass: 'genius-enrich-button-container',
    buttonClass: 'genius-enrich-button',
    buttonId: 'genius-enrich-button',
    buttonTitle: 'Genius Library Enrichment',
    logo: { src: '/static/img/brands/genius.png', alt: 'Genius', className: 'genius-enrich-logo' },
    spinnerClass: 'genius-enrich-spinner',
    tooltipClass: 'genius-enrich-tooltip',
    tooltipId: 'genius-enrich-tooltip',
    contentClass: 'genius-enrich-tooltip-content',
    headerClass: 'genius-enrich-tooltip-header',
    headerText: 'Genius Enrichment',
    bodyClass: 'genius-enrich-tooltip-body',
    bodyId: 'genius-enrich-tooltip-body',
    statusId: 'genius-enrich-tooltip-status',
    currentId: 'genius-enrich-tooltip-current',
    progressId: 'genius-enrich-tooltip-progress',
  },
  {
    id: 'bandcamp',
    note: 'Bandcamp Enrichment Status Icon (experimental — off by default)',
    containerClass: 'bandcamp-enrich-button-container',
    buttonClass: 'bandcamp-enrich-button',
    buttonId: 'bandcamp-enrich-button',
    buttonTitle: 'Bandcamp Library Enrichment',
    logo: {
      src: '/static/img/brands/bandcamp.svg',
      alt: 'Bandcamp',
      className: 'bandcamp-enrich-logo',
    },
    spinnerClass: 'bandcamp-enrich-spinner',
    tooltipClass: 'bandcamp-enrich-tooltip',
    tooltipId: 'bandcamp-enrich-tooltip',
    contentClass: 'bandcamp-enrich-tooltip-content',
    headerClass: 'bandcamp-enrich-tooltip-header',
    headerText: 'Bandcamp Enrichment',
    bodyClass: 'bandcamp-enrich-tooltip-body',
    bodyId: 'bandcamp-enrich-tooltip-body',
    statusId: 'bandcamp-enrich-tooltip-status',
    currentId: 'bandcamp-enrich-tooltip-current',
    progressId: 'bandcamp-enrich-tooltip-progress',
  },
  {
    id: 'tidal',
    note: 'Tidal Enrichment Status Icon',
    containerClass: 'tidal-enrich-button-container',
    buttonClass: 'tidal-enrich-button',
    buttonId: 'tidal-enrich-button',
    buttonTitle: 'Tidal Library Enrichment',
    logo: { src: '/static/img/brands/tidal.svg', alt: 'Tidal', className: 'tidal-enrich-logo' },
    spinnerClass: 'tidal-enrich-spinner',
    tooltipClass: 'tidal-enrich-tooltip',
    tooltipId: 'tidal-enrich-tooltip',
    contentClass: 'tidal-enrich-tooltip-content',
    headerClass: 'tidal-enrich-tooltip-header',
    headerText: 'Tidal Enrichment',
    bodyClass: 'tidal-enrich-tooltip-body',
    bodyId: 'tidal-enrich-tooltip-body',
    statusId: 'tidal-enrich-tooltip-status',
    currentId: 'tidal-enrich-tooltip-current',
    progressId: 'tidal-enrich-tooltip-progress',
  },
  {
    id: 'qobuz',
    note: 'Qobuz Enrichment Status Icon',
    containerClass: 'qobuz-enrich-button-container',
    buttonClass: 'qobuz-enrich-button',
    buttonId: 'qobuz-enrich-button',
    buttonTitle: 'Qobuz Library Enrichment',
    logo: { src: '/static/img/brands/qobuz.svg', alt: 'Qobuz', className: 'qobuz-enrich-logo' },
    spinnerClass: 'qobuz-enrich-spinner',
    tooltipClass: 'qobuz-enrich-tooltip',
    tooltipId: 'qobuz-enrich-tooltip',
    contentClass: 'qobuz-enrich-tooltip-content',
    headerClass: 'qobuz-enrich-tooltip-header',
    headerText: 'Qobuz Enrichment',
    bodyClass: 'qobuz-enrich-tooltip-body',
    bodyId: 'qobuz-enrich-tooltip-body',
    statusId: 'qobuz-enrich-tooltip-status',
    currentId: 'qobuz-enrich-tooltip-current',
    progressId: 'qobuz-enrich-tooltip-progress',
  },
  {
    id: 'discogs',
    note: 'Discogs Enrichment Status Icon',
    containerClass: 'discogs-button-container',
    buttonClass: 'discogs-button',
    buttonId: 'discogs-button',
    buttonTitle: 'Discogs Library Enrichment',
    logo: {
      src: '/static/img/brands/discogs.svg',
      alt: 'Discogs',
      className: 'discogs-logo',
      ownLook: true,
    },
    spinnerClass: 'discogs-spinner',
    tooltipClass: 'discogs-tooltip',
    tooltipId: 'discogs-tooltip',
    contentClass: 'discogs-tooltip-content',
    headerClass: 'discogs-tooltip-header',
    headerText: 'Discogs Enrichment',
    bodyClass: 'discogs-tooltip-body',
    bodyId: 'discogs-tooltip-body',
    statusId: 'discogs-tooltip-status',
    currentId: 'discogs-tooltip-current',
    progressId: 'discogs-tooltip-progress',
  },
  {
    id: 'amazon',
    note: 'Amazon Music Enrichment Status Icon',
    containerClass: 'amazon-enrich-button-container',
    buttonClass: 'amazon-enrich-button',
    buttonId: 'amazon-enrich-button',
    buttonTitle: 'Amazon Music Library Enrichment',
    // Amazon's logo is NOT under img/brands — /static/amazon.svg, verbatim.
    logo: {
      src: '/static/amazon.svg',
      alt: 'Amazon Music',
      className: 'amazon-enrich-logo',
      ownLook: true,
    },
    spinnerClass: 'amazon-enrich-spinner',
    tooltipClass: 'amazon-enrich-tooltip',
    tooltipId: 'amazon-enrich-tooltip',
    contentClass: 'amazon-enrich-tooltip-content',
    headerClass: 'amazon-enrich-tooltip-header',
    headerText: 'Amazon Music Enrichment',
    bodyClass: 'amazon-enrich-tooltip-body',
    bodyId: 'amazon-enrich-tooltip-body',
    statusId: 'amazon-enrich-tooltip-status',
    currentId: 'amazon-enrich-tooltip-current',
    progressId: 'amazon-enrich-tooltip-progress',
  },
  {
    id: 'similar_artists',
    note: 'Similar Artists (MusicMap) Enrichment Status Icon',
    containerClass: 'similar-artists-enrich-button-container',
    buttonClass: 'similar-artists-enrich-button',
    buttonId: 'similar-artists-enrich-button',
    buttonTitle: 'Similar Artists (MusicMap) Enrichment',
    logo: {
      src: '/static/img/brands/musicmap.png',
      alt: 'Similar Artists',
      className: 'similar-artists-enrich-logo',
      ownLook: true,
    },
    spinnerClass: 'similar-artists-enrich-spinner',
    tooltipClass: 'similar-artists-enrich-tooltip',
    tooltipId: 'similar-artists-enrich-tooltip',
    contentClass: 'similar-artists-enrich-tooltip-content',
    headerClass: 'similar-artists-enrich-tooltip-header',
    headerText: 'Similar Artists Enrichment',
    bodyClass: 'similar-artists-enrich-tooltip-body',
    bodyId: 'similar-artists-enrich-tooltip-body',
    statusId: 'similar-artists-enrich-tooltip-status',
    currentId: 'similar-artists-enrich-tooltip-current',
    progressId: 'similar-artists-enrich-tooltip-progress',
  },
  {
    id: 'hydrabase',
    note: 'Hydrabase P2P Mirror Status Icon',
    containerClass: 'hydrabase-button-container',
    containerId: 'hydrabase-button-container',
    buttonClass: 'hydrabase-button',
    buttonId: 'hydrabase-button',
    buttonTitle: 'Hydrabase P2P Mirror',
    // Class hydrabase-worker-logo, and NOT under img/brands — verbatim.
    logo: {
      src: '/static/hydrabase.png',
      alt: 'Hydrabase',
      className: 'hydrabase-worker-logo',
      ownLook: true,
    },
    spinnerClass: 'hydrabase-spinner',
    tooltipClass: 'hydrabase-tooltip',
    tooltipId: 'hydrabase-tooltip',
    contentClass: 'hydrabase-tooltip-content',
    headerClass: 'hydrabase-tooltip-header',
    headerText: 'Hydrabase P2P Mirror',
    bodyClass: 'hydrabase-tooltip-body',
    bodyId: 'hydrabase-tooltip-body',
    statusId: 'hydrabase-tooltip-status',
    // No current/progress rows — the tooltip is status-only.
  },
  {
    id: 'repair',
    note: 'Library Repair Worker Status Icon',
    containerClass: 'repair-button-container',
    buttonClass: 'repair-button',
    buttonId: 'repair-button',
    buttonTitle: 'Library Maintenance',
    logo: { src: '/static/whisoul.png', alt: 'Repair', className: 'repair-logo' },
    spinnerClass: 'repair-spinner',
    tooltipClass: 'repair-tooltip',
    tooltipId: 'repair-tooltip',
    contentClass: 'repair-tooltip-content',
    headerClass: 'repair-tooltip-header',
    headerText: '🔧 Library Repair',
    bodyClass: 'repair-tooltip-body',
    bodyId: 'repair-tooltip-body',
    statusId: 'repair-tooltip-status',
    currentId: 'repair-tooltip-current',
    progressId: 'repair-tooltip-progress',
  },
  {
    id: 'soulid',
    note: 'SoulID Worker Status Icon',
    containerClass: 'soulid-button-container',
    buttonClass: 'soulid-button',
    buttonId: 'soulid-button',
    buttonTitle: 'SoulID Generator',
    logo: { src: '/static/trans2.png', alt: 'SoulID', className: 'soulid-logo' },
    spinnerClass: 'soulid-spinner',
    tooltipClass: 'soulid-tooltip',
    tooltipId: 'soulid-tooltip',
    contentClass: 'soulid-tooltip-content',
    headerClass: 'soulid-tooltip-header',
    headerText: 'SoulID Generator',
    bodyClass: 'soulid-tooltip-body',
    bodyId: 'soulid-tooltip-body',
    statusId: 'soulid-tooltip-status',
    currentId: 'soulid-tooltip-current',
    progressId: 'soulid-tooltip-progress',
  },
];

const HIDDEN: CSSProperties = { display: 'none' };

/** Translation keys for each orb's button title and tooltip header; the
 *  English defaults stay in ORBS. */
const ORB_TEXT_KEYS: Record<HeaderPillId, { buttonTitle: string; headerText: string }> = {
  musicbrainz: {
    buttonTitle: 'dashboard.header.orb.musicbrainz.buttonTitle',
    headerText: 'dashboard.header.orb.musicbrainz.headerText',
  },
  audiodb: {
    buttonTitle: 'dashboard.header.orb.audiodb.buttonTitle',
    headerText: 'dashboard.header.orb.audiodb.headerText',
  },
  deezer: {
    buttonTitle: 'dashboard.header.orb.deezer.buttonTitle',
    headerText: 'dashboard.header.orb.deezer.headerText',
  },
  jiosaavn: {
    buttonTitle: 'dashboard.header.orb.jiosaavn.buttonTitle',
    headerText: 'dashboard.header.orb.jiosaavn.headerText',
  },
  spotify: {
    buttonTitle: 'dashboard.header.orb.spotify.buttonTitle',
    headerText: 'dashboard.header.orb.spotify.headerText',
  },
  itunes: {
    buttonTitle: 'dashboard.header.orb.itunes.buttonTitle',
    headerText: 'dashboard.header.orb.itunes.headerText',
  },
  lastfm: {
    buttonTitle: 'dashboard.header.orb.lastfm.buttonTitle',
    headerText: 'dashboard.header.orb.lastfm.headerText',
  },
  genius: {
    buttonTitle: 'dashboard.header.orb.genius.buttonTitle',
    headerText: 'dashboard.header.orb.genius.headerText',
  },
  bandcamp: {
    buttonTitle: 'dashboard.header.orb.bandcamp.buttonTitle',
    headerText: 'dashboard.header.orb.bandcamp.headerText',
  },
  tidal: {
    buttonTitle: 'dashboard.header.orb.tidal.buttonTitle',
    headerText: 'dashboard.header.orb.tidal.headerText',
  },
  qobuz: {
    buttonTitle: 'dashboard.header.orb.qobuz.buttonTitle',
    headerText: 'dashboard.header.orb.qobuz.headerText',
  },
  discogs: {
    buttonTitle: 'dashboard.header.orb.discogs.buttonTitle',
    headerText: 'dashboard.header.orb.discogs.headerText',
  },
  amazon: {
    buttonTitle: 'dashboard.header.orb.amazon.buttonTitle',
    headerText: 'dashboard.header.orb.amazon.headerText',
  },
  similar_artists: {
    buttonTitle: 'dashboard.header.orb.similarArtists.buttonTitle',
    headerText: 'dashboard.header.orb.similarArtists.headerText',
  },
  hydrabase: {
    buttonTitle: 'dashboard.header.orb.hydrabase.buttonTitle',
    headerText: 'dashboard.header.orb.hydrabase.headerText',
  },
  repair: {
    buttonTitle: 'dashboard.header.orb.repair.buttonTitle',
    headerText: 'dashboard.header.orb.repair.headerText',
  },
  soulid: {
    buttonTitle: 'dashboard.header.orb.soulid.buttonTitle',
    headerText: 'dashboard.header.orb.soulid.headerText',
  },
};

function Orb({
  chrome,
  pill,
  badge,
  hidden,
  onClick,
}: {
  chrome: OrbChrome;
  pill: HeaderPill;
  badge?: { count: number; visible: boolean };
  hidden?: boolean;
  onClick?: () => void;
}) {
  // The shared enrich-worker* classes carry the look every orb has in common
  // (style.css); the per-worker classes next to them carry each worker's
  // colours and are the worker-orbs.js / test hooks.
  const { t } = useTranslation();
  const orbKeys = ORB_TEXT_KEYS[chrome.id];
  const buttonClass = pill.stateClass
    ? `enrich-worker-btn ${chrome.buttonClass} ${pill.stateClass}`
    : `enrich-worker-btn ${chrome.buttonClass}`;
  const logoClass = chrome.logo.ownLook
    ? chrome.logo.className
    : `enrich-worker-logo ${chrome.logo.className}`;
  return (
    <div
      className={`enrich-worker ${chrome.containerClass}`}
      id={chrome.containerId}
      style={hidden ? HIDDEN : undefined}
    >
      <button
        className={buttonClass}
        id={chrome.buttonId}
        title={t(orbKeys.buttonTitle, { defaultValue: chrome.buttonTitle })}
        onClick={onClick}
      >
        {'src' in chrome.logo ? (
          <img src={chrome.logo.src} alt={chrome.logo.alt} className={logoClass} />
        ) : (
          <span className={logoClass} aria-hidden="true">
            {chrome.logo.emoji}
          </span>
        )}
        <div className={`enrich-worker-spinner ${chrome.spinnerClass}`}></div>
        {badge ? (
          <span
            className="repair-badge"
            id="repair-findings-badge"
            style={badge.visible ? undefined : HIDDEN}
          >
            {badge.count}
          </span>
        ) : null}
      </button>
      <div className={`enrich-worker-tooltip ${chrome.tooltipClass}`} id={chrome.tooltipId}>
        <div className={`enrich-worker-tooltip-content ${chrome.contentClass}`}>
          <div className={`enrich-worker-tooltip-header ${chrome.headerClass}`}>
            {t(orbKeys.headerText, { defaultValue: chrome.headerText })}
          </div>
          <div className={`enrich-worker-tooltip-body ${chrome.bodyClass}`} id={chrome.bodyId}>
            <div className="tooltip-status">
              {t('dashboard.header.statusLabel', { defaultValue: 'Status:' })}{' '}
              <span
                id={chrome.statusId}
                style={pill.statusColor ? { color: pill.statusColor } : undefined}
              >
                {pill.status}
              </span>
            </div>
            {chrome.currentId ? (
              <div className="tooltip-current" id={chrome.currentId}>
                {pill.current}
              </div>
            ) : null}
            {chrome.progressId ? (
              <div className="tooltip-progress" id={chrome.progressId}>
                {pill.progress}
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}

/**
 * The hero's left side: who's here, how big the library is, and the library
 * controls. The numbers are the db stats the library card publishes (zero
 * fetches of their own), each a shortcut to the library.
 */
function HeroIntro({ library }: { library?: ReactNode }) {
  // subscribing here re-renders the greeting and the date on a language switch
  const { i18n } = useTranslation();
  const stats = useSyncExternalStore(subscribeDbStats, lastDbStats);

  // The active profile's name, mirrored by init.js (set before the app
  // mounts, so the plain read is fresh); the event re-reads it on an
  // in-session profile switch.
  const [profileName, setProfileName] = useState((window._currentProfileName ?? '').trim());
  useEffect(() => {
    const onProfileChange = () => setProfileName((window._currentProfileName ?? '').trim());
    window.addEventListener('ss:webui-profile-context-changed', onProfileChange);
    return () => window.removeEventListener('ss:webui-profile-context-changed', onProfileChange);
  }, []);

  const greeting = greetingForHour(new Date().getHours());
  const numbers = heroNumbers(stats);
  // The date eyebrow above the greeting — the quiet editorial kicker. Reads the
  // language off the subscribed i18n instance so a switch repaints it.
  const today = new Date().toLocaleDateString(dateLocale(i18n.language), {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
  });
  // Two-tone greeting: the moment in muted lead, the name in full white.
  // A question keeps its mark at the end: "up late, Boulder?" — the same
  // strings greetingLine produced, split for styling, not reworded.
  const question = greeting.endsWith('?');
  const lead = question ? greeting.slice(0, -1) : greeting;
  return (
    <div className="header-text header-hello dash-hero-main">
      <p className="dash-hero-eyebrow">{today}</p>
      <h2 className="hello-greeting">
        <span>
          {profileName ? (
            <>
              <span className="hello-greet-lead">{lead}, </span>
              {/* --name-len sizes the name to fit a phone on one line */}
              <span
                className="hello-greet-name"
                style={{ '--name-len': profileName.length + (question ? 1 : 0) } as CSSProperties}
              >
                {profileName}
                {question ? '?' : null}
              </span>
            </>
          ) : (
            greeting
          )}
        </span>
      </h2>
      {numbers.length ? (
        <div className="hello-stats dash-hero-numbers">
          {numbers.map((n) => (
            <button
              key={n.id}
              type="button"
              className="hello-stat dash-hero-number"
              onClick={() => void window.navigateToPage?.('library')}
            >
              <span className="dash-hero-number-value">{n.value}</span>
              <span className="dash-hero-number-label">{n.label}</span>
            </button>
          ))}
        </div>
      ) : null}
      {library}
    </div>
  );
}

/** The orbs' own stage. worker-orbs.js anchors its canvas here, orbits the
 * nucleus at the stage centre, and opens the worker grid on hover of the
 * stage only, so reading the greeting or pressing Scan never pops it. On a
 * phone, where there is no hover, a tap opens the worker's sheet (#2180). */
function OrbStage({ header }: { header: DashboardHeaderState }) {
  const { pills, repairBadge, onOrbClick, jiosaavnVisible, hydrabaseVisible } = header;
  const { t } = useTranslation();
  const busy = countBusyWorkers(pills);
  const stage = useRef<HTMLDivElement | null>(null);
  const sheet = useWorkerSheet(stage);
  return (
    <div className="orb-stage" ref={stage}>
      <div className="header-actions">
        {ORBS.map((chrome) => (
          <Orb
            key={chrome.id}
            chrome={chrome}
            pill={pills[chrome.id]}
            badge={chrome.id === 'repair' ? repairBadge : undefined}
            hidden={
              chrome.id === 'jiosaavn'
                ? !jiosaavnVisible
                : chrome.id === 'hydrabase'
                  ? !hydrabaseVisible
                  : undefined
            }
            // SoulID is display-only; the vanilla binds no click handler to it.
            onClick={chrome.id === 'soulid' ? undefined : () => onOrbClick(chrome.id)}
          />
        ))}
        {/* Manage Enrichment Workers — opens the full management modal */}
        <button
          className="em-manage-btn"
          id="manage-enrichment-btn"
          title={t('dashboard.header.manageWorkersTitle', {
            defaultValue: 'Manage enrichment workers — stats, unmatched items, manual matching',
          })}
          onClick={() => window.openEnrichmentManager?.()}
        >
          <span className="em-manage-btn-icon">
            <img src="/static/trans2.png" alt="SoulSync" className="em-manage-btn-logo" />
          </span>
          <span className="em-manage-btn-label">
            {t('dashboard.header.manageWorkers', { defaultValue: 'Manage Workers' })}
          </span>
        </button>
      </div>
      <div className="orb-stage-caption" aria-live="polite">
        <span className={busy > 0 ? 'orb-stage-dot orb-stage-dot--busy' : 'orb-stage-dot'}></span>
        {busy === 0
          ? t('dashboard.header.workersResting', { defaultValue: 'Workers resting' })
          : t('dashboard.header.workersBusy', {
              count: busy,
              defaultValue_one: '{{count}} worker busy',
              defaultValue_other: '{{count}} workers busy',
            })}
      </div>
      <WorkerSheet
        button={sheet.button}
        describe={(button) => {
          const chrome = ORBS.find((orb) => orb.buttonId === button.id);
          return chrome ? orbSheetAction(chrome.id, pills[chrome.id]?.stateClass ?? null) : null;
        }}
        onClose={sheet.close}
        onManage={() => window.openEnrichmentManager?.()}
      />
    </div>
  );
}

type DashboardHeaderState = ReturnType<typeof useDashboardHeader>;

/** The hero is lit by the last song played: its cover, blurred, behind the
 *  greeting. Nothing until there is one, and the stylesheet drops it under
 *  Reduce effects and Max performance. Decorative, so hidden from readers. */
function HeroBackdrop() {
  const art = useHeroArt();
  if (!art) return null;
  return <img className="room-backdrop" src={art} alt="" aria-hidden="true" />;
}

/** The hero. The page owns the header hook (its counts also feed the rail's
 * watchlist/wishlist tiles), so this is a view over that state. The orb
 * stage, its sheet and Manage Workers are the admins' (#2196): a member's
 * hero is the greeting and the library on their own. */
export function DashboardHeaderView({
  header,
  library,
  workers,
}: {
  header: DashboardHeaderState;
  library?: ReactNode;
  workers: boolean;
}) {
  return (
    <div
      className={
        workers ? 'dashboard-header dash-hero' : 'dashboard-header dash-hero dash-hero--solo'
      }
    >
      <HeroBackdrop />
      <div className="dashboard-header-sweep" aria-hidden="true">
        <span></span>
      </div>
      <HeroIntro library={library} />
      {workers ? <OrbStage header={header} /> : null}
    </div>
  );
}

/** The hero on its own, owning the hook. */
export function DashboardHeader({ library, workers }: { library?: ReactNode; workers: boolean }) {
  const header = useDashboardHeader({ workers });
  return <DashboardHeaderView header={header} library={library} workers={workers} />;
}

/** A few of what a count tile counts: round faces for watched artists,
 *  square sleeves for wished songs. Decorative: the count beside it is the
 *  information. The slot stays when there are none, so the two tiles keep
 *  the same height. */
function TilePictures({ kind, pictures }: { kind: 'faces' | 'sleeves'; pictures: TilePicture[] }) {
  return (
    <span className={`room-tile-art room-tile-art--${kind}`} aria-hidden="true">
      {pictures.map((picture, n) => (
        <img
          key={picture.image_url}
          src={picture.image_url}
          alt=""
          loading="lazy"
          style={{ '--n': n } as CSSProperties}
          onError={(event) => {
            event.currentTarget.hidden = true;
          }}
        />
      ))}
    </span>
  );
}

/** What a count is made of: a line per part that is not zero. */
function TileFactRows({ rows }: { rows: Array<[number, string]> }) {
  const shown = rows.filter(([n]) => n > 0);
  if (!shown.length) return null;
  return (
    <span className="dash-tile-facts">
      {shown.map(([n, label]) => (
        <span className="dash-tile-fact" key={label}>
          <b>{n.toLocaleString()}</b>
          {label}
        </span>
      ))}
    </span>
  );
}

/** The newest thing a tile counts, with its cover. */
function TileNewest({
  lead,
  title,
  rest,
  image,
}: {
  lead: string;
  title: string;
  rest: string;
  image: string | null;
}) {
  return (
    <span className="dash-tile-newest">
      {image ? (
        <img
          src={image}
          alt=""
          loading="lazy"
          onError={(event) => {
            event.currentTarget.hidden = true;
          }}
        />
      ) : null}
      <span>
        {lead} <b>{title}</b>
        {rest}
      </span>
    </span>
  );
}

/** "Nov 9" for a release date; nothing when it will not parse. */
function shortDate(iso: string): string {
  const day = new Date(`${iso.slice(0, 10)}T12:00:00`);
  if (Number.isNaN(day.getTime())) return '';
  return day.toLocaleDateString(dateLocale(), { month: 'short', day: 'numeric' });
}

/** Watchlist + wishlist, as two quiet count tiles in the rail. The ids,
 * handlers and badges are the old header quick-nav's (the tour anchors
 * #watchlist-button, the wishlist keeps init.js's in-flight fast path). */
export function QuickNavTiles({ header }: { header: DashboardHeaderState }) {
  const { t } = useTranslation();
  const { watchlist, wishlistCount } = header;
  const wishlistClass =
    wishlistCount === null
      ? 'header-button wishlist-button dash-tile'
      : wishlistCount === 0
        ? 'header-button wishlist-button wishlist-inactive dash-tile'
        : 'header-button wishlist-button wishlist-active dash-tile';

  const faces = useTilePictures('faces');
  const sleeves = useTilePictures('sleeves');
  const facts = useTileFacts();
  const newestRelease = facts.watchlist.newest;
  const newestWish = facts.wishlist.newest;
  const releaseDay = newestRelease ? shortDate(newestRelease.date) : '';
  // asked for on mount, and again when either count moves: a new watch or
  // wish is a new picture
  useEffect(() => {
    void loadTilePictures();
  }, [watchlist.count, wishlistCount]);

  return (
    <div className="header-quick-nav dash-tiles">
      <button
        className="header-button watchlist-button dash-tile"
        id="watchlist-button"
        title={watchlist.title}
        onClick={() => void window.navigateToPage?.('watchlist')}
      >
        <span className="dash-tile-lead">
          <TilePictures kind="faces" pictures={faces} />
          <span
            className={watchlist.count > 0 ? 'hero-btn-badge has-items' : 'hero-btn-badge'}
            id="watchlist-badge"
          >
            {watchlist.count}
          </span>
          <span className="hero-btn-label">
            {t('dashboard.header.artistsWatched', { defaultValue: 'Artists watched' })}
          </span>
          {watchlist.countdown ? (
            <span className="dash-tile-sub">
              {t('dashboard.header.nextScanIn', {
                defaultValue: 'next scan in {{time}}',
                time: watchlist.countdown,
              })}
            </span>
          ) : null}
        </span>
        <TileFactRows
          rows={[
            [
              facts.watchlist.releasedMonth,
              t('dashboard.header.releasedSomethingMonth', {
                defaultValue: 'released something this month',
              }),
            ],
            [
              facts.watchlist.releasesMonth,
              t('dashboard.header.newReleasesMonth', {
                count: facts.watchlist.releasesMonth,
                defaultValue_one: 'new release this month',
                defaultValue_other: 'new releases this month',
              }),
            ],
            [
              facts.watchlist.addedWeek,
              t('dashboard.header.addedWatchlistWeek', {
                defaultValue: 'added to the watchlist this week',
              }),
            ],
          ]}
        />
        {newestRelease ? (
          <TileNewest
            lead={t('dashboard.header.newestRelease', { defaultValue: 'Newest release:' })}
            title={newestRelease.album}
            rest={`${newestRelease.artist ? t('dashboard.header.byArtist', { defaultValue: ' by {{artist}}', artist: newestRelease.artist }) : ''}${releaseDay ? t('dashboard.header.dateSuffix', { defaultValue: ', {{date}}', date: releaseDay }) : ''}`}
            image={newestRelease.image_url}
          />
        ) : null}
      </button>
      <button
        className={wishlistClass}
        id="wishlist-button"
        onClick={() => {
          // The in-flight-download fast/slow path lives in init.js
          // (openWishlistFromHero) — it needs activeDownloadProcesses /
          // WishlistModalState / rehydrateModal, all script-scoped.
          if (window.openWishlistFromHero) void window.openWishlistFromHero();
          else void window.navigateToPage?.('wishlist');
        }}
      >
        <span className="dash-tile-lead">
          <TilePictures kind="sleeves" pictures={sleeves} />
          <span
            className={
              wishlistCount && wishlistCount > 0 ? 'hero-btn-badge has-items' : 'hero-btn-badge'
            }
            id="wishlist-badge"
          >
            {wishlistCount ?? 0}
          </span>
          <span className="hero-btn-label">
            {t('dashboard.header.onWishlist', { defaultValue: 'On your wishlist' })}
          </span>
          {wishlistCount && facts.wishlist.albums > 0 ? (
            <span className="dash-tile-from">
              {t('dashboard.header.fromLabel', { defaultValue: 'from' })}{' '}
              {t('dashboard.header.fromReleases', {
                count: facts.wishlist.albums,
                formatted: facts.wishlist.albums.toLocaleString(),
                defaultValue_one: '{{formatted}} release',
                defaultValue_other: '{{formatted}} releases',
              })}
              {facts.wishlist.artists > 0
                ? t('dashboard.header.byArtists', {
                    count: facts.wishlist.artists,
                    formatted: facts.wishlist.artists.toLocaleString(),
                    defaultValue_one: ' by {{formatted}} artist',
                    defaultValue_other: ' by {{formatted}} artists',
                  })
                : ''}
            </span>
          ) : null}
        </span>
        {wishlistCount ? (
          <TileFactRows
            rows={[
              [
                facts.wishlist.kinds.album,
                t('dashboard.header.albumTracks', {
                  count: facts.wishlist.kinds.album,
                  defaultValue_one: 'album track',
                  defaultValue_other: 'album tracks',
                }),
              ],
              [
                facts.wishlist.kinds.single,
                t('dashboard.header.singles', {
                  count: facts.wishlist.kinds.single,
                  defaultValue_one: 'single',
                  defaultValue_other: 'singles',
                }),
              ],
              [
                facts.wishlist.kinds.ep,
                t('dashboard.header.fromEps', {
                  count: facts.wishlist.kinds.ep,
                  defaultValue_one: 'from an EP',
                  defaultValue_other: 'from EPs',
                }),
              ],
            ]}
          />
        ) : null}
        {wishlistCount && newestWish ? (
          <TileNewest
            lead={t('dashboard.header.newestWish', { defaultValue: 'Newest wish:' })}
            title={newestWish.name}
            rest={
              newestWish.artist
                ? t('dashboard.header.byArtist', {
                    defaultValue: ' by {{artist}}',
                    artist: newestWish.artist,
                  })
                : ''
            }
            image={newestWish.image_url}
          />
        ) : null}
      </button>
    </div>
  );
}
