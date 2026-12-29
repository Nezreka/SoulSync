/**
 * The Import Playlist from File tab (stats-automations.js 1-456 + the markup
 * at index.html's import-file-tab-content): drop or browse a CSV/TSV/TXT/M3U
 * file, parse it entirely client-side, tune the reading (text order +
 * separator, or per-column CSV mapping), preview every row, then mirror it as
 * source 'file'.
 *
 * All parsing is the P1 pure core (-sync.import.ts, differential-tested
 * against these very vanilla bodies); this component owns only the file read,
 * the DOM, and the submit. The vanilla's module-scoped _importFileState
 * becomes component state, so the hide/show step dance
 * (upload-zone vs preview-section) is just conditional rendering.
 *
 * Declared divergences:
 * - The name pre-fill runs once per file read. The vanilla re-ran it inside
 *   _importFileRenderPreview (328-334), so flipping a column or the line
 *   format re-filled a field the user had deliberately cleared. Its
 *   "only if empty" guard is moot here: the name input does not exist before
 *   the first read, and clear() empties it, so the field is always empty
 *   when a read resolves.
 * - importFileSubmit's tail (449-455) clicked the mirrored tab button and
 *   re-loaded that list after 500ms; the page shell owns tab state now, so
 *   the host passes onImported (required, so a mount site cannot drop it).
 * - The empty-name toast + focus (427-429) is unreachable in both worlds:
 *   the button is disabled whenever the trimmed name is empty. Kept anyway.
 */

import { useCallback, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { ImportColumnRole, ImportTrack } from '../-sync.import';

import { postMirrorPlaylist } from '../-sync.api';
import { importDestination } from '../-sync.destination';
import {
  IMPORT_FILE_EXTENSIONS,
  buildMirrorPayload,
  importFileAutoMapColumns,
  importFileDetectDelimiter,
  importFileParseCsv,
  importFileParseM3u,
  importCsvPlaylists,
  importFileTypeForExtension,
  importTextIsTable,
  importTracksFromCsv,
  importTracksFromText,
} from '../-sync.import';
import { keepAsMine } from '../-sync.importer';
import { isNewPipeFile } from '../-sync.newpipe';
import { FilesImport } from './files-import';
import { ImportTo } from './import-card';
import { NewPipeImport } from './newpipe-import';
import { PlaylistFolderCard } from './playlist-folder';
import { useImportLanding } from './use-importer';

type TextOrder = 'artist-title' | 'title-artist';

/** The column-mapping dropdown options + labels (357-363). */
const MAP_OPTIONS: readonly (ImportColumnRole | 'skip')[] = [
  'skip',
  'track_name',
  'artist_name',
  'album_name',
  'duration',
];
const MAP_LABELS: Record<string, string> = {
  get skip() {
    return i18nT('sync.import.mapSkip', { defaultValue: 'Skip' });
  },
  get track_name() {
    return i18nT('sync.import.mapTrack', { defaultValue: 'Track' });
  },
  get artist_name() {
    return i18nT('sync.import.mapArtist', { defaultValue: 'Artist' });
  },
  get album_name() {
    return i18nT('sync.import.mapAlbum', { defaultValue: 'Album' });
  },
  get duration() {
    return i18nT('sync.import.mapDuration', { defaultValue: 'Duration' });
  },
};
/** The mapped-role card classes (369-371) — duration gets none, as in vanilla. */
const MAP_CLASSES: Record<string, string> = {
  track_name: 'mapped-track',
  artist_name: 'mapped-artist',
  album_name: 'mapped-album',
};

interface ParsedFile {
  fileName: string;
  fileType: 'csv' | 'text' | 'm3u';
  headers: string[];
  /** string[][] for csv, string[] for text, ImportTrack[] for m3u. */
  rows: string[][] | string[] | ImportTrack[];
  m3uPlaylistName: string;
  /** the m3u as read, kept so its lines can be read the other way round */
  m3uText?: string;
}

/** A row counts toward the import when either name field survived (309). */
function isValidTrack(t: ImportTrack): boolean {
  return Boolean(t.track_name || t.artist_name);
}

export function ImportFileTab({ onImported }: { onImported: () => void }) {
  const { t } = useTranslation();
  const [parsed, setParsed] = useState<ParsedFile | null>(null);
  const [columnMap, setColumnMap] = useState<Record<number, ImportColumnRole>>({});
  const [textOrder, setTextOrder] = useState<TextOrder>('artist-title');
  // how an m3u's "A - B" lines read: worked out from the file, the user can turn it
  const [m3uOrder, setM3uOrder] = useState<TextOrder>('artist-title');
  const [textSeparator, setTextSeparator] = useState(' - ');
  const [playlistName, setPlaylistName] = useState('');
  const [dragOver, setDragOver] = useState(false);
  /** a NewPipe backup takes its own branch: it is binary, and holds many playlists. */
  const [newpipeFile, setNewpipeFile] = useState<File | null>(null);
  /** more than one file, or a zip of them: read on the server, picked from a list */
  const [many, setMany] = useState<File[] | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);

  /** _importFileRead (42-58) — extension gate, then FileReader.readAsText. */
  const readFile = useCallback(
    (file: File) => {
      const ext = (file.name.split('.').pop() ?? '').toLowerCase();
      if (ext === 'zip') {
        setMany([file]);
        return;
      }
      if (isNewPipeFile(file.name)) {
        setNewpipeFile(file);
        return;
      }
      if (!IMPORT_FILE_EXTENSIONS.includes(ext)) {
        window.showToast?.(
          t('sync.import.unsupportedFile', {
            defaultValue:
              'Unsupported file type. Use CSV, TSV, TXT, M3U, M3U8, or a NewPipe backup (ZIP/DB).',
          }),
          'error',
        );
        return;
      }
      // Total over IMPORT_FILE_EXTENSIONS, which the gate above already
      // enforced — the fallback only satisfies the type.
      const fileType = importFileTypeForExtension(ext) ?? 'csv';

      const reader = new FileReader();
      reader.onload = (e) => {
        // readAsText always yields a string; the union is FileReader's, not ours.
        const result = e.target?.result;
        const rawText = typeof result === 'string' ? result : '';
        // _importFileParseAndPreview (199-228): the per-type parse.
        let next: ParsedFile;
        if (fileType === 'm3u') {
          const { tracks, playlistName: m3uName, order } = importFileParseM3u(rawText);
          next = {
            fileName: file.name,
            fileType,
            headers: [],
            rows: tracks,
            m3uPlaylistName: m3uName || '',
            m3uText: rawText,
          };
          setM3uOrder(order);
          setColumnMap({});
        } else if (fileType === 'text' && !importTextIsTable(rawText)) {
          next = {
            fileName: file.name,
            fileType,
            headers: [],
            rows: rawText.split(/\r?\n/).filter((l) => l.trim()),
            m3uPlaylistName: '',
          };
          setColumnMap({});
        } else {
          const firstLine = rawText.split(/[\r\n]/)[0] || '';
          const { headers, rows } = importFileParseCsv(
            rawText,
            importFileDetectDelimiter(firstLine),
          );
          const names = importCsvPlaylists(headers, rows);
          if (names.length > 1) {
            setMany([file]);
            return;
          }
          next = {
            fileName: file.name,
            fileType: 'csv',
            headers,
            rows,
            m3uPlaylistName: names[0] ?? '',
          };
          setColumnMap(importFileAutoMapColumns(headers));
        }
        setParsed(next);
        // The M3U's #PLAYLIST: directive wins the pre-fill, else the filename
        // without its extension (328-333).
        setPlaylistName(next.m3uPlaylistName || next.fileName.replace(/\.[^.]+$/, ''));
      };
      reader.readAsText(file);
    },
    [t],
  );

  const readFiles = useCallback(
    (files: File[]) => {
      if (files.length === 1) readFile(files[0]);
      else if (files.length > 1) setMany(files);
    },
    [readFile],
  );

  /** _importFileBuildTracks (230-305), derived instead of stored. */
  const tracks: ImportTrack[] = !parsed
    ? []
    : parsed.fileType === 'm3u'
      ? importFileParseM3u(parsed.m3uText ?? '', m3uOrder).tracks.map((track) => ({
          track_name: track.track_name || '',
          artist_name: track.artist_name || '',
          album_name: track.album_name || '',
          duration_ms: track.duration_ms || 0,
        }))
      : parsed.fileType === 'text'
        ? importTracksFromText(parsed.rows as string[], textOrder, textSeparator)
        : importTracksFromCsv(parsed.rows as string[][], columnMap, parsed.headers);

  const validCount = tracks.filter(isValidTrack).length;

  const landing = useImportLanding();

  /** importFileClear (412-421). */
  const clear = useCallback(() => {
    setParsed(null);
    setColumnMap({});
    setPlaylistName('');
  }, []);

  /** A mapping change claims the role exclusively (387-399). */
  const remapColumn = useCallback((idx: number, value: ImportColumnRole | 'skip') => {
    setColumnMap((current) => {
      const next = { ...current };
      if (value === 'skip') {
        delete next[idx];
        return next;
      }
      for (const key of Object.keys(next)) {
        if (next[Number(key)] === value) delete next[Number(key)];
      }
      next[idx] = value;
      return next;
    });
  }, []);

  /** importFileSubmit (423-456). */
  const submit = useCallback(() => {
    const name = playlistName.trim();
    if (!name) {
      window.showToast?.(
        t('sync.import.pleaseEnterName', { defaultValue: 'Please enter a playlist name.' }),
        'error',
      );
      return;
    }
    const valid = tracks.filter(isValidTrack);
    if (valid.length === 0) {
      window.showToast?.(
        t('sync.import.noValidTracks', { defaultValue: 'No valid tracks to import.' }),
        'error',
      );
      return;
    }
    // Timestamped id so repeated imports never collide (438-439).
    const sourceId = `file_${Date.now()}`;
    const payload = buildMirrorPayload('file', sourceId, name, valid, {
      description: t('sync.import.importedFrom', {
        defaultValue: 'Imported from {{file}}',
        file: parsed?.fileName ?? '',
      }),
      owner: 'local',
    });
    if (importDestination() === 'mine') {
      // #2921: straight into My Playlists. it says how it went, so the file
      // stays on screen until it's in
      void keepAsMine(payload)
        .then((playlistId) => {
          clear();
          if (landing.landMine) landing.landMine(playlistId, name);
          else
            window.showToast?.(
              t('sync.import.isInMyPlaylists', {
                defaultValue: '{{name}} is in My Playlists',
                name,
              }),
              'success',
            );
        })
        .catch((error: unknown) =>
          window.showToast?.(
            error instanceof Error
              ? error.message
              : t('sync.import.couldntAdd', {
                  defaultValue: "Couldn't add {{name}}",
                  name,
                }),
            'error',
          ),
        );
      return;
    }
    void postMirrorPlaylist(payload).catch(() => undefined);
    window.showToast?.(
      t('sync.import.importedWithCount', {
        count: valid.length,
        defaultValue: 'Imported "{{name}}" with {{count}} tracks',
        hasCount: true,
        name,
      }),
      'success',
    );
    clear();
    // The vanilla clicked the mirrored tab button and reloaded that list
    // (449-455); the page shell owns tab state now, so it gets a callback.
    onImported();
  }, [playlistName, tracks, parsed, clear, onImported, landing, t]);

  return (
    <div>
      <div className="playlist-header">
        <h3>
          {t('sync.import.importFromFileTitle', { defaultValue: 'Import Playlist from File' })}
        </h3>
        <ImportTo />
      </div>

      {newpipeFile ? (
        <NewPipeImport
          key={`${newpipeFile.name}-${newpipeFile.lastModified}`}
          file={newpipeFile}
          onClear={() => setNewpipeFile(null)}
          onImported={onImported}
        />
      ) : many ? (
        <FilesImport
          files={many}
          onClear={() => setMany(null)}
          onImported={onImported}
          onNewPipe={(file) => {
            setMany(null);
            setNewpipeFile(file);
          }}
        />
      ) : parsed === null ? (
        <div id="import-file-upload-zone" className="import-file-zone">
          <div
            className={dragOver ? 'import-file-zone-inner drag-over' : 'import-file-zone-inner'}
            id="import-file-dropzone"
            onClick={() => fileInputRef.current?.click()}
            onDragOver={(e) => {
              e.preventDefault();
              setDragOver(true);
            }}
            onDragLeave={() => setDragOver(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDragOver(false);
              readFiles([...e.dataTransfer.files]);
            }}
          >
            <div className="import-file-zone-icon">📄</div>
            <div className="import-file-zone-title">
              {t('sync.import.dropFilesHere', { defaultValue: 'Drop your files here' })}
            </div>
            <div className="import-file-zone-subtitle">
              {t('sync.import.orClickBrowse', { defaultValue: 'or click to browse' })}
            </div>
            <div className="import-file-zone-formats">
              {t('sync.import.supportedFormats', {
                defaultValue: 'Supported: CSV, TSV, TXT, M3U, M3U8, a ZIP of them, NewPipe backup',
              })}
            </div>
            <input
              type="file"
              multiple
              id="import-file-input"
              ref={fileInputRef}
              accept=".csv,.tsv,.txt,.m3u,.m3u8,.zip,.db"
              style={{ display: 'none' }}
              onChange={(e) => {
                readFiles([...(e.target.files ?? [])]);
                // The vanilla clears the input so the same file re-triggers (29).
                e.target.value = '';
              }}
            />
          </div>
          <PlaylistFolderCard />
          <div className="import-file-format-hints">
            <div className="import-file-hint">
              <span className="import-file-hint-label">CSV / TSV</span>
              <span className="import-file-hint-text">
                {t('sync.import.csvHint', {
                  defaultValue:
                    'First row as headers (e.g. Title, Artist, Album). Columns are auto-detected or can be mapped manually.',
                })}
              </span>
            </div>
            <div className="import-file-hint">
              <span className="import-file-hint-label">TXT</span>
              <span className="import-file-hint-text">
                {t('sync.import.txtHint', {
                  defaultValue:
                    'One track per line (e.g. Artist - Title). Format and separator can be adjusted after upload.',
                })}
              </span>
            </div>
            <div className="import-file-hint">
              <span className="import-file-hint-label">M3U / M3U8</span>
              <span className="import-file-hint-text">
                {t('sync.import.m3uHint', {
                  defaultValue:
                    'Standard playlist files. Artist, title and duration are read automatically from #EXTINF lines (or the file name for simple playlists), in either order: iTunes writes Title - Artist.',
                })}
              </span>
            </div>
            <div className="import-file-hint">
              <span className="import-file-hint-label">NewPipe</span>
              <span className="import-file-hint-text">
                {t('sync.import.newpipeHint', {
                  defaultValue:
                    'The backup ZIP from NewPipe (Settings → Backup and restore → Export), or the newpipe.db inside it. Pick which playlists to import; importing a newer backup updates them.',
                })}
              </span>
            </div>
          </div>
        </div>
      ) : (
        <div id="import-file-preview-section">
          <div className="import-file-info-bar">
            <span id="import-file-name-label" className="import-file-info-filename">
              {parsed.fileName}
            </span>
            <span id="import-file-track-count" className="import-file-info-count">
              {t('sync.import.tracksParsed', {
                count: validCount,
                defaultValue_one: '{{count}} track parsed',
                defaultValue_other: '{{count}} tracks parsed',
              })}
            </span>
            <button
              type="button"
              className="import-file-clear-btn"
              title={t('sync.import.clearAndStartOver', {
                defaultValue: 'Clear and start over',
              })}
              onClick={clear}
            >
              ✕
            </button>
          </div>

          {parsed.fileType === 'text' && (
            <div id="import-file-text-format" className="import-file-format-bar">
              <span className="import-file-format-label">
                {t('sync.import.lineFormat', { defaultValue: 'Line format:' })}
              </span>
              <select
                id="import-file-text-order"
                className="import-file-select"
                value={textOrder}
                onChange={(e) => setTextOrder(e.target.value as TextOrder)}
              >
                <option value="artist-title">
                  {t('sync.import.artistThenTitle', { defaultValue: 'Artist - Title' })}
                </option>
                <option value="title-artist">
                  {t('sync.import.titleThenArtist', { defaultValue: 'Title - Artist' })}
                </option>
              </select>
              <span className="import-file-format-label" style={{ marginLeft: '12px' }}>
                {t('sync.import.separatorLabel', { defaultValue: 'Separator:' })}
              </span>
              <select
                id="import-file-text-separator"
                className="import-file-select"
                value={textSeparator}
                onChange={(e) => setTextSeparator(e.target.value)}
              >
                <option value=" - "> - </option>
                <option value=" — "> — </option>
                <option value="|">|</option>
                <option value="/"> / </option>
              </select>
            </div>
          )}

          {parsed.fileType === 'm3u' && (
            <div id="import-file-m3u-format" className="import-file-format-bar">
              <span className="import-file-format-label">
                {t('sync.import.linesReadAs', { defaultValue: 'Lines read as:' })}
              </span>
              <select
                id="import-file-m3u-order"
                className="import-file-select"
                title={t('sync.import.m3uOrderHint', {
                  defaultValue:
                    'Worked out from the file paths. Turn it round if Track and Artist are swapped below.',
                })}
                value={m3uOrder}
                onChange={(e) => setM3uOrder(e.target.value as TextOrder)}
              >
                <option value="artist-title">
                  {t('sync.import.artistThenTitle', { defaultValue: 'Artist - Title' })}
                </option>
                <option value="title-artist">
                  {t('sync.import.titleThenArtistItunes', {
                    defaultValue: 'Title - Artist (iTunes)',
                  })}
                </option>
              </select>
            </div>
          )}

          {parsed.fileType === 'csv' && (
            <div id="import-file-column-mapping" className="import-file-mapping-bar">
              <span className="import-file-format-label">
                {t('sync.import.columnMapping', { defaultValue: 'Column mapping:' })}
              </span>
              <div id="import-file-mapping-selects" className="import-file-mapping-selects">
                {parsed.headers.map((header, idx) => {
                  const mapped = columnMap[idx] ?? 'skip';
                  return (
                    <div
                      key={`${header}-${idx}`}
                      className={`import-file-col-map ${MAP_CLASSES[mapped] ?? ''}`}
                    >
                      <span className="import-file-col-label" title={header}>
                        {header}
                      </span>
                      <select
                        className="import-file-select"
                        value={mapped}
                        onChange={(e) =>
                          remapColumn(idx, e.target.value as ImportColumnRole | 'skip')
                        }
                      >
                        {MAP_OPTIONS.map((o) => (
                          <option key={o} value={o}>
                            {MAP_LABELS[o]}
                          </option>
                        ))}
                      </select>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          <div className="import-file-preview-table-wrap">
            <table className="import-file-preview-table" id="import-file-preview-table">
              <thead>
                <tr>
                  <th>#</th>
                  <th>{t('sync.import.mapTrack', { defaultValue: 'Track' })}</th>
                  <th>{t('sync.import.mapArtist', { defaultValue: 'Artist' })}</th>
                  <th>{t('sync.import.mapAlbum', { defaultValue: 'Album' })}</th>
                </tr>
              </thead>
              <tbody id="import-file-preview-tbody">
                {tracks.map((track, i) => (
                  // eslint-disable-next-line react/no-array-index-key
                  <tr key={i} className={isValidTrack(track) ? '' : 'invalid-row'}>
                    <td>{i + 1}</td>
                    <td>{track.track_name}</td>
                    <td>{track.artist_name}</td>
                    <td>{track.album_name}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="import-file-action-bar">
            <input
              type="text"
              id="import-file-playlist-name"
              className="import-file-name-input"
              placeholder={t('sync.import.enterPlaylistName', {
                defaultValue: 'Enter playlist name...',
              })}
              maxLength={200}
              value={playlistName}
              onChange={(e) => setPlaylistName(e.target.value)}
            />
            <button
              type="button"
              className="import-file-import-btn"
              id="import-file-import-btn"
              disabled={!playlistName.trim()}
              onClick={submit}
            >
              {t('sync.import.importAsMirrored', {
                defaultValue: 'Import as Mirrored Playlist',
              })}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
