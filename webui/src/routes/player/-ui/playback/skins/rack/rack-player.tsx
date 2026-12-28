/**
 * the player as a stack of hi-fi: a disc deck, an equalizer and an amplifier.
 * nothing on it is painted on: the sliders are the equalizer's own ten, the
 * knobs its effects and the volume, the needles the song's left and right.
 */

import { type CSSProperties, useEffect, useMemo, useRef, useState } from 'react';

import { visiting } from '@/platform/share-visit';

import { oldLook } from '../../../../-skins/desktop/look';
import { clockWords } from '../../../../-skins/desktop/text';
import {
  KEYS,
  LOW,
  PAD,
  rackLook,
  rackShape,
  rackStyle,
  SHARES,
  WOOD,
} from '../../../../-skins/rack/look';
import { useLike } from '../../../music/song-actions';
import { notify } from '../../../notice';
import { MARKABLE, useKeepMark } from '../../marks';
import { useChoices } from '../choices';
import { OldProvider } from '../desktop/parts';
import { useMotor, useRoom, useSung, type WholeProps } from '../whole';
import { Amplifier } from './amplifier';
import { Deck } from './deck';
import { Equalizer } from './equalizer';
import { RackProvider } from './parts';
import s from './rack.module.css';
import { SPEAKERS, Tray, type TrayPage } from './tray';

export function RackPlayer(props: WholeProps) {
  const { state, onEq, onStats, keys } = props;
  const item = state.item!;
  const screen = useRef<HTMLDivElement>(null);
  const room = useRoom(screen);
  // needles and a disc at thirty pictures a second look like a film of them
  const motor = useMotor(props, 0);
  const look = useMemo(() => rackLook(props.look), [props.look]);
  const shape = useMemo(() => rackShape(room.w, room.h, room.sharp), [room]);
  const old = useMemo(
    () => ({ look: oldLook(props.look), dot: shape.dot, motor }),
    [props.look, shape.dot, motor],
  );
  const rack = { p: props, look, shape, motor };

  const like = useLike(item);
  const keepMark = useKeepMark();
  const mark = async () => {
    const at = state.position;
    const kept = await keepMark(item, { at, body: '', shared: false });
    if (kept) notify(`Marked at ${clockWords(at)}`);
    else notify("That mark couldn't be kept", 'error');
  };
  const own = !visiting() && !item.barred;
  const onMark = MARKABLE.has(item.type) && own ? () => void mark() : null;
  const { song, sound } = useChoices({ state, onEq, onStats }, { like, onMark });
  const { lines, letter } = useSung(item);
  const sung = (lines.length > 0 || letter.length > 0) && !item.barred;

  const [page, setPage] = useState<TrayPage | null>(null);
  // the next song may have no words
  const tray = page?.kind === 'lyrics' && !sung ? null : page;
  const toggle = (kind: 'queue' | 'lyrics') => setPage(tray?.kind === kind ? null : { kind });
  const menu = (...path: string[]) => setPage({ kind: 'menu', path });
  const choices = [
    ...(sung
      ? [
          {
            key: 'words',
            label: 'Lyrics',
            onPick: () => setPage({ kind: 'lyrics' }),
            keepOpen: true,
          },
        ]
      : []),
    ...song.map((c, i) => (i || !sung ? c : { ...c, line: true })),
    ...sound.map((c, i) => (i ? c : { ...c, line: true })),
  ];
  const speakers = ['on', 'out'].map((k) => sound.find((c) => c.key === k));

  useEffect(() => {
    keys.current = (e) => {
      if (e.key === 'q') toggle('queue');
      else if (e.key === 'l') {
        if (sung) toggle('lyrics');
      } else if (e.key === 'Escape' && tray) {
        const up = tray.kind === 'menu' && tray.path.length > 0 ? tray.path.slice(0, -1) : null;
        setPage(up ? { kind: 'menu', path: up } : null);
      } else return false;
      return true;
    };
    return () => {
      keys.current = null;
    };
  });

  const px = (n: number) => `${n}px`;
  const [deck, eq, amp] = SHARES[shape.kind];
  return (
    <div
      ref={screen}
      className={s.place}
      style={
        {
          ...rackStyle(look),
          '--m': px(shape.u),
          '--dot': px(shape.dot),
          '--wood': px(WOOD * shape.u),
          '--pad': px(PAD[shape.kind] * shape.u),
          '--keys': px(KEYS[shape.kind] * shape.u),
          '--low': px(LOW * shape.u),
          '--disc': px(shape.disc),
          '--big': px(shape.big),
          '--small': px(shape.small),
          '--deck': `${deck}fr`,
          '--eq': `${eq}fr`,
          '--amp': `${amp}fr`,
        } as CSSProperties
      }
    >
      {room.w ? (
        <OldProvider value={old}>
          <RackProvider value={rack}>
            <div
              className={s.stack}
              data-kind={shape.kind}
              style={{ width: shape.w, height: shape.h }}
            >
              <Deck
                liked={like.isLiked}
                onLike={own && like.song && !like.busy ? () => void like.toggle() : null}
                lines={lines}
                sung={sung}
                onQueue={() => toggle('queue')}
                onWords={() => toggle('lyrics')}
                onMenu={menu}
              />
              <div className={s.under} inert={tray !== null}>
                <Equalizer />
                <Amplifier
                  elsewhere={!!speakers[0]?.detail}
                  menu={tray?.kind === 'menu'}
                  onSpeakers={speakers.some(Boolean) ? () => menu(SPEAKERS) : null}
                  onMenu={() => menu()}
                />
              </div>
              {tray ? <Tray page={tray} choices={choices} onPage={setPage} /> : null}
            </div>
          </RackProvider>
        </OldProvider>
      ) : null}
    </div>
  );
}
