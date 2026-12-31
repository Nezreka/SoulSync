/**
 * Library > Tags and artwork, Music, and Import and files, Music (settings-bic
 * phase 4): post-processing (the master switch, the core features with the
 * album art sources on the shared order list), the tag options, tag
 * embedding as one row per service with its tags as chips, the genre list
 * (moved from Downloads > Filtering, DESIGN 3.3), and the music import
 * settings. Same ids and keys.
 *
 * Each source's tag switches live in that source's own section (spotify.tags,
 * deezer.tags, ...), beside credentials Connections saves. So every key here
 * is saved alone: embed_tags, search_all_tracks, use_original_date_for_date,
 * and each tag as a dotted 'tags.<name>' key, the rest of the section kept
 * (settings-store.ts). A tag chip is a real tick box with its data-config.
 */

import { useEffect, useId, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../settings-store';

import {
  Btn,
  Card,
  CheckChips,
  Mark,
  NumberField,
  OrderList,
  Row,
  SecretField,
  SectionLabel,
  Select,
  Switch,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';
import { GenresCard } from './downloads/filtering-view';
import { useLoadedDraft, useLoads, useSettings } from './library-card';
import { MusicTagOptions, RedownloadDeleted } from './library-organization';
import { text } from './source-panels';
import { ManagedLibraryPresetCard, TagHealthCard } from './tag-health-and-preset';

type Section_ = Record<string, unknown>;

/** a data-config path's value: off only when saved off */
function tagOn(settings: Record<string, unknown>, path: string) {
  let value: unknown = settings;
  for (const key of path.split('.')) value = (value as Record<string, unknown> | undefined)?.[key];
  return value !== false;
}

/** LIBRARY_SUMMARIES['library-post-processing'] */
export function postProcessingSummary(tagging: boolean, artwork: boolean) {
  const bits = [];
  if (tagging) {
    bits.push(i18nT('settings.library.processing.summary.tagging', { defaultValue: 'tagging' }));
  }
  if (artwork) {
    bits.push(i18nT('settings.library.processing.summary.artwork', { defaultValue: 'artwork' }));
  }
  return bits.length
    ? bits.join(' · ')
    : i18nT('settings.library.processing.summary.nothingEnabled', {
        defaultValue: 'nothing enabled',
      });
}

// ── the preferred album-art sources ──

export const ART_SOURCES = [
  { id: 'caa', name: 'Cover Art Archive', icon: '/static/img/brands/musicbrainz.png' },
  { id: 'deezer', name: 'Deezer', icon: '/static/img/brands/deezer.png' },
  { id: 'itunes', name: 'iTunes', icon: '/static/img/brands/itunes.png' },
  { id: 'spotify', name: 'Spotify', icon: '/static/img/brands/spotify.png' },
  { id: 'audiodb', name: 'TheAudioDB', icon: '/static/img/brands/audiodb.png' },
];
/** the sources with pictures of artists (#3027). apple has none: what it
 *  sends for an artist is the cover of an album */
export const ARTIST_ART_SOURCES = [
  { id: 'spotify', name: 'Spotify', icon: '/static/img/brands/spotify.png' },
  { id: 'deezer', name: 'Deezer', icon: '/static/img/brands/deezer.png' },
  { id: 'audiodb', name: 'TheAudioDB', icon: '/static/img/brands/audiodb.png' },
  { id: 'discogs', name: 'Discogs', icon: '/static/img/brands/discogs-icon.png' },
  { id: 'tidal', name: 'Tidal', icon: '/static/img/brands/tidal.png' },
  { id: 'qobuz', name: 'Qobuz', icon: '/static/img/brands/qobuz.svg' },
  { id: 'genius', name: 'Genius', icon: '/static/img/brands/genius.png' },
];

type ArtSource = (typeof ART_SOURCES)[number];

/** the saved order first (known sources only, available or not, so a save
 *  before the availability answer can never wipe it), then each connected
 *  source not in it, switched off (loadArtSourceOrder) */
export function artList(saved: unknown, available: string[], sources: ArtSource[] = ART_SOURCES) {
  const valid = new Set(sources.map((src) => src.id));
  const order: string[] = [];
  const enabled: Record<string, boolean> = {};
  for (const id of Array.isArray(saved) ? saved : []) {
    if (typeof id === 'string' && valid.has(id) && !order.includes(id)) {
      order.push(id);
      enabled[id] = true;
    }
  }
  for (const id of available) {
    if (valid.has(id) && !order.includes(id)) {
      order.push(id);
      enabled[id] = false;
    }
  }
  return { order, enabled };
}

type ArtList = { order: string[]; enabled: Record<string, boolean> };

/** where a source sits in the order: Asked first / Asked 2nd ... */
function askedPlace(place: number): string {
  if (place === 0) {
    return i18nT('settings.library.processing.common.askedFirst', { defaultValue: 'Asked first' });
  }
  if (place === 1) {
    return i18nT('settings.library.processing.common.asked2nd', { defaultValue: 'Asked 2nd' });
  }
  if (place === 2) {
    return i18nT('settings.library.processing.common.asked3rd', { defaultValue: 'Asked 3rd' });
  }
  return i18nT('settings.library.processing.common.askedNth', {
    defaultValue: 'Asked {{position}}th',
    position: place + 1,
  });
}

/** the artist picture order: Best / 2nd best ... */
function bestPlace(place: number): string {
  if (place === 0) {
    return i18nT('settings.library.processing.art.best', { defaultValue: 'Best' });
  }
  if (place === 1) {
    return i18nT('settings.library.processing.art.best2nd', { defaultValue: '2nd best' });
  }
  if (place === 2) {
    return i18nT('settings.library.processing.art.best3rd', { defaultValue: '3rd best' });
  }
  return i18nT('settings.library.processing.art.bestNth', {
    defaultValue: '{{position}}th best',
    position: place + 1,
  });
}

/** which list this is: the albums' covers or the artists' pictures */
const ART_LISTS = {
  album: {
    key: 'album_art_order',
    answer: 'available',
    sources: ART_SOURCES,
    listId: 'art-source-list',
    get label() {
      return i18nT('settings.library.processing.art.albumLabel', {
        defaultValue: 'Album art sources, first tried first',
      });
    },
    get what() {
      return i18nT('settings.library.processing.art.albumWhat', { defaultValue: 'cover art' });
    },
    get first() {
      return i18nT('settings.library.processing.art.isAskedFirst', {
        defaultValue: 'is asked first',
      });
    },
    get off() {
      return i18nT('settings.library.processing.common.offNotAsked', {
        defaultValue: 'Off: not asked',
      });
    },
    place: (place: number) => askedPlace(place),
  },
  artist: {
    key: 'artist_art_order',
    answer: 'artists',
    sources: ARTIST_ART_SOURCES,
    listId: 'artist-art-source-list',
    get label() {
      return i18nT('settings.library.processing.art.artistLabel', {
        defaultValue: 'Artist picture sources, best first',
      });
    },
    get what() {
      return i18nT('settings.library.processing.art.artistWhat', {
        defaultValue: 'artist pictures',
      });
    },
    get first() {
      return i18nT('settings.library.processing.art.goesFirst', { defaultValue: 'goes first' });
    },
    get off() {
      return i18nT('settings.library.processing.art.artistOff', {
        defaultValue: 'Off: only fills in when an artist has no picture',
      });
    },
    place: (place: number) => bestPlace(place),
  },
} as const;

function ArtSources({ store, kind }: { store: SettingsStore; kind: keyof typeof ART_LISTS }) {
  const { t } = useTranslation();
  const which = ART_LISTS[kind];
  const artName = (id: string) => which.sources.find((src) => src.id === id)?.name ?? id;
  const settings = useSettings(store);
  const loads = useLoads(store);
  const [list, setList] = useState<ArtList | null>(null);
  useEffect(() => {
    if (!loads) return;
    const saved = (settings.metadata_enhancement || {})[which.key];
    setList(artList(saved, [], which.sources));
    let live = true;
    void (async () => {
      let available: string[] = [];
      try {
        const data = (await (await fetch('/api/metadata/art-sources')).json()) as {
          available?: Array<string | { id: string }>;
          artists?: string[];
        };
        available = (data[which.answer] || []).map((src) =>
          typeof src === 'string' ? src : src?.id,
        );
      } catch {
        available = [];
      }
      if (live)
        setList((now) => {
          const base = now || artList(saved, [], which.sources);
          const extra = artList([], available, which.sources);
          const order = [...base.order, ...extra.order.filter((id) => !base.order.includes(id))];
          return { order, enabled: { ...extra.enabled, ...base.enabled } };
        });
    })();
    return () => {
      live = false;
    };
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps

  // saved: the switched-on sources in their shown order
  const commit = (next: ArtList) => {
    setList(next);
    store.set(
      'metadata_enhancement',
      which.key,
      next.order.filter((id) => next.enabled[id] === true),
    );
  };

  if (!list) return <div id={which.listId} />;
  if (!list.order.length)
    return (
      <div id={which.listId}>
        <p className={s.listEmpty}>
          {t('settings.library.processing.art.empty', {
            defaultValue: 'No connected art sources available.',
          })}
        </p>
      </div>
    );
  return (
    <div id={which.listId}>
      <OrderList
        label={which.label}
        items={list.order.map((id) => {
          const src = which.sources.find((x) => x.id === id);
          return {
            id,
            name: artName(id),
            mark: <Mark src={src?.icon} icon="box" size="sm" />,
            keepAction: true,
            action: (
              <Switch
                aria-label={t('settings.library.processing.art.useSourceAria', {
                  defaultValue: 'Use {{name}} for {{what}}',
                  name: artName(id),
                  what: which.what,
                })}
                data-art-toggle={id}
                checked={list.enabled[id] === true}
                onChange={(event) =>
                  commit({ ...list, enabled: { ...list.enabled, [id]: event.target.checked } })
                }
              />
            ),
          };
        })}
        role={(id, _index, order) => {
          if (list.enabled[id] !== true) return which.off;
          const place = order.filter((x) => list.enabled[x] === true).indexOf(id);
          return which.place(place);
        }}
        dropText={(_id, index) =>
          t('settings.library.processing.common.dropHere', {
            defaultValue: 'Drop here: place {{position}}',
            position: index + 1,
          })
        }
        afterText={(order) => {
          const first = order.find((id) => list.enabled[id] === true);
          return first
            ? `${artName(first)} ${which.first}.`
            : t('settings.library.processing.common.noneSwitchedOn', {
                defaultValue: 'None is switched on.',
              });
        }}
        onChange={(order) => commit({ ...list, order })}
        minItems={list.order.length}
        keepText={t('settings.library.processing.common.switchOffInstead', {
          defaultValue: 'Switch it off instead',
        })}
      />
    </div>
  );
}

// ── lyrics sources (Wave 1) ──

export const LYRICS_SOURCES = [
  { id: 'lrclib', name: 'LRCLIB', wordSync: false },
  { id: 'paxsenix', name: 'Paxsenix (Apple Music / QQ)', wordSync: true },
  { id: 'lyricsplus', name: 'LyricsPlus', wordSync: true },
  { id: 'betterlyrics', name: 'BetterLyrics', wordSync: true },
  { id: 'lrcred', name: 'lrc.red', wordSync: true },
  { id: 'netease', name: 'NetEase Cloud Music', wordSync: true },
  { id: 'musixmatch', name: 'Musixmatch', wordSync: false },
] as const;

const DEFAULT_LYRICS_ENABLED: Record<string, boolean> = {
  lrclib: true,
  paxsenix: false,
  lyricsplus: false,
  betterlyrics: false,
  lrcred: false,
  netease: false,
  musixmatch: false,
};

const lyricsSourceName = (id: string) => LYRICS_SOURCES.find((src) => src.id === id)?.name ?? id;

export function normalizeLyricsSources(saved: unknown): {
  order: string[];
  enabled: Record<string, boolean>;
  prefer_word_synced: boolean;
} {
  const valid = new Set<string>(LYRICS_SOURCES.map((src) => src.id));
  const raw = (saved && typeof saved === 'object' ? saved : {}) as {
    order?: unknown;
    enabled?: Record<string, unknown>;
    prefer_word_synced?: unknown;
  };
  const order: string[] = [];
  for (const id of Array.isArray(raw.order) ? raw.order : []) {
    if (typeof id === 'string' && valid.has(id) && !order.includes(id)) order.push(id);
  }
  for (const src of LYRICS_SOURCES) {
    if (!order.includes(src.id)) order.push(src.id);
  }
  const enabled: Record<string, boolean> = { ...DEFAULT_LYRICS_ENABLED };
  if (raw.enabled && typeof raw.enabled === 'object') {
    for (const src of LYRICS_SOURCES) {
      if (src.id in raw.enabled) enabled[src.id] = raw.enabled[src.id] === true;
    }
  }
  return {
    order,
    enabled,
    prefer_word_synced: raw.prefer_word_synced !== false,
  };
}

function LyricsSources({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const meta = (settings.metadata_enhancement || {}) as Section_;
  const current = normalizeLyricsSources(meta.lyrics_sources);

  const commit = (next: {
    order: string[];
    enabled: Record<string, boolean>;
    prefer_word_synced: boolean;
  }) => {
    store.set('metadata_enhancement', 'lyrics_sources', next);
  };

  return (
    <div id="lyrics-source-list">
      <OrderList
        label={t('settings.library.processing.lyrics.sourcesLabel', {
          defaultValue: 'Lyrics sources, first tried first',
        })}
        items={current.order.map((id) => ({
          id,
          name: lyricsSourceName(id),
          mark: <Mark icon="link" size="sm" />,
          keepAction: true,
          action: (
            <Switch
              aria-label={t('settings.library.processing.lyrics.useSourceAria', {
                defaultValue: 'Use {{name}} for lyrics',
                name: lyricsSourceName(id),
              })}
              data-lyrics-toggle={id}
              checked={current.enabled[id] === true}
              onChange={(event) =>
                commit({
                  ...current,
                  enabled: { ...current.enabled, [id]: event.target.checked },
                })
              }
            />
          ),
        }))}
        role={(id, _index, order) => {
          if (current.enabled[id] !== true) {
            return t('settings.library.processing.common.offNotAsked', {
              defaultValue: 'Off: not asked',
            });
          }
          const place = order.filter((x) => current.enabled[x] === true).indexOf(id);
          return askedPlace(place);
        }}
        dropText={(_id, index) =>
          t('settings.library.processing.common.dropHere', {
            defaultValue: 'Drop here: place {{position}}',
            position: index + 1,
          })
        }
        afterText={(order) => {
          const first = order.find((id) => current.enabled[id] === true);
          return first
            ? t('settings.library.processing.lyrics.afterFirst', {
                defaultValue: '{{name}} is asked first.',
                name: lyricsSourceName(first),
              })
            : t('settings.library.processing.common.noneSwitchedOn', {
                defaultValue: 'None is switched on.',
              });
        }}
        onChange={(order) => commit({ ...current, order })}
        minItems={current.order.length}
        keepText={t('settings.library.processing.common.switchOffInstead', {
          defaultValue: 'Switch it off instead',
        })}
      />
    </div>
  );
}

const AI_TARGET_LANGUAGES: Array<{ value: string; label: string }> = [
  {
    value: 'en',
    get label() {
      return i18nT('settings.library.processing.lyrics.languageEn', { defaultValue: 'English' });
    },
  },
  {
    value: 'es',
    get label() {
      return i18nT('settings.library.processing.lyrics.languageEs', { defaultValue: 'Spanish' });
    },
  },
  {
    value: 'fr',
    get label() {
      return i18nT('settings.library.processing.lyrics.languageFr', { defaultValue: 'French' });
    },
  },
  {
    value: 'de',
    get label() {
      return i18nT('settings.library.processing.lyrics.languageDe', { defaultValue: 'German' });
    },
  },
  {
    value: 'pt',
    get label() {
      return i18nT('settings.library.processing.lyrics.languagePt', {
        defaultValue: 'Portuguese',
      });
    },
  },
  {
    value: 'it',
    get label() {
      return i18nT('settings.library.processing.lyrics.languageIt', { defaultValue: 'Italian' });
    },
  },
  {
    value: 'ja',
    get label() {
      return i18nT('settings.library.processing.lyrics.languageJa', { defaultValue: 'Japanese' });
    },
  },
  {
    value: 'ko',
    get label() {
      return i18nT('settings.library.processing.lyrics.languageKo', { defaultValue: 'Korean' });
    },
  },
  {
    value: 'zh',
    get label() {
      return i18nT('settings.library.processing.lyrics.languageZh', { defaultValue: 'Chinese' });
    },
  },
];

// ── tag embedding ──

type Tag = [key: string, label: string];

/** a tag's pair: the saved id and its shown label, read in the current language */
function tag(key: string, getLabel: () => string): Tag {
  const pair = [key, ''] as Tag;
  Object.defineProperty(pair, 1, { get: getLabel, enumerable: true });
  return pair;
}

const IDS: Tag[] = [
  tag('track_id', () =>
    i18nT('settings.library.processing.tags.trackId', { defaultValue: 'Track ID' }),
  ),
  tag('artist_id', () =>
    i18nT('settings.library.processing.tags.artistId', { defaultValue: 'Artist ID' }),
  ),
  tag('album_id', () =>
    i18nT('settings.library.processing.tags.albumId', { defaultValue: 'Album ID' }),
  ),
];
export const TAG_GROUPS: Array<{ service: string; name: string; tags: Tag[]; icon?: string }> = [
  { service: 'spotify', name: 'Spotify', tags: IDS, icon: 'spotify.png' },
  { service: 'itunes', name: 'iTunes', tags: IDS, icon: 'itunes.png' },
  {
    service: 'musicbrainz',
    name: 'MusicBrainz',
    icon: 'musicbrainz.png',
    tags: [
      tag('recording_id', () =>
        i18nT('settings.library.processing.tags.recordingId', { defaultValue: 'Recording ID' }),
      ),
      tag('artist_id', () =>
        i18nT('settings.library.processing.tags.artistId', { defaultValue: 'Artist ID' }),
      ),
      tag('release_id', () =>
        i18nT('settings.library.processing.tags.releaseId', { defaultValue: 'Release ID' }),
      ),
      tag('release_comment', () =>
        i18nT('settings.library.processing.tags.releaseComment', {
          defaultValue: 'Release Comment',
        }),
      ),
      tag('recording_comment', () =>
        i18nT('settings.library.processing.tags.recordingComment', {
          defaultValue: 'Recording Comment',
        }),
      ),
      tag('release_group_id', () =>
        i18nT('settings.library.processing.tags.releaseGroupId', {
          defaultValue: 'Release Group ID',
        }),
      ),
      tag('album_artist_id', () =>
        i18nT('settings.library.processing.tags.albumArtistId', {
          defaultValue: 'Album Artist ID',
        }),
      ),
      tag('release_track_id', () =>
        i18nT('settings.library.processing.tags.releaseTrackId', {
          defaultValue: 'Release Track ID',
        }),
      ),
      tag('release_type', () =>
        i18nT('settings.library.processing.tags.releaseType', { defaultValue: 'Release Type' }),
      ),
      tag('release_date', () =>
        i18nT('settings.library.processing.tags.releaseDate', { defaultValue: 'Release Date' }),
      ),
      tag('original_date', () =>
        i18nT('settings.library.processing.tags.originalDate', {
          defaultValue: 'Original Date / Year',
        }),
      ),
      tag('artist_sort', () =>
        i18nT('settings.library.processing.tags.artistSort', { defaultValue: 'Artist Sort Order' }),
      ),
      tag('album_artist_sort', () =>
        i18nT('settings.library.processing.tags.albumArtistSort', {
          defaultValue: 'Album Artist Sort Order',
        }),
      ),
      tag('artists', () =>
        i18nT('settings.library.processing.tags.artists', { defaultValue: 'Artists' }),
      ),
      tag('label', () =>
        i18nT('settings.library.processing.tags.recordLabel', { defaultValue: 'Record Label' }),
      ),
      tag('release_status', () =>
        i18nT('settings.library.processing.tags.releaseStatus', {
          defaultValue: 'Release Status',
        }),
      ),
      tag('release_country', () =>
        i18nT('settings.library.processing.tags.releaseCountry', {
          defaultValue: 'Release Country',
        }),
      ),
      tag('barcode', () =>
        i18nT('settings.library.processing.tags.barcode', { defaultValue: 'Barcode' }),
      ),
      tag('media', () =>
        i18nT('settings.library.processing.tags.media', { defaultValue: 'Media' }),
      ),
      tag('total_discs', () =>
        i18nT('settings.library.processing.tags.totalDiscs', { defaultValue: 'Total Discs' }),
      ),
      tag('catalog_number', () =>
        i18nT('settings.library.processing.tags.catalogNumber', {
          defaultValue: 'Catalog Number',
        }),
      ),
      tag('script', () =>
        i18nT('settings.library.processing.tags.script', { defaultValue: 'Script' }),
      ),
      ['asin', 'ASIN'],
      ['isrc', 'ISRC'],
      tag('genres', () =>
        i18nT('settings.library.processing.tags.genres', { defaultValue: 'Genres' }),
      ),
    ],
  },
  {
    service: 'deezer',
    name: 'Deezer',
    icon: 'deezer.png',
    tags: [
      tag('track_id', () =>
        i18nT('settings.library.processing.tags.trackId', { defaultValue: 'Track ID' }),
      ),
      tag('artist_id', () =>
        i18nT('settings.library.processing.tags.artistId', { defaultValue: 'Artist ID' }),
      ),
      ['bpm', 'BPM'],
      ['isrc', 'ISRC'],
    ],
  },
  {
    service: 'audiodb',
    name: 'AudioDB',
    icon: 'audiodb.png',
    tags: [
      tag('track_id', () =>
        i18nT('settings.library.processing.tags.trackId', { defaultValue: 'Track ID' }),
      ),
      tag('mood', () => i18nT('settings.library.processing.tags.mood', { defaultValue: 'Mood' })),
      tag('style', () =>
        i18nT('settings.library.processing.tags.style', { defaultValue: 'Style' }),
      ),
      tag('genre', () =>
        i18nT('settings.library.processing.tags.genre', { defaultValue: 'Genre' }),
      ),
    ],
  },
  {
    service: 'tidal',
    name: 'Tidal',
    icon: 'tidal.png',
    tags: [
      tag('track_id', () =>
        i18nT('settings.library.processing.tags.trackId', { defaultValue: 'Track ID' }),
      ),
      tag('artist_id', () =>
        i18nT('settings.library.processing.tags.artistId', { defaultValue: 'Artist ID' }),
      ),
      ['isrc', 'ISRC'],
      tag('copyright', () =>
        i18nT('settings.library.processing.tags.copyright', { defaultValue: 'Copyright' }),
      ),
      ['bpm', 'BPM'],
    ],
  },
  {
    service: 'qobuz',
    name: 'Qobuz',
    icon: 'qobuz.svg',
    tags: [
      tag('track_id', () =>
        i18nT('settings.library.processing.tags.trackId', { defaultValue: 'Track ID' }),
      ),
      tag('artist_id', () =>
        i18nT('settings.library.processing.tags.artistId', { defaultValue: 'Artist ID' }),
      ),
      ['isrc', 'ISRC'],
      tag('copyright', () =>
        i18nT('settings.library.processing.tags.copyright', { defaultValue: 'Copyright' }),
      ),
      tag('label', () =>
        i18nT('settings.library.processing.tags.label', { defaultValue: 'Label' }),
      ),
    ],
  },
  {
    service: 'lastfm',
    name: 'Last.fm',
    icon: 'lastfm.png',
    tags: [
      tag('genres', () =>
        i18nT('settings.library.processing.tags.genres', { defaultValue: 'Genres' }),
      ),
      ['url', 'URL'],
    ],
  },
  {
    service: 'genius',
    name: 'Genius',
    icon: 'genius.png',
    tags: [
      tag('track_id', () =>
        i18nT('settings.library.processing.tags.trackId', { defaultValue: 'Track ID' }),
      ),
      ['url', 'URL'],
    ],
  },
  {
    service: 'hifi',
    name: 'HiFi',
    tags: [
      tag('track_id', () =>
        i18nT('settings.library.processing.tags.trackId', { defaultValue: 'Track ID' }),
      ),
      tag('artist_id', () =>
        i18nT('settings.library.processing.tags.artistId', { defaultValue: 'Artist ID' }),
      ),
      ['isrc', 'ISRC'],
      ['bpm', 'BPM'],
      tag('copyright', () =>
        i18nT('settings.library.processing.tags.copyright', { defaultValue: 'Copyright' }),
      ),
    ],
  },
  {
    service: 'beatport',
    name: 'Beatport',
    tags: [
      ['bpm', 'BPM'],
      tag('key', () => i18nT('settings.library.processing.tags.key', { defaultValue: 'Key' })),
      tag('label', () =>
        i18nT('settings.library.processing.tags.label', { defaultValue: 'Label' }),
      ),
      tag('catalog_number', () =>
        i18nT('settings.library.processing.tags.catalogNumberLower', {
          defaultValue: 'Catalog number',
        }),
      ),
      tag('genre_merge', () =>
        i18nT('settings.library.processing.tags.genre', { defaultValue: 'Genre' }),
      ),
      tag('track_id', () =>
        i18nT('settings.library.processing.tags.trackId', { defaultValue: 'Track ID' }),
      ),
    ],
  },
];

const GENERAL_TAGS: Tag[] = [
  tag('quality_tag', () =>
    i18nT('settings.library.processing.tags.quality', { defaultValue: 'Quality' }),
  ),
  tag('genre_merge', () =>
    i18nT('settings.library.processing.tags.genreMerging', { defaultValue: 'Genre merging' }),
  ),
];

/** a service's row: its switch (every tag at once), how many are on, and
 *  its tags as chips under it */
function ServiceTags({
  store,
  group,
}: {
  store: SettingsStore;
  group: (typeof TAG_GROUPS)[number] | { service: null; name: string; tags: Tag[]; icon?: string };
}) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const [open, setOpen] = useState(false);
  const chipsId = useId();
  const section = group.service ?? 'metadata_enhancement';
  const path = (key: string) => `${section}.tags.${key}`;
  const master = group.service
    ? loads
      ? ((settings[group.service] || {}) as Section_).embed_tags !== false
      : true
    : true;
  const on = group.tags
    .filter(([key]) => (loads ? tagOn(settings, path(key)) : true))
    .map(([key]) => key);
  const mb = (settings.musicbrainz || {}) as Section_;
  const beatport = (settings.beatport || {}) as Section_;
  const words = !master
    ? t('settings.library.processing.serviceTags.offNone', {
        count: group.tags.length,
        defaultValue: 'Off: none of its {{count}} tags are written',
      })
    : t('settings.library.processing.serviceTags.written', {
        count: group.tags.length,
        on: on.length,
        total: group.tags.length,
        defaultValue: '{{on}} of {{total}} tags written',
      });
  return (
    <>
      <Row
        label={group.name}
        htmlFor={group.service ? `embed-${group.service}` : undefined}
        help={
          group.service
            ? words
            : t('settings.library.processing.serviceTags.generalHelp', {
                defaultValue:
                  'Audio quality (like FLAC, MP3-320), and genres merged from Spotify and the switched-on sources.',
              })
        }
        mark={
          <Mark
            src={group.icon ? `/static/img/brands/${group.icon}` : null}
            icon={group.service ? 'wave' : 'sliders'}
            size="sm"
          />
        }
      >
        <Btn
          kind="ghost"
          small
          aria-expanded={open}
          aria-controls={chipsId}
          data-tags-toggle={group.service ?? 'general'}
          onClick={() => setOpen((o) => !o)}
        >
          {open
            ? t('settings.library.processing.serviceTags.hideTags', { defaultValue: 'Hide tags' })
            : t('settings.library.processing.serviceTags.countTags', {
                count: group.tags.length,
                defaultValue: '{{count}} tags',
              })}
        </Btn>
        {group.service ? (
          <Switch
            id={`embed-${group.service}`}
            aria-label={t('settings.library.processing.serviceTags.writeAria', {
              defaultValue: 'Write {{name}} tags',
              name: group.name,
            })}
            checked={master}
            onChange={(event) => store.set(group.service!, 'embed_tags', event.target.checked)}
          />
        ) : null}
      </Row>
      <div className={s.tagChips} id={chipsId} hidden={!open} data-tag-group={section}>
        {group.service === 'beatport' ? (
          <p className={s.tagNote}>
            {t('settings.library.processing.serviceTags.beatportNote', {
              defaultValue:
                'Found by ISRC, only the exact recording. Free for tracks that came from a Beatport chart; other electronic tracks are looked up on Beatport.',
            })}
          </p>
        ) : null}
        <CheckChips
          label={t('settings.library.processing.serviceTags.chipsLabel', {
            defaultValue: '{{name}} tags',
            name: group.name,
          })}
          options={group.tags.map(([value, label]) => ({ value, label }))}
          value={on}
          disabled={!master}
          inputAttrs={(key) => ({ 'data-config': path(key) })}
          onToggle={(key, value) => store.set(section, `tags.${key}`, value)}
        />
        {group.service === 'beatport' ? (
          <label className={s.tagExtra}>
            <Switch
              id="beatport-search-all"
              checked={beatport.search_all_tracks === true}
              disabled={!master}
              onChange={(event) => store.set('beatport', 'search_all_tracks', event.target.checked)}
            />
            <span>
              {t('settings.library.processing.serviceTags.searchAllLabel', {
                defaultValue: 'Look up every track, not just electronic ones',
              })}
              <small>
                {t('settings.library.processing.serviceTags.searchAllHint', {
                  defaultValue: 'Slower: one Beatport request per track.',
                })}
              </small>
            </span>
          </label>
        ) : null}
      </div>
      {group.service === 'musicbrainz' ? (
        <Row
          sub
          label={t('settings.library.processing.serviceTags.originalDateLabel', {
            defaultValue: 'Use original release date for DATE',
          })}
          htmlFor="mb-use-original-date-for-date"
          help={t('settings.library.processing.serviceTags.originalDateHelp', {
            defaultValue:
              "The release group's first release date goes in DATE, not the downloaded edition's (a 2016 reissue of a 2010 album gets 2010).",
          })}
          more={t('settings.library.processing.serviceTags.originalDateMore', {
            defaultValue:
              'Beets-style. The original date is kept in ORIGINALDATE either way, and a more precise date in the same year is never replaced by a vaguer one.',
          })}
        >
          <Switch
            id="mb-use-original-date-for-date"
            checked={mb.use_original_date_for_date === true}
            onChange={(event) =>
              store.set('musicbrainz', 'use_original_date_for_date', event.target.checked)
            }
          />
        </Row>
      ) : null}
    </>
  );
}

/** Phase 10: preferred script / language for artist & album names */
export const PREFERRED_SCRIPT_OPTIONS = [
  {
    value: 'original',
    get label() {
      return i18nT('settings.library.processing.script.original', {
        defaultValue: 'Original script',
      });
    },
  },
  {
    value: 'english',
    get label() {
      return i18nT('settings.library.processing.script.english', { defaultValue: 'English' });
    },
  },
  {
    value: 'romanised',
    get label() {
      return i18nT('settings.library.processing.script.romanised', {
        defaultValue: 'Romanised (Latin)',
      });
    },
  },
] as const;

export function preferredScript(raw: unknown): string {
  const value = typeof raw === 'string' ? raw.trim().toLowerCase() : '';
  return PREFERRED_SCRIPT_OPTIONS.some((o) => o.value === value) ? value : 'original';
}

/** "Fill empty tags automatically" (core/library2/tag_fill.py). unset is
 *  Fill empty tags only: the import already fills blanks the same way */
export const FILL_EMPTY_TAGS_OPTIONS = [
  {
    value: 'fill',
    get label() {
      return i18nT('settings.library.processing.fill.optionFill', {
        defaultValue: 'Fill empty tags only',
      });
    },
  },
  {
    value: 'update',
    get label() {
      return i18nT('settings.library.processing.fill.optionUpdate', {
        defaultValue: 'Fill and update',
      });
    },
  },
  {
    value: 'off',
    get label() {
      return i18nT('settings.library.processing.fill.optionOff', { defaultValue: 'Off' });
    },
  },
] as const;

export function fillEmptyTags(raw: unknown): string {
  const value = typeof raw === 'string' ? raw.trim().toLowerCase() : '';
  return FILL_EMPTY_TAGS_OPTIONS.some((o) => o.value === value) ? value : 'fill';
}

/** the lyrics model setting: '' is automatic (the subtitle model) */
export function whisperLyricsModel(raw: unknown): string {
  return typeof raw === 'string' ? raw.trim().toLowerCase() : '';
}

/** automatic, then the models on disk; a saved model that is no longer on
 *  disk stays listed so the select shows what is really saved */
export function whisperLyricsModelOptions(installed: string[], saved: string) {
  const names = [...installed];
  if (saved && !names.includes(saved)) names.push(saved);
  return [
    {
      value: '',
      label: i18nT('settings.library.processing.whisper.modelAutomatic', {
        defaultValue: 'Automatic (the subtitle model)',
      }),
    },
    ...names.map((n) => ({
      value: n,
      label: installed.includes(n)
        ? n
        : i18nT('settings.library.processing.whisper.modelNotDownloaded', {
            defaultValue: '{{name}} (not downloaded)',
            name: n,
          }),
    })),
  ];
}

export const WHISPER_LYRICS_LANGUAGES = [
  {
    value: '',
    get label() {
      return i18nT('settings.library.processing.whisper.langDetect', {
        defaultValue: 'Detect for each song',
      });
    },
  },
  {
    value: 'en',
    get label() {
      return i18nT('settings.library.processing.whisper.langEn', { defaultValue: 'English' });
    },
  },
  {
    value: 'es',
    get label() {
      return i18nT('settings.library.processing.whisper.langEs', { defaultValue: 'Spanish' });
    },
  },
  {
    value: 'fr',
    get label() {
      return i18nT('settings.library.processing.whisper.langFr', { defaultValue: 'French' });
    },
  },
  {
    value: 'it',
    get label() {
      return i18nT('settings.library.processing.whisper.langIt', { defaultValue: 'Italian' });
    },
  },
  {
    value: 'de',
    get label() {
      return i18nT('settings.library.processing.whisper.langDe', { defaultValue: 'German' });
    },
  },
  {
    value: 'pt',
    get label() {
      return i18nT('settings.library.processing.whisper.langPt', { defaultValue: 'Portuguese' });
    },
  },
  {
    value: 'nl',
    get label() {
      return i18nT('settings.library.processing.whisper.langNl', { defaultValue: 'Dutch' });
    },
  },
  {
    value: 'sv',
    get label() {
      return i18nT('settings.library.processing.whisper.langSv', { defaultValue: 'Swedish' });
    },
  },
  {
    value: 'pl',
    get label() {
      return i18nT('settings.library.processing.whisper.langPl', { defaultValue: 'Polish' });
    },
  },
  {
    value: 'ru',
    get label() {
      return i18nT('settings.library.processing.whisper.langRu', { defaultValue: 'Russian' });
    },
  },
  {
    value: 'tr',
    get label() {
      return i18nT('settings.library.processing.whisper.langTr', { defaultValue: 'Turkish' });
    },
  },
  {
    value: 'ja',
    get label() {
      return i18nT('settings.library.processing.whisper.langJa', { defaultValue: 'Japanese' });
    },
  },
  {
    value: 'ko',
    get label() {
      return i18nT('settings.library.processing.whisper.langKo', { defaultValue: 'Korean' });
    },
  },
  {
    value: 'zh',
    get label() {
      return i18nT('settings.library.processing.whisper.langZh', { defaultValue: 'Chinese' });
    },
  },
  {
    value: 'hi',
    get label() {
      return i18nT('settings.library.processing.whisper.langHi', { defaultValue: 'Hindi' });
    },
  },
  {
    value: 'ar',
    get label() {
      return i18nT('settings.library.processing.whisper.langAr', { defaultValue: 'Arabic' });
    },
  },
] as const;

export function whisperLyricsLanguage(raw: unknown): string {
  return typeof raw === 'string' ? raw.trim().toLowerCase() : '';
}

/** the list, plus a saved code it doesn't have (so the select shows what
 *  the server really uses) */
export function whisperLyricsLanguageOptions(saved: string) {
  const list: { value: string; label: string }[] = WHISPER_LYRICS_LANGUAGES.map((o) => ({
    value: o.value,
    label: o.label,
  }));
  if (saved && !list.some((o) => o.value === saved)) list.push({ value: saved, label: saved });
  return list;
}

export function MusicTags({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const meta = (settings.metadata_enhancement || {}) as Section_;
  const post = (settings.post_processing || {}) as Section_;
  const loudness = (settings.loudness || {}) as Section_;
  const lyricsAi = (settings.lyrics_ai || {}) as Section_;
  const lyricsAiEnabled = loads ? lyricsAi.enabled === true : false;
  const lyricsSrcCfg = normalizeLyricsSources(meta.lyrics_sources);
  const aiBaseUrl = useLoadedDraft(
    store,
    text(lyricsAi.base_url || 'http://localhost:11434/v1'),
    (val) => store.set('lyrics_ai', 'base_url', val.trim()),
  );
  const aiModel = useLoadedDraft(store, text(lyricsAi.model || 'llama3.2'), (val) =>
    store.set('lyrics_ai', 'model', val.trim()),
  );
  const [whisperStatus, setWhisperStatus] = useState<{
    available: boolean;
    active_model?: string | null;
    reason?: string;
    installed_models?: string[];
  } | null>(null);
  useEffect(() => {
    if (!loads) return;
    let live = true;
    void (async () => {
      try {
        const res = await fetch('/api/library/v2/lyrics/whisper/status');
        if (!res.ok) return;
        const data = (await res.json()) as {
          available?: boolean;
          active_model?: string | null;
          reason?: string;
          installed_models?: unknown;
        };
        if (live && typeof data.available === 'boolean') {
          setWhisperStatus({
            available: data.available,
            active_model: data.active_model ?? null,
            reason: typeof data.reason === 'string' ? data.reason : undefined,
            installed_models: Array.isArray(data.installed_models)
              ? data.installed_models.filter((m): m is string => typeof m === 'string')
              : [],
          });
        }
      } catch {
        // leave status null when offline or mocked without this endpoint
      }
    })();
    return () => {
      live = false;
    };
  }, [loads]);
  // before a load the markup's own defaults show (most switches on)
  const enabled = loads ? meta.enabled !== false : true;
  const whisperEnabled = loads ? meta.whisper_lyrics_enabled === true : false;
  const duration = useLoadedDraft(store, text(post.duration_tolerance_seconds ?? 0), (raw) =>
    store.set('post_processing', 'duration_tolerance_seconds', parseFloat(raw) || 0),
  );
  const setMeta = (key: string) => (value: unknown) =>
    store.set('metadata_enhancement', key, value);
  const art = !!(loads
    ? meta.embed_album_art !== false || meta.cover_art_download !== false
    : true);
  const whisperModelName =
    whisperStatus?.active_model ||
    t('settings.library.processing.tagsPage.whisperModelInstalled', {
      defaultValue: 'installed',
    });
  const whisperMoreReason = (
    whisperStatus?.reason ||
    t('settings.library.processing.tagsPage.whisperMoreReasonDefault', {
      defaultValue: 'install faster-whisper and a model',
    })
  ).replace(/\.+$/, '');
  const whisperWarnReason = (
    whisperStatus?.reason ||
    t('settings.library.processing.tagsPage.whisperWarnReasonDefault', {
      defaultValue: 'get a model in Library > Subtitles',
    })
  ).replace(/\.+$/, '');
  return (
    <>
      <Card>
        <Row
          label={t('settings.library.processing.tagsPage.enableLabel', {
            defaultValue: 'Enable post-processing on downloaded files',
          })}
          htmlFor="metadata-enabled"
          help={t('settings.library.processing.tagsPage.enableHelp', {
            defaultValue:
              'Off skips all metadata, artwork and lyrics processing: files are kept as they arrive.',
          })}
          warn={
            loads && !enabled
              ? t('settings.library.processing.tagsPage.enableWarn', {
                  defaultValue: 'Post-processing is off: downloads get no tags, artwork or lyrics.',
                })
              : undefined
          }
        >
          <Switch
            id="metadata-enabled"
            checked={enabled}
            onChange={(event) => setMeta('enabled')(event.target.checked)}
          />
        </Row>
      </Card>

      <div id="post-processing-options" hidden={!enabled}>
        <SectionLabel
          title={t('settings.library.processing.tagsPage.coreTitle', {
            defaultValue: 'Core features',
          })}
          hint={t('settings.library.processing.tagsPage.coreHint', {
            defaultValue: 'What every download gets',
          })}
        />
        <Card>
          <Row
            label={t('settings.library.processing.tagsPage.embedArt', {
              defaultValue: 'Embed album art into file',
            })}
            htmlFor="embed-album-art"
          >
            <Switch
              id="embed-album-art"
              checked={loads ? meta.embed_album_art !== false : true}
              onChange={(event) => setMeta('embed_album_art')(event.target.checked)}
            />
          </Row>
          <Row
            label={t('settings.library.processing.tagsPage.coverDownload', {
              defaultValue: 'Download cover.jpg to album folder',
            })}
            htmlFor="cover-art-download"
          >
            <Switch
              id="cover-art-download"
              checked={loads ? meta.cover_art_download !== false : true}
              onChange={(event) => setMeta('cover_art_download')(event.target.checked)}
            />
          </Row>
          <Row
            label={t('settings.library.processing.tagsPage.caaArt', {
              defaultValue: 'Use MusicBrainz Cover Art Archive for album art',
            })}
            htmlFor="prefer-caa-art"
            off={art && Array.isArray(meta.album_art_order) && meta.album_art_order.length > 0}
            help={t('settings.library.processing.tagsPage.caaArtHelp', {
              defaultValue:
                'Higher resolution, but quality may vary. Off uses Spotify, iTunes or Deezer art (a steady 640x640).',
            })}
            more={t('settings.library.processing.tagsPage.caaArtMore', {
              defaultValue:
                'Ignored when the album art sources below have any switched on: add Cover Art Archive to that list instead.',
            })}
          >
            <Switch
              id="prefer-caa-art"
              checked={meta.prefer_caa_art === true}
              onChange={(event) => setMeta('prefer_caa_art')(event.target.checked)}
            />
          </Row>
          <Row
            stack
            label={t('settings.library.processing.tagsPage.albumArtSources', {
              defaultValue: 'Preferred album art sources',
            })}
            help={t('settings.library.processing.tagsPage.albumArtHelp', {
              defaultValue:
                'The first source that has a cover wins; a miss falls through to the next. None switched on keeps how it works today.',
            })}
            more={t('settings.library.processing.tagsPage.albumArtMore', {
              defaultValue:
                "Only sources you're connected to are listed. When none matches, the download's own art is kept.",
            })}
          >
            <ArtSources store={store} kind="album" />
          </Row>
          <Row
            stack
            label={t('settings.library.processing.tagsPage.artistPicSources', {
              defaultValue: 'Preferred artist picture sources',
            })}
            help={t('settings.library.processing.tagsPage.artistPicHelp', {
              defaultValue:
                'A source higher in the list replaces a picture from a lower one. None switched on keeps the first picture found.',
            })}
            more={t('settings.library.processing.tagsPage.artistPicMore', {
              defaultValue:
                'New artists follow it right away. The ones you already have follow over the next days, up to 100 a day from Spotify and 500 from every other source. A picture you picked yourself always stays.',
            })}
          >
            <ArtSources store={store} kind="artist" />
          </Row>
          <Row
            label={t('settings.library.processing.tagsPage.singleToAlbum', {
              defaultValue: 'Match singles to their parent album',
            })}
            htmlFor="single-to-album-enabled"
            help={t('settings.library.processing.tagsPage.singleToAlbumHelp', {
              defaultValue:
                'A track matched to a single is tagged as the album that holds it, so every song of an album gets the same cover.',
            })}
            more={t('settings.library.processing.tagsPage.singleToAlbumMore', {
              defaultValue: 'Off by default: it adds a metadata lookup per single-matched track.',
            })}
          >
            <Switch
              id="single-to-album-enabled"
              checked={meta.single_to_album === true}
              onChange={(event) => setMeta('single_to_album')(event.target.checked)}
            />
          </Row>
          <Row
            label={t('settings.library.processing.tagsPage.lrclibLabel', {
              defaultValue: 'Generate .lrc lyrics files (LRClib)',
            })}
            htmlFor="lrclib-enabled"
          >
            <Switch
              id="lrclib-enabled"
              checked={loads ? meta.lrclib_enabled !== false : true}
              onChange={(event) => setMeta('lrclib_enabled')(event.target.checked)}
            />
          </Row>
          <Row
            label={t('settings.library.processing.tagsPage.cachePlayerLabel', {
              defaultValue: 'Save lyrics the player finds beside library songs',
            })}
            htmlFor="lrclib-cache-player"
            help={t('settings.library.processing.tagsPage.cachePlayerHelp', {
              defaultValue:
                'When the player finds lyrics online for a library song, it saves them next to the file as .lrc (and .elrc for word-by-word) or .txt. Existing files are never overwritten.',
            })}
          >
            <Switch
              id="lrclib-cache-player"
              checked={loads ? meta.lrclib_cache_player !== false : true}
              onChange={(event) => setMeta('lrclib_cache_player')(event.target.checked)}
            />
          </Row>
          <Row
            stack
            label={t('settings.library.processing.tagsPage.onlineLyricsLabel', {
              defaultValue: 'Online lyrics sources',
            })}
            help={t('settings.library.processing.tagsPage.onlineLyricsHelp', {
              defaultValue:
                'Local .elrc/.lrc files and embedded tags always come first. Only LRCLIB is on by default; extra word-sync services are opt-in. Each enabled source receives song title, artist, album, duration, and ISRC when a song has no local lyrics. Whisper stays the last resort.',
            })}
          >
            <LyricsSources store={store} />
          </Row>
          <Row
            label={t('settings.library.processing.tagsPage.preferWordSync', {
              defaultValue: 'Prefer word-by-word synced lyrics',
            })}
            htmlFor="lyrics-prefer-word-sync"
            help={t('settings.library.processing.tagsPage.preferWordSyncHelp', {
              defaultValue:
                'When an earlier source only has line-synced lyrics, also check word-sync providers for karaoke highlighting.',
            })}
          >
            <Switch
              id="lyrics-prefer-word-sync"
              checked={lyricsSrcCfg.prefer_word_synced}
              onChange={(event) =>
                setMeta('lyrics_sources')({
                  ...lyricsSrcCfg,
                  prefer_word_synced: event.target.checked,
                })
              }
            />
          </Row>
          <Row
            label={t('settings.library.processing.tagsPage.aiLabel', {
              defaultValue: 'AI lyrics translation',
            })}
            htmlFor="lyrics-ai-enabled"
            help={t('settings.library.processing.tagsPage.aiHelp', {
              defaultValue:
                'Translate lyrics on demand using any OpenAI-compatible endpoint (including local Ollama) and cache the result per track and language.',
            })}
          >
            <Switch
              id="lyrics-ai-enabled"
              checked={lyricsAiEnabled}
              onChange={(event) => store.set('lyrics_ai', 'enabled', event.target.checked)}
            />
          </Row>
          {lyricsAiEnabled && (
            <>
              <Row
                field
                label={t('settings.library.processing.tagsPage.aiBaseUrlLabel', {
                  defaultValue: 'OpenAI-compatible endpoint URL',
                })}
                htmlFor="lyrics-ai-base-url"
                help={t('settings.library.processing.tagsPage.aiBaseUrlHelp', {
                  defaultValue:
                    'Defaults to local Ollama (http://localhost:11434/v1). Also works with OpenAI, OpenRouter, or LM Studio.',
                })}
              >
                <TextField
                  id="lyrics-ai-base-url"
                  wide
                  mono
                  value={aiBaseUrl.value}
                  placeholder="http://localhost:11434/v1"
                  onChange={(event) => aiBaseUrl.onChange(event.target.value)}
                />
              </Row>
              <Row
                field
                label={t('settings.library.processing.tagsPage.aiKeyLabel', {
                  defaultValue: 'API key (optional for local Ollama)',
                })}
                htmlFor="lyrics-ai-api-key"
                help={t('settings.library.processing.tagsPage.aiKeyHelp', {
                  defaultValue: 'Stored encrypted. Leave blank when using a local Ollama server.',
                })}
              >
                <SecretField
                  id="lyrics-ai-api-key"
                  value={text(lyricsAi.api_key)}
                  placeholder="sk-..."
                  onChange={(val) => store.set('lyrics_ai', 'api_key', val)}
                />
              </Row>
              <Row
                field
                label={t('settings.library.processing.tagsPage.aiModelLabel', {
                  defaultValue: 'Model name',
                })}
                htmlFor="lyrics-ai-model"
                help={t('settings.library.processing.tagsPage.aiModelHelp', {
                  defaultValue:
                    'Model sent to /chat/completions (for example llama3.2, qwen2.5, or gpt-4o-mini).',
                })}
              >
                <TextField
                  id="lyrics-ai-model"
                  mono
                  value={aiModel.value}
                  placeholder="llama3.2"
                  onChange={(event) => aiModel.onChange(event.target.value)}
                />
              </Row>
              <Row
                field
                label={t('settings.library.processing.tagsPage.aiLanguageLabel', {
                  defaultValue: 'Target language',
                })}
                htmlFor="lyrics-ai-language"
                help={t('settings.library.processing.tagsPage.aiLanguageHelp', {
                  defaultValue: 'Language used when you click Translate in the player.',
                })}
              >
                <Select
                  id="lyrics-ai-language"
                  value={text(lyricsAi.target_language || 'en')}
                  options={AI_TARGET_LANGUAGES}
                  onChange={(event) =>
                    store.set('lyrics_ai', 'target_language', event.target.value)
                  }
                />
              </Row>
            </>
          )}
          <Row
            label={t('settings.library.processing.tagsPage.whisperLabel', {
              defaultValue: 'Generate synced lyrics locally with Whisper',
            })}
            htmlFor="whisper-lyrics-enabled"
            help={t('settings.library.processing.tagsPage.whisperHelp', {
              defaultValue:
                'When LRClib has no lyrics for a song, transcribe the audio locally with faster-whisper into a synced .lrc file and embed it.',
            })}
            more={
              whisperStatus
                ? whisperStatus.available
                  ? t('settings.library.processing.tagsPage.whisperMoreReady', {
                      defaultValue:
                        'Whisper ready (model: {{model}}). Uses the models in Library > Subtitles.',
                      model: whisperModelName,
                    })
                  : t('settings.library.processing.tagsPage.whisperMoreNotReady', {
                      defaultValue:
                        'Whisper is not ready yet: {{reason}}. Get a model in Library > Subtitles.',
                      reason: whisperMoreReason,
                    })
                : t('settings.library.processing.tagsPage.whisperMoreDefault', {
                    defaultValue:
                      'Uses the local Whisper engine and the models in Library > Subtitles. Off by default because local transcription uses the CPU or GPU.',
                  })
            }
            warn={
              whisperEnabled && whisperStatus && !whisperStatus.available
                ? t('settings.library.processing.tagsPage.whisperWarn', {
                    defaultValue: 'Whisper is enabled, but not ready: {{reason}}.',
                    reason: whisperWarnReason,
                  })
                : undefined
            }
          >
            <Switch
              id="whisper-lyrics-enabled"
              checked={whisperEnabled}
              onChange={(event) => setMeta('whisper_lyrics_enabled')(event.target.checked)}
            />
          </Row>
          {whisperEnabled && (
            <>
              <Row
                field
                label={t('settings.library.processing.tagsPage.whisperModelLabel', {
                  defaultValue: 'Whisper model for lyrics',
                })}
                htmlFor="whisper-lyrics-model"
                help={t('settings.library.processing.tagsPage.whisperModelHelp', {
                  defaultValue:
                    'Which downloaded model writes song lyrics. Automatic uses the subtitle model.',
                })}
                more={t('settings.library.processing.tagsPage.whisperModelMore', {
                  defaultValue:
                    'Singing over a band is harder than speech. large-v3 hears the most words; the turbo and distil models are quicker but drop lines in songs. Download models in Library > Subtitles.',
                })}
              >
                <Select
                  id="whisper-lyrics-model"
                  value={whisperLyricsModel(meta.whisper_lyrics_model)}
                  options={whisperLyricsModelOptions(
                    whisperStatus?.installed_models ?? [],
                    whisperLyricsModel(meta.whisper_lyrics_model),
                  )}
                  onChange={(event) => setMeta('whisper_lyrics_model')(event.target.value)}
                />
              </Row>
              <Row
                field
                label={t('settings.library.processing.tagsPage.whisperLangLabel', {
                  defaultValue: 'Lyrics language',
                })}
                htmlFor="whisper-lyrics-language"
                help={t('settings.library.processing.tagsPage.whisperLangHelp', {
                  defaultValue:
                    "Detect works out each song's language. Pick one if most of your music is in it; Whisper guesses wrong more often on sung words than on speech.",
                })}
              >
                <Select
                  id="whisper-lyrics-language"
                  value={whisperLyricsLanguage(meta.whisper_lyrics_language)}
                  options={whisperLyricsLanguageOptions(
                    whisperLyricsLanguage(meta.whisper_lyrics_language),
                  )}
                  onChange={(event) => setMeta('whisper_lyrics_language')(event.target.value)}
                />
              </Row>
              <Row
                label={t('settings.library.processing.tagsPage.separateLabel', {
                  defaultValue: 'Separate the vocals first',
                })}
                htmlFor="whisper-lyrics-separate"
                help={t('settings.library.processing.tagsPage.separateHelp', {
                  defaultValue:
                    "Splits each song into vocals and music with Sample Studio's separator, then transcribes only the vocals. Whisper hears far more of the words over a band.",
                })}
                more={t('settings.library.processing.tagsPage.separateMore', {
                  defaultValue:
                    "Slower: about the song's own length on a server without a graphics card, and 1 to 1.5 GB of memory while it runs. The first use downloads the separation model. If the split fails, the whole song is transcribed as before.",
                })}
              >
                <Switch
                  id="whisper-lyrics-separate"
                  checked={meta.whisper_lyrics_separate === true}
                  onChange={(event) => setMeta('whisper_lyrics_separate')(event.target.checked)}
                />
              </Row>
              <Row
                label={t('settings.library.processing.tagsPage.vadLabel', {
                  defaultValue: 'Skip the quiet parts first',
                })}
                htmlFor="whisper-lyrics-vad"
                help={t('settings.library.processing.tagsPage.vadHelp', {
                  defaultValue:
                    'Runs a speech detector first and only transcribes what it hears as voice. Saves time on a server without a graphics card.',
                })}
                more={t('settings.library.processing.tagsPage.vadMore', {
                  defaultValue:
                    'Off by default: the detector was trained on talking and can miss singing over loud music, which leaves a song with only a line or two.',
                })}
              >
                <Switch
                  id="whisper-lyrics-vad"
                  checked={meta.whisper_lyrics_vad === true}
                  onChange={(event) => setMeta('whisper_lyrics_vad')(event.target.checked)}
                />
              </Row>
            </>
          )}
          <Row
            label={t('settings.library.processing.tagsPage.replayGainLabel', {
              defaultValue: 'Write ReplayGain tags',
            })}
            htmlFor="replaygain-enabled"
            help={t('settings.library.processing.tagsPage.replayGainHelp', {
              defaultValue:
                'Writes ReplayGain track gain and peak tags into your files. Needs ffmpeg. Songs the background loudness check measures get their tags written too, and so does Write Tags.',
            })}
            more={t('settings.library.processing.tagsPage.replayGainMore', {
              defaultValue:
                'Turning it on later writes what the loudness check already measured, without measuring again. A file that already has ReplayGain keeps its own.',
            })}
          >
            <Switch
              id="replaygain-enabled"
              checked={post.replaygain_enabled === true}
              onChange={(event) =>
                store.set('post_processing', 'replaygain_enabled', event.target.checked)
              }
            />
          </Row>
          {/* #2553: tags without the few seconds per download. the background
              check measures new songs later, when Background work lets it */}
          <Row
            sub
            hidden={post.replaygain_enabled !== true}
            label={t('settings.library.processing.tagsPage.replayGainAtDownload', {
              defaultValue: 'Measure right after each download',
            })}
            htmlFor="replaygain-at-download"
            help={t('settings.library.processing.tagsPage.replayGainAtDownloadHelp', {
              defaultValue:
                'Adds a few seconds per track. Off: new songs are measured later by the background loudness check, and get their tags then.',
            })}
            more={t('settings.library.processing.tagsPage.replayGainAtDownloadMore', {
              defaultValue:
                'When the background check runs is set in Settings, System, Background work. Nights only keeps it to 1 to 7 am. The background check has to be on (Library, Loudness).',
            })}
          >
            <Switch
              id="replaygain-at-download"
              checked={post.replaygain_at_download !== false}
              onChange={(event) =>
                store.set('post_processing', 'replaygain_at_download', event.target.checked)
              }
            />
          </Row>
          <Row
            field
            label={t('settings.library.processing.tagsPage.durationLabel', {
              defaultValue: 'Duration tolerance',
            })}
            htmlFor="duration-tolerance-seconds"
            help={t('settings.library.processing.tagsPage.durationHelp', {
              defaultValue:
                "How far a file's length may drift from the expected length before it is quarantined. 0 is automatic.",
            })}
            more={
              <>
                <strong>
                  {t('settings.library.processing.tagsPage.durationMoreBold', {
                    defaultValue: '0, automatic',
                  })}
                </strong>
                {t('settings.library.processing.tagsPage.durationMoreText', {
                  defaultValue:
                    ': a file may run 3 seconds short (5 for tracks over 10 minutes) or 15 long. Raise it if tracks are quarantined for being a few seconds off (live recordings, other masterings, CD pregaps). A set value applies both ways, so anything under 15 also tightens the long side. At most 60.',
                })}
              </>
            }
          >
            <NumberField
              id="duration-tolerance-seconds"
              min="0"
              max="60"
              step="0.5"
              unit={t('settings.library.processing.tagsPage.unitSeconds', {
                defaultValue: 'seconds',
              })}
              value={loads ? duration.value : '0'}
              onChange={(event) => duration.onChange(event.target.value)}
            />
          </Row>
        </Card>

        <SectionLabel
          title={t('settings.library.processing.tagsPage.tagOptionsTitle', {
            defaultValue: 'Tag options',
          })}
          hint={t('settings.library.processing.tagsPage.tagOptionsHint', {
            defaultValue: 'How several artists and genres are written',
          })}
        />
        <Card>
          <MusicTagOptions store={store} />
          <Row
            field
            label={t('settings.library.processing.tagsPage.preferredScriptLabel', {
              defaultValue: 'Preferred script',
            })}
            htmlFor="preferred-script"
            help={t('settings.library.processing.tagsPage.preferredScriptHelp', {
              defaultValue:
                'Choose whether artist and release names stay in their original script or prefer English or romanised (Latin) aliases and MusicBrainz Pseudo-Releases.',
            })}
          >
            <Select
              id="preferred-script"
              value={loads ? preferredScript(meta.preferred_script) : 'original'}
              options={PREFERRED_SCRIPT_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
              onChange={(event) => setMeta('preferred_script')(event.target.value)}
            />
          </Row>
        </Card>

        <SectionLabel
          title={t('settings.library.processing.tagsPage.embeddingTitle', {
            defaultValue: 'Tag embedding',
          })}
          hint={t('settings.library.processing.tagsPage.embeddingHint', {
            defaultValue: "A service's switch writes all its tags or none; its tags pick which",
          })}
        />
        <Card>
          {TAG_GROUPS.map((group) => (
            <ServiceTags key={group.service} store={store} group={group} />
          ))}
          <ServiceTags
            store={store}
            group={{
              service: null,
              name: t('settings.library.processing.tagsPage.groupGeneral', {
                defaultValue: 'General',
              }),
              tags: GENERAL_TAGS,
            }}
          />
          <p className={s.cardFoot}>
            {t('settings.library.processing.tagsPage.supportedFormats', {
              defaultValue: 'Supported formats: MP3, FLAC, MP4/M4A, OGG.',
            })}
          </p>
        </Card>

        <SectionLabel
          title={t('settings.library.processing.tagsPage.libraryFilesTitle', {
            defaultValue: 'Library files',
          })}
          hint={t('settings.library.processing.tagsPage.libraryFilesHint', {
            defaultValue: 'Tags the library learns after a download',
          })}
        />
        <Card>
          <Row
            field
            label={t('settings.library.processing.tagsPage.fillLabel', {
              defaultValue: 'Fill empty tags automatically',
            })}
            htmlFor="fill-empty-tags"
            help={t('settings.library.processing.tagsPage.fillHelp', {
              defaultValue:
                'When the library learns something after a download (a genre, a year, a track total), SoulSync writes it into the tags the file left blank.',
            })}
            more={
              <>
                <strong>
                  {t('settings.library.processing.fill.optionFill', {
                    defaultValue: 'Fill empty tags only',
                  })}
                </strong>
                {t('settings.library.processing.tagsPage.fillMoreOnlyText', {
                  defaultValue: ' never replaces a tag the file has. ',
                })}
                <strong>
                  {t('settings.library.processing.fill.optionUpdate', {
                    defaultValue: 'Fill and update',
                  })}
                </strong>
                {t('settings.library.processing.tagsPage.fillMoreUpdateText', {
                  defaultValue:
                    ' also replaces tags that differ from the library, as applying a Library Re-tag finding does. Hand-tagged and locked albums, files still downloading or seeding, and read-only files are left alone. Every fill is listed on the Tools page under Filled Tags and can be undone. ',
                })}
                <strong>
                  {t('settings.library.processing.fill.optionOff', { defaultValue: 'Off' })}
                </strong>
                {t('settings.library.processing.tagsPage.fillMoreOffText', {
                  defaultValue: ' files them as Library Re-tag findings instead.',
                })}
              </>
            }
          >
            <Select
              id="fill-empty-tags"
              value={loads ? fillEmptyTags(meta.fill_empty_tags) : 'fill'}
              options={FILL_EMPTY_TAGS_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
              onChange={(event) => setMeta('fill_empty_tags')(event.target.value)}
            />
          </Row>
        </Card>
      </div>

      <SectionLabel
        title={t('settings.library.processing.tagsPage.loudnessTitle', {
          defaultValue: 'Loudness',
        })}
        hint={t('settings.library.processing.tagsPage.loudnessHint', {
          defaultValue: 'Levelling for songs that came without ReplayGain',
        })}
      />
      <Card>
        <Row
          label={t('settings.library.processing.tagsPage.loudnessLabel', {
            defaultValue: 'Measure loudness in the background',
          })}
          htmlFor="loudness-measure-missing"
          help={t('settings.library.processing.tagsPage.loudnessHelp', {
            defaultValue:
              'Songs with no ReplayGain are measured with ffmpeg, one at a time, so the player can level them. Songs that have ReplayGain are never measured.',
          })}
          more={t('settings.library.processing.tagsPage.loudnessMore', {
            defaultValue:
              'Off stops the measuring. What was already measured is kept, and still goes into the files when Write ReplayGain tags is on.',
          })}
        >
          <Switch
            id="loudness-measure-missing"
            checked={loads ? loudness.measure_missing !== false : true}
            onChange={(event) => store.set('loudness', 'measure_missing', event.target.checked)}
          />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.library.processing.tagsPage.genresTitle', {
          defaultValue: 'Genres',
        })}
        hint={t('settings.library.processing.tagsPage.genresHint', {
          defaultValue: 'Which genre tags are kept when music is tagged',
        })}
      />
      <GenresCard store={store} />

      <TagHealthCard enabled={loads > 0} />
      <ManagedLibraryPresetCard
        enabled={loads > 0}
        onApplied={async () => {
          try {
            const resp = await fetch('/api/settings');
            if (resp.ok) store.hydrate(await resp.json());
          } catch {
            // Non-fatal if offline or mocked.
          }
        }}
      />
    </>
  );
}

// ── Import and files > Music ──

/** the import matcher's default search source (#2203); '' is Any source */
export const IMPORT_SEARCH_SOURCE_OPTIONS = [
  {
    value: '',
    get label() {
      return i18nT('settings.library.processing.import.anySource', {
        defaultValue: 'Any source',
      });
    },
  },
  { value: 'musicbrainz', label: 'MusicBrainz' },
  { value: 'spotify', label: 'Spotify' },
  { value: 'deezer', label: 'Deezer' },
  { value: 'itunes', label: 'iTunes' },
  { value: 'discogs', label: 'Discogs' },
  { value: 'jiosaavn', label: 'JioSaavn' },
  { value: 'bandcamp', label: 'Bandcamp' },
] as const;

export function MusicImport({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const settings = useSettings(store);
  const loads = useLoads(store);
  const imp = (settings.import || {}) as Section_;
  return (
    <Card>
      <Row
        field
        id="import-default-search-source-group"
        label={t('settings.library.processing.import.defaultSearchSource', {
          defaultValue: 'Default search source',
        })}
        htmlFor="import-default-search-source"
        help={t('settings.library.processing.import.defaultSearchSourceHelp', {
          defaultValue:
            "The source the Import page searches when you identify or fix a match. Any source asks your primary metadata source first; a source that isn't connected falls back to Any source.",
        })}
      >
        <Select
          id="import-default-search-source"
          value={loads ? text(imp.default_search_source) : ''}
          onChange={(event) => store.set('import', 'default_search_source', event.target.value)}
          options={IMPORT_SEARCH_SOURCE_OPTIONS.map((o) => ({ value: o.value, label: o.label }))}
        />
      </Row>
      <Row
        label={t('settings.library.processing.import.folderArtistLabel', {
          defaultValue: 'Use the top Staging folder as the artist',
        })}
        htmlFor="import-folder-artist-override"
        help={t('settings.library.processing.import.folderArtistHelp', {
          defaultValue:
            'On by default. Files staged as Artist/Album/... take the top folder as the album artist, handy for mixtapes whose tags carry DJ names.',
        })}
        more={
          <>
            <strong>
              {t('settings.library.processing.import.folderArtistMoreBold', {
                defaultValue: 'Turn this off',
              })}
            </strong>
            {t('settings.library.processing.import.folderArtistMoreText', {
              defaultValue:
                " if you drop a mixed pile of songs under one folder: otherwise every file's artist is overwritten with that folder's name (the cause of the “soulsync” mass-mislabel). Off, the artist the metadata found is always kept. ",
            })}
            <code>Artist/Albums/Album/...</code>
            {t('settings.library.processing.import.folderArtistMoreWorks', {
              defaultValue: ' works too.',
            })}
          </>
        }
      >
        <Switch
          id="import-folder-artist-override"
          checked={loads ? imp.folder_artist_override !== false : false}
          onChange={(event) => store.set('import', 'folder_artist_override', event.target.checked)}
        />
      </Row>
      <Row
        label={t('settings.library.processing.import.permanentLabel', {
          defaultValue: 'Music library folder is my permanent library, never move files out',
        })}
        htmlFor="import-transfer-permanent"
        help={t('settings.library.processing.import.permanentHelp', {
          defaultValue:
            'On by default. Off if your music library folder is only a drop area, not your real library.',
        })}
        more={t('settings.library.processing.import.permanentMore', {
          defaultValue:
            "On, a Deep Scan never moves files out: one it doesn't recognize is added to the library where it sits. Off, a Deep Scan moves those files to the import folder to be matched and filed. Even with this off, a Deep Scan refuses to move files when the database looks badly out of step with the disk, so a library is never wiped (#904).",
        })}
      >
        <Switch
          id="import-transfer-permanent"
          checked={loads ? imp.transfer_is_permanent !== false : false}
          onChange={(event) => store.set('import', 'transfer_is_permanent', event.target.checked)}
        />
      </Row>
      <RedownloadDeleted store={store} />
    </Card>
  );
}
