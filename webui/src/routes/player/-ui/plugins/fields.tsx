/** the fields of a plugin's form, or of what somebody sets for themselves */

import { useQuery } from '@tanstack/react-query';
import { useId, useState } from 'react';

import { type PluginField, pluginSuggestQuery, type PluginValue } from '../../-lib/plugins';
import { useDebounced } from '../../-lib/use-debounced';
import { XIcon } from '../icons';
import { Switch } from '../settings/kit';
import s from './plugins.module.css';

export type Values = Record<string, PluginValue>;

/** a form can't go yet: something it needs is empty */
export const lacks = (fields: PluginField[], values: Values) =>
  fields.some((f) => {
    const now = values[f.key];
    return f.required && (now === '' || now == null || (Array.isArray(now) && !now.length));
  });

/** words one after the other: enter or a comma adds one */
function Tags({
  field,
  now,
  onChange,
}: {
  field: PluginField;
  now: string[];
  onChange: (value: string[]) => void;
}) {
  const [typed, setTyped] = useState('');
  const add = () => {
    const more = typed.split(',').map((t) => t.trim());
    const next = [...new Set([...now, ...more])].filter(Boolean);
    setTyped('');
    if (next.length !== now.length) onChange(next);
  };
  return (
    <div className={s.label} role="group" aria-label={field.label}>
      {field.label}
      {field.help ? <span className={s.help}>{field.help}</span> : null}
      {now.length ? (
        <ul className={s.tags}>
          {now.map((t) => (
            <li key={t} className={s.tag}>
              <span className={s.tagText}>{t}</span>
              <button
                type="button"
                className={s.tagOff}
                aria-label={`Remove ${t}`}
                onClick={() => onChange(now.filter((x) => x !== t))}
                data-nav
              >
                <XIcon />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
      <input
        className={s.field}
        type="text"
        value={typed}
        aria-label={`Add to ${field.label}`}
        placeholder={field.placeholder ?? 'Type one and press Enter'}
        autoComplete="off"
        onChange={(e) => setTyped(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' && e.key !== ',') return;
          e.preventDefault();
          add();
        }}
        onBlur={add}
        data-nav
      />
    </div>
  );
}

/** the form whose fields these are: only an action has suggestions */
type From = { plugin: string; action: string };

/** a line of text the plugin has ideas for while somebody types */
function Suggested({
  field,
  now,
  from,
  onChange,
}: {
  field: PluginField;
  now: string;
  from: From;
  onChange: (value: string) => void;
}) {
  const list = useId();
  const words = useDebounced(now.trim(), 250);
  const known = useQuery({
    ...pluginSuggestQuery(from.plugin, from.action, field.key, words),
    enabled: words.length > 1,
    placeholderData: (before) => before,
  });
  return (
    <>
      <input
        className={s.field}
        type="text"
        value={now}
        placeholder={field.placeholder}
        required={field.required}
        autoComplete="off"
        list={list}
        onChange={(e) => onChange(e.target.value)}
        data-nav
      />
      <datalist id={list}>
        {(known.data ?? []).map((x) => (
          <option key={x} value={x} />
        ))}
      </datalist>
    </>
  );
}

export function PluginFields({
  fields,
  values,
  onChange,
  from,
}: {
  fields: PluginField[];
  /** what was changed. a field that isn't in here shows what it is now */
  values: Values;
  onChange: (key: string, value: PluginValue) => void;
  from?: From;
}) {
  return (
    <div className={s.fields}>
      {fields.map((f) => {
        const now = values[f.key] ?? f.value ?? f.default ?? '';
        if (f.type === 'switch')
          return (
            <div key={f.key} className={s.line}>
              <span className={s.label}>
                {f.label}
                {f.help ? <span className={s.help}>{f.help}</span> : null}
              </span>
              <Switch label={f.label} on={now === true} onChange={(on) => onChange(f.key, on)} />
            </div>
          );
        if (f.type === 'tags')
          return (
            <Tags
              key={f.key}
              field={f}
              now={Array.isArray(now) ? now : []}
              onChange={(next) => onChange(f.key, next)}
            />
          );
        return (
          <label key={f.key} className={s.label}>
            {f.label}
            {f.type === 'choice' ? (
              <select
                className={s.field}
                value={String(now)}
                onChange={(e) => onChange(f.key, e.target.value)}
                data-nav
              >
                {(f.choices ?? []).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            ) : f.suggest && from ? (
              <Suggested
                field={f}
                now={String(now)}
                from={from}
                onChange={(next) => onChange(f.key, next)}
              />
            ) : (
              <input
                className={s.field}
                type={f.type === 'number' ? 'number' : f.type === 'secret' ? 'password' : 'text'}
                value={f.type === 'secret' ? String(values[f.key] ?? '') : String(now)}
                placeholder={f.is_set ? 'Saved. Type a new one to change it' : f.placeholder}
                min={f.min}
                max={f.max}
                required={f.required}
                autoComplete="off"
                onChange={(e) => onChange(f.key, e.target.value)}
                data-nav
              />
            )}
            {f.help ? <span className={s.help}>{f.help}</span> : null}
          </label>
        );
      })}
    </div>
  );
}
