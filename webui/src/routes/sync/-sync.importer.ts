/**
 * Importing a playlist into SoulSync.
 *
 * The source tabs used to be a second home for every playlist: each card ran
 * its own identify, sync and download with its own live status, while the
 * same playlist sat on the Mirrored tab doing all of that too. Now a source
 * tab only finds playlists. Importing saves it as a mirror (which starts
 * identifying it in the background) and lands you on it under Mirrored, the
 * one place a playlist is managed.
 *
 * A mirror is keyed by its source and that source's playlist id, the same key
 * the backend dedupes on, so importing twice opens the first one. A Spotify
 * playlist has two keys, its id from your account and another from a pasted
 * link; the backend sends the other one along (twin_source) and both open it.
 */

import {
  createUserPlaylist,
  setPlaylistCoverUrl,
  type UserPlaylistTrack,
} from '@/features/playlists/user-playlists';
import { t as i18nT } from '@/i18n';

import type { SourceSkipped } from './-sync.state';

import { postMirrorPlaylist } from './-sync.api';
import { buildMirrorPayload, type MirrorPayload, type MirrorSourceTrack } from './-sync.import';

export function mirrorKey(source: string, sourceId: string | number): string {
  return `${source}:${String(sourceId)}`;
}

/** source:id → mirror id, for everything this profile has imported. */
export type MirrorIndex = ReadonlyMap<string, number>;

export async function fetchMirrorIndex(): Promise<Map<string, number>> {
  const response = await fetch('/api/mirrored-playlists');
  const rows = (await response.json()) as unknown;
  const index = new Map<string, number>();
  if (!Array.isArray(rows)) return index;
  const twins = new Map<string, number>();
  for (const row of rows as {
    id?: number;
    source?: string;
    source_playlist_id?: string;
    twin_source?: string;
    twin_source_playlist_id?: string;
  }[]) {
    if (typeof row.id !== 'number' || !row.source || row.source_playlist_id == null) continue;
    index.set(mirrorKey(row.source, row.source_playlist_id), row.id);
    if (row.twin_source && row.twin_source_playlist_id)
      twins.set(mirrorKey(row.twin_source, row.twin_source_playlist_id), row.id);
  }
  // one imported both ways before this: each keeps opening its own
  for (const [key, id] of twins) if (!index.has(key)) index.set(key, id);
  return index;
}

/** Everything an import needs; the tracks may still have to be fetched. */
export interface ImportSpec {
  source: string;
  sourceId: string | number;
  name: string;
  owner?: string;
  imageUrl?: string;
  /** Kept on the mirror as its description; the link it came from, usually. */
  description?: string;
  /** The tracks, fetched only when they're needed (an import, not a browse). */
  loadTracks?: () => Promise<{ tracks: unknown[]; sourceSkipped?: SourceSkipped | null }>;
  /** The source's track shape into the mirror's (each tab already has one). */
  toMirrorTracks?: (tracks: unknown[]) => MirrorSourceTrack[] | Record<string, unknown>[];
  /**
   * A source that saves its own mirror server-side (Beatport, which keys it by
   * the list's canonical ref) does it here and answers the mirror's id; the
   * tracks above are then not used.
   */
  save?: () => Promise<number>;
}

/** Save the playlist as a mirror. Resolves to the mirror's id. */
export async function importPlaylist(spec: ImportSpec): Promise<number> {
  if (spec.save) return spec.save();
  if (!spec.loadTracks || !spec.toMirrorTracks) {
    throw new Error(
      i18nT('sync.importer.couldntImport', {
        defaultValue: "Couldn't import {{name}}",
        name: spec.name,
      }),
    );
  }
  const { tracks, sourceSkipped } = await spec.loadTracks();
  if (!tracks.length)
    throw new Error(
      i18nT('sync.importer.noTracksToImport', {
        defaultValue: '{{name}} has no tracks to import',
        name: spec.name,
      }),
    );
  const res = await postMirrorPlaylist(
    buildMirrorPayload(
      spec.source,
      spec.sourceId,
      spec.name,
      spec.toMirrorTracks(tracks) as MirrorSourceTrack[],
      {
        owner: spec.owner,
        image_url: spec.imageUrl,
        description: spec.description,
        ...(sourceSkipped !== undefined ? { source_skipped: sourceSkipped } : {}),
      },
    ),
  );
  if (!res.success || typeof res.playlist_id !== 'number') {
    throw new Error(
      res.error ||
        i18nT('sync.importer.couldntImport', {
          defaultValue: "Couldn't import {{name}}",
          name: spec.name,
        }),
    );
  }
  return res.playlist_id;
}

/**
 * Whether a playlist can be kept as your own copy (#1913): it has to load its
 * own tracks. Beatport and SoulSync Discovery save server-side and keep their
 * frozen copies their own way (Beatport's Save snapshot).
 */
export function canCopyAsMine(spec: ImportSpec): boolean {
  return Boolean(spec.loadTracks && spec.toMirrorTracks && !spec.save);
}

/**
 * Keep it as your own (#1913): a playlist in My Playlists with the source's
 * songs, not a mirror. It never refreshes from the source, so it's yours to
 * edit, and Sync & download leaves it as it is. Its songs carry where they
 * came from, so identifying them fetches each one directly. Resolves to the
 * new playlist's id.
 */
export async function copyPlaylistAsMine(spec: ImportSpec): Promise<number> {
  if (!canCopyAsMine(spec) || !spec.loadTracks || !spec.toMirrorTracks) {
    throw new Error(
      i18nT('sync.importer.cannotCopy', {
        defaultValue: '{{name}} can only be imported, not copied',
        name: spec.name,
      }),
    );
  }
  const { tracks } = await spec.loadTracks();
  return keepAsMine(
    buildMirrorPayload(
      spec.source,
      spec.sourceId,
      spec.name,
      spec.toMirrorTracks(tracks) as MirrorSourceTrack[],
      { image_url: spec.imageUrl },
    ),
  );
}

/** The same from what a mirror would have been saved with: a file, a search result. */
export async function keepAsMine(payload: MirrorPayload): Promise<number> {
  const songs: UserPlaylistTrack[] = [];
  for (const t of payload.tracks) {
    if (!t.track_name || !t.artist_name) continue;
    const id = String(t.source_track_id ?? '');
    songs.push({
      track_name: t.track_name,
      artist_name: t.artist_name,
      album_name: t.album_name,
      duration_ms: t.duration_ms,
      image_url: t.image_url ?? null,
      ...(id ? { source: payload.source, source_id: id } : {}),
    });
  }
  if (!songs.length)
    throw new Error(
      i18nT('sync.importer.noTracksToCopy', {
        defaultValue: '{{name}} has no tracks to copy',
        name: payload.name,
      }),
    );
  const created = await createUserPlaylist(payload.name, songs);
  if (payload.image_url) {
    // the source's cover comes along when it can; a copy without one still works
    await setPlaylistCoverUrl(created.id, payload.image_url).catch(() => undefined);
  }
  return created.id;
}
