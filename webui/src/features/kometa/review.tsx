import clsx from 'clsx';
import { useMemo, useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { Badge } from '@/components/primitives';
import { MovedBefore } from '@/features/collection-move/move-history';
import { many } from '@/features/collection-move/move-job';
import { appURL } from '@/platform/url-base';

import type { Entry, PlexCollection, Report, SourceNeed, SourceStatus, Wanted } from './analysis';
import type { Source } from './files';
import type { Extended } from './place';
import type { Job } from './review.worker';

import { KOMETA_VERSION } from './builtins';
import { type Comparison, moving as standing, type Row, useComparison } from './compare';
import { Libraries } from './libraries';
import { NONE, type Group } from './match';
import { Move } from './move';
import { packNote } from './packs';
import styles from './review.module.css';
import { after, before, type Step, Steps } from './steps';

const pageSize = 40;
const MAX_LINK = 2 * 1024 * 1024;
const label = (s: string) => s.replaceAll('_', ' ');
const MOVES: [Entry['move'], string, string][] = [
  ['ready', 'Ready', 'SoulSync can follow the same list or rules, and nothing is lost'],
  ['partly', 'Partly', 'The list or rules come along, some of its settings don’t'],
  ['check', 'To check', 'Its templates decide what it’s made of, and that takes a Kometa run'],
  ['plex', 'Plex’s own', 'Smart collections and headings. They go on without Kometa'],
  ['none', 'Kometa only', 'SoulSync has nothing like it yet. Open one to see why'],
];
/** what the comparison found, and what each one does and doesn't say */
const GROUPS: [Group, string, string][] = [
  ['in', 'In Plex', 'The same title in the same section, or one you confirmed'],
  [
    'check',
    'Possible',
    'The title fits, but a template or a variable is behind it. Yours to confirm',
  ],
  ['absent', 'Not in Plex', 'Compared, and no collection there has the title'],
  ['several', 'More than one', 'Several collections, or several definitions, share the title'],
  ['title', 'Title not known', 'Not compared: Kometa puts the title together when it runs'],
  ['unmapped', 'No section', 'Not compared: its library has no Plex section here'],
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

/** every definition of the configuration: what SoulSync could do with it, or,
 *  matching, which collection in Plex it is */
function Preview({
  report,
  open,
  comparison,
  matching,
}: {
  report: Report;
  open: number;
  comparison: Comparison;
  matching?: boolean;
}) {
  const { plex, loading, failure, compare, rows, answer } = comparison;
  const [search, setSearch] = useState('');
  const [filter, setFilter] = useState('');
  const [kind, setKind] = useState('');
  const [move, setMove] = useState<'' | Entry['move']>('');
  const [limit, setLimit] = useState(pageSize);
  const bySection = useMemo(() => {
    const out = new Map<string, PlexCollection[]>();
    for (const c of plex ?? []) out.set(c.section, [...(out.get(c.section) ?? []), c]);
    for (const all of out.values()) all.sort((a, b) => a.name.localeCompare(b.name));
    return out;
  }, [plex]);
  const referenced = rows.filter((r) => r.state === 'Referenced');
  const compared = rows.filter((r) => r.group);
  const waiting = compared.filter((r) => r.group === 'check');
  const visible = (matching ? compared : rows).filter(
    (r) =>
      (!kind || r.kind === kind) &&
      (!move || (r.move === move && r.state === 'Referenced')) &&
      (!filter || r.group === filter || r.state === filter) &&
      [r.name, r.library, r.file, ...r.keys, ...r.unknown]
        .join(' ')
        .toLowerCase()
        .includes(search.toLowerCase().trim()),
  );
  const toConfirm = visible.filter((r) => r.group === 'check');
  const problems = report.issues.filter((i) => i.level === 'problem').length;

  function download() {
    const link = document.createElement('a');
    link.href = URL.createObjectURL(
      new Blob(
        [
          JSON.stringify(
            {
              ...report,
              // a rule holds a person's own lists: this file is for passing on
              entries: rows.map(({ key: _key, rule: _rule, hit, ...row }) => ({
                ...row,
                ...(hit ? { id: hit.server_id, count: hit.count, managed: hit.managed } : {}),
              })),
            },
            null,
            2,
          ),
        ],
        { type: 'application/json' },
      ),
    );
    link.download = 'kometa-review.json';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  if (matching && !plex)
    return (
      <div className={styles.start}>
        <b>Which of them are in Plex?</b>
        <p>
          SoulSync asks Plex for the names of its collections and puts each beside the one your
          configuration calls the same. It only reads them.
        </p>
        <button
          type="button"
          className={styles.primary}
          disabled={loading}
          onClick={() => void compare()}
        >
          {loading ? 'Reading Plex…' : 'Compare with Plex'}
        </button>
        {failure && (
          <p role="alert">
            Could not read Plex collections. Check the active video server and try again.
          </p>
        )}
      </div>
    );
  return (
    <>
      {matching ? (
        <>
          {waiting.length > 0 && (
            <section className={styles.box} aria-label="Waiting for your yes">
              <b>
                {many(waiting.length)} {waiting.length === 1 ? 'has' : 'have'} the right title. Is
                that the one?
              </b>
              <p className={styles.note}>
                {waiting.length === 1 ? 'Its title comes' : 'Their titles come'} from a template, so
                please confirm. That changes nothing in Plex.{' '}
                {waiting
                  .slice(0, 12)
                  .map((r) => r.name)
                  .join(' · ')}
                {waiting.length > 12 ? ` · and ${waiting.length - 12} more` : ''}
              </p>
              <div className={styles.actions}>
                <button
                  type="button"
                  className={styles.primary}
                  onClick={() => answer(waiting.map((r) => [r.key, r.hit!.server_id]))}
                >
                  {waiting.length === 1 ? 'Yes, that’s it' : `Yes, all ${waiting.length}`}
                </button>
                {waiting.length > 1 && (
                  <button type="button" onClick={() => setFilter('check')}>
                    Look at them one by one
                  </button>
                )}
              </div>
            </section>
          )}
          <Libraries plex={comparison} />
          <div className={styles.found} role="group" aria-label="Compared with Plex">
            {GROUPS.map(([key, title, text]) => {
              const n = compared.filter((r) => r.group === key).length;
              return n || key === 'in' ? (
                <button
                  key={key}
                  type="button"
                  title={text}
                  aria-pressed={filter === key}
                  onClick={() => {
                    setFilter(filter === key ? '' : key);
                    setLimit(pageSize);
                  }}
                >
                  <b>{n}</b> {title}
                </button>
              ) : null;
            })}
          </div>
          <p className={styles.note}>
            {compared.length} {compared.length === 1 ? 'collection' : 'collections'} in this
            configuration against {plex!.length} in Plex. Titles have to be the same, in the same
            section.{' '}
            {GROUPS.find(([key]) => key === filter)?.[2] ??
              'Open a row to confirm a match or choose it yourself.'}
          </p>
          {toConfirm.length > 1 && toConfirm.length < waiting.length && filter === 'check' && (
            <div className={styles.actions}>
              <button
                type="button"
                onClick={() => answer(toConfirm.map((r) => [r.key, r.hit!.server_id]))}
              >
                Confirm these {toConfirm.length}
              </button>
            </div>
          )}
        </>
      ) : (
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
            Overlays, playlists, metadata and operations stay with Kometa.
            {open > 0
              ? ` ${open} ${open === 1 ? 'source is' : 'sources are'} still open, so more may turn up.`
              : ''}
          </p>
          {report.issues.length > 0 && (
            <details className={styles.group}>
              <summary>
                {report.issues.length} {report.issues.length === 1 ? 'note' : 'notes'} on the
                configuration
                {problems > 0 ? ` · ${problems} worth fixing` : ''}
              </summary>
              <Notes report={report} />
            </details>
          )}
        </>
      )}
      <div className={styles.actions}>
        {matching && (
          <button type="button" onClick={() => void compare()} disabled={loading}>
            {loading ? 'Reading Plex…' : 'Read Plex again'}
          </button>
        )}
        <button type="button" onClick={download}>
          Download full report
        </button>
      </div>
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
        {!matching && (
          <>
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
              aria-label="Whether it’s used"
              value={filter}
              onChange={(e) => {
                setFilter(e.target.value);
                setLimit(pageSize);
              }}
            >
              <option value="">Used or not</option>
              {[...new Set(rows.map((r) => r.state))].map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
          </>
        )}
      </div>
      <p className={styles.note} role="status">
        Showing {Math.min(limit, visible.length)} of {visible.length} results
      </p>
      <div>
        {visible.slice(0, limit).map((r) => (
          <Definition
            row={r}
            key={r.key}
            choices={matching ? bySection.get(r.section) : undefined}
            answer={(id) => answer([[r.key, id]])}
          />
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

const MOVE = { ready: 'Ready', partly: 'Partly', check: 'To check', plex: 'Plex’s own' };

/** one definition, and once compared, which Plex collection it is */
function Definition({
  row: r,
  choices,
  answer,
}: {
  row: Row;
  /** what the section holds. none: not compared yet */
  choices?: PlexCollection[];
  answer: (id?: string) => void;
}) {
  // a section can hold hundreds, and so can the page: only an open row lists them
  const [open, setOpen] = useState(false);
  const { hit } = r;
  return (
    <details className={styles.row} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <b>{r.name}</b> <Badge>{label(r.kind)}</Badge> <Badge>{r.state}</Badge>{' '}
        {r.status !== 'Inventory only' && (
          <Badge tone={r.group === 'in' ? 'success' : hit ? 'warning' : 'neutral'}>
            {r.status}
            {hit ? ' · #' + hit.server_id : ''}
          </Badge>
        )}{' '}
        {r.move !== 'none' && (
          <Badge tone={r.move === 'ready' ? 'success' : 'neutral'}>
            {[MOVE[r.move], r.twin].filter(Boolean).join(' · ')}
          </Badge>
        )}{' '}
        {r.notes.length > 0 && <Badge tone="warning">Review</Badge>}
        <small>{[r.library, r.file].filter(Boolean).join(' · ')}</small>
      </summary>
      {hit && (
        <p>
          Plex · {r.section} · {hit.name} · #{hit.server_id} · {hit.count}{' '}
          {hit.count === 1 ? 'member' : 'members'} ·{' '}
          {hit.managed
            ? 'managed by SoulSync'
            : hit.kometa
              ? 'made by Kometa'
              : 'not managed by SoulSync'}
          {hit.smart ? ' · smart collection' : ''}
        </p>
      )}
      {open && r.group && r.group !== 'unmapped' && choices && (
        <div className={styles.actions}>
          {r.group === 'check' && hit && (
            <button type="button" onClick={() => answer(hit.server_id)}>
              Confirm
            </button>
          )}
          <select
            aria-label={'Plex collection for ' + r.name}
            value={r.picked ?? ''}
            onChange={(e) => answer(e.target.value || undefined)}
          >
            <option value="">
              {r.picked ? 'Go by its title again' : 'Choose the Plex collection yourself'}
            </option>
            <option value={NONE}>It isn’t in Plex</option>
            {choices.map((c) => (
              <option key={c.server_id} value={c.server_id}>
                {c.name} ({c.count}) #{c.server_id}
              </option>
            ))}
          </select>
        </div>
      )}
      {r.why && <p>{r.why}.</p>}
      {r.lost.length > 0 && <p>Doesn’t come along · {r.lost.join(', ')}</p>}
      <p>Recognized keys · {r.keys.join(', ') || 'None'}</p>
      {r.unsure.length > 0 && <p>Settled when Kometa runs · {r.unsure.join(', ')}</p>}
      {r.unused.length > 0 && <p>In its template but not used here · {r.unused.join(', ')}</p>}
      {r.unknown.length > 0 && <p>Unrecognized keys · {r.unknown.join(', ')}</p>}
      {r.schedules.map((s, i) => (
        <p key={i}>{s}</p>
      ))}
      {r.notes.map((s, i) => (
        <p key={i}>{s}</p>
      ))}
    </details>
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
  const makes = source.status === 'builtin' && packNote(source.label, source.overlay ?? false);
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
        {makes && <small>{makes}</small>}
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
      `Shipped with Kometa ${KOMETA_VERSION}. There is nothing to upload.`,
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

export function Review({ close }: { close: () => void }) {
  const top = useRef<HTMLDivElement>(null);
  const file = useRef<HTMLInputElement>(null);
  const folder = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [data, setData] = useState<Extended | null>(null);
  const [step, setStep] = useState<Step>('sources');
  /** opened once, the move stays: it can be halfway */
  const [moving, setMoving] = useState(false);
  /** some were moved just now: on to what's left */
  const [moved, setMoved] = useState(false);
  const [path, setPath] = useState('');
  const [drag, setDrag] = useState(false);
  const comparison = useComparison(data);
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
  const idle = busy === '';
  const { plex, rows, loading } = comparison;
  const all = useMemo(() => (plex ? standing(rows, plex) : null), [plex, rows]);
  const said = {
    sources: open ? `${open} to go` : '✓',
    what: `${rows.filter((r) => r.kind === 'collections' && r.state === 'Referenced').length} collections`,
    match: !all ? '' : all.confirm.length ? `${all.confirm.length} to confirm` : '✓',
    move: !all ? '' : all.items.length ? `${all.items.length} to look at` : '✓',
    left: all?.done.length ? `${all.done.length} moved` : '',
  };
  function show(next: Step) {
    setStep(next);
    if (next === 'move' || next === 'left') setMoving(true);
    // a long list is left at its end, and the next step begins at its top
    top.current?.scrollIntoView?.({ block: 'start' });
  }
  const next = after(step);
  const back = before(step);
  return (
    <DialogFrame
      open
      onOpenChange={(o) => {
        if (!o) close();
      }}
      id="kometa-review"
    >
      <DialogHeader title="Review Kometa configuration" />
      <DialogBody>
        <div
          ref={top}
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
                  ones it’s missing, so there is no need to pack up your artwork. It’s read in this
                  browser, and reading changes nothing.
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
              <MovedBefore />
            </>
          ) : (
            <>
              <Steps now={step} open={said} go={show} />
              {step === 'sources' && (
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
                  <Sources
                    data={data}
                    busy={!idle}
                    pick={pick}
                    upload={(w) => pick('files', w)}
                    fetchLinks={(l) => void fetchLinks(l)}
                  />
                </>
              )}
              {(step === 'what' || step === 'match') && (
                <Preview
                  key={step}
                  matching={step === 'match'}
                  report={data.report}
                  open={open}
                  comparison={comparison}
                />
              )}
              {/* it can be halfway: that goes on while another step is looked at */}
              {moving && (
                <div hidden={step !== 'move' && step !== 'left'} className={styles.panel}>
                  <Move
                    report={data.report}
                    comparison={comparison}
                    step={step}
                    go={show}
                    ended={setMoved}
                  />
                </div>
              )}
            </>
          )}
        </div>
      </DialogBody>
      <DialogFooter>
        <span className={styles.busy} role="status">
          {busy}
        </span>
        <div className={styles.closers}>
          {data && back && (
            <button className={styles.close} type="button" onClick={() => show(back[0])}>
              Back
            </button>
          )}
          {data && !back && (
            <button
              className={styles.close}
              type="button"
              disabled={!idle}
              onClick={() => {
                setData(null);
                setError('');
                setMoving(false);
                setMoved(false);
                comparison.reset();
              }}
            >
              Start over
            </button>
          )}
          {data && next ? (
            <button
              // where the step has a button of its own to press, that's the one to see
              className={clsx(
                styles.close,
                (step === 'move' ? moved : step !== 'match' || said.match === '✓') &&
                  styles.primary,
              )}
              type="button"
              disabled={step === 'match' && (!plex || loading)}
              onClick={() => show(next[0])}
            >
              Next: {next[1][0].toLowerCase() + next[1].slice(1)}
            </button>
          ) : (
            <button
              className={clsx(styles.close, data && styles.primary)}
              type="button"
              onClick={close}
            >
              Done
            </button>
          )}
        </div>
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
