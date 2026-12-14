/**
 * Adapts /api/live/channels and /api/live/programs into standard Guide Channel
 * objects so real Live TV channels sit alongside virtual library channels on
 * one timeline (#2672): the same rows, time controls, search and favorites.
 */

import type { Channel } from './channels';
import type { LiveChannel, LiveProgram } from './live';
import type { GuideProgram, LiveFacts } from './schedule';

/** a channel with no XMLTV match: its rows say so instead of repeating the name (#2669) */
export const NO_GUIDE_DATA = 'No guide data';

function isPlaceholder(p: LiveProgram): boolean {
  return Boolean((p as LiveProgram & { placeholder?: boolean }).placeholder);
}

export function liveChannelToGuideChannel(
  ch: LiveChannel,
  programs: readonly LiveProgram[],
): Channel {
  const pool = programs.map((p, idx) => ({
    key: `live:${ch.id}:${p.start_ts}:${idx}`,
    title: isPlaceholder(p) ? NO_GUIDE_DATA : p.title || ch.display_name,
    subtitle: isPlaceholder(p)
      ? undefined
      : [p.episode_num, p.subtitle].filter(Boolean).join(' · ') || undefined,
    seconds: Math.max(60, Math.round(p.end_ts - p.start_ts)),
    href: `/player/guide?filter=all`,
    // the program's own artwork; the station's logo is the channel column's
    art: p.icon_url || ch.logo || ch.logo_url || null,
    kind: 'movie' as const,
    live: liveFacts(p),
  }));

  const parsedNum = Number.parseFloat(ch.guide_number || '');
  return {
    id: `live:${ch.id}`,
    name: ch.display_name || ch.name,
    kind: 'live',
    blurb: [
      ch.source_kind === 'hdhomerun' ? 'Antenna' : 'Live TV',
      ch.guide_number ? `ch ${ch.guide_number}` : null,
      ch.group_title,
    ]
      .filter(Boolean)
      .join(' · '),
    pool,
    liveChannelId: ch.id,
    number: Number.isFinite(parsedNum) ? parsedNum : undefined,
    logo: ch.logo ?? ch.logo_url ?? null,
    groups: ch.groups ?? (ch.group_title ? [ch.group_title] : []),
  };
}

/** what the feed says about one airing, as the guide reads it */
export function liveFacts(p: LiveProgram): LiveFacts {
  const placeholder = isPlaceholder(p);
  return {
    description: placeholder ? null : p.description || null,
    episode: p.episode_num || null,
    categories: placeholder ? [] : (p.categories ?? (p.category ? [p.category] : [])),
    live: !placeholder && !!p.is_live,
    isNew: !placeholder && !!p.is_new,
    repeat: !placeholder && !!p.is_repeat,
    premiere: !placeholder && !!p.is_premiere,
    quality: placeholder ? null : (p.video_quality ?? null),
    rating: placeholder ? null : (p.rating ?? null),
    placeholder,
  };
}

/** the channel's real airings on the timeline, at their own times (not a made schedule) */
export function liveSchedule(channel: Channel, programs: readonly LiveProgram[]): GuideProgram[] {
  return programs.map((p, idx) => ({
    ...channel.pool[idx],
    start: p.start_ts * 1000,
    end: p.end_ts * 1000,
  })) as GuideProgram[];
}
