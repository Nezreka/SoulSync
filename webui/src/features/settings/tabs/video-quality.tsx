/**
 * Quality > Movies and TV and Quality > YouTube (SETTINGS_PORT.md, video pass
 * V1; on the settings parts in settings-bic phase 3): the named profiles and
 * each kind's default (anime's is the Anime library card's own, written
 * through the library route, while there is an anime library), the ladder on the shared order list (a switch per
 * quality), the cutoff, the rejects, the tie-breakers, the audio language,
 * the library, the size guards, the seeders floor, custom formats; and the
 * YouTube profile. They still save through /api/video/downloads/quality*,
 * every change at once, and load each time the video settings page is shown
 * (or its pill opens on the music side).
 *
 * The fields a person types in commit on the browser's change event (a text
 * field on leaving it, a slider on letting go), as the page did, not on each
 * keystroke: useCommit wires that.
 */

import { useEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import {
  Btn,
  Card,
  Chips,
  FieldLine,
  NumberField,
  OrderList,
  Row,
  SectionLabel,
  Segmented,
  Select,
  Switch,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';
import { useCommit } from './commit';
import { sendSettings } from './video-save';
import { onVideoSave, useVideoShown } from './video-shown';

const QUALITY_URL = '/api/video/downloads/quality';
const YT_QUALITY_URL = '/api/video/downloads/youtube-quality';
const LIBS_URL = '/api/video/libraries/folders';

type Shell = Window & {
  showToast?: (message: string, type?: string) => void;
  showConfirmDialog?: (o: {
    title: string;
    message: string;
    confirmText?: string;
    destructive?: boolean;
  }) => Promise<boolean>;
};
const shell = () => window as Shell;
const toast = (message: string, type: string) => shell().showToast?.(message, type);

// pretty labels for the source × resolution ladder (the keys come from the server)
const TIER_LABEL: Record<string, string> = {
  get 'remux-2160p'() {
    return i18nT('settings.quality.video.tierRemux2160', { defaultValue: 'Remux · 4K' });
  },
  get 'bluray-2160p'() {
    return i18nT('settings.quality.video.tierBluray2160', { defaultValue: 'BluRay · 4K' });
  },
  get 'web-2160p'() {
    return i18nT('settings.quality.video.tierWeb2160', { defaultValue: 'WEB-DL · 4K' });
  },
  get 'webrip-2160p'() {
    return i18nT('settings.quality.video.tierWebrip2160', { defaultValue: 'WEBRip · 4K' });
  },
  get 'hdtv-2160p'() {
    return i18nT('settings.quality.video.tierHdtv2160', { defaultValue: 'HDTV · 4K' });
  },
  get 'remux-1080p'() {
    return i18nT('settings.quality.video.tierRemux1080', { defaultValue: 'Remux · 1080p' });
  },
  get 'bluray-1080p'() {
    return i18nT('settings.quality.video.tierBluray1080', { defaultValue: 'BluRay · 1080p' });
  },
  get 'web-1080p'() {
    return i18nT('settings.quality.video.tierWeb1080', { defaultValue: 'WEB-DL · 1080p' });
  },
  get 'webrip-1080p'() {
    return i18nT('settings.quality.video.tierWebrip1080', { defaultValue: 'WEBRip · 1080p' });
  },
  get 'hdtv-1080p'() {
    return i18nT('settings.quality.video.tierHdtv1080', { defaultValue: 'HDTV · 1080p' });
  },
  get 'bluray-720p'() {
    return i18nT('settings.quality.video.tierBluray720', { defaultValue: 'BluRay · 720p' });
  },
  get 'web-720p'() {
    return i18nT('settings.quality.video.tierWeb720', { defaultValue: 'WEB-DL · 720p' });
  },
  get 'webrip-720p'() {
    return i18nT('settings.quality.video.tierWebrip720', { defaultValue: 'WEBRip · 720p' });
  },
  get 'hdtv-720p'() {
    return i18nT('settings.quality.video.tierHdtv720', { defaultValue: 'HDTV · 720p' });
  },
  dvd: 'DVD',
  sdtv: 'SDTV',
};
const REJECT_LABEL: Record<string, string> = {
  get cam() {
    return i18nT('settings.quality.video.rejectCam', { defaultValue: 'CAM / TS' });
  },
  get screener() {
    return i18nT('settings.quality.video.rejectScreener', { defaultValue: 'Screener' });
  },
  get workprint() {
    return i18nT('settings.quality.video.rejectWorkprint', { defaultValue: 'Workprint' });
  },
  get '3d'() {
    return i18nT('settings.quality.video.reject3d', { defaultValue: '3D' });
  },
  get x264() {
    return i18nT('settings.quality.video.rejectX264', { defaultValue: 'x264 / AVC' });
  },
};
const REJECT_ORDER = ['cam', 'screener', 'workprint', '3d', 'x264'];

async function getJson<T>(url: string): Promise<T | null> {
  const r = await fetch(url, { headers: { Accept: 'application/json' } });
  return r.ok ? ((await r.json()) as T) : null;
}
/** a save: its answer, or a thrown Error saying why the server refused it (#2847) */
async function postJson<T>(url: string, body: unknown): Promise<T | null> {
  const { error, data } = await sendSettings<T>(url, body);
  if (error !== null) throw new Error(error);
  return data;
}

// ── the profile ──

export interface Tier {
  key: string;
  enabled: boolean;
}
export interface VideoProfile {
  tiers?: Tier[];
  cutoff_resolution?: string | null;
  rejects?: string[];
  prefer_codec?: string;
  prefer_hdr?: string;
  prefer_audio?: string;
  prefer_repack?: boolean;
  audio_language_mode?: string;
  audio_languages?: string[];
  /** #2556: the language fallback policy, all opt in */
  untagged_audio?: string;
  multi_audio?: string;
  audio_fallback?: boolean;
  fallback_subtitle_language?: string;
  language_first?: boolean;
  verify_languages?: boolean;
  library?: string;
  max_movie_gb?: number;
  max_episode_gb?: number;
  season_pack_preference?: string;
  season_pack_min_missing?: number;
  max_season_pack_gb?: number;
  max_season_pack_episode_gb?: number;
  preferred_movie_gb?: number;
  preferred_episode_gb?: number;
  /** anime's own sizes in place of the TV ones; null = never set yet */
  anime_sizes?: boolean;
  anime_max_episode_gb?: number | null;
  anime_preferred_episode_gb?: number | null;
  anime_max_season_pack_gb?: number | null;
  anime_max_season_pack_episode_gb?: number | null;
  min_seeders?: number | null;
  format_scores?: Record<string, number>;
  min_format_score?: number;
  [key: string]: unknown;
}
interface Named {
  id: number;
  name: string;
  profile: VideoProfile;
  /** what it's for (#2168): movie, tv, anime, or null for both */
  media_type?: 'movie' | 'tv' | 'anime' | null;
  tags?: string[];
}

/** "Used for" choices: the request dialog only offers a profile for its kind.
 * Anime only while there is an anime library: anime asks take Anime, TV and
 * Both profiles, TV asks never an Anime one */
/** a used-for choice whose label resolves in the current language when read */
function usedForOption(value: string, key: string, english: string): [string, string] {
  const tuple: [string, string] = [value, english];
  Object.defineProperty(tuple, 1, {
    get: () => i18nT(key, { defaultValue: english }),
    enumerable: true,
  });
  return tuple;
}
const USED_FOR: Array<[string, string]> = [
  usedForOption('movie', 'settings.quality.video.usedForMovie', 'Movies'),
  usedForOption('tv', 'settings.quality.video.usedForTv', 'TV'),
  usedForOption('anime', 'settings.quality.video.usedForAnime', 'Anime'),
  usedForOption('both', 'settings.quality.video.usedForBoth', 'Both'),
];
const USED_FOR_WORDS: Record<string, string> = {
  get movie() {
    return i18nT('settings.quality.video.usedForWordMovie', { defaultValue: 'movies' });
  },
  get tv() {
    return i18nT('settings.quality.video.usedForWordTv', { defaultValue: 'TV' });
  },
  get anime() {
    return i18nT('settings.quality.video.usedForWordAnime', { defaultValue: 'anime' });
  },
};

/** a builtin anime library card, as the library route lists it */
interface AnimeLibrary {
  id: number;
  builtin: string;
  usable?: boolean;
  quality_profile_id?: number;
}
interface Format {
  id: number;
  name: string;
  include?: string[];
  exclude?: string[];
  score: number;
}

// audio languages a release tag can name (core/video/quality_profile.AUDIO_LANGUAGES)
const LANG_ORDER = [
  'fr',
  'de',
  'it',
  'es',
  'pt',
  'ja',
  'ko',
  'zh',
  'ru',
  'pl',
  'nl',
  'sv',
  'da',
  'no',
  'fi',
  'hi',
  'tr',
  'cs',
  'hu',
  'ar',
  'uk',
  'en',
];
const LANG_LABEL: Record<string, string> = {
  get fr() {
    return i18nT('settings.quality.video.langFr', { defaultValue: 'French' });
  },
  get de() {
    return i18nT('settings.quality.video.langDe', { defaultValue: 'German' });
  },
  get it() {
    return i18nT('settings.quality.video.langIt', { defaultValue: 'Italian' });
  },
  get es() {
    return i18nT('settings.quality.video.langEs', { defaultValue: 'Spanish' });
  },
  get pt() {
    return i18nT('settings.quality.video.langPt', { defaultValue: 'Portuguese' });
  },
  get ja() {
    return i18nT('settings.quality.video.langJa', { defaultValue: 'Japanese' });
  },
  get ko() {
    return i18nT('settings.quality.video.langKo', { defaultValue: 'Korean' });
  },
  get zh() {
    return i18nT('settings.quality.video.langZh', { defaultValue: 'Chinese' });
  },
  get ru() {
    return i18nT('settings.quality.video.langRu', { defaultValue: 'Russian' });
  },
  get pl() {
    return i18nT('settings.quality.video.langPl', { defaultValue: 'Polish' });
  },
  get nl() {
    return i18nT('settings.quality.video.langNl', { defaultValue: 'Dutch' });
  },
  get sv() {
    return i18nT('settings.quality.video.langSv', { defaultValue: 'Swedish' });
  },
  get da() {
    return i18nT('settings.quality.video.langDa', { defaultValue: 'Danish' });
  },
  get no() {
    return i18nT('settings.quality.video.langNo', { defaultValue: 'Norwegian' });
  },
  get fi() {
    return i18nT('settings.quality.video.langFi', { defaultValue: 'Finnish' });
  },
  get hi() {
    return i18nT('settings.quality.video.langHi', { defaultValue: 'Hindi' });
  },
  get tr() {
    return i18nT('settings.quality.video.langTr', { defaultValue: 'Turkish' });
  },
  get cs() {
    return i18nT('settings.quality.video.langCs', { defaultValue: 'Czech' });
  },
  get hu() {
    return i18nT('settings.quality.video.langHu', { defaultValue: 'Hungarian' });
  },
  get ar() {
    return i18nT('settings.quality.video.langAr', { defaultValue: 'Arabic' });
  },
  get uk() {
    return i18nT('settings.quality.video.langUk', { defaultValue: 'Ukrainian' });
  },
  get en() {
    return i18nT('settings.quality.video.langEn', { defaultValue: 'English' });
  },
};

const sizeLabel = (v: number) =>
  v
    ? i18nT('settings.quality.video.sizeGb', { defaultValue: '{{value}} GB', value: v })
    : i18nT('settings.quality.video.sizeNoLimit', { defaultValue: 'No limit' });
const prefLabel = (v: number) =>
  v
    ? i18nT('settings.quality.video.prefAround', { defaultValue: 'Around {{value}} GB', value: v })
    : i18nT('settings.quality.video.prefOff', { defaultValue: 'Off' });
const seedersLabel = (raw: unknown) => {
  const n = parseInt(String(raw), 10) || 0;
  return n <= 0
    ? i18nT('settings.quality.video.seedersNone', { defaultValue: 'No minimum: dead swarms too' })
    : i18nT('settings.quality.video.seedersAtLeast', {
        count: n,
        defaultValue_one: 'At least {{count}} seeder',
        defaultValue_other: 'At least {{count}} seeders',
      });
};
/** anime's sizes as they stand: one never set yet starts from the TV number */
const animeSizesOf = (p: VideoProfile) => ({
  anime_max_episode_gb: p.anime_max_episode_gb ?? p.max_episode_gb ?? 0,
  anime_preferred_episode_gb: p.anime_preferred_episode_gb ?? p.preferred_episode_gb ?? 0,
  anime_max_season_pack_gb: p.anime_max_season_pack_gb ?? p.max_season_pack_gb ?? 0,
  anime_max_season_pack_episode_gb:
    p.anime_max_season_pack_episode_gb ?? p.max_season_pack_episode_gb ?? 0,
});
/** absent from a profile stored before the gate existed means the default 1 */
const seedersOf = (p: VideoProfile) =>
  p.min_seeders === undefined || p.min_seeders === null ? 1 : p.min_seeders;

/** a slider whose words follow the drag and which saves on letting go */
function Slider({
  id,
  min,
  max,
  step,
  value,
  label,
  labelId,
  title,
  parse,
  commit,
}: {
  id: string;
  min: string;
  max: string;
  step: string;
  value: number;
  label: (v: number) => string;
  labelId: string;
  title: string;
  parse: (raw: string) => number;
  commit: (v: number) => void;
}) {
  const [dragging, setDragging] = useState<number | null>(null);
  const ref = useCommit<HTMLInputElement>((el) => {
    setDragging(null);
    commit(parse(el.value));
  });
  const shown = dragging ?? value;
  return (
    <Row sub label={title} htmlFor={id}>
      <span className={s.rangeLine}>
        <span className={s.rangeSay} id={labelId}>
          {label(shown)}
        </span>
        <input
          type="range"
          id={id}
          className={s.range}
          min={min}
          max={max}
          step={step}
          ref={ref}
          value={shown}
          onChange={(event) => setDragging(parse(event.target.value))}
        />
      </span>
    </Row>
  );
}

export function VideoQualitySections() {
  const { t } = useTranslation();
  const shown = useVideoShown();
  const [profiles, setProfiles] = useState<Named[]>([]);
  const [selectedId, setSelectedId] = useState(0);
  const [formats, setFormats] = useState<Format[]>([]);
  const [defaults, setDefaults] = useState<Record<string, number> | null>(null);
  const [defaultsBusy, setDefaultsBusy] = useState<string | null>(null);
  // the Anime and Anime 4K library cards: anime's default is theirs
  const [animeLibs, setAnimeLibs] = useState<AnimeLibrary[]>([]);
  // each re-render of the rows the page did put the saved values back in its
  // uncontrolled fields: the key goes up with it
  const [rows, setRows] = useState(0);
  const latest = useRef({ selectedId, profiles });
  const pendingSaves = useRef(new Map<number, symbol>());
  const nameField = useRef<HTMLInputElement>(null);

  const named = selectedId > 0;
  const selected = profiles.find((p) => p.id === selectedId);
  const profile = selected?.profile ?? null;

  function updateProfiles(update: (list: Named[]) => Named[]) {
    const next = update(latest.current.profiles);
    latest.current.profiles = next;
    setProfiles(next);
  }

  function updateProfile(id: number, profile: VideoProfile, name?: string) {
    updateProfiles((list) =>
      list.map((p) => (p.id === id ? { ...p, name: name ?? p.name, profile } : p)),
    );
  }

  async function loadFormats() {
    try {
      const d = await getJson<{ formats?: Format[] }>(`${QUALITY_URL}/formats`);
      if (!d) return;
      setFormats(d.formats || []);
      setRows((n) => n + 1);
    } catch {
      // ignore
    }
  }

  async function loadKindDefaults() {
    try {
      const d = await getJson<Record<string, number>>(`${QUALITY_URL}/defaults`);
      if (d) setDefaults(d);
    } catch {
      // an older server: the selects stay on Default
    }
  }

  async function loadAnimeLibraries() {
    try {
      const d = await getJson<{ libraries?: AnimeLibrary[] }>(LIBS_URL);
      setAnimeLibs(
        (d?.libraries || []).filter((l) => l.builtin === 'anime' || l.builtin === 'anime4k'),
      );
    } catch {
      // no library list: no anime rows
    }
  }

  async function load(pick?: number) {
    try {
      const d = await getJson<{ profiles?: Named[] }>(`${QUALITY_URL}/profiles`);
      if (!d || !Array.isArray(d.profiles) || !d.profiles.length) return;
      const want = pick ?? latest.current.selectedId;
      const cur = d.profiles.find((p) => p.id === want) || d.profiles[0];
      const loaded = d.profiles;
      updateProfiles(() => loaded);
      pickProfile(cur.id);
      // a deleted profile may have been a default
      setDefaults(null);
      void loadKindDefaults();
      void loadAnimeLibraries();
      void loadFormats();
    } catch {
      // ignore
    }
  }

  useEffect(() => {
    if (shown > 0) void load();
  }, [shown]); // eslint-disable-line react-hooks/exhaustive-deps

  /** settings.js saveQuality: the selected profile, named or the Default */
  async function save() {
    const { selectedId: id, profiles: all } = latest.current;
    const cur = all.find((p) => p.id === id);
    if (!cur) return;
    const token = Symbol();
    pendingSaves.current.set(id, token);
    try {
      const name =
        nameField.current?.value.trim() ||
        cur.name ||
        t('settings.quality.video.unnamedProfile', { defaultValue: 'Unnamed profile' });
      const result =
        id > 0
          ? await postJson<{ profile?: VideoProfile; name?: string }>(`${QUALITY_URL}/profiles`, {
              id,
              name,
              profile: cur.profile,
            })
          : { profile: await postJson<VideoProfile>(QUALITY_URL, cur.profile), name: undefined };
      // The editor may now show another profile, or have a newer edit to this one.
      if (result?.profile && pendingSaves.current.get(id) === token) {
        updateProfile(id, result.profile, result.name);
      }
    } catch (e) {
      toast(
        t('settings.quality.video.toastSaveError', {
          defaultValue: "Couldn't save the quality profile: {{error}}",
          error: (e as Error).message,
        }),
        'error',
      );
    } finally {
      if (pendingSaves.current.get(id) === token) pendingSaves.current.delete(id);
    }
  }

  // the shared save button saves the profile too, on the video side
  useEffect(() => onVideoSave(() => save()), []); // eslint-disable-line react-hooks/exhaustive-deps

  /** a change to the profile on screen, saved at once */
  function change(update: (p: VideoProfile) => VideoProfile) {
    const { selectedId: id, profiles: all } = latest.current;
    const cur = all.find((p) => p.id === id);
    if (!cur) return;
    updateProfile(id, update(cur.profile));
    void save();
  }

  function pickProfile(id: number) {
    latest.current.selectedId = id;
    setSelectedId(id);
    setRows((n) => n + 1);
  }

  async function newProfile() {
    try {
      const res = await postJson<{ success?: boolean; id: number }>(`${QUALITY_URL}/profiles`, {
        name: t('settings.quality.video.defaultProfileName', { defaultValue: 'New profile' }),
        profile,
      });
      if (!res?.success) throw new Error();
      toast(
        t('settings.quality.video.toastCreated', {
          defaultValue:
            'Profile created — rename it, tweak it, then assign it from a title’s Manage panel',
        }),
        'success',
      );
      void load(res.id);
    } catch {
      toast(
        t('settings.quality.video.toastCreateError', {
          defaultValue: 'Couldn’t create the profile',
        }),
        'error',
      );
    }
  }

  async function deleteProfile() {
    if (selectedId <= 0) return;
    const remove = async () => {
      try {
        const r = await fetch(`${QUALITY_URL}/profiles/${selectedId}`, { method: 'DELETE' });
        const res = r.ok ? ((await r.json()) as { success?: boolean }) : null;
        if (!res?.success) throw new Error();
        toast(
          t('settings.quality.video.toastDeleted', {
            defaultValue: 'Profile deleted — titles using it fall back to Default',
          }),
          'success',
        );
        void load(0);
      } catch {
        toast(
          t('settings.quality.video.toastDeleteError', {
            defaultValue: 'Couldn’t delete the profile',
          }),
          'error',
        );
      }
    };
    const confirm = shell().showConfirmDialog;
    if (!confirm) return void remove();
    const ok = await confirm({
      title: t('settings.quality.video.confirmDeleteTitle', {
        defaultValue: 'Delete this quality profile?',
      }),
      message: t('settings.quality.video.confirmDeleteMessage', {
        defaultValue: 'Titles assigned to it will use the Default profile instead.',
      }),
      confirmText: t('common.action.delete', { defaultValue: 'Delete' }),
      destructive: true,
    });
    if (ok) void remove();
  }

  /** what a named profile is for (#2168): movies, tv or both */
  async function setUsedFor(raw: string) {
    const id = latest.current.selectedId;
    if (id <= 0) return;
    const mediaType = raw === 'both' ? null : raw;
    try {
      const r = await fetch(`${QUALITY_URL}/profiles/${id}/media-type`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ media_type: mediaType }),
      });
      const d = (await r.json()) as {
        success?: boolean;
        media_type?: string | null;
        error?: string;
      };
      if (!r.ok || !d.success) {
        toast(
          d?.error ||
            t('settings.quality.video.toastUsedForError', {
              defaultValue: 'Couldn’t save what it’s for',
            }),
          'error',
        );
        return;
      }
      updateProfiles((all) =>
        all.map((p) =>
          p.id === id ? { ...p, media_type: (d.media_type as Named['media_type']) ?? null } : p,
        ),
      );
      // anime asks take TV and Both profiles too, so say so while there is anime
      const animeOn = animeLibs.some((l) => l.builtin === 'anime' && l.usable);
      toast(
        mediaType === null
          ? animeOn
            ? t('settings.quality.video.toastOfferedMoviesTvAnime', {
                defaultValue: 'Offered for movies, TV and anime',
              })
            : t('settings.quality.video.toastOfferedMoviesTv', {
                defaultValue: 'Offered for movies and TV',
              })
          : animeOn && mediaType === 'tv'
            ? t('settings.quality.video.toastOfferedTvAnime', {
                defaultValue: 'Offered for TV and anime',
              })
            : t('settings.quality.video.toastOfferedOnly', {
                defaultValue: 'Offered only for {{label}}',
                label: USED_FOR_WORDS[mediaType] || mediaType,
              }),
        'success',
      );
    } catch {
      toast(
        t('settings.quality.video.toastUsedForError', {
          defaultValue: 'Couldn’t save what it’s for',
        }),
        'error',
      );
    }
  }

  async function setKindDefault(kind: string, raw: string, label: string) {
    setDefaultsBusy(kind);
    try {
      const r = await fetch(`${QUALITY_URL}/defaults`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ kind, profile_id: parseInt(raw, 10) || 0 }),
      });
      const d = (await r.json()) as Record<string, number> & { error?: string };
      if (!r.ok) {
        toast(
          d?.error ||
            t('settings.quality.video.toastDefaultError', {
              defaultValue: 'Could not save the default',
            }),
          'error',
        );
        setDefaults(null);
        void loadKindDefaults();
        return;
      }
      setDefaults(d);
      toast(
        kind === 'movie'
          ? t('settings.quality.video.toastNewMovies', {
              defaultValue: 'New movies use {{label}}',
              label,
            })
          : t('settings.quality.video.toastNewShows', {
              defaultValue: 'New shows use {{label}}',
              label,
            }),
        'success',
      );
    } catch {
      // ignore
    } finally {
      setDefaultsBusy(null);
    }
  }

  /** anime's default (and anime in 4K's): the library card's own setting */
  async function setAnimeDefault(lib: AnimeLibrary, raw: string, label: string) {
    setDefaultsBusy(lib.builtin);
    try {
      const r = await fetch(`${LIBS_URL}/${lib.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ quality_profile_id: parseInt(raw, 10) || 0 }),
      });
      const d = (await r.json()) as { success?: boolean; library?: AnimeLibrary; error?: string };
      if (!r.ok || !d.success || !d.library) {
        toast(
          d?.error ||
            t('settings.quality.video.toastDefaultError', {
              defaultValue: 'Could not save the default',
            }),
          'error',
        );
        void loadAnimeLibraries();
        return;
      }
      const saved = d.library;
      setAnimeLibs((all) => all.map((l) => (l.id === saved.id ? { ...l, ...saved } : l)));
      // the Library tab's card holds this setting too: it draws that card again
      document.dispatchEvent(
        new CustomEvent('soulsync:video-library-saved', { detail: { id: saved.id } }),
      );
      toast(
        lib.builtin === 'anime4k'
          ? t('settings.quality.video.toastNewAnime4k', {
              defaultValue: 'New 4K anime use {{label}}',
              label,
            })
          : t('settings.quality.video.toastNewAnime', {
              defaultValue: 'New anime use {{label}}',
              label,
            }),
        'success',
      );
    } catch {
      toast(
        t('settings.quality.video.toastDefaultError', {
          defaultValue: 'Could not save the default',
        }),
        'error',
      );
    } finally {
      setDefaultsBusy(null);
    }
  }

  const nameRef = useCommit<HTMLInputElement>(() => void save());
  const p = profile;
  const tiers = p?.tiers || [];
  const langMode = p?.audio_language_mode || 'off';
  const langs = p?.audio_languages || [];
  const profileOptions: Named[] = profiles.length
    ? profiles
    : [
        {
          id: 0,
          name: t('settings.quality.video.profileDefaultName', { defaultValue: 'Default' }),
          profile: {},
        },
      ];
  const animeLib = animeLibs.find((l) => l.builtin === 'anime' && l.usable);
  const anime4kLib = animeLibs.find((l) => l.builtin === 'anime4k' && l.usable);
  const showDefault = (defaults && defaults.show) || 0;
  // a show never gets an anime-only profile (one already set stays listed)
  const showOptions = profileOptions.filter(
    (o) => o.media_type !== 'anime' || o.id === showDefault,
  );
  // anime's rows: the card's own pick, 0 = the show default; anime, tv or both
  const animeOptions = [
    {
      id: 0,
      name: t('settings.quality.video.defaultForNewShows', {
        defaultValue: 'Default for new shows',
      }),
    },
    ...profileOptions.filter((o) => o.id > 0 && o.media_type !== 'movie'),
  ];
  const usedFor = selected?.media_type || 'both';
  const usedForChoices = USED_FOR.filter(([v]) => v !== 'anime' || animeLib || usedFor === 'anime');
  // sizes of anime's own: only where one profile serves both, and anime exists.
  // a profile used only for anime has them already, its episode rows are anime's
  const animeCanSplit = !!animeLib && (usedFor === 'tv' || usedFor === 'both');
  const animeSizes = animeCanSplit && p?.anime_sizes ? animeSizesOf(p) : null;
  const animeEpisode = t('settings.quality.video.sliderAnimeEpisode', {
    defaultValue: 'Anime episode',
  });
  const episodeRow =
    usedFor === 'anime'
      ? animeEpisode
      : t('settings.quality.video.sliderTvEpisode', { defaultValue: 'TV episode' });
  const perEpisode = (v: number) =>
    v > 0
      ? t('settings.quality.video.gbPerEp', { defaultValue: '{{value}} GB/ep', value: v })
      : t('settings.quality.video.sizeNoLimit', { defaultValue: 'No limit' });
  const tierName = (key: string) => TIER_LABEL[key] || key;
  const selectedName =
    selected?.name || t('settings.quality.video.profileDefaultName', { defaultValue: 'Default' });

  return (
    <div data-video-quality="">
      <SectionLabel
        title={t('settings.quality.video.sectionProfiles', { defaultValue: 'Profiles' })}
        hint={t('settings.quality.video.profilesHint', {
          defaultValue: "A title uses the profile picked for it, else its kind's default below.",
        })}
      />
      <Card>
        <Row
          label={t('settings.quality.video.labelProfileEditing', {
            defaultValue: "Profile you're editing",
          })}
          htmlFor="vq-profile-select"
          field
          help={t('settings.quality.video.helpProfileEditing', {
            defaultValue: 'Pick one for a title in its Get or Manual search, or its Manage panel.',
          })}
          more={t('settings.quality.video.moreProfileEditing', {
            defaultValue:
              'Quality is read from the release name: pick the qualities you will accept, where to stop upgrading, what to reject outright, then the soft tie-breakers.',
          })}
        >
          <FieldLine>
            <Select
              id="vq-profile-select"
              data-vq-profile-select=""
              title={t('settings.quality.video.selectTitleProfileEditing', {
                defaultValue: "Which profile you're editing",
              })}
              value={String(selectedId)}
              onChange={(event) => pickProfile(parseInt(event.target.value, 10) || 0)}
            >
              {profileOptions.map((o) => (
                <option key={o.id} value={o.id}>
                  {o.name}
                </option>
              ))}
            </Select>
            <Btn
              small
              icon="plus"
              data-vq-profile-new=""
              title={t('settings.quality.video.btnNewProfileTitle', {
                defaultValue: "Duplicate what's on screen as a new named profile",
              })}
              onClick={() => void newProfile()}
            >
              {t('settings.quality.video.btnNewProfile', { defaultValue: 'New profile' })}
            </Btn>
          </FieldLine>
        </Row>
        <Row
          sub
          field
          hidden={!named}
          label={t('settings.quality.video.labelName', { defaultValue: 'Name' })}
          htmlFor="vq-profile-name"
          help={t('settings.quality.video.helpName', {
            defaultValue: 'Saved when you leave the field.',
          })}
        >
          <TextField
            id="vq-profile-name"
            data-vq-profile-name=""
            placeholder={t('settings.quality.video.placeholderProfileName', {
              defaultValue: 'Profile name',
            })}
            key={`name-${rows}-${selectedId}`}
            defaultValue={named ? selected?.name || '' : ''}
            ref={(el: HTMLInputElement | null) => {
              nameField.current = el;
              nameRef(el);
            }}
          />
        </Row>
        {named ? (
          <Row
            sub
            label={t('settings.quality.video.labelUsedFor', { defaultValue: 'Used for' })}
            htmlFor="vq-used-for"
            help={
              animeLib
                ? t('settings.quality.video.helpUsedForAnime', {
                    defaultValue:
                      'Members asking for a movie only see Movies and Both profiles; for a show, TV and Both; for anime, Anime, TV and Both.',
                  })
                : t('settings.quality.video.helpUsedFor', {
                    defaultValue:
                      'Members asking for a movie only see Movies and Both profiles; for a show, TV and Both.',
                  })
            }
          >
            <span data-vq-used-for="">
              <Segmented
                id="vq-used-for"
                label={t('settings.quality.video.labelUsedFor', { defaultValue: 'Used for' })}
                itemAttr="data-vq-used-for-pick"
                value={usedFor}
                options={usedForChoices.map(([value, label]) => ({ value, label }))}
                onChange={(v) => void setUsedFor(v)}
              />
            </span>
          </Row>
        ) : null}
        <Row
          sub
          hidden={!named}
          label={t('settings.quality.video.labelDeleteProfile', {
            defaultValue: 'Delete this profile',
          })}
          help={t('settings.quality.video.helpDeleteProfile', {
            defaultValue: 'Titles using it go back to Default.',
          })}
        >
          <Btn small kind="danger" data-vq-profile-delete="" onClick={() => void deleteProfile()}>
            {t('common.action.delete', { defaultValue: 'Delete' })}
          </Btn>
        </Row>
        <div data-vq-kind-defaults="">
          {(
            [
              [
                'movie',
                t('settings.quality.video.kindDefaultMovie', { defaultValue: 'New movies use' }),
                t('settings.quality.video.kindDefaultMovieHelp', {
                  defaultValue: "The profile a movie gets when you haven't picked one for it",
                }),
              ],
              [
                'show',
                t('settings.quality.video.kindDefaultShow', { defaultValue: 'New shows use' }),
                t('settings.quality.video.kindDefaultShowHelp', {
                  defaultValue: "The profile a show gets when you haven't picked one for it",
                }),
              ],
            ] as const
          ).map(([kind, words, title]) => (
            <KindDefault
              key={kind}
              kind={kind}
              words={words}
              title={title}
              value={String((defaults && defaults[kind]) || 0)}
              options={kind === 'show' ? showOptions : profileOptions}
              busy={defaultsBusy === kind}
              pick={(raw, label) => void setKindDefault(kind, raw, label)}
            />
          ))}
          {(
            [
              [
                animeLib,
                t('settings.quality.video.kindDefaultAnime', { defaultValue: 'New anime use' }),
                t('settings.quality.video.kindDefaultAnimeHelp', {
                  defaultValue:
                    "The profile an anime show gets when you haven't picked one for it. It is the Anime library's own, on its card in Folders too.",
                }),
              ],
              [
                anime4kLib,
                t('settings.quality.video.kindDefaultAnime4k', {
                  defaultValue: 'New 4K anime use',
                }),
                t('settings.quality.video.kindDefaultAnime4kHelp', {
                  defaultValue:
                    "The profile an anime show filed in Anime 4K gets when you haven't picked one for it. It is the Anime 4K library's own.",
                }),
              ],
            ] as const
          ).map(([lib, words, title]) =>
            lib ? (
              <KindDefault
                key={lib.builtin}
                kind={lib.builtin}
                words={words}
                title={title}
                value={String(lib.quality_profile_id || 0)}
                options={animeOptions}
                busy={defaultsBusy === lib.builtin}
                pick={(raw, label) => void setAnimeDefault(lib, raw, label)}
              />
            ) : null,
          )}
        </div>
      </Card>

      <SectionLabel
        title={t('settings.quality.video.sectionLadder', { defaultValue: 'Quality ladder' })}
        hint={t('settings.quality.video.ladderHint', {
          defaultValue: 'Switch on what you will accept. First is best. Drag to reorder.',
        })}
      />
      <Card>
        <div className={s.cardPad} id="vq-tier-rows" data-ui="">
          {tiers.length ? (
            <OrderList
              label={t('settings.quality.video.ladderLabel', {
                defaultValue: 'Quality ladder for {{name}}',
                name: selectedName,
              })}
              items={tiers.map((tier) => ({
                id: tier.key,
                name: tierName(tier.key),
                mark: null,
                keepAction: true,
                action: (
                  <Switch
                    data-vq-tier-toggle={tier.key}
                    aria-label={t('settings.quality.video.ariaAccept', {
                      defaultValue: 'Accept {{tier}}',
                      tier: tierName(tier.key),
                    })}
                    checked={!!tier.enabled}
                    onChange={(event) => {
                      const enabled = event.target.checked;
                      change((cur) => ({
                        ...cur,
                        tiers: (cur.tiers || []).map((x) =>
                          x.key === tier.key ? { ...x, enabled } : x,
                        ),
                      }));
                    }}
                  />
                ),
              }))}
              role={(id) =>
                tiers.find((tier) => tier.key === id)?.enabled
                  ? t('settings.quality.video.roleAccepted', { defaultValue: 'Accepted' })
                  : t('settings.quality.video.roleSwitchedOff', {
                      defaultValue: 'Switched off: never grabbed',
                    })
              }
              dropText={(_id, index) =>
                t('settings.quality.video.dropText', {
                  defaultValue: 'Drop here: place {{position}}',
                  position: index + 1,
                })
              }
              onChange={(next) =>
                change((cur) => {
                  const all = cur.tiers || [];
                  return {
                    ...cur,
                    tiers: next
                      .map((key) => all.find((tier) => tier.key === key))
                      .filter((tier): tier is Tier => !!tier),
                  };
                })
              }
              minItems={tiers.length}
              removeLabel={t('settings.quality.video.removeLabel', { defaultValue: 'Remove' })}
              keepText={t('settings.quality.video.keepText', {
                defaultValue: 'Switch it off instead',
              })}
            />
          ) : (
            <p className={s.listEmpty}>
              {p
                ? t('settings.quality.video.noQualities', {
                    defaultValue: 'This profile has no qualities.',
                  })
                : t('settings.quality.video.loading', { defaultValue: 'Loading...' })}
            </p>
          )}
        </div>
        <Row
          label={t('settings.quality.video.labelUpgradeUntil', { defaultValue: 'Upgrade until' })}
          htmlFor="vq-cutoff"
          field
          help={t('settings.quality.video.helpUpgradeUntil', {
            defaultValue: 'Once you have this resolution or better, upgrades stop.',
          })}
        >
          <Select
            id="vq-cutoff"
            value={p ? (p.cutoff_resolution == null ? '1080p' : p.cutoff_resolution) : '2160p'}
            onChange={(event) => {
              const v = event.target.value;
              change((cur) => ({ ...cur, cutoff_resolution: v }));
            }}
            options={[
              {
                value: '2160p',
                label: t('settings.quality.video.res2160', { defaultValue: '4K · 2160p' }),
              },
              {
                value: '1080p',
                label: t('settings.quality.video.res1080', { defaultValue: '1080p' }),
              },
              {
                value: '720p',
                label: t('settings.quality.video.res720', { defaultValue: '720p' }),
              },
              {
                value: '480p',
                label: t('settings.quality.video.cutoff480Sd', { defaultValue: '480p (SD)' }),
              },
              {
                value: '',
                label: t('settings.quality.video.cutoffBest', {
                  defaultValue: 'Best available, never stop upgrading',
                }),
              },
            ]}
          />
        </Row>
        <Row
          label={t('settings.quality.video.labelNeverGrab', { defaultValue: 'Never grab' })}
          stack
          help={t('settings.quality.video.helpNeverGrab', {
            defaultValue: 'Hard rejects: skipped whatever else matches.',
          })}
        >
          <Chips
            id="vq-rejects"
            label={t('settings.quality.video.labelNeverGrab', { defaultValue: 'Never grab' })}
            itemAttr="data-vq-reject"
            options={p ? REJECT_ORDER.map((k) => ({ key: k, label: REJECT_LABEL[k] || k })) : []}
            value={p?.rejects || []}
            onToggle={(k) => change((cur) => ({ ...cur, rejects: flip(cur.rejects, k) }))}
          />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.quality.video.sectionPreferences', { defaultValue: 'Preferences' })}
        hint={t('settings.quality.video.preferencesHint', {
          defaultValue: 'Soft tie-breakers: they rank releases, they never reject on their own',
        })}
      />
      <Card>
        <Row
          label={t('settings.quality.video.labelCodec', { defaultValue: 'Codec' })}
          htmlFor="vq-codec"
        >
          <Segmented
            id="vq-codec"
            label={t('settings.quality.video.labelCodec', { defaultValue: 'Codec' })}
            itemAttr="data-vq-codec"
            value={p?.prefer_codec ?? ''}
            options={[
              { value: 'any', label: t('settings.quality.video.optAny', { defaultValue: 'Any' }) },
              { value: 'hevc', label: 'HEVC / x265' },
              { value: 'av1', label: 'AV1' },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, prefer_codec: v }))}
          />
        </Row>
        <Row
          label="HDR"
          htmlFor="vq-hdr"
          help={
            p?.prefer_hdr === 'require'
              ? t('settings.quality.video.helpHdrRequire', {
                  defaultValue: 'Require rejects a release without HDR.',
                })
              : undefined
          }
        >
          <Segmented
            id="vq-hdr"
            label="HDR"
            itemAttr="data-vq-hdr"
            value={p?.prefer_hdr ?? ''}
            options={[
              {
                value: 'off',
                label: t('settings.quality.video.optDontCare', { defaultValue: "Don't care" }),
              },
              {
                value: 'prefer',
                label: t('settings.quality.video.optPrefer', { defaultValue: 'Prefer' }),
              },
              {
                value: 'require',
                label: t('settings.quality.video.optRequire', { defaultValue: 'Require' }),
              },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, prefer_hdr: v }))}
          />
        </Row>
        <Row
          label={t('settings.quality.video.labelAudio', { defaultValue: 'Audio' })}
          htmlFor="vq-audio"
        >
          <Segmented
            id="vq-audio"
            label={t('settings.quality.video.labelAudio', { defaultValue: 'Audio' })}
            itemAttr="data-vq-audio"
            value={p?.prefer_audio ?? ''}
            options={[
              { value: 'any', label: t('settings.quality.video.optAny', { defaultValue: 'Any' }) },
              {
                value: 'surround',
                label: t('settings.quality.video.optSurround', { defaultValue: 'Surround' }),
              },
              {
                value: 'lossless',
                label: t('settings.quality.video.optLossless', { defaultValue: 'Lossless' }),
              },
              { value: 'atmos', label: 'Atmos' },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, prefer_audio: v }))}
          />
        </Row>
        <Row
          label={t('settings.quality.video.labelPreferRepack', {
            defaultValue: 'Prefer REPACK / PROPER re-releases',
          })}
          htmlFor="vq-prefer-repack"
        >
          <Switch
            id="vq-prefer-repack"
            checked={!!p?.prefer_repack}
            onChange={(event) => {
              const yes = event.target.checked;
              change((cur) => ({ ...cur, prefer_repack: yes }));
            }}
          />
        </Row>
        <Row
          label={t('settings.quality.video.labelAudioLanguage', {
            defaultValue: 'Audio language',
          })}
          htmlFor="vq-lang-mode"
          help={t('settings.quality.video.helpAudioLanguage', {
            defaultValue:
              'For dubbed or MULTI releases. A release with no language tag is the original audio.',
          })}
        >
          <Segmented
            id="vq-lang-mode"
            label={t('settings.quality.video.labelAudioLanguage', {
              defaultValue: 'Audio language',
            })}
            itemAttr="data-vq-lang-mode"
            value={p ? langMode : ''}
            options={[
              {
                value: 'off',
                label: t('settings.quality.video.optDontCare', { defaultValue: "Don't care" }),
              },
              {
                value: 'prefer',
                label: t('settings.quality.video.optPrefer', { defaultValue: 'Prefer' }),
              },
              {
                value: 'require',
                label: t('settings.quality.video.optRequire', { defaultValue: 'Require' }),
              },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, audio_language_mode: v }))}
          />
        </Row>
        <Row
          sub
          stack
          label={t('settings.quality.video.labelLanguages', { defaultValue: 'Languages' })}
          hidden={!p || langMode === 'off'}
        >
          <Chips
            id="vq-langs"
            label={t('settings.quality.video.chipsLabelAudioLanguages', {
              defaultValue: 'Audio languages',
            })}
            itemAttr="data-vq-lang"
            options={p ? LANG_ORDER.map((k) => ({ key: k, label: LANG_LABEL[k] || k })) : []}
            value={langs}
            onToggle={(k) =>
              change((cur) => ({ ...cur, audio_languages: flip(cur.audio_languages, k) }))
            }
          />
        </Row>
        {/* #2556: what a release name can't say, and the subtitle fallback */}
        <Row
          sub
          label={t('settings.quality.video.labelNoLanguageTag', {
            defaultValue: 'No language tag',
          })}
          htmlFor="vq-untagged"
          hidden={!p || langMode === 'off'}
          help={t('settings.quality.video.helpNoLanguageTag', {
            defaultValue:
              "Most releases tag only audio that isn't English. For shows first made in another language, Unknown lets the file decide instead.",
          })}
        >
          <Segmented
            id="vq-untagged"
            label={t('settings.quality.video.labelNoLanguageTag', {
              defaultValue: 'No language tag',
            })}
            itemAttr="data-vq-untagged"
            value={p?.untagged_audio === 'unknown' ? 'unknown' : 'english'}
            options={[
              {
                value: 'english',
                label: t('settings.quality.video.langEn', { defaultValue: 'English' }),
              },
              {
                value: 'unknown',
                label: t('settings.quality.video.optUnknown', { defaultValue: 'Unknown' }),
              },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, untagged_audio: v }))}
          />
        </Row>
        <Row
          sub
          label={t('settings.quality.video.labelMultiAudio', {
            defaultValue: 'MULTI / dual audio',
          })}
          htmlFor="vq-multi"
          hidden={!p || langMode === 'off'}
          help={t('settings.quality.video.helpMultiAudio', {
            defaultValue:
              "MULTI doesn't say which tracks are in it. Unknown gives it no head start and lets the file decide.",
          })}
        >
          <Segmented
            id="vq-multi"
            label={t('settings.quality.video.labelMultiAudio', {
              defaultValue: 'MULTI / dual audio',
            })}
            itemAttr="data-vq-multi"
            value={p?.multi_audio === 'unknown' ? 'unknown' : 'match'}
            options={[
              {
                value: 'match',
                label: t('settings.quality.video.optCountsAsMatch', {
                  defaultValue: 'Counts as a match',
                }),
              },
              {
                value: 'unknown',
                label: t('settings.quality.video.optUnknown', { defaultValue: 'Unknown' }),
              },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, multi_audio: v }))}
          />
        </Row>
        <Row
          sub
          label={t('settings.quality.video.labelOriginalAudioSubs', {
            defaultValue: 'Original audio with subtitles',
          })}
          htmlFor="vq-fallback"
          hidden={!p || langMode === 'off'}
          help={t('settings.quality.video.helpOriginalAudioSubs', {
            defaultValue:
              "When your language isn't out, take the original audio with full subtitles in the language below. It ranks below a release in your language.",
          })}
        >
          <Switch
            id="vq-fallback"
            checked={!!p?.audio_fallback}
            onChange={(event) => {
              const yes = event.target.checked;
              change((cur) => ({ ...cur, audio_fallback: yes }));
            }}
          />
        </Row>
        <Row
          sub
          field
          label={t('settings.quality.video.labelSubtitleLanguage', {
            defaultValue: 'Subtitle language',
          })}
          htmlFor="vq-fallback-subs"
          hidden={!p || langMode === 'off' || !p.audio_fallback}
        >
          <Select
            id="vq-fallback-subs"
            value={p?.fallback_subtitle_language || 'en'}
            onChange={(event) => {
              const v = event.target.value;
              change((cur) => ({ ...cur, fallback_subtitle_language: v }));
            }}
            options={LANG_ORDER.map((k) => ({ value: k, label: LANG_LABEL[k] || k }))}
          />
        </Row>
        <Row
          sub
          label={t('settings.quality.video.labelLanguageBeforeQuality', {
            defaultValue: 'Language before quality',
          })}
          htmlFor="vq-lang-first"
          hidden={!p || langMode === 'off'}
          help={t('settings.quality.video.helpLanguageBeforeQuality', {
            defaultValue:
              'A release in your language beats a better quality tier. Your size caps, rejects and enabled tiers still apply.',
          })}
        >
          <Switch
            id="vq-lang-first"
            checked={!!p?.language_first}
            onChange={(event) => {
              const yes = event.target.checked;
              change((cur) => ({ ...cur, language_first: yes }));
            }}
          />
        </Row>
        <Row
          sub
          label={t('settings.quality.video.labelVerifyLanguages', {
            defaultValue: 'Check the file after download',
          })}
          htmlFor="vq-verify-langs"
          hidden={!p || langMode === 'off'}
          help={t('settings.quality.video.helpVerifyLanguages', {
            defaultValue:
              "Reads the file's audio and subtitle tracks before filing it. One with neither your language nor the fallback isn't filed: the wish stays wanted, that release is skipped next time, and the file waits on the Import page.",
          })}
          more={t('settings.quality.video.moreVerifyLanguages', {
            defaultValue:
              "A forced subtitle track (signs and foreign lines only) doesn't count as subtitles. Subtitles that come with the release count, and so do ones SoulSync fetches when subtitle downloads are on for that language. A file whose tracks name no language is filed as before.",
          })}
        >
          <Switch
            id="vq-verify-langs"
            checked={!!p?.verify_languages}
            onChange={(event) => {
              const yes = event.target.checked;
              change((cur) => ({ ...cur, verify_languages: yes }));
            }}
          />
        </Row>
        <Row
          label={t('settings.quality.video.labelSaveTo', { defaultValue: 'Save to' })}
          htmlFor="vq-library"
          help={t('settings.quality.video.helpSaveTo', {
            defaultValue: 'Which library new titles on this profile are filed in.',
          })}
          more={t('settings.quality.video.moreSaveTo', {
            defaultValue:
              'The 4K library is used once its folder is switched on in Settings, Library, Folders; until then they go to the main one. Titles you already have stay where they are.',
          })}
        >
          <Segmented
            id="vq-library"
            label={t('settings.quality.video.labelSaveTo', { defaultValue: 'Save to' })}
            itemAttr="data-vq-library"
            value={p ? (p.library === '4k' ? '4k' : 'main') : ''}
            options={[
              {
                value: 'main',
                label: t('settings.quality.video.optMainLibrary', {
                  defaultValue: 'Main library',
                }),
              },
              {
                value: '4k',
                label: t('settings.quality.video.opt4kLibrary', { defaultValue: '4K library' }),
              },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, library: v }))}
          />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.quality.video.sectionSizeSeeders', { defaultValue: 'Size and seeders' })}
        hint={t('settings.quality.video.sizeSeedersHint', {
          defaultValue: 'Saved when you let go',
        })}
      />
      <Card>
        {animeCanSplit && (
          <Row
            label={t('settings.quality.video.labelAnimeSizes', {
              defaultValue: 'Separate sizes for anime',
            })}
            htmlFor="vq-anime-sizes"
            help={t('settings.quality.video.helpAnimeSizes', {
              defaultValue:
                'Anime on this profile gets its own episode and season pack sizes, starting from the TV ones. Off, the TV sizes count for anime too.',
            })}
          >
            <Switch
              id="vq-anime-sizes"
              checked={!!p?.anime_sizes}
              onChange={(event) => {
                const yes = event.target.checked;
                change((cur) => ({ ...cur, ...(yes ? animeSizesOf(cur) : {}), anime_sizes: yes }));
              }}
            />
          </Row>
        )}
        <Row
          label={t('settings.quality.video.labelMaxSize', { defaultValue: 'Max size' })}
          help={t('settings.quality.video.helpMaxSize', {
            defaultValue:
              'Skip anything bigger. Set per type, so a movie and an episode are not judged the same.',
          })}
        />
        <Slider
          key={`mv-${rows}`}
          id="vq-movie-size"
          labelId="vq-movie-label"
          title={t('settings.quality.video.sliderMovie', { defaultValue: 'Movie' })}
          min="0"
          max="200"
          step="1"
          value={p?.max_movie_gb || 0}
          label={sizeLabel}
          parse={(raw) => parseInt(raw, 10) || 0}
          commit={(v) => change((cur) => ({ ...cur, max_movie_gb: v }))}
        />
        <Slider
          key={`ep-${rows}`}
          id="vq-episode-size"
          labelId="vq-episode-label"
          title={episodeRow}
          min="0"
          max="200"
          step="1"
          value={p?.max_episode_gb || 0}
          label={sizeLabel}
          parse={(raw) => parseInt(raw, 10) || 0}
          commit={(v) => change((cur) => ({ ...cur, max_episode_gb: v }))}
        />
        {animeSizes && (
          <Slider
            key={`aep-${rows}`}
            id="vq-anime-size"
            labelId="vq-anime-label"
            title={animeEpisode}
            min="0"
            max="200"
            step="1"
            value={animeSizes.anime_max_episode_gb}
            label={sizeLabel}
            parse={(raw) => parseInt(raw, 10) || 0}
            commit={(v) => change((cur) => ({ ...cur, anime_max_episode_gb: v }))}
          />
        )}
        <Row
          label={t('settings.quality.video.labelPreferredSize', { defaultValue: 'Preferred size' })}
          help={t('settings.quality.video.helpPreferredSize', {
            defaultValue:
              'A tie-break only: among releases equal on quality and custom formats, the one closest to this size ranks first.',
          })}
          more={t('settings.quality.video.morePreferredSize', {
            defaultValue: 'Off at 0, and never past the max size.',
          })}
        />
        <Slider
          key={`mp-${rows}`}
          id="vq-movie-pref"
          labelId="vq-movie-pref-label"
          title={t('settings.quality.video.sliderMovie', { defaultValue: 'Movie' })}
          min="0"
          max="100"
          step="0.5"
          value={p?.preferred_movie_gb || 0}
          label={prefLabel}
          parse={(raw) => parseFloat(raw) || 0}
          commit={(v) => change((cur) => ({ ...cur, preferred_movie_gb: v }))}
        />
        <Slider
          key={`epp-${rows}`}
          id="vq-episode-pref"
          labelId="vq-episode-pref-label"
          title={episodeRow}
          min="0"
          max="10"
          step="0.1"
          value={p?.preferred_episode_gb || 0}
          label={prefLabel}
          parse={(raw) => parseFloat(raw) || 0}
          commit={(v) => change((cur) => ({ ...cur, preferred_episode_gb: v }))}
        />
        {animeSizes && (
          <Slider
            key={`aepp-${rows}`}
            id="vq-anime-pref"
            labelId="vq-anime-pref-label"
            title={animeEpisode}
            min="0"
            max="10"
            step="0.1"
            value={animeSizes.anime_preferred_episode_gb}
            label={prefLabel}
            parse={(raw) => parseFloat(raw) || 0}
            commit={(v) => change((cur) => ({ ...cur, anime_preferred_episode_gb: v }))}
          />
        )}
        <Seeders
          key={`sd-${rows}`}
          value={p ? seedersOf(p) : 1}
          commit={(v) => change((cur) => ({ ...cur, min_seeders: v }))}
        />
      </Card>

      <SectionLabel
        title={t('settings.quality.video.sectionSeasonPacks', { defaultValue: 'Season packs' })}
        hint={t('settings.quality.video.seasonPacksHint', { defaultValue: 'TV acquisition rules' })}
      />
      <Card>
        <Row
          label={t('settings.quality.video.labelSeasonPackPreference', {
            defaultValue: 'Season pack preference',
          })}
          htmlFor="vq-pack-pref"
          help={t('settings.quality.video.helpSeasonPackPreference', {
            defaultValue:
              'Choose whether TV searches try season packs first or individual episodes. Individual shows can override this in their Manage panel.',
          })}
        >
          <Segmented
            id="vq-pack-pref"
            label={t('settings.quality.video.labelSeasonPackPreference', {
              defaultValue: 'Season pack preference',
            })}
            itemAttr="data-vq-pack-pref"
            value={p?.season_pack_preference || 'prefer_packs'}
            options={[
              {
                value: 'prefer_packs',
                label: t('settings.quality.video.optPreferPacks', { defaultValue: 'Prefer packs' }),
              },
              {
                value: 'prefer_episodes',
                label: t('settings.quality.video.optPreferEpisodes', {
                  defaultValue: 'Prefer episodes',
                }),
              },
              {
                value: 'packs_only',
                label: t('settings.quality.video.optPacksOnly', { defaultValue: 'Packs only' }),
              },
              {
                value: 'episodes_only',
                label: t('settings.quality.video.optEpisodesOnly', {
                  defaultValue: 'Episodes only',
                }),
              },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, season_pack_preference: v }))}
          />
        </Row>
        <Slider
          key={`spmin-${rows}`}
          id="vq-pack-min-missing"
          labelId="vq-pack-min-label"
          title={t('settings.quality.video.sliderMinMissing', {
            defaultValue: 'Min missing episodes',
          })}
          min="1"
          max="24"
          step="1"
          value={p?.season_pack_min_missing ?? 3}
          label={(v) =>
            t('settings.quality.video.epsLabel', { defaultValue: '{{value}} eps', value: v })
          }
          parse={(raw) => parseInt(raw, 10) || 3}
          commit={(v) => change((cur) => ({ ...cur, season_pack_min_missing: v }))}
        />
        <Slider
          key={`spmax-${rows}`}
          id="vq-pack-max-size"
          labelId="vq-pack-max-label"
          title={t('settings.quality.video.sliderMaxPackSize', {
            defaultValue: 'Max total pack size',
          })}
          min="0"
          max="200"
          step="1"
          value={p?.max_season_pack_gb || 0}
          label={sizeLabel}
          parse={(raw) => parseInt(raw, 10) || 0}
          commit={(v) => change((cur) => ({ ...cur, max_season_pack_gb: v }))}
        />
        {animeSizes && (
          <Slider
            key={`aspmax-${rows}`}
            id="vq-anime-pack-max-size"
            labelId="vq-anime-pack-max-label"
            title={t('settings.quality.video.sliderMaxPackSizeAnime', {
              defaultValue: 'Max total pack size, anime',
            })}
            min="0"
            max="200"
            step="1"
            value={animeSizes.anime_max_season_pack_gb}
            label={sizeLabel}
            parse={(raw) => parseInt(raw, 10) || 0}
            commit={(v) => change((cur) => ({ ...cur, anime_max_season_pack_gb: v }))}
          />
        )}
        <Slider
          key={`spep-${rows}`}
          id="vq-pack-ep-avg"
          labelId="vq-pack-ep-avg-label"
          title={t('settings.quality.video.sliderMaxAvgEpisode', {
            defaultValue: 'Max avg episode in pack',
          })}
          min="0"
          max="20"
          step="0.5"
          value={p?.max_season_pack_episode_gb || 0}
          label={perEpisode}
          parse={(raw) => parseFloat(raw) || 0}
          commit={(v) => change((cur) => ({ ...cur, max_season_pack_episode_gb: v }))}
        />
        {animeSizes && (
          <Slider
            key={`aspep-${rows}`}
            id="vq-anime-pack-ep-avg"
            labelId="vq-anime-pack-ep-avg-label"
            title={t('settings.quality.video.sliderMaxAvgEpisodeAnime', {
              defaultValue: 'Max avg episode in pack, anime',
            })}
            min="0"
            max="20"
            step="0.5"
            value={animeSizes.anime_max_season_pack_episode_gb}
            label={perEpisode}
            parse={(raw) => parseFloat(raw) || 0}
            commit={(v) => change((cur) => ({ ...cur, anime_max_season_pack_episode_gb: v }))}
          />
        )}
      </Card>

      <CustomFormats
        formats={formats}
        setFormats={setFormats}
        rows={rows}
        bump={() => setRows((n) => n + 1)}
        profile={p}
        change={change}
      />
    </div>
  );
}

function flip(list: string[] | undefined, k: string) {
  const arr = Array.isArray(list) ? [...list] : [];
  const i = arr.indexOf(k);
  if (i === -1) arr.push(k);
  else arr.splice(i, 1);
  return arr;
}

function KindDefault({
  kind,
  words,
  title,
  value,
  options,
  busy,
  pick,
}: {
  kind: string;
  words: string;
  title: string;
  value: string;
  options: Array<{ id: number; name: string }>;
  busy: boolean;
  pick: (raw: string, label: string) => void;
}) {
  return (
    <Row label={words} htmlFor={`vq-kind-default-${kind}`} field help={title}>
      <Select
        id={`vq-kind-default-${kind}`}
        data-vq-kind-default={kind}
        title={title}
        value={value}
        disabled={busy}
        onChange={(event) =>
          pick(event.target.value, event.target.options[event.target.selectedIndex]?.text || '')
        }
      >
        {options.map((o) => (
          <option key={o.id} value={o.id}>
            {o.name}
          </option>
        ))}
      </Select>
    </Row>
  );
}

function Seeders({ value, commit }: { value: number; commit: (v: number) => void }) {
  const { t } = useTranslation();
  const [dragging, setDragging] = useState<string | null>(null);
  const ref = useCommit<HTMLInputElement>((el) => {
    setDragging(null);
    commit(parseInt(el.value, 10) || 0);
  });
  return (
    <Row
      label={t('settings.quality.video.labelMinSeeders', { defaultValue: 'Minimum seeders' })}
      htmlFor="vq-min-seeders"
      help={t('settings.quality.video.helpMinSeeders', {
        defaultValue: 'A torrent nobody is seeding never finishes. Set 0 to grab regardless.',
      })}
      more={t('settings.quality.video.moreMinSeeders', {
        defaultValue:
          'It parks on downloading metadata or stalls at 0% and quietly fills your client with dead entries. Usenet and Soulseek have no seeders and are never affected.',
      })}
    >
      <span className={s.rangeLine}>
        <span className={s.rangeSay} id="vq-seeders-label">
          {seedersLabel(dragging ?? value)}
        </span>
        <input
          type="range"
          id="vq-min-seeders"
          className={s.range}
          min="0"
          max="100"
          step="1"
          ref={ref}
          value={dragging ?? value}
          onChange={(event) => setDragging(event.target.value)}
        />
      </span>
    </Row>
  );
}

// ── custom formats ──

const split = (str: string) =>
  str
    .split(',')
    .map((x) => x.trim())
    .filter(Boolean);

function CustomFormats({
  formats,
  setFormats,
  rows,
  bump,
  profile,
  change,
}: {
  formats: Format[];
  setFormats: (update: (list: Format[]) => Format[]) => void;
  rows: number;
  bump: () => void;
  profile: VideoProfile | null;
  change: (update: (p: VideoProfile) => VideoProfile) => void;
}) {
  const { t } = useTranslation();
  const overrides = profile?.format_scores || {};
  const minRef = useCommit<HTMLInputElement>((el) =>
    change((cur) => ({ ...cur, min_format_score: parseInt(el.value, 10) || 0 })),
  );

  async function saveRow(row: HTMLElement) {
    const val = (k: string) =>
      row.querySelector<HTMLInputElement>(`[data-vq-fmt-f="${k}"]`)?.value || '';
    const f = {
      id: parseInt(row.getAttribute('data-vq-fmt') || '', 10),
      name: val('name'),
      include: split(val('include')),
      exclude: split(val('exclude')),
      score: parseInt(val('score'), 10) || 0,
    };
    try {
      const res = await postJson<Format & { success?: boolean }>(`${QUALITY_URL}/formats`, f);
      if (!res?.success) {
        toast(
          t('settings.quality.video.toastFormatNeedsName', {
            defaultValue: 'A format needs a name and at least one term',
          }),
          'error',
        );
        return;
      }
      setFormats((list) =>
        list.map((x) =>
          x.id === res.id
            ? {
                id: res.id,
                name: res.name,
                include: res.include,
                exclude: res.exclude,
                score: res.score,
              }
            : x,
        ),
      );
    } catch (e) {
      const message = (e as Error).message;
      toast(
        message
          ? t('settings.quality.video.toastFormatSaveErrorWith', {
              defaultValue: 'Couldn’t save the format: {{error}}',
              error: message,
            })
          : t('settings.quality.video.toastFormatSaveError', {
              defaultValue: 'Couldn’t save the format',
            }),
        'error',
      );
    }
  }

  // one listener for the rows, as the page delegated it: an override is the
  // selected profile's, any other field saves the format
  const host = useCommitAll((target) => {
    const row = target.closest<HTMLElement>('[data-vq-fmt]');
    if (!row) return;
    if (target.matches('[data-vq-fmt-f="override"]')) {
      if (!profile) return;
      const id = row.getAttribute('data-vq-fmt') || '';
      const v = (target as HTMLInputElement).value.trim();
      change((cur) => {
        const fs = { ...cur.format_scores };
        if (v === '') delete fs[id];
        else fs[id] = parseInt(v, 10) || 0;
        return { ...cur, format_scores: fs };
      });
      return;
    }
    void saveRow(row);
  });

  async function remove(id: number) {
    try {
      const r = await fetch(`${QUALITY_URL}/formats/${id}`, { method: 'DELETE' });
      const res = r.ok ? ((await r.json()) as { success?: boolean }) : null;
      if (!res?.success) throw new Error();
      setFormats((list) => list.filter((f) => f.id !== id));
      bump();
    } catch {
      toast(
        t('settings.quality.video.toastFormatDeleteError', {
          defaultValue: 'Couldn’t delete the format',
        }),
        'error',
      );
    }
  }

  async function add() {
    try {
      const res = await postJson<Format & { success?: boolean }>(`${QUALITY_URL}/formats`, {
        name: t('settings.quality.video.defaultFormatName', { defaultValue: 'New format' }),
        include: ['REPLACE-ME'],
        score: 10,
      });
      if (!res?.success) throw new Error();
      setFormats((list) => [
        ...list,
        {
          id: res.id,
          name: res.name,
          include: res.include,
          exclude: res.exclude,
          score: res.score,
        },
      ]);
      bump();
    } catch {
      toast(
        t('settings.quality.video.toastFormatAddError', { defaultValue: 'Couldn’t add a format' }),
        'error',
      );
    }
  }

  return (
    <>
      <SectionLabel
        title={t('settings.page.headings.customFormats', { defaultValue: 'Custom formats' })}
        hint={t('settings.quality.video.formatsHint', {
          defaultValue:
            'Score releases by their name: trusted groups, x265, freeleech, anything a pattern can see',
        })}
      />
      <Card data-custom-formats="">
        <Row
          label={t('settings.quality.video.labelHowFormatScores', {
            defaultValue: 'How a format scores',
          })}
          help={t('settings.quality.video.helpHowFormatScores', {
            defaultValue:
              "A format matches when all its match terms hit and no never term does; matching formats add their score to a release's rank.",
          })}
          more={
            <>
              {t('settings.quality.video.moreFormatScoresLead', {
                defaultValue: 'Terms are plain text, or a regex written ',
              })}
              <code>/x265|hevc/</code>
              {t('settings.quality.video.moreFormatScoresTail', {
                defaultValue:
                  '. A negative score buries a release without rejecting it. The "this profile" field overrides a format\'s score for the profile picked above. Formats are shared by every profile.',
              })}
            </>
          }
        />
        <div className={s.cardPad} id="vq-format-rows" ref={host}>
          {formats.length ? (
            <>
              <div className={s.fmtHead} aria-hidden="true">
                <span>{t('settings.quality.video.colName', { defaultValue: 'Name' })}</span>
                <span>{t('settings.quality.video.colMatch', { defaultValue: 'Match' })}</span>
                <span>{t('settings.quality.video.colNever', { defaultValue: 'Never' })}</span>
                <span>{t('settings.quality.video.colScore', { defaultValue: 'Score' })}</span>
                <span>
                  {t('settings.quality.video.colThisProfile', { defaultValue: 'This profile' })}
                </span>
                <span />
              </div>
              {formats.map((f) => {
                const ov = overrides[String(f.id)];
                return (
                  <div className={s.fmtRow} data-vq-fmt={f.id} key={`${f.id}-${rows}`}>
                    <TextField
                      full
                      data-vq-fmt-f="name"
                      aria-label={t('settings.quality.video.ariaFormatName', {
                        defaultValue: 'Format name',
                      })}
                      defaultValue={f.name}
                      placeholder={t('settings.quality.video.placeholderName', {
                        defaultValue: 'Name',
                      })}
                    />
                    <TextField
                      full
                      mono
                      data-vq-fmt-f="include"
                      aria-label={t('settings.quality.video.ariaMatchTerms', {
                        defaultValue: '{{name}}: match terms',
                        name: f.name,
                      })}
                      defaultValue={(f.include || []).join(', ')}
                      placeholder={t('settings.quality.video.placeholderTerms', {
                        defaultValue: 'term, /regex/',
                      })}
                    />
                    <TextField
                      full
                      mono
                      data-vq-fmt-f="exclude"
                      aria-label={t('settings.quality.video.ariaNeverTerms', {
                        defaultValue: '{{name}}: never terms',
                        name: f.name,
                      })}
                      defaultValue={(f.exclude || []).join(', ')}
                      placeholder={t('settings.quality.video.placeholderTerms', {
                        defaultValue: 'term, /regex/',
                      })}
                    />
                    <TextField
                      full
                      type="number"
                      data-vq-fmt-f="score"
                      aria-label={t('settings.quality.video.ariaScore', {
                        defaultValue: '{{name}}: score',
                        name: f.name,
                      })}
                      defaultValue={f.score}
                      title={t('settings.quality.video.titleDefaultScore', {
                        defaultValue: 'Default score',
                      })}
                    />
                    <TextField
                      full
                      type="number"
                      data-vq-fmt-f="override"
                      aria-label={t('settings.quality.video.ariaScoreForProfile', {
                        defaultValue: '{{name}}: score for this profile',
                        name: f.name,
                      })}
                      defaultValue={ov == null ? '' : ov}
                      placeholder={t('settings.quality.video.placeholderSame', {
                        defaultValue: 'Same',
                      })}
                      title={t('settings.quality.video.titleOverrideScore', {
                        defaultValue: "Score for the selected profile (empty: the format's own)",
                      })}
                    />
                    <Btn
                      kind="ghost"
                      small
                      iconOnly
                      icon="x"
                      data-vq-fmt-del={f.id}
                      aria-label={t('settings.quality.video.ariaDeleteFormat', {
                        defaultValue: 'Delete {{name}}',
                        name: f.name,
                      })}
                      title={t('settings.quality.video.titleDeleteFormat', {
                        defaultValue: 'Delete format',
                      })}
                      onClick={() => void remove(f.id)}
                    />
                  </div>
                );
              })}
            </>
          ) : rows ? (
            <p className={s.listEmpty}>
              {t('settings.quality.video.formatsEmpty', {
                defaultValue:
                  'No custom formats yet: releases rank by the ladder and the tie-breakers alone.',
              })}
            </p>
          ) : null}
          <div>
            <Btn small icon="plus" data-vq-format-add="" onClick={() => void add()}>
              {t('settings.quality.video.btnAddFormat', { defaultValue: 'Add format' })}
            </Btn>
          </div>
        </div>
        <Row
          label={t('settings.quality.video.labelMinFormatScore', {
            defaultValue: 'Minimum format score',
          })}
          htmlFor="vq-min-format-score"
          field
          help={t('settings.quality.video.helpMinFormatScore', {
            defaultValue:
              'For this profile: a release whose formats add up to less is rejected. 0 is off.',
          })}
        >
          <NumberField
            id="vq-min-format-score"
            key={`min-${rows}`}
            defaultValue={(profile && profile.min_format_score) || 0}
            ref={minRef}
          />
        </Row>
      </Card>
    </>
  );
}

/** the browser's change event from anything inside (the format rows) */
function useCommitAll(commit: (target: HTMLElement) => void) {
  const ref = useRef<HTMLDivElement>(null);
  const latest = useRef(commit);
  latest.current = commit;
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const listener = (event: Event) => latest.current(event.target as HTMLElement);
    el.addEventListener('change', listener);
    return () => el.removeEventListener('change', listener);
  }, []);
  return ref;
}

// ── YouTube quality ──

interface YtProfile {
  max_resolution?: string;
  video_codec?: string;
  container?: string;
  prefer_60fps?: boolean;
  allow_hdr?: boolean;
  [key: string]: unknown;
}

/** Quality > YouTube: one simple profile for the channels you follow */
export function YoutubeQuality({ shown }: { shown: number }) {
  const { t } = useTranslation();
  const [p, setP] = useState<YtProfile | null>(null);
  const latest = useRef(p);
  latest.current = p;

  useEffect(() => {
    if (!shown) return;
    getJson<YtProfile>(YT_QUALITY_URL)
      .then((d) => {
        if (d) setP(d);
      })
      .catch(() => {});
  }, [shown]);

  async function save(next: YtProfile | null = latest.current) {
    if (!next) return;
    try {
      const d = await postJson<YtProfile>(YT_QUALITY_URL, next);
      if (d) setP(d);
    } catch (e) {
      toast(
        t('settings.quality.video.toastYtSaveError', {
          defaultValue: "Couldn't save the YouTube quality: {{error}}",
          error: (e as Error).message,
        }),
        'error',
      );
    }
  }
  useEffect(() => onVideoSave(() => save()), []); // eslint-disable-line react-hooks/exhaustive-deps

  function change(update: (cur: YtProfile) => YtProfile) {
    if (!latest.current) return;
    const next = update(latest.current);
    setP(next);
    latest.current = next;
    void save(next);
  }

  return (
    <div data-youtube-quality="">
      <SectionLabel
        title={t('settings.quality.video.ytSectionTitle', { defaultValue: 'Followed channels' })}
        hint={t('settings.quality.video.ytSectionHint', {
          defaultValue:
            'YouTube is grabbed with yt-dlp, so this is a ceiling, a codec and a container',
        })}
      />
      <Card>
        <Row
          label={t('settings.quality.video.ytLabelMaxResolution', {
            defaultValue: 'Max resolution',
          })}
          htmlFor="yq-resolution"
          field
          help={t('settings.quality.video.ytHelpMaxResolution', {
            defaultValue:
              'The most yt-dlp will grab. It steps down to the next one available below this.',
          })}
        >
          <Select
            id="yq-resolution"
            value={p ? p.max_resolution || '1080p' : 'best'}
            onChange={(event) => {
              const v = event.target.value;
              change((cur) => ({ ...cur, max_resolution: v }));
            }}
            options={[
              {
                value: 'best',
                label: t('settings.quality.video.ytOptBestAvailable', {
                  defaultValue: 'Best available',
                }),
              },
              {
                value: '4320p',
                label: t('settings.quality.video.ytRes4320', { defaultValue: '8K · 4320p' }),
              },
              {
                value: '2160p',
                label: t('settings.quality.video.res2160', { defaultValue: '4K · 2160p' }),
              },
              {
                value: '1440p',
                label: t('settings.quality.video.ytRes1440', { defaultValue: '1440p' }),
              },
              {
                value: '1080p',
                label: t('settings.quality.video.res1080', { defaultValue: '1080p' }),
              },
              {
                value: '720p',
                label: t('settings.quality.video.res720', { defaultValue: '720p' }),
              },
              {
                value: '480p',
                label: t('settings.quality.video.ytRes480', { defaultValue: '480p' }),
              },
              {
                value: '360p',
                label: t('settings.quality.video.ytRes360', { defaultValue: '360p' }),
              },
            ]}
          />
        </Row>
        <Row
          label={t('settings.quality.video.labelCodec', { defaultValue: 'Codec' })}
          htmlFor="yq-codec"
          help={t('settings.quality.video.ytHelpCodec', {
            defaultValue: 'A preference, not a rule.',
          })}
        >
          <Segmented
            id="yq-codec"
            label={t('settings.quality.video.labelCodec', { defaultValue: 'Codec' })}
            itemAttr="data-yq-codec"
            value={p?.video_codec ?? ''}
            options={[
              {
                value: 'any',
                label: t('settings.quality.video.ytOptBest', { defaultValue: 'Best' }),
              },
              { value: 'av1', label: 'AV1' },
              { value: 'vp9', label: 'VP9' },
              { value: 'h264', label: 'H.264' },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, video_codec: v }))}
          />
        </Row>
        <Row
          label={t('settings.quality.video.ytLabelContainer', { defaultValue: 'Container' })}
          htmlFor="yq-container"
          help={t('settings.quality.video.ytHelpContainer', {
            defaultValue: 'The file it is saved as.',
          })}
        >
          <Segmented
            id="yq-container"
            label={t('settings.quality.video.ytLabelContainer', { defaultValue: 'Container' })}
            itemAttr="data-yq-container"
            value={p?.container ?? ''}
            options={[
              { value: 'mp4', label: 'MP4' },
              { value: 'mkv', label: 'MKV' },
              { value: 'webm', label: 'WebM' },
            ]}
            onChange={(v) => change((cur) => ({ ...cur, container: v }))}
          />
        </Row>
        <Row
          label={t('settings.quality.video.ytLabelPrefer60fps', {
            defaultValue: 'Prefer 60fps when available',
          })}
          htmlFor="yq-60fps"
        >
          <Switch
            id="yq-60fps"
            checked={!!p?.prefer_60fps}
            onChange={(event) => {
              const yes = event.target.checked;
              change((cur) => ({ ...cur, prefer_60fps: yes }));
            }}
          />
        </Row>
        <Row
          label={t('settings.quality.video.ytLabelAllowHdr', { defaultValue: 'Allow HDR' })}
          htmlFor="yq-hdr"
          help={t('settings.quality.video.ytHelpAllowHdr', {
            defaultValue: 'Off always grabs SDR.',
          })}
        >
          <Switch
            id="yq-hdr"
            checked={!!p?.allow_hdr}
            onChange={(event) => {
              const yes = event.target.checked;
              change((cur) => ({ ...cur, allow_hdr: yes }));
            }}
          />
        </Row>
      </Card>
    </div>
  );
}
