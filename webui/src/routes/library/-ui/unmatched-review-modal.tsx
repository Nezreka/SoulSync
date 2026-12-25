/**
 * The files that imported without a match (#1202), sorted out in one place.
 *
 * the banner used to send you to a made-up "Unknown Artist" page and leave
 * you to work out what each file was. here every file is fingerprinted with
 * AcoustID, one after another, and looked up on the metadata source. each
 * row shows the release it most likely is, how sure that is and why (the
 * fingerprint, the length, the album the rest of its folder is on), and the
 * one action that settles it:
 *
 * - a likely release: accept it. re-identify copies the file in under that
 *   release and removes the original only once the import worked
 * - a song the library already has: remove the copy
 * - nothing to go on: search by hand, the search filled in from the name
 *
 * every file plays, so an untagged one can be heard before deciding.
 */
import { useQueries, useQuery, useQueryClient } from '@tanstack/react-query';
import { useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

import { useAccessibleModal } from '@/components/dialog';
import { useTranslation } from '@/i18n';

import type { LibrarySong } from '../-library-v2.songs';

import {
  identifyUnmatchedTrack,
  LIBRARY_V2_QUERY_KEY,
  libraryV2UnmatchedTracksQueryOptions,
  nudgeUnmatchedMatcher,
  retryUnmatchedFiling,
  type LibraryV2UnmatchedCandidate,
  type LibraryV2UnmatchedIdentify,
  type LibraryV2UnmatchedTrack,
} from '../-library-v2.api';
import { deleteLibraryTrackRequest } from '../-library-v2.songs';
import { applyReidentifyRequest } from '../../artist-detail/-artist-detail.reidentify';
import styles from './unmatched-review-modal.module.css';

const RELEASE_TYPES = new Set(['album', 'single', 'ep', 'compilation']);

/** at or above this a match can be taken without opening it */
const CONFIDENT = 0.85;

function duration(seconds: number | null): string {
  if (!seconds || seconds <= 0) return '';
  const s = Math.round(seconds > 10_000 ? seconds / 1000 : seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

function play(track: LibraryV2UnmatchedTrack) {
  void window.SoulSyncWebShellBridge?.playLibraryTrack(
    {
      id: track.track_id,
      lib2_track_id: track.track_id,
      title: track.guess.title || track.title,
      file_path: track.file_path,
      exact_path: true,
    },
    track.guess.album ?? '',
    track.guess.artist ?? '',
  );
}

function identifyQuery(fileId: number) {
  return {
    // outside the library key: a refresh of the list must not fingerprint
    // every file again
    queryKey: ['library-unmatched-identify', fileId] as const,
    queryFn: () => identifyUnmatchedTrack(fileId),
    staleTime: 10 * 60_000,
    retry: false,
  };
}

function releaseLine(candidate: LibraryV2UnmatchedCandidate): string {
  return [
    candidate.album_name,
    candidate.artist_name,
    // a source that knows no release type answers "track"
    RELEASE_TYPES.has(candidate.album_type)
      ? candidate.album_type[0].toUpperCase() + candidate.album_type.slice(1)
      : '',
    candidate.year ? String(candidate.year) : '',
  ]
    .filter(Boolean)
    .join(' · ');
}

function Confidence({ value }: { value: number }) {
  const { t } = useTranslation();
  const tone = value >= CONFIDENT ? styles.sure : value >= 0.6 ? styles.likely : styles.unsure;
  const word =
    value >= CONFIDENT
      ? t('library.unmatched.strongMatch', { defaultValue: 'Strong match' })
      : value >= 0.6
        ? t('library.unmatched.likely', { defaultValue: 'Likely' })
        : t('library.unmatched.weakMatch', { defaultValue: 'Weak match' });
  return (
    <span
      className={`${styles.confidence} ${tone}`}
      title={t('library.unmatched.sure', {
        defaultValue: '{{percent}}% sure',
        percent: Math.round(value * 100),
      })}
    >
      <span className={styles.dot} aria-hidden="true" />
      {word}
    </span>
  );
}

function Cover({ url }: { url: string }) {
  return url ? (
    <img className={styles.cover} src={url} alt="" loading="lazy" />
  ) : (
    <span className={`${styles.cover} ${styles.coverEmpty}`} aria-hidden="true">
      ♪
    </span>
  );
}

type RowState =
  | { kind: 'identifying' }
  | { kind: 'filing'; album: string }
  | { kind: 'stuck'; album: string; reason: string; retryId: number | null }
  | { kind: 'result'; result: LibraryV2UnmatchedIdentify }
  | { kind: 'failed'; message: string };

function UnmatchedRow({
  track,
  state,
  busy,
  onAccept,
  onRemove,
  onSearch,
  onRetry,
}: {
  track: LibraryV2UnmatchedTrack;
  state: RowState;
  busy: boolean;
  onAccept: (candidate: LibraryV2UnmatchedCandidate) => void;
  onRemove: (already: { title: string; album_title: string }) => void;
  onSearch: () => void;
  onRetry: (retryId: number) => void;
}) {
  const { t } = useTranslation();
  const [more, setMore] = useState(false);
  const [fileAnyway, setFileAnyway] = useState(false);

  let panel;
  if (state.kind === 'identifying') {
    panel = (
      <div className={`${styles.panel} ${styles.listening}`} aria-live="polite">
        <span className={styles.wave} aria-hidden="true">
          <i />
          <i />
          <i />
          <i />
        </span>
        {t('library.unmatched.listening', {
          defaultValue: 'Listening to the file and looking it up…',
        })}
      </div>
    );
  } else if (state.kind === 'filing') {
    panel = (
      <div className={`${styles.panel} ${styles.filing}`} aria-live="polite">
        <span aria-hidden="true">✓</span>{' '}
        {t('library.unmatched.filingUnder', {
          defaultValue: 'Filing under {{album}}. It leaves this list after the next import pass.',
          album: state.album,
        })}
      </div>
    );
  } else if (state.kind === 'stuck') {
    panel = (
      <div className={`${styles.panel} ${styles.duplicate}`}>
        <p>
          <strong>
            {t('library.unmatched.couldntFileUnder', {
              defaultValue: 'Couldn’t file it under {{album}}.',
              album: state.album,
            })}
          </strong>{' '}
          {state.reason}
        </p>
        <div className={styles.panelActions}>
          {state.retryId !== null ? (
            <button
              type="button"
              className={styles.primary}
              disabled={busy}
              onClick={() => onRetry(state.retryId as number)}
            >
              {busy
                ? t('library.unmatched.trying', { defaultValue: 'Trying…' })
                : t('library.unmatched.tryAgain', { defaultValue: 'Try again' })}
            </button>
          ) : null}
        </div>
      </div>
    );
  } else if (state.kind === 'failed') {
    panel = (
      <div className={`${styles.panel} ${styles.quiet}`}>
        <p>{state.message}</p>
        <div className={styles.panelActions}>
          <button type="button" className={styles.secondary} onClick={onSearch}>
            {t('common.action.search', { defaultValue: 'Search' })}
          </button>
        </div>
      </div>
    );
  } else {
    const { result } = state;
    const [best, ...others] = result.candidates;
    if (result.status === 'duplicate' && result.already_have && !fileAnyway) {
      const already = result.already_have;
      panel = (
        <div className={`${styles.panel} ${styles.duplicate}`}>
          <p>
            <strong>
              {t('library.unmatched.alreadyHave', { defaultValue: 'You already have this.' })}
            </strong>{' '}
            {t('library.unmatched.duplicateLine', {
              defaultValue: '“{{title}}” on {{album}} by {{artist}}{{suffix}}',
              title: already.title,
              album: already.album_title,
              artist: already.artist_name,
              suffix:
                result.method === 'fingerprint'
                  ? t('library.unmatched.soundsTheSame', { defaultValue: ' sounds the same.' })
                  : t('library.unmatched.sameFolder', { defaultValue: ' is in the same folder.' }),
            })}
          </p>
          <div className={styles.panelActions}>
            {best ? (
              <button type="button" className={styles.ghost} onClick={() => setFileAnyway(true)}>
                {t('library.unmatched.keepBoth', { defaultValue: 'Keep both' })}
              </button>
            ) : null}
            <button
              type="button"
              className={styles.danger}
              disabled={busy}
              onClick={() => onRemove(already)}
            >
              {busy
                ? t('library.unmatched.removing', { defaultValue: 'Removing…' })
                : t('library.unmatched.removeDuplicate', { defaultValue: 'Remove duplicate' })}
            </button>
          </div>
        </div>
      );
    } else if (best) {
      panel = (
        <div className={styles.panel}>
          <div className={styles.match}>
            <Cover url={best.image_url} />
            <div className={styles.matchInfo}>
              <div className={styles.matchTitle}>
                <span>{best.track_title}</span>
                <Confidence value={best.confidence} />
              </div>
              <div className={styles.matchRelease}>{releaseLine(best)}</div>
              {best.reasons.length ? (
                <ul
                  className={styles.reasons}
                  aria-label={t('library.unmatched.why', { defaultValue: 'Why' })}
                >
                  {best.reasons.map((reason) => (
                    <li key={reason}>{reason}</li>
                  ))}
                </ul>
              ) : null}
            </div>
          </div>
          <div className={styles.panelActions}>
            {others.length ? (
              <button
                type="button"
                className={styles.ghost}
                aria-expanded={more}
                onClick={() => setMore((value) => !value)}
              >
                {more
                  ? t('library.unmatched.fewer', { defaultValue: 'Fewer' })
                  : t('library.unmatched.otherMatches', {
                      count: others.length,
                      defaultValue_one: '{{count}} other match',
                      defaultValue_other: '{{count}} other matches',
                    })}
              </button>
            ) : null}
            <button type="button" className={styles.ghost} onClick={onSearch}>
              {t('common.action.search', { defaultValue: 'Search' })}
            </button>
            <button
              type="button"
              className={styles.primary}
              disabled={busy}
              onClick={() => onAccept(best)}
            >
              {busy
                ? t('library.unmatched.filing', { defaultValue: 'Filing…' })
                : t('library.unmatched.accept', { defaultValue: 'Accept' })}
            </button>
          </div>
          {more ? (
            <ul className={styles.others}>
              {others.map((candidate) => (
                <li key={`${candidate.source}:${candidate.track_id}`}>
                  <Cover url={candidate.image_url} />
                  <div className={styles.matchInfo}>
                    <div className={styles.otherTitle}>{candidate.track_title}</div>
                    <div className={styles.matchRelease}>{releaseLine(candidate)}</div>
                  </div>
                  <span className={styles.percent}>{Math.round(candidate.confidence * 100)}%</span>
                  <button
                    type="button"
                    className={styles.secondary}
                    disabled={busy}
                    onClick={() => onAccept(candidate)}
                  >
                    {t('library.unmatched.useThis', { defaultValue: 'Use this' })}
                  </button>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      );
    } else {
      panel = (
        <div className={`${styles.panel} ${styles.quiet}`}>
          <p>{result.message}</p>
          <div className={styles.panelActions}>
            <button type="button" className={styles.secondary} onClick={onSearch}>
              {t('common.action.search', { defaultValue: 'Search' })}
            </button>
          </div>
        </div>
      );
    }
  }

  return (
    <li className={styles.row}>
      <div className={styles.file}>
        <button
          type="button"
          className={styles.play}
          aria-label={t('library.unmatched.playTrack', {
            defaultValue: 'Play {{name}}',
            name: track.file_name,
          })}
          title={t('library.unmatched.play', { defaultValue: 'Play' })}
          onClick={() => play(track)}
        >
          <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
            <path d="M8 5.5v13l11-6.5z" fill="currentColor" />
          </svg>
        </button>
        <div className={styles.info}>
          <div className={styles.name} title={track.file_path}>
            {track.file_name}
          </div>
          <div className={styles.meta}>
            {[track.format, duration(track.duration), track.folder].filter(Boolean).join(' · ')}
          </div>
        </div>
      </div>
      {panel}
    </li>
  );
}

export function UnmatchedReviewModal({
  onClose,
  onFindMatch,
}: {
  onClose: () => void;
  /** the review steps aside for the search; the banner brings it back */
  onFindMatch: (track: LibraryV2UnmatchedTrack) => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  // while the background matcher works, its answers land in the list
  const query = useQuery({
    ...libraryV2UnmatchedTracksQueryOptions(),
    refetchInterval: (q) => {
      const data = q.state.data;
      if (!data?.matcher) return false;
      const waiting = data.tracks.some((t) => !t.identified && !t.filing);
      return data.matcher.running || waiting ? 3000 : false;
    },
  });
  const [busy, setBusy] = useState<Set<number>>(() => new Set());
  // accepted this visit: the list still has them until the import pass
  const [filed, setFiled] = useState<Record<number, string>>({});
  const close = useCallback(() => onClose(), [onClose]);
  const { ref, onBackdropClick } = useAccessibleModal<HTMLDivElement>(close);

  const tracks = query.data?.tracks ?? [];
  const matcher = query.data?.matcher ?? null;
  const background = query.isSuccess && matcher !== null;
  const needsLookup = (track: LibraryV2UnmatchedTrack) =>
    !track.filing && !track.identified && filed[track.file_id] === undefined;

  // files nothing has looked at yet (they just landed): the matcher is woken
  // once rather than waiting for its next round
  const nudged = useRef(false);
  useEffect(() => {
    if (!background || nudged.current || matcher?.running) return;
    if (!tracks.some(needsLookup)) return;
    nudged.current = true;
    void nudgeUnmatchedMatcher().catch(() => undefined);
  });

  // a server without the background matcher: the review looks them up
  // itself, one at a time in list order (AcoustID allows three a second)
  const lookups = useQueries({
    queries: tracks.map((track) => ({ ...identifyQuery(track.file_id), enabled: false })),
  });
  const firstPending =
    query.isSuccess && matcher === null
      ? tracks.findIndex((track, n) => needsLookup(track) && lookups[n] && lookups[n].isPending)
      : -1;
  const active = firstPending >= 0 ? tracks[firstPending] : null;
  useQuery({ ...identifyQuery(active?.file_id ?? -1), enabled: active !== null });

  const stateOf = (track: LibraryV2UnmatchedTrack, n: number): RowState => {
    if (track.filing?.failed) {
      return {
        kind: 'stuck',
        album: track.filing.album_name,
        reason: track.filing.failed,
        retryId: track.filing.retry_id,
      };
    }
    if (track.filing) return { kind: 'filing', album: track.filing.album_name };
    if (filed[track.file_id] !== undefined) return { kind: 'filing', album: filed[track.file_id] };
    if (track.identified) return { kind: 'result', result: track.identified };
    const lookup = lookups[n];
    if (lookup?.data) return { kind: 'result', result: lookup.data };
    // the folder already says it's a copy: no need to listen first
    if (track.duplicate_of) {
      return {
        kind: 'result',
        result: {
          status: 'duplicate',
          method: 'name',
          heard: null,
          candidates: [],
          already_have: {
            track_id: track.duplicate_of.track_id,
            title: track.duplicate_of.title,
            album_id: track.duplicate_of.album_id,
            album_title: track.duplicate_of.album_title,
            artist_name: track.duplicate_of.artist_name,
          },
          message: '',
        },
      };
    }
    if (lookup?.isError) {
      return {
        kind: 'failed',
        message:
          lookup.error instanceof Error
            ? lookup.error.message
            : t('library.unmatched.lookUpFailed', { defaultValue: 'Could not look this file up.' }),
      };
    }
    return { kind: 'identifying' };
  };

  const mark = (fileId: number, on: boolean) =>
    setBusy((previous) => {
      const next = new Set(previous);
      if (on) next.add(fileId);
      else next.delete(fileId);
      return next;
    });

  const accept = async (track: LibraryV2UnmatchedTrack, candidate: LibraryV2UnmatchedCandidate) => {
    mark(track.file_id, true);
    try {
      await applyReidentifyRequest(
        track.track_id,
        { source: candidate.source, track_id: candidate.track_id },
        true,
      );
      setFiled((previous) => ({ ...previous, [track.file_id]: candidate.album_name }));
      return true;
    } catch (error) {
      window.showToast?.(
        error instanceof Error
          ? error.message
          : t('library.unmatched.fileFailed', { defaultValue: 'Could not file it' }),
        'error',
      );
      return false;
    } finally {
      mark(track.file_id, false);
    }
  };

  const retry = async (track: LibraryV2UnmatchedTrack, retryId: number) => {
    mark(track.file_id, true);
    try {
      await retryUnmatchedFiling(retryId);
      window.showToast?.(
        t('library.unmatched.tryingAgainToast', {
          defaultValue: 'Trying again. It updates after the import pass.',
        }),
        'success',
      );
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    } catch (error) {
      window.showToast?.(
        error instanceof Error
          ? error.message
          : t('library.unmatched.tryAgainFailed', { defaultValue: 'Could not try again' }),
        'error',
      );
    } finally {
      mark(track.file_id, false);
    }
  };

  const confident = tracks.flatMap((track, n) => {
    const state = stateOf(track, n);
    if (state.kind !== 'result' || state.result.status !== 'matched') return [];
    const best = state.result.candidates[0];
    return best && best.confidence >= CONFIDENT ? [{ track, best }] : [];
  });

  const acceptAll = async () => {
    let done = 0;
    for (const { track, best } of confident) {
      if (await accept(track, best)) done += 1;
    }
    if (done) {
      window.showToast?.(
        t('library.unmatched.filingTracks', {
          count: done,
          defaultValue_one: 'Filing {{count}} track. They update after the next import pass.',
          defaultValue_other: 'Filing {{count}} tracks. They update after the next import pass.',
        }),
        'success',
      );
    }
  };

  const remove = async (
    track: LibraryV2UnmatchedTrack,
    already: { title: string; album_title: string },
  ) => {
    const ok = await window.showConfirmDialog?.({
      title: t('library.unmatched.removeDuplicateTitle', {
        defaultValue: 'Remove the duplicate?',
      }),
      message: t('library.unmatched.removeDuplicateMessage', {
        defaultValue: '“{{file}}” is deleted from disk. “{{title}}” on {{album}} stays as it is.',
        file: track.file_name,
        title: already.title,
        album: already.album_title,
      }),
      confirmText: t('library.unmatched.deleteDuplicate', { defaultValue: 'Delete duplicate' }),
      destructive: true,
    });
    if (!ok) return;
    mark(track.file_id, true);
    try {
      const result = await deleteLibraryTrackRequest(
        { album_id: track.album_id, file_ids: [track.file_id] } as LibrarySong,
        'delete_file',
      );
      window.showToast?.(
        result.tone === 'success'
          ? t('library.unmatched.duplicateRemoved', { defaultValue: 'Duplicate removed' })
          : result.message,
        result.tone,
      );
      void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
    } catch (error) {
      window.showToast?.(
        error instanceof Error
          ? error.message
          : t('library.unmatched.removeFailed', { defaultValue: 'Could not remove the duplicate' }),
        'error',
      );
    } finally {
      mark(track.file_id, false);
    }
  };

  const open = tracks.filter((track, n) => stateOf(track, n).kind !== 'filing').length;

  return createPortal(
    <div
      className={styles.overlay}
      onClick={(e) => {
        e.stopPropagation();
        onBackdropClick(e);
      }}
    >
      <div
        ref={ref}
        className={styles.sheet}
        role="dialog"
        aria-modal="true"
        aria-labelledby="unmatched-review-title"
      >
        <header className={styles.head}>
          <div>
            <h3 id="unmatched-review-title">
              {t('library.unmatched.title', { defaultValue: 'Tracks without a match' })}
            </h3>
            <p>
              {query.isSuccess
                ? open === 0
                  ? t('library.unmatched.allSorted', { defaultValue: 'Everything here is sorted.' })
                  : t('library.unmatched.filesUnplaced', {
                      count: open,
                      defaultValue_one:
                        '{{count}} file SoulSync couldn’t place from the tags. Each one is fingerprinted and looked up.',
                      defaultValue_other:
                        '{{count}} files SoulSync couldn’t place from the tags. Each one is fingerprinted and looked up.',
                    })
                : t('library.unmatched.couldntPlaceThese', {
                    defaultValue: 'SoulSync couldn’t place these from the tags.',
                  })}
            </p>
          </div>
          <div className={styles.headActions}>
            {confident.length > 1 ? (
              <button
                type="button"
                className={styles.primary}
                disabled={busy.size > 0}
                onClick={() => void acceptAll()}
              >
                {t('library.unmatched.acceptStrong', {
                  defaultValue: 'Accept {{n}} strong matches',
                  n: confident.length,
                })}
              </button>
            ) : null}
            <button
              type="button"
              className={styles.close}
              aria-label={t('common.action.close', { defaultValue: 'Close' })}
              onClick={close}
            >
              &times;
            </button>
          </div>
        </header>

        {matcher?.running && matcher.total > 0 ? (
          <div className={styles.progress} role="status">
            <span>
              {t('library.unmatched.matchingBackground', {
                defaultValue: 'Matching in the background · {{done}} of {{total}}',
                done: Math.min(matcher.done, matcher.total),
                total: matcher.total,
              })}
            </span>
            <span className={styles.progressTrack} aria-hidden="true">
              <span
                className={styles.progressFill}
                style={{ width: `${(100 * matcher.done) / matcher.total}%` }}
              />
            </span>
          </div>
        ) : null}

        <div className={styles.body} aria-busy={query.isLoading || undefined}>
          {query.isLoading ? (
            <p className={styles.state}>
              {t('library.unmatched.lookingAtFiles', { defaultValue: 'Looking at the files…' })}
            </p>
          ) : query.isError ? (
            <p className={styles.state}>
              {t('library.unmatched.loadFailed', {
                defaultValue: 'Couldn’t load them. Try again in a moment.',
              })}
            </p>
          ) : tracks.length === 0 ? (
            <p className={styles.state}>
              {t('library.unmatched.allMatched', {
                defaultValue: 'All matched. Nothing left to review.',
              })}
            </p>
          ) : (
            <ul className={styles.list}>
              {tracks.map((track, n) => (
                <UnmatchedRow
                  key={track.file_id}
                  track={track}
                  state={stateOf(track, n)}
                  busy={busy.has(track.file_id)}
                  onAccept={(candidate) =>
                    void accept(track, candidate).then((ok) => {
                      if (ok) {
                        window.showToast?.(
                          t('library.unmatched.filingUnderToast', {
                            defaultValue:
                              'Filing under “{{album}}”. It updates after the next import pass.',
                            album: candidate.album_name,
                          }),
                          'success',
                        );
                      }
                    })
                  }
                  onRemove={(already) => void remove(track, already)}
                  onSearch={() => onFindMatch(track)}
                  onRetry={(retryId) => void retry(track, retryId)}
                />
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
