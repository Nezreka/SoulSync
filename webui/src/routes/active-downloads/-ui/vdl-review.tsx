/**
 * The video downloads Review pane: the browsable recycle bin (restore /
 * purge) + the release blocklist inline, on the same rows as the music
 * Review view (dl-parts).
 */

import { useCallback, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { VdlBlockEntry, VdlRecycleBin, VdlReviewSub } from '../-vdl.types';

import {
  clearVideoBlocklist,
  emptyVideoRecycle,
  fetchVideoBlocklist,
  fetchVideoRecycle,
  purgeVideoRecycleEntry,
  restoreAllVideoRecycle,
  restoreVideoRecycleEntry,
  unblockVideoRelease,
} from '../-vdl.api';
import {
  vdlBinCountLabel,
  vdlBinDisplayName,
  vdlBlockSxe,
  vdlBlockWhat,
  vdlFmtAge,
  vdlFmtBytes,
} from '../-vdl.helpers';
import { BinStrip } from './adl-review';
import { DlButton, DlFileBadge, DlGlyph, DlMore, DlSegmented, fileExt } from './dl-parts';

const toast = (message: string, type: string) => window.showToast?.(message, type);

/**
 * The review sub-tab (recycle / blocklist) outlives unmounts — module scope,
 * like the old tabs.js `_sub`, so switching Music|Video and back keeps it.
 */
const vdlReviewSubStore = { sub: 'recycle' as VdlReviewSub };

/** #2128: the review pane opens on the recycle bin next time it mounts */
export function showVideoRecycleBin(): void {
  vdlReviewSubStore.sub = 'recycle';
}

async function confirmed(options: {
  title: string;
  message: string;
  confirmText: string;
}): Promise<boolean> {
  if (typeof window.showConfirmDialog === 'function') {
    return Boolean(await window.showConfirmDialog({ ...options, destructive: true }));
  }
  return window.confirm(options.message);
}

export interface VdlReviewController {
  bin: VdlRecycleBin | null;
  binCount: number | null;
  binError: string | null;
  blocklist: VdlBlockEntry[];
  /** The cheap count for the header's Review badge — no full pane load. */
  loadBadge: () => Promise<void>;
  /** The full pane data, loaded when the Review view opens. */
  loadReview: () => Promise<void>;
}

export function useVdlReview(): VdlReviewController {
  const { t } = useTranslation();
  const [bin, setBin] = useState<VdlRecycleBin | null>(null);
  const [binError, setBinError] = useState<string | null>(null);
  const [blocklist, setBlocklist] = useState<VdlBlockEntry[]>([]);

  const loadBadge = useCallback(async () => {
    const data = await fetchVideoRecycle();
    if (data) {
      setBin(data);
      setBinError(null);
    }
  }, []);

  const loadReview = useCallback(async () => {
    const [recycle, blk] = await Promise.all([fetchVideoRecycle(), fetchVideoBlocklist()]);
    if (recycle) {
      setBin(recycle);
      setBinError(null);
    } else {
      setBinError(
        t('downloads.vdlReview.binReadError', {
          defaultValue: "The recycle bin couldn't be read.",
        }),
      );
    }
    setBlocklist(blk);
  }, [t]);

  return {
    bin,
    binCount: bin ? bin.items.length : null,
    binError,
    blocklist,
    loadBadge,
    loadReview,
  };
}

/** "MKV" from a bin entry's name. */
function binExt(name: string): string {
  return fileExt(vdlBinDisplayName(name), name);
}

function RecycleRows({
  bin,
  onRestore,
  onPurge,
}: {
  bin: VdlRecycleBin;
  onRestore: (trashDir: string | null | undefined, name: string) => void;
  onPurge: (trashDir: string | null | undefined, name: string) => void;
}) {
  const { t } = useTranslation();
  const items = bin.items || [];
  const total = items.reduce((n, e) => n + (Number(e.size) || 0), 0);
  return (
    <>
      <BinStrip
        size={vdlFmtBytes(total) || '0 B'}
        count={items.length}
        countLabel={vdlBinCountLabel(items, t)}
        line={t('downloads.vdlReview.binLine', {
          defaultValue:
            'Files removed by upgrades, retention and dismissed imports, and titles deleted from their page, land here first. Restore puts one back where it was; anything older than the tracker restores into _restored. Kept for {{days}} days.',
          days: bin.keep_days ?? 7,
        })}
        warn={
          bin.recycle_enabled === false
            ? t('downloads.vdlReview.binWarn', {
                defaultValue:
                  'Recycling is off in organization settings, so deletes are permanent right now.',
              })
            : undefined
        }
      />
      {items.length === 0 ? (
        <div className="dlc-empty-line">
          {t('downloads.vdlReview.binEmpty', { defaultValue: 'The bin is empty.' })}
        </div>
      ) : (
        <div className="dlc-list">
          {items.map((e, i) => (
            <div className="dlc-row dlc-row-completed" key={`${e.trash_dir}:${e.name}:${i}`}>
              <DlFileBadge ext={e.is_folder ? 'DIR' : binExt(e.name)} />
              <div className="dlc-main">
                <div className="dlc-title">{vdlBinDisplayName(e.name)}</div>
                <div className="dlc-sub dlc-mono">
                  {e.original_path ||
                    t('downloads.vdlReview.binNoOriginal', {
                      defaultValue: 'original location unknown, restores into _restored',
                    })}
                </div>
              </div>
              <div className="dlc-meta">
                {e.reason ? <span className="dlc-tag">{e.reason}</span> : null}
                <span>{vdlFmtBytes(e.size) || '—'}</span>
                <span className="dlc-when">{vdlFmtAge(e.age_seconds, t)}</span>
              </div>
              <div className="dlc-acts">
                <DlButton
                  primary
                  title={
                    e.is_folder
                      ? t('downloads.vdlReview.restoreFolderTitle', {
                          defaultValue: 'Put this folder back',
                        })
                      : t('downloads.vdlReview.restoreFileTitle', {
                          defaultValue: 'Put this file back',
                        })
                  }
                  onClick={() => onRestore(e.trash_dir, e.name)}
                >
                  {t('downloads.vdlReview.restore', { defaultValue: 'Restore' })}
                </DlButton>
                <DlMore
                  items={[
                    {
                      key: 'purge',
                      label: t('downloads.vdlReview.deleteForever', {
                        defaultValue: 'Delete forever',
                      }),
                      danger: true,
                      onSelect: () => onPurge(e.trash_dir, e.name),
                    },
                  ]}
                />
              </div>
            </div>
          ))}
        </div>
      )}
    </>
  );
}

const BlockIcon = (
  <svg
    width="18"
    height="18"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    aria-hidden="true"
  >
    <circle cx="12" cy="12" r="9" />
    <line x1="5.6" y1="5.6" x2="18.4" y2="18.4" />
  </svg>
);
const UploaderBlockIcon = (
  <svg
    width="18"
    height="18"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="2"
    aria-hidden="true"
  >
    <circle cx="12" cy="8" r="4" />
    <path d="M4 21c1-4 4.5-6 8-6s7 2 8 6" />
    <line x1="3" y1="3" x2="21" y2="21" />
  </svg>
);

function BlocklistRows({
  blocklist,
  onUnblock,
}: {
  blocklist: VdlBlockEntry[];
  onUnblock: (id: number | string) => void;
}) {
  const { t } = useTranslation();
  return (
    <>
      <p className="dlc-explain">
        <b>
          {t('downloads.vdlReview.blocklistIntroBold', {
            defaultValue: 'Releases and uploaders the search will never pick again.',
          })}
        </b>{' '}
        {t('downloads.vdlReview.blocklistIntroRest', {
          defaultValue: 'Unblock one to make it eligible.',
        })}
      </p>
      {blocklist.length === 0 ? (
        <div className="dlc-empty-line">
          {t('downloads.vdlReview.blocklistEmpty', { defaultValue: 'Nothing blocked.' })}
        </div>
      ) : (
        <div className="dlc-list">
          {blocklist.map((b) => {
            const what = vdlBlockWhat(b, t);
            const sxe = vdlBlockSxe(b);
            const uploader = !b.filename;
            return (
              <div className="dlc-row dlc-row-failed" key={b.id}>
                <DlGlyph tone="bad">{uploader ? UploaderBlockIcon : BlockIcon}</DlGlyph>
                <div className="dlc-main">
                  <div className={`dlc-title${uploader ? '' : ' dlc-mono dlc-title-mono'}`}>
                    {what}
                    {sxe ? ` ${sxe}` : ''}
                  </div>
                  <div className="dlc-sub">
                    {[
                      b.title,
                      uploader
                        ? t('downloads.vdlReview.uploaderSkipped', {
                            defaultValue: 'every file from this uploader is skipped',
                          })
                        : b.username,
                      b.reason,
                    ]
                      .filter(Boolean)
                      .join(' · ')}
                  </div>
                </div>
                <div className="dlc-meta">
                  <span
                    className={`dlc-tag${uploader ? ' dlc-tag-bad' : ''}`}
                    title={
                      uploader
                        ? t('downloads.vdlReview.uploaderSkippedTitle', {
                            defaultValue: 'Every file from this uploader is skipped',
                          })
                        : t('downloads.vdlReview.releaseTagTitle', {
                            defaultValue: 'This exact release',
                          })
                    }
                  >
                    {uploader
                      ? t('downloads.vdlReview.uploaderTag', { defaultValue: 'Whole uploader' })
                      : t('downloads.vdlReview.releaseTag', { defaultValue: 'Release' })}
                  </span>
                </div>
                <div className="dlc-acts">
                  <DlButton
                    title={t('downloads.vdlReview.allowAgainTitle', {
                      defaultValue: 'Allow this release again',
                    })}
                    onClick={() => onUnblock(b.id)}
                  >
                    {t('downloads.vdlReview.unblock', { defaultValue: 'Unblock' })}
                  </DlButton>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </>
  );
}

export function VdlReviewPane({
  review,
  onChanged,
}: {
  review: VdlReviewController;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [sub, setSubState] = useState<VdlReviewSub>(vdlReviewSubStore.sub);
  const setSub = useCallback((s: VdlReviewSub) => {
    vdlReviewSubStore.sub = s;
    setSubState(s);
  }, []);
  const binN = review.bin?.items.length ?? 0;

  const onRestore = async (trashDir: string | null | undefined, name: string) => {
    const r = await restoreVideoRecycleEntry(trashDir, name);
    const ok = Boolean(r && (r.success ?? r.ok));
    const dest =
      typeof r?.restored_to === 'string'
        ? r.restored_to
        : t('downloads.vdlReview.restoreDestLibrary', { defaultValue: 'library' });
    toast(
      ok
        ? t('downloads.vdlReview.restoredTo', { defaultValue: 'Restored to {{dest}}', dest })
        : String(
            r?.error || t('downloads.vdlReview.restoreFailed', { defaultValue: 'Restore failed' }),
          ),
      ok ? 'success' : 'error',
    );
    onChanged();
  };

  const onPurge = async (trashDir: string | null | undefined, name: string) => {
    const go = await confirmed({
      title: t('downloads.vdlReview.deletePermanentlyTitle', {
        defaultValue: 'Delete permanently',
      }),
      message: t('downloads.vdlReview.deletePermanentlyMessage', {
        defaultValue: 'Delete "{{name}}" from the bin for good?',
        name,
      }),
      confirmText: t('common.action.delete', { defaultValue: 'Delete' }),
    });
    if (!go) return;
    const r = await purgeVideoRecycleEntry(trashDir, name);
    const ok = Boolean(r && (r.success ?? r.ok));
    toast(
      ok
        ? t('downloads.vdlReview.deleted', { defaultValue: 'Deleted' })
        : String(
            r?.error || t('downloads.vdlReview.deleteFailed', { defaultValue: 'Delete failed' }),
          ),
      ok ? 'info' : 'error',
    );
    onChanged();
  };

  const onRestoreAll = async () => {
    const r = await restoreAllVideoRecycle();
    const n = Number(r?.restored ?? 0);
    const failed = Number(r?.failed ?? 0);
    const failedPart = failed
      ? t('downloads.vdlReview.restoredFailedPart', {
          count: failed,
          defaultValue_one: ', {{count}} failed',
          defaultValue_other: ', {{count}} failed',
        })
      : '';
    toast(
      r
        ? `${t('downloads.vdlReview.restoredFiles', {
            count: n,
            defaultValue_one: 'Restored {{count}} file',
            defaultValue_other: 'Restored {{count}} files',
          })}${failedPart}`
        : t('downloads.vdlReview.restoreFailed', { defaultValue: 'Restore failed' }),
      'success',
    );
    onChanged();
  };

  const onEmpty = async () => {
    const go = await confirmed({
      title: t('downloads.vdlReview.emptyBinTitle', { defaultValue: 'Empty bin' }),
      message: t('downloads.vdlReview.emptyBinMessage', {
        defaultValue: 'Permanently delete everything in the recycle bin?',
      }),
      confirmText: t('downloads.vdlReview.emptyBinTitle', { defaultValue: 'Empty bin' }),
    });
    if (!go) return;
    const r = await emptyVideoRecycle();
    toast(
      r
        ? t('downloads.vdlReview.deletedFiles', {
            count: Number(r.purged ?? 0),
            defaultValue_one: 'Deleted {{count}} file',
            defaultValue_other: 'Deleted {{count}} files',
          })
        : t('downloads.vdlReview.failedShort', { defaultValue: 'Failed' }),
      'info',
    );
    onChanged();
  };

  const onUnblock = async (id: number | string) => {
    await unblockVideoRelease(id);
    onChanged();
  };

  const onClearBlocklist = async () => {
    const go = await confirmed({
      title: t('downloads.vdlReview.clearBlocklistTitle', { defaultValue: 'Clear blocklist' }),
      message: t('downloads.vdlReview.clearBlocklistMessage', {
        defaultValue: 'Every blocked release becomes pickable again. Clear it?',
      }),
      confirmText: t('downloads.vdlReview.clearConfirm', { defaultValue: 'Clear' }),
    });
    if (!go) return;
    await clearVideoBlocklist();
    onChanged();
  };

  const binMenu =
    sub === 'recycle' && binN > 0
      ? [
          {
            key: 'restore',
            label: t('downloads.vdlReview.restoreAllLabel', {
              defaultValue: 'Restore all ({{n}})',
              n: binN,
            }),
            onSelect: () => void onRestoreAll(),
          },
          {
            key: 'empty',
            label: t('downloads.vdlReview.emptyBinTitle', { defaultValue: 'Empty bin' }),
            danger: true,
            onSelect: () => void onEmpty(),
          },
        ]
      : sub === 'blocklist' && review.blocklist.length > 0
        ? [
            {
              key: 'clear',
              label: t('downloads.vdlReview.clearBlocklistTitle', {
                defaultValue: 'Clear blocklist',
              }),
              danger: true,
              onSelect: () => void onClearBlocklist(),
            },
          ]
        : [];

  return (
    <div data-vdl-pane="review" className="dlc-stack">
      <div className="dlc-subbar">
        <DlSegmented
          label={t('downloads.vdlReview.reviewLabel', { defaultValue: 'Review' })}
          value={sub}
          onChange={(v) => setSub(v as VdlReviewSub)}
          segments={[
            {
              value: 'recycle',
              label: t('downloads.vdlReview.tabRecycleBin', { defaultValue: 'Recycle bin' }),
              count: binN,
            },
            {
              value: 'blocklist',
              label: t('downloads.vdlReview.tabBlocklist', { defaultValue: 'Blocklist' }),
              count: review.blocklist.length,
            },
          ]}
        />
        <div className="dlc-subbar-side">
          <span className="dlh-more">
            <DlMore
              items={binMenu}
              label={t('downloads.vdlReview.reviewActionsLabel', {
                defaultValue: 'Review actions',
              })}
            />
          </span>
        </div>
      </div>

      {review.binError && sub === 'recycle' ? (
        <div className="dlc-empty-line dlc-empty-error" role="alert">
          {review.binError}{' '}
          <button type="button" className="dlc-btn" onClick={() => void review.loadReview()}>
            {t('downloads.vdlReview.tryAgain', { defaultValue: 'Try again' })}
          </button>
        </div>
      ) : null}

      {sub === 'recycle' ? (
        review.bin ? (
          <RecycleRows
            bin={review.bin}
            onRestore={(trashDir, name) => void onRestore(trashDir, name)}
            onPurge={(trashDir, name) => void onPurge(trashDir, name)}
          />
        ) : review.binError ? null : (
          <div className="dlc-loading">
            {t('downloads.vdlReview.loading', { defaultValue: 'Loading…' })}
          </div>
        )
      ) : (
        <BlocklistRows blocklist={review.blocklist} onUnblock={(id) => void onUnblock(id)} />
      )}
    </div>
  );
}
