/**
 * Desktop /player Full-Screen Play Stage (/player/games/play/$gameId).
 *
 * - Automatically starts or resumes (Instant Resume + per-profile SRAM) a server-hosted
 *   session for $gameId, or attaches to an existing session via ?session=<id>&slot=<n>.
 * - Full USB wired & Bluetooth controller support (W3C Gamepad API @ 120Hz + dual-rumble
 *   + hot-plug controller switcher & tester modal) with keyboard fallback.
 * - Full-screen cinema stage, F9 Telemetry HUD, Quick Save States (Slots 0-3),
 *   Park & Instant Resume, Multi-Disc swap, Controller Handoff + Insurance Restore,
 *   more players on this screen (P2-P4), and collapsible Live Chat + Quick Chat + Emoji Reactions.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { appURL } from '@/platform/url-base';
import {
  type GameStartError,
  endGameSession,
  gameStartError,
  fetchGameChat,
  fetchGameSession,
  isRemoteGameSession,
  installGamesCore,
  leaveGameCoop,
  returnGameControl,
  openGameHelp,
  parkGameSession,
  pauseGameSession,
  resumeGameSession,
  postGameChat,
  restoreGameInsurance,
  saveGameSessionState,
  loadGameSessionState,
  fetchGameSaves,
  startGameSession,
  swapGameDisc,
} from '@/routes/games/-games.api';
import { stateName } from '@/routes/games/-games.format';
import { playsAsGuest, seatNames, stillSeated } from '@/routes/games/-games.seats';
import { ConsoleLogo } from '@/routes/games/-ui/console-logos';
import { GameHudLines } from '@/routes/games/-ui/game-hud';
import {
  GameStageMessage,
  GameStartingMessage,
  gameStartTitle,
} from '@/routes/games/-ui/game-stage-message';
import { LatencyTestMarker } from '@/routes/games/-ui/latency-test-marker';
import { type StageAction, StageOverlay } from '@/routes/games/-ui/stage-overlay';
import { useEndedElsewhere } from '@/routes/games/-ui/use-ended-elsewhere';
import { useExtraPlayers } from '@/routes/games/-ui/use-extra-players';
import { useGamesWebRtc } from '@/routes/games/-ui/use-games-webrtc';
import { useStagePads, useAsPlayStation } from '@/routes/games/-ui/use-stage-pads';
import { useStagePcTools } from '@/routes/games/-ui/use-stage-pc-tools';
import { useStagePs5Tools } from '@/routes/games/-ui/use-stage-ps5-tools';
import { useStageScreen } from '@/routes/games/-ui/use-stage-screen';
import { useStageWords } from '@/routes/games/-ui/use-stage-words';
import { useTwice } from '@/routes/games/-ui/use-twice';

import { profilesQuery } from '../-player.api';
import { ControllerModal } from '../-ui/controller-modal';
import { GameSessionChat } from '../-ui/game-session-chat';
import g from '../-ui/games-player.module.css';
import st from '../-ui/games-stage.module.css';
import { GamepadIcon } from '../-ui/icons';
import { Badge, Empty, PlayerLink, styles as k } from '../-ui/kit';
import { NotPartOfProfile } from '../-ui/not-part';
import { useSections } from '../-ui/sections';
import { useGameControllers } from '../-ui/use-game-controllers';
import { keptStates, newestSlotState, QUICK_SLOTS, slotLoadReason } from './-games-slots';

interface PlaySearch {
  session?: string;
  slot?: number;
}

export const Route = createFileRoute('/player/games/play/$gameId')({
  validateSearch: (raw: Record<string, unknown>): PlaySearch => ({
    session: typeof raw.session === 'string' && raw.session.trim() ? raw.session.trim() : undefined,
    slot: typeof raw.slot === 'number' && Number.isFinite(raw.slot) ? raw.slot : undefined,
  }),
  component: PlayerGamePlayPage,
});

/** a start that may well work the next time */
const TRY_AGAIN = ['host_failed', 'not_running'];

interface FloatingReaction {
  id: string;
  emoji: string;
  leftPct: number;
}

function PlayerGamePlayPage() {
  const sections = useSections();
  const navigate = useNavigate();
  const qc = useQueryClient();
  const gameId = Number(Route.useParams().gameId);
  const { session: initialSessionId, slot: initialSlot } = Route.useSearch();

  const [sessionId, setSessionId] = useState<string | null>(initialSessionId ?? null);
  const [startError, setStartError] = useState<GameStartError | null>(null);
  const [starting, setStarting] = useState(!initialSessionId);
  const [hudOpen, setHudOpen] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(true);
  const [padModalOpen, setPadModalOpen] = useState(false);
  const [bannerMsg, setBannerMsg] = useState<string | null>(null);
  const [words, sayOnPicture] = useStageWords();
  const [reactions, setReactions] = useState<FloatingReaction[]>([]);

  const stageRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const seenMsgIds = useRef<Set<number>>(new Set());
  const startedForGame = useRef<number | null>(null);
  // a new launch after parking or ending what filled the cap
  const [launchNonce, setLaunchNonce] = useState(0);
  const [serverAway, setServerAway] = useState(false);
  const relaunch = () => {
    startedForGame.current = null;
    setLaunchNonce((n) => n + 1);
  };
  const freeSlotMut = useMutation({
    mutationFn: ({ id, how }: { id: string; how: 'park' | 'end' }) =>
      how === 'park' ? parkGameSession(id) : endGameSession(id),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['player', 'games'] });
      relaunch();
    },
    onError: (err: unknown) => setStartError(gameStartError(err)),
  });

  const { activeController, selectedIndex } = useGameControllers();
  const profilesQ = useQuery(profilesQuery());
  const profileNames = useMemo(() => {
    const map = new Map<number, string>();
    for (const p of profilesQ.data ?? []) map.set(p.id, p.name);
    return map;
  }, [profilesQ.data]);

  // Launch or resume a session when landing on /player/games/play/$gameId
  useEffect(() => {
    if (!sections.games || !Number.isFinite(gameId) || initialSessionId) return;
    if (startedForGame.current === gameId) return;
    startedForGame.current = gameId;
    setStarting(true);
    setStartError(null);
    void startGameSession(
      { game_id: gameId, client_kind: 'desktop', instant_resume: true },
      { again: launchNonce > 0, onAway: setServerAway },
    )
      .then((res) => {
        setSessionId(res.session.id);
        if (res.toast) setBannerMsg(res.toast);
      })
      // the server's reasons, not just its words: the core to install, what's
      // running when the cap is reached (the button for them was never shown)
      .catch((err: unknown) => setStartError(gameStartError(err)))
      .finally(() => setStarting(false));
  }, [sections.games, gameId, initialSessionId, launchNonce]);

  const sessionQ = useQuery({
    queryKey: ['games', 'session', sessionId],
    queryFn: () => fetchGameSession(sessionId!),
    enabled: Boolean(sessionId),
    refetchInterval: 3000,
  });

  const chatQ = useQuery({
    queryKey: ['games', 'session', sessionId, 'chat'],
    queryFn: () => fetchGameChat(sessionId!),
    enabled: Boolean(sessionId),
    refetchInterval: 2500,
  });

  const sess = sessionQ.data?.session ?? null;
  const profileId = sessionQ.data?.current_profile_id;
  const remote = Boolean(initialSessionId) && playsAsGuest(initialSlot, sess, profileId);
  // a PS5 or PC stream (remote play), on this same page: no states, discs,
  // pause or park of ours, and the console's own reason when it ends
  const remotePlay = !!sessionId && isRemoteGameSession(sessionId);
  const remoteQuit = remotePlay
    ? ((sess as { remote_quit_reason?: string | null } | null)?.remote_quit_reason ?? null)
    : null;
  const watch = () =>
    void navigate({
      to: '/player/games/watch/$sessionId',
      params: { sessionId: sessionId! },
      replace: true,
    });
  const messages = useMemo(() => chatQ.data?.messages ?? [], [chatQ.data]);
  const quickActions = chatQ.data?.quick_actions ?? sessionQ.data?.quick_actions;
  const isPlayStationRemote =
    remotePlay && (sess?.system_code === 'ps5' || sess?.system_code === 'ps4');
  const isPcRemote = remotePlay && sess?.system_code === 'pc';
  const padKinds = Boolean(sess?.remote_pad_kinds);
  const [asPlayStation, toggleAsPlayStation] = useAsPlayStation();
  const [pcKeyboardOn, setPcKeyboardOn] = useState(true);
  const [typeInGame, setTypeInGame] = useState(false);
  const latencyFlashRef = useRef<() => void>(() => {});

  const { takeSeat, freeSeat } = useExtraPlayers({
    sessionId: sessionId ?? '',
    session: sess,
    guest: remote,
    say: (message) => flash(message),
  });
  const {
    retry,
    dropSeat,
    askSeats,
    streamState,
    statusMessage,
    playStationPad,
    rumbleMissed,
    liveTelemetry,
    linkQuality,
    eased,
    unavailable,
    sendTouchpad,
    sendTouchpadClick,
    sendMouse,
    sendKey,
    dualSenseSupported,
    dualSenseConnected,
    dualSenseName,
    connectDualSense,
    disconnectDualSense,
  } = useGamesWebRtc({
    sessionId: sessionId ?? '',
    handoffEpoch: sess?.handoff_epoch ?? 1,
    slot: initialSlot ?? 1,
    gamepadIndex: selectedIndex,
    disableRetroKeyboard: typeInGame || (isPcRemote && pcKeyboardOn),
    asPlayStation: isPcRemote && padKinds && asPlayStation,
    wholeDualSense: isPlayStationRemote || (isPcRemote && padKinds && asPlayStation),
    onInputPress: () => latencyFlashRef.current(),
    onHungUp: async () => !(await sessionQ.refetch()).isError,
    takeSeat,
    freeSeat,
    videoRef,
  });

  // Reclaim and removal return a guest to the receive-only stream. A co-op
  // player whose connection went away lost the seat with it, and gets it back
  // by connecting again: they're out once the server says no to that.
  const out =
    remote &&
    !!sess &&
    !!profileId &&
    !!initialSlot &&
    sessionQ.isFetchedAfterMount &&
    !stillSeated(initialSlot, sess, profileId) &&
    (initialSlot === 1 || streamState === 'error' || streamState === 'simulator');
  useEffect(() => {
    if (out && sessionId)
      void navigate({ to: '/player/games/watch/$sessionId', params: { sessionId }, replace: true });
  }, [out, sessionId, navigate]);

  const pads = useStagePads({
    isPlayStationRemote,
    isPcRemote,
    padKinds,
    playStationPad,
    rumbleMissed,
    asPlayStation,
    toggleAsPlayStation,
    dualSense: {
      supported: dualSenseSupported,
      connected: dualSenseConnected,
      name: dualSenseName,
      connect: connectDualSense,
      disconnect: disconnectDualSense,
    },
    say: (message, _failed, inFullscreen) => flash(message, inFullscreen),
  });
  const {
    latencyTestOn,
    flashing,
    flashCount,
    triggerLatencyFlash,
    toggleLatencyTest,
    videoPointerProps,
    touchpadClickButtonProps,
  } = useStagePs5Tools({
    isPlayStationRemote,
    sendTouchpad,
    sendTouchpadClick,
  });
  const {
    keyboardEnabled: pcKeyboardEnabled,
    pointerLocked: pcPointerLocked,
    toggleKeyboard: togglePcKeyboard,
    togglePointerLock: togglePcPointerLock,
    pcVideoProps,
  } = useStagePcTools({
    isPcRemote,
    typeInGame,
    videoRef,
    sendMouse,
    sendKey,
    onInputPress: () => latencyFlashRef.current(),
    keyboardEnabled: pcKeyboardOn,
    onToggleKeyboard: () => setPcKeyboardOn((prev) => !prev),
  });
  latencyFlashRef.current = triggerLatencyFlash;
  const { fullscreen, toggleFullscreen, controlsShown, pointerShown } = useStageScreen({
    stageRef,
    playing: streamState === 'live',
    lockKeys: isPcRemote && pcKeyboardOn,
    mouseIsTheGames: isPcRemote,
  });

  // Spawn floating emoji bursts whenever a new reaction arrives in chat
  useEffect(() => {
    for (const m of messages) {
      if (seenMsgIds.current.has(m.id)) continue;
      seenMsgIds.current.add(m.id);
      if (m.kind === 'reaction') {
        const bubbleId = `${m.id}-${Date.now()}`;
        const leftPct = 14 + ((m.id * 29) % 72);
        setReactions((prev) => [...prev.slice(-10), { id: bubbleId, emoji: m.body, leftPct }]);
        window.setTimeout(() => {
          setReactions((prev) => prev.filter((r) => r.id !== bubbleId));
        }, 2500);
      }
    }
  }, [messages]);

  // F9 toggles Telemetry HUD
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'F9') {
        e.preventDefault();
        setHudOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const flash = (msg: string, inFullscreen = msg) => {
    setBannerMsg(msg);
    sayOnPicture(inFullscreen);
    window.setTimeout(() => setBannerMsg((cur) => (cur === msg ? null : cur)), 4500);
  };

  // the answer is waited for, so the button never says the old thing
  const pauseMut = useMutation({
    mutationFn: () => pauseGameSession(sessionId!),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['games', 'session', sessionId] }),
    onError: (e) => flash(e instanceof Error ? e.message : "The game couldn't be paused."),
  });
  const resumeMut = useMutation({
    mutationFn: () => resumeGameSession(sessionId!),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['games', 'session', sessionId] }),
    onError: (e) => flash(e instanceof Error ? e.message : "The game couldn't be resumed."),
  });

  const parkMut = useMutation({
    mutationFn: () => parkGameSession(sessionId!),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['player', 'games'] });
      void navigate({ to: '/player/games' });
    },
    onError: (e) => flash(e instanceof Error ? e.message : "The game couldn't be parked."),
  });

  const endMut = useMutation({
    mutationFn: (rest: boolean) => endGameSession(sessionId!, rest),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['player', 'games'] });
      void navigate({ to: '/player/games' });
    },
  });
  // a PlayStation, to sleep on the way out
  const rest = useTwice(() => endMut.mutate(true));

  // it crashed under us: the page stays, says why, and starts it again
  const crashed = sess?.stopped ?? null;
  const startAgain = () => {
    setStarting(true);
    setSessionId(null);
    if (initialSessionId) {
      void navigate({
        to: '/player/games/play/$gameId',
        params: { gameId: String(sess?.game_id ?? gameId) },
        search: {},
        replace: true,
      });
    }
    relaunch();
  };
  useEndedElsewhere(sess?.state, endMut.isPending || endMut.isSuccess || !!crashed, () => {
    void qc.invalidateQueries({ queryKey: ['player', 'games'] });
    void navigate({ to: '/player/games' });
  });

  // the states this profile saved for this game: a slot's newest is what Load loads
  const savesQ = useQuery({
    queryKey: ['games', 'saves', gameId],
    queryFn: () => fetchGameSaves(gameId),
    enabled: !!sessionId && Number.isFinite(gameId),
  });
  const slotState = (slot: number) => newestSlotState(savesQ.data?.states ?? [], slot);

  const saveSlotMut = useMutation({
    mutationFn: (slot: number) => saveGameSessionState(sessionId!, slot),
    onSuccess: (_res, slot) => {
      flash(`Saved state to Slot ${slot + 1}.`);
      void qc.invalidateQueries({ queryKey: ['games', 'saves', gameId] });
    },
    onError: (e) => flash(e instanceof Error ? e.message : 'That state could not be saved.'),
  });

  // saving worked and loading had no way in: a state saved could never be played from
  const loadSlotMut = useMutation({
    mutationFn: (stateId: number) => loadGameSessionState(sessionId!, stateId),
    onSuccess: (res) =>
      flash(
        res.loaded ? 'State loaded.' : res.toast || res.error || 'That state could not be loaded.',
      ),
    onError: (e) => flash(e instanceof Error ? e.message : 'That state could not be loaded.'),
  });

  const helpMut = useMutation({
    mutationFn: () => openGameHelp(sessionId!),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      flash('Help opened — any watcher can request controller handoff.');
    },
  });

  const restoreInsMut = useMutation({
    mutationFn: (idx: number) => restoreGameInsurance(sessionId!, idx),
    onSuccess: (res) =>
      flash(
        res.loaded
          ? 'Restored pre-handoff checkpoint.'
          : res.toast || res.error || 'Restore unavailable.',
      ),
  });

  const discMut = useMutation({
    mutationFn: (idx: number) => swapGameDisc(sessionId!, idx),
    onSuccess: (_res, idx) => {
      void qc.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      flash(`Swapped to Disc ${idx + 1}.`);
    },
  });

  const coopLeaveMut = useMutation({
    mutationFn: (slot: number) => leaveGameCoop(sessionId!, slot),
    onSuccess: (_res, slot) => {
      dropSeat(slot);
      void qc.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
    },
    onError: (err) =>
      flash(err instanceof Error ? err.message : "That player couldn't be removed."),
  });
  const release = useMutation({
    mutationFn: async () => {
      if (remote && initialSlot && initialSlot > 1) await leaveGameCoop(sessionId!, initialSlot);
      else await returnGameControl(sessionId!);
    },
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      if (remote) watch();
    },
    onError: (err) =>
      flash(err instanceof Error ? err.message : 'Could not release the controller.'),
  });

  const chatMut = useMutation({
    mutationFn: ({ body, kind }: { body: string; kind: 'message' | 'quick_action' | 'reaction' }) =>
      postGameChat(sessionId!, body, kind),
    onSuccess: () =>
      void qc.invalidateQueries({ queryKey: ['games', 'session', sessionId, 'chat'] }),
  });

  const installCoreMut = useMutation({
    mutationFn: (coreId: string) => installGamesCore(coreId),
    onSuccess: () => {
      startedForGame.current = null;
      setStartError(null);
      setStarting(true);
      void startGameSession({ game_id: gameId, client_kind: 'desktop', instant_resume: true })
        .then((res) => setSessionId(res.session.id))
        .catch((err: unknown) => setStartError(gameStartError(err, 'Launch failed.')))
        .finally(() => setStarting(false));
    },
  });

  if (!sections.games) return <NotPartOfProfile what="Games" />;

  if (starting) {
    return (
      <div className={st.stagePage}>
        <div className={st.viewportFrame} style={{ height: '66vh' }}>
          <div className={st.viewportPlaceholder}>
            <GameStartingMessage away={serverAway} />
          </div>
        </div>
      </div>
    );
  }

  if (startError || !sessionId) {
    return (
      <div className={st.stagePage}>
        <Empty title={gameStartTitle(startError?.code)}>
          <div
            style={{
              display: 'flex',
              flexDirection: 'column',
              gap: '0.75rem',
              alignItems: 'center',
            }}
          >
            <span>{startError?.message ?? 'This game could not be launched right now.'}</span>
            {startError?.code === 'concurrency_limit' && startError.sessions?.length ? (
              <ul className={st.capList} aria-label="Games running now">
                {startError.sessions.map((s) => (
                  <li key={s.id} className={st.capRow}>
                    <span className={st.capName}>
                      {s.game_name ?? 'A game'}
                      {s.mine ? '' : ' (someone else)'}
                    </span>
                    {s.can_control ? (
                      <span className={st.capActions}>
                        <button
                          type="button"
                          className={k.btn}
                          disabled={freeSlotMut.isPending}
                          onClick={() => freeSlotMut.mutate({ id: s.id, how: 'park' })}
                          title="Save your place and stop it; Play picks up there"
                        >
                          Park
                        </button>
                        <button
                          type="button"
                          className={k.btn}
                          disabled={freeSlotMut.isPending}
                          onClick={() => freeSlotMut.mutate({ id: s.id, how: 'end' })}
                        >
                          End
                        </button>
                      </span>
                    ) : null}
                  </li>
                ))}
              </ul>
            ) : null}
            {startError?.code === 'concurrency_limit' && sections.isAdmin ? (
              <a
                className={st.capLimit}
                href={appURL('/settings?media=games&tab=quality&view=games')}
              >
                Change how many games can run at once
              </a>
            ) : null}
            <div
              style={{ display: 'flex', gap: '0.6rem', flexWrap: 'wrap', justifyContent: 'center' }}
            >
              {!startError?.code || TRY_AGAIN.includes(startError.code) ? (
                <button type="button" className={k.btnPrimary} onClick={relaunch} data-nav>
                  Try again
                </button>
              ) : null}
              {startError?.coreId && sections.isAdmin ? (
                <button
                  type="button"
                  className={k.btnPrimary}
                  disabled={installCoreMut.isPending}
                  onClick={() => installCoreMut.mutate(startError.coreId!)}
                >
                  {installCoreMut.isPending ? 'Installing core…' : 'Install required core'}
                </button>
              ) : null}
              {sections.isAdmin && !startError?.away ? (
                <a
                  className={k.btn}
                  href={appURL('/settings?media=games&tab=library&view=emulation')}
                >
                  Open Emulation &amp; BIOS Settings
                </a>
              ) : null}
              <PlayerLink href="/player/games" className={k.btn}>
                Back to Games
              </PlayerLink>
            </div>
          </div>
        </Empty>
      </div>
    );
  }

  const paused = sess?.state === 'paused';
  const picture = !crashed && (streamState === 'live' || streamState === 'reconnecting');
  const stageActions: StageAction[] = [
    ...(remote || remotePlay
      ? []
      : [
          paused
            ? { id: 'resume', label: 'Resume', onPress: () => resumeMut.mutate() }
            : { id: 'pause', label: 'Pause', onPress: () => pauseMut.mutate() },
          { id: 'save', label: 'Save state', onPress: () => saveSlotMut.mutate(0) },
        ]),
    ...(isPcRemote
      ? [{ id: 'mouse', label: 'Lock mouse', onPress: togglePcPointerLock, on: pcPointerLocked }]
      : []),
    ...pads.actions,
    { id: 'hud', label: 'Stats', onPress: () => setHudOpen((v) => !v), on: hudOpen },
    { id: 'window', label: 'Exit fullscreen', onPress: toggleFullscreen },
    ...(remote
      ? []
      : [
          ...(sess?.remote_can_rest
            ? [{ id: 'rest', label: rest.armed ? 'Press again' : 'Rest mode', onPress: rest.press }]
            : []),
          { id: 'end', label: 'End game', onPress: () => endMut.mutate(false), danger: true },
        ]),
  ];
  // in fullscreen the sidebar isn't on screen, open or not
  const recentToasts = !drawerOpen || fullscreen ? messages.slice(-3) : [];
  const driverName = sess
    ? (profileNames.get(sess.driver_profile_id) ?? `Player ${sess.driver_profile_id}`)
    : 'Host';
  const players = seatNames(sess?.slots, profileNames);

  return (
    <div className={st.stagePage}>
      <div className={st.topBar}>
        <div className={st.topTitle}>
          {sess ? <ConsoleLogo code={sess.system_code} size={26} /> : null}
          <div className={st.topTitleText}>
            <h1>{sess?.game_name ?? 'Loading session…'}</h1>
            <span>
              {sess
                ? `${sess.system_code.toUpperCase()} · ${sess.core_id} · ${sess.viewer_count} watching`
                : 'Connecting to emulator host…'}
            </span>
          </div>
        </div>

        <div className={st.topActions}>
          <button
            type="button"
            className={g.controllerPill}
            data-connected={activeController ? 'true' : undefined}
            onClick={() => setPadModalOpen(true)}
            data-nav
          >
            <span className={g.statusDot} data-live={activeController ? 'true' : undefined} />
            <GamepadIcon />
            <span>{activeController ? activeController.name : 'USB / BT Controller'}</span>
          </button>

          {isPcRemote ? (
            <>
              <button
                type="button"
                className={pcPointerLocked ? k.btnPrimary : k.btn}
                data-pc-mouse-lock
                title="Lock pointer to the video for relative FPS camera mouse movement (Esc unlocks)"
                onClick={togglePcPointerLock}
                data-nav
              >
                {pcPointerLocked ? 'Mouse locked (Esc)' : 'Mouse lock'}
              </button>
              <button
                type="button"
                className={pcKeyboardEnabled ? k.btnPrimary : k.btn}
                data-pc-keyboard-toggle
                title="Forward keyboard keys directly to the remote PC (F9 still toggles HUD)"
                onClick={togglePcKeyboard}
                data-nav
              >
                {pcKeyboardEnabled ? 'PC keyboard ✓' : 'PC keyboard off'}
              </button>
            </>
          ) : null}

          {pads.choice ? (
            <button
              type="button"
              className={pads.choice.on ? k.btnPrimary : k.btn}
              data-pc-pad-kind
              title={pads.choice.title}
              onClick={pads.choice.press}
              data-nav
            >
              {pads.choice.label}
            </button>
          ) : null}

          {liveTelemetry?.host?.keyboard ? (
            <button
              type="button"
              className={typeInGame ? k.btnPrimary : k.btn}
              aria-pressed={typeInGame}
              title="Your keyboard types in the game instead of playing as a controller"
              onClick={() => setTypeInGame((on) => !on)}
              data-nav
            >
              {typeInGame ? 'Typing in the game ✓' : 'Type in the game'}
            </button>
          ) : null}

          {isPlayStationRemote ? (
            <button
              type="button"
              className={k.btn}
              data-ps5-touchpad-click
              title="Press or hold the PS5 touchpad button"
              data-nav
              {...touchpadClickButtonProps}
            >
              Touchpad click
            </button>
          ) : null}
          {pads.hid ? (
            <button
              type="button"
              className={pads.hid.on ? k.btnPrimary : k.btn}
              data-dualsense-webhid
              title={pads.hid.title}
              onClick={pads.hid.press}
              data-nav
            >
              {pads.hid.label}
            </button>
          ) : null}

          {/* a multi-disc game: the next disc in one press, whenever the game asks */}
          {!remote && !remotePlay && sess && sess.disc_count > 1 ? (
            <button
              type="button"
              className={k.btn}
              disabled={discMut.isPending}
              onClick={() => discMut.mutate((sess.active_disc_index + 1) % sess.disc_count)}
              title="Swap to the next disc"
              data-nav
            >
              {`Disc ${sess.active_disc_index + 1} of ${sess.disc_count} · Next disc`}
            </button>
          ) : null}
          <button
            type="button"
            className={k.btn}
            aria-pressed={hudOpen}
            title="Delay, frames and connection (F9)"
            onClick={() => setHudOpen((v) => !v)}
            data-nav
          >
            {hudOpen ? 'Hide stats' : 'Stats'}
          </button>
          <button type="button" className={k.btn} onClick={toggleFullscreen} data-nav>
            Fullscreen
          </button>
          <button type="button" className={k.btn} onClick={() => setDrawerOpen((v) => !v)} data-nav>
            {drawerOpen ? 'Hide sidebar' : `Chat & Controls (${messages.length})`}
          </button>
          {remote || sess?.handoff_state === 'GUEST_DRIVING' ? (
            <button
              type="button"
              className={k.btnPrimary}
              disabled={release.isPending}
              onClick={() => release.mutate()}
              data-nav
            >
              {remote
                ? initialSlot === 1
                  ? 'Return control'
                  : 'Leave co-op'
                : 'Take control back'}
            </button>
          ) : null}
          {!remote && (
            <>
              {remotePlay || crashed ? null : (
                <>
                  <button
                    type="button"
                    className={paused ? k.btnPrimary : k.btn}
                    disabled={pauseMut.isPending || resumeMut.isPending}
                    onClick={() => (paused ? resumeMut : pauseMut).mutate()}
                    data-nav
                  >
                    {paused ? 'Resume' : 'Pause'}
                  </button>
                  <button type="button" className={k.btn} onClick={() => parkMut.mutate()} data-nav>
                    Park &amp; Resume later
                  </button>
                </>
              )}
              {sess?.remote_can_rest ? (
                <button
                  type="button"
                  className={k.btn}
                  data-remote-rest
                  title="Stop streaming and put the console to sleep"
                  onClick={rest.press}
                  data-nav
                >
                  {rest.armed ? 'Press again to put it to sleep' : 'Rest mode'}
                </button>
              ) : null}
              <button
                type="button"
                className={k.btnPrimary}
                onClick={() => endMut.mutate(false)}
                data-nav
              >
                End
              </button>
            </>
          )}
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

      <div className={st.stageGrid} data-drawer-closed={!drawerOpen ? 'true' : undefined}>
        <div
          className={st.viewportFrame}
          ref={stageRef}
          data-games-player-viewport
          data-pointer-hidden={pointerShown ? undefined : 'true'}
        >
          <video
            ref={videoRef}
            className={st.viewportVideo}
            autoPlay
            playsInline
            muted={false}
            {...(isPcRemote ? pcVideoProps : videoPointerProps)}
            style={
              picture
                ? isPlayStationRemote
                  ? { touchAction: 'none', cursor: 'pointer' }
                  : isPcRemote
                    ? { touchAction: 'none' }
                    : undefined
                : { position: 'absolute', opacity: 0, pointerEvents: 'none' }
            }
          />
          <LatencyTestMarker active={latencyTestOn} flashing={flashing} flashCount={flashCount} />
          {!picture ? (
            <div className={st.viewportPlaceholder}>
              <GameStageMessage
                state={crashed ? 'simulator' : streamState}
                unavailable={crashed ? 'host_failed' : unavailable}
                message={remoteQuit ?? crashed ?? statusMessage}
                controller={
                  activeController
                    ? `${activeController.name} connected`
                    : 'Connect a USB or Bluetooth controller, or use the keyboard (arrows + Z / X / Enter)'
                }
                settingsHref={appURL('/settings?media=games&tab=library&view=emulation')}
              />
              {crashed && !remote ? (
                <button type="button" className={k.btnPrimary} onClick={startAgain} data-nav>
                  Start it again
                </button>
              ) : retry ? (
                <button type="button" className={k.btnPrimary} onClick={retry.run} data-nav>
                  {retry.label}
                </button>
              ) : null}
            </div>
          ) : null}

          <div className={st.overlayTopLeft}>
            {sess ? (
              <>
                {remote && initialSlot && initialSlot > 1 ? (
                  <span className={st.hudChip}>You&apos;re player {initialSlot}</span>
                ) : null}
                {sess.driver_profile_id !== sess.host_profile_id ? (
                  <span className={st.hudChip}>{driverName} has the controller</span>
                ) : sess.handoff_state === 'HELP_OPEN' ? (
                  <span className={st.hudChip}>Asking for help</span>
                ) : null}
                {sess.viewer_count > 0 ? (
                  <span className={st.hudChip}>● {sess.viewer_count} watching</span>
                ) : null}
              </>
            ) : null}
          </div>

          {hudOpen && sess ? (
            <div className={st.telemetryBar} data-games-telemetry-hud>
              <GameHudLines
                telemetry={liveTelemetry}
                fallback={sess.telemetry}
                remote={sess.remote_stream}
                latencyTestOn={latencyTestOn}
                onToggleLatencyTest={toggleLatencyTest}
              />
            </div>
          ) : null}

          <StageOverlay
            title={sess?.game_name ?? ''}
            fullscreen={fullscreen}
            shown={controlsShown}
            atTop={isPcRemote}
            reconnecting={streamState === 'reconnecting'}
            linkQuality={picture && streamState === 'live' ? linkQuality : 'good'}
            eased={picture ? eased : null}
            paused={paused && picture}
            onResume={remote ? undefined : () => resumeMut.mutate()}
            resuming={resumeMut.isPending}
            warning={
              liveTelemetry?.host?.save_error
                ? "The game's own save isn't reaching the server's disk"
                : null
            }
            words={words}
            actions={stageActions}
          />

          <div className={st.reactionLayer} aria-hidden="true">
            {reactions.map((r) => (
              <span key={r.id} className={st.reactionBubble} style={{ left: `${r.leftPct}%` }}>
                {r.emoji}
              </span>
            ))}
          </div>

          {recentToasts.length > 0 ? (
            <div className={st.chatToastStack} aria-live="polite">
              {recentToasts.map((m) => (
                <div key={m.id} className={st.chatToast}>
                  <span className={st.chatAuthor}>
                    {profileNames.get(m.profile_id) ?? `Player ${m.profile_id}`}
                  </span>
                  <span>{m.body}</span>
                </div>
              ))}
            </div>
          ) : null}
        </div>

        {drawerOpen ? (
          <aside className={st.drawer}>
            <GameSessionChat
              messages={messages}
              quickActions={quickActions}
              profileNames={profileNames}
              sending={chatMut.isPending}
              onSend={(body, kind) => chatMut.mutate({ body, kind })}
              placeholder="Reply to watchers…"
            />

            {!remote && !remotePlay && !crashed && (
              <section className={st.drawerCard} aria-label="Quick save states">
                <div className={st.drawerTitle}>
                  <span>Quick save states</span>
                  <span>Your profile</span>
                </div>
                <div className={st.slotGrid}>
                  {QUICK_SLOTS.map((slot) => (
                    <button
                      key={slot}
                      type="button"
                      className={st.slotBtn}
                      disabled={saveSlotMut.isPending}
                      onClick={() => saveSlotMut.mutate(slot)}
                    >
                      Save #{slot + 1}
                    </button>
                  ))}
                  {QUICK_SLOTS.map((slot) => {
                    const state = slotState(slot);
                    const why = slotLoadReason(state);
                    return (
                      <button
                        key={`load-${slot}`}
                        type="button"
                        className={st.slotBtn}
                        title={why}
                        aria-label={`Load slot ${slot + 1}: ${why}`}
                        disabled={!state || !state.compatible || loadSlotMut.isPending}
                        onClick={() => state && loadSlotMut.mutate(state.id)}
                      >
                        Load #{slot + 1}
                      </button>
                    );
                  })}
                </div>
                {keptStates(savesQ.data?.states ?? []).map((state) => (
                  <button
                    key={state.id}
                    type="button"
                    className={st.slotBtn}
                    title={slotLoadReason(state)}
                    disabled={!state.compatible || loadSlotMut.isPending}
                    onClick={() => loadSlotMut.mutate(state.id)}
                  >
                    Load “{stateName(state)}”
                  </button>
                ))}
                {sess && sess.disc_count > 1 ? (
                  <div style={{ display: 'flex', gap: '0.35rem', flexWrap: 'wrap' }}>
                    {Array.from({ length: sess.disc_count }, (_, idx) => (
                      <button
                        key={idx}
                        type="button"
                        className={st.slotBtn}
                        onClick={() => discMut.mutate(idx)}
                      >
                        Disc {idx + 1}
                        {sess.active_disc_index === idx ? ' ✓' : ''}
                      </button>
                    ))}
                  </div>
                ) : null}
              </section>
            )}

            {!remote && !remotePlay && !crashed && sess ? (
              <section className={st.drawerCard} aria-label="Handoff and co-op">
                <div className={st.drawerTitle}>
                  <span>Handoff &amp; Co-op</span>
                  <Badge tone={sess.coop_available ? 'yes' : undefined}>
                    {sess.coop_available ? `Up to ${sess.max_players}P` : '1P'}
                  </Badge>
                </div>
                <div style={{ display: 'flex', gap: '0.45rem', flexWrap: 'wrap' }}>
                  <button
                    type="button"
                    className={k.btn}
                    onClick={() => helpMut.mutate()}
                    disabled={helpMut.isPending}
                  >
                    Ask for help (Handoff)
                  </button>
                  {sess.coop_available ? (
                    <button
                      type="button"
                      className={k.btn}
                      onClick={() => {
                        askSeats();
                        flash('Press a button on the other controller.');
                      }}
                    >
                      Add a player here
                    </button>
                  ) : null}
                </div>
                {Object.entries(sess.slots ?? {}).filter(([slotKey]) => Number(slotKey) > 1)
                  .length > 0 ? (
                  <div style={{ display: 'flex', gap: '0.35rem', flexWrap: 'wrap' }}>
                    {Object.entries(sess.slots)
                      .filter(([slotKey]) => Number(slotKey) > 1)
                      .map(([slotKey]) => {
                        const slotNum = Number(slotKey);
                        return (
                          <button
                            key={slotKey}
                            type="button"
                            className={st.quickPill}
                            onClick={() => coopLeaveMut.mutate(slotNum)}
                          >
                            P{slotNum}: {players[slotKey]} ×
                          </button>
                        );
                      })}
                  </div>
                ) : null}
                {(sess.insurance_checkpoints ?? []).length > 0 ? (
                  <div style={{ display: 'flex', gap: '0.35rem', flexWrap: 'wrap' }}>
                    {sess.insurance_checkpoints.map((cp, idx) => (
                      <button
                        key={cp.created_at}
                        type="button"
                        className={st.quickPill}
                        onClick={() => restoreInsMut.mutate(idx)}
                      >
                        Undo handoff #{idx + 1}
                      </button>
                    ))}
                  </div>
                ) : null}
              </section>
            ) : null}
          </aside>
        ) : null}
      </div>

      {padModalOpen ? <ControllerModal onClose={() => setPadModalOpen(false)} /> : null}
    </div>
  );
}
