/**
 * Problems: the log's warnings and errors grouped by what they are
 * (core/help/problems.py). Each one says how often and when, the latest
 * line and its stack, and links to the Health finding or the docs article
 * that explains it. Show lines reads every line of that problem, and a
 * line's request or job id shows everything that request or job wrote.
 * Mark reviewed moves it out of Open until it happens again. Copy prompt
 * gives an AI helper read-only links for an hour (core/help/triage.py).
 * Admin only.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import type { LineFilter, LogLine, Problem, ProblemsList } from './api';
import type { ViewProps } from './view-props';

import a from './admin.module.css';
import { getLogLines, getProblems, makeTriagePrompt, reviewProblem, revokeTriage } from './api';
import { ago } from './format';
import { Glyph } from './glyphs';
import h from './help.module.css';
import { Icon } from './icons';
import p from './problems.module.css';
import { useHelpStore } from './store';

type Tab = 'open' | 'reviewed';

function sevOf(level: string): 'error' | 'warning' {
  return level === 'WARNING' ? 'warning' : 'error';
}

function firstLine(text: string): string {
  const line = (text || '').split('\n')[0] ?? '';
  return line.length > 220 ? `${line.slice(0, 217)}...` : line;
}

function clock(iso: string): string {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return '';
  return new Date(t).toLocaleTimeString('en', { hour: '2-digit', minute: '2-digit' });
}

export function ProblemsView({ isAdmin }: ViewProps) {
  const [list, setList] = useState<ProblemsList | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<Tab>('open');
  const [announce, setAnnounce] = useState('');
  const [now, setNow] = useState(() => Date.now());
  const [prompt, setPrompt] = useState<{ expires: string; copied: boolean } | null>(null);
  const [promptErr, setPromptErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async (signal?: AbortSignal) => {
    let res;
    try {
      res = await getProblems(signal);
    } catch {
      return;
    }
    if (signal?.aborted) return;
    if (!res.ok) {
      setError(res.error);
      return;
    }
    setError(null);
    setList({ ...res.data, problems: Array.isArray(res.data.problems) ? res.data.problems : [] });
    setNow(Date.now());
  }, []);

  useEffect(() => {
    if (!isAdmin) return;
    const c = new AbortController();
    void load(c.signal);
    return () => c.abort();
  }, [isAdmin, load]);

  if (!isAdmin) return null;

  const open = (list?.problems ?? []).filter((x) => x.state !== 'reviewed');
  const reviewed = (list?.problems ?? []).filter((x) => x.state === 'reviewed');
  const back = open.filter((x) => x.state === 'back').length;
  const shown = tab === 'open' ? open : reviewed;

  const onReview = async (problem: Problem, mark: boolean) => {
    const res = await reviewProblem(problem.fp, mark);
    if (!res.ok) {
      setAnnounce(`Couldn't save that. ${res.error}`);
      return;
    }
    setList((cur) =>
      cur
        ? {
            ...cur,
            open: cur.open + (mark ? -1 : 1),
            reviewed: cur.reviewed + (mark ? 1 : -1),
            problems: cur.problems.map((x) =>
              x.fp === problem.fp
                ? {
                    ...x,
                    state: mark ? 'reviewed' : 'open',
                    reviewed_at: res.data.reviewed_at,
                  }
                : x,
            ),
          }
        : cur,
    );
    setAnnounce(mark ? 'Marked reviewed. It comes back if it happens again.' : 'Back in Open.');
  };

  const onPrompt = async () => {
    setBusy(true);
    setPromptErr(null);
    const res = await makeTriagePrompt();
    setBusy(false);
    if (!res.ok) {
      setPromptErr(res.error);
      return;
    }
    let copied = false;
    try {
      await navigator.clipboard.writeText(res.data.text);
      copied = true;
    } catch {
      copied = false;
    }
    setPrompt({ expires: res.data.expires_at, copied });
    setAnnounce(
      copied
        ? 'Prompt copied. Its links work for an hour.'
        : "Couldn't copy. Your browser blocked the clipboard.",
    );
  };

  const onRevoke = async () => {
    const res = await revokeTriage();
    if (res.ok) {
      setPrompt(null);
      setAnnounce('The prompt links stopped working.');
    } else setPromptErr(res.error);
  };

  return (
    <>
      <span className={h.srOnly} role="status" aria-live="polite" aria-atomic="true">
        {announce}
      </span>

      {error ? (
        <div className={a.calmCard} role="alert">
          <p>
            <b>Couldn't read the problems.</b> {error}
          </p>
          <div className={h.acts}>
            <button
              type="button"
              className={h.btn}
              data-kind="secondary"
              onClick={() => void load()}
            >
              <Icon name="refresh" size={14} />
              Try again
            </button>
          </div>
        </div>
      ) : null}

      <section className={a.logsHead} aria-label="Problems in the log">
        <div className={a.logsHeadTop}>
          <span className={a.logsHeadIcon} aria-hidden="true">
            <Icon name="pulse" size={18} />
          </span>
          <div className={a.logsHeadText}>
            <p className={a.logsHeadTitle}>
              {!list
                ? error
                  ? 'Problems'
                  : 'Reading the log'
                : open.length
                  ? `${open.length} open ${open.length === 1 ? 'problem' : 'problems'}`
                  : 'Nothing open'}
            </p>
            {list ? (
              <p className={a.logsHeadSub}>
                {back ? `${back} came back after you reviewed ${back === 1 ? 'it' : 'them'}. ` : ''}
                The same warning or error is one problem, however often it happens.
              </p>
            ) : null}
          </div>
        </div>
        <button
          type="button"
          className={h.btn}
          data-kind="primary"
          disabled={!list || busy}
          aria-busy={busy || undefined}
          onClick={() => void onPrompt()}
        >
          <Glyph name="copy" size={14} />
          Copy prompt
        </button>
        <p className={a.logsHeadZip}>
          {prompt
            ? prompt.copied
              ? `Copied. Its links are read only and work until ${clock(prompt.expires)}.`
              : `Made, but the clipboard was blocked. The links work until ${clock(prompt.expires)}.`
            : 'For an AI helper: the top problems and read-only links that last an hour.'}
          {prompt ? (
            <>
              {' '}
              <button type="button" className={p.link} onClick={() => void onRevoke()}>
                Stop the links now
              </button>
            </>
          ) : null}
        </p>
        {promptErr ? (
          <p className={a.fixErr} role="alert">
            <Glyph name="info" size={13} />
            {promptErr}
          </p>
        ) : null}
      </section>

      {list && !list.structured && !list.total ? (
        <p className={a.calm}>
          Nothing logged yet. SoulSync writes app.jsonl next to app.log once it starts.
        </p>
      ) : null}

      {list && list.total ? (
        <div className={p.tabs} role="group" aria-label="Which problems">
          <button
            type="button"
            className={p.tab}
            aria-pressed={tab === 'open'}
            onClick={() => setTab('open')}
          >
            Open <span className={p.tabCount}>{open.length}</span>
          </button>
          <button
            type="button"
            className={p.tab}
            aria-pressed={tab === 'reviewed'}
            onClick={() => setTab('reviewed')}
          >
            Reviewed <span className={p.tabCount}>{reviewed.length}</span>
          </button>
        </div>
      ) : null}

      {list ? (
        shown.length ? (
          shown.map((problem) => (
            <ProblemCard key={problem.fp} problem={problem} now={now} onReview={onReview} />
          ))
        ) : list.total ? (
          <p className={a.calm}>
            {tab === 'open'
              ? 'Nothing open. Everything in the log has been reviewed.'
              : 'Nothing reviewed yet.'}
          </p>
        ) : list.structured ? (
          <p className={a.calm}>No warnings or errors in the log.</p>
        ) : null
      ) : !error ? (
        <div className={a.logCard} aria-busy="true">
          <span className={a.skel} />
        </div>
      ) : null}
    </>
  );
}

function ProblemCard({
  problem,
  now,
  onReview,
}: {
  problem: Problem;
  now: number;
  onReview: (problem: Problem, mark: boolean) => Promise<void>;
}) {
  const push = useHelpStore((st) => st.push);
  const [showLines, setShowLines] = useState(false);
  const [saving, setSaving] = useState(false);
  const titleId = `pr-${problem.fp}`;
  const sev = sevOf(problem.level);
  const hint = problem.hint;
  const browser = problem.src === 'browser';
  const reviewed = problem.state === 'reviewed';

  const review = async (mark: boolean) => {
    setSaving(true);
    await onReview(problem, mark);
    setSaving(false);
  };

  return (
    <article className={a.find} data-sev={sev} data-problem={problem.fp} aria-labelledby={titleId}>
      <span className={a.fIcon} aria-hidden="true">
        <Icon name={browser ? 'compass' : sev === 'error' ? 'alert' : 'pulse'} size={15} />
      </span>
      <div className={a.fBody}>
        <h4 className={a.fTitle} id={titleId}>
          <span className={p.msg}>{firstLine(problem.msg)}</span>
          <span className={a.sev}>{sev === 'error' ? 'Error' : 'Warning'}</span>
        </h4>
        <p className={p.meta}>
          {problem.state === 'back' ? <span className={p.back}>Back after review</span> : null}
          <span>
            {problem.count === 1 ? 'Once' : `${problem.count.toLocaleString('en')} times`}
          </span>
          <span>first {ago(problem.first, now)}</span>
          {problem.count > 1 ? <span>last {ago(problem.last, now)}</span> : null}
          <span className={p.logger}>{browser ? 'in the browser' : problem.logger}</span>
          {browser && problem.profile ? <span>{problem.profile}</span> : null}
        </p>
        {hint ? <p className={a.fDetail}>{hint.why}</p> : null}
        <div className={h.acts}>
          {hint?.health ? (
            <button
              type="button"
              className={h.btn}
              data-kind="secondary"
              onClick={() => push({ view: 'health', params: { finding: hint.health!.id } })}
            >
              <Glyph name="shield" size={14} />
              {hint.health.title}
            </button>
          ) : null}
          <button
            type="button"
            className={h.btn}
            data-kind="secondary"
            aria-expanded={showLines}
            onClick={() => setShowLines((v) => !v)}
          >
            <Icon name="list" size={14} />
            {showLines ? 'Hide lines' : 'Show lines'}
          </button>
          <button
            type="button"
            className={h.btn}
            data-kind="secondary"
            disabled={saving}
            onClick={() => void review(!reviewed)}
          >
            <Icon name={reviewed ? 'refresh' : 'check'} size={14} />
            {reviewed ? 'Move back to Open' : 'Mark reviewed'}
          </button>
          {hint?.doc ? (
            <button
              type="button"
              className={h.btn}
              data-kind="ghost"
              onClick={() => push({ view: 'article', params: { id: hint.doc! } })}
            >
              Learn more
            </button>
          ) : null}
        </div>
        {showLines ? <Lines problem={problem} /> : null}
      </div>
    </article>
  );
}

/** a problem's lines, or one request's or job's when a chip is picked */
function Lines({ problem }: { problem: Problem }) {
  const [filter, setFilter] = useState<LineFilter>({ fp: problem.fp });
  const [lines, setLines] = useState<LogLine[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const head = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    const c = new AbortController();
    setLines(null);
    setError(null);
    void (async () => {
      let res;
      try {
        res = await getLogLines({ ...filter, limit: 100 }, c.signal);
      } catch {
        return;
      }
      if (c.signal.aborted) return;
      if (!res.ok) setError(res.error);
      else setLines(Array.isArray(res.data.lines) ? res.data.lines : []);
    })();
    return () => c.abort();
  }, [filter]);

  const by = filter.req ? `request ${filter.req}` : filter.job ? `job ${filter.job}` : '';
  const pick = (next: LineFilter) => {
    setFilter(next);
    head.current?.focus();
  };

  return (
    <div className={p.lines}>
      <p className={p.linesHead} ref={head} tabIndex={-1}>
        {by ? (
          <>
            Everything {by} wrote{' '}
            <button type="button" className={p.link} onClick={() => pick({ fp: problem.fp })}>
              Back to this problem
            </button>
          </>
        ) : (
          'Every line of this problem, newest first'
        )}
      </p>
      {error ? (
        <p className={a.fixErr} role="alert">
          <Glyph name="info" size={13} />
          {error}
        </p>
      ) : !lines ? (
        <span className={a.skel} />
      ) : lines.length ? (
        <ol className={p.lineList}>
          {lines.map((line, i) => (
            <li key={`${line.ts}-${i}`} className={p.line} data-sev={sevOf(line.level)}>
              <span className={p.lineTop}>
                <time dateTime={line.ts}>{new Date(line.ts).toLocaleString('en')}</time>
                <span className={p.lineLevel}>{line.level}</span>
                {line.req && !filter.req ? (
                  <button
                    type="button"
                    className={p.chip}
                    aria-label={`Everything request ${line.req} wrote`}
                    onClick={() => pick({ req: line.req })}
                  >
                    req {line.req}
                  </button>
                ) : null}
                {line.job && !filter.job ? (
                  <button
                    type="button"
                    className={p.chip}
                    aria-label={`Everything job ${line.job} wrote`}
                    onClick={() => pick({ job: line.job })}
                  >
                    job {line.job}
                  </button>
                ) : null}
              </span>
              <span className={p.lineMsg}>{line.msg}</span>
              {line.err ? <pre className={p.err}>{line.err}</pre> : null}
            </li>
          ))}
        </ol>
      ) : (
        <p className={a.calm}>No lines left in the log for this one. Older ones rotated out.</p>
      )}
    </div>
  );
}
