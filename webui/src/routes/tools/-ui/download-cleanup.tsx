/**
 * Download cleanup (#2502, Cleanuparr parity): the download ignore list, and
 * what's left in your torrent clients' download folders that no torrent
 * claims any more. Find is the preview (it touches nothing); Recycle moves
 * the picked entries into that folder's .soulsync_recycle, never a delete,
 * and Put back returns one. The scheduled version is the Orphaned Downloads
 * job, off until switched on.
 */
import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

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
  {
    key: 'names',
    get label() {
      return i18nT('tools.downloadCleanup.fields.namesLabel', { defaultValue: 'Release names' });
    },
    get hint() {
      return i18nT('tools.downloadCleanup.fields.namesHint', {
        defaultValue: 'a piece of the name: a group, a word',
      });
    },
  },
  {
    key: 'trackers',
    get label() {
      return i18nT('tools.downloadCleanup.fields.trackersLabel', {
        defaultValue: 'Trackers or indexers',
      });
    },
    get hint() {
      return i18nT('tools.downloadCleanup.fields.trackersHint', {
        defaultValue: 'tracker.example.org, or the indexer name',
      });
    },
  },
  {
    key: 'categories',
    get label() {
      return i18nT('tools.downloadCleanup.fields.categoriesLabel', {
        defaultValue: 'Client categories',
      });
    },
    get hint() {
      return i18nT('tools.downloadCleanup.fields.categoriesHint', {
        defaultValue: 'the category or label in your client',
      });
    },
  },
  {
    key: 'hashes',
    get label() {
      return i18nT('tools.downloadCleanup.fields.hashesLabel', {
        defaultValue: 'Torrent hashes',
      });
    },
    get hint() {
      return i18nT('tools.downloadCleanup.fields.hashesHint', {
        defaultValue: 'one info hash a line',
      });
    },
  },
];

const EMPTY: DownloadIgnore = { names: [], trackers: [], categories: [], hashes: [] };

export function DownloadCleanupCard() {
  const { t } = useTranslation();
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
      .map((line) => line.trim())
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
      toast(
        got.error ??
          i18nT('tools.downloadCleanup.toast.saved', { defaultValue: 'Ignore list saved' }),
        got.error ? 'error' : 'success',
      );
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
          with:
            got.shared_with?.[folder] ??
            i18nT('tools.downloadCleanup.anotherApp', { defaultValue: 'another app' }),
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
      title: i18nT('tools.downloadCleanup.recycleConfirm.title', {
        count: paths.length,
        formatted: paths.length.toLocaleString(),
        defaultValue_one: 'Recycle {{formatted}} entry?',
        defaultValue_other: 'Recycle {{formatted}} entries?',
      }),
      message: i18nT('tools.downloadCleanup.recycleConfirm.message', {
        defaultValue:
          "They move into a .soulsync_recycle folder inside their download folder, where the recycle bin's retention clears them. Nothing is deleted now, and Put back returns one.",
      }),
      confirmText: i18nT('tools.downloadCleanup.recycleConfirm.confirm', {
        defaultValue: 'Recycle them',
      }),
      destructive: true,
    });
    if (!ok) return;
    setBusy('recycle');
    try {
      const got = await recycleOrphans(paths, days);
      const moved = got.moved ?? 0;
      const size = formatLibrarySize(got.size_bytes ?? 0);
      const skipped = got.skipped?.length ?? 0;
      toast(
        got.error ??
          (skipped
            ? i18nT('tools.downloadCleanup.toast.recycledSkipped', {
                count: skipped,
                defaultValue: 'Recycled {{moved}} ({{size}}), {{skipped}} no longer orphaned',
                moved,
                size,
                skipped,
              })
            : i18nT('tools.downloadCleanup.toast.recycled', {
                defaultValue: 'Recycled {{moved}} ({{size}})',
                moved,
                size,
              })),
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
      toast(
        got.error ?? i18nT('tools.downloadCleanup.toast.putBack', { defaultValue: 'Put back' }),
        got.success ? 'success' : 'error',
      );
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
      title={t('tools.downloadCleanup.title', { defaultValue: 'Download cleanup' })}
      info={t('tools.downloadCleanup.info', {
        defaultValue:
          "What's left in your torrent clients' download folders that no torrent claims any more, and the releases the download cleaners and blockers always leave alone.",
      })}
    >
      <div className={s.body}>
        <section
          aria-label={t('tools.downloadCleanup.orphans.title', {
            defaultValue: 'Orphaned downloads',
          })}
        >
          <h4 className={s.head}>
            {t('tools.downloadCleanup.orphans.title', { defaultValue: 'Orphaned downloads' })}
          </h4>
          <div className={s.row}>
            <label className={s.field} htmlFor="video-orphans-days">
              {t('tools.downloadCleanup.orphans.unchangedFor', {
                defaultValue: 'Unchanged for at least',
              })}
              <span className={s.inline}>
                <input
                  id="video-orphans-days"
                  type="number"
                  min={1}
                  value={days}
                  onChange={(e) => setDays(Math.max(1, Number(e.target.value) || 1))}
                />
                {t('tools.downloadCleanup.orphans.days', { defaultValue: 'days' })}
              </span>
            </label>
          </div>
          <div className={s.actions}>
            <button type="button" disabled={busy === 'find'} onClick={() => void find()}>
              {t('tools.downloadCleanup.orphans.find', { defaultValue: 'Find' })}
            </button>
            {found?.length ? (
              <button
                type="button"
                disabled={!picked.size || busy === 'recycle'}
                onClick={() => void recycle()}
              >
                {t('tools.downloadCleanup.orphans.recycleButton', {
                  count: picked.size,
                  formatted: picked.size.toLocaleString(),
                  size: formatLibrarySize(total),
                  defaultValue: 'Recycle {{formatted}} ({{size}})',
                })}
              </button>
            ) : null}
          </div>
          <p className={s.muted}>
            {t('tools.downloadCleanup.orphans.note', {
              defaultValue:
                "Lists what none of your torrent clients claims any more. Folders your clients use, other apps' folders (Soulseek, usenet, music downloads, your libraries) and their files are left alone, and so is anything still downloading.",
            })}
          </p>
          {blocked ? (
            <p className={s.muted} role="status">
              {blocked}
            </p>
          ) : null}
          {shared.map((x) => (
            <p key={x.folder} className={s.muted} data-shared={x.folder}>
              {t('tools.downloadCleanup.orphans.shared', {
                defaultValue: 'Not checked: {{folder}} is shared with {{with}}.',
                folder: x.folder,
                with: x.with,
              })}
            </p>
          ))}
          {missing.length ? (
            <p className={s.muted} data-missing="">
              {t('tools.downloadCleanup.orphans.missing', {
                count: missing.length,
                list: missing.join(', '),
                defaultValue_one:
                  'Your client says {{list}} is in error, so it was left out. Remove it from the client if the files are gone for good.',
                defaultValue_other:
                  'Your client says {{list}} are in error, so they were left out. Remove them from the client if the files are gone for good.',
              })}
            </p>
          ) : null}
          {found && !found.length && !blocked ? (
            <p className={s.muted}>
              {t('tools.downloadCleanup.orphans.empty', {
                defaultValue:
                  'Nothing orphaned. Every entry belongs to a torrent, is newer, or is ignored.',
              })}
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
                    {t('tools.downloadCleanup.orphans.itemMeta', {
                      count: item.age_days,
                      size: formatLibrarySize(item.size_bytes),
                      days: item.age_days,
                      folder: item.folder,
                      defaultValue: '{{size}} · {{days}} days · {{folder}}',
                    })}
                  </span>
                </li>
              ))}
            </ul>
          ) : null}
          {recycled.length ? (
            <>
              <h4 className={s.head}>
                {t('tools.downloadCleanup.recycled.title', { defaultValue: 'Recycled lately' })}
              </h4>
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
                        {t('tools.downloadCleanup.recycled.putBack', { defaultValue: 'Put back' })}
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </section>
        <section
          aria-label={t('tools.downloadCleanup.ignore.aria', { defaultValue: 'Ignore list' })}
        >
          <h4 className={s.head}>
            {t('tools.downloadCleanup.ignore.title', { defaultValue: 'Never touch' })}
          </h4>
          <p className={s.muted}>
            {t('tools.downloadCleanup.ignore.note', {
              defaultValue:
                'A release that matches is never refused for programs in it, never given up on as slow or stalled, and its files are never taken as orphaned. One entry a line.',
            })}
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
              {t('tools.downloadCleanup.ignore.saveButton', {
                defaultValue: 'Save the ignore list',
              })}
            </button>
          </div>
        </section>
      </div>
    </ToolCard>
  );
}
