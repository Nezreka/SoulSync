/** pair a console or a PC, or a console again for someone else's PSN account */
import { type FormEvent, useState } from 'react';

import { type RemoteGameHost, pairRemoteHost } from './remote-bridge.api';
import { modelOf } from './remote-host-photo';
import s from './remote-play.module.css';

const ON_CONSOLE: Record<string, string> = {
  PS5: 'Settings, System, Remote Play, Link Device',
  PS4: 'Settings, Remote Play Connection Settings, Add Device',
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
      setError(err instanceof Error ? err.message : 'Pairing failed.');
    } finally {
      setBusy(false);
    }
  }
  return (
    <form className={s.pair} onSubmit={(e) => void pair(e)}>
      {pc ? (
        <ol>
          <li>Make up a 4 digit PIN and type it here.</li>
          <li>
            Press Pair, then open Sunshine’s or Apollo’s own page and enter the same PIN there.
          </li>
        </ol>
      ) : (
        <ol>
          <li>
            On the {model}, sign in as {another ? 'the person this is for' : 'the person who plays'}
            .
          </li>
          <li>Open {ON_CONSOLE[model]}. It shows 8 digits.</li>
          <li>
            Their account ID is a long number, not their name.{' '}
            <a href="https://psn.flipscreen.games/" target="_blank" rel="noreferrer">
              Look it up by online ID
            </a>
          </li>
        </ol>
      )}
      <div className={s.fields}>
        {pc ? null : (
          <>
            <label>
              Whose account
              <input
                value={name}
                maxLength={60}
                placeholder="A name for it"
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label>
              PSN account ID
              <input value={psn} autoComplete="off" onChange={(e) => setPsn(e.target.value)} />
            </label>
          </>
        )}
        <label>
          {pc ? 'PIN' : 'The 8 digits'}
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
          {busy ? (pc ? 'Now enter it on the PC’s page…' : 'Pairing…') : 'Pair'}
        </button>
        <button type="button" onClick={onCancel}>
          Cancel
        </button>
      </div>
    </form>
  );
}
