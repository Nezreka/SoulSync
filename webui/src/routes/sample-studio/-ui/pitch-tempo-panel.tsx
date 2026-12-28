import { useTranslation } from '@/i18n';

import styles from './sample-studio-page.module.css';

interface PitchTempoPanelProps {
  sourceBpm: number | null;
  pitchSt: number;
  targetBpm: number | null;
  onParamsChange: (pitchSt: number, targetBpm: number | null) => void;
  rendering: boolean;
  previewEngine: string | null;
  mode: 'original' | 'preview';
  onModeChange: (mode: 'original' | 'preview') => void;
  disabled: boolean;
}

/**
 * Pitch (±12 semitones) + target-BPM controls. The parent debounces changes
 * and POSTs /api/sample/preview; this panel is the controls + the
 * original/processed toggle. Time-stretch needs a known source BPM.
 */
export function PitchTempoPanel({
  sourceBpm,
  pitchSt,
  targetBpm,
  onParamsChange,
  rendering,
  previewEngine,
  mode,
  onModeChange,
  disabled,
}: PitchTempoPanelProps) {
  const { t } = useTranslation();
  const isNeutral = Math.abs(pitchSt) < 0.01 && (targetBpm == null || targetBpm === sourceBpm);

  return (
    <div className={styles.pitchPanel}>
      <div className={styles.chopTrayHeader}>
        <span>{t('sampleStudio.pitchTempo.title', { defaultValue: 'Pitch & Tempo' })}</span>
        <span className={styles.chopActions}>
          <button
            type="button"
            className={styles.transportBtn}
            data-on={mode === 'original'}
            onClick={() => onModeChange('original')}
            disabled={disabled}
          >
            {t('sampleStudio.pitchTempo.original', { defaultValue: 'Original' })}
          </button>
          <button
            type="button"
            className={styles.transportBtn}
            data-on={mode === 'preview'}
            onClick={() => onModeChange('preview')}
            disabled={disabled || isNeutral}
            title={
              isNeutral
                ? t('sampleStudio.pitchTempo.moveFirst', {
                    defaultValue: 'Move pitch or tempo first',
                  })
                : t('sampleStudio.pitchTempo.hearProcessed', {
                    defaultValue: 'Hear the processed version',
                  })
            }
          >
            {t('sampleStudio.pitchTempo.processed', { defaultValue: 'Processed' })}
          </button>
        </span>
      </div>

      <div className={styles.pitchRow}>
        <label className={styles.pitchLabel}>
          {t('sampleStudio.pitchTempo.pitch', { defaultValue: 'Pitch' })}
          <input
            type="range"
            min={-12}
            max={12}
            step={0.5}
            value={pitchSt}
            disabled={disabled}
            onChange={(e) => onParamsChange(Number(e.target.value), targetBpm)}
            className={styles.sliderCtl}
          />
        </label>
        <span className={styles.pitchValue}>{pitchSt > 0 ? `+${pitchSt}` : `${pitchSt}`} st</span>
        <button
          type="button"
          className={styles.transportBtn}
          disabled={disabled || pitchSt === 0}
          onClick={() => onParamsChange(0, targetBpm)}
          title={t('sampleStudio.pitchTempo.resetPitchTitle', { defaultValue: 'Reset pitch' })}
        >
          {t('sampleStudio.common.reset', { defaultValue: 'Reset' })}
        </button>
      </div>

      <div className={styles.pitchRow}>
        <label className={styles.pitchLabel}>
          {t('sampleStudio.pitchTempo.targetBpm', { defaultValue: 'Target BPM' })}
          <input
            type="number"
            min={20}
            max={300}
            step={1}
            value={targetBpm ?? ''}
            placeholder={sourceBpm ? String(Math.round(sourceBpm)) : '—'}
            disabled={disabled || !sourceBpm}
            onChange={(e) => {
              const v = e.target.value === '' ? null : Number(e.target.value);
              onParamsChange(pitchSt, v);
            }}
            className={styles.bpmInput}
          />
        </label>
        <span className={styles.pitchValue}>
          {sourceBpm
            ? t('sampleStudio.pitchTempo.fromBpm', {
                defaultValue: 'from {{bpm}}',
                bpm: sourceBpm.toFixed(1),
              })
            : t('sampleStudio.pitchTempo.bpmUnknown', {
                defaultValue: 'BPM unknown — analyze first',
              })}
        </span>
        <button
          type="button"
          className={styles.transportBtn}
          disabled={disabled || !sourceBpm || targetBpm === sourceBpm}
          onClick={() => onParamsChange(pitchSt, sourceBpm)}
          title={t('sampleStudio.pitchTempo.resetTempoTitle', { defaultValue: 'Reset tempo' })}
        >
          {t('sampleStudio.common.reset', { defaultValue: 'Reset' })}
        </button>
      </div>

      <div className={styles.statusLine}>
        {rendering
          ? t('sampleStudio.pitchTempo.rendering', { defaultValue: 'Rendering preview…' })
          : previewEngine
            ? t('sampleStudio.pitchTempo.rendered', {
                defaultValue: 'Preview rendered ({{engine}}) — final saves use the quality engine',
                engine:
                  previewEngine === 'rubberband'
                    ? 'Rubber Band'
                    : t('sampleStudio.pitchTempo.fastEngine', {
                        defaultValue: 'fast preview engine',
                      }),
              })
            : isNeutral
              ? t('sampleStudio.pitchTempo.moveToPreview', {
                  defaultValue: 'Move pitch or tempo to hear a processed preview',
                })
              : t('sampleStudio.pitchTempo.previewReady', {
                  defaultValue: 'Processed preview ready — toggle above to compare',
                })}
      </div>
    </div>
  );
}
