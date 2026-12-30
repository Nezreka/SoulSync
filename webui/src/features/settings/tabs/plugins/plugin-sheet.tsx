/** one plugin: what it may do, its settings, its log, and taking it out */

import { useEffect, useState } from 'react';

import { dateLocale, t as i18nT, useTranslation } from '@/i18n';
import { confirmIdentity } from '@/platform/step-up';

import {
  Btn,
  Pre,
  SecretField,
  Select,
  Sheet,
  SheetField,
  SheetFootSay,
  SheetGroup,
  StatusWords,
  Switch,
  TextArea,
  TextField,
} from '../../ui';
import {
  allowPlugin,
  deletePlugin,
  type FieldValue,
  from,
  getFields,
  getLog,
  type LogLine,
  type Plugin,
  type PluginField,
  isOurs,
  saveFields,
  testPlugin,
} from './api';
import css from './plugins.module.css';

type Values = Record<string, FieldValue>;

const ask = (options: Record<string, unknown>) =>
  (
    window as Window & { showConfirmDialog?: (o: Record<string, unknown>) => Promise<boolean> }
  ).showConfirmDialog?.(options);

function Field({
  field,
  value,
  onChange,
}: {
  field: PluginField;
  value: FieldValue | undefined;
  onChange: (value: FieldValue) => void;
}) {
  const id = `plugin-field-${field.key}`;
  if (field.type === 'switch')
    return <Switch id={id} checked={value === true} onChange={(e) => onChange(e.target.checked)} />;
  if (field.type === 'choice')
    return (
      <Select
        id={id}
        value={String(value ?? '')}
        options={(field.choices ?? []).map((c) => ({ value: c, label: c }))}
        onChange={(e) => onChange(e.target.value)}
      />
    );
  if (field.type === 'secret')
    return (
      <SecretField
        id={id}
        value={String(value ?? '')}
        placeholder={
          field.is_set
            ? i18nT('settings.plugins.sheet.secretSaved', {
                defaultValue: 'Saved. Type a new one to change it',
              })
            : ''
        }
        autoComplete="off"
        onChange={onChange}
      />
    );
  if (field.type === 'tags')
    return (
      <TextArea
        id={id}
        rows={Math.min(8, Math.max(2, Array.isArray(value) ? value.length : 2))}
        placeholder={i18nT('settings.plugins.sheet.tagsPlaceholder', {
          defaultValue: 'One on each line',
        })}
        value={Array.isArray(value) ? value.join('\n') : ''}
        onChange={(e) => onChange(e.target.value.split('\n'))}
      />
    );
  return (
    <TextField
      id={id}
      full={field.type === 'text'}
      type={field.type === 'number' ? 'number' : 'text'}
      min={field.min}
      max={field.max}
      value={String(value ?? '')}
      onChange={(e) => onChange(e.target.value)}
    />
  );
}

export function PluginSheet({
  plugin,
  onClose,
  onChanged,
}: {
  plugin: Plugin | null;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const id = plugin?.id ?? null;
  const [fields, setFields] = useState<PluginField[]>([]);
  const [changed, setChanged] = useState<Values>({});
  const [log, setLog] = useState<LogLine[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<{ text: string; bad?: boolean } | null>(null);
  const hasSettings = plugin?.settings === true;

  useEffect(() => {
    setFields([]);
    setChanged({});
    setLog(null);
    setSaid(null);
    if (!id) return;
    let gone = false;
    void getLog(id).then((r) => !gone && r.ok && setLog(r.data.lines));
    if (hasSettings)
      void getFields(id).then((r) => !gone && r.ok && setFields(r.data.fields ?? []));
    return () => {
      gone = true;
    };
  }, [id, hasSettings]);

  const run = async (
    what: () => Promise<{ ok: true; words?: string } | { ok: false; message: string }>,
    words?: string,
  ) => {
    if (busy) return false;
    setBusy(true);
    const r = await what();
    setBusy(false);
    const done = r.ok ? (r.words ?? words) : null;
    setSaid(r.ok ? (done ? { text: done } : null) : { text: r.message, bad: true });
    if (r.ok) onChanged();
    return r.ok;
  };

  const save = async () => {
    if (!id) return;
    const r = await saveFields(id, changed);
    if (r.ok) {
      setFields(r.data.fields);
      setChanged({});
    }
    return r;
  };

  return (
    <Sheet
      open={!!plugin}
      onClose={onClose}
      title={plugin?.name ?? ''}
      titleId="plugin-sheet-title"
      sub={
        plugin
          ? [
              plugin.version,
              !isOurs(plugin.source) &&
                plugin.author &&
                t('settings.plugins.sheet.byAuthor', {
                  defaultValue: 'by {{author}}',
                  author: plugin.author,
                }),
              from(plugin.source),
            ]
              .filter(Boolean)
              .join(' · ')
          : ''
      }
      foot={
        <>
          <SheetFootSay>
            {said ? (
              <StatusWords tone={said.bad ? 'bad' : 'ok'} live>
                {said.text}
              </StatusWords>
            ) : null}
          </SheetFootSay>
          {plugin?.test && plugin.is_on ? (
            <Btn
              busy={busy}
              onClick={() =>
                void run(async () => {
                  // what is typed is what should be tried
                  const kept = Object.keys(changed).length ? await save() : null;
                  if (kept && !kept.ok) return kept;
                  const r = await testPlugin(plugin.id);
                  return r.ok ? { ...r, words: r.data.message } : r;
                })
              }
            >
              {t('settings.plugins.sheet.test', { defaultValue: 'Test' })}
            </Btn>
          ) : null}
          {hasSettings ? (
            <Btn
              kind="primary"
              busy={busy}
              disabled={!Object.keys(changed).length}
              onClick={() =>
                void run(
                  async () => (await save())!,
                  t('settings.plugins.sheet.saved', { defaultValue: 'Saved' }),
                )
              }
            >
              {t('common.action.save', { defaultValue: 'Save' })}
            </Btn>
          ) : null}
        </>
      }
    >
      {plugin ? (
        <div data-ui="" className={css.sheet}>
          <p className={css.words}>
            {plugin.description}{' '}
            {plugin.homepage ? (
              <a href={plugin.homepage} target="_blank" rel="noreferrer">
                {t('settings.plugins.sheet.itsPage', { defaultValue: 'Its page' })}
              </a>
            ) : null}
          </p>
          {plugin.error ? (
            <p className={css.words}>
              {t('settings.plugins.sheet.lastProblem', {
                defaultValue: 'Last problem: {{error}}',
                error: plugin.error,
              })}
            </p>
          ) : null}

          {fields.length ? (
            <SheetGroup
              title={t('settings.plugins.sheet.settingsTitle', { defaultValue: 'Settings' })}
            />
          ) : null}
          {fields.map((f) => (
            <SheetField
              key={f.key}
              label={f.label}
              htmlFor={`plugin-field-${f.key}`}
              help={f.help || undefined}
            >
              <Field
                field={f}
                value={f.key in changed ? changed[f.key] : f.value}
                onChange={(value) => setChanged((now) => ({ ...now, [f.key]: value }))}
              />
            </SheetField>
          ))}

          <SheetGroup
            title={t('settings.plugins.sheet.whatItMayDo', { defaultValue: 'What it may do' })}
          />
          <ul className={css.wants}>
            {plugin.wants.map((w) => (
              <li key={w.what} className={css.want}>
                <label htmlFor={`plugin-may-${w.what}`}>{w.text}</label>
                <Switch
                  id={`plugin-may-${w.what}`}
                  checked={w.allowed}
                  disabled={busy}
                  onChange={async (e) => {
                    const yes = e.target.checked;
                    if (await confirmIdentity())
                      void run(() => allowPlugin(plugin.id, w.what, yes));
                  }}
                />
              </li>
            ))}
          </ul>

          <SheetGroup title={t('settings.plugins.sheet.logTitle', { defaultValue: 'Log' })} />
          {log?.length ? (
            <Pre>
              {log
                .map((l) => `${new Date(l.at * 1000).toLocaleTimeString(dateLocale())}  ${l.text}`)
                .join('\n')}
            </Pre>
          ) : (
            <p className={css.words}>
              {t('settings.plugins.sheet.nothingLogged', {
                defaultValue: 'It said nothing since SoulSync started.',
              })}
            </p>
          )}

          <SheetGroup
            title={t('settings.plugins.sheet.takeOutTitle', { defaultValue: 'Take it out' })}
          />
          <p className={css.words}>
            {t('settings.plugins.sheet.takeOutBody', {
              defaultValue:
                'Its files, its settings and what it kept for itself go. Playlists and songs it brought stay.',
            })}
          </p>
          <Btn
            kind="danger"
            busy={busy}
            onClick={async () => {
              const yes = await ask({
                title: t('settings.plugins.sheet.deleteTitle', {
                  defaultValue: 'Delete {{name}}?',
                  name: plugin.name,
                }),
                message: t('settings.plugins.sheet.deleteMessage', {
                  defaultValue: 'Its settings and the files it kept go with it.',
                }),
                confirmText: t('common.action.delete', { defaultValue: 'Delete' }),
                danger: true,
              });
              if (yes && (await run(() => deletePlugin(plugin.id)))) onClose();
            }}
          >
            {t('settings.plugins.sheet.deleteButton', { defaultValue: 'Delete the plugin' })}
          </Btn>
        </div>
      ) : null}
    </Sheet>
  );
}
