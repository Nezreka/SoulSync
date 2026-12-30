import { useQueryClient } from '@tanstack/react-query';
import { useCallback, useState } from 'react';

import { useTranslation } from '@/i18n';
import { withVideoScripts } from '@/platform/shell/video-scripts';

import type { VideoEpisode, VideoMedia, VideoMovieItem, VideoShowItem } from './-video.types';

import {
  type VideoActionTarget,
  VIDEO_WISHLIST_QUERY_KEY,
  clearVideoWishlist,
  downloadAllYoutubeWaiting,
  downloadYoutubeNow,
  removeVideoWish,
  removeYoutubeWish,
  retryVideoAllSources,
  searchAllVideoMissing,
  searchVideoNow,
  unfollowYoutubeChannel,
} from './-video.api';
import {
  clearLabel,
  downloadAllToast,
  retryToast,
  searchAllToast,
  searchNowToast,
} from './-video.helpers';
import { MEDIA_KIND } from './-video.types';

const toast = (message: string, type: string) => window.showToast?.(message, type);

/** the event every other video surface (the nav badge, the calendar) listens for. */
export const VIDEO_WISHLIST_CHANGED = 'soulsync:video-wishlist-changed';

function announceChange(): void {
  document.dispatchEvent(new CustomEvent(VIDEO_WISHLIST_CHANGED));
}

/** a stable key per action target, so one row's button can stand down alone. */
export function targetKey(verb: string, t: VideoActionTarget | string): string {
  if (typeof t === 'string') return `${verb}:${t}`;
  return `${verb}:${t.scope}:${t.tmdb_id}:${t.season_number ?? ''}:${t.episode_number ?? ''}`;
}

/**
 * Every write the page makes. Each shows the vanilla page's toast for the same
 * outcome, then refreshes the list and tells the rest of the app (the nav badge,
 * the calendar) the wishlist changed.
 */
export function useVideoWishlistActions(media: VideoMedia) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  // in flight right now: the button stands down.
  const [busy, setBusy] = useState<ReadonlySet<string>>(new Set());
  // a "Search now" that queued something stays down until the list reloads,
  // like the vanilla button did. a reload drops these.
  const [queued, setQueued] = useState<ReadonlySet<string>>(new Set());

  const refresh = useCallback(async () => {
    setQueued(new Set());
    await queryClient.invalidateQueries({ queryKey: VIDEO_WISHLIST_QUERY_KEY });
  }, [queryClient]);

  const run = useCallback(async (key: string, work: () => Promise<void>) => {
    setBusy((prev) => new Set(prev).add(key));
    try {
      await work();
    } finally {
      setBusy((prev) => {
        const next = new Set(prev);
        next.delete(key);
        return next;
      });
    }
  }, []);

  const isBusy = (key: string) => busy.has(key) || queued.has(key);

  const searchNow = (target: VideoActionTarget) => {
    const key = targetKey('hunt', target);
    return run(key, async () => {
      try {
        const res = await searchVideoNow(target);
        if (!res || !res.success) throw new Error();
        const notice = searchNowToast(res);
        toast(notice.message, notice.type);
        if (!res.missing_target && res.queued) setQueued((prev) => new Set(prev).add(key));
      } catch {
        toast(
          t('wishlist.videoActions.searchCouldNotStart', {
            defaultValue: 'Search could not start',
          }),
          'error',
        );
      }
    });
  };

  const retry = (target: VideoActionTarget) =>
    run(targetKey('retry', target), async () => {
      try {
        const res = await retryVideoAllSources(target);
        if (!res || !res.success) throw new Error();
        const notice = retryToast(res);
        toast(notice.message, notice.type);
        await refresh();
      } catch {
        toast(
          t('wishlist.videoActions.retryCouldNotStart', {
            defaultValue: 'Retry could not start',
          }),
          'error',
        );
      }
    });

  const youtubeNow = (show: VideoShowItem, ep: VideoEpisode) =>
    run(targetKey('yt-now', ep.source_id || ''), async () => {
      try {
        const res = await downloadYoutubeNow({
          video_id: ep.source_id || '',
          channel_id: show.youtube_id || null,
          channel_title: show.title || null,
          video_title: ep.title || 'Untitled',
          published_at: ep.air_date || null,
        });
        if (!res || !res.success) throw new Error(res?.error || 'failed');
        toast(
          res.already
            ? t('wishlist.videoActions.alreadyDownloading', {
                defaultValue: 'Already downloading',
              })
            : t('wishlist.common.downloadingNow', { defaultValue: 'Downloading now' }),
          'success',
        );
        setQueued((prev) => new Set(prev).add(targetKey('yt-now', ep.source_id || '')));
      } catch (err) {
        toast(
          (err as Error)?.message ||
            t('wishlist.videoActions.couldNotStartThatDownload', {
              defaultValue: 'Could not start that download',
            }),
          'error',
        );
      }
    });

  const bulk = () =>
    run('bulk', async () => {
      if (media === 'youtube') {
        try {
          const res = await downloadAllYoutubeWaiting();
          if (!res || !res.success) throw new Error(res?.error || 'failed');
          const notice = downloadAllToast(res);
          toast(notice.message, notice.type);
          await refresh();
        } catch (err) {
          toast(
            (err as Error)?.message ||
              t('wishlist.videoActions.couldNotStartDownloads', {
                defaultValue: 'Could not start the downloads',
              }),
            'error',
          );
        }
        return;
      }
      try {
        const res = await searchAllVideoMissing();
        if (!res || !res.success) throw new Error();
        const notice = searchAllToast(res.kinds);
        toast(notice.message, notice.type);
      } catch {
        toast(
          t('wishlist.videoActions.searchCouldNotStart', {
            defaultValue: 'Search could not start',
          }),
          'error',
        );
      }
    });

  const removed = async () => {
    toast(
      t('wishlist.videoActions.removedFromWishlist', { defaultValue: 'Removed from wishlist' }),
      'info',
    );
    announceChange();
    await refresh();
  };

  /** one movie / episode / season / whole show. bigger scopes confirm first. */
  const remove = (target: VideoActionTarget, confirmText?: string) =>
    run(targetKey('rm', target), async () => {
      if (confirmText) {
        const ok = await window.showConfirmDialog?.({
          title: t('wishlist.common.removeFromWishlist', { defaultValue: 'Remove from wishlist' }),
          message: confirmText,
          confirmText: t('wishlist.common.remove', { defaultValue: 'Remove' }),
          destructive: true,
        });
        if (ok === false) return;
      }
      try {
        const res = await removeVideoWish(target);
        if (!res || !res.success) return;
        await removed();
      } catch {
        /* the button comes back; nothing was removed */
      }
    });

  const removeYoutubeVideos = (key: string, ids: string[], confirmText?: string) =>
    run(targetKey('rm', key), async () => {
      if (!ids.length) return;
      if (confirmText) {
        const ok = await window.showConfirmDialog?.({
          title: t('wishlist.common.removeFromWishlist', { defaultValue: 'Remove from wishlist' }),
          message: confirmText,
          confirmText: t('wishlist.common.remove', { defaultValue: 'Remove' }),
          destructive: true,
        });
        if (ok === false) return;
      }
      try {
        await Promise.all(ids.map((id) => removeYoutubeWish('video', id)));
        await removed();
      } catch {
        /* the button comes back */
      }
    });

  /** the channel's videos come off the wishlist AND the channel is unfollowed. */
  const removeChannel = (show: VideoShowItem) =>
    run(targetKey('rm', `channel:${show.youtube_id}`), async () => {
      const ok = await window.showConfirmDialog?.({
        title: t('wishlist.videoActions.removeChannel', { defaultValue: 'Remove channel' }),
        message: t('wishlist.videoActions.removeChannelMessage', {
          defaultValue: 'Unfollow "{{title}}" and remove its {{count}} videos from the wishlist?',
          defaultValue_one:
            'Unfollow "{{title}}" and remove its {{count}} video from the wishlist?',
          defaultValue_other:
            'Unfollow "{{title}}" and remove its {{count}} videos from the wishlist?',
          title: show.title,
          count: show.wanted,
        }),
        confirmText: t('wishlist.common.remove', { defaultValue: 'Remove' }),
        destructive: true,
      });
      if (ok === false) return;
      try {
        await unfollowYoutubeChannel(show.youtube_id || '');
        await removeYoutubeWish('channel', show.youtube_id || '');
        await removed();
      } catch {
        /* the button comes back */
      }
    });

  const clearAll = () =>
    run('clear', async () => {
      const label = clearLabel(media);
      const ok = await window.showConfirmDialog?.({
        title: t('wishlist.videoActions.clearWishlist', { defaultValue: 'Clear wishlist' }),
        message: t('wishlist.videoActions.clearWishlistMessage', {
          defaultValue: 'Remove ALL {{label}} from your wishlist? This can’t be undone.',
          label,
        }),
        confirmText: t('wishlist.common.clearAll', { defaultValue: 'Clear all' }),
        cancelText: t('common.action.cancel', { defaultValue: 'Cancel' }),
        destructive: true,
      });
      if (ok === false) return;
      try {
        const res = await clearVideoWishlist(MEDIA_KIND[media]);
        if (res && res.success) {
          toast(
            t('wishlist.videoActions.clearedToast', {
              defaultValue: 'Cleared {{count}} {{label}} from your wishlist',
              count: res.removed || 0,
              label,
            }),
            'success',
          );
          announceChange();
          await refresh();
        } else {
          toast(
            t('wishlist.videoActions.couldNotClearWishlist', {
              defaultValue: 'Could not clear wishlist',
            }),
            'error',
          );
        }
      } catch {
        toast(
          t('wishlist.videoActions.couldNotClearWishlist', {
            defaultValue: 'Could not clear wishlist',
          }),
          'error',
        );
      }
    });

  /** the shared release picker (VideoDownload.manualSearch), as the old page opened it. */
  const manualSearch = (
    wanted: Parameters<NonNullable<NonNullable<Window['VideoDownload']>['manualSearch']>>[0],
  ) =>
    withVideoScripts(() => {
      const ms = window.VideoDownload?.manualSearch;
      if (ms) {
        ms(wanted);
        return;
      }
      toast(
        t('wishlist.videoActions.manualSearchUnavailable', {
          defaultValue: 'Manual search unavailable',
        }),
        'error',
      );
    });

  const pickMovie = (movie: VideoMovieItem) => {
    manualSearch({
      title: movie.title || '',
      scope: 'movie',
      year: movie.year || null,
      poster: movie.poster_url || null,
    });
  };

  const pickEpisodes = (show: VideoShowItem, season: number, episode: number | null) => {
    manualSearch({
      title: show.title || '',
      scope: episode == null ? 'season' : 'episode',
      season,
      episode,
      year: show.year || null,
      poster: show.poster_url || null,
    });
  };

  return {
    /** #2517: everyone's wishlist is a look; changes are made on your own. */
    readOnly: false as boolean,
    /** #2560: but an admin there may still search for whoever wants it */
    searchOthers: false as boolean,
    isBusy,
    searchNow,
    retry,
    youtubeNow,
    bulk,
    remove,
    removeYoutubeVideos,
    removeChannel,
    clearAll,
    pickMovie,
    pickEpisodes,
    refresh,
  };
}

export type VideoWishlistActions = ReturnType<typeof useVideoWishlistActions>;

/** #2560: a search button shows on your own wishlist, and on everyone's for
 *  whoever may search there */
export function canSearch(actions: VideoWishlistActions): boolean {
  return !actions.readOnly || actions.searchOthers;
}

/** #2560: the same actions, searching that profile's wish (its library and
 *  quality profile), as everyone's view does */
export function forOwner(
  actions: VideoWishlistActions,
  profileId: number | null,
): VideoWishlistActions {
  if (profileId == null || !actions.searchOthers) return actions;
  return {
    ...actions,
    searchNow: (target: VideoActionTarget) =>
      actions.searchNow({ ...target, for_profile: profileId }),
    retry: (target: VideoActionTarget) => actions.retry({ ...target, for_profile: profileId }),
  };
}
