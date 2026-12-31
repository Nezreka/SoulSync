import { humanizeType, parseServerTime } from '@/features/automations/format';
import { automationName } from '@/features/automations/names';
import { t as i18nT } from '@/i18n';

import { type Automation, type AutomationBlocks, BLOCK_CATEGORIES } from './-automations.types';

export { humanizeType, parseServerTime };

/** "just now" / "5m ago" / "3h ago" / "2d ago"; "Never" when unset. */
export function timeAgo(ts: string | null | undefined, now: number = Date.now()): string {
  if (!ts) return i18nT('automations.format.relative.never', { defaultValue: 'Never' });
  const d = (now - parseServerTime(ts)) / 1000;
  if (d < 60) return i18nT('automations.format.relative.justNow', { defaultValue: 'just now' });
  if (d < 3600)
    return i18nT('automations.format.relative.minutesAgo', {
      n: Math.floor(d / 60),
      defaultValue: '{{n}}m ago',
    });
  if (d < 86400)
    return i18nT('automations.format.relative.hoursAgo', {
      n: Math.floor(d / 3600),
      defaultValue: '{{n}}h ago',
    });
  return i18nT('automations.format.relative.daysAgo', {
    n: Math.floor(d / 86400),
    defaultValue: '{{n}}d ago',
  });
}

/**
 * "in 30s" / "in 5m" / "in 2h" / "in 3d"; "soon" once due, "" when unset.
 *
 * Seconds and minutes round UP and hours/days round to NEAREST — that asymmetry
 * is deliberate in the original: a countdown that reads "in 0m" while still
 * waiting looks broken, but "in 2h" for 1h50m does not.
 */
export function timeUntil(ts: string | null | undefined, now: number = Date.now()): string {
  if (!ts) return '';
  const d = (parseServerTime(ts) - now) / 1000;
  if (d <= 0) return i18nT('automations.format.relative.soon', { defaultValue: 'soon' });
  if (d < 60)
    return i18nT('automations.format.relative.inSeconds', {
      n: Math.ceil(d),
      defaultValue: 'in {{n}}s',
    });
  if (d < 3600)
    return i18nT('automations.format.relative.inMinutes', {
      n: Math.ceil(d / 60),
      defaultValue: 'in {{n}}m',
    });
  if (d < 86400)
    return i18nT('automations.format.relative.inHours', {
      n: Math.round(d / 3600),
      defaultValue: 'in {{n}}h',
    });
  return i18nT('automations.format.relative.inDays', {
    n: Math.round(d / 86400),
    defaultValue: 'in {{n}}d',
  });
}

/**
 * The compact "last run" summary on a card.
 *
 * Up to three scalar facts from last_result; full detail lives in the history
 * modal. `status` is skipped because the status dot already says it, and `_`
 * keys are internal. Zero numbers and the strings '' / '0' are dropped as
 * noise, and strings over 24 chars are too long to sit on one line.
 *
 * Truncation is done HERE at a fixed length rather than in CSS: the original
 * tried two CSS approaches and both failed differently, so the cut is
 * deterministic and layout-independent. Callers put `full` in the tooltip.
 */
export function lastResultFacts(lastResult: unknown): { shown: string; full: string } | null {
  // The vanilla check was `typeof === 'object'`, which lets an ARRAY through
  // and renders index-keyed nonsense ("0: foo · 1: bar"). Results are always
  // dicts, so this cannot trigger in practice; rejecting arrays is a
  // deliberate, strictly-safer deviation rather than an oversight.
  if (!lastResult || typeof lastResult !== 'object' || Array.isArray(lastResult)) return null;

  const facts = Object.entries(lastResult as Record<string, unknown>)
    .filter(
      ([k, v]) =>
        k !== 'status' &&
        !k.startsWith('_') &&
        ((typeof v === 'number' && v !== 0) ||
          // a flag ("full refresh: False") is the handler talking to itself
          (typeof v === 'string' &&
            v.length <= 24 &&
            v !== '' &&
            v !== '0' &&
            !/^(true|false)$/i.test(v))),
    )
    .slice(0, 3)
    .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${String(v).replace(/_/g, ' ')}`);

  if (!facts.length) return null;
  const full = facts.join(' · ');
  const shown = full.length > 64 ? `${full.slice(0, 61).trimEnd()}…` : full;
  return { shown, full };
}

/**
 * What the last run actually accomplished, in a sentence.
 *
 * `lastResultFacts` prints the handler's own dict keys — "tracks added: 4 ·
 * playlists: 2". Honest, but it is the internals leaking: those keys were
 * named for the code that sets them, not for the person reading the card.
 *
 * Only these action types get a sentence, and each one is built ONLY from
 * keys its handler verifiably returns (see the key list beside each entry;
 * `tests/test_automation_result_keys.py` fails if a handler stops returning
 * one). Everything else falls through to the generic facts — inventing a
 * sentence for a handler whose shape I had not read would be worse than the
 * raw keys, because it would read as authoritative.
 */
const num = (v: unknown): number => {
  // Several handlers stringify their counters ('refreshed': str(n)).
  const n = typeof v === 'number' ? v : Number.parseFloat(String(v ?? ''));
  return Number.isFinite(n) ? n : 0;
};

type Sentence = (r: Record<string, unknown>) => string | null;

/** ", 6.4 GB freed" from a byte count, or nothing. */
const freed = (bytes: unknown): string => {
  const n = num(bytes);
  if (n <= 0) return '';
  const gb = n / 1024 ** 3;
  return gb >= 1
    ? i18nT('automations.format.sentences.freed.gb', {
        size: gb.toFixed(1),
        defaultValue: ', {{size}} GB freed',
      })
    : i18nT('automations.format.sentences.freed.mb', {
        size: Math.max(1, Math.round(n / 1024 ** 2)),
        defaultValue: ', {{size}} MB freed',
      });
};

/** A video wishlist run: how many it looked for and how many it got. */
const videoWishlistRun = (r: Record<string, unknown>, what: 'movie' | 'episode'): string => {
  const searched = num(r.searched);
  const grabbed = num(r.grabbed);
  if (!searched) {
    return what === 'movie'
      ? i18nT('automations.format.sentences.video.wishlistNoMovies', {
          defaultValue: 'No movies ready to search',
        })
      : i18nT('automations.format.sentences.video.wishlistNoEpisodes', {
          defaultValue: 'No episodes ready to search',
        });
  }
  const searchedText =
    what === 'movie'
      ? i18nT('automations.format.sentences.video.wishlistSearchedMovies', {
          count: searched,
          formatted: searched.toLocaleString(),
          defaultValue_one: 'Searched {{formatted}} movie',
          defaultValue_other: 'Searched {{formatted}} movies',
        })
      : i18nT('automations.format.sentences.video.wishlistSearchedEpisodes', {
          count: searched,
          formatted: searched.toLocaleString(),
          defaultValue_one: 'Searched {{formatted}} episode',
          defaultValue_other: 'Searched {{formatted}} episodes',
        });
  const tail = grabbed
    ? i18nT('automations.format.sentences.common.grabbed', {
        n: grabbed,
        defaultValue: 'grabbed {{n}}',
      })
    : i18nT('automations.format.sentences.common.nothingGrabbed', {
        defaultValue: 'nothing grabbed',
      });
  return `${searchedText}, ${tail}`;
};

/** A watchlist scan: who it checked and what it put on the wishlist. */
const watchlistScan = (
  checked: number,
  noText: string,
  checkedText: string,
  added: number,
  addedText: string,
  upcoming: number,
): string => {
  if (!checked) return noText;
  const parts = [checkedText];
  parts.push(
    added
      ? addedText
      : i18nT('automations.format.sentences.common.nothingNew', { defaultValue: 'nothing new' }),
  );
  if (upcoming)
    parts.push(
      i18nT('automations.format.sentences.watchlist.upcoming', {
        n: upcoming,
        defaultValue: '{{n}} upcoming',
      }),
    );
  return parts.join(', ');
};

/** A read of the media server: what it found, or that nothing changed. */
const videoLibraryRead = (r: Record<string, unknown>): string => {
  const parts: string[] = [];
  const movies = num(r.movies);
  if (movies)
    parts.push(
      i18nT('automations.format.sentences.library.movies', {
        count: movies,
        formatted: movies.toLocaleString(),
        defaultValue_one: '{{formatted}} movie',
        defaultValue_other: '{{formatted}} movies',
      }),
    );
  const shows = num(r.shows);
  if (shows)
    parts.push(
      i18nT('automations.format.sentences.library.shows', {
        count: shows,
        formatted: shows.toLocaleString(),
        defaultValue_one: '{{formatted}} show',
        defaultValue_other: '{{formatted}} shows',
      }),
    );
  const episodes = num(r.episodes);
  if (episodes)
    parts.push(
      i18nT('automations.format.sentences.library.episodes', {
        count: episodes,
        formatted: episodes.toLocaleString(),
        defaultValue_one: '{{formatted}} episode',
        defaultValue_other: '{{formatted}} episodes',
      }),
    );
  // while an anime library is usable shows / episodes leave anime out
  const anime = num(r.anime);
  if (anime)
    parts.push(
      i18nT('automations.format.sentences.library.anime', {
        formatted: anime.toLocaleString(),
        defaultValue: '{{formatted}} anime',
      }),
    );
  const animeEpisodes = num(r.anime_episodes);
  if (animeEpisodes)
    parts.push(
      i18nT('automations.format.sentences.library.animeEpisodes', {
        count: animeEpisodes,
        formatted: animeEpisodes.toLocaleString(),
        defaultValue_one: '{{formatted}} anime episode',
        defaultValue_other: '{{formatted}} anime episodes',
      }),
    );
  return parts.length
    ? i18nT('automations.format.sentences.library.read', {
        list: parts.join(', '),
        defaultValue: 'Read {{list}}',
      })
    : i18nT('automations.format.sentences.library.nothingNew', {
        defaultValue: 'Nothing new on the server',
      });
};

const ACTION_SENTENCES: Record<string, Sentence> = {
  audiobook_scan_library: (r) => {
    if (typeof r.skipped === 'string') return r.skipped;
    const checked = num(r.checked);
    return i18nT('automations.format.sentences.audiobooks.scan', {
      count: checked,
      formatted: checked.toLocaleString(),
      added: num(r.adopted),
      updated: num(r.updated),
      removed: num(r.removed),
      defaultValue_one:
        'Scanned {{formatted}} book, added {{added}}, refreshed {{updated}}, removed {{removed}} missing',
      defaultValue_other:
        'Scanned {{formatted}} books, added {{added}}, refreshed {{updated}}, removed {{removed}} missing',
    });
  },
  // artists_scanned / new_tracks_found / tracks_added_to_wishlist
  scan_watchlist: (r) => {
    const artists = num(r.artists_scanned);
    const wishlisted = num(r.tracks_added_to_wishlist);
    const found = num(r.new_tracks_found);
    if (!artists && !wishlisted && !found) return null;
    const parts = [
      i18nT('automations.format.sentences.watchlist.checkedArtists', {
        count: artists,
        formatted: artists.toLocaleString(),
        defaultValue_one: 'Checked {{formatted}} artist',
        defaultValue_other: 'Checked {{formatted}} artists',
      }),
    ];
    if (wishlisted)
      parts.push(
        i18nT('automations.format.sentences.watchlist.wishlistedTracks', {
          count: wishlisted,
          formatted: wishlisted.toLocaleString(),
          defaultValue_one: 'wishlisted {{formatted}} track',
          defaultValue_other: 'wishlisted {{formatted}} tracks',
        }),
      );
    else if (found)
      parts.push(
        i18nT('automations.format.sentences.watchlist.foundNewTracks', {
          count: found,
          formatted: found.toLocaleString(),
          defaultValue_one: 'found {{formatted}} new track',
          defaultValue_other: 'found {{formatted}} new tracks',
        }),
      );
    else
      parts.push(
        i18nT('automations.format.sentences.common.nothingNew', {
          defaultValue: 'nothing new',
        }),
      );
    return parts.join(', ');
  },
  // podcasts_checked / episodes_queued / episodes_pruned
  scan_watchlist_podcasts: (r) => {
    const podcasts = num(r.podcasts_checked);
    const queued = num(r.episodes_queued);
    const pruned = num(r.episodes_pruned);
    if (!podcasts && !queued && !pruned) return null;
    const parts = [
      i18nT('automations.format.sentences.podcasts.checked', {
        count: podcasts,
        formatted: podcasts.toLocaleString(),
        defaultValue_one: 'Checked {{formatted}} podcast',
        defaultValue_other: 'Checked {{formatted}} podcasts',
      }),
    ];
    if (queued)
      parts.push(
        i18nT('automations.format.sentences.podcasts.queued', {
          count: queued,
          formatted: queued.toLocaleString(),
          defaultValue_one: 'queued {{formatted}} episode',
          defaultValue_other: 'queued {{formatted}} episodes',
        }),
      );
    if (pruned)
      parts.push(
        i18nT('automations.format.sentences.podcasts.pruned', {
          count: pruned,
          formatted: pruned.toLocaleString(),
          defaultValue_one: 'pruned {{formatted}} episode',
          defaultValue_other: 'pruned {{formatted}} episodes',
        }),
      );
    if (!queued && !pruned)
      parts.push(
        i18nT('automations.format.sentences.common.upToDate', { defaultValue: 'up to date' }),
      );
    return parts.join(', ');
  },
  // files_scanned / duplicates_found / files_deleted / space_freed_mb
  run_duplicate_cleaner: (r) => {
    const scanned = num(r.files_scanned);
    const removed = num(r.files_deleted);
    const found = num(r.duplicates_found);
    if (!scanned && !found) return null;
    if (!found)
      return i18nT('automations.format.sentences.duplicates.checkedClean', {
        count: scanned,
        formatted: scanned.toLocaleString(),
        defaultValue_one: 'Checked {{formatted}} file, no duplicates',
        defaultValue_other: 'Checked {{formatted}} files, no duplicates',
      });
    const head = i18nT('automations.format.sentences.duplicates.found', {
      count: found,
      n: found,
      defaultValue_one: 'Found {{n}} duplicates',
      defaultValue_other: 'Found {{n}} duplicates',
    });
    const tail = removed
      ? i18nT('automations.format.sentences.duplicates.removedFiles', {
          count: removed,
          formatted: removed.toLocaleString(),
          defaultValue_one: 'removed {{formatted}} file',
          defaultValue_other: 'removed {{formatted}} files',
        })
      : i18nT('automations.format.sentences.duplicates.toReview', {
          n: found,
          defaultValue: '{{n}} to review',
        });
    const body = `${head}, ${tail}`;
    const freedMb = num(r.space_freed_mb);
    return freedMb
      ? `${body} ${i18nT('automations.format.sentences.duplicates.sizeParen', {
          n: freedMb,
          defaultValue: '({{n}} MB)',
        })}`
      : body;
  },
  // refreshed / errors
  refresh_mirrored: (r) => {
    const refreshed = num(r.refreshed);
    const errors = num(r.errors);
    if (!refreshed && !errors) return null;
    const base = i18nT('automations.format.sentences.mirrored.refreshed', {
      count: refreshed,
      formatted: refreshed.toLocaleString(),
      defaultValue_one: 'Refreshed {{formatted}} playlist',
      defaultValue_other: 'Refreshed {{formatted}} playlists',
    });
    return errors
      ? `${base}, ${i18nT('automations.format.sentences.mirrored.errors', {
          count: errors,
          formatted: errors.toLocaleString(),
          defaultValue_one: '{{formatted}} error',
          defaultValue_other: '{{formatted}} errors',
        })}`
      : base;
  },
  // renewed / failed
  refresh_mix_recipes: (r) => {
    const renewed = num(r.renewed);
    const failed = num(r.failed);
    if (!renewed && !failed)
      return i18nT('automations.format.sentences.mixes.none', {
        defaultValue: 'No mix recipes to renew',
      });
    const base = i18nT('automations.format.sentences.mixes.renewed', {
      count: renewed,
      formatted: renewed.toLocaleString(),
      defaultValue_one: 'Renewed {{formatted}} mix',
      defaultValue_other: 'Renewed {{formatted}} mixes',
    });
    return failed
      ? `${base}, ${i18nT('automations.format.sentences.mixes.failed', {
          n: failed,
          defaultValue: "{{n}} didn't",
        })}`
      : base;
  },
  // checked / changed / failed
  refresh_smart_playlists: (r) => {
    const checked = num(r.checked);
    const changed = num(r.changed);
    const failed = num(r.failed);
    if (!checked && !failed)
      return i18nT('automations.format.sentences.smart.none', {
        defaultValue: 'No smart playlists to check',
      });
    const base = changed
      ? i18nT('automations.format.sentences.smart.changed', {
          count: changed,
          formatted: changed.toLocaleString(),
          defaultValue_one: '{{formatted}} smart playlist changed',
          defaultValue_other: '{{formatted}} smart playlists changed',
        })
      : i18nT('automations.format.sentences.smart.checked', {
          count: checked,
          formatted: checked.toLocaleString(),
          defaultValue_one: 'Checked {{formatted}} smart playlist, nothing changed',
          defaultValue_other: 'Checked {{formatted}} smart playlists, nothing changed',
        });
    return failed
      ? `${base}, ${i18nT('automations.format.sentences.smart.failed', {
          n: failed,
          defaultValue: "{{n}} didn't work",
        })}`
      : base;
  },
  // artists / albums / tracks
  start_database_update: (r) => {
    const tracks = num(r.tracks);
    const artists = num(r.artists);
    if (!tracks && !artists) return null;
    const list = [
      i18nT('automations.format.sentences.database.artists', {
        count: artists,
        formatted: artists.toLocaleString(),
        defaultValue_one: '{{formatted}} artist',
        defaultValue_other: '{{formatted}} artists',
      }),
      i18nT('automations.format.sentences.database.tracks', {
        count: tracks,
        formatted: tracks.toLocaleString(),
        defaultValue_one: '{{formatted}} track',
        defaultValue_other: '{{formatted}} tracks',
      }),
    ].join(', ');
    return i18nT('automations.format.sentences.database.libraryNow', {
      list,
      defaultValue: 'Library now {{list}}',
    });
  },
  // tracks_synced / sync_skipped / wishlist_queued
  playlist_pipeline: (r) => syncSentence(r),
  personalized_pipeline: (r) => syncSentence(r),
  // queued
  run_repair_job: (r) =>
    num(r.queued)
      ? i18nT('automations.format.sentences.repair.queuedJob', {
          defaultValue: 'Queued the job',
        })
      : null,
  video_run_repair_job: (r) =>
    num(r.queued)
      ? i18nT('automations.format.sentences.repair.queuedJob', {
          defaultValue: 'Queued the job',
        })
      : null,
  // size_mb
  backup_database: (r) => {
    const mb = num(r.size_mb);
    if (!mb) return null;
    return mb >= 1024
      ? i18nT('automations.format.sentences.backup.savedGb', {
          size: (mb / 1024).toFixed(1),
          defaultValue: 'Backup saved, {{size}} GB',
        })
      : i18nT('automations.format.sentences.backup.savedMb', {
          size: mb,
          defaultValue: 'Backup saved, {{size}} MB',
        });
  },
  // total_removed
  full_cleanup: (r) => {
    if (r.total_removed === undefined) return null;
    const removed = num(r.total_removed);
    return removed
      ? i18nT('automations.format.sentences.cleanup.removedItems', {
          count: removed,
          formatted: removed.toLocaleString(),
          defaultValue_one: 'Removed {{formatted}} item',
          defaultValue_other: 'Removed {{formatted}} items',
        })
      : i18nT('automations.format.sentences.cleanup.nothingToRemove', {
          defaultValue: 'Nothing to remove',
        });
  },
  // ── the video side ──
  // searched / grabbed
  video_process_movie_wishlist: (r) => videoWishlistRun(r, 'movie'),
  // searched / grabbed
  video_process_episode_wishlist: (r) => videoWishlistRun(r, 'episode'),
  // people / movies_added / upcoming
  video_scan_watchlist_people: (r) => {
    const checked = num(r.people);
    const added = num(r.movies_added);
    return watchlistScan(
      checked,
      i18nT('automations.format.sentences.watchlist.noPeople', {
        defaultValue: 'No people followed',
      }),
      i18nT('automations.format.sentences.watchlist.checkedPeople', {
        count: checked,
        formatted: checked.toLocaleString(),
        defaultValue_one: 'Checked {{formatted}} person',
        defaultValue_other: 'Checked {{formatted}} people',
      }),
      added,
      i18nT('automations.format.sentences.watchlist.wishlistedMovies', {
        count: added,
        formatted: added.toLocaleString(),
        defaultValue_one: 'wishlisted {{formatted}} movie',
        defaultValue_other: 'wishlisted {{formatted}} movies',
      }),
      num(r.upcoming),
    );
  },
  // studios / movies_added / upcoming
  video_scan_watchlist_studios: (r) => {
    const checked = num(r.studios);
    const added = num(r.movies_added);
    return watchlistScan(
      checked,
      i18nT('automations.format.sentences.watchlist.noStudios', {
        defaultValue: 'No studios followed',
      }),
      i18nT('automations.format.sentences.watchlist.checkedStudios', {
        count: checked,
        formatted: checked.toLocaleString(),
        defaultValue_one: 'Checked {{formatted}} studio',
        defaultValue_other: 'Checked {{formatted}} studios',
      }),
      added,
      i18nT('automations.format.sentences.watchlist.wishlistedMovies', {
        count: added,
        formatted: added.toLocaleString(),
        defaultValue_one: 'wishlisted {{formatted}} movie',
        defaultValue_other: 'wishlisted {{formatted}} movies',
      }),
      num(r.upcoming),
    );
  },
  // channels / videos_added
  video_scan_watchlist_channels: (r) => {
    const checked = num(r.channels);
    const added = num(r.videos_added);
    return watchlistScan(
      checked,
      i18nT('automations.format.sentences.watchlist.noChannels', {
        defaultValue: 'No channels followed',
      }),
      i18nT('automations.format.sentences.watchlist.checkedChannels', {
        count: checked,
        formatted: checked.toLocaleString(),
        defaultValue_one: 'Checked {{formatted}} channel',
        defaultValue_other: 'Checked {{formatted}} channels',
      }),
      added,
      i18nT('automations.format.sentences.watchlist.wishlistedVideos', {
        count: added,
        formatted: added.toLocaleString(),
        defaultValue_one: 'wishlisted {{formatted}} video',
        defaultValue_other: 'wishlisted {{formatted}} videos',
      }),
      0,
    );
  },
  // playlists / videos_added
  video_scan_watchlist_playlists: (r) => {
    const checked = num(r.playlists);
    const added = num(r.videos_added);
    return watchlistScan(
      checked,
      i18nT('automations.format.sentences.watchlist.noPlaylists', {
        defaultValue: 'No playlists followed',
      }),
      i18nT('automations.format.sentences.watchlist.checkedPlaylists', {
        count: checked,
        formatted: checked.toLocaleString(),
        defaultValue_one: 'Checked {{formatted}} playlist',
        defaultValue_other: 'Checked {{formatted}} playlists',
      }),
      added,
      i18nT('automations.format.sentences.watchlist.wishlistedVideos', {
        count: added,
        formatted: added.toLocaleString(),
        defaultValue_one: 'wishlisted {{formatted}} video',
        defaultValue_other: 'wishlisted {{formatted}} videos',
      }),
      0,
    );
  },
  // episodes_added / shows_pruned
  video_add_airing_episodes: (r) => {
    const added = num(r.episodes_added);
    // while an anime library is usable episodes_added leaves anime out
    const anime = num(r.anime_episodes_added);
    const pruned = num(r.shows_pruned);
    const addedText = added
      ? i18nT('automations.format.sentences.video.airingAiredEpisodes', {
          count: added,
          formatted: added.toLocaleString(),
          defaultValue_one: '{{formatted}} aired episode',
          defaultValue_other: '{{formatted}} aired episodes',
        })
      : '';
    const animeText = anime
      ? i18nT('automations.format.sentences.video.airingAiredAnimeEpisodes', {
          count: anime,
          formatted: anime.toLocaleString(),
          defaultValue_one: '{{formatted}} aired anime episode',
          defaultValue_other: '{{formatted}} aired anime episodes',
        })
      : '';
    const andWord = i18nT('automations.format.sentences.common.andWord', {
      defaultValue: ' and ',
    });
    const list = [addedText, animeText].filter(Boolean).join(andWord);
    const parts = [
      list
        ? i18nT('automations.format.sentences.video.airingWishlisted', {
            list,
            defaultValue: 'Wishlisted {{list}}',
          })
        : i18nT('automations.format.sentences.video.airingNoNew', {
            defaultValue: 'No new aired episodes',
          }),
    ];
    if (pruned)
      parts.push(
        i18nT('automations.format.sentences.video.airingDropped', {
          count: pruned,
          formatted: pruned.toLocaleString(),
          defaultValue_one: 'dropped {{formatted}} ended show',
          defaultValue_other: 'dropped {{formatted}} ended shows',
        }),
      );
    return parts.join(', ');
  },
  // refreshed / failed
  video_refresh_airing_schedules: (r) => {
    const refreshed = num(r.refreshed);
    // while an anime library is usable refreshed leaves anime out
    const anime = num(r.anime_refreshed);
    const failed = num(r.failed);
    if (!refreshed && !anime && !failed)
      return i18nT('automations.format.sentences.video.airingSchedulesNoShows', {
        defaultValue: 'No airing shows to refresh',
      });
    const done = i18nT('automations.format.sentences.video.airingSchedulesRefreshedShows', {
      count: refreshed,
      formatted: refreshed.toLocaleString(),
      defaultValue_one: 'Refreshed {{formatted}} show schedule',
      defaultValue_other: 'Refreshed {{formatted}} show schedules',
    });
    const both = anime
      ? `${done}${i18nT('automations.format.sentences.common.andWord', {
          defaultValue: ' and ',
        })}${i18nT('automations.format.sentences.video.airingSchedulesRefreshedAnime', {
          count: anime,
          formatted: anime.toLocaleString(),
          defaultValue_one: '{{formatted}} anime schedule',
          defaultValue_other: '{{formatted}} anime schedules',
        })}`
      : done;
    return failed
      ? `${both}, ${i18nT('automations.format.sentences.common.failed', {
          n: failed,
          defaultValue: '{{n}} failed',
        })}`
      : both;
  },
  // scanned / skipped
  video_scan_server: (r) => {
    const scanned = Array.isArray(r.scanned) ? r.scanned.map(String) : [];
    const skipped = Array.isArray(r.skipped) ? r.skipped.map(String) : [];
    const lib = (kind: string) =>
      kind === 'movie'
        ? i18nT('automations.format.sentences.video.scanServerMovies', { defaultValue: 'movies' })
        : kind === 'show'
          ? i18nT('automations.format.sentences.video.scanServerTv', { defaultValue: 'TV' })
          : kind;
    const andWord = i18nT('automations.format.sentences.common.andWord', {
      defaultValue: ' and ',
    });
    if (!scanned.length)
      return i18nT('automations.format.sentences.video.scanServerAlreadyHad', {
        defaultValue: 'The server already had everything',
      });
    const said = i18nT('automations.format.sentences.video.scanServerAsked', {
      list: scanned.map(lib).join(andWord),
      defaultValue: 'Asked the server to scan {{list}}',
    });
    return skipped.length
      ? `${said}, ${i18nT('automations.format.sentences.video.scanServerAlreadyThere', {
          list: skipped.map(lib).join(andWord),
          defaultValue: '{{list}} already there',
        })}`
      : said;
  },
  // movies / shows / episodes
  video_update_database: (r) => videoLibraryRead(r),
  // movies / shows / episodes
  video_update_database_hourly: (r) => videoLibraryRead(r),
  // movies / shows / episodes
  video_deep_scan_movies: (r) => videoLibraryRead(r),
  // movies / shows / episodes
  video_deep_scan_tv: (r) => videoLibraryRead(r),
  // applied / failed
  video_apply_overlays: (r) => {
    const applied = num(r.applied);
    const failed = num(r.failed);
    if (!applied && !failed)
      return i18nT('automations.format.sentences.video.overlaysAll', {
        defaultValue: 'Every poster already has its overlay',
      });
    const base = i18nT('automations.format.sentences.video.overlaysUpdated', {
      count: applied,
      formatted: applied.toLocaleString(),
      defaultValue_one: 'Updated {{formatted}} poster',
      defaultValue_other: 'Updated {{formatted}} posters',
    });
    return failed
      ? `${base}, ${i18nT('automations.format.sentences.common.failed', {
          n: failed,
          defaultValue: '{{n}} failed',
        })}`
      : base;
  },
  // synced / failed / added / removed
  video_sync_collections: (r) => {
    const synced = num(r.synced);
    const added = num(r.added);
    const removed = num(r.removed);
    const failed = num(r.failed);
    const parts = [
      i18nT('automations.format.sentences.video.collectionsSynced', {
        count: synced,
        formatted: synced.toLocaleString(),
        defaultValue_one: 'Synced {{formatted}} collection',
        defaultValue_other: 'Synced {{formatted}} collections',
      }),
    ];
    if (added)
      parts.push(
        i18nT('automations.format.sentences.video.collectionsAdded', {
          count: added,
          formatted: added.toLocaleString(),
          defaultValue_one: '{{formatted}} title added',
          defaultValue_other: '{{formatted}} titles added',
        }),
      );
    if (removed)
      parts.push(
        i18nT('automations.format.sentences.video.collectionsRemoved', {
          n: removed,
          defaultValue: '{{n}} removed',
        }),
      );
    if (failed)
      parts.push(
        i18nT('automations.format.sentences.common.failed', {
          n: failed,
          defaultValue: '{{n}} failed',
        }),
      );
    return parts.join(', ');
  },
  // refreshed / failed
  video_reenrich_stale: (r) => {
    const refreshed = num(r.refreshed);
    const failed = num(r.failed);
    if (!refreshed && !failed)
      return i18nT('automations.format.sentences.video.reenrichNone', {
        defaultValue: 'Nothing stale to refresh',
      });
    const base = i18nT('automations.format.sentences.video.reenrichRefreshed', {
      count: refreshed,
      formatted: refreshed.toLocaleString(),
      defaultValue_one: 'Refreshed {{formatted}} title',
      defaultValue_other: 'Refreshed {{formatted}} titles',
    });
    return failed
      ? `${base}, ${i18nT('automations.format.sentences.common.failed', {
          n: failed,
          defaultValue: '{{n}} failed',
        })}`
      : base;
  },
  // grabbed
  video_rss_sync: (r) => {
    const grabbed = num(r.grabbed);
    return grabbed
      ? i18nT('automations.format.sentences.video.rssGrabbed', {
          count: grabbed,
          formatted: grabbed.toLocaleString(),
          defaultValue_one: 'Grabbed {{formatted}} release',
          defaultValue_other: 'Grabbed {{formatted}} releases',
        })
      : i18nT('automations.format.sentences.video.rssNothing', {
          defaultValue: 'Nothing new on the feeds',
        });
  },
  // released
  video_seeding_sweep: (r) => {
    const released = num(r.released);
    return released
      ? i18nT('automations.format.sentences.video.seedingRemoved', {
          count: released,
          formatted: released.toLocaleString(),
          defaultValue_one: 'Removed {{formatted}} finished torrent',
          defaultValue_other: 'Removed {{formatted}} finished torrents',
        })
      : i18nT('automations.format.sentences.common.nothingFinishedSeeding', {
          defaultValue: 'Nothing has finished seeding',
        });
  },
  // removed / freed_bytes
  video_purge_recycle_bin: (r) => {
    const removed = num(r.removed);
    return removed
      ? `${i18nT('automations.format.sentences.video.recycleDeleted', {
          count: removed,
          formatted: removed.toLocaleString(),
          defaultValue_one: 'Deleted {{formatted}} recycled file',
          defaultValue_other: 'Deleted {{formatted}} recycled files',
        })}${freed(r.freed_bytes)}`
      : i18nT('automations.format.sentences.video.recycleEmpty', {
          defaultValue: 'The recycle bin had nothing old enough',
        });
  },
  // deleted / freed_bytes
  video_clean_youtube_episodes: (r) => {
    const deleted = num(r.deleted);
    return deleted
      ? `${i18nT('automations.format.sentences.video.youtubeDeleted', {
          count: deleted,
          formatted: deleted.toLocaleString(),
          defaultValue_one: 'Deleted {{formatted}} old episode',
          defaultValue_other: 'Deleted {{formatted}} old episodes',
        })}${freed(r.freed_bytes)}`
      : i18nT('automations.format.sentences.video.youtubeNone', {
          defaultValue: 'No episodes past their keep window',
        });
  },
  // rows / matched
  video_extto_fresh_refresh: (r) => {
    const rows = num(r.rows);
    const head = i18nT('automations.format.sentences.video.exttoRead', {
      count: rows,
      formatted: rows.toLocaleString(),
      defaultValue_one: 'Read {{formatted}} release',
      defaultValue_other: 'Read {{formatted}} releases',
    });
    return `${head}, ${i18nT('automations.format.sentences.video.exttoMatched', {
      n: num(r.matched),
      defaultValue: 'matched {{n}} new',
    })}`;
  },
  // ── the games side ──
  // checked / grabbed / not_found / fulfilled
  games_process_wishlist: (r) => {
    const checked = num(r.checked);
    const grabbed = num(r.grabbed);
    if (!checked)
      return i18nT('automations.format.sentences.games.wishlistNoGames', {
        defaultValue: 'No games ready to search',
      });
    const base = i18nT('automations.format.sentences.games.wishlistChecked', {
      count: checked,
      formatted: checked.toLocaleString(),
      defaultValue_one: 'Checked {{formatted}} game',
      defaultValue_other: 'Checked {{formatted}} games',
    });
    const tail = grabbed
      ? i18nT('automations.format.sentences.common.grabbed', {
          n: grabbed,
          defaultValue: 'grabbed {{n}}',
        })
      : i18nT('automations.format.sentences.common.nothingGrabbed', {
          defaultValue: 'nothing grabbed',
        });
    return `${base}, ${tail}`;
  },
  // checked / removed_owned / removed_stale / removed
  games_clean_wishlist: (r) => {
    const removed = num(r.removed);
    return removed
      ? i18nT('automations.format.sentences.games.cleanWishlistRemoved', {
          count: removed,
          formatted: removed.toLocaleString(),
          defaultValue_one: 'Removed {{formatted}} fulfilled game from wishlist',
          defaultValue_other: 'Removed {{formatted}} fulfilled games from wishlist',
        })
      : i18nT('automations.format.sentences.games.cleanWishlistNothing', {
          defaultValue: 'Nothing to clean up',
        });
  },
  // watches_checked / matches_found / wishlisted_new
  games_scan_watchlist: (r) => {
    const watches = num(r.watches_checked);
    const added = num(r.wishlisted_new);
    if (!watches)
      return i18nT('automations.format.sentences.games.watchlistNoRules', {
        defaultValue: 'No games watchlist rules yet',
      });
    const base = i18nT('automations.format.sentences.games.watchlistChecked', {
      count: watches,
      formatted: watches.toLocaleString(),
      defaultValue_one: 'Checked {{formatted}} watch',
      defaultValue_other: 'Checked {{formatted}} watches',
    });
    return added
      ? `${base}, ${i18nT('automations.format.sentences.games.watchlistWishlisted', {
          count: added,
          formatted: added.toLocaleString(),
          defaultValue_one: 'wishlisted {{formatted}} game',
          defaultValue_other: 'wishlisted {{formatted}} games',
        })}`
      : `${base}, ${i18nT('automations.format.sentences.common.nothingNew', {
          defaultValue: 'nothing new',
        })}`;
  },
  // released
  games_clean_downloads: (r) => {
    const n = num(r.removed) + num(r.hidden);
    return n
      ? i18nT('automations.format.sentences.games.cleanDownloadsCleared', {
          count: n,
          formatted: n.toLocaleString(),
          defaultValue_one: 'Cleared {{formatted}} finished download',
          defaultValue_other: 'Cleared {{formatted}} finished downloads',
        })
      : i18nT('automations.format.sentences.games.cleanDownloadsNothing', {
          defaultValue: 'Nothing old enough to clear',
        });
  },
  games_seeding_sweep: (r) => {
    const released = num(r.released);
    return released
      ? i18nT('automations.format.sentences.games.seedingReleased', {
          count: released,
          formatted: released.toLocaleString(),
          defaultValue_one: 'Released {{formatted}} finished torrent',
          defaultValue_other: 'Released {{formatted}} finished torrents',
        })
      : i18nT('automations.format.sentences.common.nothingFinishedSeeding', {
          defaultValue: 'Nothing has finished seeding',
        });
  },
  // backed_up
  games_backup_saves: (r) => {
    const backedUp = num(r.backed_up);
    return backedUp
      ? i18nT('automations.format.sentences.games.savesBackedUp', {
          count: backedUp,
          formatted: backedUp.toLocaleString(),
          defaultValue_one: 'Backed up {{formatted}} save file',
          defaultValue_other: 'Backed up {{formatted}} save files',
        })
      : i18nT('automations.format.sentences.games.savesNone', {
          defaultValue: 'No save files to back up',
        });
  },
  // synced / failed (the consoles whose catalog didn't come)
  games_sync_dats: (r) => {
    const synced = num(r.synced);
    const failed = Array.isArray(r.failed) ? r.failed.length : 0;
    const head = synced
      ? i18nT('automations.format.sentences.games.datsSynced', {
          count: synced,
          formatted: synced.toLocaleString(),
          defaultValue_one: 'Synced {{formatted}} catalog',
          defaultValue_other: 'Synced {{formatted}} catalogs',
        })
      : i18nT('automations.format.sentences.games.datsNoCatalogs', {
          defaultValue: 'No catalogs synced',
        });
    return failed
      ? `${head}, ${i18nT('automations.format.sentences.games.datsConsolesFailed', {
          count: failed,
          formatted: failed.toLocaleString(),
          defaultValue_one: '{{formatted}} console failed',
          defaultValue_other: '{{formatted}} consoles failed',
        })}`
      : head;
  },
  // hash_drift / missing_bios_systems
  games_audit_health: (r) => {
    const drift = num(r.hash_drift);
    const bios = num(r.missing_bios_systems);
    if (!drift && !bios)
      return i18nT('automations.format.sentences.games.healthAllGood', {
        defaultValue: 'All verified ROMs and BIOS files look healthy',
      });
    const parts: string[] = [];
    if (drift)
      parts.push(
        i18nT('automations.format.sentences.games.healthHashDrift', {
          count: drift,
          formatted: drift.toLocaleString(),
          defaultValue_one: '{{formatted}} hash drift issue',
          defaultValue_other: '{{formatted}} hash drift issues',
        }),
      );
    if (bios)
      parts.push(
        i18nT('automations.format.sentences.games.healthMissingBios', {
          count: bios,
          formatted: bios.toLocaleString(),
          defaultValue_one: '{{formatted}} system missing BIOS',
          defaultValue_other: '{{formatted}} systems missing BIOS',
        }),
      );
    return parts.join(', ');
  },
};

function syncSentence(r: Record<string, unknown>): string | null {
  if (r.tracks_synced === undefined) return null;
  const synced = num(r.tracks_synced);
  const queued = num(r.wishlist_queued);
  const base = synced
    ? i18nT('automations.format.sentences.sync.syncedTracks', {
        count: synced,
        formatted: synced.toLocaleString(),
        defaultValue_one: 'Synced {{formatted}} track',
        defaultValue_other: 'Synced {{formatted}} tracks',
      })
    : i18nT('automations.format.sentences.sync.alreadyInSync', {
        defaultValue: 'Already in sync',
      });
  return queued
    ? `${base}, ${i18nT('automations.format.sentences.sync.sentToWishlist', {
        n: queued,
        defaultValue: '{{n}} sent to the wishlist',
      })}`
    : base;
}

export interface AutomationOutcome {
  text: string;
  /** Drives the tone: a skip is neither success nor failure. */
  kind: 'ok' | 'skipped';
}

/**
 * The last-run line for a card.
 *
 * A non-completed status is handled first and explicitly. It used to fall into
 * the generic facts, where a skip rendered as "reason: Duplicate cleaner is
 * already running" — the word "reason" is a dict key, not something a person
 * would say.
 */
export function automationOutcome(
  actionType: string | null | undefined,
  lastResult: unknown,
): AutomationOutcome | null {
  if (!lastResult || typeof lastResult !== 'object' || Array.isArray(lastResult)) return null;
  const result = lastResult as Record<string, unknown>;
  const status = String(result.status ?? '');

  if (status === 'skipped') {
    const why = String(result.reason ?? '').trim();
    return {
      text: why
        ? i18nT('automations.format.outcome.skippedWithReason', {
            why,
            defaultValue: 'Skipped: {{why}}',
          })
        : i18nT('automations.format.outcome.skipped', { defaultValue: 'Skipped' }),
      kind: 'skipped',
    };
  }
  // 'started'/'running' mean the handler handed off to a worker and the real
  // outcome lands later; claiming a result would be a guess.
  if (status === 'started' || status === 'running') {
    return {
      text: i18nT('automations.format.outcome.handedOff', {
        defaultValue: 'Handed off, still working',
      }),
      kind: 'skipped',
    };
  }

  const sentence = ACTION_SENTENCES[actionType ?? '']?.(result);
  if (sentence) return { text: sentence, kind: 'ok' };

  const facts = lastResultFacts(lastResult);
  return facts ? { text: facts.shown, kind: 'ok' } : null;
}

/** The action types that get a hand-written sentence. Exported for the
 *  cross-language test that checks their handlers still return those keys. */
export const SENTENCE_ACTION_TYPES = Object.keys(ACTION_SENTENCES);

/** Triggers driven by a timer — these are the only ones that show "Next:". */
export const TIMER_TRIGGERS = ['schedule', 'daily_time', 'weekly_time', 'monthly_time'] as const;

export function isTimerTrigger(type: string | null | undefined): boolean {
  return (TIMER_TRIGGERS as readonly string[]).includes(type ?? '');
}

const TRIGGER_LABELS: Record<string, string> = {
  get app_started() {
    return i18nT('automations.format.triggerLabels.appStarted', { defaultValue: 'App Started' });
  },
  get track_downloaded() {
    return i18nT('automations.format.triggerLabels.trackDownloaded', {
      defaultValue: 'Track Downloaded',
    });
  },
  get batch_complete() {
    return i18nT('automations.format.triggerLabels.batchComplete', {
      defaultValue: 'Batch Complete',
    });
  },
  get watchlist_new_release() {
    return i18nT('automations.format.triggerLabels.watchlistNewRelease', {
      defaultValue: 'New Release Found',
    });
  },
  get playlist_synced() {
    return i18nT('automations.format.triggerLabels.playlistSynced', {
      defaultValue: 'Playlist Synced',
    });
  },
  get playlist_changed() {
    return i18nT('automations.format.triggerLabels.playlistChanged', {
      defaultValue: 'Playlist Changed',
    });
  },
  get discovery_completed() {
    return i18nT('automations.format.triggerLabels.discoveryCompleted', {
      defaultValue: 'Identification Complete',
    });
  },
  get wishlist_processing_completed() {
    return i18nT('automations.format.triggerLabels.wishlistProcessingCompleted', {
      defaultValue: 'Wishlist Processed',
    });
  },
  get watchlist_scan_completed() {
    return i18nT('automations.format.triggerLabels.watchlistScanCompleted', {
      defaultValue: 'Watchlist Scan Done',
    });
  },
  get database_update_completed() {
    return i18nT('automations.format.triggerLabels.databaseUpdateCompleted', {
      defaultValue: 'Database Updated',
    });
  },
  get download_failed() {
    return i18nT('automations.format.triggerLabels.downloadFailed', {
      defaultValue: 'Download Failed',
    });
  },
  get download_quarantined() {
    return i18nT('automations.format.triggerLabels.downloadQuarantined', {
      defaultValue: 'File Quarantined',
    });
  },
  get deezer_signin_failed() {
    return i18nT('automations.format.triggerLabels.deezerSigninFailed', {
      defaultValue: 'Deezer Sign-in Failed',
    });
  },
  get deezer_signin_restored() {
    return i18nT('automations.format.triggerLabels.deezerSigninRestored', {
      defaultValue: 'Deezer Sign-in Restored',
    });
  },
  get soulseek_logged_out() {
    return i18nT('automations.format.triggerLabels.soulseekLoggedOut', {
      defaultValue: 'Soulseek Logged Out',
    });
  },
  get soulseek_logged_in() {
    return i18nT('automations.format.triggerLabels.soulseekLoggedIn', {
      defaultValue: 'Soulseek Logged Back In',
    });
  },
  get wishlist_item_added() {
    return i18nT('automations.format.triggerLabels.wishlistItemAdded', {
      defaultValue: 'Wishlist Item Added',
    });
  },
  get watchlist_artist_added() {
    return i18nT('automations.format.triggerLabels.watchlistArtistAdded', {
      defaultValue: 'Artist Watched',
    });
  },
  get watchlist_artist_removed() {
    return i18nT('automations.format.triggerLabels.watchlistArtistRemoved', {
      defaultValue: 'Artist Unwatched',
    });
  },
  get import_completed() {
    return i18nT('automations.format.triggerLabels.importCompleted', {
      defaultValue: 'Import Complete',
    });
  },
  get import_needs_attention() {
    return i18nT('automations.format.triggerLabels.importNeedsAttention', {
      defaultValue: 'Import Needs Attention',
    });
  },
  get audiobook_grab_started() {
    return i18nT('automations.format.triggerLabels.audiobookGrabStarted', {
      defaultValue: 'Audiobook Grabbed',
    });
  },
  get audiobook_download_failed() {
    return i18nT('automations.format.triggerLabels.audiobookDownloadFailed', {
      defaultValue: 'Audiobook Download Failed',
    });
  },
  get audiobook_import_needs_attention() {
    return i18nT('automations.format.triggerLabels.audiobookImportNeedsAttention', {
      defaultValue: 'Audiobook Import Held',
    });
  },
  get audiobook_wishlist_item_added() {
    return i18nT('automations.format.triggerLabels.audiobookWishlistItemAdded', {
      defaultValue: 'Audiobook Wishlist Item Added',
    });
  },
  get audiobook_wishlist_processing_completed() {
    return i18nT('automations.format.triggerLabels.audiobookWishlistProcessingCompleted', {
      defaultValue: 'Audiobook Wishlist Processed',
    });
  },
  get audiobook_new_release() {
    return i18nT('automations.format.triggerLabels.audiobookNewRelease', {
      defaultValue: 'Audiobook New Release Found',
    });
  },
  get audiobook_watchlist_scan_completed() {
    return i18nT('automations.format.triggerLabels.audiobookWatchlistScanCompleted', {
      defaultValue: 'Audiobook Watchlist Scan Done',
    });
  },
  get audiobook_author_followed() {
    return i18nT('automations.format.triggerLabels.audiobookAuthorFollowed', {
      defaultValue: 'Audiobook Author Followed',
    });
  },
  get audiobook_author_unfollowed() {
    return i18nT('automations.format.triggerLabels.audiobookAuthorUnfollowed', {
      defaultValue: 'Audiobook Author Unfollowed',
    });
  },
  get audiobook_library_scan_completed() {
    return i18nT('automations.format.triggerLabels.audiobookLibraryScanCompleted', {
      defaultValue: 'Audiobook Library Scan Done',
    });
  },
  get mirrored_playlist_created() {
    return i18nT('automations.format.triggerLabels.mirroredPlaylistCreated', {
      defaultValue: 'Playlist Mirrored',
    });
  },
  get quality_scan_completed() {
    return i18nT('automations.format.triggerLabels.qualityScanCompleted', {
      defaultValue: 'Quality Scan Done',
    });
  },
  get duplicate_scan_completed() {
    return i18nT('automations.format.triggerLabels.duplicateScanCompleted', {
      defaultValue: 'Duplicate Scan Done',
    });
  },
  get library_scan_completed() {
    return i18nT('automations.format.triggerLabels.libraryScanCompleted', {
      defaultValue: 'Library Scan Done',
    });
  },
  get signal_received() {
    return i18nT('automations.format.triggerLabels.signalReceived', {
      defaultValue: 'Signal Received',
    });
  },
  get monthly_time() {
    return i18nT('automations.format.triggerLabels.monthlyTime', {
      defaultValue: 'Monthly Schedule',
    });
  },
  get music_repair_finding_created() {
    return i18nT('automations.format.triggerLabels.musicRepairFindingCreated', {
      defaultValue: 'Maintenance Finding Raised',
    });
  },
  get music_repair_scan_completed() {
    return i18nT('automations.format.triggerLabels.musicRepairScanCompleted', {
      defaultValue: 'Maintenance Scan Done',
    });
  },
  get music_request_approved() {
    return i18nT('automations.format.triggerLabels.musicRequestApproved', {
      defaultValue: 'Music Request Approved',
    });
  },
  get music_request_declined() {
    return i18nT('automations.format.triggerLabels.musicRequestDeclined', {
      defaultValue: 'Music Request Declined',
    });
  },
  get music_request_available() {
    return i18nT('automations.format.triggerLabels.musicRequestAvailable', {
      defaultValue: 'Music Request Arrived',
    });
  },
  get issue_created() {
    return i18nT('automations.format.triggerLabels.issueCreated', {
      defaultValue: 'Issue Reported',
    });
  },
  get issue_status_changed() {
    return i18nT('automations.format.triggerLabels.issueStatusChanged', {
      defaultValue: 'Issue Status Changed',
    });
  },
  get issue_commented() {
    return i18nT('automations.format.triggerLabels.issueCommented', {
      defaultValue: 'Issue Reply',
    });
  },
  get webhook_received() {
    return i18nT('automations.format.triggerLabels.webhookReceived', {
      defaultValue: 'Webhook Received',
    });
  },
  get video_batch_complete() {
    return i18nT('automations.format.triggerLabels.videoBatchComplete', {
      defaultValue: 'Video Download Batch Done',
    });
  },
  get video_library_scan_completed() {
    return i18nT('automations.format.triggerLabels.videoLibraryScanCompleted', {
      defaultValue: 'Video Library Scan Done',
    });
  },
  get video_grab_started() {
    return i18nT('automations.format.triggerLabels.videoGrabStarted', {
      defaultValue: 'Release Grabbed',
    });
  },
  get video_request_created() {
    return i18nT('automations.format.triggerLabels.videoRequestCreated', {
      defaultValue: 'Request Filed',
    });
  },
  get video_request_approved() {
    return i18nT('automations.format.triggerLabels.videoRequestApproved', {
      defaultValue: 'Request Approved',
    });
  },
  get video_request_denied() {
    return i18nT('automations.format.triggerLabels.videoRequestDenied', {
      defaultValue: 'Request Declined',
    });
  },
  get video_request_available() {
    return i18nT('automations.format.triggerLabels.videoRequestAvailable', {
      defaultValue: 'Request Arrived',
    });
  },
  get video_download_completed() {
    return i18nT('automations.format.triggerLabels.videoDownloadCompleted', {
      defaultValue: 'Video Downloaded',
    });
  },
  get video_download_failed() {
    return i18nT('automations.format.triggerLabels.videoDownloadFailed', {
      defaultValue: 'Video Download Failed',
    });
  },
  get video_import_failed() {
    return i18nT('automations.format.triggerLabels.videoImportFailed', {
      defaultValue: 'Video Import Failed',
    });
  },
  get video_upgrade_completed() {
    return i18nT('automations.format.triggerLabels.videoUpgradeCompleted', {
      defaultValue: 'Quality Upgrade Landed',
    });
  },
  get video_repair_finding_created() {
    return i18nT('automations.format.triggerLabels.videoRepairFindingCreated', {
      defaultValue: 'Maintenance Finding Raised',
    });
  },
  get video_repair_scan_completed() {
    return i18nT('automations.format.triggerLabels.videoRepairScanCompleted', {
      defaultValue: 'Maintenance Scan Done',
    });
  },
  get video_wishlist_item_added() {
    return i18nT('automations.format.triggerLabels.videoWishlistItemAdded', {
      defaultValue: 'Video Wishlist Item Added',
    });
  },
  get video_watchlist_added() {
    return i18nT('automations.format.triggerLabels.videoWatchlistAdded', {
      defaultValue: 'Video Watchlist Follow',
    });
  },
  get video_watchlist_removed() {
    return i18nT('automations.format.triggerLabels.videoWatchlistRemoved', {
      defaultValue: 'Video Watchlist Unfollow',
    });
  },
  get video_collections_synced() {
    return i18nT('automations.format.triggerLabels.videoCollectionsSynced', {
      defaultValue: 'Collections Synced',
    });
  },
  get video_overlays_applied() {
    return i18nT('automations.format.triggerLabels.videoOverlaysApplied', {
      defaultValue: 'Overlays Applied',
    });
  },
  get video_database_update_completed() {
    return i18nT('automations.format.triggerLabels.videoDatabaseUpdateCompleted', {
      defaultValue: 'Video Database Updated',
    });
  },
  get games_download_verified() {
    return i18nT('automations.format.triggerLabels.gamesDownloadVerified', {
      defaultValue: 'Game Verified & Filed',
    });
  },
  get games_download_failed() {
    return i18nT('automations.format.triggerLabels.gamesDownloadFailed', {
      defaultValue: 'Game Download Failed',
    });
  },
  get games_rom_imported() {
    return i18nT('automations.format.triggerLabels.gamesRomImported', {
      defaultValue: 'ROM Folder Imported',
    });
  },
  get games_wishlist_processed() {
    return i18nT('automations.format.triggerLabels.gamesWishlistProcessed', {
      defaultValue: 'Games Wishlist Processed',
    });
  },
  get games_watchlist_scan_completed() {
    return i18nT('automations.format.triggerLabels.gamesWatchlistScanCompleted', {
      defaultValue: 'Games Watchlist Scan Done',
    });
  },
  get games_save_backed_up() {
    return i18nT('automations.format.triggerLabels.gamesSaveBackedUp', {
      defaultValue: 'Game Saves Backed Up',
    });
  },
};

/**
 * "Every hour" / "Every 6 hours" — the unit goes singular when the interval
 * is 1, so the UI never reads "Every 1 hours".
 */
export function formatInterval(
  interval: number | null | undefined,
  unit: string | null | undefined,
): string {
  let n = Number(interval ?? 1);
  let u = String(unit ?? 'hours');
  // the Tools jobs store every cadence in hours, so a weekly job read
  // "Every 168 hours". whole days and whole weeks are said as such
  if (u === 'hours' && n >= 24 && n % 24 === 0) {
    n /= 24;
    u = 'days';
  }
  if (u === 'days' && n >= 7 && n % 7 === 0) {
    n /= 7;
    u = 'weeks';
  }
  if (u === 'minutes')
    return i18nT('automations.format.interval.minutes', {
      count: n,
      n,
      defaultValue_one: 'Every minute',
      defaultValue_other: 'Every {{n}} minutes',
    });
  if (u === 'hours')
    return i18nT('automations.format.interval.hours', {
      count: n,
      n,
      defaultValue_one: 'Every hour',
      defaultValue_other: 'Every {{n}} hours',
    });
  if (u === 'days')
    return i18nT('automations.format.interval.days', {
      count: n,
      n,
      defaultValue_one: 'Every day',
      defaultValue_other: 'Every {{n}} days',
    });
  if (u === 'weeks')
    return i18nT('automations.format.interval.weeks', {
      count: n,
      n,
      defaultValue_one: 'Every week',
      defaultValue_other: 'Every {{n}} weeks',
    });
  const singular = u.endsWith('s') ? u.slice(0, -1) : u;
  return i18nT('automations.format.interval.other', {
    count: n,
    n,
    unit: n === 1 ? singular : u,
    defaultValue_one: 'Every {{unit}}',
    defaultValue_other: 'Every {{n}} {{unit}}',
  });
}

/** The name as the page shows it: the row's group already says "system" and
 *  "auto-sync", so the prefixes those rows carry are noise on every line. A
 *  shipped built-in name (the engine's SYSTEM_AUTOMATIONS seeds, the repair-job
 *  rows) comes back in the current language; a name the user typed or renamed
 *  is shown exactly as stored. */
export function displayName(a: Pick<Automation, 'name'>): string {
  const name = String(a.name ?? '');
  const bare = name.replace(/^\[System\]\s*/, '').replace(/^Auto-Sync:\s*/, '');
  return automationName(bare || name);
}

/** Up to `max` countable facts from the last run, for an opened row. */
export function resultFigures(lastResult: unknown, max = 3): { label: string; value: string }[] {
  if (!lastResult || typeof lastResult !== 'object' || Array.isArray(lastResult)) return [];
  const out: { label: string; value: string }[] = [];
  for (const [key, raw] of Object.entries(lastResult as Record<string, unknown>)) {
    if (key.startsWith('_') || key === 'status' || /duration|seconds|_mb$/.test(key)) continue;
    const n = typeof raw === 'number' ? raw : /^\d+(\.\d+)?$/.test(String(raw)) ? Number(raw) : NaN;
    if (!Number.isFinite(n)) continue;
    out.push({ label: key.replace(/_/g, ' '), value: n.toLocaleString() });
    if (out.length >= max) break;
  }
  return out;
}

function weekdayLabel(day: string): string {
  switch (day.toLowerCase()) {
    case 'mon':
      return i18nT('automations.format.weekdays.mon', { defaultValue: 'Mon' });
    case 'tue':
      return i18nT('automations.format.weekdays.tue', { defaultValue: 'Tue' });
    case 'wed':
      return i18nT('automations.format.weekdays.wed', { defaultValue: 'Wed' });
    case 'thu':
      return i18nT('automations.format.weekdays.thu', { defaultValue: 'Thu' });
    case 'fri':
      return i18nT('automations.format.weekdays.fri', { defaultValue: 'Fri' });
    case 'sat':
      return i18nT('automations.format.weekdays.sat', { defaultValue: 'Sat' });
    case 'sun':
      return i18nT('automations.format.weekdays.sun', { defaultValue: 'Sun' });
    default:
      return day.charAt(0).toUpperCase() + day.slice(1);
  }
}

/**
 * Human label for a trigger.
 *
 * `blockLabel` supplies the label for anything not in the map — video triggers,
 * monthly_time, webhook_received — from the fetched block definitions. Mapped
 * labels always win, matching the vanilla precedence.
 */
export function formatTrigger(
  type: string | null | undefined,
  config: Record<string, unknown> | null | undefined,
  blockLabel?: (type: string) => string | undefined,
): string {
  const cfg = (config ?? {}) as Record<string, unknown>;

  if (type === 'schedule' && config) {
    return formatInterval(cfg.interval as number | undefined, cfg.unit as string | undefined);
  }
  if (type === 'daily_time' && config) {
    return i18nT('automations.format.schedule.dailyAt', {
      time: cfg.time ?? '00:00',
      defaultValue: 'Daily at {{time}}',
    });
  }
  if (type === 'weekly_time' && config) {
    const days = (Array.isArray(cfg.days) ? (cfg.days as string[]) : [])
      .map((d) => weekdayLabel(d))
      .join(', ');
    return i18nT('automations.format.schedule.weeklyAt', {
      days: days || i18nT('automations.format.schedule.everyDay', { defaultValue: 'Every day' }),
      time: cfg.time ?? '00:00',
      defaultValue: '{{days}} at {{time}}',
    });
  }
  if (type === 'signal_received' && config) {
    return i18nT('automations.format.schedule.signal', {
      name:
        cfg.signal_name ??
        i18nT('automations.format.schedule.unknownSignal', { defaultValue: 'unknown' }),
      defaultValue: 'Signal: {{name}}',
    });
  }
  return TRIGGER_LABELS[type ?? ''] ?? blockLabel?.(type ?? '') ?? humanizeType(type);
}

const ACTION_LABELS: Record<string, string> = {
  get process_wishlist() {
    return i18nT('automations.format.actionLabels.processWishlist', {
      defaultValue: 'Process Wishlist',
    });
  },
  get scan_watchlist() {
    return i18nT('automations.format.actionLabels.scanWatchlist', {
      defaultValue: 'Scan Watchlist',
    });
  },
  get scan_watchlist_podcasts() {
    return i18nT('automations.format.actionLabels.scanWatchlistPodcasts', {
      defaultValue: 'Scan Watchlist Podcasts',
    });
  },
  get audiobook_scan_library() {
    return i18nT('automations.format.actionLabels.audiobookScanLibrary', {
      defaultValue: 'Scan Audiobook Library',
    });
  },
  // the three audiobook actions the server's block catalog (blocks.py) never
  // listed: before these entries the page humanized the type id, and the
  // English defaults keep that exact reading
  get audiobook_process_wishlist() {
    return i18nT('automations.format.actionLabels.audiobookProcessWishlist', {
      defaultValue: 'Audiobook Process Wishlist',
    });
  },
  get audiobook_scan_watchlist() {
    return i18nT('automations.format.actionLabels.audiobookScanWatchlist', {
      defaultValue: 'Audiobook Scan Watchlist',
    });
  },
  get audiobook_purge_recycle() {
    return i18nT('automations.format.actionLabels.audiobookPurgeRecycle', {
      defaultValue: 'Audiobook Purge Recycle',
    });
  },
  get scan_library() {
    return i18nT('automations.format.actionLabels.scanLibrary', { defaultValue: 'Scan Library' });
  },
  get refresh_mirrored() {
    return i18nT('automations.format.actionLabels.refreshMirrored', {
      defaultValue: 'Refresh Mirrored',
    });
  },
  get refresh_mix_recipes() {
    return i18nT('automations.format.actionLabels.refreshMixRecipes', {
      defaultValue: 'Renew Mix Recipes',
    });
  },
  get refresh_smart_playlists() {
    return i18nT('automations.format.actionLabels.refreshSmartPlaylists', {
      defaultValue: 'Renew Smart Playlists',
    });
  },
  get sync_playlist() {
    return i18nT('automations.format.actionLabels.syncPlaylist', { defaultValue: 'Sync Playlist' });
  },
  get discover_playlist() {
    return i18nT('automations.format.actionLabels.discoverPlaylist', {
      defaultValue: 'Identify Playlist Tracks',
    });
  },
  get notify_only() {
    return i18nT('automations.format.actionLabels.notifyOnly', { defaultValue: 'Notify Only' });
  },
  get start_database_update() {
    return i18nT('automations.format.actionLabels.startDatabaseUpdate', {
      defaultValue: 'Update Database',
    });
  },
  get start_database_update_hourly() {
    return i18nT('automations.format.actionLabels.startDatabaseUpdateHourly', {
      defaultValue: 'Update Database (Hourly)',
    });
  },
  get sync_downloaded_playlists() {
    return i18nT('automations.format.actionLabels.syncDownloadedPlaylists', {
      defaultValue: 'Sync Downloaded Playlists',
    });
  },
  get run_duplicate_cleaner() {
    return i18nT('automations.format.actionLabels.runDuplicateCleaner', {
      defaultValue: 'Run Duplicate Cleaner',
    });
  },
  get clear_quarantine() {
    return i18nT('automations.format.actionLabels.clearQuarantine', {
      defaultValue: 'Clear Quarantine',
    });
  },
  get library_cleanup() {
    return i18nT('automations.format.actionLabels.libraryCleanup', {
      defaultValue: 'Clear Quarantine + Empty Recycle Bin',
    });
  },
  get cleanup_wishlist() {
    return i18nT('automations.format.actionLabels.cleanupWishlist', {
      defaultValue: 'Clean Up Wishlist',
    });
  },
  get update_discovery_pool() {
    return i18nT('automations.format.actionLabels.updateDiscoveryPool', {
      defaultValue: 'Update Discovery',
    });
  },
  get start_quality_scan() {
    return i18nT('automations.format.actionLabels.startQualityScan', {
      defaultValue: 'Run Quality Scan',
    });
  },
  get run_repair_job() {
    return i18nT('automations.format.actionLabels.runRepairJob', {
      defaultValue: 'Run Maintenance Job',
    });
  },
  get backup_database() {
    return i18nT('automations.format.actionLabels.backupDatabase', {
      defaultValue: 'Backup Database',
    });
  },
  get check_deezer_signin() {
    return i18nT('automations.format.actionLabels.checkDeezerSignin', {
      defaultValue: 'Check Deezer Sign-in',
    });
  },
  get refresh_beatport_cache() {
    return i18nT('automations.format.actionLabels.refreshBeatportCache', {
      defaultValue: 'Refresh Beatport Cache',
    });
  },
  get clean_search_history() {
    return i18nT('automations.format.actionLabels.cleanSearchHistory', {
      defaultValue: 'Clean Search History',
    });
  },
  get clean_completed_downloads() {
    return i18nT('automations.format.actionLabels.cleanCompletedDownloads', {
      defaultValue: 'Clean Completed Downloads',
    });
  },
  get full_cleanup() {
    return i18nT('automations.format.actionLabels.fullCleanup', { defaultValue: 'Full Cleanup' });
  },
  get playlist_pipeline() {
    return i18nT('automations.format.actionLabels.playlistPipeline', {
      defaultValue: 'Playlist Pipeline',
    });
  },
  get video_scan_library() {
    return i18nT('automations.format.actionLabels.videoScanLibrary', {
      defaultValue: 'Scan Video Library',
    });
  },
  get video_scan_server() {
    return i18nT('automations.format.actionLabels.videoScanServer', {
      defaultValue: 'Index New Video Files',
    });
  },
  get video_update_database() {
    return i18nT('automations.format.actionLabels.videoUpdateDatabase', {
      defaultValue: 'Update Video Database',
    });
  },
  get video_update_database_hourly() {
    return i18nT('automations.format.actionLabels.videoUpdateDatabaseHourly', {
      defaultValue: 'Update Video Database (Hourly)',
    });
  },
  get video_add_airing_episodes() {
    return i18nT('automations.format.actionLabels.videoAddAiringEpisodes', {
      defaultValue: 'Wishlist Airing Episodes',
    });
  },
  get video_deep_scan_movies() {
    return i18nT('automations.format.actionLabels.videoDeepScanMovies', {
      defaultValue: 'Deep Scan Movie Library',
    });
  },
  get video_deep_scan_tv() {
    return i18nT('automations.format.actionLabels.videoDeepScanTv', {
      defaultValue: 'Deep Scan TV Library',
    });
  },
  get video_scan_watchlist_people() {
    return i18nT('automations.format.actionLabels.videoScanWatchlistPeople', {
      defaultValue: 'Scan Watchlist People',
    });
  },
  get video_scan_watchlist_studios() {
    return i18nT('automations.format.actionLabels.videoScanWatchlistStudios', {
      defaultValue: 'Scan Watchlist Studios',
    });
  },
  get video_scan_watchlist_channels() {
    return i18nT('automations.format.actionLabels.videoScanWatchlistChannels', {
      defaultValue: 'Scan Watchlist Channels',
    });
  },
  get video_scan_watchlist_playlists() {
    return i18nT('automations.format.actionLabels.videoScanWatchlistPlaylists', {
      defaultValue: 'Scan Watchlist Playlists',
    });
  },
  get video_process_movie_wishlist() {
    return i18nT('automations.format.actionLabels.videoProcessMovieWishlist', {
      defaultValue: 'Process Movie Wishlist',
    });
  },
  get video_process_episode_wishlist() {
    return i18nT('automations.format.actionLabels.videoProcessEpisodeWishlist', {
      defaultValue: 'Process Episode Wishlist',
    });
  },
  get video_process_youtube_wishlist() {
    return i18nT('automations.format.actionLabels.videoProcessYoutubeWishlist', {
      defaultValue: 'Process YouTube Wishlist',
    });
  },
  get video_refresh_airing_schedules() {
    return i18nT('automations.format.actionLabels.videoRefreshAiringSchedules', {
      defaultValue: 'Refresh Airing Schedules',
    });
  },
  get video_reenrich_stale() {
    return i18nT('automations.format.actionLabels.videoReenrichStale', {
      defaultValue: 'Refresh Stale Metadata',
    });
  },
  get video_clean_youtube_episodes() {
    return i18nT('automations.format.actionLabels.videoCleanYoutubeEpisodes', {
      defaultValue: 'Clean Old YouTube Episodes',
    });
  },
  get metasync_refresh_charts() {
    return i18nT('automations.format.actionLabels.metasyncRefreshCharts', {
      defaultValue: 'Refresh MetaSync Charts',
    });
  },
  get personalized_pipeline() {
    return i18nT('automations.format.actionLabels.personalizedPipeline', {
      defaultValue: 'Personalized Playlist Pipeline',
    });
  },
  get import_lastfm_listening() {
    return i18nT('automations.format.actionLabels.importLastfmListening', {
      defaultValue: 'Import Last.fm Listening',
    });
  },
  get import_listenbrainz_listening() {
    return i18nT('automations.format.actionLabels.importListenbrainzListening', {
      defaultValue: 'Import ListenBrainz Listening',
    });
  },
  get apply_quality_upgrades() {
    return i18nT('automations.format.actionLabels.applyQualityUpgrades', {
      defaultValue: 'Apply Quality Upgrades',
    });
  },
  get seeding_sweep() {
    return i18nT('automations.format.actionLabels.seedingSweep', { defaultValue: 'Seeding Sweep' });
  },
  get deep_scan_library() {
    return i18nT('automations.format.actionLabels.deepScanLibrary', {
      defaultValue: 'Deep Scan Library',
    });
  },
  get run_script() {
    return i18nT('automations.format.actionLabels.runScript', { defaultValue: 'Run Script' });
  },
  get complete_incomplete_albums() {
    return i18nT('automations.format.actionLabels.completeIncompleteAlbums', {
      defaultValue: 'Complete Incomplete Albums',
    });
  },
  get search_and_download() {
    return i18nT('automations.format.actionLabels.searchAndDownload', {
      defaultValue: 'Search & Download',
    });
  },
  get video_purge_recycle_bin() {
    return i18nT('automations.format.actionLabels.videoPurgeRecycleBin', {
      defaultValue: 'Empty Recycle Bin',
    });
  },
  get player_notify_library() {
    return i18nT('automations.format.actionLabels.playerNotifyLibrary', {
      defaultValue: 'Player Notifications',
    });
  },
  get video_rss_sync() {
    return i18nT('automations.format.actionLabels.videoRssSync', {
      defaultValue: 'RSS Sync (Instant Grabs)',
    });
  },
  get video_extto_fresh_refresh() {
    return i18nT('automations.format.actionLabels.videoExttoFreshRefresh', {
      defaultValue: 'Refresh Fresh Releases',
    });
  },
  get video_import_lists() {
    return i18nT('automations.format.actionLabels.videoImportLists', {
      defaultValue: 'Sync Import Lists',
    });
  },
  get video_seeding_sweep() {
    return i18nT('automations.format.actionLabels.videoSeedingSweep', {
      defaultValue: 'Seeding Sweep',
    });
  },
  get video_clean_search_history() {
    return i18nT('automations.format.actionLabels.videoCleanSearchHistory', {
      defaultValue: 'Clean Search History',
    });
  },
  get video_clean_completed_downloads() {
    return i18nT('automations.format.actionLabels.videoCleanCompletedDownloads', {
      defaultValue: 'Clean Completed Downloads',
    });
  },
  get video_full_cleanup() {
    return i18nT('automations.format.actionLabels.videoFullCleanup', {
      defaultValue: 'Full Cleanup',
    });
  },
  get video_backup_database() {
    return i18nT('automations.format.actionLabels.videoBackupDatabase', {
      defaultValue: 'Backup Database',
    });
  },
  get video_apply_overlays() {
    return i18nT('automations.format.actionLabels.videoApplyOverlays', {
      defaultValue: 'Apply Overlays',
    });
  },
  get video_sync_collections() {
    return i18nT('automations.format.actionLabels.videoSyncCollections', {
      defaultValue: 'Sync Collections',
    });
  },
  get video_clean_plex_images() {
    return i18nT('automations.format.actionLabels.videoCleanPlexImages', {
      defaultValue: 'Clean Up Plex Images',
    });
  },
  get video_run_repair_job() {
    return i18nT('automations.format.actionLabels.videoRunRepairJob', {
      defaultValue: 'Run Maintenance Job',
    });
  },
  get games_process_wishlist() {
    return i18nT('automations.format.actionLabels.gamesProcessWishlist', {
      defaultValue: 'Process Games Wishlist',
    });
  },
  get games_clean_wishlist() {
    return i18nT('automations.format.actionLabels.gamesCleanWishlist', {
      defaultValue: 'Clean Up Games Wishlist',
    });
  },
  get games_scan_watchlist() {
    return i18nT('automations.format.actionLabels.gamesScanWatchlist', {
      defaultValue: 'Scan Games Watchlist',
    });
  },
  get games_seeding_sweep() {
    return i18nT('automations.format.actionLabels.gamesSeedingSweep', {
      defaultValue: 'Games Seeding Sweep',
    });
  },
  get games_clean_downloads() {
    return i18nT('automations.format.actionLabels.gamesCleanDownloads', {
      defaultValue: 'Clean Up Game Downloads',
    });
  },
  get games_backup_saves() {
    return i18nT('automations.format.actionLabels.gamesBackupSaves', {
      defaultValue: 'Backup Game Saves',
    });
  },
  get games_sync_dats() {
    return i18nT('automations.format.actionLabels.gamesSyncDats', {
      defaultValue: 'Sync Game Catalogs (DATs)',
    });
  },
  get games_audit_health() {
    return i18nT('automations.format.actionLabels.gamesAuditHealth', {
      defaultValue: 'Games Library Health Audit',
    });
  },
};

export function formatAction(
  type: string | null | undefined,
  blockLabel?: (type: string) => string | undefined,
): string {
  return ACTION_LABELS[type ?? ''] ?? blockLabel?.(type ?? '') ?? humanizeType(type);
}

/**
 * The facts under a card name.
 *
 * `paused` is the side's master switch. Without it this function computed
 * "Next: in 3h" and "Listening" from `enabled` and the trigger type alone —
 * so with automations paused every card advertised a countdown that would
 * never fire and claimed to be listening for events it would ignore. The
 * engine skips the slot (`run_automation`, the master check) but keeps the
 * schedule alive, so the stored `next_run` is real; what is false is the
 * implication that it will run. A paused card says paused, and says nothing
 * about a next run.
 *
 * Manual Run still works while paused (it passes `skip_delay`, which bypasses
 * the master check), so the Run button is NOT part of this lie and stays.
 */
export function automationMeta(
  a: Automation,
  now: number = Date.now(),
  paused = false,
): {
  lastRun?: string;
  nextRun?: string;
  listening: boolean;
  paused: boolean;
  runs?: number;
  error?: string;
  result?: AutomationOutcome;
} {
  const enabled = a.enabled === true || a.enabled === 1;
  const timer = isTimerTrigger(a.trigger_type);
  // A disabled automation is already off on its own account; "paused" is only
  // worth saying about one that WOULD otherwise be doing something.
  const heldByMaster = paused && enabled;
  return {
    lastRun: a.last_run ? timeAgo(a.last_run, now) : undefined,
    nextRun: a.next_run && enabled && timer && !paused ? timeUntil(a.next_run, now) : undefined,
    // Event-driven automations advertise that they are armed; timer ones show
    // a countdown instead, so the two are mutually exclusive.
    listening: !timer && enabled && !paused,
    paused: heldByMaster,
    runs: a.run_count || undefined,
    error: a.last_error || undefined,
    // An error replaces the result summary rather than joining it.
    // `?? undefined` because lastResultFacts returns null for "nothing worth
    // showing", while every other field here uses undefined for absent.
    // Prefer a sentence over the handler's raw dict keys; falls back to them.
    result: a.last_error
      ? undefined
      : (automationOutcome(a.action_type, a.last_result) ?? undefined),
  };
}

/**
 * The schedule line on a card's face.
 *
 * `automationMeta` answers "what should the meta line say"; this answers the
 * one question the card is asked most — *when does this next happen* — as a
 * single state word plus a label, so the same fact can be coloured, filtered
 * and read at a glance instead of being inferred from which of three optional
 * meta fragments happens to be present.
 *
 * The order is a precedence, not a list: a run in flight outranks everything
 * (it IS happening), then the two ways an automation can be held — its own
 * switch, then the side's — and only after that does a stored `next_run` mean
 * anything. That is the same order the engine itself applies.
 *
 * `due` rather than `overdue`: the scheduler arms `next_run` and picks the row
 * up on its next pass, so a timestamp a moment in the past is normal operation,
 * not a fault. Nothing here claims to know how late is late.
 */
export type AutomationScheduleState =
  | 'running'
  | 'off'
  | 'paused'
  | 'due'
  | 'waiting'
  | 'unscheduled'
  | 'listening';

export interface AutomationSchedule {
  state: AutomationScheduleState;
  label: string;
  /** The bare countdown ("in 2h") of a waiting timer, without the "Next " lead —
   *  the card's tag shows this alone; absent for every other state. */
  countdown?: string;
  /** The label is a live countdown, so the card must re-render each second. */
  ticking: boolean;
}

export function automationSchedule(
  a: Automation,
  now: number = Date.now(),
  paused = false,
  running = false,
): AutomationSchedule {
  if (running)
    return {
      state: 'running',
      label: i18nT('automations.format.schedule.state.running', { defaultValue: 'Running now' }),
      ticking: false,
    };
  const enabled = a.enabled === true || a.enabled === 1;
  if (!enabled)
    return {
      state: 'off',
      label: i18nT('automations.format.schedule.state.off', { defaultValue: 'Switched off' }),
      ticking: false,
    };
  if (paused)
    return {
      state: 'paused',
      label: i18nT('automations.format.schedule.state.paused', { defaultValue: 'Paused' }),
      ticking: false,
    };
  if (!isTimerTrigger(a.trigger_type))
    return {
      state: 'listening',
      label: i18nT('automations.format.schedule.state.listening', { defaultValue: 'Listening' }),
      ticking: false,
    };
  // A timer automation with no armed next_run has not been picked up by the
  // scheduler yet — usually the seconds after it was created or re-triggered.
  if (!a.next_run)
    return {
      state: 'unscheduled',
      label: i18nT('automations.format.schedule.state.unscheduled', {
        defaultValue: 'Not scheduled yet',
      }),
      ticking: false,
    };
  if (parseServerTime(a.next_run) <= now)
    return {
      state: 'due',
      label: i18nT('automations.format.schedule.state.due', { defaultValue: 'Due now' }),
      ticking: false,
    };
  const when = timeUntil(a.next_run, now);
  return {
    state: 'waiting',
    label: i18nT('automations.format.schedule.next', {
      when,
      defaultValue: 'Next {{when}}',
    }),
    countdown: when,
    ticking: true,
  };
}

/**
 * Label for a type that the static maps do not cover — video triggers,
 * monthly_time, webhook_received and anything shipped later.
 *
 * Mirrors _findBlockDef: searches triggers, then actions, then notifications,
 * and returns the first match. Returns undefined so callers fall through to
 * humanizeType, which is the vanilla precedence (map, then block def, then
 * humanized).
 */
export function blockLabelLookup(
  blocks: AutomationBlocks | undefined,
): (type: string) => string | undefined {
  return (type: string) => {
    if (!blocks || !type) return undefined;
    for (const category of BLOCK_CATEGORIES) {
      const found = blocks[category]?.find((b) => b.type === type);
      if (found?.label) return found.label;
    }
    return undefined;
  };
}
