import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { ActionMenu, type ActionMenuItem } from '@/routes/artist-detail/-ui/action-menu';

import type { VideoEpisode, VideoMovieItem, VideoSeason, VideoShowItem } from '../-video.types';

import {
  type VideoActionTarget,
  type VideoDiagKey,
  videoDiagnosticsQueryOptions,
  videoEpisodeInfoQueryOptions,
  videoShowInfoQueryOptions,
  youtubeVideoInfoQueryOptions,
} from '../-video.api';
import {
  VIDEO_STATUS,
  VIDEO_STUCK_ZONES,
  type VideoZoneKind,
  compactCount,
  describeVideoRow,
  diagModel,
  failWhy,
  fmtDate,
  fmtDuration,
  initials,
  isFailingItem,
  liveStatus,
  movieTarget,
  rowZone,
  showEpisodes,
  sized,
  videoZoneCopy,
  ytImg,
} from '../-video.helpers';
import { type VideoWishlistActions, canSearch, forOwner, targetKey } from '../-video.use-actions';
import { NebulaSheet } from './nebula-parts';

/** open a title, person or channel page on the video side. */
export function openVideoDetail(kind: string, id: number | string, source?: string): void {
  window.SoulSyncVideo?.openDetail?.({ kind, id, source });
}

/* ── the diagnostics drawer ────────────────────────────────────────────── */

/** "why is this stuck", in place: ids, landing folder, and every release the last search judged. */
export function VideoDiagDrawer({ diagKey }: { diagKey: VideoDiagKey }) {
  const { t } = useTranslation();
  const query = useQuery(videoDiagnosticsQueryOptions(diagKey));
  if (query.isPending)
    return (
      <div className="wlp-diag wlp-diag--note">
        {t('wishlist.videoSheets.diagDrawer.reading', { defaultValue: 'Reading the last search…' })}
      </div>
    );
  if (query.isError)
    return (
      <div className="wlp-diag wlp-diag--note">
        {t('wishlist.videoSheets.diagDrawer.readFailed', {
          defaultValue: 'Could not read the diagnostics.',
        })}
      </div>
    );
  if (!query.data?.success)
    return (
      <div className="wlp-diag wlp-diag--note">
        {t('wishlist.videoSheets.diagDrawer.nothingRecorded', {
          defaultValue: 'Nothing recorded for this row yet.',
        })}
      </div>
    );
  const model = diagModel(query.data);
  return (
    <div className="wlp-diag" data-testid="video-diag">
      <dl className="wlp-diag-grid">
        {model.lines.map((line, i) => (
          <div
            key={`${line.k}-${i}`}
            className={`wlp-diag-line${line.tone ? ` is-${line.tone}` : ''}`}
          >
            <dt>{line.k}</dt>
            <dd>{line.v}</dd>
          </div>
        ))}
      </dl>
      {model.sources.map((src) => (
        <div key={src.head} className="wlp-diag-src">
          <div className="wlp-diag-src-head">{src.head}</div>
          {src.releases.length ? (
            src.releases.map((rel, i) => (
              <div key={`${rel.title}-${i}`} className={`wlp-diag-rel${rel.ok ? ' is-ok' : ''}`}>
                <span className="wlp-diag-rel-t">{rel.title}</span>
                <span className="wlp-diag-rel-w">{rel.verdict}</span>
              </div>
            ))
          ) : (
            <div className="wlp-diag-rel is-none">
              {t('wishlist.videoSheets.diagDrawer.noReleases', {
                defaultValue:
                  'no releases recorded — this row has not been searched since receipts were added',
              })}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

/* ── shared bits ───────────────────────────────────────────────────────── */

function StatusPill({
  zone,
  label,
  title,
}: {
  zone: VideoZoneKind;
  label: string;
  title?: string;
}) {
  const tone = VIDEO_STUCK_ZONES.has(zone)
    ? ' is-stuck'
    : zone === 'downloading'
      ? ' is-live'
      : zone === 'done'
        ? ' is-done'
        : '';
  return (
    <span className={`wlp-sheet-pill${tone}`} title={title}>
      {label}
    </span>
  );
}

function MoreMenu({ label, items }: { label: string; items: ActionMenuItem[] }) {
  if (!items.length) return null;
  return (
    <ActionMenu
      className="wlp-menu"
      items={items}
      trigger={(props) => (
        <button
          type="button"
          className="wlp-sheet-x wlp-sheet-more"
          title={label}
          aria-label={label}
          {...props}
          ref={props.ref as (el: HTMLButtonElement | null) => void}
        >
          ⋯
        </button>
      )}
    />
  );
}

function stuckCallout(
  rows: { row: VideoEpisode | VideoMovieItem; muted?: boolean; youtube?: boolean }[],
  youtube: boolean,
): { headline: string; detail: string } | null {
  const stuck = rows
    .map((r) => describeVideoRow(r.row, { muted: r.muted, youtube: r.youtube }))
    .filter((d) => VIDEO_STUCK_ZONES.has(d.zone));
  if (stuck.length === 0) return null;
  if (stuck.length === 1) return { headline: stuck[0].headline, detail: stuck[0].detail };
  const byZone = new Map<VideoZoneKind, number>();
  for (const d of stuck) byZone.set(d.zone, (byZone.get(d.zone) ?? 0) + 1);
  const parts = [...byZone.entries()].map(
    ([zone, n]) => `${n} ${videoZoneCopy(zone).title.toLowerCase()}`,
  );
  return {
    headline: youtube
      ? i18nT('wishlist.videoSheets.stuckCallout.headlineVideos', {
          count: stuck.length,
          defaultValue: '{{count}} videos stuck',
        })
      : i18nT('wishlist.videoSheets.stuckCallout.headlineEpisodes', {
          count: stuck.length,
          defaultValue: '{{count}} episodes stuck',
        }),
    detail: i18nT('wishlist.videoSheets.stuckCallout.detail', {
      defaultValue: '{{parts}}. Open one to see what the last search found.',
      parts: parts.join(', '),
    }).replace(/^./, (c) => c.toUpperCase()),
  };
}

/** #2560: whose wish a search in everyone's view is for. the first one
 *  until you pick, and the pick shows when there's more than one */
function useWishOwner(item: { wanted_by?: number[]; wanted_by_names?: string[] }) {
  const { t } = useTranslation();
  const owners = (item.wanted_by ?? []).map((id, i) => ({
    id,
    name:
      item.wanted_by_names?.[i] ||
      t('wishlist.videoSheets.ownerPick.profileFallback', {
        defaultValue: 'Profile {{id}}',
        id,
      }),
  }));
  const [picked, setPicked] = useState<number | null>(null);
  const owner = owners.some((o) => o.id === picked) ? picked : (owners[0]?.id ?? null);
  return { owners, owner, setOwner: setPicked };
}

function OwnerPick({
  owners,
  owner,
  onPick,
}: {
  owners: { id: number; name: string }[];
  owner: number | null;
  onPick: (id: number) => void;
}) {
  const { t } = useTranslation();
  if (owners.length < 2) return null;
  return (
    <label className="wlp-sheet-owner">
      <span>{t('wishlist.videoSheets.ownerPick.for', { defaultValue: 'For' })}</span>
      <select
        aria-label={t('wishlist.videoSheets.ownerPick.whoseWishAria', {
          defaultValue: 'Whose wish to search',
        })}
        value={owner ?? ''}
        onChange={(e) => onPick(Number(e.target.value))}
      >
        {owners.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
          </option>
        ))}
      </select>
    </label>
  );
}

/* ── movie ─────────────────────────────────────────────────────────────── */

export function VideoMovieSheet({
  movie,
  actions,
  onClose,
}: {
  movie: VideoMovieItem;
  actions: VideoWishlistActions;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [showDiag, setShowDiag] = useState(false);
  const { owners, owner, setOwner } = useWishOwner(movie);
  const act = forOwner(actions, owner);
  const searches = canSearch(actions);
  const target = movieTarget(movie);
  const st = liveStatus(movie);
  const desc = describeVideoRow(movie);
  const stuck = VIDEO_STUCK_ZONES.has(desc.zone);
  const owned = movie.library_id != null;
  const meta = [
    movie.video_library_name,
    movie.year,
    movie.upgrade_from
      ? t('wishlist.videoSheets.movieSheet.upgradeFrom', {
          defaultValue: '⇪ from {{from}}',
          from: movie.upgrade_from,
        })
      : owned
        ? t('wishlist.common.inLibrary', { defaultValue: 'In library' })
        : null,
    VIDEO_STATUS[st],
  ]
    .filter(Boolean)
    .join(' · ');

  return (
    <NebulaSheet
      label={t('wishlist.videoSheets.shared.panelLabel', {
        defaultValue: '{{title}} on the wishlist',
        title: movie.title,
      })}
      image={sized(movie.poster_url || '', 342)}
      avatarShape="poster"
      avatarFallback={initials(movie.title)}
      name={movie.title}
      meta={<span className={stuck ? 'wlp-sheet-stuck' : undefined}>{meta}</span>}
      callout={stuck ? { headline: desc.headline, detail: desc.detail } : null}
      onClose={onClose}
      closeLabel={t('wishlist.videoSheets.movieSheet.closeLabel', {
        defaultValue: 'Close movie panel',
      })}
      actions={
        <>
          {searches && st !== 'downloading' ? (
            <OwnerPick owners={owners} owner={owner} onPick={setOwner} />
          ) : null}
          {searches && st !== 'downloading' ? (
            <button
              type="button"
              className="wlp-btn wlp-btn--primary wlp-sheet-primary"
              disabled={actions.isBusy(targetKey('hunt', target))}
              title={t('wishlist.videoSheets.movieSheet.searchTitle', {
                defaultValue: 'Search now, past the release window',
              })}
              onClick={() => void act.searchNow(target)}
            >
              {t('wishlist.common.searchNow', { defaultValue: 'Search now' })}
            </button>
          ) : null}
          {searches && st !== 'downloading' ? (
            <button
              type="button"
              className="wlp-btn wlp-sheet-ghost"
              title={t('wishlist.common.manualSearch', {
                defaultValue: 'Manual search — pick a release',
              })}
              onClick={() => actions.pickMovie(movie)}
            >
              {t('wishlist.videoSheets.shared.pickRelease', { defaultValue: 'Pick a release' })}
            </button>
          ) : null}
          {searches && isFailingItem(movie) ? (
            <button
              type="button"
              className="wlp-btn wlp-sheet-ghost"
              disabled={actions.isBusy(targetKey('retry', target))}
              title={t('wishlist.videoSheets.movieSheet.retryTitle', {
                defaultValue: 'Clear the backoff and search every source now',
              })}
              onClick={() => void act.retry(target)}
            >
              {t('wishlist.videoSheets.shared.retryAllSources', {
                defaultValue: 'Retry with all sources',
              })}
            </button>
          ) : null}
          <button
            type="button"
            className="wlp-btn wlp-sheet-ghost"
            onClick={() =>
              openVideoDetail(
                'movie',
                owned ? (movie.library_id as number) : movie.tmdb_id,
                owned ? 'library' : 'tmdb',
              )
            }
          >
            {t('wishlist.videoSheets.movieSheet.openMovie', { defaultValue: 'Open movie' })}
          </button>
        </>
      }
    >
      {(Number(movie.search_attempts) || 0) > 0 ? (
        <section className="wlp-sheet-album">
          <button
            type="button"
            className="wlp-sheet-disclose"
            aria-expanded={showDiag}
            title={failWhy(movie, Number(movie.search_attempts) || 0)}
            onClick={() => setShowDiag((v) => !v)}
          >
            {showDiag
              ? t('wishlist.videoSheets.movieSheet.hideLastSearch', {
                  defaultValue: 'Hide the last search',
                })
              : t('wishlist.videoSheets.movieSheet.lastSearchFound', {
                  defaultValue: 'What the last search found',
                })}
          </button>
          {showDiag ? (
            <VideoDiagDrawer diagKey={{ kind: 'movie', tmdb_id: movie.tmdb_id }} />
          ) : null}
        </section>
      ) : null}
      {actions.readOnly ? null : (
        <button
          type="button"
          className="wlp-sheet-remove"
          aria-label={t('wishlist.videoSheets.shared.removeTitleAria', {
            defaultValue: 'Remove {{title}} from the wishlist',
            title: movie.title,
          })}
          disabled={actions.isBusy(targetKey('rm', target))}
          onClick={() => void actions.remove(target)}
        >
          {t('wishlist.common.removeFromWishlist', { defaultValue: 'Remove from wishlist' })}
        </button>
      )}
    </NebulaSheet>
  );
}

/* ── tv show + youtube channel ─────────────────────────────────────────── */

/**
 * one show's or channel's panel. a youtube channel is shaped like a show
 * (year = season, video = episode), so one panel serves both; the verbs differ.
 */
export function VideoShowSheet({
  show,
  actions,
  onClose,
}: {
  show: VideoShowItem;
  actions: VideoWishlistActions;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const youtube = show.source === 'youtube';
  const img = (u: string | null | undefined) => (youtube ? ytImg(u) : u);
  const poster =
    show.poster_url || (youtube && show.seasons?.[0] ? show.seasons[0].poster_url : null);
  const eps = showEpisodes(show);
  const callout = stuckCallout(
    eps.map((row) => ({ row, muted: show.muted, youtube })),
    youtube,
  );
  const stuckCount = eps.filter((e) =>
    VIDEO_STUCK_ZONES.has(rowZone(e, { muted: show.muted, youtube })),
  ).length;
  const showTarget: VideoActionTarget = { scope: 'show', tmdb_id: show.tmdb_id };
  const { owners, owner, setOwner } = useWishOwner(show);
  const act = forOwner(actions, owner);
  const searches = canSearch(actions);
  const openPage = () =>
    youtube
      ? openVideoDetail('channel', show.youtube_id || '', 'youtube')
      : openVideoDetail(
          'show',
          show.library_id != null ? show.library_id : show.tmdb_id,
          show.library_id != null ? 'library' : 'tmdb',
        );

  return (
    <NebulaSheet
      label={t('wishlist.videoSheets.shared.panelLabel', {
        defaultValue: '{{title}} on the wishlist',
        title: show.title,
      })}
      image={sized(img(poster) || '', 342)}
      avatarFallback={initials(show.title)}
      name={show.title}
      meta={
        <>
          {youtube
            ? t('wishlist.videoSheets.showSheet.wantedVideos', {
                count: show.wanted,
                defaultValue_one: '{{count}} video wanted',
                defaultValue_other: '{{count}} videos wanted',
              })
            : t('wishlist.videoSheets.showSheet.wantedEpisodes', {
                count: show.wanted,
                defaultValue_one: '{{count}} episode wanted',
                defaultValue_other: '{{count}} episodes wanted',
              })}
          {show.done
            ? t('wishlist.videoSheets.showSheet.doneSuffix', {
                defaultValue: ' · {{count}} done',
                count: show.done,
              })
            : ''}
          {show.muted
            ? t('wishlist.videoSheets.showSheet.notFollowed', { defaultValue: ' · not followed' })
            : ''}
          {stuckCount > 0 ? (
            <span className="wlp-sheet-stuck">
              {t('wishlist.videoSheets.showSheet.stuckSuffix', {
                defaultValue: ' · {{count}} stuck',
                count: stuckCount,
              })}
            </span>
          ) : null}
        </>
      }
      callout={callout}
      onClose={onClose}
      closeLabel={
        youtube
          ? t('wishlist.videoSheets.showSheet.closeChannelLabel', {
              defaultValue: 'Close channel panel',
            })
          : t('wishlist.videoSheets.showSheet.closeShowLabel', {
              defaultValue: 'Close show panel',
            })
      }
      actions={
        youtube ? (
          <button
            type="button"
            className="wlp-btn wlp-btn--primary wlp-sheet-primary"
            onClick={openPage}
          >
            {t('wishlist.videoSheets.showSheet.openChannel', { defaultValue: 'Open channel' })}
          </button>
        ) : (
          <>
            {searches ? <OwnerPick owners={owners} owner={owner} onPick={setOwner} /> : null}
            {searches ? (
              <button
                type="button"
                className="wlp-btn wlp-btn--primary wlp-sheet-primary"
                disabled={actions.isBusy(targetKey('hunt', showTarget))}
                title={t('wishlist.videoSheets.showSheet.searchAllTitle', {
                  defaultValue: 'Search every wanted episode now, past the release window',
                })}
                onClick={() => void act.searchNow(showTarget)}
              >
                {show.wanted === 1
                  ? t('wishlist.common.searchNow', { defaultValue: 'Search now' })
                  : t('wishlist.videoSheets.showSheet.searchAllCount', {
                      defaultValue: 'Search all {{count}} now',
                      count: show.wanted,
                    })}
              </button>
            ) : null}
            {searches && stuckCount > 0 ? (
              <button
                type="button"
                className="wlp-btn wlp-sheet-ghost"
                disabled={actions.isBusy(targetKey('retry', showTarget))}
                title={t('wishlist.videoSheets.showSheet.retryTitle', {
                  defaultValue: 'Clear the backoff on every episode and search every source now',
                })}
                onClick={() => void act.retry(showTarget)}
              >
                {t('wishlist.videoSheets.shared.retryAllSources', {
                  defaultValue: 'Retry with all sources',
                })}
              </button>
            ) : null}
            <button type="button" className="wlp-btn wlp-sheet-ghost" onClick={openPage}>
              {t('wishlist.videoSheets.showSheet.openShow', { defaultValue: 'Open show' })}
            </button>
          </>
        )
      }
    >
      {!youtube ? <ShowAbout show={show} /> : null}
      {(show.seasons || []).map((season) => (
        <SeasonBlock
          key={season.season_number}
          show={show}
          season={season}
          youtube={youtube}
          actions={act}
        />
      ))}
      {actions.readOnly ? null : (
        <button
          type="button"
          className="wlp-sheet-remove"
          aria-label={t('wishlist.videoSheets.shared.removeTitleAria', {
            defaultValue: 'Remove {{title}} from the wishlist',
            title: show.title,
          })}
          disabled={actions.isBusy(
            targetKey('rm', youtube ? `channel:${show.youtube_id}` : showTarget),
          )}
          onClick={() =>
            youtube
              ? void actions.removeChannel(show)
              : void actions.remove(
                  showTarget,
                  t('wishlist.videoSheets.showSheet.removeAllConfirm', {
                    count: show.wanted,
                    defaultValue_one:
                      'Remove all {{count}} episode of "{{title}}" from the wishlist?',
                    defaultValue_other:
                      'Remove all {{count}} episodes of "{{title}}" from the wishlist?',
                    title: show.title,
                  }),
                )
          }
        >
          {youtube
            ? t('wishlist.videoSheets.showSheet.unfollowChannel', {
                defaultValue: 'Unfollow and remove channel',
              })
            : t('wishlist.videoSheets.showSheet.removeShow', {
                defaultValue: 'Remove show from wishlist',
              })}
        </button>
      )}
    </NebulaSheet>
  );
}

/** the show's synopsis and cast, loaded when the panel opens. */
function ShowAbout({ show }: { show: VideoShowItem }) {
  const info = useQuery(videoShowInfoQueryOptions(show));
  const overview = info.data?.overview || '';
  const cast = (info.data?.cast || []).slice(0, 8);
  if (!overview && cast.length === 0) return null;
  return (
    <section className="wlp-sheet-about">
      {overview ? <p className="wlp-sheet-overview">{overview}</p> : null}
      {cast.length ? <CastRow cast={cast} /> : null}
    </section>
  );
}

function CastRow({
  cast,
}: {
  cast: { tmdb_id?: number; name: string; character?: string | null; photo?: string | null }[];
}) {
  const { t } = useTranslation();
  return (
    <div
      className="wlp-cast"
      aria-label={t('wishlist.videoSheets.cast.aria', { defaultValue: 'Cast' })}
    >
      {cast.map((c) => (
        <button
          key={`${c.tmdb_id ?? c.name}`}
          type="button"
          className="wlp-cast-member"
          title={`${c.name}${c.character ? ` — ${c.character}` : ''}`}
          onClick={() => c.tmdb_id != null && openVideoDetail('person', c.tmdb_id, 'tmdb')}
        >
          <span className="wlp-cast-img">
            <span className="wlp-cast-ini">{initials(c.name)}</span>
            {c.photo ? <img src={c.photo} alt="" loading="lazy" /> : null}
          </span>
          <span className="wlp-cast-name">{c.name}</span>
        </button>
      ))}
    </div>
  );
}

function SeasonBlock({
  show,
  season,
  youtube,
  actions,
}: {
  show: VideoShowItem;
  season: VideoSeason;
  youtube: boolean;
  actions: VideoWishlistActions;
}) {
  const { t } = useTranslation();
  const img = (u: string | null | undefined) => (youtube ? ytImg(u) : u);
  const posterUrl = season.poster_url || show.poster_url || null;
  const n = season.episodes.length;
  const name = youtube
    ? season.season_number
      ? String(season.season_number)
      : t('wishlist.videoSheets.seasonBlock.undated', { defaultValue: 'Undated' })
    : t('wishlist.videoSheets.seasonBlock.seasonName', {
        defaultValue: 'Season {{number}}',
        number: season.season_number,
      });
  const seasonTarget: VideoActionTarget = {
    scope: 'season',
    tmdb_id: show.tmdb_id,
    season_number: season.season_number,
  };
  const ytIds = season.episodes.map((e) => e.source_id).filter((x): x is string => Boolean(x));

  return (
    <section className="wlp-sheet-album" data-season={season.season_number}>
      <div className="wlp-sheet-album-head">
        {posterUrl ? (
          <img
            className="wlp-sheet-cover"
            src={sized(img(posterUrl), 342) || ''}
            alt=""
            loading="lazy"
          />
        ) : (
          <div className="wlp-sheet-cover wlp-sheet-cover--ph" aria-hidden="true">
            ▶
          </div>
        )}
        <div className="wlp-sheet-album-id">
          <div className="wlp-sheet-album-name">{name}</div>
          <div className="wlp-sheet-album-count">
            {youtube
              ? t('wishlist.videoSheets.seasonBlock.videoCount', {
                  count: n,
                  defaultValue_one: '{{count}} video',
                  defaultValue_other: '{{count}} videos',
                })
              : t('wishlist.videoSheets.seasonBlock.episodeCount', {
                  count: n,
                  defaultValue_one: '{{count}} episode',
                  defaultValue_other: '{{count}} episodes',
                })}
          </div>
        </div>
        {!youtube && canSearch(actions) ? (
          <button
            type="button"
            className="wlp-sheet-chip"
            disabled={actions.isBusy(targetKey('hunt', seasonTarget))}
            title={t('wishlist.videoSheets.seasonBlock.searchTitle', {
              defaultValue: 'Search this season now',
            })}
            aria-label={t('wishlist.videoSheets.shared.searchNowAria', {
              defaultValue: 'Search {{name}} now',
              name,
            })}
            onClick={() => void actions.searchNow(seasonTarget)}
          >
            {t('common.action.search', { defaultValue: 'Search' })}
          </button>
        ) : null}
        {!youtube && canSearch(actions) ? (
          <MoreMenu
            label={t('wishlist.videoSheets.shared.moreFor', {
              defaultValue: 'More for {{name}}',
              name,
            })}
            items={[
              {
                key: 'pick',
                label: t('wishlist.videoSheets.shared.pickRelease', {
                  defaultValue: 'Pick a release',
                }),
                title: t('wishlist.common.manualSearch', {
                  defaultValue: 'Manual search — pick a release',
                }),
                onSelect: () => actions.pickEpisodes(show, season.season_number, null),
              },
            ]}
          />
        ) : null}
        {actions.readOnly ? null : (
          <button
            type="button"
            className="wlp-sheet-x"
            title={t('wishlist.videoSheets.seasonBlock.removeTitle', {
              defaultValue: 'Remove from the wishlist',
            })}
            aria-label={t('wishlist.videoSheets.shared.removeTitleAria', {
              defaultValue: 'Remove {{title}} from the wishlist',
              title: name,
            })}
            onClick={() =>
              youtube
                ? void actions.removeYoutubeVideos(
                    `year:${show.youtube_id}:${season.season_number}`,
                    ytIds,
                    t('wishlist.videoSheets.seasonBlock.removeVideosConfirm', {
                      count: ytIds.length,
                      defaultValue_one: 'Remove {{count}} video from {{name}} on the wishlist?',
                      defaultValue_other: 'Remove {{count}} videos from {{name}} on the wishlist?',
                      name,
                    }),
                  )
                : void actions.remove(
                    seasonTarget,
                    t('wishlist.videoSheets.seasonBlock.removeEpisodesConfirm', {
                      count: n,
                      defaultValue_one: 'Remove {{count}} episode of {{name}} from the wishlist?',
                      defaultValue_other:
                        'Remove {{count}} episodes of {{name}} from the wishlist?',
                      name,
                    }),
                  )
            }
          >
            ✕
          </button>
        )}
      </div>
      {season.episodes.map((ep) => (
        <EpisodeRow
          key={youtube ? ep.source_id : ep.episode_number}
          show={show}
          season={season}
          ep={ep}
          youtube={youtube}
          actions={actions}
        />
      ))}
    </section>
  );
}

function EpisodeRow({
  show,
  season,
  ep,
  youtube,
  actions,
}: {
  show: VideoShowItem;
  season: VideoSeason;
  ep: VideoEpisode;
  youtube: boolean;
  actions: VideoWishlistActions;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const img = (u: string | null | undefined) => (youtube ? ytImg(u) : u);
  const title =
    ep.title ||
    (youtube
      ? t('wishlist.common.untitled', { defaultValue: 'Untitled' })
      : t('wishlist.videoSheets.episodeRow.episodeName', {
          defaultValue: 'Episode {{number}}',
          number: ep.episode_number,
        }));
  const st = liveStatus(ep, show.muted);
  const desc = describeVideoRow(ep, { muted: show.muted, youtube });
  const stuck = VIDEO_STUCK_ZONES.has(desc.zone);
  const fails = Number(ep.search_attempts) || 0;
  const date = fmtDate(ep.air_date);
  const label = youtube
    ? date || t('wishlist.videoSheets.episodeRow.videoLabel', { defaultValue: 'Video' })
    : `S${season.season_number}·E${ep.episode_number}${date ? ` · ${date}` : ''}`;
  const target: VideoActionTarget = {
    scope: 'episode',
    tmdb_id: show.tmdb_id,
    season_number: season.season_number,
    episode_number: ep.episode_number,
  };
  const pill = stuck
    ? youtube && ep.unavailable
      ? t('wishlist.common.unavailable', { defaultValue: 'Unavailable' })
      : t('wishlist.videoSheets.episodeRow.triesCount', {
          count: fails,
          defaultValue: '{{count}} tries',
        })
    : (VIDEO_STATUS[st] ?? t('wishlist.common.wanted', { defaultValue: 'Wanted' }));
  const why = stuck || desc.zone === 'awaiting' ? desc.headline : desc.detail;

  const more: ActionMenuItem[] =
    youtube || !canSearch(actions)
      ? []
      : [
          ...(st !== 'downloading'
            ? [
                {
                  key: 'pick',
                  label: t('wishlist.videoSheets.shared.pickRelease', {
                    defaultValue: 'Pick a release',
                  }),
                  title: t('wishlist.common.manualSearch', {
                    defaultValue: 'Manual search — pick a release',
                  }),
                  onSelect: () =>
                    actions.pickEpisodes(show, season.season_number, ep.episode_number),
                },
              ]
            : []),
          ...(fails >= 3 && st !== 'downloading'
            ? [
                {
                  key: 'retry',
                  label: t('wishlist.videoSheets.shared.retryAllSources', {
                    defaultValue: 'Retry with all sources',
                  }),
                  onSelect: () => void actions.retry(target),
                },
              ]
            : []),
        ];

  return (
    <div
      className={`wlp-sheet-track wlp-video-ep${stuck ? ' is-stuck' : ''}${open ? ' is-open' : ''}`}
    >
      <div className="wlp-video-ep-row">
        <button
          type="button"
          className="wlp-video-ep-main"
          aria-expanded={open}
          title={stuck ? failWhy(ep, fails) : undefined}
          onClick={() => setOpen((v) => !v)}
        >
          <span className="wlp-video-ep-thumb">
            {ep.still_url ? (
              <img src={sized(img(ep.still_url), 342) || ''} alt="" loading="lazy" />
            ) : null}
          </span>
          {/* the title gets the whole first line; the state rides on the second,
              with the episode label and the reason. */}
          <span className="wlp-sheet-track-main">
            <span className="wlp-sheet-track-name" title={title}>
              {title}
            </span>
            <span className="wlp-video-ep-sub">
              <StatusPill
                zone={desc.zone}
                label={pill}
                title={stuck ? failWhy(ep, fails) : undefined}
              />
              <span className="wlp-sheet-track-why">
                {label}
                {why ? ` · ${why}` : ''}
              </span>
            </span>
          </span>
        </button>
        {canSearch(actions) && st !== 'downloading' ? (
          youtube ? (
            <button
              type="button"
              className="wlp-sheet-chip"
              disabled={actions.isBusy(targetKey('yt-now', ep.source_id || ''))}
              title={t('wishlist.videoSheets.episodeRow.downloadTitle', {
                defaultValue: 'Download this video now, ignoring the retry wait',
              })}
              aria-label={t('wishlist.videoSheets.episodeRow.downloadAria', {
                defaultValue: 'Download {{title}} now',
                title,
              })}
              onClick={() => void actions.youtubeNow(show, ep)}
            >
              {t('common.action.download', { defaultValue: 'Download' })}
            </button>
          ) : (
            <button
              type="button"
              className="wlp-sheet-chip"
              disabled={actions.isBusy(targetKey('hunt', target))}
              title={t('wishlist.common.searchNow', { defaultValue: 'Search now' })}
              aria-label={t('wishlist.videoSheets.shared.searchNowAria', {
                defaultValue: 'Search {{name}} now',
                name: label,
              })}
              onClick={() => void actions.searchNow(target)}
            >
              {t('common.action.search', { defaultValue: 'Search' })}
            </button>
          )
        ) : null}
        {more.length ? (
          <MoreMenu
            label={t('wishlist.videoSheets.shared.moreFor', {
              defaultValue: 'More for {{name}}',
              name: title,
            })}
            items={more}
          />
        ) : null}
        {actions.readOnly ? null : (
          <button
            type="button"
            className="wlp-sheet-x"
            title={t('wishlist.common.remove', { defaultValue: 'Remove' })}
            aria-label={t('wishlist.videoSheets.shared.removeAria', {
              defaultValue: 'Remove {{title}}',
              title,
            })}
            onClick={() =>
              youtube
                ? void actions.removeYoutubeVideos(
                    `video:${ep.source_id}`,
                    ep.source_id ? [ep.source_id] : [],
                  )
                : void actions.remove(target)
            }
          >
            ✕
          </button>
        )}
      </div>
      {open ? (
        youtube ? (
          <YoutubeVideoDetail ep={ep} />
        ) : (
          <EpisodeDetail show={show} season={season} ep={ep} stuck={stuck || fails > 0} />
        )
      ) : null}
    </div>
  );
}

function EpisodeDetail({
  show,
  season,
  ep,
  stuck,
}: {
  show: VideoShowItem;
  season: VideoSeason;
  ep: VideoEpisode;
  stuck: boolean;
}) {
  const { t } = useTranslation();
  const guests = useQuery(
    videoEpisodeInfoQueryOptions(show.tmdb_id, season.season_number, ep.episode_number),
  );
  const cast = (guests.data?.guest_stars || []).slice(0, 8);
  return (
    <div className="wlp-video-ep-detail">
      <p className="wlp-sheet-overview">
        {ep.overview ||
          t('wishlist.videoSheets.episodeDetail.noSynopsis', {
            defaultValue: 'No synopsis for this episode.',
          })}
      </p>
      {cast.length ? <CastRow cast={cast} /> : null}
      {stuck ? (
        <VideoDiagDrawer
          diagKey={{
            kind: 'episode',
            tmdb_id: show.tmdb_id,
            season_number: season.season_number,
            episode_number: ep.episode_number,
          }}
        />
      ) : null}
    </div>
  );
}

function YoutubeVideoDetail({ ep }: { ep: VideoEpisode }) {
  const { t } = useTranslation();
  const info = useQuery(youtubeVideoInfoQueryOptions(ep.source_id || ''));
  const vd = info.data?.video;
  const bits = [
    fmtDate(vd?.published_at || ep.air_date),
    fmtDuration(vd?.duration_seconds),
    vd?.view_count != null && compactCount(vd.view_count)
      ? t('wishlist.videoSheets.youtubeDetail.views', {
          defaultValue: '{{views}} views',
          views: compactCount(vd.view_count),
        })
      : '',
  ].filter(Boolean);
  const desc = vd?.description || ep.overview || '';
  return (
    <div className="wlp-video-ep-detail">
      {bits.length ? <div className="wlp-video-eyebrow">{bits.join(' · ')}</div> : null}
      <p className="wlp-sheet-overview">
        {desc ||
          (info.isPending
            ? t('wishlist.videoSheets.youtubeDetail.loading', { defaultValue: 'Loading details…' })
            : t('wishlist.videoSheets.youtubeDetail.noDescription', {
                defaultValue: 'No description for this video.',
              }))}
      </p>
      {ep.last_refusal ? <p className="wlp-video-note">{ep.last_refusal}</p> : null}
      <a
        className="wlp-video-watch"
        href={`https://www.youtube.com/watch?v=${encodeURIComponent(ep.source_id || '')}`}
        target="_blank"
        rel="noopener noreferrer"
      >
        {t('wishlist.videoSheets.youtubeDetail.watch', { defaultValue: 'Watch on YouTube ↗' })}
      </a>
    </div>
  );
}
