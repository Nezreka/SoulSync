import { Outlet } from '@tanstack/react-router';

import { MediaPlayerBar } from '@/components/media-player-bar/media-player-bar';
import { NotPartOfProfile } from '@/components/not-part-of-profile/not-part-of-profile';
import { SideTurnedOff } from '@/components/not-part-of-profile/side-turned-off';
import { useTranslation } from '@/i18n';
import { useSideOff } from '@/platform/features';
import { useHasAccess } from '@/platform/shell/my-permissions';
import { useReactPageShell } from '@/platform/shell/route-controllers';

import { usePodcastContext } from './podcast-context';
import styles from './podcasts-page.module.css';

/**
 * Layout shell for all /podcasts/* routes.
 *
 * Owns the floating player bar and wraps child routes (browse index +
 * detail $podcastId) inside the shared PodcastProvider context.
 * The provider itself lives in route.tsx so it can wrap this component.
 */
export function PodcastsLayout() {
  const { t } = useTranslation();
  useReactPageShell('podcasts');
  const { activePlayback, handleTogglePlay, closePlayer, updateProgress } = usePodcastContext();
  const podcastsOn = useHasAccess('podcasts');
  // off for the whole server (#2783): a calm page, never errors
  const sideOff = useSideOff('podcasts');

  return (
    <div
      className={`page-shell pgf-shell ${styles.podcastsContainer} ${activePlayback ? styles.podcastsContainerWithTopPlayer : ''}`}
    >
      {/* Top Floating Audio Player Bar — shared with the audiobooks page. */}
      {activePlayback && (
        <MediaPlayerBar
          title={activePlayback.episode.title}
          subtitle={activePlayback.showTitle}
          artworkUrl={activePlayback.episode.artwork_url || activePlayback.showArtwork}
          src={activePlayback.episode.enclosure_url}
          isPlaying={activePlayback.isPlaying}
          durationHint={activePlayback.episode.duration_seconds}
          fallbackIcon="🎙️"
          ariaLabel={t('podcasts.page.audioPlayer', { defaultValue: 'Podcast Audio Player' })}
          onTogglePlay={handleTogglePlay}
          onClose={closePlayer}
          onProgress={updateProgress}
        />
      )}

      <div className="pgf-page">
        {/* reached by a link after an admin turned podcasts off (#2166) */}
        {sideOff ? (
          <SideTurnedOff side="podcasts" />
        ) : podcastsOn ? (
          <Outlet />
        ) : (
          <NotPartOfProfile media="podcasts" />
        )}
      </div>
    </div>
  );
}
