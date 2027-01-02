/** what a song and its sound can do besides playing, as lines of a menu. the
 *  usual player has it around the song; a skin that is the whole player puts
 *  it in menus of its own */

import { useEffect } from 'react';

import { visiting } from '@/platform/share-visit';

import type { useLike } from '../../music/song-actions';
import type { MenuOption } from '../menu';
import type { WholeProps } from './whole';

import {
  AUTOMIX_MODES,
  autoMixModeLabel,
  setAutoMixMode,
  useAutoMixMode,
} from '../../../-engine/automix';
import { eqHeard, useEqState } from '../../../-engine/eq';
import { chapterAt, clock } from '../../../-engine/timeline';
import { LONG_FORM } from '../../../-engine/types';
import { openAddToPlaylist } from '../../music/add-to-playlist';
import { startsJourneys, useFetchSong } from '../../music/song-actions';
import { openAdventure, startRadio } from '../../music/sonic-adventure';
import { useTogether } from '../../social/listen-together';
import { sleepLeft, sleepOptions, SPEEDS } from '../controls';
import { djLine, djOptions, djPlays } from '../dj-menu';
import { useOutputs } from '../output-menu';
import { usePlayOn } from '../play-on-menu';
import { repeatLabel } from '../repeat-button';
import { getDj, useDj } from '../use-dj';
import { getEngine } from '../use-player';

/** a line of a menu */
export interface Choice {
  key: string;
  label: string;
  /** on the right: what it's set to */
  detail?: string;
  /** a word more, under the pointer */
  title?: string;
  on?: boolean;
  disabled?: boolean;
  /** it stays open after this one: a switch you may want to see change */
  keepOpen?: boolean;
  /** a line pressed in above it */
  line?: boolean;
  /** opens a menu of its own beside it */
  more?: Choice[];
  onPick?: () => void;
}

export const choiceOf = (o: MenuOption): Choice => ({
  key: o.key,
  label: o.label,
  detail: o.hint,
  title: o.detail,
  on: o.selected ?? false,
  keepOpen: o.keepOpen,
  onPick: o.onSelect,
});

export function useChoices(
  { state, onEq, onStats }: Pick<WholeProps, 'state' | 'onEq' | 'onStats'>,
  { like, onMark }: { like: ReturnType<typeof useLike>; onMark: (() => void) | null },
): { song: Choice[]; sound: Choice[] } {
  const item = state.item!;
  const engine = getEngine();
  const eq = useEqState();
  const mix = useAutoMixMode();
  const missing = useFetchSong(item);
  const together = useTogether(state);
  const alone = !visiting() && !state.room;
  const playOn = usePlayOn(state, alone && !item.missing);
  const outputs = useOutputs();
  const { song, isLiked, busy, toggle } = like;
  const own = !visiting() && !item.barred && !!song;
  const music = item.type === 'track';
  const long = LONG_FORM.has(item.type);
  const eqOn = eqHeard(eq.profiles[eq.device]);
  const { repeat } = state.queue;
  const { chapters, rate } = state;
  const dj = useDj();
  const mixes = djPlays(state);
  // these menus have no moment of their own to ask the server what it knows
  useEffect(() => {
    if (mixes) void getDj().offer();
  }, [mixes]);
  const ways = djOptions(dj).map(choiceOf);
  const songMenu: (Choice | false)[] = [
    long &&
      chapters.length > 1 && {
        key: 'chapters',
        label: 'Chapters',
        more: chapters.map((c, i) => ({
          key: `${c.start}`,
          label: c.title || `Chapter ${i + 1}`,
          detail: clock(c.start),
          on: i === chapterAt(chapters, state.position),
          onPick: () => engine.seek(c.start),
        })),
      },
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
    !!together && {
      key: 'together',
      label: together.label,
      on: together.on || undefined,
      onPick: together.open,
    },
    own &&
      missing.offered && {
        key: 'get',
        label: 'Get it for your library',
        disabled: missing.asked,
        onPick: missing.fetch,
      },
    !!onMark && {
      key: 'mark',
      label: 'Mark this moment...',
      detail: 'B',
      line: true,
      onPick: onMark,
    },
    music && { key: 'stats', label: 'Stats for nerds', line: !onMark, onPick: onStats },
    { key: 'stop', label: 'Stop and close', line: true, onPick: () => engine.stop() },
  ];
  const soundMenu: (Choice | false)[] = [
    !long && {
      key: 'shuffle',
      label: 'Shuffle',
      on: state.queue.shuffle,
      keepOpen: true,
      disabled: state.room,
      onPick: () => engine.toggleShuffle(),
    },
    !long && {
      key: 'repeat',
      label: 'Repeat',
      detail: { off: 'Off', all: 'All', one: 'This song', endless: 'Endless' }[repeat],
      title: repeatLabel(state),
      on: repeat !== 'off',
      keepOpen: true,
      disabled: state.room,
      onPick: () => engine.cycleRepeat(),
    },
    music &&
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
    mixes && {
      key: 'dj',
      label: 'DJ',
      detail: dj.mode?.name ?? 'Off',
      title: djLine(dj),
      disabled: !ways.length,
      more: ways.length ? ways : undefined,
    },
    long && {
      key: 'speed',
      label: 'Speed',
      detail: rate === 1 ? 'Normal' : `${rate}x`,
      more: SPEEDS.map((r) => ({
        key: `${r}`,
        label: r === 1 ? 'Normal' : `${r}x`,
        on: r === rate,
        onPick: () => engine.setRate(r),
      })),
    },
    music && {
      key: 'eq',
      label: 'Equalizer...',
      detail: eqOn ? 'On' : 'Off',
      line: true,
      onPick: onEq,
    },
    {
      key: 'sleep',
      label: 'Sleep timer',
      detail: sleepLeft(state) ?? 'Off',
      more: sleepOptions(state).map(choiceOf),
    },
    alone &&
      !item.missing && {
        key: 'on',
        label: 'Play on',
        detail: playOn.handedTo ?? undefined,
        line: true,
        more: playOn.options.map(choiceOf),
      },
    !!outputs && {
      key: 'out',
      label: 'Play through',
      line: !alone || !!item.missing,
      more: outputs.options.map(choiceOf),
    },
  ];
  const real = (all: (Choice | false)[]) => all.filter((c): c is Choice => !!c);
  return { song: real(songMenu), sound: real(soundMenu) };
}
