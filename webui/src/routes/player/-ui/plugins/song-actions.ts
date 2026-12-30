/** what plugins do with the songs somebody ticked, for the bar under a list */

import type { SelectionAction } from '@/features/playlists/selection-bar';

import { useMyPlugins } from '../../-lib/plugins';
import { pressPlugin } from './action-sheet';

export function usePluginSongActions() {
  const plugins = useMyPlugins();
  return (ids: number[], done: () => void): SelectionAction[] =>
    plugins.flatMap((p) =>
      p.actions
        .filter((a) => a.on.includes('songs'))
        .map((a) => ({
          label: a.label,
          disabled: !ids.length,
          run: () => {
            pressPlugin(p.id, { ...a, action: a.name }, { kind: 'songs', ids });
            done();
          },
        })),
    );
}
