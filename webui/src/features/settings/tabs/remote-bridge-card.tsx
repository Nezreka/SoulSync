/**
 * Settings > Library > Emulation & BIOS: remote play. Install the bridge, pair PlayStations and PCs,
 * and choose who plays each (the cog). Playing happens on the Games page.
 * Lazy-loaded; admins only.
 */

import clsx from 'clsx';
import { type CSSProperties, useEffect, useState } from 'react';

import { useTranslation } from '@/i18n';
import { CONSOLE_BRAND_RGB } from '@/routes/games/-ui/console-logos';

import { Btn, Card, Switch, Tag } from '../ui/parts';
import RemoteAccessDialog from './remote-access-dialog';
import {
  type RemoteBridgeStatus,
  type RemoteDiscoveredHost,
  type RemoteGameHost,
  addRemoteHost,
  deleteRemoteHost,
  discoverRemoteHosts,
  fetchRemoteBridgeStatus,
  fetchRemoteHosts,
  installRemoteBridge,
  setRemotePlayDevices,
  wakeRemoteHost,
} from './remote-bridge.api';
import { HostPhoto, modelOf } from './remote-host-photo';
import { PairForm } from './remote-pair-form';
import s from './remote-play.module.css';

const brand = (model: string) =>
  ({
    '--brand-rgb': CONSOLE_BRAND_RGB[model === 'PC' ? 'xbox' : model.toLowerCase()],
  }) as CSSProperties;

export function CogIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="3.2" />
      <path d="M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1a2 2 0 1 1-2.9 2.9l-.1-.1a1.7 1.7 0 0 0-2.8 1.2v.2a2 2 0 1 1-4 0V21a1.7 1.7 0 0 0-2.9-1.2l-.1.1a2 2 0 1 1-2.8-2.9l.1-.1A1.7 1.7 0 0 0 3 14h-.2a2 2 0 1 1 0-4H3a1.7 1.7 0 0 0 1.2-2.9l-.1-.1A2 2 0 1 1 7 4.2l.1.1A1.7 1.7 0 0 0 10 3v-.2a2 2 0 1 1 4 0V3a1.7 1.7 0 0 0 2.9 1.2l.1-.1A2 2 0 1 1 19.8 7l-.1.1A1.7 1.7 0 0 0 21 10h.2a2 2 0 1 1 0 4H21a1.7 1.7 0 0 0-1.6 1z" />
    </svg>
  );
}

function HostCard({
  host,
  canStream,
  onChanged,
  onError,
}: {
  host: RemoteGameHost;
  canStream: boolean;
  onChanged: () => void;
  onError: (e: unknown) => void;
}) {
  const { t } = useTranslation();
  const model = modelOf(host);
  const [pairing, setPairing] = useState(false);
  const [access, setAccess] = useState(false);
  const [sure, setSure] = useState(false);
  const [woken, setWoken] = useState(false);
  return (
    <article className={clsx(s.host, pairing && s.hostWide)}>
      <div className={s.hero} style={brand(model)}>
        <div>
          <strong>{host.name}</strong>
          <small>
            {model === 'PC' ? 'PC' : model} · {host.host}
          </small>
        </div>
        <HostPhoto model={model} />
      </div>
      <div className={s.hostBody}>
        {!host.paired ? (
          <p className={s.hint}>
            {t('settings.common.remote.bridge.notPaired', { defaultValue: 'Not paired yet.' })}
          </p>
        ) : null}
        {host.paired && !canStream ? (
          <p className={s.hint}>
            {t('settings.common.remote.bridge.bridgeUpdateToPlay', {
              defaultValue: 'Update the remote bridge above to play it.',
            })}
          </p>
        ) : null}
        {pairing ? (
          <PairForm
            host={host}
            onCancel={() => setPairing(false)}
            onDone={() => {
              setPairing(false);
              onChanged();
            }}
          />
        ) : sure ? (
          <div className={s.actions}>
            <span className={s.hint}>
              {t('settings.common.remote.bridge.pairAgainNote', {
                defaultValue: 'It has to be paired again after this.',
              })}
            </span>
            <button
              type="button"
              className={s.danger}
              onClick={() => void deleteRemoteHost(host.id).then(onChanged, onError)}
            >
              {t('settings.common.remote.bridge.removeNamed', {
                name: host.name,
                defaultValue: 'Remove {{name}}',
              })}
            </button>
            <button type="button" onClick={() => setSure(false)}>
              {t('settings.common.remote.bridge.keepIt', { defaultValue: 'Keep it' })}
            </button>
          </div>
        ) : (
          <div className={s.actions}>
            {host.paired ? (
              <>
                <button
                  type="button"
                  className={clsx(s.cog, s.primary)}
                  onClick={() => setAccess(true)}
                >
                  <CogIcon />
                  {t('settings.common.remote.bridge.whoCanPlay', { defaultValue: 'Who can play' })}
                </button>
                <button
                  type="button"
                  onClick={() => void wakeRemoteHost(host.id).then(() => setWoken(true), onError)}
                >
                  {woken
                    ? t('settings.common.remote.bridge.wakeSent', { defaultValue: 'Wake sent' })
                    : t('settings.common.remote.bridge.wake', { defaultValue: 'Wake' })}
                </button>
                <button type="button" onClick={() => setPairing(true)}>
                  {t('settings.common.remote.bridge.pairAgain', { defaultValue: 'Pair again' })}
                </button>
              </>
            ) : (
              <button type="button" className={s.primary} onClick={() => setPairing(true)}>
                {t('settings.common.remote.bridge.pair', { defaultValue: 'Pair' })}
              </button>
            )}
            <span className={s.spacer} />
            <button type="button" onClick={() => setSure(true)}>
              {t('settings.common.remote.bridge.remove', { defaultValue: 'Remove' })}
            </button>
          </div>
        )}
      </div>
      {access ? <RemoteAccessDialog host={host} onClose={() => setAccess(false)} /> : null}
    </article>
  );
}

export default function RemoteBridgeCard() {
  const { t } = useTranslation();
  const [bridge, setBridge] = useState<RemoteBridgeStatus | null>(null);
  const [hosts, setHosts] = useState<RemoteGameHost[]>([]);
  const [found, setFound] = useState<RemoteDiscoveredHost[] | null>(null);
  const [installing, setInstalling] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState('');
  const [byHand, setByHand] = useState({ what: 'PS5', host: '', name: '' });

  const wrong = (e: unknown) =>
    setError(
      e instanceof Error
        ? e.message
        : t('settings.common.remote.bridge.wrongGeneric', { defaultValue: 'That didn’t work.' }),
    );
  const loadHosts = () =>
    void fetchRemoteHosts()
      .then((r) => setHosts(r.hosts ?? []))
      .catch(wrong);
  useEffect(() => {
    fetchRemoteBridgeStatus().then(setBridge).catch(wrong);
    loadHosts();
  }, []);

  function install() {
    setInstalling(true);
    setError('');
    installRemoteBridge()
      .then((b) => setBridge((old) => ({ ...b, devices_can_play: old?.devices_can_play })))
      .catch(wrong)
      .finally(() => setInstalling(false));
  }
  function scan() {
    setScanning(true);
    setError('');
    discoverRemoteHosts('all', 1.5)
      .then((r) => setFound(r.discovered))
      .catch(wrong)
      .finally(() => setScanning(false));
  }
  async function add(body: Parameters<typeof addRemoteHost>[0]) {
    setError('');
    try {
      await addRemoteHost(body);
      setFound((f) => f?.filter((d) => d.host !== body.host) ?? null);
      setByHand({ ...byHand, host: '', name: '' });
      loadHosts();
    } catch (e) {
      wrong(e);
    }
  }
  function devices(on: boolean) {
    setError('');
    setBridge((b) => (b ? { ...b, devices_can_play: on } : b));
    setRemotePlayDevices(on).catch((e: unknown) => {
      setBridge((b) => (b ? { ...b, devices_can_play: !on } : b));
      wrong(e);
    });
  }

  const ready = Boolean(bridge?.installed) && !bridge?.outdated;
  const fresh = found?.filter((d) => !d.saved_id) ?? [];
  return (
    <Card
      title={t('settings.common.remote.bridge.title', { defaultValue: 'Remote play' })}
      hint={t('settings.common.remote.bridge.hint', {
        defaultValue:
          'Play your PS5, PS4 or PC from the Games page, a TV or a phone. The picture comes straight from the machine, untouched.',
      })}
      actions={
        <div className={s.actions}>
          <Tag accent={ready}>
            {!bridge
              ? t('settings.common.remote.bridge.checking', { defaultValue: 'Checking…' })
              : !bridge.installed
                ? t('settings.common.remote.bridge.notInstalled', {
                    defaultValue: 'Bridge not installed',
                  })
                : bridge.outdated
                  ? t('settings.common.remote.bridge.updateReady', { defaultValue: 'Update ready' })
                  : t('settings.common.remote.bridge.ready', { defaultValue: 'Bridge ready' })}
          </Tag>
          {bridge?.can_install && !ready ? (
            <Btn small kind="primary" busy={installing} onClick={install}>
              {installing
                ? t('settings.common.remote.bridge.installing', { defaultValue: 'Installing…' })
                : bridge.installed
                  ? t('settings.common.remote.bridge.updateBridge', {
                      defaultValue: 'Update remote bridge',
                    })
                  : t('settings.common.remote.bridge.installBridge', {
                      defaultValue: 'Install remote bridge',
                    })}
            </Btn>
          ) : null}
          <Btn small busy={scanning} onClick={scan}>
            {scanning
              ? t('settings.common.remote.bridge.looking', { defaultValue: 'Looking…' })
              : t('settings.common.remote.bridge.findConsoles', {
                  defaultValue: 'Find consoles and PCs',
                })}
          </Btn>
        </div>
      }
    >
      <div className={s.card}>
        {error ? (
          <p role="alert" className={s.error}>
            {error}
          </p>
        ) : null}
        {found && !scanning ? (
          fresh.length ? (
            <ul
              className={s.found}
              aria-label={t('settings.common.remote.bridge.foundOnNetwork', {
                defaultValue: 'Found on your network',
              })}
            >
              {fresh.map((d) => (
                <li key={d.kind + d.host}>
                  <span>
                    <strong>{d.name}</strong> ·{' '}
                    {d.kind === 'moonlight' ? 'PC' : d.host_type || 'PS5'} · {d.host}
                  </span>
                  <button
                    type="button"
                    className={s.primary}
                    onClick={() =>
                      void add({
                        kind: d.kind,
                        host: d.host,
                        name: d.name,
                        mac_address: d.mac_address || '',
                        metadata: d.host_type ? { host_type: d.host_type } : undefined,
                      })
                    }
                  >
                    {t('settings.common.remote.bridge.add', { defaultValue: 'Add' })}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className={s.hint} role="status">
              {found.length
                ? t('settings.common.remote.bridge.nothingNew', {
                    defaultValue: 'Nothing new: everything that answered is here already.',
                  })
                : t('settings.common.remote.bridge.nothingAnswered', {
                    defaultValue:
                      'Nothing answered. A console has to be on or in rest mode with Remote Play enabled, a PC has to run Sunshine or Apollo.',
                  })}
            </p>
          )
        ) : null}
        {hosts.length ? (
          <div className={s.hosts}>
            {hosts.map((h) => (
              <HostCard
                key={h.id}
                host={h}
                canStream={!bridge || Boolean(bridge.caps?.loading || bridge.caps?.[h.kind])}
                onChanged={loadHosts}
                onError={wrong}
              />
            ))}
          </div>
        ) : (
          <div className={s.empty}>
            <strong>
              {t('settings.common.remote.bridge.emptyTitle', {
                defaultValue: 'No console or PC yet',
              })}
            </strong>
            <p className={s.hint}>
              {t('settings.common.remote.bridge.emptyHint', {
                defaultValue:
                  'Turn on Remote Play on the PlayStation, or run Sunshine or Apollo on the PC, then find it here.',
              })}
            </p>
            <button type="button" className={s.primary} disabled={scanning} onClick={scan}>
              {t('settings.common.remote.bridge.findConsoles', {
                defaultValue: 'Find consoles and PCs',
              })}
            </button>
          </div>
        )}
        <details className={s.byHand}>
          <summary>
            {t('settings.common.remote.bridge.addByAddress', {
              defaultValue: 'Add one by its address',
            })}
          </summary>
          <form
            className={s.fields}
            onSubmit={(e) => {
              e.preventDefault();
              if (!byHand.host.trim()) return;
              const { what, host, name } = byHand;
              void add(
                what === 'PC'
                  ? { kind: 'moonlight', host, name }
                  : { kind: 'chiaki', host, name, metadata: { host_type: what } },
              );
            }}
          >
            <label>
              {t('settings.common.remote.bridge.whatItIs', { defaultValue: 'What it is' })}
              <select
                value={byHand.what}
                onChange={(e) => setByHand({ ...byHand, what: e.target.value })}
              >
                <option value="PS5">PS5</option>
                <option value="PS4">PS4</option>
                <option value="PC">
                  {t('settings.common.remote.bridge.pcWithSunshine', {
                    defaultValue: 'PC with Sunshine or Apollo',
                  })}
                </option>
              </select>
            </label>
            <label>
              {t('settings.common.remote.bridge.address', { defaultValue: 'Address' })}
              <input
                value={byHand.host}
                placeholder="192.168.1.50"
                onChange={(e) => setByHand({ ...byHand, host: e.target.value })}
              />
            </label>
            <label>
              {t('settings.common.remote.bridge.nameLabel', { defaultValue: 'Name' })}
              <input
                value={byHand.name}
                placeholder={t('settings.common.remote.bridge.optional', {
                  defaultValue: 'Optional',
                })}
                onChange={(e) => setByHand({ ...byHand, name: e.target.value })}
              />
            </label>
            <div className={s.actions}>
              <button type="submit" disabled={!byHand.host.trim()}>
                {t('settings.common.remote.bridge.add', { defaultValue: 'Add' })}
              </button>
            </div>
          </form>
        </details>
        <label htmlFor="remote-play-devices" className={s.devices}>
          <span>
            <strong>
              {t('settings.common.remote.bridge.devicesTitle', {
                defaultValue: 'Play on TV and phone apps',
              })}
            </strong>
            <span className={s.hint}>
              {t('settings.common.remote.bridge.devicesHint', {
                defaultValue:
                  'They show under Games there, for whoever may play them. A profile without a PIN is open to whoever holds that remote.',
              })}
            </span>
          </span>
          <Switch
            id="remote-play-devices"
            checked={Boolean(bridge?.devices_can_play)}
            disabled={!bridge}
            onChange={(e) => devices(e.target.checked)}
          />
        </label>
      </div>
    </Card>
  );
}
