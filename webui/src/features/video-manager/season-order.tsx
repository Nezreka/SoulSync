/**
 * keeping a show in another season order (#3224): pick one, see what every
 * file would be called, and only then does anything move.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import {
  type SeasonOrderPlan,
  type SeasonOrderState,
  type SeasonOrders,
  applySeasonOrder,
  fetchSeasonOrderState,
  fetchSeasonOrders,
  planSeasonOrder,
} from './api';
import { plural } from './format';
import s from './video-manager.module.css';

/** how often a change is asked about: it runs, or the server looks for files */
const RUNNING_MS = 1000;
const WAITING_MS = 10_000;

const words = (e: unknown) => (e instanceof Error ? e.message : 'That did not work');

function whatHappens(state: SeasonOrderState): string | null {
  const server = state.server ?? 'your media server';
  if (state.running) {
    if (state.phase === 'files') return `Renaming files: ${state.done} of ${state.total}`;
    if (state.phase === 'library') return 'Renumbering the library…';
    if (state.phase === 'back') return 'Putting everything back…';
    return `Telling ${server}…`;
  }
  if (state.cut_off)
    return "SoulSync was stopped while it renamed files, and can't reach their folder right now. It puts every name back once it can.";
  if (state.waiting)
    return `Done here. ${server} is still finding the renamed files, which can take a few minutes.`;
  return null;
}

export function SeasonOrderField({ showId, onChanged }: { showId: number; onChanged: () => void }) {
  const [data, setData] = useState<SeasonOrders | null>(null);
  const [error, setError] = useState<string | null>(null);
  /** what is being looked at; undefined is nothing, null the usual order */
  const [picked, setPicked] = useState<string | null | undefined>(undefined);
  const [plan, setPlan] = useState<SeasonOrderPlan | null>(null);
  const [starting, setStarting] = useState(false);
  /** the one being changed to: the library says so only once it's done */
  const [target, setTarget] = useState<string | null>(null);

  useEffect(() => {
    let live = true;
    fetchSeasonOrders(showId)
      .then((d) => live && setData(d))
      .catch((e: unknown) => live && setError(words(e)));
    return () => {
      live = false;
    };
  }, [showId]);

  const changed = useRef(onChanged);
  useEffect(() => {
    changed.current = onChanged;
  }, [onChanged]);

  const busy = !!data?.running;
  const waiting = !!data?.waiting;
  useEffect(() => {
    if (!busy && !waiting) return;
    let live = true;
    const timer = window.setInterval(
      () => {
        fetchSeasonOrderState(showId)
          .then((now) => {
            if (!live) return;
            setData((was) => was && { ...was, ...now });
            // the names and numbers on the page are old ones by now
            if (busy !== now.running || waiting !== now.waiting) changed.current();
          })
          .catch(() => undefined);
      },
      busy ? RUNNING_MS : WAITING_MS,
    );
    return () => {
      live = false;
      window.clearInterval(timer);
    };
  }, [showId, busy, waiting]);

  const look = useCallback(
    async (order: string | null) => {
      setPicked(order);
      setPlan(null);
      setError(null);
      try {
        setPlan(await planSeasonOrder(showId, order));
      } catch (e) {
        setPicked(undefined);
        setError(words(e));
      }
    },
    [showId],
  );

  const close = () => {
    setPicked(undefined);
    setPlan(null);
    setError(null);
  };

  const apply = async () => {
    if (picked === undefined || !plan?.digest) return;
    setStarting(true);
    setError(null);
    try {
      await applySeasonOrder(showId, picked, plan.digest);
      setTarget(picked);
      close();
      const now = await fetchSeasonOrderState(showId);
      setData((was) => was && { ...was, ...now });
      if (!now.running) onChanged();
    } catch (e) {
      // the files aren't what the list said any more: show the new list
      const why = words(e);
      await look(picked);
      setError(why);
    } finally {
      setStarting(false);
    }
  };

  const current = data?.current?.id ?? '';
  const shown = busy ? (target ?? '') : current;
  const chosen = picked === undefined ? shown : (picked ?? '');
  const refused = new Map<string, string[]>();
  for (const o of data?.orders ?? [])
    if (o.why) refused.set(o.why, [...(refused.get(o.why) ?? []), o.name]);
  const going = data && whatHappens(data);

  return (
    <div className={s.field}>
      <label className={s.field}>
        <span className={s.fieldLabel}>Season order</span>
        <select
          className={s.select}
          value={chosen}
          disabled={!data || busy || waiting || data.cut_off || starting}
          onChange={(e) => {
            const value = e.target.value;
            if (value === current) close();
            else void look(value || null);
          }}
        >
          <option value="">The usual order</option>
          {data?.current && !data.orders.some((o) => o.id === current) ? (
            <option value={current}>{data.current.name}</option>
          ) : null}
          {(data?.orders ?? []).map((o) => (
            <option key={o.id} value={o.id} disabled={!o.usable && o.id !== current}>
              {o.name}
              {o.seasons ? ` (${plural(o.seasons, 'season', 'seasons')})` : ''}
            </option>
          ))}
        </select>
        <span className={s.fieldHint}>
          {data?.note ??
            (data && !data.orders.length
              ? 'TMDB and TVDB have no other order for this show.'
              : `The seasons this show has in your library. Another order renames its files${
                  data?.server ? `, and ${data.server} is set to the same one` : ''
                }. You see every new name first.`)}
        </span>
      </label>
      {[...refused].map(([why, names]) =>
        why === data?.note ? null : (
          <p key={why} className={s.fieldHint}>
            {names.join(', ')}: {why}
          </p>
        ),
      )}
      {going ? (
        <p className={s.sheetNote} role="status">
          {going}
        </p>
      ) : null}
      {data?.failed && !busy ? <p className={s.dialogWarn}>{data.failed}</p> : null}
      {error ? <p className={s.dialogWarn}>{error}</p> : null}
      {data?.newer && picked === undefined && !busy && !waiting ? (
        <p className={s.sheetNote}>
          {data.current?.name} has been changed since you picked it.{' '}
          <button
            type="button"
            className="pgf-btn"
            onClick={() => void look(data.current?.id ?? null)}
          >
            See the changes
          </button>
        </p>
      ) : null}
      {picked !== undefined ? (
        plan ? (
          <Preview plan={plan} starting={starting} onUse={() => void apply()} onCancel={close} />
        ) : (
          <p className={s.sheetNote}>Working out the new names…</p>
        )
      ) : null}
    </div>
  );
}

function Preview({
  plan,
  starting,
  onUse,
  onCancel,
}: {
  plan: SeasonOrderPlan;
  starting: boolean;
  onUse: () => void;
  onCancel: () => void;
}) {
  const more = plan.files - plan.moves.length;
  return (
    <div className={s.renumber}>
      {plan.can ? (
        <p className={s.renumberHead}>
          <b>{plural(plan.files, 'file', 'files')}</b>{' '}
          {plan.files === 1 ? 'gets a new name' : 'get new names'} and{' '}
          <b>{plural(plan.episodes, 'episode', 'episodes')}</b>{' '}
          {plan.episodes === 1 ? 'a new number' : 'new numbers'}.
          {plan.server ? ` ${plan.server} is set to the same order.` : ''} You can pick the usual
          order again at any time, and everything goes back.
        </p>
      ) : null}
      {plan.problems.map((p) => (
        <p key={p} className={s.dialogWarn}>
          {p}
        </p>
      ))}
      {plan.blocked.length ? (
        <>
          <p className={s.dialogWarn}>
            This can't be done yet because of {plural(plan.blocked.length, 'file', 'files')}.
            Nothing was changed.
          </p>
          <ul className={s.changes}>
            {plan.blocked.map((b) => (
              <li key={b.filename} className={s.renameRow}>
                <span className={s.renamePaths}>
                  <span className={s.changeTo}>{b.filename}</span>
                  <span className={s.renameWhat}>{b.why}</span>
                </span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {plan.seasons?.length ? (
        <ul className={s.orderSeasons} aria-label="Seasons in this order">
          {plan.seasons.map((x) => (
            <li key={x.season}>
              <b>{x.season === 0 ? 'Specials' : `Season ${x.season}`}</b>
              {x.name && x.name !== `Season ${x.season}` && x.season !== 0 ? ` ${x.name}` : ''}
              <span>
                {x.owned} of {plural(x.episodes, 'episode', 'episodes')} here
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {plan.not_listed?.length ? (
        <p className={s.sheetNote}>
          This order doesn't list {plan.not_listed.length === 1 ? 'one episode' : 'some episodes'}{' '}
          you have. {plan.not_listed.length === 1 ? 'It counts' : 'They count'} on as{' '}
          {plan.not_listed.join(', ')}.
        </p>
      ) : null}
      {plan.can && plan.moves.length ? (
        <ul className={s.changes} aria-label="New file names">
          {plan.moves.map((m) => (
            <li key={m.filename} className={s.renameRow}>
              <span className={s.renamePaths}>
                <span className={s.changeTo}>{m.new_name}</span>
                <span className={s.changeFrom}>{m.filename}</span>
                <span className={s.renameWhat}>
                  {m.from} to {m.to}
                  {m.title ? ` · ${m.title}` : ''}
                </span>
              </span>
            </li>
          ))}
          {more > 0 ? (
            <li className={s.renameRow}>and {plural(more, 'more file', 'more files')}</li>
          ) : null}
        </ul>
      ) : null}
      <div className={s.renumberActions}>
        <button type="button" className="pgf-btn" onClick={onCancel}>
          Leave it
        </button>
        <button
          type="button"
          className="pgf-btn pgf-btn--main"
          disabled={!plan.can || starting}
          onClick={onUse}
        >
          {starting ? 'Starting…' : 'Use this order'}
        </button>
      </div>
    </div>
  );
}
