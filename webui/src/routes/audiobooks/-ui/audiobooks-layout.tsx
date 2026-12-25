import { Outlet } from '@tanstack/react-router';

import { MediaPlayerBar } from '@/components/media-player-bar/media-player-bar';
import { NotPartOfProfile } from '@/components/not-part-of-profile/not-part-of-profile';
import { SideTurnedOff } from '@/components/not-part-of-profile/side-turned-off';
import { useTranslation } from '@/i18n';
import { useSideOff } from '@/platform/features';
import { useHasAccess } from '@/platform/shell/my-permissions';
import { useReactPageShell } from '@/platform/shell/route-controllers';

import { sampleStreamUrl } from '../-audiobooks.api';
import { useAudiobookContext } from './audiobook-context';
import styles from './audiobooks-page.module.css';

/**
 * Layout shell for all /audiobooks/* routes.
 *
 * Owns the sample player bar so a preview started on the browse page keeps
 * playing when the listener opens a detail page. The provider itself lives in
 * route.tsx so it can wrap this component.
 */
export function AudiobooksLayout() {
  const { t } = useTranslation();
  useReactPageShell('audiobooks');
  const { playback, togglePlay, closePlayer } = useAudiobookContext();
  const booksOn = useHasAccess('books');
  // off for the whole server (#2783): a calm page, never errors
  const sideOff = useSideOff('audiobooks');

  return (
    <div
      className={`page-shell pgf-shell ${styles.audiobooksContainer} ${playback ? styles.audiobooksContainerWithPlayer : ''}`}
    >
      {playback && (
        <MediaPlayerBar
          title={playback.title}
          subtitle={[
            playback.author,
            playback.narrator &&
              t('audiobooks.layout.narratedBy', {
                narrator: playback.narrator,
                defaultValue: 'Narrated by {{narrator}}',
              }),
          ]
            .filter(Boolean)
            .join(' · ')}
          artworkUrl={playback.coverUrl}
          // Through the server proxy: the sample CDNs send no CORS headers, and
          // the proxy forwards Range so the scrubber can actually seek.
          src={sampleStreamUrl(playback.sampleUrl)}
          isPlaying={playback.isPlaying}
          ariaLabel={t('audiobooks.layout.samplePlayerLabel', {
            defaultValue: 'Audiobook sample player',
          })}
          onTogglePlay={togglePlay}
          onClose={closePlayer}
        />
      )}
      <div className="pgf-page">
        {/* reached by a link after an admin turned books off (#2166): a calm
            card, not a page of controls the server refuses */}
        {sideOff ? (
          <SideTurnedOff side="audiobooks" />
        ) : booksOn ? (
          <Outlet />
        ) : (
          <NotPartOfProfile media="books" />
        )}
      </div>
    </div>
  );
}
