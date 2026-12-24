/**
 * Remote play: the PS5, PS4 and PCs this person may play, on the Games
 * dashboard (/games) and in the desktop player (/player/games). Admins, and
 * whoever an admin shared one with; nobody else sees the shelf at all.
 */

import type { CSSProperties } from 'react';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import clsx from 'clsx';
import { Suspense, lazy, useState } from 'react';

import {
  type HostStarting,
  type HostState,
  type PlayHost,
  type RemoteApp,
  appArtURL,
  endRemoteSession,
  fetchHostStarting,
  fetchHostStates,
  fetchPlayHosts,
  fetchRemoteHostApps,
  startRemoteSession,
} from '@/features/settings/tabs/remote-bridge.api';
import { HostPhoto } from '@/features/settings/tabs/remote-host-photo';

import { CONSOLE_BRAND_RGB } from './console-logos';
import styles from './remote-play-shelf.module.css';
import { screenRate } from './screen-rate';
import { streamAsk } from './stream-ask';

const AccessDialog = lazy(() => import('@/features/settings/tabs/remote-access-dialog'));

/** what a start that takes a while is waiting for */
export function startingLine(host: PlayHost, now?: HostStarting): string {
  if (now?.stage === 'waking')
    return host.model === 'PC' ? 'Waking it. Can take a minute' : 'Waking it. Can take 30 seconds';
  if (now?.stage === 'letting_go') return 'It’s still closing the last stream…';
  // the first start after an update or a restart, on a drive that's busy
  if (now?.stage === 'loading') return 'SoulSync is busy. Getting it ready…';
  // Sunshine and Apollo try out every way to encode after a screen or driver changed
  if (now?.stage === 'opening' && now.for_s >= 3)
    return 'Testing its graphics card, just this once…';
  return 'Connecting…';
}

function since(at: string): string {
  const min = Math.floor((Date.now() - Date.parse(at)) / 60_000);
  if (!(min >= 1)) return 'just started';
  return min < 60 ? `${min} min` : `${Math.floor(min / 60)} h ${min % 60} min`;
}

/** one line on what it's doing, and how lively its dot is */
function status(host: PlayHost, state?: HostState): [string, 'on' | 'rest' | 'off' | 'busy'] {
  if (host.playing)
    return [
      (host.playing.me ? 'You’re playing' : `${host.playing.by || 'Someone'} is playing`) +
        ` · ${since(host.playing.since)}`,
      'busy',
    ];
  if (!host.can_play) return ['Needs a bridge update in Settings', 'off'];
  if (!state) return ['', 'off'];
  if (state.state === 'awake') return [state.running ? `On · ${state.running}` : 'Ready', 'on'];
  if (state.state === 'standby') return ['Rest mode · wakes when you play', 'rest'];
  return [host.model === 'PC' ? 'Asleep or off · Play tries to wake it' : 'Not answering', 'off'];
}

/** a PC's own cover for a game; the name stands in when it has none */
function Cover({ hostId, app }: { hostId: string; app: RemoteApp }) {
  const [ok, setOk] = useState(true);
  return ok ? (
    <img src={appArtURL(hostId, app.id)} alt="" loading="lazy" onError={() => setOk(false)} />
  ) : (
    <span className={styles.noCover}>{app.title}</span>
  );
}

type Launch = (app?: RemoteApp, more?: { login_pin?: string; take_over?: boolean }) => void;

function HostTile({
  host,
  state,
  busy,
  starting,
  manage,
  pin,
  onLaunch,
  onStop,
  onManage,
  onPinCancel,
}: {
  host: PlayHost;
  state?: HostState;
  busy: boolean;
  starting?: HostStarting;
  /** the cog and Stop: admins */
  manage: boolean;
  pin: { wrong: boolean; app?: RemoteApp } | null;
  onLaunch: Launch;
  onStop: () => void;
  onManage?: () => void;
  onPinCancel: () => void;
}) {
  const [digits, setDigits] = useState('');
  const [open, setOpen] = useState(false);
  const pc = host.model === 'PC';
  const theirs = Boolean(host.playing && !host.playing.me);
  // asked only of a PC that's on: a sleeping one would hold the page up
  const apps = useQuery({
    queryKey: ['games', 'remote', 'apps', host.id],
    queryFn: () => fetchRemoteHostApps(host.id),
    enabled: pc && host.can_play && state?.state === 'awake',
    retry: false,
    staleTime: 300_000,
  });
  // what's running on it now comes first, and is the cover on top
  const games = [...(apps.data?.apps ?? [])].sort(
    (a, b) => Number(b.title === state?.running) - Number(a.title === state?.running),
  );
  const [line, tone] = status(host, state);
  const can = host.can_play && !busy && (!theirs || manage);
  const label = busy ? 'Starting…' : theirs ? 'Take over' : 'Play';
  return (
    <article
      className={clsx(styles.tile, open && games.length > 0 && styles.tileOpen)}
      data-remote-host={host.id}
      style={
        {
          '--brand-rgb': CONSOLE_BRAND_RGB[pc ? 'xbox' : host.model.toLowerCase()],
        } as CSSProperties
      }
    >
      <button
        type="button"
        data-nav
        className={styles.hero}
        disabled={!can}
        onClick={() => onLaunch(undefined, theirs ? { take_over: true } : undefined)}
        aria-label={`${theirs ? 'Take over' : 'Play'} ${host.name}`}
      >
        {pc && games.length ? (
          <span className={styles.covers}>
            {games.slice(0, 3).map((app) => (
              <Cover key={app.id} hostId={host.id} app={app} />
            ))}
          </span>
        ) : (
          <HostPhoto model={host.model} className={styles.photo} />
        )}
        <span className={styles.words}>
          <span className={styles.model}>{pc ? 'PC' : host.model}</span>
          <span className={styles.title}>{host.name}</span>
          <span className={styles.status} data-tone={tone}>
            {busy ? startingLine(host, starting) : line}
          </span>
          {host.account ? <span className={styles.account}>as {host.account}</span> : null}
        </span>
      </button>

      <div className={styles.footer}>
        <button
          type="button"
          data-nav
          className={styles.btnPrimary}
          disabled={!can}
          onClick={() => onLaunch(undefined, theirs ? { take_over: true } : undefined)}
        >
          {theirs && !manage ? 'In use' : label}
        </button>
        {games.length ? (
          <button
            type="button"
            data-nav
            className={styles.btnGhost}
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {open ? 'Hide games' : `Games · ${games.length}`}
          </button>
        ) : null}
        {host.playing?.session_id ? (
          <button type="button" data-nav className={styles.btnGhost} onClick={onStop}>
            Stop
          </button>
        ) : null}
        {onManage ? (
          <button
            type="button"
            data-nav
            className={styles.cog}
            aria-label={`Who can play ${host.name}`}
            title="Who can play"
            onClick={onManage}
          >
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path
                fill="currentColor"
                d="M19.4 13a7.6 7.6 0 0 0 0-2l2.1-1.6-2-3.5-2.5 1a7.4 7.4 0 0 0-1.7-1L15 3.3h-4l-.4 2.6a7.4 7.4 0 0 0-1.7 1l-2.5-1-2 3.5L6.6 11a7.6 7.6 0 0 0 0 2l-2.2 1.6 2 3.5 2.5-1c.5.4 1.1.7 1.7 1l.4 2.6h4l.4-2.6a7.4 7.4 0 0 0 1.7-1l2.5 1 2-3.5zM13 15.5a3.5 3.5 0 1 1 0-7 3.5 3.5 0 0 1 0 7z"
              />
            </svg>
          </button>
        ) : null}
      </div>

      {pin ? (
        <form
          className={styles.pinForm}
          onSubmit={(e) => {
            e.preventDefault();
            if (/^\d{4,8}$/.test(digits)) {
              onLaunch(pin.app, { login_pin: digits });
              setDigits('');
            }
          }}
        >
          <label className={styles.pinLabel}>
            {pin.wrong ? 'That passcode was wrong. Try again' : `${host.model} passcode`}
            <input
              className={styles.pinInput}
              type="password"
              inputMode="numeric"
              autoComplete="off"
              maxLength={8}
              value={digits}
              onChange={(e) => setDigits(e.target.value.replace(/\D/g, ''))}
              autoFocus
              data-nav
            />
          </label>
          <span className={styles.pinHint}>
            The digits you enter to sign in to your user on the console. Kept with the pairing, so
            it’s asked for once.
          </span>
          <div className={styles.pinActions}>
            <button
              type="submit"
              data-nav
              className={styles.btnPrimary}
              disabled={busy || !/^\d{4,8}$/.test(digits)}
            >
              {busy ? 'Starting…' : 'Play'}
            </button>
            <button type="button" data-nav className={styles.btnGhost} onClick={onPinCancel}>
              Cancel
            </button>
          </div>
        </form>
      ) : null}

      {open && games.length ? (
        <div className={styles.games} role="group" aria-label={`Games on ${host.name}`}>
          {games.map((app) => (
            <button
              key={app.id}
              type="button"
              data-nav
              disabled={!can}
              title={app.title}
              aria-label={app.title}
              onClick={() => onLaunch(app, theirs ? { take_over: true } : undefined)}
            >
              <Cover hostId={host.id} app={app} />
              <span>{app.title}</span>
            </button>
          ))}
        </div>
      ) : null}
    </article>
  );
}

export function RemotePlayShelf({ variant = 'dashboard' }: { variant?: 'dashboard' | 'player' }) {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [launchingId, setLaunchingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [managing, setManaging] = useState<PlayHost | null>(null);
  // a PS5 whose user signs in with a passcode: asked once, kept with the pairing
  const [pinFor, setPinFor] = useState<{ hostId: string; wrong: boolean; app?: RemoteApp } | null>(
    null,
  );

  const hostsQuery = useQuery({
    queryKey: ['games', 'remote', 'player'],
    queryFn: fetchPlayHosts,
    retry: false,
    staleTime: 15_000,
    refetchInterval: 30_000,
  });
  const hosts = hostsQuery.data?.hosts ?? [];
  const statesQuery = useQuery({
    queryKey: ['games', 'remote', 'state'],
    queryFn: fetchHostStates,
    enabled: hosts.length > 0,
    retry: false,
    refetchInterval: 20_000,
  });
  const startingQuery = useQuery({
    queryKey: ['games', 'remote', 'starting', launchingId],
    queryFn: () => fetchHostStarting(launchingId!),
    enabled: launchingId !== null,
    retry: false,
    refetchInterval: 700,
    gcTime: 0,
  });
  if (hosts.length === 0) return null;
  const manage = Boolean(hostsQuery.data?.can_manage);
  const refresh = () => void client.invalidateQueries({ queryKey: ['games', 'remote'] });

  const launch = async (host: PlayHost, ...[app, more]: Parameters<Launch>) => {
    setError(null);
    setLaunchingId(host.id);
    try {
      // a PC sends as many frames as this screen shows (as far as Settings allows)
      const fps = host.kind === 'moonlight' ? await screenRate() : undefined;
      const res = await startRemoteSession(host.id, {
        fps,
        app_id: app?.id,
        app_title: app?.title,
        wake: true,
        ...streamAsk({ hevc: Boolean(hostsQuery.data?.hevc), pc: host.kind === 'moonlight' }),
        ...more,
      });
      const s = res.session;
      if (
        s.quit_reason_code === 'login_pin_required' ||
        s.quit_reason_code === 'login_pin_incorrect'
      ) {
        setPinFor({ hostId: host.id, wrong: s.quit_reason_code === 'login_pin_incorrect', app });
        return;
      }
      setPinFor(null);
      if (!s.native_bridge && (s.unavailable_reason || s.quit_reason)) {
        setError(s.quit_reason || s.unavailable_reason || `Could not start ${host.name}.`);
        return;
      }
      // the player plays it on its own game page, like any game; the manager on its
      if (variant === 'player')
        void navigate({
          to: '/player/games/play/$gameId',
          params: { gameId: 'remote' },
          search: { session: s.session_id },
        });
      else void navigate({ to: '/games/play/$sessionId', params: { sessionId: s.session_id } });
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : `Could not start ${host.name}.`);
      refresh(); // someone may have started playing since
    } finally {
      setLaunchingId(null);
    }
  };
  const stop = (host: PlayHost) => {
    if (!host.playing?.session_id) return;
    setError(null);
    endRemoteSession(host.playing.session_id)
      .catch((e: unknown) => setError(e instanceof Error ? e.message : 'Could not stop it.'))
      .finally(refresh);
  };

  const content = (
    <>
      {error ? (
        <div className={styles.errorBanner} role="alert">
          {error}
        </div>
      ) : null}
      <div className={styles.grid}>
        {hosts.map((host) => (
          <HostTile
            key={host.id}
            host={host}
            state={statesQuery.data?.states[host.id]}
            busy={launchingId === host.id}
            starting={startingQuery.data}
            manage={manage}
            pin={pinFor?.hostId === host.id ? pinFor : null}
            onLaunch={(...args) => void launch(host, ...args)}
            onStop={() => stop(host)}
            // set up with a mouse, on the dashboard: the player is for playing
            onManage={manage && variant === 'dashboard' ? () => setManaging(host) : undefined}
            onPinCancel={() => setPinFor(null)}
          />
        ))}
      </div>
      {managing ? (
        <Suspense fallback={null}>
          <AccessDialog
            host={{
              id: managing.id,
              kind: managing.kind,
              name: managing.name,
              metadata: { host_type: managing.model },
            }}
            onClose={() => {
              setManaging(null);
              refresh();
            }}
          />
        </Suspense>
      ) : null}
    </>
  );

  if (variant === 'player') {
    return (
      <section className={styles.playerSection} aria-label="Remote play" data-card="remote">
        <div className={styles.playerHead}>
          <h2 className={styles.playerTitle}>Remote play</h2>
        </div>
        {content}
      </section>
    );
  }
  return (
    <article className="dash-card dash-card--rail" data-card="remote">
      <div className="dash-rail-head">
        <div className="dash-rail-titleblock">
          <h2 className="dash-rail-title">Remote play</h2>
          <span className="dash-rail-subtitle">Your consoles and PCs, played from here.</span>
        </div>
      </div>
      {content}
    </article>
  );
}
