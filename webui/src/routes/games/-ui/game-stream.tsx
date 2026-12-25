import { useEffect, useRef, useState, type RefObject } from 'react';

import { appURL } from '@/platform/url-base';

import { joinGameWatch, leaveGameWatch, signalGameWatcher } from '../-games.api';
import { setStereoOffer } from './stream-offer';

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

const MAX_TRIES = 3;

export function GameStream({
  sessionId,
  videoRef,
  videoClass,
  placeholderClass,
  buttonClass,
}: {
  sessionId: string;
  videoRef: RefObject<HTMLVideoElement | null>;
  videoClass: string;
  placeholderClass: string;
  buttonClass: string;
}) {
  const [error, setError] = useState('');
  const [blocked, setBlocked] = useState(false);
  const [attempt, retry] = useState(0);
  const [joinAttempt, retryJoin] = useState(0);
  const [url, setUrl] = useState('');
  const [live, setLive] = useState(false);
  const tries = useRef(0);

  useEffect(() => {
    let active = true;
    const video = videoRef.current;
    if (!video) return;
    const token = Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) =>
      b.toString(16).padStart(2, '0'),
    ).join('');
    let pc: RTCPeerConnection | undefined;
    let deadline: number | undefined;
    let keepAlive: number | undefined;
    let fallback = false;
    let joining: Promise<unknown> = Promise.resolve();
    const join = (rtc?: boolean) => {
      const asked = joinGameWatch(sessionId, 'desktop', rtc);
      joining = asked.catch(() => undefined);
      return asked;
    };
    const close = () => {
      clearTimeout(deadline);
      clearInterval(keepAlive);
      if (!pc) return;
      pc.close();
      pc = undefined;
      video.srcObject = null;
      void signalGameWatcher(sessionId, token, 'close').catch(() => undefined);
    };
    const useHls = async (why?: unknown) => {
      if (!active || fallback) return;
      fallback = true;
      close();
      setLive(false);
      setBlocked(false);
      try {
        const result = await join();
        if (!active) return;
        if (result.hls_url) setUrl(result.hls_url);
        // a PC or PlayStation stream has no second way in: it said "Joining
        // live game…" for good, whatever had gone wrong
        else setError(typeof why === 'string' && why ? why : 'The live stream stopped.');
      } catch (err) {
        if (active) setError(err instanceof Error ? err.message : 'Could not join the stream.');
      }
    };
    const start = async () => {
      if (typeof RTCPeerConnection === 'undefined') return useHls();
      const result = await join(true);
      if (!active) return;
      if (!result.watch_ice) {
        setUrl(result.hls_url);
        return;
      }
      const peer = (pc = new RTCPeerConnection({ iceServers: result.watch_ice }));
      deadline = window.setTimeout(() => void useHls(), 10000);
      const stream = new MediaStream();
      peer.onconnectionstatechange = () => {
        if (peer.connectionState === 'failed') void useHls();
      };
      peer.ontrack = ({ track }) => {
        if (!active || fallback) return;
        stream.addTrack(track);
        track.onended = () => void useHls();
        if (track.kind !== 'video') return;
        track.onunmute = () => clearTimeout(deadline);
        video.srcObject = stream;
        setLive(true);
        void video.play().catch((err) => {
          if (!active || fallback) return;
          if (err?.name === 'NotAllowedError') setBlocked(true);
          else void useHls();
        });
      };
      // No data channel. Gather initial candidates into the offer and trickle
      // any late relay/srflx candidates to /watch/rtc so WAN/TURN peers connect
      // reliably instead of falling back to HLS prematurely.
      let offerSnapshotted = false;
      let offerAccepted = false;
      const pendingIce: Array<{ candidate: string; sdpMid?: string | null }> = [];
      const sendIce = (ice: { candidate: string; sdpMid?: string | null }) => {
        if (!active || fallback) return;
        void signalGameWatcher(sessionId, token, 'ice', undefined, ice).catch(() => undefined);
      };
      peer.onicecandidate = (event) => {
        if (!active || fallback || !event.candidate?.candidate || !offerSnapshotted) return;
        const entry = { candidate: event.candidate.candidate, sdpMid: event.candidate.sdpMid };
        if (offerAccepted) sendIce(entry);
        else pendingIce.push(entry);
      };
      for (const kind of ['video', 'audio']) peer.addTransceiver(kind, { direction: 'recvonly' });
      await setStereoOffer(peer);
      if (peer.iceGatheringState !== 'complete') {
        await new Promise<void>((resolve) => {
          const timer = window.setTimeout(resolve, 1800);
          peer.onicegatheringstatechange = () => {
            if (peer.iceGatheringState === 'complete') {
              clearTimeout(timer);
              resolve();
            }
          };
        });
      }
      if (!active || fallback) return;
      offerSnapshotted = true;
      const answer = await signalGameWatcher(sessionId, token, 'offer', peer.localDescription?.sdp);
      if (!active || fallback) return;
      if (!answer.ok || !answer.sdp) return useHls(answer.error);
      await peer.setRemoteDescription({ type: 'answer', sdp: answer.sdp });
      if (!active || fallback) return;
      offerAccepted = true;
      for (const entry of pendingIce.splice(0)) sendIce(entry);
      keepAlive = window.setInterval(async () => {
        try {
          if (!(await signalGameWatcher(sessionId, token, 'renew')).ok) await useHls();
        } catch {
          await useHls();
        }
      }, 10000);
    };
    void start().catch(useHls);
    return () => {
      active = false;
      close();
      // after the join, or the server has a viewer who left before they came
      void joining.then(() => leaveGameWatch(sessionId)).catch(() => undefined);
    };
  }, [sessionId, joinAttempt, videoRef]);

  useEffect(() => {
    const video = videoRef.current;
    if (!url || !video) return;
    let active = true;
    let player: import('hls.js').default | undefined;
    let again: number | undefined;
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
          if (data.response?.code === 403) {
            setError('Access to this stream was denied.');
          } else if (tries.current < MAX_TRIES) {
            // a hiccup: it comes back by itself, a few times
            again = window.setTimeout(() => retry((n) => n + 1), 1000 * 2 ** tries.current++);
          } else {
            setError('The stream was lost. The game may have ended.');
          }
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
      clearTimeout(again);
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
        style={(!live && !url) || error || blocked ? { display: 'none' } : undefined}
        onPlaying={(event) => {
          setBlocked(false);
          tries.current = 0;
          catchUpGameStream(event.currentTarget);
        }}
        onTimeUpdate={(event) => catchUpGameStream(event.currentTarget)}
        onError={() => setError((previous) => previous || 'Video playback failed.')}
      />
      {error || blocked || (!url && !live) ? (
        <div className={placeholderClass} role="status">
          {error ? (
            <>
              <span>{error}</span>
              <button
                type="button"
                className={buttonClass}
                onClick={() => {
                  tries.current = 0;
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
              className={buttonClass}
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
