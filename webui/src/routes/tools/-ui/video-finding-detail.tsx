/**
 * what an expanded video finding shows: posters, the episodes a show is
 * missing, every copy of a duplicate, the rename before and after.
 *
 * ported from video-repair.js (the vanilla video tools page) panel for panel,
 * same endpoints and the same wording, onto the shared .vrf-* styles. four
 * types (missing episodes, quality, broken files, metadata gaps) fetch the
 * live title on open, the same lazy load the vanilla did, so a collapsed row
 * never costs a request.
 *
 * drill-ins dispatch soulsync:video-open-detail, the one way the video side
 * opens a detail page, so Back works the same as from anywhere else.
 */

import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { RepairFinding } from '../-tools.types';

type Details = Record<string, any>;

const GAP_LABELS: Record<string, string> = {
  get unmatched() {
    return i18nT('tools.videoFinding.gap.unmatched', { defaultValue: 'not TMDB-matched' });
  },
  get overview() {
    return i18nT('tools.videoFinding.gap.overview', { defaultValue: 'no summary' });
  },
  get genres() {
    return i18nT('tools.videoFinding.gap.genres', { defaultValue: 'no genres' });
  },
  get poster() {
    return i18nT('tools.videoFinding.gap.poster', { defaultValue: 'no poster' });
  },
  get backdrop() {
    return i18nT('tools.videoFinding.gap.backdrop', { defaultValue: 'no backdrop' });
  },
};

const LAZY_TYPES = new Set(['missing_episodes', 'quality_upgrade', 'broken_file', 'metadata_gap']);

export function openVideoDetail(kind: 'movie' | 'show' | 'channel', id: number | string): void {
  document.dispatchEvent(
    new CustomEvent('soulsync:video-open-detail', {
      detail: {
        kind,
        id: kind === 'channel' ? id : Number.parseInt(String(id), 10),
        source: kind === 'channel' ? 'youtube' : 'library',
      },
    }),
  );
}

function tmdbImg(path: string | null | undefined): string {
  const p = String(path || '');
  if (!p) return '';
  if (p.startsWith('http') || p.startsWith('/api/')) return p;
  return `https://image.tmdb.org/t/p/w342${p}`;
}

function gb(bytes: unknown): string {
  return i18nT('tools.videoFinding.sizeUnit', {
    size: ((Number(bytes) || 0) / 1073741824).toFixed(1),
    defaultValue: '{{size}} GB',
  });
}

function episodeCode(
  season: number | string | null | undefined,
  episode: number | string | null | undefined,
): string {
  return `S${String(season ?? 0).padStart(2, '0')}E${String(episode ?? 0).padStart(2, '0')}`;
}

/** an image that hides itself instead of showing a broken icon. */
function Poster({
  src,
  className,
  fallback,
}: {
  src: string;
  className: string;
  fallback: string;
}) {
  const [broken, setBroken] = useState(false);
  if (!src || broken) {
    return <div className={`${className} vrf-poster--empty`}>{fallback}</div>;
  }
  return (
    <img className={className} src={src} alt="" loading="lazy" onError={() => setBroken(true)} />
  );
}

function ViewButton({ kind, id, label }: { kind: 'movie' | 'show'; id: unknown; label: string }) {
  if (id === null || id === undefined || id === '') return null;
  return (
    <button
      type="button"
      className="vrf-btn"
      onClick={() => openVideoDetail(kind, id as number | string)}
    >
      {label} →
    </button>
  );
}

function FileCard({ file }: { file: Details | null | undefined }) {
  if (!file || (!file.relative_path && !file.size_bytes)) return null;
  const bits = [
    file.resolution,
    file.video_codec,
    file.audio_codec,
    file.release_source,
    file.size_bytes ? gb(file.size_bytes) : null,
  ].filter(Boolean);
  return (
    <div className="vrf-file">
      <div className="vrf-file-head">{bits.join(' · ')}</div>
      {file.relative_path ? <div className="vrf-file-path">{file.relative_path}</div> : null}
    </div>
  );
}

function Hint({ children }: { children: React.ReactNode }) {
  return <p className="repair-finding-hint">{children}</p>;
}

// ── per type ─────────────────────────────────────────────────────────────────

function CollectionDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  const missing: Details[] = d.missing || [];
  const owned: Details[] = d.owned || [];
  return (
    <>
      <div className="vrf-chips">
        <span className="vrf-chip vrf-chip--miss">
          {t('tools.videoFinding.missingCount', {
            count: d.count || missing.length,
            defaultValue: '{{count}} missing',
          })}
        </span>
        <span className="vrf-chip">
          {t('tools.videoFinding.ownedCount', {
            owned: owned.length,
            total: d.total || '?',
            defaultValue: '{{owned}} / {{total}} owned',
          })}
        </span>
      </div>
      <div className="vrf-rail">
        {missing.map((m, index) => (
          <div className="vrf-mini vrf-mini--want" key={`m${index}`}>
            <Poster src={tmdbImg(m.poster_url)} className="vrf-mini-poster" fallback="🎬" />
            <span className="vrf-mini-chip">
              {t('tools.videoFinding.missingChip', { defaultValue: 'missing' })}
            </span>
            <div className="vrf-mini-title" title={m.title || '?'}>
              {m.title || '?'}
            </div>
            {m.year ? <div className="vrf-mini-year">{m.year}</div> : null}
          </div>
        ))}
        {owned.map((m, index) => (
          <div className="vrf-mini vrf-mini--dim" key={`o${index}`}>
            <Poster
              src={m.library_id != null ? `/api/video/poster/movie/${m.library_id}` : ''}
              className="vrf-mini-poster"
              fallback="🎬"
            />
            <span className="vrf-mini-chip vrf-mini-chip--got">✓</span>
            <div className="vrf-mini-title" title={m.title || '?'}>
              {m.title || '?'}
            </div>
            {m.year ? <div className="vrf-mini-year">{m.year}</div> : null}
          </div>
        ))}
      </div>
      <Hint>
        {t('tools.videoFinding.collectionHint', {
          defaultValue:
            'Approving sends the missing films to the wishlist. The auto-downloader takes it from there.',
        })}
      </Hint>
    </>
  );
}

function DuplicateDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  if (d.kind === 'rows') {
    return (
      <>
        <div className="vrf-files">
          {(d.rows || []).map((row: Details) => (
            <div className="vrf-file" key={row.id}>
              <div className="vrf-file-head">
                {t('tools.videoFinding.libraryEntry', {
                  id: row.id,
                  defaultValue: 'Library entry #{{id}}',
                })}
                {row.server_source ? ` · ${row.server_source}` : ''}
              </div>
              {row.path ? <div className="vrf-file-path">{row.path}</div> : null}
              <ViewButton
                kind="movie"
                id={row.id}
                label={t('tools.videoFinding.viewEntry', { defaultValue: 'View entry' })}
              />
            </div>
          ))}
        </div>
        <DuplicateHint />
      </>
    );
  }
  const episode = d.kind === 'episode_files';
  return (
    <>
      {episode ? (
        <div className="vrf-chips">
          <span className="vrf-chip">
            {d.show_title || t('tools.videoFinding.showFallback', { defaultValue: 'Show' })}{' '}
            {episodeCode(d.season_number, d.episode_number)}
          </span>
          {d.spans_drives ? (
            <span className="vrf-chip vrf-chip--miss">
              {t('tools.videoFinding.onTwoDrives', { defaultValue: 'on two drives' })}
            </span>
          ) : null}
        </div>
      ) : d.spans_drives ? (
        <div className="vrf-chips">
          <span className="vrf-chip vrf-chip--miss">
            {t('tools.videoFinding.onTwoDrives', { defaultValue: 'on two drives' })}
          </span>
        </div>
      ) : null}
      <div className="vrf-files">
        {(d.files || []).map((file: Details, index: number) => (
          <div className="vrf-file" key={file.file_id ?? index}>
            <div className="vrf-file-head">
              {file.resolution || '?'}
              {file.video_codec ? ` · ${file.video_codec}` : ''} · {gb(file.size_bytes)}
            </div>
            {file.relative_path ? <div className="vrf-file-path">{file.relative_path}</div> : null}
          </div>
        ))}
        {episode ? (
          <ViewButton
            kind="show"
            id={d.show_id}
            label={t('tools.videoFinding.viewShow', { defaultValue: 'View show' })}
          />
        ) : (
          <ViewButton
            kind="movie"
            id={d.movie_id}
            label={t('tools.videoFinding.viewMovie', { defaultValue: 'View movie' })}
          />
        )}
      </div>
      <DuplicateHint />
    </>
  );
}

function DuplicateHint() {
  const { t } = useTranslation();
  return (
    <Hint>
      {t('tools.videoFinding.duplicateHint', {
        defaultValue:
          'Report-only. Nothing is deleted from here. Dismiss the copies you keep on purpose; they won’t come back.',
      })}
    </Hint>
  );
}

function StaleWishlistDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  return (
    <div className="vrf-show">
      <Poster src={tmdbImg(d.poster_url)} className="vrf-poster" fallback="🧹" />
      <div className="vrf-show-info">
        <div className="vrf-show-title">{d.title || '?'}</div>
        <div className="vrf-chips">
          <span className="vrf-chip vrf-chip--got">
            {t('tools.videoFinding.staleWishlist.owned', { defaultValue: '✓ already owned' })}
          </span>
          <span className="vrf-chip">{d.kind || 'movie'}</span>
        </div>
        <p className="vrf-show-overview">
          {t('tools.videoFinding.staleWishlist.body', {
            defaultValue:
              'The download engine never re-grabs owned items, so this wishlist row will sit forever. Approving removes the row only. Files are untouched.',
          })}
        </p>
        <div className="vrf-actions">
          {d.kind === 'episode' ? (
            <ViewButton
              kind="show"
              id={d.library_id}
              label={t('tools.videoFinding.viewShow', { defaultValue: 'View show' })}
            />
          ) : (
            <ViewButton
              kind="movie"
              id={d.library_id}
              label={t('tools.videoFinding.viewMovie', { defaultValue: 'View movie' })}
            />
          )}
        </div>
      </div>
    </div>
  );
}

function GhostDetail({
  finding,
  onFixAction,
}: {
  finding: RepairFinding;
  onFixAction?: (finding: RepairFinding, action: string) => void;
}) {
  const { t } = useTranslation();
  const d: Details = finding.details || {};
  const path =
    d.dest_path || t('tools.videoFinding.ghost.noPath', { defaultValue: 'no path recorded' });
  return (
    <div className="vrf-show">
      <Poster src={String(d.thumb_url || '')} className="vrf-poster" fallback="👻" />
      <div className="vrf-show-info">
        <div className="vrf-show-title">{d.title || '?'}</div>
        <div className="vrf-chips">
          <span className="vrf-chip vrf-chip--miss">
            {t('tools.videoFinding.ghost.missing', { defaultValue: 'file missing' })}
          </span>
          {d.channel ? <span className="vrf-chip">{d.channel}</span> : null}
          {d.published_at ? (
            <span className="vrf-chip">{String(d.published_at).slice(0, 10)}</span>
          ) : null}
        </div>
        <p className="vrf-show-overview">
          {t('tools.videoFinding.ghost.body', {
            path,
            defaultValue:
              'SoulSync downloaded this video but the file is gone ({{path}}). Approving marks it deleted: the badge clears and it will NOT be downloaded again. Files are never touched.',
          })}
        </p>
        <div className="vrf-actions">
          {finding.status === 'pending' && onFixAction ? (
            <button
              type="button"
              className="vrf-btn"
              title={t('tools.videoFinding.ghost.forgetTitle', {
                defaultValue: 'Wipe the download memory so it can be downloaded again',
              })}
              onClick={() => onFixAction(finding, 'forget')}
            >
              {t('tools.videoFinding.ghost.forget', {
                defaultValue: 'Forget (allow re-download)',
              })}
            </button>
          ) : null}
          {d.channel_id ? (
            <button
              type="button"
              className="vrf-btn"
              onClick={() => openVideoDetail('channel', String(d.channel_id))}
            >
              {t('tools.videoFinding.viewChannel', { defaultValue: 'View channel →' })}
            </button>
          ) : null}
        </div>
      </div>
    </div>
  );
}

function MassMissingDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  const sample: Details[] = d.sample || [];
  const more = (d.missing_count || 0) - sample.length;
  return (
    <>
      <div className="vrf-chips">
        <span className="vrf-chip vrf-chip--miss">
          {t('tools.videoFinding.massMissing.counts', {
            missing: d.missing_count || 0,
            checked: d.checked || 0,
            defaultValue: '{{missing}} of {{checked}} missing',
          })}
        </span>
      </div>
      <p className="vrf-show-overview">
        {t('tools.videoFinding.massMissing.body', {
          defaultValue:
            'This many files gone at once usually means a drive or share is unreachable, so nothing was flagged automatically. If it IS real (you deleted the files, or moved to a new drive), approve this: each video gets its own finding to review, where you choose Mark Deleted (no re-download) or Forget (download again). Nothing is marked by the approve itself, and files are never touched. If a drive is down, fix the mount and re-run the scan instead. This notice retires on its own.',
        })}
      </p>
      <div className="vrf-eps">
        {sample.map((s, index) => (
          <div className="vrf-ep" key={index}>
            <div className="vrf-ep-body">
              <div className="vrf-ep-head">
                <span className="vrf-ep-title" title={s.dest_path || ''}>
                  {s.title || '?'}
                </span>
                {s.channel ? <span className="vrf-ep-date">{s.channel}</span> : null}
              </div>
            </div>
          </div>
        ))}
        {more > 0 ? (
          <div className="vrf-ep">
            <div className="vrf-ep-body">
              <div className="vrf-ep-head">
                <span className="vrf-ep-title">
                  {t('tools.videoFinding.massMissing.more', {
                    count: more,
                    defaultValue: '…and {{count}} more',
                  })}
                </span>
              </div>
            </div>
          </div>
        ) : null}
      </div>
    </>
  );
}

function WatchedDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  return (
    <div className="vrf-show">
      <Poster
        src={d.movie_id != null ? `/api/video/poster/movie/${d.movie_id}` : ''}
        className="vrf-poster"
        fallback="🍿"
      />
      <div className="vrf-show-info">
        <div className="vrf-show-title">
          {d.title || '?'}
          {d.year ? ` (${d.year})` : ''}
        </div>
        <div className="vrf-chips">
          {Array.isArray(d.viewers) ? null : (
            <span className={`vrf-chip${d.watched ? ' vrf-chip--got' : ''}`}>
              {d.watched
                ? d.play_count > 1
                  ? t('tools.videoFinding.watched.watchedTimes', {
                      count: d.play_count,
                      defaultValue: '✓ watched {{count}}×',
                    })
                  : t('tools.videoFinding.watched.watchedOnce', { defaultValue: '✓ watched once' })
                : t('tools.videoFinding.watched.never', { defaultValue: 'never watched' })}
            </span>
          )}
          {d.last_viewed_at ? (
            <span className="vrf-chip">
              {t('tools.videoFinding.watched.last', {
                date: String(d.last_viewed_at).slice(0, 10),
                defaultValue: 'last: {{date}}',
              })}
            </span>
          ) : null}
          <span className="vrf-chip">{gb(d.size_bytes)}</span>
        </div>
        {Array.isArray(d.viewers) ? (
          <div className="vrf-chips">
            {d.viewers.map((v: Details, i: number) => (
              <span
                key={i}
                className={`vrf-chip${v.counted && v.watched ? ' vrf-chip--got' : ''}`}
                title={
                  v.counted
                    ? undefined
                    : t('tools.videoFinding.watched.notCountedTitle', {
                        count: d.active_days ?? 90,
                        defaultValue: 'Not counted: nothing watched in the last {{count}} days',
                      })
                }
              >
                {v.counted
                  ? v.watched
                    ? v.last_viewed_at
                      ? t('tools.videoFinding.watched.viewerWithDate', {
                          name: v.name,
                          date: String(v.last_viewed_at).slice(0, 10),
                          defaultValue: '✓ {{name}} · {{date}}',
                        })
                      : t('tools.videoFinding.watched.viewer', {
                          name: v.name,
                          defaultValue: '✓ {{name}}',
                        })
                    : t('tools.videoFinding.watched.viewerNotWatched', {
                        name: v.name,
                        defaultValue: '{{name}} · not watched',
                      })
                  : v.last_active
                    ? t('tools.videoFinding.watched.viewerNotCountedActive', {
                        name: v.name,
                        date: String(v.last_active).slice(0, 10),
                        defaultValue: '{{name}} · not counted (last active {{date}})',
                      })
                    : t('tools.videoFinding.watched.viewerNotCounted', {
                        name: v.name,
                        defaultValue: '{{name}} · not counted',
                      })}
              </span>
            ))}
          </div>
        ) : null}
        <p className="vrf-show-overview">
          {t('tools.videoFinding.watched.body', {
            defaultValue:
              'Approving moves the file into the recycle bin (Settings → Library Organization sets where and for how long). Nothing is erased outright. The weekly deep scan tidies the server view afterwards.',
          })}
        </p>
        {d.relative_path ? <p className="vrf-show-overview">{d.relative_path}</p> : null}
        <div className="vrf-actions">
          <ViewButton
            kind="movie"
            id={d.movie_id}
            label={t('tools.videoFinding.viewMovie', { defaultValue: 'View movie' })}
          />
        </div>
      </div>
    </div>
  );
}

/** Shelf Life's signals, in the order the score weighs them. */
const SHELF_LIFE_SIGNALS: [string, () => string][] = [
  [
    'watch',
    () => i18nT('tools.videoFinding.shelfLife.signals.watch', { defaultValue: 'Watching' }),
  ],
  [
    'replaceability',
    () =>
      i18nT('tools.videoFinding.shelfLife.signals.replaceability', {
        defaultValue: 'Hard to replace',
      }),
  ],
  [
    'cultural',
    () =>
      i18nT('tools.videoFinding.shelfLife.signals.cultural', { defaultValue: 'Cultural value' }),
  ],
  [
    'size',
    () =>
      i18nT('tools.videoFinding.shelfLife.signals.size', { defaultValue: 'Size for its runtime' }),
  ],
  [
    'requests',
    () => i18nT('tools.videoFinding.shelfLife.signals.requests', { defaultValue: 'Requests' }),
  ],
];

/** Same reading as the score: red argues for cutting, green for keeping. A
 * signal with no data is counted as neutral, so it stays uncoloured. */
export function shelfLifeSignalTone(value: unknown): '' | 'low' | 'mid' | 'high' {
  if (value == null || value === '') return '';
  const v = Math.round(Number(value));
  if (!Number.isFinite(v)) return '';
  if (v < 34) return 'low';
  return v < 67 ? 'mid' : 'high';
}

function ShelfLifeDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  const isShow = d.kind === 'show';
  const signals: Details = d.signals || {};
  const reasons: Details[] = Array.isArray(d.reasons) ? d.reasons : [];
  const kindWord = isShow
    ? t('tools.videoFinding.shelfLife.kindShow', { defaultValue: 'show' })
    : t('tools.videoFinding.shelfLife.kindMovie', { defaultValue: 'movie' });
  return (
    <div className="vrf-show">
      <Poster
        src={d.item_id != null ? `/api/video/poster/${isShow ? 'show' : 'movie'}/${d.item_id}` : ''}
        className="vrf-poster"
        fallback="🗃️"
      />
      <div className="vrf-show-info">
        <div className="vrf-show-title">
          {d.title || '?'}
          {d.year ? ` (${d.year})` : ''}
        </div>
        <div className="vrf-chips">
          <span className="vrf-chip">
            {t('tools.videoFinding.shelfLife.score', {
              score: d.score ?? '?',
              defaultValue: 'Shelf Life {{score}}',
            })}
          </span>
          <span className="vrf-chip">{gb(d.size_bytes)}</span>
        </div>
        {reasons.length ? (
          <ul className="vrf-show-overview">
            {reasons.map((r: Details, i: number) => (
              <li key={i}>{r.text}</li>
            ))}
          </ul>
        ) : null}
        <div className="vrf-chips">
          {SHELF_LIFE_SIGNALS.map(([key, label]) => {
            const tone = shelfLifeSignalTone(signals[key]);
            const value =
              signals[key] == null
                ? t('tools.videoFinding.shelfLife.noData', { defaultValue: 'no data' })
                : String(Math.round(Number(signals[key])));
            return (
              <span
                key={key}
                className={`vrf-chip${tone ? ` vrf-chip--sl-${tone}` : ''}`}
                title={
                  signals[key] == null
                    ? t('tools.videoFinding.shelfLife.neutralTitle', {
                        defaultValue: 'No data, counted as neutral (50)',
                      })
                    : undefined
                }
              >
                {t('tools.videoFinding.shelfLife.signalValue', {
                  label: label(),
                  value,
                  defaultValue: '{{label}}: {{value}}',
                })}
              </span>
            );
          })}
        </div>
        <p className="vrf-show-overview">
          {t('tools.videoFinding.shelfLife.body', {
            kind: kindWord,
            defaultValue:
              'Approving deletes the whole {{kind}} the way Delete Title does: no profile gets it again, the folder goes to the recycle bin, and it is hidden from Discover. You type the title to confirm.',
          })}
        </p>
        <div className="vrf-actions">
          <ViewButton
            kind={isShow ? 'show' : 'movie'}
            id={d.item_id}
            label={
              isShow
                ? t('tools.videoFinding.viewShow', { defaultValue: 'View show' })
                : t('tools.videoFinding.viewMovie', { defaultValue: 'View movie' })
            }
          />
        </div>
      </div>
    </div>
  );
}

function NamingDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  return (
    <>
      <div className="vrf-chips">
        {d.scope ? <span className="vrf-chip">{d.scope}</span> : null}
        {d.size_bytes ? <span className="vrf-chip">{gb(d.size_bytes)}</span> : null}
      </div>
      <p className="vrf-show-overview">
        <strong>{t('tools.videoFinding.naming.now', { defaultValue: 'Now:' })}</strong>{' '}
        {d.current_path || ''}
      </p>
      <p className="vrf-show-overview">
        <strong>{t('tools.videoFinding.naming.becomes', { defaultValue: 'Becomes:' })}</strong>{' '}
        {d.expected_path || ''}
      </p>
      <p className="vrf-show-overview">
        {t('tools.videoFinding.naming.body', {
          defaultValue:
            'Approving renames the file (sidecars and subtitles come along). The server picks the new name up on its next scan. Nothing is ever overwritten.',
        })}
      </p>
    </>
  );
}

const ID_NAMES: Record<string, string> = {
  get imdbid() {
    return i18nT('tools.videoFinding.idNames.imdb', { defaultValue: 'IMDb id' });
  },
  get tmdbid() {
    return i18nT('tools.videoFinding.idNames.tmdb', { defaultValue: 'TMDB id' });
  },
  get tvdbid() {
    return i18nT('tools.videoFinding.idNames.tvdb', { defaultValue: 'TVDB id' });
  },
};

/** a title whose files wait on an id their name uses (one finding per title). */
function NamingIdMissingDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  const kind = d.kind === 'movie' ? 'movie' : 'show';
  const missing: string[] = Array.isArray(d.missing) ? d.missing : [];
  const files = Number(d.files) || 0;
  const sources =
    kind === 'show'
      ? t('tools.videoFinding.namingId.sourcesBoth', { defaultValue: 'TMDB and TVDB' })
      : 'TMDB';
  return (
    <>
      <div className="vrf-chips">
        {missing.map((m) => (
          <span key={m} className="vrf-chip">
            {t('tools.videoFinding.namingId.missingId', {
              id: ID_NAMES[m] || m,
              defaultValue: 'no {{id}}',
            })}
          </span>
        ))}
        <span className="vrf-chip">
          {t('tools.videoFinding.namingId.filesHeld', {
            count: files,
            defaultValue_one: '{{count}} file held',
            defaultValue_other: '{{count}} files held',
          })}
        </span>
      </div>
      {d.example_path ? (
        <p className="vrf-show-overview">
          <strong>
            {t('tools.videoFinding.namingId.example', { defaultValue: 'For example:' })}
          </strong>{' '}
          {d.example_path}
        </p>
      ) : null}
      <p className="vrf-show-overview">
        {t('tools.videoFinding.namingId.body', {
          sources,
          defaultValue:
            "These files keep their names until the id is stored, so the id their names may carry is never stripped. Approving asks {{sources}} for it again. If no source has it, set it on the title's Manage panel, under Matches.",
        })}
      </p>
      <div className="vrf-actions">
        <ViewButton
          kind={kind}
          id={d.title_id}
          label={
            kind === 'show'
              ? t('tools.videoFinding.viewShow', { defaultValue: 'View show' })
              : t('tools.videoFinding.viewMovie', { defaultValue: 'View movie' })
          }
        />
      </div>
    </>
  );
}

function subLabel(missing: Array<string | boolean | null>): string {
  return (
    (missing[0] ? String(missing[0]) : '?').toUpperCase() +
    (missing[1] ? i18nT('tools.videoFinding.subs.hi', { defaultValue: ' HI' }) : '') +
    (missing[2] ? i18nT('tools.videoFinding.subs.forced', { defaultValue: ' forced' }) : '')
  );
}

function SubtitlesDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  const isShow = d.kind === 'show';
  const items: Details[] = d.items || [];
  const chips = (missing: Array<Array<string | boolean | null>> | undefined) =>
    (missing || []).map((m, index) => (
      <span className="vrf-chip vrf-chip--miss" key={index}>
        {subLabel(m)}
      </span>
    ));
  const shown = items.slice(0, 60);
  return (
    <>
      <div className="vrf-show">
        <Poster
          src={
            d.library_id != null
              ? `/api/video/poster/${isShow ? 'show' : 'movie'}/${d.library_id}`
              : ''
          }
          className="vrf-poster"
          fallback="💬"
        />
        <div className="vrf-show-info">
          <div className="vrf-show-title">
            {d.title || '?'} {d.year ? <span className="vrf-mini-year">{d.year}</span> : null}
          </div>
          {isShow ? null : <div className="vrf-chips">{chips(items[0]?.missing)}</div>}
          <p className="vrf-show-overview">
            {t('tools.videoFinding.subs.body', {
              defaultValue:
                'No subtitle file next to the video and no embedded track in these languages. Approving queues them: the subtitle worker fetches them within your daily quota. Nothing is downloaded from here.',
            })}
          </p>
          <div className="vrf-actions">
            <ViewButton
              kind={isShow ? 'show' : 'movie'}
              id={d.library_id}
              label={
                isShow
                  ? t('tools.videoFinding.viewShow', { defaultValue: 'View show' })
                  : t('tools.videoFinding.viewMovie', { defaultValue: 'View movie' })
              }
            />
          </div>
        </div>
      </div>
      {isShow ? (
        <>
          <div className="repair-ep-list">
            {shown.map((item, index) => (
              <div className="repair-ep-row" key={index}>
                <span className="repair-ep-code">{item.label || ''}</span>
                <span className="repair-ep-title">{chips(item.missing)}</span>
              </div>
            ))}
          </div>
          {items.length > shown.length ? (
            <Hint>
              {t('tools.videoFinding.subs.moreEpisodes', {
                count: items.length - shown.length,
                defaultValue: '+{{count}} more episodes',
              })}
            </Hint>
          ) : null}
        </>
      ) : null}
    </>
  );
}

function SimpleEpisodeList({ d }: { d: Details }) {
  const { t } = useTranslation();
  return (
    <>
      <div className="repair-ep-list">
        {(d.episodes || []).map((e: Details, index: number) => (
          <div className="repair-ep-row" key={index}>
            <span className="repair-ep-code">{episodeCode(e.season_number, e.episode_number)}</span>
            <span className="repair-ep-title">{e.title || '—'}</span>
            <span className="repair-ep-date">{e.air_date || ''}</span>
          </div>
        ))}
      </div>
      <Hint>
        {t('tools.videoFinding.episodesHint', {
          defaultValue:
            'Approving sends these to the wishlist. The auto-downloader takes it from there.',
        })}
      </Hint>
    </>
  );
}

// ── the lazy, live-title panels ──────────────────────────────────────────────

function useLiveTitle(kind: 'movie' | 'show' | null, id: number | string | null | undefined) {
  const [state, setState] = useState<{ loading: boolean; data: Details | null }>({
    loading: Boolean(kind && id != null),
    data: null,
  });
  useEffect(() => {
    if (!kind || id === null || id === undefined) {
      setState({ loading: false, data: null });
      return;
    }
    let live = true;
    setState({ loading: true, data: null });
    fetch(`/api/video/detail/${kind}/${id}`, { headers: { Accept: 'application/json' } })
      .then((response) => (response.ok ? response.json() : null))
      .then((data: Details | null) => {
        if (live) setState({ loading: false, data: data && !data.error ? data : null });
      })
      .catch(() => {
        if (live) setState({ loading: false, data: null });
      });
    return () => {
      live = false;
    };
  }, [kind, id]);
  return state;
}

function WrongMatchDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  const kind = d.kind === 'show' ? 'show' : 'movie';
  const reasons: string[] = Array.isArray(d.reasons) ? d.reasons : [];
  const wrong = d.wrong_title ? `${d.wrong_title}${d.wrong_year ? ` (${d.wrong_year})` : ''}` : '?';
  const foundBy =
    d.found_by || t('tools.videoFinding.wrongMatch.foundByFallback', { defaultValue: 'details' });
  return (
    <>
      <div className="vrf-show-title">
        {d.title || '?'}
        {d.year ? <span className="vrf-show-year"> ({d.year})</span> : null}
      </div>
      <div className="vrf-chips">
        <span className="vrf-chip vrf-chip--miss">
          {t('tools.videoFinding.wrongMatch.matchedTo', {
            wrong,
            defaultValue: 'matched to {{wrong}}',
          })}
        </span>
        {d.imdb_id ? (
          <span className="vrf-chip">
            {t('tools.videoFinding.wrongMatch.yourImdbId', {
              id: d.imdb_id,
              defaultValue: 'your IMDb id {{id}}',
            })}
          </span>
        ) : null}
        {reasons.map((r) => (
          <span key={r} className="vrf-chip">
            {r}
          </span>
        ))}
      </div>
      <p className="vrf-show-overview">
        {d.right_tmdb_id != null
          ? t('tools.videoFinding.wrongMatch.pointsAt', {
              tmdbId: d.right_tmdb_id,
              foundBy,
              defaultValue:
                'Approving points it at TMDB {{tmdbId}}, found by its {{foundBy}}, the same as Fix match.',
            })
          : t('tools.videoFinding.wrongMatch.noSureMatch', {
              defaultValue:
                'No sure match was found. Approving clears the wrong one so it reads unmatched, then Fix match on its page picks the right title.',
            })}
      </p>
      <div className="vrf-actions">
        <ViewButton
          kind={kind}
          id={d.item_id}
          label={
            kind === 'show'
              ? t('tools.videoFinding.viewShow', { defaultValue: 'View show' })
              : t('tools.videoFinding.viewMovie', { defaultValue: 'View movie' })
          }
        />
      </div>
    </>
  );
}

function RawDetails({ d }: { d: Details }) {
  return <pre className="repair-finding-json">{JSON.stringify(d, null, 2)}</pre>;
}

function MissingEpisodesDetail({ d }: { d: Details }) {
  const { t } = useTranslation();
  const { loading, data: show } = useLiveTitle(d.show_id != null ? 'show' : null, d.show_id);
  if (loading) {
    return (
      <div className="repair-loading">
        {t('tools.videoFinding.loading', { defaultValue: 'Loading details…' })}
      </div>
    );
  }
  if (!show) return <SimpleEpisodeList d={d} />;

  const missing = new Set(
    (d.episodes || []).map((e: Details) => `${e.season_number}:${e.episode_number}`),
  );
  const sub = [
    show.network,
    show.status ? show.status.charAt(0).toUpperCase() + show.status.slice(1) : null,
    show.content_rating,
  ].filter(Boolean);
  const seasons = (show.seasons || [])
    .map((season: Details) => ({
      season,
      eps: (season.episodes || []).filter((e: Details) =>
        missing.has(`${season.season_number}:${e.episode_number}`),
      ),
    }))
    .filter((entry: { eps: Details[] }) => entry.eps.length > 0);

  return (
    <>
      <div className="vrf-show">
        <Poster
          src={show.has_poster ? `/api/video/poster/show/${show.id}` : ''}
          className="vrf-poster"
          fallback="📺"
        />
        <div className="vrf-show-info">
          <div className="vrf-show-title">
            {show.title}
            {show.year ? <span className="vrf-show-year"> ({show.year})</span> : null}
          </div>
          {sub.length ? <div className="vrf-show-sub">{sub.join(' · ')}</div> : null}
          <div className="vrf-chips">
            <span className="vrf-chip vrf-chip--miss">
              {t('tools.videoFinding.missingCount', {
                count: d.count || (d.episodes || []).length,
                defaultValue: '{{count}} missing',
              })}
            </span>
            {show.episode_total ? (
              <span className="vrf-chip">
                {t('tools.videoFinding.ownedCount', {
                  owned: show.episode_owned || 0,
                  total: show.episode_total,
                  defaultValue: '{{owned}} / {{total}} owned',
                })}
              </span>
            ) : null}
            {show.first_air_date ? (
              <span className="vrf-chip">
                {String(show.first_air_date).slice(0, 4)}
                {show.last_air_date ? `–${String(show.last_air_date).slice(0, 4)}` : ''}
              </span>
            ) : null}
          </div>
          {show.overview ? <p className="vrf-show-overview">{show.overview}</p> : null}
          <div className="vrf-actions">
            <ViewButton
              kind="show"
              id={show.id}
              label={t('tools.videoFinding.viewShow', { defaultValue: 'View show' })}
            />
          </div>
        </div>
      </div>
      {seasons.length ? (
        seasons.map(({ season, eps }: { season: Details; eps: Details[] }) => (
          <div className="vrf-season" key={season.season_number}>
            <div className="vrf-season-head">
              <Poster
                src={
                  season.has_poster && season.id != null
                    ? `/api/video/poster/season/${season.id}`
                    : ''
                }
                className="vrf-season-poster"
                fallback={season.season_number === 0 ? '⭐' : `S${season.season_number}`}
              />
              <span className="vrf-season-name">{season.title}</span>
              <span className="vrf-season-count">
                {t('tools.videoFinding.missingSeasonCount', {
                  missing: eps.length,
                  total: season.episode_total || eps.length,
                  defaultValue: '{{missing}} missing of {{total}}',
                })}
              </span>
            </div>
            <div className="vrf-eps">
              {eps.map((e) => (
                <div className="vrf-ep" key={e.episode_number}>
                  <Poster
                    src={
                      e.has_still && e.id != null ? `/api/video/poster/episode/${e.id}?w=500` : ''
                    }
                    className="vrf-ep-still"
                    fallback="▷"
                  />
                  <div className="vrf-ep-body">
                    <div className="vrf-ep-head">
                      <span className="vrf-ep-code">
                        {episodeCode(season.season_number, e.episode_number)}
                      </span>
                      <span className="vrf-ep-title">
                        {e.title ||
                          t('tools.videoFinding.episodeFallback', {
                            number: e.episode_number,
                            defaultValue: 'Episode {{number}}',
                          })}
                      </span>
                      {e.owned ? (
                        <span className="vrf-chip vrf-chip--got">
                          {t('tools.videoFinding.gotItSince', { defaultValue: '✓ got it since' })}
                        </span>
                      ) : null}
                      <span className="vrf-ep-date">{e.air_date || ''}</span>
                    </div>
                    {e.overview ? <p className="vrf-ep-overview">{e.overview}</p> : null}
                  </div>
                </div>
              ))}
            </div>
          </div>
        ))
      ) : (
        <Hint>
          {t('tools.videoFinding.missingStaleHint', {
            defaultValue:
              'These episodes are no longer in the library listing. Re-run the job to refresh this finding.',
          })}
        </Hint>
      )}
      <Hint>
        {t('tools.videoFinding.missingWishlistHint', {
          defaultValue:
            'Approving sends every listed episode to the wishlist. The auto-downloader takes it from there.',
        })}
      </Hint>
    </>
  );
}

/** an episode-level finding (quality or broken). the vanilla called a panel
 *  function here that was never defined, so these rows threw on open. */
function EpisodeQualityPanel({ d, quality = true }: { d: Details; quality?: boolean }) {
  const { t } = useTranslation();
  const file: Details = d.file || {};
  return (
    <>
      <div className="vrf-show">
        <Poster
          src={d.show_id != null ? `/api/video/poster/show/${d.show_id}` : ''}
          className="vrf-poster"
          fallback="📺"
        />
        <div className="vrf-show-info">
          <div className="vrf-show-title">
            {d.show_title || d.title || '?'} {episodeCode(d.season_number, d.episode_number)}
          </div>
          {d.episode_title ? <div className="vrf-show-sub">{d.episode_title}</div> : null}
          {quality ? (
            <div className="vrf-chips">
              <span className="vrf-chip vrf-chip--miss">
                {t('tools.videoFinding.now', {
                  resolution: file.resolution || '?',
                  defaultValue: 'now: {{resolution}}',
                })}
              </span>
              <span className="vrf-chip">
                {t('tools.videoFinding.cutoff', {
                  cutoff: d.cutoff || '?',
                  defaultValue: 'cutoff: {{cutoff}}',
                })}
              </span>
            </div>
          ) : (
            <div className="vrf-chips">
              <span className="vrf-chip vrf-chip--miss">
                {d.reason || t('tools.videoFinding.suspect', { defaultValue: 'suspect' })}
              </span>
            </div>
          )}
          <div className="vrf-actions">
            <ViewButton
              kind="show"
              id={d.show_id}
              label={t('tools.videoFinding.viewShow', { defaultValue: 'View show' })}
            />
          </div>
        </div>
      </div>
      {quality ? <FileCard file={file} /> : null}
    </>
  );
}

function MoviePanel({ finding, d }: { finding: RepairFinding; d: Details }) {
  const { t } = useTranslation();
  const { loading, data: movie } = useLiveTitle(d.movie_id != null ? 'movie' : null, d.movie_id);
  if (d.movie_id == null) {
    if (finding.finding_type === 'quality_upgrade' && d.kind === 'episode') {
      return <EpisodeQualityPanel d={d} />;
    }
    if (finding.finding_type === 'broken_file' && d.episode_id != null) {
      return (
        <>
          <EpisodeQualityPanel d={d} quality={false} />
          <BrokenBody d={d} />
        </>
      );
    }
    return <RawDetails d={d} />;
  }
  if (loading) {
    return (
      <div className="repair-loading">
        {t('tools.videoFinding.loading', { defaultValue: 'Loading details…' })}
      </div>
    );
  }
  if (!movie) return <RawDetails d={d} />;

  const sub = [
    movie.studio,
    movie.content_rating,
    movie.runtime_minutes
      ? t('tools.videoFinding.runtimeMinutes', {
          minutes: movie.runtime_minutes,
          defaultValue: '{{minutes}} min',
        })
      : null,
  ].filter(Boolean);
  const chips: React.ReactNode[] = [];
  let body: React.ReactNode = null;
  if (finding.finding_type === 'quality_upgrade') {
    const file: Details = d.file || {};
    chips.push(
      <span className="vrf-chip vrf-chip--miss" key="now">
        {t('tools.videoFinding.now', {
          resolution: file.resolution || '?',
          defaultValue: 'now: {{resolution}}',
        })}
      </span>,
      <span className="vrf-chip" key="cut">
        {t('tools.videoFinding.cutoff', {
          cutoff: d.cutoff || '?',
          defaultValue: 'cutoff: {{cutoff}}',
        })}
      </span>,
    );
    body = <FileCard file={file} />;
  } else if (finding.finding_type === 'broken_file') {
    chips.push(
      <span className="vrf-chip vrf-chip--miss" key="why">
        {d.reason || t('tools.videoFinding.suspect', { defaultValue: 'suspect' })}
      </span>,
    );
    body = <BrokenBody d={d} />;
  } else if (finding.finding_type === 'metadata_gap') {
    for (const gap of d.gaps || []) {
      chips.push(
        <span className="vrf-chip vrf-chip--miss" key={gap}>
          {GAP_LABELS[gap] || gap}
        </span>,
      );
    }
  }
  return (
    <>
      <div className="vrf-show">
        <Poster
          src={movie.has_poster ? `/api/video/poster/movie/${movie.id}` : ''}
          className="vrf-poster"
          fallback="🎬"
        />
        <div className="vrf-show-info">
          <div className="vrf-show-title">
            {movie.title}
            {movie.year ? <span className="vrf-show-year"> ({movie.year})</span> : null}
          </div>
          {sub.length ? <div className="vrf-show-sub">{sub.join(' · ')}</div> : null}
          <div className="vrf-chips">{chips}</div>
          {movie.overview ? <p className="vrf-show-overview">{movie.overview}</p> : null}
          <div className="vrf-actions">
            <ViewButton
              kind="movie"
              id={movie.id}
              label={t('tools.videoFinding.viewMovie', { defaultValue: 'View movie' })}
            />
          </div>
        </div>
      </div>
      {body}
    </>
  );
}

function BrokenBody({ d }: { d: Details }) {
  const { t } = useTranslation();
  if (!d.expected_seconds) return <FileCard file={d.file} />;
  const pct = Math.min(100, Math.round((100 * (d.actual_seconds || 0)) / d.expected_seconds));
  return (
    <>
      <div className="vrf-runtime">
        <div className="vrf-runtime-fill" style={{ width: `${pct}%` }} />
      </div>
      <div className="vrf-runtime-label">
        {t('tools.videoFinding.brokenRuntime', {
          actual: Math.round((d.actual_seconds || 0) / 60),
          expected: Math.round(d.expected_seconds / 60),
          defaultValue: 'file runs {{actual}} of {{expected}} minutes',
        })}
      </div>
      <FileCard file={d.file} />
    </>
  );
}

// ── entry ────────────────────────────────────────────────────────────────────

export interface VideoFindingDetailProps {
  finding: RepairFinding;
  /** a non-default fix (the ghost's Forget) rides the same fix endpoint. */
  onFixAction?: (finding: RepairFinding, action: string) => void;
}

export function VideoFindingDetail({ finding, onFixAction }: VideoFindingDetailProps) {
  const d: Details = finding.details || {};
  const type = finding.finding_type;
  let body: React.ReactNode;
  if (type === 'missing_episodes') body = <MissingEpisodesDetail d={d} />;
  else if (LAZY_TYPES.has(type)) body = <MoviePanel finding={finding} d={d} />;
  else if (type === 'incomplete_collection') body = <CollectionDetail d={d} />;
  else if (type === 'duplicate_movie' || type === 'duplicate_episode')
    body = <DuplicateDetail d={d} />;
  else if (type === 'stale_wishlist') body = <StaleWishlistDetail d={d} />;
  else if (type === 'youtube_ghost')
    body = <GhostDetail finding={finding} onFixAction={onFixAction} />;
  else if (type === 'youtube_mass_missing') body = <MassMissingDetail d={d} />;
  else if (type === 'watched_cleanup') body = <WatchedDetail d={d} />;
  else if (type === 'shelf_life') body = <ShelfLifeDetail d={d} />;
  else if (type === 'naming_mismatch') body = <NamingDetail d={d} />;
  else if (type === 'naming_id_missing') body = <NamingIdMissingDetail d={d} />;
  else if (type === 'missing_subtitles') body = <SubtitlesDetail d={d} />;
  else if (type === 'wrong_match') body = <WrongMatchDetail d={d} />;
  else body = <RawDetails d={d} />;
  return (
    <div className="vrf-detail" data-video-finding-type={type}>
      {body}
    </div>
  );
}
