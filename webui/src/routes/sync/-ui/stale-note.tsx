/**
 * The line above an account's playlists when the service didn't answer and the
 * last list is shown instead, or only a part of it came (#3157).
 */
import { dateLocale, useTranslation } from '@/i18n';

import type { StaleList } from '../-sync.api';

import styles from './import-card.module.css';

export function StaleNote({ list }: { list: StaleList | null }) {
  const { t } = useTranslation();
  if (!list) return null;
  return (
    <p className={styles.stale} role="status">
      {list.reason}{' '}
      {list.at === null
        ? t('sync.tabs.stalePart', {
            defaultValue: 'Only a part of your playlists came through.',
          })
        : t('sync.tabs.staleFrom', {
            defaultValue: 'These are your playlists as of {{when}}.',
            when: new Date(list.at * 1000).toLocaleString(dateLocale(), {
              dateStyle: 'medium',
              timeStyle: 'short',
            }),
          })}
    </p>
  );
}
