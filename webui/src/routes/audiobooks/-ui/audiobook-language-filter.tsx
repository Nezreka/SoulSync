import { useTranslation } from '@/i18n';

import type { AudiobookLanguageFacet } from '../-audiobooks.types';

import { CATALOGUE_LANGUAGES, STOREFRONT_NAMES, languageName } from './audiobook-language';
import styles from './audiobooks-page.module.css';

interface AudiobookLanguageFilterProps {
  /** Languages present in what the search read, with counts. */
  languages: AudiobookLanguageFacet[];
  /** The chosen key, "" for Any. */
  selected: string;
  /** False when the source that answered reports no language (Apple). */
  applies: boolean;
  /** The storefront the search ran on. */
  storefront: string;
  /** Storefronts that sell the chosen language. */
  languageStorefronts: string[];
  /** False when part of the catalogue did not answer. */
  complete?: boolean;
  onChange: (key: string) => void;
}

/**
 * Language, as pills for the languages the results actually hold.
 *
 * Each book is filtered by its own catalogue language, not the store's. The
 * "More languages" menu covers a language this page of results happens not to
 * contain: choosing one runs a deeper search for it.
 */
export function AudiobookLanguageFilter({
  languages,
  selected,
  applies,
  storefront,
  languageStorefronts,
  complete = true,
  onChange,
}: AudiobookLanguageFilterProps) {
  const { t } = useTranslation();
  const present = new Set(languages.map((facet) => facet.key));
  const others = CATALOGUE_LANGUAGES.filter((key) => !present.has(key));
  const selectedName = selected
    ? languageName(selected, languages.find((facet) => facet.key === selected)?.label)
    : '';
  const otherStore =
    applies &&
    selected &&
    languageStorefronts.length > 0 &&
    storefront &&
    !languageStorefronts.includes(storefront)
      ? languageStorefronts[0]
      : '';

  return (
    <div className={styles.languageFilter}>
      <div className={styles.languageRow}>
        <span className={styles.languageLabel} id="audiobook-language-label">
          {t('audiobooks.common.language', { defaultValue: 'Language' })}
        </span>
        <div className="pgf-pills" role="group" aria-labelledby="audiobook-language-label">
          <button
            type="button"
            className="pgf-pill"
            aria-pressed={!selected}
            onClick={() => onChange('')}
          >
            {t('audiobooks.languageFilter.any', { defaultValue: 'Any' })}
          </button>
          {languages.map((facet) => (
            <button
              key={facet.key}
              type="button"
              className="pgf-pill"
              aria-pressed={selected === facet.key}
              onClick={() => onChange(facet.key)}
            >
              {languageName(facet.key, facet.label)}
              <span className="pgf-pill-count">{facet.count}</span>
            </button>
          ))}
        </div>
        {others.length > 0 && (
          <select
            className={styles.languageMore}
            aria-label={t('audiobooks.languageFilter.moreLanguagesLabel', {
              defaultValue: 'More languages',
            })}
            value=""
            onChange={(event) => {
              if (event.target.value) onChange(event.target.value);
            }}
          >
            <option value="">
              {t('audiobooks.languageFilter.moreLanguages', { defaultValue: 'More languages…' })}
            </option>
            {others.map((key) => (
              <option key={key} value={key}>
                {languageName(key)}
              </option>
            ))}
          </select>
        )}
      </div>

      <p className={styles.languageNote}>
        {applies
          ? t('audiobooks.languageFilter.noteAudible', {
              defaultValue:
                'Matches each book’s own language in the Audible catalogue. Release searches already look for the book’s language.',
            })
          : t('audiobooks.languageFilter.noteApple', {
              defaultValue:
                'These results came from Apple, which reports no language, so the language filter is off for this search.',
            })}
      </p>
      {applies && !complete && (
        <p className={styles.languageNote}>
          {t('audiobooks.languageFilter.countsShort', {
            defaultValue:
              'Audible didn’t answer every page of this search, so the counts may be short.',
          })}
        </p>
      )}
      {otherStore && (
        <p className={styles.languageNote}>
          {t('audiobooks.languageFilter.otherStore', {
            defaultValue:
              'Most {{language}} audiobooks are sold on {{store}}. Switch the store in Settings, Downloads, Sources, Audible marketplace to search it.',
            language: selectedName,
            store: STOREFRONT_NAMES[otherStore] ?? otherStore,
          })}
        </p>
      )}
    </div>
  );
}
