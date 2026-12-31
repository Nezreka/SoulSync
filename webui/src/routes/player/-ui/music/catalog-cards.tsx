/**
 * published playlists as cover cards, and the window one opens: who made it,
 * every song with the ones you have ticked, and what to do with it. mirror
 * keeps a copy here in step with theirs, copy makes it a playlist of your own,
 * follow plays one from their server. everything shown is another server's
 * say-so, rendered as plain text. a catalog follow never claims the link:
 * claiming stays in Add by link, where a person chooses it.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState } from 'react';

import { catalogEntryQuery, durationWords, type CatalogEntry } from '../../-lib/playlist-catalog';
import { copyPlaylist, createFollow, followHref } from '../../-lib/playlist-follows';
import { songCount } from '../../-lib/playlists';
import { CheckIcon } from '../icons';
import { PlayerLink } from '../kit';
import { notify, notifyError } from '../notice';
import { ReportSheet } from '../report-sheet';
import { Sheet } from '../sheet';
import sh from '../sheet.module.css';
import { useStage } from '../stage';
import f from './catalog.module.css';
import { PlaylistCover } from './playlist-cover';

/** what it is to you already, in a word */
function yoursWord(entry: CatalogEntry): string | null {
  if (entry.playlist_id) return 'Yours';
  if (entry.follow || entry.already_followed)
    return (entry.follow?.mode ?? entry.mode) === 'mirror' ? 'Mirrored' : 'Following';
  return entry.from_here ? 'From this server' : null;
}

const coverOf = (entry: CatalogEntry) => ({
  name: entry.name,
  image_url: entry.cover ?? null,
  cover_tiles: [],
  liked: false,
});

function Card({ entry, onOpen }: { entry: CatalogEntry; onOpen: () => void }) {
  const word = yoursWord(entry);
  const { artists = 0, artists_here: here = 0 } = entry;
  return (
    <button type="button" className={f.card} onClick={onOpen} data-nav>
      <span className={f.art}>
        <PlaylistCover playlist={coverOf(entry)} />
        {word ? (
          <span className={f.word}>
            <CheckIcon />
            {word}
          </span>
        ) : null}
      </span>
      <span className={f.cardName}>{entry.name}</span>
      <span className={f.cardSub}>
        {entry.owner_name ? `${entry.owner_name} · ` : ''}
        {songCount(entry.track_count)}
      </span>
      {artists && here ? (
        <span className={f.fit}>
          <span className={f.meter} aria-hidden="true">
            <span style={{ width: `${Math.round((here / artists) * 100)}%` }} />
          </span>
          {here === artists ? `All ${artists} artists` : `${here} of ${artists} artists`} here
        </span>
      ) : null}
    </button>
  );
}

const day = (seconds: number) =>
  new Date(seconds * 1000).toLocaleDateString(undefined, {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
  });

const WHAT = {
  mirror: 'A mirror changes when theirs does. A copy is yours to change.',
  stream: 'Follow it and it plays from their server. A copy plays from your library.',
} as const;

export function CatalogSheet({
  entry: first,
  onClose,
}: {
  entry: CatalogEntry;
  onClose: () => void;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const stage = useStage();
  const whole = useQuery(catalogEntryQuery(first.key));
  const [reporting, setReporting] = useState(false);
  const entry = whole.data?.entry ?? first;
  const have = whole.data?.have ?? null;
  const changed = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['player', 'playlist-follows'] }),
      queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] }),
      queryClient.invalidateQueries({ queryKey: ['player', 'playlist-catalog'] }),
      queryClient.invalidateQueries({ queryKey: ['player', 'social', 'view'] }),
    ]);
  const open = (href: string) => ({
    label: 'Open',
    run: () => void navigate({ to: href as '/player' }),
  });
  const follow = useMutation({
    mutationFn: () => createFollow(entry.share_url, false, true),
    onSuccess: async (made) => {
      const own = made.mode === 'mirror' && made.playlist_id;
      notify(
        own ? `${entry.name} is mirrored here now.` : `Following ${entry.name}.`,
        'info',
        open(own ? stage.playlist(made.playlist_id!, false) : stage.href(followHref(made))),
      );
      await changed();
    },
    onError: notifyError("Couldn't follow that playlist"),
  });
  const copy = useMutation({
    mutationFn: () => copyPlaylist(entry.share_url, true),
    onSuccess: async (made) => {
      notify(
        `${made.name} is a playlist of yours now.`,
        'info',
        open(stage.playlist(made.id, true)),
      );
      await changed();
    },
    onError: notifyError("Couldn't copy that playlist"),
  });
  const busy = follow.isPending || copy.isPending;
  const mirror = entry.mode !== 'stream';
  const followed = entry.follow ?? null;
  const taken = !!entry.playlist_id || !!followed || entry.already_followed || entry.from_here;
  const openHref = entry.playlist_id
    ? stage.playlist(entry.playlist_id, true)
    : followed
      ? followed.mode === 'mirror' && followed.playlist_id
        ? stage.playlist(followed.playlist_id, false)
        : stage.href(followHref(followed))
      : null;
  const got = have?.filter(Boolean).length ?? 0;
  const when = entry.updated_at ?? entry.published_at;
  const word = yoursWord(entry);
  const chips = [...(entry.genres ?? []), ...(entry.user_tags ?? [])];

  return (
    <Sheet
      title={entry.name}
      subtitle={
        [entry.owner_name && `by ${entry.owner_name}`, entry.server_name]
          .filter(Boolean)
          .join(' · ') || undefined
      }
      wide
      calm
      onClose={onClose}
      footer={
        <>
          {taken ? null : <p className={f.ways}>{WHAT[mirror ? 'mirror' : 'stream']}</p>}
          {entry.playlist_id ? null : (
            <button
              type="button"
              className={sh.btn}
              disabled={busy}
              onClick={() => copy.mutate()}
              data-nav
            >
              {copy.isPending ? 'Copying…' : 'Copy it'}
            </button>
          )}
          {openHref ? (
            <PlayerLink href={openHref} className={`${sh.btnPrimary} ${f.open}`} data-nav>
              Open
            </PlayerLink>
          ) : taken ? null : (
            <button
              type="button"
              className={sh.btnPrimary}
              disabled={busy}
              onClick={() => follow.mutate()}
              data-nav
            >
              {mirror
                ? follow.isPending
                  ? 'Mirroring…'
                  : 'Mirror it'
                : follow.isPending
                  ? 'Following…'
                  : 'Follow'}
            </button>
          )}
        </>
      }
    >
      <div className={f.top}>
        <PlaylistCover playlist={coverOf(entry)} size="hero" />
        <div className={f.facts}>
          <p className={f.count}>
            {songCount(entry.track_count)}
            {when ? <span> · updated {day(when)}</span> : null}
          </p>
          {have?.length ? (
            <div className={f.owned}>
              <span className={f.meter} aria-hidden="true">
                <span style={{ width: `${Math.round((got / have.length) * 100)}%` }} />
              </span>
              {got === have.length
                ? 'You have every song on it'
                : got
                  ? `You have ${got} of ${have.length}`
                  : 'None of these are in your library yet'}
            </div>
          ) : null}
          {entry.description ? <p className={f.desc}>{entry.description}</p> : null}
          {chips.length ? (
            <div className={f.tags}>
              {chips.map((x, i) => (
                <span key={`${i}:${x}`} className={f.tag}>
                  {x}
                </span>
              ))}
            </div>
          ) : null}
        </div>
      </div>
      {taken ? (
        <p className={f.mine}>
          {entry.playlist_id
            ? 'This one is yours: other people find it here and mirror or copy it.'
            : word === 'Mirrored'
              ? 'You have this one. It stays in step with theirs.'
              : word === 'Following'
                ? 'You follow this one. It plays from their server.'
                : 'Somebody else on this server shares this one.'}
        </p>
      ) : null}
      <ol className={f.tracks}>
        {entry.tracks.map((t, i) => (
          <li key={i} className={f.track} data-have={have?.[i] ? 'true' : undefined}>
            {have?.[i] ? (
              <span
                className={f.num}
                role="img"
                aria-label="In your library"
                title="In your library"
              >
                <CheckIcon />
              </span>
            ) : (
              <span className={f.num}>{i + 1}</span>
            )}
            <span className={f.trackText}>
              <span className={f.trackTitle}>{t.title}</span>
              <span className={f.trackSub}>
                {t.artist}
                {t.album ? ` · ${t.album}` : ''}
              </span>
            </span>
            {t.duration_ms ? <span className={f.dur}>{durationWords(t.duration_ms)}</span> : null}
          </li>
        ))}
      </ol>
      {entry.tracks.length < entry.track_count ? (
        <p className={f.rest} aria-busy={whole.isLoading || undefined}>
          {whole.isLoading
            ? 'Getting the other songs…'
            : whole.isError
              ? `${songCount(entry.track_count - entry.tracks.length)} more. Search again to see them.`
              : `${songCount(entry.track_count - entry.tracks.length)} more on their server.`}
        </p>
      ) : null}
      {entry.catalog_id && !entry.playlist_id && !entry.from_here ? (
        <button type="button" className={f.report} onClick={() => setReporting(true)} data-nav>
          Report this playlist
        </button>
      ) : null}
      {reporting ? (
        <ReportSheet
          about={{ kind: 'playlist', id: entry.catalog_id!, name: entry.name }}
          onClose={() => setReporting(false)}
        />
      ) : null}
    </Sheet>
  );
}

/** a grid of them. opens the window for the one that's picked */
export function CatalogCards({ entries }: { entries: CatalogEntry[] }) {
  const [open, setOpen] = useState<string | null>(null);
  const at = entries.find((x) => x.key === open);
  return (
    <>
      <div className={f.grid}>
        {entries.map((x) => (
          <Card key={x.key} entry={x} onOpen={() => setOpen(x.key)} />
        ))}
      </div>
      {at ? <CatalogSheet entry={at} onClose={() => setOpen(null)} /> : null}
    </>
  );
}
