/**
 * System > Server Activity (its own pill since settings-bic phase 3; it was
 * under the media server on Connections): the upload cap the drawer's bandwidth bar
 * measures against, the plex.tv location lookup, how long the play log
 * keeps plays (and a button that empties it), and the ready-made messages
 * the Stop sheet offers. Saved through /api/server-activity/settings, each
 * change on its own. Admin only, like the drawer (#2155): a 403 draws nothing.
 */

import { type ReactNode, useEffect, useState } from 'react';

import type { ServerActivitySettings } from '@/shell/server-activity-types';

import { clearPlays, getSettings, saveSettings } from '@/features/server-activity/api';
import { t as i18nT, useTranslation } from '@/i18n';

import {
  Btn,
  Card,
  DangerRow,
  FieldLine,
  itemClass,
  Note,
  NumberField,
  Row,
  SectionLabel,
  Select,
  Switch,
  TextField,
} from '../ui';
import s from '../ui/settings.module.css';
const MAX_PRESETS = 12;

export const RETENTION = [
  {
    value: 0,
    get label() {
      return i18nT('settings.system.activity.retentionChoices.forever', {
        defaultValue: 'Forever',
      });
    },
  },
  {
    value: 30,
    get label() {
      return i18nT('settings.system.activity.retentionChoices.days30', {
        defaultValue: '30 days',
      });
    },
  },
  {
    value: 90,
    get label() {
      return i18nT('settings.system.activity.retentionChoices.days90', {
        defaultValue: '90 days',
      });
    },
  },
  {
    value: 180,
    get label() {
      return i18nT('settings.system.activity.retentionChoices.months6', {
        defaultValue: '6 months',
      });
    },
  },
  {
    value: 365,
    get label() {
      return i18nT('settings.system.activity.retentionChoices.year1', {
        defaultValue: '1 year',
      });
    },
  },
  {
    value: 730,
    get label() {
      return i18nT('settings.system.activity.retentionChoices.years2', {
        defaultValue: '2 years',
      });
    },
  },
];

const toast = (message: string, type: string) => window.showToast?.(message, type);

export function ServerActivitySettingsCard({
  denied,
}: {
  denied?: ReactNode;
} = {}) {
  const { t } = useTranslation();
  const [settings, setSettings] = useState<ServerActivitySettings | null>(null);
  const [hidden, setHidden] = useState(false);
  const [failed, setFailed] = useState(false);
  const [upload, setUpload] = useState('');
  const [draft, setDraft] = useState('');

  useEffect(() => {
    const ctrl = new AbortController();
    getSettings(ctrl.signal)
      .then((result) => {
        if (!result.ok) {
          setHidden(true);
          return;
        }
        setSettings(result.data.settings);
        setUpload(result.data.settings.upload_mbps ? String(result.data.settings.upload_mbps) : '');
      })
      .catch(() => {
        // left the page first, or the server never answered
        if (!ctrl.signal.aborted) setFailed(true);
      });
    return () => ctrl.abort();
  }, []);

  if (hidden) return denied ?? null;
  if (failed)
    return (
      <Note>
        {t('settings.system.activity.error.loadFailed', {
          defaultValue:
            "Server Activity's settings did not load. Open this page again to try once more.",
        })}
      </Note>
    );
  if (!settings) return null;

  const save = async (patch: Partial<ServerActivitySettings>, done?: string) => {
    const result = await saveSettings(patch);
    if (!result.ok || !result.data.ok) {
      toast(
        (result.ok ? result.data.error : result.error) ||
          t('settings.system.activity.error.saveFailed', { defaultValue: "Couldn't save that." }),
        'error',
      );
      // put the field back to what is saved
      setUpload(settings.upload_mbps ? String(settings.upload_mbps) : '');
      return;
    }
    setSettings(result.data.settings);
    setUpload(result.data.settings.upload_mbps ? String(result.data.settings.upload_mbps) : '');
    if (done) toast(done, 'success');
  };

  const saveUpload = () => {
    const text = upload.trim();
    const current = settings.upload_mbps ? String(settings.upload_mbps) : '';
    if (text === current) return;
    void save({ upload_mbps: text === '' ? null : Number(text) });
  };

  const presets = settings.stop_presets;
  const addPreset = () => {
    const text = draft.trim();
    if (!text) return;
    if (presets.includes(text)) {
      setDraft('');
      return;
    }
    setDraft('');
    void save({ stop_presets: [...presets, text] });
  };

  const clear = async () => {
    const yes = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: t('settings.system.activity.plays.confirmTitle', {
            defaultValue: 'Clear the play log?',
          }),
          message: t('settings.system.activity.plays.confirmMessage', {
            defaultValue:
              "Every finished play goes, and History and Stats start again from now. Streams playing right now carry on. Plex's own history is not imported again.",
          }),
          confirmText: t('settings.system.activity.plays.confirmAction', {
            defaultValue: 'Clear play log',
          }),
          cancelText: t('settings.system.activity.plays.confirmCancel', {
            defaultValue: 'Keep it',
          }),
          destructive: true,
        })
      : false;
    if (!yes) return;
    const result = await clearPlays();
    if (!result.ok || !result.data.ok) {
      toast(
        result.ok
          ? t('settings.system.activity.error.clearFailed', {
              defaultValue: "Couldn't clear the play log.",
            })
          : result.error,
        'error',
      );
      return;
    }
    toast(
      t('settings.system.activity.toast.cleared', {
        count: result.data.removed,
        formatted: result.data.removed.toLocaleString('en-US'),
        defaultValue_one: 'Cleared {{formatted}} play from the log.',
        defaultValue_other: 'Cleared {{formatted}} plays from the log.',
      }),
      'success',
    );
  };

  return (
    <div data-server-activity-settings="" data-ui="">
      <SectionLabel
        title={t('settings.page.headings.nowPlaying', { defaultValue: 'Now playing' })}
        hint={t('settings.system.activity.card.nowPlayingHint', {
          defaultValue: 'What the drawer measures and shows',
        })}
      />
      <Card>
        <Row
          label={t('settings.system.activity.upload.label', { defaultValue: 'Upload speed' })}
          htmlFor="sa-upload-mbps"
          field
          help={t('settings.system.activity.upload.help', {
            defaultValue:
              'Your internet upload. Now playing shows remote streams as a share of it, so you see when people away from home are close to the limit. Leave it empty for no bar.',
          })}
        >
          <NumberField
            id="sa-upload-mbps"
            min="0"
            step="any"
            inputMode="decimal"
            placeholder={t('settings.system.activity.upload.notSet', { defaultValue: 'Not set' })}
            unit={t('settings.system.activity.upload.unit', { defaultValue: 'Mbps' })}
            value={upload}
            onChange={(event) => setUpload(event.target.value)}
            onBlur={saveUpload}
            onKeyDown={(event) => {
              if (event.key === 'Enter') saveUpload();
            }}
          />
        </Row>
        <Row
          label={t('settings.system.activity.card.geoLabel', {
            defaultValue: 'Show where remote viewers are',
          })}
          htmlFor="sa-geo-lookup"
          help={t('settings.system.activity.card.geoHelp', {
            defaultValue:
              'Looks up the city of a remote address at plex.tv with your Plex token, the way Tautulli does, and remembers it for 30 days. Home addresses are never looked up. Off keeps every address on this server.',
          })}
        >
          <Switch
            id="sa-geo-lookup"
            checked={settings.geo_lookup}
            onChange={(event) => void save({ geo_lookup: event.target.checked })}
          />
        </Row>
      </Card>

      <SectionLabel
        title={t('settings.system.activity.retention.sectionTitle', { defaultValue: 'Play log' })}
        hint={t('settings.system.activity.retention.sectionHint', {
          defaultValue: "SoulSync's own history, which History and Stats read",
        })}
      />
      <Card>
        <Row
          label={t('settings.system.activity.retention.label', { defaultValue: 'Keep plays for' })}
          htmlFor="sa-retention"
          field
          help={t('settings.system.activity.retention.help', {
            defaultValue:
              'It is small, so forever is the default. Older plays are removed once an hour.',
          })}
        >
          <Select
            id="sa-retention"
            value={settings.retention_days}
            onChange={(event) => void save({ retention_days: Number(event.target.value) })}
          >
            {RETENTION.some((r) => r.value === settings.retention_days) ? null : (
              <option value={settings.retention_days}>
                {t('settings.system.activity.retention.days', {
                  count: settings.retention_days,
                  defaultValue: '{{count}} days',
                })}
              </option>
            )}
            {RETENTION.map((r) => (
              <option key={r.value} value={r.value}>
                {r.label}
              </option>
            ))}
          </Select>
        </Row>
        <DangerRow
          label={t('settings.system.activity.plays.clearLabel', {
            defaultValue: 'Clear the play log',
          })}
          help={t('settings.system.activity.plays.clearHelp', {
            defaultValue: 'Every finished play goes; History and Stats start again from now.',
          })}
          action={t('settings.system.activity.plays.clearAction', {
            defaultValue: 'Clear play log',
          })}
          onAction={() => void clear()}
        />
      </Card>

      <SectionLabel
        title={t('settings.system.activity.presets.sectionTitle', {
          defaultValue: 'Stop messages',
        })}
        hint={t('settings.system.activity.presets.sectionHint', {
          defaultValue:
            'Ready-made messages the Stop sheet offers. The viewer sees the one you pick when their stream ends.',
        })}
      />
      <Card>
        <div className={s.cardPad}>
          {presets.length ? (
            <ul
              className={s.items}
              aria-label={t('settings.system.activity.presets.sectionTitle', {
                defaultValue: 'Stop messages',
              })}
            >
              {presets.map((preset) => (
                <li key={preset} className={s.item}>
                  <span className={itemClass.main}>{preset}</span>
                  <Btn
                    kind="ghost"
                    small
                    iconOnly
                    icon="x"
                    aria-label={t('settings.system.activity.presets.removeAria', {
                      preset,
                      defaultValue: 'Remove "{{preset}}"',
                    })}
                    title={t('settings.system.activity.presets.remove', { defaultValue: 'Remove' })}
                    onClick={() => void save({ stop_presets: presets.filter((p) => p !== preset) })}
                  />
                </li>
              ))}
            </ul>
          ) : (
            <p className={s.listEmpty}>
              {t('settings.system.activity.presets.empty', { defaultValue: 'No messages yet.' })}
            </p>
          )}
          {presets.length < MAX_PRESETS ? (
            <FieldLine>
              <TextField
                full
                id="sa-preset-new"
                aria-label={t('settings.system.activity.presets.newAria', {
                  defaultValue: 'A new stop message',
                })}
                maxLength={240}
                placeholder={t('settings.system.activity.presets.placeholder', {
                  defaultValue: 'Add a message',
                })}
                value={draft}
                onChange={(event) => setDraft(event.target.value)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') {
                    event.preventDefault();
                    addPreset();
                  }
                }}
              />
              <Btn small icon="plus" disabled={!draft.trim()} onClick={addPreset}>
                {t('settings.system.activity.presets.add', { defaultValue: 'Add' })}
              </Btn>
            </FieldLine>
          ) : (
            <p className={s.listEmpty}>
              {t('settings.system.activity.presets.max', {
                max: MAX_PRESETS,
                defaultValue: "That's the most it keeps ({{max}}).",
              })}
            </p>
          )}
        </div>
      </Card>
    </div>
  );
}
