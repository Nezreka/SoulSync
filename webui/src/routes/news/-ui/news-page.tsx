/**
 * /news: music news. For you is the stories about your artists (your
 * Watchlist, what you play most, your library); Top stories is everything
 * from the feeds that are on, newest first. A group narrows it to one kind
 * of site. A feed that didn't answer keeps its stories, and the page says so.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { useTranslation } from '@/i18n';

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
  const { t } = useTranslation();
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
      window.showToast?.(
        t('news.page.toastSaved', { defaultValue: 'Saved to your inbox' }),
        'success',
      );
      void qc.invalidateQueries({ queryKey: NEWS_KEY });
      window.refreshDiscoverInboxBadge?.();
    },
    onError: () =>
      window.showToast?.(
        t('news.page.toastSaveError', { defaultValue: "Couldn't save it" }),
        'error',
      ),
  });
  const turnOn = useMutation({
    mutationFn: () => setNewsEnabled(true),
    onSuccess: () => qc.invalidateQueries({ queryKey: NEWS_KEY }),
    onError: () =>
      window.showToast?.(
        t('news.page.toastTurnOnError', { defaultValue: "Couldn't turn music news on" }),
        'error',
      ),
  });

  const notify = useQuery({ queryKey: [...NEWS_KEY, 'notify'], queryFn: fetchNewsNotify });
  const setNotify = useMutation({
    mutationFn: (on: boolean) => setNewsNotify(on),
    onSuccess: (res) => qc.setQueryData([...NEWS_KEY, 'notify'], res),
    onError: () =>
      window.showToast?.(
        t('news.page.toastNotifyError', { defaultValue: "Couldn't save that" }),
        'error',
      ),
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
          <div className={s.eyebrow}>{t('news.page.eyebrow', { defaultValue: 'News' })}</div>
          <h1 className={s.h1}>{t('news.page.title', { defaultValue: 'Music news' })}</h1>
          <div className={s.headMeta}>
            {data?.refreshing
              ? t('news.page.checkingFeeds', { defaultValue: 'Checking the feeds…' })
              : data?.last_run
                ? t('news.page.checkedAt', {
                    ago: ago(data.last_run),
                    defaultValue: 'Checked {{ago}}',
                  })
                : ''}
          </div>
        </div>
        <div className={s.tools}>
          <div
            className={s.seg}
            role="group"
            aria-label={t('news.page.storiesGroup', { defaultValue: 'Stories' })}
          >
            {(['for-you', 'top'] as const).map((m) => (
              <button key={m} type="button" aria-pressed={mode === m} onClick={() => pick(m)}>
                {m === 'for-you'
                  ? t('news.page.forYou', { defaultValue: 'For you' })
                  : t('news.page.topStories', { defaultValue: 'Top stories' })}
              </button>
            ))}
          </div>
          <label
            className={s.notify}
            title={t('news.page.notifyHint', {
              defaultValue: 'A notification when a story is about an artist on your watchlist',
            })}
          >
            <input
              type="checkbox"
              role="switch"
              checked={Boolean(notify.data?.on)}
              disabled={!notify.data || setNotify.isPending}
              onChange={(e) => setNotify.mutate(e.target.checked)}
            />
            <span>
              {t('news.page.notifyLabel', { defaultValue: 'Tell me about artists I watch' })}
            </span>
          </label>
          {data?.admin ? (
            <button type="button" className={s.btn} onClick={() => setFeedsOpen(true)}>
              {t('news.page.feedsButton', { defaultValue: 'Feeds' })}
            </button>
          ) : null}
        </div>
      </header>

      {groups.length > 1 ? (
        <div
          className={s.groups}
          role="group"
          aria-label={t('news.page.kindOfSite', { defaultValue: 'Kind of site' })}
        >
          {[{ id: '', label: t('news.page.all', { defaultValue: 'All' }) }, ...groups].map((g) => (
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
          <p>{t('news.page.off', { defaultValue: 'Music news is off.' })}</p>
          {data.admin ? (
            <button
              type="button"
              className={s.btnPrimary}
              disabled={turnOn.isPending}
              onClick={() => turnOn.mutate()}
            >
              {t('news.page.turnOn', { defaultValue: 'Turn it on' })}
            </button>
          ) : (
            <p className={s.note}>
              {t('news.page.adminCanTurnOn', { defaultValue: 'An admin can turn it on.' })}
            </p>
          )}
        </div>
      ) : q.isError && !data ? (
        <div className={s.empty}>
          {t('news.page.loadError', {
            defaultValue: 'Couldn’t load the news. Try again in a moment.',
          })}
        </div>
      ) : !data ? (
        <div className={s.empty} aria-busy="true">
          {t('news.page.loadingNews', { defaultValue: 'Loading the news…' })}
        </div>
      ) : !stories.length ? (
        <div className={s.empty}>
          {mode === 'for-you' ? (
            <>
              <p>
                {data.refreshing
                  ? t('news.page.checkingForYou', {
                      defaultValue: 'Checking the feeds for news about your artists…',
                    })
                  : t('news.page.nothingAboutArtists', {
                      defaultValue: 'Nothing about your artists in the last 30 days.',
                    })}
              </p>
              <button type="button" className={s.btn} onClick={() => pick('top')}>
                {t('news.page.seeTopStories', { defaultValue: 'See top stories' })}
              </button>
            </>
          ) : (
            <p>
              {data.refreshing
                ? t('news.page.fetchingFirst', { defaultValue: 'Fetching the first stories…' })
                : t('news.page.noStories', { defaultValue: 'No stories yet.' })}
            </p>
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
              {q.isFetching
                ? t('news.page.loadingMore', { defaultValue: 'Loading…' })
                : t('news.page.showMore', { defaultValue: 'Show more' })}
            </button>
          ) : null}
          <p className={s.note}>
            {mode === 'for-you'
              ? t('news.page.noteForYou', {
                  defaultValue:
                    'Stories that name an artist on your Watchlist, one you play a lot, or one in your library. ',
                })
              : ''}
            {t('news.page.noteAbout', {
              defaultValue:
                'Headlines and summaries from each site’s feed; the story opens on the site. Kept for 30 days.',
            })}
          </p>
        </>
      )}
      {data?.admin ? <FeedsPanel open={feedsOpen} onClose={() => setFeedsOpen(false)} /> : null}
    </div>
  );
}
