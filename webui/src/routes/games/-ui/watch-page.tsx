/**
 * Buffered LL-HLS Spectator View (/games/watch/$sessionId — P4).
 *
 * Consumes the remuxed single-encode fMP4/LL-HLS stream (no direct input),
 * attaching native HLS (Safari) or `window.Hls` (hls.js — identical to
 * SoulSync's Live TV player), shows session chat + quick actions, and offers
 * Request Control / Join Co-op when permitted and supported by IGDB player count.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import {
  fetchGameChat,
  fetchGameSession,
  joinGameCoop,
  joinGameWatch,
  leaveGameWatch,
  openGameHelp,
  postGameChat,
} from '../-games.api';
import styles from './games.module.css';

interface HlsConstructor {
  isSupported: () => boolean;
  new (opts?: Record<string, unknown>): {
    loadSource: (u: string) => void;
    attachMedia: (el: HTMLVideoElement) => void;
    destroy: () => void;
  };
}

export function GamesWatchPage({ sessionId }: { sessionId: string }) {
  const queryClient = useQueryClient();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [chatInput, setChatInput] = useState('');
  const [hlsAttached, setHlsAttached] = useState(false);

  const sessionQuery = useQuery({
    queryKey: ['games', 'session', sessionId],
    queryFn: () => fetchGameSession(sessionId),
    refetchInterval: 4000,
  });
  const chatQuery = useQuery({
    queryKey: ['games', 'session', sessionId, 'chat'],
    queryFn: () => fetchGameChat(sessionId),
    refetchInterval: 4000,
  });

  // Register as watcher on mount (activates lazy Opus->AAC remux on server) & leave on unmount.
  useEffect(() => {
    void joinGameWatch(sessionId, 'desktop').catch(() => undefined);
    return () => {
      void leaveGameWatch(sessionId).catch(() => undefined);
    };
  }, [sessionId]);

  // Attach live fMP4/LL-HLS stream to <video> using SoulSync's Live TV HLS pattern.
  const hlsUrl = sessionQuery.data?.session.hls_url;
  useEffect(() => {
    const video = videoRef.current;
    if (!video || !hlsUrl) return;

    const src = appURL(hlsUrl);
    let hlsInstance: { destroy: () => void } | null = null;
    const HlsCtor = (window as Window & { Hls?: HlsConstructor }).Hls;

    if (
      typeof video.canPlayType === 'function' &&
      video.canPlayType('application/vnd.apple.mpegurl')
    ) {
      video.src = src;
      setHlsAttached(true);
      void video.play?.().catch(() => {});
    } else if (HlsCtor?.isSupported()) {
      const hls = new HlsCtor({
        lowLatencyMode: true,
        liveSyncDurationCount: 2,
      });
      hls.loadSource(src);
      hls.attachMedia(video);
      hlsInstance = hls;
      setHlsAttached(true);
      void video.play?.().catch(() => {});
    }

    return () => {
      hlsInstance?.destroy();
    };
  }, [hlsUrl]);

  const jumpToLive = () => {
    const v = videoRef.current;
    if (v && v.seekable && v.seekable.length > 0) {
      v.currentTime = v.seekable.end(v.seekable.length - 1);
      void v.play?.().catch(() => {});
    }
  };

  const requestControl = useMutation({
    mutationFn: () => openGameHelp(sessionId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      window.showToast?.('Control requested — waiting for preflight.', 'info');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'Cannot request control.', 'error'),
  });

  const joinCoop = useMutation({
    mutationFn: () => joinGameCoop(sessionId),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      window.showToast?.(`Joined as P${res.slot}!`, 'success');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'Cannot join co-op.', 'error'),
  });

  const sendChat = useMutation({
    mutationFn: ({ body, kind }: { body: string; kind?: string }) =>
      postGameChat(sessionId, body, kind),
    onSuccess: () => {
      setChatInput('');
      void queryClient.invalidateQueries({ queryKey: ['games', 'session', sessionId, 'chat'] });
    },
  });

  if (sessionQuery.isPending) {
    return (
      <PageFrame>
        <Skeleton style={{ height: 320, borderRadius: 14 }} />
      </PageFrame>
    );
  }

  const sess = sessionQuery.data?.session;
  if (!sess) {
    return (
      <PageFrame>
        <PageHeader title="Stream ended" />
        <p className={styles.empty}>
          This session is no longer live. <Link to="/games">Back to Games</Link>
        </p>
      </PageFrame>
    );
  }

  const messages = chatQuery.data?.messages ?? [];

  return (
    <PageFrame>
      <PageHeader
        title={`Watching: ${sess.game_name}`}
        subtitle={`${sess.system_code.toUpperCase()} · ${sess.viewer_count} watching · Buffered LL-HLS`}
        actions={
          <div className={styles.actionRow}>
            <Badge tone="neutral">Spectating</Badge>
            <button className={styles.buttonPlain} type="button" onClick={jumpToLive}>
              Jump to live
            </button>
            <button
              className={styles.buttonPlain}
              type="button"
              onClick={() => requestControl.mutate()}
            >
              Request control
            </button>
            {sess.coop_available ? (
              <button className={styles.button} type="button" onClick={() => joinCoop.mutate()}>
                Join Co-op
              </button>
            ) : null}
          </div>
        }
      />

      <div className={styles.playerLayout}>
        <div className={styles.viewportWrap} data-games-watch-viewport>
          <video
            ref={videoRef}
            className={styles.viewportVideo}
            autoPlay
            playsInline
            controls
            hidden={!hlsAttached}
          />
          {!hlsAttached ? (
            <div className={styles.viewportPlaceholder}>
              <strong>LL-HLS Spectator Stream (Watch-Only)</strong>
              <span>Source: {sess.hls_url}</span>
              <span>Remuxed H.264 video · AAC watcher audio (zero extra video encode)</span>
            </div>
          ) : null}
        </div>
        <aside className={styles.sidePanel}>
          <section className={styles.panelCard}>
            <strong>Session chat</strong>
            <ul className={styles.chatList}>
              {messages.map((m) => (
                <li key={m.id} className={styles.chatRow}>
                  <b>P{m.profile_id}:</b> {m.body}
                </li>
              ))}
            </ul>
            <form
              className={styles.actionRow}
              onSubmit={(event) => {
                event.preventDefault();
                if (chatInput.trim()) sendChat.mutate({ body: chatInput.trim() });
              }}
            >
              <input
                className={styles.searchInput}
                type="text"
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                placeholder="Chat with the player…"
                aria-label="Spectator chat message"
              />
              <button className={styles.button} type="submit">
                Send
              </button>
            </form>
          </section>
        </aside>
      </div>
    </PageFrame>
  );
}
