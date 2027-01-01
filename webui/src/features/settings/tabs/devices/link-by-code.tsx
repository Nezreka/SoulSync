/**
 * A TV or phone that shows a short code (ABC-123): type it here, see which
 * device is asking, and let it in. The other way round, a code from this
 * server typed into the device, is "Add a device" beside it.
 *
 * The player has the same under Settings > Link a device, for people who may
 * link their own devices but have no settings here.
 */

import { useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';

import { Btn, FieldLine, Note, Row, Say, Switch, TextField } from '../../ui';
import {
  approveLink,
  claimLink,
  denyLink,
  getLinking,
  type LinkClaim,
  type LinkStatus,
  setOwnDevices,
} from './api';
import css from './devices.module.css';
import { groupFingerprint } from './server-fingerprint';

/** what somebody typed, shown as ABC-123 */
export function shortCode(raw: string) {
  const clean = raw
    .toUpperCase()
    .replace(/[^0-9A-Z]/g, '')
    .slice(0, 6);
  return clean.length > 3 ? `${clean.slice(0, 3)}-${clean.slice(3)}` : clean;
}

type Step =
  | { at: 'type' }
  | { at: 'ask'; claim: LinkClaim; profile: string | null }
  | { at: 'done'; name: string; joined: boolean };

export function LinkByCode({ opened, onLinked }: { opened: number; onLinked: () => void }) {
  const { t } = useTranslation();
  const [status, setStatus] = useState<LinkStatus | null>(null);
  const [code, setCode] = useState('');
  const [step, setStep] = useState<Step>({ at: 'type' });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<'find' | 'yes' | 'no' | 'switch' | null>(null);

  useEffect(() => {
    if (opened <= 0) return;
    const stop = new AbortController();
    getLinking(stop.signal).then(
      (r) => {
        if (r.ok) setStatus(r.data);
      },
      () => {},
    );
    return () => stop.abort();
  }, [opened]);

  // a server that can't say: the other way still works
  if (!status) return null;

  const find = async () => {
    if (code.length !== 7 || busy) return;
    setBusy('find');
    setError(null);
    const r = await claimLink(code);
    setBusy(null);
    if (r.ok) setStep({ at: 'ask', claim: r.data.claim, profile: r.data.profile_name });
    else setError(r.message);
  };

  const answer = async (claim: LinkClaim, yes: boolean) => {
    setBusy(yes ? 'yes' : 'no');
    setError(null);
    const r = yes ? await approveLink(claim.claim_id) : await denyLink(claim.claim_id);
    setBusy(null);
    if (!yes) {
      setCode('');
      setStep({ at: 'type' });
      return;
    }
    if (!r.ok) {
      setError(r.message);
      // somebody who closed "confirm it's you" may press again
      if (r.status !== 403) setStep({ at: 'type' });
      return;
    }
    setCode('');
    setStep({ at: 'done', name: claim.device_name, joined: claim.binds_profile });
    onLinked();
  };

  const own = async (on: boolean) => {
    setBusy('switch');
    setError(null);
    const r = await setOwnDevices(on);
    setBusy(null);
    if (r.ok) setStatus({ ...status, own_devices: on });
    else setError(r.message);
  };

  const app =
    step.at === 'ask' ? [step.claim.app, step.claim.app_version].filter(Boolean).join(' ') : '';
  return (
    <div data-link-by-code>
      {!status.available ? (
        <Row
          label={t('settings.devices.link.label', {
            defaultValue: 'A TV or phone that shows a code',
          })}
          help={status.words ?? undefined}
        >
          <span />
        </Row>
      ) : step.at === 'ask' ? (
        <Row
          stack
          label={t('settings.devices.link.asks', {
            name: step.claim.device_name,
            defaultValue: '{{name}} wants to join',
          })}
          help={
            <>
              {app ? `${app}. ` : ''}
              {step.claim.binds_profile
                ? t('settings.devices.link.joinsAs', {
                    name: step.profile ?? '',
                    defaultValue: 'It signs in as {{name}}.',
                  })
                : t('settings.devices.link.picks', {
                    defaultValue: 'It picks its profile on its own screen.',
                  })}{' '}
              {t('settings.devices.link.onlyYours', {
                defaultValue: "Only let in a device you're looking at.",
              })}
            </>
          }
        >
          <FieldLine wrap>
            <Btn
              kind="primary"
              busy={busy === 'yes'}
              disabled={!!busy}
              onClick={() => void answer(step.claim, true)}
            >
              {t('settings.devices.link.approve', { defaultValue: 'Let it in' })}
            </Btn>
            <Btn
              kind="ghost"
              busy={busy === 'no'}
              disabled={!!busy}
              onClick={() => void answer(step.claim, false)}
            >
              {t('settings.devices.link.deny', { defaultValue: 'Not mine' })}
            </Btn>
          </FieldLine>
        </Row>
      ) : (
        <Row
          stack
          htmlFor="devices-short-code"
          label={t('settings.devices.link.label', {
            defaultValue: 'A TV or phone that shows a code',
          })}
          help={t('settings.devices.link.help', {
            defaultValue:
              'Pick "Sign in with a code" in the SoulSync app on it, then type the code it shows.',
          })}
        >
          <FieldLine wrap>
            <TextField
              id="devices-short-code"
              className={css.shortCode}
              mono
              placeholder="ABC-123"
              autoComplete="off"
              autoCapitalize="characters"
              spellCheck={false}
              maxLength={7}
              value={code}
              onChange={(e) => {
                setError(null);
                setCode(shortCode(e.target.value));
                if (step.at === 'done') setStep({ at: 'type' });
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void find();
              }}
            />
            <Btn busy={busy === 'find'} disabled={code.length !== 7} onClick={() => void find()}>
              {t('settings.devices.link.go', { defaultValue: 'Link it' })}
            </Btn>
          </FieldLine>
        </Row>
      )}
      {error || step.at === 'done' ? (
        <div className={css.pad}>
          {error ? <Note>{error}</Note> : null}
          {step.at === 'done' ? (
            <Say tone="ok">
              {step.joined
                ? t('settings.devices.link.doneJoined', {
                    name: step.name,
                    defaultValue: '{{name}} is linked and signs in by itself.',
                  })
                : t('settings.devices.link.donePicks', {
                    name: step.name,
                    defaultValue: '{{name}} is linked. Now pick a profile on its screen.',
                  })}{' '}
              {status.fingerprint
                ? t('settings.devices.link.fingerprint', {
                    code: groupFingerprint(status.fingerprint),
                    defaultValue: 'The fingerprint it shows should be {{code}}.',
                  })
                : ''}
            </Say>
          ) : null}
        </div>
      ) : null}
      <Row
        label={t('settings.devices.link.ownLabel', {
          defaultValue: 'Let people link their own devices',
        })}
        htmlFor="devices-own-toggle"
        help={t('settings.devices.link.ownHelp', {
          defaultValue:
            'Anyone who may use the apps can let in a TV or phone themselves, and it signs in as them. Off, only admins can.',
        })}
      >
        <Switch
          id="devices-own-toggle"
          checked={status.own_devices}
          disabled={busy === 'switch'}
          onChange={(e) => void own(e.target.checked)}
        />
      </Row>
    </div>
  );
}
