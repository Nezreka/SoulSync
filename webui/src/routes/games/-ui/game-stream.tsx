import { useEffect, useState, type RefObject } from 'react';
import { appURL } from '@/platform/url-base';
import { joinGameWatch, leaveGameWatch } from '../-games.api';

// The muxer publishes complete two-second segments. Keep one segment of
// runway for the next download, including on browsers using native HLS.
export function catchUpGameStream(video: HTMLVideoElement) {
  if (video.paused || video.seeking || !video.buffered.length) return;
  const ranges = video.buffered;
  const last = ranges.length - 1;
  const end = ranges.end(last);
  if (end - video.currentTime > 3.5 && end - ranges.start(last) >= 2) {
    video.currentTime = end - 2;
  }
}

export function GameStream({
  sessionId,
  videoRef,
  videoClass,
  placeholderClass,
}: {
  sessionId: string;
  videoRef: RefObject<HTMLVideoElement | null>;
  videoClass: string;
  placeholderClass: string;
}) {
  const [error, setError] = useState('');
  const [blocked, setBlocked] = useState(false);
  const [attempt, retry] = useState(0);
  const [joinAttempt, retryJoin] = useState(0);
  const [url, setUrl] = useState('');

  useEffect(() => {
    let active = true;
    // The first join starts the muxer. Wait for it before requesting the playlist.
    void joinGameWatch(sessionId, 'desktop')
      .then(({ hls_url }) => {
        if (active) setUrl(hls_url);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : 'Could not join the stream.');
      });
    return () => {
      active = false;
      void leaveGameWatch(sessionId).catch(() => undefined);
    };
  }, [sessionId, joinAttempt]);

  useEffect(() => {
    const video = videoRef.current;
    if (!url || !video) return;
    let active = true;
    let player: import('hls.js').default | undefined;
    const start = async () => {
      const Hls = await import('hls.js').then((m) => m.default).catch(() => null);
      if (!active) return;
      const src = appURL(url);
      if (Hls?.isSupported()) {
        player = new Hls({
          lowLatencyMode: true,
          // Stay one complete segment behind live and seek forward after stalls.
          liveSyncDurationCount: 1,
          liveSyncOnStallIncrease: 0,
          liveMaxLatencyDurationCount: 2,
          maxLiveSyncPlaybackRate: 1.05,
        });
        player.on(Hls.Events.ERROR, (_, data) => {
          if (!active || !data.fatal) return;
          const code = data.response?.code;
          setError(
            code === 403
              ? 'Access to this stream was denied.'
              : 'Stream failed (' + data.details + (code ? ', HTTP ' + code : '') + ').',
          );
        });
        player.attachMedia(video);
        player.loadSource(src);
      } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
        video.src = src;
      } else {
        setError(
          'This browser cannot play live games. Try a current Chrome, Edge, Firefox or Safari.',
        );
        return;
      }
      try {
        await video.play();
      } catch (err) {
        if (!active) return;
        if ((err as { name?: string } | null)?.name === 'NotAllowedError') setBlocked(true);
        else setError((previous) => previous || 'Could not start playback.');
      }
    };
    void start().catch(() => {
      if (active) setError('Could not load the stream player.');
    });
    return () => {
      active = false;
      player?.destroy();
      video.removeAttribute('src');
    };
  }, [url, videoRef, attempt]);

  return (
    <>
      <video
        ref={videoRef}
        className={videoClass}
        playsInline
        controls
        style={!url || error || blocked ? { display: 'none' } : undefined}
        onPlaying={(event) => {
          setBlocked(false);
          catchUpGameStream(event.currentTarget);
        }}
        onTimeUpdate={(event) => catchUpGameStream(event.currentTarget)}
        onError={() => setError((previous) => previous || 'Video playback failed.')}
      />
      {error || blocked || !url ? (
        <div className={placeholderClass} role="status">
          {error ? (
            <>
              <span>{error}</span>
              <button
                type="button"
                onClick={() => {
                  if (!url) retryJoin((n) => n + 1);
                  setError('');
                  setBlocked(false);
                  retry((n) => n + 1);
                }}
              >
                Retry
              </button>
            </>
          ) : blocked ? (
            <button
              type="button"
              onClick={() => {
                setBlocked(false);
                void videoRef.current?.play().catch(() => setError('Could not start playback.'));
              }}
            >
              Play live game
            </button>
          ) : (
            'Joining live game…'
          )}
        </div>
      ) : null}
    </>
  );
}
