/**
 * Link a device (DESIGN-CONNECT 11, mobile-app #6): a TV or phone that
 * doesn't know this server yet shows a short code (ABC-123). type it here,
 * see which device is asking, and approve it. the device then checks this
 * server's fingerprint and finishes on its own screen.
 *
 * admins can always link. with "Let people link their own devices" on,
 * everyone who may use the apps can, and the device joins as them.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { confirmIdentity } from '@/platform/step-up';

import {
  approveDeviceLink,
  claimDeviceCode,
  denyDeviceLink,
  deviceLinkQuery,
  setOwnDeviceLinking,
  type DeviceLinkClaim,
  type DeviceLinkStatus,
} from '../../-player.api';
import { styles as k } from '../kit';
import { notifyError } from '../notice';
import { Card, Row, Switch, useSaved } from './kit';
import p from './settings.module.css';

const SYMBOLS = /[^0-9A-Z]/g;

/** 7ec6b624de80 -> 7EC6-B624-DE80, as the apps show it */
export function groupFingerprint(fp: string): string {
  return (fp.toUpperCase().match(/.{1,4}/g) ?? []).join('-');
}

/** what someone typed, shown as ABC-123 */
export function formatShortCode(raw: string): string {
  const clean = raw.toUpperCase().replace(SYMBOLS, '').slice(0, 6);
  return clean.length > 3 ? `${clean.slice(0, 3)}-${clean.slice(3)}` : clean;
}

export function LinkDeviceSection() {
  const status = useQuery(deviceLinkQuery());
  if (status.isLoading) return <div className={p.card} aria-busy="true" />;
  const data = status.data;
  if (!data) {
    return (
      <Card>
        <Row label="Couldn't load device linking" help="Try again in a moment.">
          <span />
        </Row>
      </Card>
    );
  }
  return (
    <>
      {data.is_admin ? <OwnDevicesSwitch on={data.own_devices} /> : null}
      {!data.available ? (
        <Card>
          <Row label="Not available right now" help={data.words ?? undefined}>
            <span />
          </Row>
        </Card>
      ) : !data.allowed ? (
        <Card>
          <Row
            label="Ask an admin to link your device"
            help="On this server only admins link devices with a code."
          >
            <span />
          </Row>
        </Card>
      ) : (
        <LinkFlow status={data} />
      )}
    </>
  );
}

function OwnDevicesSwitch({ on }: { on: boolean }) {
  const queryClient = useQueryClient();
  const onSaved = useSaved();
  const save = useMutation({
    mutationFn: setOwnDeviceLinking,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: deviceLinkQuery().queryKey });
      onSaved();
    },
    onError: notifyError("Couldn't save that setting"),
  });
  return (
    <Card label="On this server">
      <Row
        label="Let people link their own devices"
        help="On: anyone who may use the apps can link a TV or phone, and it joins as them. Off: only admins link devices, and the device picks its profile itself."
      >
        <Switch
          on={on}
          label="Let people link their own devices"
          busy={save.isPending}
          onChange={(next) => save.mutate(next)}
        />
      </Row>
    </Card>
  );
}

type Step =
  | { at: 'enter' }
  | { at: 'confirm'; claim: DeviceLinkClaim }
  | { at: 'done'; name: string; joined: boolean };

function LinkFlow({ status }: { status: DeviceLinkStatus }) {
  const [code, setCode] = useState('');
  const [step, setStep] = useState<Step>({ at: 'enter' });
  const [error, setError] = useState<string | null>(null);

  const claim = useMutation({
    mutationFn: claimDeviceCode,
    onSuccess: (res) => {
      setError(null);
      setStep({ at: 'confirm', claim: res.claim });
    },
    onError: (e: Error) => setError(e.message || "That code didn't work."),
  });
  const approve = useMutation({
    // asked before the call, not inside it (platform/step-up.ts). cancelled: the card stays
    mutationFn: async (id: string) => ((await confirmIdentity()) ? approveDeviceLink(id) : null),
    onSuccess: (res) => {
      if (!res) return;
      setCode('');
      setStep({ at: 'done', name: res.device_name, joined: res.binds_profile });
    },
    onError: (e: Error) => {
      setError(e.message || "Couldn't link it. Start again on the device.");
      setStep({ at: 'enter' });
    },
  });
  const deny = useMutation({
    mutationFn: denyDeviceLink,
    onSettled: () => {
      setCode('');
      setStep({ at: 'enter' });
    },
  });

  const ready = code.replace('-', '').length === 6;

  if (step.at === 'confirm') {
    const c = step.claim;
    const app = [c.app, c.app_version].filter(Boolean).join(' ');
    return (
      <Card label="Is this your device?">
        <Row
          stacked
          label={`${c.device_name} wants to join`}
          help={
            <>
              {app ? `${app}. ` : null}
              {c.binds_profile
                ? `It will sign in as ${status.profile_name ?? 'you'}.`
                : 'It picks its profile on its own screen.'}{' '}
              Only approve a device you're looking at.
              {status.fingerprint ? (
                <>
                  {' '}
                  It will show this server's fingerprint: {groupFingerprint(status.fingerprint)}.
                </>
              ) : null}
            </>
          }
        >
          <div className={k.toolbar}>
            <button
              type="button"
              className={k.btnPrimary}
              onClick={() => approve.mutate(c.claim_id)}
              disabled={approve.isPending || deny.isPending}
              data-nav
            >
              Approve
            </button>
            <button
              type="button"
              className={k.btn}
              onClick={() => deny.mutate(c.claim_id)}
              disabled={approve.isPending || deny.isPending}
              data-nav
            >
              Not mine
            </button>
          </div>
        </Row>
      </Card>
    );
  }

  return (
    <Card label="Link a device">
      {step.at === 'done' ? (
        <Row
          stacked
          label={`${step.name} is linked`}
          help={
            <>
              {step.joined
                ? 'It checks this server and signs in on its own screen.'
                : 'It checks this server, then picks its profile on its own screen.'}
              {status.fingerprint
                ? ` The fingerprint it shows should be ${groupFingerprint(status.fingerprint)}.`
                : null}
            </>
          }
        >
          <span />
        </Row>
      ) : null}
      <Row
        stacked
        label="Code on the device"
        help="Open the SoulSync app on the TV or phone, choose to sign in with a code, and type the code it shows."
      >
        <form
          className={k.toolbar}
          onSubmit={(e) => {
            e.preventDefault();
            if (ready && !claim.isPending) claim.mutate(code);
          }}
        >
          <input
            type="text"
            className={p.field}
            inputMode="text"
            autoComplete="off"
            autoCapitalize="characters"
            spellCheck={false}
            maxLength={7}
            placeholder="ABC-123"
            aria-label="Code on the device"
            value={code}
            onChange={(e) => {
              setError(null);
              setCode(formatShortCode(e.target.value));
            }}
            data-nav
          />
          <button
            type="submit"
            className={k.btnPrimary}
            disabled={!ready || claim.isPending}
            data-nav
          >
            {claim.isPending ? 'Looking…' : 'Continue'}
          </button>
        </form>
      </Row>
      {error ? (
        <Row label="That didn't work" help={error}>
          <span />
        </Row>
      ) : null}
    </Card>
  );
}
