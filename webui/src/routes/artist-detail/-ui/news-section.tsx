/**
 * "In the news": the newest stories about this artist from the music sites
 * SoulSync reads (core/discovery/news.py), matched with the same rules as the
 * News page. Renders nothing when there are none, or news is off.
 */

import { useEffect, useState } from 'react';

import { dateLocale, useTranslation } from '@/i18n';
import { useHiddenPages } from '@/platform/features';
import { appURL } from '@/platform/url-base';

interface ArtistStory {
  id: number;
  title: string;
  link: string;
  published: string | null;
  source: { name: string };
}

function when(iso: string | null): string {
  if (!iso) return '';
  const d = new Date(iso);
  return Number.isNaN(d.getTime())
    ? ''
    : d.toLocaleDateString(dateLocale(), { month: 'short', day: 'numeric' });
}

export function NewsSection({ artistName }: { artistName: string }) {
  const { t } = useTranslation();
  const [stories, setStories] = useState<ArtistStory[]>([]);
  const newsHidden = useHiddenPages().includes('news');

  useEffect(() => {
    setStories([]);
    if (!artistName) return;
    let live = true;
    void fetch(`/api/discover/news/artist?${new URLSearchParams({ name: artistName })}`)
      .then((r) => (r.ok ? r.json() : null))
      .then((payload: { stories?: ArtistStory[] } | null) => {
        if (live) setStories(payload?.stories ?? []);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [artistName]);

  if (!stories.length) return null;
  return (
    <div className="artist-concerts-section" data-artist-news="">
      <h3 className="artist-concerts-title">
        {t('artist.news.title', { defaultValue: 'In the news' })}
      </h3>
      <div className="artist-concerts-block">
        <ul className="artist-concerts-list">
          {stories.map((s) => (
            <li className="artist-concert-row" key={s.id}>
              <span className="artist-concert-date">{when(s.published)}</span>
              <span className="artist-concert-where">
                <a
                  className="artist-concert-link"
                  href={s.link}
                  target="_blank"
                  rel="noreferrer noopener"
                >
                  {s.title}
                </a>
                {s.source?.name ? <> · {s.source.name}</> : null}
              </span>
            </li>
          ))}
        </ul>
        {/* the rest lives on the News page, unless this profile hid it */}
        {!newsHidden && (
          <a className="artist-concert-link" href={appURL('/news')} data-all-news="">
            {t('artist.news.allNews', { defaultValue: 'All music news' })}
          </a>
        )}
      </div>
    </div>
  );
}
