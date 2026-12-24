import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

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

const trackCount = (n: number) => `${n} ${n === 1 ? 'track' : 'tracks'}`;

/** "17 tracks · 2008 · US · CD · Arista Nashville · deluxe", with whose it is
 *  in front when it isn't this album's artist's (#2978) */
export function versionFacts(v: LibraryV2AlbumVersion): string {
  return [
    v.by ? `by ${v.by}` : null,
    v.songs ? `has ${v.songs} of your songs` : null,
    v.track_count ? trackCount(v.track_count) : 'track count unknown',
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
    ? `${trackCount(p.track_count_before)} now`
    : 'tracklist unknown now';
  const counts = `${before}, ${p.track_count_after} on this version.`;
  if (!p.owned_count) return `${counts} You don't have files for this album yet.`;
  if (p.owned_count === 1)
    return `${counts} Your file ${p.unmapped_count ? 'has no place on it' : 'has a place on it'}.`;
  if (!p.unmapped_count) return `${counts} All ${p.owned_count} of your files have a place on it.`;
  return `${counts} ${p.mapped_count} of your ${p.owned_count} files have a place on it, ${p.unmapped_count} don't.`;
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
  return (
    <section className={styles.resultGroup} aria-label={`${group.label} versions`}>
      <div className={styles.currentMatchEyebrow}>
        {group.label}
        {group.versions.length ? ` · ${group.versions.length}` : ''}
      </div>
      {group.error ? <div className={styles.searchError}>{group.error}</div> : null}
      {group.hint ? <div className={styles.matchResultExtra}>{group.hint}</div> : null}
      {!group.error && !group.versions.length ? (
        <div className={styles.matchResultExtra}>
          {group.note || 'No other versions found here.'}
        </div>
      ) : null}
      {group.versions.map((v) => (
        <div
          key={`${v.source}:${v.id}`}
          className={`${styles.matchResultRow} ${v.current ? styles.matchResultCurrent : ''}`}
        >
          <div className={styles.matchResultInfo}>
            <span className={styles.matchResultHeading}>
              <span className={styles.matchResultName}>{v.title || 'Untitled'}</span>
              {v.current ? <span className={styles.matchCurrentPill}>Current</span> : null}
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
            Preview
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
  const parts = [`Wrote ${written} ${written === 1 ? 'file' : 'files'}.`];
  const skipped = r.skipped ?? [];
  if (skipped.length) {
    const why = [...new Set(skipped.map((s) => s.why))].join(', ');
    parts.push(`${skipped.length} left alone: ${why}.`);
  }
  if (r.failed)
    parts.push(`${r.failed} couldn't be written: ${r.errors?.[0]?.error ?? 'tag write failed'}.`);
  return parts.join(' ');
}

/** #2178: what a merge with one album does, in one line. */
export function describeMerge(albumTitle: string, c: LibraryV2AlbumMergeCandidate): string {
  const files = `${c.owned_count} ${c.owned_count === 1 ? 'file' : 'files'}`;
  const name = mergeName(c);
  if (c.locked) return `${name} is this version too (${files}). It's locked, unlock it to merge.`;
  if (c.holds)
    return `${name} already is this version (${files}). Merging moves this album's tracks into it.`;
  return c.artist
    ? `${name} is this version too (${files}). Merging moves this album's tracks into it.`
    : `${name} is this version too (${files}). Merging moves its tracks into ${albumTitle}.`;
}

/** #2978: with the artist, when it is another one's */
function mergeName(c: LibraryV2AlbumMergeCandidate): string {
  return c.artist ? `${c.title} by ${c.artist}` : c.title;
}

/** #2978: the album goes to the artist the picked version is by. */
export function describeMove(p: LibraryV2AlbumVersionPreview): string | null {
  if (!p.moves_to) return null;
  return p.by && p.by !== p.moves_to
    ? `This version is by ${p.by}. The album moves to ${p.moves_to}.`
    : `This version is by ${p.moves_to}. The album moves there.`;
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
    const files = `${plan.files.length} ${plan.files.length === 1 ? 'file' : 'files'}`;
    const message = [
      switching
        ? `Point ${albumTitle} at ${picked.title} (${versionFacts(picked)}) and write it into ${files}?`
        : `Write ${picked.title} into ${files}?`,
      (preview.data && describeMove(preview.data)) || '',
      "Track numbers, disc count, date and release tags change as listed. Files that can't be placed stay as they are.",
      'You can undo the tags here or from Tools, Filled tags.',
    ]
      .filter(Boolean)
      .join(' ');
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: switching ? 'Switch and retag' : 'Retag files',
          message,
          confirmText: switching ? 'Switch and retag' : 'Retag',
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
          title: 'Undo retag',
          message: `Put the tags of the ${outcome.written ?? 0} files back the way they were? The album keeps this version.`,
          confirmText: 'Undo',
        })
      : false;
    if (!ok) return;
    try {
      await undoLibraryV2EditionRetag(outcome.batch_id);
      setUndone(true);
      window.showToast?.(
        'Putting the old tags back. Tools, Filled tags shows how far it got.',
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
          ? `${albumTitle} and ${merge.title} are one album now. Rename / Organize puts the files in one folder.`
          : `${albumTitle} now follows that version${
              result.filed_under ? ` and is filed under ${result.filed_under}` : ''
            }. Its files keep their tags: Other versions, Retag files writes it into them.`,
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
      `Make ${albumTitle} and ${mergeName(c)} one album, as ${picked.title} (${versionFacts(picked)})?`,
      c.holds || c.artist
        ? `This album's tracks move into ${mergeName(c)}.`
        : `${c.title}'s tracks move into this album.`,
      'A song both have becomes one track with both files. Your files stay where they are.',
    ].join(' ');
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({ title: 'Merge albums', message, confirmText: 'Merge' })
      : false;
    if (ok) apply.mutate(c);
  };

  const confirmSwitch = async () => {
    if (!picked || !preview.data) return;
    const held = preview.data.held_by;
    const message = [
      `Point ${albumTitle} at ${picked.title} (${versionFacts(picked)})?`,
      describeMove(preview.data) ?? '',
      'The tracklist and missing tracks follow the new version. Your files stay as they are.',
      held ? `It is the match of ${held.title || 'another album'} now, which loses it.` : '',
    ]
      .filter(Boolean)
      .join(' ');
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: 'Switch version',
          message,
          confirmText: 'Switch',
          destructive: Boolean(held),
        })
      : false;
    if (ok) apply.mutate(undefined);
  };

  const groups = versions.data?.groups ?? [];
  const current = versions.data?.album;
  const description = picked
    ? `${picked.title} · ${versionFacts(picked)}`
    : `${albumTitle} by ${artistName}${
        current?.track_count ? `, ${current.track_count} tracks now` : ''
      }. Pick the edition your files are.`;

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
          Undo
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
        Done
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
        Back
      </button>
      <button
        type="button"
        className={mergeWith.length ? styles.btnGhost : styles.btnPrimary}
        data-requires-write=""
        disabled={!preview.data || apply.isPending}
        onClick={() => void confirmSwitch()}
      >
        {apply.isPending
          ? 'Switching…'
          : preview.data?.already_current
            ? "Use this version's details"
            : 'Switch to this version'}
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
            ? 'Starting…'
            : preview.data?.already_current
              ? 'Retag files'
              : 'Switch and retag files'}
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
          Merge with {mergeName(c)}
        </button>
      ))}
    </div>
  ) : null;

  return (
    <LibraryToolDialog
      title="Other versions"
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
                : `Writing tags… ${job.data ? `${job.data.current} of ${job.data.total}` : ''}`}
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
              Undo started. The old tags are going back.
            </div>
          ) : null}
          {retagError ? <div className={styles.searchError}>{retagError}</div> : null}
        </div>
      ) : picked ? (
        <div className={styles.matchResults}>
          {preview.isLoading ? (
            <div className={styles.inlineLoading}>Reading that version…</div>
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
                  This version is the match of {preview.data.held_by.title || 'another album'} in
                  your library. Switching moves it here.
                </div>
              ) : null}
              {retagPlan.isLoading ? (
                <div className={styles.inlineLoading}>Reading your files…</div>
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
                      : 'no place on this version'}
                  </span>
                </div>
              ))}
              <div className={styles.currentMatchEyebrow}>
                Tracklist · {preview.data.track_count_after}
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
              placeholder="Search by title or artist, or paste a release link…"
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
              Search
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
                All versions
              </button>
            ) : null}
          </div>
          {versions.isLoading ? (
            <div className={styles.inlineLoading}>Looking up this album&apos;s versions…</div>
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
