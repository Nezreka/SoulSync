/**
 * The import half of the source tabs: which playlists are already in
 * SoulSync, and the one action, import (or open, when it's already in).
 *
 * The page provides where an import lands (the Mirrored tab, with the new
 * playlist open); without a provider, as in a tab's own tests, landing does
 * nothing and the tab still imports.
 */

import { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';

import { fetchUserPlaylists } from '@/features/playlists/user-playlists';
import { useTranslation } from '@/i18n';

import { importDestination, type ImportDestination } from '../-sync.destination';
import {
  DEEZER_PLAYLIST_PROGRESS_EVENT,
  deezerProgressLabel,
  MIRRORS_CHANGED_EVENT,
} from '../-sync.events';
import {
  canCopyAsMine,
  copyPlaylistAsMine,
  fetchMirrorIndex,
  importPlaylist,
  mirrorKey,
  type ImportSpec,
} from '../-sync.importer';
import { previewTrack, type PreviewTrack } from './import-preview-sheet';

export interface ImportLanding {
  /** Show one imported playlist: the Mirrored tab, its window open. */
  land: (mirrorId: number, name: string, already: boolean) => void;
  /** After a batch: the Mirrored tab, reloaded, nothing opened. */
  showList: () => void;
  /** The same for a batch that went to My Playlists (#2921). */
  showMine?: () => void;
  /** A copy kept as your own (#1913): My Playlists, its window open. */
  landMine?: (playlistId: number, name: string) => void;
  /** An imported one's copy on the server, in the server editor. */
  openEditor?: (mirrorId: number, name?: string) => Promise<boolean>;
}

const NO_LANDING: ImportLanding = { land: () => {}, showList: () => {} };

const ImportLandingContext = createContext<ImportLanding>(NO_LANDING);

export const ImportLandingProvider = ImportLandingContext.Provider;

/** for a tab that saves its own way (a file) but lands in the same place */
export function useImportLanding(): ImportLanding {
  return useContext(ImportLandingContext);
}

export type ImportStatus = 'checking' | 'new' | 'importing' | 'imported';

export interface Importer {
  statusOf: (source: string, sourceId: string | number) => ImportStatus;
  /** Open it when it's already in, import it (then open it) when it isn't.
   *  It goes where the tab's switch says (#2921), or to `to`. */
  importOrOpen: (spec: ImportSpec, to?: ImportDestination) => Promise<void>;
  /** Import every one not in yet, one at a time, then show the list. */
  importAll: (specs: ImportSpec[]) => Promise<void>;
  /** A tab that mirrored a playlist itself (a pasted link) records it here. */
  markImported: (source: string, sourceId: string | number, mirrorId: number) => void;
  mirrorIdOf: (source: string, sourceId: string | number) => number | undefined;
  /** Keep it as your own copy in My Playlists instead (#1913); undefined when
   *  the playlist can't be copied (it saves server-side). */
  copyAsMineFor: (spec: ImportSpec) => (() => void) | undefined;
  /** The card's look-before-you-import songs (#1934); absent when it can't load them. */
  previewFor: (spec: ImportSpec) => (() => Promise<PreviewTrack[]>) | undefined;
  /** A copy of this one is being made. */
  copyingOf: (source: string, sourceId: string | number) => boolean;
  /** Open an imported one's server copy in the editor; undefined until it's in. */
  editorFor: (
    source: string,
    sourceId: string | number,
    name?: string,
  ) => (() => Promise<boolean>) | undefined;
  landing: ImportLanding;
}

/** The loading overlay's text while one import runs; deezer narrates its album pass. */
function useImportOverlay() {
  const { t } = useTranslation();
  return useCallback(
    async <T,>(spec: ImportSpec, run: () => Promise<T>): Promise<T> => {
      const label = t('sync.import.importingName', {
        defaultValue: 'Importing {{name}}',
        name: spec.name,
      });
      window.showLoadingOverlay?.(`${label}...`);
      const onProgress = (event: Event) => {
        const text = deezerProgressLabel(
          (event as CustomEvent<Parameters<typeof deezerProgressLabel>[0]>).detail,
          String(spec.sourceId),
        );
        if (text) window.showLoadingOverlay?.(`${label} — ${text}`);
      };
      if (spec.source === 'deezer')
        window.addEventListener(DEEZER_PLAYLIST_PROGRESS_EVENT, onProgress);
      try {
        return await run();
      } finally {
        if (spec.source === 'deezer') {
          window.removeEventListener(DEEZER_PLAYLIST_PROGRESS_EVENT, onProgress);
        }
        window.hideLoadingOverlay?.();
      }
    },
    [t],
  );
}

export function useImporter(): Importer {
  const { t } = useTranslation();
  const landing = useContext(ImportLandingContext);
  const [index, setIndex] = useState<Map<string, number> | null>(null);
  const [busy, setBusy] = useState<ReadonlySet<string>>(() => new Set());
  const indexRef = useRef(index);
  indexRef.current = index;
  const withOverlay = useImportOverlay();
  // an import waits for this, so a link pasted before the index answered
  // opens the playlist that's already in rather than importing it twice
  const indexReady = useRef<Promise<void>>(Promise.resolve());

  useEffect(() => {
    let alive = true;
    const load = () => {
      indexReady.current = fetchMirrorIndex()
        .catch(
          // not knowing what's in only costs an "Open" label; importing still
          // works, and the backend dedupes a second import of the same playlist
          () => new Map<string, number>(),
        )
        .then((found) => {
          if (!alive) return;
          indexRef.current = found;
          setIndex(found);
        });
    };
    load();
    // a mirror deleted anywhere (the Mirrored tab, a batch delete) re-reads
    // the index, or this tab kept offering Open and Edit for it (#1979)
    window.addEventListener(MIRRORS_CHANGED_EVENT, load);
    return () => {
      alive = false;
      window.removeEventListener(MIRRORS_CHANGED_EVENT, load);
    };
  }, []);

  const markImported = useCallback(
    (source: string, sourceId: string | number, mirrorId: number) => {
      const next = new Map(indexRef.current ?? []).set(mirrorKey(source, sourceId), mirrorId);
      indexRef.current = next;
      setIndex(next);
    },
    [],
  );

  const setBusyKey = useCallback((key: string, on: boolean) => {
    setBusy((prev) => {
      const next = new Set(prev);
      if (on) next.add(key);
      else next.delete(key);
      return next;
    });
  }, []);

  const mirrorIdOf = useCallback(
    (source: string, sourceId: string | number) => index?.get(mirrorKey(source, sourceId)),
    [index],
  );

  const statusOf = useCallback(
    (source: string, sourceId: string | number): ImportStatus => {
      const key = mirrorKey(source, sourceId);
      if (busy.has(key)) return 'importing';
      if (index === null) return 'checking';
      return index.has(key) ? 'imported' : 'new';
    },
    [busy, index],
  );

  const copyAsMine = useCallback(
    async (spec: ImportSpec) => {
      const key = `mine:${mirrorKey(spec.source, spec.sourceId)}`;
      setBusyKey(key, true);
      try {
        const playlistId = await withOverlay(spec, () => copyPlaylistAsMine(spec));
        if (landing.landMine) landing.landMine(playlistId, spec.name);
        else
          window.showToast?.(
            t('sync.import.isInMyPlaylists', {
              defaultValue: '{{name}} is in My Playlists',
              name: spec.name,
            }),
            'success',
          );
      } catch (error) {
        window.showToast?.(
          error instanceof Error
            ? error.message
            : t('sync.import.couldntCopy', {
                defaultValue: "Couldn't copy {{name}}",
                name: spec.name,
              }),
          'error',
        );
      } finally {
        setBusyKey(key, false);
      }
    },
    [landing, setBusyKey, withOverlay, t],
  );

  const importOrOpen = useCallback(
    async (spec: ImportSpec, to: ImportDestination = importDestination()) => {
      const key = mirrorKey(spec.source, spec.sourceId);
      await indexReady.current;
      const existing = indexRef.current?.get(key);
      if (existing !== undefined) {
        landing.land(existing, spec.name, true);
        return;
      }
      setBusyKey(key, true);
      // one that only saves itself as a mirror goes there whatever the switch says
      if (to === 'mine' && canCopyAsMine(spec)) {
        await copyAsMine(spec);
        setBusyKey(key, false);
        return;
      }
      try {
        const mirrorId = await withOverlay(spec, () => importPlaylist(spec));
        markImported(spec.source, spec.sourceId, mirrorId);
        landing.land(mirrorId, spec.name, false);
      } catch (error) {
        window.showToast?.(
          error instanceof Error
            ? error.message
            : t('sync.import.couldntImport', {
                defaultValue: "Couldn't import {{name}}",
                name: spec.name,
              }),
          'error',
        );
      } finally {
        setBusyKey(key, false);
      }
    },
    [copyAsMine, landing, markImported, setBusyKey, withOverlay, t],
  );

  const importAll = useCallback(
    async (specs: ImportSpec[]) => {
      await indexReady.current;
      const mine = importDestination() === 'mine';
      let todo = specs.filter((s) => !indexRef.current?.has(mirrorKey(s.source, s.sourceId)));
      if (mine) {
        // a copy has no link back to its source: its name says it's here already
        const have = await fetchUserPlaylists().catch(() => []);
        const names = new Set(have.map((p) => p.name.trim().toLowerCase()));
        todo = todo.filter((s) => !names.has(s.name.trim().toLowerCase()));
      }
      if (!todo.length) {
        window.showToast?.(
          t('sync.import.everythingAlreadyIn', {
            defaultValue: 'Everything here is already in SoulSync',
          }),
          'info',
        );
        return;
      }
      let done = 0;
      const failed: string[] = [];
      for (const spec of todo) {
        const key = mirrorKey(spec.source, spec.sourceId);
        setBusyKey(key, true);
        window.showLoadingOverlay?.(
          t('sync.import.importingProgress', {
            defaultValue: 'Importing {{current}} of {{total}}: {{name}}...',
            current: done + 1,
            total: todo.length,
            name: spec.name,
          }),
        );
        try {
          if (mine && canCopyAsMine(spec)) await copyPlaylistAsMine(spec);
          else markImported(spec.source, spec.sourceId, await importPlaylist(spec));
          done += 1;
        } catch {
          failed.push(spec.name);
        } finally {
          setBusyKey(key, false);
        }
      }
      window.hideLoadingOverlay?.();
      if (done) (mine && landing.showMine ? landing.showMine : landing.showList)();
      window.showToast?.(
        failed.length
          ? t('sync.import.importedPartialFail', {
              defaultValue: "Imported {{done}} of {{total}}. Couldn't import: {{failed}}",
              done,
              total: todo.length,
              failed: failed.join(', '),
            })
          : mine
            ? t('sync.import.importAllMineDone', {
                count: done,
                defaultValue_one: '{{count}} playlist is in My Playlists',
                defaultValue_other: '{{count}} playlists are in My Playlists',
              })
            : t('sync.import.importAllDone', {
                count: done,
                defaultValue_one:
                  "Imported {{count}} playlist. They're identifying in the background",
                defaultValue_other:
                  "Imported {{count}} playlists. They're identifying in the background",
              }),
        failed.length ? 'error' : 'success',
      );
    },
    [landing, markImported, setBusyKey, t],
  );

  const copyAsMineFor = useCallback(
    (spec: ImportSpec) => (canCopyAsMine(spec) ? () => void copyAsMine(spec) : undefined),
    [copyAsMine],
  );

  const previewFor = useCallback((spec: ImportSpec) => {
    const { loadTracks, toMirrorTracks } = spec;
    if (!loadTracks) return undefined;
    return async () => {
      const { tracks } = await loadTracks();
      return (toMirrorTracks ? toMirrorTracks(tracks) : tracks).map(previewTrack);
    };
  }, []);

  const copyingOf = useCallback(
    (source: string, sourceId: string | number) => busy.has(`mine:${mirrorKey(source, sourceId)}`),
    [busy],
  );

  const { openEditor } = landing;
  const editorFor = useCallback(
    (source: string, sourceId: string | number, name?: string) => {
      const mirrorId = index?.get(mirrorKey(source, sourceId));
      if (mirrorId === undefined || !openEditor) return undefined;
      return () => openEditor(mirrorId, name);
    },
    [index, openEditor],
  );

  return {
    statusOf,
    importOrOpen,
    importAll,
    markImported,
    mirrorIdOf,
    copyAsMineFor,
    previewFor,
    copyingOf,
    editorFor,
    landing,
  };
}
