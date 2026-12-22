/**
 * Copies between friends' servers on the Requests page, for admins
 * (api/friend_copies.py): what a friend asks to copy from here, what this
 * server asked of a friend, and how each is getting on. Rows of one show or
 * album are one line, answered together.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { Button } from '@/components/form';
import { formatBytes } from '@/features/video-library/format';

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
  if (!res.ok || !data.success) throw new Error(data.message || 'That didn’t work. Try again.');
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

const COUNT: Record<Kind, string> = { movie: 'movie', episode: 'episode', track: 'song' };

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
    const count = `${list.length} ${COUNT[first.kind]}s`;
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

const mbps = (kbps: number) => `${(kbps / 1000).toFixed(kbps < 10_000 ? 1 : 0)} Mbps`;

function outWords(rows: OutCopy[]): string {
  const [r] = rows;
  // the line says who asks, and the buttons that it waits
  if (r.state === 'asked') return '';
  if (r.state === 'refused') return 'You said no';
  if (r.state === 'done') return 'They have it';
  const live = rows.find((x) => x.sending);
  if (!live) return 'Waiting for their server';
  const pct = live.size ? ` ${Math.min(99, Math.floor((live.sent / live.size) * 100))}%` : '';
  return `Sending${pct}${live.kbps ? ` at ${mbps(live.kbps)}` : ''}`;
}

function inWords(rows: InCopy[]): string {
  const [r] = rows;
  if (r.state === 'asked') return `Waiting for ${r.friend_name}`;
  if (r.state === 'done') return 'Copied here';
  if (r.state === 'cancelled') return 'Cancelled';
  if (r.state === 'refused' || r.state === 'gone' || r.state === 'failed')
    return r.note || 'It didn’t arrive';
  const live = rows.find((x) => x.state === 'running');
  if (!live) return r.note || 'Waiting its turn';
  const pct = live.size ? ` ${Math.min(99, Math.floor((live.got / live.size) * 100))}%` : '';
  return `Copying${pct}${live.kbps ? ` at ${mbps(live.kbps)}` : ''}`;
}

const GLYPH: Record<Kind, string> = { movie: '🎬', episode: '📺', track: '🎵' };

export function FriendCopies({ tab, data }: { tab: RequestTab; data: FriendCopiesData }) {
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
            <span className={styles.kind}>Copy</span>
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
    <section aria-label="Friends’ servers" className={styles.friendCopies}>
      <ul className={styles.list}>
        {out.map((g) => {
          const { friend, state, art } = g.rows[0];
          const ids = g.rows.map((r) => r.id);
          const decide = (allow: boolean) =>
            act.mutate({
              run: () => post('/api/friend-copies/decide', { ids, allow }),
              said: allow ? `${friend.name} can copy ${g.title}.` : `Told ${friend.name} no.`,
            });
          return row(
            g,
            state === 'asked'
              ? `${friend.name} would like to keep a copy`
              : `Going to ${friend.name}`,
            outWords(g.rows),
            art,
            state === 'asked' ? (
              <>
                <Button
                  variant="primary"
                  size="sm"
                  disabled={act.isPending}
                  aria-label={`Send ${friend.name} ${g.title}`}
                  onClick={() => decide(true)}
                >
                  Approve
                </Button>
                <Button
                  variant="ghost"
                  size="sm"
                  disabled={act.isPending}
                  aria-label={`Decline ${g.title} for ${friend.name}`}
                  onClick={() => decide(false)}
                >
                  Decline
                </Button>
              </>
            ) : state === 'allowed' ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={act.isPending}
                aria-label={`Stop sending ${g.title}`}
                onClick={() =>
                  act.mutate({
                    run: () =>
                      Promise.all(
                        ids.map((id) => post(`/api/friend-copies/${encodeURIComponent(id)}/stop`)),
                      ),
                    said: `Stopped sending ${g.title}.`,
                  })
                }
              >
                Stop
              </Button>
            ) : null,
          );
        })}
        {inn.map((g) => {
          const { state, friend_name } = g.rows[0];
          const open = ['asked', 'ready', 'queued', 'running'].includes(state);
          return row(
            g,
            `From ${friend_name}`,
            inWords(g.rows),
            null,
            open ? (
              <Button
                variant="ghost"
                size="sm"
                disabled={act.isPending}
                aria-label={`Cancel the copy of ${g.title}`}
                onClick={() =>
                  act.mutate({
                    run: () =>
                      Promise.all(
                        g.rows.map((r) =>
                          post(`/api/friend-copies/in/${encodeURIComponent(r.ref)}/cancel`),
                        ),
                      ),
                    said: `Cancelled ${g.title}.`,
                  })
                }
              >
                Cancel
              </Button>
            ) : null,
          );
        })}
      </ul>
    </section>
  );
}
