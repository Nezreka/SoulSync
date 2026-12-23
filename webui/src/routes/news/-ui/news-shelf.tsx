/**
 * Discover's "Music news": the newest stories about your artists, and the
 * way to all of them (/news). With nothing about your artists yet it shows
 * the top stories instead, and says so.
 */

import { useQuery } from '@tanstack/react-query';

import { useTranslation } from '@/i18n';
import { appURL } from '@/platform/url-base';

import { newsQuery } from '../-news.api';
import { DiscoverSection } from '../../discover/-ui/discover-section';
import s from './news.module.css';
import { StoryCard } from './story-card';

export const SHELF_STORIES = 4;

export function NewsShelf() {
  const { t } = useTranslation();
  const mine = useQuery(newsQuery('for-you', '', SHELF_STORIES));
  const fallback = !mine.isPending && !(mine.data?.stories ?? []).length && mine.data?.enabled;
  const top = useQuery({ ...newsQuery('top', '', SHELF_STORIES), enabled: Boolean(fallback) });
  const data = fallback ? top.data : mine.data;
  const stories = data?.stories ?? [];
  const off = mine.data && !mine.data.enabled;
  return (
    <DiscoverSection
      id="music-news"
      title={t('news.shelf.title', { defaultValue: 'Music news' })}
      subtitle={
        off
          ? t('news.shelf.off', { defaultValue: 'Music news is off' })
          : fallback
            ? t('news.shelf.fallback', {
                defaultValue: 'Nothing about your artists yet, so here are the top stories',
              })
            : t('news.shelf.latest', {
                defaultValue: 'The latest about your artists, from music sites',
              })
      }
      count={stories.length}
      loaded={!mine.isPending && (!fallback || !top.isPending)}
      emptyMessage={
        mine.isError
          ? t('news.shelf.loadError', { defaultValue: "Couldn't load the news" })
          : off
            ? t('news.shelf.off', { defaultValue: 'Music news is off' })
            : data?.refreshing
              ? t('news.shelf.checkingFeeds', { defaultValue: 'Checking the feeds…' })
              : t('news.shelf.noStories', { defaultValue: 'No stories yet' })
      }
      actions={
        <a className="discover-build-mix-btn" href={appURL('/news')} data-all-news="">
          {t('news.shelf.allNews', { defaultValue: 'All news' })}
        </a>
      }
    >
      <div className={s.shelf}>
        {stories.map((st) => (
          <StoryCard key={st.id} story={st} />
        ))}
      </div>
    </DiscoverSection>
  );
}
