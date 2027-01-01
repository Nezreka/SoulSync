/**
 * Step: the catalogue every track is looked up in, and the accounts worth
 * bringing. Each account is one row with one action; its fields only open
 * when asked for.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { Catalogue } from '../types';

import { probeService } from '../api';
import { useOnboarding } from '../store';
import { CheckIcon, Field, Option, s, Spinner, StepFrame } from '../ui';

type AccountId = 'spotify' | 'listenbrainz' | 'lastfm';

function SpotifyFields() {
  const { t } = useTranslation();
  const spotify = useOnboarding((st) => st.draft.spotify);
  const update = useOnboarding((st) => st.update);
  return (
    <>
      <p className={s.note}>
        {t('onboarding.steps.metadata.spotifyNote', {
          defaultValue:
            'Create an app at developer.spotify.com/dashboard and add the redirect address http://127.0.0.1:8888/callback. You sign in to Spotify after setup.',
        })}
      </p>
      <div className={s.grid2}>
        <Field
          id="ob-sp-id"
          label={t('onboarding.steps.metadata.clientId', { defaultValue: 'Client ID' })}
          value={spotify.clientId}
          onChange={(e) => update((d) => void (d.spotify.clientId = e.target.value.trim()))}
        />
        <Field
          id="ob-sp-secret"
          label={t('onboarding.steps.metadata.clientSecret', { defaultValue: 'Client secret' })}
          type="password"
          value={spotify.clientSecret}
          onChange={(e) => update((d) => void (d.spotify.clientSecret = e.target.value.trim()))}
        />
      </div>
    </>
  );
}

function ListenBrainzFields({ onLinked }: { onLinked: () => void }) {
  const { t } = useTranslation();
  const lb = useOnboarding((st) => st.draft.listenbrainz);
  const update = useOnboarding((st) => st.update);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  async function check() {
    setBusy(true);
    setError('');
    const r = await probeService('listenbrainz', { token: lb.token });
    setBusy(false);
    if (r.ok) {
      const user =
        typeof r.detail?.user === 'string'
          ? r.detail.user
          : t('onboarding.steps.metadata.yourAccount', { defaultValue: 'your account' });
      update((d) => void (d.listenbrainz.user = user));
      onLinked();
    } else setError(r.message);
  }

  return (
    <>
      <div className={s.inputRow}>
        <Field
          id="ob-lb-token"
          label={t('onboarding.steps.metadata.listenbrainzToken', {
            defaultValue: 'User token, from listenbrainz.org/settings',
          })}
          type="password"
          value={lb.token}
          onChange={(e) => update((d) => void (d.listenbrainz.token = e.target.value.trim()))}
        />
        <button type="button" className={s.light} onClick={check} disabled={busy || !lb.token}>
          {busy ? <Spinner /> : null}
          {t('onboarding.steps.metadata.check', { defaultValue: 'Check' })}
        </button>
      </div>
      {error ? (
        <p className={s.error} role="alert">
          {error}
        </p>
      ) : null}
    </>
  );
}

function LastfmFields() {
  const { t } = useTranslation();
  const lastfm = useOnboarding((st) => st.draft.lastfm);
  const update = useOnboarding((st) => st.update);
  return (
    <>
      <p className={s.note}>
        {t('onboarding.steps.metadata.lastfmNote', {
          defaultValue:
            'Get an API key at last.fm/api/account/create. Scrobbling is switched on later in Settings.',
        })}
      </p>
      <div className={s.grid2}>
        <Field
          id="ob-lf-user"
          label={t('onboarding.steps.metadata.lastfmUsername', {
            defaultValue: 'Last.fm username',
          })}
          value={lastfm.username}
          onChange={(e) => update((d) => void (d.lastfm.username = e.target.value.trim()))}
        />
        <Field
          id="ob-lf-key"
          label={t('onboarding.steps.metadata.apiKey', { defaultValue: 'API key' })}
          type="password"
          value={lastfm.apiKey}
          onChange={(e) => update((d) => void (d.lastfm.apiKey = e.target.value.trim()))}
        />
      </div>
    </>
  );
}

export function MetadataStep() {
  const { t } = useTranslation();
  const draft = useOnboarding((st) => st.draft);
  const update = useOnboarding((st) => st.update);
  const [open, setOpen] = useState<AccountId | null>(
    draft.catalogue === 'spotify' ? 'spotify' : null,
  );

  const catalogues: { id: Catalogue; name: string; desc: string }[] = [
    {
      id: 'deezer',
      name: 'Deezer',
      desc: t('onboarding.steps.metadata.catalogues.deezer', {
        defaultValue: 'Recommended. No key needed, great artwork.',
      }),
    },
    {
      id: 'itunes',
      name: 'Apple Music',
      desc: t('onboarding.steps.metadata.catalogues.itunes', {
        defaultValue: 'No key needed. Strong on classical and soundtracks.',
      }),
    },
    {
      id: 'spotify',
      name: 'Spotify',
      desc: t('onboarding.steps.metadata.catalogues.spotify', {
        defaultValue: 'Needs a free developer app. Best for playlists.',
      }),
    },
  ];

  const linked: Record<AccountId, boolean> = {
    spotify: !!(draft.spotify.clientId && draft.spotify.clientSecret),
    listenbrainz: !!draft.listenbrainz.user,
    lastfm: !!(draft.lastfm.apiKey && draft.lastfm.username),
  };
  const accounts: { id: AccountId; name: string; desc: string; tint: string; action: string }[] = [
    {
      id: 'spotify',
      name: 'Spotify',
      desc: t('onboarding.steps.metadata.accounts.spotify.desc', {
        defaultValue: 'Your playlists and Discover Weekly.',
      }),
      tint: '#1db954',
      action: t('onboarding.steps.metadata.accounts.spotify.action', {
        defaultValue: 'Add app keys',
      }),
    },
    {
      id: 'listenbrainz',
      name: 'ListenBrainz',
      desc: t('onboarding.steps.metadata.accounts.listenbrainz.desc', {
        defaultValue: 'Scrobbles and weekly recommendations.',
      }),
      tint: '#eb743b',
      action: t('onboarding.steps.metadata.accounts.listenbrainz.action', {
        defaultValue: 'Add token',
      }),
    },
    {
      id: 'lastfm',
      name: 'Last.fm',
      desc: t('onboarding.steps.metadata.accounts.lastfm.desc', {
        defaultValue: 'Listening history import and radio.',
      }),
      tint: '#d51007',
      action: t('onboarding.steps.metadata.accounts.lastfm.action', { defaultValue: 'Add key' }),
    },
  ];

  return (
    <StepFrame
      step="metadata"
      title={t('onboarding.steps.metadata.title', {
        defaultValue: 'Names, covers and your accounts',
      })}
      lead={t('onboarding.steps.metadata.lead', {
        defaultValue:
          'SoulSync looks up every track in a music catalogue so titles, track numbers and artwork come out right.',
      })}
    >
      <section className={s.section}>
        <h2 className={s.h2}>
          {t('onboarding.steps.metadata.mainCatalogue', { defaultValue: 'Main catalogue' })}
        </h2>
        <div
          className={s.grid3}
          role="radiogroup"
          aria-label={t('onboarding.steps.metadata.mainCatalogue', {
            defaultValue: 'Main catalogue',
          })}
        >
          {catalogues.map((c) => (
            <Option
              key={c.id}
              title={c.name}
              desc={c.desc}
              checked={draft.catalogue === c.id}
              onSelect={() => {
                update((d) => void (d.catalogue = c.id));
                if (c.id === 'spotify' && !linked.spotify) setOpen('spotify');
              }}
            />
          ))}
        </div>
      </section>

      <section className={s.section}>
        <div className={s.sectionHead}>
          <h2 className={s.h2}>
            {t('onboarding.steps.metadata.bringAccounts', { defaultValue: 'Bring your accounts' })}
          </h2>
          <span className={s.sub}>
            {t('onboarding.steps.metadata.optional', {
              defaultValue: 'Optional. Each profile can link its own later.',
            })}
          </span>
        </div>
        <div className={s.list}>
          {accounts.map((a) => (
            <div key={a.id} className={`${s.listRow} ${s.stack}`}>
              <div className={s.cardRow}>
                <span
                  className={s.logo}
                  style={{
                    width: 36,
                    height: 36,
                    fontSize: 15,
                    borderRadius: 10,
                    background: a.tint,
                    color: '#09090b',
                  }}
                  aria-hidden="true"
                >
                  {a.name.charAt(0)}
                </span>
                <div className={s.grow} style={{ gap: 3 }}>
                  <span style={{ fontSize: 15, fontWeight: 500 }}>{a.name}</span>
                  <span className={s.sub}>
                    {a.id === 'listenbrainz' && draft.listenbrainz.user
                      ? t('onboarding.steps.metadata.linkedAs', {
                          defaultValue: 'Linked as {{user}}',
                          user: draft.listenbrainz.user,
                        })
                      : a.desc}
                  </span>
                </div>
                {linked[a.id] && open !== a.id ? (
                  <span className={s.connected} style={{ fontSize: 13 }}>
                    <CheckIcon size={14} stroke={2.6} />
                    {t('onboarding.steps.metadata.added', { defaultValue: 'Added' })}
                  </span>
                ) : (
                  <button
                    type="button"
                    className={s.secondary}
                    aria-expanded={open === a.id}
                    onClick={() => setOpen(open === a.id ? null : a.id)}
                  >
                    {open === a.id
                      ? t('onboarding.steps.metadata.done', { defaultValue: 'Done' })
                      : a.action}
                  </button>
                )}
              </div>
              {open === a.id ? (
                <div className={s.section} style={{ paddingLeft: 52 }}>
                  {a.id === 'spotify' ? <SpotifyFields /> : null}
                  {a.id === 'listenbrainz' ? (
                    <ListenBrainzFields onLinked={() => setOpen(null)} />
                  ) : null}
                  {a.id === 'lastfm' ? <LastfmFields /> : null}
                </div>
              ) : null}
            </div>
          ))}
        </div>
      </section>
    </StepFrame>
  );
}
