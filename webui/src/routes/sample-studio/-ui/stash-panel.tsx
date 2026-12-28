import { t as i18nT, useTranslation } from '@/i18n';

import type { StashEntry } from '../-sample-studio.types';

import { stashExportUrl } from '../-sample-studio.api';
import { describeRenderParams, formatTime, fxFromStashEntry } from '../-sample-studio.helpers';
import { STEM_LABEL, STASH_FORMAT_LABEL } from '../-sample-studio.types';
import { DownloadIcon, PlayIcon, ReopenIcon, TrashIcon } from './icons';
import styles from './sample-studio-page.module.css';

interface StashPanelProps {
  entries: StashEntry[] | undefined;
  isLoading: boolean;
  error: Error | null;
  onPlay: (entry: StashEntry) => void;
  onDelete: (entryId: number) => void;
  onRestore: (entry: StashEntry) => void;
}

function fxLabel(entry: StashEntry): string {
  const bits: string[] = [];
  if (Math.abs(entry.pitch_st) >= 0.01)
    bits.push(`${entry.pitch_st > 0 ? '+' : ''}${entry.pitch_st} st`);
  if (entry.target_bpm != null) bits.push(`→ ${entry.target_bpm} BPM`);
  if (entry.stem) {
    bits.push(
      i18nT('sampleStudio.common.stemRecipe', {
        defaultValue: '{{stem}} stem',
        stem: STEM_LABEL[entry.stem] ?? entry.stem,
      }),
    );
  }
  bits.push(...describeRenderParams(fxFromStashEntry(entry)));
  return bits.join(' · ');
}

/** The personal sample stash: every saved chop (rendered file + bookmark). */
export function StashPanel({
  entries,
  isLoading,
  error,
  onPlay,
  onDelete,
  onRestore,
}: StashPanelProps) {
  const { t } = useTranslation();
  return (
    <div className={styles.stashPanel}>
      <div className={styles.panelHeader}>
        <span>
          {t('sampleStudio.stash.title', { defaultValue: 'Sample Stash' })}{' '}
          <span className={styles.resultCount}>{entries?.length ?? 0}</span>
        </span>
        {entries && entries.length > 0 && (
          <a className={styles.transportBtn} href={stashExportUrl()} download>
            <DownloadIcon size={14} />
            {t('sampleStudio.stash.exportZip', { defaultValue: 'Export ZIP' })}
          </a>
        )}
      </div>

      <div className={styles.scroll}>
        {isLoading && (
          <div className={styles.statusLine}>
            {t('sampleStudio.stash.loading', { defaultValue: 'Loading stash…' })}
          </div>
        )}
        {error && (
          <div className={styles.statusLine} data-tone="warn">
            {t('sampleStudio.stash.loadFailed', {
              defaultValue: "Couldn't load the stash: {{error}}",
              error: error.message,
            })}
          </div>
        )}

        {entries && entries.length === 0 && (
          <div className={styles.stashEmpty}>
            <strong>
              {t('sampleStudio.stash.empty', { defaultValue: 'Nothing stashed yet' })}
            </strong>
            {t('sampleStudio.stash.emptyLead', {
              defaultValue: 'Chop something in the editor, hit ',
            })}
            <b>{t('sampleStudio.common.saveChop', { defaultValue: 'Save chop' })}</b>
            {t('sampleStudio.stash.emptyTail', {
              defaultValue: ', and it lands here as a file plus a bookmark you can re-cut later.',
            })}
          </div>
        )}

        {entries && entries.length > 0 && (
          <div className={styles.stashList}>
            {entries.map((entry) => (
              <div key={entry.id} className={styles.stashRow}>
                <button
                  type="button"
                  className={styles.stashPlay}
                  onClick={() => onPlay(entry)}
                  title={t('sampleStudio.stash.playItem', {
                    defaultValue: 'Play {{name}}',
                    name: entry.name,
                  })}
                  aria-label={t('sampleStudio.stash.playItem', {
                    defaultValue: 'Play {{name}}',
                    name: entry.name,
                  })}
                >
                  <PlayIcon size={12} />
                </button>
                <div className={styles.stashMeta}>
                  <div className={styles.stashName}>{entry.name}</div>
                  <div className={styles.trackSub}>
                    {entry.track_title ||
                      i18nT('common.state.untitled', { defaultValue: 'Untitled' })}{' '}
                    ·{' '}
                    {entry.artist_name ||
                      i18nT('common.state.unknownArtist', { defaultValue: 'Unknown artist' })}
                  </div>
                  <div className={styles.trackSub}>
                    {formatTime(entry.start_s)}–{formatTime(entry.end_s)} ·{' '}
                    {STASH_FORMAT_LABEL[entry.format] ?? entry.format}
                    {fxLabel(entry) ? ` · ${fxLabel(entry)}` : ''}
                  </div>
                  {entry.tags.length > 0 && (
                    <div className={styles.tagRow}>
                      {entry.tags.map((t) => (
                        <span key={t} className={styles.tagChip}>
                          {t}
                        </span>
                      ))}
                    </div>
                  )}
                </div>
                <div className={styles.stashActions}>
                  <button
                    type="button"
                    className={styles.stashIconBtn}
                    onClick={() => onRestore(entry)}
                    title={t('sampleStudio.stash.reopenTitle', {
                      defaultValue:
                        'Re-open “{{name}}” in the editor with its recipe (region, pitch, tempo, FX)',
                      name: entry.name,
                    })}
                    aria-label={t('sampleStudio.stash.reopenAria', {
                      defaultValue: 'Re-open {{name}}',
                      name: entry.name,
                    })}
                  >
                    <ReopenIcon size={14} />
                  </button>
                  <button
                    type="button"
                    className={styles.stashIconBtn}
                    data-tone="danger"
                    onClick={() => onDelete(entry.id)}
                    title={t('sampleStudio.stash.deleteItem', {
                      defaultValue: 'Delete {{name}}',
                      name: entry.name,
                    })}
                    aria-label={t('sampleStudio.stash.deleteItem', {
                      defaultValue: 'Delete {{name}}',
                      name: entry.name,
                    })}
                  >
                    <TrashIcon size={14} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
