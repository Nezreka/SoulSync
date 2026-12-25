/**
 * Desktop Server-Hosted Play Surface (/games/play/$sessionId — P3 + P4).
 *
 * WebRTC low-latency player (pinned H.264, 2s IDR, 0 B-frames, playoutDelayHint=0),
 * unreliable DataChannel input (Gamepad API + keyboard), opt-in Telemetry HUD,
 * Save State / Instant Resume / Multi-Disc swap, Ask for Help + Handoff +
 * Insurance restore, more players on this screen (P2-P4), and session chat.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import {
  endGameSession,
  fetchControllerProfiles,
  fetchGameChat,
  fetchGameSession,
  fetchProfileNames,
  isRemoteGameSession,
  leaveGameCoop,
  openGameHelp,
  parkGameSession,
  pauseGameSession,
  postGameChat,
  restoreGameInsurance,
  resumeGameSession,
  saveControllerProfile,
  saveGameSessionState,
  swapGameDisc,
} from '../-games.api';
import { seatNames } from '../-games.seats';
import { GameHudLines } from './game-hud';
import { GameStageMessage } from './game-stage-message';
import styles from './games.module.css';
import { LatencyTestMarker } from './latency-test-marker';
import { type StageAction, StageOverlay } from './stage-overlay';
import { useEndedElsewhere } from './use-ended-elsewhere';
import { useExtraPlayers } from './use-extra-players';
import { buildKeyMap, useGamesWebRtc } from './use-games-webrtc';
import { useStagePads, useAsPlayStation } from './use-stage-pads';
import { useStagePcTools } from './use-stage-pc-tools';
import { useStagePs5Tools } from './use-stage-ps5-tools';
import { useStageScreen } from './use-stage-screen';
import { useStageWords } from './use-stage-words';
import { useStartGame } from './use-start-game';
import { useTwice } from './use-twice';

const REBINDABLE_BUTTONS: ReadonlyArray<readonly [string, number]> = [
  ['B (South)', 0],
  ['A (East)', 8],
  ['Y (West)', 1],
  ['X (North)', 9],
  ['L', 10],
  ['R', 11],
  ['Start', 3],
  ['Select', 2],
  ['Up', 4],
  ['Down', 5],
  ['Left', 6],
  ['Right', 7],
];

/** where the controller is, in a handoff */
const WHO_HAS_IT: Record<string, string> = {
  HOST_DRIVING: 'You have the controller',
  HELP_OPEN: 'Waiting for help',
  PREFLIGHT_LOCKED: 'Someone is getting ready',
  GUEST_DRIVING: 'Someone else has it',
};

export function GamesPlayPage({ sessionId }: { sessionId: string }) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const videoRef = useRef<HTMLVideoElement | null>(null);
  const stageRef = useRef<HTMLDivElement | null>(null);
  const [hudOpen, setHudOpen] = useState(false);
  const [controlsOpen, setControlsOpen] = useState(false);
  const [bindingBit, setBindingBit] = useState<number | null>(null);
  const [customKeys, setCustomKeys] = useState<Record<string, number>>({});
  const [chatInput, setChatInput] = useState('');
  const [words, sayOnPicture] = useStageWords();
  const tell = (
    message: string,
    type: 'success' | 'error' | 'info',
    inFullscreen: string = message,
  ) => {
    window.showToast?.(message, type);
    sayOnPicture(inFullscreen);
  };

  const sessionQuery = useQuery({
    queryKey: ['games', 'session', sessionId],
    queryFn: () => fetchGameSession(sessionId),
    refetchInterval: 3000,
  });
  const controllersQuery = useQuery({
    queryKey: ['games', 'controllers'],
    queryFn: fetchControllerProfiles,
    staleTime: 60_000,
  });
  const chatQuery = useQuery({
    queryKey: ['games', 'session', sessionId, 'chat'],
    queryFn: () => fetchGameChat(sessionId),
    refetchInterval: 3000,
  });

  const namesQuery = useQuery({
    queryKey: ['games', 'profile-names'],
    queryFn: fetchProfileNames,
    staleTime: 60_000,
  });
  const profileNames = namesQuery.data ?? new Map<number, string>();

  const activeSystemCode = sessionQuery.data?.session.system_code ?? '';
  useEffect(() => {
    const list = controllersQuery.data?.profiles ?? [];
    const match =
      list.find((p) => p.system_code === activeSystemCode) ??
      list.find((p) => p.system_code === 'default');
    if (match?.mapping?.keys) {
      setCustomKeys(match.mapping.keys);
    }
  }, [controllersQuery.data, activeSystemCode]);

  useEffect(() => {
    if (bindingBit === null) return;
    const onCapture = (event: KeyboardEvent) => {
      event.preventDefault();
      event.stopPropagation();
      if (event.code === 'Escape') {
        setBindingBit(null);
        return;
      }
      setCustomKeys((prev) => {
        const next: Record<string, number> = {};
        for (const [k, b] of Object.entries(prev)) {
          if (b !== bindingBit) next[k] = b;
        }
        next[event.code] = bindingBit;
        return next;
      });
      setBindingBit(null);
    };
    window.addEventListener('keydown', onCapture, true);
    return () => window.removeEventListener('keydown', onCapture, true);
  }, [bindingBit]);

  const isPlayStationRemote =
    isRemoteGameSession(sessionId) && (activeSystemCode === 'ps5' || activeSystemCode === 'ps4');
  const isPcRemote = isRemoteGameSession(sessionId) && activeSystemCode === 'pc';
  const padKinds = Boolean(sessionQuery.data?.session.remote_pad_kinds);
  const [asPlayStation, toggleAsPlayStation] = useAsPlayStation();
  const [pcKeyboardOn, setPcKeyboardOn] = useState(true);
  const [typeInGame, setTypeInGame] = useState(false);
  const latencyFlashRef = useRef<() => void>(() => {});

  const { takeSeat, freeSeat } = useExtraPlayers({
    sessionId,
    session: sessionQuery.data?.session,
    say: (message) => tell(message, 'success'),
  });
  const {
    retry,
    dropSeat,
    askSeats,
    streamState,
    statusMessage,
    gamepadConnected,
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
    sessionId,
    handoffEpoch: sessionQuery.data?.session.handoff_epoch ?? 1,
    keyOverrides: customKeys,
    disableRetroKeyboard: typeInGame || (isPcRemote && pcKeyboardOn),
    asPlayStation: isPcRemote && padKinds && asPlayStation,
    wholeDualSense: isPlayStationRemote || (isPcRemote && padKinds && asPlayStation),
    onInputPress: () => latencyFlashRef.current(),
    onHungUp: async () => !(await sessionQuery.refetch()).isError,
    takeSeat,
    freeSeat,
    videoRef,
  });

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
    say: (message, isError, inFullscreen) =>
      tell(message, isError ? 'error' : 'success', inFullscreen),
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

  const saveControlsMut = useMutation({
    mutationFn: () =>
      saveControllerProfile({
        name: `${activeSystemCode || 'default'} custom`,
        system_code: activeSystemCode || 'default',
        mapping: { keys: customKeys },
        rumble_enabled: true,
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'controllers'] });
      tell('Controller bindings saved.', 'success');
    },
  });

  // Hotkey F9 toggles the Telemetry HUD (§6).
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'F9') {
        event.preventDefault();
        setHudOpen((prev) => !prev);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const failed = (what: string) => (err: unknown) =>
    tell(err instanceof Error ? err.message : what, 'error');
  const refreshSession = () =>
    queryClient.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
  // the answer is waited for, so the button never says the old thing
  const pauseMut = useMutation({
    mutationFn: () => pauseGameSession(sessionId),
    onSuccess: refreshSession,
    onError: failed("The game couldn't be paused."),
  });
  const resumeMut = useMutation({
    mutationFn: () => resumeGameSession(sessionId),
    onSuccess: refreshSession,
    onError: failed("The game couldn't be resumed."),
  });
  const parkMut = useMutation({
    mutationFn: () => parkGameSession(sessionId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      tell('Session parked — Instant Resume snapshot saved.', 'success');
      void navigate({ to: '/games' });
    },
    onError: failed("The game couldn't be parked."),
  });
  const endMut = useMutation({
    mutationFn: (rest: boolean) => endGameSession(sessionId, rest),
    onSuccess: (_res, rest) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      tell(rest ? 'It’s going to rest mode.' : 'Session ended.', 'info');
      void navigate({ to: '/games' });
    },
  });
  const rest = useTwice(() => endMut.mutate(true));
  // it crashed under us: the page stays, says why, and starts it again
  const crashed = sessionQuery.data?.session.stopped ?? null;
  const again = useStartGame({ again: true });
  useEndedElsewhere(
    sessionQuery.data?.session.state,
    endMut.isPending || endMut.isSuccess || !!crashed,
    () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      void navigate({ to: '/games' });
    },
  );
  const saveStateMut = useMutation({
    mutationFn: () => saveGameSessionState(sessionId, 0),
    onSuccess: () => tell('State saved.', 'success'),
    onError: failed("That state couldn't be saved."),
  });
  const discMut = useMutation({
    mutationFn: (idx: number) => swapGameDisc(sessionId, idx),
    onSuccess: (_res, idx) => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      tell(`Swapped to Disc ${idx + 1}.`, 'success');
    },
  });
  const helpMut = useMutation({
    mutationFn: () => openGameHelp(sessionId),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'session', sessionId] });
      tell('Help request opened — watchers can accept and run preflight.', 'info');
    },
  });
  const restoreInsMut = useMutation({
    mutationFn: (idx: number) => restoreGameInsurance(sessionId, idx),
    onSuccess: (res) => {
      tell(
        res.loaded
          ? 'Restored pre-handoff insurance checkpoint.'
          : res.toast || res.error || 'Could not restore.',
        res.loaded ? 'success' : 'error',
      );
    },
  });
  const coopLeaveMut = useMutation({
    mutationFn: (slot: number) => leaveGameCoop(sessionId, slot),
    onSuccess: (_res, slot) => {
      dropSeat(slot);
      void refreshSession();
    },
    onError: failed("That player couldn't be removed."),
  });
  const chatMut = useMutation({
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
        <Skeleton style={{ height: 360, borderRadius: 14 }} />
      </PageFrame>
    );
  }

  const sess = sessionQuery.data?.session;
  // a PS5 or PC stream: no states, pause or park of ours, and the console's
  // own reason when it ends
  const remotePlay = isRemoteGameSession(sessionId);
  const remoteQuit = remotePlay
    ? ((sess as { remote_quit_reason?: string | null } | undefined)?.remote_quit_reason ?? null)
    : null;
  if (!sess) {
    return (
      <PageFrame>
        <PageHeader title="Session not found" />
        <p className={styles.empty}>
          That play session has ended. <Link to="/games">Back to Games</Link>
        </p>
      </PageFrame>
    );
  }

  const paused = sess.state === 'paused';
  const picture = !crashed && (streamState === 'live' || streamState === 'reconnecting');
  const stageActions: StageAction[] = [
    ...(remotePlay
      ? []
      : [
          paused
            ? { id: 'resume', label: 'Resume', onPress: () => resumeMut.mutate() }
            : { id: 'pause', label: 'Pause', onPress: () => pauseMut.mutate() },
          { id: 'save', label: 'Save state', onPress: () => saveStateMut.mutate() },
        ]),
    ...(isPcRemote
      ? [{ id: 'mouse', label: 'Lock mouse', onPress: togglePcPointerLock, on: pcPointerLocked }]
      : []),
    ...pads.actions,
    { id: 'hud', label: 'Stats', onPress: () => setHudOpen((v) => !v), on: hudOpen },
    { id: 'window', label: 'Exit fullscreen', onPress: toggleFullscreen },
    ...(sess.remote_can_rest
      ? [{ id: 'rest', label: rest.armed ? 'Press again' : 'Rest mode', onPress: rest.press }]
      : []),
    { id: 'end', label: 'End game', onPress: () => endMut.mutate(false), danger: true },
  ];

  const messages = chatQuery.data?.messages ?? [];
  const quickActions = chatQuery.data?.quick_actions ?? sessionQuery.data?.quick_actions ?? [];

  return (
    <PageFrame>
      <PageHeader
        title={sess.game_name}
        subtitle={`${sess.system_code.toUpperCase()} · ${sess.core_id} · ${sess.viewer_count} watching`}
        actions={
          <div className={styles.actionRow}>
            <Badge tone={sess.state === 'playing' ? 'success' : 'warning'}>{sess.state}</Badge>
            <button className={styles.buttonPlain} type="button" onClick={toggleFullscreen}>
              Fullscreen
            </button>
            <button
              className={styles.buttonPlain}
              type="button"
              aria-pressed={hudOpen}
              title="Delay, frames and connection (F9)"
              onClick={() => setHudOpen((v) => !v)}
            >
              {hudOpen ? 'Hide stats' : 'Stats'}
            </button>
            <button
              className={styles.buttonPlain}
              type="button"
              onClick={() => setControlsOpen((prev) => !prev)}
            >
              {controlsOpen ? 'Hide controls' : 'Controls'}
            </button>
            {isPcRemote ? (
              <>
                <button
                  className={pcPointerLocked ? styles.button : styles.buttonPlain}
                  type="button"
                  data-pc-mouse-lock
                  title="Lock pointer to the video for relative FPS camera mouse movement (Esc unlocks)"
                  onClick={togglePcPointerLock}
                >
                  {pcPointerLocked ? 'Mouse locked (Esc)' : 'Mouse lock'}
                </button>
                <button
                  className={pcKeyboardEnabled ? styles.button : styles.buttonPlain}
                  type="button"
                  data-pc-keyboard-toggle
                  title="Forward keyboard keys directly to the remote PC (F9 still toggles HUD)"
                  onClick={togglePcKeyboard}
                >
                  {pcKeyboardEnabled ? 'PC keyboard ✓' : 'PC keyboard off'}
                </button>
              </>
            ) : null}
            {pads.choice ? (
              <button
                className={pads.choice.on ? styles.button : styles.buttonPlain}
                type="button"
                data-pc-pad-kind
                title={pads.choice.title}
                onClick={pads.choice.press}
              >
                {pads.choice.label}
              </button>
            ) : null}
            {liveTelemetry?.host?.keyboard ? (
              <button
                className={typeInGame ? styles.button : styles.buttonPlain}
                type="button"
                aria-pressed={typeInGame}
                title="Your keyboard types in the game instead of playing as a controller"
                onClick={() => setTypeInGame((on) => !on)}
              >
                {typeInGame ? 'Typing in the game ✓' : 'Type in the game'}
              </button>
            ) : null}
            {isPlayStationRemote ? (
              <button
                className={styles.buttonPlain}
                type="button"
                data-ps5-touchpad-click
                title="Press or hold the PS5 touchpad button"
                {...touchpadClickButtonProps}
              >
                Touchpad click
              </button>
            ) : null}
            {pads.hid ? (
              <button
                className={pads.hid.on ? styles.button : styles.buttonPlain}
                type="button"
                data-dualsense-webhid
                title={pads.hid.title}
                onClick={pads.hid.press}
              >
                {pads.hid.label}
              </button>
            ) : null}
            {remotePlay || crashed ? null : (
              <>
                <button
                  className={styles.buttonPlain}
                  type="button"
                  onClick={() => saveStateMut.mutate()}
                >
                  Save state
                </button>
                <button
                  className={paused ? styles.button : styles.buttonPlain}
                  type="button"
                  disabled={pauseMut.isPending || resumeMut.isPending}
                  onClick={() => (paused ? resumeMut : pauseMut).mutate()}
                >
                  {paused ? 'Resume' : 'Pause'}
                </button>
                <button
                  className={styles.buttonPlain}
                  type="button"
                  onClick={() => parkMut.mutate()}
                >
                  Park &amp; Resume later
                </button>
              </>
            )}
            {sess.remote_can_rest ? (
              <button
                className={styles.buttonPlain}
                type="button"
                data-remote-rest
                title="Stop streaming and put the console to sleep"
                onClick={rest.press}
              >
                {rest.armed ? 'Press again to put it to sleep' : 'Rest mode'}
              </button>
            ) : null}
            <button className={styles.button} type="button" onClick={() => endMut.mutate(false)}>
              End session
            </button>
          </div>
        }
      />

      <div className={styles.playerLayout}>
        <div className={styles.page}>
          <div
            className={styles.viewportWrap}
            ref={stageRef}
            data-games-player-viewport
            data-pointer-hidden={pointerShown ? undefined : 'true'}
          >
            <video
              ref={videoRef}
              className={`${styles.viewportVideo} ${
                (liveTelemetry?.host?.is_2d ?? Boolean(sess.is_2d))
                  ? styles.viewportVideoPixelated
                  : ''
              }`}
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
              <div className={styles.viewportPlaceholder}>
                <GameStageMessage
                  state={crashed ? 'simulator' : streamState}
                  unavailable={crashed ? 'host_failed' : unavailable}
                  message={remoteQuit ?? crashed ?? statusMessage}
                  controller={
                    gamepadConnected
                      ? 'Controller connected'
                      : 'Connect a controller, or use the keyboard (arrows + Z / X / Enter)'
                  }
                  settingsHref={appURL('/settings?media=games&tab=library&view=emulation')}
                />
                {crashed && sess.host_profile_id === sessionQuery.data?.current_profile_id ? (
                  <button
                    type="button"
                    className={styles.button}
                    disabled={again.starting}
                    onClick={() => again.play(sess.game_id)}
                  >
                    {again.label('Start it again')}
                  </button>
                ) : retry ? (
                  <button type="button" className={styles.button} onClick={retry.run}>
                    {retry.label}
                  </button>
                ) : null}
              </div>
            ) : null}
            {sess.driver_profile_id !== sess.host_profile_id ? (
              <div className={styles.driverBanner}>Someone else has the controller</div>
            ) : null}
            {hudOpen ? (
              <div className={styles.hudOverlay} data-games-telemetry-hud>
                <GameHudLines
                  telemetry={liveTelemetry}
                  fallback={sess.telemetry}
                  remote={sess.remote_stream}
                  latencyTestOn={latencyTestOn}
                  onToggleLatencyTest={toggleLatencyTest}
                />
                {remotePlay ? null : (
                  <span>
                    Server CPU: {sess.cpu_cost_pct}% · GPU enc: {sess.gpu_encode_pct}%
                  </span>
                )}
              </div>
            ) : null}
            <StageOverlay
              title={sess.game_name}
              fullscreen={fullscreen}
              shown={controlsShown}
              atTop={isPcRemote}
              reconnecting={streamState === 'reconnecting'}
              linkQuality={picture && streamState === 'live' ? linkQuality : 'good'}
              eased={picture ? eased : null}
              paused={paused && picture}
              onResume={() => resumeMut.mutate()}
              resuming={resumeMut.isPending}
              warning={
                liveTelemetry?.host?.save_error
                  ? "The game's own save isn't reaching the server's disk"
                  : null
              }
              words={words}
              actions={stageActions}
            />
          </div>

          {controlsOpen ? (
            <section className={styles.panelCard}>
              <div className={styles.wishlistTitleRow}>
                <strong>Custom keyboard bindings ({sess.system_code.toUpperCase()})</strong>
                <div className={styles.actionRow}>
                  <button
                    className={styles.buttonPlain}
                    type="button"
                    onClick={() => setCustomKeys({})}
                  >
                    Reset defaults
                  </button>
                  <button
                    className={styles.button}
                    type="button"
                    disabled={saveControlsMut.isPending}
                    onClick={() => saveControlsMut.mutate()}
                  >
                    {saveControlsMut.isPending ? 'Saving…' : 'Save profile'}
                  </button>
                </div>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, marginTop: 8 }}>
                {REBINDABLE_BUTTONS.map(([label, bit]) => {
                  const merged = buildKeyMap(customKeys);
                  const bound =
                    Object.entries(merged)
                      .filter(([, b]) => b === bit)
                      .map(([code]) => code)
                      .slice(-1)[0] ?? 'Unbound';
                  return (
                    <button
                      key={bit}
                      type="button"
                      className={styles.buttonPlain}
                      onClick={() => setBindingBit(bindingBit === bit ? null : bit)}
                    >
                      {label}: {bindingBit === bit ? 'Press a key…' : bound}
                    </button>
                  );
                })}
              </div>
            </section>
          ) : null}

          {sess.disc_count > 1 ? (
            <section className={styles.panelCard}>
              <div className={styles.wishlistTitleRow}>
                <strong>
                  Disc {sess.active_disc_index + 1} of {sess.disc_count}
                </strong>
                <button
                  type="button"
                  className={styles.button}
                  disabled={discMut.isPending}
                  onClick={() => discMut.mutate((sess.active_disc_index + 1) % sess.disc_count)}
                >
                  Next disc
                </button>
                {Array.from({ length: sess.disc_count }, (_, idx) => (
                  <button
                    key={idx}
                    type="button"
                    className={idx === sess.active_disc_index ? styles.button : styles.buttonPlain}
                    onClick={() => discMut.mutate(idx)}
                  >
                    Disc {idx + 1}
                  </button>
                ))}
              </div>
            </section>
          ) : null}
        </div>

        <aside className={styles.sidePanel}>
          <section className={styles.panelCard}>
            <div className={styles.wishlistTitleRow}>
              <strong>Help &amp; Handoff</strong>
              <Badge tone="neutral">{WHO_HAS_IT[sess.handoff_state] ?? sess.handoff_state}</Badge>
            </div>
            <div className={styles.actionRow}>
              <button
                className={styles.buttonPlain}
                type="button"
                disabled={!!crashed || sess.handoff_state !== 'HOST_DRIVING'}
                onClick={() => helpMut.mutate()}
              >
                Ask for help
              </button>
              <Link
                className={styles.buttonPlain}
                to="/games/watch/$sessionId"
                params={{ sessionId }}
              >
                Spectator view
              </Link>
            </div>
            {sess.insurance_checkpoints.length > 0 ? (
              <div className={styles.page}>
                <span className={styles.recentMeta}>Insurance checkpoints (undo helper):</span>
                {sess.insurance_checkpoints.map((cp) => (
                  <button
                    key={cp.index}
                    type="button"
                    className={styles.buttonPlain}
                    onClick={() => restoreInsMut.mutate(cp.index)}
                  >
                    Restore: {cp.label}
                  </button>
                ))}
              </div>
            ) : null}
          </section>

          <section className={styles.panelCard}>
            <div className={styles.wishlistTitleRow}>
              <strong>Controller slots</strong>
              <Badge tone={sess.coop_available ? 'success' : 'neutral'}>
                {sess.coop_available ? `Up to ${sess.max_players}P co-op` : '1P only'}
              </Badge>
            </div>
            {Object.entries(seatNames(sess.slots, profileNames)).map(([slot, name]) => (
              <div key={slot} className={styles.recentRow}>
                <span>
                  P{slot}: {name}
                </span>
                {slot !== '1' ? (
                  <button
                    type="button"
                    className={styles.buttonPlain}
                    onClick={() => coopLeaveMut.mutate(Number(slot))}
                  >
                    Boot
                  </button>
                ) : null}
              </div>
            ))}
            {sess.coop_available && !crashed ? (
              <button
                type="button"
                className={styles.buttonPlain}
                onClick={() => {
                  askSeats();
                  tell('Press a button on the other controller.', 'info');
                }}
              >
                Add a player here
              </button>
            ) : null}
          </section>

          <section className={styles.panelCard}>
            <strong>Session chat ({sess.viewer_count} watching)</strong>
            <div className={styles.actionRow}>
              {quickActions.map((qa) => (
                <button
                  key={qa.id}
                  type="button"
                  className={styles.buttonPlain}
                  onClick={() => chatMut.mutate({ body: qa.label, kind: 'quick_action' })}
                >
                  {qa.label}
                </button>
              ))}
            </div>
            <ul className={styles.chatList}>
              {messages.map((m) => (
                <li key={m.id} className={styles.chatRow}>
                  <b>{profileNames.get(m.profile_id) ?? 'Someone'}:</b> {m.body}
                </li>
              ))}
            </ul>
            <form
              className={styles.actionRow}
              onSubmit={(event) => {
                event.preventDefault();
                if (chatInput.trim()) chatMut.mutate({ body: chatInput.trim() });
              }}
            >
              <input
                className={styles.searchInput}
                type="text"
                value={chatInput}
                onChange={(e) => setChatInput(e.target.value)}
                placeholder="Say something…"
                aria-label="Session chat message"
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
