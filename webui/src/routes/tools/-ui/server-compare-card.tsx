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

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';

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
  const { t } = useTranslation();
  if (!at) return <span>{t('tools.serverCompare.never', { defaultValue: 'never' })}</span>;
  const d = new Date(at);
  if (Number.isNaN(d.getTime())) return <span>{at}</span>;
  return (
    <time dateTime={at} title={d.toLocaleString(dateLocale())}>
      {d.toLocaleString(dateLocale(), {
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
  get confident() {
    return i18nT('tools.serverCompare.match.confident', { defaultValue: 'Same track' });
  },
  get ambiguous() {
    return i18nT('tools.serverCompare.match.ambiguous', { defaultValue: 'Could be one of these' });
  },
  get none() {
    return i18nT('tools.serverCompare.match.none', { defaultValue: 'Not on the server' });
  },
};

const COUNT_COLUMNS: Record<'artists' | 'albums' | 'tracks', string> = {
  get artists() {
    return i18nT('tools.serverCompare.col.artists', { defaultValue: 'Artists' });
  },
  get albums() {
    return i18nT('tools.serverCompare.col.albums', { defaultValue: 'Albums' });
  },
  get tracks() {
    return i18nT('tools.serverCompare.col.tracks', { defaultValue: 'Tracks' });
  },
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
  const { t } = useTranslation();
  return (
    <table
      className={styles.counts}
      aria-label={t('tools.serverCompare.counts.aria', { defaultValue: 'Counts side by side' })}
    >
      <thead>
        <tr>
          <th scope="col" />
          <th scope="col">{cap(server)}</th>
          <th scope="col">SoulSync</th>
          <th scope="col">
            {t('tools.serverCompare.counts.difference', { defaultValue: 'Difference' })}
          </th>
        </tr>
      </thead>
      <tbody>
        {(['artists', 'albums', 'tracks'] as const).map((key) => (
          <tr key={key}>
            <th scope="row">{COUNT_COLUMNS[key]}</th>
            <td>{countText(serverSide, key)}</td>
            <td>{countText(soulsync, key)}</td>
            <td>{signed(difference(serverSide, soulsync, key))}</td>
          </tr>
        ))}
        <tr className={styles.sub}>
          <th scope="row">
            {t('tools.serverCompare.counts.tracksWithFile', {
              defaultValue: 'Tracks with a file',
            })}
          </th>
          <td />
          <td>{countText(soulsync, 'tracks_with_file')}</td>
          <td />
        </tr>
        <tr className={styles.sub}>
          <th scope="row">
            {t('tools.serverCompare.counts.linkedTo', {
              server: cap(server),
              defaultValue: 'Linked to {{server}}',
            })}
          </th>
          <td />
          <td>{countText(soulsync, 'tracks_linked')}</td>
          <td />
        </tr>
        <tr className={styles.sub}>
          <th scope="row">
            {t('tools.serverCompare.counts.notLinked', { defaultValue: 'Not linked' })}
          </th>
          <td />
          <td>{countText(soulsync, 'tracks_unlinked')}</td>
          <td />
        </tr>
      </tbody>
      <tfoot>
        <tr>
          <th scope="row">
            {t('tools.serverCompare.counts.measured', { defaultValue: 'Measured' })}
          </th>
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
  const { t } = useTranslation();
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
      toast(
        t('tools.serverCompare.toast.loadFailed', {
          error: (e as Error).message,
          defaultValue: 'Server comparison: {{error}}',
        }),
        'error',
      );
    }
  }, [t]);

  useEffect(() => {
    void load();
  }, [load]);

  // the census runs in the background: follow it while it does
  useEffect(() => {
    if (!censusRunning) return undefined;
    const timer = window.setInterval(() => void load(), 2000);
    return () => window.clearInterval(timer);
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
      toast(
        t('tools.serverCompare.toast.compareFailed', {
          error: (e as Error).message,
          defaultValue: "Couldn't compare: {{error}}",
        }),
        'error',
      );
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
      toast(
        t('tools.serverCompare.toast.censusFailed', {
          error: (e as Error).message,
          defaultValue: "Couldn't read the server: {{error}}",
        }),
        'error',
      );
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
    const linkList = confident
      .slice(0, 6)
      .map((p) => `${p.artist ?? '?'} - ${p.title ?? '?'} → ${p.candidates[0]?.path ?? ''}`)
      .join('\n');
    const linkMore =
      confident.length > 6
        ? t('tools.serverCompare.link.andMore', {
            count: confident.length - 6,
            defaultValue: '\n…and {{count}} more',
          })
        : '';
    const linkMessage = t('tools.serverCompare.link.message', {
      count: confident.length,
      formatted: confident.length.toLocaleString(),
      server: cap(server),
      list: linkList,
      more: linkMore,
      defaultValue_one:
        'Link {{formatted}} track to the {{server}} track each one is?\n\n{{list}}{{more}}\n\nOnly the link is written. Files, tags and other servers are left alone. Ones that could be more than one track are left for you.',
      defaultValue_other:
        'Link {{formatted}} tracks to the {{server}} track each one is?\n\n{{list}}{{more}}\n\nOnly the link is written. Files, tags and other servers are left alone. Ones that could be more than one track are left for you.',
    });
    const ok = await window.showConfirmDialog?.({
      title: t('tools.serverCompare.link.title', { defaultValue: 'Link tracks' }),
      message: linkMessage,
      confirmText: t('tools.serverCompare.link.confirm', { defaultValue: 'Link' }),
    });
    if (!ok) return;
    setBusy(true);
    try {
      const rep = await linkMatches(
        confident.map((p) => ({ track_id: p.track_id, server_id: p.candidates[0].server_id })),
      );
      const skipped = rep.skipped
        ? t('tools.serverCompare.toast.skippedPart', {
            skipped: rep.skipped,
            defaultValue: ', {{skipped}} skipped',
          })
        : '';
      const unresolved = rep.unresolved
        ? t('tools.serverCompare.toast.unresolvedPart', {
            unresolved: rep.unresolved,
            defaultValue: ', {{unresolved}} unresolved',
          })
        : '';
      const failed = rep.failed
        ? t('tools.serverCompare.toast.failedPart', {
            failed: rep.failed,
            defaultValue: ', {{failed}} failed',
          })
        : '';
      toast(
        t('tools.serverCompare.toast.linked', {
          linked: rep.linked,
          skipped,
          unresolved,
          failed,
          defaultValue: 'Linked {{linked}}{{skipped}}{{unresolved}}{{failed}}',
        }),
        rep.failed ? 'warning' : 'success',
      );
      setPicked(new Set());
      setProposals(new Map());
      await loadRows();
    } catch (e) {
      toast(
        t('tools.serverCompare.toast.linkFailed', {
          error: (e as Error).message,
          defaultValue: "Couldn't link: {{error}}",
        }),
        'error',
      );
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
    ? t('tools.serverCompare.census.reading', {
        count: job?.read ?? 0,
        formatted: (job?.read ?? 0).toLocaleString(),
        server: cap(server),
        defaultValue: 'Reading {{server}}… {{formatted}} tracks so far',
      })
    : job?.error
      ? t('tools.serverCompare.census.failed', {
          error: job.error,
          defaultValue: 'Reading the server failed: {{error}}',
        })
      : overview?.census
        ? t('tools.serverCompare.census.serverTracksRead', {
            count: overview.census.tracks,
            formatted: overview.census.tracks.toLocaleString(),
            defaultValue: '{{formatted}} server tracks read',
          })
        : t('tools.serverCompare.census.notRead', {
            defaultValue: 'The server hasn’t been read yet',
          });

  const mediaServerLabel = server
    ? cap(server)
    : t('tools.serverCompare.yourMediaServer', { defaultValue: 'your media server' });
  const serverWord = server
    ? cap(server)
    : t('tools.serverCompare.serverWord', { defaultValue: 'Server' });

  return (
    <ToolCard
      id="server-compare-card"
      icon="server"
      title={t('tools.serverCompare.title', { defaultValue: 'Server Comparison' })}
      info={t('tools.serverCompare.info', {
        server: mediaServerLabel,
        defaultValue:
          'SoulSync next to {{server}}: the counts side by side, the tracks each one has that the other doesn’t, and linking the ones that are the same file. Nothing here changes a file.',
      })}
      stats={[
        {
          label: t('tools.serverCompare.stats.serverTracks', {
            server: serverWord,
            defaultValue: '{{server}} Tracks:',
          }),
          value: countText(latest?.server_side, 'tracks'),
        },
        {
          label: t('tools.serverCompare.stats.soulsyncTracks', {
            defaultValue: 'SoulSync Tracks:',
          }),
          value: countText(latest?.soulsync, 'tracks'),
        },
        {
          label: t('tools.serverCompare.stats.notLinked', { defaultValue: 'Not Linked:' }),
          value: countText(latest?.soulsync, 'tracks_unlinked'),
        },
      ]}
      controls={
        <>
          <button type="button" disabled={busy || !server} onClick={() => void onCompare()}>
            {t('tools.serverCompare.controls.compareNow', { defaultValue: 'Compare Now' })}
          </button>
          <button
            type="button"
            disabled={busy || censusRunning || !server}
            onClick={() => void onCensus()}
          >
            {hasCensus
              ? t('tools.serverCompare.controls.readAgain', {
                  defaultValue: 'Read the Server Again',
                })
              : t('tools.serverCompare.controls.read', { defaultValue: 'Read the Server' })}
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
        <p className={styles.note}>
          {t('tools.serverCompare.empty', {
            defaultValue: 'Compare Now puts both sides’ counts here.',
          })}
        </p>
      )}

      {overview?.notes?.length ? (
        <details className={styles.notes}>
          <summary>
            {t('tools.serverCompare.notes.why', { defaultValue: 'Why the totals can differ' })}
          </summary>
          <ul>
            {overview.notes.map((n) => (
              <li key={n}>{n}</li>
            ))}
          </ul>
        </details>
      ) : null}

      {overview?.history?.length ? (
        <details className={styles.notes}>
          <summary>
            {t('tools.serverCompare.history.title', { defaultValue: 'Earlier comparisons' })}
          </summary>
          <ul
            className={styles.history}
            aria-label={t('tools.serverCompare.history.title', {
              defaultValue: 'Earlier comparisons',
            })}
          >
            {overview.history.slice(0, 10).map((s) => (
              <li key={`${s.at}-${s.kind}`}>
                <When at={s.at} /> · {snapshotLabel(s.kind)} ·{' '}
                {t('tools.serverCompare.history.tracks', {
                  count: typeof s.soulsync.tracks === 'number' ? s.soulsync.tracks : 0,
                  tracks: countText(s.soulsync, 'tracks'),
                  defaultValue: 'SoulSync {{tracks}} tracks',
                })}
                {s.server_side
                  ? t('tools.serverCompare.history.serverSide', {
                      server: cap(s.server),
                      tracks: countText(s.server_side, 'tracks'),
                      defaultValue: ' · {{server}} {{tracks}}',
                    })
                  : ''}
                {typeof s.soulsync.tracks_linked === 'number'
                  ? t('tools.serverCompare.history.linked', {
                      count: s.soulsync.tracks_linked,
                      linked: s.soulsync.tracks_linked.toLocaleString(),
                      defaultValue: ' · {{linked}} linked',
                    })
                  : ''}
              </li>
            ))}
          </ul>
        </details>
      ) : null}

      {server ? (
        <section
          className={styles.lists}
          aria-label={t('tools.serverCompare.lists.aria', {
            defaultValue: 'Tracks on one side only',
          })}
        >
          <p className={styles.note} role="status">
            {censusLine}
            {overview?.census ? (
              <>
                {' '}
                (<When at={overview.census.finished_at} />)
              </>
            ) : null}
          </p>
          <div
            className={styles.tabs}
            role="tablist"
            aria-label={t('tools.serverCompare.tabs.aria', { defaultValue: 'Which side' })}
          >
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'unlinked'}
              onClick={() => switchTab('unlinked')}
            >
              {t('tools.serverCompare.tab.notLinkedOn', {
                server: cap(server),
                defaultValue: 'Not linked on {{server}}',
              })}
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={tab === 'server'}
              onClick={() => switchTab('server')}
              disabled={!hasCensus}
              title={
                hasCensus
                  ? undefined
                  : t('tools.serverCompare.tab.readFirst', {
                      defaultValue: 'Read the server first',
                    })
              }
            >
              {t('tools.serverCompare.tab.onlyOn', {
                server: cap(server),
                defaultValue: 'Only on {{server}}',
              })}
            </button>
          </div>
          <div className={styles.filters}>
            <input
              type="search"
              placeholder={t('tools.serverCompare.filters.placeholder', {
                defaultValue: 'Artist, album or title',
              })}
              aria-label={t('tools.serverCompare.filters.findAria', {
                defaultValue: 'Find a track',
              })}
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                setOffset(0);
              }}
            />
            {tab === 'unlinked' ? (
              <input
                type="text"
                placeholder={t('tools.serverCompare.filters.folderPlaceholder', {
                  defaultValue: 'Folder, e.g. /music/Singles',
                })}
                aria-label={t('tools.serverCompare.filters.folderAria', {
                  defaultValue: 'Only this folder',
                })}
                value={folder}
                onChange={(e) => {
                  setFolder(e.target.value);
                  setOffset(0);
                }}
              />
            ) : null}
          </div>
          <p className={styles.note}>
            {t('tools.serverCompare.rows.count', {
              count: rows.total,
              formatted: rows.total.toLocaleString(),
              defaultValue_one: '{{formatted}} track',
              defaultValue_other: '{{formatted}} tracks',
            })}
            {tab === 'unlinked' && picked.size
              ? t('tools.serverCompare.rows.picked', {
                  picked: picked.size,
                  defaultValue: ' · {{picked}} picked',
                })
              : ''}
          </p>
          <ul
            className={styles.rows}
            aria-label={t('tools.serverCompare.rows.listAria', { defaultValue: 'Tracks' })}
          >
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
                            {r.artist ??
                              t('tools.serverCompare.unknownArtist', {
                                defaultValue: 'Unknown artist',
                              })}{' '}
                            –{' '}
                            {r.title ??
                              t('tools.serverCompare.untitled', { defaultValue: 'Untitled' })}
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
                          {p.reason ? (
                            <span className={styles.dim}>
                              {' '}
                              {t('tools.serverCompare.matchReason', {
                                reason: p.reason,
                                defaultValue: 'by {{reason}}',
                              })}
                            </span>
                          ) : null}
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
                        {r.artist ??
                          t('tools.serverCompare.unknownArtist', {
                            defaultValue: 'Unknown artist',
                          })}{' '}
                        –{' '}
                        {r.title ?? t('tools.serverCompare.untitled', { defaultValue: 'Untitled' })}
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
              {t('tools.serverCompare.pager.previous', { defaultValue: 'Previous' })}
            </button>
            <span className={styles.dim}>
              {t('tools.serverCompare.pager.range', {
                range: rows.total ? `${offset + 1}–${Math.min(offset + 100, rows.total)}` : '0',
                total: rows.total.toLocaleString(),
                defaultValue: '{{range}} of {{total}}',
              })}
            </span>
            <button
              type="button"
              disabled={offset + 100 >= rows.total}
              onClick={() => setOffset(offset + 100)}
            >
              {t('tools.serverCompare.pager.next', { defaultValue: 'Next' })}
            </button>
          </div>
          {tab === 'unlinked' ? (
            <div className={styles.actions}>
              <button
                type="button"
                disabled={busy || !hasCensus || !chosen.length}
                title={
                  hasCensus
                    ? undefined
                    : t('tools.serverCompare.tab.readFirst', {
                        defaultValue: 'Read the server first',
                      })
                }
                onClick={() => void onPropose()}
              >
                {picked.size
                  ? t('tools.serverCompare.actions.findFor', {
                      picked: picked.size,
                      defaultValue: 'Find Matches for {{picked}}',
                    })
                  : t('tools.serverCompare.actions.findPage', {
                      defaultValue: 'Find Matches on This Page',
                    })}
              </button>
              <button
                type="button"
                disabled={busy || !confident.length}
                onClick={() => void onLink()}
              >
                {t('tools.serverCompare.actions.link', {
                  count: confident.length,
                  formatted: confident.length.toLocaleString(),
                  defaultValue_one: 'Link {{formatted}} Same Track',
                  defaultValue_other: 'Link {{formatted}} Same Tracks',
                })}
              </button>
            </div>
          ) : null}
        </section>
      ) : null}
    </ToolCard>
  );
}
