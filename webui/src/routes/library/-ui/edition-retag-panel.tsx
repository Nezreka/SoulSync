import { t as i18nT, useTranslation } from '@/i18n';

import type {
  LibraryV2EditionRetagFile,
  LibraryV2EditionRetagPlan,
  LibraryV2EditionTagChange,
} from '../-library-v2.api';

import styles from './library-v2-page.module.css';

/**
 * What switching an album's edition does to its files, before anything is
 * written: per file, each tag old -> new, the files that can't be placed on
 * the new version (left alone) and the ones skipped (read-only folder,
 * hand-tagged, outside the library). The Other versions modal shows it and
 * writes it after SoulSync's confirm.
 */

/** "12 files get new tags. 1 can't be placed on this version and stays as it is." */
export function describeEditionRetag(plan: LibraryV2EditionRetagPlan): string {
  const parts: string[] = [];
  const changing = plan.files.length;
  if (changing)
    parts.push(
      i18nT('library.editionRetag.changing', {
        count: changing,
        defaultValue_one: '{{count}} file gets new tags.',
        defaultValue_other: '{{count}} files get new tags.',
      }),
    );
  else if (!plan.owned)
    parts.push(
      i18nT('library.editionRetag.noFilesYet', {
        defaultValue: "You don't have files for this album yet.",
      }),
    );
  else
    parts.push(
      i18nT('library.editionRetag.noFileNeedsTags', { defaultValue: 'No file needs new tags.' }),
    );
  if (plan.unchanged)
    parts.push(
      i18nT('library.editionRetag.alreadyMatches', {
        count: plan.unchanged,
        defaultValue_one: '{{count}} file already matches.',
        defaultValue_other: '{{count}} files already match.',
      }),
    );
  if (plan.unmatched.length)
    parts.push(
      i18nT('library.editionRetag.unmatchedCount', {
        count: plan.unmatched.length,
        defaultValue_one:
          "{{count}} track can't be placed on this version for sure and stays as it is.",
        defaultValue_other:
          "{{count}} tracks can't be placed on this version for sure and stay as they are.",
      }),
    );
  if (plan.skipped.length)
    parts.push(
      i18nT('library.editionRetag.skippedCount', {
        count: plan.skipped.length,
        defaultValue_one: '{{count}} file left alone, see below.',
        defaultValue_other: '{{count}} files left alone, see below.',
      }),
    );
  return parts.join(' ');
}

const NOTES: Record<string, { key: string; defaultValue: string }> = {
  musicbrainz_kept: {
    key: 'library.editionRetag.noteMusicbrainzKept',
    defaultValue:
      'MusicBrainz tags stay as they are: the album still links another MusicBrainz release.',
  },
  hand_set_numbers: {
    key: 'library.editionRetag.noteHandSetNumbers',
    defaultValue: 'Track numbers you set by hand stay.',
  },
  hand_set_year: {
    key: 'library.editionRetag.noteHandSetYear',
    defaultValue: 'The year you set by hand stays.',
  },
};

export function editionRetagNotes(plan: LibraryV2EditionRetagPlan): string[] {
  const notes = plan.notes
    .map((n) => {
      const note = NOTES[n];
      return note ? i18nT(note.key, { defaultValue: note.defaultValue }) : '';
    })
    .filter(Boolean);
  if (plan.tags_locked)
    notes.push(
      i18nT('library.editionRetag.lockedNote', {
        defaultValue: 'This album is locked for tags. Jobs leave it alone; this one is your call.',
      }),
    );
  if (plan.hand_tagged)
    notes.push(
      i18nT('library.editionRetag.handTaggedNote', {
        defaultValue: 'You tagged this album by hand, so its files stay as they are.',
      }),
    );
  return notes;
}

const MATCHED_BY: Record<string, { key: string; defaultValue: string }> = {
  recording: { key: 'library.editionRetag.matchedRecording', defaultValue: 'same recording' },
  isrc: { key: 'library.editionRetag.matchedIsrc', defaultValue: 'same ISRC' },
  position: {
    key: 'library.editionRetag.matchedPosition',
    defaultValue: 'same place and title',
  },
  title: { key: 'library.editionRetag.matchedTitle', defaultValue: 'same title' },
};

/** "Barcode: 0111 → removed" */
export function changeWords(c: LibraryV2EditionTagChange): string {
  return i18nT('library.editionRetag.changeWords', {
    defaultValue: '{{label}}: {{before}} → {{after}}',
    label: c.label,
    before: c.before || i18nT('library.editionRetag.empty', { defaultValue: 'empty' }),
    after: c.after || i18nT('library.editionRetag.removed', { defaultValue: 'removed' }),
  });
}

function place(file: LibraryV2EditionRetagFile): string {
  const { track_number: n, disc_number: d } = file.target;
  return `${d > 1 ? `${d}-` : ''}${n ?? '?'}. ${file.target.title}`;
}

export function EditionRetagPanel({ plan }: { plan: LibraryV2EditionRetagPlan }) {
  const { t } = useTranslation();
  return (
    <section
      className={styles.resultGroup}
      aria-label={t('library.editionRetag.tagsInFiles', { defaultValue: 'Tags in your files' })}
    >
      <div className={styles.currentMatchEyebrow}>
        {t('library.editionRetag.tagsInFiles', { defaultValue: 'Tags in your files' })}
      </div>
      <div className={styles.matchResultExtra}>{describeEditionRetag(plan)}</div>
      {editionRetagNotes(plan).map((note) => (
        <div key={note} className={styles.matchResultExtra}>
          {note}
        </div>
      ))}
      {plan.files.map((file) => (
        <details key={file.file_id} className={styles.matchResultRow}>
          <summary className={styles.matchResultInfo}>
            <span className={styles.matchResultName}>{file.name}</span>
            <span className={styles.matchResultExtra}>
              {`→ ${place(file)} · ${
                MATCHED_BY[file.matched_by]
                  ? t(MATCHED_BY[file.matched_by].key, {
                      defaultValue: MATCHED_BY[file.matched_by].defaultValue,
                    })
                  : file.matched_by
              } · ${t('library.editionRetag.tagCount', {
                count: file.changes.length,
                defaultValue_one: '{{count}} tag',
                defaultValue_other: '{{count}} tags',
              })}`}
            </span>
          </summary>
          {file.changes.map((c) => (
            <div key={c.key} className={styles.matchResultExtra}>
              {changeWords(c)}
            </div>
          ))}
        </details>
      ))}
      {plan.unmatched.map((u) => (
        <div
          key={`u-${u.track_id}`}
          className={`${styles.matchResultRow} ${styles.matchResultCurrent}`}
        >
          <span className={styles.matchResultExtra}>{u.files.join(', ') || u.title}</span>
          <span className={styles.matchResultExtra}>
            {t('library.editionRetag.unmatchedStays', {
              defaultValue: 'stays as it is: {{reason}}',
              reason:
                u.reason ||
                t('library.editionRetag.noSurePlace', {
                  defaultValue: 'no sure place on this version',
                }),
            })}
          </span>
        </div>
      ))}
      {plan.skipped.map((s) => (
        <div
          key={`s-${s.file_id}`}
          className={`${styles.matchResultRow} ${styles.matchResultCurrent}`}
        >
          <span className={styles.matchResultExtra}>{s.name}</span>
          <span className={styles.matchResultExtra}>
            {t('library.editionRetag.leftAlone', {
              defaultValue: 'left alone: {{why}}',
              why: s.why,
            })}
          </span>
        </div>
      ))}
    </section>
  );
}
