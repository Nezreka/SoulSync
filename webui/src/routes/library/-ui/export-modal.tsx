import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import type { ExportFormat, ExportScope } from '../-library.export';

import { downloadExport, downloadLibraryM3u, fetchExport } from '../-library.export';
// The vanilla shared these very helpers between the DB-record inspector and
// this export modal (library.js:7369 "Reuses the DB-record modal aesthetic +
// helpers"); the import mirrors that shared-ness.
import { copyRecordText, jsonHighlightTokens } from '../../artist-detail/-artist-detail.db-record';
import styles from './library-v2-page.module.css';
import { LibraryToolDialog } from './tool-dialog';

/**
 * Export Artists (openArtistExportModal, library.js:7372): scope tabs
 * (Watchlist | Library), format tabs (JSON / CSV / text), the external-links
 * toggle, the library-only counts toggle + M3U, and a syntax-highlighted
 * preview with Copy / Download.
 */
export function ExportArtistsModal({
  initialScope = 'watchlist',
  onClose,
}: {
  initialScope?: ExportScope;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [scope, setScope] = useState<ExportScope>(initialScope);
  const [format, setFormat] = useState<ExportFormat>('json');
  const [links, setLinks] = useState(false);
  const [contents, setContents] = useState(false);
  const [state, setState] = useState<
    | { kind: 'loading' }
    | { kind: 'error'; message: string }
    | { kind: 'loaded'; content: string; count: string }
  >({ kind: 'loading' });

  // "library counts" only applies to the library roster (7419-7428).
  const effectiveContents = scope === 'library' && contents;

  useEffect(() => {
    let cancelled = false;
    setState({ kind: 'loading' });
    fetchExport(scope, format, links, effectiveContents)
      .then((result) => {
        if (!cancelled) setState({ kind: 'loaded', ...result });
      })
      .catch((error: Error) => {
        if (!cancelled) setState({ kind: 'error', message: error.message || String(error) });
      });
    return () => {
      cancelled = true;
    };
  }, [scope, format, links, effectiveContents]);

  const content = state.kind === 'loaded' ? state.content : '';

  return (
    <LibraryToolDialog
      title={t('library.export.title', { defaultValue: 'Export Artists' })}
      description={t('library.export.description', {
        defaultValue: 'Choose the roster and format, then copy or download the preview.',
      })}
      onClose={onClose}
      footer={
        state.kind === 'loaded' ? (
          <span className={styles.previewQuiet}>
            <b>{state.count}</b>{' '}
            {scope === 'library'
              ? t('library.export.scopeLibraryArtists', { defaultValue: 'library artists' })
              : t('library.export.scopeWatchlistArtists', {
                  defaultValue: 'watchlist artists',
                })}{' '}
            · {format.toUpperCase()}
          </span>
        ) : null
      }
    >
      <div className={styles.previewToolbar}>
        <div
          className="arec-tabs"
          id="wlx-scope"
          aria-label={t('library.export.rosterAria', { defaultValue: 'Export roster' })}
        >
          {(['watchlist', 'library'] as ExportScope[]).map((s) => (
            <button
              className={`arec-tab${scope === s ? ' active' : ''}`}
              aria-pressed={scope === s}
              type="button"
              data-scope={s}
              key={s}
              onClick={() => setScope(s)}
            >
              {s === 'watchlist'
                ? t('library.export.tabWatchlist', { defaultValue: 'Watchlist' })
                : t('library.export.tabLibrary', { defaultValue: 'Library' })}
            </button>
          ))}
        </div>
        <div className="arec-tabs" id="wlx-format">
          {(
            [
              ['json', 'JSON'],
              ['csv', 'CSV'],
              ['txt', 'Text'],
            ] as [ExportFormat, string][]
          ).map(([f, label]) => (
            <button
              className={`arec-tab${format === f ? ' active' : ''}`}
              aria-pressed={format === f}
              type="button"
              data-fmt={f}
              key={f}
              onClick={() => setFormat(f)}
            >
              {f === 'txt' ? t('library.export.formatText', { defaultValue: 'Text' }) : label}
            </button>
          ))}
        </div>
        <label className={styles.checkOption}>
          <input
            type="checkbox"
            id="wlx-links"
            checked={links}
            onChange={(e) => setLinks(e.target.checked)}
          />{' '}
          {t('library.export.externalLinks', { defaultValue: 'external links' })}
        </label>
        {scope === 'library' ? (
          <label className={styles.checkOption} id="wlx-contents-wrap">
            <input
              type="checkbox"
              id="wlx-contents"
              checked={contents}
              onChange={(e) => setContents(e.target.checked)}
            />{' '}
            {t('library.export.libraryCounts', { defaultValue: 'library counts' })}
          </label>
        ) : null}
        <div className="arec-actions">
          <button
            className={styles.btnGhost}
            id="wlx-copy"
            disabled={state.kind !== 'loaded'}
            type="button"
            onClick={() => {
              void copyRecordText(content).then(() =>
                window.showToast?.(
                  t('library.export.copiedToast', { defaultValue: 'Export copied' }),
                  'success',
                ),
              );
            }}
          >
            {t('library.export.copy', { defaultValue: 'Copy' })}
          </button>
          <button
            className={styles.btnGhost}
            id="wlx-download"
            disabled={state.kind !== 'loaded'}
            type="button"
            onClick={() => downloadExport(content, scope, format)}
          >
            {t('common.action.download', { defaultValue: 'Download' })}
          </button>
          {/* A track-level export only makes sense for the library (7421). */}
          {scope === 'library' ? (
            <button
              className={styles.btnGhost}
              id="wlx-m3u"
              type="button"
              onClick={downloadLibraryM3u}
            >
              {t('library.export.downloadM3u', { defaultValue: 'Download M3U' })}
            </button>
          ) : null}
        </div>
      </div>
      <div className={`arec-body ${styles.exportPreview}`} id="wlx-body">
        {state.kind === 'loading' ? (
          <div className="arec-loading">
            {t('library.export.building', { defaultValue: 'Building export…' })}
          </div>
        ) : state.kind === 'error' ? (
          <div className="arec-error">
            {t('library.export.failed', {
              defaultValue: 'Export failed: {{message}}',
              message: state.message,
            })}
          </div>
        ) : format === 'json' ? (
          <pre className="arec-code">
            {jsonHighlightTokens(safeParse(state.content)).map((token, index) =>
              token.className ? (
                <span className={token.className} key={index}>
                  {token.text}
                </span>
              ) : (
                token.text
              ),
            )}
          </pre>
        ) : (
          <pre className="arec-code">
            {state.content || t('library.export.empty', { defaultValue: '(empty)' })}
          </pre>
        )}
      </div>
    </LibraryToolDialog>
  );
}

function safeParse(content: string): unknown {
  try {
    return JSON.parse(content || '[]');
  } catch {
    return [];
  }
}
