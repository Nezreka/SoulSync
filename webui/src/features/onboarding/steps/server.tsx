/**
 * Step: the media server. A server discovery found leads the page; Plex signs
 * in with its PIN flow (no token pasting), Jellyfin and Navidrome take their
 * address and key. Once connected, the libraries are listed with their sizes
 * so the user picks by name, not by guessing.
 */

import { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import type { LibraryInfo, ServerKind, ServerLibraries } from '../types';

import { checkPlexPin, listLibraries, probeService, startPlexPin } from '../api';
import { hasMusic, hasVideo, serverConfig, serverLabel } from '../plan';
import { useOnboarding } from '../store';
import { CheckIcon, cx, Field, s, Spinner, StepFrame } from '../ui';

const SERVERS: {
  id: Exclude<ServerKind, 'soulsync'>;
  name: string;
  tint: string;
  glyph: string;
}[] = [
  { id: 'plex', name: 'Plex', tint: '#e5a00d', glyph: 'P' },
  { id: 'jellyfin', name: 'Jellyfin', tint: '#a95ce0', glyph: 'J' },
  { id: 'navidrome', name: 'Navidrome', tint: '#4aa3df', glyph: 'N' },
  { id: 'music_assistant', name: 'Music Assistant', tint: '#1976d2', glyph: 'M' },
];

function LibraryPills({
  label,
  libs,
  value,
  onPick,
  unit,
}: {
  label: string;
  libs: LibraryInfo[];
  value: string | null;
  onPick: (title: string | null) => void;
  unit: string;
}) {
  if (!libs.length) return null;
  return (
    <div className={s.section} style={{ gap: 10 }}>
      <span className={s.label}>{label}</span>
      <div className={s.pills} role="radiogroup" aria-label={label}>
        {libs.map((lib) => {
          const on = value === lib.title;
          return (
            <button
              key={lib.id}
              type="button"
              className={s.pill}
              aria-pressed={on}
              onClick={() => onPick(on ? null : lib.title)}
            >
              <span className={s.tick}>
                <CheckIcon size={10} stroke={3.6} />
              </span>
              {lib.title}
              {lib.count != null ? (
                <span className={s.pillCount}>
                  {lib.count.toLocaleString()} {unit}
                </span>
              ) : null}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function PlexSignIn({ discoveredUrl }: { discoveredUrl?: string }) {
  const { t } = useTranslation();
  const update = useOnboarding((st) => st.update);
  const [pin, setPin] = useState<{ code: string; id: string } | null>(null);
  const [error, setError] = useState('');
  const [manual, setManual] = useState(false);
  const server = useOnboarding((st) => st.draft.server);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => () => window.clearInterval(timer.current), []);

  async function begin() {
    setError('');
    try {
      const started = await startPlexPin();
      if (!started.success)
        throw new Error(
          started.error ||
            t('onboarding.steps.server.plexNoAnswer', { defaultValue: "Plex didn't answer" }),
        );
      setPin({ code: started.code, id: started.request_id });
      window.open('https://plex.tv/link', 'plex-link', 'width=520,height=720');
      const deadline = Date.now() + 4 * 60 * 1000;
      timer.current = window.setInterval(async () => {
        if (Date.now() > deadline) {
          window.clearInterval(timer.current);
          setPin(null);
          setError(
            t('onboarding.steps.server.codeRanOut', {
              defaultValue: 'That code ran out. Try again.',
            }),
          );
          return;
        }
        try {
          const status = await checkPlexPin(started.request_id);
          if (status.expired)
            throw new Error(
              t('onboarding.steps.server.codeRanOut', {
                defaultValue: 'That code ran out. Try again.',
              }),
            );
          if (status.success && status.token) {
            window.clearInterval(timer.current);
            setPin(null);
            update((d) => {
              d.server.token = status.token ?? '';
              d.server.url = discoveredUrl || status.found_url || d.server.url;
            });
          }
        } catch (e) {
          window.clearInterval(timer.current);
          setPin(null);
          setError(
            e instanceof Error
              ? e.message
              : t('onboarding.steps.server.plexSignInFailed', {
                  defaultValue: 'Plex sign-in failed',
                }),
          );
        }
      }, 2000);
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : t('onboarding.steps.server.plexSignInFailed', {
              defaultValue: 'Plex sign-in failed',
            }),
      );
    }
  }

  if (manual) {
    return (
      <div className={s.grid2}>
        <Field
          id="ob-plex-url"
          label={t('onboarding.steps.server.plexAddress', { defaultValue: 'Plex address' })}
          placeholder="http://192.168.1.20:32400"
          value={server.url}
          onChange={(e) => update((d) => void (d.server.url = e.target.value))}
        />
        <Field
          id="ob-plex-token"
          label={t('onboarding.steps.server.plexToken', { defaultValue: 'Plex token' })}
          type="password"
          value={server.token}
          onChange={(e) => update((d) => void (d.server.token = e.target.value))}
        />
      </div>
    );
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {pin ? (
        <p className={s.note} style={{ color: '#a1a1aa' }}>
          {t('onboarding.steps.server.plexPinBefore', {
            defaultValue: 'A Plex window opened. Enter',
          })}{' '}
          <span className={s.code}>{pin.code}</span>{' '}
          {t('onboarding.steps.server.plexPinAfter', {
            defaultValue: 'at plex.tv/link and this finishes by itself.',
          })}
        </p>
      ) : (
        <div style={{ display: 'flex', gap: 14, alignItems: 'center', flexWrap: 'wrap' }}>
          <button
            type="button"
            className={s.primary}
            style={{ background: '#e5a00d', color: '#1a1305' }}
            onClick={begin}
          >
            {t('onboarding.steps.server.signInWithPlex', { defaultValue: 'Sign in with Plex' })}
          </button>
          <button type="button" className={s.quiet} onClick={() => setManual(true)}>
            {t('onboarding.steps.server.enterManual', {
              defaultValue: 'Enter an address and token instead',
            })}
          </button>
        </div>
      )}
      {pin ? (
        <Spinner
          label={t('onboarding.steps.server.waitingForPlex', { defaultValue: 'Waiting for Plex' })}
        />
      ) : null}
      {error ? (
        <p className={s.error} role="alert">
          {error}
        </p>
      ) : null}
    </div>
  );
}

export function ServerStep() {
  const { t } = useTranslation();
  const draft = useOnboarding((st) => st.draft);
  const found = useOnboarding((st) => st.found);
  const update = useOnboarding((st) => st.update);
  const server = draft.server;
  const [checking, setChecking] = useState(false);
  const [message, setMessage] = useState('');
  const [libs, setLibs] = useState<ServerLibraries | null>(null);
  const music = hasMusic(draft.purposes);
  const video = hasVideo(draft.purposes);

  // a discovered server is picked for the user on first visit
  useEffect(() => {
    if (server.kind) return;
    const first = SERVERS.find((x) => found[x.id]);
    if (first)
      update((d) => {
        d.server.kind = first.id;
        d.server.url = found[first.id];
      });
  }, [found, server.kind, update]);

  // connect as soon as plex hands back a token
  const plexReady = server.kind === 'plex' && !!server.token && !!server.url && !server.connected;
  useEffect(() => {
    if (plexReady) void connect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [plexReady]);

  // a reload lands here connected but without the list
  useEffect(() => {
    if (server.connected && !libs && server.kind && server.kind !== 'soulsync')
      void listLibraries(server.kind, serverConfig(server)).then(setLibs);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [server.connected, server.kind]);

  async function connect() {
    if (!server.kind || server.kind === 'soulsync') return;
    setChecking(true);
    setMessage('');
    const current = useOnboarding.getState().draft.server;
    const result = await probeService(current.kind as string, serverConfig(current));
    if (!result.ok) {
      setMessage(result.message);
      setChecking(false);
      return;
    }
    const list = await listLibraries(current.kind as string, serverConfig(current));
    setLibs(list);
    update((d) => {
      d.server.connected = true;
      d.server.serverName = String(result.detail?.server_name ?? '');
      d.server.libraryPaths = Object.fromEntries(
        [...list.music, ...list.movies, ...list.tv].map((lib) => [lib.title, lib.locations]),
      );
      d.server.musicLibrary ??= list.music[0]?.title ?? null;
      if (video) {
        d.server.moviesLibrary ??= list.movies[0]?.title ?? null;
        d.server.tvLibrary ??= list.tv[0]?.title ?? null;
      }
    });
    setChecking(false);
  }

  function pick(kind: ServerKind) {
    setLibs(null);
    setMessage('');
    update((d) => {
      d.server = {
        ...d.server,
        kind,
        url: kind === 'soulsync' ? '' : (found[kind] ?? ''),
        token: '',
        apiKey: '',
        username: '',
        password: '',
        serverName: '',
        connected: false,
        musicLibrary: null,
        moviesLibrary: null,
        tvLibrary: null,
        libraryPaths: {},
      };
    });
  }

  const featured = SERVERS.find((x) => x.id === server.kind);
  const others = SERVERS.filter((x) => x.id !== server.kind);
  const set = (fn: (srv: typeof server) => void) => update((d) => fn(d.server));

  return (
    <StepFrame
      step="server"
      title={t('onboarding.steps.server.title', { defaultValue: 'Where do you watch and listen?' })}
      lead={t('onboarding.steps.server.lead', {
        defaultValue:
          'SoulSync tells your server when new things land, and checks what you already own before it downloads anything.',
      })}
    >
      {featured ? (
        <section className={s.card}>
          <div className={s.cardRow}>
            <div className={s.logo} style={{ color: featured.tint }} aria-hidden="true">
              {featured.glyph}
            </div>
            <div className={s.grow}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <span className={s.strong}>{server.serverName || featured.name}</span>
                {found[featured.id] ? (
                  <span className={s.found}>
                    {t('onboarding.steps.server.foundNetwork', {
                      defaultValue: 'Found on your network',
                    })}
                  </span>
                ) : null}
              </div>
              <span className={s.sub}>
                {server.url ||
                  t('onboarding.steps.server.notFoundNearby', {
                    defaultValue: 'Not found nearby, enter its address',
                  })}
              </span>
            </div>
            {server.connected ? (
              <span className={s.connected}>
                <CheckIcon size={16} stroke={2.6} />
                {t('onboarding.steps.server.connected', { defaultValue: 'Connected' })}
              </span>
            ) : null}
          </div>

          {!server.connected ? (
            <div className={s.cardDivider}>
              {featured.id === 'plex' ? <PlexSignIn discoveredUrl={found.plex} /> : null}
              {featured.id === 'jellyfin' ? (
                <div className={s.grid2}>
                  <Field
                    id="ob-jf-url"
                    label={t('onboarding.steps.server.jellyfinAddress', {
                      defaultValue: 'Jellyfin address',
                    })}
                    placeholder="http://192.168.1.20:8096"
                    value={server.url}
                    onChange={(e) => set((x) => void (x.url = e.target.value))}
                  />
                  <Field
                    id="ob-jf-key"
                    label={t('onboarding.steps.server.apiKey', { defaultValue: 'API key' })}
                    type="password"
                    placeholder={t('onboarding.steps.server.jellyfinKeyHint', {
                      defaultValue: 'Dashboard, API Keys',
                    })}
                    value={server.apiKey}
                    onChange={(e) => set((x) => void (x.apiKey = e.target.value))}
                  />
                </div>
              ) : null}
              {featured.id === 'navidrome' ? (
                <div className={s.grid3}>
                  <Field
                    id="ob-nd-url"
                    label={t('onboarding.steps.server.navidromeAddress', {
                      defaultValue: 'Navidrome address',
                    })}
                    placeholder="http://192.168.1.20:4533"
                    value={server.url}
                    onChange={(e) => set((x) => void (x.url = e.target.value))}
                  />
                  <Field
                    id="ob-nd-user"
                    label={t('onboarding.steps.server.username', { defaultValue: 'Username' })}
                    value={server.username}
                    onChange={(e) => set((x) => void (x.username = e.target.value))}
                  />
                  <Field
                    id="ob-nd-pass"
                    label={t('onboarding.steps.server.password', { defaultValue: 'Password' })}
                    type="password"
                    value={server.password}
                    onChange={(e) => set((x) => void (x.password = e.target.value))}
                  />
                </div>
              ) : null}
              {featured.id === 'music_assistant' ? (
                <div className={s.grid2}>
                  <Field
                    id="ob-ma-url"
                    label={t('onboarding.steps.server.musicAssistantAddress', {
                      defaultValue: 'Music Assistant address',
                    })}
                    placeholder="http://192.168.1.20:8095"
                    value={server.url}
                    onChange={(e) => set((x) => void (x.url = e.target.value))}
                  />
                  <Field
                    id="ob-ma-token"
                    label={t('onboarding.steps.server.longLivedToken', {
                      defaultValue: 'Long-lived token',
                    })}
                    type="password"
                    placeholder={t('onboarding.steps.server.musicAssistantTokenHint', {
                      defaultValue: 'Settings, Users, create token',
                    })}
                    value={server.token}
                    onChange={(e) => set((x) => void (x.token = e.target.value))}
                  />
                </div>
              ) : null}
              {featured.id !== 'plex' || (server.url && server.token) ? (
                <div style={{ display: 'flex', alignItems: 'center', gap: 14, marginTop: 14 }}>
                  <button type="button" className={s.light} onClick={connect} disabled={checking}>
                    {checking ? <Spinner /> : null}
                    {t('onboarding.steps.server.connect', { defaultValue: 'Connect' })}
                  </button>
                  {message ? (
                    <span className={s.error} role="alert">
                      {message}
                    </span>
                  ) : null}
                </div>
              ) : message ? (
                <p className={s.error} role="alert">
                  {message}
                </p>
              ) : null}
            </div>
          ) : (
            <div className={cx(s.cardDivider, s.section)} style={{ gap: 18 }}>
              {!libs ? (
                <Spinner
                  label={t('onboarding.steps.server.readingLibraries', {
                    defaultValue: 'Reading libraries',
                  })}
                />
              ) : null}
              {libs && music ? (
                <LibraryPills
                  label={t('onboarding.steps.server.musicLibrary', {
                    defaultValue: 'Music library',
                  })}
                  libs={libs.music}
                  value={server.musicLibrary}
                  unit={
                    server.kind === 'plex' || server.kind === 'jellyfin'
                      ? t('onboarding.steps.server.unitAlbums', { defaultValue: 'albums' })
                      : ''
                  }
                  onPick={(title) => set((x) => void (x.musicLibrary = title))}
                />
              ) : null}
              {libs && video ? (
                <>
                  <LibraryPills
                    label={t('onboarding.steps.server.moviesLibrary', {
                      defaultValue: 'Movies library',
                    })}
                    libs={libs.movies}
                    value={server.moviesLibrary}
                    unit={t('onboarding.steps.server.unitFilms', { defaultValue: 'films' })}
                    onPick={(title) => set((x) => void (x.moviesLibrary = title))}
                  />
                  <LibraryPills
                    label={t('onboarding.steps.server.tvLibrary', { defaultValue: 'TV library' })}
                    libs={libs.tv}
                    value={server.tvLibrary}
                    unit={t('onboarding.steps.server.unitShows', { defaultValue: 'shows' })}
                    onPick={(title) => set((x) => void (x.tvLibrary = title))}
                  />
                </>
              ) : null}
              {libs && !libs.music.length && !libs.movies.length && !libs.tv.length ? (
                <p className={s.note}>
                  {t('onboarding.steps.server.noLibraries', {
                    defaultValue: 'No libraries came back. You can pick them later in Settings.',
                  })}
                </p>
              ) : null}
            </div>
          )}
        </section>
      ) : null}

      <section className={s.section}>
        <span className={s.label} style={{ color: '#a1a1aa' }}>
          {featured
            ? t('onboarding.steps.server.orElse', { defaultValue: 'Or use something else' })
            : t('onboarding.steps.server.pickServer', { defaultValue: 'Pick your server' })}
        </span>
        <div
          className={s.grid3}
          role="radiogroup"
          aria-label={t('onboarding.steps.server.mediaServerAria', {
            defaultValue: 'Media server',
          })}
        >
          {others.map((x) => (
            <button
              key={x.id}
              type="button"
              className={s.option}
              role="radio"
              aria-checked={false}
              onClick={() => pick(x.id)}
            >
              <span className={s.optionTitle}>{x.name}</span>
              <span className={s.optionDesc}>
                {found[x.id]
                  ? t('onboarding.steps.server.foundAt', {
                      defaultValue: 'Found at {{url}}',
                      url: found[x.id] ?? '',
                    })
                  : t('onboarding.steps.server.notFoundEnter', {
                      defaultValue: 'Not found nearby. Enter its address',
                    })}
              </span>
            </button>
          ))}
          <button
            type="button"
            className={s.option}
            role="radio"
            aria-checked={server.kind === 'soulsync'}
            onClick={() => pick('soulsync')}
          >
            <span className={s.optionHead}>
              <span className={s.optionTitle}>
                {t('onboarding.steps.server.noServer', { defaultValue: 'No server' })}
              </span>
              <span className={s.radio} aria-hidden="true" />
            </span>
            <span className={s.optionDesc}>
              {t('onboarding.steps.server.noServerDesc', {
                defaultValue: 'SoulSync keeps the library and plays it in the browser',
              })}
            </span>
          </button>
        </div>
        {server.kind === 'soulsync' ? (
          <p className={s.note}>
            {t('onboarding.steps.server.noServerNote', {
              defaultValue:
                'Good choice to start with. You can add {{server}}, Jellyfin or Navidrome any time.',
              server: serverLabel('plex'),
            })}
          </p>
        ) : null}
      </section>
    </StepFrame>
  );
}
