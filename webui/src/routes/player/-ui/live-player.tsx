/**
 * Live TV player overlay: tunes a shared HLS channel via /api/live/tune,
 * plays the sliding time-shift HLS stream, sends periodic heartbeats,
 * offers Jump to Live and 1-click DVR Record, and cleanly releases the tuner
 * via /api/live/leave when closed.
 */

import { useEffect, useRef, useState } from 'react';

import { appURL } from '@/platform/url-base';

import {
  fetchLiveDiagnostics,
  heartbeatLiveChannel,
  leaveLiveChannel,
  scheduleDvrRecording,
  tuneLiveChannel,
  type LiveChannel,
  type LiveDiagnostics,
} from '../-lib/live';

export function LivePlayerModal({
  channel,
  programTitle,
  programStartTs,
  programEndTs,
  onClose,
}: {
  channel: LiveChannel;
  programTitle?: string;
  programStartTs?: number;
  programEndTs?: number;
  onClose: () => void;
}) {
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [status, setStatus] = useState<'tuning' | 'playing' | 'error'>('tuning');
  const [error, setError] = useState<string | null>(null);
  const [viewers, setViewers] = useState(1);
  const [bufferS, setBufferS] = useState(0);
  const [recState, setRecState] = useState<'idle' | 'saving' | 'done' | 'error'>('idle');

  // a retry runs the tune again from the error panel (#2668)
  const [attempt, setAttempt] = useState(0);
  // the stream's numbers, the relay's and the browser's, kept apart (#2674)
  const [statsOpen, setStatsOpen] = useState(false);
  const [relayStats, setRelayStats] = useState<LiveDiagnostics | null>(null);
  const [clientStats, setClientStats] = useState<ClientStats | null>(null);
  const hlsRef = useRef<HlsLike | null>(null);
  useEffect(() => {
    if (!statsOpen) return;
    let live = true;
    const tick = () => {
      void fetchLiveDiagnostics(channel.id).then((d) => live && setRelayStats(d));
      const v = videoRef.current;
      if (v) setClientStats(readClientStats(v, hlsRef.current));
    };
    tick();
    const t = window.setInterval(tick, 3000);
    return () => {
      live = false;
      window.clearInterval(t);
    };
  }, [statsOpen, channel.id]);

  useEffect(() => {
    let cancelled = false;
    let hbTimer: number | undefined;
    let hlsInstance: { destroy: () => void } | null = null;

    async function start() {
      setStatus('tuning');
      setError(null);
      try {
        const res = await tuneLiveChannel(channel.id);
        if (cancelled) return;
        if (!res.success || !res.session?.playlist_url) {
          setStatus('error');
          setError(liveErrorText(res.message || res.error));
          return;
        }
        setViewers(res.session.viewers ?? 1);
        const src = appURL(res.session.playlist_url);
        const video = videoRef.current;
        if (video) {
          const fail = (text: string) => {
            if (cancelled) return;
            setStatus('error');
            setError(text);
          };
          hlsInstance = await attachLive(video, src, fail, res.session.client_buffer_seconds);
          hlsRef.current = hlsInstance as HlsLike | null;
          if (cancelled) {
            hlsInstance?.destroy();
            return;
          }
        }
        setStatus('playing');
        hbTimer = window.setInterval(() => {
          void heartbeatLiveChannel(channel.id)
            .then((hb) => {
              if (!cancelled && hb.session) {
                if (typeof hb.session.viewers === 'number') setViewers(hb.session.viewers);
                if (typeof hb.session.timeshift_seconds === 'number') {
                  setBufferS(hb.session.timeshift_seconds);
                }
              }
            })
            .catch(() => {});
        }, 15_000);
      } catch (err) {
        if (!cancelled) {
          setStatus('error');
          setError(liveErrorText(err instanceof Error ? err.message : ''));
        }
      }
    }

    void start();
    return () => {
      cancelled = true;
      if (hbTimer) window.clearInterval(hbTimer);
      hlsInstance?.destroy();
      void leaveLiveChannel(channel.id);
    };
  }, [channel.id, attempt]);

  const jumpToLive = () => {
    const v = videoRef.current;
    if (v && v.seekable && v.seekable.length > 0) {
      v.currentTime = v.seekable.end(v.seekable.length - 1);
      void v.play().catch(() => {});
    }
  };

  const recordNow = async () => {
    setRecState('saving');
    const nowS = Math.floor(Date.now() / 1000);
    const res = await scheduleDvrRecording({
      channel_id: channel.id,
      title: programTitle || channel.display_name,
      start_ts: programStartTs ?? nowS,
      end_ts: programEndTs ?? nowS + 3600,
    }).catch(() => ({ success: false }));
    setRecState(res.success ? 'done' : 'error');
  };

  return (
    <div
      role="dialog"
      aria-label={`Live TV: ${channel.display_name}`}
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 90,
        background: 'rgba(6, 9, 14, 0.92)',
        display: 'flex',
        flexDirection: 'column',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 20,
      }}
    >
      <div
        style={{ width: '100%', maxWidth: 1080, display: 'flex', flexDirection: 'column', gap: 12 }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
          <span
            style={{
              background: '#dc2626',
              color: '#fff',
              fontSize: 11,
              fontWeight: 700,
              letterSpacing: '0.06em',
              padding: '3px 8px',
              borderRadius: 999,
            }}
          >
            LIVE
          </span>
          <strong style={{ fontSize: 16 }}>
            {channel.guide_number ? `${channel.guide_number} · ` : ''}
            {channel.display_name}
          </strong>
          {programTitle ? (
            <span style={{ opacity: 0.78, fontSize: 14 }}>{programTitle}</span>
          ) : null}
          <span style={{ marginLeft: 'auto', fontSize: 12, opacity: 0.7 }}>
            {status === 'playing' ? `${viewers} ${viewers === 1 ? 'viewer' : 'viewers'}` : ''}
            {status === 'playing' && bufferS >= 60
              ? ` · ${Math.floor(bufferS / 60)}m to rewind`
              : ''}
          </span>
          <button type="button" className="dlc-btn" onClick={jumpToLive}>
            Jump to Live
          </button>
          <button
            type="button"
            className="dlc-btn"
            aria-pressed={statsOpen}
            onClick={() => setStatsOpen((o) => !o)}
          >
            Stats
          </button>
          <button
            type="button"
            className="dlc-btn"
            disabled={recState === 'saving' || recState === 'done'}
            onClick={() => void recordNow()}
          >
            {recState === 'done' ? 'Scheduled' : recState === 'saving' ? 'Scheduling…' : 'Record'}
          </button>
          <button type="button" className="dlc-btn" onClick={onClose}>
            Close
          </button>
        </div>

        {statsOpen ? <StatsPanel relay={relayStats} client={clientStats} /> : null}

        <div
          style={{
            position: 'relative',
            width: '100%',
            aspectRatio: '16 / 9',
            background: '#000',
            borderRadius: 12,
            overflow: 'hidden',
          }}
        >
          <video
            ref={videoRef}
            controls
            playsInline
            style={{ width: '100%', height: '100%', objectFit: 'contain' }}
          />
          {status === 'tuning' ? (
            <div
              style={{
                position: 'absolute',
                inset: 0,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                background: 'rgba(0,0,0,0.65)',
                color: '#fff',
                fontSize: 14,
              }}
            >
              Tuning {channel.display_name}…
            </div>
          ) : null}
          {status === 'error' ? (
            <div
              style={{
                position: 'absolute',
                inset: 0,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                background: 'rgba(0,0,0,0.8)',
                color: '#fca5a5',
                fontSize: 14,
                padding: 20,
                textAlign: 'center',
              }}
            >
              <div
                style={{ display: 'flex', flexDirection: 'column', gap: 12, alignItems: 'center' }}
              >
                <span>{error}</span>
                <span style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    className="dlc-btn"
                    onClick={() => setAttempt((n) => n + 1)}
                  >
                    Retry
                  </button>
                  <button type="button" className="dlc-btn" onClick={onClose}>
                    Close
                  </button>
                </span>
              </div>
            </div>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/** a short message for the overlay: an html error page or a stack is never
 *  shown, the server log keeps those (#2668) */
export function liveErrorText(raw: string | null | undefined): string {
  const text = String(raw ?? '').trim();
  if (!text || /<[a-z!][\s\S]*>/i.test(text) || text.length > 240) {
    return 'The channel could not be started. Try again, or check the server log.';
  }
  if (text === 'relay_failed') return 'The channel couldn’t start on the server.';
  if (text === 'stream_failed') return 'The channel’s stream didn’t start.';
  return text;
}

type HlsLike = {
  latency?: number;
  bandwidthEstimate?: number;
  loadSource: (u: string) => void;
  attachMedia: (el: HTMLVideoElement) => void;
  startLoad: () => void;
  recoverMediaError: () => void;
  on: (
    event: string,
    cb: (event: string, data: { fatal?: boolean; type?: string }) => void,
  ) => void;
  destroy: () => void;
};

/**
 * plays a live playlist: hls.js where the browser has media source (Chrome,
 * Firefox, Edge), the browser's own HLS only where hls.js can't run (iOS
 * Safari). Firefox has no native HLS, so setting the src alone could never
 * play there (#2665). hls.js keeps asking for the playlist while the relay
 * starts (#2666), and picks the stream back up after a stall or a network
 * error instead of freezing (#2667).
 */
async function attachLive(
  video: HTMLVideoElement,
  src: string,
  fail: (text: string) => void,
  bufferSeconds = 30,
): Promise<{ destroy: () => void } | null> {
  let Hls: (typeof import('hls.js'))['default'] | null = null;
  try {
    Hls = (await import('hls.js')).default;
  } catch {
    Hls = null;
  }
  if (Hls && Hls.isSupported()) {
    const hls = new Hls({
      liveSyncDurationCount: 3,
      liveMaxLatencyDurationCount: 10,
      maxBufferLength: Math.max(5, bufferSeconds),
      backBufferLength: 90,
      manifestLoadingMaxRetry: 12,
      manifestLoadingRetryDelay: 1000,
      levelLoadingMaxRetry: 8,
      fragLoadingMaxRetry: 8,
    }) as unknown as HlsLike;
    let mediaRecoveries = 0;
    hls.on(Hls.Events.ERROR, (_event, data) => {
      if (!data?.fatal) return;
      if (data.type === Hls?.ErrorTypes.NETWORK_ERROR) {
        hls.startLoad();
      } else if (data.type === Hls?.ErrorTypes.MEDIA_ERROR && mediaRecoveries < 3) {
        mediaRecoveries += 1;
        hls.recoverMediaError();
      } else {
        fail('The stream stopped playing. Try again.');
      }
    });
    hls.loadSource(src);
    hls.attachMedia(video);
    void video.play().catch(() => {});
    return hls;
  }
  if (video.canPlayType('application/vnd.apple.mpegurl')) {
    video.src = src;
    void video.play().catch(() => {});
    return null;
  }
  fail('This browser can’t play live TV. Try a current Chrome, Firefox, Edge or Safari.');
  return null;
}

interface ClientStats {
  /** seconds read ahead of what plays */
  bufferAhead: number;
  /** seconds behind the live edge */
  behindLive: number | null;
  dropped: number;
  frames: number;
  /** what hls.js measures the link at, kbps */
  linkKbps: number | null;
}

function readClientStats(v: HTMLVideoElement, hls: HlsLike | null): ClientStats {
  let ahead = 0;
  for (let i = 0; i < v.buffered.length; i++) {
    if (v.buffered.start(i) <= v.currentTime && v.buffered.end(i) >= v.currentTime) {
      ahead = v.buffered.end(i) - v.currentTime;
    }
  }
  const q = typeof v.getVideoPlaybackQuality === 'function' ? v.getVideoPlaybackQuality() : null;
  const edge = v.seekable.length ? v.seekable.end(v.seekable.length - 1) - v.currentTime : null;
  return {
    bufferAhead: ahead,
    behindLive: hls?.latency ?? edge,
    dropped: q?.droppedVideoFrames ?? 0,
    frames: q?.totalVideoFrames ?? 0,
    linkKbps: hls?.bandwidthEstimate ? Math.round(hls.bandwidthEstimate / 1000) : null,
  };
}

/** the stream's numbers (#2674): the relay's on the server, this browser's,
 *  and timeshift, each under its own heading so one isn't read as another */
function StatsPanel({
  relay,
  client,
}: {
  relay: LiveDiagnostics | null;
  client: ClientStats | null;
}) {
  const row = (k: string, v: string) => (
    <div key={k} style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
      <span style={{ opacity: 0.7 }}>{k}</span>
      <span style={{ textAlign: 'right' }}>{v}</span>
    </div>
  );
  const box = {
    flex: '1 1 240px',
    display: 'flex',
    flexDirection: 'column' as const,
    gap: 4,
    padding: '10px 12px',
    borderRadius: 10,
    background: 'rgba(255,255,255,0.05)',
    fontSize: 12.5,
  };
  return (
    <div
      role="region"
      aria-label="Stream stats"
      style={{ display: 'flex', flexWrap: 'wrap', gap: 10 }}
    >
      <div style={box}>
        <strong>Relay on the server</strong>
        {relay ? (
          <>
            {row('Status', relay.running ? 'running' : `stopped (${relay.exit_code ?? '?'})`)}
            {row(
              'Mode',
              relay.transcode ? `converting with ${relay.encoder ?? 'CPU'}` : 'direct (remux)',
            )}
            {row('Source video', relay.source.video ?? 'not reported yet')}
            {row('Source audio', relay.source.audio ?? 'not reported yet')}
            {row('Bitrate', relay.bitrate_kbps != null ? `${relay.bitrate_kbps} kbps` : '…')}
            {row(
              'Newest segment',
              relay.newest_segment_age != null ? `${relay.newest_segment_age}s ago` : '…',
            )}
            {relay.source.errors.length
              ? row('Last problem', relay.source.errors.at(-1) ?? '')
              : null}
          </>
        ) : (
          row('Status', 'not reached')
        )}
      </div>
      <div style={box}>
        <strong>This browser</strong>
        {client ? (
          <>
            {row('Buffered ahead', `${client.bufferAhead.toFixed(1)}s`)}
            {row(
              'Behind live',
              client.behindLive != null ? `${client.behindLive.toFixed(1)}s` : '…',
            )}
            {row('Dropped frames', `${client.dropped} of ${client.frames}`)}
            {row('Link', client.linkKbps != null ? `${client.linkKbps} kbps` : '…')}
          </>
        ) : (
          row('Buffered ahead', '…')
        )}
      </div>
      <div style={box}>
        <strong>Timeshift</strong>
        {relay
          ? row(
              'Can rewind',
              `${Math.floor(relay.timeshift_seconds / 60)}m of ${Math.floor(relay.timeshift_max_seconds / 60)}m`,
            )
          : row('Can rewind', '…')}
      </div>
    </div>
  );
}
