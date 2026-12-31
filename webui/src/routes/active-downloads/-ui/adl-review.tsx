/**
 * The music Review view: Unverified, Quarantine and Deleted, on the same row
 * grammar as Downloads (dl-parts). One clear action per row, everything else
 * behind ⋯, and a sheet that says why the file is here.
 */

import type { TFunction } from 'i18next';

import { useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { AdlDeletedEntry, AdlDownload, AdlQuarantineEntry, AdlSubView } from '../-adl.types';
import type { QuarantineGroup } from '../-adl.use-verification';
import type { DlFact } from './dl-parts';

import {
  formatBytes,
  type QuarantineKind,
  quarantineSourceLabel,
  triggerTag,
} from '../-adl.helpers';
import { formatTag, isHighQuality, musicJourney, parseStamp, relTime } from '../-dl.format';
import {
  DlAvatar,
  DlButton,
  DlFileBadge,
  DlIcon,
  DlLead,
  DlMore,
  DlSegmented,
  DlSelectionBar,
  DlSheet,
  fileExt,
} from './dl-parts';

export interface ReviewActionHandlers {
  onPlay: () => void | Promise<void>;
  onCompare: (setBusy: (busy: boolean) => void) => void;
  onAudit: () => void;
  /** Approve, or Recover for a legacy quarantine sidecar. */
  onApprove: () => void | Promise<void>;
  onDelete: () => void;
  /** reject it and search for the song that was asked for. unverified rows only. */
  onWrongSong?: () => void;
}

const CheckIcon = (
  <svg
    width="11"
    height="11"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="3.5"
    aria-hidden="true"
  >
    <polyline points="20 6 9 17 4 12" />
  </svg>
);

/** The select box that sits on a row's art corner. */
function SelectBox({ selected, onSelect }: { selected: boolean; onSelect: () => void }) {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      role="checkbox"
      aria-checked={selected}
      aria-label={
        selected
          ? t('downloads.review.deselect', { defaultValue: 'Deselect' })
          : t('downloads.review.select', { defaultValue: 'Select' })
      }
      className={`dlc-check${selected ? ' dlc-check-on' : ''}`}
      title={t('downloads.review.selectTitle', {
        defaultValue: 'Select for bulk approve or delete',
      })}
      onClick={(e) => {
        e.stopPropagation();
        onSelect();
      }}
    >
      {selected ? CheckIcon : null}
    </button>
  );
}

/**
 * Compare runs a server-side search that can take seconds, so the action owns
 * a busy flag. without it the button looks dead and gets clicked again.
 */
function useCompare(handlers: ReviewActionHandlers | null) {
  const [busy, setBusy] = useState(false);
  return {
    busy,
    run: () => {
      if (!handlers || busy) return;
      handlers.onCompare(setBusy);
    },
  };
}

/**
 * One button's work: busy until it settles, and a click meanwhile does nothing.
 * On a small machine an approve takes seconds, and a button that shows nothing
 * gets clicked again (#3182).
 */
function useWork(work?: () => void | Promise<void>) {
  const [busy, setBusy] = useState(false);
  const running = useRef(false);
  return {
    busy,
    run: () => {
      if (!work || running.current) return;
      running.current = true;
      setBusy(true);
      void Promise.resolve(work()).finally(() => {
        running.current = false;
        setBusy(false);
      });
    },
  };
}

/** Asked for vs got, with the difference lit. Null when there's nothing to compare. */
/** 784.0 -> "13:04" */
function clock(seconds?: number | null): string {
  if (!seconds || seconds <= 0) return '';
  const s = Math.round(seconds);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

// past this many seconds apart, two lengths are a different cut, not rounding
const LENGTH_SLACK_S = 15;

function AskedVsGot({
  asked,
  got,
}: {
  asked: { title?: string; artist?: string; length?: number | null };
  got: { title?: string; artist?: string; length?: number | null };
}) {
  const { t } = useTranslation();
  // nothing to put beside the ask (an old row, or a source that sent no title)
  if (!asked.title || !(got.title || got.artist)) return null;
  const diff = (a?: string, b?: string) =>
    Boolean(a && b && a.trim().toLowerCase() !== b.trim().toLowerCase());
  const lengths = Boolean(asked.length && got.length);
  const lengthOff =
    lengths && Math.abs((asked.length as number) - (got.length as number)) > LENGTH_SLACK_S;
  return (
    <div className="dlc-compare">
      <span />
      <span className="dlc-compare-h">
        {t('downloads.review.compare.askedFor', { defaultValue: 'Asked for' })}
      </span>
      <span className="dlc-compare-h">
        {t('downloads.review.compare.got', { defaultValue: 'Got' })}
      </span>
      <span className="dlc-compare-k">
        {t('downloads.review.compare.title', { defaultValue: 'Title' })}
      </span>
      <span>{asked.title}</span>
      <span className={diff(asked.title, got.title) ? 'dlc-compare-diff' : undefined}>
        {got.title || '—'}
      </span>
      {asked.artist ? (
        <>
          <span className="dlc-compare-k">
            {t('downloads.review.compare.artist', { defaultValue: 'Artist' })}
          </span>
          <span>{asked.artist}</span>
          <span className={diff(asked.artist, got.artist) ? 'dlc-compare-diff' : undefined}>
            {got.artist || '—'}
          </span>
        </>
      ) : null}
      {lengths ? (
        <>
          <span className="dlc-compare-k">
            {t('downloads.review.compare.length', { defaultValue: 'Length' })}
          </span>
          <span>{clock(asked.length)}</span>
          <span className={lengthOff ? 'dlc-compare-diff' : undefined}>{clock(got.length)}</span>
        </>
      ) : null}
    </div>
  );
}

// ── Unverified ────────────────────────────────────────────────────────────

/** the reason tag on an unverified row. */
function unverifiedTag(
  dl: AdlDownload,
  t: TFunction,
): { text: string; tone: 'warn' | 'info'; title: string } | null {
  if (dl.verification_status === 'force_imported') {
    return {
      text: t('downloads.review.tag.forceImported', { defaultValue: 'Force-imported' }),
      tone: 'info',
      title: t('downloads.review.tag.forceImportedTitle', {
        defaultValue: 'Kept as the best available copy after the retry budget ran out',
      }),
    };
  }
  if (dl.verification_status === 'unverified') {
    return {
      text: t('downloads.review.tag.notConfirmed', { defaultValue: 'Not confirmed' }),
      tone: 'warn',
      title: t('downloads.review.tag.notConfirmedTitle', {
        defaultValue:
          "AcoustID couldn't confirm it (ambiguous, cross-script, or no fingerprint match)",
      }),
    };
  }
  return null;
}

export function AdlUnverifiedRow({
  dl,
  open,
  onToggle,
  handlers,
  selected,
  onSelect,
}: {
  dl: AdlDownload;
  open: boolean;
  onToggle: () => void;
  handlers: ReviewActionHandlers | null;
  /** Multi-select for partial bulk approve/delete; absent = display-only row. */
  selected?: boolean;
  onSelect?: () => void;
}) {
  const { t } = useTranslation();
  const compare = useCompare(handlers);
  const play = useWork(handlers?.onPlay);
  const approve = useWork(handlers?.onApprove);
  const playLabel = play.busy
    ? t('downloads.review.loadingFile', { defaultValue: 'Loading…' })
    : t('downloads.review.playMyCopy', { defaultValue: 'Play my copy' });
  const approveLabel = approve.busy
    ? t('downloads.review.approving', { defaultValue: 'Approving…' })
    : t('downloads.review.approve', { defaultValue: 'Approve' });
  const tag = unverifiedTag(dl, t);
  const quality = formatTag(dl.quality);
  const when = relTime(parseStamp(dl.created_at ?? null), Date.now());
  const who = [dl.artist, dl.album].filter(Boolean).join(' · ');
  const source = dl.download_source || dl.batch_source || dl.batch_name || '';

  const menu = handlers
    ? [
        {
          key: 'play',
          label: playLabel,
          disabled: play.busy,
          onSelect: play.run,
        },
        {
          key: 'compare',
          label: compare.busy
            ? t('downloads.review.findingStream', { defaultValue: 'Finding a stream…' })
            : t('downloads.review.compareStream', { defaultValue: 'Compare with a stream' }),
          disabled: compare.busy,
          onSelect: compare.run,
        },
        {
          key: 'audit',
          label: t('downloads.review.downloadDetails', { defaultValue: 'Download details' }),
          onSelect: handlers.onAudit,
        },
        ...(handlers.onWrongSong
          ? [
              {
                key: 'wrong',
                label: t('downloads.review.wrongSongEllipsis', { defaultValue: 'Wrong song…' }),
                onSelect: handlers.onWrongSong,
              },
            ]
          : []),
        {
          key: 'delete',
          label: t('downloads.review.deleteFile', { defaultValue: 'Delete file' }),
          danger: true,
          onSelect: handlers.onDelete,
        },
      ]
    : [];

  const facts: DlFact[] = [
    [t('downloads.review.fact.source', { defaultValue: 'Source' }), source],
    [t('downloads.review.fact.quality', { defaultValue: 'Quality' }), quality],
    ['AcoustID', dl.acoustid_result || ''],
    [
      t('downloads.review.fact.file', { defaultValue: 'File' }),
      dl.file_path || '',
      { mono: true, copy: dl.file_path || undefined },
    ],
  ];

  return (
    <>
      <div
        className={`dlc-row dlc-row-completed${open ? ' dlc-row-open' : ''}${selected ? ' dlc-row-sel' : ''}`}
        data-task-id={dl.task_id || ''}
        role="button"
        tabIndex={0}
        aria-expanded={open}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onToggle();
          }
        }}
      >
        <div className="dlc-lead-wrap">
          <DlLead
            art={dl.artwork}
            avatar={dl.artist_image}
            busy={play.busy}
            onPlay={handlers ? play.run : undefined}
            fallback={(dl.title || '?').charAt(0).toUpperCase()}
          />
          {onSelect ? <SelectBox selected={Boolean(selected)} onSelect={onSelect} /> : null}
        </div>
        <div className="dlc-main">
          <div className="dlc-title">
            {dl.title || t('downloads.review.unknownTrack', { defaultValue: 'Unknown Track' })}
          </div>
          {who ? (
            <div className="dlc-sub">
              <DlAvatar src={dl.artist_image} />
              {who}
            </div>
          ) : null}
        </div>
        <div className="dlc-meta">
          {tag ? (
            <span className={`dlc-tag dlc-tag-${tag.tone}`} title={tag.title}>
              {tag.text}
            </span>
          ) : null}
          {quality ? (
            <span className={`dlc-tag${isHighQuality(quality) ? ' dlc-tag-hq' : ''}`}>
              {quality}
            </span>
          ) : null}
          {when ? <span className="dlc-when">{when}</span> : null}
        </div>
        <div className="dlc-acts">
          {/* no history id means no endpoint to act on: the row is display-only */}
          {handlers ? (
            <>
              <DlButton primary disabled={approve.busy} onClick={approve.run}>
                {approveLabel}
              </DlButton>
              <DlMore items={menu} />
            </>
          ) : null}
        </div>
      </div>
      {open ? (
        <DlSheet
          stepsTitle={t('downloads.review.whyHere', { defaultValue: "Why it's here" })}
          steps={musicJourney(dl, null, Date.now())}
          factsTitle={t('downloads.review.askedVsGot', { defaultValue: 'Asked for vs got' })}
          facts={facts}
          aside={
            <AskedVsGot
              asked={{
                title: dl.expected_title || dl.title,
                artist: dl.expected_artist || dl.artist,
              }}
              got={{ title: dl.got_title, artist: dl.got_artist }}
            />
          }
          actions={
            handlers ? (
              <>
                <DlButton primary disabled={approve.busy} onClick={approve.run}>
                  {approveLabel}
                </DlButton>
                <DlButton icon={DlIcon.play} disabled={play.busy} onClick={play.run}>
                  {playLabel}
                </DlButton>
                <DlButton disabled={compare.busy} onClick={compare.run}>
                  {compare.busy
                    ? t('downloads.review.findingStream', { defaultValue: 'Finding a stream…' })
                    : t('downloads.review.compareStream', {
                        defaultValue: 'Compare with a stream',
                      })}
                </DlButton>
                <DlButton onClick={handlers.onAudit}>
                  {t('downloads.review.downloadDetails', { defaultValue: 'Download details' })}
                </DlButton>
                <span className="dlc-spacer" />
                {handlers.onWrongSong ? (
                  <DlButton onClick={handlers.onWrongSong}>
                    {t('downloads.review.wrongSong', { defaultValue: 'Wrong song' })}
                  </DlButton>
                ) : null}
                <DlButton danger onClick={handlers.onDelete}>
                  {t('downloads.review.deleteFile', { defaultValue: 'Delete file' })}
                </DlButton>
              </>
            ) : null
          }
        />
      ) : null}
    </>
  );
}

// ── Quarantine ────────────────────────────────────────────────────────────

/** The library copy's verification state as a word; the server sends a code. */
function verifyWord(status: string, t: TFunction): string {
  switch (status) {
    case 'verified':
      return t('downloads.review.verifyWordVerified', { defaultValue: 'verified' });
    case 'human_verified':
      return t('downloads.review.verifyWordHumanVerified', { defaultValue: 'human verified' });
    case 'id_matched':
      return t('downloads.review.verifyWordIdMatched', { defaultValue: 'id matched' });
    case 'unverified':
      return t('downloads.review.verifyWordUnverified', { defaultValue: 'unverified' });
    case 'force_imported':
      return t('downloads.review.verifyWordForceImported', { defaultValue: 'force imported' });
    case 'unknown':
      return t('downloads.review.verifyWordUnknown', { defaultValue: 'unknown' });
    default:
      return status.replaceAll('_', ' ');
  }
}

function libraryLine(entry: AdlQuarantineEntry, t: TFunction = i18nT): string {
  const m = entry.library_match;
  return [
    m?.album,
    m?.quality,
    m?.verification_status ? verifyWord(m.verification_status, t) : null,
  ]
    .filter(Boolean)
    .join(' · ');
}

function albumOrigin(entry: AdlQuarantineEntry, t: TFunction): string {
  const source = entry.album_extra?.download_source.toLowerCase();
  const origin =
    source === 'usenet'
      ? t('downloads.review.albumOriginUsenet', {
          defaultValue: 'An extra track from a Usenet album import',
        })
      : source === 'torrent'
        ? t('downloads.review.albumOriginTorrent', {
            defaultValue: 'An extra track from a torrent album import',
          })
        : t('downloads.review.albumOrigin', {
            defaultValue: 'An extra track from an album import',
          });
  return [origin, entry.album_extra?.album].filter(Boolean).join(' · ');
}

/** quarantine stamps are local isoformat; Date.parse reads a naive one as local. */
function quarantineTime(entry: AdlQuarantineEntry): string {
  const ms = entry.timestamp ? Date.parse(entry.timestamp) : NaN;
  return Number.isFinite(ms) ? relTime(ms, Date.now()) : '';
}

export function AdlQuarantineRow({
  entry,
  open,
  onToggle,
  handlers,
  inGroup,
}: {
  entry: AdlQuarantineEntry;
  open: boolean;
  onToggle: () => void;
  handlers: ReviewActionHandlers;
  /** one of several attempts under a group header: the header already names the track. */
  inGroup?: boolean;
}) {
  const { t } = useTranslation();
  const compare = useCompare(handlers);
  const play = useWork(handlers.onPlay);
  const approve = useWork(handlers.onApprove);
  const owned = entry.library_status === 'present';
  const legacy = !entry.has_full_context;
  const fileName =
    entry.original_filename ||
    entry.filename ||
    t('downloads.review.unknownFile', { defaultValue: 'Unknown file' });
  const title = inGroup ? fileName : entry.expected_track || fileName;
  const source = quarantineSourceLabel(entry);
  const uploader =
    entry.source_username && source === 'Soulseek'
      ? t('downloads.review.fromUploader', {
          defaultValue: 'from {{user}}',
          user: entry.source_username,
        })
      : '';
  const sub = inGroup
    ? [source, uploader].filter(Boolean).join(' · ')
    : [entry.expected_artist, source, uploader].filter(Boolean).join(' · ');
  const quality = formatTag(entry.quality);
  const when = quarantineTime(entry);
  const approving = !approve.busy
    ? ''
    : legacy
      ? t('downloads.review.recovering', { defaultValue: 'Recovering…' })
      : t('downloads.review.approving', { defaultValue: 'Approving…' });
  const approveLabel =
    approving ||
    (legacy
      ? t('downloads.review.recover', { defaultValue: 'Recover' })
      : t('downloads.review.approve', { defaultValue: 'Approve' }));
  const approveAnyway =
    approving ||
    (legacy
      ? t('downloads.review.recoverAnyway', { defaultValue: 'Recover anyway' })
      : t('downloads.review.approveAnyway', { defaultValue: 'Approve anyway' }));
  const playLabel = play.busy
    ? t('downloads.review.loadingFile', { defaultValue: 'Loading…' })
    : t('downloads.review.playIt', { defaultValue: 'Play it' });
  const approveTitle = legacy
    ? t('downloads.review.recoverTitle', {
        defaultValue:
          'Recover to Staging for a manual import (an older entry without its import context)',
      })
    : t('downloads.review.approveTitle', {
        defaultValue: 'Import this exact file into the library, marked human-verified',
      });

  // the track is already in the library: this copy is a spare, so Delete leads
  const primary = owned ? (
    // never the green of Approve: it sits in the same place on the next row (#3105)
    <DlButton danger onClick={handlers.onDelete}>
      {t('common.action.delete', { defaultValue: 'Delete' })}
    </DlButton>
  ) : (
    <DlButton primary title={approveTitle} disabled={approve.busy} onClick={approve.run}>
      {approveLabel}
    </DlButton>
  );
  const menu = [
    {
      key: 'play',
      label: playLabel,
      disabled: play.busy,
      onSelect: play.run,
    },
    {
      key: 'compare',
      label: compare.busy
        ? t('downloads.review.findingStream', { defaultValue: 'Finding a stream…' })
        : t('downloads.review.compareStream', { defaultValue: 'Compare with a stream' }),
      disabled: compare.busy,
      onSelect: compare.run,
    },
    {
      key: 'audit',
      label: t('downloads.review.downloadDetails', { defaultValue: 'Download details' }),
      onSelect: handlers.onAudit,
    },
    owned
      ? {
          key: 'approve',
          label: approveAnyway,
          title: approveTitle,
          disabled: approve.busy,
          onSelect: approve.run,
        }
      : {
          key: 'delete',
          label: t('downloads.review.deleteFile', { defaultValue: 'Delete file' }),
          danger: true,
          onSelect: handlers.onDelete,
        },
  ];

  const facts: DlFact[] = [
    [
      t('downloads.review.fact.uploader', { defaultValue: 'Uploader' }),
      entry.source_username || '',
    ],
    [
      t('downloads.review.fact.originalFile', { defaultValue: 'Original file' }),
      entry.source_filename || entry.original_filename || '',
      { mono: true },
    ],
    [t('downloads.review.fact.quality', { defaultValue: 'Quality' }), quality],
    [
      t('downloads.review.fact.library', { defaultValue: 'Library' }),
      owned
        ? libraryLine(entry) ||
          t('downloads.review.libraryAlready', { defaultValue: 'Already in your library' })
        : entry.library_status === 'missing'
          ? t('downloads.review.libraryMissing', { defaultValue: 'No copy in your library' })
          : entry.library_status === 'unknown'
            ? t('downloads.review.libraryUnavailable', {
                defaultValue: 'Library check unavailable',
              })
            : '',
    ],
    [
      t('downloads.review.fact.origin', { defaultValue: 'Origin' }),
      entry.album_extra ? albumOrigin(entry, t) : '',
    ],
    [
      t('downloads.review.fact.size', { defaultValue: 'Size' }),
      entry.size_bytes ? formatBytes(entry.size_bytes) : '',
    ],
  ];

  return (
    <>
      <div
        className={`dlc-row dlc-row-failed${open ? ' dlc-row-open' : ''}${inGroup ? ' dlc-row-compact' : ''}`}
        data-quarantine-id={entry.id}
        role="button"
        tabIndex={0}
        aria-expanded={open}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onToggle();
          }
        }}
      >
        <div className="dlc-lead-wrap">
          {entry.thumb_url && !inGroup ? (
            <DlLead art={entry.thumb_url} busy={play.busy} onPlay={play.run} />
          ) : (
            <DlFileBadge
              ext={fileExt(entry.original_filename, entry.filename, entry.source_filename)}
            />
          )}
        </div>
        <div className="dlc-main">
          <div className="dlc-title">
            {title}
            {owned && !inGroup ? (
              <span
                className="dlc-owned"
                title={
                  libraryLine(entry) ||
                  t('downloads.review.libraryAlready', { defaultValue: 'Already in your library' })
                }
              >
                {DlIcon.check}
                {t('downloads.review.inLibrary', { defaultValue: 'In your library' })}
              </span>
            ) : null}
          </div>
          {sub ? <div className="dlc-sub">{sub}</div> : null}
        </div>
        <div className="dlc-meta">
          {entry.album_extra ? (
            <span className="dlc-tag" title={albumOrigin(entry, t)}>
              {t('downloads.review.albumExtra', { defaultValue: 'Album extra' })}
            </span>
          ) : null}
          <span className="dlc-tag dlc-tag-bad" title={entry.reason || ''}>
            {triggerTag(entry.trigger)}
          </span>
          {quality ? <span className="dlc-tag">{quality}</span> : null}
          {when ? <span className="dlc-when">{when}</span> : null}
        </div>
        <div className="dlc-acts">
          {primary}
          <DlMore items={menu} />
        </div>
      </div>
      {open ? (
        <DlSheet
          stepsTitle={t('downloads.review.whyHere', { defaultValue: "Why it's here" })}
          steps={[
            {
              key: 'download',
              state: 'done',
              title: source
                ? t('downloads.review.downloadedFrom', {
                    defaultValue: 'Downloaded from {{from}}',
                    from:
                      source === 'Soulseek' && entry.source_username
                        ? entry.source_username
                        : source,
                  })
                : t('downloads.review.downloaded', { defaultValue: 'Downloaded' }),
              detail: entry.source_filename || entry.original_filename || undefined,
            },
            {
              key: 'check',
              state: 'fail',
              title: triggerTag(entry.trigger),
              detail:
                entry.reason ||
                t('downloads.review.failedChecks', {
                  defaultValue: 'It failed its checks, so it was never imported.',
                }),
              time: when,
            },
          ]}
          factsTitle={t('downloads.review.details', { defaultValue: 'Details' })}
          facts={facts}
          aside={
            <>
              {owned ? (
                <div className="dlc-callout">
                  {DlIcon.check}
                  <div>
                    <b>
                      {t('downloads.review.haveIt', {
                        defaultValue: 'You already have this track.',
                      })}
                    </b>
                    <p>
                      {libraryLine(entry) ? `${libraryLine(entry)}. ` : ''}
                      {t('downloads.review.deleteSafe', {
                        defaultValue: 'Deleting this copy is safe.',
                      })}
                    </p>
                  </div>
                </div>
              ) : null}
              <AskedVsGot
                asked={{
                  title: entry.expected_track,
                  artist: entry.expected_artist,
                  length: entry.expected_length_s,
                }}
                // the file name, minus its extension and any leading track number
                got={{
                  title: (entry.original_filename || '')
                    .replace(/\.[a-z0-9]{2,5}$/i, '')
                    .replace(/^\d{1,3}[\s._-]+/, ''),
                  length: entry.actual_length_s,
                }}
              />
            </>
          }
          actions={
            <>
              {primary}
              <DlButton icon={DlIcon.play} disabled={play.busy} onClick={play.run}>
                {playLabel}
              </DlButton>
              <DlButton disabled={compare.busy} onClick={compare.run}>
                {compare.busy
                  ? t('downloads.review.findingStream', { defaultValue: 'Finding a stream…' })
                  : t('downloads.review.compareStream', { defaultValue: 'Compare with a stream' })}
              </DlButton>
              <DlButton onClick={handlers.onAudit}>
                {t('downloads.review.downloadDetails', { defaultValue: 'Download details' })}
              </DlButton>
              <span className="dlc-spacer" />
              {owned ? (
                <DlButton title={approveTitle} disabled={approve.busy} onClick={approve.run}>
                  {approveAnyway}
                </DlButton>
              ) : (
                <DlButton danger onClick={handlers.onDelete}>
                  {t('downloads.review.deleteFile', { defaultValue: 'Delete file' })}
                </DlButton>
              )}
            </>
          }
        />
      ) : null}
    </>
  );
}

/**
 * Quarantine rows. A track that several downloads tried to be gets one
 * header (the track, how many attempts, why they failed, delete them all)
 * with its attempts folded under it, so six rejected candidates take one line.
 */
export function AdlQuarantineList({
  groups,
  partial,
  openDetails,
  openGroups,
  onToggleDetails,
  onToggleGroup,
  handlersFor,
  onDeleteGroup,
}: {
  groups: QuarantineGroup[];
  /** True when more pages are not loaded yet, so group counts are page-local. */
  partial?: boolean;
  openDetails: ReadonlySet<string>;
  openGroups: ReadonlySet<string>;
  onToggleDetails: (id: string) => void;
  onToggleGroup: (key: string) => void;
  handlersFor: (entry: AdlQuarantineEntry) => ReviewActionHandlers;
  /** Delete a whole group of candidates at once; absent = per-row deletes only. */
  onDeleteGroup?: (entry: AdlQuarantineEntry, count: number | null) => void;
}) {
  const { t } = useTranslation();
  // with a group in the list every track leaves room for the fold arrow, so the
  // covers line up (#3105)
  const folds = groups.some((group) => group.members.length > 1);
  return (
    <div className={`dlc-list dlc-qlist${folds ? ' dlc-qlist-folds' : ''}`}>
      {groups.map((group) => {
        const [first, ...rest] = group.members;
        if (!first) return null;
        if (rest.length === 0) {
          return (
            <AdlQuarantineRow
              key={first.id}
              entry={first}
              open={openDetails.has(first.id)}
              onToggle={() => onToggleDetails(first.id)}
              handlers={handlersFor(first)}
            />
          );
        }
        const groupKey = group.key || first.id;
        const isOpen = openGroups.has(groupKey);
        const n = group.members.length;
        const owned = group.members.some((m) => m.library_status === 'present');
        const reasons = [...new Set(group.members.map((m) => triggerTag(m.trigger)))].join(', ');
        const attemptsText = partial
          ? t('downloads.review.attemptsPlus', {
              count: n,
              defaultValue_one: '{{count}}+ attempt',
              defaultValue_other: '{{count}}+ attempts',
            })
          : t('downloads.review.attempts', {
              count: n,
              defaultValue_one: '{{count}} attempt',
              defaultValue_other: '{{count}} attempts',
            });
        return (
          <div className="dlc-sub-group dlc-qgroup" key={groupKey}>
            <div
              className="dlc-qhead"
              role="button"
              tabIndex={0}
              aria-expanded={isOpen}
              data-group-key={groupKey}
              onClick={() => onToggleGroup(groupKey)}
              onKeyDown={(e) => {
                if (e.target !== e.currentTarget) return;
                if (e.key === 'Enter' || e.key === ' ') {
                  e.preventDefault();
                  onToggleGroup(groupKey);
                }
              }}
            >
              <span className="dlc-fold-chev" aria-hidden="true">
                {DlIcon.fold}
              </span>
              {first.thumb_url ? (
                <img className="dlc-art dlc-qhead-art" src={first.thumb_url} alt="" />
              ) : (
                <DlFileBadge ext={fileExt(first.original_filename, first.filename)} />
              )}
              <div className="dlc-main">
                <div className="dlc-title">
                  {first.expected_track ||
                    first.original_filename ||
                    t('downloads.review.unknownTrackLower', { defaultValue: 'Unknown track' })}
                  <span
                    className="dlc-attempts"
                    data-alt-count={n - 1}
                    title={
                      partial
                        ? t('downloads.review.triedToBePaged', {
                            count: n,
                            defaultValue_one:
                              'At least {{count}} download tried to be this track (the list is paged)',
                            defaultValue_other:
                              'At least {{count}} downloads tried to be this track (the list is paged)',
                          })
                        : t('downloads.review.triedToBe', {
                            count: n,
                            defaultValue_one: '{{count}} download tried to be this track',
                            defaultValue_other: '{{count}} downloads tried to be this track',
                          })
                    }
                  >
                    {attemptsText}
                  </span>
                  {owned ? (
                    <span className="dlc-owned">
                      {DlIcon.check}
                      {t('downloads.review.inLibrary', { defaultValue: 'In your library' })}
                    </span>
                  ) : null}
                </div>
                <div className="dlc-sub">
                  {[first.expected_artist, reasons].filter(Boolean).join(' · ')}
                </div>
              </div>
              <div className="dlc-acts">
                {onDeleteGroup ? (
                  <DlButton
                    data-group-key={groupKey}
                    title={
                      partial
                        ? t('downloads.review.deleteGroupPagedTitle', {
                            defaultValue:
                              'Delete every quarantined attempt at this track (the server finds the whole group, including ones not loaded yet)',
                          })
                        : t('downloads.review.deleteGroupTitle', {
                            count: n,
                            defaultValue_one:
                              'Delete all {{count}} quarantined attempt at this track',
                            defaultValue_other:
                              'Delete all {{count}} quarantined attempts at this track',
                          })
                    }
                    onClick={() => onDeleteGroup(first, partial ? null : n)}
                  >
                    {partial
                      ? t('downloads.review.deleteAllAttempts', {
                          defaultValue: 'Delete all attempts',
                        })
                      : t('downloads.review.deleteAllCount', {
                          count: n,
                          defaultValue_one: 'Delete all {{count}}',
                          defaultValue_other: 'Delete all {{count}}',
                        })}
                  </DlButton>
                ) : null}
              </div>
            </div>
            {isOpen
              ? group.members.map((entry) => (
                  <AdlQuarantineRow
                    key={entry.id}
                    entry={entry}
                    inGroup
                    open={openDetails.has(entry.id)}
                    onToggle={() => onToggleDetails(entry.id)}
                    handlers={handlersFor(entry)}
                  />
                ))
              : null}
          </div>
        );
      })}
    </div>
  );
}

/** "2 tracks · 7 files", or just "3 files" when every file is its own track. */
export function quarantineSummary(tracks: number, files: number): string {
  const f = i18nT('downloads.review.summaryFiles', {
    count: files,
    defaultValue_one: '{{count}} file',
    defaultValue_other: '{{count}} files',
  });
  if (tracks === files) return f;
  return `${i18nT('downloads.review.summaryTracks', {
    count: tracks,
    defaultValue_one: '{{count}} track',
    defaultValue_other: '{{count}} tracks',
  })} · ${f}`;
}

// ── the sub-switch + bulk actions ─────────────────────────────────────────

/**
 * The sub-view switch above the review list, with the whole-list actions in
 * its ⋯. checked rows get their own bar at the bottom (AdlReviewSelectionBar)
 * instead of these buttons changing their labels under you.
 */
export function AdlReviewBanner({
  subView,
  acoustidEnabled,
  unverifiedCount,
  quarantineCount,
  quarantineLoaded,
  quarantineTrackCount = null,
  quarantineKinds = [],
  deletedCount,
  onSubView,
  onApproveAll,
  onCleanOrphans,
  onDeleteAll,
  onQuarantineApproveAll,
  onQuarantineClearAll,
  onQuarantineDeleteKind,
  onRestoreAllDeleted,
  onEmptyDeleted,
}: {
  subView: AdlSubView;
  acoustidEnabled: boolean;
  unverifiedCount: number;
  quarantineCount: number;
  quarantineLoaded: boolean;
  /** distinct tracks behind the quarantined files, null until the list loads. */
  quarantineTrackCount?: number | null;
  /** the kinds the menu offers to delete at once; count null while the list is partial */
  quarantineKinds?: { kind: QuarantineKind; count: number | null }[];
  deletedCount: number | null;
  onSubView: (view: AdlSubView) => void;
  onApproveAll: () => void;
  onCleanOrphans: () => void;
  onDeleteAll: () => void;
  onQuarantineApproveAll: () => void;
  onQuarantineClearAll: () => void;
  onQuarantineDeleteKind?: (kind: QuarantineKind) => void;
  onRestoreAllDeleted: () => void;
  onEmptyDeleted: () => void;
}) {
  const { t } = useTranslation();
  // bulk actions only when the view has something to act on: a bulk button
  // over an empty list is a promise the click can't keep
  const menu =
    subView === 'deleted'
      ? (deletedCount ?? 0) > 0
        ? [
            {
              key: 'restore',
              label: t('downloads.review.restoreAllCount', {
                defaultValue: 'Restore all ({{number}})',
                number: deletedCount,
              }),
              onSelect: onRestoreAllDeleted,
            },
            {
              key: 'empty',
              label: t('downloads.review.emptyBin', { defaultValue: 'Empty bin' }),
              danger: true,
              onSelect: onEmptyDeleted,
            },
          ]
        : []
      : subView === 'quarantine'
        ? quarantineCount > 0
          ? [
              {
                key: 'approve',
                label: t('downloads.review.approveAllCount', {
                  defaultValue: 'Approve all ({{number}})',
                  number: quarantineCount,
                }),
                onSelect: onQuarantineApproveAll,
              },
              // one kind at a time, to sort the pile before going through the rest
              ...(onQuarantineDeleteKind ? quarantineKinds : []).map(({ kind, count }) => ({
                key: `delete-${kind.key}`,
                label:
                  count == null
                    ? t('downloads.review.deleteKind', {
                        defaultValue: 'Delete all {{label}}',
                        label: kind.label,
                      })
                    : t('downloads.review.deleteKindCount', {
                        defaultValue: 'Delete all {{label}} ({{number}})',
                        label: kind.label,
                        number: count,
                      }),
                danger: true,
                onSelect: () => onQuarantineDeleteKind?.(kind),
              })),
              {
                key: 'clear',
                label: t('downloads.review.deleteAll', { defaultValue: 'Delete all' }),
                danger: true,
                onSelect: onQuarantineClearAll,
              },
            ]
          : []
        : unverifiedCount > 0
          ? [
              {
                key: 'approve',
                label: t('downloads.review.approveAllCount', {
                  defaultValue: 'Approve all ({{number}})',
                  number: unverifiedCount,
                }),
                onSelect: onApproveAll,
              },
              {
                key: 'orphans',
                label: t('downloads.review.cleanOrphans', {
                  defaultValue: 'Clean orphaned entries',
                }),
                title: t('downloads.review.cleanOrphansTitle', {
                  defaultValue:
                    'Remove entries whose file no longer exists. Log rows only, never a file.',
                }),
                onSelect: onCleanOrphans,
              },
              {
                key: 'delete',
                label: t('downloads.review.deleteAll', { defaultValue: 'Delete all' }),
                danger: true,
                onSelect: onDeleteAll,
              },
            ]
          : [];

  return (
    <div className="dlc-subbar" id="verif-subview-banner">
      <DlSegmented
        label={t('downloads.review.queueLabel', { defaultValue: 'Review queue' })}
        value={subView}
        onChange={(v) => onSubView(v as AdlSubView)}
        segments={[
          // hidden entirely when no unverified queue can exist
          ...(acoustidEnabled
            ? [
                {
                  value: 'unverified',
                  label: t('downloads.review.segmentUnverified', { defaultValue: 'Unverified' }),
                  count: unverifiedCount,
                  title: t('downloads.review.segmentUnverifiedTitle', {
                    defaultValue: "Imported files AcoustID couldn't confirm",
                  }),
                },
              ]
            : []),
          {
            value: 'quarantine',
            label: t('downloads.review.segmentQuarantine', { defaultValue: 'Quarantine' }),
            // only once it's known, rather than showing 0
            count: quarantineLoaded ? quarantineCount : null,
            title: t('downloads.review.segmentQuarantineTitle', {
              defaultValue: 'Files that failed their checks and were never imported',
            }),
          },
          {
            value: 'deleted',
            label: t('downloads.review.segmentDeleted', { defaultValue: 'Deleted' }),
            count: deletedCount,
            title: t('downloads.review.segmentDeletedTitle', {
              defaultValue:
                'Files removed by repair tools and the duplicate cleaner, restorable until purged',
            }),
          },
        ]}
      />
      <div className="dlc-subbar-side">
        {/* the count is files, the list is tracks. say both so "7" over two
            rows isn't a puzzle */}
        {subView === 'quarantine' && quarantineTrackCount != null && quarantineCount > 0 ? (
          <span className="dlc-subbar-note">
            {quarantineSummary(quarantineTrackCount, quarantineCount)}
          </span>
        ) : null}
        <span className="dlh-more">
          <DlMore
            items={menu}
            label={t('downloads.review.reviewActions', { defaultValue: 'Review actions' })}
          />
        </span>
      </div>
    </div>
  );
}

/** Checked unverified rows: their actions float at the bottom of the list. */
export function AdlReviewSelectionBar({
  count,
  onApprove,
  onDelete,
  onClear,
}: {
  count: number;
  onApprove: () => void;
  onDelete: () => void;
  onClear: () => void;
}) {
  const { t } = useTranslation();
  return (
    <DlSelectionBar count={count} onClear={onClear}>
      <DlButton primary onClick={onApprove}>
        {t('downloads.review.selectionApprove', {
          defaultValue: 'Approve {{number}}',
          number: count,
        })}
      </DlButton>
      <DlButton danger onClick={onDelete}>
        {t('downloads.review.selectionDelete', {
          defaultValue: 'Delete {{number}}',
          number: count,
        })}
      </DlButton>
    </DlSelectionBar>
  );
}

function explainers(t: TFunction): Record<AdlSubView, [string, string]> {
  return {
    unverified: [
      t('downloads.review.explainerUnverifiedLead', {
        defaultValue: "Imported, but AcoustID couldn't confirm them.",
      }),
      t('downloads.review.explainerUnverifiedRest', {
        defaultValue:
          'Have a listen. Approve keeps the file and stops future scans asking. Delete removes the file.',
      }),
    ],
    quarantine: [
      t('downloads.review.explainerQuarantineLead', {
        defaultValue: 'These failed their checks and were never imported.',
      }),
      t('downloads.review.explainerQuarantineRest', {
        defaultValue:
          'Approve imports one as if it passed. Nothing is renamed. Delete removes the file for good.',
      }),
    ],
    deleted: [
      t('downloads.review.explainerDeletedLead', {
        defaultValue:
          'Removed by repair tools and the duplicate cleaner, hidden from your media server.',
      }),
      t('downloads.review.explainerDeletedRest', {
        defaultValue: 'Restore puts a file back exactly where it was.',
      }),
    ],
  };
}

/** One plain line saying what the current sub-view is. Always there, never a box to dismiss. */
export function AdlReviewExplainer({ subView }: { subView: AdlSubView }) {
  const { t } = useTranslation();
  const [lead, rest] = explainers(t)[subView];
  return (
    <p className="dlc-explain" data-subview={subView}>
      <b>{lead}</b> {rest}
    </p>
  );
}

// ── Deleted (the music recycle bin) ───────────────────────────────────────

export interface DeletedRowHandlers {
  onRestore: () => void;
  onPurge: () => void;
}

function deletedSource(source: string | null, t: TFunction): string | null {
  switch (source) {
    case 'repair':
      return t('downloads.review.deletedSourceRepair', { defaultValue: 'Repair tool' });
    case 'duplicate-cleaner':
      return t('downloads.review.deletedSourceDuplicateCleaner', {
        defaultValue: 'Duplicate cleaner',
      });
    // an album download that stalled and never reached the library. the
    // startup sweep used to delete these outright (#1210)
    case 'album_bundle_orphan':
      return t('downloads.review.deletedSourceAlbumBundleOrphan', {
        defaultValue: 'Stalled album download',
      });
    // corrupt file detector: kept until the re-download replaces it
    case 'corrupt_audio':
      return t('downloads.review.deletedSourceCorruptAudio', {
        defaultValue: 'Corrupt file (re-downloading)',
      });
    // a near-miss whose track downloaded after all, or an automatic upgrade
    // that kept the current file: cleared from Review on its own
    case 'near_miss':
      return t('downloads.review.deletedSourceNearMiss', {
        defaultValue: 'Near-miss, cleared from Review',
      });
    // taken out of the import folder by hand (#3184)
    case 'import_folder':
      return t('downloads.review.deletedSourceImportFolder', {
        defaultValue: 'Removed on the Import page',
      });
    // Review items past the "auto-reject after N days" setting
    case 'review_auto_reject':
      return t('downloads.review.deletedSourceReviewAutoReject', {
        defaultValue: 'Review item expired',
      });
    default:
      return null;
  }
}

export function AdlDeletedRow({
  entry,
  handlers,
}: {
  entry: AdlDeletedEntry;
  handlers: DeletedRowHandlers;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const source = deletedSource(entry.source, t);
  const ms = entry.deleted_at ? Date.parse(entry.deleted_at) : NaN;
  const ago = Number.isFinite(ms)
    ? relTime(ms, Date.now())
    : t('downloads.review.ageUnknown', { defaultValue: 'age unknown' });
  return (
    <div className="dlc-row dlc-row-completed" data-deleted-id={entry.id}>
      <DlFileBadge ext={fileExt(entry.name)} />
      <div className="dlc-main">
        <div className="dlc-title" title={entry.rel}>
          {entry.name}
        </div>
        <div
          className="dlc-sub dlc-mono"
          title={t('downloads.review.restoreToTitle', {
            defaultValue: 'will be restored to {{path}}',
            path: entry.original_path,
          })}
        >
          {entry.original_path}
        </div>
      </div>
      <div className="dlc-meta">
        {source ? <span className="dlc-tag">{source}</span> : null}
        <span title={t('downloads.review.fileSize', { defaultValue: 'File size' })}>
          {formatBytes(entry.size) || '—'}
        </span>
        <span
          className="dlc-when"
          title={
            entry.deleted_at ??
            t('downloads.review.deletedBeforeTracking', {
              defaultValue: 'deleted before tracking existed',
            })
          }
        >
          {ago}
        </span>
      </div>
      <div className="dlc-acts">
        <DlButton
          primary
          title={t('downloads.review.restoreTitle', {
            defaultValue: 'Put this file back where it was removed from',
          })}
          disabled={busy}
          onClick={() => {
            setBusy(true);
            handlers.onRestore();
          }}
        >
          {t('downloads.review.restore', { defaultValue: 'Restore' })}
        </DlButton>
        <DlMore
          items={[
            {
              key: 'purge',
              label: t('downloads.review.deleteForever', { defaultValue: 'Delete forever' }),
              danger: true,
              disabled: busy,
              onSelect: () => {
                setBusy(true);
                handlers.onPurge();
              },
            },
          ]}
        />
      </div>
    </div>
  );
}

function retentionChoices(t: TFunction): { value: number; label: string }[] {
  return [
    {
      value: 0,
      label: t('downloads.review.retentionForever', { defaultValue: 'Keep forever' }),
    },
    ...[7, 14, 30, 90].map((days) => ({
      value: days,
      label: t('downloads.review.retentionDays', {
        count: days,
        defaultValue_one: 'Keep for {{count}} day',
        defaultValue_other: 'Keep for {{count}} days',
      }),
    })),
  ];
}

export function RetentionSelect({
  keepDays,
  onKeepDays,
}: {
  keepDays: number;
  onKeepDays: (days: number) => void;
}) {
  const { t } = useTranslation();
  const choices = retentionChoices(t);
  return (
    <select
      className="dlc-select"
      aria-label={t('downloads.review.retentionLabel', {
        defaultValue: 'How long deleted files are kept',
      })}
      title={t('downloads.review.retentionTitle', {
        defaultValue:
          'Files older than this are purged automatically. Files deleted before this feature shipped carry no age and are never auto-purged.',
      })}
      value={choices.some((c) => c.value === keepDays) ? keepDays : 0}
      onChange={(event) => onKeepDays(Number(event.target.value))}
    >
      {choices.map((c) => (
        <option key={c.value} value={c.value}>
          {c.label}
        </option>
      ))}
    </select>
  );
}

/** A bin's summary: how much is in it, what it is, how long it's kept. */
export function BinStrip({
  size,
  count,
  line,
  control,
  warn,
  countLabel,
}: {
  size: string;
  count: number;
  line: string;
  /** replaces the "N files" line, for a bin that also holds folders */
  countLabel?: string;
  control?: React.ReactNode;
  warn?: string;
}) {
  const { t } = useTranslation();
  return (
    <div className="dlc-strip">
      <div className="dlc-strip-big">
        <strong>{size}</strong>
        <span>
          {countLabel ??
            t('downloads.review.filesCount', {
              count,
              defaultValue_one: '{{count}} file',
              defaultValue_other: '{{count}} files',
            })}
        </span>
      </div>
      <div className="dlc-strip-line">
        {line}
        {warn ? <div className="dlc-strip-warn">{warn}</div> : null}
      </div>
      {control ?? <span />}
    </div>
  );
}

export function AdlDeletedList({
  entries,
  totalSize,
  loaded,
  keepDays,
  handlersFor,
  onKeepDays,
}: {
  entries: AdlDeletedEntry[];
  totalSize: number;
  loaded: boolean;
  keepDays: number;
  handlersFor: (entry: AdlDeletedEntry) => DeletedRowHandlers;
  onKeepDays: (days: number) => void;
}) {
  const { t } = useTranslation();
  if (!loaded) {
    return (
      <div className="dlc-loading">
        {t('downloads.review.loadingDeleted', { defaultValue: 'Loading deleted files…' })}
      </div>
    );
  }
  return (
    <>
      <BinStrip
        size={formatBytes(totalSize) || '0 B'}
        count={entries.length}
        line={t('downloads.review.deletedListLine', {
          defaultValue:
            'Removed by the duplicate cleaner and repair tools, hidden from your media server. Restore puts a file back exactly where it was.',
        })}
        control={<RetentionSelect keepDays={keepDays} onKeepDays={onKeepDays} />}
      />
      {entries.length === 0 ? (
        <div className="dlc-empty-line" id="adl-empty">
          {t('downloads.review.binEmpty', { defaultValue: 'The bin is empty.' })}
        </div>
      ) : (
        <div className="dlc-list">
          {entries.map((entry) => (
            <AdlDeletedRow key={entry.id} entry={entry} handlers={handlersFor(entry)} />
          ))}
        </div>
      )}
    </>
  );
}
