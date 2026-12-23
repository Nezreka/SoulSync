import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { AddToPlaylistButton } from '@/features/playlists/add-to-playlist';
import { t as i18nT, useTranslation } from '@/i18n';
import { browserSafeImageUrl } from '@/platform/artwork-thumb';

import type { InboxItem, InboxView } from '../-discover.inbox';
import type { RecentAlbum } from '../-discover.recent-releases';

import { dismissAllInbox, fetchInbox, setInboxState } from '../-discover.api';
import {
  INBOX_EMPTY,
  INBOX_PREVIEW,
  inboxKindLabel,
  inboxReleaseAlbum,
  inboxWhen,
  isRelease,
  unansweredLine,
} from '../-discover.inbox';

/**
 * The inbox on the Discover page: what's new since you looked (releases from
 * artists you watch, what's coming out, concerts, artist news) and what you
 * saved for later. Save and dismiss are the triage; opening a release is the same
 * album flow as Recent Releases. The nav badge counts what's new.
 */

const KIND_GLYPH: Record<string, string> = {
  new_release: '💿',
  upcoming: '📅',
  saved_rec: '🔖',
  concert: '🎟️',
  artist_news: '📰',
};

const MONTHS: (() => string)[] = [
  () => i18nT('discover.inbox.monthJan', { defaultValue: 'Jan' }),
  () => i18nT('discover.inbox.monthFeb', { defaultValue: 'Feb' }),
  () => i18nT('discover.inbox.monthMar', { defaultValue: 'Mar' }),
  () => i18nT('discover.inbox.monthApr', { defaultValue: 'Apr' }),
  () => i18nT('discover.inbox.monthMay', { defaultValue: 'May' }),
  () => i18nT('discover.inbox.monthJun', { defaultValue: 'Jun' }),
  () => i18nT('discover.inbox.monthJul', { defaultValue: 'Jul' }),
  () => i18nT('discover.inbox.monthAug', { defaultValue: 'Aug' }),
  () => i18nT('discover.inbox.monthSep', { defaultValue: 'Sep' }),
  () => i18nT('discover.inbox.monthOct', { defaultValue: 'Oct' }),
  () => i18nT('discover.inbox.monthNov', { defaultValue: 'Nov' }),
  () => i18nT('discover.inbox.monthDec', { defaultValue: 'Dec' }),
];

/**
 * a concert's art is its date. there's no cover for a gig, and the pink
 * ticket emoji said nothing the LIVE label didn't. a calendar tile says when.
 */
export function concertTile(date: string | undefined): { month: string; day: string } | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(date ?? '');
  if (!m) return null;
  const month = MONTHS[Number(m[2]) - 1]?.();
  return month ? { month, day: String(Number(m[3])) } : null;
}

function refreshBadge() {
  window.refreshDiscoverInboxBadge?.();
}

export function DiscoveryInbox({
  onOpenRelease,
  buildArtistPath,
}: {
  onOpenRelease: (album: RecentAlbum) => void;
  /** An artist page for a saved rec, or '' when there's no id to open. */
  buildArtistPath: (item: InboxItem) => string;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [view, setView] = useState<InboxView>('new');
  const [expanded, setExpanded] = useState(false);
  const query = useQuery({
    queryKey: ['discover', 'inbox', view] as const,
    queryFn: () => fetchInbox(view),
    // a background refresh is running: look again shortly for what it found
    refetchInterval: (q) => (q.state.data?.refreshing ? 4000 : false),
    retry: false,
  });

  const settle = () => {
    void queryClient.invalidateQueries({ queryKey: ['discover', 'inbox'] });
    refreshBadge();
  };

  const move = (item: InboxItem, state: 'saved' | 'dismissed') => {
    void setInboxState(item.id, state)
      .then(settle)
      .catch(() =>
        window.showToast?.(
          t('discover.inbox.updateFailed', {
            defaultValue: "Couldn't update the inbox. Try again.",
          }),
          'error',
        ),
      );
  };

  const dismissAll = () => {
    void dismissAllInbox()
      .then(settle)
      .catch(() =>
        window.showToast?.(
          t('discover.inbox.clearFailed', {
            defaultValue: "Couldn't clear the inbox. Try again.",
          }),
          'error',
        ),
      );
  };

  const data = query.data;
  const items = data?.items ?? [];
  const unread = data?.counts?.unread ?? 0;
  const shown = expanded ? items : items.slice(0, INBOX_PREVIEW);
  const note = query.isError
    ? t('discover.inbox.loadFailed', { defaultValue: "Couldn't load your inbox." })
    : data?.refreshing
      ? t('discover.inbox.checking', { defaultValue: 'Checking for anything new…' })
      : unansweredLine(data?.unanswered);

  return (
    <section className="discover-inbox" id="discover-inbox" aria-labelledby="discover-inbox-title">
      <div className="discover-inbox-header">
        <h2 className="discover-inbox-title" id="discover-inbox-title">
          {t('discover.inbox.title', { defaultValue: 'Inbox' })}
          {unread ? <span className="discover-inbox-count">{unread}</span> : null}
        </h2>
        <div
          className="discover-inbox-tabs"
          role="tablist"
          aria-label={t('discover.inbox.viewAria', { defaultValue: 'Inbox view' })}
        >
          {(['new', 'saved'] as const).map((v) => (
            <button
              key={v}
              type="button"
              role="tab"
              aria-selected={view === v}
              className={view === v ? 'discover-inbox-tab active' : 'discover-inbox-tab'}
              onClick={() => {
                setView(v);
                setExpanded(false);
              }}
            >
              {v === 'new'
                ? t('discover.inbox.tabNew', { defaultValue: 'New' })
                : t('discover.inbox.tabSaved', { defaultValue: 'Saved' })}
            </button>
          ))}
        </div>
        {view === 'new' && items.length > 0 ? (
          <button type="button" className="discover-inbox-clear" onClick={dismissAll}>
            {t('discover.inbox.dismissAll', { defaultValue: 'Dismiss all' })}
          </button>
        ) : null}
      </div>
      {note ? (
        <p className="discover-inbox-note" role="status">
          {note}
        </p>
      ) : null}
      {query.isPending ? (
        <p className="discover-inbox-empty">
          {t('discover.inbox.loading', { defaultValue: 'Loading…' })}
        </p>
      ) : items.length === 0 ? (
        <p className="discover-inbox-empty">{INBOX_EMPTY[view]}</p>
      ) : (
        <ul className="discover-inbox-list">
          {shown.map((item) => (
            <InboxRow
              key={item.id}
              item={item}
              view={view}
              onOpenRelease={onOpenRelease}
              artistPath={buildArtistPath(item)}
              onMove={move}
            />
          ))}
        </ul>
      )}
      {items.length > INBOX_PREVIEW ? (
        <button
          type="button"
          className="discover-inbox-more"
          onClick={() => setExpanded((e) => !e)}
        >
          {expanded
            ? t('discover.inbox.showLess', { defaultValue: 'Show less' })
            : t('discover.inbox.showAll', {
                total: items.length,
                defaultValue: 'Show all {{total}}',
              })}
        </button>
      ) : null}
    </section>
  );
}

function InboxRow({
  item,
  view,
  artistPath,
  onOpenRelease,
  onMove,
}: {
  item: InboxItem;
  view: InboxView;
  artistPath: string;
  onOpenRelease: (album: RecentAlbum) => void;
  onMove: (item: InboxItem, state: 'saved' | 'dismissed') => void;
}) {
  const { t } = useTranslation();
  const [broken, setBroken] = useState(false);
  const cover = item.image_url && !broken ? browserSafeImageUrl(item.image_url) : '';
  const ticketUrl = item.kind === 'concert' ? item.payload?.url : '';
  const newsUrl = item.kind === 'artist_news' ? item.payload?.url : '';
  const tile = item.kind === 'concert' ? concertTile(item.item_date) : null;
  return (
    <li className={`discover-inbox-item discover-inbox-item--${item.kind}`}>
      {tile && !cover ? (
        <span className="discover-inbox-art discover-inbox-date" aria-hidden="true">
          <span className="discover-inbox-date-month">{tile.month}</span>
          <span className="discover-inbox-date-day">{tile.day}</span>
        </span>
      ) : (
        <span className="discover-inbox-art" aria-hidden="true">
          {cover ? (
            <img src={cover} alt="" loading="lazy" onError={() => setBroken(true)} />
          ) : (
            (KIND_GLYPH[item.kind] ?? '✨')
          )}
        </span>
      )}
      <span className="discover-inbox-text">
        <span className="discover-inbox-kind">{inboxKindLabel(item.kind)}</span>
        <span className="discover-inbox-name" title={item.title}>
          {item.title}
        </span>
        <span className="discover-inbox-sub">
          {item.kind === 'saved_rec' && item.payload?.entity_type === 'artist'
            ? inboxWhen(item)
            : [item.artist_name, inboxWhen(item)].filter(Boolean).join(' · ')}
        </span>
      </span>
      <span className="discover-inbox-actions">
        {isRelease(item) ? (
          <button
            type="button"
            className="btn btn--sm btn--secondary"
            onClick={() => onOpenRelease(inboxReleaseAlbum(item))}
          >
            {t('discover.inbox.open', { defaultValue: 'Open' })}
          </button>
        ) : ticketUrl ? (
          <a
            className="btn btn--sm btn--secondary"
            href={ticketUrl}
            target="_blank"
            rel="noreferrer"
          >
            {t('discover.inbox.tickets', { defaultValue: 'Tickets' })}
          </a>
        ) : newsUrl ? (
          <a className="btn btn--sm btn--secondary" href={newsUrl} target="_blank" rel="noreferrer">
            {t('discover.inbox.read', { defaultValue: 'Read' })}
          </a>
        ) : artistPath ? (
          <a className="btn btn--sm btn--secondary" href={artistPath}>
            {t('discover.inbox.artist', { defaultValue: 'Artist' })}
          </a>
        ) : null}
        {/* a saved track recommendation can go straight onto a playlist */}
        {item.kind === 'saved_rec' && item.payload?.entity_type === 'track' ? (
          <AddToPlaylistButton
            track={{ track_name: item.title, artist_name: item.artist_name ?? '' }}
            className="discover-inbox-icon"
            size={15}
          />
        ) : null}
        {/* one visible action per row; save and dismiss are quiet icons
            beside it, the way a mail client does triage */}
        {view === 'new' ? (
          <button
            type="button"
            className="discover-inbox-icon"
            aria-label={t('discover.inbox.saveItem', {
              title: item.title,
              defaultValue: 'Save {{title}}',
            })}
            title={t('discover.inbox.saveForLater', { defaultValue: 'Save for later' })}
            onClick={() => onMove(item, 'saved')}
          >
            <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
              <path
                d="M7 4h10a1 1 0 0 1 1 1v15l-6-4-6 4V5a1 1 0 0 1 1-1z"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.9"
                strokeLinejoin="round"
              />
            </svg>
          </button>
        ) : null}
        <button
          type="button"
          className="discover-inbox-icon"
          aria-label={
            view === 'saved'
              ? t('discover.inbox.removeItem', {
                  title: item.title,
                  defaultValue: 'Remove {{title}}',
                })
              : t('discover.inbox.dismissItem', {
                  title: item.title,
                  defaultValue: 'Dismiss {{title}}',
                })
          }
          title={
            view === 'saved'
              ? t('discover.inbox.remove', { defaultValue: 'Remove' })
              : t('discover.inbox.dismiss', { defaultValue: 'Dismiss' })
          }
          onClick={() => onMove(item, 'dismissed')}
        >
          <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
            <path
              d="M6 6l12 12M18 6L6 18"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
            />
          </svg>
        </button>
      </span>
    </li>
  );
}
