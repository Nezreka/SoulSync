/**
 * The source tabs' card: a playlist you could bring into SoulSync.
 *
 * One action. A playlist that isn't in yet says Import; one that is says it's
 * in SoulSync and opens it. Everything else (identify, sync, download) happens
 * on the imported playlist, under Mirrored.
 *
 * Only the button imports (#1934). A click anywhere else on a card that can
 * load its songs shows them first, with Import there too.
 *
 * A source that loads its own tracks also offers a copy kept as your own
 * (#1913): a playlist in My Playlists that never refreshes from the source.
 *
 * Once it's in, Edit opens its copy on the server in the server editor, to
 * swap a track for another version you own without going to Server Playlists.
 */

import { type ReactNode, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { ImportStatus } from './use-importer';

import {
  setImportDestination,
  useImportDestination,
  type ImportDestination,
} from '../-sync.destination';
import styles from './import-card.module.css';
import { ImportPreviewSheet, type PreviewTrack } from './import-preview-sheet';
import { PlaylistArt } from './playlist-art';

export interface ImportCardProps {
  id?: string;
  name: string;
  /** "42 tracks · by someone" */
  meta: string;
  artUrl?: string | null;
  glyph?: string;
  /** Spotify public's ALBUM / PLAYLIST tag, and the like. */
  badge?: string;
  status: ImportStatus;
  /** Import or open; `to` when the button pressed says where it goes. */
  onAction: (to?: ImportDestination) => void;
  /** Keep it as your own playlist instead; absent when it can't be copied. */
  onCopy?: () => void;
  /** that copy is being made */
  copying?: boolean;
  /** The songs, for the look-before-you-import sheet; absent when it can't. */
  loadPreview?: () => Promise<PreviewTrack[]>;
  /** imported: its server copy in the server editor */
  onEdit?: () => Promise<unknown>;
  /** not imported, but already looked after ("Auto-Sync, every 8h") */
  note?: string;
}

function actionLabel(status: ImportStatus, mine: boolean): string {
  switch (status) {
    case 'imported':
      return i18nT('sync.import.actionOpen', { defaultValue: 'Open' });
    case 'importing':
      return mine
        ? i18nT('sync.import.actionAdding', { defaultValue: 'Adding…' })
        : i18nT('sync.import.actionImporting', { defaultValue: 'Importing…' });
    case 'checking':
      return '…';
    default:
      return mine
        ? i18nT('sync.import.actionAdd', { defaultValue: 'Add' })
        : i18nT('sync.import.actionImport', { defaultValue: 'Import' });
  }
}

export function ImportCard({
  id,
  name,
  meta,
  artUrl,
  glyph,
  badge,
  status,
  onAction,
  onCopy,
  copying = false,
  loadPreview,
  onEdit,
  note,
}: ImportCardProps) {
  const { t } = useTranslation();
  const [previewing, setPreviewing] = useState(false);
  const [opening, setOpening] = useState(false);
  const imported = status === 'imported';
  const busy = status === 'importing' || status === 'checking';
  const previews = !imported && Boolean(loadPreview);
  // where the tab's switch sends it (#2921); one that can't be copied is mirrored
  const mine = useImportDestination() === 'mine' && Boolean(onCopy);
  const actionTitle = imported
    ? t('sync.import.openInSoulsync', { defaultValue: 'Open {{name}} in SoulSync', name })
    : mine
      ? t('sync.import.addToMyPlaylists', {
          defaultValue: 'Add {{name}} to My Playlists',
          name,
        })
      : t('sync.import.importIntoSoulsync', {
          defaultValue: 'Import {{name}} into SoulSync',
          name,
        });
  const title = previews
    ? t('sync.import.seeWhatsIn', { defaultValue: "See what's in {{name}}", name })
    : actionTitle;
  const open = () => {
    if (busy) return;
    if (previews) setPreviewing(true);
    else onAction();
  };
  return (
    <div
      className={styles.card}
      id={id}
      data-status={status}
      role="button"
      tabIndex={0}
      aria-busy={status === 'importing' || undefined}
      aria-label={previews ? title : name}
      title={title}
      onClick={open}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          open();
        }
      }}
    >
      <span className={styles.art}>
        <PlaylistArt url={artUrl} glyph={glyph ?? '🎵'} />
        {/* on the cover's corner, so the name keeps the card's width */}
        {onCopy && (imported || !mine) ? (
          <button
            type="button"
            className={styles.copy}
            disabled={copying}
            aria-label={t('sync.import.keepAsOwn', {
              defaultValue: 'Keep {{name}} as your own playlist',
              name,
            })}
            title={t('sync.import.keepOwnCopyHint', {
              defaultValue:
                "Keep your own copy in My Playlists. It won't refresh from the source, so it's yours to edit.",
            })}
            onClick={(e) => {
              // the card imports on click; this is its own action
              e.stopPropagation();
              if (!copying) onCopy();
            }}
            onKeyDown={(e) => e.stopPropagation()}
          >
            {copying ? (
              <span className={styles.spinner} />
            ) : (
              <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true">
                <rect
                  x="8"
                  y="8"
                  width="12"
                  height="12"
                  rx="2.5"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                />
                <path
                  d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                />
              </svg>
            )}
          </button>
        ) : null}
      </span>
      <span className={styles.text}>
        <span className={styles.name}>{name}</span>
        <span className={styles.meta}>
          {badge ? <span className={styles.badge}>{badge}</span> : null}
          {meta}
        </span>
        {imported ? (
          <span className={styles.inTag}>
            {t('sync.import.inSoulsync', { defaultValue: 'In SoulSync' })}
          </span>
        ) : null}
        {!imported && note ? <span className={styles.note}>{note}</span> : null}
      </span>
      <span className={styles.actions}>
        {imported && onEdit ? (
          <button
            type="button"
            className={styles.edit}
            disabled={opening}
            aria-busy={opening || undefined}
            aria-label={t('sync.import.editOnServer', {
              defaultValue: 'Edit {{name}} on your server',
              name,
            })}
            title={t('sync.import.editOnServerHint', {
              defaultValue:
                'Edit its copy on your server: swap a track for another version you own, add or remove',
            })}
            onClick={(e) => {
              e.stopPropagation();
              if (opening) return;
              setOpening(true);
              void onEdit().finally(() => setOpening(false));
            }}
            onKeyDown={(e) => e.stopPropagation()}
          >
            {opening ? <span className={styles.spinner} /> : null}
            {t('sync.import.edit', { defaultValue: 'Edit' })}
          </button>
        ) : null}
        <button
          type="button"
          className={styles.action}
          disabled={busy}
          data-status={status}
          aria-label={actionTitle}
          title={actionTitle}
          onClick={(e) => {
            e.stopPropagation();
            if (!busy) onAction();
          }}
          onKeyDown={(e) => e.stopPropagation()}
        >
          {status === 'importing' ? <span className={styles.spinner} /> : null}
          {actionLabel(status, mine)}
        </button>
      </span>
      {previewing && loadPreview ? (
        <ImportPreviewSheet
          name={name}
          meta={meta}
          artUrl={artUrl}
          glyph={glyph}
          load={loadPreview}
          onImport={() => onAction('mirrored')}
          preferCopy={mine}
          onCopy={onCopy}
          onClose={() => setPreviewing(false)}
        />
      ) : null}
    </div>
  );
}

/** Where an import goes (#2921): Mirrored, or straight into My Playlists. */
export function ImportTo() {
  const { t } = useTranslation();
  const to = useImportDestination();
  const pick = (value: ImportDestination, label: string) => (
    <button
      type="button"
      className={styles.toChoice}
      aria-pressed={to === value}
      onClick={() => setImportDestination(value)}
    >
      {label}
    </button>
  );
  return (
    <div
      className={styles.to}
      role="group"
      aria-label={t('sync.import.whereImportsGo', { defaultValue: 'Where imports go' })}
    >
      <span className={styles.toLabel}>
        {t('sync.import.importTo', { defaultValue: 'Import to' })}
      </span>
      {pick('mirrored', t('sync.import.mirrored', { defaultValue: 'Mirrored' }))}
      {pick('mine', t('sync.import.myPlaylists', { defaultValue: 'My Playlists' }))}
    </div>
  );
}

/** the same above a pasted link's cards */
export function LinkImportTo() {
  return (
    <div className={styles.linkTo}>
      <ImportTo />
    </div>
  );
}

export function ImportGrid({ children }: { children: ReactNode }) {
  return <div className={styles.grid}>{children}</div>;
}

/**
 * The line above a source's playlists: what importing does, and Import all
 * when there's more than one still to bring in.
 */
export function ImportIntro({
  remaining,
  onImportAll,
  canCopy = false,
}: {
  remaining: number;
  onImportAll?: () => void;
  /** this tab's cards offer the keep-your-own-copy button (#1913) */
  canCopy?: boolean;
}) {
  const { t } = useTranslation();
  const mine = useImportDestination() === 'mine' && canCopy;
  return (
    <div className={styles.intro}>
      {canCopy ? <ImportTo /> : null}
      <p>
        {mine
          ? t('sync.import.introMine', {
              defaultValue:
                "A playlist you add goes straight into My Playlists. It's yours to edit, and it stays as it is whatever the source does.",
            })
          : t('sync.import.introMirrored', {
              defaultValue:
                'Import a playlist to bring it into SoulSync. It shows up under Mirrored, follows its source and identifies itself in the background, ready to sync and download.',
            })}
      </p>
      {onImportAll && remaining > 1 ? (
        <button type="button" className={styles.importAll} onClick={onImportAll}>
          {mine
            ? t('sync.import.addAllCount', {
                count: remaining,
                defaultValue: 'Add all {{count}}',
                hasCount: true,
              })
            : t('sync.import.importAllCount', {
                count: remaining,
                defaultValue: 'Import all {{count}}',
                hasCount: true,
              })}
        </button>
      ) : null}
    </div>
  );
}
