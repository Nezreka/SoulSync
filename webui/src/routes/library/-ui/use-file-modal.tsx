import clsx from 'clsx';
import { useEffect, useRef, useState, type DragEvent } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SlotMovePreview, SlotMoveTagChange } from '../-library-v2.slot-move';
import type { LibrarySong } from '../-library-v2.songs';
import type {
  UseFileCheck,
  UseFileEntry,
  UseFileListing,
  UseFilePick,
  UseFileResult,
} from '../-library-v2.use-file';

import {
  candidateQuality,
  formatClock,
  searchSlotMoveCandidates,
  tagValue,
} from '../-library-v2.slot-move';
import {
  browseFolders,
  checkUseFile,
  dropOwnFile,
  fileQuality,
  fileSize,
  isAudioFile,
  linkUseFile,
  newUploadId,
  searchFolderFiles,
  sendOwnFile,
} from '../-library-v2.use-file';
import { BodyPortal } from '../../artist-detail/-ui/portal';
import { ComputerPane, type OwnFile } from './use-file-computer';
import styles from './use-file-modal.module.css';

type Source = 'library' | 'folders' | 'computer';

const holdsFiles = (event: DragEvent) => Array.from(event.dataTransfer.types).includes('Files');

/**
 * Use a file I have (was "Move a track here", #2193): a wanted or missing
 * track takes a file you already have instead of a download.
 *
 * Your library: a track you have somewhere else is relinked, its file moves
 * here, nothing is copied. Your folders: a file under the library, music,
 * import or downloads folders goes through the normal import. A file in a
 * read-only folder is linked where it is. This computer: a file from here is
 * sent to the server and imported the same way. Every pick is fingerprinted
 * first, and one that sounds like another song needs "use it anyway".
 *
 * `replacing`: the track has a file, and a folder's or this computer's takes
 * its place. The old one goes to the recycle bin.
 */
export function UseFileModal({
  trackId,
  title,
  trackNumber,
  albumTitle,
  artistName,
  eyebrow,
  replacing: opensReplacing = false,
  onLinked,
  onClose,
}: {
  trackId: number;
  title: string;
  trackNumber?: number | null;
  albumTitle: string;
  artistName: string;
  eyebrow?: string;
  replacing?: boolean;
  onLinked: (result: UseFileResult) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [replacing, setReplacing] = useState(opensReplacing);
  const [source, setSource] = useState<Source>(opensReplacing ? 'computer' : 'library');
  const [query, setQuery] = useState(title);
  const [results, setResults] = useState<LibrarySong[] | null>(null);
  const [searchError, setSearchError] = useState('');
  const [listing, setListing] = useState<UseFileListing | null>(null);
  const [folderQuery, setFolderQuery] = useState('');
  const [folderHits, setFolderHits] = useState<{
    files: UseFileEntry[];
    truncated: boolean;
  } | null>(null);
  const [folderError, setFolderError] = useState('');
  const [folderLoading, setFolderLoading] = useState(false);
  const [picked, setPicked] = useState<{ key: string; label: string; pick: UseFilePick } | null>(
    null,
  );
  const [check, setCheck] = useState<UseFileCheck | null>(null);
  const [checkError, setCheckError] = useState('');
  const [checking, setChecking] = useState(false);
  const [keepOriginal, setKeepOriginal] = useState(false);
  const [busy, setBusy] = useState(false);
  const [own, setOwn] = useState<OwnFile | null>(null);
  const [over, setOver] = useState(false);
  const inside = useRef(0);
  // what's on its way to the server or waiting there
  const sending = useRef<{ upload: string; stop: AbortController } | null>(null);

  const forgetOwn = () => {
    const was = sending.current;
    sending.current = null;
    if (!was) return;
    was.stop.abort();
    dropOwnFile(was.upload);
  };

  useEffect(() => forgetOwn, []);

  const clearPick = () => {
    setPicked(null);
    setCheck(null);
    setCheckError('');
  };

  const runSearch = async (value: string) => {
    clearPick();
    if (!value.trim()) {
      setResults([]);
      setSearchError('');
      return;
    }
    setResults(null);
    setSearchError('');
    try {
      setResults(await searchSlotMoveCandidates(value.trim(), trackId));
    } catch (error) {
      setSearchError((error as Error).message);
      setResults([]);
    }
  };

  useEffect(() => {
    if (!opensReplacing) void runSearch(query);
    // searched once on open, prefilled with the wanted track's title
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const openFolder = async (path: string | null) => {
    setFolderLoading(true);
    setFolderError('');
    setFolderHits(null);
    try {
      setListing(await browseFolders(path));
    } catch (error) {
      setFolderError((error as Error).message);
    } finally {
      setFolderLoading(false);
    }
  };

  const runFolderSearch = async (value: string) => {
    clearPick();
    if (!value.trim()) {
      setFolderHits(null);
      return;
    }
    setFolderLoading(true);
    setFolderError('');
    try {
      setFolderHits(await searchFolderFiles(value.trim()));
    } catch (error) {
      setFolderError((error as Error).message);
    } finally {
      setFolderLoading(false);
    }
  };

  const switchSource = (next: Source) => {
    if (busy || next === source) return;
    clearPick();
    forgetOwn();
    setOwn(null);
    setSource(next);
    if (next === 'folders' && listing === null) void openFolder(null);
  };

  const useOwn = async (file: File) => {
    if (busy || checking) return;
    clearPick();
    forgetOwn();
    setSource('computer');
    if (!isAudioFile(file)) {
      setOwn(null);
      setCheckError(
        t('library.useFileModal.notAudio', {
          defaultValue: '"{{name}}" isn\'t an audio file.',
          name: file.name,
        }),
      );
      return;
    }
    const mine = { upload: newUploadId(), stop: new AbortController() };
    sending.current = mine;
    setOwn({ file, sent: 0, error: '' });
    try {
      await sendOwnFile(file, mine.upload, {
        signal: mine.stop.signal,
        onProgress: (sent) => {
          if (sending.current === mine) setOwn({ file, sent, error: '' });
        },
      });
    } catch (error) {
      if (sending.current !== mine) return;
      const message = (error as Error).message;
      setOwn({ file, sent: 0, error: message });
      setCheckError(message);
      return;
    }
    if (sending.current === mine)
      await pick(`upload:${mine.upload}`, file.name, { upload: mine.upload });
  };

  const pick = async (key: string, label: string, what: UseFilePick) => {
    setPicked({ key, label, pick: what });
    setCheck(null);
    setCheckError('');
    setKeepOriginal(false);
    setChecking(true);
    try {
      setCheck(await checkUseFile(trackId, what, replacing));
    } catch (error) {
      // opened from a place that didn't know the track has a file by now
      const taken = (error as { code?: string }).code === 'has_file';
      if (taken && !replacing && !('sourceTrackId' in what)) {
        try {
          setCheck(await checkUseFile(trackId, what, true));
          setReplacing(true);
          return;
        } catch (again) {
          setCheckError((again as Error).message);
          return;
        }
      }
      setCheckError((error as Error).message);
    } finally {
      setChecking(false);
    }
  };

  const link = async () => {
    if (!picked || !check) return;
    const useAnyway = check.needs_override;
    if (useAnyway) {
      const heard = check.heard?.title
        ? `"${check.heard.title}"${
            check.heard.artist
              ? t('library.useFileModal.byArtist', {
                  defaultValue: ' by {{artist}}',
                  artist: check.heard.artist,
                })
              : ''
          }`
        : t('library.useFileModal.anotherRecording', { defaultValue: 'another recording' });
      const ok = await window.showConfirmDialog?.({
        title: t('library.useFileModal.useAnywayTitle', { defaultValue: 'Use it anyway?' }),
        message: [
          t('library.useFileModal.useAnywayMessage', {
            defaultValue:
              'AcoustID heard {{heard}} in this file, not "{{title}}". Link it to "{{title}}" anyway?',
            heard,
            title: check.target.title,
          }),
          check.replaces ? oldGoesMessage(check.replaces) : '',
        ]
          .filter(Boolean)
          .join(' '),
        confirmText: t('library.useFileModal.useAnyway', { defaultValue: 'Use it anyway' }),
        destructive: true,
      });
      if (!ok) return;
    } else if (check.replaces) {
      const ok = await window.showConfirmDialog?.({
        title: t('library.useFileModal.replaceTitle', {
          defaultValue: 'Replace the file you have?',
        }),
        message: oldGoesMessage(check.replaces),
        confirmText: t('library.useFileModal.replaceIt', { defaultValue: 'Replace it' }),
      });
      if (!ok) return;
    }
    setBusy(true);
    try {
      const result = await linkUseFile(trackId, picked.pick, {
        useAnyway,
        keepOriginal,
        replace: Boolean(check.replaces),
      });
      // the server is done with it
      if ('upload' in picked.pick) sending.current = null;
      window.showToast?.(doneMessage(result, picked.label, albumTitle, check), 'success');
      onLinked(result);
      onClose();
    } catch (error) {
      setCheckError((error as Error).message);
      setBusy(false);
    }
  };

  const close = () => {
    if (!busy) onClose();
  };

  const locked = busy || checking;
  const heading = replacing
    ? t('library.useFileModal.titleReplace', { defaultValue: 'Use my own file instead' })
    : t('library.useFileModal.title', { defaultValue: 'Use a file I have' });

  // BodyPortal is load-bearing (#2241): the ⋯ menu lives in the album table's
  // actions cell, and a dialog rendered there took the cell's right align and
  // nowrap and the missing row's italic.
  return (
    <BodyPortal>
      <div
        id="use-file-overlay"
        className="modal-overlay"
        onClick={(e) => {
          if (e.target === e.currentTarget) close();
        }}
      >
        <div
          className={styles.dialog}
          role="dialog"
          aria-modal="true"
          aria-label={heading}
          onDragEnter={(event) => {
            if (!holdsFiles(event)) return;
            inside.current += 1;
            setOver(true);
          }}
          onDragLeave={(event) => {
            if (!holdsFiles(event)) return;
            inside.current = Math.max(0, inside.current - 1);
            if (inside.current === 0) setOver(false);
          }}
          onDragOver={(event) => {
            if (!holdsFiles(event)) return;
            event.preventDefault();
            event.dataTransfer.dropEffect = locked ? 'none' : 'copy';
          }}
          onDrop={(event) => {
            if (!holdsFiles(event)) return;
            event.preventDefault();
            inside.current = 0;
            setOver(false);
            const file = event.dataTransfer.files[0];
            if (file) void useOwn(file);
          }}
        >
          <div className={styles.header}>
            <div className={styles.heading}>
              <h3 className={styles.title}>{heading}</h3>
              <div className={styles.subtitle}>
                {replacing
                  ? t('library.useFileModal.subtitleReplace', {
                      defaultValue:
                        "A file of yours takes the place of the one this track has. It's checked first.",
                    })
                  : t('library.useFileModal.subtitle', {
                      defaultValue:
                        "Link a file you already have instead of downloading it. It's checked first.",
                    })}
              </div>
            </div>
            <button
              className={styles.close}
              type="button"
              aria-label={t('common.action.close', { defaultValue: 'Close' })}
              disabled={busy}
              onClick={close}
            >
              ×
            </button>
          </div>
          <div className={styles.body}>
            <div className={styles.slot}>
              <div className={styles.eyebrow}>
                {replacing
                  ? t('library.useFileModal.eyebrowHas', { defaultValue: 'In your library' })
                  : (eyebrow ??
                    t('library.useFileModal.eyebrowMissing', {
                      defaultValue: 'Missing album track',
                    }))}
              </div>
              <div className={styles.slotTitle}>
                {trackNumber != null ? `#${String(trackNumber)} ` : ''}
                {title || t('library.useFileModal.unknownTrack', { defaultValue: 'Unknown Track' })}
              </div>
              <div className={styles.slotMeta}>
                {[artistName, albumTitle].filter(Boolean).join(' · ')}
              </div>
            </div>
            <div
              className={styles.tabs}
              role="tablist"
              aria-label={t('library.useFileModal.tabsAria', {
                defaultValue: 'Where the file is',
              })}
            >
              {(
                [
                  [
                    'library',
                    t('library.useFileModal.tabLibrary', { defaultValue: 'Your library' }),
                  ],
                  [
                    'folders',
                    t('library.useFileModal.tabFolders', { defaultValue: 'Your folders' }),
                  ],
                  [
                    'computer',
                    t('library.useFileModal.tabComputer', { defaultValue: 'This computer' }),
                  ],
                ] as const
              )
                // a library track keeps its file: only one with none moves
                .filter(([key]) => !(replacing && key === 'library'))
                .map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    role="tab"
                    aria-selected={source === key}
                    className={clsx(styles.tab, source === key && styles.tabActive)}
                    disabled={busy}
                    onClick={() => switchSource(key)}
                  >
                    {label}
                  </button>
                ))}
            </div>
            {source === 'library' ? (
              <>
                <div className={styles.search}>
                  <input
                    className={styles.searchInput}
                    type="text"
                    value={query}
                    aria-label={t('library.useFileModal.searchLibraryAria', {
                      defaultValue: 'Search your library',
                    })}
                    placeholder={t('library.useFileModal.searchLibraryPlaceholder', {
                      defaultValue: 'Search your library by title or artist...',
                    })}
                    disabled={busy}
                    onChange={(e) => setQuery(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !busy) void runSearch(query);
                    }}
                  />
                  <button
                    className="btn btn--sm btn--secondary"
                    type="button"
                    disabled={busy}
                    onClick={() => void runSearch(query)}
                  >
                    {t('common.action.search', { defaultValue: 'Search' })}
                  </button>
                </div>
                <div className={styles.results} data-testid="use-file-library-results">
                  {searchError ? (
                    <div className={clsx(styles.hint, styles.hintError)}>
                      {t('library.useFileModal.errorPrefix', {
                        defaultValue: 'Error: {{message}}',
                        message: searchError,
                      })}
                    </div>
                  ) : results === null ? (
                    <div className={styles.hint}>
                      {t('library.useFileModal.searching', { defaultValue: 'Searching...' })}
                    </div>
                  ) : results.length === 0 ? (
                    <div className={styles.hint}>
                      {query.trim()
                        ? t('library.useFileModal.noResults', {
                            defaultValue:
                              'No tracks with a file match that. Try the artist or a shorter title, or look in your folders.',
                          })
                        : t('library.useFileModal.enterQuery', {
                            defaultValue: 'Enter a title or artist to search.',
                          })}
                    </div>
                  ) : (
                    results.map((song) => {
                      const key = `track:${String(song.track_id)}`;
                      const meta = `${song.artist_name || ''}${song.album_title ? ` · ${song.album_title}` : ''}`;
                      return (
                        <PickRow
                          key={key}
                          selected={picked?.key === key}
                          busy={locked}
                          onPick={() =>
                            void pick(
                              key,
                              song.title ||
                                t('library.useFileModal.theTrack', { defaultValue: 'the track' }),
                              {
                                sourceTrackId: Number(song.track_id),
                              },
                            )
                          }
                          title={
                            song.title ||
                            t('library.useFileModal.unknown', { defaultValue: 'Unknown' })
                          }
                          meta={meta}
                          path={song.file_path}
                          side={[
                            song.duration ? formatClock(song.duration) : '',
                            candidateQuality(song),
                          ]}
                        />
                      );
                    })
                  )}
                </div>
              </>
            ) : source === 'computer' ? (
              <ComputerPane
                own={own}
                over={over}
                busy={locked}
                onChoose={(file) => void useOwn(file)}
              />
            ) : (
              <FolderPane
                listing={listing}
                hits={folderHits}
                error={folderError}
                loading={folderLoading}
                query={folderQuery}
                busy={locked}
                selectedKey={picked?.key}
                onQuery={setFolderQuery}
                onSearch={() => void runFolderSearch(folderQuery)}
                onClearSearch={() => {
                  setFolderQuery('');
                  setFolderHits(null);
                }}
                onOpen={(path) => void openFolder(path)}
                onPick={(file) => void pick(`path:${file.path}`, file.name, { path: file.path })}
              />
            )}
            {checking ? (
              <div className={styles.checking} role="status">
                <span className={styles.checkingDot} aria-hidden="true" />
                {t('library.useFileModal.listeningCheck', {
                  defaultValue: "Listening to the file to check it's the right song...",
                })}
              </div>
            ) : null}
            {checkError ? (
              <div className={styles.error} role="alert">
                {checkError}
              </div>
            ) : null}
            {check ? (
              <CheckPanel
                check={check}
                sentFromHere={Boolean(picked && 'upload' in picked.pick)}
                keepOriginal={keepOriginal}
                onKeepOriginal={setKeepOriginal}
                busy={busy}
              />
            ) : null}
          </div>
          <div className={styles.footer}>
            {check?.needs_override ? (
              <span className={styles.footerNote}>
                {t('library.useFileModal.soundsAnother', {
                  defaultValue: 'This file sounds like another song.',
                })}
              </span>
            ) : null}
            <button
              className="btn btn--sm btn--secondary"
              type="button"
              disabled={busy}
              onClick={close}
            >
              {t('common.action.cancel', { defaultValue: 'Cancel' })}
            </button>
            <button
              className={clsx(
                'btn btn--sm',
                check?.needs_override ? 'btn--danger' : 'btn--primary',
              )}
              type="button"
              disabled={!check || locked}
              onClick={() => void link()}
            >
              {busy ? workingLabel(check) : actionLabel(check)}
            </button>
          </div>
        </div>
      </div>
    </BodyPortal>
  );
}

function actionLabel(check: UseFileCheck | null): string {
  if (!check) return i18nT('library.useFileModal.actionUseFile', { defaultValue: 'Use this file' });
  if (check.needs_override)
    return i18nT('library.useFileModal.actionUseAnyway', { defaultValue: 'Use it anyway…' });
  if (check.replaces)
    return i18nT('library.useFileModal.actionReplace', { defaultValue: 'Replace it…' });
  if (check.plan === 'import')
    return i18nT('library.useFileModal.actionImportHere', { defaultValue: 'Import here' });
  if (check.plan === 'link_in_place')
    return i18nT('library.useFileModal.actionLinkHere', { defaultValue: 'Link here' });
  return i18nT('library.useFileModal.actionMoveHere', { defaultValue: 'Move here' });
}

/** what becomes of the file the track has */
function oldGoesMessage(had: NonNullable<UseFileCheck['replaces']>): string {
  return i18nT('library.useFileModal.oldGoes', {
    defaultValue:
      'The one you have ({{quality}}) goes to the recycle bin, where you can restore it.',
    quality: fileQuality(had) || had.name,
  });
}

function workingLabel(check: UseFileCheck | null): string {
  if (check?.plan === 'import')
    return i18nT('library.useFileModal.workingImporting', { defaultValue: 'Importing...' });
  if (check?.plan === 'link_in_place')
    return i18nT('library.useFileModal.workingLinking', { defaultValue: 'Linking...' });
  return i18nT('library.useFileModal.workingMoving', { defaultValue: 'Moving...' });
}

function doneMessage(
  result: UseFileResult,
  label: string,
  albumTitle: string,
  check: UseFileCheck,
): string {
  const into = albumTitle || check.target.title;
  if (result.replaced)
    return i18nT('library.useFileModal.doneReplaced', {
      defaultValue: '"{{title}}" has your file now. The old one is in the recycle bin.',
      title: check.target.title,
    });
  if (result.plan === 'link_in_place')
    return i18nT('library.useFileModal.doneLinked', {
      defaultValue: 'Linked "{{label}}" where it is.',
      label,
    });
  if (result.plan === 'import')
    return i18nT('library.useFileModal.doneImported', {
      defaultValue: 'Imported "{{label}}" as "{{title}}".{{kept}}',
      label,
      title: check.target.title,
      kept: result.kept_original
        ? i18nT('library.useFileModal.keptOriginalSuffix', {
            defaultValue: ' The original stays where it was.',
          })
        : '',
    });
  const filed =
    result.organize?.queued || result.organize?.reason === 'already_queued'
      ? i18nT('library.useFileModal.filedSuffix', {
          defaultValue: ' The file is being moved into the album folder.',
        })
      : '';
  return i18nT('library.useFileModal.doneMoved', {
    defaultValue: 'Moved "{{label}}" into {{album}}.{{filed}}',
    label,
    album: into,
    filed,
  });
}

function PickRow({
  title,
  meta,
  path,
  side,
  selected,
  busy,
  onPick,
}: {
  title: string;
  meta: string;
  path?: string;
  side: string[];
  selected: boolean;
  busy: boolean;
  onPick: () => void;
}) {
  return (
    <div
      className={clsx(styles.row, selected && styles.rowSelected, busy && styles.rowBusy)}
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      onClick={() => {
        if (!busy) onPick();
      }}
      onKeyDown={(e) => {
        if ((e.key === 'Enter' || e.key === ' ') && !busy) {
          e.preventDefault();
          onPick();
        }
      }}
    >
      <span className={styles.radio} />
      <span className={styles.rowMain}>
        <span className={styles.rowTitle} title={title}>
          {title}
        </span>
        {meta ? (
          <span className={styles.rowMeta} title={meta}>
            {meta}
          </span>
        ) : null}
        {path ? (
          <span className={styles.rowPath} title={path}>
            {path}
          </span>
        ) : null}
      </span>
      <span className={styles.rowSide}>
        {side.filter(Boolean).map((value) => (
          <span key={value}>{value}</span>
        ))}
      </span>
    </div>
  );
}

function FolderIcon() {
  return (
    <svg className={styles.folderIcon} viewBox="0 0 24 24" aria-hidden="true">
      <path d="M3 6.5A1.5 1.5 0 0 1 4.5 5h4.2l2 2.2h8.8A1.5 1.5 0 0 1 21 8.7v9.8a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 18.5z" />
    </svg>
  );
}

function ReadOnlyBadge() {
  const { t } = useTranslation();
  return (
    <span
      className={styles.badge}
      title={t('library.useFileModal.readOnlyTitle', {
        defaultValue: 'SoulSync never changes files in this folder',
      })}
    >
      {t('library.useFileModal.readOnly', { defaultValue: 'read-only' })}
    </span>
  );
}

function FolderPane({
  listing,
  hits,
  error,
  loading,
  query,
  busy,
  selectedKey,
  onQuery,
  onSearch,
  onClearSearch,
  onOpen,
  onPick,
}: {
  listing: UseFileListing | null;
  hits: { files: UseFileEntry[]; truncated: boolean } | null;
  error: string;
  loading: boolean;
  query: string;
  busy: boolean;
  selectedKey?: string;
  onQuery: (value: string) => void;
  onSearch: () => void;
  onClearSearch: () => void;
  onOpen: (path: string | null) => void;
  onPick: (file: UseFileEntry) => void;
}) {
  const { t } = useTranslation();
  const fileRow = (file: UseFileEntry, meta: string) => (
    <PickRow
      key={file.path}
      title={file.name}
      meta={meta}
      path={file.path}
      side={[fileSize(file.size)]}
      selected={selectedKey === `path:${file.path}`}
      busy={busy}
      onPick={() => onPick(file)}
    />
  );
  return (
    <>
      <div className={styles.search}>
        <input
          className={styles.searchInput}
          type="text"
          value={query}
          aria-label={t('library.useFileModal.searchFoldersAria', {
            defaultValue: 'Search your folders by file name',
          })}
          placeholder={t('library.useFileModal.searchFoldersPlaceholder', {
            defaultValue: 'Search your folders by file name...',
          })}
          disabled={busy}
          onChange={(e) => onQuery(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !busy) onSearch();
          }}
        />
        <button
          className="btn btn--sm btn--secondary"
          type="button"
          disabled={busy}
          onClick={onSearch}
        >
          {t('common.action.search', { defaultValue: 'Search' })}
        </button>
      </div>
      <div className={styles.results} data-testid="use-file-folder-results">
        {error ? (
          <div className={clsx(styles.hint, styles.hintError)}>
            {t('library.useFileModal.errorPrefix', {
              defaultValue: 'Error: {{message}}',
              message: error,
            })}
          </div>
        ) : loading ? (
          <div className={styles.hint}>
            {hits || query
              ? t('library.useFileModal.searching', { defaultValue: 'Searching...' })
              : t('library.useFileModal.opening', { defaultValue: 'Opening...' })}
          </div>
        ) : hits ? (
          <>
            <div className={styles.crumbs}>
              <button type="button" className={styles.crumbUp} onClick={onClearSearch}>
                {t('library.useFileModal.foldersCrumb', { defaultValue: '‹ Folders' })}
              </button>
              <span className={styles.crumbPath}>
                {t('library.useFileModal.fileCount', {
                  count: hits.files.length,
                  defaultValue_one: '{{count}} file',
                  defaultValue_other: '{{count}} files',
                })}
                {hits.truncated
                  ? t('library.useFileModal.moreThanShown', {
                      defaultValue: ', more than shown: try more words',
                    })
                  : ''}
              </span>
            </div>
            {hits.files.length === 0 ? (
              <div className={styles.hint}>
                {t('library.useFileModal.noAudioMatch', {
                  defaultValue: 'No audio file has that in its name.',
                })}
              </div>
            ) : (
              hits.files.map((file) => fileRow(file, file.folder || ''))
            )}
          </>
        ) : listing === null ? null : listing.path === null ? (
          listing.roots.length === 0 ? (
            <div className={styles.hint}>
              {t('library.useFileModal.noFolders', {
                defaultValue: 'No music folders are set up yet.',
              })}
            </div>
          ) : (
            <div className={styles.rootGrid}>
              {listing.roots.map((root) => (
                <button
                  key={root.key}
                  type="button"
                  className={styles.rootCard}
                  disabled={busy}
                  onClick={() => onOpen(root.path)}
                >
                  <span className={styles.rootTop}>
                    <FolderIcon />
                    <span className={styles.rootLabel}>{root.label}</span>
                    {root.read_only ? <ReadOnlyBadge /> : null}
                  </span>
                  <span className={styles.rootPath} title={root.path}>
                    {root.path}
                  </span>
                </button>
              ))}
            </div>
          )
        ) : (
          <>
            <div className={styles.crumbs}>
              <button
                type="button"
                className={styles.crumbUp}
                disabled={busy}
                onClick={() => onOpen(listing.parent)}
              >
                ‹{' '}
                {listing.parent
                  ? t('library.useFileModal.up', { defaultValue: 'Up' })
                  : t('library.useFileModal.folders', { defaultValue: 'Folders' })}
              </button>
              <span className={styles.crumbPath} title={listing.path}>
                {listing.path}
              </span>
              {listing.read_only ? <ReadOnlyBadge /> : null}
            </div>
            {listing.dirs.length === 0 && listing.files.length === 0 ? (
              <div className={styles.hint}>
                {t('library.useFileModal.emptyFolder', {
                  defaultValue: 'No folders or audio files here.',
                })}
              </div>
            ) : null}
            {listing.dirs.map((dir) => (
              <button
                key={dir.path}
                type="button"
                className={styles.folderRow}
                disabled={busy}
                onClick={() => onOpen(dir.path)}
              >
                <FolderIcon />
                <span className={styles.folderName} title={dir.name}>
                  {dir.name}
                </span>
                <span className={styles.folderChevron} aria-hidden="true">
                  ›
                </span>
              </button>
            ))}
            {listing.files.map((file) => fileRow(file, ''))}
            {listing.truncated ? (
              <div className={styles.hint}>
                {t('library.useFileModal.moreHere', {
                  defaultValue: 'More here than shown. Search by name instead.',
                })}
              </div>
            ) : null}
          </>
        )}
      </div>
    </>
  );
}

const VERDICTS = {
  match: {
    key: 'library.useFileModal.verdictMatch',
    head: "It's this song",
    tone: styles.verdictMatch,
    icon: '✓',
  },
  unsure: {
    key: 'library.useFileModal.verdictUnsure',
    head: "Couldn't confirm it's this song",
    tone: styles.verdictUnsure,
    icon: '?',
  },
  mismatch: {
    key: 'library.useFileModal.verdictMismatch',
    head: 'Sounds like another song',
    tone: styles.verdictMismatch,
    icon: '!',
  },
  unchecked: {
    key: 'library.useFileModal.verdictUnchecked',
    head: 'Not checked',
    tone: styles.verdictUnsure,
    icon: '?',
  },
} as const;

function verdictDetail(check: UseFileCheck): string {
  const heard = check.heard?.title
    ? `"${check.heard.title}"${
        check.heard.artist
          ? i18nT('library.useFileModal.heardBy', {
              defaultValue: ' by {{artist}}',
              artist: check.heard.artist,
            })
          : ''
      }`
    : '';
  if (check.verdict === 'match')
    return heard
      ? i18nT('library.useFileModal.heardIt', {
          defaultValue: 'AcoustID heard {{heard}}.',
          heard,
        })
      : i18nT('library.useFileModal.recognised', {
          defaultValue: 'AcoustID recognised the recording.',
        });
  if (check.verdict === 'mismatch')
    return i18nT('library.useFileModal.mismatchDetail', {
      defaultValue:
        'AcoustID heard {{heard}}, not "{{title}}". You can still use it, it asks first.',
      heard:
        heard ||
        i18nT('library.useFileModal.differentRecording', {
          defaultValue: 'a different recording',
        }),
      title: check.target.title,
    });
  if (check.verdict === 'unchecked')
    return i18nT('library.useFileModal.uncheckedDetail', {
      defaultValue:
        "{{message}}, so the file wasn't fingerprinted. Listen first if you're not sure.",
      message:
        check.message ||
        i18nT('library.useFileModal.notSetUp', { defaultValue: "AcoustID isn't set up" }),
    });
  return heard
    ? i18nT('library.useFileModal.closestGuess', {
        defaultValue: "AcoustID's closest guess was {{heard}}. Listen first if you're not sure.",
        heard,
      })
    : i18nT('library.useFileModal.unknownRecording', {
        defaultValue: "AcoustID didn't know this recording. Listen first if you're not sure.",
      });
}

function CheckPanel({
  check,
  sentFromHere,
  keepOriginal,
  onKeepOriginal,
  busy,
}: {
  check: UseFileCheck;
  sentFromHere: boolean;
  keepOriginal: boolean;
  onKeepOriginal: (value: boolean) => void;
  busy: boolean;
}) {
  const { t } = useTranslation();
  const verdict = VERDICTS[check.verdict] ?? VERDICTS.unsure;
  const delta = check.duration;
  const had = check.replaces;
  const wantedLength = formatClock(had?.duration_ms ?? check.target.duration_ms);
  const fileLength = formatClock(check.file.duration_ms);
  return (
    <section
      className={styles.check}
      data-testid="use-file-check"
      aria-label={t('library.useFileModal.checkAria', { defaultValue: 'The check' })}
    >
      <div className={clsx(styles.verdict, verdict.tone)} data-verdict={check.verdict}>
        <span className={styles.verdictIcon} aria-hidden="true">
          {verdict.icon}
        </span>
        <span className={styles.verdictText}>
          <span className={styles.verdictHead}>
            {t(verdict.key, { defaultValue: verdict.head })}
          </span>
          <span className={styles.verdictDetail}>{verdictDetail(check)}</span>
        </span>
      </div>
      <table
        className={styles.compare}
        aria-label={t('library.useFileModal.compareAria', {
          defaultValue: 'Wanted track and file',
        })}
      >
        <thead>
          <tr>
            <th scope="col">
              <span className={styles.srOnly}>
                {t('library.useFileModal.what', { defaultValue: 'What' })}
              </span>
            </th>
            <th scope="col">
              {had
                ? t('library.useFileModal.youHave', { defaultValue: 'You have' })
                : t('library.useFileModal.wanted', { defaultValue: 'Wanted' })}
            </th>
            <th scope="col">{t('library.useFileModal.thisFile', { defaultValue: 'This file' })}</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">{t('library.useFileModal.trackTitle', { defaultValue: 'Title' })}</th>
            <td>{check.target.title}</td>
            <td>{check.file.tags?.title || check.file.name}</td>
          </tr>
          <tr>
            <th scope="row">{t('library.useFileModal.artist', { defaultValue: 'Artist' })}</th>
            <td>{check.target.artist || '—'}</td>
            <td>{check.file.tags?.artist || '—'}</td>
          </tr>
          <tr>
            <th scope="row">{t('library.useFileModal.length', { defaultValue: 'Length' })}</th>
            <td>{wantedLength || '—'}</td>
            <td>
              {fileLength || '—'}
              {delta && delta.delta_s !== 0 ? (
                <span className={clsx(styles.delta, !delta.close && styles.deltaFar)}>
                  {delta.delta_s > 0 ? '+' : '−'}
                  {Math.abs(delta.delta_s)}s
                </span>
              ) : null}
            </td>
          </tr>
          <tr>
            <th scope="row">{t('library.useFileModal.quality', { defaultValue: 'Quality' })}</th>
            <td>
              {had ? (
                <>
                  {fileQuality(had) || '—'}
                  {had.size ? <span className={styles.muted}> · {fileSize(had.size)}</span> : null}
                </>
              ) : (
                t('library.useFileModal.yourQualityProfile', {
                  defaultValue: 'Your quality profile',
                })
              )}
            </td>
            <td>
              {fileQuality(check.file) || '—'}
              {check.file.size ? (
                <span className={styles.muted}> · {fileSize(check.file.size)}</span>
              ) : null}
            </td>
          </tr>
        </tbody>
      </table>
      {check.read_only ? (
        <div className={styles.readOnly}>
          <ReadOnlyBadge />
          <span>
            {t('library.useFileModal.readOnlyNote', {
              defaultValue:
                "It's in a read-only folder, so it's linked where it is. SoulSync won't move it, rename it or change its tags.",
            })}
          </span>
        </div>
      ) : null}
      {check.plan === 'relink' && check.move ? (
        <MovePreview preview={check.move} />
      ) : check.plan === 'import' ? (
        <div className={styles.plan}>
          <h4 className={styles.planHeading}>
            {t('library.useFileModal.whatHappens', { defaultValue: 'What happens' })}
          </h4>
          <p className={styles.planSentence}>
            {t('library.useFileModal.importPlan', {
              defaultValue:
                "It's imported like a download: tagged for this track, named by your template and filed into the album folder. The wishlist entry goes and your media server is told.",
            })}
          </p>
          {had ? <p className={styles.planSentence}>{oldGoesMessage(had)}</p> : null}
          {had?.better === false ? (
            <p className={styles.planWarning}>
              {t('library.useFileModal.notBetter', {
                defaultValue: "Your quality profile doesn't rank this file above the one you have.",
              })}
            </p>
          ) : null}
          {sentFromHere ? (
            <p className={styles.note}>
              {t('library.useFileModal.staysHere', {
                defaultValue: 'The file on this computer stays as it is.',
              })}
            </p>
          ) : (
            <label className={styles.keep}>
              <input
                type="checkbox"
                checked={keepOriginal}
                disabled={busy}
                onChange={(e) => onKeepOriginal(e.target.checked)}
              />
              <span className={styles.keepText}>
                {t('library.useFileModal.keepOriginal', {
                  defaultValue: 'Keep the original where it is',
                })}
                <span className={styles.keepHint}>
                  {keepOriginal
                    ? t('library.useFileModal.keepCopy', {
                        defaultValue: 'A copy is imported, the file in your folder stays.',
                      })
                    : t('library.useFileModal.movesOut', {
                        defaultValue: 'It moves out of {{folder}}.',
                        folder: check.folder,
                      })}
                </span>
              </span>
            </label>
          )}
        </div>
      ) : check.plan === 'link_in_place' ? (
        <div className={styles.plan}>
          <h4 className={styles.planHeading}>
            {t('library.useFileModal.whatHappens', { defaultValue: 'What happens' })}
          </h4>
          <p className={styles.planSentence}>
            {t('library.useFileModal.linkPlan', {
              defaultValue:
                'The track points at this file. The wishlist entry goes and your media server is told.',
            })}
          </p>
        </div>
      ) : null}
    </section>
  );
}

/** Provider and MusicBrainz ids: real changes, but nobody reads them first. */
export function isIdTag(field: string): boolean {
  return /\bid$/i.test(field.trim());
}

function MovePreview({ preview }: { preview: SlotMovePreview }) {
  const { t } = useTranslation();
  const { source, path, tags } = preview;
  const [showIds, setShowIds] = useState(false);
  const named = tags.changes.filter((change) => !isIdTag(change.field));
  const ids = tags.changes.filter((change) => isIdTag(change.field));
  const rows = showIds ? [...named, ...ids] : named;
  return (
    <section
      className={styles.plan}
      data-testid="move-track-preview"
      aria-label={t('library.useFileModal.whatHappens', { defaultValue: 'What happens' })}
    >
      <h4 className={styles.planHeading}>
        {t('library.useFileModal.whatHappens', { defaultValue: 'What happens' })}
      </h4>
      <p className={styles.planSentence}>
        {t('library.useFileModal.moveSentence', {
          defaultValue:
            '"{{title}}" leaves {{album}} and fills this slot. Its file moves, nothing is copied.',
          title: source.title,
          album:
            source.album_title || t('library.useFileModal.itsAlbum', { defaultValue: 'its album' }),
        })}
        {preview.source_album_left_empty
          ? ` ${t('library.useFileModal.oldAlbumLeft', {
              defaultValue: '{{album}} has nothing else on it, so it leaves your library.',
              album:
                source.album_title ||
                t('library.useFileModal.itsOldAlbum', { defaultValue: 'Its old album' }),
            })}`
          : ''}
      </p>
      <div>
        <div className={styles.planLabel}>
          {t('library.useFileModal.file', { defaultValue: 'File' })}
        </div>
        {path.new && !path.unchanged ? (
          <dl className={styles.move} data-testid="move-track-file">
            <dt>{t('library.useFileModal.from', { defaultValue: 'From' })}</dt>
            <dd title={path.current}>{path.current}</dd>
            <dt>{t('library.useFileModal.to', { defaultValue: 'To' })}</dt>
            <dd className={styles.moveTo} title={path.new}>
              {path.new}
            </dd>
          </dl>
        ) : (
          <dl className={styles.move} data-testid="move-track-file">
            <dt>{t('library.useFileModal.staysAt', { defaultValue: 'Stays at' })}</dt>
            <dd title={path.current}>{path.current}</dd>
          </dl>
        )}
        {path.new && path.unchanged ? (
          <div className={styles.note}>
            {t('library.useFileModal.alreadyInPlace', {
              defaultValue: 'It is already where this album puts it.',
            })}
          </div>
        ) : null}
        {!path.new && path.reason ? <div className={styles.note}>{path.reason}</div> : null}
        {path.collision ? (
          <div className={styles.note}>
            {t('library.useFileModal.collisionNote', {
              defaultValue: 'Another file of this album is already at that path, so it stays.',
            })}
          </div>
        ) : null}
      </div>
      {preview.read_only ? null : (
        <div>
          <div className={styles.planLabel}>
            {t('library.useFileModal.tags', { defaultValue: 'Tags' })}
          </div>
          {tags.changes.length ? (
            <>
              <table
                className={styles.tags}
                aria-label={t('library.useFileModal.tagsThatChange', {
                  defaultValue: 'Tags that change',
                })}
              >
                <thead>
                  <tr>
                    <th scope="col">{t('library.useFileModal.tag', { defaultValue: 'Tag' })}</th>
                    <th scope="col">
                      {t('library.useFileModal.nowAfter', { defaultValue: 'Now → After' })}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((change) => (
                    <TagRow key={change.field} change={change} />
                  ))}
                </tbody>
              </table>
              {ids.length ? (
                <button
                  type="button"
                  className={styles.more}
                  aria-expanded={showIds}
                  onClick={() => setShowIds((v) => !v)}
                >
                  {showIds
                    ? t('library.useFileModal.hideIds', { defaultValue: 'Hide the ids' })
                    : named.length
                      ? t('library.useFileModal.andIds', {
                          count: ids.length,
                          defaultValue_one: 'and {{count}} id',
                          defaultValue_other: 'and {{count}} ids',
                        })
                      : t('library.useFileModal.idChanges', {
                          count: ids.length,
                          defaultValue_one: '{{count}} id changes',
                          defaultValue_other: '{{count}} ids change',
                        })}
                </button>
              ) : null}
            </>
          ) : (
            <div className={styles.note}>
              {tags.error
                ? t('library.useFileModal.tagsError', {
                    defaultValue: 'Tags: {{error}}',
                    error: tags.error,
                  })
                : t('library.useFileModal.tagsMatch', {
                    defaultValue: 'The tags already match this slot.',
                  })}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function TagRow({ change }: { change: SlotMoveTagChange }) {
  return (
    <tr>
      <th scope="row">{change.field}</th>
      <td>
        <span className={styles.tagFrom}>{tagValue(change.from)}</span>
        <span className={styles.arrow}>→</span>
        <span>{tagValue(change.to)}</span>
      </td>
    </tr>
  );
}
