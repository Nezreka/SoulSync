/**
 * /news: music news. For you is the stories about your artists (your
 * Watchlist, what you play most, your library); Top stories is everything
 * from the feeds that are on, newest first. A group narrows it to one kind
 * of site. A feed that didn't answer keeps its stories, and the page says so.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import type { NewsMode, NewsStory } from '../-news.api';

import {
  ago,
  failingLine,
  NEWS_KEY,
  NEWS_PAGE,
  newsQuery,
  saveStory,
  setNewsEnabled,
  fetchNewsNotify,
  setNewsNotify,
} from '../-news.api';
import { FeedsPanel } from './feeds-panel';
import s from './news.module.css';
import { StoryCard } from './story-card';

export function NewsPage() {
  const qc = useQueryClient();
  const [mode, setMode] = useState<NewsMode>('for-you');
  const [group, setGroup] = useState('');
  const [limit, setLimit] = useState(NEWS_PAGE);
  const [feedsOpen, setFeedsOpen] = useState(false);
  const q = useQuery(newsQuery(mode, group, limit));
  const data = q.data;
  const stories = data?.stories ?? [];
  const lead = stories.find((st) => st.image) ?? null;
  const rest = lead ? stories.filter((st) => st !== lead) : stories;

  const save = useMutation({
    mutationFn: (story: NewsStory) => saveStory(story.id),
    onSuccess: () => {
      window.showToast?.('Saved to your inbox', 'success');
      void qc.invalidateQueries({ queryKey: NEWS_KEY });
      window.refreshDiscoverInboxBadge?.();
    },
    onError: () => window.showToast?.("Couldn't save it", 'error'),
  });
  const turnOn = useMutation({
    mutationFn: () => setNewsEnabled(true),
    onSuccess: () => qc.invalidateQueries({ queryKey: NEWS_KEY }),
    onError: () => window.showToast?.("Couldn't turn music news on", 'error'),
  });

  const notify = useQuery({ queryKey: [...NEWS_KEY, 'notify'], queryFn: fetchNewsNotify });
  const setNotify = useMutation({
    mutationFn: (on: boolean) => setNewsNotify(on),
    onSuccess: (res) => qc.setQueryData([...NEWS_KEY, 'notify'], res),
    onError: () => window.showToast?.("Couldn't save that", 'error'),
  });

  const pick = (next: NewsMode) => {
    setMode(next);
    setLimit(NEWS_PAGE);
  };
  const failing = failingLine(data?.failing ?? []);
  const groups = data?.groups ?? [];

  return (
    <div className={s.page} data-testid="news-page">
      <header className={s.head}>
        <div>
          <div className={s.eyebrow}>News</div>
          <h1 className={s.h1}>Music news</h1>
          <div className={s.headMeta}>
            {data?.refreshing
              ? 'Checking the feeds…'
              : data?.last_run
                ? `Checked ${ago(data.last_run)}`
                : ''}
          </div>
        </div>
        <div className={s.tools}>
          <div className={s.seg} role="group" aria-label="Stories">
            {(['for-you', 'top'] as const).map((m) => (
              <button key={m} type="button" aria-pressed={mode === m} onClick={() => pick(m)}>
                {m === 'for-you' ? 'For you' : 'Top stories'}
              </button>
            ))}
          </div>
          <label
            className={s.notify}
            title="A notification when a story is about an artist on your watchlist"
          >
            <input
              type="checkbox"
              role="switch"
              checked={Boolean(notify.data?.on)}
              disabled={!notify.data || setNotify.isPending}
              onChange={(e) => setNotify.mutate(e.target.checked)}
            />
            <span>Tell me about artists I watch</span>
          </label>
          {data?.admin ? (
            <button type="button" className={s.btn} onClick={() => setFeedsOpen(true)}>
              Feeds
            </button>
          ) : null}
        </div>
      </header>

      {groups.length > 1 ? (
        <div className={s.groups} role="group" aria-label="Kind of site">
          {[{ id: '', label: 'All' }, ...groups].map((g) => (
            <button
              key={g.id || 'all'}
              type="button"
              className={s.groupChip}
              aria-pressed={group === g.id}
              onClick={() => {
                setGroup(g.id);
                setLimit(NEWS_PAGE);
              }}
            >
              {g.label}
            </button>
          ))}
        </div>
      ) : null}

      {failing ? (
        <p className={s.warning} role="status">
          {failing}
        </p>
      ) : null}

      {data && !data.enabled ? (
        <div className={s.empty}>
          <p>Music news is off.</p>
          {data.admin ? (
            <button
              type="button"
              className={s.btnPrimary}
              disabled={turnOn.isPending}
              onClick={() => turnOn.mutate()}
            >
              Turn it on
            </button>
          ) : (
            <p className={s.note}>An admin can turn it on.</p>
          )}
        </div>
      ) : q.isError && !data ? (
        <div className={s.empty}>Couldn’t load the news. Try again in a moment.</div>
      ) : !data ? (
        <div className={s.empty} aria-busy="true">
          Loading the news…
        </div>
      ) : !stories.length ? (
        <div className={s.empty}>
          {mode === 'for-you' ? (
            <>
              <p>
                {data.refreshing
                  ? 'Checking the feeds for news about your artists…'
                  : 'Nothing about your artists in the last 30 days.'}
              </p>
              <button type="button" className={s.btn} onClick={() => pick('top')}>
                See top stories
              </button>
            </>
          ) : (
            <p>{data.refreshing ? 'Fetching the first stories…' : 'No stories yet.'}</p>
          )}
        </div>
      ) : (
        <>
          {lead ? <StoryCard story={lead} lead onSave={(st) => save.mutate(st)} /> : null}
          <div className={s.grid}>
            {rest.map((st) => (
              <StoryCard key={st.id} story={st} onSave={(st2) => save.mutate(st2)} />
            ))}
          </div>
          {data.has_more && limit < 100 ? (
            <button
              type="button"
              className={s.more}
              disabled={q.isFetching}
              onClick={() => setLimit((n) => Math.min(n + NEWS_PAGE, 100))}
            >
              {q.isFetching ? 'Loading…' : 'Show more'}
            </button>
          ) : null}
          <p className={s.note}>
            {mode === 'for-you'
              ? 'Stories that name an artist on your Watchlist, one you play a lot, or one in your library. '
              : ''}
            Headlines and summaries from each site’s feed; the story opens on the site. Kept for 30
            days.
          </p>
        </>
      )}
      {data?.admin ? <FeedsPanel open={feedsOpen} onClose={() => setFeedsOpen(false)} /> : null}
    </div>
  );
}
