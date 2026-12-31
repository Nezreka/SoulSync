import type { ChunkingContext } from 'rolldown';

/**
 * which modules share a file. left alone the bundler makes one for every set
 * of pages that have something in common: opening the player fetched 114, most
 * of them under 2 KB. without http/2 a browser asks a server for six at a
 * time, so on a slow line the waiting cost more than the loading.
 *
 * so what every page needs is one file, what every player page needs another,
 * and what the manager's pages borrow from the player a third. the rest stays
 * as it was: tried with the small parts of the manager's pages joined too, and
 * every page got bigger.
 *
 * the shared link's page, the apps' screensaver and the desktop app's mini
 * player are builds of their own. a file they load may only hold what they reach themselves, or main.tsx comes
 * along and starts the whole app there (bundle-budget.mjs looks).
 */
const PAGE = /\?tsr-split=component$/;
const PLAYER_PAGE = /\/src\/routes\/player\/.+\?tsr-split=component$/;
const PLAYER_FRAME = /\/src\/routes\/player\/route\.tsx\?tsr-split=component$/;

export function sharedFiles(entries: Record<'main' | 'share' | 'embed' | 'mini', string>) {
  // every entry of the build (the pages are dynamic imports) and all it brings
  let reached: Map<string, Set<string>> | null = null;

  const walk = (ctx: ChunkingContext) => {
    const found = new Map<string, Set<string>>();
    const todo = Object.values(entries);
    for (let entry = todo.pop(); entry; entry = todo.pop()) {
      if (found.has(entry)) continue;
      const ids = new Set<string>();
      found.set(entry, ids);
      const next = [entry];
      for (let id = next.pop(); id; id = next.pop()) {
        if (ids.has(id)) continue;
        ids.add(id);
        const info = ctx.getModuleInfo(id);
        next.push(...(info?.importedIds ?? []));
        todo.push(...(info?.dynamicallyImportedIds ?? []));
      }
    }
    return found;
  };

  const fileOf = (id: string, ctx: ChunkingContext): string | null => {
    reached ??= walk(ctx);
    const by = [...reached].filter(([, ids]) => ids.has(id)).map(([entry]) => entry);
    const alone = (['embed', 'share', 'mini'] as const).find((name) => by.includes(entries[name]));
    if (by.includes(entries.main)) return alone ? 'base' : 'app';
    if (!by.some((entry) => PLAYER_FRAME.test(entry))) return null;
    const borrowed = by.some((entry) => PAGE.test(entry) && !PLAYER_PAGE.test(entry));
    return `player${borrowed ? '-parts' : ''}${alone ? `-${alone}` : ''}`;
  };

  // a group takes along whatever its modules import, so the widest used comes
  // first: what those import is as widely used itself
  const files = [
    'base',
    'app',
    'player-parts-embed',
    'player-parts-share',
    'player-parts-mini',
    'player-parts',
    'player-embed',
    'player-share',
    'player-mini',
    'player',
  ];
  return files.map((name, i) => ({
    name: (id: string, ctx: ChunkingContext) => (fileOf(id, ctx) === name ? name : null),
    priority: files.length - i,
  }));
}
