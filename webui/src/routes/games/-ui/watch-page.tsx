/**
 * Live Spectator View (/games/watch/$sessionId — P4).
 *
 * Uses receive-only WebRTC with HLS fallback,
 * shows session chat + quick actions, and offers
 * Request Control / Join Co-op when permitted and supported by IGDB player count.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useRef, useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';
import { GameStream } from '@/routes/games/-ui/game-stream';

import {
  fetchGameChat,
  fetchProfileNames,
  fetchWatchedSession,
  joinGameCoop,
  openGameHelp,
  takeGameControl,
  postGameChat,
} from '../-games.api';
import styles from './games.module.css';

export function GamesWatchPage({ sessionId }: { sessionId: string }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const play = (gameId: number, slot: number) =>
    void navigate({
      to: '/player/games/play/$gameId',
      params: { gameId: String(gameId) },
      search: { session: sessionId, slot },
    });
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const [chatInput, setChatInput] = useState('');

  const sessionQuery = useQuery({
    queryKey: ['games', 'session', sessionId],
    queryFn: () => fetchWatchedSession(sessionId),
    refetchInterval: 4000,
  });
  const chatQuery = useQuery({
    queryKey: ['games', 'session', sessionId, 'chat'],
    queryFn: () => fetchGameChat(sessionId),
    refetchInterval: 4000,
  });

  const namesQuery = useQuery({
    queryKey: ['games', 'profile-names'],
    queryFn: fetchProfileNames,
    staleTime: 60_000,
  });

  const jumpToLive = () => {
    const v = videoRef.current;
    if (v && v.seekable && v.seekable.length > 0) {
      v.currentTime = v.seekable.end(v.seekable.length - 1);
      void v.play?.().catch(() => {});
    }
  };

  const requestControl = useMutation({
    mutationFn: async () => {
      if (sessionQuery.data?.session.handoff_state === 'HELP_OPEN') {
        return takeGameControl(
          sessionId,
          Array.from(navigator.getGamepads?.() ?? []).some((p) => p?.connected),
        );
      }
      await openGameHelp(sessionId);
      return null;
    },
    onSuccess: (res) => {
      if (res?.accepted) return play(res.session.game_id, 1);
      void queryClient.invalidateQueries({
        queryKey: ['games', 'session', sessionId],
      });
      window.showToast?.('Control requested — waiting for preflight.', 'info');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'Cannot request control.', 'error'),
  });

  const joinCoop = useMutation({
    mutationFn: () => joinGameCoop(sessionId),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({
        queryKey: ['games', 'session', sessionId],
      });
      play(res.session.game_id, res.slot);
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'Cannot join co-op.', 'error'),
  });

  const sendChat = useMutation({
    mutationFn: ({ body, kind }: { body: string; kind?: string }) =>
      postGameChat(sessionId, body, kind),
    onSuccess: () => {
      setChatInput('');
      void queryClient.invalidateQueries({
        queryKey: ['games', 'session', sessionId, 'chat'],
      });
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
        subtitle={`${sess.system_code.toUpperCase()} · ${sess.viewer_count} watching`}
        actions={
          <div className={styles.actionRow}>
            <Badge tone="neutral">Spectating</Badge>
            <button className={styles.buttonPlain} type="button" onClick={jumpToLive}>
              Jump to live
            </button>
            {sess.host_profile_id === sessionQuery.data?.current_profile_id ? (
              <Link
                className={styles.buttonPlain}
                to="/player/games/play/$gameId"
                params={{ gameId: String(sess.game_id) }}
                title="The game moves from the other screen to this one"
              >
                Play it here
              </Link>
            ) : (
              <button
                className={styles.buttonPlain}
                type="button"
                onClick={() => requestControl.mutate()}
              >
                {sess.handoff_state === 'HELP_OPEN' ? 'Take control' : 'Request control'}
              </button>
            )}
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
          <GameStream
            key={sessionId}
            sessionId={sessionId}
            videoRef={videoRef}
            videoClass={styles.viewportVideo}
            placeholderClass={styles.viewportPlaceholder}
            buttonClass={styles.button}
          />
        </div>
        <aside className={styles.sidePanel}>
          <section className={styles.panelCard}>
            <strong>Session chat</strong>
            <ul className={styles.chatList}>
              {messages.map((m) => (
                <li key={m.id} className={styles.chatRow}>
                  <b>{namesQuery.data?.get(m.profile_id) ?? 'Someone'}:</b> {m.body}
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
