/** the fields of a plugin's form, or of what somebody sets for themselves */

import type { PluginField } from '../../-lib/plugins';

import { Switch } from '../settings/kit';
import s from './plugins.module.css';

export type Values = Record<string, string | number | boolean>;

export function PluginFields({
  fields,
  values,
  onChange,
}: {
  fields: PluginField[];
  /** what was changed. a field that isn't in here shows what it is now */
  values: Values;
  onChange: (key: string, value: string | number | boolean) => void;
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
            ) : (
              <input
                className={s.field}
                type={f.type === 'number' ? 'number' : f.type === 'secret' ? 'password' : 'text'}
                value={f.type === 'secret' ? String(values[f.key] ?? '') : String(now)}
                placeholder={f.is_set ? 'Saved. Type a new one to change it' : undefined}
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
