/**
 * Downloads > Filtering: what is skipped or preferred when music downloads.
 * Explicit content, a size cap and a preferred version. The genre whitelist
 * filters enrichment tags, so Library > Tags and artwork draws it
 * (GenresCard, settings-bic phase 4). Same keys, ids and saves as the old
 * Downloads tab's Filtering section.
 */

import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../../settings-store';

import {
  Btn,
  Card,
  ChipList,
  NumberField,
  Row,
  Select,
  Switch,
  TextArea,
  TextField,
} from '../../ui';
import { PREFERRED_VERSIONS, addGenre, toFloat } from '../downloads';
import { useChanged, useNumber, useValues } from './behaviour-view';

export async function resetGenres(store: SettingsStore) {
  try {
    const data = (await (await fetch('/api/genre-whitelist/defaults')).json()) as {
      genres?: string[];
    };
    if (data.genres) {
      store.set('genre_whitelist', 'genres', data.genres);
      window.showToast?.(
        i18nT('settings.downloads.filtering.toastLoadedGenres', {
          count: data.genres.length,
          defaultValue: 'Loaded {{count}} default genres',
        }),
        'success',
      );
    }
  } catch {
    window.showToast?.(
      i18nT('settings.downloads.filtering.toastLoadDefaultsFailed', {
        defaultValue: 'Failed to load defaults',
      }),
      'error',
    );
  }
}

function Genres({
  store,
  enabled,
  genres,
}: {
  store: SettingsStore;
  enabled: boolean;
  genres: string[];
}) {
  const { t } = useTranslation();
  const [search, setSearch] = useState('');
  const save = (next: string[]) => store.set('genre_whitelist', 'genres', next);
  const needle = search.toLowerCase();
  const shown = needle ? genres.filter((g) => g.toLowerCase().includes(needle)) : genres;
  return (
    <div id="genre-whitelist-container" hidden={!enabled}>
      <Row
        stack
        sub
        label={t('settings.downloads.filtering.genresKeptLabel', {
          defaultValue: 'Genres that are kept',
        })}
        htmlFor="genre-whitelist-search"
        help={t('settings.downloads.filtering.genresKeptHelp', {
          defaultValue: 'Type to find one. Press Enter to add what you typed.',
        })}
      >
        <TextField
          id="genre-whitelist-search"
          wide
          icon="search"
          placeholder={t('settings.downloads.filtering.genreSearchPlaceholder', {
            defaultValue: 'Search or add genre...',
          })}
          value={search}
          onChange={(event) => setSearch(event.target.value)}
          onKeyDown={(event) => {
            if (event.key !== 'Enter') return;
            event.preventDefault();
            const next = addGenre(genres, search);
            if (next !== genres) save(next);
            setSearch('');
          }}
        />
        <Btn small onClick={() => void resetGenres(store)}>
          {t('settings.downloads.filtering.btnResetDefaults', {
            defaultValue: 'Reset to defaults',
          })}
        </Btn>
        <span id="genre-whitelist-count">
          {enabled && genres.length
            ? t('settings.downloads.filtering.genreCount', {
                count: genres.length,
                defaultValue: '{{count}} genres',
              })
            : ''}
        </span>
      </Row>
      <Row stack sub label="">
        {enabled ? (
          <ChipList
            id="genre-whitelist-chips"
            itemAttr="data-genre"
            items={genres.length ? shown : []}
            empty={
              genres.length
                ? t('settings.downloads.filtering.genresNoMatch', {
                    defaultValue: 'Nothing matches that.',
                  })
                : t('settings.downloads.filtering.genresEmpty', {
                    defaultValue: 'No genres yet. "Reset to defaults" loads the default list.',
                  })
            }
            removeLabel={(genre) =>
              t('settings.downloads.filtering.removeGenre', {
                defaultValue: 'Remove {{name}}',
                name: genre,
              })
            }
            onRemove={(genre) => save(genres.filter((x) => x !== genre))}
          />
        ) : (
          <div id="genre-whitelist-chips" />
        )}
      </Row>
    </div>
  );
}

export function FilteringView({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const { values } = useValues(store);
  const maxMb = useNumber(store, values.maxMbPerMinute, (raw) =>
    store.set('download_source', 'max_mb_per_minute', Math.max(0, toFloat(raw, 0))),
  );
  const blocked = !values.allowExplicit;
  const cf = (key: string) => useChanged(store, 'content_filter', key); // eslint-disable-line react-hooks/rules-of-hooks
  const maxChanged = useChanged(store, 'download_source', 'max_mb_per_minute');
  const versionChanged = useChanged(store, 'soulseek', 'preferred_version');
  return (
    <>
      <Card
        title={t('settings.page.headings.explicitContent', { defaultValue: 'Explicit content' })}
        hint={t('settings.downloads.filtering.explicitHint', {
          defaultValue: 'What is done with tracks marked explicit',
        })}
      >
        <Row
          label={t('settings.downloads.filtering.allowExplicitLabel', {
            defaultValue: 'Allow explicit content in downloads',
          })}
          htmlFor="allow-explicit"
          changed={cf('allow_explicit')}
          help={t('settings.downloads.filtering.allowExplicitHelp', {
            defaultValue:
              'When off, tracks marked as explicit on Spotify are skipped during matched downloads. Manual Soulseek searches are not affected.',
          })}
        >
          <Switch
            id="allow-explicit"
            checked={values.allowExplicit}
            onChange={(event) =>
              store.set('content_filter', 'allow_explicit', event.target.checked)
            }
          />
        </Row>
        {/* #923: only meaningful while explicit content is allowed */}
        <Row
          sub
          off={blocked}
          label={t('settings.downloads.filtering.preferExplicitLabel', {
            defaultValue: 'Prefer explicit versions when matching',
          })}
          htmlFor="prefer-explicit"
          changed={cf('prefer_explicit')}
          help={t('settings.downloads.filtering.preferExplicitHelp', {
            defaultValue:
              'Files marked Explicit or Uncensored rank higher, and Clean, Censored or Radio Edit files rank lower.',
          })}
          more={t('settings.downloads.filtering.preferExplicitMore', {
            defaultValue:
              'Nothing is ever skipped: if only a clean version exists, it still downloads. Needs explicit content to be allowed.',
          })}
        >
          <Switch
            id="prefer-explicit"
            checked={values.preferExplicit}
            disabled={blocked}
            onChange={(event) =>
              store.set('content_filter', 'prefer_explicit', event.target.checked)
            }
          />
        </Row>
        {/* #2081: the hard version of the preference above */}
        <Row
          sub
          off={blocked}
          label={t('settings.downloads.filtering.neverCleanLabel', {
            defaultValue: 'Never download clean versions',
          })}
          htmlFor="exclude-clean"
          changed={cf('exclude_clean')}
          help={t('settings.downloads.filtering.neverCleanHelp', {
            defaultValue:
              'Files marked Clean, Censored, Edited or Radio Edit are never picked for a track that is not that cut itself.',
          })}
          more={t('settings.downloads.filtering.neverCleanMore', {
            defaultValue:
              'If only a clean version exists, the track waits on your Wishlist until a real one turns up. Needs explicit content to be allowed.',
          })}
        >
          <Switch
            id="exclude-clean"
            checked={values.excludeClean}
            disabled={blocked}
            onChange={(event) => store.set('content_filter', 'exclude_clean', event.target.checked)}
          />
        </Row>
      </Card>

      <Card
        title={t('settings.downloads.filtering.sizeVersionTitle', {
          defaultValue: 'Size and version',
        })}
        hint={t('settings.downloads.filtering.sizeVersionHint', {
          defaultValue: 'Which file wins when there is a choice',
        })}
      >
        <Row
          field
          label={t('settings.downloads.filtering.maxSizeLabel', {
            defaultValue: 'Maximum music download size',
          })}
          htmlFor="music-max-mb-per-minute"
          changed={maxChanged}
          help={t('settings.downloads.filtering.maxSizeHelp', {
            defaultValue: '0 turns the limit off. At 10 MB/min, a 3:30 track may be up to 35 MB.',
          })}
          more={t('settings.downloads.filtering.maxSizeMore', {
            defaultValue:
              '1 MB is 1,000,000 bytes. Oversized candidates are skipped before download. It uses the advertised duration, or the requested track length when there is none. Album releases use the album length. Sources without size or duration information cannot be checked. This does not resize existing files or limit post-processing output.',
          })}
        >
          <NumberField
            id="music-max-mb-per-minute"
            min="0"
            step="0.1"
            unit={t('settings.downloads.filtering.unitMbPerMin', { defaultValue: 'MB/min' })}
            value={maxMb.value}
            onChange={(event) => maxMb.onChange(event.target.value)}
          />
        </Row>
        <Row
          field
          label={t('settings.downloads.filtering.preferredVersionLabel', {
            defaultValue: 'Prefer a version when one exists',
          })}
          htmlFor="preferred-version"
          changed={versionChanged}
          help={t('settings.downloads.filtering.preferredVersionHelp', {
            defaultValue: 'Spotify often only carries one cut of a track.',
          })}
          more={
            <>
              {t('settings.downloads.filtering.preferredVersionMoreLead', {
                defaultValue:
                  "With a version picked here, a matching file wins over the plain one when both turn up in the same Soulseek search. Nothing is ever skipped: if that version isn't out there, the normal one downloads exactly as it does now. Off by default.",
              })}
              <br />
              <br />
              {t('settings.downloads.filtering.preferredVersionMoreRest', {
                defaultValue:
                  "Live, remix, acoustic and instrumental files are normally thrown out on sight when the source didn't ask for one. Picking any of those four here lifts that for the version you picked, so a live take of a similarly titled song can be accepted when the real track is nowhere to be found.",
              })}
            </>
          }
        >
          <Select
            id="preferred-version"
            value={values.preferredVersion}
            options={PREFERRED_VERSIONS.map((o) => ({
              value: o.value,
              label: o.label.replace(' — ', ': '),
            }))}
            onChange={(event) => store.set('soulseek', 'preferred_version', event.target.value)}
          />
        </Row>
      </Card>
    </>
  );
}

/**
 * The genre whitelist. It was on Filtering; it filters the genre tags
 * enrichment writes, not downloads, so it is drawn on Library > Tags and
 * artwork (DESIGN 3.3).
 */
export function GenresCard({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const { values } = useValues(store);
  const genreChanged = useChanged(store, 'genre_whitelist', 'enabled', 'genres');
  return (
    <Card>
      <Row
        label={t('settings.downloads.filtering.strictGenresLabel', {
          defaultValue: 'Enable strict genre filtering',
        })}
        htmlFor="genre-whitelist-enabled"
        changed={genreChanged}
        help={t('settings.downloads.filtering.strictGenresHelp', {
          defaultValue: 'When on, only genres on the list below are kept during enrichment.',
        })}
        more={t('settings.downloads.filtering.strictGenresMore', {
          defaultValue:
            'Junk tags (artist names, radio shows, playlist names) are dropped without a word. When off, all genres pass through unchanged.',
        })}
      >
        <Switch
          id="genre-whitelist-enabled"
          checked={values.genreWhitelist}
          onChange={(event) => {
            const on = event.target.checked;
            store.set('genre_whitelist', 'enabled', on);
            // the first time it is switched on with nothing in it, load the defaults
            if (on && values.genres.length === 0) void resetGenres(store);
          }}
        />
      </Row>
      <Genres store={store} enabled={values.genreWhitelist} genres={values.genres} />
      <GenreRollUp store={store} />
      <GenreSource store={store} />
    </Card>
  );
}

/** #2487: the providers in the order their genres win, the rest after them
 *  by how much SoulSync trusts each one's genres */
export const GENRE_SOURCES = [
  { value: 'discogs', label: 'Discogs' },
  { value: 'spotify', label: 'Spotify' },
  { value: 'deezer', label: 'Deezer' },
  { value: 'lastfm', label: 'Last.fm' },
  { value: 'itunes', label: 'iTunes / Apple Music' },
  { value: 'audiodb', label: 'TheAudioDB' },
] as const;

/** #2487: one genre vocabulary: whose genres an album keeps, one spelling */
function GenreSource({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const { state } = useValues(store);
  const gw = (state.settings.genre_whitelist || {}) as Record<string, unknown>;
  const preferred = typeof gw.preferred_source === 'string' ? gw.preferred_source : '';
  const orderChanged = useChanged(store, 'genre_whitelist', 'preferred_source');
  const unifyChanged = useChanged(store, 'genre_whitelist', 'unify_names');
  return (
    <>
      <Row
        label={t('settings.downloads.filtering.preferredSourceLabel', {
          defaultValue: 'Preferred genre source',
        })}
        htmlFor="genre-source-preferred"
        changed={orderChanged}
        help={t('settings.downloads.filtering.preferredSourceHelp', {
          defaultValue:
            "Whose genres an album or artist keeps when several sources have them. Its genres come in where the album or artist is matched on it, when its enrichment or Refresh metadata runs; until then the best ranked source's stay. A media server's genres rank after every source. iTunes names one genre per album.",
        })}
        more={t('settings.downloads.filtering.preferredSourceMore', {
          defaultValue:
            'Off, the last source that has genres wins, as before. With a source picked, another source only replaces genres from one it ranks above: the one you pick first, then Discogs, Spotify, Deezer, Last.fm, iTunes and TheAudioDB. Genres from before this was set can be replaced once.',
        })}
      >
        <Select
          id="genre-source-preferred"
          value={preferred}
          onChange={(event) => store.set('genre_whitelist', 'preferred_source', event.target.value)}
          options={[
            {
              value: '',
              label: t('settings.downloads.filtering.sourceLastPlaceholder', {
                defaultValue: 'Whichever runs last (as before)',
              }),
            },
            ...GENRE_SOURCES.map((o) => ({ value: o.value, label: o.label })),
          ]}
        />
      </Row>
      <Row
        label={t('settings.downloads.filtering.unifyNamesLabel', {
          defaultValue: 'One spelling per genre',
        })}
        htmlFor="genre-unify-names"
        changed={unifyChanged}
        help={t('settings.downloads.filtering.unifyNamesHelp', {
          defaultValue:
            'Writes the same genre one way whichever source named it: Electro as Electronic, Film Scores and Game Scores as Soundtrack, Hip Hop and Rap/Hip Hop as Hip-Hop, R&B/Soul and RnB as R&B.',
        })}
      >
        <Switch
          id="genre-unify-names"
          checked={gw.unify_names === true}
          onChange={(event) => store.set('genre_whitelist', 'unify_names', event.target.checked)}
        />
      </Row>
    </>
  );
}

/** #2373: roll-up, your own parents, and the one Max genres */
function GenreRollUp({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const { values } = useValues(store);
  const off = !values.genreWhitelist;
  const rollChanged = useChanged(store, 'genre_whitelist', 'roll_up');
  const parentsChanged = useChanged(store, 'genre_whitelist', 'parents');
  const maxChanged = useChanged(store, 'genre_whitelist', 'max_genres');
  const [parents, setParents] = useState(values.genreParents);
  const max = useNumber(store, values.maxGenres, (raw) => {
    const n = Math.round(Number(raw));
    store.set(
      'genre_whitelist',
      'max_genres',
      Number.isFinite(n) && n >= 1 ? Math.min(n, 20) : null,
    );
  });
  const saveParents = () => {
    const lines = parents
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean);
    store.set('genre_whitelist', 'parents', lines);
  };
  return (
    <>
      <Row
        sub
        off={off}
        label={t('settings.downloads.filtering.rollUpLabel', {
          defaultValue: 'Roll up instead of drop',
        })}
        htmlFor="genre-roll-up"
        changed={rollChanged}
        help={t('settings.downloads.filtering.rollUpHelp', {
          defaultValue:
            "A genre that isn't on the list becomes its nearest parent that is: Pop Punk becomes Punk Rock, Deep House becomes House.",
        })}
        more={t('settings.downloads.filtering.rollUpMore', {
          defaultValue:
            "Only when there's no parent on the list is it dropped. The family tree is beets' genre tree, with your own lines below on top.",
        })}
      >
        <Switch
          id="genre-roll-up"
          checked={values.genreRollUp}
          disabled={off}
          onChange={(event) => store.set('genre_whitelist', 'roll_up', event.target.checked)}
        />
      </Row>
      <Row
        sub
        off={off || !values.genreRollUp}
        label={t('settings.downloads.filtering.genreParentsLabel', {
          defaultValue: 'Genre parents',
        })}
        htmlFor="genre-parents"
        changed={parentsChanged}
        help={t('settings.downloads.filtering.genreParentsHelp', {
          defaultValue:
            'Your own family tree lines, one per line: child -> parent. They win over the built-in tree.',
        })}
        more={t('settings.downloads.filtering.genreParentsMore', {
          defaultValue:
            'For example: Hyperpop -> Pop. Leave it empty to use the built-in tree as it is.',
        })}
      >
        <TextArea
          id="genre-parents"
          mono
          rows={4}
          value={parents}
          disabled={off || !values.genreRollUp}
          placeholder={t('settings.downloads.filtering.genreParentsPlaceholder', {
            defaultValue: 'Hyperpop -> Pop\nPhonk -> Hip Hop',
          })}
          onChange={(event) => setParents(event.target.value)}
          onBlur={saveParents}
        />
      </Row>
      <Row
        label={t('settings.downloads.filtering.maxGenresLabel', { defaultValue: 'Max genres' })}
        htmlFor="max-genres"
        changed={maxChanged}
        help={t('settings.downloads.filtering.maxGenresHelp', {
          defaultValue:
            'How many genres a song or album keeps, on downloads, Write Tags, Genre Enrichment and Genre Tag Cleanup.',
        })}
        more={t('settings.downloads.filtering.maxGenresMore', {
          defaultValue:
            'Counted after roll-up and duplicates, so it never cuts a genre that rolled into one already kept. Holiday is added after the limit.',
        })}
      >
        <NumberField
          id="max-genres"
          min="1"
          max="20"
          step="1"
          placeholder="5"
          value={max.value}
          onChange={(event) => max.onChange(event.target.value)}
        />
      </Row>
    </>
  );
}
