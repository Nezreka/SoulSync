import { useTranslation } from '@/i18n';

import type { DelayParams, DelayTime, RenderFx } from '../-sample-studio.types';

import styles from './sample-studio-page.module.css';

interface FxPanelProps {
  fx: RenderFx;
  onChange: (fx: RenderFx) => void;
  /** Delay is beat-synced — it needs a known BPM (target or analyzed). */
  bpmKnown: boolean;
  disabled: boolean;
}

const DELAY_TIMES: DelayTime[] = ['1/4', '1/8', '1/2'];
const DEFAULT_DELAY: DelayParams = { time: '1/4', feedback: 0.35, mix: 0.25 };

/**
 * Render-funnel FX: peak normalize, reverse, edge fade, reverb space, and
 * beat-synced delay. Same plain language as the pitch/tempo panel; every
 * param flows identically to preview and save.
 */
export function FxPanel({ fx, onChange, bpmKnown, disabled }: FxPanelProps) {
  const { t } = useTranslation();
  const set = (patch: Partial<RenderFx>) => onChange({ ...fx, ...patch });
  const setDelay = (patch: Partial<DelayParams>) =>
    set({ delay: { ...(fx.delay ?? DEFAULT_DELAY), ...patch } });
  const delayOn = fx.delay != null;
  const spaceOn = fx.space != null;

  return (
    <div className={styles.pitchPanel}>
      <div className={styles.pitchRow}>
        <button
          type="button"
          className={styles.transportBtn}
          data-on={fx.normalize}
          disabled={disabled}
          onClick={() => set({ normalize: !fx.normalize })}
          title={t('sampleStudio.fx.normalizeTitle', {
            defaultValue: 'Match the loudest peak to full scale',
          })}
          aria-pressed={fx.normalize}
        >
          {fx.normalize ? '◉' : '○'}{' '}
          {t('sampleStudio.fx.normalize', { defaultValue: 'Peak normalize' })}
        </button>
        <span className={styles.pitchValue}>
          {t('sampleStudio.fx.normalizeHint', {
            defaultValue: 'loudest peak to full scale — not a loudness boost',
          })}
        </span>
      </div>

      <div className={styles.pitchRow}>
        <button
          type="button"
          className={styles.transportBtn}
          data-on={fx.reverse}
          disabled={disabled}
          onClick={() => set({ reverse: !fx.reverse })}
          title={t('sampleStudio.fx.reverseTitle', { defaultValue: 'Play the chop backwards' })}
          aria-pressed={fx.reverse}
        >
          {fx.reverse ? '◉' : '○'} {t('sampleStudio.fx.reverse', { defaultValue: 'Reverse' })}
        </button>
        <span className={styles.pitchValue}>
          {t('sampleStudio.fx.reverseHint', { defaultValue: 'flips the chop end to front' })}
        </span>
      </div>

      <div className={styles.pitchRow}>
        <label className={styles.pitchLabel}>
          {t('sampleStudio.fx.fade', { defaultValue: 'Fade' })}
          <input
            type="range"
            min={0.5}
            max={1000}
            step={0.5}
            value={fx.fadeMs}
            disabled={disabled}
            onChange={(e) => set({ fadeMs: Number(e.target.value) })}
            className={styles.sliderCtl}
            aria-label={t('sampleStudio.fx.fadeAria', {
              defaultValue: 'Fade length in milliseconds',
            })}
          />
        </label>
        <span className={styles.pitchValue}>
          {t('sampleStudio.fx.fadeValue', {
            defaultValue: '{{ms}} ms in/out — so it never clicks',
            ms: fx.fadeMs,
          })}
        </span>
      </div>

      <div className={styles.pitchRow}>
        <button
          type="button"
          className={styles.transportBtn}
          data-on={spaceOn}
          disabled={disabled}
          onClick={() => set({ space: spaceOn ? null : 0.5 })}
          title={t('sampleStudio.fx.spaceTitle', { defaultValue: 'A little room on the chop' })}
          aria-pressed={spaceOn}
        >
          {spaceOn ? '◉' : '○'} {t('sampleStudio.fx.space', { defaultValue: 'Space' })}
        </button>
        {spaceOn && (
          <>
            <input
              type="range"
              min={0.2}
              max={1.5}
              step={0.05}
              value={fx.space ?? 0.5}
              disabled={disabled}
              onChange={(e) => set({ space: Number(e.target.value) })}
              className={styles.sliderCtl}
              aria-label={t('sampleStudio.fx.spaceAria', {
                defaultValue: 'Reverb length in seconds',
              })}
            />
            <span className={styles.pitchValue}>
              {t('sampleStudio.fx.spaceValue', {
                defaultValue: '{{seconds}} s of room',
                seconds: (fx.space ?? 0.5).toFixed(2),
              })}
            </span>
          </>
        )}
        {!spaceOn && (
          <span className={styles.pitchValue}>
            {t('sampleStudio.fx.spaceOff', { defaultValue: 'dry — no reverb' })}
          </span>
        )}
      </div>

      <div className={styles.pitchRow}>
        <button
          type="button"
          className={styles.transportBtn}
          data-on={delayOn}
          disabled={disabled || !bpmKnown}
          onClick={() => set({ delay: delayOn ? null : { ...DEFAULT_DELAY } })}
          title={
            bpmKnown
              ? t('sampleStudio.fx.delayOnTitle', { defaultValue: 'Echo that follows the beat' })
              : t('sampleStudio.fx.delayOffTitle', {
                  defaultValue: "Delay follows the beat — it needs the track's tempo first",
                })
          }
          aria-pressed={delayOn}
        >
          {delayOn ? '◉' : '○'} {t('sampleStudio.fx.delay', { defaultValue: 'Delay' })}
        </button>
        {!bpmKnown ? (
          <span className={styles.pitchValue}>
            {t('sampleStudio.fx.delayNeedsTempo', {
              defaultValue: "needs the track's tempo — analyzing when you open it",
            })}
          </span>
        ) : delayOn ? (
          <>
            <select
              value={fx.delay?.time ?? '1/4'}
              disabled={disabled}
              onChange={(e) => setDelay({ time: e.target.value as DelayTime })}
              className={styles.bpmInput}
              aria-label={t('sampleStudio.fx.delayTimeAria', { defaultValue: 'Delay time' })}
            >
              {DELAY_TIMES.map((dt) => (
                <option key={dt} value={dt}>
                  {dt}
                </option>
              ))}
            </select>
            <input
              type="range"
              min={0}
              max={0.99}
              step={0.01}
              value={fx.delay?.feedback ?? DEFAULT_DELAY.feedback}
              disabled={disabled}
              onChange={(e) => setDelay({ feedback: Number(e.target.value) })}
              className={styles.sliderCtl}
              aria-label={t('sampleStudio.fx.feedbackAria', { defaultValue: 'Delay feedback' })}
              title={t('sampleStudio.fx.feedbackTitle', {
                defaultValue: 'Feedback: how much echo feeds back into itself',
              })}
            />
            <input
              type="range"
              min={0}
              max={1}
              step={0.01}
              value={fx.delay?.mix ?? DEFAULT_DELAY.mix}
              disabled={disabled}
              onChange={(e) => setDelay({ mix: Number(e.target.value) })}
              className={styles.sliderCtl}
              aria-label={t('sampleStudio.fx.mixAria', { defaultValue: 'Delay mix' })}
              title={t('sampleStudio.fx.mixTitle', {
                defaultValue: 'Mix: how loud the echo sits',
              })}
            />
            <span className={styles.pitchValue}>
              {fx.delay?.time ?? '1/4'} · fb {(fx.delay?.feedback ?? 0).toFixed(2)} · mix{' '}
              {(fx.delay?.mix ?? 0).toFixed(2)}
            </span>
          </>
        ) : (
          <span className={styles.pitchValue}>
            {t('sampleStudio.fx.delayIdle', { defaultValue: 'echo that follows the beat' })}
          </span>
        )}
      </div>

      <div className={styles.statusLine}>
        {t('sampleStudio.fx.footnote', {
          defaultValue:
            'What you hear in the preview is what lands in the stash — FX render into both.',
        })}
      </div>
    </div>
  );
}
