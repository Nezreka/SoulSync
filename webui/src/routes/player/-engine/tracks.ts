/**
 * a video's tracks as the server reports them (/api/player/tracks), and
 * which to start with: the language this device last picked, else the
 * file's default. subtitles stay off unless a language was picked, except
 * forced ones (signs, foreign lines) in the audio's language, which show
 * on their own, the way a disc player does.
 */

import type { Marker } from './timeline';

export interface AudioTrack {
  index: number;
  language: string | null;
  title: string | null;
  codec: string;
  channels: number | null;
  layout: string | null;
  default: boolean;
  plays: boolean;
}

export interface SubtitleTrack {
  id: string;
  language: string | null;
  title: string | null;
  codec: string;
  kind: 'text' | 'image' | 'unknown';
  forced: boolean;
  sdh?: boolean;
  default: boolean;
  external: boolean;
  /** made by whisper on the server (Movie.ai.en.srt) */
  ai?: boolean;
  /** whisper wasn't sure of it */
  low_confidence?: boolean;
  /** this profile's saved delay for this subtitle file, ms (later is positive) */
  delay_ms?: number;
}

export interface Tracks {
  audio: AudioTrack[];
  subtitles: SubtitleTrack[];
  /** the file's own chapter marks (a video with fewer than two has none) */
  chapters?: { start: number; end?: number | null; title: string; thumb?: string | null }[];
  /** intro, credits and recap spans, the best source of each (server side) */
  markers?: Marker[];
  /** the file version these were read from */
  file_id?: number | null;
  /** what this profile starts with: its languages, and what it picked for the show */
  pick?: ServerPick | null;
}

/** the server's choice (core/player/track_choice): the same one on every device */
export interface ServerPick {
  audio: number;
  subtitle: string | null;
  /** its number when it's a picture the converter may draw in. null: it may not */
  burn?: number | null;
  /** the subtitle was picked by hand for this film or show (off counts) */
  by_hand?: boolean;
}

/** 'off', or a language code ('en', 'eng'); null: never picked */
export interface TrackPrefs {
  audio: string | null;
  subtitle: string | null;
}

/** 'eng' and 'en' are the same language */
const TWO: Record<string, string> = {
  eng: 'en',
  jpn: 'ja',
  spa: 'es',
  fre: 'fr',
  fra: 'fr',
  ger: 'de',
  deu: 'de',
  ita: 'it',
  por: 'pt',
  rus: 'ru',
  chi: 'zh',
  zho: 'zh',
  kor: 'ko',
  dut: 'nl',
  nld: 'nl',
  swe: 'sv',
  nor: 'no',
  dan: 'da',
  fin: 'fi',
  pol: 'pl',
  tur: 'tr',
  ara: 'ar',
  hin: 'hi',
  heb: 'he',
  gre: 'el',
  ell: 'el',
  cze: 'cs',
  ces: 'cs',
  hun: 'hu',
  tha: 'th',
  vie: 'vi',
  ind: 'id',
  ukr: 'uk',
  rum: 'ro',
  ron: 'ro',
};

export function sameLanguage(a: string | null | undefined, b: string | null | undefined): boolean {
  if (!a || !b) return false;
  const norm = (x: string) => {
    const base = x.toLowerCase().split('-')[0];
    return TWO[base] ?? base;
  };
  return norm(a) === norm(b);
}

export function pickAudio(tracks: readonly AudioTrack[], prefs: TrackPrefs): number {
  if (!tracks.length) return 0;
  const byPref = prefs.audio
    ? tracks.find((t) => sameLanguage(t.language, prefs.audio))
    : undefined;
  return (byPref ?? tracks.find((t) => t.default) ?? tracks[0]).index;
}

export function pickSubtitle(
  subs: readonly SubtitleTrack[],
  prefs: TrackPrefs,
  audioLanguage: string | null,
): string | null {
  const usable = subs.filter((s) => s.kind !== 'unknown');
  if (prefs.subtitle && prefs.subtitle !== 'off') {
    const mine = usable.filter((s) => sameLanguage(s.language, prefs.subtitle));
    // a full track over a forced-only one, text over pictures, a real one
    // over one ai made
    const best =
      mine.find((s) => !s.forced && s.kind === 'text' && !s.ai) ??
      mine.find((s) => !s.forced && s.kind === 'text') ??
      mine.find((s) => !s.forced) ??
      mine[0];
    if (best) return best.id;
  }
  if (prefs.subtitle === 'off') return null;
  const forced = usable.find(
    (s) => s.forced && (!audioLanguage || sameLanguage(s.language, audioLanguage)),
  );
  return forced?.id ?? null;
}

/**
 * what a video starts with. the server picks; this browser only does for an
 * older server, and for somebody without a profile, whose picks stay here
 */
export function startWith(
  tracks: Tracks,
  prefs: TrackPrefs,
  local: boolean,
): { audio: number; subtitle: string | null } {
  const said = tracks.pick;
  const speaks = (index: number) => tracks.audio.find((t) => t.index === index)?.language ?? null;
  if (said && !(local && (prefs.audio || prefs.subtitle))) {
    const audio = tracks.audio.some((t) => t.index === said.audio)
      ? said.audio
      : pickAudio(tracks.audio, { audio: null, subtitle: null });
    const sub = tracks.subtitles.find((t) => t.id === said.subtitle);
    // a picture nobody may draw in can't show here
    const subtitle = sub && !(sub.kind === 'image' && said.burn === null) ? sub.id : null;
    // subtitles somebody had turned on here before the server kept them stay on
    if (!said.by_hand && prefs.subtitle && prefs.subtitle !== 'off')
      return {
        audio,
        subtitle: pickSubtitle(tracks.subtitles, prefs, speaks(audio)) ?? subtitle,
      };
    return { audio, subtitle };
  }
  const audio = pickAudio(tracks.audio, prefs);
  return { audio, subtitle: pickSubtitle(tracks.subtitles, prefs, speaks(audio)) };
}

const NAMES =
  typeof Intl !== 'undefined' && 'DisplayNames' in Intl
    ? new Intl.DisplayNames(undefined, { type: 'language' })
    : null;

export function languageLabel(code: string | null | undefined): string {
  if (!code) return 'Unknown language';
  try {
    const base = code.toLowerCase().split('-')[0];
    return NAMES?.of(TWO[base] ?? base) ?? code;
  } catch {
    return code;
  }
}

const LAYOUTS: Record<number, string> = { 1: 'Mono', 2: 'Stereo', 6: '5.1', 8: '7.1' };

export function audioLabel(t: AudioTrack): { label: string; detail: string } {
  const lang = languageLabel(t.language);
  const ch = t.channels ? (LAYOUTS[t.channels] ?? `${t.channels} ch`) : '';
  return {
    label:
      t.title && !t.title.toLowerCase().includes(lang.toLowerCase())
        ? `${lang} · ${t.title}`
        : lang,
    detail: [ch, t.codec.toUpperCase()].filter(Boolean).join(' · '),
  };
}

export function subtitleLabel(t: SubtitleTrack): { label: string; detail: string } {
  const bits = [
    t.ai ? (t.low_confidence ? 'Made by AI, low confidence' : 'Made by AI') : '',
    t.forced ? 'Forced' : '',
    t.sdh ? 'SDH' : '',
    t.kind === 'image' ? 'Drawn in' : '',
    t.external && !t.ai ? 'File' : '',
  ].filter(Boolean);
  const lang = languageLabel(t.language) + (t.ai ? ' (AI)' : '');
  return {
    label: t.title ? `${lang} · ${t.title}` : lang,
    detail: bits.join(' · ') || t.codec.toUpperCase(),
  };
}
