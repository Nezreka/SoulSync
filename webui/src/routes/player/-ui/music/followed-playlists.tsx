/**
 * the Shared tab of the playlists page: playlists followed on someone else's
 * soulsync server, added by pasting the link they gave out. a copied one opens
 * the playlist it became here, one that plays from there its own page
 * (music/shared.$followId.tsx).
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { refusalText } from '@/app/api-client';

import {
  createFollow,
  followHref,
  followProblem,
  hostOf,
  playlistFollowsQuery,
  previewFollow,
  removeFollow,
  syncFollow,
  type FollowPreview,
  type PlaylistFollow,
} from '../../-lib/playlist-follows';
import { songCount, sourceName } from '../../-lib/playlists';
import { MoreButton, openContextMenu, type ContextMenuTarget } from '../context-menu';
import { Empty, PlayerLink, styles as k } from '../kit';
import { longPress } from '../long-press';
import { notify } from '../notice';
import { ConfirmSheet, Sheet } from '../sheet';
import sh from '../sheet.module.css';
import f from './followed-playlists.module.css';
import { PlaylistCover } from './playlist-cover';

/** the lists that change when a follow does */
export function useFollowsChanged() {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['player', 'playlist-follows'] }),
      queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
      queryClient.invalidateQueries({ queryKey: ['player', 'playlist'] }),
    ]);
}

const RESULT = {
  mirror:
    'A copy lives here, in your playlists. SoulSync matches its songs to your library and keeps it up to date.',
  stream: 'Nothing is copied. Its songs play from their server, for as long as the link works.',
};

/** paste a link, see what it is, then follow it */
export function AddByLink({ onClose }: { onClose: () => void }) {
  const changed = useFollowsChanged();
  const [url, setUrl] = useState('');
  const [seen, setSeen] = useState<FollowPreview | null>(null);
  const [claim, setClaim] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const run = async (work: () => Promise<void>, fallback: string) => {
    if (busy || !url.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(await refusalText(e, fallback));
    } finally {
      setBusy(false);
    }
  };
  const look = () =>
    run(
      async () => setSeen(await previewFollow(url.trim())),
      "That link didn't answer. Check it and try again.",
    );
  const follow = () =>
    run(async () => {
      const made = await createFollow(url.trim(), claim);
      await changed();
      notify(`Following ${made.name}`);
      onClose();
    }, "Couldn't follow that link.");
  const ready = seen?.allowed && !seen.following;

  return (
    <Sheet
      title="Follow a playlist"
      subtitle="From someone else's SoulSync"
      onClose={onClose}
      footer={
        <>
          <button type="button" className={sh.btn} onClick={onClose} data-nav>
            Cancel
          </button>
          <button
            type="button"
            className={sh.btnPrimary}
            disabled={busy || !url.trim() || (seen !== null && !ready)}
            onClick={() => void (seen ? follow() : look())}
            data-nav
          >
            {seen ? (busy ? 'Following…' : 'Follow') : busy ? 'Looking…' : 'Look it up'}
          </button>
        </>
      }
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void (seen ? ready && follow() : look());
        }}
      >
        <label className={sh.field}>
          Playlist link
          <input
            className={sh.input}
            value={url}
            autoFocus
            inputMode="url"
            autoComplete="off"
            spellCheck={false}
            placeholder="https://their-server.example/share/…"
            onChange={(e) => {
              setUrl(e.target.value);
              setSeen(null);
              setClaim(false);
              setError(null);
            }}
          />
        </label>
      </form>
      {error ? (
        <p className={sh.error} role="alert">
          {error}
        </p>
      ) : null}
      {seen ? (
        <div className={f.found}>
          <PlaylistCover
            playlist={{ name: seen.name, image_url: null, cover_tiles: [], liked: false }}
            size="thumb"
          />
          <div className={f.foundText}>
            <div className={f.foundName}>{seen.name}</div>
            <div className={f.dim}>
              {[
                songCount(seen.count),
                sourceName(seen.source) ? `from ${sourceName(seen.source)}` : null,
                `on ${hostOf(seen.origin)}`,
              ]
                .filter(Boolean)
                .join(' · ')}
            </div>
            <p className={f.does}>
              {seen.following
                ? 'You follow this one already.'
                : seen.allowed
                  ? RESULT[seen.mode]
                  : 'This one plays from their server, and your profile only plays what is in this library.'}
            </p>
            {ready ? (
              <label className={f.claim}>
                <input
                  type="checkbox"
                  checked={claim}
                  onChange={(e) => setClaim(e.target.checked)}
                />
                <span>
                  Only for this server
                  <small>
                    No other SoulSync server can follow this link then. Whoever has it can still
                    open its page.
                  </small>
                </span>
              </label>
            ) : null}
          </div>
        </div>
      ) : null}
    </Sheet>
  );
}

/** "stop following?", and what stays */
export function StopFollowing({
  follow,
  onClose,
  onDone,
}: {
  follow: PlaylistFollow;
  onClose: () => void;
  onDone?: () => void;
}) {
  const changed = useFollowsChanged();
  const [busy, setBusy] = useState(false);
  const stop = async () => {
    setBusy(true);
    try {
      await removeFollow(follow.id);
      onDone?.();
      onClose();
      await changed();
    } catch (e) {
      notify(await refusalText(e, "Couldn't stop following it. Try again."));
      setBusy(false);
    }
  };
  return (
    <ConfirmSheet
      title={`Stop following ${follow.name}?`}
      confirm="Stop following"
      busy={busy}
      onConfirm={() => void stop()}
      onClose={onClose}
    >
      {follow.mode === 'mirror'
        ? "The playlist stays as one of your own, and nothing you have is deleted. It won't be updated from their server any more."
        : "It leaves your playlists. You'll need the link to add it again."}
    </ConfirmSheet>
  );
}

function FollowCard({ follow, onStop }: { follow: PlaylistFollow; onStop: () => void }) {
  const changed = useFollowsChanged();
  const [checking, setChecking] = useState(false);
  const check = async () => {
    setChecking(true);
    try {
      const { problem } = await syncFollow(follow.id);
      notify(problem ?? `${follow.name} is up to date`);
      await changed();
    } catch (e) {
      notify(await refusalText(e, "Couldn't check that playlist. Try again."));
    } finally {
      setChecking(false);
    }
  };
  const href = followHref(follow);
  const problem = followProblem(follow.state);
  const from = `${hostOf(follow.origin)} · ${songCount(follow.track_count)}`;
  const target = (): Omit<ContextMenuTarget, 'x' | 'y'> => ({
    kind: 'other',
    kindLabel: follow.mode === 'mirror' ? 'Followed playlist' : 'Plays from their server',
    title: follow.name,
    subtitle: from,
    href,
    extraActions: [
      { label: 'Check for changes', onSelect: () => void check() },
      { label: 'Stop following', onSelect: onStop, danger: true },
    ],
  });
  const openMenu = (at: { clientX: number; clientY: number }) =>
    openContextMenu({ ...target(), x: at.clientX, y: at.clientY });
  return (
    <div
      {...longPress(openMenu)}
      className={k.cardWrap}
      data-shape="square"
      onContextMenu={(e) => {
        e.preventDefault();
        openMenu(e);
      }}
    >
      <PlayerLink href={href} className={k.card} data-nav>
        <div className={k.art}>
          <PlaylistCover
            playlist={{ name: follow.name, image_url: null, cover_tiles: [], liked: false }}
          />
        </div>
        <div className={k.cardText}>
          <div className={k.cardTitle} title={follow.name}>
            {follow.name}
          </div>
          <div className={k.cardSub}>{checking ? 'Checking…' : from}</div>
          {problem ? <div className={f.problem}>{problem}</div> : null}
        </div>
      </PlayerLink>
      <MoreButton className={k.cardMenuBtn} label={follow.name} target={target} />
    </div>
  );
}

export function FollowedPlaylists({ needle, onAdd }: { needle: string; onAdd: () => void }) {
  const follows = useQuery(playlistFollowsQuery());
  const [stopping, setStopping] = useState<PlaylistFollow | null>(null);
  if (follows.isLoading) return <div className={k.skeleton} style={{ height: '30vh' }} />;
  if (follows.isError)
    return <Empty title="Couldn't load the playlists you follow">Try again in a moment.</Empty>;
  const all = follows.data ?? [];
  const shown = all.filter((x) => `${x.name} ${x.origin}`.toLowerCase().includes(needle));
  if (!all.length)
    return (
      <Empty title="Playlists from other servers">
        When someone shares a playlist from their SoulSync, add its link here and it stays up to
        date.
        <div className={f.add}>
          <button type="button" className={k.btn} onClick={onAdd} data-nav>
            Add by link
          </button>
        </div>
      </Empty>
    );
  if (!shown.length) return <Empty title="Nothing by that name">Try part of its name.</Empty>;
  return (
    <>
      <div className={k.grid} data-shape="square">
        {shown.map((x) => (
          <FollowCard key={x.id} follow={x} onStop={() => setStopping(x)} />
        ))}
      </div>
      {stopping ? <StopFollowing follow={stopping} onClose={() => setStopping(null)} /> : null}
    </>
  );
}
