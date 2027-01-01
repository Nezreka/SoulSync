/** Step: what SoulSync is for. Every later step reads this. */

import { useTranslation } from 'react-i18next';

import type { Purpose } from '../types';

import { useOnboarding } from '../store';
import { CheckIcon, s, StepFrame } from '../ui';

export function PurposeStep() {
  const { t } = useTranslation();
  const purposes = useOnboarding((st) => st.draft.purposes);
  const update = useOnboarding((st) => st.update);

  const tiles: { id: Purpose; title: string; desc: string; icon: string }[] = [
    {
      id: 'music',
      title: t('onboarding.steps.purpose.tiles.music.title', { defaultValue: 'Music' }),
      desc: t('onboarding.steps.purpose.tiles.music.desc', {
        defaultValue: 'Search, download, tag and file music. Mirror playlists and follow artists.',
      }),
      icon: 'M9 18V5l12-2v13M9 18a3 3 0 1 1-6 0 3 3 0 0 1 6 0zm12-2a3 3 0 1 1-6 0 3 3 0 0 1 6 0z',
    },
    {
      id: 'video',
      title: t('onboarding.steps.purpose.tiles.video.title', { defaultValue: 'Movies and TV' }),
      desc: t('onboarding.steps.purpose.tiles.video.desc', {
        defaultValue:
          'Follow shows and films, grab releases through Prowlarr, tidy your Plex or Jellyfin.',
      }),
      icon: 'M3 5h18v12H3zM8 21h8M12 17v4',
    },
    {
      id: 'youtube',
      title: t('onboarding.steps.purpose.tiles.youtube.title', {
        defaultValue: 'YouTube channels',
      }),
      desc: t('onboarding.steps.purpose.tiles.youtube.desc', {
        defaultValue: 'Follow channels and playlists as TV shows. No API key needed.',
      }),
      icon: 'M3 7a4 4 0 0 1 4-4h10a4 4 0 0 1 4 4v10a4 4 0 0 1-4 4H7a4 4 0 0 1-4-4zM10 9l5 3-5 3z',
    },
    {
      id: 'podcasts',
      title: t('onboarding.steps.purpose.tiles.podcasts.title', { defaultValue: 'Podcasts' }),
      desc: t('onboarding.steps.purpose.tiles.podcasts.desc', {
        defaultValue: 'Subscribe by search or RSS. New episodes download on their own.',
      }),
      icon: 'M12 12a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM12 14v7M7.8 15.5a6 6 0 1 1 8.4 0M5 18.5a10 10 0 1 1 14 0',
    },
    {
      id: 'audiobooks',
      title: t('onboarding.steps.purpose.tiles.audiobooks.title', { defaultValue: 'Audiobooks' }),
      desc: t('onboarding.steps.purpose.tiles.audiobooks.desc', {
        defaultValue: 'Browse the Audible catalogue, follow authors, fetch new books.',
      }),
      icon: 'M4 5a2 2 0 0 1 2-2h12v16H6a2 2 0 0 0-2 2zM4 21a2 2 0 0 1 2-2h12v2',
    },
    {
      id: 'games',
      title: t('onboarding.steps.purpose.tiles.games.title', { defaultValue: 'Games' }),
      desc: t('onboarding.steps.purpose.tiles.games.desc', {
        defaultValue:
          'Retro ROM catalogs, DAT-verified imports, wishlist downloads and server-hosted play.',
      }),
      icon: 'M6 11h4M8 9v4M15 12h.01M18 10h.01M17.32 5H6.68a4.68 4.68 0 0 0-4.57 5.6l1.05 5.25A3 3 0 0 0 6.1 18.5c.61 0 1.19-.24 1.62-.67L9.5 16h5l1.78 1.83c.43.43 1.01.67 1.62.67a3 3 0 0 0 2.94-2.65l1.05-5.25A4.68 4.68 0 0 0 17.32 5z',
    },
  ];

  const toggle = (id: Purpose) =>
    update((d) => {
      d.purposes = d.purposes.includes(id)
        ? d.purposes.filter((p) => p !== id)
        : tiles.map((tile) => tile.id).filter((p) => p === id || d.purposes.includes(p));
    });

  return (
    <StepFrame
      step="purpose"
      wide
      title={t('onboarding.steps.purpose.title', {
        defaultValue: 'What will you use SoulSync for?',
      })}
      lead={t('onboarding.steps.purpose.lead', {
        defaultValue:
          'Pick everything that applies. Setup only asks about what you choose, and the rest stays out of your way. Customize in the sidebar brings it back any time.',
      })}
    >
      <div className={s.grid3}>
        {tiles.map((tile) => {
          const on = purposes.includes(tile.id);
          return (
            <button
              key={tile.id}
              type="button"
              className={s.tile}
              aria-pressed={on}
              onClick={() => toggle(tile.id)}
            >
              <span className={s.optionHead} style={{ alignItems: 'flex-start' }}>
                <span className={s.tileIcon}>
                  <svg
                    width="22"
                    height="22"
                    viewBox="0 0 24 24"
                    fill="none"
                    stroke="currentColor"
                    strokeWidth="1.8"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    aria-hidden="true"
                  >
                    <path d={tile.icon} />
                  </svg>
                </span>
                <span className={s.tick}>
                  <CheckIcon />
                </span>
              </span>
              <span style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                <span className={s.tileTitle}>{tile.title}</span>
                <span className={s.optionDesc}>{tile.desc}</span>
              </span>
            </button>
          );
        })}
      </div>
      <p className={s.note}>
        {t('onboarding.steps.purpose.note', {
          defaultValue: 'Later, each profile can be given music, video, games, or any mix.',
        })}
      </p>
    </StepFrame>
  );
}
