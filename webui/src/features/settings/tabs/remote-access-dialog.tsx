/** the cog on a paired console or PC: who may play it, and as which PSN account */
import { type CSSProperties, useEffect, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { useTranslation } from '@/i18n';
import { appURL } from '@/platform/url-base';

import {
  type HostAccess,
  type RemoteGameHost,
  fetchHostAccess,
  removeHostAccount,
  saveHostAccess,
} from './remote-bridge.api';
import { modelOf } from './remote-host-photo';
import { PairForm } from './remote-pair-form';
import s from './remote-play.module.css';

type Person = HostAccess['profiles'][number];

export default function RemoteAccessDialog({
  host,
  onClose,
}: {
  host: Pick<RemoteGameHost, 'id' | 'kind' | 'name' | 'metadata'>;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [data, setData] = useState<HostAccess | null>(null);
  const [error, setError] = useState('');
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState('');
  const pc = modelOf(host) === 'PC';

  const wrong = (e: unknown) =>
    setError(
      e instanceof Error
        ? e.message
        : t('settings.common.remote.dialog.saveFailed', { defaultValue: 'Couldn’t save that.' }),
    );
  const load = () => fetchHostAccess(host.id).then(setData).catch(wrong);
  useEffect(() => {
    void load();
    // the dialog is keyed by its host
    // oxlint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  /** saved the moment it changes, and put back if that fails */
  function change(person: Person, next: Partial<Person>) {
    if (!data) return;
    const before = data;
    const profiles = data.profiles.map((p) => (p.id === person.id ? { ...p, ...next } : p));
    setData({ ...data, profiles });
    setError('');
    saveHostAccess(host.id, {
      players: profiles
        // an admin is only on the list to play as someone other than the first account
        .filter((p) => (p.is_admin ? p.account_id !== '' : p.allowed))
        .map((p) => ({ profile_id: p.id, account_id: p.account_id })),
    })
      .then(setData)
      .catch((e: unknown) => {
        setData(before);
        wrong(e);
      });
  }
  function rename(id: string, name: string) {
    if (!name.trim() || data?.accounts.find((a) => a.id === id)?.name === name.trim()) return;
    saveHostAccess(host.id, { accounts: [{ id, name }] })
      .then(setData)
      .catch(wrong);
  }

  return (
    <DialogFrame open onOpenChange={(o) => !o && onClose()}>
      <DialogHeader
        title={t('settings.common.remote.dialog.title', {
          name: host.name,
          defaultValue: '{{name}}: who can play',
        })}
      />
      <DialogBody>
        <div className={s.dialog}>
          {error ? (
            <p role="alert" className={s.error}>
              {error}
            </p>
          ) : null}
          {!data ? (
            error ? null : (
              <p className={s.hint}>
                {t('settings.common.remote.dialog.loading', { defaultValue: 'One moment…' })}
              </p>
            )
          ) : (
            <>
              <p className={s.hint}>
                {t('settings.common.remote.dialog.accessHint', {
                  defaultValue:
                    'They get it on the Games page here and in the TV and phone apps. Admins always can.',
                })}
                {pc
                  ? t('settings.common.remote.dialog.accessHintPc', {
                      defaultValue:
                        ' Whoever plays it has the whole PC: its mouse, its keyboard, everything.',
                    })
                  : ''}
              </p>
              <ul className={s.people}>
                {data.profiles.map((p) => (
                  <li key={p.id}>
                    <span
                      className={s.avatar}
                      style={{ '--avatar': p.avatar_color ?? undefined } as CSSProperties}
                      aria-hidden="true"
                    >
                      {p.avatar_url ? (
                        <img src={appURL(p.avatar_url)} alt="" />
                      ) : (
                        (p.name || '?').charAt(0).toUpperCase()
                      )}
                    </span>
                    <span className={s.personName}>{p.name}</span>
                    {p.allowed && data.accounts.length > 1 ? (
                      <label className={s.as}>
                        {t('settings.common.remote.dialog.playsAs', { defaultValue: 'plays as' })}
                        <select
                          aria-label={t('settings.common.remote.dialog.playsAsAria', {
                            name: p.name,
                            defaultValue: '{{name}} plays as',
                          })}
                          value={p.account_id}
                          onChange={(e) => change(p, { account_id: e.target.value })}
                        >
                          {data.accounts.map((a) => (
                            <option key={a.id} value={a.id}>
                              {a.name}
                            </option>
                          ))}
                        </select>
                      </label>
                    ) : null}
                    {p.is_admin ? (
                      <span className={s.tag}>
                        {t('settings.common.remote.dialog.adminTag', { defaultValue: 'Admin' })}
                      </span>
                    ) : (
                      <input
                        type="checkbox"
                        role="switch"
                        className={s.switch}
                        aria-label={t('settings.common.remote.dialog.canPlayAria', {
                          name: p.name,
                          defaultValue: '{{name}} can play',
                        })}
                        checked={p.allowed}
                        onChange={(e) => change(p, { allowed: e.target.checked })}
                      />
                    )}
                  </li>
                ))}
              </ul>
              {pc ? null : (
                <section className={s.accounts}>
                  <h3>
                    {t('settings.common.remote.dialog.psnAccounts', {
                      defaultValue: 'PSN accounts',
                    })}
                  </h3>
                  <p className={s.hint}>
                    {t('settings.common.remote.dialog.psnHint', {
                      defaultValue:
                        'Pair it once for each person with an account of their own, and they play with their own games and saves.',
                    })}
                  </p>
                  <ul className={s.people}>
                    {data.accounts.map((a) => (
                      <li key={a.id}>
                        <input
                          className={s.rename}
                          aria-label={t('settings.common.remote.dialog.nameOfAria', {
                            name: a.name,
                            defaultValue: 'Name of {{name}}',
                          })}
                          defaultValue={a.name}
                          maxLength={60}
                          onBlur={(e) => rename(a.id, e.target.value)}
                          onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
                        />
                        {a.id === '' ? (
                          <span className={s.tag}>
                            {t('settings.common.remote.dialog.firstTag', { defaultValue: 'First' })}
                          </span>
                        ) : removing === a.id ? (
                          <span className={s.actions}>
                            <button
                              type="button"
                              className={s.danger}
                              onClick={() => {
                                setRemoving('');
                                removeHostAccount(host.id, a.id).then(setData).catch(wrong);
                              }}
                            >
                              {t('settings.common.remote.dialog.removeIt', {
                                defaultValue: 'Remove it',
                              })}
                            </button>
                            <button type="button" onClick={() => setRemoving('')}>
                              {t('settings.common.remote.dialog.keep', { defaultValue: 'Keep' })}
                            </button>
                          </span>
                        ) : (
                          <button type="button" onClick={() => setRemoving(a.id)}>
                            {t('settings.common.remote.dialog.remove', { defaultValue: 'Remove' })}
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                  {removing ? (
                    <p className={s.hint}>
                      {t('settings.common.remote.dialog.removingHint', {
                        defaultValue: 'Whoever plays as it can’t until you pick again.',
                      })}
                    </p>
                  ) : null}
                  {adding ? (
                    <PairForm
                      host={host}
                      another
                      onCancel={() => setAdding(false)}
                      onDone={() => {
                        setAdding(false);
                        void load();
                      }}
                    />
                  ) : (
                    <button type="button" onClick={() => setAdding(true)}>
                      {t('settings.common.remote.dialog.addAnother', {
                        defaultValue: 'Add another account',
                      })}
                    </button>
                  )}
                </section>
              )}
            </>
          )}
        </div>
      </DialogBody>
      <DialogFooter>
        <button type="button" className={s.done} onClick={onClose}>
          {t('settings.common.remote.dialog.done', { defaultValue: 'Done' })}
        </button>
      </DialogFooter>
    </DialogFrame>
  );
}
