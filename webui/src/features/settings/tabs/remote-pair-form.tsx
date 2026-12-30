/** pair a console or a PC, or a console again for someone else's PSN account */
import { type FormEvent, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import { type RemoteGameHost, pairRemoteHost } from './remote-bridge.api';
import { modelOf } from './remote-host-photo';
import s from './remote-play.module.css';

const ON_CONSOLE: Record<string, string> = {
  get PS5() {
    return i18nT('settings.common.remote.pair.onConsolePs5', {
      defaultValue: 'Settings, System, Remote Play, Link Device',
    });
  },
  get PS4() {
    return i18nT('settings.common.remote.pair.onConsolePs4', {
      defaultValue: 'Settings, Remote Play Connection Settings, Add Device',
    });
  },
};

export function PairForm({
  host,
  another = false,
  onDone,
  onCancel,
}: {
  host: Pick<RemoteGameHost, 'id' | 'kind' | 'name' | 'metadata'>;
  another?: boolean;
  onDone: () => void;
  onCancel: () => void;
}) {
  const { t } = useTranslation();
  const model = modelOf(host);
  const pc = model === 'PC';
  const [name, setName] = useState('');
  const [psn, setPsn] = useState('');
  const [pin, setPin] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const ready = pin.length === (pc ? 4 : 8) && (pc || psn.trim() !== '');

  async function pair(e: FormEvent) {
    e.preventDefault();
    if (!ready || busy) return;
    setBusy(true);
    setError('');
    try {
      await pairRemoteHost(host.id, {
        pin,
        ...(pc ? {} : { psn_account_id: psn.trim(), account_name: name.trim(), another }),
      });
      onDone();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t('settings.common.remote.pair.failed', { defaultValue: 'Pairing failed.' }),
      );
    } finally {
      setBusy(false);
    }
  }
  const person = another
    ? t('settings.common.remote.pair.personFor', { defaultValue: 'the person this is for' })
    : t('settings.common.remote.pair.personWhoPlays', { defaultValue: 'the person who plays' });
  return (
    <form className={s.pair} onSubmit={(e) => void pair(e)}>
      {pc ? (
        <ol>
          <li>
            {t('settings.common.remote.pair.pcStepMakePin', {
              defaultValue: 'Make up a 4 digit PIN and type it here.',
            })}
          </li>
          <li>
            {t('settings.common.remote.pair.pcStepOpenPage', {
              defaultValue:
                'Press Pair, then open Sunshine’s or Apollo’s own page and enter the same PIN there.',
            })}
          </li>
        </ol>
      ) : (
        <ol>
          <li>
            {t('settings.common.remote.pair.consoleSignIn', {
              model,
              person,
              defaultValue: 'On the {{model}}, sign in as {{person}}.',
            })}
          </li>
          <li>
            {t('settings.common.remote.pair.consoleStepOpen', {
              steps: ON_CONSOLE[model],
              defaultValue: 'Open {{steps}}. It shows 8 digits.',
            })}
          </li>
          <li>
            {t('settings.common.remote.pair.consoleStepAccountId', {
              defaultValue: 'Their account ID is a long number, not their name.',
            })}{' '}
            <a href="https://psn.flipscreen.games/" target="_blank" rel="noreferrer">
              {t('settings.common.remote.pair.lookupByOnlineId', {
                defaultValue: 'Look it up by online ID',
              })}
            </a>
          </li>
        </ol>
      )}
      <div className={s.fields}>
        {pc ? null : (
          <>
            <label>
              {t('settings.common.remote.pair.whoseAccount', { defaultValue: 'Whose account' })}
              <input
                value={name}
                maxLength={60}
                placeholder={t('settings.common.remote.pair.namePlaceholder', {
                  defaultValue: 'A name for it',
                })}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label>
              {t('settings.common.remote.pair.psnAccountId', { defaultValue: 'PSN account ID' })}
              <input value={psn} autoComplete="off" onChange={(e) => setPsn(e.target.value)} />
            </label>
          </>
        )}
        <label>
          {pc
            ? 'PIN'
            : t('settings.common.remote.pair.the8Digits', { defaultValue: 'The 8 digits' })}
          <input
            className={s.pin}
            value={pin}
            inputMode="numeric"
            autoComplete="off"
            maxLength={pc ? 4 : 8}
            onChange={(e) => setPin(e.target.value.replace(/\D/g, ''))}
          />
        </label>
      </div>
      {error ? (
        <p role="alert" className={s.error}>
          {error}
        </p>
      ) : null}
      <div className={s.actions}>
        <button type="submit" className={s.primary} disabled={!ready || busy}>
          {busy
            ? pc
              ? t('settings.common.remote.pair.enterOnPc', {
                  defaultValue: 'Now enter it on the PC’s page…',
                })
              : t('settings.common.remote.pair.pairing', { defaultValue: 'Pairing…' })
            : t('settings.common.remote.pair.pair', { defaultValue: 'Pair' })}
        </button>
        <button type="button" onClick={onCancel}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </button>
      </div>
    </form>
  );
}
