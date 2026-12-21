import clsx from 'clsx';
import { useMemo, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { Badge } from '@/components/primitives';
import { appURL } from '@/platform/url-base';

import type { Entry, PlexCollection, Report, SourceNeed, SourceStatus, Wanted } from './analysis';
import type { Source } from './files';
import type { Extended } from './place';
import type { Job } from './review.worker';

import { KOMETA_VERSION } from './builtins';
import { match } from './match';
import styles from './review.module.css';

const pageSize = 40;
const MAX_LINK = 2 * 1024 * 1024;
const label = (s: string) => s.replaceAll('_', ' ');
const MOVES: [Entry['move'], string, string][] = [
  ['ready', 'Ready', 'Collection Studio has the same list, and nothing would be lost'],
  ['partly', 'Partly', 'The list would come over, some of its settings wouldn’t'],
  ['none', 'Kometa only', 'Rules, dynamic sets, overlays and playlists. Listed here, not moved'],
];
const STATUS: Record<SourceStatus, [string, 'success' | 'warning' | 'info' | 'neutral']> = {
  found: ['Found', 'success'],
  builtin: ['Built in', 'success'],
  missing: ['Missing', 'warning'],
  unreadable: ['Broken YAML', 'warning'],
  ambiguous: ['Two files fit', 'warning'],
  remote: ['On the web', 'info'],
  unknown: ['Not in Kometa', 'warning'],
  unsupported: ['Kometa decides', 'neutral'],
};
const WHY: Partial<Record<SourceStatus, string>> = {
  unreadable: 'The file is here but its YAML has an error. Fix it and upload it again.',
  ambiguous: 'A .yml and a .yaml by this name are both here. Upload the one Kometa uses.',
  unknown: `Kometa ${KOMETA_VERSION} doesn’t ship a default by this name. It may be retired, or misspelled.`,
  unsupported: 'Its path is worked out while Kometa runs, so it can’t be read here.',
};
const DONE: SourceStatus[] = ['found', 'builtin'];
// these no file can settle: they're explained, and don't hold the review up
const EXPLAINED: SourceStatus[] = ['unknown', 'unsupported'];

/** what's in it: every definition, what SoulSync could do with it, and what's in Plex */
function Preview({ report, open }: { report: Report; open: number }) {
  const [plex, setPlex] = useState<PlexCollection[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [failure, setFailure] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const [mapping, setMapping] = useState(new Map<string, string>());
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('');
  const [kind, setKind] = useState('');
  const [move, setMove] = useState<'' | Entry['move']>('');
  const [limit, setLimit] = useState(pageSize);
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
  const referenced = rows.filter((r) => r.state === 'Referenced');
  const inPlex = rows.filter((r) => r.id).length;
  const visible = rows.filter(
    (r) =>
      (!kind || r.kind === kind) &&
      (!move || (r.move === move && r.state === 'Referenced')) &&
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
      <div className={styles.moves} role="group" aria-label="What SoulSync could take over">
        {MOVES.map(([key, title, text]) => (
          <button
            key={key}
            type="button"
            aria-pressed={move === key}
            onClick={() => {
              setMove(move === key ? '' : key);
              setLimit(pageSize);
            }}
          >
            <strong>{referenced.filter((r) => r.move === key).length}</strong>
            <b>{title}</b>
            <span>{text}</span>
          </button>
        ))}
      </div>
      <p className={styles.note}>
        <b>This is a review, not a migration.</b> Nothing has changed in Plex, Kometa or SoulSync,
        and SoulSync doesn’t run Kometa files. A migration would recreate the ready lists as
        Collection Studio collections. It wouldn’t bring over rules, schedules, posters, overlays or
        operations: each of those is its own step.
        {open > 0
          ? ` ${open} ${open === 1 ? 'source is' : 'sources are'} still open, so more may turn up.`
          : ''}
      </p>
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
            {inPlex} of these {inPlex === 1 ? 'is' : 'are'} in Plex already, out of {plex.length}{' '}
            collections there. Only identical titles in the same section qualify. Verify IDs before
            adoption. Missing results can also mean a section was unavailable.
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
              {r.move !== 'none' && (
                <Badge tone={r.move === 'ready' ? 'success' : 'neutral'}>
                  {r.move === 'ready' ? 'Ready' : 'Partly'} · {r.twin}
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
            {r.lost.length > 0 && <p>Wouldn’t carry over · {r.lost.join(', ')}</p>}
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

function SourceRow({
  source,
  want,
  busy,
  upload,
  fetchLink,
}: {
  source: SourceNeed;
  want?: Wanted;
  busy: boolean;
  upload: (into: Wanted) => void;
  fetchLink: (links: Wanted[]) => void;
}) {
  const [word, tone] = STATUS[source.status];
  const name = want?.url ?? (source.label === '[redacted]' && want ? want.target : source.label);
  const open = want && !DONE.includes(source.status) && !EXPLAINED.includes(source.status);
  return (
    <li className={styles.source}>
      <div className={styles.sourceName}>
        <b>{name}</b>
        <Badge tone={tone}>{word}</Badge>
        {source.kind === 'folder' && (
          <Badge>{source.files ? `${source.files} files` : 'Folder'}</Badge>
        )}
        <small>
          {source.refs[0]}
          {source.refs.length > 1 && (
            <span title={source.refs.slice(1).join('\n')}> and {source.refs.length - 1} more</span>
          )}
        </small>
        {WHY[source.status] && <small>{WHY[source.status]}</small>}
        {source.similar && (
          <small>Collection Studio’s Easy setup has a similar pack: {source.similar}.</small>
        )}
      </div>
      {open && (
        <div className={styles.sourceActions}>
          {want.url && (
            <button type="button" disabled={busy} onClick={() => fetchLink([want])}>
              Fetch
            </button>
          )}
          <button type="button" disabled={busy} onClick={() => upload(want)}>
            {want.folder ? 'Upload its files' : 'Upload'}
          </button>
        </div>
      )}
    </li>
  );
}

/** the checklist: what the configuration reads, and what's still to give it */
function Sources({
  data,
  busy,
  pick,
  upload,
  fetchLinks,
}: {
  data: Extended;
  busy: boolean;
  pick: (what: 'files' | 'folder') => void;
  upload: (into: Wanted) => void;
  fetchLinks: (links: Wanted[]) => void;
}) {
  const { sources } = data.report;
  const wants = new Map(data.wanted.map((w) => [w.id, w]));
  const waiting = sources.filter(
    (s) => !DONE.includes(s.status) && !EXPLAINED.includes(s.status) && s.status !== 'remote',
  );
  const remote = sources.filter((s) => s.status === 'remote');
  const links = remote.map((s) => wants.get(s.id)).filter((w): w is Wanted => Boolean(w?.url));
  const groups: [string, string, SourceNeed[], boolean][] = [
    ['Needs a file', 'YAML only. Posters and other artwork are never needed.', waiting, true],
    [
      'On the web',
      'Nothing is fetched until you press Fetch. Your browser then asks that address directly.',
      remote,
      true,
    ],
    [
      'Can’t be settled here',
      'These don’t hold the review up.',
      sources.filter((s) => EXPLAINED.includes(s.status)),
      true,
    ],
    [
      'Built into Kometa',
      `Shipped with Kometa ${KOMETA_VERSION}. There is nothing to upload, and what they make isn’t listed one by one.`,
      sources.filter((s) => s.status === 'builtin'),
      false,
    ],
    ['Found', '', sources.filter((s) => s.status === 'found'), false],
  ];
  return (
    <>
      {waiting.length > 0 && (
        <div className={styles.box}>
          <b>
            {waiting.length} {waiting.length === 1 ? 'source needs' : 'sources need'} a file
          </b>
          <p className={styles.note}>
            Choose them all at once and each finds its place by name and folder, or use the button
            beside one. Files can be dropped here too.
          </p>
          <div className={styles.actions}>
            <button
              type="button"
              className={styles.primary}
              disabled={busy}
              onClick={() => pick('files')}
            >
              Upload missing files
            </button>
            <button type="button" disabled={busy} onClick={() => pick('folder')}>
              Look in a folder
            </button>
          </div>
        </div>
      )}
      {data.extra.length > 0 && (
        <details className={styles.box} open={data.extra.some((x) => x.why === 'unclear')}>
          <summary>
            {data.extra.length} {data.extra.length === 1 ? 'file was' : 'files were'} left out
          </summary>
          {data.extra.slice(0, pageSize).map((x) => (
            <p key={x.name} className={styles.note}>
              {x.name} ·{' '}
              {x.why === 'unclear'
                ? 'fits more than one source. Use Upload beside the right one.'
                : 'nothing in this configuration asks for it.'}
            </p>
          ))}
        </details>
      )}
      {groups.map(([title, note, rows, shown]) =>
        rows.length ? (
          <details key={title} className={styles.group} open={shown}>
            <summary>
              {title} <Badge>{rows.length}</Badge>
            </summary>
            {note && <p className={styles.note}>{note}</p>}
            {title === 'On the web' && links.length > 1 && (
              <button type="button" disabled={busy} onClick={() => fetchLinks(links)}>
                Fetch all {links.length}
              </button>
            )}
            <ul>
              {rows.map((s) => (
                <SourceRow
                  key={s.id}
                  source={s}
                  want={wants.get(s.id)}
                  busy={busy}
                  upload={upload}
                  fetchLink={fetchLinks}
                />
              ))}
            </ul>
          </details>
        ) : null,
      )}
      {!sources.length && <p className={styles.note}>This configuration reads no other files.</p>}
    </>
  );
}

function Notes({ report }: { report: Report }) {
  const [limit, setLimit] = useState(pageSize);
  const groups = [
    ['Problems', 'Worth fixing, whether or not you move anything.', 'problem'],
    [
      'Left to Kometa',
      'Nothing is wrong here. Kometa does these and this review doesn’t.',
      'review',
    ],
  ] as const;
  return groups.map(([title, note, level]) => {
    const rows = report.issues.filter((i) => i.level === level);
    return rows.length ? (
      <section key={level} className={styles.box}>
        <b>{title}</b>{' '}
        <Badge tone={level === 'problem' ? 'warning' : 'neutral'}>{rows.length}</Badge>
        <p className={styles.note}>{note}</p>
        {rows.slice(0, limit).map((i, n) => (
          <p key={n}>
            <b>
              {i.file} · {i.key}
            </b>
            <br />
            {i.reason}
          </p>
        ))}
        {rows.length > limit && (
          <button type="button" onClick={() => setLimit(limit + pageSize)}>
            Show more
          </button>
        )}
      </section>
    ) : null;
  });
}

type Tab = 'sources' | 'preview' | 'notes';

export function Review({ close }: { close: () => void }) {
  const file = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [data, setData] = useState<Extended | null>(null);
  const [tab, setTab] = useState<Tab>('sources');
  const [path, setPath] = useState('');
  const [drag, setDrag] = useState(false);
  const stop = useRef<() => void>(() => {});
  /** what the open file window is for: one source, or whichever fit */
  const into = useRef<Wanted | undefined>(undefined);
  const asking = useRef<AbortController | null>(null);
  useEffect(() => {
    folder.current?.setAttribute('webkitdirectory', '');
    return () => {
      stop.current();
      asking.current?.abort();
    };
  }, []);

  /** read in a worker, on top of what's already here. a failure keeps the review as it was */
  function run(job: Omit<Job, 'have'>, have = data?.sources ?? []) {
    return new Promise<Extended | null>((resolve) => {
      stop.current();
      setError('');
      setBusy('Reading the configuration…');
      const done = (next: Extended | null, problem = '') => {
        stop.current();
        stop.current = () => {};
        setBusy('');
        setError(problem);
        if (next) setData(next);
        resolve(next);
      };
      try {
        const worker = new Worker(new URL('./review.worker.ts', import.meta.url), {
          type: 'module',
        });
        const timer = setTimeout(
          () => done(null, 'That took too long. Try fewer files at once.'),
          30000,
        );
        stop.current = () => {
          clearTimeout(timer);
          worker.terminate();
        };
        worker.onerror = () => done(null, 'Reading stopped. Try fewer files at once.');
        worker.onmessage = ({ data: answer }: MessageEvent<Extended | { error: string }>) =>
          'error' in answer ? done(null, answer.error) : done(answer);
        worker.postMessage({ ...job, have } satisfies Job);
      } catch {
        done(null, 'Could not start the local reader. Reload and try again.');
      }
    });
  }
  function give(files: File[], where?: Wanted) {
    const yaml = files.filter((f) => /\.(ya?ml|zip)$/i.test(f.name));
    if (yaml.length) void run({ files: yaml, into: where });
    else if (files.length) setError('There are no YAML files in that.');
  }
  function pick(what: 'files' | 'folder', where?: Wanted) {
    into.current = where;
    (what === 'folder' ? folder : file).current?.click();
  }
  async function fetchLinks(links: Wanted[]) {
    const failed: string[] = [];
    let have = data?.sources ?? [];
    asking.current = new AbortController();
    for (const [i, link] of links.entries()) {
      setBusy(`Fetching ${i + 1} of ${links.length}…`);
      let text = '';
      try {
        const r = await fetch(link.url!, {
          credentials: 'omit',
          referrerPolicy: 'no-referrer',
          signal: AbortSignal.any([asking.current.signal, AbortSignal.timeout(20000)]),
        });
        if (!r.ok) throw new Error();
        text = await r.text();
        if (text.length > MAX_LINK || /^\s*<(?:!doctype|html)/i.test(text)) throw new Error();
      } catch {
        if (asking.current.signal.aborted) return;
        failed.push(link.url!);
        continue;
      }
      const next = await run({ texts: [{ path: link.target, text }], into: link }, have);
      if (next) have = next.sources;
      else failed.push(link.url!);
    }
    setBusy('');
    if (failed.length)
      setError(
        `Could not fetch ${failed.join(', ')}. The site may not allow it from a browser. Download it yourself and press Upload.`,
      );
  }
  async function readServer() {
    setBusy('Reading the folder on the server…');
    setError('');
    asking.current = new AbortController();
    try {
      const r = await fetch(appURL('/api/video/collections/kometa/folder'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ path }),
        signal: asking.current.signal,
      });
      const body = (await r.json()) as { ok: boolean; files?: Source[]; error?: string };
      if (!body.ok || !body.files) throw new Error(body.error || 'Could not read that folder.');
      await run({ texts: body.files }, []);
    } catch (e) {
      if (asking.current.signal.aborted) return;
      setBusy('');
      setError(e instanceof Error ? e.message : 'Could not read that folder.');
    }
  }

  const sources = data?.report.sources ?? [];
  const counted = sources.filter((s) => !EXPLAINED.includes(s.status));
  const done = counted.filter((s) => DONE.includes(s.status)).length;
  const open = counted.length - done;
  const problems = data?.report.issues.filter((i) => i.level === 'problem').length ?? 0;
  const tabs: [Tab, string, number][] = data
    ? [
        ['sources', 'Sources', open],
        ['preview', 'What’s in it', data.report.entries.length],
        ['notes', 'Notes', data.report.issues.length],
      ]
    : [];
  const idle = busy === '';
  return (
    <DialogFrame
      open
      onOpenChange={(o) => {
        if (!o) close();
      }}
      id="kometa-review"
    >
      <DialogHeader title="Review Kometa configuration">
        <Badge tone="info">Read only</Badge>
      </DialogHeader>
      <DialogBody>
        <div
          className={clsx(styles.content, drag && styles.dropping)}
          onDragOver={(e) => {
            e.preventDefault();
            setDrag(true);
          }}
          onDragLeave={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDrag(false);
          }}
          onDrop={(e) => {
            e.preventDefault();
            setDrag(false);
            if (idle) give(Array.from(e.dataTransfer.files));
          }}
        >
          {[file, folder].map((ref, i) => (
            <input
              key={i}
              hidden
              ref={ref}
              type="file"
              multiple
              accept={i ? undefined : '.yml,.yaml,.zip'}
              onChange={(e) => {
                const files = Array.from(e.currentTarget.files ?? []);
                e.currentTarget.value = '';
                give(files, into.current);
              }}
            />
          ))}
          {error && (
            <p role="alert" className={styles.alert}>
              {error}
            </p>
          )}
          {!data ? (
            <>
              <div className={styles.start}>
                <b>Start with config.yml</b>
                <p className={styles.note}>
                  That one file is enough. SoulSync lists every file it reads and asks for just the
                  ones it’s missing, so there is no need to pack up your artwork. Everything is read
                  in this browser.
                </p>
                <button
                  type="button"
                  className={styles.primary}
                  disabled={!idle}
                  onClick={() => pick('files')}
                >
                  Choose config.yml
                </button>
                <p className={styles.note}>A ZIP works too, or drop files anywhere here.</p>
              </div>
              <div className={styles.ways}>
                <div className={styles.box}>
                  <b>A folder on this computer</b>
                  <p className={styles.note}>
                    Only its YAML is read. Images are skipped, however many there are.
                  </p>
                  <button type="button" disabled={!idle} onClick={() => pick('folder')}>
                    Choose folder
                  </button>
                </div>
                <form
                  className={styles.box}
                  onSubmit={(e) => {
                    e.preventDefault();
                    void readServer();
                  }}
                >
                  <b>A folder on the server</b>
                  <p className={styles.note}>
                    Where SoulSync runs. It reads the YAML, changes nothing, and leaves your keys
                    and tokens there.
                  </p>
                  <div className={styles.actions}>
                    <input
                      aria-label="Kometa folder on the server"
                      placeholder="/kometa/config"
                      value={path}
                      onChange={(e) => setPath(e.target.value)}
                    />
                    <button type="submit" disabled={!idle || !path.trim()}>
                      Read
                    </button>
                  </div>
                </form>
              </div>
            </>
          ) : (
            <>
              <div className={styles.progress}>
                <div>
                  <b role="status">
                    {counted.length
                      ? `${done} of ${counted.length} sources resolved`
                      : 'No other sources'}
                  </b>
                  <span className={styles.note}>
                    {data.report.config} · {data.report.files} YAML{' '}
                    {data.report.files === 1 ? 'file' : 'files'}
                  </span>
                </div>
                <progress
                  max={counted.length || 1}
                  value={counted.length ? done : 1}
                  aria-label="Sources resolved"
                />
              </div>
              <div className={styles.tabs} role="tablist" aria-label="Review">
                {tabs.map(([key, title, n]) => (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    aria-selected={tab === key}
                    onClick={() => setTab(key)}
                  >
                    {title}
                    {key === 'sources' ? (n ? ` · ${n} to go` : ' · done') : ` · ${n}`}
                    {key === 'notes' && problems > 0 && <i aria-label={`${problems} problems`} />}
                  </button>
                ))}
              </div>
              {tab === 'sources' && (
                <Sources
                  data={data}
                  busy={!idle}
                  pick={pick}
                  upload={(w) => pick('files', w)}
                  fetchLinks={(l) => void fetchLinks(l)}
                />
              )}
              {/* kept while hidden: a Plex comparison and its mapping outlive a look at the sources */}
              <div hidden={tab !== 'preview'} className={styles.panel}>
                <Preview report={data.report} open={open} />
              </div>
              {tab === 'notes' &&
                (data.report.issues.length ? (
                  <Notes report={data.report} />
                ) : (
                  <p className={styles.note}>Nothing to point out.</p>
                ))}
            </>
          )}
        </div>
      </DialogBody>
      <DialogFooter>
        <span className={styles.busy} role="status">
          {busy}
        </span>
        {data && (
          <button
            className={styles.close}
            type="button"
            disabled={!idle}
            onClick={() => {
              setData(null);
              setError('');
              setTab('sources');
            }}
          >
            Start over
          </button>
        )}
        {data && tab === 'sources' ? (
          <button
            className={clsx(styles.close, styles.primary)}
            type="button"
            onClick={() => setTab('preview')}
          >
            Continue review
          </button>
        ) : (
          <button className={styles.close} type="button" onClick={close}>
            Done
          </button>
        )}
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
