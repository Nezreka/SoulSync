/**
 * Discover's "Upcoming concerts": the home of concerts. With an area set it
 * reads the same query as the full page (/shows, its See all), your own
 * artists first. Without one it shows what the inbox found for the artists
 * you watch, the way it did before areas, and asks for your area.
 */

import type { CSSProperties } from 'react';

import { useQuery } from '@tanstack/react-query';

import { useTranslation } from '@/i18n';
import { appURL } from '@/platform/url-base';

import type { InboxItem } from '../../discover/-discover.inbox';

import {
  dateParts,
  isYours,
  placeName,
  REASON_LABELS,
  type Show,
  type ShowReason,
  type ShowsPayload,
  showsQuery,
  showsState,
  yoursFirst,
} from '../-shows.api';
import { paletteFor } from '../../discover/-discover.posters';
import { DiscoverSection } from '../../discover/-ui/discover-section';
import s from './shows.module.css';

export const SHELF_CONCERTS = 10;

export interface ShelfConcert {
  id: string;
  date: string;
  artist: string;
  where: string;
  km: number | null;
  url: string;
  image: string | null;
  yours: boolean;
  reason: ShowReason | null;
}

function fromShow(show: Show): ShelfConcert {
  return {
    id: show.id,
    date: show.date,
    artist: show.artists[0]?.name || show.artist_name,
    where: [show.venue, show.city].filter(Boolean).join(', '),
    km: show.km,
    url: show.url,
    image: show.image ?? null,
    yours: isYours(show),
    reason: show.reason,
  };
}

/** the inbox's concerts that haven't happened yet, soonest first */
export function inboxConcerts(items: InboxItem[] | undefined, today = new Date()): ShelfConcert[] {
  const day = today.toISOString().slice(0, 10);
  return (items ?? [])
    .filter((i) => i.kind === 'concert' && i.artist_name && (i.item_date ?? '') >= day)
    .sort((a, b) => (a.item_date ?? '').localeCompare(b.item_date ?? ''))
    .map((i) => {
      const p = (i.payload ?? {}) as {
        venue?: string;
        city?: string;
        url?: string;
        km?: number;
        reason?: ShowReason;
      };
      // the per-artist lookup only asks about the watchlist; an area's rows say why
      const reason: ShowReason = p.reason && p.reason in REASON_LABELS ? p.reason : 'watchlist';
      return {
        id: `inbox-${i.id}`,
        date: (i.item_date ?? '').slice(0, 10),
        artist: i.artist_name ?? '',
        where: [p.venue, p.city].filter(Boolean).join(', ') || i.title,
        km: typeof p.km === 'number' ? p.km : null,
        url: p.url ?? '',
        image: null,
        yours: reason === 'watchlist' || reason === 'library',
        reason,
      };
    });
}

/** what the shelf shows: the area's shows when there's an area, else the inbox's */
export function shelfConcerts(
  data: ShowsPayload | undefined,
  inboxItems: InboxItem[] | undefined,
): { items: ShelfConcert[]; fromArea: boolean } {
  if (data?.area && data.configured) {
    return { items: yoursFirst(data.shows).slice(0, SHELF_CONCERTS).map(fromShow), fromArea: true };
  }
  return { items: inboxConcerts(inboxItems).slice(0, SHELF_CONCERTS), fromArea: false };
}

export function ConcertsShelf({
  inboxItems,
  inboxLoaded,
}: {
  inboxItems: InboxItem[] | undefined;
  inboxLoaded: boolean;
}) {
  const { t } = useTranslation();
  const q = useQuery(showsQuery());
  const data = q.data;
  const area = data?.area ?? null;
  const { items, fromArea } = shelfConcerts(data, inboxItems);
  const state = showsState(data);
  const place = area ? placeName(area.label) : '';
  const total = fromArea ? (data?.shows.length ?? 0) : items.length;

  const subtitle = fromArea
    ? t('shows.shelf.subtitleWithin', {
        radius: area!.radius_km,
        place,
        more:
          total > items.length
            ? t('shows.shelf.subtitleInAll', {
                total,
                defaultValue: ' · {{total}} in all',
              })
            : '',
        defaultValue: 'Within {{radius}} km of {{place}}{{more}}',
      })
    : data && !data.configured
      ? t('shows.shelf.subtitleTicketmaster', {
          defaultValue: 'Your artists on stage, from Ticketmaster',
        })
      : t('shows.shelf.subtitleNoArea', {
          defaultValue: 'Your watchlist artists on tour. Set your area for shows near you.',
        });

  const empty = q.isError
    ? t('shows.shelf.emptyLoadFailed', { defaultValue: 'Couldn’t load concerts' })
    : data && !data.configured
      ? t('shows.shelf.emptyNoKey', {
          defaultValue:
            'Concerts need a Ticketmaster key: add one in Settings, Connections, the Concerts service',
        })
      : state === 'searching'
        ? t('shows.shelf.emptySearching', {
            place,
            defaultValue: 'Looking for concerts near {{place}}…',
          })
        : state === 'failed'
          ? t('shows.shelf.emptyFailed', {
              defaultValue: 'Ticketmaster didn’t answer. See all to try again',
            })
          : area
            ? t('shows.shelf.emptyNone', {
                radius: area.radius_km,
                place,
                defaultValue: 'None of your artists play within {{radius}} km of {{place}} yet',
              })
            : t('shows.shelf.emptyNoArea', {
                defaultValue: 'Set your area to see concerts near you',
              });

  return (
    <DiscoverSection
      id="upcoming-concerts"
      title={t('shows.shelf.title', { defaultValue: 'Upcoming concerts' })}
      subtitle={subtitle}
      count={items.length}
      loaded={!q.isPending && (fromArea || inboxLoaded || q.isError)}
      emptyMessage={empty}
      actions={
        <a className="discover-build-mix-btn" href={appURL('/shows')} data-see-all-concerts="">
          {area || (data && !data.configured)
            ? t('shows.shelf.seeAll', { defaultValue: 'See all' })
            : t('shows.shelf.setArea', { defaultValue: 'Set your area' })}
        </a>
      }
    >
      <div
        className={s.shelf}
        role="list"
        aria-label={t('shows.shelf.title', { defaultValue: 'Upcoming concerts' })}
      >
        {items.map((c) => (
          <ConcertCard key={c.id} concert={c} />
        ))}
      </div>
    </DiscoverSection>
  );
}

function ConcertCard({ concert: c }: { concert: ShelfConcert }) {
  const { t } = useTranslation();
  const d = dateParts(c.date);
  const body = (
    <>
      <div className={s.cardArt} style={{ '--poster-rgb': paletteFor(c.artist) } as CSSProperties}>
        {c.image ? (
          <img src={c.image} alt="" loading="lazy" />
        ) : (
          <div className={s.cardType} aria-hidden="true">
            {c.artist}
          </div>
        )}
        <div className={s.cardDate} aria-hidden="true">
          <span className={s.mon}>{d.month}</span>
          <span className={s.day}>{d.day}</span>
        </div>
      </div>
      <div className={s.cardBody}>
        <div className={s.cardArtist}>{c.artist}</div>
        <div className={s.cardWhere}>
          {d.weekday} {d.month} {d.day}
          {c.where ? ` · ${c.where}` : ''}
        </div>
        {c.km != null ? (
          <div className={s.cardWhere}>
            {t('shows.shelf.kmAway', {
              km: Math.round(c.km),
              defaultValue: '{{km}} km away',
            })}
          </div>
        ) : null}
        {c.reason ? (
          <span className={`${s.chip} ${s.cardWhy}`} data-reason={c.reason}>
            {REASON_LABELS[c.reason]}
          </span>
        ) : null}
      </div>
    </>
  );
  const label = `${c.artist}, ${d.weekday} ${d.month} ${d.day}${c.where ? `, ${c.where}` : ''}`;
  // the whole card is the ticket link: one action per card
  return c.url ? (
    <a
      role="listitem"
      className={s.card}
      href={c.url}
      target="_blank"
      rel="noreferrer noopener"
      aria-label={t('shows.shelf.ticketsAria', {
        label,
        defaultValue: '{{label}}. Tickets',
      })}
      data-yours={c.yours ? '' : undefined}
      data-concert={c.id}
    >
      {body}
    </a>
  ) : (
    <div
      role="listitem"
      className={s.card}
      aria-label={label}
      data-yours={c.yours ? '' : undefined}
      data-concert={c.id}
    >
      {body}
    </div>
  );
}
