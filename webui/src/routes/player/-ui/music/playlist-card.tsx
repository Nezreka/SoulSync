/** a playlist on a shelf: its cover, its name, how many songs, a play button,
 *  and pinning it from ⋯, a right click or a long press */

import { PinIcon, PinMark, type ShelfDragProps } from '@/features/playlists/shelf-drag';
import { currentPlace } from '@/platform/place';

import type { PlaylistSummary } from '../../-player.api';

import { songCount, sourceName } from '../../-lib/playlists';
import { MoreButton, openContextMenu, type ContextMenuTarget } from '../context-menu';
import { BackIcon, ChevronIcon, FolderIcon } from '../icons';
import { CardPlay, PlayerLink, styles as k } from '../kit';
import { longPress } from '../long-press';
import { notify } from '../notice';
import { usePlayCard } from '../playback/play-card';
import { PlaylistCover } from './playlist-cover';
import { putInFolder } from './playlist-folders';
import { usePlaylistOrder } from './playlist-order';

export function PlaylistCard({
  playlist,
  drag,
  onEarlier,
  onLater,
}: {
  playlist: PlaylistSummary;
  /** in your order: the card is dragged to its place */
  drag?: ShelfDragProps;
  /** the same without dragging, from its menu */
  onEarlier?: () => void;
  onLater?: () => void;
}) {
  const order = usePlaylistOrder();
  const play = usePlayCard();
  const from = sourceName(playlist.source);
  const sub = [from, songCount(playlist.track_count)].filter(Boolean).join(' · ');
  const href = `/player/music/playlist/${playlist.id}`;
  const target = (): Omit<ContextMenuTarget, 'x' | 'y'> => ({
    kind: 'other',
    kindLabel: 'Playlist',
    title: playlist.name,
    subtitle: sub,
    href,
    onPlay: playlist.track_count
      ? () => {
          void play({ kind: 'playlist', id: playlist.id })
            .catch(() => false)
            .then((ok) => {
              if (!ok) notify('Nothing here you can play');
            });
        }
      : undefined,
    extraActions: [
      // liked songs always leads
      ...(playlist.liked
        ? []
        : [
            {
              label: playlist.pinned ? 'Unpin' : 'Pin to the top',
              icon: <PinIcon on={Boolean(playlist.pinned)} />,
              onSelect: () => void order.pin(playlist),
            },
            ...(currentPlace()
              ? []
              : [
                  {
                    label: playlist.folder_id ? 'Move to another folder' : 'Put in a folder',
                    icon: <FolderIcon />,
                    onSelect: () => putInFolder(playlist),
                  },
                ]),
          ]),
      ...(onEarlier ? [{ label: 'Move earlier', icon: <BackIcon />, onSelect: onEarlier }] : []),
      ...(onLater ? [{ label: 'Move later', icon: <ChevronIcon />, onSelect: onLater }] : []),
    ],
  });
  const openMenu = (at: { clientX: number; clientY: number }) =>
    openContextMenu({ ...target(), x: at.clientX, y: at.clientY });
  return (
    <div
      {...longPress(openMenu)}
      {...drag}
      className={drag?.className ? `${k.cardWrap} ${drag.className}` : k.cardWrap}
      data-shape="square"
      onContextMenu={(e) => {
        e.preventDefault();
        openMenu(e);
      }}
    >
      <PlayerLink href={href} className={k.card} data-nav>
        <div className={k.art}>
          <PlaylistCover playlist={playlist} />
        </div>
        <div className={k.cardText}>
          <div className={k.cardTitle} title={playlist.name}>
            {playlist.pinned ? <PinMark /> : null}
            {playlist.name}
          </div>
          <div className={k.cardSub}>{sub}</div>
        </div>
      </PlayerLink>
      {playlist.track_count ? (
        <div className={k.cardPlaySlot}>
          <CardPlay target={{ kind: 'playlist', id: playlist.id }} title={playlist.name} />
        </div>
      ) : null}
      <MoreButton className={k.cardMenuBtn} label={playlist.name} target={target} />
    </div>
  );
}
