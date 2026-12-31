import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type {
  LibraryV2AlbumMergeCandidate,
  LibraryV2AlbumVersion,
  LibraryV2AlbumVersionGroup,
  LibraryV2AlbumVersionPreview,
} from '../-library-v2.api';

import {
  applyLibraryV2AlbumVersion,
  fetchLibraryV2AlbumVersions,
  fetchLibraryV2JobStatus,
  LIBRARY_V2_QUERY_KEY,
  previewLibraryV2AlbumVersion,
  previewLibraryV2EditionRetag,
  startLibraryV2EditionRetag,
  undoLibraryV2EditionRetag,
} from '../-library-v2.api';
import { EditionRetagPanel } from './edition-retag-panel';
import styles from './library-v2-page.module.css';
import { LibraryToolDialog } from './tool-dialog';

/**
 * #2145: picard's "Other versions" on the album page. Lists the album's
 * editions (musicbrainz release group, the primary source's same-title
 * releases) with track counts, and switches the album to the one picked
 * through the manual album match, after a preview and a confirm.
 */

const trackCount = (n: number) =>
  i18nT('library.albumVersions.trackCount', {
    count: n,
    defaultValue_one: '{{count}} track',
    defaultValue_other: '{{count}} tracks',
  });

const fileCount = (n: number) =>
  i18nT('library.albumVersions.fileCount', {
    count: n,
    defaultValue_one: '{{count}} file',
    defaultValue_other: '{{count}} files',
  });

/** "17 tracks · 2008 · US · CD · Arista Nashville · deluxe", with whose it is
 *  in front when it isn't this album's artist's (#2978) */
export function versionFacts(v: LibraryV2AlbumVersion): string {
  return [
    v.by
      ? i18nT('library.albumVersions.factsBy', { defaultValue: 'by {{artist}}', artist: v.by })
      : null,
    v.songs
      ? i18nT('library.albumVersions.factsSongs', {
          defaultValue: 'has {{songs}} of your songs',
          songs: v.songs,
        })
      : null,
    v.track_count
      ? trackCount(v.track_count)
      : i18nT('library.albumVersions.trackCountUnknown', {
          defaultValue: 'track count unknown',
        }),
    v.date || (v.year ? String(v.year) : null),
    v.country,
    v.format,
    v.label,
    v.disambiguation,
    v.status && v.status.toLowerCase() !== 'official' ? v.status : null,
  ]
    .filter(Boolean)
    .join(' · ');
}

/** What switching changes, in one line. */
export function describeVersionPreview(p: LibraryV2AlbumVersionPreview): string {
  const before = p.track_count_before
    ? i18nT('library.albumVersions.previewNow', {
        defaultValue: '{{tracks}} now',
        tracks: trackCount(p.track_count_before),
      })
    : i18nT('library.albumVersions.tracklistUnknownNow', {
        defaultValue: 'tracklist unknown now',
      });
  const counts = i18nT('library.albumVersions.previewCounts', {
    defaultValue: '{{before}}, {{after}} on this version.',
    before,
    after: p.track_count_after,
  });
  if (!p.owned_count)
    return i18nT('library.albumVersions.previewNoFiles', {
      defaultValue: "{{counts}} You don't have files for this album yet.",
      counts,
    });
  if (p.owned_count === 1)
    return p.unmapped_count
      ? i18nT('library.albumVersions.previewSingleUnmapped', {
          defaultValue: '{{counts}} Your file has no place on it.',
          counts,
        })
      : i18nT('library.albumVersions.previewSingleMapped', {
          defaultValue: '{{counts}} Your file has a place on it.',
          counts,
        });
  if (!p.unmapped_count)
    return i18nT('library.albumVersions.previewAllPlaced', {
      defaultValue: '{{counts}} All {{owned}} of your files have a place on it.',
      counts,
      owned: p.owned_count,
    });
  return i18nT('library.albumVersions.previewSomePlaced', {
    defaultValue:
      "{{counts}} {{mapped}} of your {{owned}} files have a place on it, {{unmapped}} don't.",
    counts,
    mapped: p.mapped_count,
    owned: p.owned_count,
    unmapped: p.unmapped_count,
  });
}

function VersionGroup({
  group,
  busy,
  onPick,
}: {
  group: LibraryV2AlbumVersionGroup;
  busy: boolean;
  onPick: (v: LibraryV2AlbumVersion) => void;
}) {
  const { t } = useTranslation();
  return (
    <section
      className={styles.resultGroup}
      aria-label={t('library.albumVersions.groupAria', {
        defaultValue: '{{label}} versions',
        label: group.label,
      })}
    >
      <div className={styles.currentMatchEyebrow}>
        {group.label}
        {group.versions.length ? ` · ${group.versions.length}` : ''}
      </div>
      {group.error ? <div className={styles.searchError}>{group.error}</div> : null}
      {group.hint ? <div className={styles.matchResultExtra}>{group.hint}</div> : null}
      {!group.error && !group.versions.length ? (
        <div className={styles.matchResultExtra}>
          {group.note ||
            t('library.albumVersions.noVersions', {
              defaultValue: 'No other versions found here.',
            })}
        </div>
      ) : null}
      {group.versions.map((v) => (
        <div
          key={`${v.source}:${v.id}`}
          className={`${styles.matchResultRow} ${v.current ? styles.matchResultCurrent : ''}`}
        >
          <div className={styles.matchResultInfo}>
            <span className={styles.matchResultHeading}>
              <span className={styles.matchResultName}>
                {v.title || t('library.albumVersions.untitled', { defaultValue: 'Untitled' })}
              </span>
              {v.current ? (
                <span className={styles.matchCurrentPill}>
                  {t('library.albumVersions.current', { defaultValue: 'Current' })}
                </span>
              ) : null}
            </span>
            <span className={styles.matchResultExtra}>{versionFacts(v)}</span>
          </div>
          {/* #2178: the current one previews too. applying it puts its title,
              type and date on the album, and merges an album split in two */}
          <button
            type="button"
            className={styles.btnGhost}
            data-requires-write=""
            disabled={busy}
            onClick={() => onPick(v)}
          >
            {t('library.albumVersions.previewButton', { defaultValue: 'Preview' })}
          </button>
        </div>
      ))}
    </section>
  );
}

/** What an edition retag run did, from its job result. */
export interface EditionRetagOutcome {
  written?: number;
  failed?: number;
  batch_id?: string;
  skipped?: { name: string; why: string }[];
  unmatched?: unknown[];
  errors?: { name?: string; error?: string }[];
}

/** "Wrote 12 files. 1 left alone: changed since the preview." */
export function describeEditionOutcome(r: EditionRetagOutcome): string {
  const written = r.written ?? 0;
  const parts = [
    i18nT('library.albumVersions.outcomeWrote', {
      count: written,
      defaultValue_one: 'Wrote {{count}} file.',
      defaultValue_other: 'Wrote {{count}} files.',
    }),
  ];
  const skipped = r.skipped ?? [];
  if (skipped.length) {
    const why = [...new Set(skipped.map((s) => s.why))].join(', ');
    parts.push(
      i18nT('library.albumVersions.outcomeLeftAlone', {
        defaultValue: '{{n}} left alone: {{why}}.',
        n: skipped.length,
        why,
      }),
    );
  }
  if (r.failed)
    parts.push(
      i18nT('library.albumVersions.outcomeFailed', {
        defaultValue: "{{failed}} couldn't be written: {{reason}}.",
        failed: r.failed,
        reason:
          r.errors?.[0]?.error ??
          i18nT('library.albumVersions.tagWriteFailed', { defaultValue: 'tag write failed' }),
      }),
    );
  return parts.join(' ');
}

/** #2178: what a merge with one album does, in one line. */
export function describeMerge(albumTitle: string, c: LibraryV2AlbumMergeCandidate): string {
  const files = fileCount(c.owned_count);
  const name = mergeName(c);
  if (c.locked)
    return i18nT('library.albumVersions.mergeLocked', {
      defaultValue: "{{name}} is this version too ({{files}}). It's locked, unlock it to merge.",
      name,
      files,
    });
  if (c.holds)
    return i18nT('library.albumVersions.mergeHolds', {
      defaultValue:
        "{{name}} already is this version ({{files}}). Merging moves this album's tracks into it.",
      name,
      files,
    });
  return c.artist
    ? i18nT('library.albumVersions.mergeWithMove', {
        defaultValue:
          "{{name}} is this version too ({{files}}). Merging moves this album's tracks into it.",
        name,
        files,
      })
    : i18nT('library.albumVersions.mergeIntoAlbum', {
        defaultValue:
          '{{name}} is this version too ({{files}}). Merging moves its tracks into {{album}}.',
        name,
        files,
        album: albumTitle,
      });
}

/** #2978: with the artist, when it is another one's */
function mergeName(c: LibraryV2AlbumMergeCandidate): string {
  return c.artist
    ? i18nT('library.albumVersions.mergeByName', {
        defaultValue: '{{title}} by {{artist}}',
        title: c.title,
        artist: c.artist,
      })
    : c.title;
}

/** #2978: the album goes to the artist the picked version is by. */
export function describeMove(p: LibraryV2AlbumVersionPreview): string | null {
  if (!p.moves_to) return null;
  return p.by && p.by !== p.moves_to
    ? i18nT('library.albumVersions.moveByOther', {
        defaultValue: 'This version is by {{by}}. The album moves to {{to}}.',
        by: p.by,
        to: p.moves_to,
      })
    : i18nT('library.albumVersions.moveSame', {
        defaultValue: 'This version is by {{to}}. The album moves there.',
        to: p.moves_to,
      });
}

export function AlbumVersionsModal({
  albumId,
  albumTitle,
  artistName,
  onClose,
  onMerged,
}: {
  albumId: number;
  albumTitle: string;
  artistName: string;
  onClose: () => void;
  /** #2178: this album was merged into `keptId` and is gone. #2978: also when
   *  its new artist had a piece of it already */
  onMerged?: (keptId: number) => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [query, setQuery] = useState('');
  const [searched, setSearched] = useState<string | null>(null);
  const [picked, setPicked] = useState<LibraryV2AlbumVersion | null>(null);

  // its own key, outside the library tree: a library refresh must not
  // re-ask musicbrainz for the editions
  const versions = useQuery({
    queryKey: ['library-v2-album-versions', albumId, searched],
    queryFn: () => fetchLibraryV2AlbumVersions(albumId, searched ?? undefined),
    staleTime: 10 * 60_000,
    retry: false,
  });
  const preview = useQuery({
    queryKey: ['library-v2-album-version-preview', albumId, picked?.source, picked?.id],
    queryFn: () => previewLibraryV2AlbumVersion(albumId, picked as LibraryV2AlbumVersion),
    enabled: picked !== null,
    retry: false,
  });
  // what the version does to the tags in your files, file by file
  const retagPlan = useQuery({
    queryKey: ['library-v2-edition-retag-preview', albumId, picked?.source, picked?.id],
    queryFn: () =>
      previewLibraryV2EditionRetag(
        albumId,
        picked ? { source: picked.source, id: picked.id } : undefined,
      ),
    enabled: picked !== null,
    retry: false,
  });
  const [retagJob, setRetagJob] = useState<string | null>(null);
  const [retagBusy, setRetagBusy] = useState(false);
  const [retagError, setRetagError] = useState<string | null>(null);
  const [undone, setUndone] = useState(false);
  const job = useQuery({
    queryKey: ['library-v2-edition-retag-job', retagJob],
    queryFn: () => fetchLibraryV2JobStatus(retagJob as string),
    enabled: retagJob !== null,
    refetchInterval: (q) => (q.state.data && !q.state.data.running ? false : 1000),
  });
  const jobDone = Boolean(job.data && !job.data.running);
  const outcome = (jobDone ? job.data?.result : null) as EditionRetagOutcome | null;

  const confirmRetag = async () => {
    const plan = retagPlan.data;
    if (!picked || !plan || !plan.files.length) return;
    const switching = !preview.data?.already_current;
    const files = t('library.albumVersions.fileCount', {
      count: plan.files.length,
      defaultValue_one: '{{count}} file',
      defaultValue_other: '{{count}} files',
    });
    const message = [
      switching
        ? t('library.albumVersions.confirmRetagSwitch', {
            defaultValue: 'Point {{album}} at {{version}} ({{facts}}) and write it into {{files}}?',
            album: albumTitle,
            version: picked.title,
            facts: versionFacts(picked),
            files,
          })
        : t('library.albumVersions.confirmRetagWrite', {
            defaultValue: 'Write {{version}} into {{files}}?',
            version: picked.title,
            files,
          }),
      (preview.data && describeMove(preview.data)) || '',
      t('library.albumVersions.confirmRetagChanges', {
        defaultValue:
          "Track numbers, disc count, date and release tags change as listed. Files that can't be placed stay as they are.",
      }),
      t('library.albumVersions.confirmRetagUndo', {
        defaultValue: 'You can undo the tags here or from Tools, Filled tags.',
      }),
    ]
      .filter(Boolean)
      .join(' ');
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: switching
            ? t('library.albumVersions.switchAndRetag', { defaultValue: 'Switch and retag' })
            : t('library.albumVersions.retagFiles', { defaultValue: 'Retag files' }),
          message,
          confirmText: switching
            ? t('library.albumVersions.switchAndRetag', { defaultValue: 'Switch and retag' })
            : t('library.albumVersions.retagButton', { defaultValue: 'Retag' }),
        })
      : false;
    if (!ok) return;
    setRetagBusy(true);
    setRetagError(null);
    try {
      if (switching) {
        await applyLibraryV2AlbumVersion(albumId, picked);
        await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
        await queryClient.invalidateQueries({ queryKey: ['library-v2-album-versions', albumId] });
      }
      setRetagJob(await startLibraryV2EditionRetag(albumId, plan));
    } catch (e) {
      setRetagError((e as Error).message);
    } finally {
      setRetagBusy(false);
    }
  };

  const undoRetag = async () => {
    if (!outcome?.batch_id) return;
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: t('library.albumVersions.undoRetagTitle', { defaultValue: 'Undo retag' }),
          message: t('library.albumVersions.undoRetagMessage', {
            defaultValue:
              'Put the tags of the {{files}} files back the way they were? The album keeps this version.',
            files: outcome.written ?? 0,
          }),
          confirmText: t('library.albumVersions.undo', { defaultValue: 'Undo' }),
        })
      : false;
    if (!ok) return;
    try {
      await undoLibraryV2EditionRetag(outcome.batch_id);
      setUndone(true);
      window.showToast?.(
        t('library.albumVersions.undoStartedToast', {
          defaultValue: 'Putting the old tags back. Tools, Filled tags shows how far it got.',
        }),
        'success',
      );
    } catch (e) {
      setRetagError((e as Error).message);
    }
  };

  const apply = useMutation({
    mutationFn: (merge?: LibraryV2AlbumMergeCandidate) =>
      applyLibraryV2AlbumVersion(albumId, picked as LibraryV2AlbumVersion, merge?.id),
    onSuccess: async (result, merge) => {
      window.showToast?.(
        merge
          ? t('library.albumVersions.mergeToast', {
              defaultValue:
                '{{album}} and {{other}} are one album now. Rename / Organize puts the files in one folder.',
              album: albumTitle,
              other: merge.title,
            })
          : t('library.albumVersions.followsVersionToast', {
              defaultValue:
                '{{album}} now follows that version{{filedUnder}}. Its files keep their tags: Other versions, Retag files writes it into them.',
              album: albumTitle,
              filedUnder: result.filed_under
                ? t('library.albumVersions.filedUnderSuffix', {
                    defaultValue: ' and is filed under {{name}}',
                    name: result.filed_under,
                  })
                : '',
            }),
        'success',
      );
      await queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
      await queryClient.invalidateQueries({ queryKey: ['library-v2-album-versions', albumId] });
      if (result.album_id && result.album_id !== albumId) onMerged?.(result.album_id);
      onClose();
    },
  });

  const confirmMerge = async (c: LibraryV2AlbumMergeCandidate) => {
    if (!picked || c.locked) return;
    const message = [
      t('library.albumVersions.confirmMergeQuestion', {
        defaultValue: 'Make {{album}} and {{name}} one album, as {{version}} ({{facts}})?',
        album: albumTitle,
        name: mergeName(c),
        version: picked.title,
        facts: versionFacts(picked),
      }),
      c.holds || c.artist
        ? t('library.albumVersions.confirmMergeIntoOther', {
            defaultValue: "This album's tracks move into {{name}}.",
            name: mergeName(c),
          })
        : t('library.albumVersions.confirmMergeIntoThis', {
            defaultValue: "{{title}}'s tracks move into this album.",
            title: c.title,
          }),
      t('library.albumVersions.confirmMergeNote', {
        defaultValue:
          'A song both have becomes one track with both files. Your files stay where they are.',
      }),
    ].join(' ');
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: t('library.albumVersions.mergeAlbums', { defaultValue: 'Merge albums' }),
          message,
          confirmText: t('library.albumVersions.merge', { defaultValue: 'Merge' }),
        })
      : false;
    if (ok) apply.mutate(c);
  };

  const confirmSwitch = async () => {
    if (!picked || !preview.data) return;
    const held = preview.data.held_by;
    const message = [
      t('library.albumVersions.confirmSwitchQuestion', {
        defaultValue: 'Point {{album}} at {{version}} ({{facts}})?',
        album: albumTitle,
        version: picked.title,
        facts: versionFacts(picked),
      }),
      describeMove(preview.data) ?? '',
      t('library.albumVersions.confirmSwitchNote', {
        defaultValue:
          'The tracklist and missing tracks follow the new version. Your files stay as they are.',
      }),
      held
        ? t('library.albumVersions.confirmSwitchHeld', {
            defaultValue: 'It is the match of {{held}} now, which loses it.',
            held:
              held.title ||
              t('library.albumVersions.anotherAlbum', { defaultValue: 'another album' }),
          })
        : '',
    ]
      .filter(Boolean)
      .join(' ');
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: t('library.albumVersions.switchVersion', { defaultValue: 'Switch version' }),
          message,
          confirmText: t('library.albumVersions.switch', { defaultValue: 'Switch' }),
          destructive: Boolean(held),
        })
      : false;
    if (ok) apply.mutate(undefined);
  };

  const groups = versions.data?.groups ?? [];
  const current = versions.data?.album;
  const description = picked
    ? `${picked.title} · ${versionFacts(picked)}`
    : t('library.albumVersions.descriptionPick', {
        defaultValue: '{{album}} by {{artist}}{{tracks}}. Pick the edition your files are.',
        album: albumTitle,
        artist: artistName,
        tracks: current?.track_count
          ? t('library.albumVersions.tracksNow', {
              defaultValue: ', {{n}} tracks now',
              n: current.track_count,
            })
          : '',
      });

  const mergeWith = preview.data?.merge_with ?? [];
  const retagFiles = retagPlan.data?.files.length ?? 0;
  const footer = retagJob ? (
    <div className={styles.modalActions}>
      {outcome?.batch_id && outcome.written && !undone ? (
        <button
          type="button"
          className={styles.btnGhost}
          data-requires-write=""
          onClick={() => void undoRetag()}
        >
          {t('library.albumVersions.undo', { defaultValue: 'Undo' })}
        </button>
      ) : null}
      <button
        type="button"
        className={styles.btnPrimary}
        disabled={!jobDone}
        onClick={() => {
          void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
          onClose();
        }}
      >
        {t('library.albumVersions.done', { defaultValue: 'Done' })}
      </button>
    </div>
  ) : picked ? (
    <div className={styles.modalActions}>
      <button
        type="button"
        className={styles.btnGhost}
        disabled={apply.isPending}
        onClick={() => setPicked(null)}
      >
        {t('library.albumVersions.back', { defaultValue: 'Back' })}
      </button>
      <button
        type="button"
        className={mergeWith.length ? styles.btnGhost : styles.btnPrimary}
        data-requires-write=""
        disabled={!preview.data || apply.isPending}
        onClick={() => void confirmSwitch()}
      >
        {apply.isPending
          ? t('library.albumVersions.switching', { defaultValue: 'Switching…' })
          : preview.data?.already_current
            ? t('library.albumVersions.useVersionDetails', {
                defaultValue: "Use this version's details",
              })
            : t('library.albumVersions.switchToVersion', {
                defaultValue: 'Switch to this version',
              })}
      </button>
      {retagFiles && !mergeWith.length ? (
        <button
          type="button"
          className={styles.btnPrimary}
          data-requires-write=""
          disabled={!preview.data || apply.isPending || retagBusy}
          onClick={() => void confirmRetag()}
        >
          {retagBusy
            ? t('library.albumVersions.starting', { defaultValue: 'Starting…' })
            : preview.data?.already_current
              ? t('library.albumVersions.retagFiles', { defaultValue: 'Retag files' })
              : t('library.albumVersions.switchAndRetagFiles', {
                  defaultValue: 'Switch and retag files',
                })}
        </button>
      ) : null}
      {mergeWith.map((c) => (
        <button
          key={c.id}
          type="button"
          className={styles.btnPrimary}
          data-requires-write=""
          disabled={c.locked || apply.isPending}
          onClick={() => void confirmMerge(c)}
        >
          {t('library.albumVersions.mergeWith', {
            defaultValue: 'Merge with {{name}}',
            name: mergeName(c),
          })}
        </button>
      ))}
    </div>
  ) : null;

  return (
    <LibraryToolDialog
      title={t('library.albumVersions.title', { defaultValue: 'Other versions' })}
      description={description}
      footer={footer}
      onClose={onClose}
    >
      {retagJob ? (
        <div className={styles.matchResults} aria-live="polite">
          {!jobDone ? (
            <div className={styles.inlineLoading}>
              {job.data?.waiting
                ? `${job.data.waiting}…`
                : t('library.albumVersions.writingTagsProgress', {
                    defaultValue: 'Writing tags… {{progress}}',
                    progress: job.data
                      ? t('library.albumVersions.progressOf', {
                          defaultValue: '{{current}} of {{total}}',
                          current: job.data.current,
                          total: job.data.total,
                        })
                      : '',
                  })}
            </div>
          ) : null}
          {jobDone && job.data?.error ? (
            <div className={styles.searchError}>{job.data.error}</div>
          ) : null}
          {outcome ? (
            <div className={styles.matchResultExtra}>{describeEditionOutcome(outcome)}</div>
          ) : null}
          {undone ? (
            <div className={styles.matchResultExtra}>
              {t('library.albumVersions.undoStarted', {
                defaultValue: 'Undo started. The old tags are going back.',
              })}
            </div>
          ) : null}
          {retagError ? <div className={styles.searchError}>{retagError}</div> : null}
        </div>
      ) : picked ? (
        <div className={styles.matchResults}>
          {preview.isLoading ? (
            <div className={styles.inlineLoading}>
              {t('library.albumVersions.readingVersion', { defaultValue: 'Reading that version…' })}
            </div>
          ) : null}
          {preview.isError ? (
            <div className={styles.searchError}>{(preview.error as Error).message}</div>
          ) : null}
          {apply.isError ? (
            <div className={styles.searchError}>{(apply.error as Error).message}</div>
          ) : null}
          {preview.data ? (
            <>
              <div className={styles.matchResultExtra}>{describeVersionPreview(preview.data)}</div>
              {describeMove(preview.data) ? (
                <div className={styles.matchResultExtra}>{describeMove(preview.data)}</div>
              ) : null}
              {mergeWith.map((c) => (
                <div key={c.id} className={styles.matchResultExtra}>
                  {describeMerge(albumTitle, c)}
                </div>
              ))}
              {preview.data.held_by &&
              !mergeWith.some((c) => c.id === preview.data?.held_by?.id) ? (
                <div className={styles.searchError}>
                  {t('library.albumVersions.versionHeldBy', {
                    defaultValue:
                      'This version is the match of {{held}} in your library. Switching moves it here.',
                    held:
                      preview.data.held_by.title ||
                      t('library.albumVersions.anotherAlbum', { defaultValue: 'another album' }),
                  })}
                </div>
              ) : null}
              {retagPlan.isLoading ? (
                <div className={styles.inlineLoading}>
                  {t('library.albumVersions.readingFiles', { defaultValue: 'Reading your files…' })}
                </div>
              ) : null}
              {retagPlan.isError ? (
                <div className={styles.searchError}>{(retagPlan.error as Error).message}</div>
              ) : null}
              {retagError ? <div className={styles.searchError}>{retagError}</div> : null}
              {retagPlan.data ? <EditionRetagPanel plan={retagPlan.data} /> : null}
              {preview.data.pairings.map((p, index) => (
                <div
                  key={`${p.local_title}-${index}`}
                  className={`${styles.matchResultRow} ${p.mapped ? '' : styles.matchResultCurrent}`}
                >
                  <span className={styles.matchResultExtra}>
                    {p.local_track_number ? `${p.local_track_number}. ` : ''}
                    {p.local_title}
                  </span>
                  <span className={styles.matchResultExtra}>
                    {p.mapped
                      ? `→ ${p.target_track_number ? `${p.target_track_number}. ` : ''}${p.target_title}`
                      : t('library.albumVersions.noPlaceOnVersion', {
                          defaultValue: 'no place on this version',
                        })}
                  </span>
                </div>
              ))}
              <div className={styles.currentMatchEyebrow}>
                {t('library.albumVersions.tracklistCount', {
                  defaultValue: 'Tracklist · {{n}}',
                  n: preview.data.track_count_after,
                })}
              </div>
              {preview.data.tracks.map((t, index) => (
                <span
                  key={`${t.disc_number}-${t.track_number}-${index}`}
                  className={styles.matchResultExtra}
                >
                  {t.disc_number && t.disc_number > 1 ? `${t.disc_number}-` : ''}
                  {t.track_number ?? index + 1}. {t.title}
                </span>
              ))}
            </>
          ) : null}
        </div>
      ) : (
        <>
          <div className={styles.matchSearchRow}>
            <input
              className={styles.searchInput}
              value={query}
              placeholder={t('library.albumVersions.searchPlaceholder', {
                defaultValue: 'Search by title or artist, or paste a release link…',
              })}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && query.trim()) setSearched(query.trim());
              }}
            />
            <button
              type="button"
              className={styles.btnPrimary}
              disabled={!query.trim() || versions.isFetching}
              onClick={() => setSearched(query.trim())}
            >
              {t('common.action.search', { defaultValue: 'Search' })}
            </button>
            {searched !== null ? (
              <button
                type="button"
                className={styles.btnGhost}
                onClick={() => {
                  setSearched(null);
                  setQuery('');
                }}
              >
                {t('library.albumVersions.allVersions', { defaultValue: 'All versions' })}
              </button>
            ) : null}
          </div>
          {versions.isLoading ? (
            <div className={styles.inlineLoading}>
              {t('library.albumVersions.lookingUp', {
                defaultValue: "Looking up this album's versions…",
              })}
            </div>
          ) : null}
          {versions.isError ? (
            <div className={styles.searchError}>{(versions.error as Error).message}</div>
          ) : null}
          <div className={styles.matchResults}>
            {groups.map((group) => (
              <VersionGroup
                key={group.source}
                group={group}
                busy={apply.isPending}
                onPick={(v) => setPicked(v)}
              />
            ))}
          </div>
        </>
      )}
    </LibraryToolDialog>
  );
}
