/**
 * Plain-words formatting for the server activity drawer. The backend sends
 * numbers (unix seconds, ms, kbps) and the strings the mockup shows verbatim;
 * everything relative ("Paused twice, 6 min", "7h 42m left") is made here.
 */

import type {
  GeoPlace,
  HistoryGroup,
  MediaKind,
  PlayMethod,
  Player,
  Pulse,
  ServerKind,
  Session,
  StatsPayload,
  Transcoder,
} from '@/shell/server-activity-types';

import { dateLocale, getLanguage, t as i18nT } from '@/i18n';

const DAYS_SHORT = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
const DAYS_LONG = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
/** the stats heatmap counts Monday as 0 */
export const WEEKDAYS_MON = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const pad = (n: number) => (n < 10 ? '0' : '') + n;

function isEnglish(): boolean {
  return getLanguage() === 'en';
}

/** a number in the reader's style: 1,234.5 in English, 1 234,5 in Russian */
export function numberText(value: number): string {
  if (isEnglish()) return value.toLocaleString('en-US');
  try {
    return value.toLocaleString(dateLocale());
  } catch {
    return String(value);
  }
}

function cap(text: string): string {
  return text ? text[0].toUpperCase() + text.slice(1) : text;
}

/** weekday names from Intl so a Russian UI reads Russian; English keeps the
 * short hand-rolled forms the rest of the drawer was built around */
function weekdayName(dayIndex: number, style: 'short' | 'long'): string {
  if (isEnglish()) return style === 'short' ? DAYS_SHORT[dayIndex] : DAYS_LONG[dayIndex];
  try {
    return new Intl.DateTimeFormat(dateLocale(), { weekday: style }).format(
      new Date(2023, 0, 1 + dayIndex),
    );
  } catch {
    return style === 'short' ? DAYS_SHORT[dayIndex] : DAYS_LONG[dayIndex];
  }
}

export function weekdayShort(dayIndex: number): string {
  return weekdayName(dayIndex, 'short');
}

/** Monday is 0 on the stats heatmap */
export function weekdayMon(index: number): string {
  return weekdayName((index + 1) % 7, 'short');
}

export function weekdayMonLong(index: number): string {
  return weekdayName((index + 1) % 7, 'long');
}

function localizedDate(date: Date, options: Intl.DateTimeFormatOptions): string {
  try {
    return new Intl.DateTimeFormat(dateLocale(), options).format(date);
  } catch {
    return `${date.getDate()} ${MONTHS[date.getMonth()]}`;
  }
}

/** 11800 -> "11.8"; whole tens drop the decimal (40000 -> "40") */
export function mbpsNumber(kbps: number | null | undefined): string {
  const m = (kbps || 0) / 1000;
  if (m >= 100) return String(Math.round(m));
  const s = m.toFixed(1);
  return s.endsWith('.0') ? s.slice(0, -2) : s;
}

export function mbps(kbps: number | null | undefined): string {
  return mbpsNumber(kbps) + ' Mbps';
}

/** a player clock: 1:08:12, 54:31, 1:35 */
export function clock(ms: number | null | undefined): string {
  const t = Math.max(0, Math.floor((ms || 0) / 1000));
  const h = Math.floor(t / 3600);
  const m = Math.floor((t % 3600) / 60);
  const s = t % 60;
  return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
}

/** a length of time: 2h 31m, 47m, 39s */
export function duration(ms: number | null | undefined): string {
  const t = Math.max(0, Math.round((ms || 0) / 1000));
  if (t < 60) {
    return i18nT('serverActivity.time.secondsShort', {
      count: t,
      defaultValue: '{{count}}s',
    });
  }
  const totalMin = Math.round(t / 60);
  if (totalMin < 60) {
    return i18nT('serverActivity.time.minutesShort', {
      count: totalMin,
      defaultValue: '{{count}}m',
    });
  }
  const h = Math.floor(totalMin / 60);
  return i18nT('serverActivity.time.hoursMinutesShort', {
    defaultValue: '{{hours}}h {{minutes}}m',
    hours: h,
    minutes: pad(totalMin % 60),
  });
}

/** hours as people say them: "286 hours", "1 hour", "40 minutes" */
export function hoursPhrase(hours: number): string {
  if (hours < 1) {
    const min = Math.round(hours * 60);
    return i18nT('serverActivity.time.minutesLong', {
      count: min,
      formatted: numberText(min),
      defaultValue: '{{formatted}} minutes',
      defaultValue_one: '{{formatted}} minute',
      defaultValue_other: '{{formatted}} minutes',
    });
  }
  const h = hours < 10 ? Math.round(hours * 10) / 10 : Math.round(hours);
  return i18nT('serverActivity.time.hoursLong', {
    count: h,
    formatted: numberText(h),
    defaultValue_one: '{{formatted}} hour',
    defaultValue_other: '{{formatted}} hours',
  });
}

/** a tile number for hours: 286, 9.4, 0.1 */
export function hoursNumber(hours: number): string {
  if (hours >= 100) return numberText(Math.round(hours));
  if (hours >= 10) return String(Math.round(hours));
  return String(Math.round(hours * 10) / 10);
}

export function count(n: number, one: string, many = one + 's'): string {
  return `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`;
}

export function playsCount(n: number): string {
  return i18nT('serverActivity.count.plays', {
    count: n,
    formatted: numberText(n),
    defaultValue_one: '{{formatted}} play',
    defaultValue_other: '{{formatted}} plays',
  });
}

export function peopleCount(n: number): string {
  return i18nT('serverActivity.count.people', {
    count: n,
    formatted: numberText(n),
    defaultValue_one: '{{formatted}} person',
    defaultValue_other: '{{formatted}} people',
  });
}

export function episodesCount(n: number): string {
  return i18nT('serverActivity.count.episodes', {
    count: n,
    formatted: numberText(n),
    defaultValue_one: '{{formatted}} episode',
    defaultValue_other: '{{formatted}} episodes',
  });
}

export function tracksCount(n: number): string {
  return i18nT('serverActivity.count.tracks', {
    count: n,
    formatted: numberText(n),
    defaultValue_one: '{{formatted}} track',
    defaultValue_other: '{{formatted}} tracks',
  });
}

export function partsCount(n: number): string {
  return i18nT('serverActivity.count.parts', {
    count: n,
    formatted: numberText(n),
    defaultValue_one: '{{formatted}} part',
    defaultValue_other: '{{formatted}} parts',
  });
}

export function stretchesCount(n: number): string {
  return i18nT('serverActivity.count.stretches', {
    count: n,
    formatted: numberText(n),
    defaultValue_one: '{{formatted}} stretch',
    defaultValue_other: '{{formatted}} stretches',
  });
}

function asDate(epochSeconds: number): Date {
  return new Date(epochSeconds * 1000);
}

/** 9:14 pm */
export function timeOfDay(epochSeconds: number): string {
  const d = asDate(epochSeconds);
  if (!isEnglish()) {
    return localizedDate(d, { hour: 'numeric', minute: '2-digit' });
  }
  const h = d.getHours();
  return `${h % 12 || 12}:${pad(d.getMinutes())} ${h < 12 ? 'am' : 'pm'}`;
}

/** an hour on the heatmap axis: 12a, 6a, 12p, 6p */
export function hourTick(h: number): string {
  if (!isEnglish()) return pad(h);
  if (h === 0) return '12a';
  if (h === 12) return '12p';
  return (h % 12) + (h < 12 ? 'a' : 'p');
}

/** "9 pm", "noon", "midnight" */
export function hourWords(h: number): string {
  const x = ((h % 24) + 24) % 24;
  if (x === 0) return i18nT('serverActivity.hour.midnight', { defaultValue: 'midnight' });
  if (x === 12) return i18nT('serverActivity.hour.noon', { defaultValue: 'noon' });
  if (isEnglish()) return `${x % 12} ${x < 12 ? 'am' : 'pm'}`;
  const part =
    x < 12
      ? x < 5
        ? i18nT('serverActivity.hour.nightWord', { defaultValue: 'night' })
        : i18nT('serverActivity.hour.morningWord', { defaultValue: 'morning' })
      : x < 17
        ? i18nT('serverActivity.hour.dayWord', { defaultValue: 'day' })
        : i18nT('serverActivity.hour.eveningWord', { defaultValue: 'evening' });
  return `${x % 12} ${part}`;
}

/** Sat 2 Nov */
export function shortDate(epochSeconds: number): string {
  const d = asDate(epochSeconds);
  if (!isEnglish()) {
    return localizedDate(d, { weekday: 'short', day: 'numeric', month: 'short' });
  }
  return `${DAYS_SHORT[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** Sat 2 Nov, 9:40 pm */
export function dateTime(epochSeconds: number): string {
  return `${shortDate(epochSeconds)}, ${timeOfDay(epochSeconds)}`;
}

/** a YYYY-MM-DD from the server, read as a calendar day (no zone shift) */
function parseDay(iso: string): Date {
  const [y, m, d] = iso.split('-').map(Number);
  return new Date(y, (m || 1) - 1, d || 1);
}

/** 2 Nov from 2026-11-02 */
export function dayLabel(iso: string): string {
  const d = parseDay(iso);
  if (!isEnglish()) return localizedDate(d, { day: 'numeric', month: 'short' });
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** Sat 2 Nov from 2026-11-02 */
export function dayLabelLong(iso: string): string {
  const d = parseDay(iso);
  if (!isEnglish()) {
    return localizedDate(d, { weekday: 'short', day: 'numeric', month: 'short' });
  }
  return `${DAYS_SHORT[d.getDay()]} ${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

/** the YYYY-MM-DD a moment falls on in a zone (history day headings) */
export function isoDay(epochSeconds: number, tz?: string): string {
  try {
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: tz,
      year: 'numeric',
      month: '2-digit',
      day: '2-digit',
    }).format(asDate(epochSeconds));
  } catch {
    const d = asDate(epochSeconds);
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }
}

/** Today, Yesterday, Saturday, or Sat 2 Nov once it is more than a week back */
export function dayHeading(iso: string, now: Date = new Date()): string {
  const day = parseDay(iso);
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const diff = Math.round((today.getTime() - day.getTime()) / 86400000);
  if (diff === 0) return i18nT('serverActivity.day.today', { defaultValue: 'Today' });
  if (diff === 1) return i18nT('serverActivity.day.yesterday', { defaultValue: 'Yesterday' });
  if (diff > 1 && diff < 7) return cap(weekdayName(day.getDay(), 'long'));
  if (!isEnglish()) {
    const opts: Intl.DateTimeFormatOptions =
      day.getFullYear() !== today.getFullYear()
        ? { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }
        : { weekday: 'short', day: 'numeric', month: 'short' };
    return localizedDate(day, opts);
  }
  const year = day.getFullYear() !== today.getFullYear() ? ` ${day.getFullYear()}` : '';
  return `${DAYS_SHORT[day.getDay()]} ${day.getDate()} ${MONTHS[day.getMonth()]}${year}`;
}

/** just now, 5 min ago, 3h ago, yesterday, 6 days ago, 2 Nov */
export function ago(epochSeconds: number | null | undefined, nowMs: number = Date.now()): string {
  if (!epochSeconds) return '';
  const s = Math.max(0, Math.floor(nowMs / 1000 - epochSeconds));
  if (s < 60) return i18nT('serverActivity.ago.justNow', { defaultValue: 'just now' });
  if (s < 3600) {
    return i18nT('serverActivity.ago.minutes', {
      count: Math.floor(s / 60),
      defaultValue: '{{count}} min ago',
    });
  }
  if (s < 86400) {
    return i18nT('serverActivity.ago.hours', {
      count: Math.floor(s / 3600),
      defaultValue: '{{count}}h ago',
    });
  }
  const days = Math.floor(s / 86400);
  if (days === 1) return i18nT('serverActivity.ago.yesterday', { defaultValue: 'yesterday' });
  if (days < 14) {
    return i18nT('serverActivity.ago.days', {
      count: days,
      defaultValue: '{{count}} days ago',
    });
  }
  const d = asDate(epochSeconds);
  if (!isEnglish()) return localizedDate(d, { day: 'numeric', month: 'short' });
  return `${d.getDate()} ${MONTHS[d.getMonth()]}`;
}

function timesWord(n: number): string {
  if (n === 1) return i18nT('serverActivity.paused.once', { defaultValue: 'once' });
  if (n === 2) return i18nT('serverActivity.paused.twice', { defaultValue: 'twice' });
  return i18nT('serverActivity.paused.times', { count: n, defaultValue: '{{count}} times' });
}

function pausedLong(pausedMs: number): string {
  const min = pausedMs / 60000;
  if (min < 1)
    return i18nT('serverActivity.paused.underMinute', { defaultValue: 'under a minute' });
  if (min < 60) {
    return i18nT('serverActivity.paused.minutes', {
      count: Math.round(min),
      defaultValue: '{{count}} min',
    });
  }
  return duration(pausedMs);
}

/** "Paused twice, 6 min" (null when it never paused) */
export function pausedPhrase(pauseCount: number, pausedMs: number): string | null {
  if (!pauseCount && !pausedMs) return null;
  const n = pauseCount || 1;
  return i18nT('serverActivity.paused.phrase', {
    defaultValue: 'Paused {{times}}, {{long}}',
    times: timesWord(n),
    long: pausedLong(pausedMs),
  });
}

/** the short form under the Paused fact: "Once, 6 min" */
export function pausedValue(pauseCount: number, pausedMs: number): string | null {
  if (!pauseCount && !pausedMs) return null;
  const n = pauseCount || 1;
  return i18nT('serverActivity.paused.value', {
    defaultValue: '{{times}}, {{long}}',
    times: cap(timesWord(n)),
    long: pausedLong(pausedMs),
  });
}

/** 3m 40s buffered, 45s buffered */
export function bufferedPhrase(seconds: number): string {
  const t = Math.round(seconds);
  if (t < 60) {
    return i18nT('serverActivity.buffered.short', {
      defaultValue: '{{seconds}}s buffered',
      seconds: t,
    });
  }
  return i18nT('serverActivity.buffered.long', {
    defaultValue: '{{minutes}}m {{seconds}}s buffered',
    minutes: Math.floor(t / 60),
    seconds: pad(t % 60),
  });
}

export function initials(name: string | null | undefined): string {
  const parts = String(name || '?')
    .trim()
    .split(/[\s._-]+/)
    .filter(Boolean);
  const first = (parts[0] || '?')[0];
  const last = parts.length > 1 ? parts[parts.length - 1][0] : (parts[0] || '')[1] || '';
  return (first + last).toUpperCase();
}

/** a stable colour pair per name, from tokens only */
const AVATAR_TONES = [
  ['var(--wanted)', 'var(--info)'],
  ['var(--warning-strong)', 'var(--danger)'],
  ['var(--success-strong)', 'var(--info)'],
  ['var(--danger-light)', 'var(--wanted)'],
  ['var(--gold)', 'var(--warning-strong)'],
  ['var(--info)', 'var(--success)'],
];
export function avatarTone(name: string | null | undefined): string {
  let h = 0;
  for (const ch of String(name || '')) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  const [a, b] = AVATAR_TONES[h % AVATAR_TONES.length];
  return `linear-gradient(135deg, ${a}, ${b})`;
}

const SERVER_WORDS: Record<ServerKind, string> = {
  plex: 'Plex',
  jellyfin: 'Jellyfin',
  soulsync: 'SoulSync',
};

/** Plex, Jellyfin or SoulSync (its own player) */
export function serverWord(server: ServerKind | string | null | undefined): string {
  return (
    SERVER_WORDS[server as ServerKind] ??
    i18nT('serverActivity.server.word', { defaultValue: 'Server' })
  );
}

export const METHOD_LABEL: Record<PlayMethod, string> = {
  get direct_play() {
    return i18nT('serverActivity.method.directPlay', { defaultValue: 'Direct Play' });
  },
  get direct_stream() {
    return i18nT('serverActivity.method.directStream', { defaultValue: 'Direct Stream' });
  },
  get transcode() {
    return i18nT('serverActivity.method.transcode', { defaultValue: 'Transcode' });
  },
};

export const KIND_LABEL: Record<MediaKind, string> = {
  get movie() {
    return i18nT('serverActivity.kind.movie', { defaultValue: 'Movie' });
  },
  get episode() {
    return i18nT('serverActivity.kind.episode', { defaultValue: 'Episode' });
  },
  get track() {
    return i18nT('serverActivity.kind.track', { defaultValue: 'Track' });
  },
  get audiobook() {
    return i18nT('serverActivity.kind.audiobook', { defaultValue: 'Audiobook' });
  },
  get podcast() {
    return i18nT('serverActivity.kind.podcast', { defaultValue: 'Podcast' });
  },
  get clip() {
    return i18nT('serverActivity.kind.clip', { defaultValue: 'Clip' });
  },
  get live() {
    return i18nT('serverActivity.kind.live', { defaultValue: 'Live TV' });
  },
  get game() {
    return i18nT('serverActivity.kind.game', { defaultValue: 'Game' });
  },
  get other() {
    return i18nT('serverActivity.kind.other', { defaultValue: 'Item' });
  },
};

export function isAudioKind(kind: MediaKind): boolean {
  return kind === 'track' || kind === 'audiobook' || kind === 'podcast';
}

export function isBookKind(kind: MediaKind): boolean {
  return kind === 'audiobook' || kind === 'podcast';
}

const GENERIC_DEVICES = new Set(['tv', 'unknown', 'other', 'web', 'browser']);
const BROWSERS = /^(firefox|chrome|chromium|safari|edge|opera|brave|vivaldi)\b/i;

/**
 * The device the way a person would name it: "Apple TV", "Plexamp on iPhone",
 * "Plex on Pixel 8", "Shield TV", "Jellyfin Web".
 */
export function deviceLabel(
  player: { [K in keyof Player]?: Player[K] | null } | null | undefined,
): string {
  if (!player) return '';
  const product = (player.product || '').trim();
  const candidates = [player.device, player.name]
    .map((x) => (x || '').trim())
    .filter((x) => x && !GENERIC_DEVICES.has(x.toLowerCase()) && !BROWSERS.test(x));
  const where = candidates[0];
  if (!where) return product;
  if (!product) return where;
  if (product.toLowerCase().includes(where.toLowerCase())) return where;
  if (/\btv\b/i.test(where) || /\btv\b/i.test(product)) return where;
  const app = /^plex for /i.test(product)
    ? 'Plex'
    : /^jellyfin\b/i.test(product)
      ? 'Jellyfin'
      : /^soulsync\b/i.test(product) || product.toLowerCase() === 'player'
        ? 'SoulSync'
        : product;
  return i18nT('serverActivity.device.on', {
    defaultValue: '{{app}} on {{device}}',
    app,
    device: where,
  });
}

/** Home, Remote, or the city when the place is known */
export function whereLabel(remote: boolean, place: GeoPlace | string | null | undefined): string {
  if (!remote) return i18nT('serverActivity.where.home', { defaultValue: 'Home' });
  if (!place) return i18nT('serverActivity.where.remote', { defaultValue: 'Remote' });
  return typeof place === 'string'
    ? place
    : place.short ||
        place.label ||
        i18nT('serverActivity.where.remote', { defaultValue: 'Remote' });
}

/** Intel Quick Sync, decode + encode */
export function transcoderEngine(t: Transcoder): string {
  if (t.hw_decode && t.hw_encode && t.hw_decode === t.hw_encode) {
    return i18nT('serverActivity.transcoder.decodeEncode', {
      defaultValue: '{{engine}}, decode + encode',
      engine: t.hw_decode,
    });
  }
  if (t.hw_decode && t.hw_encode) {
    return i18nT('serverActivity.transcoder.decodeThenEncode', {
      defaultValue: '{{decode}} decode, {{encode}} encode',
      decode: t.hw_decode,
      encode: t.hw_encode,
    });
  }
  if (t.hw_encode) {
    return i18nT('serverActivity.transcoder.encodeSoftwareDecode', {
      defaultValue: '{{engine}} encode, software decode',
      engine: t.hw_encode,
    });
  }
  if (t.hw_decode) {
    return i18nT('serverActivity.transcoder.decodeSoftwareEncode', {
      defaultValue: '{{engine}} decode, software encode',
      engine: t.hw_decode,
    });
  }
  return t.hw
    ? i18nT('serverActivity.hardware', { defaultValue: 'Hardware' })
    : i18nT('serverActivity.software', { defaultValue: 'Software' });
}

/** Running at 2.4× · 3m 40s buffered · resting */
export function transcoderLine(t: Transcoder): string {
  const bits: string[] = [];
  // a paused transcode reports 0×; that is not a speed worth showing
  if (t.speed) {
    bits.push(
      i18nT('serverActivity.transcoder.runningAt', {
        defaultValue: 'Running at {{speed}}×',
        speed: Math.round(t.speed * 10) / 10,
      }),
    );
  }
  if (t.buffered_s != null) bits.push(bufferedPhrase(t.buffered_s));
  if (t.throttled)
    bits.push(i18nT('serverActivity.transcoder.resting', { defaultValue: 'resting' }));
  if (t.fell_back) bits.push(t.fell_back);
  return (
    bits.join(' · ') ||
    (t.hw
      ? i18nT('serverActivity.hardware', { defaultValue: 'Hardware' })
      : i18nT('serverActivity.software', { defaultValue: 'Software' }))
  );
}

/** the Transcoder cell of the pulse strip: "Hardware", "2 hardware, 1 software" */
export function transcoderMix(p: Pulse): string {
  const { running, hw, sw } = p.transcoders;
  if (!running) {
    return i18nT('serverActivity.transcoder.noneRunning', { defaultValue: 'None running' });
  }
  if (hw === running) return i18nT('serverActivity.hardware', { defaultValue: 'Hardware' });
  if (sw === running) return i18nT('serverActivity.software', { defaultValue: 'Software' });
  return i18nT('serverActivity.transcoder.mix', {
    defaultValue: '{{hw}} hardware, {{sw}} software',
    hw,
    sw,
  });
}

/** 2 watching · 2 listening */
export function streamsMix(p: Pulse): string {
  const bits: string[] = [];
  if (p.watching) {
    bits.push(
      i18nT('serverActivity.count.watching', {
        count: p.watching,
        defaultValue: '{{count}} watching',
      }),
    );
  }
  if (p.listening) {
    bits.push(
      i18nT('serverActivity.count.listening', {
        count: p.listening,
        defaultValue: '{{count}} listening',
      }),
    );
  }
  if (p.gaming) {
    bits.push(
      i18nT('serverActivity.count.gaming', {
        count: p.gaming,
        defaultValue: '{{count}} gaming',
      }),
    );
  }
  if (!bits.length) {
    return i18nT('serverActivity.nothingPlaying', { defaultValue: 'Nothing playing' });
  }
  return bits.join(' · ');
}

/** "secure, not relayed", "relayed through plex.tv" (plex only) */
export function connectionNote(secure: boolean | null, relayed: boolean | null): string {
  const bits: string[] = [];
  if (secure === true) {
    bits.push(i18nT('serverActivity.connection.secure', { defaultValue: 'secure' }));
  }
  if (secure === false) {
    bits.push(i18nT('serverActivity.connection.notEncrypted', { defaultValue: 'not encrypted' }));
  }
  if (relayed === true) {
    bits.push(
      i18nT('serverActivity.connection.relayed', { defaultValue: 'relayed through plex.tv' }),
    );
  }
  if (relayed === false) {
    bits.push(i18nT('serverActivity.connection.notRelayed', { defaultValue: 'not relayed' }));
  }
  return bits.join(', ');
}

/** the first sentence of the reason is the headline, the rest the detail */
export function splitReason(text: string): [string, string] {
  const at = text.indexOf('. ');
  if (at < 0) return [text, ''];
  return [text.slice(0, at + 1), text.slice(at + 2)];
}

/** what the person shows on the card's who line */
// each media server's own mark (the same files the settings tiles use)
export const SERVER_LOGOS: Record<string, string> = {
  plex: '/static/img/brands/plex.png',
  jellyfin: '/static/img/brands/jellyfin.png',
  soulsync: '/static/soulsync-mark.png',
};

export function whoLine(s: Session, multiServer = false): string[] {
  const bits = [deviceLabel(s.player), whereLabel(s.connection.remote, s.connection.location)];
  // with both servers set, which one this stream is on
  if (multiServer) bits.push(serverWord(s.server));
  return bits.filter(Boolean);
}

/** "S2 E10" style subtitle is the server's; the kind word fills a blank one */
export function sessionSubtitle(s: Session): string {
  if (s.kind === 'movie') return [s.year, KIND_LABEL.movie].filter(Boolean).join(' · ');
  return s.subtitle || KIND_LABEL[s.kind];
}

export interface QualityBadge {
  key: string;
  text: string;
  /** split on the arrow so it can sit quieter */
  from?: string;
  to?: string;
  hires?: boolean;
}

function arrow(key: string, text: string): QualityBadge {
  const at = text.indexOf('→');
  if (at < 0) return { key, text };
  return { key, text, from: text.slice(0, at).trim(), to: text.slice(at + 1).trim() };
}

/** the quiet badges after the method badge, in the mockup's order */
export function qualityBadges(s: Session): QualityBadge[] {
  if (s.game) return gameBadges(s);
  const out: QualityBadge[] = [];
  const pb = s.playback;
  const audioKind = isAudioKind(s.kind);
  const { quality, change } = pb.summary;
  if (audioKind) {
    const src = pb.audio?.source;
    const q = quality || src?.quality;
    if (q) out.push({ key: 'q', text: q, hires: !!src?.hires });
    if (s.kind === 'track' && src?.channel_layout) {
      out.push({ key: 'ch', text: src.channel_layout });
    }
    if (change) out.push(arrow('chg', change));
  } else {
    if (change && change.includes('→')) out.push(arrow('chg', change));
    else {
      if (quality) out.push({ key: 'q', text: quality });
      if (change) out.push({ key: 'chg', text: change });
    }
    const v = pb.video;
    if (v?.source?.hdr && v.stream && !v.stream.hdr && v.decision === 'transcode') {
      out.push(arrow('hdr', `${v.source.hdr} → SDR`));
    }
    const a = pb.audio;
    if (a?.source && !a.changed) {
      const label = [a.source.codec, a.source.atmos ? 'Atmos' : '', a.source.channel_layout]
        .filter(Boolean)
        .join(' ');
      if (label) out.push({ key: 'a', text: label });
    }
  }
  if (s.transcoder && pb.method === 'transcode') {
    out.push({
      key: 'hw',
      text: s.transcoder.hw
        ? i18nT('serverActivity.hardware', { defaultValue: 'Hardware' })
        : i18nT('serverActivity.software', { defaultValue: 'Software' }),
    });
  }
  if (s.bandwidth_kbps) out.push({ key: 'bw', text: mbps(s.bandwidth_kbps) });
  // the who line already says Remote when the place isn't known
  if (s.connection.remote && s.connection.location) {
    out.push({
      key: 'rem',
      text: i18nT('serverActivity.where.remote', { defaultValue: 'Remote' }),
    });
  }
  return out;
}

/** a number as the host said it, without a trailing .0 */
function fpsNumber(v: number): string {
  return String(Math.round(v * 10) / 10);
}

/** a game's badges, the way a video's say how it plays: the rate it
 * emulates at against the game's own, the encoder, the bitrate sent */
export function gameBadges(s: Session): QualityBadge[] {
  const out: QualityBadge[] = [];
  const st = s.game?.stats;
  if (st?.emu_fps != null && st.target_fps)
    out.push({
      key: 'fps',
      text: i18nT('serverActivity.game.rateOf', {
        defaultValue: '{{emu}} of {{target}} fps',
        emu: fpsNumber(st.emu_fps),
        target: fpsNumber(st.target_fps),
      }),
    });
  else if (st?.target_fps) {
    out.push({
      key: 'fps',
      text: i18nT('serverActivity.game.rate', {
        defaultValue: '{{fps}} fps',
        fps: fpsNumber(st.target_fps),
      }),
    });
  }
  if (st?.encoder) out.push({ key: 'enc', text: st.encoder });
  if (s.bandwidth_kbps) out.push({ key: 'bw', text: mbps(s.bandwidth_kbps) });
  return out;
}

/** the game's emulation fact: "59.9 of 60 fps", "Not reported" */
export function gameRate(s: Session): string {
  const st = s.game?.stats;
  if (st?.emu_fps != null && st.target_fps) {
    return i18nT('serverActivity.game.rateOf', {
      defaultValue: '{{emu}} of {{target}} fps',
      emu: fpsNumber(st.emu_fps),
      target: fpsNumber(st.target_fps),
    });
  }
  if (st?.emu_fps != null) {
    return i18nT('serverActivity.game.rate', {
      defaultValue: '{{fps}} fps',
      fps: fpsNumber(st.emu_fps),
    });
  }
  return i18nT('serverActivity.notReported', { defaultValue: 'Not reported' });
}

/** under the emulation fact: frame time against its budget, the core */
export function gameFrameLine(s: Session): string {
  const g = s.game;
  const st = g?.stats;
  const bits: string[] = [];
  if (g?.slow)
    bits.push(i18nT('serverActivity.game.runningSlow', { defaultValue: 'Running slow' }));
  if (st?.frame_ms != null && st.frame_budget_ms) {
    bits.push(
      i18nT('serverActivity.game.frame', {
        defaultValue: 'frame {{frame}} of {{budget}} ms',
        frame: st.frame_ms.toFixed(1),
        budget: st.frame_budget_ms.toFixed(1),
      }),
    );
  }
  if (st?.frames_skipped) {
    bits.push(
      i18nT('serverActivity.game.skipped', {
        count: st.frames_skipped,
        defaultValue: '{{count}} skipped',
      }),
    );
  }
  if (g?.core) bits.push(g.core);
  return bits.join(' · ');
}

/** under the stream fact: what is sent and what sends it */
export function gameSendLine(s: Session): string {
  const st = s.game?.stats;
  return [
    st?.sent_fps != null
      ? i18nT('serverActivity.game.sending', {
          defaultValue: 'Sending {{fps}} fps',
          fps: fpsNumber(st.sent_fps),
        })
      : null,
    st?.encoder,
    st?.gpu,
  ]
    .filter(Boolean)
    .join(' · ');
}

/** 2h 31m · 100%, 1h 12m · book 41%, from Plex history */
export function playedLine(
  g: Pick<HistoryGroup, 'source' | 'played_ms' | 'percent' | 'book_percent' | 'live'>,
): string {
  if (g.source === 'plex_history') {
    return i18nT('serverActivity.played.fromPlexHistory', { defaultValue: 'from Plex history' });
  }
  const dur = duration(g.played_ms);
  if (g.book_percent != null) {
    return i18nT('serverActivity.played.book', {
      defaultValue: '{{duration}} · book {{percent}}%',
      duration: dur,
      percent: g.book_percent,
    });
  }
  if (g.percent != null) return `${dur} · ${g.percent}%`;
  return dur;
}

export const RANGE_WORDS: Record<number, string> = {
  get 7() {
    return i18nT('serverActivity.range.days7', { defaultValue: '7 days' });
  },
  get 30() {
    return i18nT('serverActivity.range.days30', { defaultValue: '30 days' });
  },
  get 90() {
    return i18nT('serverActivity.range.days90', { defaultValue: '90 days' });
  },
  get 365() {
    return i18nT('serverActivity.range.year', { defaultValue: 'year' });
  },
};

export function rangeText(days: number): string {
  return (
    RANGE_WORDS[days] ??
    i18nT('serverActivity.range.daysCount', {
      count: days,
      defaultValue: '{{count}} days',
    })
  );
}

function kindWord(kind: string): string {
  switch (kind) {
    case 'tv':
      return i18nT('serverActivity.kindWord.tv', { defaultValue: 'TV' });
    case 'anime':
      return i18nT('serverActivity.kindWord.anime', { defaultValue: 'anime' });
    case 'films':
      return i18nT('serverActivity.kindWord.films', { defaultValue: 'films' });
    case 'music':
      return i18nT('serverActivity.kindWord.music', { defaultValue: 'music' });
    case 'books':
      return i18nT('serverActivity.kindWord.books', { defaultValue: 'books and podcasts' });
    case 'other':
      return i18nT('serverActivity.kindWord.other', { defaultValue: 'other things' });
    default:
      return kind;
  }
}

function daypartPhrase(daypart: string): string {
  switch (daypart) {
    case 'morning':
      return i18nT('serverActivity.daypart.morning', { defaultValue: 'mornings are busiest' });
    case 'afternoon':
      return i18nT('serverActivity.daypart.afternoon', { defaultValue: 'afternoons are busiest' });
    case 'evening':
      return i18nT('serverActivity.daypart.evening', { defaultValue: 'evenings are busiest' });
    case 'night':
      return i18nT('serverActivity.daypart.night', { defaultValue: 'late nights are busiest' });
    default:
      return i18nT('serverActivity.daypart.other', {
        defaultValue: '{{daypart}}s are busiest',
        daypart,
      });
  }
}

export interface Segment {
  text: string;
  strong?: boolean;
}

/**
 * The stats hero: "In the last 30 days 6 people played 286 hours across both
 * servers. Most of it was TV, evenings are busiest, and 1 in 6 plays had to
 * be converted, mostly for maya away from home."
 */
export function heroSentence(stats: StatsPayload): Segment[] {
  const h = stats.headline;
  const range = rangeText(stats.days);
  const out: Segment[] = [];
  const push = (text: string, strong = false) => out.push({ text, strong });
  const servers =
    h.servers.length > 2
      ? i18nT('serverActivity.hero.acrossEveryServer', { defaultValue: ' across every server' })
      : h.servers.length > 1
        ? i18nT('serverActivity.hero.acrossBothServers', { defaultValue: ' across both servers' })
        : h.servers.length === 1
          ? i18nT('serverActivity.hero.onServer', {
              defaultValue: ' on {{server}}',
              server: serverWord(h.servers[0]),
            })
          : '';
  push(i18nT('serverActivity.hero.lead', { defaultValue: 'In the last {{range}} ', range }));
  push(peopleCount(h.people), true);
  push(i18nT('serverActivity.hero.played', { count: h.people, defaultValue: ' played ' }));
  push(hoursPhrase(h.hours), true);
  push(`${servers}.`);
  const tail: Segment[][] = [];
  if (h.top_kind && h.top_kind !== 'other') {
    tail.push([
      {
        text: i18nT('serverActivity.hero.mostOfIt', {
          defaultValue: 'Most of it was {{kind}}',
          kind: kindWord(h.top_kind),
        }),
        strong: true,
      },
    ]);
  }
  if (h.busiest_daypart) {
    tail.push([{ text: daypartPhrase(h.busiest_daypart) }]);
  }
  if (h.converted_one_in && h.converted_pct) {
    const conv: Segment[] = [
      {
        text: i18nT('serverActivity.hero.converted', {
          defaultValue: '1 in {{total}} plays had to be converted',
          total: h.converted_one_in,
        }),
        strong: true,
      },
    ];
    if (h.top_converted_user) {
      const away =
        h.top_converted_user_away_pct != null && h.top_converted_user_away_pct >= 50
          ? i18nT('serverActivity.hero.awayFromHome', { defaultValue: ' away from home' })
          : '';
      conv.push({
        text:
          i18nT('serverActivity.hero.mostlyFor', {
            defaultValue: ', mostly for {{user}}',
            user: h.top_converted_user,
          }) + away,
      });
    }
    tail.push(conv);
  } else if (h.converted_pct === 0) {
    tail.push([
      {
        text: i18nT('serverActivity.hero.allAsIs', { defaultValue: 'every play went out as is' }),
        strong: true,
      },
    ]);
  }
  if (tail.length) {
    push(' ');
    tail.forEach((part, i) => {
      if (i > 0) {
        push(
          i === tail.length - 1
            ? i18nT('serverActivity.hero.joinAnd', { defaultValue: ', and ' })
            : ', ',
        );
      }
      part.forEach((seg, j) => {
        // the sentence starts with a capital, the joined parts don't
        const text = i === 0 && j === 0 ? seg.text[0].toUpperCase() + seg.text.slice(1) : seg.text;
        push(text, seg.strong);
      });
    });
    push('.');
  }
  return out;
}

/** "Busiest: Saturday, 9 to 11 pm · quietest: Monday, 4 am" */
export function heatmapNote(stats: StatsPayload): string {
  const hm = stats.heatmap;
  const bits: string[] = [];
  if (hm.busiest) {
    const { weekday, hour_start, hour_end } = hm.busiest;
    const fromRaw = hourWords(hour_start);
    const to = hourWords(hour_end);
    // "9 to 11 pm" when both ends share am or pm, "11 am to 1 pm" when not
    const sameHalf =
      hour_start % 12 !== 0 && hour_end % 12 !== 0 && hour_start < 12 === hour_end % 24 < 12;
    const from = sameHalf && isEnglish() ? fromRaw.replace(/ (am|pm)$/, '') : fromRaw;
    const span =
      hour_end - hour_start > 1
        ? i18nT('serverActivity.heatmap.span', {
            defaultValue: '{{from}} to {{to}}',
            from,
            to,
          })
        : from;
    bits.push(
      i18nT('serverActivity.heatmap.busiest', {
        defaultValue: 'Busiest: {{day}}, {{span}}',
        day: cap(weekdayMonLong(weekday)),
        span,
      }),
    );
  }
  if (hm.quietest && hm.max > 0) {
    bits.push(
      i18nT('serverActivity.heatmap.quietest', {
        defaultValue: 'quietest: {{day}}, {{time}}',
        day: cap(weekdayMonLong(hm.quietest.weekday)),
        time: hourWords(hm.quietest.hour),
      }),
    );
  }
  return bits.join(' · ');
}

/** "Away from home 80%", "All at home", "Always away" */
export function awayPhrase(pct: number | null): string | null {
  if (pct == null) return null;
  if (pct === 0) return i18nT('serverActivity.away.allHome', { defaultValue: 'All at home' });
  if (pct === 100) return i18nT('serverActivity.away.always', { defaultValue: 'Always away' });
  return i18nT('serverActivity.away.pct', {
    defaultValue: 'Away from home {{pct}}%',
    pct,
  });
}

export function browserZone(): string | undefined {
  try {
    return Intl.DateTimeFormat().resolvedOptions().timeZone || undefined;
  } catch {
    return undefined;
  }
}
