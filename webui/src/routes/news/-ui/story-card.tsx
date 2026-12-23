/**
 * One story: the picture, where it's from and when, the headline, a line of
 * summary and which of your artists it's about. The headline is the link
 * (to the site, never re-hosted); saving it to the inbox is the quiet icon.
 */

import clsx from 'clsx';
import { useState } from 'react';

import { useTranslation } from '@/i18n';
import { browserSafeImageUrl } from '@/platform/artwork-thumb';

import type { NewsArtist, NewsStory } from '../-news.api';

import { ago, reasonLabel } from '../-news.api';
import { artistDetailPath, inLibraryArtistPath } from '../../search/-search.helpers';
import s from './news.module.css';

/** an artist's page: the library's when we know the artist there, else the
 *  provider's when the watchlist knows its id, else none */
export function artistPath(a: NewsArtist): string {
  if (a.artist_id) return inLibraryArtistPath({ library_v2_id: a.artist_id });
  if (a.spotify_artist_id) return artistDetailPath(a.spotify_artist_id, 'spotify', a.name);
  if (a.deezer_artist_id) return artistDetailPath(a.deezer_artist_id, 'deezer', a.name);
  if (a.itunes_artist_id) return artistDetailPath(a.itunes_artist_id, 'itunes', a.name);
  return '';
}

export function ArtistChips({ artists }: { artists: NewsArtist[] }) {
  if (!artists.length) return null;
  return (
    <span className={s.chips}>
      {artists.slice(0, 3).map((a) => {
        const href = artistPath(a);
        const why = reasonLabel(a.reason);
        return href ? (
          <a key={a.name} className={s.chip} data-reason={a.reason} href={href} title={why}>
            {a.name}
          </a>
        ) : (
          <span key={a.name} className={s.chip} data-reason={a.reason} title={why}>
            {a.name}
          </span>
        );
      })}
    </span>
  );
}

function SaveButton({ story, onSave }: { story: NewsStory; onSave?: (story: NewsStory) => void }) {
  const { t } = useTranslation();
  if (!onSave) return null;
  const saved = Boolean(story.saved);
  return (
    <button
      type="button"
      className={s.save}
      aria-pressed={saved}
      aria-label={
        saved
          ? t('news.card.savedLabel', { title: story.title, defaultValue: 'Saved: {{title}}' })
          : t('news.card.saveLabel', {
              title: story.title,
              defaultValue: 'Save {{title}} to your inbox',
            })
      }
      title={
        saved
          ? t('news.card.savedTitle', { defaultValue: 'In your inbox, saved' })
          : t('news.card.saveTitle', { defaultValue: 'Save to your inbox' })
      }
      disabled={saved}
      onClick={() => onSave(story)}
    >
      <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
        <path
          d="M7 4h10a1 1 0 0 1 1 1v15l-6-4-6 4V5a1 1 0 0 1 1-1z"
          fill={saved ? 'currentColor' : 'none'}
          stroke="currentColor"
          strokeWidth="1.9"
          strokeLinejoin="round"
        />
      </svg>
    </button>
  );
}

function Picture({ story, className }: { story: NewsStory; className: string }) {
  const [broken, setBroken] = useState(false);
  const src = story.image && !broken ? browserSafeImageUrl(story.image) : '';
  return src ? (
    <img className={className} src={src} alt="" loading="lazy" onError={() => setBroken(true)} />
  ) : (
    // no picture: the site's name, set quietly, instead of a broken box
    <span className={clsx(className, s.noPicture)} aria-hidden="true">
      {story.source.name}
    </span>
  );
}

export function StoryCard({
  story,
  onSave,
  lead = false,
}: {
  story: NewsStory;
  onSave?: (story: NewsStory) => void;
  /** the first story, large */
  lead?: boolean;
}) {
  const when = ago(story.published);
  return (
    <article className={lead ? s.lead : s.card} data-testid="news-story">
      <a
        className={s.pictureLink}
        href={story.link}
        target="_blank"
        rel="noreferrer noopener"
        tabIndex={-1}
        aria-hidden="true"
      >
        <Picture story={story} className={lead ? s.leadPicture : s.picture} />
      </a>
      <div className={s.body}>
        <div className={s.meta}>
          <span className={s.source}>{story.source.name}</span>
          {when ? <span aria-hidden="true">·</span> : null}
          {when ? <time dateTime={story.published ?? undefined}>{when}</time> : null}
          <SaveButton story={story} onSave={onSave} />
        </div>
        <h3 className={lead ? s.leadTitle : s.title}>
          <a href={story.link} target="_blank" rel="noreferrer noopener">
            {story.title}
          </a>
        </h3>
        {story.summary ? <p className={lead ? s.leadSummary : s.summary}>{story.summary}</p> : null}
        <ArtistChips artists={story.artists} />
      </div>
    </article>
  );
}
