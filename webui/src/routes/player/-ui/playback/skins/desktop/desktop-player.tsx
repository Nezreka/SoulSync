/**
 * the whole player as a program of 1995: a window with menus, tabs and keys
 * that go in. it can be dragged by its title bar and blown up, and everything
 * on it does what it says. left alone for a while, the monitor is its screen
 * saver.
 */

import {
  type CSSProperties,
  type PointerEvent,
  type ReactNode,
  type RefObject,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from 'react';

import { visiting } from '@/platform/share-visit';

import type { PlayerState } from '../../../../-engine/engine';
import type { QualityChipInfo } from '../../../../-lib/audio-quality';
import type { IconName } from '../../../../-skins/desktop/icons';
import type { Look } from '../../../../-skins/look';
import type { SeekMark } from '../../seek-bar';

import {
  AUTOMIX_MODES,
  autoMixModeLabel,
  setAutoMixMode,
  useAutoMixMode,
} from '../../../../-engine/automix';
import { useEqState } from '../../../../-engine/eq';
import { upcoming } from '../../../../-engine/queue';
import { setDesk, type Tab, TABS, useDesk } from '../../../../-skins/desktop/desk';
import { dotSize, oldLook, oldStyle } from '../../../../-skins/desktop/look';
import { Motor } from '../../../../-skins/desktop/motor';
import { showOf, SHOWS } from '../../../../-skins/desktop/shows';
import { clockWords } from '../../../../-skins/desktop/text';
import { DEFAULT_SKIN } from '../../../../-skins/shelf';
import { skins } from '../../../../-skins/store';
import { PlayerLink } from '../../../kit';
import { openAddToPlaylist } from '../../../music/add-to-playlist';
import { startsJourneys, useFetchSong, useLike } from '../../../music/song-actions';
import { openAdventure, startRadio } from '../../../music/sonic-adventure';
import { ListenTogetherButton } from '../../../social/listen-together';
import { sleepLeft, sleepOptions } from '../../controls';
import { useKeepMark } from '../../marks';
import { useOutputs } from '../../output-menu';
import { usePlayOn } from '../../play-on-menu';
import { QueueActions, QueueList } from '../../queue-list';
import { repeatLabel } from '../../repeat-button';
import { ChannelButtons } from '../../tuner';
import { getEngine } from '../../use-player';
import { useVisualOptions } from '../../visuals';
import sk from '../skins.module.css';
import s from './desktop.module.css';
import { BlockWave, Clocks, volumeKey, VolumeRail } from './gauges';
import { AboutPane, Glass, Monitor, MonitorPane, PicturePane, WordsPane } from './panes';
import {
  CornerKey,
  Lamp,
  OldCheck,
  type OldChoice,
  OldImage,
  OldKey,
  OldMenu,
  OldProvider,
  useOld,
} from './parts';

export interface WholeProps {
  state: PlayerState;
  look: Look;
  /** the cover, once it's here */
  art: HTMLImageElement | null;
  /** how loud the song is along its length, 0 to 1 */
  wave: readonly number[];
  marks: readonly SeekMark[];
  quality: QualityChipInfo | null;
  /** what it's doing, when that's more than playing: finding a file, an error, who's listening too */
  word: string | null;
  /** less motion was asked for */
  still: boolean;
  /** nobody has touched anything for a while */
  resting: boolean;
  /** the second a hand holds the song at */
  held: number | null;
  onHold: (seconds: number | null) => void;
  /** it gets every key first, and says whether it took it */
  keys: RefObject<((e: KeyboardEvent) => boolean) | null>;
  onClose: () => void;
  onSkins: () => void;
  onEq: () => void;
  onStats: () => void;
}

type Over = 'list' | 'queue' | 'leave' | 'mark';

/** the room there is, in css pixels, and how sharp the screen is */
function useRoom(ref: RefObject<HTMLElement | null>) {
  const [room, setRoom] = useState({ w: 0, h: 0, sharp: 1 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const read = () => {
      const w = el.clientWidth || window.innerWidth;
      const h = el.clientHeight || window.innerHeight;
      const sharp = window.devicePixelRatio || 1;
      setRoom((r) => (r.w === w && r.h === h && r.sharp === sharp ? r : { w, h, sharp }));
    };
    read();
    const seen = new ResizeObserver(read);
    seen.observe(el);
    window.addEventListener('resize', read);
    return () => {
      seen.disconnect();
      window.removeEventListener('resize', read);
    };
  }, [ref]);
  return room;
}

/** the window's place and shape on a screen of ``w`` x ``h`` dots */
export function shapeOf(w: number, h: number, full: boolean) {
  const tall = h > w * 0.9;
  const gap = tall || w < 720 ? 4 : 20;
  const wide = full && !tall ? w : Math.min(w - 2 * gap, tall ? 460 : 700);
  const high = full && !tall ? h : Math.min(h - 2 * gap, tall ? wide * 2 : 460);
  return {
    w: Math.floor(wide),
    h: Math.floor(high),
    tall,
    /** no room for words under the tools, or for the tools at all */
    low: tall ? high < 650 : high < 430,
  };
}

export function DesktopPlayer(props: WholeProps) {
  const { state, look, still, resting, wave } = props;
  const engine = getEngine();
  const screen = useRef<HTMLDivElement>(null);
  const { w, h, sharp } = useRoom(screen);
  const desk = useDesk();
  const motor = useRef<Motor>(null);
  motor.current ??= new Motor(engine);
  const playing = state.status === 'playing' || state.status === 'buffering';
  const dot = w ? dotSize(w, h, sharp) : 1;
  const colours = useMemo(() => oldLook(look), [look]);
  const old = useMemo(() => ({ look: colours, dot, motor: motor.current! }), [colours, dot]);

  useEffect(() => {
    const m = motor.current!;
    const at = state.duration > 0 ? state.position / state.duration : 0;
    m.playing = playing;
    m.still = still;
    m.quiet = wave.length ? wave[Math.min(wave.length - 1, Math.floor(at * wave.length))] : 0.5;
    if (playing) return;
    m.wake();
  });
  useEffect(() => motor.current!.wake(), [playing, still]);

  const covers = useMemo(() => {
    const { items, index } = state.queue;
    const all = [state.item!, ...items.slice(index + 1), ...items.slice(0, Math.max(0, index))];
    const urls = all.map((i) => i.artwork).filter((u): u is string => !!u);
    return [...new Set(urls)].slice(0, 8);
  }, [state.queue, state.item]);

  return (
    <div
      ref={screen}
      className={s.desk}
      style={{ ...oldStyle(colours), '--d': `${dot}px` } as CSSProperties}
    >
      {w ? (
        <OldProvider value={old}>
          <Program {...props} covers={covers} room={{ w, h, sharp }} />
          {resting && desk.saver && !still ? (
            <div className={s.saver} aria-hidden="true">
              <Glass show={desk.show} covers={covers} />
            </div>
          ) : null}
        </OldProvider>
      ) : null}
    </div>
  );
}

function Program({
  room,
  covers,
  ...p
}: WholeProps & { room: { w: number; h: number; sharp: number }; covers: readonly string[] }) {
  const { state, wave, quality } = p;
  const item = state.item!;
  const engine = getEngine();
  const { dot } = useOld();
  const desk = useDesk();
  const [full, setFull] = useState(false);
  const [big, setBig] = useState(false);
  const [menu, setMenu] = useState<number | null>(null);
  const [over, setOver] = useState<Over | null>(null);
  const [place, setPlace] = useState({ x: 0, y: 0 });
  const like = useLike(item);
  const mayMark = !visiting() && !item.barred;
  const playing = state.status === 'playing' || state.status === 'buffering';
  const at = p.held ?? state.position;

  const shape = shapeOf(room.w / dot, room.h / dot, full);
  const { tall, low } = shape;
  const snap = (v: number) => Math.round(v * room.sharp) / room.sharp;
  const wide = shape.w * dot;
  const high = shape.h * dot;
  const drags = !tall && !full;
  // wherever it was dragged, its title bar stays in reach
  const reach = 60 * dot;
  const left = snap(
    Math.min(room.w - reach, Math.max(reach - wide, (room.w - wide) / 2 + (drags ? place.x : 0))),
  );
  const top = snap(
    Math.min(room.h - 26 * dot, Math.max(0, (room.h - high) / 2 + (drags ? place.y : 0))),
  );

  const back = () => {
    if (over) setOver(null);
    else if (menu !== null) setMenu(null);
    else setBig(false);
  };
  const page = (tab: Tab) => {
    setBig(false);
    setDesk({ tab });
  };

  const { keys } = p;
  useEffect(() => {
    keys.current = (e) => {
      if (volumeKey(e, state.volume)) return true;
      if (e.key === 'l') page('words');
      else if (e.key === 'q') setOver((o) => (o === 'queue' ? null : 'queue'));
      else if (e.key === 'b' && mayMark) setOver('mark');
      else if (e.key === 'Escape' && (over || big)) back();
      else return false;
      return true;
    };
    return () => {
      keys.current = null;
    };
  });

  // a click anywhere else shuts a menu and the list
  const win = useRef<HTMLDivElement>(null);
  const lies = menu !== null || over === 'list';
  useEffect(() => {
    if (!lies) return;
    const shut = (e: globalThis.PointerEvent) => {
      if ((e.target as HTMLElement | null)?.closest?.('[data-old-menu]')) return;
      setMenu(null);
      setOver((o) => (o === 'list' ? null : o));
    };
    document.addEventListener('pointerdown', shut, true);
    return () => document.removeEventListener('pointerdown', shut, true);
  }, [lies]);

  const menus = useMenus(p, { like, page, big, setBig, setOver, mayMark });
  const names = useRef<(HTMLButtonElement | null)[]>([]);
  const beside = (by: 1 | -1) =>
    setMenu((m) => (m === null ? m : (m + by + menus.length) % menus.length));

  const drag = useRef<{ x: number; y: number } | null>(null);
  const grab = {
    onPointerDown: (e: PointerEvent<HTMLDivElement>) => {
      if (!drags || e.button !== 0 || (e.target as HTMLElement).closest('button')) return;
      e.currentTarget.setPointerCapture(e.pointerId);
      // from where it really is, not from where it was pulled to
      drag.current = {
        x: e.clientX - (left - (room.w - wide) / 2),
        y: e.clientY - (top - (room.h - high) / 2),
      };
    },
    onPointerMove: (e: PointerEvent<HTMLDivElement>) => {
      if (drag.current) setPlace({ x: e.clientX - drag.current.x, y: e.clientY - drag.current.y });
    },
    onPointerUp: () => (drag.current = null),
    onPointerCancel: () => (drag.current = null),
    onDoubleClick: (e: React.MouseEvent) => {
      if (!tall && !(e.target as HTMLElement).closest('button')) setFull((v) => !v);
    },
  };

  const tools =
    low && !tall ? null : (
      <>
        <div className={s.tools} data-low={low ? 'true' : undefined}>
          <Tool icon="queue" label="Queue" onClick={() => setOver('queue')} />
          <Tool icon="lyrics" label="Lyrics" onClick={() => page('words')} />
          <Tool icon="equalizer" label="Equalizer" onClick={p.onEq} />
          <Tool
            icon="monitor"
            label="Monitor"
            onClick={() => {
              setDesk({ tab: 'monitor' });
              setBig(true);
            }}
          />
          <Tool icon="skins" label="Skins" onClick={p.onSkins} />
        </div>
        <hr className={s.groove} />
      </>
    );
  const pages = (
    <div className={s.pages}>
      <div className={s.tabs} role="tablist" aria-label="What it shows">
        {TABS.map((t) => (
          <button
            key={t.key}
            type="button"
            role="tab"
            aria-selected={desk.tab === t.key}
            onClick={() => page(t.key)}
            data-nav
          >
            <OldImage name={t.key} />
            {t.label}
          </button>
        ))}
      </div>
      <div className={s.page} role="tabpanel">
        {desk.tab === 'monitor' ? (
          <MonitorPane show={desk.show} covers={covers} onBig={() => setBig(true)} />
        ) : desk.tab === 'words' && !item.barred ? (
          <WordsPane state={state} />
        ) : desk.tab === 'about' ? (
          <AboutPane state={state} quality={quality} />
        ) : (
          <PicturePane
            art={p.art}
            colours={desk.colours}
            like={
              like.song && !visiting() && !item.barred
                ? { on: like.isLiked, busy: like.busy, toggle: () => void like.toggle() }
                : null
            }
          />
        )}
      </div>
    </div>
  );
  const player = (
    <div className={s.player}>
      <Fields
        state={state}
        up={tall}
        joined={low && tall}
        open={over === 'list'}
        onOpen={() => setOver((o) => (o === 'list' ? null : 'list'))}
        onLeave={p.onClose}
      />
      <Clocks at={at} duration={state.duration} />
      <BlockWave
        wave={wave}
        at={at}
        duration={state.duration}
        marks={p.marks}
        fade={
          state.transitionPlan && state.transitionPlan.fadeSec > 0 && state.duration > 0
            ? state.transitionPlan.mixOutSec / state.duration
            : null
        }
        onHold={p.onHold}
        onSeek={(t) => engine.seek(t)}
      />
      <Keys state={state} playing={playing} />
      <VolumeRail volume={state.volume} muted={state.muted} />
    </div>
  );

  return (
    <div
      ref={win}
      className={s.window}
      style={{ left, top, width: wide, height: high }}
      data-shape={tall ? 'tall' : 'wide'}
      data-full={full && !tall ? 'true' : undefined}
    >
      <div className={s.title} data-drags={drags ? 'true' : undefined} {...grab}>
        <OldImage name="mark" />
        <h1>{item.title} - SoulSync</h1>
        <CornerKey what="down" label="Back to the bar (keeps playing)" onClick={p.onClose} />
        {tall ? (
          <CornerKey
            what={big ? 'less' : 'full'}
            label={big ? 'Back to the window' : 'Monitor in the whole window'}
            onClick={() => setBig((v) => !v)}
          />
        ) : (
          <CornerKey
            what={full ? 'less' : 'full'}
            label={full ? 'Back to its size' : 'As big as the screen'}
            onClick={() => setFull((v) => !v)}
          />
        )}
        <CornerKey what="close" label="Leave this skin" onClick={() => setOver('leave')} />
      </div>
      <div className={s.menubar} role="menubar" aria-label="Menus" data-old-menu="true">
        {menus.map(([name, choices], i) => (
          <span key={name} className={s.menuOf}>
            <button
              ref={(el) => {
                names.current[i] = el;
              }}
              type="button"
              role="menuitem"
              aria-haspopup="menu"
              aria-expanded={menu === i}
              onClick={() => setMenu((m) => (m === i ? null : i))}
              onPointerEnter={(e) =>
                e.pointerType === 'mouse' && setMenu((m) => (m === null ? m : i))
              }
              data-nav
            >
              {name}
            </button>
            {menu === i ? (
              <OldMenu
                label={name}
                choices={choices}
                onBeside={beside}
                onDone={(shut) => {
                  setMenu(null);
                  if (shut) names.current[i]?.focus();
                }}
              />
            ) : null}
          </span>
        ))}
        <span className={s.channels}>
          <ChannelButtons state={state} />
        </span>
      </div>
      <hr className={s.groove} />
      {big ? (
        <div className={s.whole}>
          <Monitor show={desk.show} covers={covers} big onClick={() => setBig(false)} />
        </div>
      ) : tall ? (
        <>
          {tools}
          {pages}
          {player}
        </>
      ) : (
        <>
          {tools}
          <div className={s.halves}>
            {pages}
            {player}
          </div>
        </>
      )}
      <Status {...p} playing={playing} onSleep={() => engine.setSleep(null)} />

      {over === 'queue' ? (
        <Inner title="Queue" icon="song" className={s.queueBox} onClose={() => setOver(null)}>
          <QueuePage state={state} />
        </Inner>
      ) : null}
      {over === 'leave' ? (
        <Inner title="SoulSync" className={s.ask} asks onClose={() => setOver(null)}>
          <div className={s.askText}>
            <OldImage name="monitor" />
            <p>Do you want to leave 1995 and go back to the usual player?</p>
          </div>
          <div className={s.askKeys}>
            <OldKey label="Yes" onClick={() => skins.set(DEFAULT_SKIN)}>
              Yes
            </OldKey>
            <OldKey label="No" onClick={() => setOver(null)}>
              <strong>No</strong>
            </OldKey>
          </div>
        </Inner>
      ) : null}
      {over === 'mark' ? <MarkBox state={state} onClose={() => setOver(null)} /> : null}
    </div>
  );
}

function Tool({ icon, label, onClick }: { icon: IconName; label: string; onClick: () => void }) {
  return (
    <button type="button" className={s.tool} title={label} onClick={onClick} data-nav>
      <span className={s.toolPicture}>
        <OldImage name={icon} />
      </span>
      <span className={s.toolName}>{label}</span>
    </button>
  );
}

/** the menus. what a song can do is what the usual player has around it */
function useMenus(
  p: WholeProps,
  w: {
    like: ReturnType<typeof useLike>;
    page: (tab: Tab) => void;
    big: boolean;
    setBig: (on: boolean) => void;
    setOver: (over: Over | null) => void;
    mayMark: boolean;
  },
): [string, OldChoice[]][] {
  const { state } = p;
  const item = state.item!;
  const engine = getEngine();
  const desk = useDesk();
  const eq = useEqState();
  const mix = useAutoMixMode();
  const missing = useFetchSong(item);
  const alone = !visiting() && !state.room;
  const playOn = usePlayOn(state, alone && !item.missing);
  const outputs = useOutputs();
  const visuals = useVisualOptions();
  const { song, isLiked, busy, toggle } = w.like;
  const own = !visiting() && !item.barred && !!song;
  const eqOn = eq.profiles[eq.device].enabled;
  const curve = (o: ReturnType<typeof sleepOptions>[number]): OldChoice => ({
    key: o.key,
    label: o.label,
    detail: o.hint,
    title: o.detail,
    on: o.selected ?? false,
    keepOpen: o.keepOpen,
    onPick: o.onSelect,
  });
  const { repeat } = state.queue;
  const songMenu: (OldChoice | false)[] = [
    own && {
      key: 'like',
      label: 'Liked',
      on: isLiked,
      keepOpen: true,
      disabled: busy,
      onPick: () => void toggle(),
    },
    own && { key: 'add', label: 'Add to playlist...', onPick: () => openAddToPlaylist([song]) },
    own &&
      startsJourneys(item) && {
        key: 'radio',
        label: 'Start radio',
        line: true,
        onPick: () => void startRadio(item),
      },
    own &&
      startsJourneys(item) && {
        key: 'trip',
        label: 'Sonic adventure...',
        onPick: () => openAdventure(item),
      },
    own &&
      missing.offered && {
        key: 'get',
        label: 'Get it for your library',
        disabled: missing.asked,
        onPick: missing.fetch,
      },
    w.mayMark && {
      key: 'mark',
      label: 'Mark this moment...',
      detail: 'B',
      line: true,
      onPick: () => w.setOver('mark'),
    },
    { key: 'stats', label: 'Stats for nerds', line: !w.mayMark, onPick: p.onStats },
    { key: 'stop', label: 'Stop and close', line: true, onPick: () => engine.stop() },
  ];
  const soundMenu: (OldChoice | false)[] = [
    {
      key: 'shuffle',
      label: 'Shuffle',
      on: state.queue.shuffle,
      keepOpen: true,
      disabled: state.room,
      onPick: () => engine.toggleShuffle(),
    },
    {
      key: 'repeat',
      label: 'Repeat',
      detail: { off: 'Off', all: 'All', one: 'This song', endless: 'Endless' }[repeat],
      title: repeatLabel(state),
      on: repeat !== 'off',
      keepOpen: true,
      disabled: state.room,
      onPick: () => engine.cycleRepeat(),
    },
    alone && {
      key: 'mix',
      label: 'AutoMix',
      detail: autoMixModeLabel(mix),
      more: AUTOMIX_MODES.map((m) => ({
        key: m,
        label: autoMixModeLabel(m),
        on: m === mix,
        onPick: () => {
          setAutoMixMode(m);
          engine.refreshTransitionPlan();
        },
      })),
    },
    {
      key: 'eq',
      label: 'Equalizer...',
      detail: eqOn ? 'On' : 'Off',
      line: true,
      onPick: p.onEq,
    },
    {
      key: 'sleep',
      label: 'Sleep timer',
      detail: sleepLeft(state) ?? 'Off',
      more: sleepOptions(state).map(curve),
    },
    alone &&
      !item.missing && {
        key: 'on',
        label: 'Play on',
        detail: playOn.handedTo ?? undefined,
        line: true,
        more: playOn.options.map(curve),
      },
    !!outputs && {
      key: 'out',
      label: 'Play through',
      line: !alone || !!item.missing,
      more: outputs.options.map(curve),
    },
  ];
  const viewMenu: OldChoice[] = [
    ...TABS.map((t) => ({
      key: t.key,
      label: t.label,
      on: desk.tab === t.key && !w.big,
      onPick: () => w.page(t.key),
    })),
    {
      key: 'big',
      label: 'Monitor, whole window',
      on: w.big,
      line: true,
      onPick: () => w.setBig(!w.big),
    },
    {
      key: 'show',
      label: 'On the monitor',
      detail: showOf(desk.show).label,
      more: SHOWS.map((x) => ({
        key: x.key,
        label: x.label,
        on: x.key === desk.show,
        keepOpen: true,
        onPick: () => setDesk({ show: x.key }),
      })),
    },
    {
      key: 'saver',
      label: 'Screen saver',
      title: 'After a while with nobody here, the monitor takes the whole screen',
      on: desk.saver,
      keepOpen: true,
      onPick: () => setDesk({ saver: !desk.saver }),
    },
    { key: 'visuals', label: 'Behind the window', line: true, more: visuals.map(curve) },
    { key: 'queue', label: 'Queue', detail: 'Q', onPick: () => w.setOver('queue') },
    { key: 'skins', label: 'Skins...', detail: 'S', onPick: p.onSkins },
  ];
  const real = (all: (OldChoice | false)[]) => all.filter((c): c is OldChoice => !!c);
  return [
    ['Song', real(songMenu)],
    ['Sound', real(soundMenu)],
    ['View', viewMenu],
  ];
}

/** the song in three fields. the first one opens what's next, like a drawer */
function Fields({
  state,
  up,
  joined,
  open,
  onOpen,
  onLeave,
}: {
  state: PlayerState;
  /** there's more room above it */
  up: boolean;
  /** artist and album in one field */
  joined: boolean;
  open: boolean;
  onOpen: () => void;
  onLeave: () => void;
}) {
  const item = state.item!;
  const engine = getEngine();
  const next = open ? upcoming(state.queue).slice(0, 100) : [];
  const album = item.parentTitle ? (
    item.href ? (
      <PlayerLink href={item.href} onClick={onLeave} data-nav>
        {item.parentTitle}
      </PlayerLink>
    ) : (
      item.parentTitle
    )
  ) : null;
  return (
    <div className={s.fields}>
      <div className={s.field} data-old-menu="true">
        <span>Track:</span>
        <button
          type="button"
          className={s.drawer}
          aria-label={`${item.title}, what’s next`}
          title="What's next"
          aria-expanded={open}
          onClick={onOpen}
          data-nav
        >
          <OldImage name="song" />
          <strong>{item.title}</strong>
          <span className={s.arrow} aria-hidden="true" />
        </button>
        {open ? (
          <div className={s.list} data-up={up ? 'true' : undefined} aria-label="What's next">
            {next.map(({ item: song, index }) => (
              <button
                key={index}
                type="button"
                onClick={() => {
                  onOpen();
                  engine.jump(index);
                }}
                data-nav
              >
                <OldImage name="song" />
                <span>{song.title}</span>
                <em>{song.subtitle}</em>
              </button>
            ))}
            {next.length ? null : <p>Nothing comes after this one</p>}
          </div>
        ) : null}
      </div>
      {item.subtitle ? (
        <div className={s.field}>
          <span>Artist:</span>
          <div className={s.value}>
            <OldImage name="artist" />
            <span>
              {item.subtitle}
              {joined && album ? <>, {album}</> : null}
            </span>
          </div>
        </div>
      ) : null}
      {album && !(joined && item.subtitle) ? (
        <div className={s.field}>
          <span>Album:</span>
          <div className={s.value}>
            <OldImage name="album" />
            <span>{album}</span>
          </div>
        </div>
      ) : null}
    </div>
  );
}

function Keys({ state, playing }: { state: PlayerState; playing: boolean }) {
  const engine = getEngine();
  const { repeat, shuffle } = state.queue;
  return (
    <div className={s.keys}>
      <OldKey
        label="Shuffle"
        className={s.narrow}
        on={shuffle}
        disabled={state.room}
        onClick={() => engine.toggleShuffle()}
      >
        <OldImage name="mix" />
      </OldKey>
      <OldKey label="Previous" onClick={() => engine.previous()}>
        <OldImage name="previous" />
      </OldKey>
      <OldKey label={playing ? 'Pause' : 'Play'} className={s.play} onClick={() => engine.toggle()}>
        <OldImage name={playing ? 'pause' : 'play'} />
      </OldKey>
      <OldKey label="Next" onClick={() => engine.next()}>
        <OldImage name="next" />
      </OldKey>
      <OldKey
        label={repeatLabel(state)}
        className={s.narrow}
        on={repeat !== 'off'}
        disabled={state.room}
        onClick={() => engine.cycleRepeat()}
      >
        <OldImage name={repeat === 'one' || repeat === 'endless' ? 'again1' : 'again'} />
      </OldKey>
    </div>
  );
}

function Status({
  state,
  playing,
  word,
  quality,
  onStats,
  onSleep,
}: WholeProps & { playing: boolean; onSleep: () => void }) {
  const { items, index } = state.queue;
  const left = sleepLeft(state);
  return (
    <div className={s.status}>
      <span className={s.cell} role="status">
        <OldImage name={playing ? 'run' : 'rest'} />
        <span>
          {word ??
            (!playing
              ? 'Paused'
              : items.length > 1
                ? `Track ${index + 1} of ${items.length}`
                : 'Playing')}
        </span>
      </span>
      {left ? (
        <button
          type="button"
          className={s.cell}
          title="Turn the sleep timer off"
          onClick={onSleep}
          data-nav
        >
          <OldImage name="moon" />
          {left}
        </button>
      ) : null}
      {quality ? (
        <button type="button" className={s.cell} title="Stats for nerds" onClick={onStats} data-nav>
          <Lamp on={playing} />
          {quality.label.split(' · ')[0]}
        </button>
      ) : null}
    </div>
  );
}

/** a window in the window */
function Inner({
  title,
  icon,
  className,
  asks,
  onClose,
  children,
}: {
  title: string;
  icon?: IconName;
  className: string;
  /** nothing else can be used until it's answered */
  asks?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (asks)
      box.current
        ?.querySelector<HTMLElement>('input, strong')
        ?.closest<HTMLElement>('input, button')
        ?.focus();
  }, [asks]);
  return (
    <div
      ref={box}
      className={`${s.inner} ${className}`}
      role="dialog"
      aria-label={title}
      aria-modal={asks}
      onKeyDown={(e) => {
        if (!asks || e.key !== 'Escape') return;
        e.stopPropagation();
        onClose();
      }}
    >
      <div className={s.title}>
        {icon ? <OldImage name={icon} /> : null}
        <h2>{title}</h2>
        <CornerKey what="close" label={asks ? 'Never mind' : `Close ${title}`} onClick={onClose} />
      </div>
      {children}
    </div>
  );
}

/** the queue is the player's own, with everything it can do, on this window's paper */
function QueuePage({ state }: { state: PlayerState }) {
  const { look } = useOld();
  const on = (c: readonly number[]) => c.slice(0, 3).map(Math.round).join(', ');
  const paper = {
    '--sk-ink': on(look.paperInk),
    '--sk-ground': on(look.paper),
    '--sk-accent': on(look.title),
    '--sk-bright': on(look.title),
    '--sk-on-ink': on(look.paper),
    '--sk-raise': on(look.near),
  } as CSSProperties;
  const some = upcoming(state.queue).length > 0;
  return (
    <div className={`${sk.skinned} ${s.queue}`} style={paper}>
      {visiting() ? null : (
        <div className={s.queueTop}>
          <QueueActions state={state} />
          <ListenTogetherButton />
        </div>
      )}
      {some ? <QueueList state={state} times /> : <p>Nothing comes after this one</p>}
    </div>
  );
}

/** a mark on the song, with a word if you like */
function MarkBox({ state, onClose }: { state: PlayerState; onClose: () => void }) {
  const [at] = useState(state.position);
  const [body, setBody] = useState('');
  const [shared, setShared] = useState(false);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState(false);
  const keepMark = useKeepMark();
  const keep = async () => {
    setBusy(true);
    setFailed(false);
    if (await keepMark(state.item!, { at, body, shared })) return onClose();
    setBusy(false);
    setFailed(true);
  };
  return (
    <Inner title={`Mark ${clockWords(at)}`} className={s.ask} asks onClose={onClose}>
      <form
        className={s.markForm}
        onSubmit={(e) => {
          e.preventDefault();
          void keep();
        }}
      >
        <label>
          A note, if you like:
          <input value={body} maxLength={1000} onChange={(e) => setBody(e.target.value)} />
        </label>
        <OldCheck label="Let others see it" on={shared} onPick={() => setShared((v) => !v)} />
        {failed ? <p>That mark couldn&apos;t be kept. Try again.</p> : null}
      </form>
      <div className={s.askKeys}>
        <OldKey label="Keep it" disabled={busy} onClick={() => void keep()}>
          Keep it
        </OldKey>
        <OldKey label="Cancel" onClick={onClose}>
          Cancel
        </OldKey>
      </div>
    </Inner>
  );
}
