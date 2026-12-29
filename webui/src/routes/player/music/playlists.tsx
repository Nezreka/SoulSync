/**
 * playlists: everything you listen to as a list. up top, the ones you go
 * back to (liked songs first) and flow. then yours, what soulsync made for
 * you (daily mixes, moods, fresh tape, hidden gems…), the ones mirrored from
 * spotify, deezer and the rest, and listenbrainz. filter by kind, find one by
 * name, sort yours and the mirrored ones or drag them into your own order,
 * pin the ones you want on top. make a new one right here.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { createFileRoute, useNavigate } from '@tanstack/react-router';
import { useMemo, useState } from 'react';

import { inOwnOrder, isArranged, pinsFirst, stepped } from '@/features/playlists/own-order';
import { useShelfDrag } from '@/features/playlists/shelf-drag';

import type { DiscoverCard as Card, DiscoverSection, PlaylistSummary } from '../-player.api';

import { songCount, sourceName } from '../-lib/playlists';
import { discoverPlaylistsQuery, playlistEdits, playlistsQuery } from '../-player.api';
import { LinkIcon, PlusIcon, SearchIcon } from '../-ui/icons';
import { CardPlay, Empty, PageTitle, PlayerLink, Rail, styles as s } from '../-ui/kit';
import { CatalogSearch } from '../-ui/music/catalog-search';
import { DiscoverCard, discoverHref } from '../-ui/music/discover-card';
import { AddByLink, FollowedPlaylists } from '../-ui/music/followed-playlists';
import m from '../-ui/music/music.module.css';
import { PlaylistCard } from '../-ui/music/playlist-card';
import { PlaylistCover } from '../-ui/music/playlist-cover';
import { PlaylistFoldersBar } from '../-ui/music/playlist-folders';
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
  validateSearch: (search: Record<string, unknown>): { kind?: Kind } => {
    const kind = search.kind;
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
export function NewPlaylist({ onClose }: { onClose: () => void }) {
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

function PlaylistsPage() {
  const sections = useSections();
  const navigate = useNavigate();
  const { kind = 'all' } = Route.useSearch();
  const lists = useQuery({ ...playlistsQuery(), enabled: sections.music });
  const discover = useQuery({ ...discoverPlaylistsQuery(), enabled: sections.music });
  const [making, setMaking] = useState(false);
  const [adding, setAdding] = useState(false);
  const [find, setFind] = useState('');
  const [selectedFolderId, setSelectedFolderId] = useState<number | null>(null);
  // until one is picked, a list opens in your order if you made one
  const [picked, setSort] = useState<Sort | null>(null);
  const order = usePlaylistOrder();
  const setKind = (next: Kind) =>
    void navigate({
      to: '/player/music/playlists',
      search: next === 'all' ? {} : { kind: next },
      replace: true,
    });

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
  const listed = kind === 'yours' ? yours : kind === 'mirrored' ? mirrored : null;
  const arranged = !!listed && isArranged(listed);
  const sort = picked ?? (arranged ? 'own' : 'recent');
  // a place in a list that's searched or sorted some other way would be a guess
  const ordering = listed && sort === 'own' && !needle && listed.length > 1 ? listed : null;
  const dragOf = useShelfDrag(ordering, (ids) => void order.save(ids));

  if (!sections.music) return <NotPartOfProfile what="Music" single />;

  const yoursShown = yours.filter((p) => hit(p.name, p.description ?? ''));
  const mirroredShown = mirrored.filter((p) => hit(p.name, sourceName(p.source) ?? ''));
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
  const grid = (list: PlaylistSummary[]) => (
    <div className={s.grid} data-shape="square">
      {list.map((p) => {
        const step = (by: -1 | 1) => {
          const ids = ordering && !p.liked ? stepped(ordering, p.id, by) : null;
          return ids ? () => void order.save(ids) : undefined;
        };
        return (
          <PlaylistCard
            key={p.id}
            playlist={p}
            drag={dragOf(p)}
            onEarlier={step(-1)}
            onLater={step(1)}
          />
        );
      })}
    </div>
  );
  const yoursGrid = (list: PlaylistSummary[]) =>
    list.length ? (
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
        <PageTitle>Playlists</PageTitle>
        <div className={m.plTools}>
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

          <PlaylistFoldersBar
            selectedFolderId={selectedFolderId}
            onSelectFolder={setSelectedFolderId}
          />
          <div
            className={kind === 'all' ? s.chips : `${s.chips} ${m.plKinds}`}
            role="tablist"
            aria-label="Kinds of playlist"
          >
            {kinds.map((x) => (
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

          {kind === 'all' ? (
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
            mirroredShown.length ? (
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
      {making ? <NewPlaylist onClose={() => setMaking(false)} /> : null}
      {adding ? <AddByLink onClose={() => setAdding(false)} /> : null}
    </>
  );
}
