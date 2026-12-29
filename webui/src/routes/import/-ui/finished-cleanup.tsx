import { useMutation, useQueryClient } from '@tanstack/react-query';
import clsx from 'clsx';
import { useEffect, useMemo, useRef, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { Button, Checkbox } from '@/components/form/form';
import { Notice } from '@/components/primitives';
import { useTranslation } from '@/i18n';

import type { FinishedFile, FinishedFolder, FinishedQuality } from '../-import.types';

import {
  clearFinishedFiles,
  invalidateAutoImportQueries,
  invalidateImportStagingQueries,
  lookAtFinishedFolders,
} from '../-import.api';
import { formatImportBytes } from '../-import.helpers';
import styles from './finished-cleanup.module.css';
import { getErrorMessage } from './import-shared';

/** why a song stays, in words. the server sends the reason's name */
function useReason() {
  const { t } = useTranslation();
  return (why: string | null) => {
    switch (why) {
      case 'unreadable':
        return t('import.cleanup.why.unreadable', { defaultValue: "This file can't be read" });
      case 'other_release':
        return t('import.cleanup.why.otherRelease', {
          defaultValue: 'Your library has it on another release only',
        });
      case 'unclear':
        return t('import.cleanup.why.unclear', {
          defaultValue: 'More than one song in your library could be it',
        });
      case 'in_use':
        return t('import.cleanup.why.inUse', { defaultValue: 'Your library plays this very file' });
      case 'gone':
        return t('import.cleanup.why.gone', {
          defaultValue: "Your library lists it, but its file isn't there",
        });
      case 'broken':
        return t('import.cleanup.why.broken', { defaultValue: "Your library's file is damaged" });
      case 'length':
        return t('import.cleanup.why.length', {
          defaultValue: "Not as long as your library's file",
        });
      case 'better':
        return t('import.cleanup.why.better', {
          defaultValue: 'Better quality than the one in your library',
        });
      case 'failed':
        return t('import.cleanup.why.failed', { defaultValue: "It couldn't be deleted" });
      default:
        return t('import.cleanup.why.unknown', { defaultValue: 'Not found in your library' });
    }
  };
}

/** FLAC 24/96, MP3 320 kbps */
export function qualityWords(quality: FinishedQuality | null | undefined): string {
  if (!quality?.format) return '';
  const { format, bitrate, bit_depth: depth, sample_rate: rate } = quality;
  if (depth && rate) return `${format} ${depth}/${Number((rate / 1000).toFixed(1))}`;
  return bitrate ? `${format} ${Math.round(bitrate)} kbps` : format;
}

const canGo = (folder: FinishedFolder) => folder.files.filter((file) => file.clear);
const sizeOf = (files: readonly FinishedFile[]) => files.reduce((sum, file) => sum + file.size, 0);

/**
 * What finished imports left in the import folder, and which of it the library
 * has (#3159). "Clear finished folders" acts when an import ends; this is for
 * everything that was finished before it was switched on.
 */
export function FinishedCleanup({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const { t } = useTranslation();
  return (
    <DialogFrame open={open} onOpenChange={onOpenChange}>
      <DialogHeader
        title={t('import.cleanup.title', { defaultValue: 'Clean up finished folders' })}
      >
        {t('import.cleanup.lede', {
          defaultValue:
            'Songs from finished imports that are still in the import folder. A song can go when your library has it on the same release, in a file that works and is at least as good.',
        })}
      </DialogHeader>
      {open ? <Cleanup onClose={() => onOpenChange(false)} /> : null}
    </DialogFrame>
  );
}

function Cleanup({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const reason = useReason();
  const queryClient = useQueryClient();
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [step, setStep] = useState({ done: 0, total: 0 });
  const [sure, setSure] = useState(false);
  const gone = useRef(new AbortController());

  const look = useMutation({
    mutationFn: () => lookAtFinishedFolders({ onStep: setStep, signal: gone.current.signal }),
    onMutate: () => {
      setStep({ done: 0, total: 0 });
      setPicked(new Set());
      setSure(false);
    },
  });
  const clear = useMutation({
    mutationFn: (files: string[]) =>
      clearFinishedFiles(files, { onStep: setStep, signal: gone.current.signal }),
    onMutate: () => setStep({ done: 0, total: 0 }),
    onSettled: () => {
      void invalidateImportStagingQueries(queryClient);
      void invalidateAutoImportQueries(queryClient);
    },
    onSuccess: () => lookAgain(),
  });
  const lookAgain = look.mutate;
  useEffect(() => {
    const stop = new AbortController();
    gone.current = stop;
    lookAgain();
    return () => stop.abort();
  }, [lookAgain]);

  const folders = useMemo(
    () =>
      [...(look.data ?? [])].sort(
        (a, b) => Number(canGo(b).length > 0) - Number(canGo(a).length > 0),
      ),
    [look.data],
  );
  const all = useMemo(() => folders.flatMap((folder) => folder.files), [folders]);
  const going = useMemo(() => all.filter((file) => file.clear), [all]);
  const chosen = going.filter((file) => picked.has(file.file));
  const busy = look.isPending || clear.isPending;

  const pick = (files: readonly FinishedFile[], on: boolean) => {
    setSure(false);
    setPicked((before) => {
      const next = new Set(before);
      for (const file of files)
        if (on) next.add(file.file);
        else next.delete(file.file);
      return next;
    });
  };

  return (
    <>
      <DialogBody>
        {clear.data ? (
          <Notice tone="success">
            {t('import.cleanup.cleared', {
              count: clear.data.cleared,
              size: formatImportBytes(clear.data.bytes, t),
              defaultValue_one: 'Deleted {{count}} song, {{size}} free again.',
              defaultValue_other: 'Deleted {{count}} songs, {{size}} free again.',
            })}
            {clear.data.kept.length ? (
              <ul className={styles.kept}>
                {clear.data.kept.map((file) => (
                  <li key={`${file.folder}/${file.name}`}>
                    {file.name}: {reason(file.why)}
                  </li>
                ))}
              </ul>
            ) : null}
          </Notice>
        ) : null}
        {(clear.error ?? look.error) ? (
          <Notice tone="danger">{getErrorMessage(clear.error ?? look.error)}</Notice>
        ) : null}

        {busy ? (
          <div className={styles.working} role="status">
            <span>
              {clear.isPending
                ? t('import.cleanup.clearing', { defaultValue: 'Checking once more and deleting…' })
                : t('import.cleanup.looking', {
                    defaultValue: 'Comparing the finished folders with your library…',
                  })}
              {step.total ? ` ${step.done} / ${step.total}` : ''}
            </span>
            <progress
              className={styles.bar}
              aria-hidden="true"
              {...(step.total ? { value: step.done, max: step.total } : {})}
            />
          </div>
        ) : look.data ? (
          folders.length ? (
            <>
              <div className={styles.head}>
                <span>
                  {t('import.cleanup.summary', {
                    count: going.length,
                    size: formatImportBytes(sizeOf(going), t),
                    stay: all.length - going.length,
                    defaultValue_one: '{{count}} song can go ({{size}}), {{stay}} stay',
                    defaultValue_other: '{{count}} songs can go ({{size}}), {{stay}} stay',
                  })}
                </span>
                {going.length ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => pick(going, chosen.length < going.length)}
                  >
                    {chosen.length < going.length
                      ? t('import.cleanup.pickAll', { defaultValue: 'Pick all' })
                      : t('import.cleanup.pickNone', { defaultValue: 'Pick none' })}
                  </Button>
                ) : null}
              </div>
              <ul className={styles.folders}>
                {folders.map((folder) => (
                  <Folder key={folder.path} folder={folder} picked={picked} onPick={pick} />
                ))}
              </ul>
            </>
          ) : (
            <Notice>
              {t('import.cleanup.nothing', {
                defaultValue: 'Nothing left over. Your finished imports are all cleaned up.',
              })}
            </Notice>
          )
        ) : null}
      </DialogBody>
      <DialogFooter>
        {sure ? (
          <span className={styles.sure} role="alert">
            {t('import.cleanup.sure', {
              count: chosen.length,
              defaultValue_one:
                "Delete {{count}} file from the import folder for good? Your library keeps its own. There's no way back.",
              defaultValue_other:
                "Delete {{count}} files from the import folder for good? Your library keeps its own. There's no way back.",
            })}
          </span>
        ) : null}
        <Button variant="ghost" onClick={() => (sure ? setSure(false) : onClose())}>
          {sure
            ? t('import.cleanup.back', { defaultValue: 'Keep them' })
            : t('import.cleanup.close', { defaultValue: 'Close' })}
        </Button>
        {!busy && look.error ? (
          <Button onClick={() => lookAgain()}>
            {t('import.cleanup.again', { defaultValue: 'Look again' })}
          </Button>
        ) : null}
        {going.length && !busy ? (
          <Button
            variant="primary"
            disabled={!chosen.length}
            onClick={() => {
              if (!sure) return setSure(true);
              setSure(false);
              clear.mutate(chosen.map((file) => file.file));
            }}
          >
            {sure
              ? t('import.cleanup.deleteNow', { defaultValue: 'Delete for good' })
              : t('import.cleanup.delete', {
                  count: chosen.length,
                  size: formatImportBytes(sizeOf(chosen), t),
                  defaultValue_one: 'Delete {{count}} song ({{size}})',
                  defaultValue_other: 'Delete {{count}} songs ({{size}})',
                })}
          </Button>
        ) : null}
      </DialogFooter>
    </>
  );
}

function Folder({
  folder,
  picked,
  onPick,
}: {
  folder: FinishedFolder;
  picked: ReadonlySet<string>;
  onPick: (files: readonly FinishedFile[], on: boolean) => void;
}) {
  const { t } = useTranslation();
  const reason = useReason();
  // a folder's songs are drawn when it's opened: there can be a thousand
  const [open, setOpen] = useState(false);
  const files = canGo(folder);
  const on = files.filter((file) => picked.has(file.file)).length;
  const what = [folder.artist, folder.album].filter(Boolean).join(' · ');
  return (
    <li className={styles.folder}>
      <div className={styles.folderRow}>
        <Checkbox
          checked={files.length > 0 && on === files.length}
          indeterminate={on > 0 && on < files.length}
          disabled={!files.length}
          aria-label={t('import.cleanup.pickFolder', {
            name: folder.name,
            defaultValue: 'Pick {{name}}',
          })}
          onCheckedChange={(checked) => onPick(files, Boolean(checked))}
        />
        <button
          type="button"
          className={styles.folderName}
          aria-expanded={open}
          onClick={() => setOpen((now) => !now)}
        >
          <span className={styles.name}>{folder.name}</span>
          {what ? <span className={styles.sub}>{what}</span> : null}
        </button>
        <span className={styles.count}>
          {files.length
            ? t('import.cleanup.folderCount', {
                can: files.length,
                total: folder.files.length,
                size: formatImportBytes(sizeOf(files), t),
                defaultValue: '{{can}} of {{total}} can go · {{size}}',
              })
            : t('import.cleanup.folderStays', { defaultValue: 'Stays' })}
        </span>
      </div>
      {open ? (
        <ul className={styles.files}>
          {folder.files.map((file) => (
            <li key={file.file} className={styles.file}>
              <Checkbox
                checked={picked.has(file.file)}
                disabled={!file.clear}
                aria-label={t('import.cleanup.pickFolder', {
                  name: file.name,
                  defaultValue: 'Pick {{name}}',
                })}
                onCheckedChange={(checked) => onPick([file], Boolean(checked))}
              />
              <div className={styles.fileText}>
                <span className={styles.name}>
                  {file.name}
                  {file.quality ? <em>{qualityWords(file.quality)}</em> : null}
                </span>
                {file.clear ? null : <span className={styles.why}>{reason(file.why)}</span>}
                {file.library ? (
                  <span className={clsx(styles.sub, styles.path)}>
                    {t('import.cleanup.inLibrary', {
                      path: file.library.path,
                      defaultValue: 'In your library: {{path}}',
                    })}
                    {file.library.quality ? ` (${qualityWords(file.library.quality)})` : ''}
                  </span>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      ) : null}
    </li>
  );
}
