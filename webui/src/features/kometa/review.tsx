import { useMemo, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { Badge } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import type { PlexCollection, Report } from './analysis';

import { match } from './match';
import styles from './review.module.css';

const pageSize = 40;
const label = (s: string) => s.replaceAll('_', ' ');

function Results({ report }: { report: Report }) {
  const [plex, setPlex] = useState<PlexCollection[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [failure, setFailure] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const [mapping, setMapping] = useState(new Map<string, string>());
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('');
  const [kind, setKind] = useState('');
  const [limit, setLimit] = useState(pageSize);
  const [warningLimit, setWarningLimit] = useState(pageSize);
  const libraries = [...new Set(report.entries.map((e) => e.library).filter(Boolean))];
  const sections = useMemo(
    () => [...new Set(plex?.map((c) => c.section).filter(Boolean))].sort(),
    [plex],
  );
  const rows = useMemo(() => {
    const claims = new Map<string, number>();
    const results = report.entries.map((entry, index) => {
      const section =
        mapping.get(entry.library) ??
        (plex && !sections.includes(entry.library) ? '' : entry.library);
      return { ...entry, index, section, ...match(entry, plex, section) };
    });
    for (const row of results) if (row.id) claims.set(row.id, (claims.get(row.id) ?? 0) + 1);
    return results.map((row) =>
      row.id && claims.get(row.id)! > 1
        ? { ...row, status: 'Multiple definitions', id: undefined, count: undefined }
        : row,
    );
  }, [mapping, plex, report, sections]);
  const visible = rows.filter(
    (r) =>
      (!kind || r.kind === kind) &&
      (!filter || r.status === filter || r.state === filter) &&
      [r.name, r.library, r.file, ...r.keys, ...r.unknown]
        .join(' ')
        .toLowerCase()
        .includes(search.toLowerCase().trim()),
  );

  async function compare() {
    setLoading(true);
    setFailure(false);
    setPlex(null);
    setMapping(new Map());
    setFilter('');
    const controller = new AbortController();
    request.current = controller;
    try {
      const response = await fetch(appURL('/api/video/collections/server'), {
        signal: controller.signal,
      });
      if (!response.ok) throw new Error();
      const body = await response.json();
      if (!body.ok || body.server !== 'plex' || !Array.isArray(body.collections)) throw new Error();
      setPlex(body.collections);
    } catch {
      if (!controller.signal.aborted) setFailure(true);
    } finally {
      setLoading(false);
    }
  }
  function download() {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(
      new Blob([JSON.stringify({ ...report, entries: rows }, null, 2)], {
        type: 'application/json',
      }),
    );
    link.download = 'kometa-review.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  return (
    <>
      <div className={styles.stats} aria-live="polite">
        <span>
          <strong>{report.files}</strong> YAML files
        </span>
        <span>
          <strong>{rows.length}</strong> definitions
        </span>
        <span>
          <strong>{rows.filter((r) => r.state === 'Referenced').length}</strong> referenced
        </span>
        <span>
          <strong>{report.issues.length}</strong> source warnings
        </span>
      </div>
      <p className={styles.note}>
        {report.config} · This inventory shows recognized keys and declared schedules. Template
        variables, conditions and runtime behavior still need review. Keep your original files.
      </p>
      {report.issues.length > 0 && (
        <details className={styles.box}>
          <summary>Review {report.issues.length} source warnings</summary>
          {report.issues.slice(0, warningLimit).map(({ file, key, reason }, i) => (
            <p key={i}>
              <b>
                {file} · {key}
              </b>{' '}
              — {reason}
            </p>
          ))}
          {report.issues.length > warningLimit && (
            <button type="button" onClick={() => setWarningLimit(warningLimit + pageSize)}>
              More warnings
            </button>
          )}
        </details>
      )}
      <div className={styles.actions}>
        <button type="button" onClick={() => void compare()} disabled={loading}>
          {loading ? 'Reading Plex…' : plex ? 'Refresh Plex comparison' : 'Compare with Plex'}
        </button>
        <button type="button" onClick={download}>
          Download full report
        </button>
      </div>
      {failure && (
        <p role="alert">
          Could not read Plex collections. Check the active video server and try again. Your
          inventory is still available.
        </p>
      )}
      {plex && (
        <>
          <p className={styles.note}>
            Read {plex.length} Plex collections. Only identical titles in the same section qualify.
            Verify IDs before adoption. Missing results can also mean a section was unavailable.
          </p>
          <details className={styles.box} open={libraries.some((l) => !sections.includes(l))}>
            <summary>Library mapping · {libraries.length} libraries</summary>
            {libraries.map((l) => (
              <label key={l} className={styles.actions}>
                {l}
                <select
                  aria-label={'Plex section for ' + l}
                  value={mapping.get(l) ?? (sections.includes(l) ? l : '')}
                  onChange={(e) => {
                    setMapping(new Map(mapping).set(l, e.target.value));
                    setFilter('');
                  }}
                >
                  <option value="">Unmapped</option>
                  {sections.map((s) => (
                    <option key={s}>{s}</option>
                  ))}
                </select>
              </label>
            ))}
          </details>
        </>
      )}
      <div className={styles.actions}>
        <input
          aria-label="Search definitions"
          type="search"
          placeholder="Search titles, libraries, files or keys"
          value={search}
          onChange={(e) => {
            setSearch(e.target.value);
            setLimit(pageSize);
          }}
        />
        <select
          aria-label="Definition type"
          value={kind}
          onChange={(e) => {
            setKind(e.target.value);
            setLimit(pageSize);
          }}
        >
          <option value="">All types</option>
          {[...new Set(rows.map((r) => r.kind))].map((k) => (
            <option value={k} key={k}>
              {label(k)}
            </option>
          ))}
        </select>
        <select
          aria-label="Reference or match status"
          value={filter}
          onChange={(e) => {
            setFilter(e.target.value);
            setLimit(pageSize);
          }}
        >
          <option value="">All statuses</option>
          {[...new Set(rows.flatMap((r) => [r.state, r.status]))].map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
      </div>
      <p className={styles.note} role="status">
        Showing {Math.min(limit, visible.length)} of {visible.length} results
      </p>
      <div>
        {visible.slice(0, limit).map((r) => (
          <details className={styles.row} key={r.index}>
            <summary>
              <b>{r.name}</b> <Badge>{label(r.kind)}</Badge> <Badge>{r.state}</Badge>{' '}
              {r.status !== 'Inventory only' && (
                <Badge tone={r.id ? 'info' : 'neutral'}>
                  {r.status}
                  {r.id ? ' · #' + r.id : ''}
                </Badge>
              )}
              {r.notes.length > 0 && <Badge tone="warning">Review</Badge>}
              <small>{[r.library, r.file].filter(Boolean).join(' · ')}</small>
            </summary>
            {r.id && (
              <p>
                Plex · {r.section} · {r.count} members
              </p>
            )}
            <p>Recognized keys · {r.keys.join(', ') || 'None'}</p>
            {r.unknown.length > 0 && <p>Unrecognized keys · {r.unknown.join(', ')}</p>}
            {r.schedules.map((s, i) => (
              <p key={i}>{s}</p>
            ))}
            {r.notes.map((s, i) => (
              <p key={i}>{s}</p>
            ))}
          </details>
        ))}
      </div>
      {visible.length > limit && (
        <button type="button" onClick={() => setLimit(limit + pageSize)}>
          Show more results
        </button>
      )}
    </>
  );
}

export function Review({ close }: { close: () => void }) {
  const file = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [report, setReport] = useState<Report | null>(null);
  const stop = useRef<() => void>(() => {});
  useEffect(() => {
    folder.current?.setAttribute('webkitdirectory', '');
    return () => stop.current();
  }, []);
  function pick(input: HTMLInputElement) {
    const files = Array.from(input.files ?? []).filter((f) =>
      input === folder.current ? /\.ya?ml$/i.test(f.name) : /\.(ya?ml|zip)$/i.test(f.name),
    );
    input.value = '';
    stop.current();
    setReport(null);
    setError('');
    setBusy(true);
    try {
      const worker = new Worker(new URL('./review.worker.ts', import.meta.url), { type: 'module' });
      const fail = () => {
        stop.current();
        setError('Analysis stopped. Try a smaller selection.');
        setBusy(false);
      };
      const timer = setTimeout(fail, 30000);
      stop.current = () => {
        clearTimeout(timer);
        worker.terminate();
      };
      worker.onerror = fail;
      worker.onmessage = ({ data }: MessageEvent<{ report?: Report; error?: string }>) => {
        stop.current();
        setReport(data.report ?? null);
        setError(data.error ?? '');
        setBusy(false);
      };
      worker.postMessage(files);
    } catch {
      stop.current();
      setBusy(false);
      setError('Could not start the local reader. Reload and try again.');
    }
  }
  return (
    <DialogFrame
      open
      onOpenChange={(open) => {
        if (!open) close();
      }}
      id="kometa-review"
    >
      <DialogHeader title="Review Kometa configuration">
        <Badge tone="info">Read only</Badge>
      </DialogHeader>
      <DialogBody>
        <div className={styles.content}>
          <div className={styles.box}>
            <b>Choose the folder containing config.yml</b>
            <p className={styles.note}>
              YAML stays in this browser. Artwork is skipped. No collections, posters or schedules
              will change. Reports include titles, paths and Plex IDs. Review before sharing.
            </p>
            <input
              hidden
              ref={folder}
              type="file"
              multiple
              onChange={(e) => pick(e.currentTarget)}
            />
            <input
              hidden
              ref={file}
              type="file"
              accept=".yml,.yaml,.zip"
              multiple
              onChange={(e) => pick(e.currentTarget)}
            />
            <div className={styles.actions}>
              <button type="button" disabled={busy} onClick={() => folder.current?.click()}>
                Choose folder
              </button>
              <button type="button" disabled={busy} onClick={() => file.current?.click()}>
                Choose ZIP or YAML
              </button>
            </div>
          </div>
          {busy && <p role="status">Reading configuration…</p>}
          {error && <p role="alert">{error}</p>}
          {report && <Results report={report} />}
        </div>
      </DialogBody>
      <DialogFooter>
        <button className={styles.close} type="button" onClick={close}>
          Done
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}

export function openReview() {
  if (document.getElementById('kometa-host')) return;
  const host = document.createElement('div');
  host.id = 'kometa-host';
  document.body.appendChild(host);
  const root = createRoot(host);
  const previous = document.activeElement;
  root.render(
    <Review
      close={() => {
        root.unmount();
        host.remove();
        if (previous instanceof HTMLElement) previous.focus();
      }}
    />,
  );
}
