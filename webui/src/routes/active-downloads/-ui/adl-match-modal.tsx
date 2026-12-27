/**
 * Match & import: tell SoulSync what a download it didn't send is.
 *
 * Pick the type, search the catalogue that type lives in, pick the match. The
 * download is then handed to the same tracking a grab of that thing writes,
 * so it shows on the downloads page and imports like any other download of
 * its type. Nothing about the import itself is new.
 */

import type { TFunction } from 'i18next';

import { useCallback, useEffect, useRef, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';
import { searchAudiobooks } from '@/routes/audiobooks/-audiobooks.api';
import { searchGamesCatalog } from '@/routes/games/-games.api';
import { searchImportAlbums, searchImportTracks } from '@/routes/import/-import.api';

import type { MatchFiles, MatchKind, MatchOutcome, SoulseekFolder } from '../-adl.api';

import {
  adoptAudiobook,
  adoptGame,
  gameMatchSystems,
  adoptVideo,
  fetchMatchFiles,
  fetchMatchSuggestion,
  matchMusic,
  searchVideoTitles,
} from '../-adl.api';
import styles from './adl-match.module.css';

export interface MatchTarget {
  client: 'torrent' | 'usenet' | 'soulseek';
  /** the client's job id; empty for a soulseek folder, which is its files */
  id: string;
  /** the release name the client shows, or the soulseek folder's name */
  name: string;
  size: number;
  /** soulseek: the folder's peer and every transfer in it */
  folder?: SoulseekFolder;
}

/** The soulseek extras each side's route takes, when the target is a folder. */
function soulseekNames(t: MatchTarget) {
  return t.folder
    ? { username: t.folder.username, files: t.folder.files.map((f) => f.filename) }
    : {};
}

function kinds(t: TFunction): { kind: MatchKind; label: string }[] {
  return [
    { kind: 'game', label: t('downloads.matchModal.kind.game', { defaultValue: 'Game' }) },
    { kind: 'album', label: t('downloads.matchModal.kind.album', { defaultValue: 'Album' }) },
    { kind: 'track', label: t('downloads.matchModal.kind.track', { defaultValue: 'Track' }) },
    { kind: 'movie', label: t('downloads.matchModal.kind.movie', { defaultValue: 'Movie' }) },
    {
      kind: 'episode',
      label: t('downloads.matchModal.kind.episode', { defaultValue: 'Episode' }),
    },
    { kind: 'season', label: t('downloads.matchModal.kind.season', { defaultValue: 'Season' }) },
    // a whole-show pack: every file is matched to its episode by its name (#2755)
    {
      kind: 'series',
      label: t('downloads.matchModal.kind.series', { defaultValue: 'Whole show' }),
    },
    {
      kind: 'audiobook',
      label: t('downloads.matchModal.kind.audiobook', { defaultValue: 'Audiobook' }),
    },
  ];
}

function searches(t: TFunction): Record<MatchKind, string> {
  return {
    game: t('downloads.matchModal.search.game', { defaultValue: 'Search the game catalog' }),
    album: t('downloads.matchModal.search.metadata', {
      defaultValue: 'Search your metadata source',
    }),
    track: t('downloads.matchModal.search.metadata', {
      defaultValue: 'Search your metadata source',
    }),
    movie: t('downloads.matchModal.search.tmdb', { defaultValue: 'Search TMDB' }),
    episode: t('downloads.matchModal.search.tmdbShow', {
      defaultValue: 'Search TMDB for the show',
    }),
    season: t('downloads.matchModal.search.tmdbShow', {
      defaultValue: 'Search TMDB for the show',
    }),
    series: t('downloads.matchModal.search.tmdbShow', {
      defaultValue: 'Search TMDB for the show',
    }),
    audiobook: t('downloads.matchModal.search.audible', { defaultValue: 'Search Audible' }),
  };
}

/** One result row, whatever catalogue it came from. */
export interface Hit {
  key: string;
  title: string;
  meta: string;
  image: string | null;
  submit: (
    target: MatchTarget,
    numbers: { season: number; episode: number },
  ) => Promise<MatchOutcome>;
}

export function initials(text: string): string {
  return text
    .split(/\s+/)
    .filter((w) => /^[A-Za-z0-9]/.test(w))
    .slice(0, 2)
    .map((w) => w[0]?.toUpperCase())
    .join('');
}

export async function runSearch(kind: MatchKind, query: string, system?: string): Promise<Hit[]> {
  if (!query.trim()) return [];
  if (kind === 'game') {
    const data = await searchGamesCatalog(query, system);
    return data.results.map((g) => ({
      key: `game:${g.id}`,
      title: g.name,
      meta: [
        g.system.toUpperCase(),
        g.region,
        g.revision,
        g.owned && i18nT('downloads.matchModal.owned', { defaultValue: 'Owned' }),
      ]
        .filter(Boolean)
        .join(' · '),
      image: g.boxart_url,
      submit: (t) =>
        adoptGame({
          game_id: g.id,
          source: t.client,
          client_ref: t.id,
          username: t.folder?.username,
          filename: t.folder?.files[0]?.filename,
        }),
    }));
  }
  if (kind === 'album') {
    const data = await searchImportAlbums(query).catch(() => null);
    return (data?.albums ?? []).map((a) => ({
      key: `${a.source}:${a.id}`,
      title: a.name,
      meta: [
        a.artist,
        a.release_date?.slice(0, 4),
        a.total_tracks
          ? i18nT('downloads.matchModal.trackCount', {
              count: a.total_tracks,
              defaultValue_one: '{{count}} track',
              defaultValue_other: '{{count}} tracks',
            })
          : '',
      ]
        .filter(Boolean)
        .join(' · '),
      image: a.image_url ?? null,
      submit: (t) =>
        matchMusic({
          client: t.client,
          id: t.id,
          ...soulseekNames(t),
          kind: 'album',
          match: {
            id: a.id,
            name: a.name,
            artist: a.artist,
            source: a.source,
            image_url: a.image_url,
          },
          release_title: t.name,
        }),
    }));
  }
  if (kind === 'track') {
    const data = await searchImportTracks(query).catch(() => null);
    return (data?.tracks ?? []).map((tr) => ({
      key: `${tr.source}:${tr.id}`,
      title: tr.name,
      meta: [tr.artist, tr.album].filter(Boolean).join(' · '),
      image: tr.image_url ?? null,
      submit: (t) =>
        matchMusic({
          client: t.client,
          id: t.id,
          ...soulseekNames(t),
          kind: 'track',
          match: {
            id: tr.id,
            name: tr.name,
            artist: tr.artist,
            source: tr.source,
            image_url: tr.image_url,
            album: tr.album,
          },
          release_title: t.name,
        }),
    }));
  }
  if (kind === 'audiobook') {
    const data = await searchAudiobooks(query);
    return data.results.map((b) => ({
      key: b.asin,
      title: b.title,
      meta: [
        b.author_names.join(', '),
        b.narrator_names.length
          ? i18nT('downloads.matchModal.readBy', {
              defaultValue: 'read by {{names}}',
              names: b.narrator_names.join(', '),
            })
          : '',
        b.runtime_formatted,
      ]
        .filter(Boolean)
        .join(' · '),
      image: b.cover_url ?? null,
      submit: (t) =>
        adoptAudiobook({
          source: t.client,
          client_ref: t.id,
          ...soulseekNames(t),
          asin: b.asin,
          release_title: t.name,
          size_bytes: t.size,
        }),
    }));
  }
  const wanted = kind === 'movie' ? 'movie' : 'show';
  const hits = (await searchVideoTitles(query)).filter((h) => h.kind === wanted);
  return hits.map((h) => ({
    key: `tmdb:${h.tmdb_id}`,
    title: h.title,
    meta: [
      h.year,
      wanted === 'movie'
        ? i18nT('downloads.matchModal.metaMovie', { defaultValue: 'Movie' })
        : i18nT('downloads.matchModal.metaShow', { defaultValue: 'TV show' }),
    ]
      .filter(Boolean)
      .join(' · '),
    image: h.poster ?? null,
    submit: (t, n) =>
      adoptVideo({
        source: t.client,
        client_ref: t.id,
        ...(t.folder ? { username: t.folder.username, files: t.folder.files } : {}),
        kind: wanted,
        title: h.title,
        year: h.year,
        media_id: h.tmdb_id,
        media_source: 'tmdb',
        poster_url: h.poster,
        release_title: t.name,
        size_bytes: t.size,
        search_ctx: {
          scope:
            kind === 'movie'
              ? 'movie'
              : kind === 'season'
                ? 'season'
                : kind === 'series'
                  ? 'series'
                  : 'episode',
          title: h.title,
          year: h.year,
          season: kind === 'movie' || kind === 'series' ? null : n.season,
          episode: kind === 'episode' ? n.episode : null,
        },
      }),
  }));
}

/** a chosen match, before it is sent: what the bulk list holds per download. */
export interface PickedMatch {
  hit: Hit;
  kind: MatchKind;
  season: number;
  episode: number;
}

/** SoulSync's own best guess for a download: the type and search the release
 * name suggests, and the top result. null pick when nothing was found. */
function gameQuery(name: string) {
  return name
    .replace(/\.(iso|zip|7z|rar|chd|bin|cue|rom|nes|sfc|gba|nsp|xci|rvz|gcz|wbfs|cso)$/i, '')
    .replace(/[._]+/g, ' ')
    .trim();
}

export async function guessMatch(
  target: MatchTarget,
  preferGame = false,
): Promise<PickedMatch | null> {
  if (preferGame) {
    const hits = await runSearch('game', gameQuery(target.name));
    if (hits.length !== 1 || target.folder) return null;
    return { hit: hits[0], kind: 'game', season: 1, episode: 1 };
  }
  const guess = await fetchMatchSuggestion(target.name);
  if (!guess.kind) return null;
  const hits = await runSearch(guess.kind, guess.query).catch(() => []);
  if (!hits.length) return null;
  return { hit: hits[0], kind: guess.kind, season: guess.season ?? 1, episode: guess.episode ?? 1 };
}

export function AdlMatchModal({
  target,
  onClose,
  onMatched,
  onPick,
  preferGame = false,
}: {
  preferGame?: boolean;
  target: MatchTarget | null;
  onClose: () => void;
  /** called after SoulSync accepted the match */
  onMatched: (message: string) => void;
  /** pick only: hand the chosen match back instead of sending it (bulk review) */
  onPick?: (pick: PickedMatch) => void;
}) {
  const { t } = useTranslation();
  const [kind, setKind] = useState<MatchKind | null>(null);
  const [query, setQuery] = useState('');
  const [season, setSeason] = useState(1);
  const [episode, setEpisode] = useState(1);
  const [hits, setHits] = useState<Hit[]>([]);
  const [searching, setSearching] = useState(false);
  const [searched, setSearched] = useState(false);
  const [picked, setPicked] = useState('');
  const [files, setFiles] = useState<MatchFiles | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  // the latest search wins: a slow catalogue must not paint over a newer answer
  const searchId = useRef(0);
  const [system, setSystem] = useState('');
  const [systems, setSystems] = useState<{ code: string; name: string }[]>([]);
  const [file, setFile] = useState('');
  useEffect(() => {
    if (target && kind === 'game') {
      void gameMatchSystems()
        .then((data) => setSystems(data.systems))
        .catch(() => setSystems([]));
    }
  }, [target, kind]);

  const search = useCallback(
    async (forKind: MatchKind | null, text: string, code?: string) => {
      const id = ++searchId.current;
      setPicked('');
      setError('');
      if (!forKind || !text.trim()) {
        setSearching(false);
        setHits([]);
        setSearched(false);
        return;
      }
      setSearching(true);
      setHits([]);
      const found = await runSearch(forKind, text, code).catch(() => {
        if (id === searchId.current)
          setError(
            t('downloads.matchModal.searchFailed', {
              defaultValue: 'Catalog search failed. Check your setup and try again.',
            }),
          );
        return [];
      });
      if (id !== searchId.current) return;
      setHits(found);
      setSearched(true);
      setSearching(false);
    },
    [t],
  );

  useEffect(() => {
    if (!target) return;
    let live = true;
    const initialSearch = ++searchId.current;
    setSearching(false);
    setSystem('');
    setFile(target.folder?.files.length === 1 ? (target.folder.files[0]?.filename ?? '') : '');
    setKind(preferGame ? 'game' : null);
    setQuery(target.name);
    setHits([]);
    setSearched(false);
    setPicked('');
    setError('');
    setFiles(null);
    if (preferGame) {
      const title = gameQuery(target.name);
      setQuery(title);
      void search('game', title);
    } else
      void fetchMatchSuggestion(target.name).then((guess) => {
        if (!live || searchId.current !== initialSearch) return;
        setKind(guess.kind);
        setQuery(guess.query);
        if (guess.season != null) setSeason(guess.season);
        if (guess.episode != null) setEpisode(guess.episode);
        void search(guess.kind, guess.query);
      });
    void fetchMatchFiles(target.client, target.id, target.folder).then((found) => {
      if (live) setFiles(found);
    });
    return () => {
      live = false;
    };
  }, [target, search, preferGame]);

  const chooseKind = (next: MatchKind) => {
    setKind(next);
    setError('');
    void search(next, query, system);
  };

  const chosen = hits.find((h) => h.key === picked) ?? null;

  const submit = async () => {
    if (!target || !chosen || busy) return;
    const hit: Hit =
      kind === 'game' && target.folder
        ? {
            ...chosen,
            submit: (t, numbers) =>
              chosen.submit(
                {
                  ...t,
                  folder: t.folder && {
                    ...t.folder,
                    files: t.folder.files.filter((f) => f.filename === file),
                  },
                },
                numbers,
              ),
          }
        : chosen;
    if (onPick) {
      if (kind) onPick({ hit, kind, season, episode });
      return;
    }
    setBusy(true);
    setError('');
    const outcome = await hit.submit(target, { season, episode });
    setBusy(false);
    if (!outcome.ok) {
      setError(outcome.error);
      return;
    }
    onMatched(
      t('downloads.matchModal.matchedToast', {
        defaultValue: 'Matched to {{title}}. It imports once the download is complete.',
        title: chosen.title,
      }),
    );
  };

  const needsSeason = kind === 'episode' || kind === 'season';
  const searchLabel = searches(t);

  return (
    <DialogFrame
      open={target !== null}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      className={styles.popup}
    >
      <DialogHeader
        title={t('downloads.matchModal.title', { defaultValue: 'What is this download?' })}
        closeLabel={t('common.action.close', { defaultValue: 'Close' })}
      >
        <span className={styles.eyebrow}>
          {t('downloads.matchModal.matchImport', { defaultValue: 'Match & import' })}
        </span>
        <span className={styles.raw} title={target?.name}>
          {target?.name}
        </span>
      </DialogHeader>
      <DialogBody>
        <div className={styles.body}>
          <div className={styles.section}>
            <span className={styles.label} id="adl-match-type">
              {t('downloads.matchModal.type', { defaultValue: 'Type' })}
            </span>
            <div className={styles.types} role="radiogroup" aria-labelledby="adl-match-type">
              {kinds(t).map((k) => (
                <button
                  key={k.kind}
                  type="button"
                  role="radio"
                  aria-checked={kind === k.kind}
                  className={styles.type}
                  data-on={kind === k.kind || undefined}
                  onClick={() => chooseKind(k.kind)}
                >
                  {k.label}
                </button>
              ))}
            </div>
          </div>

          <form
            className={styles.section}
            onSubmit={(event) => {
              event.preventDefault();
              void search(kind, query, system);
            }}
          >
            {kind === 'game' && (
              <>
                <select
                  className={styles.input}
                  aria-label={t('downloads.matchModal.gameSystem', { defaultValue: 'Game system' })}
                  value={system}
                  onChange={(event) => {
                    setSystem(event.target.value);
                    void search(kind, query, event.target.value);
                  }}
                >
                  <option value="">
                    {t('downloads.matchModal.allSystems', { defaultValue: 'All systems' })}
                  </option>
                  {systems.map((s) => (
                    <option key={s.code} value={s.code}>
                      {s.name}
                    </option>
                  ))}
                </select>
                {target?.folder && target.folder.files.length > 1 && (
                  <select
                    className={styles.input}
                    aria-label={t('downloads.matchModal.gameFile', { defaultValue: 'Game file' })}
                    value={file}
                    onChange={(event) => setFile(event.target.value)}
                  >
                    <option value="">
                      {t('downloads.matchModal.chooseGameFile', {
                        defaultValue: 'Choose a game file',
                      })}
                    </option>
                    {target.folder.files.map((f) => (
                      <option key={f.filename}>{f.filename}</option>
                    ))}
                  </select>
                )}
              </>
            )}
            <label className={styles.label} htmlFor="adl-match-query">
              {kind
                ? searchLabel[kind]
                : t('downloads.matchModal.pickType', { defaultValue: 'Pick a type to search' })}
            </label>
            <div className={styles.searchRow}>
              <input
                id="adl-match-query"
                type="search"
                className={styles.input}
                value={query}
                onChange={(event) => setQuery(event.target.value)}
              />
              {needsSeason ? (
                <>
                  <label className={styles.number}>
                    <span>{t('downloads.matchModal.season', { defaultValue: 'Season' })}</span>
                    <input
                      type="number"
                      min={0}
                      value={season}
                      onChange={(event) => setSeason(Number(event.target.value) || 0)}
                    />
                  </label>
                  {kind === 'episode' ? (
                    <label className={styles.number}>
                      <span>{t('downloads.matchModal.episode', { defaultValue: 'Episode' })}</span>
                      <input
                        type="number"
                        min={1}
                        value={episode}
                        onChange={(event) => setEpisode(Number(event.target.value) || 1)}
                      />
                    </label>
                  ) : null}
                </>
              ) : null}
              <button type="submit" className={styles.secondary} disabled={!kind}>
                {t('downloads.matchModal.searchButton', { defaultValue: 'Search' })}
              </button>
            </div>
          </form>

          <div
            className={styles.results}
            role="radiogroup"
            aria-label={t('downloads.matchModal.matches', { defaultValue: 'Matches' })}
          >
            {searching ? (
              <p className={styles.note}>
                {t('downloads.matchModal.searching', { defaultValue: 'Searching…' })}
              </p>
            ) : null}
            {!searching && searched && hits.length === 0 ? (
              <p className={styles.note}>
                {t('downloads.matchModal.nothingFound', {
                  defaultValue: 'Nothing found. Try fewer words, or another type.',
                })}
              </p>
            ) : null}
            {!searching
              ? hits.map((hit) => (
                  <button
                    key={hit.key}
                    type="button"
                    role="radio"
                    aria-checked={picked === hit.key}
                    className={styles.hit}
                    data-on={picked === hit.key || undefined}
                    onClick={() => setPicked(hit.key)}
                  >
                    {hit.image ? (
                      <img className={styles.art} src={hit.image} alt="" />
                    ) : (
                      <span className={styles.art} aria-hidden="true">
                        {initials(hit.title)}
                      </span>
                    )}
                    <span className={styles.hitText}>
                      <span className={styles.hitTitle}>{hit.title}</span>
                      {hit.meta ? <span className={styles.hitMeta}>{hit.meta}</span> : null}
                    </span>
                    <span className={styles.radio} aria-hidden="true" />
                  </button>
                ))
              : null}
          </div>

          {files ? (
            <div className={styles.files} data-ok={files.visible || undefined}>
              <span className={styles.filesTitle}>
                {files.visible
                  ? t('downloads.matchModal.filesVisible', {
                      defaultValue: 'SoulSync can see the files',
                    })
                  : t('downloads.matchModal.filesHidden', {
                      defaultValue: "SoulSync can't see the files yet",
                    })}
              </span>
              <span className={styles.filesPath}>
                {files.visible
                  ? t('downloads.matchModal.filesCopied', {
                      defaultValue:
                        'They are copied for the import, so the download keeps seeding.',
                    })
                  : t('downloads.matchModal.filesWaiting', {
                      defaultValue:
                        'The client reports {{path}}. The import waits until that folder is visible to SoulSync.',
                      path:
                        files.reportedPath ||
                        t('downloads.matchModal.noFolderYet', { defaultValue: 'no folder yet' }),
                    })}
              </span>
            </div>
          ) : null}

          {error ? (
            <p className={styles.error} role="alert">
              {error}
            </p>
          ) : null}
        </div>
      </DialogBody>
      <DialogFooter>
        <button type="button" className={styles.ghost} onClick={onClose}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
        <button
          type="button"
          className={styles.primary}
          disabled={!chosen || busy || (kind === 'game' && !!target?.folder && !file)}
          onClick={() => void submit()}
        >
          {busy
            ? t('downloads.matchModal.matching', { defaultValue: 'Matching…' })
            : !chosen
              ? t('downloads.matchModal.pickMatch', { defaultValue: 'Pick a match' })
              : onPick
                ? t('downloads.matchModal.useMatch', { defaultValue: 'Use this match' })
                : t('downloads.matchModal.matchImport', { defaultValue: 'Match & import' })}
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}
