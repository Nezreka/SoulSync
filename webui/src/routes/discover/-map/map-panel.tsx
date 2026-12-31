import type { ReactNode } from 'react';

import { useState } from 'react';

import { useTranslation } from '@/i18n';
import { usePermNotOff } from '@/platform/shell/my-permissions';

import type { Alike, Card } from './map-api';
import type { Dot, Scene } from './scene';

import { Face } from './finder';
import { useAlike, useCard, useGenreList } from './map-api';
import { usePictures } from './map-pictures';
import { islandWords, viewAbout, viewName } from './map-words';
import styles from './map.module.css';
import { hueOf, nameKey, neighbours, onIsland } from './scene';

export type Shown =
  | { kind: 'overview' }
  | { kind: 'island'; island: number }
  | { kind: 'artist'; dot: number }
  | { kind: 'path'; from: number; to: number; path: number[] | null };

export interface MapActions {
  show: (shown: Shown) => void;
  explore: (name: string) => void;
  connect: (dot: number) => void;
  watch: (who: { id: number | null; name: string; watch?: Card['watch'] }, on: boolean) => void;
  play: (id: number, name: string) => void;
  preview: (who: { name: string; ids: Record<string, string> }) => void;
  info: (dot: number, card: Card | undefined) => void;
  genre: (name: string) => void;
}

export interface MapPanelProps {
  scene: Scene;
  shown: Shown;
  watched: Set<number>;
  /** the name whose thirty seconds are playing, or being fetched */
  previewing: { name: string; busy: boolean } | null;
  detailPath: (id: string, source: string, name: string) => string;
  actions: MapActions;
}

export const isWatched = (dot: Dot, watched: Set<number>) =>
  dot.watched || (dot.id !== null && watched.has(dot.id));

export function MapPanel(props: MapPanelProps) {
  const { scene, shown } = props;
  if (shown.kind === 'artist' && scene.dots[shown.dot]) {
    return <ArtistCard key={scene.dots[shown.dot].key} {...props} at={shown.dot} />;
  }
  if (shown.kind === 'path') return <PathCard {...props} shown={shown} />;
  if (shown.kind === 'island' && scene.islands[shown.island]) {
    return <IslandCard key={shown.island} {...props} island={shown.island} />;
  }
  return <Overview {...props} />;
}

function Swatch({ scene, island }: { scene: Scene; island: number }) {
  const loose = island < 0 || island === scene.loose;
  return (
    <span
      className={loose ? `${styles.swatch} ${styles.swatchLoose}` : styles.swatch}
      style={loose ? undefined : { ['--map-hue' as string]: hueOf(scene.islands[island].hue) }}
      aria-hidden="true"
    />
  );
}

function Stat({ value, label }: { value: number; label: string }) {
  return (
    <div className={styles.stat}>
      <b>{value.toLocaleString()}</b>
      <span>{label}</span>
    </div>
  );
}

function Overview({ scene, watched, actions, detailPath }: MapPanelProps) {
  const { t } = useTranslation();
  const [words, setWords] = useState('');
  const [tab, setTab] = useState<'islands' | 'artists'>(
    scene.view === 'genres' || scene.view === 'explore' ? 'artists' : 'islands',
  );
  const genres = useGenreList(scene.view === 'genres');
  const seen = scene.dots.filter((d) => isWatched(d, watched)).length;
  const fresh = scene.dots.filter((d) => d.role === 'new').length;
  const title =
    scene.view === 'genres' || scene.view === 'explore'
      ? (scene.name ?? viewName(t, scene.view))
      : viewName(t, scene.view);
  const typed = nameKey(words);
  const islands = scene.islands
    .map((island, g) => ({ island, g, ...islandWords(t, scene, g) }))
    .filter((i) => !typed || nameKey(`${i.title} ${i.under}`).includes(typed))
    .sort(
      (p, q) =>
        Number(p.g === scene.loose) - Number(q.g === scene.loose) || q.island.n - p.island.n,
    );
  const top = scene.dots
    .map((_, i) => i)
    .filter((i) => scene.dots[i].role !== 'center')
    .filter((i) => scene.view !== 'new' || scene.dots[i].role === 'new')
    .sort((p, q) => rank(scene, p) - rank(scene, q))
    .slice(0, 40);
  const kinds = genres.data?.state === 'ready' ? genres.data.genres : [];
  return (
    <div className={styles.card}>
      <header className={styles.cardHead}>
        <h2>{title}</h2>
        <p>{viewAbout(t, scene.view)}</p>
      </header>
      <div className={styles.stats}>
        <Stat
          value={scene.view === 'new' ? fresh : scene.total}
          label={
            scene.view === 'new'
              ? t('discover.map.toDiscover', { defaultValue: 'To discover' })
              : t('discover.artistMap.statArtists', { defaultValue: 'Artists' })
          }
        />
        {scene.view === 'genres' || scene.view === 'explore' ? (
          <Stat
            value={scene.dots.filter((d) => d.id !== null).length}
            label={t('discover.map.inLibrary', { defaultValue: 'In your library' })}
          />
        ) : (
          <Stat
            value={scene.islands.length - (scene.loose >= 0 ? 1 : 0)}
            label={t('discover.map.groups', { defaultValue: 'Groups' })}
          />
        )}
        <Stat value={seen} label={t('discover.map.watched', { defaultValue: 'You watch' })} />
      </div>
      {scene.dots.length < scene.total && scene.view === 'genres' && (
        <p className={styles.quiet}>
          {t('discover.map.mostKnown', {
            count: scene.dots.length,
            defaultValue: 'Showing yours and the best known, {{count}} artists.',
          })}
        </p>
      )}
      <div className={styles.tabs} role="tablist">
        <TabButton on={tab === 'islands'} onClick={() => setTab('islands')}>
          {scene.view === 'genres'
            ? t('discover.map.allGenres', { defaultValue: 'All genres' })
            : t('discover.map.groups', { defaultValue: 'Groups' })}
        </TabButton>
        <TabButton on={tab === 'artists'} onClick={() => setTab('artists')}>
          {scene.view === 'new'
            ? t('discover.map.bestMatches', { defaultValue: 'Best matches' })
            : t('discover.artistMap.topArtistsHeading', { defaultValue: 'Top artists' })}
        </TabButton>
      </div>
      {tab === 'islands' ? (
        <>
          <input
            className={styles.filter}
            type="search"
            value={words}
            onChange={(e) => setWords(e.target.value)}
            placeholder={t('discover.artistMap.overlayGenreFilterPlaceholder', {
              defaultValue: 'Filter...',
            })}
            aria-label={t('discover.artistMap.overlayFilter', { defaultValue: 'Filter' })}
          />
          <ul className={styles.list}>
            {scene.view === 'genres'
              ? kinds
                  .filter((k) => !typed || nameKey(k.name).includes(typed))
                  .map((k) => (
                    <li key={k.name}>
                      <button
                        type="button"
                        className={
                          k.name === scene.name ? `${styles.row} ${styles.rowOn}` : styles.row
                        }
                        onClick={() => actions.genre(k.name)}
                      >
                        <span className={styles.rowName}>{k.name}</span>
                        <span className={styles.rowNote}>{k.count.toLocaleString()}</span>
                      </button>
                    </li>
                  ))
              : islands.map(({ g, title: name, under, island }) => (
                  <li key={g}>
                    <button
                      type="button"
                      className={styles.row}
                      onClick={() => actions.show({ kind: 'island', island: g })}
                    >
                      <Swatch scene={scene} island={g} />
                      <span className={styles.rowName}>
                        {name}
                        {under && g !== scene.loose && <small>{under}</small>}
                      </span>
                      <span className={styles.rowNote}>{island.n.toLocaleString()}</span>
                    </button>
                  </li>
                ))}
          </ul>
        </>
      ) : (
        <Artists
          scene={scene}
          dots={top}
          watched={watched}
          actions={actions}
          detailPath={detailPath}
        />
      )}
    </div>
  );
}

/** the best known first. on the map of who's missing: who most of yours lead to */
const rank = (scene: Scene, i: number) => {
  const dot = scene.dots[i];
  if (dot.role === 'new') return -dot.by.length * 1e6 + (dot.known < 0 ? 9e5 : dot.known);
  return dot.known < 0 ? 1e7 - dot.size : dot.known;
};

function TabButton({
  on,
  onClick,
  children,
}: {
  on: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={on}
      className={on ? `${styles.tab} ${styles.tabOn}` : styles.tab}
      onClick={onClick}
    >
      {children}
    </button>
  );
}

function Artists({
  scene,
  dots,
  watched,
  actions,
}: Pick<MapPanelProps, 'scene' | 'watched' | 'actions' | 'detailPath'> & { dots: number[] }) {
  const { t } = useTranslation();
  usePictures(dots.map((i) => scene.dots[i]));
  if (!dots.length) {
    return (
      <p className={styles.quiet}>
        {t('discover.artistMap.noArtists', { defaultValue: 'No artists' })}
      </p>
    );
  }
  return (
    <ol className={styles.list}>
      {dots.map((i) => {
        const dot = scene.dots[i];
        return (
          <li key={dot.key}>
            <button
              type="button"
              className={styles.row}
              onClick={() => actions.show({ kind: 'artist', dot: i })}
            >
              <Face name={dot.name} pic={dot.pic} size={30} />
              <span className={styles.rowName}>
                {dot.name}
                {dot.genre && <small>{dot.genre}</small>}
              </span>
              {isWatched(dot, watched) && <Star />}
            </button>
          </li>
        );
      })}
    </ol>
  );
}

function Star() {
  const { t } = useTranslation();
  return (
    <span
      className={styles.star}
      role="img"
      aria-label={t('discover.artistMap.panelOnWatchlist', { defaultValue: 'On your watchlist' })}
    >
      ★
    </span>
  );
}

function Back({ onClick }: { onClick: () => void }) {
  const { t } = useTranslation();
  return (
    <button type="button" className={styles.back} onClick={onClick}>
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d="m14.5 5.5-6.5 6.5 6.5 6.5" />
      </svg>
      {t('discover.artistMap.panelOverview', { defaultValue: 'Overview' })}
    </button>
  );
}

function IslandCard(props: MapPanelProps & { island: number }) {
  const { scene, island, actions } = props;
  const { t } = useTranslation();
  const { title, count } = islandWords(t, scene, island);
  const fresh = scene.dots
    .map((_, i) => i)
    .filter((i) => scene.dots[i].island === island && scene.dots[i].role === 'new')
    .sort((p, q) => rank(scene, p) - rank(scene, q));
  return (
    <div className={styles.card}>
      <Back onClick={() => actions.show({ kind: 'overview' })} />
      <header className={styles.cardHead}>
        <h2>
          <Swatch scene={scene} island={island} />
          {title}
        </h2>
        <p>{count}</p>
      </header>
      {fresh.length > 0 && (
        <>
          <h3 className={styles.listHead}>
            {t('discover.map.missingHere', { defaultValue: 'Missing from your library' })}
          </h3>
          <Artists {...props} dots={fresh.slice(0, 20)} />
        </>
      )}
      <h3 className={styles.listHead}>
        {t('discover.artistMap.topArtistsHeading', { defaultValue: 'Top artists' })}
      </h3>
      <Artists {...props} dots={onIsland(scene, island)} />
    </div>
  );
}

function ArtistCard(props: MapPanelProps & { at: number }) {
  const { scene, at, watched, previewing, detailPath, actions } = props;
  const { t } = useTranslation();
  const dot = scene.dots[at];
  const { data: card } = useCard(dot);
  const { data: alike, isPending } = useAlike(dot);
  const canWatch = usePermNotOff('music.watchlist');
  const on = card?.watched ?? isWatched(dot, watched);
  const ids = card?.ids ?? dot.ids;
  const tags = card?.tags.length
    ? card.tags
    : dot.tags.length
      ? dot.tags
      : dot.genre
        ? [dot.genre]
        : [];
  const page =
    dot.id !== null
      ? detailPath(String(dot.id), 'library', dot.name)
      : card?.watch
        ? detailPath(card.watch.id, card.watch.source, dot.name)
        : null;
  const near = neighbours(scene)
    [at].slice(0, 12)
    .map((n) => n.to);
  const others = (alike ?? []).filter((a) => a.id === null).slice(0, 12);
  const playing = previewing?.name === dot.name;
  return (
    <div className={styles.card}>
      <Back onClick={() => actions.show({ kind: 'overview' })} />
      <header className={styles.who}>
        <Face name={dot.name} pic={card?.pic ?? dot.pic} size={92} />
        <div>
          <h2>{dot.name}</h2>
          <p>
            {dot.id === null
              ? t('discover.artistWeb.notInLibrary', { defaultValue: 'Not in your library' })
              : t('discover.map.songs', {
                  count: card?.songs ?? 0,
                  defaultValue: '{{count}} songs in your library',
                })}
          </p>
          <ul className={styles.chips}>
            {tags.slice(0, 4).map((tag) => (
              <li key={tag}>{tag}</li>
            ))}
          </ul>
        </div>
      </header>
      <div className={styles.does}>
        {dot.id !== null ? (
          <button
            type="button"
            className={`${styles.do} ${styles.doMain}`}
            onClick={() => actions.play(dot.id!, dot.name)}
          >
            {t('discover.map.playRadio', { defaultValue: 'Play radio' })}
          </button>
        ) : (
          <button
            type="button"
            className={`${styles.do} ${styles.doMain}`}
            aria-pressed={playing}
            disabled={playing && previewing.busy}
            onClick={() => actions.preview({ name: dot.name, ids })}
          >
            {playing && previewing.busy
              ? t('discover.artistWeb.previewBtnLoading', { defaultValue: 'Loading preview…' })
              : playing
                ? t('discover.map.stopPreview', { defaultValue: 'Stop' })
                : t('discover.map.preview', { defaultValue: 'Hear a preview' })}
          </button>
        )}
        {canWatch && (
          <button
            type="button"
            className={on ? `${styles.do} ${styles.doOn}` : styles.do}
            aria-pressed={on}
            disabled={!card}
            onClick={() => actions.watch({ id: dot.id, name: dot.name, watch: card?.watch }, !on)}
          >
            {on
              ? t('discover.artistMap.watchButtonOn', { defaultValue: '★ On watchlist' })
              : t('discover.artistMap.watchButtonOff', { defaultValue: '☆ Watchlist' })}
          </button>
        )}
        <button type="button" className={styles.do} onClick={() => actions.explore(dot.name)}>
          {t('discover.map.exploreHere', { defaultValue: 'Explore from here' })}
        </button>
        <button type="button" className={styles.do} onClick={() => actions.connect(at)}>
          {t('discover.map.connect', { defaultValue: 'Connect to…' })}
        </button>
        <button type="button" className={styles.do} onClick={() => actions.info(at, card)}>
          {t('discover.artistMap.details', { defaultValue: 'Details' })}
        </button>
        {page && (
          <a className={styles.do} href={page}>
            {t('discover.artistMap.openArtistPage', { defaultValue: 'Open artist page' })}
          </a>
        )}
      </div>
      {dot.by.length > 0 && (
        <p className={styles.quiet}>
          {t('discover.map.because', {
            names: dot.by.map((i) => scene.dots[i].name).join(', '),
            defaultValue: 'Because you have {{names}}',
          })}
        </p>
      )}
      {near.length > 0 && (
        <>
          <h3 className={styles.listHead}>
            {t('discover.map.closeBy', { defaultValue: 'Closest on this map' })}
          </h3>
          <Artists {...props} dots={near} />
        </>
      )}
      {(others.length > 0 || isPending) && (
        <h3 className={styles.listHead}>
          {t('discover.map.moreLikeThem', { defaultValue: 'More like them, not in your library' })}
        </h3>
      )}
      <ul className={styles.list}>
        {others.map((one) => (
          <Other key={one.key} one={one} canWatch={canWatch} actions={actions} />
        ))}
      </ul>
    </div>
  );
}

function Other({ one, canWatch, actions }: { one: Alike; canWatch: boolean; actions: MapActions }) {
  const { t } = useTranslation();
  const [source, id] = Object.entries(one.ids)[0] ?? [];
  return (
    <li className={styles.other}>
      <button type="button" className={styles.row} onClick={() => actions.explore(one.name)}>
        <Face name={one.name} pic={one.pic} size={30} />
        <span className={styles.rowName}>
          {one.name}
          {one.genre && <small>{one.genre}</small>}
        </span>
      </button>
      {canWatch && id && (
        <button
          type="button"
          className={one.watched ? `${styles.add} ${styles.addOn}` : styles.add}
          aria-pressed={one.watched}
          aria-label={
            one.watched
              ? t('discover.map.unwatchThem', {
                  name: one.name,
                  defaultValue: 'Take {{name}} off your watchlist',
                })
              : t('discover.map.watchThem', {
                  name: one.name,
                  defaultValue: 'Add {{name}} to your watchlist',
                })
          }
          onClick={() =>
            actions.watch({ id: null, name: one.name, watch: { source, id } }, !one.watched)
          }
        >
          {one.watched ? '★' : '☆'}
        </button>
      )}
    </li>
  );
}

function PathCard({
  scene,
  shown,
  watched,
  actions,
  detailPath,
}: MapPanelProps & { shown: Extract<Shown, { kind: 'path' }> }) {
  const { t } = useTranslation();
  const [from, to] = [scene.dots[shown.from].name, scene.dots[shown.to].name];
  return (
    <div className={styles.card}>
      <Back onClick={() => actions.show({ kind: 'overview' })} />
      <header className={styles.cardHead}>
        <h2>{t('discover.artistWeb.connectionPath', { defaultValue: 'Connection path' })}</h2>
        <p>
          {shown.path === null
            ? t('discover.map.noPath', {
                from,
                to,
                defaultValue: 'Nobody on this map connects {{from}} and {{to}}.',
              })
            : shown.path.length <= 2
              ? t('discover.map.direct', {
                  from,
                  to,
                  defaultValue: '{{from}} and {{to}} sound alike.',
                })
              : t('discover.artistWeb.hopsApart', {
                  count: shown.path.length - 1,
                  defaultValue: '{{count}} hops apart',
                })}
        </p>
      </header>
      {shown.path && (
        <div className={styles.steps}>
          <Artists
            scene={scene}
            dots={shown.path}
            watched={watched}
            actions={actions}
            detailPath={detailPath}
          />
        </div>
      )}
    </div>
  );
}
