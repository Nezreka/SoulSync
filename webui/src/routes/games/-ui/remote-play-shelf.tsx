/**
 * Admin-only Remote Play shelf for paired PlayStation (PS5/PS4 via Chiaki) and
 * PC/Steam (Moonlight/Sunshine) hosts.
 *
 * Rendered on both the Games dashboard (/games) and the desktop player
 * (/player/games). Non-admin profiles never query or see paired host tiles
 * (spectators remain watch-only on live streams).
 */

import type { CSSProperties } from 'react';

import { useQuery } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';

import {
  type RemoteApp,
  type RemoteGameHost,
  fetchRemoteBridgeStatus,
  fetchRemoteHostApps,
  fetchRemoteHosts,
  startRemoteSession,
  wakeRemoteHost,
} from '@/features/settings/tabs/remote-bridge.api';
import { useMyPermissions } from '@/platform/shell/my-permissions';

import { CONSOLE_BRAND_RGB } from './console-logos';
import styles from './remote-play-shelf.module.css';

function browserSupportsWebRtcHevc(): boolean {
  try {
    const caps = RTCRtpReceiver.getCapabilities?.('video');
    return Boolean(
      caps?.codecs?.some((c) => {
        const mime = (c.mimeType || '').toLowerCase();
        return mime === 'video/h265' || mime === 'video/hevc';
      }),
    );
  } catch {
    return false;
  }
}

function hostConsoleLabel(host: RemoteGameHost): string {
  if (host.kind === 'chiaki') {
    const raw = typeof host.metadata?.host_type === 'string' ? host.metadata.host_type : 'PS5';
    return raw.toUpperCase() === 'PS4' ? 'PS4' : 'PS5';
  }
  return 'PC / Steam';
}

function PlayStationArtwork({ model }: { model: string }) {
  return (
    <div className={styles.artIcon}>
      <svg width="78" height="44" viewBox="0 0 78 44" fill="none" aria-hidden="true">
        <path
          d="M17 6C14 6 12 8.5 12 12V35C12 37.5 13.5 39 16 39H23L21 9C20.8 7.2 19.3 6 17 6Z"
          fill="currentColor"
          opacity="0.92"
        />
        <path
          d="M61 6C64 6 66 8.5 66 12V35C66 37.5 64.5 39 62 39H55L57 9C57.2 7.2 58.7 6 61 6Z"
          fill="currentColor"
          opacity="0.92"
        />
        <rect x="23" y="9" width="32" height="30" rx="3" fill="currentColor" opacity="0.22" />
        <line
          x1="24"
          y1="10"
          x2="24"
          y2="38"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
        />
        <line
          x1="54"
          y1="10"
          x2="54"
          y2="38"
          stroke="currentColor"
          strokeWidth="2"
          strokeLinecap="round"
        />
        <text
          x="39"
          y="28"
          textAnchor="middle"
          fill="currentColor"
          fontSize="11"
          fontWeight="800"
          letterSpacing="1.2"
          fontFamily="system-ui, sans-serif"
        >
          {model}
        </text>
      </svg>
      <span className={styles.artLabel}>Remote Play</span>
    </div>
  );
}

function PcHostArtwork({ name }: { name: string }) {
  return (
    <div className={styles.artIcon}>
      <svg width="64" height="42" viewBox="0 0 64 42" fill="none" aria-hidden="true">
        <rect
          x="6"
          y="5"
          width="52"
          height="30"
          rx="4"
          stroke="currentColor"
          strokeWidth="2.5"
          fill="currentColor"
          fillOpacity="0.14"
        />
        <path d="M22 39H42" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
        <path d="M32 35V39" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" />
        <polygon points="28,14 28,26 39,20" fill="currentColor" opacity="0.9" />
      </svg>
      <span className={styles.artLabel}>{name}</span>
    </div>
  );
}

export function RemotePlayShelf({ variant = 'dashboard' }: { variant?: 'dashboard' | 'player' }) {
  const { isAdmin } = useMyPermissions();
  const navigate = useNavigate();

  const [launchingId, setLaunchingId] = useState<string | null>(null);
  const [loadingAppsId, setLoadingAppsId] = useState<string | null>(null);
  const [appsByHost, setAppsByHost] = useState<Record<string, RemoteApp[]>>({});
  const [error, setError] = useState<string | null>(null);
  // a PS5 whose user signs in with a passcode: asked once, kept with the pairing
  const [pinFor, setPinFor] = useState<{ hostId: string; wrong: boolean; app?: RemoteApp } | null>(
    null,
  );
  const [pin, setPin] = useState('');

  const hostsQuery = useQuery({
    queryKey: ['games', 'remote', 'hosts'],
    queryFn: fetchRemoteHosts,
    enabled: isAdmin,
    retry: false,
    staleTime: 30_000,
  });

  const bridgeQuery = useQuery({
    queryKey: ['games', 'remote', 'bridge'],
    queryFn: fetchRemoteBridgeStatus,
    enabled: isAdmin,
    retry: false,
    staleTime: 60_000,
  });

  if (!isAdmin) return null;

  const pairedHosts = (hostsQuery.data?.hosts ?? []).filter((h) => h.paired);
  if (pairedHosts.length === 0) return null;

  const bridge = bridgeQuery.data ?? null;
  const chiakiCanStream = bridge ? Boolean(bridge.caps?.chiaki) : true;

  const onLoadApps = async (host: RemoteGameHost) => {
    setError(null);
    setLoadingAppsId(host.id);
    try {
      const res = await fetchRemoteHostApps(host.id);
      setAppsByHost((prev) => ({ ...prev, [host.id]: res.apps }));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : `Could not load apps from ${host.name}.`);
    } finally {
      setLoadingAppsId(null);
    }
  };

  const onLaunch = async (host: RemoteGameHost, app?: RemoteApp, loginPin?: string) => {
    setError(null);
    setLaunchingId(host.id);
    try {
      const preferHevc = Boolean(bridge?.caps?.hevc) && browserSupportsWebRtcHevc();
      const res = await startRemoteSession(host.id, {
        app_id: app?.id,
        app_title: app?.title,
        wake: true,
        prefer_hevc: preferHevc,
        ...(loginPin !== undefined ? { login_pin: loginPin } : {}),
      });
      const s = res.session;
      if (
        s.quit_reason_code === 'login_pin_required' ||
        s.quit_reason_code === 'login_pin_incorrect'
      ) {
        setPin('');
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
    } finally {
      setLaunchingId(null);
    }
  };

  const onWake = async (host: RemoteGameHost) => {
    setError(null);
    try {
      await wakeRemoteHost(host.id);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : `Could not wake ${host.name}.`);
    }
  };

  const content = (
    <>
      {error ? (
        <div className={styles.errorBanner} role="alert">
          {error}
        </div>
      ) : null}
      <div className={styles.grid}>
        {pairedHosts.map((host) => {
          const model = hostConsoleLabel(host);
          const isPlayStation = host.kind === 'chiaki';
          const canPlay = isPlayStation ? chiakiCanStream : true;
          const busy = launchingId === host.id;
          const apps = appsByHost[host.id] ?? [];
          const brandRgb = isPlayStation
            ? CONSOLE_BRAND_RGB[model.toLowerCase()]
            : CONSOLE_BRAND_RGB.ps2;

          return (
            <div key={host.id} className={styles.tile} data-remote-host={host.id}>
              <button
                type="button"
                data-nav
                className={styles.tileMain}
                disabled={busy || !canPlay}
                onClick={() => void onLaunch(host)}
                aria-label={`Play ${host.name}`}
              >
                <span className={styles.art} style={{ '--brand-rgb': brandRgb } as CSSProperties}>
                  <span className={styles.badge}>{model}</span>
                  {isPlayStation ? (
                    <PlayStationArtwork model={model} />
                  ) : (
                    <PcHostArtwork name={host.name} />
                  )}
                </span>
                <span className={styles.body}>
                  <span className={styles.title}>{host.name}</span>
                  <span className={styles.sub}>
                    {busy
                      ? 'Waking & connecting…'
                      : isPlayStation
                        ? canPlay
                          ? `${model} Remote Play · ${host.host}`
                          : 'Update remote bridge in Settings to stream'
                        : `Moonlight / Sunshine · ${host.host}`}
                  </span>
                </span>
              </button>

              <div className={styles.footer}>
                {canPlay ? (
                  <button
                    type="button"
                    data-nav
                    className={styles.btnPrimary}
                    disabled={busy}
                    onClick={() => void onLaunch(host)}
                  >
                    {busy ? 'Starting…' : 'Play'}
                  </button>
                ) : (
                  <button
                    type="button"
                    data-nav
                    className={styles.btnGhost}
                    onClick={() => void onWake(host)}
                  >
                    Wake
                  </button>
                )}
                {!isPlayStation ? (
                  <button
                    type="button"
                    data-nav
                    className={styles.btnGhost}
                    disabled={loadingAppsId === host.id || busy}
                    onClick={() => void onLoadApps(host)}
                  >
                    {loadingAppsId === host.id ? 'Loading…' : apps.length ? 'Refresh apps' : 'Apps'}
                  </button>
                ) : null}
              </div>

              {pinFor?.hostId === host.id ? (
                <form
                  className={styles.pinForm}
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (/^\d{4,8}$/.test(pin)) void onLaunch(host, pinFor.app, pin);
                  }}
                >
                  <label className={styles.pinLabel}>
                    {pinFor.wrong ? 'That passcode was wrong. Try again' : `${model} passcode`}
                    <input
                      className={styles.pinInput}
                      type="password"
                      inputMode="numeric"
                      autoComplete="off"
                      maxLength={8}
                      value={pin}
                      onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))}
                      autoFocus
                      data-nav
                    />
                  </label>
                  <span className={styles.pinHint}>
                    The digits you enter to sign in to your user on the console. Kept with the
                    pairing, so it's asked for once.
                  </span>
                  <div className={styles.footer}>
                    <button
                      type="submit"
                      data-nav
                      className={styles.btnPrimary}
                      disabled={busy || !/^\d{4,8}$/.test(pin)}
                    >
                      {busy ? 'Starting…' : 'Play'}
                    </button>
                    <button
                      type="button"
                      data-nav
                      className={styles.btnGhost}
                      onClick={() => setPinFor(null)}
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              ) : null}

              {apps.length > 0 ? (
                <div className={styles.appsList} aria-label={`${host.name} apps`}>
                  {apps.map((app) => (
                    <button
                      key={app.id}
                      type="button"
                      data-nav
                      className={styles.appChip}
                      disabled={busy}
                      onClick={() => void onLaunch(host, app)}
                    >
                      {app.title}
                    </button>
                  ))}
                </div>
              ) : null}
            </div>
          );
        })}
      </div>
    </>
  );

  if (variant === 'player') {
    return (
      <section className={styles.playerSection} aria-label="Remote play hosts" data-card="remote">
        <div className={styles.playerHead}>
          <h2 className={styles.playerTitle}>Remote play</h2>
          <span className={styles.playerSub}>
            Wake &amp; stream your paired PlayStation consoles and PCs
          </span>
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
          <span className="dash-rail-subtitle">
            Wake and stream directly from your paired PlayStation consoles and PCs.
          </span>
        </div>
      </div>
      {content}
    </article>
  );
}
