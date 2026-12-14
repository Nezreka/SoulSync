/**
 * Desktop /player Watch Live Spectator Stage (/player/games/watch/$sessionId).
 *
 * - Buffered LL-HLS stream (native Safari HLS or hls.js) + Jump to Live + Fullscreen.
 * - Live Chat + 1-Click Quick Chat + Floating Emoji Reaction Bursts over the stream.
 * - Controller Handoff ("Request Control" with USB/Bluetooth controller preflight)
 *   and IGDB-gated "Join Co-op" (jumps straight into interactive play on P2-P4).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { appURL } from '@/platform/url-base';
import {
  beginGamePreflight,
  completeGamePreflight,
  fetchGameChat,
  fetchGameSession,
  joinGameCoop,
  joinGameWatch,
  leaveGameWatch,
  openGameHelp,
  postGameChat,
} from '@/routes/games/-games.api';
import { ConsoleLogo } from '@/routes/games/-ui/console-logos';

import { profilesQuery } from '../-player.api';
import { ControllerModal } from '../-ui/controller-modal';
import { GameSessionChat } from '../-ui/game-session-chat';
import g from '../-ui/games-player.module.css';
import st from '../-ui/games-stage.module.css';
import { GamepadIcon, PlayIcon } from '../-ui/icons';
import { Badge, Empty, PlayerLink, styles as k } from '../-ui/kit';
import { NotPartOfProfile } from '../-ui/not-part';
import { useSections } from '../-ui/sections';
import { useGameControllers } from '../-ui/use-game-controllers';

interface HlsConstructor {
  isSupported: () => boolean;
  new (opts?: Record<string, unknown>): {
    loadSource: (u: string) => void;
    attachMedia: (el: HTMLVideoElement) => void;
    destroy: () => void;
  };
}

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

  const [hlsAttached, setHlsAttached] = useState(false);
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
    queryFn: () => fetchGameSession(sessionId),
    enabled: sections.games,
    refetchInterval: 3500,
  });

  const chatQ = useQuery({
    queryKey: ['games', 'session', sessionId, 'chat'],
    queryFn: () => fetchGameChat(sessionId),
    enabled: sections.games,
    refetchInterval: 2500,
  });

  // Register as spectator on mount (enables lazy Opus->AAC remux on server)
  useEffect(() => {
    if (!sections.games) return;
    void joinGameWatch(sessionId, 'desktop').catch(() => undefined);
    return () => {
      void leaveGameWatch(sessionId).catch(() => undefined);
    };
  }, [sections.games, sessionId]);

  // Attach LL-HLS stream
  const hlsUrl = sessionQ.data?.session.hls_url;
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
      const hls = new HlsCtor({ lowLatencyMode: true, liveSyncDurationCount: 2 });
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
        await beginGamePreflight(sessionId, 'desktop');
        return completeGamePreflight(sessionId, {
          controller_confirmed: Boolean(activeController),
          rtt_ms: 18,
        });
      }
      await openGameHelp(sessionId);
      return null;
    },
    onSuccess: (res) => {
      void qc.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      const sess = sessionQ.data?.session;
      if (res?.handed_off && sess) {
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
      void qc.invalidateQueries({ queryKey: ['games', 'session', sessionId, 'chat'] }),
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

  if (!sections.games) return <NotPartOfProfile what="Games" />;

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
          <button
            type="button"
            className={k.btn}
            disabled={requestControlMut.isPending}
            onClick={() => requestControlMut.mutate()}
            data-nav
          >
            {sess.handoff_state === 'HELP_OPEN' ? 'Take Control Now' : 'Request Control'}
          </button>
          {sess.coop_available ? (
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
          <video
            ref={videoRef}
            className={st.viewportVideo}
            autoPlay
            playsInline
            controls
            hidden={!hlsAttached}
          />
          {!hlsAttached ? (
            <div className={st.viewportPlaceholder}>
              <strong>LL-HLS Live Spectator Stream</strong>
              <span>
                Watching {hostName} play {sess.game_name} ({sess.system_code.toUpperCase()})
              </span>
              <span>Send quick chat &amp; emoji reactions on the right, or jump into Co-op!</span>
            </div>
          ) : null}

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
