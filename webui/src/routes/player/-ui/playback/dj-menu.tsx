/**
 * the DJ: off, or one of the server's ways to pick what plays next
 * (-engine/dj.ts). the phone app's sheet says the same words.
 */

import { visiting } from '@/platform/share-visit';

import type { DjState } from '../../-engine/dj';
import type { PlayerState } from '../../-engine/engine';

import { TurntableIcon } from './icons';
import { PopMenu, type MenuOption } from './menu';
import s from './queue-list.module.css';
import { getDj, useDj } from './use-dj';

const WHAT =
  'Picks what plays next from your library, by how the songs sound. Your own queue stays.';

/** what it's doing, under the heading */
export function djLine({ line, mode, busy, ahead }: DjState): string {
  if (line) return line;
  if (!mode) return WHAT;
  if (busy) return 'Looking for songs…';
  if (!ahead) return 'Nothing of its is next. It looks again with every song.';
  const many = ahead === 1 ? 'One of its songs is' : `${ahead} of its songs are`;
  return `${many} coming up, marked in your queue.`;
}

/** on one of its songs in the queue: the way it was picked */
export function DjMark({ way }: { way: string }) {
  const { modes } = useDj();
  return (
    <span className={s.dj} title="The DJ picked this">
      <TurntableIcon />
      {modes?.find((m) => m.id === way)?.name ?? 'DJ'}
    </span>
  );
}

/** off, the ways it knows, and other songs than the ones waiting */
export function djOptions({ modes, mode }: DjState): MenuOption[] {
  const all = modes ?? (mode ? [mode] : []);
  if (!all.length) return [];
  return [
    {
      key: 'off',
      label: 'Off',
      detail: 'Only what you queue.',
      selected: !mode,
      keepOpen: true,
      onSelect: () => getDj().choose(null),
    },
    ...all.map((m) => ({
      key: m.id,
      label: m.name,
      detail: m.about,
      selected: mode?.id === m.id,
      keepOpen: true,
      onSelect: () => getDj().choose(m),
    })),
    ...(mode
      ? [
          {
            key: 'others',
            label: 'Pick other songs',
            detail: 'None of the ones waiting now.',
            plain: true,
            keepOpen: true,
            onSelect: () => getDj().others(),
          },
        ]
      : []),
  ];
}

/** it plays songs of this library, in a queue that's yours */
export const djPlays = (state: PlayerState) =>
  state.item?.type === 'track' && !state.room && !visiting();

export function DjMenu({ state }: { state: PlayerState }) {
  const dj = useDj();
  if (!djPlays(state)) return null;
  return (
    <PopMenu
      label={dj.mode ? `DJ: ${dj.mode.name}` : 'DJ'}
      title="DJ"
      note={djLine(dj)}
      icon={<TurntableIcon />}
      active={!!dj.mode}
      options={djOptions(dj)}
      onOpen={() => void getDj().offer()}
    />
  );
}
