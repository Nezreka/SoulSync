/**
 * `_renderFindingDetail` — the per-type expanded body of a finding card.
 *
 * NINETEEN explicit cases plus a generic fallback — twenty branches in all, which
 * is where "the 20-type renderer" comes from. Note FINDING_TYPE_LABELS carries 22
 * entries: `missing_lossy_copy`, `quality_upgrade` and `replaygain_retag` have
 * labels and fix buttons but no case of their own, so they render through the
 * generic arm. That asymmetry is the vanilla's.
 *
 * Each case reads a different slice of the finding's `details` payload, and every
 * one is transcribed from the vanilla
 * switch in enrichment.js; the ordering of rows, the exact labels, and which
 * blocks are conditional are all load-bearing for the artefact diff.
 *
 * Two things worth knowing before editing:
 *
 * - The vanilla escapes everything through `_escFinding` because it builds HTML
 *   strings. React escapes by default, so `_escFinding` has no port — but that
 *   also means any place the vanilla deliberately did NOT escape would be a
 *   behaviour change here. There is no such place in this switch.
 *
 * - `details` is `Record<string, unknown>`, so every read goes through the small
 *   coercion helpers below rather than a cast. A finding payload is server data
 *   that has changed shape before.
 */

import { createContext, Fragment, useContext, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { FindingDetailRow } from '../-tools.core';
import type { TagChange } from '../-tools.finding-copy';
import type { RepairFinding } from '../-tools.types';
import type { CoverApplyTarget } from './cover-art-finding';

import { findExactArtist, searchLibraryArtists } from '../-tools.api';
import {
  COMMA_SPLIT_TRACK_CAP,
  commaSplitChips,
  fakeLosslessSpectrum,
  formatFileSize,
  genericDetailRows,
  incompleteAlbumCompletion,
  libraryRetagDetail,
  nativeRetagChanges,
  pickDuplicateToKeep,
  scoreBar,
} from '../-tools.core';
import { timeAgo } from '../-tools.core';
import {
  describeFinding,
  readApplied,
  readTagChanges,
  readUndone,
  tagCheckLabel,
} from '../-tools.finding-copy';
// tracks.duration is stored in MILLISECONDS (music_database.py:424); this
// panel used to print it raw with an "s" suffix, so a 3:58 song read
// "238000s" (#1210).
// The artist-detail `enhanced` family is gone on this branch (Library v2
// replaced it); the same helper still lives beside the sync server view.
import { formatDurationMs } from '../../sync/-sync.server';
import { AlbumGenreFinding } from './album-genre-finding';
import { ArtistPhotoFinding, CoverArtFinding } from './cover-art-finding';
import { NativeDuplicateReview } from './native-duplicate-review';
import { TagChangeTable } from './tag-changes';

type Details = Record<string, unknown>;

/** Detail values are scalars in practice; the cast tells the linter so. An
 *  unexpected object still stringifies exactly as the vanilla's `String(v)` did. */
type Scalar = string | number | boolean | bigint | null | undefined;
const text = (value: unknown): string => (value == null ? '' : String(value as Scalar));
const list = <T,>(value: unknown): T[] => (Array.isArray(value) ? (value as T[]) : []);

/** Truthy-guard matching the vanilla's `if (d.x) rows.push(...)` — 0 and '' are
 *  both skipped, which is what the source does. */
function pushIf(rows: FindingDetailRow[], value: unknown, key: string, cls?: string): void {
  if (value) rows.push([key, text(value), cls]);
}

// ── Shared pieces ────────────────────────────────────────────────────────────

/** `_gridRows` — renders nothing at all when there are no rows. */
/** the diff row for a check key. the checks say 'albumartist' and 'cover', the
 *  diff says 'album_artist' and 'cover_art' */
function retagDiffFor(
  diff: unknown,
  key: string,
): { file_value?: unknown; db_value?: unknown } | null {
  if (!Array.isArray(diff)) return null;
  const want = key === 'albumartist' ? 'album_artist' : key === 'cover' ? 'cover_art' : key;
  const row = diff.find(
    (r) => r && typeof r === 'object' && (r as { file_key?: unknown }).file_key === want,
  );
  return row && typeof row === 'object'
    ? (row as { file_value?: unknown; db_value?: unknown })
    : null;
}

/** "mismatch" alone left you wondering how. a mismatch or a missing tag says
 *  what the file has and what SoulSync would write (Storm) */
function checkWithValues(
  status: string,
  diff: { file_value?: unknown; db_value?: unknown } | null,
): string {
  if (!diff || (status !== 'mismatch' && status !== 'missing')) return status;
  const empty = i18nT('tools.finding.check.empty', { defaultValue: 'empty' });
  const show = (v: unknown) => (v === null || v === undefined || v === '' ? empty : `"${text(v)}"`);
  return i18nT('tools.finding.check.mismatch', {
    defaultValue: '{{status}}: file {{file}}, SoulSync {{db}}',
    status,
    file: show(diff.file_value),
    db: show(diff.db_value),
  });
}

/** what the library holds for a tag check, when the finding carries it */
function retagLibraryValue(reference: Details, key: string): string {
  const pick: Record<string, unknown> = {
    title: reference.title,
    artist: reference.track_artist || reference.artist_name,
    album: reference.album_title,
    albumartist: reference.artist_name,
    genre: Array.isArray(reference.genres) ? reference.genres.join(', ') : reference.genres,
    // what the check compared with: "2013" next to a library with 2013-10-09
    // read as "differs from the library, which has 2013" (#2955)
    year: reference.release_date || reference.year,
    track_number: reference.track_number,
    disc_number: reference.disc_number,
    total_tracks: reference.album_track_total,
  };
  return text(pick[key]);
}

/**
 * The tag checks of a re-tag finding, as rows a person reads.
 *
 * It used to be every check as `key: status` in a column of fourteen, twelve
 * of them "correct". The ones that are wrong come first, each saying what the
 * library has (and what the file has, when the scan recorded it); the ones
 * that match fold into one line.
 */
function retagCheckRows(
  checks: Record<string, unknown>,
  d: Details,
  shown: ReadonlySet<string> = new Set(),
): FindingDetailRow[] {
  const reference =
    d.validation && typeof d.validation === 'object' && 'reference' in d.validation
      ? ((d.validation.reference || {}) as Details)
      : {};
  const rows: FindingDetailRow[] = [];
  const matching: string[] = [];
  const unchecked: string[] = [];
  for (const [key, raw] of Object.entries(checks)) {
    const status = text(raw);
    const label = tagCheckLabel(key);
    if (status === 'correct') matching.push(label);
    else if (status === 'unknown') unchecked.push(label);
    else if (shown.has(key)) continue;
    else if (status === 'differs') {
      // a genre or a year the file has its own value for: shown, and left
      // alone unless the Library Re-tag job is told to flag it
      const library = retagLibraryValue(reference, key);
      rows.push([
        label,
        library
          ? i18nT('tools.finding.check.differsLeftWith', {
              defaultValue: 'differs from the library, which has {{library}}. Left as it is',
              library,
            })
          : i18nT('tools.finding.check.differsLeft', {
              defaultValue: 'differs from the library. Left as it is',
            }),
      ]);
    } else if (status === 'mismatch' || status === 'missing') {
      const diff = retagDiffFor(d.diff, key);
      const library = retagLibraryValue(reference, key);
      const said = diff
        ? checkWithValues(status, diff)
        : status === 'missing'
          ? library
            ? i18nT('tools.finding.check.missingWith', {
                defaultValue: 'missing from the file. The library has {{library}}',
                library,
              })
            : i18nT('tools.finding.check.missing', { defaultValue: 'missing from the file' })
          : library
            ? i18nT('tools.finding.check.differsWith', {
                defaultValue: 'differs from the library, which has {{library}}',
                library,
              })
            : i18nT('tools.finding.check.differs', { defaultValue: 'differs from the library' });
      rows.push([label, said, 'highlight']);
    }
  }
  if (matching.length) {
    rows.push([
      i18nT('tools.finding.check.matching', { defaultValue: 'Matching' }),
      matching.length > 4
        ? i18nT('tools.finding.check.matchingMore', {
            count: matching.length - 4,
            names: matching.slice(0, 4).join(', '),
            defaultValue: '{{names}} and {{count}} more',
          })
        : matching.join(', '),
    ]);
  }
  if (unchecked.length)
    rows.push([
      i18nT('tools.finding.check.unchecked', { defaultValue: 'Could not check' }),
      unchecked.join(', '),
    ]);
  return rows;
}

/**
 * What the row above the panel has already said: the finding's title, artist
 * and album, and (below the panel) its file path. A grid that repeats them is
 * three lines of nothing, so those rows are left out.
 */
const SaidAlready = createContext<{ path: string; names: ReadonlySet<string> }>({
  path: '',
  names: new Set(),
});
/** Row labels that only repeat the line above the panel. Built per read so a
 *  language switch reaches both the rows and this check. */
function identityKeys(): ReadonlySet<string> {
  return new Set([
    i18nT('tools.finding.row.track', { defaultValue: 'Track' }),
    i18nT('tools.finding.row.title', { defaultValue: 'Title' }),
    i18nT('tools.finding.row.artist', { defaultValue: 'Artist' }),
    i18nT('tools.finding.row.album', { defaultValue: 'Album' }),
    i18nT('tools.finding.row.file', { defaultValue: 'File' }),
    i18nT('tools.finding.row.fullPath', { defaultValue: 'Full Path' }),
    i18nT('tools.finding.row.path', { defaultValue: 'Path' }),
    // the tag-check rows name their fields through the shared tag table
    tagCheckLabel('title'),
    tagCheckLabel('artist'),
    tagCheckLabel('album'),
  ]);
}

export function DetailGrid({ rows: allRows }: { rows: FindingDetailRow[] }) {
  const said = useContext(SaidAlready);
  const identities = identityKeys();
  const rows = allRows.filter(([key, value, cls]) => {
    if (!identities.has(key)) return true;
    if (cls === 'path') return value !== said.path;
    return !said.names.has(value);
  });
  if (!rows.length) return null;
  return (
    <div className="repair-detail-grid">
      {rows.map(([key, value, cls], index) => (
        // Row labels repeat across findings (two "Artist" rows in one grid is
        // legal), so the index is the only stable key here.
        <Fragment key={`${key}-${index}`}>
          <span className="repair-detail-key">{key}</span>
          <span className={`repair-detail-val ${cls || ''}`}>{value}</span>
        </Fragment>
      ))}
    </div>
  );
}

/** `_renderScoreBar`. */
function ScoreBar({ value, label }: { value: unknown; label: string }) {
  const { percent, band } = scoreBar(typeof value === 'number' ? value : Number(value) || 0);
  return (
    <div className="repair-score-bar">
      <span className="repair-detail-key">{label}</span>
      <div className="repair-score-bar-track">
        <div className={`repair-score-bar-fill ${band}`} style={{ width: `${percent}%` }} />
      </div>
      <span className="repair-detail-val">{percent}%</span>
    </div>
  );
}

/**
 * `_renderPlayButton` + `playFindingTrack`. The vanilla stashes the track on data
 * attributes and reads them back in the click handler purely because the button
 * is inside an HTML string; here the values close over directly.
 *
 * The title/artist fallback chains are the vanilla's and differ per field.
 */
function PlayButton({ finding }: { finding: RepairFinding }) {
  const { t } = useTranslation();
  const d = (finding.details || {}) as Details;
  const filePath = finding.file_path || text(d.file_path) || text(d.original_path);
  if (!filePath) return null;

  const title = text(d.expected_title || d.title || d.file_title || d.matched_title);
  const artist = text(d.expected_artist || d.artist || d.artist_name);
  const album = text(d.album || d.album_title);

  return (
    <button
      className="repair-finding-play-btn"
      type="button"
      title={t('tools.finding.play.thisTrack', { defaultValue: 'Play this track' })}
      onClick={(event) => {
        event.stopPropagation();
        void window.SoulSyncWebShellBridge?.playLibraryTrack(
          {
            file_path: filePath,
            // The vanilla's `btn.dataset.title || 'Unknown Track'`.
            title: title || t('tools.finding.play.unknownTrack', { defaultValue: 'Unknown Track' }),
            id: finding.entity_id ?? '',
          },
          album,
          artist,
        );
      }}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <polygon points="5,3 19,12 5,21" />
      </svg>{' '}
      {t('tools.finding.play.button', { defaultValue: 'Play' })}
    </button>
  );
}

/**
 * Play ONE listed copy (#1214). The duplicate rows are the only place in the app
 * that shows two files claiming to be the same song, and picking between them by
 * filename alone is guesswork - so each row can be auditioned.
 *
 * `exact_path` is the whole trick: playLibraryTrack normally re-resolves
 * title+artist through /api/stats/resolve-track, which is LIMIT 1, so both copies
 * of a duplicate would come back with the SAME file and play identical audio.
 * Here the file path IS the thing being compared, so it must be played verbatim.
 */
function SubitemPlayButton({
  filePath,
  trackId,
  title,
  artist,
  album,
}: {
  filePath?: string;
  trackId?: string | number;
  title?: string;
  artist?: string;
  album?: string;
}) {
  const { t } = useTranslation();
  if (!filePath) return null;
  const copyName = title || t('tools.finding.play.thisTrackName', { defaultValue: 'this track' });
  const playTitle = t('tools.finding.play.copyTitle', {
    defaultValue: 'Play this copy: {{file}}',
    file: filePath,
  });
  const copyAria = t('tools.finding.play.copyAria', {
    defaultValue: 'Play this copy of {{title}}',
    title: copyName,
  });
  return (
    <button
      className="repair-subitem-play"
      type="button"
      title={playTitle}
      aria-label={copyAria}
      onClick={(event) => {
        // The row itself means "keep this version" - auditioning must not choose.
        event.stopPropagation();
        void window.SoulSyncWebShellBridge?.playLibraryTrack(
          {
            file_path: filePath,
            title: title || t('tools.finding.play.unknownTrack', { defaultValue: 'Unknown Track' }),
            id: trackId ?? '',
            exact_path: true,
          },
          album || '',
          artist || '',
        );
      }}
    >
      <svg viewBox="0 0 24 24" aria-hidden="true">
        <polygon points="5,3 19,12 5,21" />
      </svg>{' '}
      {t('tools.finding.play.button', { defaultValue: 'Play' })}
    </button>
  );
}

/**
 * `openFindingArtist`. New findings carry the library artist id and navigate
 * without a lookup; older ones resolve by EXACT name, and refuse to guess when
 * there is no exact hit.
 *
 * Ids are opaque server keys — numeric on Plex, alphanumeric on
 * Navidrome/Jellyfin — so only a fully-numeric id is parsed. `Number()` on a
 * Navidrome id would navigate to "NaN".
 */
async function openFindingArtist(artistId: string | null, name: string): Promise<void> {
  if (!name) return;
  const bridge = window.SoulSyncWebShellBridge;
  if (artistId && bridge) {
    bridge.navigateToArtistDetail(
      /^\d+$/.test(artistId) ? Number.parseInt(artistId, 10) : artistId,
      name,
    );
    return;
  }
  try {
    const artists = await searchLibraryArtists(name);
    const exact = findExactArtist(artists, name);
    if (exact && bridge) {
      bridge.navigateToArtistDetail(exact.id, exact.name);
    } else {
      window.showToast?.(
        i18nT('tools.finding.toast.notInLibrary', {
          defaultValue: '"{{name}}" isn\'t in your library',
          name,
        }),
        'info',
      );
    }
  } catch {
    window.showToast?.(
      i18nT('tools.finding.toast.artistPageFailed', {
        defaultValue: 'Could not open artist page',
      }),
      'error',
    );
  }
}

/**
 * `_renderFindingMedia` — the album/artist thumbnail strip. The artist card is
 * clickable only when a name is present; an image that fails to load hides its
 * whole card, exactly as the vanilla's inline `onerror` did.
 */
function FindingMedia({ details }: { details: Details }) {
  const { t } = useTranslation();
  const albumUrl = text(details.album_thumb_url);
  const artistUrl = text(details.artist_thumb_url);
  if (!albumUrl && !artistUrl) return null;

  const artistLabel =
    text(details.artist_name || details.artist) ||
    t('tools.finding.media.artistFallback', { defaultValue: 'Artist' });
  const hasName = Boolean(details.artist_name || details.artist);
  const artistId =
    details.artist_id != null && details.artist_id !== '' ? text(details.artist_id) : null;

  return (
    <div className="repair-finding-media">
      {albumUrl ? (
        <div className="repair-finding-media-card">
          <img
            className="repair-finding-media-img"
            src={albumUrl}
            alt={t('tools.finding.media.albumArtAlt', { defaultValue: 'Album art' })}
            onError={hideParent}
          />
          <span className="repair-finding-media-label">
            {text(details.album_title) ||
              t('tools.finding.media.albumFallback', { defaultValue: 'Album' })}
          </span>
        </div>
      ) : null}
      {artistUrl ? (
        <div
          className={`repair-finding-media-card${hasName ? ' repair-finding-media-card--link' : ''}`}
          {...(hasName
            ? {
                role: 'link',
                title: t('tools.finding.media.artistPageTitle', {
                  defaultValue: "Open {{name}}'s page",
                  name: artistLabel,
                }),
                onClick: (event: React.MouseEvent) => {
                  event.stopPropagation();
                  void openFindingArtist(artistId, artistLabel);
                },
              }
            : {})}
        >
          <img
            className="repair-finding-media-img artist"
            src={artistUrl}
            alt={t('tools.finding.media.artistAlt', { defaultValue: 'Artist' })}
            onError={hideParent}
          />
          <span className="repair-finding-media-label">{artistLabel}</span>
        </div>
      ) : null}
    </div>
  );
}

/** The ported `onerror="this.parentElement.style.display='none'"`. */
function hideParent(event: React.SyntheticEvent<HTMLImageElement>): void {
  const parent = event.currentTarget.parentElement;
  if (parent) parent.style.display = 'none';
}

// ── The switch ───────────────────────────────────────────────────────────────

export interface FindingDetailProps {
  finding: RepairFinding;
  /** `selectDuplicateToKeep` — click a duplicate to keep that version. */
  onKeepDuplicate: (findingId: number, trackId: string, message?: string) => void;
  /** `applyCoverArtTarget` — per-image apply on a cover-art finding. */
  onApplyCoverArt: (findingId: number, target: CoverApplyTarget) => void;
  /** put back what this finding's fix changed */
  onUndo?: (finding: RepairFinding) => void;
  /** fix this finding with an answer of the user's own (#2150: a split
   *  artist edited by hand, or "it's one artist") */
  onFixAction?: (finding: RepairFinding, action: string) => void;
  /** the finding changed outside a fix (#2169: a cover picked for it) */
  onChanged?: () => void;
}

const DUPLICATE_PROTECTION_LABELS: Record<string, string> = {
  get manual_primary() {
    return i18nT('tools.finding.duplicateProtection.manualPrimary', {
      defaultValue: 'Your chosen primary file',
    });
  },
  get hand_tagged() {
    return i18nT('tools.finding.duplicateProtection.handTagged', {
      defaultValue: 'Hand-tagged file',
    });
  },
  get intentional_format() {
    return i18nT('tools.finding.duplicateProtection.intentionalFormat', {
      defaultValue: 'Intentional additional format',
    });
  },
  get derivative_source() {
    return i18nT('tools.finding.duplicateProtection.derivativeSource', {
      defaultValue: 'Source of a retained companion',
    });
  },
  get retention_policy() {
    return i18nT('tools.finding.duplicateProtection.retentionPolicy', {
      defaultValue: 'Retained by your quality settings',
    });
  },
  get manual_metadata() {
    return i18nT('tools.finding.duplicateProtection.manualMetadata', {
      defaultValue: 'Metadata edited by hand',
    });
  },
  get pinned_release() {
    return i18nT('tools.finding.duplicateProtection.pinnedRelease', {
      defaultValue: 'Pinned release',
    });
  },
  get canonical_reference() {
    return i18nT('tools.finding.duplicateProtection.canonicalReference', {
      defaultValue: 'Referenced by another recording entry',
    });
  },
  get shared_file_reference() {
    return i18nT('tools.finding.duplicateProtection.sharedFileReference', {
      defaultValue: 'Shared file reference',
    });
  },
  get playlist_reference() {
    return i18nT('tools.finding.duplicateProtection.playlistReference', {
      defaultValue: 'Used in a playlist',
    });
  },
  get media_server_reference() {
    return i18nT('tools.finding.duplicateProtection.mediaServerReference', {
      defaultValue: 'Referenced by a media server',
    });
  },
  get file_unavailable() {
    return i18nT('tools.finding.duplicateProtection.fileUnavailable', {
      defaultValue: 'File currently unavailable',
    });
  },
};

function CatalogueDuplicateReview({
  finding,
  onKeepDuplicate,
}: Pick<FindingDetailProps, 'finding' | 'onKeepDuplicate'>) {
  const { t } = useTranslation();
  const details = finding.details || {};
  const albums = list<{
    album_id: number;
    title: string;
    artist_name: string;
    release_date?: string;
    file_count: number;
    provider_ids?: Record<string, string>;
    tracks?: {
      id: number;
      title: string;
      duration?: number;
      isrc?: string;
      evidence_source?: string;
    }[];
  }>(details.albums);
  if (details.schema !== 'native_duplicate_releases/v1' || albums.length !== 2) {
    return (
      <p>
        {t('tools.finding.catalogue.needsScan', {
          defaultValue: 'This release review needs a fresh scan before it can be applied.',
        })}
      </p>
    );
  }
  // #2146: a blocked pair showed its merge buttons disabled with the reasons
  // as loose lines above, so the buttons read as broken. say why up front.
  const blocked = details.merge_eligible !== true;
  const reasons = list<string>(details.blocked_reasons);
  return (
    <>
      {blocked ? (
        <div className="repair-finding-error-banner repair-merge-blocked" role="note">
          <span className="repair-finding-error-title">
            {t('tools.finding.catalogue.blockedTitle', { defaultValue: "Can't merge yet" })}
          </span>
          <span className="repair-finding-error-text">
            {reasons.length
              ? reasons.join(' ')
              : t('tools.finding.catalogue.blockedFallback', {
                  defaultValue: 'This pair was not proven to be one release.',
                })}{' '}
            {t('tools.finding.catalogue.recheck', {
              defaultValue: 'Once that changes, run the Duplicate Detector again to recheck.',
            })}
          </span>
        </div>
      ) : (
        <p>
          {t('tools.finding.catalogue.selectPrompt', {
            defaultValue:
              'Select the release group to keep. Both provider editions, all audio files and Wishlist entries are retained under that release.',
          })}
        </p>
      )}
      {albums.map((album) => (
        <section className="repair-detail-subitem" key={album.album_id}>
          <strong>
            {album.title} · {album.artist_name} · #{album.album_id}
          </strong>
          <p>
            {album.release_date ||
              t('tools.finding.catalogue.dateUnknown', { defaultValue: 'Date unknown' })}{' '}
            ·{' '}
            {t('tools.finding.catalogue.fileCount', {
              count: album.file_count,
              defaultValue: '{{count}} files',
            })}
          </p>
          {Object.entries(album.provider_ids || {}).map(([provider, id]) => (
            <p key={provider}>
              {provider}: {id}
            </p>
          ))}
          {list<NonNullable<typeof album.tracks>[number]>(album.tracks).map((track) => (
            <p key={track.id}>
              {track.title}
              {track.duration ? ' · ' + formatDurationMs(track.duration) : ''}
              {track.isrc
                ? ' · ISRC ' + track.isrc
                : ' · ' +
                  t('tools.finding.catalogue.noRecordingIdentity', {
                    defaultValue: 'Recording identity unavailable',
                  })}
              {track.evidence_source?.startsWith('cache:')
                ? ' · ' +
                  t('tools.finding.catalogue.confirmedCache', {
                    defaultValue: 'Confirmed provider cache',
                  })
                : ''}
            </p>
          ))}
          <button
            type="button"
            className="repair-btn"
            aria-label={t('tools.finding.catalogue.mergeInto', {
              defaultValue: 'Merge into release #{{id}}',
              id: album.album_id,
            })}
            title={
              blocked
                ? t('tools.finding.catalogue.mergeBlockedTitle', {
                    defaultValue: "Can't merge yet, the reason is above",
                  })
                : undefined
            }
            disabled={blocked}
            onClick={() => onKeepDuplicate(finding.id, 'merge-' + album.album_id)}
          >
            {t('tools.finding.catalogue.mergeInto', {
              defaultValue: 'Merge into release #{{id}}',
              id: album.album_id,
            })}
          </button>
        </section>
      ))}
    </>
  );
}

export function FindingDetail(props: FindingDetailProps) {
  const { finding } = props;
  const copy = describeFinding(finding);
  const names = new Set([copy.title, ...copy.sub.split(' · ')].filter(Boolean));
  const path = finding.file_path || '';
  return (
    <SaidAlready.Provider value={{ path, names }}>
      <FindingDetailBody {...props} />
      {finding.finding_type === 'library_retag' &&
      finding.status === 'pending' &&
      props.onFixAction ? (
        <UseFileTagsInstead finding={finding} onFixAction={props.onFixAction} />
      ) : null}
    </SaidAlready.Provider>
  );
}

/**
 * #2794: Library Re-tag goes one way, library into the file. When the file is
 * the one that's right (tagged in Picard), the Library takes the file's values
 * instead. Nothing is written to the file.
 */
function UseFileTagsInstead({
  finding,
  onFixAction,
}: {
  finding: RepairFinding;
  onFixAction: (finding: RepairFinding, action: string) => void;
}) {
  const { t } = useTranslation();
  const go = async (event: React.MouseEvent) => {
    event.stopPropagation();
    const confirmed = await window.showConfirmDialog?.({
      title: t('tools.finding.useFileTags.title', { defaultValue: 'Use the file tags' }),
      message: t('tools.finding.useFileTags.message', {
        defaultValue:
          "The Library takes this file's title, track and disc number, album, year and genre, saved as your own edits so enrichment doesn't put the old values back. The file is not changed. Artist names are left alone.",
      }),
      confirmText: t('tools.finding.useFileTags.confirm', { defaultValue: 'Use file tags' }),
    });
    if (confirmed) onFixAction(finding, 'use_file_tags');
  };
  return (
    <div className="tag-history-actions">
      <button className="repair-btn" type="button" onClick={(event) => void go(event)}>
        {t('tools.finding.useFileTags.button', { defaultValue: 'Use file tags instead' })}
      </button>
      <span className="tag-history-note">
        {t('tools.finding.useFileTags.note', {
          defaultValue: 'The file is right: the Library follows it.',
        })}
      </span>
    </div>
  );
}

/**
 * #2150: a split that's wrong is corrected on the finding itself. Edit split
 * takes the names joined by ";" (only the tag's own names, joined or parted
 * where it has a separator), and One artist keeps the whole credit. A name
 * either one joins goes on the job's Keep Whole Names list, so no scan or
 * import splits it again.
 */
function CommaSplitEditor({
  finding,
  proposed,
  onFixAction,
}: {
  finding: RepairFinding;
  proposed: string;
  onFixAction: (finding: RepairFinding, action: string) => void;
}) {
  const { t } = useTranslation();
  const [editing, setEditing] = useState(false);
  const [value, setValue] = useState(proposed);
  const combined = text((finding.details || {}).combined_name);
  const stop = (event: React.SyntheticEvent) => event.stopPropagation();

  const keepWhole = async () => {
    const confirmed = await window.showConfirmDialog?.({
      title: t('tools.finding.commaSplit.oneArtist', { defaultValue: 'One artist' }),
      message: t('tools.finding.commaSplit.oneArtistMessage', {
        defaultValue:
          'Keep "{{name}}" as one artist? Nothing is re-tagged, and it won\'t be split again. You can take it off the list in the job\'s Keep Whole Names setting.',
        name: combined,
      }),
      confirmText: t('tools.finding.commaSplit.oneArtist', { defaultValue: 'One artist' }),
    });
    if (confirmed) onFixAction(finding, 'keep_whole');
  };

  if (!editing) {
    return (
      <div className="repair-finding-meta" style={{ marginTop: '8px' }} onClick={stop}>
        {t('tools.finding.commaSplit.splitWrong', { defaultValue: 'Split wrong?' })}{' '}
        <button className="repair-btn" type="button" onClick={() => setEditing(true)}>
          {t('tools.finding.commaSplit.editSplit', { defaultValue: 'Edit split' })}
        </button>{' '}
        <button className="repair-btn" type="button" onClick={() => void keepWhole()}>
          {t('tools.finding.commaSplit.oneArtist', { defaultValue: 'One artist' })}
        </button>
      </div>
    );
  }
  return (
    <div className="repair-finding-meta" style={{ marginTop: '8px' }} onClick={stop}>
      <label style={{ display: 'block', marginBottom: '4px' }}>
        {t('tools.finding.commaSplit.editorLabel', {
          defaultValue: 'One artist per ";". A name you join stays one artist from now on.',
        })}
        <input
          type="text"
          className="repair-setting-input"
          aria-label={t('tools.finding.commaSplit.splitAria', { defaultValue: 'Split artists' })}
          style={{ display: 'block', width: '100%', marginTop: '4px' }}
          value={value}
          onChange={(event) => setValue(event.target.value)}
        />
      </label>
      <button
        className="repair-btn repair-btn-fix"
        type="button"
        disabled={!value.trim()}
        onClick={() => onFixAction(finding, `split:${value}`)}
      >
        {t('tools.finding.commaSplit.applySplit', { defaultValue: 'Apply this split' })}
      </button>{' '}
      <button
        className="repair-btn"
        type="button"
        onClick={() => {
          setValue(proposed);
          setEditing(false);
        }}
      >
        {t('common.action.cancel', { defaultValue: 'Cancel' })}
      </button>
    </div>
  );
}

function FindingDetailBody({
  finding,
  onKeepDuplicate,
  onApplyCoverArt,
  onUndo,
  onFixAction,
  onChanged,
}: FindingDetailProps) {
  const { t } = useTranslation();
  const d = (finding.details || {}) as Details;
  const rows: FindingDetailRow[] = [];
  const media = <FindingMedia details={d} />;

  switch (finding.finding_type) {
    case 'native_duplicate_releases':
      return <CatalogueDuplicateReview finding={finding} onKeepDuplicate={onKeepDuplicate} />;
    case 'native_duplicate_tracks':
      return (
        <NativeDuplicateReview
          key={finding.id}
          finding={finding}
          onKeepDuplicate={onKeepDuplicate}
          protectionLabels={DUPLICATE_PROTECTION_LABELS}
          media={<FindingMedia details={d} />}
          renderPlay={(track) => (
            <SubitemPlayButton
              filePath={track.file_path}
              trackId={`lib2:${track.track_id}`}
              title={track.title}
              artist={track.artist}
              album={track.album}
            />
          )}
        />
      );
    case 'album_genre_differs':
      return (
        <>
          {media}
          <AlbumGenreFinding finding={finding} onUndo={onUndo} />
        </>
      );
    case 'genre_cleanup': {
      // #1057 — show exactly what stays and what goes; the fix applies
      // kept_genres verbatim, so this IS the contract.
      const kept = list<string>(d.kept_genres);
      const removed = list<string>(d.removed_genres);
      rows.push([
        t('tools.finding.row.kept', { defaultValue: 'Kept' }),
        kept.length
          ? kept.join(', ')
          : t('tools.finding.genreCleanup.keptNone', {
              defaultValue: '— none (all genres are off your whitelist)',
            }),
      ]);
      rows.push([t('tools.finding.row.removed', { defaultValue: 'Removed' }), removed.join(', ')]);
      if (d.entity) {
        rows.push([
          t('tools.finding.row.appliesTo', { defaultValue: 'Applies to' }),
          d.entity === 'artist'
            ? t('tools.finding.row.artistGenres', { defaultValue: 'Artist genres' })
            : t('tools.finding.row.albumGenres', { defaultValue: 'Album genres' }),
        ]);
      }
      return (
        <>
          {media}
          <TagChangeTable
            rows={[
              {
                key: 'genre',
                label: t('tools.finding.row.genre', { defaultValue: 'Genre' }),
                before: [...kept, ...removed].join(', '),
                after: kept.join(', '),
              },
            ]}
            beforeLabel={t('tools.finding.table.now', { defaultValue: 'Now' })}
            afterLabel={t('tools.finding.genreCleanup.afterClean', {
              defaultValue: 'After Clean Genres',
            })}
          />
          <DetailGrid rows={rows} />
        </>
      );
    }

    case 'genre_enrichment': {
      const proposed = list<string>(d.proposed_genres);
      const added = list<string>(d.added_genres);
      const ambiguous = list<{
        raw_genre?: unknown;
        raw?: unknown;
        candidates?: unknown[];
        score?: unknown;
      }>(d.ambiguous_genres);
      const omitted = list<string>(d.omitted_due_to_cap);
      const rejected = list<string>(d.rejected_genres);
      const none = t('tools.finding.value.none', { defaultValue: '— none' });
      rows.push([
        t('tools.finding.row.currentGenres', { defaultValue: 'Current genres' }),
        list<string>(d.original_genres).join(', ') || none,
      ]);
      rows.push([
        t('tools.finding.row.proposedGenres', { defaultValue: 'Proposed genres' }),
        proposed.join(', ') || none,
      ]);
      rows.push([
        t('tools.finding.row.added', { defaultValue: 'Added' }),
        added.join(', ') || none,
      ]);
      rows.push([
        t('tools.finding.row.omittedAtCap', { defaultValue: 'Omitted at cap' }),
        omitted.join(', ') || none,
      ]);
      rows.push([
        t('tools.finding.row.rejected', { defaultValue: 'Rejected' }),
        rejected.join(', ') || none,
      ]);
      if (ambiguous.length) {
        rows.push([
          t('tools.finding.row.ambiguous', { defaultValue: 'Ambiguous' }),
          ambiguous
            .map((item) => {
              const candidates = list<string>(item.candidates).join(', ');
              const score = Math.round((Number(item.score) || 0) * 100);
              return `${text(item.raw_genre || item.raw)}: ${candidates} (${score}%)`;
            })
            .join('; '),
        ]);
      }
      if (d.sources && typeof d.sources === 'object') {
        rows.push([
          t('tools.finding.row.sources', { defaultValue: 'Sources' }),
          Object.entries(d.sources as Record<string, unknown>)
            .map(([genre, sources]) => `${genre}: ${list<string>(sources).join(', ')}`)
            .join('; '),
        ]);
      }
      if (d.cache_stats && typeof d.cache_stats === 'object') {
        const stats = d.cache_stats as Record<string, unknown>;
        rows.push([
          t('tools.finding.row.cacheCalls', { defaultValue: 'Cache / external calls' }),
          t('tools.finding.genreEnrichment.cacheStats', {
            defaultValue: 'metadata {{metadata}}, live {{live}}',
            metadata: text(stats.metadata_cache_hits) || '0',
            live: text(stats.live_calls) || '0',
          }),
        ]);
      }
      return (
        <>
          {media}
          <DetailGrid rows={rows} />
        </>
      );
    }

    case 'comma_artist_split': {
      // jadux — the contract: exactly what the artist tag becomes.
      const parts = list<string>(d.split_artists);
      // the library's credit, not a tag string: "A; B" joined back looks
      // just like the combined name, so the parts are counted and listed
      const artistChanges: TagChange[] = [
        {
          key: 'artist',
          label: t('tools.finding.row.artist', { defaultValue: 'Artist' }),
          before: text(d.combined_name),
          after: parts.length
            ? t('tools.finding.commaSplit.artistsList', {
                count: parts.length,
                names: parts.join(', '),
                defaultValue: '{{count}} artists: {{names}}',
              })
            : '',
        },
      ];
      if (d.primary_artist && list<number>(d.primary_album_ids).length) {
        // the combined name is an album's own artist: the album goes to the lead
        artistChanges.push({
          key: 'albumartist',
          label: t('tools.finding.row.albumArtist', { defaultValue: 'Album artist' }),
          before: text(d.combined_name),
          after: text(d.primary_artist),
        });
      }
      const checked = list<string>(d.checked_sources);
      if (d.needs_confirmation) {
        rows.push([
          t('tools.finding.row.confirmedBy', { defaultValue: 'Confirmed by' }),
          t('tools.finding.commaSplit.confirmedNobody', {
            defaultValue:
              'Nobody yet: no provider lists these artists on its tracks. Fix all leaves it alone',
          }),
        ]);
      } else if (checked.length) {
        rows.push([
          t('tools.finding.row.confirmedBy', { defaultValue: 'Confirmed by' }),
          checked.join(', '),
        ]);
      }
      if (d.track_count != null)
        rows.push([
          t('tools.finding.row.tracksAffected', { defaultValue: 'Tracks affected' }),
          text(d.track_count),
        ]);
      // the split changes the library; the files follow through Re-tag and
      // Reorganize (docs/library-v2-data-flow.md)
      if (d.library_v2_native)
        rows.push([
          t('tools.finding.row.files', { defaultValue: 'Files' }),
          t('tools.finding.commaSplit.filesNote', {
            defaultValue:
              'Re-tag and Reorganize check them after the split, if they are switched on',
          }),
        ]);

      const chips = commaSplitChips(d);
      const tracks = list<{ title?: string; album?: string; file_path?: string }>(d.tracks);
      const trackCount = Number(d.track_count) || 0;

      return (
        <>
          {media}
          <TagChangeTable
            rows={artistChanges}
            beforeLabel={t('tools.finding.table.inLibraryNow', {
              defaultValue: 'In your library now',
            })}
            afterLabel={t('tools.finding.commaSplit.afterSplit', {
              defaultValue: 'After the split',
            })}
          />
          <DetailGrid rows={rows} />
          <div style={{ margin: '8px 0 2px', fontWeight: 600 }}>
            {t('tools.finding.commaSplit.splitsInto', { defaultValue: 'Splits into' })}
          </div>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px', marginBottom: '4px' }}>
            {chips.map((chip, index) =>
              chip.inLibrary ? (
                <span
                  key={`${chip.name}-${index}`}
                  role="link"
                  title={t('tools.finding.media.artistPageTitle', {
                    defaultValue: "Open {{name}}'s page",
                    name: chip.name,
                  })}
                  style={{ ...CHIP_BASE, cursor: 'pointer', textDecoration: 'underline' }}
                  onClick={(event) => {
                    event.stopPropagation();
                    void openFindingArtist(chip.libraryArtistId, chip.name);
                  }}
                >
                  {chip.name}
                  {chip.mark}
                </span>
              ) : (
                <span key={`${chip.name}-${index}`} style={CHIP_BASE}>
                  {chip.name}
                  {chip.mark}
                </span>
              ),
            )}
          </div>
          {tracks.length ? (
            <>
              <div style={{ margin: '8px 0 2px', fontWeight: 600 }}>
                {t('tools.finding.commaSplit.tracksHeading', { defaultValue: 'Tracks' })}
              </div>
              {tracks.slice(0, COMMA_SPLIT_TRACK_CAP).map((track, index) => {
                const label = [track.title, track.album].filter(Boolean).join(' — ');
                return (
                  <div
                    className="repair-finding-meta"
                    style={{ margin: '0 0 2px' }}
                    key={`${track.file_path || label}-${index}`}
                  >
                    {label ||
                      (track.file_path || '').split(/[\\/]/).pop() ||
                      t('tools.finding.value.unknown', { defaultValue: 'Unknown' })}
                  </div>
                );
              })}
              {trackCount > tracks.length ? (
                <div className="repair-finding-meta" style={{ marginTop: '6px' }}>
                  {t('tools.finding.moreTracks', {
                    count: trackCount - tracks.length,
                    defaultValue: '…and {{count}} more track(s)',
                  })}
                </div>
              ) : null}
            </>
          ) : null}
          <div className="repair-finding-meta" style={{ marginTop: '8px' }}>
            {t('tools.finding.commaSplit.serverNote', {
              defaultValue: 'Your media server shows the split once Re-tag has written the files.',
            })}
          </div>
          {onFixAction && finding.status === 'pending' ? (
            <CommaSplitEditor
              key={finding.id}
              finding={finding}
              proposed={text(d.new_display_artist) || parts.join('; ')}
              onFixAction={onFixAction}
            />
          ) : null}
        </>
      );
    }

    case 'dead_file':
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(rows, d.album, t('tools.finding.row.album', { defaultValue: 'Album' }));
      pushIf(rows, d.title, t('tools.finding.row.title', { defaultValue: 'Title' }));
      pushIf(rows, d.track_id, t('tools.finding.row.trackId', { defaultValue: 'Track ID' }));
      pushIf(
        rows,
        d.original_path,
        t('tools.finding.row.originalPath', { defaultValue: 'Original Path' }),
        'path',
      );
      return (
        <>
          {media}
          <DetailGrid rows={rows} />
          <PlayButton finding={finding} />
        </>
      );

    case 'orphan_file':
      // No media strip on this one — an orphan has no matched album or artist.
      pushIf(rows, d.folder, t('tools.finding.row.folder', { defaultValue: 'Folder' }), 'path');
      if (d.format)
        rows.push([
          t('tools.finding.row.format', { defaultValue: 'Format' }),
          text(d.format).toUpperCase(),
        ]);
      if (d.file_size)
        rows.push([
          t('tools.finding.row.fileSize', { defaultValue: 'File Size' }),
          formatFileSize(Number(d.file_size)),
        ]);
      pushIf(
        rows,
        d.modified,
        t('tools.finding.row.lastModified', { defaultValue: 'Last Modified' }),
      );
      pushIf(
        rows,
        finding.file_path,
        t('tools.finding.row.fullPath', { defaultValue: 'Full Path' }),
        'path',
      );
      return (
        <>
          <DetailGrid rows={rows} />
          <PlayButton finding={finding} />
        </>
      );

    case 'library_retag': {
      const checks =
        d.validation && typeof d.validation === 'object' && 'checks' in d.validation
          ? d.validation.checks
          : null;
      // a bulk run filled this file's blank tags and left the tags that differ:
      // the finding is still open. what was filled, and the way back, sit
      // above what is still to decide
      const earlier = finding.status === 'pending' ? readApplied(d) : null;
      if (earlier) {
        const { applied: _shown, ...rest } = d;
        return (
          <>
            <div className="tag-history">
              <p className="repair-finding-fixline">
                {earlier.at
                  ? t('tools.finding.retag.blankFilledAt', {
                      defaultValue:
                        'The blank tags in this file were filled {{when}}. What is left differs from the library and waits for you.',
                      when: timeAgo(earlier.at),
                    })
                  : t('tools.finding.retag.blankFilled', {
                      defaultValue:
                        'The blank tags in this file were filled. What is left differs from the library and waits for you.',
                    })}
              </p>
              {earlier.files.map((file, index) => (
                <Fragment key={`${file.path}-${index}`}>
                  {earlier.files.length > 1 ? (
                    <div className="repair-finding-path">{file.path}</div>
                  ) : null}
                  <TagChangeTable
                    rows={file.fields}
                    beforeLabel={t('tools.finding.table.was', { defaultValue: 'Was' })}
                    afterLabel={t('tools.finding.table.now', { defaultValue: 'Now' })}
                  />
                </Fragment>
              ))}
              {onUndo ? (
                <div className="tag-history-actions">
                  <button
                    className="repair-finding-btn undo"
                    type="button"
                    onClick={() => onUndo(finding)}
                  >
                    {t('tools.finding.retag.undoFill', { defaultValue: 'Undo the fill' })}
                  </button>
                  <span className="tag-history-note">
                    {t('tools.finding.retag.undoFillNote', {
                      defaultValue: 'Takes the filled tags out again.',
                    })}
                  </span>
                </div>
              ) : null}
            </div>
            <FindingDetailBody
              finding={{ ...finding, details: rest }}
              onKeepDuplicate={onKeepDuplicate}
              onApplyCoverArt={onApplyCoverArt}
              onUndo={onUndo}
            />
          </>
        );
      }
      // a fix that ran: every tag as it was and as it is now, and the way back
      const applied = finding.status !== 'pending' ? readApplied(d) : null;
      if (applied) {
        return (
          <div className="tag-history">
            <p className="repair-finding-fixline">
              {applied.at
                ? t('tools.finding.retag.appliedAt', {
                    defaultValue: 'Apply Tags changed this file {{when}}.',
                    when: timeAgo(applied.at),
                  })
                : t('tools.finding.retag.applied', {
                    defaultValue: 'Apply Tags changed this file.',
                  })}
            </p>
            {applied.files.map((file, index) => (
              <Fragment key={`${file.path}-${index}`}>
                {applied.files.length > 1 ? (
                  <div className="repair-finding-path">{file.path}</div>
                ) : null}
                <TagChangeTable
                  rows={file.fields}
                  beforeLabel={t('tools.finding.table.was', { defaultValue: 'Was' })}
                  afterLabel={t('tools.finding.table.now', { defaultValue: 'Now' })}
                />
                {file.cover ? (
                  <p className="tag-history-note">
                    {file.cover === 'added'
                      ? t('tools.finding.retag.coverAdded', {
                          defaultValue: "The library's cover was embedded. The file had none.",
                        })
                      : t('tools.finding.retag.coverReplaced', {
                          defaultValue: "The embedded cover was replaced with the library's.",
                        })}
                  </p>
                ) : null}
              </Fragment>
            ))}
            {onUndo ? (
              <div className="tag-history-actions">
                <button
                  className="repair-finding-btn undo"
                  type="button"
                  onClick={() => onUndo(finding)}
                >
                  {t('tools.finding.retag.undo', { defaultValue: 'Undo changes' })}
                </button>
                <span className="tag-history-note">
                  {t('tools.finding.retag.undoNote', {
                    defaultValue: 'Writes the old values back and reopens this finding.',
                  })}
                </span>
              </div>
            ) : null}
          </div>
        );
      }
      const preview = readTagChanges(finding.preview);
      // the table says these already; the grid keeps what it does not
      const shown = new Set<string>();
      for (const row of preview) {
        shown.add(
          row.key === 'album_artist' ? 'albumartist' : row.key === 'cover_art' ? 'cover' : row.key,
        );
        if (row.key === 'cover_sidecar') shown.add('artwork_sidecar');
      }
      const undone = readUndone(d);
      const undoneNote = undone ? (
        <p className="tag-history-note">
          {undone.at
            ? t('tools.finding.retag.undoneAt', {
                defaultValue: 'Undone {{when}}. The old tags are back in the file.',
                when: timeAgo(undone.at),
              })
            : t('tools.finding.retag.undone', {
                defaultValue: 'Undone. The old tags are back in the file.',
              })}
          {undone.coverLeft
            ? t('tools.finding.retag.coverStillThere', {
                defaultValue: ' The cover that was embedded is still there.',
              })
            : ''}
          {undone.kept.length
            ? t('tools.finding.retag.keptLeft', {
                count: undone.kept.length,
                names: undone.kept.join(', '),
                defaultValue_one: ' {{names}} had no value before and was left in place.',
                defaultValue_other: ' {{names}} had no value before and were left in place.',
              })
            : ''}
        </p>
      ) : null;
      const checksGrid =
        checks && typeof checks === 'object' ? (
          <DetailGrid rows={retagCheckRows(checks as Record<string, unknown>, d, shown)} />
        ) : null;
      if (preview.length)
        return (
          <>
            <TagChangeTable
              rows={preview}
              beforeLabel={t('tools.finding.retag.inFileNow', { defaultValue: 'In the file now' })}
              afterLabel={t('tools.finding.retag.afterApply', {
                defaultValue: 'After Apply Tags',
              })}
            />
            {checksGrid}
            {undoneNote}
          </>
        );
      // G16-2: what Apply Tags writes comes first, every field of it
      const changes = nativeRetagChanges(d.diff);
      if (changes.length)
        return (
          <>
            <div className="repair-finding-meta" style={{ marginBottom: '8px' }}>
              {t('tools.finding.retag.willWrite', { defaultValue: 'Apply Tags will write' })}
            </div>
            <DetailGrid rows={changes} />
            {checksGrid ? (
              <>
                <div className="repair-finding-meta" style={{ margin: '12px 0 8px' }}>
                  {t('tools.finding.retag.tagChecks', { defaultValue: 'Tag checks' })}
                </div>
                {checksGrid}
              </>
            ) : null}
          </>
        );
      if (checksGrid) return checksGrid;
      const retag = libraryRetagDetail(d);
      if (!retag.meta && !retag.coverOnly && !retag.tracks.length && !retag.unmatched.length) {
        return (
          <div className="repair-finding-desc">
            {t('tools.finding.retag.noChanges', { defaultValue: 'No changes.' })}
          </div>
        );
      }
      return (
        <>
          {retag.meta ? (
            <div className="repair-finding-meta" style={{ marginBottom: '8px' }}>
              {retag.meta}
            </div>
          ) : null}
          {retag.coverOnly ? (
            <div className="repair-finding-desc">
              {t('tools.finding.retag.coverOnly', {
                defaultValue: 'Tags already correct — this would refresh cover art only.',
              })}
            </div>
          ) : null}
          {retag.tracks.map((track, index) => (
            <Fragment key={`${track.label}-${index}`}>
              <div style={{ margin: '8px 0 2px', fontWeight: 600 }}>{track.label}</div>
              {/* The physical filename, so a wrong match is easy to spot before
                  applying. Skipped when the label already IS the filename. */}
              {track.filename ? (
                <div
                  className="repair-finding-meta"
                  style={{ margin: '0 0 4px', opacity: 0.7, wordBreak: 'break-all' }}
                >
                  {track.filename}
                </div>
              ) : null}
              <DetailGrid rows={track.rows} />
            </Fragment>
          ))}
          {retag.overflow > 0 ? (
            <div className="repair-finding-meta" style={{ marginTop: '6px' }}>
              {t('tools.finding.moreTracks', {
                count: retag.overflow,
                defaultValue: '…and {{count}} more track(s)',
              })}
            </div>
          ) : null}
          {retag.unmatched.length ? (
            <div className="repair-finding-meta" style={{ marginTop: '8px' }}>
              {t('tools.finding.retag.unmatched', {
                defaultValue: 'Unmatched (left untouched): {{names}}',
                names: retag.unmatched.join(', '),
              })}
            </div>
          ) : null}
        </>
      );
    }

    case 'acoustid_mismatch':
      pushIf(
        rows,
        finding.file_path,
        t('tools.finding.row.file', { defaultValue: 'File' }),
        'path',
      );
      return (
        <>
          {media}
          <TagChangeTable
            rows={[
              {
                key: 'title',
                label: t('tools.finding.row.title', { defaultValue: 'Title' }),
                before: text(d.expected_title),
                after: text(d.acoustid_title),
              },
              {
                key: 'artist',
                label: t('tools.finding.row.artist', { defaultValue: 'Artist' }),
                before: text(d.expected_artist),
                after: text(d.acoustid_artist),
              },
            ]}
            beforeLabel={t('tools.finding.acoustid.taggedAs', { defaultValue: 'Tagged as' })}
            afterLabel={t('tools.finding.acoustid.audioMatches', {
              defaultValue: 'The audio matches',
            })}
          />
          <div style={{ marginBottom: '8px' }}>
            <ScoreBar
              value={d.fingerprint_score}
              label={t('tools.finding.score.fingerprint', { defaultValue: 'Fingerprint' })}
            />
            <ScoreBar
              value={d.title_similarity}
              label={t('tools.finding.score.titleMatch', { defaultValue: 'Title Match' })}
            />
            <ScoreBar
              value={d.artist_similarity}
              label={t('tools.finding.score.artistMatch', { defaultValue: 'Artist Match' })}
            />
          </div>
          <DetailGrid rows={rows} />
          <PlayButton finding={finding} />
        </>
      );

    case 'acoustid_no_match':
      pushIf(
        rows,
        d.expected_title,
        t('tools.finding.row.expectedTitle', { defaultValue: 'Expected Title' }),
      );
      pushIf(
        rows,
        d.expected_artist,
        t('tools.finding.row.expectedArtist', { defaultValue: 'Expected Artist' }),
      );
      pushIf(
        rows,
        finding.file_path,
        t('tools.finding.row.file', { defaultValue: 'File' }),
        'path',
      );
      return (
        <>
          {media}
          <DetailGrid rows={rows} />
          <PlayButton finding={finding} />
        </>
      );

    case 'fake_lossless': {
      const spectrum = fakeLosslessSpectrum(d);
      if (d.format)
        rows.push([
          t('tools.finding.row.format', { defaultValue: 'Format' }),
          text(d.format).toUpperCase(),
        ]);
      if (d.sample_rate)
        rows.push([
          t('tools.finding.row.sampleRate', { defaultValue: 'Sample Rate' }),
          t('tools.finding.fakeLossless.hz', {
            defaultValue: '{{value}} Hz',
            value: text(d.sample_rate),
          }),
        ]);
      if (d.bit_depth)
        rows.push([
          t('tools.finding.row.bitDepth', { defaultValue: 'Bit Depth' }),
          t('tools.finding.fakeLossless.bitDepth', {
            defaultValue: '{{value}}-bit',
            value: text(d.bit_depth),
          }),
        ]);
      if (d.bitrate)
        rows.push([
          t('tools.finding.row.bitrate', { defaultValue: 'Bitrate' }),
          `${text(d.bitrate)} kbps`,
        ]);
      if (d.file_size)
        rows.push([
          t('tools.finding.row.fileSize', { defaultValue: 'File Size' }),
          formatFileSize(Number(d.file_size)),
        ]);
      pushIf(
        rows,
        finding.file_path,
        t('tools.finding.row.file', { defaultValue: 'File' }),
        'path',
      );
      // No media strip here — the vanilla builds this one from flHtml only.
      return (
        <>
          {spectrum ? (
            <div className="repair-spectrum-bar">
              <div className="repair-spectrum-label">
                {t('tools.finding.fakeLossless.spectralAnalysis', {
                  defaultValue: 'Spectral Analysis',
                })}
              </div>
              <div className="repair-spectrum-track">
                <div
                  className="repair-spectrum-detected"
                  style={{ width: `${spectrum.cutoffPct}%` }}
                />
                <div
                  className="repair-spectrum-expected"
                  style={{ left: `${spectrum.expectedPct}%` }}
                />
              </div>
              <div className="repair-spectrum-legend">
                <span className="repair-spectrum-legend-detected">
                  {d.music_to_khz
                    ? t('tools.finding.fakeLossless.musicUpTo', {
                        defaultValue: 'music up to {{value}} kHz',
                        value: spectrum.cutoff,
                      })
                    : t('tools.finding.fakeLossless.detected', {
                        defaultValue: '{{value}} kHz detected',
                        value: spectrum.cutoff,
                      })}
                </span>
                <span className="repair-spectrum-legend-expected">
                  {d.music_to_khz
                    ? t('tools.finding.fakeLossless.nothingAbove', {
                        defaultValue: 'nothing above {{value}} kHz',
                        value: spectrum.expectedMin,
                      })
                    : t('tools.finding.fakeLossless.expectedMin', {
                        defaultValue: '{{value}} kHz expected min',
                        value: spectrum.expectedMin,
                      })}
                </span>
              </div>
            </div>
          ) : null}
          <DetailGrid rows={rows} />
          <PlayButton finding={finding} />
        </>
      );
    }

    case 'duplicate_tracks': {
      const tracks = list<{
        id?: string | number;
        track_id?: string | number;
        title?: string;
        artist?: string;
        album?: string;
        file_path?: string;
        bitrate?: number;
        duration?: number;
        track_number?: number;
        playlists?: string[];
      }>(d.tracks);
      if (!tracks.length) {
        return (
          <DetailGrid
            rows={[[t('tools.finding.row.count', { defaultValue: 'Count' }), text(d.count) || '?']]}
          />
        );
      }
      // Best copy by the same ranking as the backend (core/library/duplicate_keep.py):
      // lossless format first, so a FLAC beats an MP3 even when the FLAC's bitrate
      // is missing, then bitrate, duration, track number.
      const best = pickDuplicateToKeep(tracks);
      return (
        <>
          {media}
          <div className="repair-detail-sublist">
            {tracks.map((track, index) => {
              const trackId = track.track_id ?? track.id;
              const isBest = track.id === best?.id;
              const albumName =
                text(track.album) || t('tools.finding.value.unknown', { defaultValue: 'Unknown' });
              return (
                // G16-3: read-only. 3.6.1's fixer for these is gone (the
                // native Duplicate Detector replaced it), so a click asked for
                // a destructive choice the server could only refuse
                <div
                  className={`repair-detail-subitem ${isBest ? 'best' : 'removable'}${
                    track.file_path ? ' playable' : ''
                  }`}
                  key={`${trackId ?? index}`}
                >
                  <div className="repair-subitem-body">
                    <strong>
                      {isBest ? (
                        <span className="repair-keep-badge">
                          {t('tools.finding.duplicate.keep', { defaultValue: 'KEEP' })}
                        </span>
                      ) : (
                        <span className="repair-remove-badge">
                          {t('tools.finding.duplicate.remove', { defaultValue: 'REMOVE' })}
                        </span>
                      )}{' '}
                      {t('tools.finding.duplicate.by', {
                        defaultValue: '{{title}} by {{artist}}',
                        title: text(track.title),
                        artist: text(track.artist),
                      })}
                    </strong>
                    <span>
                      {t('tools.finding.duplicate.albumLine', {
                        defaultValue: 'Album: {{album}}',
                        album: albumName,
                      })}
                      {track.bitrate ? ` · ${track.bitrate} kbps` : ''}
                      {track.duration ? ` · ${formatDurationMs(track.duration)}` : ''}
                      {track.track_number
                        ? t('tools.finding.duplicate.trackNumber', {
                            defaultValue: ' · Track #{{number}}',
                            number: track.track_number,
                          })
                        : ''}
                    </span>
                    {track.file_path ? <span className="mono">{track.file_path}</span> : null}
                    {track.playlists?.length ? (
                      <span className="repair-in-playlist">
                        {t('tools.finding.duplicate.inPlaylist', {
                          defaultValue: 'In playlist: {{names}}',
                          names: track.playlists.join(', '),
                        })}
                      </span>
                    ) : null}
                  </div>
                  <SubitemPlayButton
                    filePath={track.file_path}
                    trackId={trackId}
                    title={text(track.title)}
                    artist={text(track.artist)}
                    album={text(track.album)}
                  />
                </div>
              );
            })}
          </div>
          <div style={{ color: 'var(--white-a30)', fontSize: '11px', padding: '4px 0' }}>
            {t('tools.finding.duplicate.legacyNote', {
              defaultValue:
                "Found before the library upgrade. Run the Duplicate Detector on this page to review these copies with today's checks (it moves extras to quarantine, never deletes); then dismiss this one.",
            })}
          </div>
        </>
      );
    }

    case 'incomplete_album': {
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(rows, d.album_title, t('tools.finding.row.album', { defaultValue: 'Album' }));
      if (d.primary_source && d.primary_album_id) {
        const source = text(d.primary_source);
        rows.push([
          t('tools.finding.incompleteAlbum.sourceId', {
            defaultValue: '{{source}} ID',
            source: `${source.charAt(0).toUpperCase()}${source.slice(1)}`,
          }),
          text(d.primary_album_id),
        ]);
        if (d.spotify_album_id && d.primary_source !== 'spotify') {
          rows.push([
            t('tools.finding.row.spotifyId', { defaultValue: 'Spotify ID' }),
            text(d.spotify_album_id),
          ]);
        }
      } else if (d.spotify_album_id) {
        rows.push([
          t('tools.finding.row.spotifyId', { defaultValue: 'Spotify ID' }),
          text(d.spotify_album_id),
        ]);
      }
      const completion = incompleteAlbumCompletion(d);
      const missing = list<{
        track_number?: number;
        name?: string;
        title?: string;
        source?: string;
        source_track_id?: string;
        duration_ms?: number;
      }>(d.missing_tracks);
      return (
        <>
          {media}
          <DetailGrid rows={rows} />
          {completion ? (
            <div className="repair-completion-bar">
              <div className="repair-completion-label">
                {t('tools.finding.incompleteAlbum.completion', {
                  count: completion.expected,
                  actual: completion.actual,
                  expected: completion.expected,
                  percent: completion.percent,
                  defaultValue: '{{actual}} of {{expected}} tracks ({{percent}}%)',
                })}
              </div>
              <div className="repair-completion-track">
                <div
                  className="repair-completion-fill"
                  style={{ width: `${completion.percent}%` }}
                />
              </div>
            </div>
          ) : null}
          {missing.length ? (
            <div className="repair-detail-sublist">
              {missing.map((track, index) => (
                <div className="repair-detail-subitem" key={`${track.name || index}-${index}`}>
                  <strong>
                    #{track.track_number || '?'}{' '}
                    {track.name ||
                      track.title ||
                      t('tools.finding.value.unknown', { defaultValue: 'Unknown' })}
                  </strong>
                  {track.source && track.source !== 'spotify' ? (
                    <span>
                      {t('tools.finding.incompleteAlbum.source', {
                        defaultValue: 'Source: {{source}}',
                        source: track.source,
                      })}
                      {track.source_track_id
                        ? t('tools.finding.incompleteAlbum.sourceTrackId', {
                            defaultValue: ' · ID: {{id}}',
                            id: track.source_track_id,
                          })
                        : ''}
                    </span>
                  ) : null}
                  {track.duration_ms ? <span>{formatDurationMs(track.duration_ms)}</span> : null}
                </div>
              ))}
            </div>
          ) : null}
        </>
      );
    }

    case 'path_mismatch':
      if (d.from && d.to)
        return (
          <TagChangeTable
            rows={[
              {
                key: 'location',
                label: t('tools.finding.row.location', { defaultValue: 'Location' }),
                before: text(d.from),
                after: text(d.to),
              },
            ]}
            beforeLabel={t('tools.finding.pathMismatch.before', { defaultValue: 'Where it is' })}
            afterLabel={t('tools.finding.pathMismatch.after', {
              defaultValue: 'After Reorganize',
            })}
          />
        );
      pushIf(
        rows,
        d.from,
        t('tools.finding.row.currentPath', { defaultValue: 'Current Path' }),
        'path',
      );
      pushIf(
        rows,
        d.to,
        t('tools.finding.row.expectedPath', { defaultValue: 'Expected Path' }),
        'success',
      );
      return <DetailGrid rows={rows} />;

    case 'metadata_gap': {
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(rows, d.album, t('tools.finding.row.album', { defaultValue: 'Album' }));
      pushIf(rows, d.title, t('tools.finding.row.title', { defaultValue: 'Title' }));
      pushIf(
        rows,
        d.spotify_track_id,
        t('tools.finding.row.spotifyId', { defaultValue: 'Spotify ID' }),
      );
      pushIf(
        rows,
        d.resolved_source,
        t('tools.finding.row.resolvedSource', { defaultValue: 'Resolved Source' }),
      );
      pushIf(
        rows,
        d.resolved_track_id,
        t('tools.finding.row.resolvedTrackId', { defaultValue: 'Resolved Track ID' }),
      );
      const found = d.found_fields;
      const filled: TagChange[] =
        found && typeof found === 'object'
          ? Object.entries(found as Record<string, unknown>).map(([key, value]) => ({
              key: `found_${key}`,
              label: /^(isrc|bpm|upc)$/.test(key) ? key.toUpperCase() : tagCheckLabel(key),
              before: '',
              after: text(value),
            }))
          : [];
      return (
        <>
          {media}
          <TagChangeTable
            rows={filled}
            beforeLabel={t('tools.finding.table.inLibraryNow', {
              defaultValue: 'In your library now',
            })}
            afterLabel={t('tools.finding.metadataGap.afterAutoFill', {
              defaultValue: 'After Auto-Fill',
            })}
          />
          <DetailGrid rows={rows} />
        </>
      );
    }

    case 'missing_artist_art':
      // #2760: the photo it would apply, before it's applied
      return <ArtistPhotoFinding finding={finding} />;

    case 'missing_cover_art':
      // #2169: the library, the files, the folder and the found cover side
      // by side, and what Apply Art does in each
      return (
        <CoverArtFinding
          finding={finding}
          onApplyCoverArt={onApplyCoverArt}
          onChanged={onChanged}
        />
      );

    case 'missing_lyrics':
      pushIf(rows, d.track_title, t('tools.finding.row.track', { defaultValue: 'Track' }));
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(rows, d.album_title, t('tools.finding.row.album', { defaultValue: 'Album' }));
      return <DetailGrid rows={rows} />;

    case 'missing_replaygain':
      pushIf(rows, d.track_title, t('tools.finding.row.track', { defaultValue: 'Track' }));
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      return <DetailGrid rows={rows} />;

    case 'zero_length_mp4':
      pushIf(rows, d.track_title, t('tools.finding.row.track', { defaultValue: 'Track' }));
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(rows, d.file_path, t('tools.finding.row.file', { defaultValue: 'File' }), 'path');
      return <DetailGrid rows={rows} />;

    case 'untagged_download':
      pushIf(rows, d.track_title, t('tools.finding.row.track', { defaultValue: 'Track' }));
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(rows, d.album_title, t('tools.finding.row.album', { defaultValue: 'Album' }));
      if (list<string>(d.missing).length)
        rows.push([
          t('tools.finding.row.missingTags', { defaultValue: 'Missing tags' }),
          list<string>(d.missing).join(', '),
        ]);
      pushIf(rows, d.file_path, t('tools.finding.row.file', { defaultValue: 'File' }), 'path');
      return <DetailGrid rows={rows} />;

    case 'library_unreachable': {
      const outage = (d.outage || {}) as Record<string, unknown>;
      pushIf(
        rows,
        outage.unreachable,
        t('tools.finding.row.filesNotReached', { defaultValue: 'Files not reached' }),
      );
      pushIf(
        rows,
        outage.checked,
        t('tools.finding.row.filesChecked', { defaultValue: 'Files checked' }),
      );
      pushIf(
        rows,
        outage.example_path,
        t('tools.finding.row.example', { defaultValue: 'Example' }),
        'path',
      );
      return <DetailGrid rows={rows} />;
    }

    case 'empty_folder': {
      pushIf(
        rows,
        d.folder_path,
        t('tools.finding.row.folder', { defaultValue: 'Folder' }),
        'path',
      );
      const junk = list<string>(d.junk_files);
      if (junk.length)
        rows.push([
          t('tools.finding.row.junkFiles', { defaultValue: 'Junk files' }),
          junk.join(', '),
        ]);
      return <DetailGrid rows={rows} />;
    }

    case 'expired_download':
      pushIf(rows, d.title, t('tools.finding.row.track', { defaultValue: 'Track' }));
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      if (d.origin) {
        rows.push([
          t('tools.finding.row.source', { defaultValue: 'Source' }),
          `${text(d.origin)}${d.origin_context ? ` — ${text(d.origin_context)}` : ''}`,
        ]);
      }
      if (d.file_path)
        rows.push([
          t('tools.finding.row.file', { defaultValue: 'File' }),
          text(d.file_path).split(/[\\/]/).pop() || '',
        ]);
      return <DetailGrid rows={rows} />;

    case 'track_number_mismatch': {
      pushIf(rows, d.album_title, t('tools.finding.row.album', { defaultValue: 'Album' }));
      pushIf(rows, d.artist_name, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(
        rows,
        d.matched_title,
        t('tools.finding.row.matchedTo', { defaultValue: 'Matched To' }),
      );
      pushIf(rows, d.file_title, t('tools.finding.row.fileTitle', { defaultValue: 'File Title' }));
      // `!= null`, not truthy: track 0 must still show. The library's
      // number changes only when the finding heals it; the file's follows.
      const numberChange: TagChange[] = [];
      if (d.correct_track_num != null && d.heal && d.current_track_num != null) {
        numberChange.push({
          key: 'library_track_number',
          label: t('tools.finding.row.library', { defaultValue: 'Library' }),
          before: text(d.current_track_num),
          after: text(d.correct_track_num),
        });
      }
      if (
        d.correct_track_num != null &&
        d.file_track_num != null &&
        text(d.file_track_num) !== text(d.correct_track_num)
      ) {
        numberChange.push({
          key: 'file_track_number',
          label: t('tools.finding.row.fileTag', { defaultValue: 'File tag' }),
          before: text(d.file_track_num),
          after: text(d.correct_track_num),
        });
      }
      pushIf(
        rows,
        finding.file_path,
        t('tools.finding.row.file', { defaultValue: 'File' }),
        'path',
      );
      const changes = list<string>(d.changes);
      return (
        <>
          {media}
          <TagChangeTable
            rows={numberChange}
            beforeLabel={t('tools.finding.table.now', { defaultValue: 'Now' })}
            afterLabel={t('tools.finding.trackNumber.afterApply', { defaultValue: 'After Apply' })}
          />
          {d.match_score ? (
            <div style={{ marginBottom: '8px' }}>
              <ScoreBar
                value={d.match_score}
                label={t('tools.finding.score.titleMatch', { defaultValue: 'Title Match' })}
              />
            </div>
          ) : null}
          <DetailGrid rows={rows} />
          {changes.length ? (
            <div className="repair-detail-sublist">
              {changes.map((change, index) => (
                <div className="repair-detail-subitem" key={`${change}-${index}`}>
                  <strong>{change}</strong>
                </div>
              ))}
            </div>
          ) : null}
          <PlayButton finding={finding} />
        </>
      );
    }

    case 'short_preview_track':
      pushIf(rows, d.artist, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(rows, d.album, t('tools.finding.row.album', { defaultValue: 'Album' }));
      pushIf(rows, d.title, t('tools.finding.row.title', { defaultValue: 'Title' }));
      // `!= null`, not truthy — a 0s file length is the whole point of the finding.
      if (d.file_duration_s != null) {
        rows.push([
          t('tools.finding.row.fileLength', { defaultValue: 'File Length' }),
          t('tools.finding.unit.seconds', {
            defaultValue: '{{value}}s',
            value: text(d.file_duration_s),
          }),
          'warning',
        ]);
      }
      if (d.expected_duration_s != null) {
        rows.push([
          t('tools.finding.row.realLength', { defaultValue: 'Real Length' }),
          t('tools.finding.unit.seconds', {
            defaultValue: '{{value}}s',
            value: text(d.expected_duration_s),
          }),
          'success',
        ]);
      }
      pushIf(rows, d.original_path, t('tools.finding.row.path', { defaultValue: 'Path' }), 'path');
      // The play button lets the user hear the clip and confirm it really is a
      // busted ~30s preview before approving the delete + re-download.
      return (
        <>
          {media}
          <DetailGrid rows={rows} />
          <PlayButton finding={finding} />
        </>
      );

    case 'suspect_album_tag': {
      pushIf(rows, d.track_title, t('tools.finding.row.track', { defaultValue: 'Track' }));
      pushIf(rows, d.artist_name, t('tools.finding.row.artist', { defaultValue: 'Artist' }));
      pushIf(
        rows,
        d.album_title,
        t('tools.finding.row.currentAlbum', { defaultValue: 'Current Album' }),
      );
      const reasons = list<string>(d.reasons);
      if (reasons.length) {
        rows.push([
          t('tools.finding.row.reasons', { defaultValue: 'Reasons' }),
          reasons.join('; '),
          'warning',
        ]);
      }
      if (d.full_track_count) {
        rows.push([
          t('tools.finding.row.fullReleaseTracks', { defaultValue: 'Full Release Tracks' }),
          text(d.full_track_count),
        ]);
      }
      // an album finding has no single search, its fix is per track
      if (finding.entity_type !== 'album')
        pushIf(
          rows,
          d.reidentify_query,
          t('tools.finding.row.searchQuery', { defaultValue: 'Search Query' }),
        );
      if (finding.file_path) {
        rows.push([
          t('tools.finding.row.file', { defaultValue: 'File' }),
          finding.file_path,
          'path',
        ]);
      }
      return (
        <>
          {media}
          <DetailGrid rows={rows} />
          <PlayButton finding={finding} />
        </>
      );
    }

    case 'canonical_version': {
      // the editions the review weighed, best first, in place of the raw
      // payload (fingerprints, row ids, fit ratios) this used to print
      const candidates = list<{ source?: unknown; score?: unknown; track_count?: unknown }>(
        d.candidates,
      );
      const owned = Number(d.file_track_count) || 0;
      if (owned)
        rows.push([
          t('tools.finding.row.youHave', { defaultValue: 'You have' }),
          t('tools.finding.canonical.ownedTracks', {
            count: owned,
            defaultValue_one: '{{count}} track',
            defaultValue_other: '{{count}} tracks',
          }),
        ]);
      return (
        <>
          {media}
          <DetailGrid rows={rows} />
          {candidates.length ? (
            <div className="repair-detail-sublist">
              {candidates.map((candidate, index) => {
                const percent = Math.round((Number(candidate.score) || 0) * 100);
                const count = Number(candidate.track_count) || 0;
                return (
                  <div className="repair-detail-subitem" key={`${text(candidate.source)}-${index}`}>
                    <div className="repair-subitem-body">
                      <strong>
                        {index === 0 ? (
                          <span className="repair-keep-badge">
                            {t('tools.finding.canonical.bestFit', { defaultValue: 'BEST FIT' })}
                          </span>
                        ) : null}
                        {t('tools.finding.canonical.providerRelease', {
                          defaultValue: '{{provider}} release',
                          provider: providerName(text(candidate.source)),
                        })}
                      </strong>
                      <span>
                        {t('tools.finding.canonical.matchPercent', {
                          defaultValue: '{{percent}}% match',
                          percent,
                        })}
                        {count
                          ? t('tools.finding.canonical.listsTracks', {
                              count,
                              defaultValue_one: ' · lists {{count}} track',
                              defaultValue_other: ' · lists {{count}} tracks',
                            })
                          : ''}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          ) : null}
        </>
      );
    }

    default: {
      // Generic: every scalar detail key, then the file path.
      const generic = genericDetailRows(d);
      if (finding.file_path)
        generic.push([
          t('tools.finding.row.file', { defaultValue: 'File' }),
          finding.file_path,
          'path',
        ]);
      return (
        <>
          {media}
          {generic.length ? (
            <DetailGrid rows={generic} />
          ) : (
            <span style={{ color: 'var(--white-a30)', fontSize: '12px' }}>
              {t('tools.finding.default.noDetails', {
                defaultValue: 'No additional details available',
              })}
            </span>
          )}
        </>
      );
    }
  }
}

const PROVIDERS: Record<string, string> = {
  get musicbrainz() {
    return i18nT('tools.finding.providers.musicbrainz', { defaultValue: 'MusicBrainz' });
  },
  get discogs() {
    return i18nT('tools.finding.providers.discogs', { defaultValue: 'Discogs' });
  },
  get deezer() {
    return i18nT('tools.finding.providers.deezer', { defaultValue: 'Deezer' });
  },
  get spotify() {
    return i18nT('tools.finding.providers.spotify', { defaultValue: 'Spotify' });
  },
  get itunes() {
    return i18nT('tools.finding.providers.itunes', { defaultValue: 'Apple Music' });
  },
  get qobuz() {
    return i18nT('tools.finding.providers.qobuz', { defaultValue: 'Qobuz' });
  },
  get tidal() {
    return i18nT('tools.finding.providers.tidal', { defaultValue: 'Tidal' });
  },
  get lastfm() {
    return i18nT('tools.finding.providers.lastfm', { defaultValue: 'Last.fm' });
  },
};
const providerName = (id: string) =>
  PROVIDERS[id.toLowerCase()] ||
  id ||
  i18nT('tools.finding.value.unknown', { defaultValue: 'Unknown' });

const CHIP_BASE = {
  padding: '3px 10px',
  borderRadius: '12px',
  background: 'rgba(255,255,255,.07)',
  fontSize: '12px',
} as const;
