/** which playlist to share: yours and the ones you mirror, found by name */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { songCount, sourceName } from '../player/-lib/playlists';
import { playlistsQuery, type PlaylistSummary } from '../player/-player.api';
import { SearchIcon } from '../player/-ui/icons';
import { PlaylistCover } from '../player/-ui/music/playlist-cover';
import { openShareLink } from '../player/-ui/share-link';
import { Sheet } from '../player/-ui/sheet';
import s from './-social-page.module.css';

/** the owner's to share: not one another profile here shared with you, or
 *  another server's that you follow */
const mine = (p: PlaylistSummary) =>
  !p.liked && (p.role ?? 'owner') === 'owner' && p.source !== 'shared';

export function PickPlaylist({ onClose }: { onClose: () => void }) {
  const lists = useQuery(playlistsQuery());
  const [find, setFind] = useState('');
  const needle = find.trim().toLowerCase();
  const all = [...(lists.data?.yours ?? []), ...(lists.data?.mirrored ?? [])]
    .filter(mine)
    .sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''));
  const shown = all.filter((p) => p.name.toLowerCase().includes(needle));
  return (
    <Sheet
      title="Share a playlist"
      subtitle="Its link shows the songs. You can put it in the public catalog too."
      onClose={onClose}
    >
      <label className={s.find}>
        <SearchIcon />
        <input
          type="search"
          value={find}
          placeholder="Find a playlist"
          aria-label="Find a playlist"
          onChange={(e) => setFind(e.target.value)}
        />
      </label>
      <ul className={s.picks}>
        {shown.map((p) => (
          <li key={p.id}>
            <button
              type="button"
              className={s.pick}
              onClick={() => {
                onClose();
                openShareLink({
                  kind: 'playlist',
                  id: String(p.id),
                  title: p.name,
                  subtitle: songCount(p.track_count),
                  artwork: p.image_url ?? null,
                });
              }}
            >
              <PlaylistCover playlist={p} size="thumb" />
              <span className={s.followText}>
                <span className={s.followName}>{p.name}</span>
                <span className={s.followSub}>
                  {[songCount(p.track_count), p.kind === 'mirrored' ? sourceName(p.source) : null]
                    .filter(Boolean)
                    .join(' · ')}
                </span>
              </span>
            </button>
          </li>
        ))}
      </ul>
      {lists.isLoading ? null : shown.length ? null : (
        <p className={s.none}>
          {all.length ? 'Nothing by that name.' : 'You have no playlists to share yet.'}
        </p>
      )}
    </Sheet>
  );
}
