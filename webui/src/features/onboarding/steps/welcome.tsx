/**
 * Welcome. While it's up, discovery runs (kicked off by the root), so the
 * panel at the bottom fills in with what SoulSync found on its own. Restoring
 * a backup skips setup entirely. The language picker sits in the corner: the
 * server already picked one from the browser, this is how it gets corrected.
 */

import { useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { availablePacks, getLanguage, languageLabel, setLanguage } from '@/i18n';

import { restoreBackup } from '../api';
import { realEffects } from '../apply';
import { forgetSavedDraft, useOnboarding } from '../store';
import { ArrowIcon, Chip, LOGO_SRC, s, Spinner } from '../ui';

const SERVICE_NAMES: Record<string, string> = {
  plex: 'Plex',
  jellyfin: 'Jellyfin',
  navidrome: 'Navidrome',
  slskd: 'slskd',
  prowlarr: 'Prowlarr',
  qbittorrent: 'qBittorrent',
  sabnzbd: 'SABnzbd',
  metasync: 'MetaSync',
};

function host(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

export function WelcomeStep({ onFinished }: { onFinished: () => void }) {
  const { t } = useTranslation();
  const env = useOnboarding((st) => st.env);
  const found = useOnboarding((st) => st.found);
  const discovering = useOnboarding((st) => st.discovering);
  const preview = useOnboarding((st) => st.preview);
  const go = useOnboarding((st) => st.go);
  const file = useRef<HTMLInputElement>(null);
  const [restoring, setRestoring] = useState<'idle' | 'busy' | string>('idle');
  const language = getLanguage();
  const packs = availablePacks();

  const server = (['plex', 'jellyfin', 'navidrome', 'music_assistant'] as const).find(
    (k) => found[k],
  );
  const others = Object.keys(found).filter((k) => k !== server);

  async function restore(f: File) {
    if (preview) {
      setRestoring(
        t('onboarding.welcome.restorePreview', {
          defaultValue:
            'The preview never restores. In a real setup this loads the backup and skips the rest.',
        }),
      );
      return;
    }
    setRestoring('busy');
    try {
      const bundle = JSON.parse(await f.text());
      const result = await restoreBackup(bundle);
      if (!result.success)
        throw new Error(
          result.error ||
            t('onboarding.welcome.restoreFailed', {
              defaultValue: "That backup couldn't be restored",
            }),
        );
      await realEffects.complete([]);
      forgetSavedDraft();
      onFinished();
      window.location.reload();
    } catch (error) {
      setRestoring(
        error instanceof Error
          ? error.message
          : t('onboarding.welcome.restoreFailed', {
              defaultValue: "That backup couldn't be restored",
            }),
      );
    }
  }

  return (
    <div className={s.center}>
      <div className={s.glow} aria-hidden="true" />
      <div className={s.hero}>
        <img className={s.heroLogo} src={LOGO_SRC} alt="SoulSync" />
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <h1 className={s.heroTitle}>
            {t('onboarding.welcome.title', { defaultValue: 'Welcome to SoulSync' })}
          </h1>
          <p className={s.heroLead}>
            {window.SOULSYNC_MUSIC_ONLY
              ? t('onboarding.welcome.leadMusic', {
                  defaultValue: 'One home for your music.',
                })
              : t('onboarding.welcome.lead', {
                  defaultValue: 'One home for your music, movies, TV and YouTube.',
                })}{' '}
            {t('onboarding.welcome.leadNote', {
              defaultValue: 'Setup takes about five minutes, and you can change anything later.',
            })}
          </p>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 10 }}>
          <button
            type="button"
            className={`${s.primary} ${s.big}`}
            onClick={() => go('account')}
            autoFocus
          >
            {t('onboarding.welcome.start', { defaultValue: 'Set up SoulSync' })}
            <ArrowIcon />
          </button>
          <label className={s.langPick}>
            <span>{t('onboarding.welcome.language', { defaultValue: 'Language' })}</span>
            <span className={s.langSelect}>
              <select
                value={language}
                onChange={(e) => {
                  void setLanguage(e.target.value).then(() => window.location.reload());
                }}
              >
                {packs.map((pack) => (
                  <option key={pack.code} value={pack.code}>
                    {languageLabel(pack.code)}
                  </option>
                ))}
              </select>
            </span>
          </label>
          <button
            type="button"
            className={s.quiet}
            onClick={() => file.current?.click()}
            disabled={restoring === 'busy'}
          >
            {restoring === 'busy' ? (
              <Spinner label={t('onboarding.welcome.restoring', { defaultValue: 'Restoring' })} />
            ) : null}
            {t('onboarding.welcome.restore', {
              defaultValue: 'Restore from a SoulSync backup',
            })}
          </button>
          <input
            ref={file}
            type="file"
            accept="application/json,.json"
            hidden
            onChange={(e) => {
              const f = e.target.files?.[0];
              e.target.value = '';
              if (f) void restore(f);
            }}
          />
          {restoring !== 'idle' && restoring !== 'busy' ? (
            <p className={s.error} role="alert">
              {restoring}
            </p>
          ) : null}
        </div>
      </div>

      <section className={s.looked} aria-live="polite">
        <div className={s.lookedHead}>
          {discovering ? (
            <>
              <Spinner label={t('onboarding.welcome.looking', { defaultValue: 'Looking' })} />
              {t('onboarding.welcome.lookingNetwork', {
                defaultValue: 'Looking around your network',
              })}
            </>
          ) : (
            <Chip tone="ok">
              {t('onboarding.welcome.looked', {
                defaultValue: 'While you read this, SoulSync looked around',
              })}
            </Chip>
          )}
        </div>
        <div className={s.lookedGrid}>
          <div>
            <span>{t('onboarding.welcome.runningIn', { defaultValue: 'Running in' })}</span>
            <strong>
              {env
                ? env.docker
                  ? t('onboarding.welcome.docker', { defaultValue: 'Docker' })
                  : t('onboarding.welcome.ownFolder', { defaultValue: 'Its own folder' })
                : '…'}
            </strong>
          </div>
          <div>
            <span>{t('onboarding.welcome.mediaServer', { defaultValue: 'Media server' })}</span>
            <strong>
              {server
                ? t('onboarding.welcome.serverAt', {
                    defaultValue: '{{name}} at {{host}}',
                    name: SERVICE_NAMES[server] ?? server,
                    host: host(found[server]),
                  })
                : discovering
                  ? '…'
                  : t('onboarding.welcome.noneFound', { defaultValue: 'None found' })}
            </strong>
          </div>
          <div>
            <span>{t('onboarding.welcome.alsoFound', { defaultValue: 'Also found' })}</span>
            <strong>
              {others.length
                ? others.map((k) => SERVICE_NAMES[k] ?? k).join(', ')
                : discovering
                  ? '…'
                  : t('onboarding.welcome.nothingElse', { defaultValue: 'Nothing else' })}
            </strong>
          </div>
        </div>
      </section>
    </div>
  );
}
