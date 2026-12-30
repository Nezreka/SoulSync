import { useCallback, useEffect, useRef, useState } from 'react';

import { appURL } from '@/platform/url-base';

/** the server's work on many collections at once (core/video/collections/convert.py):
 *  look at what each would follow, let them follow it, or put them back */

export const many = (n: number, one = 'collection') =>
  `${n.toLocaleString('en')} ${one}${n === 1 ? '' : 's'}`;

export interface Candidate {
  server_id: string;
  name: string;
  section?: string | null;
  /** what it's to follow. none: the server tells from what's in it */
  kind?: 'smart' | 'list';
  definition?: Record<string, unknown>;
  label?: string;
  /** settings that don't come along */
  lost?: string[];
  /** it keeps to its list's own order */
  ranked?: boolean;
  /** why its own definition says nothing SoulSync can follow */
  why?: string;
  /** where Kometa has it */
  from?: { library: string; file: string; title: string; pack?: string; key?: string };
}
export interface Plan {
  ok: boolean;
  server_id: string;
  name: string;
  error?: string;
  skipped?: boolean;
  section?: string | null;
  media_type?: 'movie' | 'show';
  kind?: 'smart' | 'list';
  definition?: Record<string, unknown>;
  /** what the server found it to be. none: it follows what it was sent with */
  label?: string | null;
  /** why it can't follow what it was sent with, and follows this instead */
  instead?: string | null;
  held?: number;
  add?: number;
  extra?: number;
  missing?: number;
  unknown?: number;
  add_titles?: string[];
  extra_titles?: string[];
}
export interface Moved {
  ok: boolean;
  server_id: string;
  name: string;
  error?: string;
  skipped?: boolean;
  conversion_id?: number;
  added?: number;
  removed?: number;
  total?: number;
  /** undone: titles that have left the server since */
  lost?: number;
}
export type What = 'plan' | 'convert' | 'undo';
export interface Status {
  running: boolean;
  phase: string;
  what: What | null;
  label?: string | null;
  done: number;
  total: number;
  name?: string | null;
  error?: string | null;
}
type Answer = Status & { results: (Plan & Moved)[]; next: number };

const EVERY = 700;
export async function ask<T>(path: string, body?: unknown): Promise<T> {
  const r = await fetch(
    appURL('/api/video/collections/convert' + path),
    body === undefined
      ? undefined
      : {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(body),
        },
  );
  const data = (await r.json().catch(() => null)) as (T & { ok?: boolean; error?: string }) | null;
  if (!r.ok || !data || data.ok === false)
    throw new Error(data?.error || 'The server answered HTTP ' + r.status);
  return data;
}

export interface MoveJob {
  /** the run that's on, or the one that ended last on this page */
  status: Status | null;
  results: (Plan & Moved)[];
  running: boolean;
  /** it's known whether a run is on */
  ready: boolean;
  error: string;
  start: (what: What, body: unknown) => Promise<void>;
}
export function useMoveJob(): MoveJob {
  const [status, setStatus] = useState<Status | null>(null);
  const [results, setResults] = useState<(Plan & Moved)[]>([]);
  const [error, setError] = useState('');
  const [ready, setReady] = useState(false);
  const next = useRef(0);
  const running = Boolean(status?.running);

  const read = useCallback(async () => {
    const got = await ask<Answer>('/status?since=' + next.current);
    // a new run has begun somewhere else: its results are counted from none
    if (got.next < next.current) next.current = 0;
    else {
      next.current = got.next;
      if (got.results.length) setResults((old) => [...old, ...got.results]);
    }
    const { results: _results, next: _next, ...now } = got;
    return now as Status;
  }, []);
  // one that was started before, or in another tab, is picked up where it is
  useEffect(() => {
    let gone = false;
    read()
      .then((now) => {
        if (gone) return;
        if (now.running) setStatus(now);
        else {
          next.current = 0;
          setResults([]);
        }
        setReady(true);
      })
      .catch(() => !gone && setReady(true));
    return () => {
      gone = true;
    };
  }, [read]);
  useEffect(() => {
    if (!running) return;
    let misses = 0;
    let gone = false;
    let timer = 0;
    const look = () => {
      read()
        .then((now) => {
          misses = 0;
          if (gone) return;
          if (now.phase === 'error') setError(now.error || 'It stopped halfway.');
          setStatus(now);
          if (now.running) timer = window.setTimeout(look, EVERY);
        })
        .catch(() => {
          if (gone) return;
          // a restart of the server takes a minute, and ends the run
          if (++misses > 60) {
            setError('The server stopped answering. Look under “Moved before” for what was done.');
            setStatus(null);
          } else timer = window.setTimeout(look, EVERY * 2);
        });
    };
    timer = window.setTimeout(look, EVERY / 2);
    return () => {
      gone = true;
      window.clearTimeout(timer);
    };
  }, [running, read]);

  const start = useCallback(async (what: What, body: unknown) => {
    setError('');
    try {
      const { total } = await ask<{ total: number }>(
        { plan: '/plan', convert: '', undo: '/undo' }[what],
        body,
      );
      next.current = 0;
      setResults([]);
      setStatus({ running: true, phase: 'starting', what, done: 0, total });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'The server didn’t take it.');
    }
  }, []);
  return { status, results, running, ready, error, start };
}
