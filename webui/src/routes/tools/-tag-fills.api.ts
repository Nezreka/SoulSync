/**
 * Tools > Filled Tags (api/repair.py, core/library2/tag_fill.py).
 *
 * With "Fill empty tags automatically" on (Settings > Library >
 * Post-Processing), SoulSync writes what the library knows into the tags a
 * file left blank. Every write is kept with the value before and after, and
 * can be undone one file or one run at a time.
 */

import { t as i18nT } from '@/i18n';

import { readTagChanges, type TagChange } from './-tools.finding-copy';

export type TagFillMode = 'off' | 'fill' | 'update';

export interface TagFillRun {
  batch_id: string;
  /** queue: the worker's own pass. job: a Library Re-tag run */
  /** queue: on its own; job: the Library Re-tag job; edition: an album's
   *  edition written into its files (Other versions); genre: the preferred
   *  genre source knew the album later (#3217) */
  source: 'queue' | 'job' | 'edition' | 'genre' | string;
  at: string | null;
  files: number;
  fields: number;
  covers: number;
  undone: number;
}

export interface TagFillUndoState {
  running?: boolean;
  batch_id?: string;
  done?: number;
  total?: number;
  files?: number;
  failed?: number;
  result?: { success: boolean; files?: number; failed?: number; error?: string };
}

export interface TagFillSummary {
  mode: TagFillMode;
  days: number;
  files: number;
  fields: number;
  covers: number;
  runs: TagFillRun[];
  undo: TagFillUndoState;
}

export interface TagFillFile {
  id: number;
  file_id: number | null;
  path: string | null;
  mode: string;
  status: 'filled' | 'undone';
  fields: TagChange[];
  cover: 'added' | 'replaced' | null;
  filled_at: string | null;
  undone_at: string | null;
  undo: { restored?: string[]; kept?: string[] } | null;
}

export interface TagFillResult {
  ok: boolean;
  error?: string;
  kept?: string[];
}

const BASE = '/api/repair/tag-fills';

async function post(path: string, body?: unknown): Promise<TagFillResult> {
  try {
    const response = await fetch(`${BASE}${path}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body ?? {}),
    });
    const data = (await response.json().catch(() => ({}))) as {
      error?: string;
      kept?: string[];
    };
    if (response.ok) return { ok: true, kept: data.kept };
    return { ok: false, error: data.error || `HTTP ${response.status}` };
  } catch {
    return {
      ok: false,
      error: i18nT('tools.tagFillsApi.networkError', { defaultValue: 'network error' }),
    };
  }
}

/** null is "no news": a failed read keeps the card as it was. */
export async function fetchTagFills(timeoutMs = 10000): Promise<TagFillSummary | null> {
  try {
    const response = await fetch(BASE, { signal: AbortSignal.timeout(timeoutMs) });
    if (!response.ok) return null;
    return readSummary(await response.json());
  } catch {
    return null;
  }
}

const num = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : 0);

/** the reply in the card's shape, whatever came back: an older server or a
 *  proxy page must not break the Tools page */
export function readSummary(raw: unknown): TagFillSummary | null {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const data = raw as Record<string, unknown>;
  const mode = data.mode === 'off' || data.mode === 'update' ? data.mode : 'fill';
  const runs = Array.isArray(data.runs)
    ? (data.runs as Array<Record<string, unknown>>)
        .filter((run) => run && typeof run.batch_id === 'string')
        .map((run) => ({
          batch_id: run.batch_id as string,
          source: typeof run.source === 'string' ? run.source : 'queue',
          at: typeof run.at === 'string' ? run.at : null,
          files: num(run.files),
          fields: num(run.fields),
          covers: num(run.covers),
          undone: num(run.undone),
        }))
    : [];
  const undo = data.undo && typeof data.undo === 'object' ? (data.undo as TagFillUndoState) : {};
  return {
    mode,
    days: num(data.days) || 7,
    files: num(data.files),
    fields: num(data.fields),
    covers: num(data.covers),
    runs,
    undo,
  };
}

export async function fetchTagFillFiles(run: string): Promise<TagFillFile[] | null> {
  try {
    const response = await fetch(`${BASE}/files?run=${encodeURIComponent(run)}`);
    if (!response.ok) return null;
    const data = (await response.json()) as { files?: unknown };
    if (!Array.isArray(data?.files)) return [];
    return (data.files as Array<Record<string, unknown>>)
      .filter((file) => file && typeof file.id === 'number')
      .map((file) => ({
        ...(file as unknown as TagFillFile),
        fields: readTagChanges(file.fields),
      }));
  } catch {
    return null;
  }
}

export const undoTagFill = (id: number) => post(`/${id}/undo`);
export const undoTagFillRun = (run: string) => post('/undo-run', { run });
export const startTagFill = () => post('/run');

export const MODE_WORDS: Record<TagFillMode, string> = {
  get off() {
    return i18nT('tools.tagFillsApi.mode.off', { defaultValue: 'Off' });
  },
  get fill() {
    return i18nT('tools.tagFillsApi.mode.fill', { defaultValue: 'Fill empty tags' });
  },
  get update() {
    return i18nT('tools.tagFillsApi.mode.update', { defaultValue: 'Fill and update' });
  },
};

/** "214 tags in 63 files", or with covers "… and 4 covers" */
export function fillWords(fields: number, files: number, covers = 0): string {
  const tags = i18nT('tools.tagFillsApi.fill.tags', {
    count: fields,
    formatted: fields.toLocaleString(),
    defaultValue_one: '{{formatted}} tag',
    defaultValue_other: '{{formatted}} tags',
  });
  const filesText = i18nT('tools.tagFillsApi.fill.files', {
    count: files,
    formatted: files.toLocaleString(),
    defaultValue_one: '{{formatted}} file',
    defaultValue_other: '{{formatted}} files',
  });
  const inFiles = i18nT('tools.tagFillsApi.fill.inFiles', {
    tags,
    files: filesText,
    defaultValue: '{{tags}} in {{files}}',
  });
  if (!covers) return inFiles;
  const coversText = i18nT('tools.tagFillsApi.fill.covers', {
    count: covers,
    formatted: covers.toLocaleString(),
    defaultValue_one: '{{formatted}} cover',
    defaultValue_other: '{{formatted}} covers',
  });
  return i18nT('tools.tagFillsApi.fill.withCovers', {
    tags: inFiles,
    covers: coversText,
    defaultValue: '{{tags}}, {{covers}}',
  });
}

/** one run in a line: when, who, what */
export function runWords(run: TagFillRun): string {
  const when = (run.at || '').slice(0, 16).replace('T', ' ');
  const who =
    run.source === 'job'
      ? i18nT('tools.tagFillsApi.source.job', { defaultValue: 'Library Re-tag' })
      : run.source === 'edition'
        ? i18nT('tools.tagFillsApi.source.edition', { defaultValue: 'Edition switch' })
        : run.source === 'genre'
          ? i18nT('tools.tagFillsApi.source.genre', { defaultValue: 'Genre source' })
          : i18nT('tools.tagFillsApi.source.queue', { defaultValue: 'on its own' });
  if (run.undone >= run.files) {
    return i18nT('tools.tagFillsApi.run.undoneLine', {
      when,
      who,
      defaultValue: '{{when}} · {{who}} · undone',
    });
  }
  const what = fillWords(run.fields, run.files, run.covers);
  if (run.undone) {
    return i18nT('tools.tagFillsApi.run.lineWithUndone', {
      when,
      who,
      what,
      count: run.undone,
      undone: run.undone.toLocaleString(),
      defaultValue: '{{when}} · {{who}} · {{what}} · {{undone}} undone',
    });
  }
  return i18nT('tools.tagFillsApi.run.line', {
    when,
    who,
    what,
    defaultValue: '{{when}} · {{who}} · {{what}}',
  });
}

/** the file's name, from its library path */
export function fileName(path: string | null): string {
  return (
    (path || '').split(/[\\/]/).pop() ||
    i18nT('tools.tagFillsApi.unknownFile', { defaultValue: '(unknown file)' })
  );
}
