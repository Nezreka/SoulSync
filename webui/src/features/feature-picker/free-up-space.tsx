/**
 * Free up space (#2783). Under a side that's off for the whole server, an
 * admin can remove what it built: its pictures, and (ticked on purpose) its
 * database, after a verified backup. Never the media itself. The list and
 * the sizes are the server's (core/sides_space.py); this asks with the
 * SoulSync confirm before anything goes.
 */

import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import styles from './feature-picker.module.css';

type SpaceItem = {
  id: string;
  label: string;
  detail: string;
  bytes: number;
  kind: 'cache' | 'database';
  default: boolean;
};

type SpacePlan = { items: SpaceItem[]; note: string; total_bytes: number };

type FreeResult = {
  success?: boolean;
  error?: string;
  freed_bytes?: number;
  backups?: string[];
  errors?: { id: string; error: string }[];
};

type ConfirmFn = (opts: {
  title: string;
  message: string;
  confirmText: string;
  cancelText?: string;
  destructive?: boolean;
}) => Promise<boolean>;

/** a, b and c */
export function listWords(words: string[]): string {
  if (words.length < 2) return words.join('');
  return i18nT('customize.space.listJoiner', {
    defaultValue: '{{head}} and {{last}}',
    head: words.slice(0, -1).join(', '),
    last: words[words.length - 1],
  });
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  const units = ['KB', 'MB', 'GB', 'TB'];
  let v = n / 1024;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v >= 10 ? Math.round(v) : v.toFixed(1)} ${units[i]}`;
}

async function ask(opts: Parameters<ConfirmFn>[0]): Promise<boolean> {
  const confirm = (window as { showConfirmDialog?: ConfirmFn }).showConfirmDialog;
  if (typeof confirm === 'function') return confirm(opts);
  return window.confirm(`${opts.title}\n\n${opts.message}`);
}

type KeptBackup = { name: string; label: string; size_bytes: number; created_at: string };

/** the sides whose kept backup this card can put back (video restores from
 *  its own Backups page) */
const RESTORES_HERE = ['games', 'audiobooks'];

/** the backups Free up space kept of this side's database, each with a
 *  Restore: the side is off, so nothing holds the file and it swaps now */
export function KeptBackups({ side, label }: { side: string; label: string }) {
  const { t } = useTranslation();
  const [backups, setBackups] = useState<KeptBackup[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');

  const load = useCallback(async () => {
    try {
      const res = await fetch(`/api/sides/${side}/backups`, {
        headers: { Accept: 'application/json' },
      });
      const body = (await res.json().catch(() => null)) as {
        success?: boolean;
        backups?: KeptBackup[];
      } | null;
      setBackups(res.ok && body?.success ? (body.backups ?? []) : []);
    } catch {
      setBackups([]);
    }
  }, [side]);

  useEffect(() => {
    if (RESTORES_HERE.includes(side)) void load();
  }, [side, load]);

  const restore = async (b: KeptBackup) => {
    const ok = await ask({
      title: t('customize.space.restoreTitle', {
        defaultValue: 'Restore {{label}}?',
        label,
      }),
      message: t('customize.space.restoreMessage', {
        defaultValue:
          "This puts back the database from {{name}}. What's there now is set aside, not deleted. Turn the side back on afterwards.",
        name: b.label,
      }),
      confirmText: t('customize.space.restoreConfirm', { defaultValue: 'Restore' }),
      cancelText: t('customize.space.cancel', { defaultValue: 'Cancel' }),
    });
    if (!ok) return;
    setBusy(true);
    setMessage('');
    try {
      const res = await fetch(`/api/sides/${side}/backups/restore`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ name: b.name }),
      });
      const body = (await res.json().catch(() => null)) as {
        success?: boolean;
        error?: string;
      } | null;
      setMessage(
        res.ok && body?.success
          ? t('customize.space.restored', {
              defaultValue: 'Restored. Turn {{label}} back on to use it.',
              label,
            })
          : (body?.error ??
              t('customize.space.failedMoment', {
                defaultValue: "That didn't work. Try again in a moment.",
              })),
      );
    } catch {
      setMessage(
        t('customize.space.failed', {
          defaultValue: "That didn't work. Check your connection and try again.",
        }),
      );
    } finally {
      setBusy(false);
    }
  };

  if (!backups?.length && !message) return null;
  return (
    <div
      className={styles.space}
      role="group"
      aria-label={t('customize.space.keptBackups', {
        defaultValue: 'Kept backups of {{label}}',
        label,
      })}
    >
      {(backups ?? []).map((b) => (
        <div key={b.name} className={styles.spaceItem}>
          <span className={styles.subText}>
            {b.label[0].toUpperCase() + b.label.slice(1)}{' '}
            <span className={styles.spaceSize}>{formatBytes(b.size_bytes)}</span>
            <span className={styles.rowDesc}>
              {t('customize.space.keptForGood', {
                defaultValue: 'Kept for good, never rotated out.',
              })}
            </span>
          </span>
          <button
            type="button"
            className={styles.reset}
            onClick={() => void restore(b)}
            disabled={busy}
          >
            {t('customize.space.restore', { defaultValue: 'Restore' })}
          </button>
        </div>
      ))}
      {message ? (
        <span className={styles.rowDesc} role="status">
          {message}
        </span>
      ) : null}
    </div>
  );
}

export function FreeUpSpace({ side, label }: { side: string; label: string }) {
  const { t } = useTranslation();
  const [plan, setPlan] = useState<SpacePlan | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');

  const load = async () => {
    setMessage('');
    setBusy(true);
    try {
      const res = await fetch(`/api/sides/${side}/space`, {
        headers: { Accept: 'application/json' },
      });
      const body = (await res.json().catch(() => null)) as
        | (SpacePlan & { success?: boolean })
        | null;
      if (!res.ok || !body?.success) throw new Error('load');
      setPlan(body);
      setPicked(body.items.filter((i) => i.default).map((i) => i.id));
    } catch {
      setMessage(
        t('customize.space.loadFailed', {
          defaultValue: "Couldn't see what it takes up. Try again in a moment.",
        }),
      );
    } finally {
      setBusy(false);
    }
  };

  const free = async () => {
    if (!plan) return;
    const items = plan.items.filter((i) => picked.includes(i.id));
    if (!items.length) return;
    const total = items.reduce((n, i) => n + i.bytes, 0);
    const db = items.some((i) => i.kind === 'database');
    const ok = await ask({
      title: t('customize.space.freeTitle', {
        defaultValue: 'Free up {{size}} from {{label}}?',
        size: formatBytes(total),
        label,
      }),
      message: [
        t('customize.space.removeIntro', {
          defaultValue: 'This removes {{items}}.',
          items: listWords(items.map((i) => i.label.toLowerCase())),
        }),
        db
          ? t('customize.space.dbBackup', {
              defaultValue:
                'A backup of the database is made first and kept for good, and nothing is removed if it fails.',
            })
          : '',
        db
          ? t('customize.space.filesNoteDb', {
              defaultValue:
                'Your own files are never touched. Turning it back on starts it fresh: rescan to get the library back, or restore the backup.',
            })
          : t('customize.space.filesNote', {
              defaultValue:
                'Your own files are never touched. Turning it back on starts it fresh: rescan to get the library back.',
            }),
      ]
        .filter(Boolean)
        .join(' '),
      confirmText: t('customize.space.freeConfirm', { defaultValue: 'Free up space' }),
      cancelText: t('customize.space.keepIt', { defaultValue: 'Keep it' }),
      destructive: true,
    });
    if (!ok) return;
    setBusy(true);
    setMessage('');
    try {
      const res = await fetch(`/api/sides/${side}/space`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ items: items.map((i) => i.id) }),
      });
      const body = (await res.json().catch(() => null)) as FreeResult | null;
      if (!body) throw new Error('free');
      if (body.error && !body.freed_bytes) {
        setMessage(body.error);
        return;
      }
      const parts = [
        t('customize.space.freed', {
          defaultValue: 'Freed {{size}}.',
          size: formatBytes(body.freed_bytes ?? 0),
        }),
      ];
      if (body.backups?.length) {
        parts.push(
          t('customize.space.backupKept', {
            defaultValue: 'Backup kept: {{names}}.',
            names: body.backups.join(', '),
          }),
        );
      }
      for (const e of body.errors ?? []) parts.push(e.error);
      setMessage(parts.join(' '));
      setPlan(null);
    } catch {
      setMessage(
        t('customize.space.failed', {
          defaultValue: "That didn't work. Check your connection and try again.",
        }),
      );
    } finally {
      setBusy(false);
    }
  };

  if (!plan) {
    return (
      <>
        <div className={styles.space}>
          <button
            type="button"
            className={styles.reset}
            onClick={() => void load()}
            disabled={busy}
          >
            {t('customize.space.free', { defaultValue: 'Free up space' })}
          </button>
          {message ? (
            <span className={styles.rowDesc} role="status">
              {message}
            </span>
          ) : null}
        </div>
        {/* a freed database's backup shows here once there is one */}
        <KeptBackups key={message} side={side} label={label} />
      </>
    );
  }

  if (!plan.items.length) {
    return (
      <p className={styles.subNote} role="status">
        {plan.note || t('customize.space.nothingToFree', { defaultValue: 'Nothing left to free.' })}
      </p>
    );
  }

  return (
    <div
      className={styles.space}
      role="group"
      aria-label={t('customize.space.freeFrom', {
        defaultValue: 'Free up space from {{label}}',
        label,
      })}
    >
      {plan.items.map((item) => (
        <label key={item.id} className={styles.spaceItem}>
          <input
            type="checkbox"
            checked={picked.includes(item.id)}
            onChange={(e) =>
              setPicked((now) =>
                e.target.checked ? [...now, item.id] : now.filter((x) => x !== item.id),
              )
            }
          />
          <span className={styles.subText}>
            {item.label} <span className={styles.spaceSize}>{formatBytes(item.bytes)}</span>
            <span className={styles.rowDesc}>{item.detail}</span>
          </span>
        </label>
      ))}
      <div className={styles.spaceActions}>
        <button
          type="button"
          className={styles.reset}
          onClick={() => setPlan(null)}
          disabled={busy}
        >
          {t('customize.space.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          type="button"
          className={styles.reset}
          onClick={() => void free()}
          disabled={busy || !picked.length}
        >
          {t('customize.space.remove', { defaultValue: 'Remove' })}
        </button>
      </div>
      {message ? (
        <span className={styles.rowDesc} role="status">
          {message}
        </span>
      ) : null}
    </div>
  );
}
