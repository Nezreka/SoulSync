import type { Candidate } from '@/features/collection-move/move-job';

/** what to change in Kometa's files once SoulSync has a collection. until
 *  that's done they both have it, and each undoes some of what the other does */
export interface TakeOut {
  /** a person's own files, and which definitions to delete there */
  files: [file: string, titles: string[]][];
  /** lines for the packs in config.yml. '': none */
  yaml: string;
  /** Kometa made these too, but it isn't in these files where */
  rest: string[];
}
const word = (s: string) => (/^[a-z][\w-]*$/i.test(s) ? s : JSON.stringify(s));

export function takeOut(
  moved: Candidate[],
  packs: { library: string; pack: string }[],
  /** which library of the configuration a Plex section is */
  libraryOf: (section: string) => string | undefined,
): TakeOut {
  const files = new Map<string, string[]>();
  const lines = new Map<string, Map<string, { off: string[]; without: string[] }>>();
  const at = (library: string, pack: string) => {
    if (!lines.has(library)) lines.set(library, new Map());
    const all = lines.get(library)!;
    if (!all.has(pack)) all.set(pack, { off: [], without: [] });
    return all.get(pack)!;
  };
  const franchise = (pack: string) => /(?:^|\/)franchise$/.test(pack);
  const rest: string[] = [];
  for (const { from, name, section, definition } of moved) {
    if (from?.pack && from.key) {
      // the franchise packs know no use_<key>
      const pack = at(from.library, from.pack);
      (franchise(from.pack) ? pack.without : pack.off).push(from.key);
    } else if (from) files.set(from.file, [...(files.get(from.file) ?? []), from.title]);
    else {
      const library = section ? libraryOf(section) : undefined;
      const own = packs.find((p) => p.library === library && franchise(p.pack));
      if (own && definition?.source === 'tmdb_collection')
        at(own.library, own.pack).without.push(String(definition.collection_id));
      else rest.push(name);
    }
  }
  const yaml = [...lines]
    .flatMap(([library, all]) => [
      `  ${word(library)}:`,
      '    collection_files:',
      ...[...all].flatMap(([pack, { off, without }]) => [
        `      - default: ${pack}`,
        '        template_variables:',
        ...off.map((key) => `          use_${key}: false`),
        ...(without.length ? [`          exclude: [${without.join(', ')}]`] : []),
      ]),
    ])
    .join('\n');
  return { files: [...files], yaml: yaml && 'libraries:\n' + yaml, rest };
}
