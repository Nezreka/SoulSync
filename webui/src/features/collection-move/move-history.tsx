import { useEffect, useRef, useState } from 'react';

import { ago } from '@/features/collections-gallery/gallery';

import { ask, useMoveJob } from './move-job';
import s from './move.module.css';

interface Before {
  id: number;
  server_id: string;
  name: string;
  /** as sqlite writes a time */
  at: string;
  held: number;
  adopted: boolean;
  /** somebody has changed its rule since */
  edited: boolean;
}

/** what has been moved, with a way back for each. nothing at all: nothing to say */
export function MoveHistory({ stamp, undo }: { stamp: number; undo: (ids: number[]) => void }) {
  const [rows, setRows] = useState<Before[]>([]);
  const [picked, setPicked] = useState<ReadonlySet<number>>(new Set());
  useEffect(() => {
    let gone = false;
    ask<{ items: Before[] }>('/history')
      .then((d) => {
        if (gone) return;
        setRows(d.items ?? []);
        setPicked(new Set());
      })
      .catch(() => {});
    return () => {
      gone = true;
    };
  }, [stamp]);
  if (!rows.length) return null;
  const all = picked.size === rows.length;
  return (
    <details className={s.box}>
      <summary>Moved before ({rows.length})</summary>
      <p className={s.note}>
        Each can go back to what it held and followed until then. Its poster and name in Plex stay.
      </p>
      <ul className={s.before}>
        {rows.map((r) => (
          <li key={r.id}>
            <label>
              <input
                type="checkbox"
                checked={picked.has(r.id)}
                onChange={(e) => {
                  const next = new Set(picked);
                  if (e.target.checked) next.add(r.id);
                  else next.delete(r.id);
                  setPicked(next);
                }}
              />
              <span>{r.name}</span>
              <small>
                {['held ' + r.held, ago(r.at)].filter(Boolean).join(' · ')}
                {r.edited ? ' · you’ve changed its rule since, that goes too' : ''}
              </small>
            </label>
          </li>
        ))}
      </ul>
      <div className={s.next}>
        <button
          type="button"
          className={s.link}
          onClick={() => setPicked(all ? new Set() : new Set(rows.map((r) => r.id)))}
        >
          {all ? 'Choose none' : 'Choose all'}
        </button>
        <button
          type="button"
          className={s.btn}
          disabled={!picked.size}
          onClick={() => undo([...picked])}
        >
          Put {picked.size || ''} back
        </button>
      </div>
    </details>
  );
}

/** on its own, where nothing else runs these jobs */
export function MovedBefore() {
  const job = useMoveJob();
  const [stamp, setStamp] = useState(0);
  const { running } = job;
  const was = useRef(false);
  useEffect(() => {
    if (was.current && !running) setStamp((n) => n + 1);
    was.current = running;
  }, [running]);
  if (running && job.status?.what === 'undo')
    return (
      <p className={s.box} role="status">
        Putting back… {job.status.done} of {job.status.total}
      </p>
    );
  return (
    <>
      {job.error && (
        <p role="alert" className={s.alert}>
          {job.error}
        </p>
      )}
      <MoveHistory stamp={stamp} undo={(ids) => void job.start('undo', { ids })} />
    </>
  );
}
