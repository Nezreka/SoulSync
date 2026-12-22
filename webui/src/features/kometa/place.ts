import type { Source } from './files';

import { type Report, type Wanted, review } from './analysis';
import { ReviewError } from './errors';
import { LIMITS } from './files';

const same = (a: string, b: string) => a.toLocaleLowerCase() === b.toLocaleLowerCase();
const bare = (p: string) => p.replace(/\.ya?ml$/i, '');
/** how many folders (and the name) two paths share, counted from the end */
function shared(a: string[], b: string[]) {
  let n = 0;
  while (n < a.length && n < b.length && same(a[a.length - 1 - n], b[b.length - 1 - n])) n++;
  return n;
}

/** where a file belongs, going by its name and the folders it came from.
 *  null: nothing asks for it. 'unclear': more than one thing could be it */
function fits(path: string, open: Wanted[]): { to: string; score: number } | 'unclear' | null {
  const parts = path.split('/');
  const name = parts.at(-1)!;
  const found = open
    .map((w) => {
      const want = w.target.split('/');
      if (!w.folder)
        return {
          to: w.target.replace(/\.ya?ml$/i, '') + (/\.ya?ml$/i.exec(w.target)?.[0] ?? '.yml'),
          score: shared(
            [...parts.slice(0, -1), bare(name)],
            [...want.slice(0, -1), bare(want.at(-1)!)],
          ),
        };
      const dirs = shared(parts.slice(0, -1), want);
      return { to: w.target + '/' + name, score: dirs && dirs + 1 };
    })
    .filter((f) => f.score > 0)
    .sort((a, b) => b.score - a.score);
  if (!found.length) return null;
  return found.length > 1 && found[1].score === found[0].score && found[1].to !== found[0].to
    ? 'unclear'
    : found[0];
}

export interface Extended {
  report: Report;
  wanted: Wanted[];
  sources: Source[];
  /** files given that nothing asks for, or that fit in more than one place */
  extra: { name: string; why: 'unused' | 'unclear' }[];
}

function check(sources: Source[]) {
  const size = sources.reduce((n, s) => n + s.text.length, 0);
  if (sources.length > LIMITS.files || size > LIMITS.total)
    throw new ReviewError('That is more than 512 YAML files or 16 MiB in all.');
}

/** more files for a review already open. what's there stays; a file can bring
 *  in references of its own, so placing goes on until nothing more fits */
export function extend(have: Source[], incoming: Source[], into?: Wanted): Extended {
  let sources = [...have];
  const put = (path: string, text: string) => {
    sources = [...sources.filter((s) => s.path !== path), { path, text }];
  };
  let left = incoming;
  if (into) {
    if (!into.folder && incoming.length !== 1)
      throw new ReviewError('Choose one file for this one.');
    for (const file of incoming) {
      const name = file.path.split('/').at(-1)!;
      put(
        into.folder
          ? into.target + '/' + name
          : /\.ya?ml$/i.test(into.target)
            ? into.target
            : into.target + '.yml',
        file.text,
      );
    }
    left = [];
  }
  check([...sources, ...left]);
  let result = review(sources);
  let unclear = new Set<Source>();
  for (let again = true; again && left.length; ) {
    again = false;
    unclear = new Set();
    const statuses = new Map(result.report.sources.map((s) => [s.id, s.status]));
    const open = result.wanted.filter((w) =>
      ['missing', 'unreadable', 'remote'].includes(statuses.get(w.id)!),
    );
    // the closest fit first, one file to a place
    const plan = left
      .map((file) => ({ file, fit: fits(file.path, open) }))
      .filter((p) => {
        if (p.fit === 'unclear') unclear.add(p.file);
        return p.fit && p.fit !== 'unclear';
      }) as { file: Source; fit: { to: string; score: number } }[];
    const taken = new Set<string>();
    for (const { file, fit } of plan.sort((a, b) => b.fit.score - a.fit.score)) {
      if (taken.has(fit.to)) {
        unclear.add(file);
        continue;
      }
      taken.add(fit.to);
      put(fit.to, file.text);
      left = left.filter((f) => f !== file);
      again = true;
    }
    if (again) result = review(sources);
  }
  return {
    ...result,
    sources,
    extra: left.map((f) => ({ name: f.path, why: unclear.has(f) ? 'unclear' : 'unused' })),
  };
}
