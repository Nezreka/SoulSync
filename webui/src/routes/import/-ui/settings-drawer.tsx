import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { Button, RangeInput, Select, Switch } from '@/components/form/form';
import { useTranslation } from '@/i18n';

import {
  autoImportSettingsQueryOptions,
  invalidateAutoImportQueries,
  qualityProfilesQueryOptions,
  saveAutoImportSettings,
} from '../-import.api';
import styles from './import-page.module.css';
import { getErrorMessage } from './import-shared';

/**
 * The worker's knobs. They used to sit inline above the results and get
 * scrolled past every visit; here they are read once and saved once.
 */
export function SettingsDrawer({
  open,
  onOpenChange,
  onCleanup,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** go over what finished before the switch was on */
  onCleanup?: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const settings = useQuery({ ...autoImportSettingsQueryOptions(), enabled: open });
  const profiles = useQuery({ ...qualityProfilesQueryOptions(), enabled: open });

  const [confidence, setConfidence] = useState(90);
  const [interval, setInterval] = useState(60);
  const [autoProcess, setAutoProcess] = useState(true);
  const [profileId, setProfileId] = useState<number | null>(null);
  const [clearFinished, setClearFinished] = useState(false);

  useEffect(() => {
    const data = settings.data;
    if (!data) return;
    setConfidence(Math.round((data.confidence_threshold ?? 0.9) * 100));
    setInterval(data.scan_interval ?? 60);
    setAutoProcess(data.auto_process ?? true);
    setProfileId(data.quality_profile_id ?? null);
    setClearFinished(data.clear_finished ?? false);
  }, [settings.data]);

  const save = useMutation({
    mutationFn: () =>
      saveAutoImportSettings({
        confidenceThreshold: confidence / 100,
        scanInterval: interval,
        qualityProfileId: profileId,
        autoProcess,
        clearFinished,
      }),
    onSuccess: () => {
      window.showToast?.(t('import.settings.saved', { defaultValue: 'Settings saved' }), 'success');
      void invalidateAutoImportQueries(queryClient);
      onOpenChange(false);
    },
    onError: (err) => window.showToast?.(getErrorMessage(err), 'error'),
  });

  return (
    <DialogFrame open={open} onOpenChange={onOpenChange}>
      <DialogHeader title={t('import.settings.title', { defaultValue: 'Auto-import settings' })}>
        {t('import.settings.lede', {
          defaultValue: 'How the watcher decides what to import on its own.',
        })}
      </DialogHeader>
      <DialogBody>
        <div className={styles.settingsGrid}>
          <div className={styles.settingRow}>
            <div>
              <div className={styles.settingLabel}>
                {t('import.settings.autoProcessLabel', { defaultValue: 'Import without asking' })}
              </div>
              <div className={styles.settingHelp}>
                {t('import.settings.autoProcessHelp', {
                  defaultValue:
                    'Matches above the confidence line go straight into the library. Off, everything waits for you in Needs attention.',
                })}
              </div>
            </div>
            <div className={styles.settingControl}>
              <Switch
                checked={autoProcess}
                aria-label={t('import.settings.autoProcessLabel', {
                  defaultValue: 'Import without asking',
                })}
                onCheckedChange={(checked) => setAutoProcess(Boolean(checked))}
              />
            </div>
          </div>

          <div className={styles.settingRow}>
            <div>
              <div className={styles.settingLabel}>
                {t('import.settings.confidenceLabel', { defaultValue: 'Confidence line' })}
              </div>
              <div className={styles.settingHelp}>
                {t('import.settings.confidenceHelp', {
                  defaultValue:
                    'Above this, an album imports on its own. Between 70% and this, it waits for review. Below 70%, it needs identifying.',
                })}
              </div>
            </div>
            <div className={styles.settingControl}>
              <RangeInput
                label={t('import.settings.confidenceRange', { defaultValue: 'Confidence' })}
                min={70}
                max={100}
                value={confidence}
                onValueChange={setConfidence}
              />
              <span className={styles.settingValue} id="auto-import-conf-val">
                {confidence}%
              </span>
            </div>
          </div>

          <div className={styles.settingRow}>
            <div>
              <div className={styles.settingLabel}>
                {t('import.settings.intervalLabel', { defaultValue: 'Check the folder every' })}
              </div>
              <div className={styles.settingHelp}>
                {t('import.settings.intervalHelp', {
                  defaultValue: 'A folder is only picked up once its files have stopped changing.',
                })}
              </div>
            </div>
            <div className={styles.settingControl}>
              <Select
                id="auto-import-interval"
                size="sm"
                value={interval}
                onChange={(event) => setInterval(Number(event.target.value))}
              >
                <option value="30">
                  {t('import.settings.interval30', { defaultValue: '30 seconds' })}
                </option>
                <option value="60">
                  {t('import.settings.interval60', { defaultValue: 'minute' })}
                </option>
                <option value="120">
                  {t('import.settings.interval120', { defaultValue: '2 minutes' })}
                </option>
                <option value="300">
                  {t('import.settings.interval300', { defaultValue: '5 minutes' })}
                </option>
                <option value="900">
                  {t('import.settings.interval900', { defaultValue: '15 minutes' })}
                </option>
              </Select>
            </div>
          </div>

          <div className={styles.settingRow}>
            <div>
              <div className={styles.settingLabel}>
                {t('import.settings.clearFinishedLabel', {
                  defaultValue: 'Clear finished folders',
                })}
              </div>
              <div className={styles.settingHelp}>
                {t('import.settings.clearFinishedHelp', {
                  defaultValue:
                    "Once every track in a folder was imported or is already in your library, remove the folder from the import folder. Anything that isn't music or release extras (cover, cue, log) keeps it there.",
                })}
              </div>
              {onCleanup ? (
                <Button variant="ghost" size="sm" onClick={onCleanup}>
                  {t('import.cleanup.open', { defaultValue: 'Clean up finished folders…' })}
                </Button>
              ) : null}
            </div>
            <div className={styles.settingControl}>
              <Switch
                checked={clearFinished}
                aria-label={t('import.settings.clearFinishedLabel', {
                  defaultValue: 'Clear finished folders',
                })}
                onCheckedChange={(checked) => setClearFinished(Boolean(checked))}
              />
            </div>
          </div>

          <div className={styles.settingRow}>
            <div>
              <div className={styles.settingLabel}>
                {t('import.settings.profileLabel', { defaultValue: 'Quality profile' })}
              </div>
              <div className={styles.settingHelp}>
                {t('import.settings.profileHelp', {
                  defaultValue:
                    'Which rules imported files are checked against. Leave on the app-wide default unless auto-import should be stricter or looser than downloads.',
                })}
              </div>
            </div>
            <div className={styles.settingControl}>
              <Select
                id="auto-import-quality-profile"
                size="sm"
                disabled={!settings.data}
                value={profileId ?? ''}
                onChange={(event) =>
                  setProfileId(event.target.value ? Number(event.target.value) : null)
                }
              >
                <option value="">
                  {t('import.settings.appDefault', { defaultValue: 'App-wide default' })}
                </option>
                {(profiles.data ?? []).map((profile) => (
                  <option key={profile.id} value={profile.id}>
                    {profile.name}
                    {profile.is_default
                      ? t('import.settings.currentDefault', { defaultValue: ' (current default)' })
                      : ''}
                  </option>
                ))}
              </Select>
            </div>
          </div>
        </div>
      </DialogBody>
      <DialogFooter>
        <Button variant="ghost" onClick={() => onOpenChange(false)}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </Button>
        <Button
          variant="primary"
          disabled={save.isPending || !settings.data}
          onClick={() => save.mutate()}
        >
          {t('common.action.save', { defaultValue: 'Save' })}
        </Button>
      </DialogFooter>
    </DialogFrame>
  );
}
