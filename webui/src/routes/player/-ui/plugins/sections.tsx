/**
 * what a plugin shows: a row of cards, a list, a few words, buttons. the
 * server turned it into our own shapes first (core/plugins/places.py), so
 * nothing of the plugin itself runs or is drawn here.
 */

import { useQuery } from '@tanstack/react-query';

import type { RailCard } from '../../-lib/rails';

import {
  albumArtwork,
  CARD_SIZES,
  posterSet,
  remoteImage,
  stillSet,
  WIDE_SIZES,
} from '../../-lib/images';
import { usePlaysMissing } from '../../-lib/missing-songs';
import { songPlays, playlistItems, songFromRow } from '../../-lib/playlists';
import {
  asRow,
  pluginHref,
  type PluginItem,
  type PluginPlace,
  pluginRowsQuery,
  type PluginSection,
  useMyPlugins,
} from '../../-lib/plugins';
import { MoreButton } from '../context-menu';
import { Card, HScroll, PlayerLink, styles as k } from '../kit';
import { getSong } from '../music/get-song';
import { TrackList, type TrackRow } from '../music/track-list';
import { playItems } from '../playback/use-player';
import { pressPlugin } from './action-sheet';
import s from './plugins.module.css';

type SongItem = Extract<PluginItem, { kind: 'song' }>;
const isSong = (item: PluginItem): item is SongItem => item.kind === 'song';

/** where an item of ours opens. an action has no address */
function hrefOf(item: PluginItem, plugin: string): string | undefined {
  switch (item.kind) {
    case 'album':
    case 'artist':
    case 'playlist':
      return `/player/music/${item.kind}/${item.id}`;
    case 'movie':
      return `/player/movies/${item.id}`;
    case 'show':
      return `/player/tv/${item.id}`;
    case 'episode':
      return `/player/tv/${item.show_id}/episode/${item.id}`;
    case 'page':
      return pluginHref(plugin, item.page);
    default:
      return undefined;
  }
}

/** a movie, show or episode looks the way it does on its own page */
function videoCard(item: PluginItem): Partial<RailCard> | null {
  if (item.kind === 'episode') {
    const still = stillSet(item.id);
    return { art: still.src, artSet: still.srcSet, artSizes: WIDE_SIZES, shape: 'wide' };
  }
  if (item.kind !== 'movie' && item.kind !== 'show') return null;
  const poster = posterSet(item.kind, item.id);
  return {
    art: poster.src,
    artSet: poster.srcSet,
    artSizes: CARD_SIZES,
    shape: 'poster',
    muted: item.here ? undefined : 'Not in your library',
    preview: { kind: item.kind, id: item.id },
    play: item.here ? { kind: item.kind, id: item.id } : undefined,
    source: { itemType: item.kind, itemId: String(item.id) },
  };
}

/** playlistItems leaves out the ones that can't play: where a song is in what's left */
const placeOf = (songs: SongItem[], index: number, missing: boolean) =>
  songs.slice(0, index).filter((x, i) => songPlays(asRow(x, i), missing)).length;

function useSongs(section: PluginSection, back: string) {
  const missing = usePlaysMissing();
  const songs = section.items.filter(isSong);
  const rows = songs.map(asRow);
  const queue = playlistItems({ id: 0, name: section.title, songs: rows }, back, missing);
  return {
    songs,
    rows,
    missing,
    play: (index: number) => {
      if (songPlays(rows[index], missing)) playItems(queue, placeOf(songs, index, missing));
      else
        void getSong({
          title: rows[index].title,
          subtitle: rows[index].artist,
          parentTitle: rows[index].album ?? undefined,
        });
    },
  };
}

function Cards({ section, back }: { section: PluginSection; back: string }) {
  const { songs, play } = useSongs(section, back);
  return (
    <HScroll className={k.railTrack}>
      {section.items.map((item, index) => {
        if (isSong(item)) {
          const at = songs.indexOf(item);
          const card: RailCard = {
            key: `song:${index}`,
            title: item.song.title,
            subtitle: item.subtitle || item.song.artist,
            art: albumArtwork(item.album_id) ?? remoteImage(item.image),
            shape: 'square',
            muted: item.id === null ? 'Not in your library' : undefined,
            source: item.id === null ? undefined : { itemType: 'track', itemId: String(item.id) },
            href: item.album_id ? `/player/music/album/${item.album_id}` : undefined,
          };
          return <Card key={card.key} card={card} onOpen={() => play(at)} />;
        }
        const card: RailCard = {
          key: `${item.kind}:${index}`,
          title: item.title,
          subtitle: item.subtitle || undefined,
          art:
            remoteImage(item.image) ??
            (item.kind === 'album' ? albumArtwork(item.id) : null) ??
            null,
          href: hrefOf(item, section.plugin),
          shape: 'square',
          ...videoCard(item),
        };
        const open =
          item.kind === 'action'
            ? () => pressPlugin(section.plugin, item, { about: item.about })
            : item.kind === 'url'
              ? () => void window.open(item.url, '_blank', 'noopener,noreferrer')
              : undefined;
        return <Card key={card.key} card={card} round={item.kind === 'artist'} onOpen={open} />;
      })}
    </HScroll>
  );
}

function Line({ item, plugin }: { item: Exclude<PluginItem, SongItem>; plugin: string }) {
  const art =
    remoteImage(item.image) ??
    (item.kind === 'album' ? albumArtwork(item.id) : (videoCard(item)?.art ?? null));
  const inside = (
    <>
      {art ? <img className={s.rowArt} src={art} alt="" loading="lazy" /> : null}
      <span className={s.rowText}>
        <span className={s.rowTitle}>{item.title}</span>
        {item.subtitle ? <span className={s.rowSub}>{item.subtitle}</span> : null}
      </span>
    </>
  );
  if (item.kind === 'action')
    return (
      <button
        type="button"
        className={s.row}
        onClick={() => pressPlugin(plugin, item, { about: item.about })}
        data-nav
      >
        {inside}
      </button>
    );
  if (item.kind === 'url')
    return (
      <a className={s.row} href={item.url} target="_blank" rel="noopener noreferrer" data-nav>
        {inside}
      </a>
    );
  const href = hrefOf(item, plugin);
  return href ? (
    <PlayerLink href={href} className={s.row} data-nav>
      {inside}
    </PlayerLink>
  ) : (
    <div className={s.row}>{inside}</div>
  );
}

function List({ section, back }: { section: PluginSection; back: string }) {
  const { songs, rows, missing, play } = useSongs(section, back);
  const others = section.items.filter((x): x is Exclude<PluginItem, SongItem> => !isSong(x));
  const tracks: TrackRow[] = rows.map((x, i) => ({
    key: `${i}:${x.title}`,
    title: x.title,
    number: i + 1,
    trackId: x.track_id,
    artist: x.artist,
    artistHref: songs[i].artist_id ? `/player/music/artist/${songs[i].artist_id}` : undefined,
    album: x.album ?? undefined,
    albumHref: x.album_id ? `/player/music/album/${x.album_id}` : undefined,
    art: albumArtwork(x.album_id) ?? remoteImage(x.image_url),
    duration: x.duration_ms ? x.duration_ms / 1000 : null,
    why: x.track_id === null ? 'Not in your library' : undefined,
    song: songFromRow(x),
    missing:
      x.track_id === null
        ? (playlistItems({ id: 0, name: section.title, songs: [x] }, back, missing)[0] ?? null)
        : null,
    onRequest:
      x.track_id === null
        ? () =>
            void getSong({
              title: x.title,
              subtitle: x.artist,
              parentTitle: x.album ?? undefined,
            })
        : undefined,
  }));
  return (
    <>
      {tracks.length ? (
        <TrackList
          rows={tracks}
          label={section.title || section.plugin_name}
          showArt
          showAlbum
          onPlay={play}
        />
      ) : null}
      {others.length ? (
        <div className={s.list}>
          {others.map((item, i) => (
            <Line key={`${item.kind}:${i}`} item={item} plugin={section.plugin} />
          ))}
        </div>
      ) : null}
    </>
  );
}

/** one section. ``by``: whose it is, where it stands between other people's rows */
export function Section({
  section,
  back,
  by,
}: {
  section: PluginSection;
  back: string;
  by?: boolean;
}) {
  const title = section.title || (by ? section.plugin_name : '');
  const under = [section.subtitle, by && section.title ? section.plugin_name : '']
    .filter(Boolean)
    .join(' · ');
  return (
    <section className={k.rail} aria-label={title || section.plugin_name}>
      {title ? (
        <div className={k.railHead}>
          <h2 className={k.sectionTitle}>{title}</h2>
        </div>
      ) : null}
      {under ? <p className={s.by}>{under}</p> : null}
      {section.text ? <p className={s.text}>{section.text}</p> : null}
      {section.buttons.length ? (
        <div className={s.buttons}>
          {section.buttons.map((b, i) => (
            <button
              key={`${b.action}:${i}`}
              type="button"
              className={k.btn}
              onClick={() => pressPlugin(section.plugin, b, { about: b.about })}
              data-nav
            >
              {b.label}
            </button>
          ))}
        </div>
      ) : null}
      {section.items.length ? (
        section.style === 'list' ? (
          <List section={section} back={back} />
        ) : (
          <Cards section={section} back={back} />
        )
      ) : null}
    </section>
  );
}

function Rows({ place, id, back }: { place: PluginPlace; id?: number; back: string }) {
  const rows = useQuery(pluginRowsQuery(place, id));
  return (
    <>
      {(rows.data?.sections ?? []).map((section, i) => (
        <Section key={`${section.plugin}:${i}`} section={section} back={back} by />
      ))}
    </>
  );
}

const BACK: Partial<Record<PluginPlace, string>> = {
  movie: '/player/movies',
  movies: '/player/movies',
  show: '/player/tv',
  shows: '/player/tv',
};

/** the rows plugins add to a page. without one that does, nothing is asked */
export function PluginRows({ place, id }: { place: PluginPlace; id?: number }) {
  const wanted = useMyPlugins().some((p) => p.places.includes(place));
  if (!wanted) return null;
  const at = BACK[place] ?? (id ? `/player/music/${place}` : '/player/music');
  const back = id ? `${at}/${id}` : at;
  return <Rows place={place} id={id} back={back} />;
}

/** a page's ⋯ with what plugins do with it. nothing, when none does */
export function PluginButton({
  kind,
  id,
  title,
}: {
  kind: 'artist' | 'album' | 'playlist';
  id: number;
  title: string;
}) {
  const any = useMyPlugins().some((p) => p.actions.some((a) => a.on.includes(kind)));
  if (!any) return null;
  return (
    <MoreButton
      heroClassName={k.btn}
      label={title}
      target={() => ({
        kind: 'other',
        kindLabel: 'Plugins',
        title,
        href: `/player/music/${kind}/${id}`,
        page: true,
      })}
    />
  );
}
