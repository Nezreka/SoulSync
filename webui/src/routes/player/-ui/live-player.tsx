/**
 * Live TV player overlay: tunes a shared HLS channel via /api/live/tune,
 * plays the sliding time-shift HLS stream, sends periodic heartbeats,
 * offers Jump to Live and 1-click DVR Record, and cleanly releases the tuner
 * via /api/live/leave when closed.
 */

import { useEffect, useRef, useState } from 'react';

import { appURL } from '@/platform/url-base';

import { shape } from '../-engine/browser';
import {
  convertLiveChannel,
  fetchLiveDiagnostics,
  heartbeatLiveChannel,
  LIVE_CLIENT_HEADER,
  leaveLiveChannel,
  liveClientId,
  scheduleDvrRecording,
  tuneLiveChannel,
  type LiveChannel,
  type LiveDiagnostics,
} from '../-lib/live';
import { stationLogo } from '../-lib/live-guide';
import { EVEN_CHOICES } from './playback/controls';
import { useLivePresence } from './playback/presence';
import { getEngine, usePlayer } from './playback/use-player';

/** seconds of sound with no picture before the player asks for a conversion */
const NO_PICTURE_SECONDS = 6;

/** what to say when the server can't (or won't again) convert a channel the
 *  browser shows no picture for */
export function noPictureText(reason: string | undefined): string | null {
  if (reason === 'no_video') return null; // radio: sound is all there is
  if (reason === 'always_copy') {
    return 'This channel’s picture can’t play in this browser, and Live TV is set to always copy video. An admin can set Video to Auto.';
  }
  return 'This channel’s picture can’t play in this browser. The sound keeps playing; the Stats show what the channel sends.';
}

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
  // sound with no picture (#2697): the server was asked to convert, once
  const convertAsked = useRef<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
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
    let pictureTimer: number | undefined;
    let hlsInstance: { destroy: () => void } | null = null;
    // closing or flipping channel mid-tune drops the wait (#2699); the
    // cleanup's leave lets the server go of it
    const aborter = new AbortController();

    // sound but no picture (#2697): a video channel the browser decodes no
    // frames of. ask the server to convert it once; then say so plainly
    function watchPicture() {
      let since: number | null = null;
      pictureTimer = window.setInterval(() => {
        const v = videoRef.current;
        if (cancelled || !v) return;
        if (v.videoWidth > 0) {
          window.clearInterval(pictureTimer);
          return;
        }
        if (v.paused || v.readyState < 2) return;
        since ??= v.currentTime;
        if (v.currentTime - since < NO_PICTURE_SECONDS) return;
        window.clearInterval(pictureTimer);
        if (convertAsked.current === channel.id) {
          setNotice(noPictureText('already'));
          return;
        }
        convertAsked.current = channel.id;
        void convertLiveChannel(channel.id, aborter.signal)
          .then((res) => {
            if (cancelled) return;
            if (res.converted) setAttempt((n) => n + 1);
            else setNotice(noPictureText(res.reason));
          })
          .catch(() => {
            if (!cancelled) setNotice(noPictureText(undefined));
          });
      }, 1000);
    }

    async function start() {
      setStatus('tuning');
      setError(null);
      setNotice(null);
      try {
        const res = await tuneLiveChannel(channel.id, aborter.signal);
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
        watchPicture();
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
      aborter.abort();
      if (hbTimer) window.clearInterval(hbTimer);
      if (pictureTimer) window.clearInterval(pictureTimer);
      hlsInstance?.destroy();
      void leaveLiveChannel(channel.id);
    };
  }, [channel.id, attempt]);

  // the server hears what's on from the first picture, and while it tunes again
  const [seen, setSeen] = useState(false);
  useEffect(() => {
    if (status === 'playing') setSeen(true);
    if (status === 'error') setSeen(false);
  }, [status]);
  useLivePresence(
    seen,
    () => {
      const number = Number(channel.guide_number);
      return {
        item_id: channel.id,
        position: Math.round(videoRef.current?.currentTime || 0),
        duration: null,
        playing: !videoRef.current?.paused,
        channel: {
          id: channel.id,
          name: channel.display_name,
          number: Number.isInteger(number) && number > 0 ? number : null,
        },
        meta: {
          title: programTitle || channel.display_name,
          artwork: stationLogo(channel.logo) ?? undefined,
        },
      };
    },
    onClose,
  );

  // a show and its adverts at one loudness, and voices over the rest
  const sound = usePlayer().filmSound;
  useEffect(() => {
    const v = videoRef.current;
    if (!v || status !== 'playing') return;
    const now = () => void shape(v, sound, now);
    getEngine().settleEven(v.currentSrc || v.src);
    now();
    // one that began before the page had a click
    v.addEventListener('playing', now);
    return () => v.removeEventListener('playing', now);
  }, [sound, status]);
  const evenAt = EVEN_CHOICES.findIndex((c) => c.key === sound.even);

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
            title={EVEN_CHOICES[evenAt].detail}
            onClick={() =>
              getEngine().setFilmSound({
                even: EVEN_CHOICES[(evenAt + 1) % EVEN_CHOICES.length].key,
              })
            }
          >
            Even sound: {EVEN_CHOICES[evenAt].label}
          </button>
          <button
            type="button"
            className="dlc-btn"
            onClick={() => getEngine().setFilmSound({ voices: !sound.voices })}
          >
            Clear voices: {sound.voices ? 'On' : 'Off'}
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
          {status === 'playing' && notice ? (
            <div
              role="status"
              style={{
                position: 'absolute',
                left: 12,
                right: 12,
                top: 12,
                padding: '10px 12px',
                borderRadius: 10,
                background: 'rgba(0,0,0,0.78)',
                color: '#fde68a',
                fontSize: 13,
                textAlign: 'center',
              }}
            >
              {notice}
            </div>
          ) : null}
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
      // the segment fetches say which tab they are, like the tune did (#2699)
      xhrSetup: (xhr: XMLHttpRequest) => xhr.setRequestHeader(LIVE_CLIENT_HEADER, liveClientId()),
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
              relay.transcode
                ? `converting with ${relay.encoder ?? 'CPU'}${relay.deinterlace ? ', deinterlacing' : ''}`
                : 'direct (remux)',
            )}
            {relay.reason ? row('Why', relay.reason) : null}
            {relay.limits && Object.keys(relay.limits).length
              ? row(
                  'CPU settings',
                  [
                    relay.limits.cpu_preset,
                    relay.limits.max_height ? `up to ${relay.limits.max_height}p` : '',
                    relay.limits.max_fps ? `up to ${relay.limits.max_fps} fps` : '',
                  ]
                    .filter(Boolean)
                    .join(', '),
                )
              : null}
            {relay.speed != null
              ? row(
                  'Encoding speed',
                  `${relay.speed.toFixed(2)}x${relay.falling_behind ? ' (falling behind live)' : ''}`,
                )
              : null}
            {row('Viewers', String(relay.viewers))}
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
