import { useState } from 'react';

import { useTranslation } from '@/i18n';

import type { WatchlistScanRun } from '../-watchlist.types';

import { formatTimeAgo } from '../-watchlist.helpers';
import {
  prettyScanPhase,
  scanAlbumLine,
  scanProgressPercent,
  scanProgressText,
  type WatchlistScanFrame,
} from '../-watchlist.scan';
import { hideOnError } from './hide-on-error';
import home from './watchlist-home.module.css';

/**
 * The scan, live and finished.
 *
 * While a scan runs: the deck, with the artist it is on, the album and track,
 * the progress and what it has added so far. Afterwards: one row saying what
 * the last scan did, with its track ledger a click away. The old page showed
 * the finished scan twice, a box and a strip under it with the same numbers.
 */
export function WatchlistScanDeck({
  frame,
  lastRun,
  nextScan,
  onOpenHistory,
}: {
  /** the live or polled scan frame, when there is one */
  frame: WatchlistScanFrame | null;
  /** the newest saved run, so the card still knows after a restart */
  lastRun: WatchlistScanRun | null;
  /** "in 9h 28m", or '' when no auto scan is due */
  nextScan: string;
  onOpenHistory: () => void;
}) {
  if (frame?.status === 'scanning') return <ScanningDeck frame={frame} />;
  return (
    <ScanStatusCard
      frame={frame}
      lastRun={lastRun}
      nextScan={nextScan}
      onOpenHistory={onOpenHistory}
    />
  );
}

function ScanningDeck({ frame }: { frame: WatchlistScanFrame }) {
  const { t } = useTranslation();
  const additions = frame.recent_wishlist_additions ?? [];
  const progressText = scanProgressText(frame);
  const pct = scanProgressPercent(frame);

  return (
    <div
      className={home.deck}
      role="status"
      aria-label={t('watchlist.scanDeck.scanAria', { defaultValue: 'Watchlist scan' })}
    >
      <div className={home.deckHead}>
        <span className={home.deckLive}>
          <span className={home.spin} aria-hidden="true" />
          {t('watchlist.scanDeck.scanning', { defaultValue: 'Scanning' })}
        </span>
        <span className={home.deckProgressText}>{progressText}</span>
        <div className={home.deckCounters}>
          <span className={home.deckCounter}>
            <b>{frame.tracks_found_this_scan || 0}</b>{' '}
            {t('watchlist.scanDeck.foundWord', { defaultValue: 'found' })}
          </span>
          <span className={`${home.deckCounter} ${home.deckCounterAdded}`}>
            <b>{frame.tracks_added_this_scan || 0}</b>{' '}
            {t('watchlist.scanDeck.addedWord', { defaultValue: 'added' })}
          </span>
        </div>
      </div>

      <div className={home.bar} aria-hidden="true">
        <span style={{ width: `${pct}%` }} />
      </div>

      <div className={home.deckBody}>
        <div className={home.deckHero}>
          <div className={home.deckPortrait}>
            {/* Hidden rather than left stale when THIS artist has no photo,
                so the previous artist's portrait does not linger. */}
            {frame.current_artist_image_url ? (
              <img src={frame.current_artist_image_url} alt="" onError={hideOnError} />
            ) : null}
            <div className={home.deckAlbum}>
              {frame.current_album_image_url ? (
                <img src={frame.current_album_image_url} alt="" onError={hideOnError} />
              ) : null}
            </div>
          </div>
          <div className={home.deckHeroText}>
            <div className={home.deckArtist}>
              {frame.current_artist_name ||
                t('watchlist.scanDeck.starting', { defaultValue: 'Starting…' })}
            </div>
            <div className={home.deckPhase}>{prettyScanPhase(frame.current_phase)}</div>
            <div className={home.deckNow}>{scanAlbumLine(frame)}</div>
            <div className={home.deckNow}>{frame.current_track_name || '—'}</div>
          </div>
        </div>

        <div>
          <div className={home.feedLabel}>
            {t('watchlist.scanDeck.feedLabel', { defaultValue: 'Added to wishlist this run' })}
          </div>
          <div className={home.feed}>
            {additions.length > 0 ? (
              additions.map((item, index) => (
                <div key={`${item.track_name ?? ''}-${index}`} className={home.feedItem}>
                  {item.album_image_url ? (
                    <img src={item.album_image_url} alt="" onError={hideOnError} />
                  ) : null}
                  <div className={home.feedText}>
                    <div className={home.feedTrack}>{item.track_name || ''}</div>
                    <div className={home.feedArtist}>{item.artist_name || ''}</div>
                  </div>
                </div>
              ))
            ) : (
              <div className={home.feedEmpty}>
                {t('watchlist.scanDeck.feedEmpty', { defaultValue: 'No tracks added yet…' })}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

interface ScanFacts {
  cancelled: boolean;
  total: number;
  scanned: number;
  found: number;
  added: number;
  finishedAt: string | null;
}

/** this session's finished frame wins; the saved run covers a restart */
function scanFacts(frame: WatchlistScanFrame | null, lastRun: WatchlistScanRun | null) {
  const summary = frame?.summary;
  if (frame && summary && Object.keys(summary).length > 0) {
    const total = summary.total_artists || 0;
    return {
      cancelled: frame.status === 'cancelled',
      total,
      scanned: summary.successful_scans ?? total,
      found: summary.new_tracks_found || 0,
      added: summary.tracks_added_to_wishlist || 0,
      finishedAt: frame.completed_at ?? null,
    } satisfies ScanFacts;
  }
  if (lastRun) {
    return {
      cancelled: lastRun.status === 'cancelled',
      total: lastRun.total_artists || 0,
      scanned: lastRun.artists_scanned || 0,
      found: lastRun.tracks_found || 0,
      added: lastRun.tracks_added || 0,
      finishedAt: lastRun.completed_at ?? lastRun.started_at,
    } satisfies ScanFacts;
  }
  return null;
}

/**
 * Where the watchlist stands, in a sentence: up to date, or what the last
 * scan found, and when the next one runs. The ledger of the scan this session
 * watched is a click away; older ones are in Scan history.
 */
function ScanStatusCard({
  frame,
  lastRun,
  nextScan,
  onOpenHistory,
}: {
  frame: WatchlistScanFrame | null;
  lastRun: WatchlistScanRun | null;
  nextScan: string;
  onOpenHistory: () => void;
}) {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const facts = scanFacts(frame, lastRun);
  const events = frame?.scan_track_events ?? [];
  const ago = facts?.finishedAt ? formatTimeAgo(facts.finishedAt) : '';
  const when = ago
    ? t('watchlist.scanDeck.theLastScanAt', {
        defaultValue: 'The last scan, {{when}},',
        when: ago,
      })
    : t('watchlist.scanDeck.theLastScan', { defaultValue: 'The last scan' });
  const artistCount = (count: number) =>
    t('watchlist.scanDeck.artistCount', {
      count,
      defaultValue_one: '{{count}} artist',
      defaultValue_other: '{{count}} artists',
    });
  /** after "of": "3 of 3 artists" takes the genitive in Russian */
  const artistCountOf = (count: number) =>
    t('watchlist.scanDeck.artistCountOf', {
      count,
      defaultValue_one: '{{count}} artist',
      defaultValue_other: '{{count}} artists',
    });
  const newTrackCount = (count: number) =>
    t('watchlist.scanDeck.newTrackCount', {
      count,
      defaultValue_one: '{{count}} new track',
      defaultValue_other: '{{count}} new tracks',
    });

  let tone: 'ok' | 'new' | 'idle' = 'idle';
  let headline = t('watchlist.scanDeck.headline.noScans', { defaultValue: 'No scans yet' });
  let line = t('watchlist.scanDeck.line.noScans', {
    defaultValue: 'Scan now checks every artist for new releases.',
  });
  if (facts?.cancelled) {
    headline = t('watchlist.scanDeck.headline.stopped', { defaultValue: 'Last scan stopped' });
    line = t('watchlist.scanDeck.line.stopped', {
      count: facts.scanned,
      added: facts.added,
      defaultValue_one:
        'It was stopped after {{count}} artist and added {{added}} to the wishlist.',
      defaultValue_other:
        'It was stopped after {{count}} artists and added {{added}} to the wishlist.',
    });
  } else if (facts && facts.added > 0) {
    tone = 'new';
    headline = t('watchlist.scanDeck.headline.tracksAdded', {
      count: facts.added,
      defaultValue_one: '{{count}} new track added',
      defaultValue_other: '{{count}} new tracks added',
    });
    line = t('watchlist.scanDeck.line.allAdded', {
      when,
      scanned: facts.scanned,
      total: artistCountOf(facts.total),
      found: newTrackCount(facts.found),
      added: facts.added,
      defaultValue:
        '{{when}} checked {{scanned}} of {{total}}, found {{found}} and added {{added}} to the wishlist.',
    });
  } else if (facts && facts.found > 0) {
    tone = 'ok';
    headline = t('watchlist.scanDeck.headline.upToDate', { defaultValue: 'Up to date' });
    line = t('watchlist.scanDeck.line.allQueued', {
      when,
      scanned: facts.scanned,
      total: artistCountOf(facts.total),
      found: newTrackCount(facts.found),
      defaultValue:
        '{{when}} checked {{scanned}} of {{total}} and found {{found}}, all already queued or blocklisted.',
    });
  } else if (facts) {
    tone = 'ok';
    headline = t('watchlist.scanDeck.headline.upToDate', { defaultValue: 'Up to date' });
    line =
      facts.scanned >= facts.total
        ? t('watchlist.scanDeck.line.nothingAll', {
            when,
            total: artistCount(facts.total),
            defaultValue: '{{when}} checked all {{total}} and found nothing new.',
          })
        : t('watchlist.scanDeck.line.nothingSome', {
            when,
            scanned: facts.scanned,
            total: artistCountOf(facts.total),
            defaultValue: '{{when}} checked {{scanned}} of {{total}} and found nothing new.',
          });
  }

  return (
    <section
      className={home.status}
      role="status"
      aria-label={t('watchlist.scanDeck.statusAria', { defaultValue: 'Last watchlist scan' })}
    >
      <div className={home.statusMain}>
        <span
          className={`${home.statusIcon}${tone === 'idle' ? '' : ` ${home.statusIconOn}`}`}
          aria-hidden="true"
        >
          {tone === 'new' ? (
            <svg
              width="22"
              height="22"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.4"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M9 18V5l12-2v13" />
              <circle cx="6" cy="18" r="3" />
              <circle cx="18" cy="16" r="3" />
            </svg>
          ) : tone === 'ok' ? (
            <svg
              width="22"
              height="22"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M5 12.5l5 5 9-10.5" />
            </svg>
          ) : (
            <svg
              width="22"
              height="22"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
            >
              <circle cx="12" cy="12" r="9" />
              <path d="M12 7v5l3 2" />
            </svg>
          )}
        </span>
        <div className={home.statusText}>
          <b>{headline}</b>
          <span>{line}</span>
        </div>
        <div className={home.statusSide}>
          {nextScan ? (
            <div className={home.statusNext}>
              <span>{t('watchlist.scanDeck.nextScan', { defaultValue: 'Next scan' })}</span>
              <b>{nextScan}</b>
            </div>
          ) : null}
          {events.length > 0 ? (
            <button
              type="button"
              className={home.statusBtn}
              aria-expanded={open}
              onClick={() => setOpen((previous) => !previous)}
            >
              {open
                ? t('watchlist.scanDeck.hideTracks', { defaultValue: 'Hide tracks' })
                : t('watchlist.scanDeck.showTracks', { defaultValue: 'Show tracks' })}
            </button>
          ) : null}
          <button type="button" className={home.statusBtn} onClick={onOpenHistory}>
            {t('watchlist.scanDeck.scanHistory', { defaultValue: 'Scan history' })}
          </button>
        </div>
      </div>
      {events.length > 0 ? <ScanTrackLedger events={events} open={open} /> : null}
    </section>
  );
}

/**
 * The per-run track ledger (#831).
 *
 * The summary used to say "New tracks: 19 · Added to wishlist: 10" with no way
 * to see WHICH tracks; this lists them, added first.
 */
type LedgerEvent = NonNullable<WatchlistScanFrame['scan_track_events']>[number];

function ScanTrackLedger({ events, open }: { events: LedgerEvent[]; open: boolean }) {
  const { t } = useTranslation();
  const added = events.filter((event) => event.status === 'added');
  const skipped = events.filter((event) => event.status !== 'added');

  return (
    <div className={home.feed} style={{ display: open ? '' : 'none', maxHeight: 360 }}>
      <LedgerSection
        label={t('watchlist.scanDeck.ledger.addedLabel', { defaultValue: 'Added to wishlist' })}
        list={added}
      />
      <LedgerSection
        label={t('watchlist.scanDeck.ledger.skippedLabel', {
          defaultValue: 'Found but skipped, already queued or blocklisted',
        })}
        list={skipped}
      />
    </div>
  );
}

function LedgerSection({ label, list }: { label: string; list: LedgerEvent[] }) {
  const { t } = useTranslation();
  if (list.length === 0) return null;
  return (
    <>
      <div className={home.ledgerHead}>
        {label} ({list.length})
      </div>
      {list.map((event, index) => (
        <div key={`${event.track_name ?? ''}-${index}`} className={home.feedItem}>
          {event.album_image_url ? (
            <img src={event.album_image_url} alt="" onError={hideOnError} />
          ) : null}
          <div className={home.feedText}>
            <div className={home.feedTrack}>{event.track_name || ''}</div>
            <div className={home.feedArtist}>
              {event.artist_name || ''}
              {event.album_name ? ` — ${event.album_name}` : ''}
            </div>
          </div>
          <span
            className={`${home.feedBadge}${event.status === 'added' ? ` ${home.feedBadgeAdded}` : ''}`}
          >
            {event.status === 'added'
              ? t('watchlist.scanDeck.badgeAdded', { defaultValue: 'added' })
              : t('watchlist.scanDeck.badgeSkipped', { defaultValue: 'skipped' })}
          </span>
        </div>
      ))}
    </>
  );
}
