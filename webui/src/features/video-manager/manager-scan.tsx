/**
 * the library manager's Scan (#2655): every library, or one server library
 * on its own, with the kind of scan, named before it starts ("Deep scan
 * Stand-Up Comedy"). one library's scan stays inside it: a deep scan only
 * removes titles whose files sit in that library's folders.
 */

import { useEffect, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';

import s from './video-manager.module.css';

type Mode = 'incremental' | 'full' | 'deep';
interface ServerLibrary {
  kind: 'movie' | 'show';
  title: string;
}

const MODES: { value: Mode; label: string; note: string }[] = [
  { value: 'incremental', label: 'Incremental update', note: 'What changed since the last scan.' },
  { value: 'full', label: 'Full refresh', note: 'Every title read again from the server.' },
  {
    value: 'deep',
    label: 'Deep scan',
    note: 'Every title read again, and titles the server no longer has are removed.',
  },
];

function toast(message: string, type = 'success') {
  window.showToast?.(message, type);
}

export function ScanDialog({
  kind,
  prefer,
  onClose,
}: {
  kind: 'movie' | 'show';
  /** the library the page is filtered to, picked first when the server has one by that name */
  prefer?: string;
  onClose: () => void;
}) {
  const [libraries, setLibraries] = useState<ServerLibrary[] | null>(null);
  const [target, setTarget] = useState<string>('all');
  const [mode, setMode] = useState<Mode>('incremental');

  useEffect(() => {
    let live = true;
    fetch('/api/video/scan/libraries', { headers: { Accept: 'application/json' } })
      .then((r) => r.json() as Promise<{ libraries?: ServerLibrary[] }>)
      .then((d) => {
        if (!live) return;
        const mine = (d.libraries ?? []).filter((l) => l.kind === kind);
        setLibraries(mine);
        const match = prefer
          ? mine.find((l) => l.title.toLowerCase() === prefer.toLowerCase())
          : undefined;
        if (match) setTarget(match.title);
      })
      .catch(() => live && setLibraries([]));
    return () => {
      live = false;
    };
  }, [kind, prefer]);

  const label = MODES.find((m) => m.value === mode)?.label ?? 'Scan';
  const what = target === 'all' ? (kind === 'movie' ? 'all movies' : 'all TV') : target;

  const run = async () => {
    onClose();
    if (target === 'all') {
      document.dispatchEvent(
        new CustomEvent('soulsync:video-scan-start', { detail: { mode, media_type: kind } }),
      );
      return;
    }
    try {
      const r = await fetch('/api/video/scan/request', {
        method: 'POST',
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode, media_type: kind, library: target }),
      });
      const d = (await r.json()) as { status?: string; error?: string };
      if (!r.ok || d.status === 'error') throw new Error(d.error || 'The scan did not start');
      toast(`${label} of ${target} started`);
    } catch (e) {
      toast(e instanceof Error ? e.message : 'The scan did not start', 'error');
    }
  };

  return (
    <DialogFrame open onOpenChange={(open) => !open && onClose()} className={s.dialog}>
      <DialogHeader title="Scan the library" closeLabel="Close" compact />
      <DialogBody>
        <div className={s.dialogBody}>
          <label className={s.dialogNote}>
            What to scan{' '}
            <select
              aria-label="What to scan"
              value={target}
              onChange={(e) => setTarget(e.target.value)}
            >
              <option value="all">
                {kind === 'movie' ? 'All movie libraries' : 'All TV libraries'}
              </option>
              {(libraries ?? []).map((l) => (
                <option key={l.title} value={l.title}>
                  {l.title}
                </option>
              ))}
            </select>
          </label>
          <div className={s.options} role="radiogroup" aria-label="Kind of scan">
            {MODES.map((m) => (
              <button
                key={m.value}
                type="button"
                role="radio"
                aria-checked={mode === m.value}
                className={s.option}
                onClick={() => setMode(m.value)}
              >
                <span className={s.optionRow}>
                  <span className={s.optionPath}>{m.label}</span>
                  <span className={s.optionMeta}>{m.note}</span>
                </span>
              </button>
            ))}
          </div>
          {target !== 'all' && mode === 'deep' ? (
            <p className={s.dialogNote}>
              Only titles whose files sit in {target}&apos;s own folders can be removed. Other
              libraries are left alone.
            </p>
          ) : null}
        </div>
      </DialogBody>
      <DialogFooter>
        <button type="button" className="pgf-btn" onClick={onClose}>
          Cancel
        </button>
        <button type="button" className="pgf-btn pgf-btn--main" onClick={() => void run()}>
          {label} {what}
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}
