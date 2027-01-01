/**
 * the Shared tab of the playlists page: playlists followed on someone else's
 * soulsync server, added by pasting the link they gave out. a copied one opens
 * the playlist it became here, one that plays from there its own page
 * (music/shared.$followId.tsx).
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';

import { refusalText } from '@/app/api-client';
import { usePermOn } from '@/platform/shell/my-permissions';

import {
  COPY_PERMISSION,
  linkCopiesQuery,
  previewCopy,
  startCopy,
  type LinkCard,
} from '../../-lib/link-copies';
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
import { linkKind, makeFromLook, startLook, type LinkLook } from '../../-lib/playlist-from-link';
import { songCount, sourceName } from '../../-lib/playlists';
import { readerOf, useMyPlugins } from '../../-lib/plugins';
import { useLook } from '../../-lib/use-link-look';
import { MoreButton, openContextMenu, type ContextMenuTarget } from '../context-menu';
import { Empty, PlayerLink, styles as k } from '../kit';
import { longPress } from '../long-press';
import { notify } from '../notice';
import { ConfirmSheet, Sheet } from '../sheet';
import sh from '../sheet.module.css';
import { useStage } from '../stage';
import f from './followed-playlists.module.css';
import { LinkCopies } from './link-copies';
import { BeforeLook, LookResult } from './link-look';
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

const COPIES =
  'The songs go into your Import folder as they are, and from there into your library. What you have already is left out.';
const NOT_HERE =
  'It plays on its own page. Whoever made the link can also let its files be copied: that\'s "Let them download the files" where they made it.';

/** paste a link, see what it is, then add it: someone's shared playlist to
 * follow, music to copy here, or a soundcloud playlist, a setlist or a drive to make one of */
export function AddByLink({ onClose, start = '' }: { onClose: () => void; start?: string }) {
  const changed = useFollowsChanged();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const stage = useStage();
  const [url, setUrl] = useState(start);
  const [started, setStarted] = useState<LinkLook | null>(null);
  const { look: linked, lost } = useLook(started);
  const [seen, setSeen] = useState<FollowPreview | null>(null);
  const [card, setCard] = useState<LinkCard | null>(null);
  const mayCopy = usePermOn(COPY_PERMISSION);
  const [copying, setCopying] = useState(false);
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
  const plugins = useMyPlugins();
  const reader = readerOf(plugins, url)?.name;
  const theirs = [...new Set(plugins.flatMap((p) => p.links))];
  const makes = linkKind(url) !== null || reader !== undefined;
  const look = () =>
    run(async () => {
      const link = url.trim();
      if (makes) return setStarted(await startLook(link));
      const [follows, copies] = await Promise.allSettled([
        previewFollow(link),
        mayCopy ? previewCopy(link) : Promise.reject(new Error('not asked')),
      ]);
      const found = follows.status === 'fulfilled' ? follows.value : null;
      const what = copies.status === 'fulfilled' ? copies.value : null;
      if (!found && !what) throw (follows as PromiseRejectedResult).reason;
      setSeen(found);
      setCard(what);
      // the way that's open, when only one is
      setCopying(!found || (what?.files === true && (!found.allowed || !!found.following)));
    }, "That link didn't answer. Check it and try again.");
  const make = () =>
    run(async () => {
      const made = await makeFromLook(linked!.id);
      await changed();
      notify(`Made ${made.name}`);
      onClose();
      void navigate({ to: stage.playlist(made.playlist_id, true) as '/player' });
    }, "Couldn't make that playlist. Try again.");
  const looking = linked?.state === 'working' && !lost;
  const failed = lost
    ? 'Lost sight of that one. Try again.'
    : linked?.state === 'failed'
      ? linked.error
      : null;
  const follow = () =>
    run(async () => {
      const made = await createFollow(url.trim(), claim);
      await changed();
      notify(`Following ${made.name}`);
      onClose();
    }, "Couldn't follow that link.");
  const copy = () =>
    run(async () => {
      const { copy: made } = await startCopy(url.trim());
      void queryClient.invalidateQueries({ queryKey: linkCopiesQuery().queryKey });
      notify(`Copying ${made.title}`, 'info', {
        label: 'Show',
        run: () =>
          void navigate({
            to: stage.href(
              stage.manager
                ? '/player/social?tab=following'
                : '/player/music/playlists?kind=shared',
            ) as '/player',
          }),
      });
      onClose();
    }, "Couldn't copy from that link.");
  const found = seen !== null || card !== null;
  const name = seen?.name ?? card?.title ?? '';
  const followWords = !seen
    ? ''
    : seen.following
      ? 'You follow this one already.'
      : seen.allowed
        ? RESULT[seen.mode]
        : 'This one plays from their server, and your profile only plays what is in this library.';
  const ready = copying ? card?.files : seen?.allowed && !seen.following;
  const next = linked?.found ? make : !found ? look : copying ? copy : follow;
  const stuck = looking || (found && !ready);
  const label = linked?.found
    ? busy
      ? 'Making…'
      : 'Make the playlist'
    : found
      ? copying
        ? busy
          ? 'Opening…'
          : 'Copy the files'
        : busy
          ? 'Following…'
          : 'Follow'
      : busy || looking
        ? 'Looking…'
        : 'Look it up';

  return (
    <Sheet
      title="Add by link"
      subtitle="SoulSync, SoundCloud, setlist.fm or Google Maps"
      onClose={onClose}
      footer={
        <>
          <button type="button" className={sh.btn} onClick={onClose} data-nav>
            Cancel
          </button>
          <button
            type="button"
            className={sh.btnPrimary}
            disabled={busy || !url.trim() || stuck}
            onClick={() => void next()}
            data-nav
          >
            {label}
          </button>
        </>
      }
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!stuck) void next();
        }}
      >
        <label className={sh.field}>
          Link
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
              setCard(null);
              setCopying(false);
              setStarted(null);
              setClaim(false);
              setError(null);
            }}
          />
        </label>
      </form>
      {error || failed ? (
        <p className={sh.error} role="alert">
          {error || failed}
        </p>
      ) : null}
      {linked && !failed ? <LookResult look={linked} /> : null}
      {linked || found || error ? null : url.trim() ? (
        <BeforeLook url={url} reader={reader} />
      ) : (
        <p className={f.does}>
          Four kinds of link work: music shared from another SoulSync, a playlist on SoundCloud, a
          show or an artist on setlist.fm, and driving directions shared from Google Maps.
          {theirs.length ? ` Your plugins read ${theirs.join(', ')} too.` : null}
        </p>
      )}
      {seen || card ? (
        <div className={f.found}>
          <PlaylistCover
            playlist={{ name, image_url: seen?.cover ?? null, cover_tiles: [], liked: false }}
            size="thumb"
          />
          <div className={f.foundText}>
            <div className={f.foundName}>{name}</div>
            <div className={f.dim}>
              {[
                seen ? null : card?.subtitle,
                songCount((seen ?? card!).count),
                sourceName(seen?.source) ? `from ${sourceName(seen?.source)}` : null,
                `on ${hostOf((seen ?? card!).origin)}`,
              ]
                .filter(Boolean)
                .join(' · ')}
            </div>
            {seen && card?.files ? (
              <fieldset className={f.ways} aria-label="What to do with it">
                {(
                  [
                    [false, 'Follow it', followWords],
                    [true, 'Copy its files here', COPIES],
                  ] as const
                ).map(([copies, words, does]) => (
                  <label key={words} className={f.claim}>
                    <input
                      type="radio"
                      name="what-to-do"
                      checked={copying === copies}
                      onChange={() => setCopying(copies)}
                    />
                    <span>
                      {words}
                      <small>{does}</small>
                    </span>
                  </label>
                ))}
              </fieldset>
            ) : (
              <p className={f.does}>{seen ? followWords : card?.files ? COPIES : NOT_HERE}</p>
            )}
            {ready && !copying ? (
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
            playlist={{
              name: follow.name,
              image_url: follow.cover ?? null,
              cover_tiles: [],
              liked: false,
            }}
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

export function FollowedPlaylists(props: { needle: string; onAdd: () => void }) {
  return (
    <>
      <LinkCopies />
      <Follows {...props} />
    </>
  );
}

function Follows({ needle, onAdd }: { needle: string; onAdd: () => void }) {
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
        date. A link with downloads can be copied into your library too.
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
