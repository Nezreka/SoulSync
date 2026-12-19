/**
 * Review a collection's console folders before indexing (#2770 #2771 #2774).
 *
 * A Batocera tree has dozens of folders and most are empty until games go
 * in. Empty and metadata-only folders (gamelists, docs, artwork) are
 * hidden until "Show empty folders"; a folder that can't be read is shown
 * as an error, a new or gone one is flagged. Search by folder or console,
 * filter, and select or skip every visible row at once. Each choice is
 * saved to the collection as it's made, so filtering never loses one.
 * The header row and the totals bar stay in view: folders selected,
 * distinct consoles (one catalog each), files and size.
 */
import { type ReactNode, useMemo, useState } from 'react';

import { Button } from '@/components/form/form';
import { Badge } from '@/components/primitives';

import type { GamesPlatformFolder } from '../-games.api';

import { formatBytes } from '../-games.format';
import {
  type FolderFilter,
  bulkEdits,
  defaultConsole,
  folderMatches,
  isEmptyFolder,
  selectionTotals,
} from './games-jobs';
import styles from './games-jobs.module.css';

export const CONSOLES = [
  'nes',
  'snes',
  'n64',
  'gb',
  'gbc',
  'gba',
  'nds',
  'sms',
  'genesis',
  'gg',
  'pce',
  'atari2600',
  'psx',
  'ps2',
  'ps3',
  'xbox',
  'xbox360',
  'gc',
  'dc',
  'saturn',
  'segacd',
  'psp',
];

const STATE_LABEL: Record<GamesPlatformFolder['state'], string> = {
  mapped: 'Will be indexed',
  ambiguous: 'Pick one',
  unsupported: 'Not supported',
  unknown: 'Unknown console',
  skipped: 'Skipped',
};

const FILTERS: Array<[FolderFilter, string]> = [
  ['all', 'All'],
  ['selected', 'Selected'],
  ['populated', 'With games'],
  ['unknown', 'Unknown'],
  ['unsupported', 'Not supported'],
  ['changed', 'Changed'],
];

function contentNote(f: GamesPlatformFolder): string | null {
  if (f.change === 'missing') return 'gone since the last look';
  if (f.content === 'error') return `can’t be read${f.errors?.[0] ? `: ${f.errors[0]}` : ''}`;
  if (f.content === 'metadata') return `no games, ${f.meta_files ?? 0} gamelist / artwork file(s)`;
  if (f.content === 'empty') return 'empty';
  if (f.errors?.length) return `${f.errors.length} sub-folder(s) can’t be read`;
  return null;
}

export function ConsoleReview({
  folders,
  saving,
  onEdit,
  children,
}: {
  folders: GamesPlatformFolder[];
  saving?: boolean;
  /** folder -> console code, "" to skip, null back to the preset */
  onEdit: (edits: Record<string, string | null>) => void;
  /** the step's actions, kept in the sticky bar */
  children?: ReactNode;
}) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState<FolderFilter>(() =>
    folders.some((f) => f.change) ? 'changed' : 'all',
  );
  const [showEmpty, setShowEmpty] = useState(false);

  const visible = useMemo(
    () => folders.filter((f) => folderMatches(f, { query, filter, showEmpty })),
    [folders, query, filter, showEmpty],
  );
  const hiddenEmpty = useMemo(
    () =>
      showEmpty
        ? 0
        : folders.filter(
            (f) =>
              isEmptyFolder(f) && !f.change && folderMatches(f, { query, filter, showEmpty: true }),
          ).length,
    [folders, query, filter, showEmpty],
  );
  const counts = useMemo(() => {
    const out = {} as Record<FolderFilter, number>;
    for (const [key] of FILTERS) {
      out[key] = folders.filter((f) =>
        folderMatches(f, { query: '', filter: key, showEmpty }),
      ).length;
    }
    return out;
  }, [folders, showEmpty]);
  const totals = selectionTotals(folders);
  const bulkSelect = bulkEdits(visible, 'select');
  const bulkSkip = bulkEdits(visible, 'skip');

  return (
    <div className={styles.stack}>
      <div className={styles.toolbar}>
        <input
          className={styles.input}
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Search folders or consoles"
          aria-label="Search folders or consoles"
        />
        <label className={`${styles.row} ${styles.sub}`}>
          <input
            type="checkbox"
            checked={showEmpty}
            onChange={(e) => setShowEmpty(e.target.checked)}
          />
          Show empty folders{hiddenEmpty ? ` (${hiddenEmpty} hidden)` : ''}
        </label>
      </div>
      <div className={styles.pills} role="group" aria-label="Filter folders">
        {FILTERS.filter(([key]) => key !== 'changed' || counts.changed > 0).map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={styles.pill}
            aria-pressed={filter === key}
            onClick={() => setFilter(key)}
          >
            {label}
            <span className={styles.count}>{counts[key]}</span>
          </button>
        ))}
      </div>

      <div className={styles.tableWrap}>
        <table className={styles.table} aria-label="Console folders">
          <thead>
            <tr>
              <th aria-label="Index this folder" />
              <th>Folder</th>
              <th>Console</th>
              <th className={styles.num}>Files</th>
              <th className={`${styles.num} ${styles.hideNarrow}`}>Size</th>
              <th className={styles.hideNarrow}>Status</th>
            </tr>
          </thead>
          <tbody>
            {visible.length === 0 ? (
              <tr>
                <td colSpan={6} className={styles.muted}>
                  No folders match.{hiddenEmpty ? ' Empty folders are hidden.' : ''}
                </td>
              </tr>
            ) : (
              visible.map((f) => {
                const gone = f.change === 'missing';
                const pick = defaultConsole(f);
                const canSelect =
                  !gone && f.state !== 'unsupported' && (Boolean(f.system) || Boolean(pick));
                const note = contentNote(f);
                return (
                  <tr key={f.folder}>
                    <td>
                      <input
                        type="checkbox"
                        aria-label={`Index ${f.folder}`}
                        checked={Boolean(f.system) && !gone}
                        disabled={!canSelect || saving}
                        title={canSelect ? undefined : 'Pick a console first'}
                        onChange={(e) =>
                          onEdit({
                            [f.folder]: e.target.checked
                              ? f.chosen && pick && f.options.includes(pick)
                                ? null
                                : pick
                              : '',
                          })
                        }
                      />
                    </td>
                    <td>
                      <div className={styles.folderCell}>
                        <code>{f.folder}</code>
                        {f.change === 'new' ? <Badge tone="info">New</Badge> : null}
                        {gone ? <Badge tone="warning">Gone</Badge> : null}
                        {f.content === 'error' ? <Badge tone="danger">Can’t read</Badge> : null}
                      </div>
                      {note ? <div className={styles.muted}>{note}</div> : null}
                    </td>
                    <td>
                      <select
                        className={styles.select}
                        value={f.system ?? ''}
                        disabled={gone || saving}
                        onChange={(e) => onEdit({ [f.folder]: e.target.value })}
                        aria-label={`Console for ${f.folder}`}
                      >
                        <option value="">Skip this folder</option>
                        {(f.options.length > 1 ? f.options : CONSOLES).map((c) => (
                          <option key={c} value={c}>
                            {c.toUpperCase()}
                          </option>
                        ))}
                      </select>
                    </td>
                    <td className={styles.num}>
                      {f.files == null ? '–' : f.files.toLocaleString()}
                    </td>
                    <td className={`${styles.num} ${styles.hideNarrow}`}>
                      {f.bytes ? formatBytes(f.bytes) : '–'}
                    </td>
                    <td className={styles.hideNarrow}>
                      <Badge
                        tone={
                          f.state === 'mapped'
                            ? 'success'
                            : f.state === 'ambiguous'
                              ? 'warning'
                              : 'neutral'
                        }
                      >
                        {f.chosen && f.state === 'mapped' ? 'Your choice' : STATE_LABEL[f.state]}
                      </Badge>
                    </td>
                  </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>

      <div className={styles.stickyBar}>
        <span className={styles.totals} aria-live="polite">
          <strong>{totals.folders}</strong> folder{totals.folders === 1 ? '' : 's'} selected ·{' '}
          <strong>{totals.consoles.length}</strong> console{totals.consoles.length === 1 ? '' : 's'}{' '}
          (one catalog each) · <strong>{totals.files.toLocaleString()}</strong> files
          {totals.bytes ? ` · ${formatBytes(totals.bytes)}` : ''}
        </span>
        <div className={styles.row}>
          <Button
            size="sm"
            variant="ghost"
            disabled={saving || Object.keys(bulkSelect).length === 0}
            onClick={() => onEdit(bulkSelect)}
          >
            Select visible ({Object.keys(bulkSelect).length})
          </Button>
          <Button
            size="sm"
            variant="ghost"
            disabled={saving || Object.keys(bulkSkip).length === 0}
            onClick={() => onEdit(bulkSkip)}
          >
            Skip visible ({Object.keys(bulkSkip).length})
          </Button>
          {children}
        </div>
      </div>
    </div>
  );
}
