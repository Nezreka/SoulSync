/**
 * Deezer's curated playlists, as a Discover shelf.
 *
 * Deliberately built out of the page's existing card markup (`ya-card` and its
 * parts) rather than a new one: the art-forward card styling is scoped to
 * `.discover-section`, so a shelf that uses the same classes looks like the
 * rest of the page for free and cannot drift from it.
 *
 * #2555: clicking a card opens the playlist first, the same preview search
 * shows, so you see what's in it. adding it to Playlists, downloading or
 * wishlisting its songs happen from there.
 */

import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';
import { PlaylistPreviewModal } from '@/routes/search/-ui/playlist-preview-modal';

import {
  type DeezerEditorialGenre,
  type DeezerEditorialPlaylist,
  fetchDeezerEditorial,
  fetchDeezerEditorialGenres,
  searchDeezerPlaylists,
} from '../-discover.deezer-editorial';
import { DiscoverSection } from './discover-section';

/** Genre 0 is Deezer's everything chart, and the row the shelf opens on. */
const DEFAULT_GENRE = 0;

function PlaylistCard({
  playlist,
  onOpen,
}: {
  playlist: DeezerEditorialPlaylist;
  onOpen: (p: DeezerEditorialPlaylist) => void;
}) {
  const { t } = useTranslation();
  const [failed, setFailed] = useState(false);
  const tracks = playlist.track_count;
  return (
    <button
      type="button"
      className="ya-card discover-album-card"
      title={`${playlist.title} — ${playlist.creator}`}
      aria-label={t('discover.deezerShelf.cardAria', {
        defaultValue: '{{title}} by {{creator}}, {{count}} tracks',
        title: playlist.title,
        creator: playlist.creator,
        count: tracks,
      })}
      onClick={() => onOpen(playlist)}
    >
      <div className="ya-card-img">
        {!failed && playlist.image_url && (
          <img src={playlist.image_url} alt="" loading="lazy" onError={() => setFailed(true)} />
        )}
        {(failed || !playlist.image_url) && <div className="ya-card-placeholder">♫</div>}
      </div>
      <div className="ya-card-gradient" />
      <div className="ya-card-info">
        <div className="ya-card-name">{playlist.title}</div>
        <div className="ya-card-sub">
          {`${playlist.creator}${
            tracks
              ? t('discover.deezerShelf.tracksSuffix', {
                  defaultValue: ' · {{count}} tracks',
                  count: tracks,
                })
              : ''
          }`}
        </div>
      </div>
    </button>
  );
}

export function DeezerEditorialShelf() {
  const { t } = useTranslation();
  const [genres, setGenres] = useState<DeezerEditorialGenre[]>([]);
  const [genreId, setGenreId] = useState<number>(DEFAULT_GENRE);
  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);
  const [playlists, setPlaylists] = useState<DeezerEditorialPlaylist[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let live = true;
    void fetchDeezerEditorialGenres().then((g) => {
      if (live) setGenres(g);
    });
    return () => {
      live = false;
    };
  }, []);

  useEffect(() => {
    let live = true;
    setLoading(true);
    const trimmed = query.trim();
    setSearching(trimmed.length > 0);
    // debounced, so typing does not fire a request per keystroke at Deezer
    const timer = window.setTimeout(
      () => {
        const request = trimmed ? searchDeezerPlaylists(trimmed) : fetchDeezerEditorial(genreId);
        void request.then((rows) => {
          // a genre or query switched away from mid-flight must not overwrite
          // whatever replaced it
          if (!live) return;
          setPlaylists(rows);
          setLoading(false);
        });
      },
      trimmed ? 350 : 0,
    );
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [genreId, query]);

  const [preview, setPreview] = useState<DeezerEditorialPlaylist | null>(null);

  return (
    <DiscoverSection
      id="deezer-editorial"
      title={t('discover.deezerShelf.title', { defaultValue: "From Deezer's editors" })}
      subtitle={t('discover.deezerShelf.subtitle', {
        defaultValue: "Curated playlists, straight from Deezer. Pick one to see what's in it.",
      })}
      count={playlists.length}
      loaded={!loading}
      actions={
        <div className="dz-ed-controls">
          <input
            type="search"
            className="dz-ed-search"
            value={query}
            placeholder={t('discover.deezerShelf.searchPlaceholder', {
              defaultValue: 'Search Deezer playlists…',
            })}
            aria-label={t('discover.deezerShelf.searchAria', {
              defaultValue: 'Search Deezer playlists',
            })}
            onChange={(event) => setQuery(event.target.value)}
          />
          {genres.length > 0 ? (
            <div
              className="dz-ed-genres"
              role="tablist"
              aria-label={t('discover.deezerShelf.genresAria', { defaultValue: 'Deezer genres' })}
            >
              {genres.map((g) => (
                <button
                  key={g.id}
                  type="button"
                  role="tab"
                  aria-selected={!searching && g.id === genreId}
                  className={`dz-ed-genre${!searching && g.id === genreId ? ' is-active' : ''}`}
                  onClick={() => {
                    // picking a genre leaves a search; they are two ways of
                    // asking the same row a question, not two rows
                    setQuery('');
                    setGenreId(g.id);
                  }}
                >
                  {g.name}
                </button>
              ))}
            </div>
          ) : null}
        </div>
      }
    >
      {loading && playlists.length === 0 ? (
        <div className="discover-empty">
          <p>
            {searching
              ? t('discover.deezerShelf.searching', { defaultValue: 'Searching Deezer…' })
              : t('discover.deezerShelf.loading', { defaultValue: 'Loading Deezer playlists…' })}
          </p>
        </div>
      ) : playlists.length === 0 ? (
        <div className="discover-empty">
          <p>
            {searching
              ? t('discover.deezerShelf.noMatch', {
                  defaultValue: 'No Deezer playlists match “{{query}}”.',
                  query: query.trim(),
                })
              : t('discover.deezerShelf.unreachable', {
                  defaultValue: 'Could not reach Deezer just now.',
                })}
          </p>
        </div>
      ) : (
        <div className="discover-grid">
          {playlists.map((p) => (
            <PlaylistCard key={p.id} playlist={p} onOpen={setPreview} />
          ))}
        </div>
      )}
      {preview ? (
        <PlaylistPreviewModal
          playlist={{
            id: preview.id,
            name: preview.title,
            creator: preview.creator,
            track_count: preview.track_count,
            image_url: preview.image_url,
            source: preview.source || 'deezer',
            link: preview.link,
          }}
          onClose={() => setPreview(null)}
        />
      ) : null}
    </DiscoverSection>
  );
}
