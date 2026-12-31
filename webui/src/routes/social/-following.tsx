/** playlists followed on other servers, as a list to look after: what each is,
 *  when it was last read, what's wrong with it, and letting go of one */

import { useMutation, useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { refusalText } from '@/app/api-client';

import {
  followHref,
  followProblem,
  hostOf,
  playlistFollowsQuery,
  syncFollow,
  type PlaylistFollow,
} from '../player/-lib/playlist-follows';
import { songCount } from '../player/-lib/playlists';
import { Empty, PlayerLink, styles as k } from '../player/-ui/kit';
import { StopFollowing, useFollowsChanged } from '../player/-ui/music/followed-playlists';
import { LinkCopies } from '../player/-ui/music/link-copies';
import { PlaylistCover } from '../player/-ui/music/playlist-cover';
import { notify } from '../player/-ui/notice';
import { useStage } from '../player/-ui/stage';
import s from './-social-page.module.css';

const MINUTE = 60;
function ago(seconds: number | null): string {
  if (!seconds) return 'not read yet';
  const past = Date.now() / 1000 - seconds;
  if (past < 2 * MINUTE) return 'read just now';
  if (past < 90 * MINUTE) return `read ${Math.round(past / MINUTE)} minutes ago`;
  if (past < 36 * 60 * MINUTE) return `read ${Math.round(past / (60 * MINUTE))} hours ago`;
  return `read ${Math.round(past / (24 * 60 * MINUTE))} days ago`;
}

function FollowRow({ follow, onStop }: { follow: PlaylistFollow; onStop: () => void }) {
  const changed = useFollowsChanged();
  const stage = useStage();
  const check = useMutation({
    mutationFn: () => syncFollow(follow.id),
    onSuccess: async ({ problem }) => {
      notify(problem ?? `${follow.name} is up to date.`, problem ? 'error' : 'info');
      await changed();
    },
    onError: async (e) =>
      notify(await refusalText(e, "Couldn't check that playlist. Try again."), 'error'),
  });
  const mirror = follow.mode === 'mirror' && !!follow.playlist_id;
  const problem = followProblem(follow.state);
  return (
    <li className={s.follow}>
      <PlaylistCover
        playlist={{
          name: follow.name,
          image_url: follow.cover ?? null,
          cover_tiles: [],
          liked: false,
        }}
        size="thumb"
      />
      <span className={s.followText}>
        <span className={s.followName}>{follow.name}</span>
        <span className={s.followSub}>
          {mirror ? 'Mirrored' : 'Plays from their server'} · {songCount(follow.track_count)} ·{' '}
          {hostOf(follow.origin)} · {ago(follow.last_synced_at)}
        </span>
        {problem ? <span className={s.problem}>{problem}</span> : null}
      </span>
      <span className={s.followActions}>
        <button
          type="button"
          className={k.btn}
          disabled={check.isPending}
          onClick={() => check.mutate()}
          aria-label={`Check ${follow.name} for changes`}
        >
          {check.isPending ? 'Checking…' : 'Check now'}
        </button>
        <button
          type="button"
          className={k.btn}
          onClick={onStop}
          aria-label={`Stop following ${follow.name}`}
        >
          Stop following
        </button>
        <PlayerLink
          href={
            mirror ? stage.playlist(follow.playlist_id!, false) : stage.href(followHref(follow))
          }
          className={k.btnPrimary}
          aria-label={`Open ${follow.name}`}
        >
          Open
        </PlayerLink>
      </span>
    </li>
  );
}

export function Following({ onAdd, onCatalog }: { onAdd: () => void; onCatalog: () => void }) {
  const follows = useQuery(playlistFollowsQuery());
  const [stopping, setStopping] = useState<PlaylistFollow | null>(null);
  const list = follows.data ?? [];
  return (
    <>
      <LinkCopies />
      {follows.isLoading ? (
        <div className={`${k.skeleton} ${s.waiting}`} />
      ) : follows.isError ? (
        <Empty title="Couldn't load the playlists you follow">Try again in a moment.</Empty>
      ) : list.length ? (
        <ul className={s.follows}>
          {list.map((x) => (
            <FollowRow key={x.id} follow={x} onStop={() => setStopping(x)} />
          ))}
        </ul>
      ) : (
        <Empty title="Nothing from other servers yet">
          Mirror a playlist from the catalog, or add the link somebody gave you. It stays up to date
          here.
          <span className={s.emptyActions}>
            <button type="button" className={k.btnPrimary} onClick={onCatalog}>
              Open the catalog
            </button>
            <button type="button" className={k.btn} onClick={onAdd}>
              Add by link
            </button>
          </span>
        </Empty>
      )}
      {stopping ? <StopFollowing follow={stopping} onClose={() => setStopping(null)} /> : null}
    </>
  );
}
