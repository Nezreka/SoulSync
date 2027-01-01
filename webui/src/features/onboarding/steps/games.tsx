/**
 * Step: Games. DAT catalogs ship with SoulSync; two free accounts (IGDB via
 * Twitch + ScreenScraper) unlock metadata enrichment and box art. Skippable —
 * anything left blank waits on the dashboard checklist and in Settings.
 */

import { useTranslation } from 'react-i18next';

import { useOnboarding } from '../store';
import { Field, s, StepFrame } from '../ui';

export function GamesStep() {
  const { t } = useTranslation();
  const games = useOnboarding((st) => st.draft.games);
  const update = useOnboarding((st) => st.update);

  return (
    <StepFrame
      step="games"
      skip
      title={t('onboarding.steps.games.title', { defaultValue: 'Games' })}
      lead={t('onboarding.steps.games.lead', {
        defaultValue:
          'DAT catalogs are already included. Add two free accounts so Games can enrich titles and fetch box art, or skip and finish later in Settings.',
      })}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
        <section className={s.card} style={{ gap: 14, padding: '20px 22px' }}>
          <div className={s.cardRow}>
            <span className={s.badge} style={{ width: 28, height: 28 }}>
              1
            </span>
            <div className={s.grow} style={{ gap: 3 }}>
              <span style={{ fontSize: 15, fontWeight: 600 }}>IGDB (Twitch)</span>
              <span className={s.sub}>
                {t('onboarding.steps.games.igdbDesc', {
                  defaultValue:
                    'Game descriptions, genres, player counts and age ratings. Free app credentials at dev.twitch.tv/console (pick Confidential and set OAuth Redirect URL to https://localhost — Twitch requires an HTTPS placeholder, though SoulSync never redirects).',
                })}
              </span>
            </div>
          </div>
          <div className={s.section} style={{ paddingLeft: 44, gap: 10 }}>
            <div className={s.grid2}>
              <Field
                id="ob-games-igdb-id"
                label={t('onboarding.steps.games.twitchClientId', {
                  defaultValue: 'Twitch Client ID',
                })}
                value={games.igdbClientId}
                onChange={(e) => update((d) => void (d.games.igdbClientId = e.target.value.trim()))}
              />
              <Field
                id="ob-games-igdb-secret"
                label={t('onboarding.steps.games.twitchClientSecret', {
                  defaultValue: 'Twitch Client Secret',
                })}
                type="password"
                value={games.igdbClientSecret}
                onChange={(e) =>
                  update((d) => void (d.games.igdbClientSecret = e.target.value.trim()))
                }
              />
            </div>
          </div>
        </section>

        <section className={s.card} style={{ gap: 14, padding: '20px 22px' }}>
          <div className={s.cardRow}>
            <span className={s.badge} style={{ width: 28, height: 28 }}>
              2
            </span>
            <div className={s.grow} style={{ gap: 3 }}>
              <span style={{ fontSize: 15, fontWeight: 600 }}>ScreenScraper</span>
              <span className={s.sub}>
                {t('onboarding.steps.games.screenscraperDesc', {
                  defaultValue:
                    'Hash-matched box art, screenshots and manuals. Free account at screenscraper.fr.',
                })}
              </span>
            </div>
          </div>
          <div className={s.section} style={{ paddingLeft: 44, gap: 10 }}>
            <div className={s.grid2}>
              <Field
                id="ob-games-ss-user"
                label={t('onboarding.steps.games.screenscraperUser', {
                  defaultValue: 'ScreenScraper username',
                })}
                value={games.screenscraperUser}
                onChange={(e) =>
                  update((d) => void (d.games.screenscraperUser = e.target.value.trim()))
                }
              />
              <Field
                id="ob-games-ss-pass"
                label={t('onboarding.steps.games.screenscraperPassword', {
                  defaultValue: 'ScreenScraper password',
                })}
                type="password"
                value={games.screenscraperPassword}
                onChange={(e) =>
                  update((d) => void (d.games.screenscraperPassword = e.target.value))
                }
              />
            </div>
          </div>
        </section>
      </div>
      <p className={s.note}>
        {t('onboarding.steps.games.note', {
          defaultValue:
            'SoulSync never bundles ROMs, BIOS files or emulator cores. After setup, download cores and check your BIOS files in Settings → Library → Emulation & BIOS.',
        })}
      </p>
    </StepFrame>
  );
}
