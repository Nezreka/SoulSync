import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { DialogFrame, DialogHeader } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import { invalidateLibraryV2 } from '../-library-v2.api';
import page from './library-v2-page.module.css';
import styles from './use-file-tags-modal.module.css';

/**
 * Use file tags (#2070): the Library takes what the files themselves say.
 *
 * Everything else writes the Library's metadata into the files. This is the
 * other way round, for someone who fixed their tags by hand and wants the
 * Library to match. It always shows what would change first; nothing is saved
 * until the button is pressed.
 */

type Entity = 'artists' | 'albums' | 'tracks';

interface Change {
  field: string;
  label: string;
  library: string | number | string[] | null;
  file: string | number | string[] | null;
}

interface PlanTrack {
  track_id: number;
  title: string | null;
  album_title: string | null;
  changes: Change[];
  move: { album_title: string; album_changes?: Change[] } | null;
  notes: string[];
  unreadable?: boolean;
}

interface PlanAlbum {
  album_id: number;
  title: string;
  changes: Change[];
  rename: string | null;
}

export interface UseFileTagsPlan {
  success?: boolean;
  tracks: PlanTrack[];
  albums: PlanAlbum[];
  counts: {
    tracks: number;
    changed_tracks: number;
    moves: number;
    albums: number;
    unreadable: number;
    /** values here the Library already took from file tags (#2084) */
    held?: number;
  };
  truncated?: boolean;
}

interface Applied {
  tracks_changed: number;
  albums_changed: number;
  albums_renamed: number;
  moved: number;
  albums_created: number;
  failed: { track_id: number; title: string | null; error: string }[];
}

const show = (value: Change['library']): string =>
  value === null || value === undefined || value === ''
    ? i18nT('library.useFileTags.nothing', { defaultValue: 'nothing' })
    : Array.isArray(value)
      ? value.join(', ') || i18nT('library.useFileTags.nothing', { defaultValue: 'nothing' })
      : String(value);

function ChangeLine({ change }: { change: Change }) {
  return (
    <li>
      {change.label}: <s>{show(change.library)}</s> → <b>{show(change.file)}</b>
    </li>
  );
}

/** What applying did, as one sentence for the toast. */
export function describeApplied(result: Applied): string {
  const parts: string[] = [];
  if (result.albums_changed + result.albums_renamed) {
    const albums = Math.max(result.albums_changed, result.albums_renamed);
    parts.push(
      i18nT('library.useFileTags.albumsUpdated', {
        count: albums,
        formatted: albums.toLocaleString(),
        defaultValue_one: '{{formatted}} album updated',
        defaultValue_other: '{{formatted}} albums updated',
      }),
    );
  }
  if (result.tracks_changed)
    parts.push(
      i18nT('library.useFileTags.tracksUpdated', {
        count: result.tracks_changed,
        formatted: result.tracks_changed.toLocaleString(),
        defaultValue_one: '{{formatted}} track updated',
        defaultValue_other: '{{formatted}} tracks updated',
      }),
    );
  if (result.moved)
    parts.push(
      i18nT('library.useFileTags.movedToAnotherAlbum', {
        count: result.moved,
        formatted: result.moved.toLocaleString(),
        defaultValue_one: '{{formatted}} track moved to another album',
        defaultValue_other: '{{formatted}} tracks moved to another album',
      }),
    );
  if (!parts.length)
    return i18nT('library.useFileTags.nothingChanged', { defaultValue: 'Nothing needed changing' });
  const failed = result.failed.length
    ? `. ${i18nT('library.useFileTags.movesFailed', {
        count: result.failed.length,
        formatted: result.failed.length.toLocaleString(),
        defaultValue_one: '{{formatted}} move failed',
        defaultValue_other: '{{formatted}} moves failed',
      })}`
    : '';
  return parts.join(', ') + failed;
}

/** What Release does, for the confirm window. One wording for the album,
 *  the artist and the whole Library. */
export function releaseConfirmMessage(held: number, where: string): string {
  return (
    i18nT('library.useFileTags.releaseConfirmLead', {
      count: held,
      formatted: held.toLocaleString(),
      where,
      defaultValue_one:
        '{{formatted}} value in {{where}} was taken from file tags and is kept as your edits.\n\n',
      defaultValue_other:
        '{{formatted}} values in {{where}} were taken from file tags and are kept as your edits.\n\n',
    }) +
    i18nT('library.useFileTags.releaseConfirmBody', {
      defaultValue:
        'Releasing them puts each one back to what your metadata sources say, and lets enrichment and repairs change it again. Edits you typed in yourself stay, and no file is changed. You can take the file tags again at any time.',
    })
  );
}

/** Let go of every value the whole Library took from file tags (#2084):
 *  the More menu's entry. Asks first, and says so when there are none. */
export async function releaseLibraryFileTagValues(
  queryClient: ReturnType<typeof useQueryClient>,
): Promise<void> {
  try {
    const { held } = await readJson<{ held: number }>(apiClient.get('library/v2/use-file-tags'));
    if (!held) {
      window.showToast?.(
        i18nT('library.useFileTags.nothingHeld', {
          defaultValue: 'Nothing in your library is held from file tags',
        }),
        'info',
      );
      return;
    }
    const confirmed = await window.showConfirmDialog?.({
      title: i18nT('library.useFileTags.releaseTitle', { defaultValue: 'Release file tag values' }),
      message: releaseConfirmMessage(
        held,
        i18nT('library.useFileTags.yourLibrary', { defaultValue: 'your library' }),
      ),
      confirmText: i18nT('library.useFileTags.release', { defaultValue: 'Release' }),
    });
    if (!confirmed) return;
    const done = await readJson<{ released: number }>(
      apiClient.delete('library/v2/use-file-tags', { timeout: 120_000 }),
    );
    window.showToast?.(
      i18nT('library.useFileTags.releasedCount', {
        count: done.released,
        formatted: done.released.toLocaleString(),
        defaultValue_one: '{{formatted}} value released',
        defaultValue_other: '{{formatted}} values released',
      }),
      'success',
    );
    await invalidateLibraryV2(queryClient);
  } catch (error) {
    window.showToast?.(
      i18nT('library.useFileTags.releaseFailed', {
        defaultValue: 'Could not release the file tag values: {{error}}',
        error:
          error instanceof Error
            ? error.message
            : i18nT('library.useFileTags.unknownError', { defaultValue: 'unknown error' }),
      }),
      'error',
    );
  }
}

export function UseFileTagsModal({
  entity,
  id,
  title,
  onClose,
}: {
  entity: Entity;
  id: number;
  title: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const path = `library/v2/${entity}/${id}/use-file-tags`;
  const preview = useQuery({
    queryKey: ['library-v2', 'use-file-tags', entity, id] as const,
    queryFn: () => readJson<UseFileTagsPlan>(apiClient.get(path, { timeout: 120_000 })),
    // the files are read fresh each time the window opens
    gcTime: 0,
    staleTime: 0,
  });
  const apply = useMutation({
    mutationFn: () => readJson<Applied>(apiClient.post(path, { timeout: 300_000 })),
    onSuccess: async (result) => {
      window.showToast?.(describeApplied(result), result.failed.length ? 'warning' : 'success');
      await invalidateLibraryV2(queryClient);
      onClose();
    },
    onError: (error: Error) =>
      window.showToast?.(
        t('library.useFileTags.useFailed', {
          defaultValue: 'Could not use the file tags: {{error}}',
          error: error.message,
        }),
        'error',
      ),
  });

  const release = useMutation({
    mutationFn: () => readJson<{ released: number }>(apiClient.delete(path, { timeout: 120_000 })),
    onSuccess: async (result) => {
      window.showToast?.(
        t('library.useFileTags.releasedCount', {
          count: result.released,
          formatted: result.released.toLocaleString(),
          defaultValue_one: '{{formatted}} value released',
          defaultValue_other: '{{formatted}} values released',
        }),
        'success',
      );
      await invalidateLibraryV2(queryClient);
      onClose();
    },
    onError: (error: Error) =>
      window.showToast?.(
        t('library.useFileTags.releaseFailed', {
          defaultValue: 'Could not release the file tag values: {{error}}',
          error: error.message,
        }),
        'error',
      ),
  });
  const askRelease = async (held: number) => {
    const confirmed = await window.showConfirmDialog?.({
      title: t('library.useFileTags.releaseTitle', { defaultValue: 'Release file tag values' }),
      message: releaseConfirmMessage(held, title),
      confirmText: t('library.useFileTags.release', { defaultValue: 'Release' }),
    });
    if (confirmed) release.mutate();
  };

  const plan = preview.data;
  const held = plan?.counts.held ?? 0;
  const changedTracks = (plan?.tracks ?? []).filter((t) => t.changes.length && !t.move);
  const moves = (plan?.tracks ?? []).filter((t) => t.move);
  const notes = (plan?.tracks ?? []).filter((t) => t.notes.length);
  const albums = plan?.albums ?? [];
  const nothing = Boolean(plan) && !changedTracks.length && !moves.length && !albums.length;

  return (
    <DialogFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      className={`${page.modal} ${page.modalFramed} ${page.modalWorkspace}`}
    >
      <DialogHeader
        title={t('library.useFileTags.title', {
          defaultValue: 'Use file tags: {{title}}',
          title,
        })}
        closeLabel={t('common.action.close', { defaultValue: 'Close' })}
        compact
        className={page.dialogHead}
      >
        <span className={page.toolDescription}>
          {t('library.useFileTags.description', {
            defaultValue:
              'The Library takes what the files themselves say. Changes are saved as your own edits, so a metadata refresh does not put the old values back.',
          })}
        </span>
      </DialogHeader>
      <div className={page.modalContent}>
        <div className={styles.body}>
          {preview.isPending ? (
            <p className={styles.summary}>
              {t('library.useFileTags.readingFiles', { defaultValue: 'Reading the files…' })}
            </p>
          ) : null}
          {preview.isError ? (
            <p className={styles.summary}>
              {t('library.useFileTags.readFailed', {
                defaultValue: 'Could not read the files: {{error}}',
                error: preview.error.message,
              })}
            </p>
          ) : null}
          {nothing ? (
            <p className={styles.summary}>
              {t('library.useFileTags.libraryAlreadySays', {
                defaultValue: 'The Library already says what these files say',
              })}
              {plan?.counts.unreadable
                ? `. ${t('library.useFileTags.unreadableCount', {
                    count: plan.counts.unreadable,
                    formatted: plan.counts.unreadable.toLocaleString(),
                    defaultValue_one: '{{formatted}} file could not be read.',
                    defaultValue_other: '{{formatted}} files could not be read.',
                  })}`
                : '.'}
            </p>
          ) : null}

          {albums.length ? (
            <section className={styles.group}>
              <h3 className={styles.groupTitle}>
                {t('library.useFileTags.albumsCount', {
                  count: albums.length,
                  formatted: albums.length.toLocaleString(),
                  defaultValue_one: '{{formatted}} album',
                  defaultValue_other: '{{formatted}} albums',
                })}
              </h3>
              <div className={styles.rows}>
                {albums.map((album) => (
                  <div className={styles.row} key={album.album_id}>
                    <span className={styles.name}>{album.title}</span>
                    <ul className={styles.changes}>
                      {album.rename ? (
                        <li>
                          {t('library.useFileTags.titleLabel', { defaultValue: 'Title:' })}{' '}
                          <s>{album.title}</s> → <b>{album.rename}</b>
                        </li>
                      ) : null}
                      {album.changes.map((change) => (
                        <ChangeLine key={change.field} change={change} />
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {moves.length ? (
            <section className={styles.group}>
              <h3 className={styles.groupTitle}>
                {t('library.useFileTags.movesTitle', {
                  count: moves.length,
                  formatted: moves.length.toLocaleString(),
                  defaultValue_one: '{{formatted}} track moves to the album its tag names',
                  defaultValue_other: '{{formatted}} tracks move to the album its tag names',
                })}
              </h3>
              <div className={styles.rows}>
                {moves.map((track) => (
                  <div className={styles.row} key={track.track_id}>
                    <span className={styles.name}>{track.title}</span>
                    <ul className={styles.changes}>
                      <li className={styles.move}>
                        <s>{track.album_title}</s> → <b>{track.move?.album_title}</b>
                      </li>
                      {track.changes.map((change) => (
                        <ChangeLine key={change.field} change={change} />
                      ))}
                      {(track.move?.album_changes ?? []).map((change) => (
                        <li key={`album-${change.field}`}>
                          {track.move?.album_title} {change.label.toLowerCase()}:{' '}
                          <b>{show(change.file)}</b>
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {changedTracks.length ? (
            <section className={styles.group}>
              <h3 className={styles.groupTitle}>
                {t('library.useFileTags.tracksCount', {
                  count: changedTracks.length,
                  formatted: changedTracks.length.toLocaleString(),
                  defaultValue_one: '{{formatted}} track',
                  defaultValue_other: '{{formatted}} tracks',
                })}
              </h3>
              <div className={styles.rows}>
                {changedTracks.map((track) => (
                  <div className={styles.row} key={track.track_id}>
                    <span className={styles.name}>{track.title}</span>
                    <ul className={styles.changes}>
                      {track.changes.map((change) => (
                        <ChangeLine key={change.field} change={change} />
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {notes.length ? (
            <section className={styles.group}>
              <h3 className={styles.groupTitle}>
                {t('library.useFileTags.leftAsTheyAre', { defaultValue: 'Left as they are' })}
              </h3>
              <div className={styles.rows}>
                {notes.slice(0, 50).map((track) => (
                  <div className={styles.row} key={track.track_id}>
                    <span className={styles.name}>{track.title}</span>
                    <ul className={styles.changes}>
                      {track.notes.map((note) => (
                        <li className={styles.note} key={note}>
                          {note}
                        </li>
                      ))}
                    </ul>
                  </div>
                ))}
              </div>
            </section>
          ) : null}

          {held ? (
            <p className={styles.held}>
              {t('library.useFileTags.heldNote', {
                count: held,
                formatted: held.toLocaleString(),
                defaultValue_one:
                  '{{formatted}} value here was already taken from file tags. It stays as your edits until you release it.',
                defaultValue_other:
                  '{{formatted}} values here were already taken from file tags. They stay as your edits until you release them.',
              })}{' '}
              <button
                type="button"
                className={styles.heldAction}
                data-requires-write=""
                disabled={release.isPending || apply.isPending}
                onClick={() => void askRelease(held)}
              >
                {release.isPending
                  ? t('library.useFileTags.releasing', { defaultValue: 'Releasing…' })
                  : t('library.useFileTags.release', { defaultValue: 'Release' })}
              </button>
            </p>
          ) : null}

          <div className={styles.foot}>
            <span className={styles.footNote}>
              {plan?.truncated
                ? t('library.useFileTags.truncatedNote', {
                    defaultValue: 'Only the first 1,000 tracks are shown and changed.',
                  }) + ' '
                : ''}
              {plan && !nothing && plan.counts.unreadable
                ? t('library.useFileTags.unreadableCount', {
                    count: plan.counts.unreadable,
                    formatted: plan.counts.unreadable.toLocaleString(),
                    defaultValue_one: '{{formatted}} file could not be read.',
                    defaultValue_other: '{{formatted}} files could not be read.',
                  }) + ' '
                : ''}
              {moves.length
                ? t('library.useFileTags.filesStay', {
                    defaultValue:
                      'Files stay where they are on disk; Rename / Organize refiles them.',
                  })
                : ''}
            </span>
            <button type="button" className={page.btnGhost} onClick={onClose}>
              {nothing
                ? t('common.action.close', { defaultValue: 'Close' })
                : t('common.action.cancel', { defaultValue: 'Cancel' })}
            </button>
            {!nothing ? (
              <button
                type="button"
                className={page.btnPrimary}
                data-requires-write=""
                disabled={!plan || apply.isPending}
                onClick={() => apply.mutate()}
              >
                {apply.isPending
                  ? t('common.state.saving', { defaultValue: 'Saving…' })
                  : t('library.useFileTags.useTheseTags', { defaultValue: 'Use these tags' })}
              </button>
            ) : null}
          </div>
        </div>
      </div>
    </DialogFrame>
  );
}
