/**
 * Settings > System > Backups: everything in one file.
 *
 * Download: every database is snapshotted on the server, then one zip
 * streams to the browser (the browser saves it, nothing is held in memory
 * here). The key goes in only when the switch is on.
 *
 * Restore from a file: the file goes up in pieces (an 11 GB library is
 * fine), the server checks every file in it and says what would change, and
 * only after the confirm is it staged. A full backup is swapped in the next
 * time SoulSync starts; a single music database takes the normal restore.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';

import { Btn, Card, Note, Row, Switch } from '../../ui';
import s from '../../ui/settings.module.css';
import { sizeOf } from './sizes';

export interface BundleDb {
  name: string;
  label: string;
  incoming: { size: number; schema_version: number | null };
  current: { size: number; schema_version: number | null; modified: string } | null;
}
interface BundleFiles {
  name: string;
  label: string;
  incoming: number;
  current: number;
}
export interface BundlePlan {
  kind: 'bundle' | 'single';
  name?: string;
  hot?: boolean;
  created?: string;
  app_version?: string;
  this_version?: string;
  databases: BundleDb[];
  artwork: BundleFiles[];
  /** null: the backup has none, and the ones here stay */
  saves?: (BundleFiles & { note: string | null }) | null;
  key?: { status: string; message: string; warn?: boolean };
  video_restore_pending?: boolean;
  size: number;
}
interface ExportJob {
  id: string;
  state: 'preparing' | 'cancelling' | 'ready' | 'sending' | 'failed';
  stage: string | null;
  done: number;
  total: number;
  error: string | null;
  size: number;
  /** what isn't in it, and why */
  note?: string | null;
}
interface UploadJob {
  id: string;
  state: 'uploading' | 'uploaded' | 'checking' | 'ready' | 'refused' | 'applying';
  size: number;
  received: number;
  filename: string;
  stage: string | null;
  done: number;
  total: number;
  error: string | null;
  plan: BundlePlan | null;
}
export interface BundleStatus {
  success?: boolean;
  export: ExportJob | null;
  upload: UploadJob | null;
  staged: {
    created: string | null;
    app_version: string | null;
    staged_at: string;
    summary: { databases?: string[]; artwork?: string[]; key?: string };
  } | null;
  last_restore: {
    ok: boolean;
    at: string;
    created?: string | null;
    error?: string;
    kept?: string[];
    set_aside?: string;
  } | null;
  key_file: boolean;
  chunk_size: number;
}

interface Answer {
  success?: boolean;
  error?: string;
  received?: number;
  restart_needed?: boolean;
  single?: string;
  upload?: UploadJob & { chunk_size?: number };
  export?: ExportJob;
}

const BASE = '/api/database/bundle';
const toast = (message: string, type = 'info') => window.showToast?.(message, type);

async function call(path: string, init?: RequestInit): Promise<{ status: number; body: Answer }> {
  const res = await fetch(`${BASE}${path}`, init);
  let body: Answer = {};
  try {
    body = (await res.json()) as Answer;
  } catch {
    body = {
      success: false,
      error: i18nT('settings.system.wholeBackup.error.serverAnswered', {
        defaultValue: 'The server answered {{status}}.',
        status: res.status,
      }),
    };
  }
  return { status: res.status, body };
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
});

/** "2026-12-02T10:00:00+00:00" -> "2 Dec 2026, 10:00" */
export function whenOf(iso: string | null | undefined): string {
  if (!iso)
    return i18nT('settings.system.wholeBackup.note.unknownDate', {
      defaultValue: 'an unknown date',
    });
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(dateLocale(), {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

const pct = (done: number, total: number) =>
  total > 0 ? Math.min(100, Math.floor((done * 100) / total)) : 0;

function Bar({ done, total }: { done: number; total: number }) {
  return (
    <div
      className={s.progress}
      role="progressbar"
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={pct(done, total)}
    >
      <div className={s.progressBar} style={{ width: `${pct(done, total)}%` }} />
    </div>
  );
}

/** "now 10.9 GB, version 31" and "the backup's 10.8 GB, version 31" in one line */
export function dbLine(db: BundleDb): string {
  const incomingVersion = db.incoming.schema_version;
  const theirs =
    incomingVersion != null
      ? i18nT('settings.system.wholeBackup.plan.dbBackupVersion', {
          defaultValue: 'backup {{size}}, version {{version}}',
          size: sizeOf(db.incoming.size),
          version: incomingVersion,
        })
      : i18nT('settings.system.wholeBackup.plan.dbBackup', {
          defaultValue: 'backup {{size}}',
          size: sizeOf(db.incoming.size),
        });
  if (!db.current)
    return i18nT('settings.system.wholeBackup.plan.dbNotOnServer', {
      defaultValue: '{{theirs}}. Not on this server yet.',
      theirs,
    });
  const currentVersion = db.current.schema_version;
  const ours =
    currentVersion != null
      ? i18nT('settings.system.wholeBackup.plan.dbNowVersion', {
          defaultValue: 'now {{size}}, version {{version}}, changed {{when}}',
          size: sizeOf(db.current.size),
          version: currentVersion,
          when: whenOf(db.current.modified),
        })
      : i18nT('settings.system.wholeBackup.plan.dbNow', {
          defaultValue: 'now {{size}}, changed {{when}}',
          size: sizeOf(db.current.size),
          when: whenOf(db.current.modified),
        });
  return `${theirs} · ${ours}`;
}

/** what the confirm says, in a few lines */
export function confirmText(plan: BundlePlan): string {
  const version = plan.app_version ? plan.app_version.split('+')[0] : null;
  const made = version
    ? i18nT('settings.system.wholeBackup.confirm.madeBy', {
        defaultValue: 'Made {{when}} by SoulSync {{version}}.',
        when: whenOf(plan.created),
        version,
      })
    : i18nT('settings.system.wholeBackup.confirm.made', {
        defaultValue: 'Made {{when}}.',
        when: whenOf(plan.created),
      });
  const what = plan.databases.map((d) => d.label.toLowerCase());
  const files = [...(plan.saves ? [plan.saves] : []), ...plan.artwork].map((a) =>
    a.label.toLowerCase(),
  );
  const lines = [
    made,
    i18nT('settings.system.wholeBackup.confirm.putsBack', {
      defaultValue: 'Puts back: {{list}}.',
      list: [...what, ...files].join(', '),
    }),
    i18nT('settings.system.wholeBackup.confirm.keptSwap', {
      defaultValue:
        'What is there now is kept beside it, and the backup is swapped in the next time SoulSync starts.',
    }),
  ];
  if (plan.key?.warn) lines.push(plan.key.message);
  return lines.join('\n\n');
}

export function WholeBackup({ shown }: { shown: boolean }) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<BundleStatus | null>(null);
  const [includeKey, setIncludeKey] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [sending, setSending] = useState<{ sent: number; total: number; name: string } | null>(
    null,
  );
  const stop = useRef(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const fetched = useRef<string | null>(null);

  const read = useCallback(async () => {
    try {
      const res = await fetch(BASE);
      const data = (await res.json()) as BundleStatus;
      if (data.success) setStatus(data);
    } catch {
      setStatus(null);
    }
  }, []);

  useEffect(() => {
    if (shown) void read();
  }, [shown, read]);

  // something runs on the server: ask again until it's done
  const exportState = status?.export?.state;
  const uploadState = status?.upload?.state;
  useEffect(() => {
    if (!shown) return;
    if (exportState !== 'preparing' && exportState !== 'cancelling' && uploadState !== 'checking')
      return;
    const timer = window.setTimeout(() => void read(), 1000);
    return () => window.clearTimeout(timer);
  }, [shown, status, exportState, uploadState, read]);

  // ready: the browser saves it. once per download, and the link stays in
  // case the browser blocked it
  const ready = status?.export?.state === 'ready' ? status.export : null;
  const downloadUrl = ready ? `${BASE}/export/${encodeURIComponent(ready.id)}/download` : '';
  useEffect(() => {
    if (!ready || fetched.current === ready.id) return;
    fetched.current = ready.id;
    const a = document.createElement('a');
    a.href = downloadUrl;
    a.download = '';
    document.body.appendChild(a);
    a.click();
    a.remove();
    toast(
      t('settings.system.wholeBackup.toast.downloading', {
        defaultValue: 'Your backup is downloading.',
      }),
      'success',
    );
  }, [ready, downloadUrl, t]);

  /** stop a download still being prepared (#2589): it stops at its next
   *  step, removes its own copies and frees the way for the next backup */
  const cancelExport = async () => {
    setBusy('cancel-export');
    try {
      const { body } = await call('/export', { method: 'DELETE' });
      if (!body.success)
        toast(
          t('settings.system.wholeBackup.toast.notCancelled', {
            defaultValue: 'Not cancelled: {{error}}',
            error: body.error,
          }),
          'error',
        );
    } catch {
      toast(
        t('settings.system.wholeBackup.toast.didNotGoThrough', {
          defaultValue: 'That did not go through. Try again in a moment.',
        }),
        'error',
      );
    } finally {
      setBusy(null);
      await read();
    }
  };

  const prepare = async () => {
    setBusy('export');
    try {
      const { body } = await call('/export', json({ include_key: includeKey }));
      if (!body.success)
        toast(
          t('settings.system.wholeBackup.toast.noDownload', {
            defaultValue: 'No download: {{error}}',
            error: body.error,
          }),
          'error',
        );
    } catch {
      toast(
        t('settings.system.wholeBackup.toast.didNotGoThrough', {
          defaultValue: 'That did not go through. Try again in a moment.',
        }),
        'error',
      );
    } finally {
      setBusy(null);
      await read();
    }
  };

  const upload = async (file: File) => {
    stop.current = false;
    setSending({ sent: 0, total: file.size, name: file.name });
    try {
      const start = await call('/upload', json({ size: file.size, filename: file.name }));
      if (!start.body.success || !start.body.upload) {
        toast(
          t('settings.system.wholeBackup.toast.notUploaded', {
            defaultValue: 'Not uploaded: {{error}}',
            error: start.body.error,
          }),
          'error',
        );
        return;
      }
      const id = start.body.upload.id;
      const piece = start.body.upload.chunk_size || status?.chunk_size || 8 * 1024 * 1024;
      let offset = 0;
      let tries = 0;
      while (offset < file.size) {
        if (stop.current) {
          await call(`/upload/${encodeURIComponent(id)}`, { method: 'DELETE' });
          toast(
            t('settings.system.wholeBackup.toast.uploadStopped', {
              defaultValue: 'Upload stopped.',
            }),
            'info',
          );
          return;
        }
        let answer: { status: number; body: Answer };
        try {
          // one piece in memory at a time, never the whole file
          const bytes = await file.slice(offset, offset + piece).arrayBuffer();
          answer = await call(`/upload/${encodeURIComponent(id)}?offset=${offset}`, {
            method: 'PUT',
            headers: { 'Content-Type': 'application/octet-stream' },
            body: bytes,
          });
        } catch {
          // a dropped connection: ask again, from where the server is
          if (++tries > 5) throw new Error('lost');
          await new Promise((r) => window.setTimeout(r, 1000 * tries));
          continue;
        }
        if (answer.status === 409 && typeof answer.body.received === 'number') {
          offset = answer.body.received;
        } else if (!answer.body.success || !answer.body.upload) {
          toast(
            t('settings.system.wholeBackup.toast.notUploaded', {
              defaultValue: 'Not uploaded: {{error}}',
              error: answer.body.error,
            }),
            'error',
          );
          return;
        } else {
          offset = answer.body.upload.received;
          tries = 0;
        }
        setSending({ sent: offset, total: file.size, name: file.name });
      }
      const check = await call(`/upload/${encodeURIComponent(id)}/check`, json({}));
      if (!check.body.success)
        toast(
          t('settings.system.wholeBackup.toast.notChecked', {
            defaultValue: 'Not checked: {{error}}',
            error: check.body.error,
          }),
          'error',
        );
    } catch {
      toast(
        t('settings.system.wholeBackup.toast.uploadFailed', {
          defaultValue: 'The upload stopped. Try again; it is checked before anything changes.',
        }),
        'error',
      );
    } finally {
      setSending(null);
      await read();
    }
  };

  const choose = () => fileInput.current?.click();

  const discard = async (id: string) => {
    setBusy('discard');
    try {
      await call(`/upload/${encodeURIComponent(id)}`, { method: 'DELETE' });
    } finally {
      setBusy(null);
      await read();
    }
  };

  const restore = async (job: UploadJob) => {
    const plan = job.plan;
    if (!plan) return;
    const single = plan.kind === 'single';
    const ok =
      (await window.showConfirmDialog?.({
        title: single
          ? t('settings.system.wholeBackup.restore.singleTitle', {
              defaultValue: 'Restore the {{label}} database',
              label: String(plan.databases[0]?.label.toLowerCase()),
            })
          : t('settings.system.wholeBackup.restore.allTitle', {
              defaultValue: 'Restore everything',
            }),
        message: single
          ? plan.hot
            ? t('settings.system.wholeBackup.restore.musicMessage', {
                defaultValue:
                  'Put the music database back from this file? A copy of the database as it is now is kept first.',
              })
            : t('settings.system.wholeBackup.restore.videoMessage', {
                defaultValue:
                  'Put the video database back from this file? It is swapped in the next time SoulSync starts, and the database as it is now is kept.',
              })
          : confirmText(plan),
        confirmText: t('settings.system.wholeBackup.restore.action', { defaultValue: 'Restore' }),
        destructive: true,
      })) ?? false;
    if (!ok) return;
    setBusy('apply');
    try {
      const { body } = await call(
        `/upload/${encodeURIComponent(job.id)}/apply`,
        json({ confirm: true }),
      );
      if (!body.success)
        toast(
          t('settings.system.wholeBackup.toast.notRestored', {
            defaultValue: 'Not restored: {{error}}',
            error: body.error,
          }),
          'error',
        );
      else if (body.restart_needed)
        toast(
          t('settings.system.wholeBackup.toast.restartNeeded', {
            defaultValue: 'Ready. Restart SoulSync to finish the restore.',
          }),
          'success',
        );
      else
        toast(
          t('settings.system.wholeBackup.toast.restored', {
            defaultValue: 'Restored. Restart SoulSync to finish.',
          }),
          'success',
        );
    } catch {
      toast(
        t('settings.system.wholeBackup.toast.didNotGoThrough', {
          defaultValue: 'That did not go through. Try again in a moment.',
        }),
        'error',
      );
    } finally {
      setBusy(null);
      await read();
    }
  };

  const cancelStaged = async () => {
    const ok =
      (await window.showConfirmDialog?.({
        title: t('settings.system.wholeBackup.confirm.cancelRestore', {
          defaultValue: 'Cancel the restore',
        }),
        message: t('settings.system.wholeBackup.confirm.cancelRestoreMessage', {
          defaultValue:
            'Keep everything as it is now? The staged backup is deleted from the server.',
        }),
        confirmText: t('settings.system.wholeBackup.confirm.cancelRestore', {
          defaultValue: 'Cancel the restore',
        }),
        cancelText: t('settings.system.wholeBackup.confirm.keepIt', { defaultValue: 'Keep it' }),
        destructive: true,
      })) ?? false;
    if (!ok) return;
    setBusy('cancel');
    try {
      const { body } = await call('/staged', { method: 'DELETE' });
      if (!body.success) toast(`${body.error}`, 'error');
    } finally {
      setBusy(null);
      await read();
    }
  };

  const ex = status?.export;
  const up = status?.upload;
  const last = status?.last_restore;
  const recent = last?.at && Date.now() - new Date(last.at).getTime() < 3 * 86_400_000;

  let exportHelp: string;
  if (ex?.state === 'preparing') {
    const stage =
      ex.stage ??
      t('settings.system.wholeBackup.download.preparing', { defaultValue: 'Preparing' });
    exportHelp = t('settings.system.wholeBackup.download.progress', {
      defaultValue: '{{stage}}… {{percent}}%',
      stage,
      percent: pct(ex.done, ex.total),
    });
  } else if (ex?.state === 'cancelling') {
    exportHelp =
      ex.stage ?? t('settings.system.wholeBackup.download.stopping', { defaultValue: 'Stopping…' });
  } else if (ready) {
    exportHelp = t('settings.system.wholeBackup.download.ready', {
      defaultValue: 'Ready, {{size}} before it is zipped.',
      size: sizeOf(ready.size),
    });
  } else {
    exportHelp = t('settings.system.wholeBackup.download.hint', {
      defaultValue:
        'The databases are copied and checked first. A big library takes a few minutes.',
    });
  }

  return (
    <Card
      title={t('settings.system.wholeBackup.card.title', {
        defaultValue: 'Everything in one file',
      })}
      hint={t('settings.system.wholeBackup.card.hint', {
        defaultValue:
          'Every database, your in-game saves, profile pictures and playlist covers in one zip. Use it to keep a copy off this server, or to move SoulSync to a new one.',
      })}
    >
      {status?.staged ? (
        <Note
          info
          action={
            <Btn small busy={busy === 'cancel'} onClick={() => void cancelStaged()}>
              {t('settings.system.wholeBackup.restore.cancelStaged', { defaultValue: 'Cancel it' })}
            </Btn>
          }
        >
          {t('settings.system.wholeBackup.note.stagedReady', {
            defaultValue:
              'A restore of the backup made {{when}} is ready. Restart SoulSync to finish: it is swapped in at the start, and what is there now is kept beside it.',
            when: whenOf(status.staged.created),
          })}
        </Note>
      ) : null}
      {recent && last?.ok ? (
        <Note info>
          {t('settings.system.wholeBackup.note.lastRestore', {
            defaultValue:
              'The last start put back the backup made {{when}}. What was there before is kept beside it{{kept}}.',
            when: whenOf(last.created),
            kept: last.kept?.length ? ` (${last.kept.join(', ')})` : '',
          })}
        </Note>
      ) : null}
      {recent && last && !last.ok ? <Note>{last.error}</Note> : null}

      <Row
        label={t('settings.system.wholeBackup.download.label', {
          defaultValue: 'Download everything',
        })}
        help={exportHelp}
      >
        {ex?.state === 'preparing' || ex?.state === 'cancelling' ? (
          <Btn
            small
            busy={busy === 'cancel-export' || ex.state === 'cancelling'}
            onClick={() => void cancelExport()}
          >
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </Btn>
        ) : null}
        {ready ? (
          <a className={`${s.btn} ${s.btnSm}`} href={downloadUrl}>
            {t('settings.system.wholeBackup.download.action', { defaultValue: 'Download' })}
          </a>
        ) : (
          <Btn
            kind="primary"
            small
            busy={busy === 'export' || ex?.state === 'preparing'}
            onClick={() => void prepare()}
          >
            {t('settings.system.wholeBackup.download.action', { defaultValue: 'Download' })}
          </Btn>
        )}
      </Row>
      {ex?.state === 'preparing' ? <Bar done={ex.done} total={ex.total} /> : null}
      {ex?.state === 'failed' ? <Note>{ex.error}</Note> : null}
      {ready?.note ? <Note>{ready.note}</Note> : null}
      <Row
        label={t('settings.system.wholeBackup.card.keyLabel', {
          defaultValue: 'Put the encryption key in it',
        })}
        htmlFor="bundle-include-key"
        help={t('settings.system.wholeBackup.card.keyHint', {
          defaultValue:
            'Every login and API key saved in Settings is locked with this key. With it in the file, a restore on another server has them all, and anyone with the file can read them. Without it, the file says a key is needed.',
        })}
      >
        <Switch
          id="bundle-include-key"
          checked={includeKey}
          disabled={!status?.key_file}
          onChange={(e) => setIncludeKey(e.currentTarget.checked)}
        />
      </Row>
      {includeKey ? (
        <Note>
          {t('settings.system.wholeBackup.note.keyLikePassword', {
            defaultValue:
              'Keep this file like a password: anyone who has it can read your saved logins.',
          })}
        </Note>
      ) : null}

      <Row
        label={t('settings.system.wholeBackup.upload.label', {
          defaultValue: 'Restore from a file',
        })}
        help={t('settings.system.wholeBackup.upload.hint', {
          defaultValue:
            'A backup zip from here, or one database backup file. It is checked before anything changes.',
        })}
      >
        <input
          ref={fileInput}
          type="file"
          hidden
          aria-label={t('settings.system.wholeBackup.upload.fileAria', {
            defaultValue: 'Backup file',
          })}
          onChange={(e) => {
            const f = e.currentTarget.files?.[0];
            e.currentTarget.value = '';
            if (f) void upload(f);
          }}
        />
        <Btn
          small
          busy={!!sending || up?.state === 'checking'}
          disabled={up?.state === 'applying'}
          onClick={choose}
        >
          {t('settings.system.wholeBackup.upload.chooseFile', { defaultValue: 'Choose a file' })}
        </Btn>
      </Row>
      {sending ? (
        <>
          <Row
            label={t('settings.system.wholeBackup.upload.uploading', {
              defaultValue: 'Uploading {{name}}',
              name: sending.name,
            })}
            help={t('settings.system.wholeBackup.upload.progress', {
              defaultValue: '{{sent}} of {{total}} · {{percent}}%',
              sent: sizeOf(sending.sent),
              total: sizeOf(sending.total),
              percent: pct(sending.sent, sending.total),
            })}
          >
            <Btn small onClick={() => (stop.current = true)}>
              {t('settings.system.wholeBackup.upload.stop', { defaultValue: 'Stop' })}
            </Btn>
          </Row>
          <Bar done={sending.sent} total={sending.total} />
        </>
      ) : null}
      {!sending && up?.state === 'checking' ? (
        <>
          <Row
            label={
              up.stage ??
              t('settings.system.wholeBackup.upload.checking', { defaultValue: 'Checking' })
            }
            help={up.total ? `${pct(up.done, up.total)}%` : undefined}
          />
          <Bar done={up.done} total={up.total} />
        </>
      ) : null}
      {!sending && up?.state === 'refused' ? (
        <Note
          action={
            <Btn small onClick={choose}>
              {t('settings.system.wholeBackup.upload.anotherFile', {
                defaultValue: 'Another file',
              })}
            </Btn>
          }
        >
          {up.error}
        </Note>
      ) : null}
      {!sending && up?.state === 'ready' && up.plan ? (
        <PlanView
          job={up}
          busy={busy}
          onRestore={() => void restore(up)}
          onDiscard={() => void discard(up.id)}
        />
      ) : null}
    </Card>
  );
}

function FilesRow({ files: { label, incoming, current } }: { files: BundleFiles }) {
  const { t } = useTranslation();
  return (
    <Row
      label={label}
      help={t('settings.system.wholeBackup.plan.filesRow', {
        count: incoming,
        current,
        defaultValue_one: 'backup {{count}} file · now {{current}}',
        defaultValue_other: 'backup {{count}} files · now {{current}}',
      })}
    />
  );
}

function PlanView({
  job,
  busy,
  onRestore,
  onDiscard,
}: {
  job: UploadJob;
  busy: string | null;
  onRestore: () => void;
  onDiscard: () => void;
}) {
  const { t } = useTranslation();
  const plan = job.plan!;
  const version = plan.app_version ? plan.app_version.split('+')[0] : null;
  const made =
    plan.kind === 'bundle'
      ? version
        ? t('settings.system.wholeBackup.plan.madeByChecked', {
            defaultValue: 'Made {{when}} by SoulSync {{version}}. Every file checked out.',
            when: whenOf(plan.created),
            version,
          })
        : t('settings.system.wholeBackup.plan.madeChecked', {
            defaultValue: 'Made {{when}}. Every file checked out.',
            when: whenOf(plan.created),
          })
      : t('settings.system.wholeBackup.plan.singleChecked', {
          defaultValue: 'A {{label}} database. It checked out.',
          label: String(plan.databases[0]?.label.toLowerCase()),
        });
  return (
    <div
      aria-label={t('settings.system.wholeBackup.plan.aria', {
        defaultValue: 'What the restore changes',
      })}
    >
      <Note info>
        {job.filename}: {made}
      </Note>
      {plan.databases.map((d) => (
        <Row key={d.name} label={d.label} help={dbLine(d)} />
      ))}
      {plan.saves ? <FilesRow files={plan.saves} /> : null}
      {plan.saves?.note ? <Note>{plan.saves.note}</Note> : null}
      {!plan.saves && plan.databases.some((d) => d.name === 'games') && plan.kind === 'bundle' ? (
        <Note info>
          {t('settings.system.wholeBackup.plan.noSaves', {
            defaultValue:
              'The backup has no in-game saves. The ones on this server stay as they are.',
          })}
        </Note>
      ) : null}
      {plan.artwork.map((a) => (
        <FilesRow key={a.name} files={a} />
      ))}
      {plan.key ? (
        plan.key.warn ? (
          <Note>{plan.key.message}</Note>
        ) : (
          <Note info>{plan.key.message}</Note>
        )
      ) : null}
      {plan.video_restore_pending ? (
        <Note info>
          {t('settings.system.wholeBackup.plan.videoPending', {
            defaultValue: 'The video restore staged before is replaced by this one.',
          })}
        </Note>
      ) : null}
      <Row label={t('settings.system.wholeBackup.plan.putBack', { defaultValue: 'Put it back' })}>
        <Btn kind="danger" small busy={busy === 'apply'} onClick={onRestore}>
          {t('settings.system.wholeBackup.restore.action', { defaultValue: 'Restore' })}
        </Btn>
        <Btn small busy={busy === 'discard'} onClick={onDiscard}>
          {t('settings.system.wholeBackup.plan.discard', { defaultValue: 'Discard' })}
        </Btn>
      </Row>
    </div>
  );
}
