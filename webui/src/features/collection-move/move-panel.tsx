import clsx from 'clsx';
import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';

import { Badge } from '@/components/primitives';

import { MoveHistory, PutBack } from './move-history';
import { type Candidate, many, type Moved, type MoveJob, type Plan, useMoveJob } from './move-job';
import s from './move.module.css';

/** collections on the server get something of SoulSync's own to follow, in
 *  place (#2966): look first, choose, do it, and put back what you don't like.
 *  the Kometa review and Collection Studio's "On server" page both use it */

const SHOWN = 40;
/** a plan is of one collection with one thing to follow. another list, another plan */
const mark = (c: Candidate) => c.server_id + JSON.stringify(c.definition ?? null);

interface Line {
  item: Candidate;
  plan: Plan;
}
/** why somebody should look before it's done. '': it's as good as the same */
function doubt({ item, plan }: Line) {
  const { held = 0, add = 0, extra = 0 } = plan;
  if (plan.instead) return `${plan.instead}. It would follow ${plan.label} instead`;
  if (item.lost?.length) return `Not all of it comes along: ${item.lost.join(', ')}`;
  if (!item.definition && extra)
    return 'SoulSync told this from what’s in it, and not everything in it fits';
  if (add > Math.max(10, held)) return 'It would get more than twice as big';
  if (extra * 2 > held) return 'Most of what it holds now isn’t in there';
  return '';
}

function Titles({
  title,
  names = [],
  total = 0,
}: {
  title: string;
  names?: string[];
  total?: number;
}) {
  if (!total) return null;
  return (
    <p>
      <b>{title}</b> {names.join(' · ')}
      {total > names.length ? ` · and ${total - names.length} more` : ''}
    </p>
  );
}

function Row({
  line,
  on,
  full,
  pick,
}: {
  line: Line;
  on: boolean;
  full: boolean;
  pick: (on: boolean) => void;
}) {
  const { item, plan } = line;
  const { held = 0, add = 0, extra = 0, missing = 0, unknown = 0 } = plan;
  const why = doubt(line);
  const facts = [
    `holds ${held}`,
    add ? `adds ${add}` : 'nothing to add',
    extra ? (full ? `takes out ${extra}` : `${extra} not on the list, they stay`) : '',
  ].filter(Boolean);
  return (
    <li className={s.row}>
      <input
        type="checkbox"
        checked={on}
        aria-label={plan.name}
        onChange={(e) => pick(e.target.checked)}
      />
      <details>
        <summary>
          <span className={s.what}>
            <b>{plan.name}</b>
            <Badge tone="info">{(!plan.instead && item.label) || plan.label || 'Rules'}</Badge>
            <small>
              {[plan.section, ...facts].filter(Boolean).join(' · ')}
              {why && <em>{why}</em>}
            </small>
          </span>
        </summary>
        <div className={s.more}>
          <Titles title="Adds" names={plan.add_titles} total={add} />
          <Titles
            title={full ? 'Takes out' : 'Not on the list, but they stay'}
            names={plan.extra_titles}
            total={extra}
          />
          {missing > 0 && <p>{many(missing, 'title')} on the list aren’t in your library.</p>}
          {unknown > 0 && (
            <p>SoulSync can’t tell what {many(unknown, 'title')} in it are. They stay.</p>
          )}
          {item.ranked && !plan.instead && <p>It keeps its list’s own order.</p>}
          {!add && !extra && !missing && !unknown && <p>It already holds exactly what’s on it.</p>}
        </div>
      </details>
    </li>
  );
}

function Group({
  title,
  note,
  lines,
  picked,
  full,
  pick,
}: {
  title: string;
  note: string;
  lines: Line[];
  picked: ReadonlySet<string>;
  full: boolean;
  pick: (ids: string[], on: boolean) => void;
}) {
  const [all, setAll] = useState(false);
  if (!lines.length) return null;
  const ids = lines.map((l) => l.item.server_id);
  const on = ids.filter((id) => picked.has(id)).length;
  return (
    <section className={s.group}>
      <label className={s.head}>
        <input
          type="checkbox"
          aria-label={`Select all: ${title}`}
          checked={on === ids.length}
          ref={(el) => {
            if (el) el.indeterminate = on > 0 && on < ids.length;
          }}
          onChange={(e) => pick(ids, e.target.checked)}
        />
        <b>{title}</b>
        <span>{on ? `${on} of ${ids.length} chosen` : ids.length}</span>
      </label>
      <p className={s.note}>{note}</p>
      <ul>
        {(all ? lines : lines.slice(0, SHOWN)).map((line) => (
          <Row
            key={line.item.server_id}
            line={line}
            full={full}
            on={picked.has(line.item.server_id)}
            pick={(v) => pick([line.item.server_id], v)}
          />
        ))}
      </ul>
      {!all && lines.length > SHOWN && (
        <button type="button" className={s.link} onClick={() => setAll(true)}>
          Show all {lines.length}
        </button>
      )}
    </section>
  );
}

function Running({ job }: { job: MoveJob }) {
  const { status } = job;
  if (!status) return null;
  const { done, total, what, name } = status;
  return (
    <div className={s.running}>
      <b role="status">
        {{ plan: 'Looking', convert: 'Moving', undo: 'Putting back' }[what ?? 'plan']}… {done} of{' '}
        {total}
      </b>
      <progress aria-label="Progress" max={total || 1} value={done} />
      <span className={s.now}>{name || ' '}</span>
      <p className={s.note}>
        {what === 'plan'
          ? 'This only reads. Nothing is changed.'
          : 'You can close this. The server goes on by itself.'}
      </p>
    </div>
  );
}

/** how it went */
function Report({
  moved,
  past,
  busy,
  undo,
  children,
}: {
  moved: Moved[];
  past: string;
  busy: boolean;
  undo: (ids: number[]) => void;
  children?: ReactNode;
}) {
  const done = moved.filter((m) => m.ok);
  const left = moved.filter((m) => !m.ok);
  const sum = (key: 'added' | 'removed') => done.reduce((n, m) => n + (m[key] ?? 0), 0);
  const ids = done.flatMap((m) => (m.conversion_id === undefined ? [] : [m.conversion_id]));
  return (
    <section className={clsx(s.box, s.report)} aria-label="How it went">
      <div className={s.head}>
        <b role="status">
          {done.length ? `${many(done.length)} ${past}` : 'Nothing was changed'}
          {left.length
            ? ` · ${left.length} left as ${left.length === 1 ? 'it was' : 'they were'}`
            : ''}
        </b>
        {ids.length > 0 && (
          <button type="button" className={s.btn} disabled={busy} onClick={() => undo(ids)}>
            Put {ids.length > 1 ? `all ${ids.length}` : 'it'} back
          </button>
        )}
      </div>
      {done.length > 0 && (
        <p className={s.note}>
          {many(sum('added'), 'title')} added, {sum('removed') || 'none'} taken out. Posters, names
          and places in Plex are as they were. They’re in Collection Studio now, where each one can
          be edited.
        </p>
      )}
      {left.length > 0 && (
        <details open={left.length < 6}>
          <summary>What was left alone, and why</summary>
          {left.map((m) => (
            <p key={m.server_id}>
              <b>{m.name}</b> {m.error}
            </p>
          ))}
        </details>
      )}
      {done.length > 0 && children}
    </section>
  );
}

export interface PanelProps {
  items: Candidate[];
  /** the button: go('12 collections') */
  go: (what: string) => string;
  /** 12 collections … */
  past: string;
  /** they were chosen to be looked at, so that's begun by itself */
  atOnce?: boolean;
  /** something changed on the server: what's shown around this is old */
  onChanged?: () => void;
  /** more to say about the ones that were just moved */
  after?: (moved: Candidate[]) => ReactNode;
  /** a run ended: these are with SoulSync now, with what they follow. or they aren't any more */
  onRun?: (moved: Candidate[], back: string[]) => void;
  /** where choosing and the way back are two pages: which of them. none: both */
  view?: 'choose' | 'back';
}

export function MovePanel({ items, go, past, atOnce, onChanged, after, onRun, view }: PanelProps) {
  const job = useMoveJob();
  const [plans, setPlans] = useState<ReadonlyMap<string, Plan>>(new Map());
  const [picked, setPicked] = useState<ReadonlySet<string>>(new Set());
  const [full, setFull] = useState(false);
  const [nightly, setNightly] = useState(true);
  const [report, setReport] = useState<{ moved: Moved[]; items: Candidate[] } | null>(null);
  const [back, setBack] = useState<Moved[] | null>(null);
  const [stamp, setStamp] = useState(0);
  /** what the run that's on was asked about */
  const asked = useRef<Candidate[]>([]);
  const said = useRef<HTMLDivElement>(null);
  const changed = useRef(onChanged);
  changed.current = onChanged;
  const ran = useRef(onRun);
  ran.current = onRun;

  const { status, results, running } = job;
  const what = status?.what;
  useEffect(() => {
    if (running || !what || (status?.phase !== 'done' && !results.length)) return;
    if (what === 'plan') {
      const by = new Map(asked.current.map((c) => [c.server_id, c]));
      const lines = results.flatMap((plan) => {
        const item = by.get(plan.server_id);
        return item ? [{ item, plan }] : [];
      });
      setPlans((old) => new Map([...old, ...lines.map((l) => [mark(l.item), l.plan] as const)]));
      setPicked(
        (old) =>
          new Set([
            ...old,
            ...lines.filter((l) => l.plan.ok && !doubt(l)).map((l) => l.item.server_id),
          ]),
      );
      return;
    }
    const went = new Set(results.filter((m) => m.ok).map((m) => m.server_id));
    if (what === 'convert') {
      setReport({ moved: results, items: asked.current });
      ran.current?.(
        asked.current.filter((c) => went.has(c.server_id)),
        [],
      );
    } else {
      setBack(results);
      setReport(null);
      ran.current?.([], [...went]);
    }
    // what's on the server is another thing now than what was looked at
    setPlans(new Map());
    setPicked(new Set());
    setStamp((n) => n + 1);
    changed.current?.();
    // the button that was pressed is gone, and so is the place it was at
    requestAnimationFrame(() => said.current?.scrollIntoView?.({ block: 'center' }));
    // once for each run that ends, not for each thing it says on the way
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running, what]);

  const { good, look, stay, open } = useMemo(() => {
    const out = {
      good: [] as Line[],
      look: [] as Line[],
      stay: [] as Line[],
      open: [] as Candidate[],
    };
    for (const item of items) {
      const plan = plans.get(mark(item));
      if (!plan) out.open.push(item);
      else if (!plan.ok) out.stay.push({ item, plan });
      else out[doubt({ item, plan }) ? 'look' : 'good'].push({ item, plan });
    }
    return out;
  }, [items, plans]);
  const chosen = [...good, ...look].filter((l) => picked.has(l.item.server_id));
  const total = (key: 'add' | 'extra') => chosen.reduce((n, l) => n + (l.plan[key] ?? 0), 0);
  const pick = (ids: string[], on: boolean) => {
    const next = new Set(picked);
    for (const id of ids)
      if (on) next.add(id);
      else next.delete(id);
    setPicked(next);
  };

  function look_at(these: Candidate[]) {
    asked.current = these;
    setReport(null);
    setBack(null);
    void job.start('plan', {
      items: these.map(({ server_id, name, kind, definition }) => ({
        server_id,
        name,
        ...(definition ? { kind, definition } : {}),
      })),
    });
  }
  const begun = useRef(!atOnce);
  useEffect(() => {
    if (begun.current || !job.ready || running) return;
    begun.current = true;
    look_at(items);
  });
  function move() {
    // with what they'll really follow: for some of them the server found it
    asked.current = chosen.map(({ item, plan }) => ({ ...item, definition: plan.definition }));
    void job.start('convert', {
      items: chosen.map(({ item, plan }) => ({
        server_id: item.server_id,
        name: plan.name,
        kind: plan.kind,
        definition: plan.definition,
        full,
        ranked: Boolean(item.ranked) && !plan.instead,
        by_hand: !nightly,
      })),
    });
  }
  const undo = (ids: number[]) => void job.start('undo', { ids });
  const planned = good.length + look.length + stay.length > 0;

  return (
    <div className={s.panel}>
      {job.error && (
        <p role="alert" className={s.alert}>
          {job.error}
        </p>
      )}
      {running && <Running job={job} />}
      <div ref={said}>
        {!running && report && view !== 'back' && (
          <Report moved={report.moved} past={past} busy={running} undo={undo}>
            {after?.(
              report.items.filter((c) =>
                report.moved.some((m) => m.ok && m.server_id === c.server_id),
              ),
            )}
          </Report>
        )}
        {!running && back && <PutBack back={back} />}
      </div>
      {!running && open.length > 0 && view !== 'back' && (
        <div className={s.next}>
          <button
            type="button"
            className={clsx(s.btn, !planned && s.primary)}
            onClick={() => look_at(open)}
          >
            Check {planned ? 'these too: ' : ''}
            {many(open.length)}
          </button>
          <span className={s.note}>
            Shows what each one would follow, and which titles that adds. It changes nothing.
          </span>
        </div>
      )}
      {!running && planned && view !== 'back' && (
        <>
          <Group
            title="Good to go"
            note="They follow the same thing from now on, so they stay what they are."
            lines={good}
            {...{ picked, full, pick }}
          />
          <Group
            title="Look at these first"
            note="Something would be different. Tick the ones you’re fine with."
            lines={look}
            {...{ picked, full, pick }}
          />
          {stay.length > 0 && (
            <details className={s.stay}>
              <summary>
                {many(stay.length)} {stay.length === 1 ? 'stays as it is' : 'stay as they are'}
              </summary>
              {stay.map(({ item, plan }) => (
                <p key={item.server_id}>
                  <b>{plan.name}</b> {item.why || plan.error}
                </p>
              ))}
            </details>
          )}
          {good.length + look.length > 0 && (
            <div className={s.choices}>
              <fieldset>
                <legend>What’s in them now</legend>
                <label>
                  <input type="radio" name="keep" checked={!full} onChange={() => setFull(false)} />
                  <span>
                    <b>Keep it all, and add what’s missing</b>
                    <small>Nothing is ever taken out of them.</small>
                  </span>
                </label>
                <label>
                  <input type="radio" name="keep" checked={full} onChange={() => setFull(true)} />
                  <span>
                    <b>Follow the list exactly</b>
                    <small>
                      What isn’t on it is taken out, now and later.{' '}
                      {total('extra')
                        ? `That’s ${many(total('extra'), 'title')} of the ones you chose.`
                        : 'For the ones you chose that’s nothing right now.'}
                    </small>
                  </span>
                </label>
              </fieldset>
              <label>
                <input
                  type="checkbox"
                  checked={nightly}
                  onChange={(e) => setNightly(e.target.checked)}
                />
                <span>
                  <b>Update them every night</b>
                  <small>Off: only when you press Sync in Collection Studio.</small>
                </span>
              </label>
            </div>
          )}
          {good.length + look.length > 0 && (
            <div className={s.foot}>
              <span>
                <b>{chosen.length ? `${chosen.length} chosen` : 'Nothing chosen'}</b>
                {chosen.length > 0 &&
                  ` · adds ${many(total('add'), 'title')}, takes out ${full ? total('extra') : 'none'}`}
                <small>
                  This is what changes them. Everything is written down first, and you can put them
                  back.
                </small>
              </span>
              <button
                type="button"
                className={clsx(s.btn, s.primary)}
                disabled={!chosen.length}
                onClick={move}
              >
                {go(many(chosen.length))}
              </button>
            </div>
          )}
        </>
      )}
      {!running && view !== 'choose' && <MoveHistory stamp={stamp} undo={undo} />}
    </div>
  );
}
