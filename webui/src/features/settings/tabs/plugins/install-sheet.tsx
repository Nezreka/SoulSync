/** what a plugin wants, before it gets in (or before it is updated) */

import { useEffect, useState } from 'react';

import { formatBytes } from '@/features/help/format';
import { confirmIdentity } from '@/platform/step-up';

import { Btn, Note, Sheet, SheetFootSay, SheetGroup, StatusWords, Switch, Tag } from '../../ui';
import { from, install, isOurs, type Seen } from './api';
import css from './plugins.module.css';

/** what is switched on when the sheet opens: everything the first time, and at
 *  an update what it was allowed already. what it asks for since stays off */
export const startWith = (seen: Seen) =>
  seen.installed && !seen.other_source ? seen.allowed : seen.wants.map((w) => w.what);

export function InstallSheet({
  seen,
  onClose,
  onDone,
}: {
  seen: Seen | null;
  onClose: () => void;
  onDone: (name: string) => void;
}) {
  // what was picked for this one. another one starts over
  const [picked, setPicked] = useState<{ look: string; allow: string[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setError(null);
  }, [seen]);

  const allow = !seen ? [] : picked?.look === seen.look ? picked.allow : startWith(seen);
  const m = seen?.manifest;
  const update = !!seen?.installed;
  const ours = isOurs(seen?.source ?? null);
  const fresh = (what: string) => update && !seen?.other_source && !seen?.had.includes(what);

  const go = async () => {
    if (!seen || busy) return;
    if (!(await confirmIdentity())) return;
    setBusy(true);
    const r = await install(seen.look, allow);
    setBusy(false);
    if (r.ok) onDone(r.data.plugin.name);
    else setError(r.message);
  };

  return (
    <Sheet
      open={!!seen}
      onClose={onClose}
      title={m?.name ?? ''}
      titleId="plugin-install-title"
      sub={
        m
          ? [m.version, !ours && m.author && `by ${m.author}`, from(seen?.source ?? null)]
              .filter(Boolean)
              .join(' · ')
          : ''
      }
      foot={
        <>
          <SheetFootSay>
            {error ? <StatusWords tone="bad">{error}</StatusWords> : null}
          </SheetFootSay>
          <Btn kind="primary" busy={busy} onClick={() => void go()}>
            {update ? (seen?.older ? 'Go back to this one' : 'Update') : 'Add it'}
          </Btn>
        </>
      }
    >
      {seen && m ? (
        <div data-ui="" className={css.sheet}>
          <p className={css.words}>{m.description || 'It says nothing about itself.'}</p>
          {seen.other_source ? (
            <Note>
              You already have a plugin with this name from somewhere else. This one would take its
              place and its settings.
            </Note>
          ) : null}
          {seen.older ? (
            <Note>
              This is {m.version}. You have {seen.installed}, which is newer.
            </Note>
          ) : null}
          <SheetGroup title="What it may do" />
          <ul className={css.wants}>
            {seen.wants.map((w) => (
              <li key={w.what} className={css.want}>
                <label htmlFor={`plugin-want-${w.what}`}>
                  {w.text}
                  {fresh(w.what) ? (
                    <span className={css.new}>
                      <Tag accent>New</Tag>
                    </span>
                  ) : null}
                </label>
                <Switch
                  id={`plugin-want-${w.what}`}
                  checked={allow.includes(w.what)}
                  onChange={(e) =>
                    setPicked({
                      look: seen.look,
                      allow: [
                        ...allow.filter((x) => x !== w.what),
                        ...(e.target.checked ? [w.what] : []),
                      ],
                    })
                  }
                />
              </li>
            ))}
          </ul>
          {ours ? null : (
            <Note>
              This is what SoulSync gives it. The plugin itself is a program on your server, so only
              add it when you trust who made it.
            </Note>
          )}
          {ours ? null : (
            <p className={css.words}>
              {seen.files} file{seen.files === 1 ? '' : 's'}, {formatBytes(seen.bytes)}
              {seen.source ? (
                <>
                  {'. '}
                  <a
                    href={`https://github.com/${seen.source}/tree/${encodeURIComponent(seen.ref ?? '')}`}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Read its code
                  </a>
                </>
              ) : null}
            </p>
          )}
        </div>
      ) : null}
    </Sheet>
  );
}
