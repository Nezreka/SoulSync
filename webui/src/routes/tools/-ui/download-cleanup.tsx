/**
 * Download cleanup (#2502, Cleanuparr parity): the download ignore list, and
 * what's left in your torrent clients' download folders that no torrent
 * claims any more. Find is the preview (it touches nothing); Recycle moves
 * the picked entries into that folder's .soulsync_recycle, never a delete,
 * and Put back returns one. The scheduled version is the Orphaned Downloads
 * job, off until switched on.
 */
import { useCallback, useEffect, useState } from 'react';

import {
  fetchDownloadCleanup,
  findOrphans,
  formatLibrarySize,
  putBackOrphan,
  recycleOrphans,
  saveDownloadIgnore,
  type DownloadIgnore,
  type OrphanItem,
  type OrphanRecycled,
} from '../-video-tools.api';
import s from './leaving-soon.module.css';
import { ToolCard } from './tool-card';

function toast(message: string, type = 'info') {
  window.showToast?.(message, type);
}

const IGNORE_FIELDS: Array<{ key: keyof DownloadIgnore; label: string; hint: string }> = [
  { key: 'names', label: 'Release names', hint: 'a piece of the name: a group, a word' },
  {
    key: 'trackers',
    label: 'Trackers or indexers',
    hint: 'tracker.example.org, or the indexer name',
  },
  { key: 'categories', label: 'Client categories', hint: 'the category or label in your client' },
  { key: 'hashes', label: 'Torrent hashes', hint: 'one info hash a line' },
];

const EMPTY: DownloadIgnore = { names: [], trackers: [], categories: [], hashes: [] };

export function DownloadCleanupCard() {
  const [ignore, setIgnore] = useState<Record<keyof DownloadIgnore, string>>({
    names: '',
    trackers: '',
    categories: '',
    hashes: '',
  });
  const [recycled, setRecycled] = useState<OrphanRecycled[]>([]);
  const [days, setDays] = useState(14);
  const [found, setFound] = useState<OrphanItem[] | null>(null);
  const [blocked, setBlocked] = useState<string | null>(null);
  const [shared, setShared] = useState<Array<{ folder: string; with: string }>>([]);
  const [missing, setMissing] = useState<string[]>([]);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState('');

  const load = useCallback(() => {
    void fetchDownloadCleanup().then((got) => {
      const cfg = { ...EMPTY, ...(got?.ignore ?? {}) };
      setIgnore({
        names: cfg.names.join('\n'),
        trackers: cfg.trackers.join('\n'),
        categories: cfg.categories.join('\n'),
        hashes: cfg.hashes.join('\n'),
      });
      setRecycled(Array.isArray(got?.recycled) ? got.recycled : []);
    });
  }, []);
  useEffect(load, [load]);

  const lines = (text: string) =>
    text
      .split('\n')
      .map((t) => t.trim())
      .filter(Boolean);
  const saveIgnore = async () => {
    setBusy('ignore');
    try {
      const got = await saveDownloadIgnore({
        names: lines(ignore.names),
        trackers: lines(ignore.trackers),
        categories: lines(ignore.categories),
        hashes: lines(ignore.hashes),
      });
      toast(got.error ?? 'Ignore list saved', got.error ? 'error' : 'success');
    } finally {
      setBusy('');
      load();
    }
  };
  const find = async () => {
    setBusy('find');
    try {
      const got = await findOrphans(days);
      setFound(got.items ?? []);
      setBlocked(got.blocked ?? null);
      setShared(
        (Array.isArray(got.shared) ? got.shared : []).map((folder) => ({
          folder,
          with: got.shared_with?.[folder] ?? 'another app',
        })),
      );
      setMissing(Array.isArray(got.missing) ? got.missing : []);
      // nothing starts ticked: you pick what goes
      setPicked(new Set());
    } finally {
      setBusy('');
    }
  };
  const recycle = async () => {
    const paths = [...picked];
    if (!paths.length) return;
    const ok = await window.showConfirmDialog?.({
      title: `Recycle ${paths.length.toLocaleString()} ${paths.length === 1 ? 'entry' : 'entries'}?`,
      message:
        "They move into a .soulsync_recycle folder inside their download folder, where the recycle bin's " +
        'retention clears them. Nothing is deleted now, and Put back returns one.',
      confirmText: 'Recycle them',
      destructive: true,
    });
    if (!ok) return;
    setBusy('recycle');
    try {
      const got = await recycleOrphans(paths, days);
      toast(
        got.error ??
          `Recycled ${got.moved ?? 0} (${formatLibrarySize(got.size_bytes ?? 0)})` +
            (got.skipped?.length ? `, ${got.skipped.length} no longer orphaned` : ''),
        got.error ? 'error' : 'success',
      );
      setFound(null);
    } finally {
      setBusy('');
      load();
    }
  };
  const putBack = async (r: OrphanRecycled) => {
    setBusy(r.trash_path);
    try {
      const got = await putBackOrphan(r.trash_path);
      toast(got.error ?? 'Put back', got.success ? 'success' : 'error');
    } finally {
      setBusy('');
      load();
    }
  };

  const total = (found ?? [])
    .filter((i) => picked.has(i.path))
    .reduce((n, i) => n + i.size_bytes, 0);
  return (
    <ToolCard
      id="video-download-cleanup-card"
      icon="cache"
      title="Download cleanup"
      info="What's left in your torrent clients' download folders that no torrent claims any more, and the releases the download cleaners and blockers always leave alone."
    >
      <div className={s.body}>
        <section aria-label="Orphaned downloads">
          <h4 className={s.head}>Orphaned downloads</h4>
          <div className={s.row}>
            <label className={s.field} htmlFor="video-orphans-days">
              Unchanged for at least
              <span className={s.inline}>
                <input
                  id="video-orphans-days"
                  type="number"
                  min={1}
                  value={days}
                  onChange={(e) => setDays(Math.max(1, Number(e.target.value) || 1))}
                />
                days
              </span>
            </label>
          </div>
          <div className={s.actions}>
            <button type="button" disabled={busy === 'find'} onClick={() => void find()}>
              Find
            </button>
            {found?.length ? (
              <button
                type="button"
                disabled={!picked.size || busy === 'recycle'}
                onClick={() => void recycle()}
              >
                Recycle {picked.size.toLocaleString()} ({formatLibrarySize(total)})
              </button>
            ) : null}
          </div>
          <p className={s.muted}>
            Lists what none of your torrent clients claims any more. Folders your clients use, other
            apps&apos; folders (Soulseek, usenet, music downloads, your libraries) and their files
            are left alone, and so is anything still downloading.
          </p>
          {blocked ? (
            <p className={s.muted} role="status">
              {blocked}
            </p>
          ) : null}
          {shared.map((x) => (
            <p key={x.folder} className={s.muted} data-shared={x.folder}>
              Not checked: {x.folder} is shared with {x.with}.
            </p>
          ))}
          {missing.length ? (
            <p className={s.muted} data-missing="">
              Your client says {missing.join(', ')} {missing.length === 1 ? 'is' : 'are'} in error,
              so
              {missing.length === 1 ? ' it was' : ' they were'} left out. Remove{' '}
              {missing.length === 1 ? 'it' : 'them'} from the client if the files are gone for good.
            </p>
          ) : null}
          {found && !found.length && !blocked ? (
            <p className={s.muted}>
              Nothing orphaned. Every entry belongs to a torrent, is newer, or is ignored.
            </p>
          ) : null}
          {found?.length ? (
            <ul className={s.list}>
              {found.map((item) => (
                <li key={item.path} data-orphan={item.name}>
                  <label className={s.check}>
                    <input
                      type="checkbox"
                      checked={picked.has(item.path)}
                      onChange={(e) => {
                        const next = new Set(picked);
                        if (e.target.checked) next.add(item.path);
                        else next.delete(item.path);
                        setPicked(next);
                      }}
                    />
                    <span className={s.title}>{item.name}</span>
                  </label>
                  <span className={s.when}>
                    {formatLibrarySize(item.size_bytes)} · {item.age_days} days · {item.folder}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
          {recycled.length ? (
            <>
              <h4 className={s.head}>Recycled lately</h4>
              <ul className={s.list}>
                {recycled.slice(0, 10).map((r) => (
                  <li key={r.trash_path} data-recycled={r.original}>
                    <span className={s.title}>{r.original}</span>
                    <span className={s.rowActions}>
                      <button
                        type="button"
                        disabled={busy === r.trash_path}
                        onClick={() => void putBack(r)}
                      >
                        Put back
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </section>
        <section aria-label="Ignore list">
          <h4 className={s.head}>Never touch</h4>
          <p className={s.muted}>
            A release that matches is never refused for programs in it, never given up on as slow or
            stalled, and its files are never taken as orphaned. One entry a line.
          </p>
          {IGNORE_FIELDS.map((f) => (
            <label key={f.key} className={s.field} htmlFor={`video-download-ignore-${f.key}`}>
              {f.label}
              <textarea
                id={`video-download-ignore-${f.key}`}
                rows={2}
                placeholder={f.hint}
                value={ignore[f.key]}
                onChange={(e) => setIgnore({ ...ignore, [f.key]: e.target.value })}
              />
            </label>
          ))}
          <div className={s.actions}>
            <button type="button" disabled={busy === 'ignore'} onClick={() => void saveIgnore()}>
              Save the ignore list
            </button>
          </div>
        </section>
      </div>
    </ToolCard>
  );
}
