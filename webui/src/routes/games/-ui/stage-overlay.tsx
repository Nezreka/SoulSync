/**
 * What's over the picture while a game plays: the sign for a connection that's
 * struggling or being made again, a paused game with its way back, and in
 * fullscreen the controls that are otherwise around the picture. Before, a
 * game in fullscreen had no pause, save or end without leaving it.
 */

import { type ReactNode, useEffect, useRef } from 'react';

import styles from './stage-overlay.module.css';
import { type EasedStream, easedWords, type LinkQuality } from './stream-stats';

export interface StageAction {
  id: string;
  label: string;
  onPress: () => void;
  disabled?: boolean;
  /** pressed in, for one that's on or off */
  on?: boolean;
  /** what ends the game, kept apart */
  danger?: boolean;
}

const LINK_WORDS: Record<Exclude<LinkQuality, 'good'>, string> = {
  fair: 'Connection unsteady',
  poor: 'Poor connection',
};

export function StageOverlay({
  title,
  fullscreen,
  shown,
  atTop,
  reconnecting,
  linkQuality,
  eased,
  paused,
  onResume,
  resuming,
  warning,
  words,
  actions,
}: {
  title: string;
  fullscreen: boolean;
  shown: boolean;
  /** the controls sit at the top: at the bottom is the PC's own taskbar */
  atTop?: boolean;
  reconnecting: boolean;
  linkQuality: LinkQuality;
  /** the picture just got smaller, because the network is slow */
  eased?: EasedStream | null;
  paused: boolean;
  /** absent for someone who can't (a second player) */
  onResume?: () => void;
  resuming?: boolean;
  warning?: ReactNode;
  /** what the page just said ([useStageWords]): in fullscreen it's only seen here */
  words?: string | null;
  actions: StageAction[];
}) {
  const resumeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (paused) resumeRef.current?.focus({ preventScroll: true });
  }, [paused]);
  return (
    <>
      <div
        className={styles.signs}
        data-below={fullscreen && shown && atTop ? 'true' : undefined}
        data-full={fullscreen ? 'true' : undefined}
        aria-live="polite"
      >
        {reconnecting ? (
          <span className={styles.sign} data-tone="warn" data-stage-sign="reconnecting">
            <span className={styles.spin} aria-hidden="true" />
            Connection lost, reconnecting…
          </span>
        ) : eased ? (
          <span className={styles.sign} data-tone="warn" data-stage-sign="eased">
            {easedWords(eased)}
          </span>
        ) : linkQuality !== 'good' ? (
          <span
            className={styles.sign}
            data-tone={linkQuality === 'poor' ? 'bad' : 'warn'}
            data-stage-sign="link"
          >
            <span className={styles.bars} data-quality={linkQuality} aria-hidden="true">
              <i />
              <i />
              <i />
            </span>
            {LINK_WORDS[linkQuality]}
          </span>
        ) : null}
        {warning ? (
          <span className={styles.sign} data-tone="bad" data-stage-sign="warning">
            {warning}
          </span>
        ) : null}
        {fullscreen && words ? (
          <span className={styles.sign} data-stage-sign="words">
            {words}
          </span>
        ) : null}
      </div>

      {paused && !reconnecting ? (
        <div className={styles.paused} data-stage-paused>
          <strong>Paused</strong>
          {onResume ? (
            <button
              ref={resumeRef}
              type="button"
              className={styles.resume}
              disabled={resuming}
              onClick={onResume}
              data-nav
            >
              {resuming ? 'Resuming…' : 'Resume'}
            </button>
          ) : (
            <span>The player who started it can resume.</span>
          )}
        </div>
      ) : null}

      {fullscreen ? (
        <div
          className={styles.bar}
          data-shown={shown ? 'true' : undefined}
          data-top={atTop ? 'true' : undefined}
          data-stage-bar
          role="toolbar"
          aria-label="Game controls"
        >
          <span className={styles.title}>{title}</span>
          {actions.map((a) => (
            <button
              key={a.id}
              type="button"
              className={styles.action}
              data-danger={a.danger ? 'true' : undefined}
              aria-pressed={a.on}
              disabled={a.disabled}
              onClick={(e) => {
                // the keys go back to the game: Enter is its Start button
                e.currentTarget.blur();
                a.onPress();
              }}
              data-nav
            >
              {a.label}
            </button>
          ))}
        </div>
      ) : null}
    </>
  );
}
