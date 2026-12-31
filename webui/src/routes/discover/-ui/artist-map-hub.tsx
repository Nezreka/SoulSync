/**
 * the two groups of cards at the bottom of Discover that open the map
 * (../-map): three views of what's around you, three of your own library.
 * style.css still owns the look.
 */

import { useEffect, useRef } from 'react';

import { useTranslation } from '@/i18n';

import type { MapView } from '../-map/scene';

import { useEarlyMap } from '../-map/map-api';

export interface HubProps {
  onOpen: (view: MapView) => void;
}

const ARROW = (
  <svg
    className="artmap-hub-card-arrow"
    width="16"
    height="16"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
  >
    <path d="M5 12h14" />
    <path d="M12 5l7 7-7 7" />
  </svg>
);

export function ArtistMapHub({ onOpen }: HubProps) {
  const { t } = useTranslation();
  return (
    <div className="artmap-hub">
      <div className="artmap-hub-bg" />
      <div className="artmap-hub-content">
        <div className="artmap-hub-header">
          <svg
            className="artmap-hub-icon"
            width="28"
            height="28"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
          >
            <circle cx="12" cy="12" r="3" />
            <circle cx="4" cy="6" r="2" />
            <circle cx="20" cy="6" r="2" />
            <circle cx="4" cy="18" r="2" />
            <circle cx="20" cy="18" r="2" />
            <line x1="6" y1="7" x2="10" y2="10" />
            <line x1="14" y1="10" x2="18" y2="7" />
            <line x1="6" y1="17" x2="10" y2="14" />
            <line x1="14" y1="14" x2="18" y2="17" />
          </svg>
          <div>
            <h2 className="artmap-hub-title">
              {t('discover.artistMap.hubTitle', { defaultValue: 'Artist Map' })}
            </h2>
            <p className="artmap-hub-subtitle">
              {t('discover.artistMap.hubSubtitle', {
                defaultValue: 'Explore the connections between your artists',
              })}
            </p>
          </div>
        </div>
        <div className="artmap-hub-cards">
          <button type="button" className="artmap-hub-card" onClick={() => onOpen('watchlist')}>
            <div className="artmap-hub-card-icon">
              <svg
                width="32"
                height="32"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
              >
                <path d="M20.84 4.61a5.5 5.5 0 0 0-7.78 0L12 5.67l-1.06-1.06a5.5 5.5 0 0 0-7.78 7.78l1.06 1.06L12 21.23l7.78-7.78 1.06-1.06a5.5 5.5 0 0 0 0-7.78z" />
              </svg>
            </div>
            <div className="artmap-hub-card-text">
              <h3>{t('discover.artistMap.hubWatchlist', { defaultValue: 'Watchlist' })}</h3>
              <p>
                {t('discover.artistMap.hubWatchlistDesc', {
                  defaultValue: 'Your watched artists and their similar connections',
                })}
              </p>
            </div>
            {ARROW}
          </button>
          <button type="button" className="artmap-hub-card" onClick={() => onOpen('genres')}>
            <div className="artmap-hub-card-icon">
              <svg
                width="32"
                height="32"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
              >
                <circle cx="12" cy="12" r="10" />
                <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
                <line x1="2" y1="12" x2="22" y2="12" />
              </svg>
            </div>
            <div className="artmap-hub-card-text">
              <h3>{t('discover.artistMap.hubGenres', { defaultValue: 'Genres' })}</h3>
              <p>
                {t('discover.artistMap.hubGenresDesc', {
                  defaultValue: 'Artists clustered by genre across your library and cache',
                })}
              </p>
            </div>
            {ARROW}
          </button>
          <button type="button" className="artmap-hub-card" onClick={() => onOpen('explore')}>
            <div className="artmap-hub-card-icon">
              <svg
                width="32"
                height="32"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
              >
                <circle cx="11" cy="11" r="8" />
                <line x1="21" y1="21" x2="16.65" y2="16.65" />
                <line x1="11" y1="8" x2="11" y2="14" />
                <line x1="8" y1="11" x2="14" y2="11" />
              </svg>
            </div>
            <div className="artmap-hub-card-text">
              <h3>{t('discover.artistMap.hubExplorer', { defaultValue: 'Explorer' })}</h3>
              <p>
                {t('discover.artistMap.hubExplorerDesc', {
                  defaultValue: 'Pick any artist and explore outward through their connections',
                })}
              </p>
            </div>
            {ARROW}
          </button>
        </div>
      </div>
    </div>
  );
}

/** about to be seen: the library's map is fetched, so it's there when a card is clicked */
export function ArtistWebHub({ onOpen }: HubProps) {
  const { t } = useTranslation();
  const early = useEarlyMap();
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!ref.current || typeof IntersectionObserver === 'undefined') return undefined;
    const seen = new IntersectionObserver(
      ([entry]) => {
        if (!entry?.isIntersecting) return;
        seen.disconnect();
        early();
      },
      { rootMargin: '400px' },
    );
    seen.observe(ref.current);
    return () => seen.disconnect();
  }, [early]);
  return (
    <div className="artmap-hub" ref={ref}>
      <div className="artmap-hub-bg" />
      <div className="artmap-hub-content">
        <div className="artmap-hub-header">
          <svg
            className="artmap-hub-icon"
            width="28"
            height="28"
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.5"
          >
            <circle cx="12" cy="12" r="2" />
            <circle cx="5" cy="5" r="1.6" />
            <circle cx="19" cy="5" r="1.6" />
            <circle cx="5" cy="19" r="1.6" />
            <circle cx="19" cy="19" r="1.6" />
            <line x1="12" y1="12" x2="5" y2="5" />
            <line x1="12" y1="12" x2="19" y2="5" />
            <line x1="12" y1="12" x2="5" y2="19" />
            <line x1="12" y1="12" x2="19" y2="19" />
          </svg>
          <div>
            <h2 className="artmap-hub-title">
              {t('discover.artistWeb.title', { defaultValue: 'Artist Web' })}
            </h2>
            <p className="artmap-hub-subtitle">
              {t('discover.artistWeb.hubSubtitle', {
                defaultValue: 'Your library as an interactive similarity graph',
              })}
            </p>
          </div>
        </div>
        <div className="artmap-hub-cards">
          <button type="button" className="artmap-hub-card" onClick={() => onOpen('genre')}>
            <div className="artmap-hub-card-icon">
              <svg
                width="32"
                height="32"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
              >
                <circle cx="12" cy="12" r="9" />
                <circle cx="12" cy="12" r="2" />
                <circle cx="7" cy="8" r="1.5" />
                <circle cx="17" cy="8" r="1.5" />
                <circle cx="8" cy="16" r="1.5" />
                <circle cx="16" cy="16" r="1.5" />
                <line x1="12" y1="12" x2="7" y2="8" />
                <line x1="12" y1="12" x2="17" y2="8" />
                <line x1="12" y1="12" x2="8" y2="16" />
                <line x1="12" y1="12" x2="16" y2="16" />
              </svg>
            </div>
            <div className="artmap-hub-card-text">
              <h3>{t('discover.artistWeb.hubTasteMap', { defaultValue: 'Taste Map' })}</h3>
              <p>
                {t('discover.artistWeb.hubTasteMapDesc', {
                  defaultValue: 'Every artist in your library, wired together by similarity',
                })}
              </p>
            </div>
            {ARROW}
          </button>
          <button type="button" className="artmap-hub-card" onClick={() => onOpen('near')}>
            <div className="artmap-hub-card-icon">
              <svg
                width="32"
                height="32"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
              >
                <circle cx="7" cy="8" r="2.5" />
                <circle cx="17" cy="8" r="2.5" />
                <circle cx="12" cy="17" r="2.5" />
                <line x1="8.8" y1="9.8" x2="10.5" y2="15" />
                <line x1="15.2" y1="9.8" x2="13.5" y2="15" />
                <line x1="9.5" y1="8" x2="14.5" y2="8" />
              </svg>
            </div>
            <div className="artmap-hub-card-text">
              <h3>{t('discover.artistWeb.hubCommunities', { defaultValue: 'Communities' })}</h3>
              <p>
                {t('discover.artistWeb.hubCommunitiesDesc', {
                  defaultValue:
                    "Your library's real scenes, found from who sounds alike — not genre tags",
                })}
              </p>
            </div>
            {ARROW}
          </button>
          <button type="button" className="artmap-hub-card" onClick={() => onOpen('new')}>
            <div className="artmap-hub-card-icon">
              <svg
                width="32"
                height="32"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
              >
                <circle cx="12" cy="12" r="9" />
                <polygon points="15.5 8.5 13 13 8.5 15.5 11 11 15.5 8.5" />
              </svg>
            </div>
            <div className="artmap-hub-card-text">
              <h3>{t('discover.artistWeb.hubDiscovery', { defaultValue: 'Discovery Web' })}</h3>
              <p>
                {t('discover.artistWeb.hubDiscoveryDesc', {
                  defaultValue: "Artists you don't have yet, mapped from the ones you do",
                })}
              </p>
            </div>
            {ARROW}
          </button>
        </div>
      </div>
    </div>
  );
}
