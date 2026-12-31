import type { CSSProperties, ReactNode } from 'react';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';
import { thumb } from '@/platform/artwork-thumb';
import { usePermNotOff } from '@/platform/shell/my-permissions';

import type { ArtistPool } from '../-discover.your-artists-actions';
import type { Card } from './map-api';
import type { MapActions, Shown } from './map-panel';
import type { MapView, Scene, SizeBy } from './scene';
import type { LinkMode, Look } from './stage';

import { Finder } from './finder';
import { setWatched, useGenreList, useMap, useMapRefresh, useWatched } from './map-api';
import { isWatched, MapPanel } from './map-panel';
import { bringPictures, recall } from './map-pictures';
import { islandWords, viewAbout, viewName } from './map-words';
import styles from './map.module.css';
import { pathBetween, sizesBy } from './scene';
import { Stage } from './stage';

export interface MapPageProps {
  view: MapView;
  /** the artist the explorer starts with */
  name?: string | null;
  onClose: () => void;
  onOpenInfo: (pool: ArtistPool) => void;
  detailPath: (id: string, source: string, name: string) => string;
  onToast: (message: string, level: 'success' | 'info' | 'error') => void;
}

const VIEWS: MapView[] = ['genre', 'near', 'new', 'watchlist', 'genres', 'explore'];
const HINT_SEEN = 'soulsync-artist-map-hint';
const phone = () => window.innerWidth <= 760;
const touch = () => window.matchMedia?.('(pointer: coarse)').matches ?? false;
/** on a phone the six views don't fit: the one that's open is where you see it */
const intoSight = (tab: HTMLElement | null) =>
  tab?.scrollIntoView?.({ block: 'nearest', inline: 'center' });

export function MapPage(props: MapPageProps) {
  const { onClose, onOpenInfo, detailPath, onToast } = props;
  const { t } = useTranslation();
  const [view, setView] = useState(props.view);
  const [artist, setArtist] = useState(props.name ?? null);
  const [genre, setGenre] = useState<string | null>(null);
  const [shown, setShown] = useState<Shown>({ kind: 'overview' });
  const [sizeBy, setSizeBy] = useState<SizeBy>('known');
  const [links, setLinks] = useState<LinkMode>('strong');
  const [onlyWatched, setOnlyWatched] = useState(false);
  const [connecting, setConnecting] = useState<number | null>(null);
  const [menu, setMenu] = useState<{ dot: number; x: number; y: number } | null>(null);
  const [guide, setGuide] = useState(false);
  const [sheet, setSheet] = useState(false);
  const findRef = useRef<HTMLInputElement>(null);
  const stageRef = useRef<Stage | null>(null);
  const canWatch = usePermNotOff('music.watchlist');
  const refresh = useMapRefresh();
  const { previewing, preview, stopPreview } = usePreview(onToast);

  // a genre map needs a genre: the biggest one until you pick another
  const genres = useGenreList(view === 'genres');
  const firstGenre = genres.data?.state === 'ready' ? genres.data.genres[0]?.name : undefined;
  const about =
    view === 'explore' ? artist : view === 'genres' ? (genre ?? firstGenre ?? null) : null;
  const { found, retry } = useMap(view, about);
  const scene = found.state === 'ready' ? found.scene : null;
  const watched = useWatched(view === 'genre' || view === 'near' || view === 'new');

  // another map: what was picked on the old one means nothing here
  const [last, setLast] = useState(scene);
  if (scene && last !== scene) {
    setLast(scene);
    if (last?.view !== scene.view || last?.name !== scene.name) {
      setShown(
        scene.view === 'explore' && scene.dots.length
          ? { kind: 'artist', dot: 0 }
          : { kind: 'overview' },
      );
    } else setShown((was) => again(was, last, scene));
    setConnecting(null);
    setMenu(null);
  }

  const drawn = useMemo(
    () =>
      scene && {
        ...scene,
        dots: scene.dots.map((d) =>
          isWatched(d, watched) && !d.watched ? { ...d, watched: true } : d,
        ),
      },
    [scene, watched],
  );

  const go = (to: MapView) => {
    stopPreview();
    setView(to);
    setOnlyWatched(false);
    if (to === 'explore' && view !== 'explore') setArtist(props.view === 'explore' ? artist : null);
  };
  const explore = useCallback(
    (who: string) => {
      stopPreview();
      setArtist(who);
      setView('explore');
      setOnlyWatched(false);
      setMenu(null);
      setSheet(false);
    },
    [stopPreview],
  );

  const show = useCallback((next: Shown) => {
    setShown(next);
    setMenu(null);
    if (next.kind !== 'overview') setSheet(true);
    const stage = stageRef.current;
    if (next.kind === 'artist') stage?.flyToDot(next.dot);
    if (next.kind === 'island') stage?.flyToIsland(next.island);
    if (next.kind === 'path' && next.path) stage?.fitDots(next.path);
  }, []);

  const pick = useCallback(
    (dot: number) => {
      setMenu(null);
      if (dot < 0) {
        if (connecting === null) setShown({ kind: 'overview' });
        return;
      }
      if (connecting !== null && scene) {
        setConnecting(null);
        show({
          kind: 'path',
          from: connecting,
          to: dot,
          path: pathBetween(scene, connecting, dot),
        });
        return;
      }
      show({ kind: 'artist', dot });
    },
    [connecting, scene, show],
  );

  const watch = useCallback(
    async (
      who: { id: number | null; name: string; watch?: Card['watch'] },
      on: boolean,
    ): Promise<void> => {
      const done = await setWatched({ ...who, watch: who.watch ?? null }, on);
      if (!done) {
        onToast(
          t('discover.artistMap.toastWatchFailed', { defaultValue: 'Failed to update watchlist' }),
          'error',
        );
        return;
      }
      onToast(
        on
          ? t('discover.artistMap.toastAddedToWatchlist', {
              name: who.name,
              defaultValue: 'Added {{name}} to watchlist',
            })
          : t('discover.artistMap.toastRemovedFromWatchlist', {
              name: who.name,
              defaultValue: 'Removed {{name}} from watchlist',
            }),
        on ? 'success' : 'info',
      );
      refresh();
    },
    [onToast, refresh, t],
  );

  const actions: MapActions = {
    show,
    explore,
    connect: (dot) => {
      setConnecting(dot);
      setMenu(null);
      setSheet(false);
    },
    watch: (who, on) => void watch(who, on),
    play: (id, name) => {
      stopPreview();
      setMenu(null);
      void window.startArtistRadioById?.(id, name);
    },
    preview,
    info: (i, card) => {
      if (!drawn) return;
      const dot = drawn.dots[i];
      const ids = card?.ids ?? dot.ids;
      setMenu(null);
      stopPreview();
      onOpenInfo({
        id: dot.id ?? undefined,
        artist_name: dot.name,
        image_url: card?.pic ?? dot.pic ?? '',
        active_source: card?.watch?.source ?? '',
        active_source_id: card?.watch?.id ?? '',
        spotify_artist_id: ids.spotify ?? '',
        itunes_artist_id: ids.itunes ?? '',
        deezer_artist_id: ids.deezer ?? '',
        discogs_artist_id: ids.discogs ?? '',
        source_services: [],
        on_watchlist: dot.watched ? 1 : 0,
        _related: closest(drawn, i).map((n) => ({
          id: drawn.dots[n].id ?? drawn.dots[n].key,
          name: drawn.dots[n].name,
          image_url: drawn.dots[n].pic ?? '',
        })),
      });
    },
    genre: (name) => {
      setGenre(name);
      setSheet(false);
    },
  };

  const step = (by: number) => {
    if (!scene) return;
    if (view === 'genres' && genres.data?.state === 'ready') {
      const names = genres.data.genres.map((g) => g.name);
      setGenre(names[(names.indexOf(about ?? '') + by + names.length) % names.length]);
      return;
    }
    const order = scene.islands
      .map((_, g) => g)
      .filter((g) => g !== scene.loose)
      .sort((p, q) => scene.islands[q].n - scene.islands[p].n);
    if (!order.length) return;
    const now = shown.kind === 'island' ? order.indexOf(shown.island) : by > 0 ? -1 : 0;
    show({ kind: 'island', island: order[(now + by + order.length) % order.length] });
  };

  const escape = () => {
    if (guide) setGuide(false);
    else if (menu) setMenu(null);
    else if (connecting !== null) setConnecting(null);
    else if (shown.kind !== 'overview') setShown({ kind: 'overview' });
    else onClose();
  };
  const keys: Record<string, () => void> = {
    '/': () => findRef.current?.focus(),
    s: () => findRef.current?.focus(),
    f: () => stageRef.current?.fitAll(),
    '0': () => stageRef.current?.fitAll(),
    '+': () => stageRef.current?.zoomBy(1.6),
    '=': () => stageRef.current?.zoomBy(1.6),
    '-': () => stageRef.current?.zoomBy(1 / 1.6),
    h: () => setOnlyWatched((was) => !was),
    ArrowLeft: () => step(-1),
    ArrowRight: () => step(1),
    '?': () => setGuide((was) => !was),
    Escape: escape,
  };
  const keysRef = useRef(keys);
  useEffect(() => {
    keysRef.current = keys;
  });
  useEffect(() => {
    const press = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.defaultPrevented) return;
      const on = e.target as HTMLElement | null;
      if (on?.matches?.('input, textarea, select, [contenteditable]')) return;
      // the info window lies over the map: its keys are its own
      const over = document.querySelectorAll('.modal-overlay, dialog[open]');
      if ([...over].some((one) => one.getClientRects().length > 0)) return;
      const does = keysRef.current[e.key.length === 1 ? e.key.toLowerCase() : e.key];
      if (!does) return;
      e.preventDefault();
      does();
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, []);

  const placeholder = t('discover.map.find', { defaultValue: 'Find an artist' });
  return (
    <div className={styles.page} data-music-map={view}>
      <header className={styles.top}>
        <button
          type="button"
          className={styles.leave}
          onClick={onClose}
          title={t('discover.artistMap.overlayBackTitle', {
            defaultValue: 'Back to Discover (Esc)',
          })}
          aria-label={t('discover.artistMap.overlayBackAria', { defaultValue: 'Back to Discover' })}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M19 12H5m6-6-6 6 6 6" />
          </svg>
        </button>
        <nav
          className={styles.views}
          aria-label={t('discover.artistMap.hubTitle', { defaultValue: 'Artist Map' })}
        >
          {VIEWS.map((one) => (
            <button
              key={one}
              type="button"
              ref={one === view ? intoSight : undefined}
              aria-current={one === view ? 'page' : undefined}
              className={one === view ? `${styles.view} ${styles.viewOn}` : styles.view}
              onClick={() => go(one)}
            >
              {viewName(t, one)}
            </button>
          ))}
        </nav>
        <Finder
          scene={scene}
          placeholder={placeholder}
          inputRef={findRef}
          onDot={pick}
          onArtist={connecting === null ? explore : undefined}
        />
        <button
          type="button"
          className={styles.leave}
          onClick={() => setGuide(true)}
          title={t('discover.artistWeb.guideTitle', { defaultValue: 'Guide & shortcuts' })}
          aria-label={t('discover.artistWeb.guideAria', { defaultValue: 'Guide and shortcuts' })}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M9.2 9.2a2.9 2.9 0 1 1 4.2 2.6c-.9.5-1.4 1-1.4 2M12 17.2v.1" />
          </svg>
        </button>
      </header>

      <main className={styles.world}>
        {drawn && (
          <MapStage
            stageRef={stageRef}
            scene={drawn}
            shown={shown}
            sizeBy={sizeBy}
            links={links}
            onlyWatched={onlyWatched}
            onPick={pick}
            onMenu={(dot, x, y) => setMenu({ dot, x, y })}
          />
        )}
        {drawn && (
          <>
            <Legend scene={drawn} />
            <Controls
              scene={drawn}
              sizeBy={sizeBy}
              onSizeBy={setSizeBy}
              links={links}
              onLinks={setLinks}
              onlyWatched={onlyWatched}
              onOnlyWatched={setOnlyWatched}
            />
            <div className={styles.zoom}>
              <IconButton
                label={t('discover.artistMap.overlayZoomInTitle', { defaultValue: 'Zoom in (+)' })}
                onClick={() => stageRef.current?.zoomBy(1.6)}
                d="M12 5v14M5 12h14"
              />
              <IconButton
                label={t('discover.artistMap.overlayZoomOutTitle', {
                  defaultValue: 'Zoom out (-)',
                })}
                onClick={() => stageRef.current?.zoomBy(1 / 1.6)}
                d="M5 12h14"
              />
              <IconButton
                label={t('discover.artistMap.overlayFitTitle', { defaultValue: 'Fit to view (F)' })}
                onClick={() => stageRef.current?.fitAll()}
                d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"
              />
              <IconButton
                label={t('discover.map.previous', { defaultValue: 'Previous group (←)' })}
                onClick={() => step(-1)}
                d="m14.5 5.5-6.5 6.5 6.5 6.5"
              />
              <IconButton
                label={t('discover.map.next', { defaultValue: 'Next group (→)' })}
                onClick={() => step(1)}
                d="m9.5 5.5 6.5 6.5-6.5 6.5"
              />
            </div>
            <Hint gone={shown.kind !== 'overview'} />
          </>
        )}
        {connecting !== null && drawn && (
          <div className={styles.asking} role="status">
            <span>
              {t('discover.map.pickSecond', {
                name: drawn.dots[connecting].name,
                defaultValue: 'Pick another artist to see how {{name}} leads to them',
              })}
            </span>
            <button type="button" onClick={() => setConnecting(null)}>
              {t('discover.map.cancel', { defaultValue: 'Cancel' })}
            </button>
          </div>
        )}
        {!scene && (
          <Waiting
            view={view}
            found={view === 'explore' && !artist ? null : found}
            name={about}
            onRetry={retry}
            onExplore={explore}
          />
        )}
        {menu && drawn && (
          <Menu
            scene={drawn}
            at={menu}
            canWatch={canWatch}
            actions={actions}
            onClose={() => setMenu(null)}
          />
        )}
      </main>

      {drawn && (
        <aside
          className={sheet ? `${styles.panel} ${styles.panelOpen}` : styles.panel}
          aria-label={viewName(t, view)}
        >
          <button
            type="button"
            className={styles.handle}
            aria-expanded={sheet}
            aria-label={
              sheet
                ? t('discover.map.sheetDown', { defaultValue: 'Show the map' })
                : t('discover.map.sheetUp', { defaultValue: 'Show the list' })
            }
            onClick={() => setSheet((was) => !was)}
          />
          <MapPanel
            key={`${view}:${about ?? ''}`}
            scene={drawn}
            shown={shown}
            watched={watched}
            previewing={previewing}
            detailPath={detailPath}
            actions={actions}
          />
        </aside>
      )}
      {guide && <Guide onClose={() => setGuide(false)} />}
    </div>
  );
}

/** the same map came again with other numbers: find what was picked by its name */
function again(was: Shown, old: Scene, now: Scene): Shown {
  if (was.kind !== 'artist') return { kind: 'overview' };
  const key = old.dots[was.dot]?.key;
  const dot = now.dots.findIndex((d) => d.key === key);
  return dot < 0 ? { kind: 'overview' } : { kind: 'artist', dot };
}

function closest(scene: Scene, i: number): number[] {
  const { a, b, w } = scene.links;
  const near: [number, number][] = [];
  a.forEach((from, n) => {
    if (from === i) near.push([w[n], b[n]]);
    else if (b[n] === i) near.push([w[n], from]);
  });
  return near
    .sort((p, q) => q[0] - p[0])
    .slice(0, 12)
    .map((n) => n[1]);
}

// ── the canvas ──────────────────────────────────────────────────────────────

function readLook(of: HTMLElement): Look {
  const root = getComputedStyle(document.documentElement);
  const token = (name: string, instead: string) => root.getPropertyValue(name).trim() || instead;
  const mine = getComputedStyle(of);
  const ground = mine.backgroundColor;
  const [r = 0, g = 0, b = 0] = (ground.match(/[\d.]+/g) ?? []).map(Number);
  return {
    ink: token('--fg-rgb', '255, 255, 255'),
    accent: token('--accent-ink-rgb', token('--accent-rgb', '29, 185, 84')),
    gold: token('--gold-rgb', '251, 191, 36'),
    ground,
    light: r * 0.299 + g * 0.587 + b * 0.114 > 140,
    font: mine.fontFamily || 'sans-serif',
  };
}

function MapStage({
  stageRef,
  scene,
  shown,
  sizeBy,
  links,
  onlyWatched,
  onPick,
  onMenu,
}: {
  stageRef: React.RefObject<Stage | null>;
  scene: Scene;
  shown: Shown;
  sizeBy: SizeBy;
  links: LinkMode;
  onlyWatched: boolean;
  onPick: (dot: number) => void;
  onMenu: (dot: number, x: number, y: number) => void;
}) {
  const { t } = useTranslation();
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const [tip, setTip] = useState<number>(-1);
  const calls = useRef({ onPick, onMenu, t });
  useEffect(() => {
    calls.current = { onPick, onMenu, t };
  });

  useEffect(() => {
    const canvas = canvasRef.current!;
    const stage: Stage = new Stage(
      canvas,
      {
        onPick: (dot) => {
          setTip(-1);
          calls.current.onPick(dot);
        },
        onMenu: (dot, x, y) => {
          setTip(-1);
          calls.current.onMenu(dot, x, y);
        },
        onHover: (dot, x, y) => {
          setTip(dot);
          const box = tipRef.current;
          if (box && dot >= 0) {
            const flip = x > stage.room.width - stage.room.right - 260;
            box.style.transform = `translate(${flip ? x - 14 : x + 14}px, ${y + 16}px)${flip ? ' translateX(-100%)' : ''}`;
          }
        },
        onWant: (dots) => {
          const who = dots.map((i) => stage.scene!.dots[i]);
          void bringPictures(who).then(() => stage.pictureCame());
        },
      },
      { island: (of, g) => islandWords(calls.current.t, of, g) },
      (url) => thumb(url, 'grid'),
    );
    stageRef.current = stage;
    const measure = () => {
      const box = canvas.parentElement!.getBoundingClientRect();
      const small = phone();
      stage.setRoom({
        width: box.width,
        height: box.height,
        left: 0,
        right: 0,
        top: small ? 8 : 12,
        bottom: small ? 96 : 56,
      });
    };
    const paper = canvas.closest<HTMLElement>('[data-music-map]')!;
    const look = () => stage.setLook(readLook(paper));
    measure();
    look();
    const size = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(measure);
    size?.observe(canvas.parentElement!);
    // another theme or accent colour while the map is open
    const theme = new MutationObserver(look);
    theme.observe(document.documentElement, { attributes: true });
    void document.fonts?.ready.then(look);
    return () => {
      size?.disconnect();
      theme.disconnect();
      stage.stop();
      stageRef.current = null;
    };
  }, [stageRef]);

  // the same people in the same places (somebody was just watched): no new entrance
  const lastRef = useRef<Scene | null>(null);
  useEffect(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const last = lastRef.current;
    lastRef.current = scene;
    recall(scene.dots);
    if (last && last.links === scene.links && last.islands === scene.islands) stage.swapDots(scene);
    else stage.setScene(scene, sizeBy === 'known' ? undefined : sizesBy(scene, sizeBy));
    // sizes are set by the effect below when only they change
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scene, stageRef]);

  const firstSize = useRef(true);
  useEffect(() => {
    if (firstSize.current) {
      firstSize.current = false;
      return;
    }
    const stage = stageRef.current;
    if (stage?.scene) stage.setSizes(sizesBy(stage.scene, sizeBy));
  }, [sizeBy, stageRef]);

  useEffect(() => {
    let lit: Uint8Array | null = null;
    if (shown.kind === 'island') {
      lit = Uint8Array.from(scene.dots, (d) => (d.island === shown.island ? 1 : 0));
    }
    if (onlyWatched) lit = Uint8Array.from(scene.dots, (d) => (d.watched ? 1 : 0));
    stageRef.current?.setFocus({
      lit,
      links,
      selected: shown.kind === 'artist' ? shown.dot : -1,
      path: shown.kind === 'path' ? shown.path : null,
    });
  }, [scene, shown, links, onlyWatched, stageRef]);

  const dot = tip >= 0 ? scene.dots[tip] : undefined;
  return (
    <>
      <canvas ref={canvasRef} className={styles.canvas} aria-hidden="true" />
      <div ref={tipRef} className={dot ? `${styles.tip} ${styles.tipOn}` : styles.tip}>
        {dot && (
          <>
            <b>{dot.name}</b>
            <span>
              {[
                dot.genre,
                dot.watched &&
                  t('discover.artistMap.panelOnWatchlist', { defaultValue: 'On your watchlist' }),
                dot.id === null
                  ? t('discover.artistWeb.notInLibrary', { defaultValue: 'Not in your library' })
                  : t('discover.map.inLibrary', { defaultValue: 'In your library' }),
              ]
                .filter(Boolean)
                .join(' · ')}
            </span>
          </>
        )}
      </div>
    </>
  );
}

// ── what lies on the map ────────────────────────────────────────────────────

function IconButton({ label, onClick, d }: { label: string; onClick: () => void; d: string }) {
  return (
    <button type="button" title={label} aria-label={label} onClick={onClick}>
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <path d={d} />
      </svg>
    </button>
  );
}

function Legend({ scene }: { scene: Scene }) {
  const { t } = useTranslation();
  const mine = t('discover.map.inLibrary', { defaultValue: 'In your library' });
  const lines: [string, string][] = [];
  if (scene.view === 'new') {
    lines.push([styles.keyNew, t('discover.map.toDiscover', { defaultValue: 'To discover' })]);
    lines.push([styles.keyFaint, mine]);
  } else if (scene.view !== 'genre' && scene.view !== 'near') {
    lines.push([styles.keyMine, mine]);
    lines.push([
      styles.keyFaint,
      t('discover.artistWeb.notInLibrary', { defaultValue: 'Not in your library' }),
    ]);
  }
  if (scene.dots.some((d) => d.watched)) {
    lines.push([
      styles.keyWatched,
      t('discover.artistMap.panelOnWatchlist', { defaultValue: 'On your watchlist' }),
    ]);
  }
  if (!lines.length) return null;
  return (
    <ul className={styles.legend}>
      {lines.map(([look, words]) => (
        <li key={words}>
          <span className={`${styles.key} ${look}`} aria-hidden="true" />
          {words}
        </li>
      ))}
    </ul>
  );
}

function Controls({
  scene,
  sizeBy,
  onSizeBy,
  links,
  onLinks,
  onlyWatched,
  onOnlyWatched,
}: {
  scene: Scene;
  sizeBy: SizeBy;
  onSizeBy: (by: SizeBy) => void;
  links: LinkMode;
  onLinks: (links: LinkMode) => void;
  onlyWatched: boolean;
  onOnlyWatched: (on: boolean) => void;
}) {
  const { t } = useTranslation();
  const ofLibrary = scene.view === 'genre' || scene.view === 'near';
  return (
    <div className={styles.controls}>
      {ofLibrary && (
        <label>
          {t('discover.map.sizeBy', { defaultValue: 'Size' })}
          <select value={sizeBy} onChange={(e) => onSizeBy(e.target.value as SizeBy)}>
            <option value="known">
              {t('discover.map.sizeKnown', { defaultValue: 'How well known' })}
            </option>
            <option value="shelf">
              {t('discover.map.sizeShelf', { defaultValue: 'How much you have' })}
            </option>
            <option value="links">
              {t('discover.map.sizeLinks', { defaultValue: 'Connections' })}
            </option>
            <option value="bridges">
              {t('discover.map.sizeBridges', { defaultValue: 'Joins groups' })}
            </option>
          </select>
        </label>
      )}
      <label>
        {t('discover.map.lines', { defaultValue: 'Lines' })}
        <select value={links} onChange={(e) => onLinks(e.target.value as LinkMode)}>
          <option value="strong">
            {t('discover.map.linesStrong', { defaultValue: 'Strongest' })}
          </option>
          <option value="all">{t('discover.map.linesAll', { defaultValue: 'All' })}</option>
          <option value="none">{t('discover.map.linesNone', { defaultValue: 'None' })}</option>
        </select>
      </label>
      {scene.dots.some((d) => d.watched) && (
        <button
          type="button"
          aria-pressed={onlyWatched}
          className={onlyWatched ? styles.controlOn : undefined}
          onClick={() => onOnlyWatched(!onlyWatched)}
        >
          {t('discover.map.onlyWatched', { defaultValue: 'Only who you watch' })}
        </button>
      )}
    </div>
  );
}

function Hint({ gone }: { gone: boolean }) {
  const { t } = useTranslation();
  const [on, setOn] = useState(() => {
    try {
      return !localStorage.getItem(HINT_SEEN);
    } catch {
      return false;
    }
  });
  useEffect(() => {
    if (!on) return undefined;
    try {
      localStorage.setItem(HINT_SEEN, '1');
    } catch {
      // private window: it shows again next time
    }
    const id = setTimeout(() => setOn(false), 9000);
    return () => clearTimeout(id);
  }, [on]);
  if (!on || gone) return null;
  return (
    <button type="button" className={styles.hint} onClick={() => setOn(false)}>
      {touch()
        ? t('discover.map.hintTouch', {
            defaultValue: 'Drag to look around, pinch to get closer, and tap an artist.',
          })
        : t('discover.map.hint', {
            defaultValue: 'Drag to look around, scroll to get closer, and click an artist.',
          })}
    </button>
  );
}

function Menu({
  scene,
  at,
  canWatch,
  actions,
  onClose,
}: {
  scene: Scene;
  at: { dot: number; x: number; y: number };
  canWatch: boolean;
  actions: MapActions;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const ref = useRef<HTMLDivElement>(null);
  const [place, setPlace] = useState<CSSProperties>({ left: at.x, top: at.y });
  useEffect(() => {
    const box = ref.current;
    const room = box?.parentElement;
    if (!box || !room) return undefined;
    setPlace({
      left: Math.max(8, Math.min(at.x, room.clientWidth - box.offsetWidth - 8)),
      top: Math.max(8, Math.min(at.y, room.clientHeight - box.offsetHeight - 8)),
    });
    box.querySelector('button')?.focus({ preventScroll: true });
    const away = (e: PointerEvent) => {
      if (!box.contains(e.target as Node)) onClose();
    };
    window.addEventListener('pointerdown', away, true);
    return () => window.removeEventListener('pointerdown', away, true);
  }, [at, onClose]);
  const dot = scene.dots[at.dot];
  const does: [string, () => void][] = [
    [
      t('discover.artistMap.contextArtistInfo', { defaultValue: 'Artist Info' }),
      () => actions.info(at.dot, undefined),
    ],
    [
      t('discover.map.exploreHere', { defaultValue: 'Explore from here' }),
      () => actions.explore(dot.name),
    ],
    [t('discover.map.connect', { defaultValue: 'Connect to…' }), () => actions.connect(at.dot)],
  ];
  if (dot.id !== null) {
    does.unshift([
      t('discover.map.playRadio', { defaultValue: 'Play radio' }),
      () => actions.play(dot.id!, dot.name),
    ]);
  }
  if (canWatch) {
    const [source, id] = Object.entries(dot.ids)[0] ?? [];
    // taking somebody off needs the id the watchlist has, which their card knows
    if (!dot.watched && (dot.id !== null || id)) {
      does.push([
        t('discover.artistMap.contextWatchAdd', { defaultValue: 'Add to Watchlist' }),
        () => {
          onClose();
          actions.watch(
            { id: dot.id, name: dot.name, watch: dot.id === null ? { source, id } : null },
            true,
          );
        },
      ]);
    }
  }
  return (
    <div ref={ref} className={styles.menu} style={place} role="menu" aria-label={dot.name}>
      <b>{dot.name}</b>
      {does.map(([words, go]) => (
        <button key={words} type="button" role="menuitem" onClick={go}>
          {words}
        </button>
      ))}
    </div>
  );
}

function Waiting({
  view,
  found,
  name,
  onRetry,
  onExplore,
}: {
  view: MapView;
  /** null: the explorer, before anybody was picked */
  found: ReturnType<typeof useMap>['found'] | null;
  name: string | null;
  onRetry: () => void;
  onExplore: (name: string) => void;
}) {
  const { t } = useTranslation();
  const finder = (
    <Finder
      scene={null}
      placeholder={t('discover.artmapExplore.searchPlaceholder', {
        defaultValue: 'Search artists…',
      })}
      autoFocus
      onDot={() => {}}
      onArtist={onExplore}
    />
  );
  const say = (title: string, words?: string, more?: ReactNode) => (
    <div className={styles.waiting} role="status">
      <h2>{title}</h2>
      {words && <p>{words}</p>}
      {more}
    </div>
  );
  if (!found) return say(viewName(t, view), viewAbout(t, view), finder);
  if (found.state === 'building') {
    const done = Math.round(Math.min(0.98, found.done) * 100);
    return say(
      view === 'explore' && name
        ? t('discover.artistMap.loadingExploring', { name, defaultValue: 'Exploring {{name}}...' })
        : t('discover.map.building', { defaultValue: 'Drawing your map' }),
      done > 0
        ? t('discover.map.buildingWhy', {
            defaultValue: 'This is only slow the first time. After that it stays ready.',
          })
        : undefined,
      <span
        className={done > 0 ? styles.bar : `${styles.bar} ${styles.barUnsure}`}
        role="progressbar"
        aria-valuenow={done || undefined}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={t('discover.map.building', { defaultValue: 'Drawing your map' })}
      >
        <span style={done > 0 ? { width: `${done}%` } : undefined} />
      </span>,
    );
  }
  if (found.state === 'unknown') {
    return say(
      t('discover.map.unknown', { name, defaultValue: 'Nobody here knows “{{name}}”' }),
      t('discover.map.unknownWhy', { defaultValue: 'Check the spelling, or pick somebody else.' }),
      finder,
    );
  }
  if (found.state === 'empty') {
    if (view === 'explore') {
      return say(
        t('discover.map.alone', {
          name,
          defaultValue: 'Nobody is known to sound like {{name}} yet',
        }),
        undefined,
        finder,
      );
    }
    return say(
      t('discover.map.empty', { defaultValue: 'Nothing to draw yet' }),
      view === 'watchlist'
        ? t('discover.map.emptyWatchlist', {
            defaultValue:
              'Add artists to your watchlist and they show up here with others like them.',
          })
        : t('discover.map.emptyLibrary', {
            defaultValue: 'Add some music to your library and its artists show up here.',
          }),
    );
  }
  return say(
    t('discover.artistMap.loadFailed', { defaultValue: 'Failed to load artist map' }),
    undefined,
    <button type="button" className={`${styles.do} ${styles.doMain}`} onClick={onRetry}>
      {t('discover.map.retry', { defaultValue: 'Try again' })}
    </button>,
  );
}

function Guide({ onClose }: { onClose: () => void }) {
  const { t } = useTranslation();
  const closeRef = useRef<HTMLButtonElement>(null);
  useEffect(() => closeRef.current?.focus(), []);
  const keys: [string, string][] = [
    ['S', t('discover.map.find', { defaultValue: 'Find an artist' })],
    ['F', t('discover.artistMap.shortcutFit', { defaultValue: 'Fit to view' })],
    ['+ −', t('discover.artistMap.shortcutZoom', { defaultValue: 'Zoom in / out' })],
    ['← →', t('discover.map.guideArrows', { defaultValue: 'Previous or next group' })],
    ['H', t('discover.map.onlyWatched', { defaultValue: 'Only who you watch' })],
    ['Esc', t('discover.map.guideEsc', { defaultValue: 'One step back' })],
  ];
  return (
    <div
      className={styles.veil}
      onPointerDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <section
        className={styles.guide}
        role="dialog"
        aria-modal="true"
        aria-label={t('discover.artistWeb.guideTitle', { defaultValue: 'Guide & shortcuts' })}
      >
        <h2>{t('discover.artistWeb.guideTitle', { defaultValue: 'Guide & shortcuts' })}</h2>
        <dl>
          {VIEWS.map((view) => (
            <div key={view}>
              <dt>{viewName(t, view)}</dt>
              <dd>{viewAbout(t, view)}</dd>
            </div>
          ))}
        </dl>
        <p>
          {t('discover.map.guideMouse', {
            defaultValue:
              'Every circle is an artist, and the bigger it is, the better known they are. Click one for more, or right-click (hold on a phone) for a menu.',
          })}
        </p>
        <ul>
          {keys.map(([key, words]) => (
            <li key={key}>
              <kbd>{key}</kbd>
              {words}
            </li>
          ))}
        </ul>
        <button ref={closeRef} type="button" className={styles.do} onClick={onClose}>
          {t('discover.artistMap.close', { defaultValue: 'Close' })}
        </button>
      </section>
    </div>
  );
}

// ── hear them first ─────────────────────────────────────────────────────────

/** thirty seconds of somebody you don't have. the player goes on where it was */
function usePreview(onToast: MapPageProps['onToast']) {
  const { t } = useTranslation();
  const [previewing, setPreviewing] = useState<{ name: string; busy: boolean } | null>(null);
  const audio = useRef<HTMLAudioElement | null>(null);
  const turn = useRef(0);
  const stopPreview = useCallback(() => {
    turn.current++;
    audio.current?.pause();
    audio.current = null;
    setPreviewing(null);
  }, []);
  useEffect(
    () => () => {
      turn.current++;
      audio.current?.pause();
    },
    [],
  );
  const preview = async (who: { name: string; ids: Record<string, string> }) => {
    const playing = previewing?.name === who.name;
    stopPreview();
    if (playing) return;
    const mine = turn.current;
    setPreviewing({ name: who.name, busy: true });
    const by = who.ids.deezer ? `deezer=${who.ids.deezer}` : `name=${encodeURIComponent(who.name)}`;
    try {
      const answer = await fetch(`/api/graph/map/preview?${by}`);
      const said = (await answer.json()) as { success?: boolean; preview_url?: string };
      if (turn.current !== mine) return;
      if (!said.success || !said.preview_url) throw new Error('no preview');
      const sound = new Audio(said.preview_url);
      sound.addEventListener('ended', () => {
        if (audio.current === sound) stopPreview();
      });
      audio.current = sound;
      await sound.play();
      if (turn.current === mine) setPreviewing({ name: who.name, busy: false });
    } catch {
      if (turn.current !== mine) return;
      stopPreview();
      onToast(
        t('discover.artistWeb.previewBtnNone', { defaultValue: 'No preview available' }),
        'info',
      );
    }
  };
  return {
    previewing,
    preview: (who: Parameters<typeof preview>[0]) => void preview(who),
    stopPreview,
  };
}
