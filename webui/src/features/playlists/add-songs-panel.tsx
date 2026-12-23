/**
 * "add songs" inside one of your playlists: search, see what you've been
 * playing, and add with one tap, without leaving the playlist.
 *
 * the search is the search page's own (/api/enhanced-search, every source).
 * before you type it shows your recent plays, the songs you're most likely to
 * be reaching for. a row the playlist already has says so instead of offering
 * a second copy. the cover plays a sample first, so you can hear it before
 * adding it (#1933).
 */

import { useEffect, useMemo, useRef, useState } from 'react';

import { useTranslation } from '@/i18n';
import { thumb } from '@/platform/artwork-thumb';
import { streamSearchTrack } from '@/routes/search/-search.actions';
import { fetchEnhancedSearch } from '@/routes/search/-search.api';

import type { SongCandidate } from './add-songs';

import { candidatesFromRecent, candidatesFromSearch, songDuration, songKey } from './add-songs';
import { type SuggestedTrack, addToUserPlaylist, fetchPlaylistSuggestions } from './user-playlists';

export interface AddSongsPanelProps {
  playlistId: number;
  playlistName: string;
  /** what's in it now, for the rows' "in playlist" state */
  existing: readonly { track_name?: string; artist_name?: string }[];
  /** something was added: the playlist refetches */
  onAdded: () => void;
  onClose: () => void;
}

const SEARCH_DEBOUNCE_MS = 350;

type RowState = 'idle' | 'adding' | 'added' | 'in';

function SongRow({
  song,
  state,
  onAdd,
  note,
}: {
  song: SongCandidate;
  state: RowState;
  onAdd: () => void;
  /** #2550: "In your library" on a suggestion you already own */
  note?: string;
}) {
  const { t } = useTranslation();
  const done = state === 'added' || state === 'in';
  return (
    <div className={`as-row${done ? ' as-row--done' : ''}`}>
      <button
        type="button"
        className="as-cover"
        aria-label={t('common.playlists.addSongs.playSampleOf', {
          defaultValue: 'Play a sample of {{track}}',
          track: song.track_name,
        })}
        title={t('common.playlists.addSongs.playSample', { defaultValue: 'Play a sample' })}
        onClick={() =>
          void streamSearchTrack({
            name: song.track_name,
            artist: song.artist_name,
            album: song.album_name || undefined,
            duration_ms: song.duration_ms || undefined,
          })
        }
      >
        {song.image_url ? (
          <img className="as-art" src={thumb(song.image_url, 'card')} alt="" loading="lazy" />
        ) : (
          <span className="as-art as-art--blank" aria-hidden="true">
            ♪
          </span>
        )}
        <span className="as-play" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="16" height="16">
            <path d="M8 5.5v13l11-6.5z" fill="currentColor" />
          </svg>
        </span>
      </button>
      <span className="as-text">
        <span className="as-title">{song.track_name}</span>
        <span className="as-sub">
          {song.artist_name}
          {song.album_name ? ` · ${song.album_name}` : ''}
          {note ? <span className="as-note-tag"> · {note}</span> : null}
        </span>
      </span>
      <span className="as-dur">{songDuration(song.duration_ms)}</span>
      <button
        type="button"
        className={`as-add as-add--${state}`}
        disabled={state !== 'idle'}
        aria-label={
          done
            ? t('common.playlists.addSongs.inThisPlaylist', {
                defaultValue: '{{track}} is in this playlist',
                track: song.track_name,
              })
            : t('common.playlists.addSongs.addToThisPlaylist', {
                defaultValue: 'Add {{track}} to this playlist',
                track: song.track_name,
              })
        }
        onClick={onAdd}
      >
        {state === 'adding' ? (
          <span className="as-spin" aria-hidden="true" />
        ) : done ? (
          <svg viewBox="0 0 24 24" width="14" height="14" aria-hidden="true">
            <path
              d="m5 12.5 4.2 4.2L19 7"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.6"
              strokeLinecap="round"
              strokeLinejoin="round"
            />
          </svg>
        ) : null}
        {state === 'adding'
          ? null
          : state === 'added'
            ? t('common.playlists.addSongs.added', { defaultValue: 'Added' })
            : state === 'in'
              ? t('common.playlists.addSongs.inPlaylist', { defaultValue: 'In playlist' })
              : t('common.playlists.add', { defaultValue: 'Add' })}
      </button>
    </div>
  );
}

type SuggestedCandidate = SongCandidate & { in_library: boolean; reason?: string | null };

/** suggestions as rows: one per song, keyed like the rest of the panel */
export function suggestionCandidates(tracks: readonly SuggestedTrack[]): SuggestedCandidate[] {
  const seen = new Set<string>();
  const out: SuggestedCandidate[] = [];
  for (const track of tracks) {
    if (!track.track_name || !track.artist_name) continue;
    const key = songKey(track.track_name, track.artist_name);
    if (seen.has(key)) continue;
    seen.add(key);
    out.push({ ...track, key });
  }
  return out;
}

export function AddSongsPanel({
  playlistId,
  playlistName,
  existing,
  onAdded,
  onClose,
}: AddSongsPanelProps) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<SongCandidate[] | null>(null);
  const [recent, setRecent] = useState<SongCandidate[] | null>(null);
  // #2550: from the playlist's own artists and the ones like them
  const [suggested, setSuggested] = useState<SuggestedCandidate[] | null>(null);
  const [basedOn, setBasedOn] = useState<string[]>([]);
  // the next page of suggestions, null when there isn't one
  const [nextPage, setNextPage] = useState<number | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  // #2726: an empty playlist's suggestions come from what you play most
  const [fromListening, setFromListening] = useState(false);
  const [searching, setSearching] = useState(false);
  const [failed, setFailed] = useState(false);
  // added in this panel, by key: the refetch confirms them, this paints them now
  const [added, setAdded] = useState<Record<string, RowState>>({});
  const inputRef = useRef<HTMLInputElement>(null);

  const have = useMemo(
    () =>
      new Set(existing.map((track) => songKey(track.track_name ?? '', track.artist_name ?? ''))),
    [existing],
  );

  useEffect(() => {
    inputRef.current?.focus();
    let live = true;
    fetch('/api/stats/recent?limit=50')
      .then((r) => r.json())
      .then((data: { success?: boolean; tracks?: unknown[] }) => {
        if (live) setRecent(data?.success ? candidatesFromRecent(data.tracks as never) : []);
      })
      .catch(() => live && setRecent([]));
    fetchPlaylistSuggestions(playlistId)
      .then((data) => {
        if (!live) return;
        setBasedOn(data.based_on);
        setFromListening(data.from_listening);
        setSuggested(suggestionCandidates(data.tracks));
        setNextPage(data.more ? 1 : null);
      })
      .catch(() => live && setSuggested([]));
    return () => {
      live = false;
    };
  }, [playlistId]);

  useEffect(() => {
    const q = query.trim();
    if (!q) {
      setResults(null);
      setSearching(false);
      setFailed(false);
      return;
    }
    const controller = new AbortController();
    setSearching(true);
    const timer = setTimeout(() => {
      fetchEnhancedSearch(q, 'auto', controller.signal)
        .then((data) => {
          setResults(candidatesFromSearch(data.spotify_tracks));
          setFailed(false);
        })
        .catch((err: unknown) => {
          if ((err as { name?: string })?.name === 'AbortError') return;
          setFailed(true);
          setResults([]);
        })
        .finally(() => {
          if (!controller.signal.aborted) setSearching(false);
        });
    }, SEARCH_DEBOUNCE_MS);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  const showMore = async () => {
    if (nextPage === null || loadingMore) return;
    setLoadingMore(true);
    try {
      const data = await fetchPlaylistSuggestions(playlistId, nextPage);
      setSuggested((cur) => suggestionCandidates([...(cur ?? []), ...data.tracks]));
      setNextPage(data.more ? nextPage + 1 : null);
    } catch {
      window.showToast?.(
        t('common.playlists.addSongs.noMoreSuggestions', {
          defaultValue: 'No more suggestions right now',
        }),
        'error',
      );
    } finally {
      setLoadingMore(false);
    }
  };

  const stateOf = (song: SongCandidate): RowState =>
    added[song.key] ?? (have.has(song.key) ? 'in' : 'idle');

  const add = async (song: SongCandidate & { in_library?: boolean; reason?: string | null }) => {
    setAdded((m) => ({ ...m, [song.key]: 'adding' }));
    try {
      const { key: _key, in_library: _owned, reason: _why, ...track } = song;
      const result = await addToUserPlaylist(playlistId, [track]);
      // the server's looser match found it already there
      setAdded((m) => ({ ...m, [song.key]: result.added > 0 ? 'added' : 'in' }));
      if (result.added > 0) onAdded();
    } catch (err) {
      setAdded((m) => {
        const next = { ...m };
        delete next[song.key];
        return next;
      });
      window.showToast?.(
        err instanceof Error
          ? err.message
          : t('common.playlists.addSongs.couldNotAdd', { defaultValue: 'Could not add that song' }),
        'error',
      );
    }
  };

  // a song no search finds (#2506): added by its name, it waits as a
  // placeholder and is matched like any other song when it turns up
  const [byName, setByName] = useState<{ open: boolean; artist: string; title: string }>({
    open: false,
    artist: '',
    title: '',
  });
  const addByName = async () => {
    const artist = byName.artist.trim();
    const title = byName.title.trim();
    if (!artist || !title) return;
    try {
      const result = await addToUserPlaylist(playlistId, [
        { track_name: title, artist_name: artist },
      ]);
      if (result.added > 0) {
        window.showToast?.(
          t('common.playlists.addSongs.addedByName', {
            defaultValue: "Added {{title}}. It's matched as soon as it turns up",
            title,
          }),
          'success',
        );
        setByName({ open: true, artist: '', title: '' });
        onAdded();
      } else {
        window.showToast?.(
          t('common.playlists.addSongs.alreadyInIt', {
            defaultValue: '{{title}} is already in it',
            title,
          }),
          'info',
        );
      }
    } catch (err) {
      window.showToast?.(
        err instanceof Error
          ? err.message
          : t('common.playlists.addSongs.couldNotAdd', { defaultValue: 'Could not add that song' }),
        'error',
      );
    }
  };

  const showing = query.trim() ? results : recent;
  const heading = query.trim()
    ? t('common.playlists.addSongs.results', { defaultValue: 'Results' })
    : t('common.playlists.addSongs.fromYourRecentPlays', {
        defaultValue: 'From your recent plays',
      });
  const suggestions = query.trim() ? [] : (suggested ?? []).filter((s) => !have.has(s.key));

  return (
    <section
      className="as-panel"
      aria-label={t('common.playlists.addSongs.addSongsTo', {
        defaultValue: 'Add songs to {{name}}',
        name: playlistName,
      })}
    >
      <div className="as-head">
        <div>
          <h3 className="as-heading">
            {t('common.playlists.addSongs.letsFindSomethingFor', {
              defaultValue: 'Let’s find something for {{name}}',
              name: playlistName,
            })}
          </h3>
          <p className="as-lede">
            {t('common.playlists.addSongs.lede', {
              defaultValue:
                'Search every source, or pick from songs like these and what you’ve been playing.',
            })}
          </p>
        </div>
        <button
          type="button"
          className="as-close"
          aria-label={t('common.playlists.addSongs.closeAddSongs', {
            defaultValue: 'Close add songs',
          })}
          onClick={onClose}
        >
          <svg viewBox="0 0 24 24" width="16" height="16" aria-hidden="true">
            <path
              d="M6 6l12 12M18 6 6 18"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
            />
          </svg>
        </button>
      </div>
      <label className="as-search">
        <svg viewBox="0 0 24 24" width="17" height="17" aria-hidden="true">
          <circle cx="11" cy="11" r="7" fill="none" stroke="currentColor" strokeWidth="2.2" />
          <path d="m20 20-3.5-3.5" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" />
        </svg>
        <input
          ref={inputRef}
          type="search"
          className="as-input"
          placeholder={t('common.playlists.addSongs.searchForSongs', {
            defaultValue: 'Search for songs',
          })}
          aria-label={t('common.playlists.addSongs.searchForSongs', {
            defaultValue: 'Search for songs',
          })}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          onKeyDown={(e) => {
            // escape clears the box first, a second one closes the panel
            if (e.key === 'Escape' && query) {
              e.stopPropagation();
              setQuery('');
            }
          }}
        />
        {searching ? <span className="as-spin as-spin--search" aria-hidden="true" /> : null}
      </label>

      <div className="as-scroll">
        {suggestions.length ? (
          <>
            <div
              className="as-section"
              title={
                basedOn.length
                  ? t('common.playlists.addSongs.basedOn', {
                      defaultValue: 'Based on {{names}}',
                      names: basedOn.join(', '),
                    })
                  : undefined
              }
            >
              {fromListening
                ? t('common.playlists.addSongs.suggestedFromListening', {
                    defaultValue: 'Suggested from what you play',
                  })
                : t('common.playlists.addSongs.suggestedForPlaylist', {
                    defaultValue: 'Suggested for this playlist',
                  })}
            </div>
            <div
              className="as-list"
              aria-label={t('common.playlists.addSongs.suggestedSongs', {
                defaultValue: 'Suggested songs',
              })}
            >
              {suggestions.map((song) => (
                <SongRow
                  key={`s-${song.key}`}
                  song={song}
                  state={stateOf(song)}
                  note={
                    [
                      song.reason,
                      song.in_library
                        ? t('common.playlists.addSongs.inYourLibrary', {
                            defaultValue: 'In your library',
                          })
                        : null,
                    ]
                      .filter(Boolean)
                      .join(' · ') || undefined
                  }
                  onAdd={() => void add(song)}
                />
              ))}
            </div>
            {nextPage !== null ? (
              <button
                type="button"
                className="mm-pill mm-pill--quiet"
                disabled={loadingMore}
                onClick={() => void showMore()}
              >
                {loadingMore
                  ? t('common.playlists.addSongs.findingMore', { defaultValue: 'Finding more…' })
                  : t('common.playlists.addSongs.moreSuggestions', {
                      defaultValue: 'More suggestions',
                    })}
              </button>
            ) : null}
          </>
        ) : null}
        <div className="as-section">{heading}</div>
        <div className="as-list" aria-busy={searching || showing === null || undefined}>
          {showing === null || (searching && !results?.length) ? (
            Array.from({ length: 4 }, (_, i) => (
              <div key={i} className="as-row as-row--skeleton" aria-hidden="true">
                <span className="as-art" />
                <span className="as-text">
                  <span className="as-bar" />
                  <span className="as-bar as-bar--short" />
                </span>
              </div>
            ))
          ) : failed ? (
            <div className="as-note">
              {t('common.playlists.addSongs.searchFailed', {
                defaultValue: 'The search didn’t come back. Try again in a moment.',
              })}
            </div>
          ) : showing.length === 0 ? (
            <div className="as-note">
              {query.trim()
                ? t('common.playlists.addSongs.nothingFoundFor', {
                    defaultValue: 'Nothing found for “{{query}}”.',
                    query: query.trim(),
                  })
                : t('common.playlists.addSongs.searchAbove', {
                    defaultValue: 'Search above to find songs to add.',
                  })}
            </div>
          ) : (
            showing.map((song) => (
              <SongRow
                key={song.key}
                song={song}
                state={stateOf(song)}
                onAdd={() => void add(song)}
              />
            ))
          )}
        </div>
      </div>
      {byName.open ? (
        <form
          className="as-section"
          aria-label={t('common.playlists.addSongs.addByName', {
            defaultValue: 'Add a song by name',
          })}
          onSubmit={(e) => {
            e.preventDefault();
            void addByName();
          }}
        >
          <label className="as-search">
            <input
              className="as-input"
              placeholder={t('common.playlists.addSongs.artist', { defaultValue: 'Artist' })}
              aria-label={t('common.playlists.addSongs.artist', { defaultValue: 'Artist' })}
              value={byName.artist}
              onChange={(e) => setByName((b) => ({ ...b, artist: e.target.value }))}
            />
          </label>
          <label className="as-search">
            <input
              className="as-input"
              placeholder={t('common.playlists.addSongs.title', { defaultValue: 'Title' })}
              aria-label={t('common.playlists.addSongs.title', { defaultValue: 'Title' })}
              value={byName.title}
              onChange={(e) => setByName((b) => ({ ...b, title: e.target.value }))}
            />
          </label>
          <button
            type="submit"
            className="mm-pill"
            disabled={!byName.artist.trim() || !byName.title.trim()}
          >
            {t('common.playlists.addSongs.addIt', { defaultValue: 'Add it' })}
          </button>
        </form>
      ) : (
        <button
          type="button"
          className="mm-pill mm-pill--quiet"
          onClick={() => setByName((b) => ({ ...b, open: true }))}
        >
          {t('common.playlists.addSongs.cantFindItAddByName', {
            defaultValue: 'Can’t find it? Add it by name',
          })}
        </button>
      )}
    </section>
  );
}
