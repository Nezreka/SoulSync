/**
 * System > Tasks, on top: the switches for the work SoulSync does on its own
 * time. Song analysis (bpm, key, waveform, the sonic index: core/analysis) on
 * or off, and when background work may run. The same settings the player
 * setup's Extras step saves (api/background_work.py), so an admin who
 * skipped that step, or a machine that can't spare the CPU, finds them here.
 * Off stays off across restarts, unlike the pause on the Tasks list below.
 * Admin only, like the endpoint: a refusal draws nothing.
 */

import { useCallback, useEffect, useState } from 'react';

import { apiClient } from '@/app/api-client';
import { t as i18nT, useTranslation } from '@/i18n';

import { Card, Row, SectionLabel, Select, Switch } from '../../ui';
import s from '../../ui/settings.module.css';

export type WorkMode = 'smart' | 'idle' | 'night' | 'always';

export const WORK_MODES: { value: WorkMode; label: string }[] = [
  {
    value: 'smart',
    get label() {
      return i18nT('settings.system.work.modes.smart', {
        defaultValue: 'Smart: steps aside for streams',
      });
    },
  },
  {
    value: 'idle',
    get label() {
      return i18nT('settings.system.work.modes.idle', { defaultValue: 'When nobody is playing' });
    },
  },
  {
    value: 'night',
    get label() {
      return i18nT('settings.system.work.modes.night', {
        defaultValue: 'Nights only (1 to 7 am)',
      });
    },
  },
  {
    value: 'always',
    get label() {
      return i18nT('settings.system.work.modes.always', { defaultValue: 'Always' });
    },
  },
];

interface BackgroundSettings {
  mode: WorkMode;
  music: { enabled: boolean };
}

const toast = (message: string, type: string) => window.showToast?.(message, type);

/** reads once the Tasks pill is first shown: every pill stays mounted */
export function BackgroundWorkCard({ shown = true }: { shown?: boolean } = {}) {
  const { t } = useTranslation();
  const [data, setData] = useState<BackgroundSettings | null>(null);
  const [hidden, setHidden] = useState(false);

  const read = useCallback(async () => {
    try {
      setData(await apiClient.get('background-work/settings').json<BackgroundSettings>());
    } catch {
      // not an admin, or the server never answered: the Tasks list says which
      setHidden(true);
    }
  }, []);

  useEffect(() => {
    if (shown && !data && !hidden) void read();
  }, [shown, data, hidden, read]);

  if (hidden || !data) return null;

  const save = async (json: Record<string, unknown>, done: string) => {
    try {
      await apiClient.put('background-work/settings', { json }).json();
      toast(done, 'success');
    } catch {
      toast(
        t('settings.system.work.toast.saveFailed', { defaultValue: "Couldn't save that." }),
        'error',
      );
    }
    await read();
  };

  return (
    <div className={s.cards}>
      <SectionLabel
        title={t('settings.system.work.card.title', { defaultValue: 'Background work' })}
        hint={t('settings.system.work.card.hint', {
          defaultValue: 'What SoulSync works out on its own time, and when',
        })}
      />
      <Card>
        <Row
          label={t('settings.system.work.card.analysisLabel', { defaultValue: 'Song analysis' })}
          htmlFor="bg-music-analysis"
          help={t('settings.system.work.card.analysisHelp', {
            defaultValue:
              'Listens to every song once for its bpm, key, waveform and how it sounds, for radio, sonic adventure and automix. It takes a while on a big library. Off stops it until you turn it back on, restarts included. Loudness has its own switch, in Library, Tags and artwork.',
          })}
        >
          <Switch
            id="bg-music-analysis"
            checked={data.music.enabled}
            onChange={(event) =>
              void save(
                { music_enabled: event.target.checked },
                event.target.checked
                  ? t('settings.system.work.toast.analysisOn', { defaultValue: 'Song analysis on' })
                  : t('settings.system.work.toast.analysisOff', {
                      defaultValue: 'Song analysis off',
                    }),
              )
            }
          />
        </Row>
        <Row
          label={t('settings.system.work.card.modeLabel', { defaultValue: 'When it runs' })}
          htmlFor="bg-work-mode"
          field
          help={t('settings.system.work.card.modeHelp', {
            defaultValue:
              'Smart runs whenever streams leave room and steps aside the moment one needs the machine. Nights only is the gentlest on a small server.',
          })}
        >
          <Select
            id="bg-work-mode"
            value={data.mode}
            onChange={(event) =>
              void save(
                { mode: event.target.value },
                t('settings.system.work.toast.saved', { defaultValue: 'Saved' }),
              )
            }
          >
            {WORK_MODES.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </Select>
        </Row>
      </Card>
    </div>
  );
}
