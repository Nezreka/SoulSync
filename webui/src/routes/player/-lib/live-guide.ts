/**
 * Adapts /api/live/channels and /api/live/programs into standard Guide Channel
 * objects so real Live TV channels sit alongside virtual library channels on
 * one timeline (#2672): the same rows, time controls, search and favorites.
 */

import { appURL } from '@/platform/url-base';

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
  const name = ch.display_name || ch.name;
  return {
    id: `live:${ch.id}`,
    name,
    kind: 'live',
    blurb: stationLine(ch, name),
    pool,
    liveChannelId: ch.id,
    number: Number.isFinite(parsedNum) ? parsedNum : undefined,
    numberLabel: ch.guide_number?.trim() || undefined,
    logo: stationLogo(ch.logo ?? ch.logo_url),
    groups: ch.groups ?? (ch.group_title ? [ch.group_title] : []),
  };
}

/**
 * a station's logo as this page can show it. tuners and iptv playlists mostly
 * have plain http ones, often in the home network, and a page opened over https
 * may not load those: the server fetches them
 */
export function stationLogo(
  url: string | null | undefined,
  secure = window.location.protocol === 'https:',
): string | null {
  if (!url) return null;
  if (url.startsWith('/')) return appURL(url);
  return secure && /^http:\/\//i.test(url)
    ? appURL(`/api/image-proxy?url=${encodeURIComponent(url)}`)
    : url;
}

/** a broadcast call sign in a channel's guide id: "KTVI.us", "KTVIDT",
 *  "WABC-DT" are KTVI and WABC */
export function callSign(id: string | null | undefined): string | null {
  const m = /^([KWC][A-Z]{2,3})(?:-?(?:DT\d?|TV|LD|CD|HD|LP))?(?:\.[a-z]{2})?$/.exec(
    (id ?? '').trim(),
  );
  return m ? m[1] : null;
}

/** groups that say nothing about a station */
const GENERIC_GROUPS = new Set([
  'live tv',
  'tv',
  'all',
  'all channels',
  'uncategorized',
  'other',
  'channels',
]);

/** a station's second line in the guide (#2712): its call sign and its
 *  category, what the station's name doesn't already say. never the number
 *  (it has its own column) or a generic "Live TV" */
export function stationLine(ch: LiveChannel, name: string): string {
  const sign = callSign(ch.tvg_id) ?? callSign(ch.epg_id) ?? callSign(ch.effective_epg_id);
  const named = name.toUpperCase();
  const group = (ch.groups?.length ? ch.groups : ch.group_title ? [ch.group_title] : []).find(
    (g) =>
      g && !GENERIC_GROUPS.has(g.trim().toLowerCase()) && !named.includes(g.trim().toUpperCase()),
  );
  return [sign && !named.includes(sign) ? sign : null, group?.trim() || null]
    .filter(Boolean)
    .join(' • ');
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
