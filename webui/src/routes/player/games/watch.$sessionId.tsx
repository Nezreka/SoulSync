/**
 * Desktop /player Watch Live Spectator Stage (/player/games/watch/$sessionId).
 *
 * - WebRTC with HLS fallback + Jump to Live + Fullscreen.
 * - Live Chat + 1-Click Quick Chat + Floating Emoji Reaction Bursts over the stream.
 * - Controller Handoff ("Request Control" with USB/Bluetooth controller preflight;
 *   a game of your own profile on another screen moves here instead) and
 *   IGDB-gated "Join Co-op" (jumps straight into interactive play on P2-P4).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import {
  takeGameControl,
  fetchGameChat,
  fetchWatchedSession,
  joinGameCoop,
  openGameHelp,
  postGameChat,
} from '@/routes/games/-games.api';
import { ConsoleLogo } from '@/routes/games/-ui/console-logos';
import { GameStream } from '@/routes/games/-ui/game-stream';

import { profilesQuery } from '../-player.api';
import { ControllerModal } from '../-ui/controller-modal';
import { GameSessionChat } from '../-ui/game-session-chat';
import g from '../-ui/games-player.module.css';
import st from '../-ui/games-stage.module.css';
import { GamepadIcon, PlayIcon } from '../-ui/icons';
import { Badge, Empty, PlayerLink, styles as k } from '../-ui/kit';
import { useSections } from '../-ui/sections';
import { useGameControllers } from '../-ui/use-game-controllers';

interface FloatingReaction {
  id: string;
  emoji: string;
  leftPct: number;
}

export const Route = createFileRoute('/player/games/watch/$sessionId')({
  component: PlayerGameWatchPage,
});

function PlayerGameWatchPage() {
  const sections = useSections();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const { sessionId } = Route.useParams();

  const stageRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const seenMsgIds = useRef<Set<number>>(new Set());

  const [padModalOpen, setPadModalOpen] = useState(false);
  const [bannerMsg, setBannerMsg] = useState<string | null>(null);
  const [reactions, setReactions] = useState<FloatingReaction[]>([]);

  const { activeController } = useGameControllers();
  const profilesQ = useQuery(profilesQuery());
  const profileNames = useMemo(() => {
    const map = new Map<number, string>();
    for (const p of profilesQ.data ?? []) map.set(p.id, p.name);
    return map;
  }, [profilesQ.data]);

  const sessionQ = useQuery({
    queryKey: ['games', 'session', sessionId],
    queryFn: () => fetchWatchedSession(sessionId),
    refetchInterval: 3500,
  });

  const chatQ = useQuery({
    queryKey: ['games', 'session', sessionId, 'chat'],
    queryFn: () => fetchGameChat(sessionId),
    refetchInterval: 2500,
  });

  const messages = useMemo(() => chatQ.data?.messages ?? [], [chatQ.data]);
  const quickActions = chatQ.data?.quick_actions ?? sessionQ.data?.quick_actions;

  // Floating emoji reaction bursts
  useEffect(() => {
    for (const m of messages) {
      if (seenMsgIds.current.has(m.id)) continue;
      seenMsgIds.current.add(m.id);
      if (m.kind === 'reaction') {
        const bubbleId = `${m.id}-${Date.now()}`;
        const leftPct = 14 + ((m.id * 31) % 72);
        setReactions((prev) => [...prev.slice(-10), { id: bubbleId, emoji: m.body, leftPct }]);
        window.setTimeout(() => {
          setReactions((prev) => prev.filter((r) => r.id !== bubbleId));
        }, 2500);
      }
    }
  }, [messages]);

  const flash = (msg: string) => {
    setBannerMsg(msg);
    window.setTimeout(() => setBannerMsg((cur) => (cur === msg ? null : cur)), 5000);
  };

  const requestControlMut = useMutation({
    mutationFn: async () => {
      const sess = sessionQ.data?.session;
      if (sess?.handoff_state === 'HELP_OPEN') {
        return takeGameControl(sessionId, Boolean(activeController));
      }
      await openGameHelp(sessionId);
      return null;
    },
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      const sess = sessionQ.data?.session;
      if (res?.accepted && sess) {
        void navigate({
          to: '/player/games/play/$gameId',
          params: { gameId: String(sess.game_id) },
          search: { session: sessionId, slot: 1 },
        });
      } else {
        flash('Controller handoff requested! Waiting for host / preflight.');
      }
    },
    onError: (err) =>
      flash(err instanceof Error ? err.message : 'Cannot request control right now.'),
  });

  const joinCoopMut = useMutation({
    mutationFn: () => joinGameCoop(sessionId),
    onSuccess: (res) => {
      const sess = sessionQ.data?.session;
      if (sess) {
        void navigate({
          to: '/player/games/play/$gameId',
          params: { gameId: String(sess.game_id) },
          search: { session: sessionId, slot: res.slot },
        });
      }
    },
    onError: (err) => flash(err instanceof Error ? err.message : 'Could not join co-op.'),
  });

  const chatMut = useMutation({
    mutationFn: ({ body, kind }: { body: string; kind: 'message' | 'quick_action' | 'reaction' }) =>
      postGameChat(sessionId, body, kind),
    onSuccess: () =>
      void qc.invalidateQueries({
        queryKey: ['games', 'session', sessionId, 'chat'],
      }),
  });

  const jumpToLive = () => {
    const v = videoRef.current;
    if (v && v.seekable && v.seekable.length > 0) {
      v.currentTime = v.seekable.end(v.seekable.length - 1);
      void v.play?.().catch(() => {});
    }
  };

  const toggleFullscreen = () => {
    const el = stageRef.current;
    if (!el) return;
    if (document.fullscreenElement) {
      void document.exitFullscreen().catch(() => {});
    } else {
      void el.requestFullscreen?.().catch(() => {});
    }
  };

  if (sessionQ.isPending) {
    return (
      <div className={st.stagePage}>
        <div className={k.skeleton} style={{ height: '64vh' }} />
      </div>
    );
  }

  const sess = sessionQ.data?.session;
  if (!sess) {
    return (
      <div className={st.stagePage}>
        <Empty title="Stream ended">
          This game session is no longer live.{' '}
          <PlayerLink
            href="/player/games"
            style={{ color: 'var(--accent-light)', fontWeight: 700 }}
          >
            Back to Games
          </PlayerLink>
        </Empty>
      </div>
    );
  }

  const hostName = profileNames.get(sess.host_profile_id) ?? `Player ${sess.host_profile_id}`;
  const driverName = profileNames.get(sess.driver_profile_id) ?? `Player ${sess.driver_profile_id}`;
  // my own profile's game, on another screen: there's nobody to ask, it moves here
  const myOwn = sess.host_profile_id === sessionQ.data?.current_profile_id;

  return (
    <div className={st.stagePage}>
      <div className={st.topBar}>
        <div className={st.topTitle}>
          <ConsoleLogo code={sess.system_code} size={26} />
          <div className={st.topTitleText}>
            <h1>Watching: {sess.game_name}</h1>
            <span>
              Hosted by {hostName} · {sess.system_code.toUpperCase()} · {sess.viewer_count} watching
            </span>
          </div>
        </div>

        <div className={st.topActions}>
          <Badge tone="yes">● LIVE</Badge>
          <button
            type="button"
            className={g.controllerPill}
            data-connected={activeController ? 'true' : undefined}
            onClick={() => setPadModalOpen(true)}
            data-nav
          >
            <span className={g.statusDot} data-live={activeController ? 'true' : undefined} />
            <GamepadIcon />
            <span>{activeController ? activeController.name : 'Controller'}</span>
          </button>
          <button type="button" className={k.btn} onClick={jumpToLive} data-nav>
            Jump to live
          </button>
          <button type="button" className={k.btn} onClick={toggleFullscreen} data-nav>
            Fullscreen
          </button>
          {/* anyone can watch; taking the controller or joining co-op is Games' */}
          {sections.games && myOwn ? (
            <PlayerLink
              href={`/player/games/play/${sess.game_id}`}
              className={k.btn}
              title="The game moves from the other screen to this one"
              data-nav
            >
              Play it here
            </PlayerLink>
          ) : null}
          {sections.games && !myOwn ? (
            <button
              type="button"
              className={k.btn}
              disabled={requestControlMut.isPending}
              onClick={() => requestControlMut.mutate()}
              data-nav
            >
              {sess.handoff_state === 'HELP_OPEN' ? 'Take Control Now' : 'Request Control'}
            </button>
          ) : null}
          {sess.coop_available && sections.games ? (
            <button
              type="button"
              className={k.btnPrimary}
              disabled={joinCoopMut.isPending}
              onClick={() => joinCoopMut.mutate()}
              data-nav
            >
              <PlayIcon />
              Join Co-op
            </button>
          ) : null}
        </div>
      </div>

      {bannerMsg ? (
        <div className={g.readinessBar} data-ok="true" role="status">
          <span>{bannerMsg}</span>
          <button type="button" className={k.btn} onClick={() => setBannerMsg(null)}>
            Dismiss
          </button>
        </div>
      ) : null}

      <div className={st.stageGrid}>
        <div className={st.viewportFrame} ref={stageRef} data-games-watch-viewport>
          <GameStream
            key={sessionId}
            sessionId={sessionId}
            videoRef={videoRef}
            videoClass={st.viewportVideo}
            placeholderClass={st.viewportPlaceholder}
            buttonClass={k.btn}
          />

          <div className={st.overlayTopLeft}>
            <span className={st.hudChip}>● LIVE</span>
            <span className={st.hudChip}>Driver: {driverName}</span>
            {sess.handoff_state === 'HELP_OPEN' ? (
              <span className={st.hudChip}>Help requested!</span>
            ) : null}
          </div>

          <div className={st.reactionLayer} aria-hidden="true">
            {reactions.map((r) => (
              <span key={r.id} className={st.reactionBubble} style={{ left: `${r.leftPct}%` }}>
                {r.emoji}
              </span>
            ))}
          </div>
        </div>

        <aside className={st.drawer}>
          <GameSessionChat
            messages={messages}
            quickActions={quickActions}
            profileNames={profileNames}
            sending={chatMut.isPending}
            onSend={(body, kind) => chatMut.mutate({ body, kind })}
            placeholder={`Chat with ${hostName}…`}
          />
        </aside>
      </div>

      {padModalOpen ? <ControllerModal onClose={() => setPadModalOpen(false)} /> : null}
    </div>
  );
}
