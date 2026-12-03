/**
 * Discover's "Music news": the newest stories about your artists, and the
 * way to all of them (/news). With nothing about your artists yet it shows
 * the top stories instead, and says so.
 */

import { useQuery } from '@tanstack/react-query';

import { appURL } from '@/platform/url-base';

import { newsQuery } from '../-news.api';
import { DiscoverSection } from '../../discover/-ui/discover-section';
import s from './news.module.css';
import { StoryCard } from './story-card';

export const SHELF_STORIES = 4;

export function NewsShelf() {
  const mine = useQuery(newsQuery('for-you', '', SHELF_STORIES));
  const fallback = !mine.isPending && !(mine.data?.stories ?? []).length && mine.data?.enabled;
  const top = useQuery({ ...newsQuery('top', '', SHELF_STORIES), enabled: Boolean(fallback) });
  const data = fallback ? top.data : mine.data;
  const stories = data?.stories ?? [];
  const off = mine.data && !mine.data.enabled;
  return (
    <DiscoverSection
      id="music-news"
      title="Music news"
      subtitle={
        off
          ? 'Music news is off'
          : fallback
            ? 'Nothing about your artists yet, so here are the top stories'
            : 'The latest about your artists, from music sites'
      }
      count={stories.length}
      loaded={!mine.isPending && (!fallback || !top.isPending)}
      emptyMessage={
        mine.isError
          ? "Couldn't load the news"
          : off
            ? 'Music news is off'
            : data?.refreshing
              ? 'Checking the feeds…'
              : 'No stories yet'
      }
      actions={
        <a className="discover-build-mix-btn" href={appURL('/news')} data-all-news="">
          All news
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
