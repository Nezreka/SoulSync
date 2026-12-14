/**
 * Server Comparison (#2722 #2723): SoulSync next to the media server.
 *
 * Counts side by side with the difference and when each side was measured;
 * a side that couldn't be read says "Not available", never 0. Every
 * comparison is kept, and a deep scan or full refresh keeps SoulSync's
 * counts before and after, so a scan's effect reads back without SQL.
 *
 * "Read the server" lists every track the server has. Against that: the
 * tracks only the server has, and SoulSync's tracks with no link to it. For
 * those, Find matches says what each one is on the server (the same file,
 * one of several, or nothing), and Link writes the confident ones. Files,
 * metadata and other servers' links are never touched.
 */

import { useCallback, useEffect, useState } from 'react';

import type {
  CompareOverview,
  Proposal,
  ServerTrack,
  SideCounts,
  UnlinkedTrack,
} from '../-server-compare.api';

import {
  compareNow,
  countText,
  difference,
  fetchCompareOverview,
  fetchServerOnly,
  fetchUnlinked,
  linkMatches,
  proposeMatches,
  snapshotLabel,
  startCensus,
} from '../-server-compare.api';
import styles from './server-compare-card.module.css';
import { ToolCard } from './tool-card';

function toast(message: string, type = 'info') {
  window.showToast?.(message, type);
}

const cap = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);

/** "Dec 14, 3:12 PM" with the full local time on hover */
function When({ at }: { at?: string | null }) {
  if (!at) return <span>never</span>;
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return <span>{at}</span>;
  return (
    <time dateTime={at} title={d.toLocaleString()}>
      {d.toLocaleString(undefined, {
        month: 'short',
        day: 'numeric',
        hour: 'numeric',
        minute: '2-digit',
      })}
    </time>
  );
}

function signed(n: number | null): string {
  if (n === null) return '—';
  if (n === 0) return '0';
  return `${n > 0 ? '+' : '−'}${Math.abs(n).toLocaleString()}`;
}

const MATCH_WORDS: Record<Proposal['status'], string> = {
  confident: 'Same track',
  ambiguous: 'Could be one of these',
  none: 'Not on the server',
};

function CountsTable({
  server,
  serverSide,
  soulsync,
}: {
  server: string;
  serverSide: SideCounts | null;
  soulsync: SideCounts;
}) {
  return (
    <table className={styles.counts} aria-label="Counts side by side">
      <thead>
        <tr>
          <th scope="col" />
          <th scope="col">{cap(server)}</th>
          <th scope="col">SoulSync</th>
          <th scope="col">Difference</th>
        </tr>
      </thead>
      <tbody>
        {(['artists', 'albums', 'tracks'] as const).map((key) => (
          <tr key={key}>
            <th scope="row">{cap(key)}</th>
            <td>{countText(serverSide, key)}</td>
            <td>{countText(soulsync, key)}</td>
            <td>{signed(difference(serverSide, soulsync, key))}</td>
          </tr>
        ))}
        <tr className={styles.sub}>
          <th scope="row">Tracks with a file</th>
          <td />
          <td>{countText(soulsync, 'tracks_with_file')}</td>
          <td />
        </tr>
        <tr className={styles.sub}>
          <th scope="row">Linked to {cap(server)}</th>
          <td />
          <td>{countText(soulsync, 'tracks_linked')}</td>
          <td />
        </tr>
        <tr className={styles.sub}>
          <th scope="row">Not linked</th>
          <td />
          <td>{countText(soulsync, 'tracks_unlinked')}</td>
          <td />
        </tr>
      </tbody>
      <tfoot>
        <tr>
          <th scope="row">Measured</th>
          <td>
            <When at={serverSide?.measured_at} />
          </td>
          <td>
            <When at={soulsync.measured_at} />
          </td>
          <td />
        </tr>
      </tfoot>
    </table>
  );
}

export function ServerCompareCard() {
  const [overview, setOverview] = useState<CompareOverview | null>(null);
  const [busy, setBusy] = useState(false);
  const [tab, setTab] = useState<'unlinked' | 'server'>('unlinked');
  const [query, setQuery] = useState('');
  const [folder, setFolder] = useState('');
  const [offset, setOffset] = useState(0);
  const [rows, setRows] = useState<{ total: number; items: Array<UnlinkedTrack | ServerTrack> }>({
    total: 0,
    items: [],
  });
  const [picked, setPicked] = useState<Set<number>>(new Set());
  const [proposals, setProposals] = useState<Map<number, Proposal>>(new Map());

  const server = overview?.server ?? '';
  const latest = overview?.latest ?? null;
  const censusRunning = Boolean(overview?.job?.running);
  const hasCensus = Boolean(overview?.census);

  const load = useCallback(async () => {
    try {
      setOverview(await fetchCompareOverview());
    } catch (e) {
      toast(`Server comparison: ${(e as Error).message}`, 'error');
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  // the census runs in the background: follow it while it does
  useEffect(() => {
    if (!censusRunning) return undefined;
    const t = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(t);
  }, [censusRunning, load]);

  const loadRows = useCallback(async () => {
    if (!server) return;
    try {
      const got =
        tab === 'unlinked'
          ? await fetchUnlinked({ offset, q: query.trim(), folder: folder.trim() })
          : await fetchServerOnly({ offset, q: query.trim() });
      setRows(got);
    } catch (e) {
      setRows({ total: 0, items: [] });
      toast((e as Error).message, 'error');
    }
  }, [server, tab, offset, query, folder]);

  useEffect(() => {
    void loadRows();
  }, [loadRows, overview?.census?.finished_at]);

  const onCompare = async () => {
    setBusy(true);
    try {
      await compareNow();
      await load();
    } catch (e) {
      toast(`Couldn't compare: ${(e as Error).message}`, 'error');
    } finally {
      setBusy(false);
    }
  };

  const onCensus = async () => {
    setBusy(true);
    try {
      await startCensus();
      await load();
    } catch (e) {
      toast(`Couldn't read the server: ${(e as Error).message}`, 'error');
    } finally {
      setBusy(false);
    }
  };

  const unlinkedItems = tab === 'unlinked' ? (rows.items as UnlinkedTrack[]) : [];
  const chosen = picked.size
    ? [...picked]
    : unlinkedItems.map((r) => r.track_id).filter((id) => !proposals.has(id));

  const onPropose = async () => {
    if (!chosen.length) return;
    setBusy(true);
    try {
      const got = await proposeMatches(chosen.slice(0, 500));
      setProposals((prev) => {
        const next = new Map(prev);
        for (const p of got.proposals) next.set(p.track_id, p);
        return next;
      });
    } catch (e) {
      toast((e as Error).message, 'error');
    } finally {
      setBusy(false);
    }
  };

  const confident = unlinkedItems
    .map((r) => proposals.get(r.track_id))
    .filter((p): p is Proposal => Boolean(p && p.status === 'confident'))
    .filter((p) => !picked.size || picked.has(p.track_id));

  const onLink = async () => {
    if (!confident.length) return;
    const ok = await window.showConfirmDialog?.({
      title: 'Link tracks',
      message:
        `Link ${confident.length.toLocaleString()} track${confident.length === 1 ? '' : 's'} to the ${cap(server)} track each one is?\n\n` +
        confident
          .slice(0, 6)
          .map((p) => `${p.artist ?? '?'} - ${p.title ?? '?'} → ${p.candidates[0]?.path ?? ''}`)
          .join('\n') +
        (confident.length > 6 ? `\n…and ${confident.length - 6} more` : '') +
        '\n\nOnly the link is written. Files, tags and other servers are left alone. Ones that could be more than one track are left for you.',
      confirmText: 'Link',
    });
    if (!ok) return;
    setBusy(true);
    try {
      const rep = await linkMatches(
        confident.map((p) => ({ track_id: p.track_id, server_id: p.candidates[0].server_id })),
      );
      toast(
        `Linked ${rep.linked}${rep.skipped ? `, ${rep.skipped} skipped` : ''}${rep.unresolved ? `, ${rep.unresolved} unresolved` : ''}${rep.failed ? `, ${rep.failed} failed` : ''}`,
        rep.failed ? 'warning' : 'success',
      );
      setPicked(new Set());
      setProposals(new Map());
      await loadRows();
    } catch (e) {
      toast(`Couldn't link: ${(e as Error).message}`, 'error');
    } finally {
      setBusy(false);
    }
  };

  const togglePick = (id: number) =>
    setPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  const switchTab = (next: 'unlinked' | 'server') => {
    setTab(next);
    setOffset(0);
    setPicked(new Set());
  };

  const job = overview?.job;
  const censusLine = censusRunning
    ? `Reading ${cap(server)}… ${(job?.read ?? 0).toLocaleString()} tracks so far`
    : job?.error
      ? `Reading the server failed: ${job.error}`
      : overview?.census
        ? `${overview.census.tracks.toLocaleString()} server tracks read`
        : 'The server hasn’t been read yet';

  return (
    <ToolCard
      id="server-compare-card"
      icon="server"
      title="Server Comparison"
      info={
        <>
          SoulSync next to {server ? cap(server) : 'your media server'}: the counts side by side,
          the tracks each one has that the other doesn&rsquo;t, and linking the ones that are the
          same file. Nothing here changes a file.
        </>
      }
      stats={[
        {
          label: `${server ? cap(server) : 'Server'} Tracks:`,
          value: countText(latest?.server_side, 'tracks'),
        },
        { label: 'SoulSync Tracks:', value: countText(latest?.soulsync, 'tracks') },
        { label: 'Not Linked:', value: countText(latest?.soulsync, 'tracks_unlinked') },
      ]}
      controls={
        <>
          <button type="button" disabled={busy || !server} onClick={() => void onCompare()}>
            Compare Now
          </button>
          <button
            type="button"
            disabled={busy || censusRunning || !server}
            onClick={() => void onCensus()}
          >
            {hasCensus ? 'Read the Server Again' : 'Read the Server'}
          </button>
        </>
      }
    >
      {latest ? (
        <>
          <CountsTable server={server} serverSide={latest.server_side} soulsync={latest.soulsync} />
          {latest.server_side?.error ? (
            <p className={styles.note} role="status">
              {latest.server_side.error}
            </p>
          ) : null}
        </>
      ) : (
        <p className={styles.note}>Compare Now puts both sides&rsquo; counts here.</p>
      )}

      {overview?.notes?.length ? (
        <details className={styles.notes}>
          <summary>Why the totals can differ</summary>
          <ul>
            {overview.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </details>
      ) : null}

      {overview?.history?.length ? (
        <details className={styles.notes}>
          <summary>Earlier comparisons</summary>
          <ul className={styles.history} aria-label="Earlier comparisons">
            {overview.history.slice(0, 10).map((s) => (
              <li key={`${s.at}-${s.kind}`}>
                <When at={s.at} /> · {snapshotLabel(s.kind)} · SoulSync{' '}
                {countText(s.soulsync, 'tracks')} tracks
                {s.server_side ? ` · ${cap(s.server)} ${countText(s.server_side, 'tracks')}` : ''}
                {typeof s.soulsync.tracks_linked === 'number'
                  ? ` · ${s.soulsync.tracks_linked.toLocaleString()} linked`
                  : ''}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {server ? (
        <section className={styles.lists} aria-label="Tracks on one side only">
          <p className={styles.note} role="status">
            {censusLine}
            {overview?.census ? (
              <>
                {' '}
                (<When at={overview.census.finished_at} />)
              </>
            ) : null}
          </p>
          <div className={styles.tabs} role="tablist" aria-label="Which side">
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'unlinked'}
              onClick={() => switchTab('unlinked')}
            >
              Not linked on {cap(server)}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'server'}
              onClick={() => switchTab('server')}
              disabled={!hasCensus}
              title={hasCensus ? undefined : 'Read the server first'}
            >
              Only on {cap(server)}
            </button>
          </div>
          <div className={styles.filters}>
            <input
              type="search"
              placeholder="Artist, album or title"
              aria-label="Find a track"
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setOffset(0);
              }}
            />
            {tab === 'unlinked' ? (
              <input
                type="text"
                placeholder="Folder, e.g. /music/Singles"
                aria-label="Only this folder"
                value={folder}
                onChange={(e) => {
                  setFolder(e.target.value);
                  setOffset(0);
                }}
              />
            ) : null}
          </div>
          <p className={styles.note}>
            {rows.total.toLocaleString()} track{rows.total === 1 ? '' : 's'}
            {tab === 'unlinked' && picked.size ? ` · ${picked.size} picked` : ''}
          </p>
          <ul className={styles.rows} aria-label="Tracks">
            {tab === 'unlinked'
              ? unlinkedItems.map((r) => {
                  const p = proposals.get(r.track_id);
                  return (
                    <li key={r.track_id} className={styles.row} data-match={p?.status}>
                      <label className={styles.rowLabel}>
                        <input
                          type="checkbox"
                          checked={picked.has(r.track_id)}
                          onChange={() => togglePick(r.track_id)}
                        />
                        <span className={styles.rowText}>
                          <strong>
                            {r.artist ?? 'Unknown artist'} – {r.title ?? 'Untitled'}
                          </strong>
                          <span className={styles.dim}>
                            {r.album ?? ''}
                            {r.file_state !== 'active' ? ` · ${r.file_state}` : ''}
                          </span>
                          <span className={styles.path} title={r.path ?? ''}>
                            {r.path}
                          </span>
                        </span>
                      </label>
                      {p ? (
                        <div className={styles.match} data-status={p.status}>
                          <span className={styles.matchChip}>{MATCH_WORDS[p.status]}</span>
                          {p.reason ? <span className={styles.dim}> by {p.reason}</span> : null}
                          {p.candidates.slice(0, 3).map((c) => (
                            <span key={c.server_id} className={styles.path} title={c.path ?? ''}>
                              {c.artist} – {c.title} · {c.path}
                            </span>
                          ))}
                        </div>
                      ) : null}
                    </li>
                  );
                })
              : (rows.items as ServerTrack[]).map((r) => (
                  <li key={r.server_id} className={styles.row}>
                    <span className={styles.rowText}>
                      <strong>
                        {r.artist ?? 'Unknown artist'} – {r.title ?? 'Untitled'}
                      </strong>
                      <span className={styles.dim}>{r.album ?? ''}</span>
                      <span className={styles.path} title={r.path ?? ''}>
                        {r.path}
                      </span>
                    </span>
                  </li>
                ))}
          </ul>
          <div className={styles.pager}>
            <button
              type="button"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - 100))}
            >
              Previous
            </button>
            <span className={styles.dim}>
              {rows.total ? `${offset + 1}–${Math.min(offset + 100, rows.total)}` : '0'} of{' '}
              {rows.total.toLocaleString()}
            </span>
            <button
              type="button"
              disabled={offset + 100 >= rows.total}
              onClick={() => setOffset(offset + 100)}
            >
              Next
            </button>
          </div>
          {tab === 'unlinked' ? (
            <div className={styles.actions}>
              <button
                type="button"
                disabled={busy || !hasCensus || !chosen.length}
                title={hasCensus ? undefined : 'Read the server first'}
                onClick={() => void onPropose()}
              >
                Find Matches{picked.size ? ` for ${picked.size}` : ' on This Page'}
              </button>
              <button
                type="button"
                disabled={busy || !confident.length}
                onClick={() => void onLink()}
              >
                Link {confident.length.toLocaleString()} Same Track
                {confident.length === 1 ? '' : 's'}
              </button>
            </div>
          ) : null}
        </section>
      ) : null}
    </ToolCard>
  );
}
