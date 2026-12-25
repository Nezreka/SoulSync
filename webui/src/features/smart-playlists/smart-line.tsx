/** a smart playlist's rules in words, under its title, and the way to change them */

import { useQuery } from '@tanstack/react-query';

import { useTranslation } from '@/i18n';

import s from './smart-line.module.css';
import { fetchSmart, fetchSmartOptions, specInWords } from './smart-playlists';

export function SmartLine({ playlistId, onEdit }: { playlistId: number; onEdit?: () => void }) {
  const { t } = useTranslation();
  const smart = useQuery({
    queryKey: ['smart-playlist', playlistId, 'line'],
    queryFn: () => fetchSmart(playlistId),
  });
  const options = useQuery({
    queryKey: ['smart-options'],
    queryFn: fetchSmartOptions,
    staleTime: 60_000,
  });
  if (!smart.data || !options.data) return null;
  const { rules, live, problem } = smart.data;
  return (
    <div className={s.line}>
      <p>
        {specInWords(rules, options.data)}
        <span className={problem ? s.problem : s.state}>
          {problem ??
            (live
              ? t('sync.smart.keptUpToDate', { defaultValue: 'Keeps itself up to date' })
              : t('sync.smart.staysAsIs', { defaultValue: 'Stays as it is' }))}
        </span>
      </p>
      {onEdit ? (
        <button type="button" onClick={onEdit}>
          {t('sync.smart.editRules', { defaultValue: 'Edit rules' })}
        </button>
      ) : null}
    </div>
  );
}
