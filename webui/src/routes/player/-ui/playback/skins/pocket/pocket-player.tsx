/**
 * the player as a thing of its own: a glass and a wheel. the wheel goes through
 * the whole library, sets the volume and finds a place in the song, and every
 * key on it is a real one. upright, and on its side where a screen is low.
 */

import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  type CSSProperties,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from 'react';

import { visiting } from '@/platform/share-visit';

import { parseLrc, stanzas } from '../../../../-lib/lyrics';
import { lyricsQuery } from '../../../../-player.api';
import { oldLook } from '../../../../-skins/desktop/look';
import { clockWords } from '../../../../-skins/desktop/text';
import {
  EDGE,
  FRAME,
  measure,
  pocketLook,
  pocketStyle,
  shapeOf,
} from '../../../../-skins/pocket/look';
import { useLike } from '../../../music/song-actions';
import { notify } from '../../../notice';
import { useSections } from '../../../sections';
import { ChevronDownBigIcon } from '../../icons';
import { MARKABLE, useKeepMark } from '../../marks';
import { useChoices } from '../choices';
import { OldProvider } from '../desktop/parts';
import { useCovers, useMotor, useRoom, type WholeProps } from '../whole';
import { PocketGlass } from './glass';
import { PocketHands } from './hands';
import { PocketLibrary } from './library';
import { PocketProvider } from './parts';
import { PocketWheel } from './pocket-wheel';
import s from './pocket.module.css';

/** the words of the song, for the glass */
function useSung(item: NonNullable<WholeProps['state']['item']>) {
  const { data } = useQuery({
    ...lyricsQuery(item.id, item.missing ? item : null),
    enabled: item.type === 'track',
  });
  return useMemo(() => {
    const lines = data?.success ? parseLrc(data.enhanced || data.synced) : [];
    return { lines, letter: lines.length || !data?.success ? [] : stanzas(data.plain) };
  }, [data]);
}

export function PocketPlayer(props: WholeProps) {
  const { state, still, onClose, onSkins, onEq, onStats, keys } = props;
  const item = state.item!;
  const screen = useRef<HTMLDivElement>(null);
  const room = useRoom(screen);
  const motor = useMotor(props);
  const covers = useCovers(state);
  const look = useMemo(() => pocketLook(props.look), [props.look]);
  const shape = useMemo(() => shapeOf(room.w, room.h, room.sharp), [room]);
  const m = useMemo(() => measure(shape, look.dots, room.sharp), [shape, look.dots, room.sharp]);
  const old = useMemo(
    () => ({ look: oldLook(props.look), dot: look.dots ? m.g : 1, motor }),
    [props.look, look.dots, m.g, motor],
  );

  const [hands] = useState(() => new PocketHands());
  useSyncExternalStore(hands.subscribe, hands.read);
  useEffect(() => () => hands.dispose(), [hands]);

  const client = useQueryClient();
  const { music, podcasts, audiobooks, visiting: away } = useSections();
  const library = useMemo(
    () => new PocketLibrary(client, { music, podcasts, audiobooks, visiting: away }),
    [client, music, podcasts, audiobooks, away],
  );
  const shelves = useMemo(() => library.shelves(), [library]);
  const album = useMemo(
    () =>
      music && item.type === 'track' && item.parentId && item.parentTitle
        ? library.album(Number(item.parentId), item.parentTitle)
        : null,
    [library, music, item.type, item.parentId, item.parentTitle],
  );

  const like = useLike(item);
  const keepMark = useKeepMark();
  const mark = async () => {
    const at = state.position;
    const kept = await keepMark(item, { at, body: '', shared: false });
    if (kept) notify(`Marked at ${clockWords(at)}`);
    else notify("That mark couldn't be kept", 'error');
  };
  const onMark = MARKABLE.has(item.type) && !visiting() && !item.barred ? () => void mark() : null;
  const { song, sound } = useChoices({ state, onEq, onStats }, { like, onMark });
  const { lines, letter } = useSung(item);
  const sung = lines.length > 0 || letter.length > 0;

  hands.slides = !still && !look.dots;
  hands.fits = m.fits;
  hands.now = { state, shelves, album, sung, song, sound, onMark, onClose, onSkins };
  // the next song has none
  if (hands.face === 'words' && !sung) hands.face = 'song';

  useEffect(() => {
    keys.current = (e) => hands.key(e);
    return () => {
      keys.current = null;
    };
  }, [keys, hands]);

  const pocket = { p: props, hands, look, m, covers, liked: like.isLiked, lines, letter };
  const { u } = shape;
  const px = (n: number) => `${n}px`;
  const playing = state.status === 'playing' || state.status === 'buffering';
  return (
    <div
      ref={screen}
      className={s.place}
      style={
        {
          ...pocketStyle(look),
          '--u': px(u),
          '--g': px(m.g),
          '--wheel': px(shape.wheel),
          '--gap': px(shape.gap),
          '--edge': px(EDGE * u),
          '--rim': px(FRAME * u),
        } as CSSProperties
      }
      onWheel={(e) => hands.scrolled(e)}
    >
      {room.w ? (
        <OldProvider value={old}>
          <PocketProvider value={pocket}>
            <div
              className={s.case}
              data-shape={shape.tall ? 'tall' : 'wide'}
              style={{ left: shape.x, top: shape.y, width: shape.w, height: shape.h }}
            >
              <div className={s.front}>
                <Edge hands={hands} onClose={onClose} onSkins={onSkins} />
                <div className={s.frame}>
                  <div className={s.glass} style={{ width: shape.glass.w, height: shape.glass.h }}>
                    <PocketGlass />
                  </div>
                </div>
              </div>
              <PocketWheel hands={hands} playing={playing} />
            </div>
          </PocketProvider>
        </OldProvider>
      ) : null}
    </div>
  );
}

/** the top edge: put it away, its name, and the hold switch */
function Edge({
  hands,
  onClose,
  onSkins,
}: {
  hands: PocketHands;
  onClose: () => void;
  onSkins: () => void;
}) {
  return (
    <div className={s.edge}>
      <button
        type="button"
        className={s.away}
        aria-label="Back to the bar (keeps playing)"
        title="Put it away (keeps playing)"
        onClick={onClose}
        data-nav
      >
        <ChevronDownBigIcon />
      </button>
      <button type="button" className={s.name} title="Skins (s)" onClick={onSkins} data-nav>
        SoulSync
      </button>
      <button
        type="button"
        className={s.hold}
        role="switch"
        aria-checked={hands.hold}
        aria-label="Hold"
        title={hands.hold ? 'The wheel is off' : 'Turns the wheel off'}
        onClick={() => hands.setHold(!hands.hold)}
        data-nav
      >
        HOLD
        <span className={s.slot}>
          <span />
        </span>
      </button>
    </div>
  );
}
