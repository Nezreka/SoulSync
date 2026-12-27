/**
 * Copies between friends' servers on the Requests page, for admins
 * (api/friend_copies.py): what a friend asks to copy from here, what this
 * server asked of a friend, and how each is getting on. Rows of one show or
 * album are one line, answered together.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { Button } from '@/components/form';
import { formatBytes } from '@/features/video-library/format';
import { t as i18nT, useTranslation } from '@/i18n';

import type { RequestTab } from '../-requests.types';

import styles from './requests-page.module.css';

type Kind = 'movie' | 'episode' | 'track';

export interface OutCopy {
  id: string;
  kind: Kind;
  title: string;
  subtitle: string;
  quality: string;
  size: number;
  state: 'asked' | 'allowed' | 'refused' | 'done';
  sent: number;
  sending: boolean;
  kbps: number | null;
  friend: { id: number | null; name: string };
  art: string | null;
}

export interface InCopy {
  ref: string;
  friend_id: number;
  friend_name: string;
  kind: Kind;
  title: string;
  subtitle: string;
  size: number;
  state: string;
  note: string;
  got: number;
  kbps: number | null;
}

export interface FriendCopiesData {
  out: { asked: OutCopy[]; going: OutCopy[]; past: OutCopy[] };
  in: { waiting: InCopy[]; going: InCopy[]; past: InCopy[] };
}

export const FRIEND_COPIES_KEY = ['requests', 'friend-copies'] as const;

async function get<T>(url: string, empty: T): Promise<T> {
  const res = await fetch(url, { headers: { Accept: 'application/json' } });
  return res.ok ? ((await res.json()) as T) : empty;
}

async function post(url: string, body: unknown = {}): Promise<void> {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  const data = (await res.json().catch(() => ({}))) as { success?: boolean; message?: string };
  if (!res.ok || !data.success)
    throw new Error(
      data.message ||
        i18nT('requests.friendCopies.error.tryAgain', {
          defaultValue: 'That didn’t work. Try again.',
        }),
    );
}

/** null while loading, for a member, and when there is nothing to show */
export function useFriendCopies(enabled: boolean) {
  return useQuery({
    queryKey: FRIEND_COPIES_KEY,
    enabled,
    queryFn: async (): Promise<FriendCopiesData> => {
      const [out, inn] = await Promise.all([
        get('/api/friend-copies', { asked: [], going: [], past: [] }),
        get('/api/friend-copies/in', { waiting: [], going: [], past: [] }),
      ]);
      return {
        out: { asked: out.asked ?? [], going: out.going ?? [], past: out.past ?? [] },
        in: { waiting: inn.waiting ?? [], going: inn.going ?? [], past: inn.past ?? [] },
      };
    },
    // a running copy moves on the page
    refetchInterval: (q) =>
      q.state.data && (q.state.data.out.going.length || q.state.data.in.going.length)
        ? 5_000
        : 60_000,
  });
}

/** one line of the page: a movie, or every episode or song of one thing */
export interface CopyGroup<T> {
  key: string;
  rows: T[];
  title: string;
  sub: string;
  size: number;
}

/** the count one group line folds up: "2 movies", "2 episodes", "2 songs".
 *  english has always printed the plural, so the base defaultValue carries it
 *  (russian adds its own plural forms). */
function countLabel(kind: Kind, count: number): string {
  if (kind === 'movie') {
    return i18nT('requests.friendCopies.group.movies', {
      count,
      defaultValue: '{{count}} movies',
    });
  }
  if (kind === 'episode') {
    return i18nT('requests.friendCopies.group.episodes', {
      count,
      defaultValue: '{{count}} episodes',
    });
  }
  return i18nT('requests.friendCopies.group.songs', {
    count,
    defaultValue: '{{count}} songs',
  });
}

export function groupCopies<T extends OutCopy | InCopy>(rows: T[]): CopyGroup<T>[] {
  const groups = new Map<string, T[]>();
  for (const r of rows) {
    const friend = 'friend' in r ? r.friend.name : r.friend_name;
    const own = 'id' in r ? r.id : r.ref;
    const what = r.kind === 'movie' ? own : r.kind === 'episode' ? r.title : r.subtitle || own;
    const key = [friend, r.kind, r.state, what].join('|');
    groups.set(key, [...(groups.get(key) ?? []), r]);
  }
  return [...groups].map(([key, list]) => {
    const [first] = list;
    const size = list.reduce((n, r) => n + (r.size || 0), 0);
    const many = list.length > 1;
    const count = countLabel(first.kind, list.length);
    if (!many) return { key, rows: list, title: first.title, sub: first.subtitle, size };
    // songs carry "Artist · Album": the album leads the line
    if (first.kind === 'track') {
      const [artist, ...album] = first.subtitle.split(' · ');
      return {
        key,
        rows: list,
        title: album.join(' · ') || artist,
        sub: `${artist} · ${count}`,
        size,
      };
    }
    return { key, rows: list, title: first.title, sub: count, size };
  });
}

/** which rows a tab shows */
export function copiesFor(tab: RequestTab, d: FriendCopiesData) {
  const done = <T extends { state: string }>(rows: T[]) => rows.filter((r) => r.state === 'done');
  const ended = <T extends { state: string }>(rows: T[]) => rows.filter((r) => r.state !== 'done');
  if (tab === 'waiting') return { out: d.out.asked, in: d.in.waiting };
  if (tab === 'on-the-way') return { out: d.out.going, in: d.in.going };
  if (tab === 'available') return { out: done(d.out.past), in: done(d.in.past) };
  if (tab === 'declined') return { out: ended(d.out.past), in: ended(d.in.past) };
  if (tab === 'all')
    return {
      out: [...d.out.asked, ...d.out.going, ...d.out.past],
      in: [...d.in.waiting, ...d.in.going, ...d.in.past],
    };
  return { out: [], in: [] };
}

/** how many lines it adds to a tab */
export function copyCount(tab: RequestTab, d: FriendCopiesData | undefined): number {
  if (!d) return 0;
  const rows = copiesFor(tab, d);
  return groupCopies(rows.out).length + groupCopies(rows.in).length;
}

const mbps = (kbps: number) =>
  i18nT('requests.friendCopies.rate', {
    rate: (kbps / 1000).toFixed(kbps < 10_000 ? 1 : 0),
    defaultValue: '{{rate}} Mbps',
  });

function outWords(rows: OutCopy[]): string {
  const [r] = rows;
  // the line says who asks, and the buttons that it waits
  if (r.state === 'asked') return '';
  if (r.state === 'refused')
    return i18nT('requests.friendCopies.out.refused', { defaultValue: 'You said no' });
  if (r.state === 'done')
    return i18nT('requests.friendCopies.out.done', { defaultValue: 'They have it' });
  const live = rows.find((x) => x.sending);
  if (!live)
    return i18nT('requests.friendCopies.out.waitingServer', {
      defaultValue: 'Waiting for their server',
    });
  const percent = live.size ? Math.min(99, Math.floor((live.sent / live.size) * 100)) : null;
  const rate = live.kbps ? mbps(live.kbps) : '';
  if (percent != null && rate) {
    return i18nT('requests.friendCopies.out.sendingAt', {
      percent,
      rate,
      defaultValue: 'Sending {{percent}}% at {{rate}}',
    });
  }
  if (percent != null) {
    return i18nT('requests.friendCopies.out.sendingPercent', {
      percent,
      defaultValue: 'Sending {{percent}}%',
    });
  }
  if (rate) {
    return i18nT('requests.friendCopies.out.sendingRate', {
      rate,
      defaultValue: 'Sending at {{rate}}',
    });
  }
  return i18nT('requests.friendCopies.out.sending', { defaultValue: 'Sending' });
}

function inWords(rows: InCopy[]): string {
  const [r] = rows;
  if (r.state === 'asked')
    return i18nT('requests.friendCopies.in.asked', {
      name: r.friend_name,
      defaultValue: 'Waiting for {{name}}',
    });
  if (r.state === 'done')
    return i18nT('requests.friendCopies.in.done', { defaultValue: 'Copied here' });
  if (r.state === 'cancelled')
    return i18nT('requests.friendCopies.in.cancelled', { defaultValue: 'Cancelled' });
  if (r.state === 'refused' || r.state === 'gone' || r.state === 'failed')
    return (
      r.note || i18nT('requests.friendCopies.in.notArrived', { defaultValue: 'It didn’t arrive' })
    );
  const live = rows.find((x) => x.state === 'running');
  if (!live)
    return (
      r.note || i18nT('requests.friendCopies.in.waitingTurn', { defaultValue: 'Waiting its turn' })
    );
  const percent = live.size ? Math.min(99, Math.floor((live.got / live.size) * 100)) : null;
  const rate = live.kbps ? mbps(live.kbps) : '';
  if (percent != null && rate) {
    return i18nT('requests.friendCopies.in.copyingAt', {
      percent,
      rate,
      defaultValue: 'Copying {{percent}}% at {{rate}}',
    });
  }
  if (percent != null) {
    return i18nT('requests.friendCopies.in.copyingPercent', {
      percent,
      defaultValue: 'Copying {{percent}}%',
    });
  }
  if (rate) {
    return i18nT('requests.friendCopies.in.copyingRate', {
      rate,
      defaultValue: 'Copying at {{rate}}',
    });
  }
  return i18nT('requests.friendCopies.in.copying', { defaultValue: 'Copying' });
}

const GLYPH: Record<Kind, string> = { movie: '🎬', episode: '📺', track: '🎵' };

export function FriendCopies({ tab, data }: { tab: RequestTab; data: FriendCopiesData }) {
  const { t } = useTranslation();
  const client = useQueryClient();
  const act = useMutation({
    mutationFn: ({ run }: { run: () => Promise<unknown>; said: string }) => run(),
    onSuccess: (_d, { said }) => window.showToast?.(said, 'success'),
    onError: (e: Error) => window.showToast?.(e.message, 'error'),
    onSettled: () => {
      void client.invalidateQueries({ queryKey: FRIEND_COPIES_KEY });
      window.refreshMusicRequestsBadge?.();
    },
  });
  const rows = copiesFor(tab, data);
  const out = groupCopies(rows.out);
  const inn = groupCopies(rows.in);
  if (!out.length && !inn.length) return null;

  const row = (
    g: CopyGroup<OutCopy> | CopyGroup<InCopy>,
    who: string,
    words: string,
    art: string | null,
    side: React.ReactNode,
  ) => (
    <li key={g.key} className={styles.row} data-status={g.rows[0].state}>
      <div className={styles.rowTop}>
        <div className={styles.thumb} aria-hidden="true">
          {art ? (
            <img src={art} alt="" loading="lazy" onError={(e) => e.currentTarget.remove()} />
          ) : (
            <span className={styles.thumbGlyph}>{GLYPH[g.rows[0].kind]}</span>
          )}
        </div>
        <div className={styles.main}>
          <div className={styles.titleLine}>
            <span className={styles.rowTitle}>{g.title}</span>
            <span className={styles.kind}>
              {t('requests.friendCopies.kind', { defaultValue: 'Copy' })}
            </span>
          </div>
          <div className={styles.sub}>
            {[g.sub, g.size ? formatBytes(g.size) : ''].filter(Boolean).join(' · ')}
          </div>
          <div className={styles.who}>{who}</div>
        </div>
        <div className={styles.side}>
          {words ? <span className={styles.status}>{words}</span> : null}
          {side}
        </div>
      </div>
    </li>
  );

  return (
    <section
      aria-label={t('requests.friendCopies.sectionLabel', { defaultValue: 'Friends’ servers' })}
      className={styles.friendCopies}
    >
      <ul className={styles.list}>
        {out.map((g) => {
          const { friend, state, art } = g.rows[0];
          const ids = g.rows.map((r) => r.id);
          const decide = (allow: boolean) =>
            act.mutate({
              run: () => post('/api/friend-copies/decide', { ids, allow }),
              said: allow
                ? t('requests.friendCopies.toast.allowed', {
                    name: friend.name,
                    title: g.title,
                    defaultValue: '{{name}} can copy {{title}}.',
                  })
                : t('requests.friendCopies.toast.refused', {
                    name: friend.name,
                    defaultValue: 'Told {{name}} no.',
                  }),
            });
          return row(
            g,
            state === 'asked'
              ? t('requests.friendCopies.who.wouldLike', {
                  name: friend.name,
                  defaultValue: '{{name}} would like to keep a copy',
                })
              : t('requests.friendCopies.who.goingTo', {
                  name: friend.name,
                  defaultValue: 'Going to {{name}}',
                }),
            outWords(g.rows),
            art,
            state === 'asked' ? (
              <>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={act.isPending}
                  aria-label={t('requests.friendCopies.aria.send', {
                    name: friend.name,
                    title: g.title,
                    defaultValue: 'Send {{name}} {{title}}',
                  })}
                  onClick={() => decide(true)}
                >
                  {t('requests.friendCopies.approve', { defaultValue: 'Approve' })}
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={act.isPending}
                  aria-label={t('requests.friendCopies.aria.decline', {
                    title: g.title,
                    name: friend.name,
                    defaultValue: 'Decline {{title}} for {{name}}',
                  })}
                  onClick={() => decide(false)}
                >
                  {t('requests.friendCopies.decline', { defaultValue: 'Decline' })}
                </Button>
              </>
            ) : state === 'allowed' ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={act.isPending}
                aria-label={t('requests.friendCopies.aria.stopSending', {
                  title: g.title,
                  defaultValue: 'Stop sending {{title}}',
                })}
                onClick={() =>
                  act.mutate({
                    run: () =>
                      Promise.all(
                        ids.map((id) => post(`/api/friend-copies/${encodeURIComponent(id)}/stop`)),
                      ),
                    said: t('requests.friendCopies.toast.stopped', {
                      title: g.title,
                      defaultValue: 'Stopped sending {{title}}.',
                    }),
                  })
                }
              >
                {t('requests.friendCopies.stop', { defaultValue: 'Stop' })}
              </Button>
            ) : null,
          );
        })}
        {inn.map((g) => {
          const { state, friend_name } = g.rows[0];
          const open = ['asked', 'ready', 'queued', 'running'].includes(state);
          return row(
            g,
            t('requests.friendCopies.who.from', {
              name: friend_name,
              defaultValue: 'From {{name}}',
            }),
            inWords(g.rows),
            null,
            open ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={act.isPending}
                aria-label={t('requests.friendCopies.aria.cancelCopy', {
                  title: g.title,
                  defaultValue: 'Cancel the copy of {{title}}',
                })}
                onClick={() =>
                  act.mutate({
                    run: () =>
                      Promise.all(
                        g.rows.map((r) =>
                          post(`/api/friend-copies/in/${encodeURIComponent(r.ref)}/cancel`),
                        ),
                      ),
                    said: t('requests.friendCopies.toast.cancelled', {
                      title: g.title,
                      defaultValue: 'Cancelled {{title}}.',
                    }),
                  })
                }
              >
                {t('common.action.cancel', { defaultValue: 'Cancel' })}
              </Button>
            ) : null,
          );
        })}
      </ul>
    </section>
  );
}
