import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { AudiobookLibraryEntry, AudiobookMatchResults } from '../-audiobooks.types';

import { fetchLibraryMatches, saveLibraryMatch } from '../-audiobooks.api';
import styles from './audiobook-library.module.css';

export function AudiobookLibraryMatch({
  book,
  onBack,
  onSaved,
}: {
  book: AudiobookLibraryEntry;
  onBack: () => void;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<AudiobookMatchResults>({
    candidates: book.match_candidates || [],
    scan_signature: book.scan_signature || '',
    match_revision: book.match_revision || 0,
  });
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [searched, setSearched] = useState(Boolean(book.match_candidates?.length));

  useEffect(() => {
    setResults({
      candidates: book.match_candidates || [],
      scan_signature: book.scan_signature || '',
      match_revision: book.match_revision || 0,
    });
  }, [book]);

  const search = async () => {
    setLoading(true);
    setError('');
    try {
      setResults(await fetchLibraryMatches(book.asin, query));
      setSearched(true);
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : t('audiobooks.match.searchError', { defaultValue: 'Could not search the catalogue.' }),
      );
    } finally {
      setLoading(false);
    }
  };
  const save = async (action: 'confirm' | 'ignore' | 'retry', asin = '') => {
    setSaving(true);
    setError('');
    try {
      await saveLibraryMatch(book.asin, results, action, asin);
      onSaved();
    } catch (e) {
      setError(
        e instanceof Error
          ? e.message
          : t('audiobooks.common.couldNotSaveMatch', { defaultValue: 'Could not save the match.' }),
      );
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={styles.matchPane}>
      <button type="button" className={styles.back} onClick={onBack}>
        {t('audiobooks.match.backToLibrary', { defaultValue: '← Back to library' })}
      </button>
      <h3>{t('audiobooks.match.title', { defaultValue: 'Match this recording' })}</h3>
      <div className={styles.localEvidence}>
        <strong>{book.title}</strong>
        <p>
          {book.author || t('audiobooks.match.authorUnknown', { defaultValue: 'Author unknown' })} ·{' '}
          {book.narrator
            ? t('audiobooks.match.narratedBy', {
                name: book.narrator,
                defaultValue: 'Narrated by {{name}}',
              })
            : t('audiobooks.match.narratorUnknown', { defaultValue: 'Narrator unknown' })}{' '}
          ·{' '}
          {book.runtime_minutes
            ? t('audiobooks.match.runtimeMinutes', {
                count: book.runtime_minutes,
                defaultValue: '{{count}} minutes',
              })
            : t('audiobooks.match.runtimeUnknown', { defaultValue: 'Runtime unknown' })}
        </p>
        <p>
          {t('audiobooks.match.filesLine', {
            count: book.file_count,
            where: book.grouping || book.path,
            defaultValue: '{{count}} files · {{where}}',
          })}
        </p>
        {book.catalog_asin && (
          <p>
            {t('audiobooks.match.savedEdition', {
              asin: book.catalog_asin,
              defaultValue: 'Saved catalogue edition: {{asin}}',
            })}
          </p>
        )}
        {book.match_evidence?.map((line) => (
          <p key={line}>{line}</p>
        ))}
      </div>
      <p>
        {t('audiobooks.match.note', {
          defaultValue:
            'Compare the narrator, runtime and edition before confirming. Your choice changes the catalogue link and ownership badges; it leaves your files and download origin intact.',
        })}
      </p>
      <form
        className={styles.matchSearch}
        onSubmit={(e) => {
          e.preventDefault();
          void search();
        }}
      >
        <input
          aria-label={t('audiobooks.match.searchLabel', {
            defaultValue: 'Search catalogue or enter ASIN',
          })}
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t('audiobooks.match.placeholder', {
            title: book.title,
            defaultValue: '{{title}} — or paste an Audible ASIN',
          })}
        />
        <button type="submit" className={styles.primary} disabled={loading || saving}>
          {loading
            ? t('audiobooks.common.searching', { defaultValue: 'Searching…' })
            : t('audiobooks.match.findEditions', { defaultValue: 'Find editions' })}
        </button>
      </form>
      {error && (
        <p role="alert" className={styles.notice}>
          {error}
        </p>
      )}
      {!searched && (
        <p>
          {t('audiobooks.match.hint', {
            defaultValue: 'Use Find editions to search, or keep this book unmatched.',
          })}
        </p>
      )}
      {searched && !loading && results.candidates.length === 0 && (
        <p>
          {t('audiobooks.match.noCandidates', {
            defaultValue:
              'No candidates found. Try a shorter title, the author’s name, or an ASIN.',
          })}
        </p>
      )}
      <ul className={styles.candidates}>
        {results.candidates.map((candidate) => (
          <li key={candidate.book.asin}>
            {candidate.book.cover_url && (
              <img src={candidate.book.cover_url} alt="" loading="lazy" />
            )}
            <div>
              <h4>{candidate.book.title}</h4>
              <p>
                {candidate.book.author_names?.join(', ') ||
                  t('audiobooks.match.authorUnavailable', {
                    defaultValue: 'Author unavailable',
                  })}
              </p>
              <p>
                {candidate.book.narrator_names?.join(', ') ||
                  t('audiobooks.match.narratorUnavailable', {
                    defaultValue: 'Narrator unavailable',
                  })}{' '}
                · {candidate.book.runtime_minutes || '?'}{' '}
                {t('audiobooks.match.minutesShort', { defaultValue: 'min' })} ·{' '}
                {candidate.book.language ||
                  t('audiobooks.match.languageUnknown', { defaultValue: 'Language unknown' })}{' '}
                ·{' '}
                {candidate.book.format_type ||
                  t('audiobooks.match.editionUnknown', { defaultValue: 'Edition unknown' })}
              </p>
              <p className={styles.matchScore}>
                {t('audiobooks.match.matchScore', {
                  score: candidate.score,
                  asin: candidate.book.asin,
                  defaultValue: 'Match score {{score}}/100 · {{asin}}',
                })}
              </p>
              <ul>
                {candidate.evidence.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
              {candidate.conflicts.length > 0 && (
                <p className={styles.conflict}>{candidate.conflicts.join(' · ')}</p>
              )}
            </div>
            <button
              type="button"
              className={styles.primary}
              disabled={saving || loading}
              onClick={() => void save('confirm', candidate.book.asin)}
            >
              {t('audiobooks.match.useEdition', { defaultValue: 'Use this edition' })}
            </button>
          </li>
        ))}
      </ul>
      <div className={styles.matchActions}>
        <button type="button" disabled={saving || loading} onClick={() => void save('ignore')}>
          {t('audiobooks.match.keepUnmatched', { defaultValue: 'Keep unmatched' })}
        </button>
        <button type="button" disabled={saving || loading} onClick={() => void save('retry')}>
          {t('audiobooks.match.queueMatching', { defaultValue: 'Queue automatic matching' })}
        </button>
        <small>
          {t('audiobooks.match.queueNote', {
            defaultValue:
              'Queued books are checked on the next scan. Keeping a book unmatched prevents automatic matching until you change it.',
          })}
        </small>
      </div>
    </div>
  );
}
