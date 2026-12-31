/**
 * Many playlist files at once, a zip of them, and the watched folder (#3156).
 * The server reads them (core/playlists/file_lists.py), the page shows what's
 * in, and each picked playlist is mirrored as source 'file' under a key made
 * of its file, so the same file again updates the playlist it made.
 */

import { t as i18nT } from '@/i18n';

import type { ImportTrack, MirrorPayload } from './-sync.import';

import { buildMirrorPayload, importFileTypeForExtension } from './-sync.import';

export interface FilePlaylist {
  id: string;
  file: string;
  name: string;
  track_count: number;
  tracks: ImportTrack[];
}

export interface UnreadableFile {
  file: string;
  error: string;
}

export interface FilesRead {
  playlists: FilePlaylist[];
  unreadable: UnreadableFile[];
  /** the one zip is a NewPipe backup, which has a page of its own */
  newpipe: boolean;
}

/** Files a request: a few hundred in one would sit there without a word. */
const FILES_A_REQUEST = 50;

function extension(name: string): string {
  return name.includes('.') ? name.slice(name.lastIndexOf('.') + 1).toLowerCase() : '';
}

export function isPlaylistFile(name: string): boolean {
  const ext = extension(name);
  return ext === 'zip' || importFileTypeForExtension(ext) !== null;
}

async function ask<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  const answer = (await response.json().catch(() => ({}))) as T & { error?: string };
  if (!response.ok || answer.error)
    throw new Error(
      answer.error ||
        i18nT('sync.importer.newpipeServerAnswered', {
          defaultValue: 'the server answered {{status}}',
          status: response.status,
        }),
    );
  return answer;
}

export async function readPlaylistFiles(
  files: File[],
  onProgress?: (done: number) => void,
): Promise<FilesRead> {
  const out: FilesRead = { playlists: [], unreadable: [], newpipe: false };
  const wanted = files.filter((file) => isPlaylistFile(file.name));
  for (const file of files) {
    if (!wanted.includes(file))
      out.unreadable.push({
        file: file.name,
        error: i18nT('sync.import.notAPlaylistFile', {
          defaultValue: 'SoulSync reads CSV, TSV, TXT, M3U and M3U8 files',
        }),
      });
  }
  for (let i = 0; i < wanted.length; i += FILES_A_REQUEST) {
    const body = new FormData();
    for (const file of wanted.slice(i, i + FILES_A_REQUEST)) body.append('file', file);
    const answer = await ask<Partial<FilesRead>>('/api/import/playlist-files', {
      method: 'POST',
      body,
    });
    out.playlists.push(...(answer.playlists ?? []));
    out.unreadable.push(...(answer.unreadable ?? []));
    out.newpipe ||= answer.newpipe === true;
    onProgress?.(Math.min(i + FILES_A_REQUEST, wanted.length));
  }
  // the same file picked in two folders is one playlist
  out.playlists = [...new Map(out.playlists.map((p) => [p.id, p])).values()];
  return out;
}

export function fileMirrorPayload(playlist: FilePlaylist): MirrorPayload {
  return buildMirrorPayload('file', playlist.id, playlist.name, playlist.tracks, {
    description: i18nT('sync.import.importedFrom', {
      defaultValue: 'Imported from {{file}}',
      file: playlist.file,
    }),
    owner: 'local',
  });
}

export interface PlaylistFolder {
  on: boolean;
  /** what was typed; '' is SoulSync's own folder */
  path: string;
  /** the folder that means */
  folder: string;
  default: string;
  problem: string | null;
  waiting: number;
  done: number;
  failed: { file: string; error: string; at: number }[];
  now: string | null;
}

const FOLDER = '/api/import/playlist-folder';

export async function fetchPlaylistFolder(): Promise<PlaylistFolder> {
  return ask<PlaylistFolder>(FOLDER);
}

export async function savePlaylistFolder(on: boolean, path: string): Promise<PlaylistFolder> {
  return ask<PlaylistFolder>(FOLDER, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ on, path }),
  });
}

export async function lookIntoPlaylistFolder(): Promise<PlaylistFolder> {
  return ask<PlaylistFolder>(`${FOLDER}/look`, { method: 'POST' });
}
