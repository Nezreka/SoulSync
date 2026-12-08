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

const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

/** "12 files get new tags. 1 can't be placed on this version and stays as it is." */
export function describeEditionRetag(plan: LibraryV2EditionRetagPlan): string {
  const parts: string[] = [];
  const changing = plan.files.length;
  if (changing)
    parts.push(`${count(changing, 'file')} ${changing === 1 ? 'gets' : 'get'} new tags.`);
  else if (!plan.owned) parts.push("You don't have files for this album yet.");
  else parts.push('No file needs new tags.');
  if (plan.unchanged)
    parts.push(
      `${count(plan.unchanged, 'file')} already ${plan.unchanged === 1 ? 'matches' : 'match'}.`,
    );
  if (plan.unmatched.length)
    parts.push(
      `${count(plan.unmatched.length, 'track')} can't be placed on this version for sure and ${
        plan.unmatched.length === 1 ? 'stays' : 'stay'
      } as ${plan.unmatched.length === 1 ? 'it is' : 'they are'}.`,
    );
  if (plan.skipped.length)
    parts.push(`${count(plan.skipped.length, 'file')} left alone, see below.`);
  return parts.join(' ');
}

const NOTES: Record<string, string> = {
  musicbrainz_kept:
    'MusicBrainz tags stay as they are: the album still links another MusicBrainz release.',
  hand_set_numbers: 'Track numbers you set by hand stay.',
  hand_set_year: 'The year you set by hand stays.',
};

export function editionRetagNotes(plan: LibraryV2EditionRetagPlan): string[] {
  const notes = plan.notes.map((n) => NOTES[n]).filter(Boolean);
  if (plan.tags_locked)
    notes.push('This album is locked for tags. Jobs leave it alone; this one is your call.');
  if (plan.hand_tagged) notes.push('You tagged this album by hand, so its files stay as they are.');
  return notes;
}

const MATCHED_BY: Record<string, string> = {
  recording: 'same recording',
  isrc: 'same ISRC',
  position: 'same place and title',
  title: 'same title',
};

/** "Barcode: 0111 → removed" */
export function changeWords(c: LibraryV2EditionTagChange): string {
  return `${c.label}: ${c.before || 'empty'} → ${c.after || 'removed'}`;
}

function place(file: LibraryV2EditionRetagFile): string {
  const { track_number: n, disc_number: d } = file.target;
  return `${d > 1 ? `${d}-` : ''}${n ?? '?'}. ${file.target.title}`;
}

export function EditionRetagPanel({ plan }: { plan: LibraryV2EditionRetagPlan }) {
  return (
    <section className={styles.matchResults} aria-label="Tags in your files">
      <div className={styles.currentMatchEyebrow}>Tags in your files</div>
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
              {`→ ${place(file)} · ${MATCHED_BY[file.matched_by] ?? file.matched_by} · ${count(
                file.changes.length,
                'tag',
              )}`}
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
            stays as it is: {u.reason || 'no sure place on this version'}
          </span>
        </div>
      ))}
      {plan.skipped.map((s) => (
        <div
          key={`s-${s.file_id}`}
          className={`${styles.matchResultRow} ${styles.matchResultCurrent}`}
        >
          <span className={styles.matchResultExtra}>{s.name}</span>
          <span className={styles.matchResultExtra}>left alone: {s.why}</span>
        </div>
      ))}
    </section>
  );
}
