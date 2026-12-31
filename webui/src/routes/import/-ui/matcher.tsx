import type { TFunction } from 'i18next';

import { useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import clsx from 'clsx';
import { type DragEvent, Fragment, useEffect, useRef, useState } from 'react';

import { Button, Select, TextInput } from '@/components/form/form';
import { Notice } from '@/components/primitives';
import { t as i18nT, useTranslation } from '@/i18n';
import { browserSafeImageUrl } from '@/platform/artwork-thumb';

import type {
  ImportAlbumMatch,
  ImportAlbumMatchPayload,
  ImportAlbumResult,
  ImportInboxFile,
  ImportInboxItem,
  ImportLibraryStatus,
  ImportPreviewTrack,
  ImportStagingFile,
  ImportTrackResult,
  LibraryOwnedEntry,
} from '../-import.types';

import {
  checkLibraryTracks,
  fingerprintImportFiles,
  importInboxQueryOptions,
  importSearchSourcesQueryOptions,
  matchImportAlbum,
  previewImportAlbum,
  saveImportDefaultSearchSource,
  searchImportAlbums,
  searchImportTracks,
} from '../-import.api';
import {
  formatDuration,
  getDisplayedMatchFile,
  getEffectiveAlbumMatches,
  getImportSourceBadgeText,
  getImportSourceLabel,
  getTrackDisplayInfo,
  getUnmatchedStagingFiles,
  IMPORT_PLACEHOLDER_IMAGE,
} from '../-import.helpers';
import {
  describeFile,
  describeItemFiles,
  formatBitrate,
  itemTitle,
  ownTagsFiles,
  siblingRelease,
} from '../-import.inbox';
import styles from './import-page.module.css';
import { fallbackImage, getErrorMessage, useImportQueueActions } from './import-shared';

/**
 * The matcher for one inbox item. Picard's shape: the release on the left
 * (what it is, the other candidates, a search for when none fit), the
 * track table on the right (each release track beside the file matched to
 * it, with the file's own length and quality so a mismatch is visible
 * before the import). Singles get the same page with track candidates on
 * the left.
 */
export function Matcher({ itemKey }: { itemKey: string }) {
  const { t } = useTranslation();
  const inbox = useQuery(importInboxQueryOptions());
  const item = inbox.data?.items?.find((row) => row.key === itemKey);

  if (inbox.isLoading) {
    return (
      <div className={styles.centered}>
        {t('import.matcher.loading', { defaultValue: 'Loading…' })}
      </div>
    );
  }
  if (!item || !item.in_staging) {
    return (
      <div className={styles.empty}>
        <div className={styles.emptyTitle}>
          {t('import.matcher.gone.title', {
            defaultValue: 'This item is no longer in the import folder',
          })}
        </div>
        <div>
          {t('import.matcher.gone.hint', {
            defaultValue: 'It was imported, moved, or the folder was re-read.',
          })}
        </div>
        <div style={{ marginTop: 12 }}>
          <Link to="/import" className={styles.matcherBack}>
            {t('import.matcher.gone.back', { defaultValue: '← Back to the inbox' })}
          </Link>
        </div>
      </div>
    );
  }
  return <MatcherFor key={item.key} item={item} />;
}

/** one file can be looked up as a song or as a part of its release, whichever
 * the catalogue has (#3183) */
function MatcherFor({ item }: { item: ImportInboxItem }) {
  const [as, setAs] = useState(item.kind);
  const oneFile = item.files.length === 1;
  return as === 'single' ? (
    <SingleMatcher item={item} onOther={item.kind === 'album' ? () => setAs('album') : undefined} />
  ) : (
    <AlbumMatcher item={item} onOther={oneFile ? () => setAs('single') : undefined} />
  );
}

/** the inbox's file shape, as the album match helpers expect it */
function toStagingFile(file: ImportInboxFile): ImportStagingFile {
  return {
    filename: file.filename,
    rel_path: file.rel_path,
    full_path: file.full_path,
    title: file.title,
    artist: file.artist,
    album: file.album,
    track_number: file.track_number,
    disc_number: file.disc_number,
    extension: file.extension,
    size: file.size,
    duration_ms: file.duration_ms,
    bitrate: file.bitrate,
  };
}

function albumMetaLine(
  album: {
    total_tracks?: number | null;
    release_date?: string | null;
    format?: string | null;
    country?: string | null;
    label?: string | null;
    disambiguation?: string | null;
  },
  t: TFunction = i18nT,
): string {
  return [
    album.release_date?.substring(0, 4),
    album.total_tracks
      ? t('import.matcher.albumTracks', {
          count: album.total_tracks,
          defaultValue_one: '{{count}} track',
          defaultValue_other: '{{count}} tracks',
        })
      : '',
    album.format,
    album.country,
    album.label,
    album.disambiguation,
  ]
    .filter(Boolean)
    .join(' · ');
}

// ── album mode ──────────────────────────────────────────────────────

function AlbumMatcher({ item, onOther }: { item: ImportInboxItem; onOther?: () => void }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { addQueueJob } = useImportQueueActions();
  const queryClient = useQueryClient();
  const sources = useQuery(importSearchSourcesQueryOptions());
  const stagingFiles = item.files.map(toStagingFile);
  const defaultSource = sources.data?.default_source ?? '';

  const [candidates, setCandidates] = useState<ImportAlbumResult[]>([]);
  const [lookupSource, setLookupSource] = useState<string | null>(null);
  const [searching, setSearching] = useState(false);
  const [searchError, setSearchError] = useState<string | null>(null);
  const [query, setQuery] = useState(() => [item.artist, item.name].filter(Boolean).join(' '));
  const [sourceOverride, setSourceOverride] = useState('');
  // #2203: the search was a pasted link; its source, and why it found nothing
  const [linkResult, setLinkResult] = useState<{ source: string; message: string } | null>(null);
  const [savingDefault, setSavingDefault] = useState(false);

  const [selected, setSelected] = useState<ImportAlbumResult | null>(null);
  const [match, setMatch] = useState<ImportAlbumMatchPayload | null>(null);
  const [matching, setMatching] = useState(false);
  const [matchError, setMatchError] = useState<string | null>(null);
  const [overrides, setOverrides] = useState<Record<number, number>>({});
  const [dragOver, setDragOver] = useState<number | null>(null);
  const [heldChip, setHeldChip] = useState<number | null>(null);
  const [preview, setPreview] = useState<ImportPreviewTrack[] | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [owned, setOwned] = useState<Record<string, LibraryOwnedEntry>>({});
  const [fingerprinting, setFingerprinting] = useState(false);
  const [fingerprintNote, setFingerprintNote] = useState<string | null>(null);

  // for the folder whose tags and name say nothing: ask the audio itself.
  // three files name the artist; the folder name is the best guess at the
  // album, and the search runs from the two.
  const fingerprint = async () => {
    setFingerprinting(true);
    setFingerprintNote(null);
    try {
      const res = await fingerprintImportFiles(item.files.slice(0, 3).map((f) => f.full_path));
      if (!res.artist) {
        setFingerprintNote(
          res.recognised
            ? t('import.matcher.fingerprint.noArtist', {
                defaultValue: 'Recognised the tracks but not the artist',
              })
            : t('import.matcher.fingerprint.notRecognised', {
                defaultValue: 'AcoustID did not recognise these files',
              }),
        );
        return;
      }
      const titles = (res.results ?? []).map((r) => r.title).filter(Boolean);
      setFingerprintNote(
        titles.length
          ? t('import.matcher.fingerprint.soundsLikeTitles', {
              artist: res.artist,
              titles: titles.slice(0, 2).join(', '),
              defaultValue: 'Sounds like {{artist}} ({{titles}})',
            })
          : t('import.matcher.fingerprint.soundsLike', {
              artist: res.artist,
              defaultValue: 'Sounds like {{artist}}',
            }),
      );
      const guess = `${res.artist} ${item.name && item.name !== item.folder_name ? item.name : item.folder_name}`;
      setQuery(guess);
      await search(guess, sourceOverride);
    } catch (error) {
      setFingerprintNote(getErrorMessage(error));
    } finally {
      setFingerprinting(false);
    }
  };

  const search = async (text: string, override: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    setSearching(true);
    setSearchError(null);
    try {
      const payload = await searchImportAlbums(trimmed, override || undefined);
      setCandidates(payload.albums ?? []);
      setLookupSource(payload.primary_source ?? null);
      setLinkResult(payload.link ?? null);
      return payload.albums ?? [];
    } catch (error) {
      setSearchError(getErrorMessage(error));
      return [];
    } finally {
      setSearching(false);
    }
  };

  const pick = async (album: ImportAlbumResult) => {
    setSelected(album);
    setMatch(null);
    setMatchError(null);
    setOverrides({});
    setHeldChip(null);
    setMatching(true);
    try {
      const payload = await matchImportAlbum({
        albumId: album.id,
        source: album.source,
        albumName: album.name,
        albumArtist: album.artist,
        filePaths: item.files.map((file) => file.full_path),
      });
      setMatch(payload);
      setOwned({});
      // which of these tracks the library already has: a re-import of an
      // album you own is the commonest surprise, and the cheapest to warn about
      const names = (payload.matches ?? [])
        .map((m) => m.track?.name || m.track?.title || '')
        .filter(Boolean)
        .map((name) => ({ name }));
      if (names.length) {
        void checkLibraryTracks({ artistName: album.artist, albumName: album.name, tracks: names })
          .then((res) => setOwned(res.owned_tracks ?? {}))
          .catch(() => setOwned({}));
      }
    } catch (error) {
      setMatchError(getErrorMessage(error));
    } finally {
      setMatching(false);
    }
  };

  // First open: search from what we know, and if the worker already had a
  // release in mind, open with that one so the user starts from its answer.
  // Waits for the source list: the picker opens on the saved default (#2203).
  const booted = useRef(false);
  // until that is through nothing else is offered: the files' own tags stood
  // there for a moment, with their import button, where the release opens
  const [opening, setOpening] = useState(true);
  const sourcesSettled = sources.isSuccess || sources.isError;
  useEffect(() => {
    if (booted.current || !sourcesSettled) return;
    booted.current = true;
    setSourceOverride(defaultSource);
    void (async () => {
      const found = (await search(query, defaultSource)) ?? [];
      const known = item.album_id
        ? found.find((album) => String(album.id) === String(item.album_id))
        : undefined;
      // #2220: what's left of a folder whose other tracks already imported
      // opens on their release, even when this search didn't list it (it
      // came from another source, or past the first page). picking another
      // edition put the leftovers on a second copy of the album.
      const sibling = known ? null : siblingRelease(item);
      if (sibling) setCandidates((current) => [sibling, ...current]);
      const first = known ?? sibling ?? (item.status === 'needs_review' ? found[0] : undefined);
      if (first) void pick(first);
      setOpening(false);
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sourcesSettled]);

  const saveDefaultSource = async () => {
    setSavingDefault(true);
    try {
      const res = await saveImportDefaultSearchSource(sourceOverride);
      if (!res.success)
        throw new Error(
          res.error ||
            t('import.matcher.couldNotSaveDefault', {
              defaultValue: 'Could not save the default source',
            }),
        );
      queryClient.setQueryData(importSearchSourcesQueryOptions().queryKey, (current) =>
        current ? { ...current, default_source: sourceOverride } : current,
      );
      window.showToast?.(
        t('import.matcher.defaultSaved', {
          defaultValue: 'Import searches start on this source now',
        }),
        'success',
      );
    } catch (error) {
      window.showToast?.(getErrorMessage(error), 'error');
    } finally {
      setSavingDefault(false);
    }
  };

  const matches = match?.matches ?? [];
  const effective = getEffectiveAlbumMatches(matches, stagingFiles, overrides);
  const unmatched = getUnmatchedStagingFiles(matches, stagingFiles, overrides);
  const leftOver = stagingFiles.length - effective.length;
  const ownedCount = matches.filter((m) => {
    const name = m.track?.name || m.track?.title || '';
    return name && owned[name]?.owned;
  }).length;
  // Existing-library pre-check outcomes, from the match payload: what the
  // import will actually do with each track. Counted over the effective
  // matches (after manual re-assignments), not the raw payload.
  const willSkip = effective.filter((m) => m.library_status?.decision === 'skip_owned').length;
  const willUpgrade = effective.filter((m) => m.library_status?.decision === 'upgrade').length;

  // the preview follows the effective matches, so a re-assign re-previews.
  // keyed on the file list so drags that change nothing do not refetch.
  const effectiveKey = effective
    .map((m, i) => `${i}:${m.staging_file?.full_path ?? ''}:${m.track?.track_number ?? ''}`)
    .join('|');
  useEffect(() => {
    const album = match?.album;
    if (!album || effective.length === 0) {
      setPreview(null);
      return;
    }
    let live = true;
    void previewImportAlbum({ album, matches: effective })
      .then((res) => {
        if (live) setPreview(res.tracks ?? []);
      })
      .catch(() => {
        if (live) setPreview(null);
      });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [match?.album, effectiveKey]);

  const assign = (trackIndex: number, fileIndex: number) => {
    setOverrides((current) => {
      const next = { ...current };
      for (const [key, value] of Object.entries(next)) {
        if (value === fileIndex) delete next[Number(key)];
      }
      next[trackIndex] = fileIndex;
      return next;
    });
    setHeldChip(null);
  };
  const unassign = (trackIndex: number) => {
    setOverrides((current) => {
      const next = { ...current };
      delete next[trackIndex];
      if (matches[trackIndex]?.staging_file) next[trackIndex] = -1;
      return next;
    });
  };

  const runImport = () => {
    const album = match?.album;
    if (!album || effective.length === 0) return;
    addQueueJob({
      type: 'album',
      label: album.name,
      sublabel: t('import.matcher.queueLabel', {
        artist: album.artist,
        count: effective.length,
        defaultValue_one: '{{artist}} · {{count}} track',
        defaultValue_other: '{{artist}} · {{count}} tracks',
      }),
      imageUrl: album.image_url,
      items: effective,
      albumData: album,
      historyId: item.history_id,
    });
    void navigate({ to: '/import', search: { filter: 'all' } });
  };
  const importOwnTags = () => {
    addQueueJob({
      type: 'singles',
      label: itemTitle(item),
      sublabel: item.artist,
      imageUrl: null,
      items: ownTagsFiles(item),
      historyId: item.history_id,
    });
    void navigate({ to: '/import', search: { filter: 'all' } });
  };
  const dropRelease = () => {
    setSelected(null);
    setMatch(null);
    setMatchError(null);
    setOverrides({});
    setHeldChip(null);
  };

  return (
    <>
      <MatcherHeader item={item} />
      <div className={styles.matcher} id="import-matcher">
        <aside
          className={styles.pane}
          aria-label={t('import.matcher.releaseAria', { defaultValue: 'Release' })}
        >
          {match?.album ? (
            <ReleaseHero album={match.album} lookupSource={lookupSource} />
          ) : selected ? (
            <ReleaseHero album={selected} lookupSource={lookupSource} />
          ) : (
            <div className={styles.heroMeta}>
              {t('import.matcher.pickRelease', {
                defaultValue: 'Pick a release, or search for one.',
              })}
            </div>
          )}

          <div>
            <div className={styles.paneTitle} style={{ marginBottom: 8 }}>
              {linkResult
                ? t('import.matcher.fromLink', { defaultValue: 'From the link' })
                : selected
                  ? t('import.matcher.otherCandidates', { defaultValue: 'Other candidates' })
                  : t('import.matcher.candidates', { defaultValue: 'Candidates' })}
            </div>
            {searching ? (
              <div className={styles.searchHint}>
                {t('import.matcher.searching', { defaultValue: 'Searching…' })}
              </div>
            ) : searchError ? (
              <Notice tone="danger" role="alert">
                {searchError}
              </Notice>
            ) : candidates.length === 0 ? (
              <div className={styles.searchHint} id="import-page-album-search-empty">
                {linkResult?.message ||
                  t('import.matcher.noReleases', {
                    defaultValue: 'No releases found. Try another search.',
                  })}
              </div>
            ) : (
              <div className={styles.candidates}>
                {candidates.map((album) => (
                  <button
                    key={`${album.source}-${album.id}`}
                    type="button"
                    className={clsx(styles.candidate, {
                      [styles.active]:
                        selected && selected.id === album.id && selected.source === album.source,
                    })}
                    onClick={() => void pick(album)}
                  >
                    <img
                      className={styles.candidateArt}
                      src={
                        album.image_url
                          ? browserSafeImageUrl(album.image_url)
                          : IMPORT_PLACEHOLDER_IMAGE
                      }
                      alt=""
                      loading="lazy"
                      onError={fallbackImage}
                    />
                    <span className={styles.candidateBody}>
                      <span className={styles.candidateTitle}>{album.name}</span>
                      <span className={styles.candidateMeta}>
                        {[album.artist, albumMetaLine(album, t)].filter(Boolean).join(' · ')}
                        {getImportSourceBadgeText(album.source, lookupSource, t)
                          ? ` · ${getImportSourceBadgeText(album.source, lookupSource, t)}`
                          : ''}
                      </span>
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          <div>
            <div className={styles.paneTitle} style={{ marginBottom: 8 }}>
              {t('import.matcher.search', { defaultValue: 'Search' })}
            </div>
            <div className={styles.searchRow}>
              <TextInput
                id="import-page-album-search-input"
                placeholder={t('import.matcher.searchPlaceholder', {
                  defaultValue: 'Artist and album, or a release link',
                })}
                aria-label={t('import.matcher.searchPlaceholder', {
                  defaultValue: 'Artist and album, or a release link',
                })}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') void search(query, sourceOverride);
                }}
              />
              <Button
                variant="secondary"
                disabled={searching}
                onClick={() => void search(query, sourceOverride)}
              >
                {t('import.matcher.search', { defaultValue: 'Search' })}
              </Button>
            </div>
            <div className={styles.fingerprintRow}>
              <Button
                variant="ghost"
                size="sm"
                id="import-page-fingerprint"
                title={t('import.matcher.fpTitleAlbum', {
                  defaultValue:
                    'Fingerprint the first files with AcoustID and search from what they are',
                })}
                disabled={fingerprinting}
                onClick={() => void fingerprint()}
              >
                {fingerprinting
                  ? t('import.matcher.listening', { defaultValue: 'Listening…' })
                  : t('import.matcher.byFingerprint', { defaultValue: 'Identify by fingerprint' })}
              </Button>
              {onOther ? (
                <Button variant="ghost" size="sm" onClick={onOther}>
                  {t('import.matcher.asSong', { defaultValue: 'Search for the song instead' })}
                </Button>
              ) : null}
              {fingerprintNote ? (
                <span className={styles.searchHint}>{fingerprintNote}</span>
              ) : null}
            </div>
            {(sources.data?.sources?.length ?? 0) > 1 ? (
              <div className={styles.searchRow} style={{ marginTop: 8 }}>
                <Select
                  id="import-page-album-search-source"
                  size="sm"
                  aria-label={t('import.matcher.sourceAria', { defaultValue: 'Search source' })}
                  value={sourceOverride}
                  onChange={(event) => setSourceOverride(event.target.value)}
                >
                  <option value="">
                    {t('import.matcher.anySource', { defaultValue: 'Any source' })}
                  </option>
                  {sources.data!.sources!.map((source) => (
                    <option key={source.source} value={source.source}>
                      {source.label}
                    </option>
                  ))}
                </Select>
                {sources.data?.can_set_default && sourceOverride !== defaultSource ? (
                  <Button
                    variant="ghost"
                    size="sm"
                    id="import-page-album-search-make-default"
                    title={t('import.matcher.makeDefaultHint', {
                      defaultValue: 'Every import search starts on this source',
                    })}
                    disabled={savingDefault}
                    onClick={() => void saveDefaultSource()}
                  >
                    {t('import.matcher.makeDefault', { defaultValue: 'Make default' })}
                  </Button>
                ) : null}
              </div>
            ) : null}
          </div>
        </aside>

        <section
          className={styles.pane}
          aria-label={t('import.matcher.tracksAria', { defaultValue: 'Tracks' })}
        >
          {matching ? (
            <div className={styles.centered}>
              {t('import.matcher.matching', { defaultValue: 'Matching files to the tracklist…' })}
            </div>
          ) : opening ? (
            <div className={styles.centered}>
              {t('import.matcher.searching', { defaultValue: 'Searching…' })}
            </div>
          ) : matchError ? (
            <Notice tone="danger" role="alert">
              {matchError}
            </Notice>
          ) : !match?.album ? (
            <OwnTags item={item} onImport={importOwnTags} />
          ) : (
            <>
              <div className={styles.tracks} id="import-page-match-list">
                <div className={styles.trackHead}>
                  <span>#</span>
                  <span>{t('import.matcher.col.track', { defaultValue: 'Track' })}</span>
                  <span>{t('import.matcher.col.len', { defaultValue: 'Len' })}</span>
                  <span>{t('import.matcher.col.file', { defaultValue: 'File' })}</span>
                  <span>{t('import.matcher.col.match', { defaultValue: 'Match' })}</span>
                  <span />
                </div>
                {matches.map((row, index) => (
                  <TrackRow
                    key={index}
                    index={index}
                    match={row}
                    owned={owned[row.track?.name || row.track?.title || '']}
                    stagingFiles={stagingFiles}
                    overrides={overrides}
                    dragOver={dragOver === index}
                    canReceive={heldChip !== null}
                    onDragOver={(over) => setDragOver(over ? index : null)}
                    onDrop={(fileIndex) => assign(index, fileIndex)}
                    onTap={() => {
                      if (heldChip !== null) assign(index, heldChip);
                    }}
                    onUnassign={() => unassign(index)}
                  />
                ))}
              </div>

              <div className={styles.pool} id="import-page-unmatched-pool">
                <div className={styles.poolTitle}>
                  <span>
                    {unmatched.length === 0
                      ? t('import.matcher.pool.allMatched', {
                          defaultValue: 'Every file has a track',
                        })
                      : t('import.matcher.pool.unmatched', {
                          count: unmatched.length,
                          defaultValue_one: '{{count}} file without a track',
                          defaultValue_other: '{{count}} files without a track',
                        })}
                  </span>
                  {unmatched.length > 0 ? (
                    <span className={styles.poolHint}>
                      {t('import.matcher.pool.hint', {
                        defaultValue: 'drag onto a track, or tap a file then a track',
                      })}
                    </span>
                  ) : null}
                </div>
                {unmatched.length > 0 ? (
                  <div className={styles.chips}>
                    {unmatched.map(({ file, index }) => (
                      <button
                        key={file.full_path}
                        type="button"
                        className={clsx(styles.chip, { [styles.selected]: heldChip === index })}
                        draggable
                        title={file.full_path}
                        onClick={() => setHeldChip((held) => (held === index ? null : index))}
                        onDragStart={(event: DragEvent<HTMLButtonElement>) => {
                          event.dataTransfer.setData('text/plain', String(index));
                          event.dataTransfer.effectAllowed = 'move';
                        }}
                      >
                        <span>{file.filename}</span>
                        <small>{describeFile(item.files[index], t)}</small>
                      </button>
                    ))}
                  </div>
                ) : null}
              </div>

              {preview && preview.length > 0 ? (
                <PreviewBlock
                  tracks={preview}
                  open={previewOpen}
                  onToggle={() => setPreviewOpen((o) => !o)}
                />
              ) : null}

              <div className={styles.matcherFooter}>
                <span className={styles.footerNote}>
                  <strong>{effective.length}</strong>{' '}
                  {t('import.matcher.footer.matchedTail', {
                    count: matches.length,
                    defaultValue_one: 'of {{count}} track matched',
                    defaultValue_other: 'of {{count}} tracks matched',
                  })}
                  {leftOver > 0 ? (
                    <>
                      {' '}
                      ·{' '}
                      {t('import.matcher.footer.leftOver', {
                        count: leftOver,
                        defaultValue_one: '{{count}} file stays in the import folder',
                        defaultValue_other: '{{count}} files stay in the import folder',
                      })}
                    </>
                  ) : null}
                  {ownedCount > 0 && willSkip === 0 && willUpgrade === 0 ? (
                    <>
                      {' '}
                      ·{' '}
                      {t('import.matcher.footer.ownedCount', {
                        n: ownedCount,
                        defaultValue: '{{n}} already in your library (kept or replaced by quality)',
                      })}
                    </>
                  ) : null}
                  {willSkip > 0 ? (
                    <>
                      {' '}
                      ·{' '}
                      {t('import.matcher.footer.willSkip', {
                        n: willSkip,
                        defaultValue: '{{n}} will skip (already owned)',
                      })}
                    </>
                  ) : null}
                  {willUpgrade > 0 ? (
                    <>
                      {' '}
                      ·{' '}
                      {t('import.matcher.footer.upgrades', {
                        count: willUpgrade,
                        defaultValue_one: '{{count}} upgrade',
                        defaultValue_other: '{{count}} upgrades',
                      })}
                    </>
                  ) : null}
                </span>
                <Button variant="ghost" onClick={dropRelease}>
                  {t('import.matcher.ownTags.instead', { defaultValue: 'Use their own tags' })}
                </Button>
                <Button
                  variant="primary"
                  id="import-page-album-process-btn"
                  disabled={effective.length === 0}
                  onClick={runImport}
                >
                  {t('import.matcher.importTracks', {
                    count: effective.length,
                    defaultValue_one: 'Import {{count}} track',
                    defaultValue_other: 'Import {{count}} tracks',
                  })}
                </Button>
              </div>
            </>
          )}
        </section>
      </div>
    </>
  );
}

/** no release picked: the files with the tags they carry, and a way to take them
 * in like that. a release no catalogue has could not be imported at all (#3183) */
function OwnTags({ item, onImport }: { item: ImportInboxItem; onImport: () => void }) {
  const { t } = useTranslation();
  const untitled = item.files.filter((file) => !file.title).length;
  return (
    <>
      <div className={styles.searchHint}>
        {t('import.matcher.pickReleaseHint', {
          defaultValue: 'Pick a release on the left to line the files up against its tracklist.',
        })}
      </div>
      <div className={styles.fileTable} id="import-own-tags">
        {item.files.map((file, index) => (
          <Fragment key={file.full_path}>
            <span className={styles.fileNum}>{file.track_number || index + 1}</span>
            <span className={styles.fileName} title={file.full_path}>
              {file.title || file.filename}
              <small>{[file.artist, file.album].filter(Boolean).join(' · ')}</small>
            </span>
            <span className={styles.fileFacts}>{describeFile(file, t)}</span>
          </Fragment>
        ))}
      </div>
      <div className={styles.matcherFooter}>
        <span className={styles.footerNote}>
          {t('import.matcher.ownTags.note', {
            count: item.files.length,
            defaultValue_one: 'No release picked: imported from its own tags',
            defaultValue_other: 'No release picked: imported from their own tags',
          })}
          {untitled > 0
            ? ` · ${t('import.matcher.ownTags.untitled', {
                count: untitled,
                defaultValue_one: '{{count}} without a title goes by its file name',
                defaultValue_other: '{{count}} without a title go by their file names',
              })}`
            : null}
        </span>
        <Button
          variant="primary"
          id="import-page-own-tags-btn"
          disabled={item.files.length === 0}
          onClick={onImport}
        >
          {t('import.matcher.ownTags.import', {
            count: item.files.length,
            defaultValue_one: 'Import {{count}} file',
            defaultValue_other: 'Import {{count}} files',
          })}
        </Button>
      </div>
    </>
  );
}

function MatcherHeader({ item }: { item: ImportInboxItem }) {
  const { t } = useTranslation();
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 14, flexWrap: 'wrap' }}>
      <Link to="/import" className={styles.matcherBack}>
        {t('import.matcher.back', { defaultValue: '← Inbox' })}
      </Link>
      <span className={styles.heroMeta}>
        <code>{item.rel_path || item.folder_name}</code> · {describeItemFiles(item, t)}
      </span>
      <span style={{ fontSize: 12, opacity: 0.7, flexBasis: '100%' }}>
        {t('import.matcher.header.lede', {
          defaultValue:
            'Matches each inbox file to a catalogue release — importing moves them into your library.',
        })}
        <br />
        {t('import.matcher.header.savedAs', {
          defaultValue:
            'Saved as: new library tracks (files moved into place). Affects next sync: yes.',
        })}
      </span>
    </div>
  );
}

function ReleaseHero({
  album,
  lookupSource,
}: {
  album: ImportAlbumResult | NonNullable<ImportAlbumMatchPayload['album']>;
  lookupSource: string | null;
}) {
  const { t } = useTranslation();
  const badge =
    getImportSourceBadgeText(album.source, lookupSource, t) ||
    getImportSourceLabel(album.source, t);
  return (
    <div className={styles.hero} id="import-page-album-hero">
      <img
        className={styles.heroArt}
        src={album.image_url ? browserSafeImageUrl(album.image_url) : IMPORT_PLACEHOLDER_IMAGE}
        alt=""
        onError={fallbackImage}
      />
      <div className={styles.heroInfo}>
        <div className={styles.heroTitle}>{album.name}</div>
        <div className={styles.heroArtist}>{album.artist}</div>
        <div className={styles.heroMeta}>{albumMetaLine(album, t)}</div>
        {badge ? (
          <div>
            <span className={styles.sourceBadge}>{badge}</span>
          </div>
        ) : null}
      </div>
    </div>
  );
}

/** What the import will do with this track, from the existing-library
 * pre-check (core/imports/library_check.py). Shown in the review table so
 * the decision is visible BEFORE anything is imported. */
function LibraryStatusBadge({ status }: { status: ImportLibraryStatus }) {
  const { t } = useTranslation();
  if (status.decision === 'skip_owned') {
    return (
      <span
        className={styles.inLibrary}
        title={t('import.matcher.badge.skipTitle', {
          reason: status.reason,
          defaultValue: '{{reason}} — this track will be skipped',
        })}
      >
        {' '}
        {t('import.matcher.badge.skip', { defaultValue: 'will skip · already owned' })}
      </span>
    );
  }
  if (status.decision === 'upgrade') {
    return (
      <span
        className={styles.inLibrary}
        title={t('import.matcher.badge.upgradeTitle', {
          reason: status.reason,
          defaultValue: '{{reason}} — the better file will replace the library copy',
        })}
      >
        {' '}
        {t('import.matcher.badge.upgrade', { defaultValue: 'upgrade available' })}
      </span>
    );
  }
  return null;
}

/** a file whose length is this far off the track's is flagged, not blocked */
const LENGTH_TOLERANCE_MS = 8_000;

function TrackRow({
  index,
  match,
  owned,
  stagingFiles,
  overrides,
  dragOver,
  canReceive,
  onDragOver,
  onDrop,
  onTap,
  onUnassign,
}: {
  index: number;
  match: ImportAlbumMatch;
  owned?: LibraryOwnedEntry;
  stagingFiles: ImportStagingFile[];
  overrides: Record<number, number>;
  dragOver: boolean;
  canReceive: boolean;
  onDragOver: (over: boolean) => void;
  onDrop: (fileIndex: number) => void;
  onTap: () => void;
  onUnassign: () => void;
}) {
  const { t } = useTranslation();
  const info = getTrackDisplayInfo(match, index, t);
  const { file, confidence } = getDisplayedMatchFile(match, index, stagingFiles, overrides);
  const percent = Math.round(confidence * 100);
  const trackLen = info.track.duration_ms ?? 0;
  const fileLen = file?.duration_ms ?? 0;
  const lengthOff = Boolean(
    file && trackLen && fileLen && Math.abs(trackLen - fileLen) > LENGTH_TOLERANCE_MS,
  );
  const tone = percent >= 90 ? 'high' : percent >= 70 ? 'medium' : 'low';

  return (
    <div
      className={clsx(styles.track, {
        [styles.matched]: Boolean(file),
        [styles.mismatch]: lengthOff,
        [styles.dropTarget]: dragOver,
        [styles.canReceive]: canReceive,
      })}
      onClick={onTap}
      onDragOver={(event) => {
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        onDragOver(true);
      }}
      onDragLeave={() => onDragOver(false)}
      onDrop={(event) => {
        event.preventDefault();
        onDragOver(false);
        const fileIndex = Number(event.dataTransfer.getData('text/plain'));
        if (Number.isFinite(fileIndex)) onDrop(fileIndex);
      }}
    >
      <span className={styles.trackNum}>{info.displayTrackNumber}</span>
      <span className={styles.trackName} title={info.name}>
        {info.name}
        {(() => {
          // The gate badge replaces the generic "in library" badge only when
          // it actually renders (skip/upgrade decisions); for import
          // decisions the gate renders nothing, so keep the owned badge.
          const gateBadge =
            match.library_status &&
            (match.library_status.decision === 'skip_owned' ||
              match.library_status.decision === 'upgrade') &&
            !Object.hasOwn(overrides, index);
          return (
            <>
              {owned?.owned && !gateBadge ? (
                <>
                  {' '}
                  <span
                    className={styles.inLibrary}
                    title={
                      owned.file_path
                        ? t('import.matcher.track.inLibraryPath', {
                            path: owned.file_path,
                            defaultValue: 'In your library: {{path}}',
                          })
                        : t('import.matcher.track.inLibrary', { defaultValue: 'In your library' })
                    }
                  >
                    {t('import.matcher.track.inLibraryShort', { defaultValue: 'in library' })}
                    {owned.format
                      ? ` · ${String(owned.format).replace('.', '').toUpperCase()}`
                      : ''}
                  </span>
                </>
              ) : null}
              {gateBadge && match.library_status ? (
                <LibraryStatusBadge status={match.library_status} />
              ) : null}
            </>
          );
        })()}
      </span>
      <span className={styles.trackLen}>{formatDuration(trackLen)}</span>
      <span className={styles.trackFile}>
        {file ? (
          <>
            <span className={styles.trackFileName} title={file.full_path}>
              {file.filename}
            </span>
            <span className={styles.trackFileFacts}>
              {[
                file.extension?.replace('.', '').toUpperCase(),
                fileLen ? (
                  <span key="len" className={lengthOff ? styles.warn : undefined}>
                    {formatDuration(fileLen)}
                    {lengthOff
                      ? t('import.matcher.track.lengthDiffers', {
                          defaultValue: ' (length differs)',
                        })
                      : ''}
                  </span>
                ) : null,
                formatBitrate(file.bitrate),
              ]
                .filter(Boolean)
                .map((part, i) => (
                  <span key={i}>
                    {i > 0 ? ' · ' : ''}
                    {part}
                  </span>
                ))}
            </span>
          </>
        ) : (
          <span className={styles.trackSlot}>
            {canReceive
              ? t('import.matcher.track.tapToPlace', { defaultValue: 'tap to place here' })
              : t('import.matcher.track.noFile', { defaultValue: 'no file' })}
          </span>
        )}
      </span>
      <span className={styles.trackConf}>
        {file ? (
          <>
            <span className={styles.confidenceBar}>
              <span
                className={styles.confidenceFill}
                data-tone={tone}
                style={{ width: `${percent}%`, display: 'block' }}
              />
            </span>
            {percent}%
          </>
        ) : null}
      </span>
      <span>
        {file ? (
          <button
            type="button"
            className={styles.unassign}
            title={t('import.matcher.track.unassignTitle', {
              defaultValue: 'Take this file off the track',
            })}
            aria-label={t('import.matcher.track.unassignAria', {
              name: file.filename,
              defaultValue: 'Unassign {{name}}',
            })}
            onClick={(event) => {
              event.stopPropagation();
              onUnassign();
            }}
          >
            ×
          </button>
        ) : null}
      </span>
    </div>
  );
}

/**
 * What the import will do, before it does it: the destination on the user's
 * template and the tags that change. Picard shows this; nobody else does,
 * and it is the difference between trusting an importer and checking after.
 */
function PreviewBlock({
  tracks,
  open,
  onToggle,
}: {
  tracks: ImportPreviewTrack[];
  open: boolean;
  onToggle: () => void;
}) {
  const { t } = useTranslation();
  const changed = tracks.filter((track) => track.changed.length > 0).length;
  const first = tracks[0]?.destination ?? null;
  const folder = first ? first.replace(/[\\/][^\\/]*$/, '') : null;
  const FIELDS: { key: keyof ImportPreviewTrack['after']; label: string }[] = [
    { key: 'title', label: t('import.matcher.preview.fieldTitle', { defaultValue: 'title' }) },
    { key: 'artist', label: t('import.matcher.preview.fieldArtist', { defaultValue: 'artist' }) },
    {
      key: 'albumartist',
      label: t('import.matcher.preview.fieldAlbumArtist', { defaultValue: 'album artist' }),
    },
    { key: 'album', label: t('import.matcher.preview.fieldAlbum', { defaultValue: 'album' }) },
    {
      key: 'track_number',
      label: t('import.matcher.preview.fieldTrack', { defaultValue: 'track' }),
    },
    { key: 'disc_number', label: t('import.matcher.preview.fieldDisc', { defaultValue: 'disc' }) },
    { key: 'year', label: t('import.matcher.preview.fieldYear', { defaultValue: 'year' }) },
  ];
  return (
    <div className={styles.preview} id="import-page-preview">
      <div className={styles.previewHead}>
        <span className={styles.footerNote}>
          {folder ? (
            <>
              {t('import.matcher.preview.landsIn', { defaultValue: 'Lands in' })}{' '}
              <code className={styles.previewDest}>{folder}</code>
            </>
          ) : (
            t('import.matcher.preview.destUnknown', { defaultValue: 'Destination unknown' })
          )}
          {changed > 0
            ? ` · ${t('import.matcher.preview.tagsChange', {
                count: changed,
                defaultValue_one: 'tags change on {{count}} file',
                defaultValue_other: 'tags change on {{count}} files',
              })}`
            : ` · ${t('import.matcher.preview.tagsMatch', { defaultValue: 'tags already match' })}`}
        </span>
        <Button variant="ghost" size="sm" aria-expanded={open} onClick={onToggle}>
          {open
            ? t('import.matcher.preview.hideDetails', { defaultValue: 'Hide details' })
            : t('import.matcher.preview.showDetails', { defaultValue: 'Show details' })}
        </Button>
      </div>
      {open ? (
        <div className={styles.previewRows}>
          {tracks.map((track) => (
            <div key={track.full_path} className={styles.previewRow}>
              <span className={styles.trackNum}>{track.after.track_number ?? ''}</span>
              <span>
                <span
                  className={styles.previewDest}
                  title={track.destination ?? track.path_error ?? ''}
                >
                  {track.destination ? (
                    track.destination.split(/[\\/]/).pop()
                  ) : (
                    <span className={styles.warn}>
                      {track.path_error ||
                        t('import.matcher.preview.noDestination', {
                          defaultValue: 'no destination',
                        })}
                    </span>
                  )}
                </span>
                {track.changed.length > 0 ? (
                  <span className={styles.previewDiff}>
                    {FIELDS.filter((f) => track.changed.includes(f.key)).map((f) => (
                      <span key={f.key}>
                        <b>{f.label}</b>{' '}
                        {track.before[f.key] ? <del>{String(track.before[f.key])}</del> : null}{' '}
                        <ins>{String(track.after[f.key] ?? '')}</ins>
                      </span>
                    ))}
                  </span>
                ) : null}
              </span>
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}

// ── single mode ─────────────────────────────────────────────────────

function SingleMatcher({ item, onOther }: { item: ImportInboxItem; onOther?: () => void }) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const { addQueueJob } = useImportQueueActions();
  const file = item.files[0];
  const [query, setQuery] = useState(
    () =>
      [file?.artist, file?.title].filter(Boolean).join(' - ') ||
      (file?.filename || '').replace(/\.[^.]+$/, ''),
  );
  const [results, setResults] = useState<ImportTrackResult[]>([]);
  const [searching, setSearching] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [chosen, setChosen] = useState<ImportTrackResult | null>(null);
  const [fingerprinting, setFingerprinting] = useState(false);
  const [fingerprintNote, setFingerprintNote] = useState<string | null>(null);

  const fingerprint = async () => {
    if (!file) return;
    setFingerprinting(true);
    setFingerprintNote(null);
    try {
      const res = await fingerprintImportFiles([file.full_path]);
      if (!res.title && !res.artist) {
        setFingerprintNote(
          t('import.matcher.fingerprint.notRecognisedOne', {
            defaultValue: 'AcoustID did not recognise this file',
          }),
        );
        return;
      }
      const guess = [res.artist, res.title].filter(Boolean).join(' - ');
      setFingerprintNote(
        t('import.matcher.fingerprint.soundsLikeGuess', {
          guess,
          defaultValue: 'Sounds like {{guess}}',
        }),
      );
      setQuery(guess);
      await search(guess);
    } catch (err) {
      setFingerprintNote(getErrorMessage(err));
    } finally {
      setFingerprinting(false);
    }
  };

  const search = async (text: string) => {
    const trimmed = text.trim();
    if (!trimmed) return;
    setSearching(true);
    setError(null);
    try {
      const payload = await searchImportTracks(trimmed);
      setResults(payload.tracks ?? []);
    } catch (err) {
      setError(getErrorMessage(err));
    } finally {
      setSearching(false);
    }
  };

  const booted = useRef(false);
  useEffect(() => {
    if (booted.current) return;
    booted.current = true;
    void search(query);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const runImport = () => {
    if (!file) return;
    const staging = toStagingFile(file);
    addQueueJob({
      type: 'singles',
      label: chosen ? `${chosen.name} · ${chosen.artist}` : file.title || file.filename,
      sublabel: file.filename,
      imageUrl: chosen?.image_url ?? null,
      items: [chosen ? { ...staging, manual_match: chosen } : { ...staging, from_own_tags: true }],
      historyId: item.history_id,
    });
    void navigate({ to: '/import', search: { filter: 'all' } });
  };

  return (
    <>
      <MatcherHeader item={item} />
      <div className={styles.matcher} id="import-matcher">
        <aside
          className={styles.pane}
          aria-label={t('import.matcher.single.trackAria', { defaultValue: 'Track' })}
        >
          <div className={styles.paneTitle}>
            {t('import.matcher.single.which', { defaultValue: 'Which track is this?' })}
          </div>
          <div className={styles.searchRow}>
            <TextInput
              placeholder={t('import.matcher.single.placeholder', {
                defaultValue: 'Artist - title',
              })}
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter') void search(query);
              }}
            />
            <Button variant="secondary" disabled={searching} onClick={() => void search(query)}>
              {t('import.matcher.search', { defaultValue: 'Search' })}
            </Button>
          </div>
          <div className={styles.fingerprintRow}>
            <Button
              variant="ghost"
              size="sm"
              title={t('import.matcher.fpTitleSingle', {
                defaultValue: 'Fingerprint the file with AcoustID and search from what it is',
              })}
              disabled={fingerprinting}
              onClick={() => void fingerprint()}
            >
              {fingerprinting
                ? t('import.matcher.listening', { defaultValue: 'Listening…' })
                : t('import.matcher.byFingerprint', { defaultValue: 'Identify by fingerprint' })}
            </Button>
            {onOther ? (
              <Button variant="ghost" size="sm" onClick={onOther}>
                {t('import.matcher.asRelease', { defaultValue: 'Search for the release instead' })}
              </Button>
            ) : null}
            {fingerprintNote ? <span className={styles.searchHint}>{fingerprintNote}</span> : null}
          </div>
          {searching ? (
            <div className={styles.searchHint}>
              {t('import.matcher.searching', { defaultValue: 'Searching…' })}
            </div>
          ) : error ? (
            <Notice tone="danger" role="alert">
              {error}
            </Notice>
          ) : results.length === 0 ? (
            <div className={styles.searchHint}>
              {t('import.matcher.single.noTracks', {
                defaultValue: 'No tracks found. Try another search.',
              })}
            </div>
          ) : (
            <div className={styles.candidates}>
              {results.map((track, index) => (
                <button
                  key={`${track.source}-${track.id}-${index}`}
                  type="button"
                  className={clsx(styles.trackResult, {
                    [styles.active]: chosen?.id === track.id && chosen?.source === track.source,
                  })}
                  onClick={() => setChosen(track)}
                >
                  <img
                    className={styles.candidateArt}
                    src={
                      track.image_url
                        ? browserSafeImageUrl(track.image_url)
                        : IMPORT_PLACEHOLDER_IMAGE
                    }
                    alt=""
                    loading="lazy"
                    onError={fallbackImage}
                  />
                  <span className={styles.candidateBody}>
                    <span className={styles.candidateTitle}>
                      {track.name} · {track.artist}
                    </span>
                    <span className={styles.candidateMeta}>
                      {[
                        track.album,
                        formatDuration(track.duration_ms),
                        getImportSourceLabel(track.source, t),
                      ]
                        .filter(Boolean)
                        .join(' · ')}
                    </span>
                  </span>
                  <span className={styles.trackLen}>{chosen?.id === track.id ? '✓' : ''}</span>
                </button>
              ))}
            </div>
          )}
        </aside>

        <section
          className={styles.pane}
          aria-label={t('import.matcher.single.fileAria', { defaultValue: 'File' })}
        >
          <div className={styles.paneTitle}>
            {t('import.matcher.single.fileTitle', { defaultValue: 'The file' })}
          </div>
          {file ? (
            <div className={styles.hero}>
              <div className={styles.heroInfo}>
                <div className={styles.heroTitle}>{file.title || file.filename}</div>
                {file.artist ? <div className={styles.heroArtist}>{file.artist}</div> : null}
                <div className={styles.heroMeta}>
                  <code>{file.rel_path}</code>
                  <br />
                  {describeFile(file, t)}
                  {file.album
                    ? ` · ${t('import.matcher.single.albumTag', {
                        album: file.album,
                        defaultValue: 'album tag: {{album}}',
                      })}`
                    : ''}
                </div>
              </div>
            </div>
          ) : null}
          <div className={styles.matcherFooter}>
            <span className={styles.footerNote}>
              {chosen ? (
                <>
                  {t('import.matcher.single.taggedAs', { defaultValue: 'Tagged as' })}{' '}
                  <strong>{chosen.name}</strong>{' '}
                  {t('import.matcher.single.byArtist', { defaultValue: 'by' })} {chosen.artist}
                  {chosen.duration_ms &&
                  file?.duration_ms &&
                  Math.abs(chosen.duration_ms - file.duration_ms) > LENGTH_TOLERANCE_MS
                    ? ` · ${t('import.matcher.single.lengthDiffers', {
                        defaultValue: 'length differs from the file',
                      })}`
                    : ''}
                </>
              ) : (
                t('import.matcher.single.noTrackPicked', {
                  defaultValue: 'No track picked: imported from its own tags',
                })
              )}
            </span>
            <Button variant="primary" id="import-page-singles-process-btn" onClick={runImport}>
              {t('import.matcher.single.import', { defaultValue: 'Import' })}
            </Button>
          </div>
        </section>
      </div>
    </>
  );
}
