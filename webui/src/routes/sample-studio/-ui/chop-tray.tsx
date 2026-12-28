import { useMemo, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { SamplePeaks } from '../-sample-studio.types';

import { formatTime, slicesFromOnsets, suggestChops } from '../-sample-studio.helpers';
import { BoltIcon, ChevronIcon, PlayIcon } from './icons';
import styles from './sample-studio-page.module.css';

interface ChopTrayProps {
  onsets: number[];
  inPoint: number;
  outPoint: number;
  bpm: number | null;
  durationS: number;
  peaks: SamplePeaks | undefined;
  /** True once the analysis row is done (or errored) — gates suggestions. */
  analysisReady: boolean;
  onAuditionSlice: (start: number, end: number) => void;
  onMergeSlices: (start: number, end: number) => void;
  /** A suggested chop was picked: make it the loop region. */
  onUseSuggestion: (start: number, end: number) => void;
}

/**
 * Chop tray, redesigned around a guided default: the most promising regions
 * ("Suggested chops", scored by loudness × transient density on the bar
 * grid) are shown first. The full transient-slice firehose is one toggle
 * away for power users — same selection/merge mechanics as before.
 */
export function ChopTray({
  onsets,
  inPoint,
  outPoint,
  bpm,
  durationS,
  peaks,
  analysisReady,
  onAuditionSlice,
  onMergeSlices,
  onUseSuggestion,
}: ChopTrayProps) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [showAll, setShowAll] = useState(false);

  const suggestions = useMemo(
    () => (analysisReady ? suggestChops({ bpm, durationS, peaks, onsets, count: 8 }) : []),
    [analysisReady, bpm, durationS, peaks, onsets],
  );

  // "Loudest 8 bars": the single top pick of the same energy × transient
  // scorer, stretched over 8 bars — an honest jump-to-the-action button, not
  // musicology. Needs the bar grid, so it stays disabled without a tempo.
  const loudest = useMemo(
    () =>
      analysisReady
        ? suggestChops({ bpm, durationS, peaks, onsets, count: 1, barsPerChop: 8 })[0]
        : undefined,
    [analysisReady, bpm, durationS, peaks, onsets],
  );

  const slices = useMemo(
    () => slicesFromOnsets(onsets, inPoint, outPoint),
    [onsets, inPoint, outPoint],
  );

  const toggle = (i: number) => {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(i)) next.delete(i);
      else next.add(i);
      return next;
    });
  };

  const merge = () => {
    const idx = [...selected].sort((a, b) => a - b);
    if (idx.length === 0) return;
    const start = slices[idx[0]].start;
    const end = slices[idx[idx.length - 1]].end;
    onMergeSlices(start, end);
    setSelected(new Set());
  };

  return (
    <div className={styles.chopTray}>
      <div className={styles.chopTrayHeader}>
        <span>
          {t('sampleStudio.chopTray.suggestedTitle', { defaultValue: 'Suggested chops' })}{' '}
          {suggestions.length > 0 && (
            <span className={styles.resultCount}>{suggestions.length}</span>
          )}
        </span>
        <span className={styles.chopActions}>
          <button
            type="button"
            className={styles.transportBtn}
            disabled={!loudest || bpm == null}
            onClick={() => loudest && onUseSuggestion(loudest.start, loudest.end)}
            title={
              bpm == null
                ? t('sampleStudio.chopTray.loudestNoTempo', {
                    defaultValue: 'Needs the track’s tempo to count bars',
                  })
                : t('sampleStudio.chopTray.loudestHint', {
                    defaultValue:
                      'Top pick by energy × transient density — the loudest 8-bar stretch, not a music-theory verdict',
                  })
            }
          >
            <BoltIcon size={14} />
            {t('sampleStudio.chopTray.loudest', { defaultValue: 'Loudest 8 bars' })}
          </button>
        </span>
      </div>
      {!analysisReady ? (
        <div className={styles.emptyHint}>
          {t('sampleStudio.chopTray.waiting', {
            defaultValue:
              'Suggestions land with the analysis — meanwhile the waveform above is ready to chop by ear.',
          })}
        </div>
      ) : suggestions.length === 0 ? (
        <div className={styles.emptyHint}>
          {t('sampleStudio.chopTray.noCandidates', {
            defaultValue:
              'No strong candidates in this track — set the region by ear, or open all transient slices below.',
          })}
        </div>
      ) : (
        <>
          <div className={styles.chopList}>
            {suggestions.map((s, i) => (
              <div
                key={i}
                role="button"
                tabIndex={0}
                className={styles.chopChip}
                data-kind="suggested"
                onClick={() => onUseSuggestion(s.start, s.end)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onUseSuggestion(s.start, s.end);
                  }
                }}
                title={t('sampleStudio.chopTray.chipTitle', {
                  defaultValue: '{{label}} ({{from}} → {{to}}) — click to make it the loop region',
                  label: s.label,
                  from: formatTime(s.start),
                  to: formatTime(s.end),
                })}
              >
                <span className={styles.chopChipTime}>{s.label}</span>
                <button
                  type="button"
                  className={styles.chopAuditionBtn}
                  onClick={(e) => {
                    e.stopPropagation();
                    onAuditionSlice(s.start, s.end);
                  }}
                  title={t('sampleStudio.chopTray.auditionTitle', {
                    defaultValue: 'Audition {{label}} with current pitch/tempo',
                    label: s.label,
                  })}
                  aria-label={t('sampleStudio.chopTray.auditionAria', {
                    defaultValue: 'Audition {{label}}',
                    label: s.label,
                  })}
                >
                  <PlayIcon size={10} />
                </button>
              </div>
            ))}
          </div>
          <div className={styles.emptyHint}>
            {t('sampleStudio.chopTray.hint', {
              defaultValue:
                'Click a suggestion to loop it, or press play on one to hear it first with your current pitch, tempo and FX.',
            })}
          </div>
        </>
      )}

      <button
        type="button"
        className={styles.disclosureToggle}
        onClick={() => setShowAll((v) => !v)}
        aria-expanded={showAll}
      >
        <ChevronIcon open={showAll} />{' '}
        {t('sampleStudio.chopTray.allSlices', {
          defaultValue: 'All transient slices ({{count}})',
          count: slices.length,
        })}
      </button>
      {showAll && (
        <>
          <div className={styles.chopTrayHeader}>
            <span>
              {t('sampleStudio.chopTray.transientSlices', { defaultValue: 'Transient slices' })}{' '}
              <span className={styles.resultCount}>{slices.length}</span>
            </span>
            <span className={styles.chopActions}>
              <button
                type="button"
                className={styles.transportBtn}
                disabled={selected.size === 0}
                onClick={merge}
                title={t('sampleStudio.chopTray.mergeHint', {
                  defaultValue: 'Set the loop region to the selected slices',
                })}
              >
                {selected.size > 0
                  ? t('sampleStudio.chopTray.mergeLoop', {
                      defaultValue: 'Merge ({{count}}) → loop',
                      count: selected.size,
                    })
                  : t('sampleStudio.chopTray.mergeLoopEmpty', { defaultValue: 'Merge  → loop' })}
              </button>
              <button
                type="button"
                className={styles.transportBtn}
                disabled={selected.size === 0}
                onClick={() => setSelected(new Set())}
              >
                {t('sampleStudio.chopTray.clear', { defaultValue: 'Clear' })}
              </button>
            </span>
          </div>
          {slices.length === 0 ? (
            <div className={styles.emptyHint}>
              {t('sampleStudio.chopTray.noSlices', {
                defaultValue: 'No slices in the current region.',
              })}
            </div>
          ) : (
            <div className={styles.chopList}>
              {slices.map((s, i) => (
                <div
                  key={i}
                  role="button"
                  tabIndex={0}
                  className={styles.chopChip}
                  data-selected={selected.has(i)}
                  onClick={() => toggle(i)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault();
                      toggle(i);
                    }
                  }}
                  title={t('sampleStudio.chopTray.sliceTitle', {
                    defaultValue: '{{from}} → {{to}} — click to select',
                    from: formatTime(s.start),
                    to: formatTime(s.end),
                  })}
                >
                  <span className={styles.chopChipTime}>
                    {formatTime(s.start)}–{formatTime(s.end)}
                  </span>
                  <button
                    type="button"
                    className={styles.chopAuditionBtn}
                    onClick={(e) => {
                      e.stopPropagation();
                      onAuditionSlice(s.start, s.end);
                    }}
                    title={t('sampleStudio.chopTray.sliceAuditionTitle', {
                      defaultValue: 'Audition {{from}} → {{to}} with current pitch/tempo',
                      from: formatTime(s.start),
                      to: formatTime(s.end),
                    })}
                    aria-label={t('sampleStudio.chopTray.sliceAuditionAria', {
                      defaultValue: 'Audition {{from}} to {{to}}',
                      from: formatTime(s.start),
                      to: formatTime(s.end),
                    })}
                  >
                    <PlayIcon size={10} />
                  </button>
                </div>
              ))}
            </div>
          )}
          <div className={styles.emptyHint}>
            {t('sampleStudio.chopTray.slicesHint', {
              defaultValue:
                'Slices follow the detected transients. Press play to hear one, select several, then merge them into the loop.',
            })}
          </div>
        </>
      )}
    </div>
  );
}
