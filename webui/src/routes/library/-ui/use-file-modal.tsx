import clsx from 'clsx';
import { useEffect, useState } from 'react';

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
  fileQuality,
  fileSize,
  linkUseFile,
  searchFolderFiles,
} from '../-library-v2.use-file';
import { BodyPortal } from '../../artist-detail/-ui/portal';
import styles from './use-file-modal.module.css';

type Source = 'library' | 'folders';

/**
 * Use a file I have (was "Move a track here", #2193): a wanted or missing
 * track takes a file you already have instead of a download.
 *
 * Your library: a track you have somewhere else is relinked, its file moves
 * here, nothing is copied. Your folders: a file under the library, music,
 * import or downloads folders goes through the normal import. A file in a
 * read-only folder is linked where it is. Every pick is fingerprinted first,
 * and one that sounds like another song needs "use it anyway".
 */
export function UseFileModal({
  trackId,
  title,
  trackNumber,
  albumTitle,
  artistName,
  eyebrow = 'Missing album track',
  onLinked,
  onClose,
}: {
  trackId: number;
  title: string;
  trackNumber?: number | null;
  albumTitle: string;
  artistName: string;
  eyebrow?: string;
  onLinked: (result: UseFileResult) => void;
  onClose: () => void;
}) {
  const [source, setSource] = useState<Source>('library');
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
    void runSearch(query);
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
    setSource(next);
    if (next === 'folders' && listing === null) void openFolder(null);
  };

  const pick = async (key: string, label: string, what: UseFilePick) => {
    setPicked({ key, label, pick: what });
    setCheck(null);
    setCheckError('');
    setKeepOriginal(false);
    setChecking(true);
    try {
      setCheck(await checkUseFile(trackId, what));
    } catch (error) {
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
        ? `"${check.heard.title}"${check.heard.artist ? ` by ${check.heard.artist}` : ''}`
        : 'another recording';
      const ok = await window.showConfirmDialog?.({
        title: 'Use it anyway?',
        message: `AcoustID heard ${heard} in this file, not "${check.target.title}". Link it to "${check.target.title}" anyway?`,
        confirmText: 'Use it anyway',
        destructive: true,
      });
      if (!ok) return;
    }
    setBusy(true);
    try {
      const result = await linkUseFile(trackId, picked.pick, { useAnyway, keepOriginal });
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
          aria-label="Use a file I have"
        >
          <div className={styles.header}>
            <div className={styles.heading}>
              <h3 className={styles.title}>Use a file I have</h3>
              <div className={styles.subtitle}>
                Link a file you already have instead of downloading it. It&apos;s checked first.
              </div>
            </div>
            <button
              className={styles.close}
              type="button"
              aria-label="Close"
              disabled={busy}
              onClick={close}
            >
              ×
            </button>
          </div>
          <div className={styles.body}>
            <div className={styles.slot}>
              <div className={styles.eyebrow}>{eyebrow}</div>
              <div className={styles.slotTitle}>
                {trackNumber != null ? `#${String(trackNumber)} ` : ''}
                {title || 'Unknown Track'}
              </div>
              <div className={styles.slotMeta}>
                {artistName}
                {albumTitle ? ` · ${albumTitle}` : ''}
              </div>
            </div>
            <div className={styles.tabs} role="tablist" aria-label="Where the file is">
              {(
                [
                  ['library', 'Your library'],
                  ['folders', 'Your folders'],
                ] as const
              ).map(([key, label]) => (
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
                    aria-label="Search your library"
                    placeholder="Search your library by title or artist..."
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
                    Search
                  </button>
                </div>
                <div className={styles.results} data-testid="use-file-library-results">
                  {searchError ? (
                    <div className={clsx(styles.hint, styles.hintError)}>Error: {searchError}</div>
                  ) : results === null ? (
                    <div className={styles.hint}>Searching...</div>
                  ) : results.length === 0 ? (
                    <div className={styles.hint}>
                      {query.trim()
                        ? 'No tracks with a file match that. Try the artist or a shorter title, or look in your folders.'
                        : 'Enter a title or artist to search.'}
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
                            void pick(key, song.title || 'the track', {
                              sourceTrackId: Number(song.track_id),
                            })
                          }
                          title={song.title || 'Unknown'}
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
                Listening to the file to check it&apos;s the right song...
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
                keepOriginal={keepOriginal}
                onKeepOriginal={setKeepOriginal}
                busy={busy}
              />
            ) : null}
          </div>
          <div className={styles.footer}>
            {check?.needs_override ? (
              <span className={styles.footerNote}>This file sounds like another song.</span>
            ) : null}
            <button
              className="btn btn--sm btn--secondary"
              type="button"
              disabled={busy}
              onClick={close}
            >
              Cancel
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
  if (!check) return 'Use this file';
  if (check.needs_override) return 'Use it anyway…';
  if (check.plan === 'import') return 'Import here';
  if (check.plan === 'link_in_place') return 'Link here';
  return 'Move here';
}

function workingLabel(check: UseFileCheck | null): string {
  if (check?.plan === 'import') return 'Importing...';
  if (check?.plan === 'link_in_place') return 'Linking...';
  return 'Moving...';
}

function doneMessage(
  result: UseFileResult,
  label: string,
  albumTitle: string,
  check: UseFileCheck,
): string {
  const into = albumTitle || check.target.title;
  if (result.plan === 'link_in_place') return `Linked "${label}" where it is.`;
  if (result.plan === 'import')
    return `Imported "${label}" as "${check.target.title}".${
      result.kept_original ? ' The original stays where it was.' : ''
    }`;
  const filed =
    result.organize?.queued || result.organize?.reason === 'already_queued'
      ? ' The file is being moved into the album folder.'
      : '';
  return `Moved "${label}" into ${into}.${filed}`;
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
  return (
    <span className={styles.badge} title="SoulSync never changes files in this folder">
      read-only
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
          aria-label="Search your folders by file name"
          placeholder="Search your folders by file name..."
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
          Search
        </button>
      </div>
      <div className={styles.results} data-testid="use-file-folder-results">
        {error ? (
          <div className={clsx(styles.hint, styles.hintError)}>Error: {error}</div>
        ) : loading ? (
          <div className={styles.hint}>{hits || query ? 'Searching...' : 'Opening...'}</div>
        ) : hits ? (
          <>
            <div className={styles.crumbs}>
              <button type="button" className={styles.crumbUp} onClick={onClearSearch}>
                ‹ Folders
              </button>
              <span className={styles.crumbPath}>
                {hits.files.length} {hits.files.length === 1 ? 'file' : 'files'}
                {hits.truncated ? ', more than shown: try more words' : ''}
              </span>
            </div>
            {hits.files.length === 0 ? (
              <div className={styles.hint}>No audio file has that in its name.</div>
            ) : (
              hits.files.map((file) => fileRow(file, file.folder || ''))
            )}
          </>
        ) : listing === null ? null : listing.path === null ? (
          listing.roots.length === 0 ? (
            <div className={styles.hint}>No music folders are set up yet.</div>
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
                ‹ {listing.parent ? 'Up' : 'Folders'}
              </button>
              <span className={styles.crumbPath} title={listing.path}>
                {listing.path}
              </span>
              {listing.read_only ? <ReadOnlyBadge /> : null}
            </div>
            {listing.dirs.length === 0 && listing.files.length === 0 ? (
              <div className={styles.hint}>No folders or audio files here.</div>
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
              <div className={styles.hint}>More here than shown. Search by name instead.</div>
            ) : null}
          </>
        )}
      </div>
    </>
  );
}

const VERDICTS = {
  match: { head: "It's this song", tone: styles.verdictMatch, icon: '✓' },
  unsure: { head: "Couldn't confirm it's this song", tone: styles.verdictUnsure, icon: '?' },
  mismatch: { head: 'Sounds like another song', tone: styles.verdictMismatch, icon: '!' },
  unchecked: { head: 'Not checked', tone: styles.verdictUnsure, icon: '?' },
} as const;

function verdictDetail(check: UseFileCheck): string {
  const heard = check.heard?.title
    ? `"${check.heard.title}"${check.heard.artist ? ` by ${check.heard.artist}` : ''}`
    : '';
  if (check.verdict === 'match')
    return heard ? `AcoustID heard ${heard}.` : 'AcoustID recognised the recording.';
  if (check.verdict === 'mismatch')
    return `AcoustID heard ${heard || 'a different recording'}, not "${check.target.title}". You can still use it, it asks first.`;
  if (check.verdict === 'unchecked')
    return `${check.message || "AcoustID isn't set up"}, so the file wasn't fingerprinted. Listen first if you're not sure.`;
  return heard
    ? `AcoustID's closest guess was ${heard}. Listen first if you're not sure.`
    : "AcoustID didn't know this recording. Listen first if you're not sure.";
}

function CheckPanel({
  check,
  keepOriginal,
  onKeepOriginal,
  busy,
}: {
  check: UseFileCheck;
  keepOriginal: boolean;
  onKeepOriginal: (value: boolean) => void;
  busy: boolean;
}) {
  const verdict = VERDICTS[check.verdict] ?? VERDICTS.unsure;
  const delta = check.duration;
  const wantedLength = formatClock(check.target.duration_ms);
  const fileLength = formatClock(check.file.duration_ms);
  return (
    <section className={styles.check} data-testid="use-file-check" aria-label="The check">
      <div className={clsx(styles.verdict, verdict.tone)} data-verdict={check.verdict}>
        <span className={styles.verdictIcon} aria-hidden="true">
          {verdict.icon}
        </span>
        <span className={styles.verdictText}>
          <span className={styles.verdictHead}>{verdict.head}</span>
          <span className={styles.verdictDetail}>{verdictDetail(check)}</span>
        </span>
      </div>
      <table className={styles.compare} aria-label="Wanted track and file">
        <thead>
          <tr>
            <th scope="col">
              <span className={styles.srOnly}>What</span>
            </th>
            <th scope="col">Wanted</th>
            <th scope="col">This file</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <th scope="row">Title</th>
            <td>{check.target.title}</td>
            <td>{check.file.tags?.title || check.file.name}</td>
          </tr>
          <tr>
            <th scope="row">Artist</th>
            <td>{check.target.artist || '—'}</td>
            <td>{check.file.tags?.artist || '—'}</td>
          </tr>
          <tr>
            <th scope="row">Length</th>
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
            <th scope="row">Quality</th>
            <td>Your quality profile</td>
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
            It&apos;s in a read-only folder, so it&apos;s linked where it is. SoulSync won&apos;t
            move it, rename it or change its tags.
          </span>
        </div>
      ) : null}
      {check.plan === 'relink' && check.move ? (
        <MovePreview preview={check.move} />
      ) : check.plan === 'import' ? (
        <div className={styles.plan}>
          <h4 className={styles.planHeading}>What happens</h4>
          <p className={styles.planSentence}>
            It&apos;s imported like a download: tagged for this track, named by your template and
            filed into the album folder. The wishlist entry goes and your media server is told.
          </p>
          <label className={styles.keep}>
            <input
              type="checkbox"
              checked={keepOriginal}
              disabled={busy}
              onChange={(e) => onKeepOriginal(e.target.checked)}
            />
            <span className={styles.keepText}>
              Keep the original where it is
              <span className={styles.keepHint}>
                {keepOriginal
                  ? 'A copy is imported, the file in your folder stays.'
                  : `It moves out of ${check.folder}.`}
              </span>
            </span>
          </label>
        </div>
      ) : check.plan === 'link_in_place' ? (
        <div className={styles.plan}>
          <h4 className={styles.planHeading}>What happens</h4>
          <p className={styles.planSentence}>
            The track points at this file. The wishlist entry goes and your media server is told.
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
  const { source, path, tags } = preview;
  const [showIds, setShowIds] = useState(false);
  const named = tags.changes.filter((change) => !isIdTag(change.field));
  const ids = tags.changes.filter((change) => isIdTag(change.field));
  const rows = showIds ? [...named, ...ids] : named;
  return (
    <section className={styles.plan} data-testid="move-track-preview" aria-label="What happens">
      <h4 className={styles.planHeading}>What happens</h4>
      <p className={styles.planSentence}>
        &quot;{source.title}&quot; leaves {source.album_title || 'its album'} and fills this slot.
        Its file moves, nothing is copied.
        {preview.source_album_left_empty
          ? ` ${source.album_title || 'Its old album'} has nothing else on it, so it leaves your library.`
          : ''}
      </p>
      <div>
        <div className={styles.planLabel}>File</div>
        {path.new && !path.unchanged ? (
          <dl className={styles.move} data-testid="move-track-file">
            <dt>From</dt>
            <dd title={path.current}>{path.current}</dd>
            <dt>To</dt>
            <dd className={styles.moveTo} title={path.new}>
              {path.new}
            </dd>
          </dl>
        ) : (
          <dl className={styles.move} data-testid="move-track-file">
            <dt>Stays at</dt>
            <dd title={path.current}>{path.current}</dd>
          </dl>
        )}
        {path.new && path.unchanged ? (
          <div className={styles.note}>It is already where this album puts it.</div>
        ) : null}
        {!path.new && path.reason ? <div className={styles.note}>{path.reason}</div> : null}
        {path.collision ? (
          <div className={styles.note}>
            Another file of this album is already at that path, so it stays.
          </div>
        ) : null}
      </div>
      {preview.read_only ? null : (
        <div>
          <div className={styles.planLabel}>Tags</div>
          {tags.changes.length ? (
            <>
              <table className={styles.tags} aria-label="Tags that change">
                <thead>
                  <tr>
                    <th scope="col">Tag</th>
                    <th scope="col">Now → After</th>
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
                    ? 'Hide the ids'
                    : named.length
                      ? `and ${ids.length} ${ids.length === 1 ? 'id' : 'ids'}`
                      : `${ids.length} ${ids.length === 1 ? 'id changes' : 'ids change'}`}
                </button>
              ) : null}
            </>
          ) : (
            <div className={styles.note}>
              {tags.error ? `Tags: ${tags.error}` : 'The tags already match this slot.'}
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
