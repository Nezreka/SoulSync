import { useState } from 'react';

import type { UserPlaylistTrack } from '@/features/playlists/user-playlists';

import { AddToPlaylistButton } from '@/features/playlists/add-to-playlist';
import { useTranslation } from '@/i18n';
import { useMusicGet } from '@/platform/shell/download-rights';

import { sourceLabel, splitTitleExtra } from '../-search.helpers';
import { SOURCE_LABELS } from '../-search.types';
import { ChevronIcon, DiscIcon, DownloadIcon, PlayIcon } from './search-icons';
import styles from './search.module.css';

/**
 * Which sources a result came from, as their marks ("All sources", #2051).
 *
 * The first one is the source the card opens and downloads from. Read out as
 * a sentence, since a row of logos says nothing to a screen reader.
 */
export function SourceMarks({ sources }: { sources?: readonly string[] }) {
  const { t } = useTranslation();
  if (!sources?.length) return null;
  const names = sources.map(sourceLabel);
  const said =
    names.length === 1
      ? t('search.compactItem.fromSource', { defaultValue: 'From {{source}}', source: names[0] })
      : t('search.compactItem.fromSourceAlso', {
          defaultValue: 'From {{source}}. Also on {{others}}',
          source: names[0],
          others: names.slice(1).join(', '),
        });
  return (
    <span className={styles.marks} title={said} aria-label={said} role="img">
      {sources.map((source) => {
        const info = SOURCE_LABELS[source];
        return (
          <span key={source} className={styles.mark} data-source={source} aria-hidden="true">
            {info?.logo ? (
              <img src={info.logo} alt="" loading="lazy" />
            ) : (
              sourceLabel(source).slice(0, 1)
            )}
          </span>
        );
      })}
    </span>
  );
}

/**
 * The search page's result pieces: an artist face, a cover card (albums,
 * singles, playlists), a label tile and a track row.
 *
 * one primary action each. a card opens its thing, the round button on a
 * cover and the arrow on a track row download it, the play button on a row
 * plays it. nothing decorative pretends to be a button.
 */

/** the first letters of a name, for a card with no art */
function initials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  return (
    words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? '?').slice(0, 2)
  ).toUpperCase();
}

/** an image that falls back to its placeholder when the url 404s */
function useImage(url: string | undefined) {
  const [failed, setFailed] = useState(false);
  return { show: Boolean(url) && !failed, onError: () => setFailed(true) };
}

export function ArtistFace({
  name,
  sub,
  image,
  href,
  inLibrary,
  artistId,
  sources,
}: {
  name: string;
  /** a found artist's quiet line, e.g. "9.8M fans". defaults to "Artist" */
  sub?: string;
  image?: string;
  href: string;
  inLibrary: boolean;
  artistId?: string | number;
  /** "All sources": where this artist was found */
  sources?: readonly string[];
}) {
  const { t } = useTranslation();
  const img = useImage(image);
  return (
    <a
      className={styles.face}
      href={href}
      data-artist-id={artistId != null ? String(artistId) : undefined}
    >
      {img.show ? (
        <img className={styles.faceImg} src={image} alt="" loading="lazy" onError={img.onError} />
      ) : (
        <span
          className={`${styles.faceImg} ${styles.facePh}`}
          aria-hidden="true"
          // the lazy artist-image loader looks for these
          data-needs-image={artistId != null ? 'true' : undefined}
          data-artist-id={artistId != null ? String(artistId) : undefined}
        >
          {initials(name)}
        </span>
      )}
      <span className={styles.faceName}>{name}</span>
      <span className={styles.faceSub}>
        {inLibrary ? (
          <>
            <span className={styles.libDot} aria-hidden="true" />
            {t('search.compactItem.inYourLibrary', { defaultValue: 'In your library' })}
          </>
        ) : (
          (sub ?? t('search.compactItem.artist', { defaultValue: 'Artist' }))
        )}
      </span>
      <SourceMarks sources={sources} />
    </a>
  );
}

/**
 * a record label, as a quiet tile: a disc where art would be, the name, where
 * it is from, a chevron. the same material as the track list.
 */
export function LabelTile({ name, area, href }: { name: string; area?: string; href: string }) {
  const { t } = useTranslation();
  return (
    <a className={styles.labelTile} href={href}>
      <span className={styles.labelMark} aria-hidden="true">
        <DiscIcon />
      </span>
      <span className={styles.labelText}>
        <span className={styles.labelName}>{name}</span>
        <span className={styles.labelMeta}>
          {area
            ? t('search.compactItem.recordLabelWithArea', {
                defaultValue: 'Record label · {{area}}',
                area,
              })
            : t('search.compactItem.recordLabel', { defaultValue: 'Record label' })}
        </span>
      </span>
      <span className={styles.labelChevron} aria-hidden="true">
        <ChevronIcon />
      </span>
    </a>
  );
}

export function CoverCard({
  name,
  sub,
  image,
  round = false,
  badge,
  href,
  onOpen,
  actionLabel,
  onAction,
  sources,
}: {
  name: string;
  sub: string;
  image?: string;
  round?: boolean;
  badge?: string;
  /** "All sources": where this release was found */
  sources?: readonly string[];
  /** a label or anything else that is a page, opens as a link */
  href?: string;
  onOpen?: () => void;
  /** the round button on the cover, e.g. "Download OK Computer" */
  actionLabel?: string;
  onAction?: () => void;
}) {
  const img = useImage(image);
  const body = (
    <>
      <div className={`${styles.cover}${round ? ` ${styles.coverRound}` : ''}`}>
        {img.show ? (
          <img src={image} alt="" loading="lazy" onError={img.onError} />
        ) : (
          <span className={styles.coverPh} aria-hidden="true">
            {initials(name)}
          </span>
        )}
        {badge ? <span className={`${styles.badge} ${styles.coverBadge}`}>{badge}</span> : null}
        {onAction ? (
          <button
            type="button"
            className={styles.coverAction}
            aria-label={actionLabel}
            title={actionLabel}
            onClick={(event) => {
              event.stopPropagation();
              event.preventDefault();
              onAction();
            }}
          >
            <DownloadIcon />
          </button>
        ) : null}
      </div>
      <span className={styles.coverName}>{name}</span>
      <span className={styles.coverSub}>{sub}</span>
      <SourceMarks sources={sources} />
    </>
  );
  if (href) {
    return (
      <a className={styles.coverCard} href={href}>
        {body}
      </a>
    );
  }
  return (
    <div
      className={styles.coverCard}
      role="button"
      tabIndex={0}
      aria-label={name}
      onClick={onOpen}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          onOpen?.();
        }
      }}
    >
      {body}
    </div>
  );
}

export function TrackRow({
  index,
  name,
  sub,
  image,
  duration,
  badge,
  playTitle,
  onOpen,
  onPlay,
  playlistTrack,
  sources,
}: {
  /** "All sources": where this track was found */
  sources?: readonly string[];
  index: number;
  name: string;
  sub: string;
  image?: string;
  duration: string;
  badge?: 'library' | 'wishlist';
  /** plays from the library, or streams */
  playTitle: string;
  /** opens the download for this track */
  onOpen: () => void;
  onPlay: () => void;
  /** what the + adds to a playlist; null hides it */
  playlistTrack?: UserPlaylistTrack | null;
}) {
  const { t } = useTranslation();
  const img = useImage(image);
  const title = splitTitleExtra(name);
  // a profile that can't download asks: the same modal, a request instead.
  // one that can't get music at all (#2166) has no download button; the row
  // still opens the album to see what's in it
  const { verb, cantRequest } = useMusicGet();
  const verbLabel =
    verb === 'Download'
      ? t('search.common.download', { defaultValue: 'Download' })
      : t('search.common.request', { defaultValue: 'Request' });
  return (
    <div
      className={styles.trackRow}
      role="button"
      tabIndex={0}
      aria-label={`${name}, ${sub}`}
      onClick={onOpen}
      onKeyDown={(event) => {
        if (event.target !== event.currentTarget) return;
        if (event.key === 'Enter') {
          event.preventDefault();
          onOpen();
        }
      }}
    >
      <span className={styles.trackNum}>{index + 1}</span>
      <button
        type="button"
        className={styles.trackPlay}
        aria-label={`${playTitle}: ${name}`}
        title={playTitle}
        onClick={(event) => {
          event.stopPropagation();
          onPlay();
        }}
      >
        <PlayIcon />
      </button>
      {img.show ? (
        <img className={styles.thumb} src={image} alt="" loading="lazy" onError={img.onError} />
      ) : (
        <span className={styles.thumb} aria-hidden="true" />
      )}
      <span style={{ minWidth: 0 }}>
        <span className={styles.trackTitle} style={{ display: 'block' }}>
          {title.main}
          {title.extra ? <span className={styles.trackTitleExtra}> {title.extra}</span> : null}
        </span>
        <span className={styles.trackSub} style={{ display: 'block' }}>
          {sub}
        </span>
      </span>
      <span className={styles.badgeSlot}>
        <SourceMarks sources={sources} />
        {badge === 'library' ? (
          <span className={styles.badge}>
            {t('search.common.inLibrary', { defaultValue: 'In library' })}
          </span>
        ) : badge === 'wishlist' ? (
          <span className={`${styles.badge} ${styles.badgeWish}`}>
            {t('search.common.inWishlist', { defaultValue: 'In wishlist' })}
          </span>
        ) : null}
      </span>
      <span className={styles.duration}>{duration}</span>
      {/* an empty cell when there's nothing to add, so download keeps its column */}
      {playlistTrack ? (
        <AddToPlaylistButton track={playlistTrack} className={styles.rowDownload} />
      ) : (
        <span aria-hidden="true" />
      )}
      {cantRequest ? (
        <span aria-hidden="true" />
      ) : (
        <button
          type="button"
          className={styles.rowDownload}
          aria-label={t('search.compactItem.actionNamed', {
            defaultValue: '{{verb}} {{name}}',
            verb: verbLabel,
            name,
          })}
          title={verbLabel}
          onClick={(event) => {
            event.stopPropagation();
            onOpen();
          }}
        >
          <DownloadIcon />
        </button>
      )}
    </div>
  );
}
