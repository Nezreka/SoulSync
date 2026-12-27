/**
 * playlists followed on someone else's server. add one by pasting its
 * share link: the other server describes it first, nothing is followed
 * until it's confirmed here. a mirror follow keeps a copy on this server,
 * synced from theirs; a stream follow keeps nothing and plays from there.
 * playing a stream follow here is a plain relay through this server, not
 * the player engine: it starts and stops, and that's the whole of it.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useRef, useState } from 'react';

import { refusalText } from '@/app/api-client';
import { appURL } from '@/platform/url-base';

import {
  createFollow,
  followTracks,
  playlistFollowsQuery,
  previewFollow,
  removeFollow,
  syncFollow,
  type FollowPreview,
  type PlaylistFollow,
} from '../../-lib/playlist-follows';
import { songCount } from '../../-lib/playlists';
import { PauseIcon, PlayIcon } from '../icons';
import { Empty, PlayerLink } from '../kit';
import { notify, notifyError } from '../notice';
import { Sheet } from '../sheet';
import sh from '../sheet.module.css';
import f from './shared-follows.module.css';

const hostOf = (origin: string) => origin.replace(/^https?:\/\//, '').replace(/\/$/, '');

const modeWords = (follow: PlaylistFollow) =>
  follow.mode === 'mirror'
    ? `A copy lives here · ${songCount(follow.track_count)} · from ${hostOf(follow.origin)}`
    : `Plays from ${hostOf(follow.origin)} · ${songCount(follow.track_count)}`;

/** paste a link, see what it is, then follow it */
export function AddByLink({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [url, setUrl] = useState('');
  const [preview, setPreview] = useState<FollowPreview | null>(null);
  const [claim, setClaim] = useState(false);
  const [busy, setBusy] = useState<'look' | 'follow' | null>(null);
  const [error, setError] = useState<string | null>(null);

  const look = async () => {
    if (!url.trim()) return;
    setBusy('look');
    setError(null);
    try {
      const seen = await previewFollow(url.trim());
      setPreview(seen);
      // a claim guards a door worth guarding: one that plays. a list
      // anyone may read gains nothing from it, so it starts off there
      setClaim(seen.mode === 'stream');
    } catch (e) {
      setPreview(null);
      setError(await refusalText(e, "That link didn't answer. Check it and try again."));
    } finally {
      setBusy(null);
    }
  };
  const follow = async () => {
    setBusy('follow');
    setError(null);
    try {
      await createFollow(url.trim(), claim);
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['player', 'playlist-follows'] }),
        queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
      ]);
      onClose();
    } catch (e) {
      setError(await refusalText(e, "Couldn't follow that link."));
      setBusy(null);
    }
  };
  return (
    <Sheet
      title="Follow a playlist"
      subtitle="Paste a playlist link from another SoulSync server."
      onClose={onClose}
      footer={
        <>
          <button type="button" className={sh.btn} onClick={onClose} data-nav>
            Cancel
          </button>
          {preview ? (
            <button
              type="button"
              className={sh.btnPrimary}
              disabled={busy !== null}
              onClick={() => void follow()}
              data-nav
            >
              {busy === 'follow' ? 'Following…' : 'Follow it'}
            </button>
          ) : (
            <button
              type="button"
              className={sh.btnPrimary}
              disabled={!url.trim() || busy !== null}
              onClick={() => void look()}
              data-nav
            >
              {busy === 'look' ? 'Asking…' : 'Look it up'}
            </button>
          )}
        </>
      }
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void (preview ? follow() : look());
        }}
      >
        <label className={sh.field}>
          Playlist link
          <input
            className={sh.input}
            value={url}
            placeholder="https://their-server.example/share/…"
            onChange={(e) => {
              setUrl(e.target.value);
              setPreview(null);
            }}
          />
        </label>
        {error ? <p className={sh.error}>{error}</p> : null}
      </form>
      {preview ? (
        <div className={f.preview}>
          <div className={f.previewName}>{preview.name}</div>
          <div className={f.previewAbout}>
            {preview.mode === 'mirror'
              ? `A copy will live here · ${songCount(preview.count)}`
              : `Songs will play from their server · ${songCount(preview.count)}`}
            {preview.source ? ` · a ${preview.source} playlist there` : ''}
            <br />
            From {hostOf(preview.origin)}
            {preview.origin_fingerprint ? ` · server ${preview.origin_fingerprint}` : ''}
          </div>
          <label className={f.claim}>
            <input type="checkbox" checked={claim} onChange={(e) => setClaim(e.target.checked)} />
            <span>
              Claim this link for this server
              <small>
                Its list then answers only this server's signed asks. The page itself stays open to
                anyone with the link.
              </small>
            </span>
          </label>
        </div>
      ) : null}
    </Sheet>
  );
}

/** a stream follow's songs, read live, played through this server */
function StreamTracks({ follow }: { follow: PlaylistFollow }) {
  const tracks = useQuery({
    queryKey: ['player', 'playlist-follows', follow.id, 'tracks'],
    queryFn: () => followTracks(follow.id),
  });
  const audio = useRef<HTMLAudioElement>(null);
  const [playing, setPlaying] = useState<number | null>(null);
  useEffect(
    () => () => {
      audio.current?.pause();
    },
    [],
  );
  if (tracks.isLoading) return <p className={f.about}>Asking their server…</p>;
  if (tracks.isError || !tracks.data)
    return <p className={f.about}>Their server didn't answer just now.</p>;
  const toggle = (at: number) => {
    const el = audio.current;
    if (!el) return;
    if (playing === at) {
      el.pause();
      setPlaying(null);
      return;
    }
    el.src = appURL(`/api/playlist-follows/${follow.id}/play/${at}`);
    void el.play().catch(() => setPlaying(null));
    setPlaying(at);
  };
  return (
    <div className={f.tracks}>
      <audio ref={audio} onEnded={() => setPlaying(null)} preload="none" />
      {tracks.data.tracks.map((t, i) => (
        <div key={i} className={f.track}>
          <button
            type="button"
            className={f.trackPlay}
            aria-label={`${playing === i ? 'Pause' : 'Play'} ${t.title}`}
            onClick={() => toggle(i)}
            data-nav
          >
            {playing === i ? <PauseIcon /> : <PlayIcon />}
          </button>
          <span className={f.trackText}>
            <span className={f.trackTitle}>{t.title}</span>
            <span className={f.trackSub}>
              {t.artist}
              {t.album ? ` · ${t.album}` : ''}
            </span>
          </span>
        </div>
      ))}
    </div>
  );
}

function FollowRow({ follow }: { follow: PlaylistFollow }) {
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['player', 'playlist-follows'] }),
      queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
    ]);
  const sync = useMutation({
    mutationFn: () => syncFollow(follow.id),
    onSuccess: async (r) => {
      await refresh();
      if (r.gone) notify('That link has ended, so the follow is over. Its copy here stays.');
    },
    onError: notifyError("Couldn't check that playlist"),
  });
  const unfollow = useMutation({
    mutationFn: () => removeFollow(follow.id),
    onSuccess: () => void refresh(),
    onError: notifyError("Couldn't stop following that playlist"),
  });
  return (
    <div className={f.row}>
      <div className={f.head}>
        <span className={f.name}>{follow.name}</span>
        <span className={f.about}>
          {modeWords(follow)}
          {follow.claimed ? ' · this server holds its claim' : ''}
          {follow.state === 'unreachable' ? (
            <>
              {' · '}
              <span className={f.warn}>can't reach that server right now</span>
            </>
          ) : (
            ''
          )}
        </span>
        <span className={f.actions}>
          {follow.mode === 'mirror' && follow.playlist_id ? (
            <PlayerLink
              href={`/player/music/playlist/${follow.playlist_id}`}
              className={f.act}
              data-nav
            >
              Open
            </PlayerLink>
          ) : null}
          {follow.mode === 'stream' ? (
            <button type="button" className={f.act} onClick={() => setOpen((o) => !o)} data-nav>
              {open ? 'Hide songs' : 'Show songs'}
            </button>
          ) : null}
          <button
            type="button"
            className={f.act}
            disabled={sync.isPending}
            onClick={() => sync.mutate()}
            data-nav
          >
            {sync.isPending ? 'Checking…' : 'Sync now'}
          </button>
          <button
            type="button"
            className={f.act}
            disabled={unfollow.isPending}
            onClick={() => unfollow.mutate()}
            data-nav
          >
            Unfollow
          </button>
        </span>
      </div>
      {follow.mode === 'stream' && open ? <StreamTracks follow={follow} /> : null}
    </div>
  );
}

/** the shared tab: every follow, with room to add another */
export function SharedFollows({ needle, onAdd }: { needle: string; onAdd: () => void }) {
  const follows = useQuery(playlistFollowsQuery);
  if (follows.isLoading) return <div style={{ height: '30vh' }} aria-busy="true" />;
  if (follows.isError)
    return <Empty title="Couldn't load your follows">Try again in a moment.</Empty>;
  const shown = (follows.data ?? []).filter((x) => x.name.toLowerCase().includes(needle));
  if (!shown.length)
    return (
      <Empty title={needle ? 'Nothing by that name' : 'No follows yet'}>
        {needle ? (
          'Try part of its name.'
        ) : (
          <>
            Follow a playlist on someone else's SoulSync server and it lives here.{' '}
            <button type="button" onClick={onAdd} data-nav>
              Add by link
            </button>
          </>
        )}
      </Empty>
    );
  return (
    <div className={f.list}>
      {shown.map((x) => (
        <FollowRow key={x.id} follow={x} />
      ))}
    </div>
  );
}
