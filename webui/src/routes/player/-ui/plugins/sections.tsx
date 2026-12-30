/**
 * what a plugin shows: a row of cards, a list, a few words, buttons. the
 * server turned it into our own shapes first (core/plugins/places.py), so
 * nothing of the plugin itself runs or is drawn here.
 */

import type { ReactNode } from 'react';

import { useQuery } from '@tanstack/react-query';

import type { RailCard } from '../../-lib/rails';

import { runtime } from '../../-lib/format';
import {
  albumArtwork,
  CARD_SIZES,
  posterSet,
  remoteImage,
  stillSet,
  WIDE_SIZES,
} from '../../-lib/images';
import { usePlaysMissing } from '../../-lib/missing-songs';
import { playlistItems, songCount, songFromRow, songPlays } from '../../-lib/playlists';
import {
  asRow,
  type PluginButton as Button,
  type PluginFact,
  pluginGroupsQuery,
  pluginHref,
  type PluginItem,
  type PluginPlace,
  pluginRowsQuery,
  type PluginSection,
  type PluginSongItem as SongItem,
  useMyPlugins,
} from '../../-lib/plugins';
import { MoreButton } from '../context-menu';
import { PlayIcon, PlusIcon } from '../icons';
import { Card, HScroll, PlayerLink, styles as k } from '../kit';
import { openAddByLink } from '../music/add-by-link-host';
import { getSong } from '../music/get-song';
import { TrackList, type TrackRow } from '../music/track-list';
import { notify } from '../notice';
import { getEngine, playItems } from '../playback/use-player';
import { PluginForm, pressPlugin } from './action-sheet';
import s from './plugins.module.css';

type SetItem = Extract<PluginItem, { kind: 'set' }>;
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

/** the songs that can play, as a queue */
export const queueOf = (title: string, songs: SongItem[], back: string, missing: boolean) =>
  playlistItems({ id: 0, name: title, songs: songs.map(asRow) }, back, missing);

/** every song of some sections in the order they stand there, sets included */
export const songsOf = (sections: PluginSection[]): SongItem[] =>
  sections.flatMap((x) =>
    x.items.flatMap((item) => (item.kind === 'set' ? item.songs : isSong(item) ? [item] : [])),
  );

/** what several songs come to: 3 of 4 songs, 31 min */
function setFacts(item: SetItem, plays: number): string {
  const ms = item.songs.reduce((n, x) => n + (x.song.duration_ms ?? 0), 0);
  const count =
    plays === item.songs.length ? songCount(plays) : `${plays} of ${songCount(item.songs.length)}`;
  return [count, ms ? runtime(ms / 1000) : ''].filter(Boolean).join(' · ');
}

const setArt = (item: SetItem) =>
  remoteImage(item.image) ??
  albumArtwork(item.songs.find((x) => x.album_id)?.album_id ?? null) ??
  null;

/** playlistItems leaves out the ones that can't play: where a song is in what's left */
const placeOf = (songs: SongItem[], index: number, missing: boolean) =>
  songs.slice(0, index).filter((x, i) => songPlays(asRow(x, i), missing)).length;

function useSongs(section: PluginSection, back: string) {
  const missing = usePlaysMissing();
  const songs = section.items.filter(isSong);
  const rows = songs.map(asRow);
  const queue = queueOf(section.title, songs, back, missing);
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
  const { songs, play, missing } = useSongs(section, back);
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
        if (item.kind === 'set') {
          const queue = queueOf(item.title, item.songs, back, missing);
          const card: RailCard = {
            key: `set:${index}`,
            title: item.title,
            subtitle: item.subtitle || setFacts(item, queue.length),
            art: setArt(item),
            shape: 'square',
            muted: queue.length ? undefined : 'Not in your library',
          };
          return <Card key={card.key} card={card} onOpen={() => playSet(item, queue)} />;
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
              : item.kind === 'link'
                ? () => openAddByLink(item.url)
                : undefined;
        return <Card key={card.key} card={card} round={item.kind === 'artist'} onOpen={open} />;
      })}
    </HScroll>
  );
}

function playSet(item: SetItem, queue: ReturnType<typeof queueOf>) {
  if (queue.length) playItems(queue);
  else notify(`None of ${item.title} is in your library`);
}

/** several songs that belong together: a click plays them, + puts them in the queue */
function SetLine({ item, back }: { item: SetItem; back: string }) {
  const missing = usePlaysMissing();
  const queue = queueOf(item.title, item.songs, back, missing);
  const art = setArt(item);
  return (
    <div className={s.set} data-off={queue.length ? undefined : 'true'}>
      <button
        type="button"
        className={s.row}
        aria-label={`Play ${item.title}`}
        aria-disabled={!queue.length}
        onClick={() => playSet(item, queue)}
        data-nav
      >
        <span className={s.setPlay} aria-hidden="true">
          <PlayIcon />
        </span>
        {art ? <img className={s.rowArt} src={art} alt="" loading="lazy" /> : null}
        <span className={s.rowText}>
          <span className={s.rowTitle}>{item.title}</span>
          <span className={s.rowSub}>
            {[item.subtitle, setFacts(item, queue.length)].filter(Boolean).join(' · ')}
          </span>
        </span>
      </button>
      {queue.length ? (
        <button
          type="button"
          className={s.setAdd}
          aria-label={`Add ${item.title} to the queue`}
          title="Add to queue"
          onClick={() => {
            getEngine().append(queue);
            notify(`${songCount(queue.length)} added to the queue`);
          }}
          data-nav
        >
          <PlusIcon />
        </button>
      ) : null}
    </div>
  );
}

type Other = Exclude<PluginItem, SongItem | SetItem>;

function Line({ item, plugin }: { item: Other; plugin: string }) {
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
  if (item.kind === 'link')
    return (
      <button type="button" className={s.row} onClick={() => openAddByLink(item.url)} data-nav>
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
  const others = section.items.filter((x): x is SetItem | Other => !isSong(x));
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
          {others.map((item, i) =>
            item.kind === 'set' ? (
              <SetLine key={`set:${i}`} item={item} back={back} />
            ) : (
              <Line key={`${item.kind}:${i}`} item={item} plugin={section.plugin} />
            ),
          )}
        </div>
      ) : null}
    </>
  );
}

export function Buttons({ buttons, plugin }: { buttons: Button[]; plugin: string }) {
  return (
    <>
      {buttons.map((b, i) => (
        <button
          key={`${b.action}:${i}`}
          type="button"
          className={k.btn}
          onClick={() => pressPlugin(plugin, b, { about: b.about })}
          data-nav
        >
          {b.label}
        </button>
      ))}
    </>
  );
}

/** written: 1808. key: c minor */
export function Facts({ facts }: { facts: PluginFact[] }) {
  return (
    <dl className={s.facts}>
      {facts.map((f, i) => (
        <div key={i} className={s.fact}>
          {f.label ? <dt>{f.label}</dt> : null}
          <dd>{f.value}</dd>
        </div>
      ))}
    </dl>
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
      {section.facts?.length ? <Facts facts={section.facts} /> : null}
      {section.form ? <PluginForm plugin={section.plugin} what={section.form} /> : null}
      {section.buttons.length ? (
        <div className={s.buttons}>
          <Buttons buttons={section.buttons} plugin={section.plugin} />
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

/**
 * headings a plugin puts between the songs of an album: what stands above each
 * of them. ``ids``: the songs as the album has them, null for one that isn't here
 */
export function usePluginHeadings(album: number, ids: (number | null)[]): ReactNode[] {
  const wanted = useMyPlugins().some((p) => p.groups);
  const groups = useQuery({ ...pluginGroupsQuery(album), enabled: wanted }).data;
  if (!wanted || !groups?.length) return [];
  const under = new Map(groups.flatMap((g) => g.songs.map((id) => [id, g] as const)));
  let last: (typeof groups)[number] | null = null;
  return ids.map((id) => {
    // one that isn't here stays with the song before it
    if (id === null) return null;
    const now = under.get(id) ?? null;
    if (now === last) return null;
    last = now;
    if (!now) return <h3 className={s.heading}>Also on this album</h3>;
    return (
      <>
        <h3 className={s.heading}>
          {now.page ? (
            <PlayerLink href={pluginHref(now.plugin, now.page)} data-nav>
              {now.title}
            </PlayerLink>
          ) : (
            now.title
          )}
        </h3>
        {now.subtitle ? <p className={s.headingSub}>{now.subtitle}</p> : null}
      </>
    );
  });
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
