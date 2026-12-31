/** what a setlist, a drive or a plugin's link would make, before it's a playlist */

import { useQuery } from '@tanstack/react-query';

import { runtime } from '../../-lib/format';
import { linkKind, readLook, type LinkLook } from '../../-lib/playlist-from-link';
import { songCount } from '../../-lib/playlists';
import f from './followed-playlists.module.css';

/** the look as it goes: asked about every second until it's done */
export function useLook(started: LinkLook | null) {
  const { data, error } = useQuery({
    queryKey: ['player', 'playlist-from-link', started?.id],
    queryFn: () => readLook(started!.id),
    enabled: started !== null,
    initialData: started ?? undefined,
    refetchInterval: (q) => (q.state.data?.state === 'working' && !q.state.error ? 1000 : false),
    refetchOnWindowFocus: false,
    retry: 2,
  });
  return { look: started ? (data ?? started) : null, lost: error };
}

const BEFORE = {
  setlist:
    'A show becomes a playlist in the order they played it. An artist’s page becomes everything they play on their current tour.',
  trip: 'You get a playlist as long as the drive, with artists from the towns on the way. OpenStreetMap works out the route, so it sees where you start and end. SoulSync doesn’t keep the link.',
};

/** said while the link is only typed in */
export function BeforeLook({ url, reader }: { url: string; reader?: string }) {
  const kind = linkKind(url);
  const said = kind
    ? BEFORE[kind]
    : reader
      ? `${reader} reads this link. You get a playlist.`
      : null;
  return said ? <p className={f.does}>{said}</p> : null;
}

export function LookResult({ look }: { look: LinkLook }) {
  if (look.state === 'working')
    return (
      <div className={f.found} role="status">
        <div className={`${f.foundText} ${f.working}`}>{look.step}…</div>
      </div>
    );
  const found = look.found;
  if (!found) return null;
  return (
    <div className={`${f.found} ${f.look}`}>
      <div className={f.foundText}>
        <div className={f.foundName}>{found.name}</div>
        <div className={f.dim}>
          {[songCount(found.count), found.duration_ms ? runtime(found.duration_ms / 1000) : null]
            .filter(Boolean)
            .join(' · ')}
        </div>
        {found.about ? <p className={f.does}>{found.about}</p> : null}
        {found.refreshes ? (
          <p className={f.does}>
            It’s read again when your playlists refresh, so songs added later turn up here.
          </p>
        ) : null}
      </div>
      <ol className={f.songs} aria-label="Songs">
        {found.songs.map((x, i) => (
          <li key={`${i}-${x.title}`}>
            <span className={f.songName}>{x.title}</span>
            <span className={f.dim}>{[x.artist, x.why].filter(Boolean).join(' · ')}</span>
          </li>
        ))}
        {found.count > found.songs.length ? (
          <li className={f.dim}>and {found.count - found.songs.length} more</li>
        ) : null}
      </ol>
    </div>
  );
}
