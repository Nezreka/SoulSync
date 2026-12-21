/**
 * The Recently Played band — listening history's dashboard front door.
 *
 * Rows come from /api/stats/recent, the same listening_history spine the
 * stats page reads (media-server plays via the listening-stats worker +
 * SoulSync web-player plays).
 *
 * Clicking a card PLAYS the song again — library first, streaming second, the
 * same ladder Recently Added uses (Boulder: "clicking elsewhere on the card
 * should begin playing that song from your library if available... if song
 * isn't available, then stream it"). The band originally went to the stats
 * page from anywhere on the card, which made the most obvious gesture on a
 * rail of songs do the one thing you cannot do to a song. The header still
 * leads to the full ledger, and the artist line still leads to the artist.
 *
 * These rows carry no file path — /api/stats/recent is a play LEDGER, not a
 * library view — so the title+artist resolve in playTrackByMetadata is how a
 * card finds its file. That is also why an unmatched play still works: it
 * falls through to the stream source instead of doing nothing.
 *
 * Renders NOTHING until history exists (listening stats off, or a fresh
 * install) — same calm-page rule as the content band. Speaks the content
 * band's exact card vocabulary (ya-card / dash-rail-*) so the two rails read
 * as siblings and it costs zero new card CSS.
 */

import { useCallback, useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { RecentPlay, RecentPlayRow } from '../-dash.listening';

import { addRecentPlayToPlaylist, queueRecentPlay } from '../-dash.card-actions';
import { openArtistFromRail } from '../-dash.content';
import { playsCaption, toRecentPlays } from '../-dash.listening';
import { useLiveRefresh } from '../-dash.live-refresh';
import { publishHeroArt } from '../-dash.room';
import { playTrackByMetadata } from '../../../features/playback/play-track';
import { getShellBridge } from '../../../platform/shell/bridge';
import { RailCardActions } from './rail-card-actions';

// 25, not 12: this is the dashboard's whole view of what you have been
// listening to, and a dozen rows runs out inside one album.
const LIMIT = 25;
// repeats fold into one card, so ask for more rows than cards to fill the rail
const FETCH_ROWS = 50;
const REFRESH_MS = 60_000;

export function ListeningHistoryBand() {
  const { t } = useTranslation();
  const [plays, setPlays] = useState<RecentPlay[]>([]);

  const load = useCallback(async () => {
    try {
      const response = await fetch(`/api/stats/recent?limit=${FETCH_ROWS}`);
      const data = (await response.json()) as { success?: boolean; tracks?: RecentPlayRow[] };
      if (data.success && Array.isArray(data.tracks)) {
        setPlays(toRecentPlays(data.tracks, new Date(), LIMIT));
      }
    } catch {
      // Band stays as-is on failure; an empty band renders nothing at all.
    }
  }, []);

  // Polls while visible, pauses while hidden, and catches up the moment the
  // tab comes back — the missing half is why this read as "only updates if I
  // refresh the page".
  useLiveRefresh(load, { intervalMs: REFRESH_MS });

  // the hero is lit by the newest cover here
  useEffect(() => {
    publishHeroArt(plays.find((play) => play.imageUrl)?.imageUrl ?? null);
  }, [plays]);

  if (!plays.length) return null;

  const openStats = () => void window.navigateToPage?.('stats');

  return (
    <article className="dash-card dash-card--rail" data-card="listening-history">
      <div className="dash-rail-head">
        <div className="dash-rail-titleblock">
          <h2 className="dash-rail-title">
            <button type="button" className="dash-rail-titlelink" onClick={openStats}>
              {t('dashboard.history.title', { defaultValue: 'Recently Played' })}
            </button>
            <span className="dash-rail-count">
              {t('dashboard.history.count', {
                count: plays.length,
                defaultValue_one: '{{count}} song',
                defaultValue_other: '{{count}} songs',
              })}
            </span>
          </h2>
          <span className="dash-rail-subtitle">
            {t('dashboard.history.sub', {
              defaultValue: 'tap a song to play it again — the heading opens your full stats',
            })}
          </span>
        </div>
      </div>
      <div className="dash-rail">
        {plays.map((play) => (
          <div
            key={play.key}
            className="ya-card dash-rail-card"
            title={`${t('dashboard.rail.playTitle', {
              defaultValue: 'Play {{title}} — {{artist}}',
              title: play.title,
              artist: play.artist,
            })}${play.source ? ` · ${play.source}` : ''}`}
            onClick={() =>
              void playTrackByMetadata(getShellBridge(), play.title, play.artist, play.album)
            }
          >
            <div className="ya-card-img">
              {play.imageUrl && <img src={play.imageUrl} alt="" loading="lazy" />}
              <div
                className="ya-card-placeholder"
                style={play.imageUrl ? { display: 'none' } : undefined}
              >
                ♫
              </div>
            </div>
            <div className="ya-card-gradient" />
            {playsCaption(play) && <div className="dash-rail-caption">{playsCaption(play)}</div>}
            <RailCardActions
              label={play.title}
              onPlay={() =>
                playTrackByMetadata(getShellBridge(), play.title, play.artist, play.album)
              }
              onQueue={() => queueRecentPlay(play)}
              onAddToPlaylist={(anchor) => addRecentPlayToPlaylist(play, anchor)}
            />
            <div className="ya-card-info">
              <div className="ya-card-name">{play.title}</div>
              {play.artist ? (
                <button
                  type="button"
                  className="ya-card-sub ya-card-sub--link"
                  title={t('dashboard.rail.openArtistLabel', {
                    defaultValue: 'Open {{artist}}',
                    artist: play.artist,
                  })}
                  onClick={(event) => {
                    // The card body PLAYS; the artist line goes to the
                    // ARTIST — never both.
                    event.stopPropagation();
                    void openArtistFromRail({
                      name: play.artist,
                      libraryArtistId: play.artistDbId,
                    });
                  }}
                >
                  {play.artist}
                </button>
              ) : null}
            </div>
          </div>
        ))}
      </div>
    </article>
  );
}
