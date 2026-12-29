/**
 * the music behind another soulsync's link, copied here (api/link_import.py):
 * the server fetches it in the background into its import folder.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

export const COPY_PERMISSION = 'music.import';

/** what a pasted link is to, asked without using it up */
export interface LinkCard {
  kind: string;
  title: string;
  subtitle: string;
  by: string;
  count: number;
  /** its maker lets the files be copied */
  files: boolean;
  origin: string;
}

export interface LinkCopy {
  id: number;
  title: string;
  origin: string;
  state: 'running' | 'done' | 'stopped';
  /** why it ended before all of it was here */
  note: string | null;
  total: number;
  /** bytes, of what isn't in the library already */
  size: number;
  /** here, waiting for the rest of their album */
  fetched: number;
  /** in the import folder */
  copied: number;
  owned: number;
  failed: number;
  created_at: number;
  finished_at: number | null;
}

export const previewCopy = async (url: string) =>
  (
    await readJson<{ preview: LinkCard }>(
      apiClient.post('link-imports/preview', { json: { url }, timeout: 60_000 }),
    )
  ).preview;

export const startCopy = (url: string) =>
  readJson<{ copy: LinkCopy; auto: boolean }>(
    apiClient.post('link-imports', { json: { url }, timeout: 120_000 }),
  );

export const stopCopy = (id: number) => apiClient.post(`link-imports/${id}/stop`).json();

export const linkCopiesQuery = () =>
  queryOptions({
    queryKey: ['player', 'link-copies'],
    queryFn: () => readJson<{ copies: LinkCopy[]; auto: boolean }>(apiClient.get('link-imports')),
    // it moves by itself while one runs
    refetchInterval: (query) =>
      query.state.data?.copies.some((c) => c.state === 'running') ? 3000 : false,
  });

const songs = (n: number) => `${n} song${n === 1 ? '' : 's'}`;

/** how far it is, or how it ended */
export function copyWords(copy: LinkCopy, auto: boolean): string {
  const wanted = copy.total - copy.owned;
  if (copy.state === 'running') {
    const here = copy.copied + copy.fetched;
    return `${here} of ${songs(wanted)}`;
  }
  const had = copy.owned ? `You had ${copy.owned} already.` : '';
  if (!wanted) return 'You had all of it already.';
  const came = copy.copied
    ? `${songs(copy.copied)} copied${auto ? '.' : ', waiting on the Import page.'}`
    : 'Nothing was copied.';
  const lost = copy.failed ? `${copy.failed} didn't come through.` : '';
  return [came, lost, had, copy.note === 'Stopped.' ? '' : copy.note].filter(Boolean).join(' ');
}
