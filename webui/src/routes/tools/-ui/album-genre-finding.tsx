/** #3217: an album with one genre in the library and another in its files. What
 *  both say, what both get, and after it was applied the way back. */
import { useTranslation } from '@/i18n';

import type { TagChange } from '../-tools.finding-copy';
import type { RepairFinding } from '../-tools.types';

import { timeAgo } from '../-tools.core';
import { readApplied } from '../-tools.finding-copy';
import { TagChangeTable } from './tag-changes';

const words = (value: unknown): string =>
  Array.isArray(value) ? value.map(String).filter(Boolean).join(', ') : '';

export function AlbumGenreFinding({
  finding,
  onUndo,
}: {
  finding: RepairFinding;
  onUndo?: (finding: RepairFinding) => void;
}) {
  const { t } = useTranslation();
  const details = (finding.details ?? {}) as Record<string, unknown>;
  const library = t('tools.finding.albumGenre.library', { defaultValue: 'Library' });
  const files = (count: number) =>
    t('tools.finding.albumGenre.files', {
      count,
      defaultValue_one: '{{count}} file',
      defaultValue_other: '{{count}} files',
    });

  const applied = finding.status !== 'pending' ? readApplied(details) : null;
  const rows: TagChange[] = [];
  if (applied) {
    // the files of an album mostly said the same: one line for each that did
    const said = new Map<string, { before: string; after: string; count: number }>();
    for (const file of applied.files) {
      for (const { before, after } of file.fields.filter((field) => field.key === 'genre')) {
        if (file.library) {
          rows.push({ key: 'library', label: library, before, after, manual: false });
          continue;
        }
        const line = said.get(before) ?? { before, after, count: 0 };
        line.count += 1;
        said.set(before, line);
      }
    }
    for (const { before, after, count } of said.values()) {
      rows.push({ key: 'files', label: files(count), before, after, manual: false });
    }
  } else {
    const after = words(details.new_genres);
    rows.push({
      key: 'library',
      label: library,
      before: words(details.library_genres),
      after,
      manual: false,
    });
    for (const said of Array.isArray(details.file_genres) ? details.file_genres : []) {
      const { genres, files: count } = said as { genres?: unknown; files?: unknown };
      rows.push({
        key: 'files',
        label: files(Number(count) || 0),
        before: words(genres),
        after,
        manual: false,
      });
    }
  }

  return (
    <div className="tag-history">
      {applied ? (
        <p className="repair-finding-fixline">
          {t('tools.finding.albumGenre.applied', {
            defaultValue: 'The album and its files got one genre {{when}}.',
            when: timeAgo(applied.at),
          })}
        </p>
      ) : null}
      <TagChangeTable
        rows={rows}
        beforeLabel={
          applied
            ? t('tools.finding.table.was', { defaultValue: 'Was' })
            : t('tools.finding.table.now', { defaultValue: 'Now' })
        }
        afterLabel={
          applied
            ? t('tools.finding.table.now', { defaultValue: 'Now' })
            : t('tools.finding.albumGenre.new', { defaultValue: 'New' })
        }
      />
      {applied && onUndo ? (
        <div className="tag-history-actions">
          <button className="repair-finding-btn undo" type="button" onClick={() => onUndo(finding)}>
            {t('tools.finding.retag.undo', { defaultValue: 'Undo changes' })}
          </button>
          <span className="tag-history-note">
            {t('tools.finding.retag.undoNote', {
              defaultValue: 'Writes the old values back and reopens this finding.',
            })}
          </span>
        </div>
      ) : null}
    </div>
  );
}
