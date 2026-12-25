import { useEffect, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { PodcastShowSummary } from '../-podcasts.types';

import { usePodcastContext } from './podcast-context';
import styles from './podcasts-page.module.css';

interface PodcastSpotlightProps {
  shows: PodcastShowSummary[];
  onSelectShow: (show: PodcastShowSummary) => void;
}

export function PodcastSpotlight({ shows, onSelectShow }: PodcastSpotlightProps) {
  const { t } = useTranslation();
  const [currentIndex, setCurrentIndex] = useState(0);
  const [isHovered, setIsHovered] = useState(false);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const { isWatchingShow, toggleWatchlist, isWatchlistBusy } = usePodcastContext();

  const totalShows = Math.min(shows.length, 5);
  const activeShow = shows[currentIndex] || shows[0];

  // Auto-advance carousel every 7.5s, pause on hover
  useEffect(() => {
    if (totalShows <= 1 || isHovered) {
      if (timerRef.current) clearInterval(timerRef.current);
      return;
    }

    timerRef.current = setInterval(() => {
      setCurrentIndex((prev) => (prev + 1) % totalShows);
    }, 5500);

    return () => {
      if (timerRef.current) clearInterval(timerRef.current);
    };
  }, [totalShows, isHovered]);

  // Keep index within bounds if shows array changes
  useEffect(() => {
    if (currentIndex >= totalShows) {
      setCurrentIndex(0);
    }
  }, [currentIndex, totalShows]);

  if (!activeShow) return null;

  const cat =
    activeShow.categories?.[0] || t('podcasts.spotlight.topPick', { defaultValue: 'Top Pick' });
  const displayDesc =
    activeShow.description?.trim() ||
    t('podcasts.spotlight.emptyDesc', {
      author: activeShow.author || activeShow.title,
      defaultValue: 'Explore episodes, investigative stories, and audio insights from {{author}}.',
    });

  const handlePrev = (e: React.MouseEvent) => {
    e.stopPropagation();
    setCurrentIndex((prev) => (prev - 1 + totalShows) % totalShows);
  };

  const handleNext = (e: React.MouseEvent) => {
    e.stopPropagation();
    setCurrentIndex((prev) => (prev + 1) % totalShows);
  };

  const handleDotClick = (e: React.MouseEvent, idx: number) => {
    e.stopPropagation();
    setCurrentIndex(idx);
  };

  return (
    <div
      className={styles.spotlightCard}
      onClick={() => onSelectShow(activeShow)}
      role="button"
      tabIndex={0}
      onMouseEnter={() => setIsHovered(true)}
      onMouseLeave={() => setIsHovered(false)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          onSelectShow(activeShow);
        } else if (e.key === 'ArrowRight') {
          e.preventDefault();
          setCurrentIndex((prev) => (prev + 1) % totalShows);
        } else if (e.key === 'ArrowLeft') {
          e.preventDefault();
          setCurrentIndex((prev) => (prev - 1 + totalShows) % totalShows);
        }
      }}
    >
      {/* Full-bleed ambient backdrop with zero seams */}
      {activeShow.artwork_url && (
        <div
          className={styles.spotlightAmbientBackdrop}
          style={{ backgroundImage: `url(${activeShow.artwork_url})` }}
          aria-hidden="true"
        />
      )}
      <div className={styles.spotlightScrim} aria-hidden="true" />

      {/* Foreground Left: Cover Art */}
      <div className={styles.spotlightArtWrapper}>
        {activeShow.artwork_url ? (
          <img
            src={activeShow.artwork_url}
            alt={activeShow.title}
            className={styles.spotlightArt}
          />
        ) : (
          <div className={styles.showArtPlaceholder}>🎙️</div>
        )}
      </div>

      {/* Foreground Center-Left: Show Info */}
      <div className={styles.spotlightContent}>
        <div className={styles.spotlightBadgeRow}>
          <span className={styles.spotlightBadge}>
            {t('podcasts.spotlight.featured', { defaultValue: '★ FEATURED PODCAST' })}
          </span>
          <span className={styles.spotlightCategoryChip}>{cat}</span>
          {activeShow.explicit && (
            <span
              className={styles.kickerExplicitBadge}
              title={t('podcasts.common.explicitContent', { defaultValue: 'Explicit content' })}
            >
              E
            </span>
          )}
          {totalShows > 1 && (
            <span className={styles.spotlightIndexBadge}>
              {t('podcasts.spotlight.index', {
                current: currentIndex + 1,
                total: totalShows,
                defaultValue: '{{current}} of {{total}}',
              })}
            </span>
          )}
        </div>

        <h2 className={styles.spotlightTitle}>{activeShow.title}</h2>
        <p className={styles.spotlightAuthor}>
          {t('podcasts.common.by', {
            author:
              activeShow.author ||
              t('podcasts.spotlight.featuredPublisher', { defaultValue: 'Featured Publisher' }),
            defaultValue: 'By {{author}}',
          })}
        </p>

        <p className={styles.spotlightDesc}>
          {displayDesc.length > 240 ? `${displayDesc.slice(0, 240)}…` : displayDesc}
        </p>

        <div className={styles.spotlightActions}>
          <button
            type="button"
            className={styles.spotlightListenBtn}
            onClick={() => onSelectShow(activeShow)}
          >
            <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor">
              <polygon points="5 3 19 12 5 21 5 3" />
            </svg>
            <span>
              {t('podcasts.spotlight.exploreEpisodes', { defaultValue: 'Explore Episodes' })}
            </span>
          </button>

          <button
            type="button"
            className={`${styles.spotlightWatchlistBtn} ${
              isWatchingShow(activeShow) ? styles.spotlightWatchlistBtnActive : ''
            } ${isWatchlistBusy(activeShow) ? styles.spotlightWatchlistBtnBusy : ''}`}
            onClick={(e) => {
              e.stopPropagation();
              void toggleWatchlist(activeShow);
            }}
            disabled={isWatchlistBusy(activeShow)}
            aria-label={
              isWatchingShow(activeShow)
                ? t('podcasts.common.watchRemove', {
                    title: activeShow.title,
                    defaultValue: 'Remove "{{title}}" from Watchlist',
                  })
                : t('podcasts.common.watchAdd', {
                    title: activeShow.title,
                    defaultValue: 'Add "{{title}}" to Watchlist',
                  })
            }
          >
            {isWatchingShow(activeShow) ? (
              <>
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.3"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                  <circle cx="12" cy="12" r="3" fill="currentColor" />
                </svg>
                <span>{t('podcasts.common.watching', { defaultValue: 'Watching' })}</span>
                <span className={styles.spotlightWatchlistCheck}>✓</span>
              </>
            ) : (
              <>
                <svg
                  width="16"
                  height="16"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                >
                  <path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z" />
                  <circle cx="12" cy="12" r="3" />
                </svg>
                <span>
                  {t('podcasts.common.addToWatchlist', { defaultValue: 'Add to Watchlist' })}
                </span>
              </>
            )}
          </button>
        </div>
      </div>

      {/* Foreground Right: Balanced Meta Highlights */}
      <div className={styles.spotlightMetaPanel}>
        <div className={styles.spotlightMetaItem}>
          <span className={styles.spotlightMetaIcon}>🎙️</span>
          <div className={styles.spotlightMetaTextGroup}>
            <span className={styles.spotlightMetaLabel}>
              {t('podcasts.spotlight.availableContent', { defaultValue: 'Available Content' })}
            </span>
            <span className={styles.spotlightMetaValue}>
              {activeShow.episode_count
                ? t('podcasts.spotlight.episodeCount', {
                    count: activeShow.episode_count,
                    defaultValue: '{{count}} Episodes',
                  })
                : t('podcasts.spotlight.fullArchive', { defaultValue: 'Full Archive' })}
            </span>
          </div>
        </div>

        <div className={styles.spotlightMetaItem}>
          <span className={styles.spotlightMetaIcon}>🔥</span>
          <div className={styles.spotlightMetaTextGroup}>
            <span className={styles.spotlightMetaLabel}>
              {t('podcasts.spotlight.curatorPick', { defaultValue: 'Curator Pick' })}
            </span>
            <span className={styles.spotlightMetaValue}>
              {t('podcasts.spotlight.topIn', {
                category: cat,
                defaultValue: 'Top in {{category}}',
              })}
            </span>
          </div>
        </div>

        <div className={styles.spotlightMetaItem}>
          <span className={styles.spotlightMetaIcon}>⚡</span>
          <div className={styles.spotlightMetaTextGroup}>
            <span className={styles.spotlightMetaLabel}>
              {t('podcasts.spotlight.audioFormat', { defaultValue: 'Audio Format' })}
            </span>
            <span className={styles.spotlightMetaValue}>
              {t('podcasts.spotlight.directRssAudio', { defaultValue: 'Direct RSS Audio' })}
            </span>
          </div>
        </div>
      </div>

      {/* Carousel Navigation Controls (Arrows + Dots) */}
      {totalShows > 1 && (
        <div className={styles.spotlightCarouselControls} onClick={(e) => e.stopPropagation()}>
          <button
            type="button"
            className={styles.carouselArrowBtn}
            onClick={handlePrev}
            aria-label={t('podcasts.spotlight.prev', { defaultValue: 'Previous featured podcast' })}
          >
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
              <polyline points="15 18 9 12 15 6" />
            </svg>
          </button>

          <div className={styles.carouselDots}>
            {shows.slice(0, totalShows).map((show, idx) => (
              <button
                key={show.feed_url || show.title + idx}
                type="button"
                className={`${styles.carouselDot} ${idx === currentIndex ? styles.carouselDotActive : ''}`}
                onClick={(e) => handleDotClick(e, idx)}
                aria-label={t('podcasts.spotlight.goToSlide', {
                  index: idx + 1,
                  title: show.title,
                  defaultValue: 'Go to slide {{index}}: {{title}}',
                })}
              >
                {idx === currentIndex && (
                  <span
                    key={`dot-prog-${currentIndex}`}
                    className={`${styles.carouselDotProgressBar} ${isHovered ? styles.carouselDotProgressPaused : ''}`}
                  />
                )}
              </button>
            ))}
          </div>

          <button
            type="button"
            className={styles.carouselArrowBtn}
            onClick={handleNext}
            aria-label={t('podcasts.spotlight.next', { defaultValue: 'Next featured podcast' })}
          >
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
              <polyline points="9 18 15 12 9 6" />
            </svg>
          </button>
        </div>
      )}
    </div>
  );
}
