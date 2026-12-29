/**
 * playlists: everything you listen to as a list. up top, the ones you go
 * back to (liked songs first) and flow. then yours, what soulsync made for
 * you (daily mixes, moods, fresh tape, hidden gems…), the ones mirrored from
 * spotify, deezer and the rest, and listenbrainz. filter by kind, find one by
 * name, sort yours and the mirrored ones or drag them into your own order,
 * pin the ones you want on top, put them in folders. make a new one right here.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useMemo, useState } from 'react';

import {
  folderEdits,
  folderOf,
  pathTo,
  withInner,
  type PlaylistFolder,
} from '@/features/playlists/folders';
import { inOwnOrder, isArranged, pinsFirst, stepped } from '@/features/playlists/own-order';
import { carried, useShelfDrag } from '@/features/playlists/shelf-drag';
import { currentPlace } from '@/platform/place';

import type { DiscoverCard as Card, DiscoverSection, PlaylistSummary } from '../-player.api';

import { songCount, sourceName } from '../-lib/playlists';
import { discoverPlaylistsQuery, playlistEdits, playlistsQuery } from '../-player.api';
import { MoreButton } from '../-ui/context-menu';
import { FolderIcon, LinkIcon, PlusIcon, SearchIcon } from '../-ui/icons';
import { CardPlay, Empty, PageTitle, PlayerLink, Rail, styles as s } from '../-ui/kit';
import { CatalogSearch } from '../-ui/music/catalog-search';
import { DiscoverCard, discoverHref } from '../-ui/music/discover-card';
import { AddByLink, FollowedPlaylists } from '../-ui/music/followed-playlists';
import m from '../-ui/music/music.module.css';
import { PlaylistCard } from '../-ui/music/playlist-card';
import { PlaylistCover } from '../-ui/music/playlist-cover';
import { FolderCard, folderActions, newFolder, useFolderDrop } from '../-ui/music/playlist-folders';
import f from '../-ui/music/playlist-folders.module.css';
import { usePlaylistOrder } from '../-ui/music/playlist-order';
import { NotPartOfProfile } from '../-ui/not-part';
import { useSections } from '../-ui/sections';
import { Sheet } from '../-ui/sheet';
import sh from '../-ui/sheet.module.css';

/** all, yours, mirrored, or one of the server's own shelves by its id */
type Kind = string;
type Sort = 'own' | 'recent' | 'name' | 'size';

export const Route = createFileRoute('/player/music/playlists')({
  component: PlaylistsPage,
  validateSearch: (search: Record<string, unknown>): { kind?: Kind; folder?: number } => {
    const { kind } = search;
    const folder = Number(search.folder);
    if (Number.isInteger(folder) && folder > 0) return { folder };
    return typeof kind === 'string' && /^[a-z-]{1,30}$/.test(kind) && kind !== 'all'
      ? { kind }
      : {};
  },
});

function sorted(list: readonly PlaylistSummary[], sort: Sort) {
  const out = [...list];
  if (sort === 'name') out.sort((a, b) => a.name.localeCompare(b.name));
  else if (sort === 'size') out.sort((a, b) => b.track_count - a.track_count);
  else out.sort((a, b) => (b.updated_at ?? '').localeCompare(a.updated_at ?? ''));
  // liked songs and the pinned ones lead every sort
  return sort === 'own' ? inOwnOrder(out) : pinsFirst(out);
}

/** one of the ones you go back to: a small tile, play on hover */
function Shortcut({ playlist }: { playlist: PlaylistSummary }) {
  return (
    <div className={m.shortcut} data-liked={playlist.liked ? 'true' : undefined}>
      <PlayerLink
        href={`/player/music/playlist/${playlist.id}`}
        className={m.shortcutLink}
        data-nav
      >
        <span className={m.shortcutArt}>
          <PlaylistCover playlist={playlist} size="thumb" />
        </span>
        <span className={m.shortcutText}>
          <span className={m.shortcutName}>{playlist.name}</span>
          <span className={m.shortcutSub}>{songCount(playlist.track_count)}</span>
        </span>
      </PlayerLink>
      {playlist.track_count ? (
        <span className={m.shortcutPlay}>
          <CardPlay target={{ kind: 'playlist', id: playlist.id }} title={playlist.name} />
        </span>
      ) : null}
    </div>
  );
}

/** flow, up top: your songs, nonstop */
function FlowBanner({ card }: { card: Card }) {
  return (
    <div className={m.flow}>
      <div className={m.flowArt} aria-hidden="true">
        {card.cover_tiles.slice(0, 4).map((t) => (
          <img key={t} src={t} alt="" loading="lazy" />
        ))}
      </div>
      <PlayerLink href={discoverHref(card.key)} className={m.flowText} data-nav>
        <span className={m.flowKicker}>Made for you</span>
        <span className={m.flowName}>{card.name}</span>
        <span className={m.flowBlurb}>{card.blurb}</span>
      </PlayerLink>
      <span className={m.flowPlay}>
        <CardPlay target={{ kind: 'discover', key: card.key }} title={card.name} />
      </span>
    </div>
  );
}

/** the new-playlist dialog: a name (and a description if you like) */
export function NewPlaylist({
  onClose,
  folder = null,
}: {
  onClose: () => void;
  /** made while a folder is open: it goes in there */
  folder?: PlaylistFolder | null;
}) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const [name, setName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const make = async () => {
    if (!name.trim()) return;
    setBusy(true);
    setError(null);
    try {
      const { id } = await playlistEdits.create(name.trim());
      // it's made either way: one that didn't get in is on the shelf
      if (folder) await folderEdits.put(id, folder.id).catch(() => {});
      await queryClient.invalidateQueries({ queryKey: ['player', 'playlists'] });
      onClose();
      void navigate({
        to: '/player/music/playlist/$playlistId',
        params: { playlistId: String(id) },
      });
    } catch {
      setError("Couldn't make that playlist. Try another name.");
      setBusy(false);
    }
  };
  return (
    <Sheet
      title="New playlist"
      subtitle="Add songs from any album, the queue or what's playing."
      onClose={onClose}
      footer={
        <>
          <button type="button" className={sh.btn} onClick={onClose} data-nav>
            Cancel
          </button>
          <button
            type="button"
            className={sh.btnPrimary}
            disabled={!name.trim() || busy}
            onClick={() => void make()}
            data-nav
          >
            {busy ? 'Making…' : 'Make it'}
          </button>
        </>
      }
    >
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void make();
        }}
      >
        <label className={sh.field}>
          Name
          <input
            className={sh.input}
            value={name}
            maxLength={120}
            placeholder="Late night drive"
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        {error ? <p className={sh.error}>{error}</p> : null}
      </form>
    </Sheet>
  );
}

/** the way back from a folder. a playlist dropped on a step goes there */
function Crumb({ folder }: { folder: PlaylistFolder | null }) {
  const drop = useFolderDrop(folder);
  return (
    <span {...drop} className={f.step}>
      <PlayerLink
        href={`/player/music/playlists${folder ? `?folder=${folder.id}` : ''}`}
        className={f.crumb}
        data-nav
      >
        {folder?.name ?? 'Playlists'}
      </PlayerLink>
    </span>
  );
}

function PlaylistsPage() {
  const sections = useSections();
  const navigate = useNavigate();
  const { kind: asked = 'all', folder: inside } = Route.useSearch();
  const lists = useQuery({ ...playlistsQuery(), enabled: sections.music });
  const discover = useQuery({ ...discoverPlaylistsQuery(), enabled: sections.music });
  const [making, setMaking] = useState(false);
  const [adding, setAdding] = useState(false);
  const [find, setFind] = useState('');
  // until one is picked, a list opens in your order if you made one
  const [picked, setSort] = useState<Sort | null>(null);
  const order = usePlaylistOrder();
  const setKind = (next: Kind) =>
    void navigate({
      to: '/player/music/playlists',
      search: next === 'all' ? {} : { kind: next },
      replace: true,
    });

  const folders = lists.data?.folders ?? [];
  // one that was deleted (another tab, an old link) opens the shelf
  const open = folders.find((x) => x.id === inside) ?? null;
  const kind = open ? 'folder' : asked;
  const needle = find.trim().toLowerCase();
  const hit = (name: string, also = '') =>
    !needle || name.toLowerCase().includes(needle) || also.toLowerCase().includes(needle);

  // a smart one is yours too: you wrote its rules
  const [yours, mirrored] = useMemo(
    () =>
      [
        [...(lists.data?.yours ?? []), ...(lists.data?.mirrored ?? []).filter((p) => p.smart)],
        (lists.data?.mirrored ?? []).filter((p) => !p.smart),
      ].map((list) => sorted(list, picked ?? (isArranged(list) ? 'own' : 'recent'))),
    [lists.data, picked],
  );
  const groups = discover.data ?? [];
  const flow = groups.flatMap((g) => g.playlists).find((c) => c.key === 'flow');
  // the ones you go back to: liked songs, what you pinned, then the last ones touched
  const shortcuts = useMemo(
    () =>
      sorted([...(lists.data?.yours ?? []), ...(lists.data?.mirrored ?? [])], 'recent').slice(0, 6),
    [lists.data],
  );
  // what stands here: a folder's own, or what's in none. a search looks everywhere
  const here = (list: PlaylistSummary[]) =>
    needle ? list : list.filter((p) => (folderOf(p, folders)?.id ?? null) === (open?.id ?? null));
  const both = open
    ? sorted(
        [...yours, ...mirrored],
        picked ?? (isArranged(here([...yours, ...mirrored])) ? 'own' : 'recent'),
      )
    : [];
  const listed = open
    ? here(both)
    : kind === 'yours'
      ? here(yours)
      : kind === 'mirrored'
        ? here(mirrored)
        : null;
  const arranged = !!listed && isArranged(listed);
  const sort = picked ?? (arranged ? 'own' : 'recent');
  // a place in a list that's searched or sorted some other way would be a guess
  const ordering = listed && sort === 'own' && !needle && listed.length > 1 ? listed : null;
  const dragOf = useShelfDrag(ordering, (ids) => void order.save(ids));

  if (!sections.music) return <NotPartOfProfile what="Music" single />;

  const yoursShown = here(yours).filter((p) => hit(p.name, p.description ?? ''));
  const mirroredShown = here(mirrored).filter((p) => hit(p.name, sourceName(p.source) ?? ''));
  const every = [...yours, ...mirrored];
  const mine = !currentPlace();
  /** the folders that stand here: under mirrored, only ones with something mirrored in them */
  const foldersHere = folders.filter((x) => {
    if (needle ? !hit(x.name) : x.parent_id !== (open?.id ?? null)) return false;
    if (kind !== 'mirrored') return true;
    const ids = withInner(folders, x.id);
    return mirrored.some((p) => p.folder_id != null && ids.has(p.folder_id));
  });
  // flow has the banner up top on the overview; everywhere else it's a card
  const discoverShown = (id: DiscoverSection) =>
    (groups.find((g) => g.id === id)?.playlists ?? []).filter(
      (c) => !(c.key === 'flow' && kind === 'all' && !needle) && hit(c.name, c.blurb),
    );
  // the server's shelves in its order, listenbrainz's own after the mirrored ones
  const shelves = groups.filter((g) => g.playlists.length);
  const [lastShelf, firstShelves] = [
    shelves.filter((g) => g.id === 'listenbrainz'),
    shelves.filter((g) => g.id !== 'listenbrainz'),
  ];
  const kinds: { id: Kind; label: string }[] = [
    { id: 'all', label: 'All' },
    { id: 'yours', label: 'Yours' },
    ...firstShelves,
    ...(mirrored.length ? [{ id: 'mirrored', label: 'Mirrored' }] : []),
    { id: 'shared', label: 'Shared' },
    { id: 'catalog', label: 'Catalog' },
    ...lastShelf,
  ];
  const discoverRails = (list: typeof shelves) =>
    list.map((g) => {
      const cards = discoverShown(g.id);
      return cards.length ? (
        <Rail key={g.id} title={g.label}>
          {cards.map((c) => (
            <DiscoverCard key={c.key} card={c} />
          ))}
        </Rail>
      ) : null;
    });

  const discoverGrid = (id: DiscoverSection) => {
    const cards = discoverShown(id);
    return cards.length ? (
      <div className={s.grid} data-shape="square">
        {cards.map((c) => (
          <DiscoverCard key={c.key} card={c} />
        ))}
      </div>
    ) : (
      <Empty title="Nothing here">
        {needle ? 'Nothing by that name.' : 'SoulSync makes these as it learns what you like.'}
      </Empty>
    );
  };
  const grid = (list: PlaylistSummary[], withFolders = true) => (
    <div className={s.grid} data-shape="square">
      {withFolders
        ? foldersHere.map((x) => (
            <FolderCard key={`f${x.id}`} folder={x} folders={folders} playlists={every} />
          ))
        : null}
      {list.map((p) => {
        const step = (by: -1 | 1) => {
          const ids = ordering && !p.liked ? stepped(ordering, p.id, by) : null;
          return ids ? () => void order.save(ids) : undefined;
        };
        return (
          <PlaylistCard
            key={p.id}
            playlist={p}
            drag={ordering ? dragOf(p) : folders.length && mine ? carried(p) : undefined}
            onEarlier={step(-1)}
            onLater={step(1)}
          />
        );
      })}
    </div>
  );
  const yoursGrid = (list: PlaylistSummary[]) =>
    list.length || foldersHere.length ? (
      grid(list)
    ) : needle ? (
      <Empty title="Nothing by that name">Try part of its name.</Empty>
    ) : (
      <Empty title="No playlists yet">
        Make one here, or add a song to a playlist from any album or the queue.
      </Empty>
    );

  return (
    <>
      <div className={s.toolbar}>
        {open ? (
          <div>
            <nav className={f.crumbs} aria-label="Folders">
              <Crumb folder={null} />
              {pathTo(folders, open.id)
                .slice(0, -1)
                .map((x) => (
                  <Crumb key={x.id} folder={x} />
                ))}
            </nav>
            <PageTitle>{open.name}</PageTitle>
          </div>
        ) : (
          <PageTitle>Playlists</PageTitle>
        )}
        <div className={`${m.plTools} ${f.tools}`}>
          <label className={m.plFind}>
            <SearchIcon />
            <input
              type="search"
              value={find}
              placeholder="Find a playlist"
              aria-label="Find a playlist by name"
              onChange={(e) => setFind(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setFind('');
              }}
            />
          </label>
          {open && mine ? (
            <MoreButton
              className={s.btn}
              label={open.name}
              target={() => ({
                kind: 'other',
                kindLabel: 'Folder',
                title: open.name,
                page: true,
                extraActions: folderActions(open),
              })}
            />
          ) : null}
          {mine && (open || ['all', 'yours', 'mirrored'].includes(kind)) ? (
            <button
              type="button"
              className={`${s.btn} ${f.newFolder}`}
              aria-label="New folder"
              onClick={() => newFolder(open?.id ?? null)}
              data-nav
            >
              <FolderIcon />
              <span>New folder</span>
            </button>
          ) : null}
          {mine && !open && kind !== 'shared' ? (
            <button
              type="button"
              className={`${s.btn} ${f.newFolder}`}
              aria-label="Add by link"
              onClick={() => setAdding(true)}
              data-nav
            >
              <LinkIcon />
              <span>Add by link</span>
            </button>
          ) : null}
          {kind === 'shared' ? (
            <button type="button" className={s.btnPrimary} onClick={() => setAdding(true)} data-nav>
              <LinkIcon />
              Add by link
            </button>
          ) : (
            <button type="button" className={s.btnPrimary} onClick={() => setMaking(true)} data-nav>
              <PlusIcon />
              New playlist
            </button>
          )}
        </div>
      </div>

      {lists.isLoading ? (
        <div className={s.skeleton} style={{ height: '40vh' }} />
      ) : lists.isError ? (
        <Empty title="Couldn't load your playlists">Try again in a moment.</Empty>
      ) : (
        <>
          {kind === 'all' && !needle && (shortcuts.length || flow) ? (
            <div className={m.top}>
              {shortcuts.length ? (
                <div className={m.shortcuts} aria-label="Jump back in">
                  {shortcuts.map((p) => (
                    <Shortcut key={p.id} playlist={p} />
                  ))}
                </div>
              ) : null}
              {flow ? <FlowBanner card={flow} /> : null}
            </div>
          ) : null}

          <div
            className={kind === 'all' ? s.chips : `${s.chips} ${m.plKinds}`}
            role="tablist"
            aria-label="Kinds of playlist"
          >
            {(open ? [] : kinds).map((x) => (
              <button
                key={x.id}
                type="button"
                role="tab"
                className={s.filterChip}
                aria-selected={kind === x.id}
                onClick={() => setKind(x.id)}
                data-nav
              >
                {x.label}
              </button>
            ))}
            {listed ? (
              <label className={m.plSort}>
                <span>Sort</span>
                <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}>
                  <option value="recent">Recent</option>
                  <option value="name">A to Z</option>
                  <option value="size">Most songs</option>
                  <option value="own">Your order</option>
                </select>
              </label>
            ) : null}
          </div>
          {ordering ? (
            <p className={m.plOrder}>
              Drag playlists into the order you want, or move them from ⋯
              {arranged ? (
                <button
                  type="button"
                  onClick={() =>
                    void order.reset(ordering.map((p) => p.id)).then(() => setSort(null))
                  }
                  data-nav
                >
                  Reset
                </button>
              ) : null}
            </p>
          ) : null}

          {open ? (
            listed?.length || foldersHere.length ? (
              grid((listed ?? []).filter((p) => hit(p.name, p.description ?? '')))
            ) : (
              <Empty title="This folder is empty">
                Drag a playlist onto it, or use ⋯ on any playlist and pick this folder.
              </Empty>
            )
          ) : kind === 'all' ? (
            <>
              <section className={s.rail} aria-label="Your playlists">
                <div className={s.railHead}>
                  <h2 className={s.sectionTitle}>Your playlists</h2>
                  {yoursShown.length > 12 ? (
                    <button type="button" className={s.railMore} onClick={() => setKind('yours')}>
                      All {yoursShown.length}
                    </button>
                  ) : null}
                </div>
                {yoursGrid(yoursShown.slice(0, 12))}
              </section>
              {discoverRails(firstShelves)}
              {mirroredShown.length ? (
                <Rail title="Mirrored">
                  {mirroredShown.map((p) => (
                    <PlaylistCard key={p.id} playlist={p} />
                  ))}
                </Rail>
              ) : null}
              {discoverRails(lastShelf)}
              {discover.isError ? (
                <p className={m.plNote}>
                  SoulSync's own playlists couldn't load. Try again in a moment.
                </p>
              ) : null}
            </>
          ) : kind === 'yours' ? (
            yoursGrid(yoursShown)
          ) : kind === 'mirrored' ? (
            mirroredShown.length || foldersHere.length ? (
              grid(mirroredShown)
            ) : (
              <Empty title="Nothing by that name">Try part of its name.</Empty>
            )
          ) : kind === 'shared' ? (
            <FollowedPlaylists needle={needle} onAdd={() => setAdding(true)} />
          ) : kind === 'catalog' ? (
            <CatalogSearch />
          ) : (
            discoverGrid(kind)
          )}
        </>
      )}
      {making ? <NewPlaylist folder={open} onClose={() => setMaking(false)} /> : null}
      {adding ? <AddByLink onClose={() => setAdding(false)} /> : null}
    </>
  );
}
