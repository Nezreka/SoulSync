/**
 * a youtube video opens its channel, on that video. continue watching sent
 * it to the youtube page (home) or nowhere (the youtube page itself), since
 * the app saves a bare /player/youtube and web saves named no video.
 */
import { describe, expect, it } from 'vitest';

import type { ProgressRow, YtVideo } from '../-player.types';

import { shareHref } from '../-ui/social/play-share';
import { youtubeItem } from './channels';
import { youtubeItems } from './play-items';
import { continueCard, continueRails, youtubeVideoHref } from './rails';

const row = (meta: ProgressRow['meta']): ProgressRow => ({
  item_type: 'youtube',
  item_id: 'JsRiC6vGb1E',
  position_seconds: 120,
  duration_seconds: 1468,
  finished: false,
  meta,
  updated_at: '2026-12-01T10:00:00Z',
});

const video: YtVideo = {
  id: 'JsRiC6vGb1E',
  title: 'Windows Are Absurd',
  channel_id: 'UCMOqf8ab-42UUQIdVoKwjlQ',
  channel_title: 'Practical Engineering',
  thumbnail: 'https://i.ytimg.com/vi/JsRiC6vGb1E/mqdefault.jpg',
  duration_seconds: 1468,
  published_at: null,
  views: null,
  downloaded: true,
};

const ON_VIDEO = '/player/youtube/UCMOqf8ab-42UUQIdVoKwjlQ?video=JsRiC6vGb1E';

describe('youtube links', () => {
  it('a video links to its channel, on that video', () => {
    expect(youtubeVideoHref('JsRiC6vGb1E', 'UCMOqf8ab-42UUQIdVoKwjlQ')).toBe(ON_VIDEO);
    expect(youtubeVideoHref('a b', 'UC/1')).toBe('/player/youtube/UC%2F1?video=a%20b');
    expect(youtubeVideoHref('x', null)).toBeUndefined();
    expect(youtubeVideoHref('x', '')).toBeUndefined();
  });

  it('a continue card the app saved opens the channel on that video', () => {
    // what the app writes: the youtube home, with the channel in parent_id
    // (the server fills that in, core/player/youtube.py link_items)
    const card = continueCard(
      row({
        title: 'Windows Are Absurd',
        href: '/player/youtube',
        parent_id: 'UCMOqf8ab-42UUQIdVoKwjlQ',
      }),
    );
    expect(card.href).toBe(ON_VIDEO);
    // and it lands in the continue watching rail with that link
    const [watching] = continueRails([
      row({
        href: '/player/youtube/UCMOqf8ab-42UUQIdVoKwjlQ',
        parent_id: 'UCMOqf8ab-42UUQIdVoKwjlQ',
      }),
    ]);
    expect(watching.cards[0].href).toBe(ON_VIDEO);
  });

  it('a continue card keeps the saved link when nothing names the channel', () => {
    expect(continueCard(row({ href: '/player/youtube/UC9?video=JsRiC6vGb1E' })).href).toBe(
      '/player/youtube/UC9?video=JsRiC6vGb1E',
    );
    expect(continueCard(row({ href: '/player/youtube' })).href).toBe('/player/youtube');
    // parent_id on other kinds isn't a channel
    expect(
      continueCard({ ...row({ href: '/player/tv/4', parent_id: '4' }), item_type: 'episode' }).href,
    ).toBe('/player/tv/4');
  });

  it('what the web player saves for a youtube play names the video', () => {
    const [item] = youtubeItems([video]);
    expect(item.href).toBe(ON_VIDEO);
    expect(item.parentId).toBe('UCMOqf8ab-42UUQIdVoKwjlQ');
    expect(youtubeItems([{ ...video, channel_id: null }])[0].href).toBe('/player/youtube');
  });

  it('a guide slot and a sent video open the channel on that video', () => {
    const slot = youtubeItem({
      id: 'JsRiC6vGb1E',
      youtube_id: 'JsRiC6vGb1E',
      title: 'Windows Are Absurd',
      duration_seconds: 1468,
      published_at: null,
      thumbnail_url: null,
      channel_id: 'UCMOqf8ab-42UUQIdVoKwjlQ',
      channel_title: 'Practical Engineering',
      added_at: null,
    });
    expect(slot.href).toBe(ON_VIDEO);
    const sent = {
      item_type: 'youtube',
      item_id: 'JsRiC6vGb1E',
      parent_id: 'UCMOqf8ab-42UUQIdVoKwjlQ',
      title: 'Windows Are Absurd',
      subtitle: null,
      artwork: null,
      at: null,
    } as Parameters<typeof shareHref>[0];
    expect(shareHref(sent)).toBe(ON_VIDEO);
    expect(shareHref({ ...sent, parent_id: null })).toBeNull();
  });
});
