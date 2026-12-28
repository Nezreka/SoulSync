/** the library as lists in lists, for a player with a wheel. every list is
 *  fetched when it's opened, and what's loaded elsewhere already is used */

import type { FetchQueryOptions, QueryClient, QueryKey } from '@tanstack/react-query';

import { asArranged, pinsFirst } from '@/features/playlists/own-order';

import type { PlayItem } from '../../../../-engine/types';
import type { PocketRow } from '../../../../-skins/pocket/way';
import type { SectionAccess } from '../../../sections';

import { albumArtwork, libraryThumb, remoteImage } from '../../../../-lib/images';
import { playsMissingSongs } from '../../../../-lib/missing-songs';
import { artistItems, bookItem, podcastItems } from '../../../../-lib/play-items';
import { playlistCover, playlistItems } from '../../../../-lib/playlists';
import { fetchSetRadio, radioItem, radioQueue, type RadioSet } from '../../../../-lib/radio';
import { bookCover } from '../../../../-lib/rails';
import {
  albumsQuery,
  artistQuery,
  artistQueue,
  artistsQuery,
  booksQuery,
  discoverPlaylistQuery,
  discoverPlaylistsQuery,
  musicChannelsQuery,
  musicListeningQuery,
  playerSettingsQuery,
  playlistQuery,
  playlistsQuery,
  podcastShowQuery,
  podcastSubsQuery,
  recentAlbumsQuery,
  topTracksQuery,
} from '../../../../-player.api';
import { fetchAlbumQueue } from '../../album-queue';
import { playShuffle } from '../../play-shuffle';
import { getEngine, playItems } from '../../use-player';

/** as many as the server gives at once. a longer list opens by its letters */
const LONG = 500;
const LETTERS = Array.from('#ABCDEFGHIJKLMNOPQRSTUVWXYZ');
/** a letter that has more than this many is cut there: nobody turns that far */
const PAGES = 6;

const songs = (n: number) => `${n.toLocaleString()} song${n === 1 ? '' : 's'}`;
const art = (own: string | null | undefined, remote?: string | null) =>
  libraryThumb(own) ?? remoteImage(remote);

/** play them from ``start``, or one of them first and the rest in any order */
function start(items: PlayItem[], from: number | null) {
  if (!items.length) return false;
  playItems(items, from ?? Math.floor(Math.random() * items.length));
  if (from === null) getEngine().toggleShuffle();
  return true;
}

export class PocketLibrary {
  constructor(
    private readonly client: QueryClient,
    private readonly access: Pick<SectionAccess, 'music' | 'podcasts' | 'audiobooks' | 'visiting'>,
  ) {}

  private ask<T, K extends QueryKey>(query: FetchQueryOptions<T, Error, T, K>): Promise<T> {
    return this.client.fetchQuery(query);
  }

  /** what this profile has, at the top of the first list */
  shelves(): PocketRow[] {
    const { music, podcasts, audiobooks, visiting } = this.access;
    const spoken: PocketRow[] = [];
    if (audiobooks) spoken.push({ id: 'books', title: 'Audiobooks', open: () => this.books() });
    if (podcasts) spoken.push({ id: 'podcasts', title: 'Podcasts', open: () => this.podcasts() });
    const rows: PocketRow[] = [];
    if (music)
      rows.push({ id: 'music', title: 'Music', open: () => Promise.resolve(this.music()) });
    if (spoken.length === 1) rows.push(spoken[0]);
    if (spoken.length === 2)
      rows.push({ id: 'spoken', title: 'Books & Podcasts', open: () => Promise.resolve(spoken) });
    // a friend's server doesn't offer the draw
    if (music && !visiting)
      rows.push({ id: 'shuffle', title: 'Shuffle Songs', play: () => playShuffle() });
    return rows;
  }

  private music(): PocketRow[] {
    const { visiting } = this.access;
    const rows: (PocketRow | false)[] = [
      !visiting && { id: 'playlists', title: 'Playlists', open: () => this.playlists() },
      { id: 'artists', title: 'Artists', open: () => this.artists() },
      { id: 'albums', title: 'Albums', open: () => this.albums() },
      { id: 'recent', title: 'Recently Added', open: () => this.recent() },
      !visiting && { id: 'mixes', title: 'Mixes & Radio', open: () => this.mixes() },
    ];
    return rows.filter((r): r is PocketRow => !!r);
  }

  // ── a set of songs ──

  private songList(key: string, items: PlayItem[], radio?: RadioSet): PocketRow[] {
    if (!items.length) return [];
    const { visiting } = this.access;
    return [
      { id: `${key}/shuffle`, title: 'Shuffle', play: () => start(items, null) },
      ...(radio && !visiting ? [this.radio(key, radio)] : []),
      ...items.map((item, i) => ({
        id: `${key}/${i}`,
        title: item.title,
        about: item.subtitle,
        song: true,
        play: () => start(items, i),
      })),
    ];
  }

  private radio(key: string, from: RadioSet): PocketRow {
    return {
      id: `${key}/radio`,
      title: 'Radio',
      play: async () => {
        const answer = await fetchSetRadio(from);
        const [first] = answer.tracks;
        const seed = answer.seed ?? first;
        return !!seed && start(radioQueue(radioItem(seed), answer), 0);
      },
    };
  }

  private async withMissing() {
    const mine = await this.ask(playerSettingsQuery()).catch(() => null);
    return playsMissingSongs(mine?.settings);
  }

  // ── playlists, artists, albums ──

  private async playlists(): Promise<PocketRow[]> {
    const { yours, mirrored } = await this.ask(playlistsQuery());
    return pinsFirst([...asArranged(yours), ...asArranged(mirrored)]).map((p) => {
      const cover = playlistCover(p);
      return {
        id: `playlist:${p.id}`,
        title: p.name,
        about: songs(p.track_count),
        art: cover.image ?? cover.tiles[0],
        open: async () => {
          const [list, missing] = await Promise.all([
            this.ask(playlistQuery(p.id)),
            this.withMissing(),
          ]);
          const items = playlistItems(list, undefined, missing);
          return this.songList(`playlist:${p.id}`, items, { kind: 'playlist', id: `${p.id}` });
        },
      };
    });
  }

  /** all of it, or its letters when that's more than anyone turns through */
  private async byLetter<T>(
    id: string,
    page: (page: number, letter?: string) => Promise<{ list: T[]; total: number; more: boolean }>,
    row: (one: T) => PocketRow,
  ): Promise<PocketRow[]> {
    const first = await page(1);
    if (first.total <= LONG) return first.list.map(row);
    return LETTERS.map((letter) => ({
      id: `${id}:${letter}`,
      title: letter,
      open: async () => {
        const all: T[] = [];
        for (let n = 1; n <= PAGES; n++) {
          const { list, more } = await page(n, letter);
          all.push(...list);
          if (!more) break;
        }
        return all.map(row);
      },
    }));
  }

  private artists() {
    return this.byLetter(
      'artists',
      async (page, letter) => {
        const { artists = [], pagination } = await this.ask(
          artistsQuery({ page, limit: LONG, letter }),
        );
        return {
          list: artists,
          total: pagination?.total_count ?? artists.length,
          more: !!pagination?.has_next,
        };
      },
      (a) => this.artist(a.id, a.name, art(a.image_url, a.remote_image_url), a.album_count),
    );
  }

  private albums() {
    return this.byLetter(
      'albums',
      async (page, letter) => {
        const { albums = [], pagination } = await this.ask(
          albumsQuery({ page, limit: LONG, sort: 'title', letter }),
        );
        return {
          list: albums,
          total: pagination?.total_count ?? albums.length,
          more: !!pagination?.has_next,
        };
      },
      (a) => this.album(a.id, a.title, a.artist_name, art(a.image_url, a.remote_image_url)),
    );
  }

  private async recent() {
    const { albums = [] } = await this.ask(recentAlbumsQuery());
    return albums.map((a) =>
      this.album(a.id, a.title, a.artist_name, art(a.image_url, a.remote_image_url)),
    );
  }

  private artist(id: number, name: string, cover: string | null, count?: number): PocketRow {
    const about = count ? `${count} album${count === 1 ? '' : 's'}` : undefined;
    return {
      id: `artist:${id}`,
      title: name,
      about,
      art: cover,
      open: async () => {
        const [artist, top] = await Promise.all([
          this.ask(artistQuery(id)),
          this.access.visiting ? [] : this.ask(topTracksQuery(id)).catch(() => []),
        ]);
        const all = [artist?.albums, artist?.eps, artist?.singles].flatMap((list) => list ?? []);
        const key = `artist:${id}`;
        return [
          { id: `${key}/shuffle`, title: 'Shuffle', play: () => this.shuffleArtist(id) },
          ...(this.access.visiting ? [] : [this.radio(key, { kind: 'artist', id: `${id}` })]),
          ...(top.length
            ? [
                {
                  id: `top:${id}`,
                  title: 'Top Songs',
                  art: cover,
                  open: async () => this.songList(`top:${id}`, top.map(radioItem)),
                },
              ]
            : []),
          ...all
            .filter((r) => r.tracks_present !== 0)
            .map((r) =>
              this.album(
                r.id,
                r.title,
                r.year ? String(r.year) : null,
                art(r.image_url, r.remote_image_url),
              ),
            ),
        ];
      },
    };
  }

  private async shuffleArtist(id: number) {
    const { rows, more } = await artistQueue(id);
    // more than a queue holds: the server draws from all of them
    if (more && !this.access.visiting && (await playShuffle({ artist: String(id) }))) return true;
    return start(artistItems(rows), null);
  }

  /** also for the album of the song that plays */
  album(
    id: number,
    title: string,
    about?: string | null,
    cover: string | null = albumArtwork(id),
  ): PocketRow {
    return {
      id: `album:${id}`,
      title,
      about,
      art: cover ?? albumArtwork(id),
      open: async () => {
        const { items } = await fetchAlbumQueue(this.client, id);
        return this.songList(`album:${id}`, items, { kind: 'album', id: `${id}` });
      },
    };
  }

  // ── what SoulSync makes ──

  private async mixes(): Promise<PocketRow[]> {
    const [shelves, stations, heard] = await Promise.allSettled([
      this.ask(discoverPlaylistsQuery()),
      this.ask(musicChannelsQuery()),
      this.ask(musicListeningQuery()),
    ]);
    if ([shelves, stations, heard].every((x) => x.status === 'rejected'))
      throw new Error('no answer');
    const rows: PocketRow[] = [];
    if (shelves.status === 'fulfilled')
      for (const shelf of shelves.value)
        if (shelf.playlists.length)
          rows.push({
            id: `shelf:${shelf.id}`,
            title: shelf.label,
            art: remoteImage(shelf.playlists[0].cover_tiles[0]),
            open: async () => shelf.playlists.map((p) => this.mix(p.key, p.name, p.cover_tiles[0])),
          });
    if (stations.status === 'fulfilled')
      for (const [kind, title] of [
        ['genre', 'Genre Radio'],
        ['vibe', 'Mood Radio'],
        ['season', 'Season Radio'],
      ] as const) {
        const some = stations.value.filter((c) => c.kind === kind && c.tracks.length);
        if (some.length)
          rows.push({
            id: `stations:${kind}`,
            title,
            open: async () =>
              some.map((c) => ({
                id: `station:${c.id}`,
                title: c.name,
                about: songs(c.count),
                art: albumArtwork(c.tracks[0][4]),
                play: () =>
                  start(
                    c.tracks.slice(0, 120).map(([track_id, name, artist, seconds, album_id]) =>
                      radioItem({
                        track_id,
                        title: name,
                        artist,
                        duration_ms: seconds * 1000,
                        album_id,
                      }),
                    ),
                    null,
                  ),
              })),
          });
      }
    if (heard.status === 'fulfilled') {
      const { recent, heavy_rotation, top_tracks } = heard.value;
      if (recent.length)
        rows.push({
          id: 'heard:recent',
          title: 'Recently Played',
          open: async () =>
            recent.map((a) => this.album(a.album_id, a.title, a.artist, libraryThumb(a.image_url))),
        });
      if (heavy_rotation.length)
        rows.push({
          id: 'heard:artists',
          title: 'Heavy Rotation',
          open: async () =>
            heavy_rotation.map((a) => this.artist(a.artist_id, a.name, libraryThumb(a.image_url))),
        });
      if (top_tracks.length)
        rows.push({
          id: 'heard:songs',
          title: 'Most Played Songs',
          open: async () =>
            this.songList(
              'heard:songs',
              top_tracks.map((t) => radioItem({ ...t, artist: t.artist ?? '' })),
            ),
        });
    }
    return rows;
  }

  private mix(key: string, name: string, cover?: string): PocketRow {
    return {
      id: `mix:${key}`,
      title: name,
      art: remoteImage(cover),
      open: async () => {
        const [list, missing] = await Promise.all([
          this.ask(discoverPlaylistQuery(key)),
          this.withMissing(),
        ]);
        const mix = { id: 0, name, mixKey: key, songs: list?.songs ?? [] };
        return this.songList(
          `mix:${key}`,
          playlistItems(mix, `/player/music/discover/${key}`, missing),
        );
      },
    };
  }

  // ── what's spoken ──

  private async books(): Promise<PocketRow[]> {
    const books = await this.ask(booksQuery());
    return books.map((b) => ({
      id: `book:${b.asin}`,
      title: b.title,
      about: b.author,
      art: bookCover(b),
      play: () => {
        // on from where you were: the wheel has no window to ask in
        playItems([bookItem(b)], 0, { from: 'saved' });
      },
    }));
  }

  private async podcasts(): Promise<PocketRow[]> {
    const subs = await this.ask(podcastSubsQuery());
    return subs.map((sub) => ({
      id: `podcast:${sub.id}`,
      title: sub.title,
      about: sub.author,
      art: remoteImage(sub.artwork_url),
      open: async () => {
        const show = await this.ask(podcastShowQuery(sub.feed_url));
        const items = podcastItems(
          { id: sub.id, title: sub.title, artwork_url: show?.artwork_url ?? sub.artwork_url },
          show?.episodes ?? [],
        );
        return items.map((item, i) => ({
          id: `podcast:${sub.id}/${i}`,
          title: item.title,
          song: true,
          play: () => playItems(items, i, { from: 'saved' }),
        }));
      },
    }));
  }
}
