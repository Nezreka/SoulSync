import { useEffect, useMemo, useRef, useState } from 'react';

import type { Candidate } from '@/features/collection-move/move-job';

import { appURL } from '@/platform/url-base';

import type { Extended } from './place';

import { outcome, type Entry, type PlexCollection } from './analysis';
import { byKometa, match, type Match } from './match';
import { LABEL, type Media, type Rule } from './native';

/** the configuration beside what's in Plex: one row for each definition, and
 *  what of it could move to SoulSync */

export type Row = Entry & Match & { key: string; section: string; picked?: string; rule?: Rule };

const sectionsOf = (plex: PlexCollection[] | null) => [
  ...new Set(plex?.map((c) => c.section).filter(Boolean)),
];

export function compareRows(
  { report, rules }: Pick<Extended, 'report' | 'rules'>,
  plex: PlexCollection[] | null,
  mapping: ReadonlyMap<string, string>,
  answers: ReadonlyMap<string, string>,
): Row[] {
  const kinds = new Map<string, Media>();
  for (const c of plex ?? []) if (c.media_type) kinds.set(c.section, c.media_type);
  const sections = new Set(sectionsOf(plex));
  const seen = new Map<string, number>();
  const rows: Row[] = [];
  for (const [i, entry] of report.entries.entries()) {
    const { library } = entry;
    const section = mapping.get(library) ?? (plex && !sections.has(library) ? '' : library);
    const media = (plex && kinds.get(section)) || entry.media;
    // Kometa leaves these out of a library of the other kind
    if (entry.only && media && media !== entry.only) continue;
    const name = JSON.stringify([entry.file, library, entry.kind, entry.packKey ?? entry.name]);
    const nth = (seen.get(name) ?? 0) + 1;
    seen.set(name, nth);
    const key = name + nth;
    const picked = answers.get(key);
    const own = rules[i];
    const made = own && media ? own[media] : undefined;
    rows.push({
      ...entry,
      ...(own ? { why: undefined, twin: undefined, ...outcome(own, media) } : {}),
      name: (media && entry.titles?.[media]) || entry.name,
      key,
      section,
      picked,
      ...(own && !own.open && made && 'rule' in made ? { rule: made.rule } : {}),
      ...match(entry, plex, section, picked),
    });
  }
  const claims = new Map<string, number>();
  for (const { hit } of rows)
    if (hit) claims.set(hit.server_id, (claims.get(hit.server_id) ?? 0) + 1);
  return rows.map((row) =>
    row.hit && claims.get(row.hit.server_id)! > 1
      ? { ...row, status: 'Multiple definitions', group: 'several' as const, hit: undefined }
      : row,
  );
}

export interface Moving {
  /** to look at on the server. with what its definition follows, when that's
   *  something SoulSync has. without: what's in it can still tell */
  items: Candidate[];
  /** the title fits, and nobody has said yet that it's the one */
  confirm: Row[];
  /** Plex fills these by itself */
  smart: PlexCollection[];
  /** and these too, but by a label that only Kometa sets */
  labelled: PlexCollection[];
  /** headings, and what Kometa has nothing for right now */
  empty: PlexCollection[];
  /** SoulSync has these already. with where Kometa still has them */
  done: Candidate[];
}
export function moving(rows: Row[], plex: PlexCollection[]): Moving {
  const out: Moving = { items: [], confirm: [], smart: [], labelled: [], empty: [], done: [] };
  const claimed = new Set<string>();
  const sort = (hit: PlexCollection, row?: Row) => {
    claimed.add(hit.server_id);
    if (hit.smart) out[row?.why === LABEL ? 'labelled' : 'smart'].push(hit);
    else if (!hit.count) out.empty.push(hit);
    else {
      const from = row && {
        library: row.library,
        file: row.file,
        title: row.name,
        pack: row.builtin,
        key: row.packKey,
      };
      const { server_id, name, section } = hit;
      if (hit.follows) {
        out.done.push({ server_id, name, section, from });
        return;
      }
      out.items.push({
        server_id,
        name,
        section,
        ...(row?.rule
          ? {
              kind: row.rule.kind,
              definition: row.rule.definition,
              label: row.rule.label,
              lost: row.rule.lost,
              ranked: row.rule.ranked,
            }
          : { why: row?.why }),
        from,
      });
    }
  };
  for (const row of rows) {
    if (!row.hit) continue;
    if (row.group === 'in') sort(row.hit, row);
    else if (row.group === 'check') {
      claimed.add(row.hit.server_id);
      out.confirm.push(row);
    }
  }
  // what a set made: Kometa's label is on it, and no definition has its title
  for (const c of plex) if (c.server_id && !claimed.has(c.server_id) && byKometa(c)) sort(c);
  return out;
}

export function useComparison(data: Extended | null) {
  const [plex, setPlex] = useState<PlexCollection[] | null>(null);
  const [loading, setLoading] = useState(false);
  const [failure, setFailure] = useState(false);
  const [mapping, setMapping] = useState(new Map<string, string>());
  // answers are kept by definition, so another uploaded file doesn't shift them
  const [answers, setAnswers] = useState(new Map<string, string>());
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);

  const sections = useMemo(() => sectionsOf(plex).sort(), [plex]);
  const rows = useMemo(
    () => (data ? compareRows(data, plex, mapping, answers) : []),
    [answers, data, mapping, plex],
  );
  const libraries = useMemo(
    () => [...new Set(data?.report.entries.map((e) => e.library).filter(Boolean))],
    [data],
  );

  /** quiet: after a move. a page that's showing how it went stays as it is */
  async function compare(quiet = false) {
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setLoading(true);
    setFailure(false);
    try {
      const response = await fetch(appURL('/api/video/collections/server'), {
        signal: controller.signal,
      });
      if (!response.ok) throw new Error();
      const body = await response.json();
      if (!body.ok || body.server !== 'plex' || !Array.isArray(body.collections)) throw new Error();
      setPlex(body.collections);
    } catch {
      if (controller.signal.aborted) return;
      if (!quiet) {
        setPlex(null);
        setFailure(true);
      }
    }
    setLoading(false);
  }
  return {
    plex,
    loading,
    failure,
    compare,
    rows,
    libraries,
    sections,
    mapping,
    map: (library: string, section: string) => setMapping(new Map(mapping).set(library, section)),
    answer: (given: [string, string | undefined][]) => {
      const next = new Map(answers);
      for (const [key, id] of given)
        if (id === undefined) next.delete(key);
        else next.set(key, id);
      setAnswers(next);
    },
    reset: () => {
      request.current?.abort();
      setPlex(null);
      setFailure(false);
      setLoading(false);
      setMapping(new Map());
      setAnswers(new Map());
    },
  };
}
export type Comparison = ReturnType<typeof useComparison>;
