/**
 * Lazy-loaded Remote Streaming Bridge card (PC/Steam Moonlight & PS5/PS4 pairing/wake).
 * Admin-only to configure and drive; non-admin profiles can watch live PC streams
 * without co-op or handoff.
 */

import { useEffect, useState } from 'react';

import { appURL } from '@/platform/url-base';

import { Btn, Card, Select, Switch, Tag, TextField } from '../ui/parts';
import {
  type RemoteApp,
  type RemoteBridgeStatus,
  type RemoteDiscoveredHost,
  type RemoteGameHost,
  type RemoteHostKind,
  addRemoteHost,
  deleteRemoteHost,
  discoverRemoteHosts,
  fetchRemoteBridgeStatus,
  fetchRemoteHostApps,
  fetchRemoteHosts,
  installRemoteBridge,
  pairRemoteHost,
  setRemotePlayDevices,
  startRemoteSession,
  wakeRemoteHost,
} from './remote-bridge.api';

function browserSupportsWebRtcHevc(): boolean {
  try {
    const caps = RTCRtpReceiver.getCapabilities?.('video');
    return Boolean(
      caps?.codecs?.some((c) => {
        const mime = (c.mimeType || '').toLowerCase();
        return mime === 'video/h265' || mime === 'video/hevc';
      }),
    );
  } catch {
    return false;
  }
}

export default function RemoteBridgeCard() {
  const [bridge, setBridge] = useState<RemoteBridgeStatus | null>(null);
  const [hosts, setHosts] = useState<RemoteGameHost[]>([]);
  const [discovered, setDiscovered] = useState<RemoteDiscoveredHost[]>([]);
  const [busyInstall, setBusyInstall] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const [newKind, setNewKind] = useState<RemoteHostKind>('moonlight');
  const [newHost, setNewHost] = useState('');
  const [newName, setNewName] = useState('');
  const [newMac, setNewMac] = useState('');

  const [pairId, setPairId] = useState<string | null>(null);
  const [pairPin, setPairPin] = useState('');
  const [pairPsn, setPairPsn] = useState('');
  const [pairing, setPairing] = useState(false);

  const [appsByHost, setAppsByHost] = useState<Record<string, RemoteApp[]>>({});

  const load = () => {
    fetchRemoteBridgeStatus()
      .then(setBridge)
      .catch((e: unknown) =>
        setError(e instanceof Error ? e.message : "Couldn't check the remote bridge."),
      );
    fetchRemoteHosts()
      .then((r) => setHosts(r.hosts))
      .catch(() => undefined);
  };
  useEffect(load, []);

  const onInstall = () => {
    setBusyInstall(true);
    setError(null);
    installRemoteBridge()
      .then((b) => {
        setBridge(b);
        setNotice('Remote streaming bridge installed.');
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : 'Bridge install failed.'))
      .finally(() => setBusyInstall(false));
  };

  const onScan = () => {
    setScanning(true);
    setError(null);
    discoverRemoteHosts('all', 1.5)
      .then((r) => {
        setDiscovered(r.discovered);
        if (r.discovered.length === 0) {
          setNotice('No Sunshine/Apollo PCs or PlayStation consoles answered on this LAN.');
        } else {
          setNotice(`Found ${r.discovered.length} remote host(s) on your LAN.`);
        }
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : 'LAN scan failed.'))
      .finally(() => setScanning(false));
  };

  const onAdd = async (
    kind: RemoteHostKind,
    host: string,
    name = '',
    mac = '',
    metadata?: Record<string, unknown>,
  ) => {
    setError(null);
    try {
      await addRemoteHost({
        kind,
        host: host.trim(),
        name: name.trim(),
        mac_address: mac.trim(),
        metadata,
      });
      setNewHost('');
      setNewName('');
      setNewMac('');
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Could not add remote host.');
    }
  };

  const onPair = async (h: RemoteGameHost) => {
    setPairing(true);
    setError(null);
    try {
      await pairRemoteHost(h.id, {
        pin: pairPin.trim(),
        ...(h.kind === 'chiaki' ? { psn_account_id: pairPsn.trim() } : {}),
      });
      setPairId(null);
      setPairPin('');
      setPairPsn('');
      setNotice(`Paired ${h.name}.`);
      load();
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Pairing failed.');
    } finally {
      setPairing(false);
    }
  };

  const onWake = async (h: RemoteGameHost) => {
    setError(null);
    try {
      await wakeRemoteHost(h.id);
      setNotice(`Sent wake signal to ${h.name}.`);
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Wake failed.');
    }
  };

  const onLoadApps = async (h: RemoteGameHost) => {
    setError(null);
    try {
      const res = await fetchRemoteHostApps(h.id);
      setAppsByHost((prev) => ({ ...prev, [h.id]: res.apps }));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Could not load apps from host.');
    }
  };

  const onLaunch = async (h: RemoteGameHost, app?: RemoteApp) => {
    setError(null);
    try {
      const preferHevc = Boolean(bridge?.caps?.hevc) && browserSupportsWebRtcHevc();
      const res = await startRemoteSession(h.id, {
        app_id: app?.id,
        app_title: app?.title,
        wake: true,
        prefer_hevc: preferHevc,
      });
      window.location.assign(appURL(`/games/play/${encodeURIComponent(res.session.session_id)}`));
    } catch (e: unknown) {
      setError(e instanceof Error ? e.message : 'Could not start remote stream.');
    }
  };

  const onDevicesCanPlay = (on: boolean) => {
    setError(null);
    setBridge((b) => (b ? { ...b, devices_can_play: on } : b));
    setRemotePlayDevices(on).catch((e: unknown) => {
      setBridge((b) => (b ? { ...b, devices_can_play: !on } : b));
      setError(e instanceof Error ? e.message : "Couldn't save that.");
    });
  };

  const ready = Boolean(bridge?.installed) && !bridge?.outdated;
  const chiakiLiveSupported = Boolean(bridge?.caps?.chiaki);

  return (
    <Card
      title="Remote play bridges (PC / Steam & PS5 / PS4)"
      hint={
        chiakiLiveSupported
          ? "Stream games from your Sunshine/Apollo PC or paired PlayStation 5/4 through SoulSync's WebRTC player with zero re-encoding. Admin-only to configure and drive."
          : "Stream games from your Sunshine/Apollo PC through SoulSync's WebRTC player with zero re-encoding. PlayStation 5/4 currently supports LAN discovery, PIN pairing, and standby wakeup — update the remote bridge to enable live PS5/PS4 streaming. Admin-only to configure and drive."
      }
      actions={
        <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
          <Tag accent={ready}>
            {!bridge
              ? 'Checking…'
              : !bridge.installed
                ? 'Bridge not installed'
                : bridge.outdated
                  ? 'Update ready'
                  : 'Bridge ready'}
          </Tag>
          {bridge?.caps?.moonlight ? <Tag accent>PC / Steam</Tag> : null}
          {bridge?.caps?.hevc ? <Tag accent>HEVC</Tag> : null}
          {chiakiLiveSupported ? <Tag accent>PS5 / PS4</Tag> : null}
          {bridge?.can_install && (!bridge.installed || bridge.outdated) ? (
            <Btn small kind="primary" busy={busyInstall} onClick={onInstall}>
              {busyInstall
                ? 'Installing…'
                : bridge.installed
                  ? 'Update remote bridge'
                  : 'Install remote bridge'}
            </Btn>
          ) : null}
          <Btn small busy={scanning} onClick={onScan}>
            {scanning ? 'Scanning…' : 'Scan LAN'}
          </Btn>
        </div>
      }
    >
      <div
        style={{
          padding: '12px 16px 16px',
          display: 'flex',
          flexDirection: 'column',
          gap: 12,
          fontSize: 12.5,
          color: 'var(--text-secondary)',
        }}
      >
        {error ? (
          <span role="alert" style={{ color: 'var(--danger)' }}>
            {error}
          </span>
        ) : null}
        {notice ? <span>{notice}</span> : null}

        <label
          htmlFor="remote-play-devices"
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 16,
          }}
        >
          <span>
            <strong style={{ color: 'var(--text-primary)', display: 'block' }}>
              Play on TV and phone apps
            </strong>
            Your paired consoles and PCs show under Games in the Android app, on admin profiles
            only. Whoever holds that TV&apos;s remote can wake and play them, so give the profile a
            PIN. Pairing and removing stay here.
          </span>
          <Switch
            id="remote-play-devices"
            checked={Boolean(bridge?.devices_can_play)}
            disabled={!bridge}
            onChange={(e) => onDevicesCanPlay(e.target.checked)}
          />
        </label>

        {discovered.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            <strong style={{ color: 'var(--text-primary)' }}>Found on your LAN</strong>
            {discovered.map((d) => (
              <div
                key={`${d.kind}-${d.host}`}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                }}
              >
                <span>
                  {d.name} ({d.kind === 'moonlight' ? 'PC / Steam' : d.host_type || 'PS5'}) ·{' '}
                  <code>{d.host}</code>
                </span>
                {d.saved_id ? (
                  <Tag accent={Boolean(d.paired)}>{d.paired ? 'Paired' : 'Saved'}</Tag>
                ) : (
                  <Btn
                    small
                    onClick={() =>
                      void onAdd(
                        d.kind,
                        d.host,
                        d.name,
                        d.mac_address || '',
                        d.host_type ? { host_type: d.host_type } : undefined,
                      )
                    }
                  >
                    Add
                  </Btn>
                )}
              </div>
            ))}
          </div>
        ) : null}

        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
          <Select
            aria-label="Remote host type"
            value={newKind}
            onChange={(e) => setNewKind(e.target.value as RemoteHostKind)}
          >
            <option value="moonlight">PC / Steam (Sunshine / Apollo)</option>
            <option value="chiaki">PlayStation 5 / 4</option>
          </Select>
          <TextField
            aria-label="Host IP or hostname"
            placeholder="192.168.1.50"
            value={newHost}
            onChange={(e) => setNewHost(e.target.value)}
          />
          <TextField
            aria-label="Display name"
            placeholder="Gaming PC or Living Room PS5"
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
          />
          {newKind === 'moonlight' ? (
            <TextField
              aria-label="MAC address (optional for Wake-on-LAN)"
              placeholder="MAC (optional)"
              value={newMac}
              onChange={(e) => setNewMac(e.target.value)}
            />
          ) : null}
          <Btn
            small
            kind="primary"
            disabled={!newHost.trim()}
            onClick={() => void onAdd(newKind, newHost, newName, newMac)}
          >
            Add host
          </Btn>
        </div>

        {hosts.length > 0 ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {hosts.map((h) => (
              <div
                key={h.id}
                style={{
                  border: '1px solid var(--line-a08)',
                  borderRadius: 8,
                  padding: '10px 12px',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 8,
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    flexWrap: 'wrap',
                    gap: 8,
                  }}
                >
                  <span>
                    <strong style={{ color: 'var(--text-primary)' }}>{h.name}</strong>{' '}
                    <Tag>
                      {h.kind === 'moonlight'
                        ? 'PC / Steam'
                        : String(h.metadata?.host_type || 'PS5')}
                    </Tag>{' '}
                    <Tag accent={h.paired}>{h.paired ? 'Paired' : 'Not paired'}</Tag>{' '}
                    {h.kind === 'chiaki' && !chiakiLiveSupported ? (
                      <Tag>Pairing &amp; wake only</Tag>
                    ) : null}{' '}
                    <code>{h.host}</code>
                  </span>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {!h.paired ? (
                      <Btn
                        small
                        kind="primary"
                        onClick={() => setPairId(pairId === h.id ? null : h.id)}
                      >
                        Pair
                      </Btn>
                    ) : (
                      <>
                        <Btn small onClick={() => void onWake(h)}>
                          Wake
                        </Btn>
                        {h.kind === 'moonlight' ? (
                          <Btn small onClick={() => void onLoadApps(h)}>
                            Apps
                          </Btn>
                        ) : chiakiLiveSupported ? (
                          <Btn small kind="primary" onClick={() => void onLaunch(h)}>
                            Play
                          </Btn>
                        ) : null}
                      </>
                    )}
                    <Btn small kind="ghost" onClick={() => void deleteRemoteHost(h.id).then(load)}>
                      Remove
                    </Btn>
                  </div>
                </div>

                {pairId === h.id ? (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                    <TextField
                      aria-label="Pairing PIN"
                      placeholder={
                        h.kind === 'moonlight'
                          ? '4 digits, then PIN pairing on Apollo (not OTP)'
                          : '8-digit PS5/PS4 PIN'
                      }
                      value={pairPin}
                      onChange={(e) => setPairPin(e.target.value)}
                    />
                    {h.kind === 'chiaki' ? (
                      <TextField
                        aria-label="PSN Account ID"
                        placeholder="PSN Account ID (base64 or decimal)"
                        value={pairPsn}
                        onChange={(e) => setPairPsn(e.target.value)}
                      />
                    ) : null}
                    <Btn
                      small
                      kind="primary"
                      busy={pairing}
                      disabled={!pairPin.trim()}
                      onClick={() => void onPair(h)}
                    >
                      {pairing
                        ? h.kind === 'moonlight'
                          ? 'Now type it on Apollo or Sunshine’s PIN page…'
                          : 'Pairing…'
                        : 'Confirm PIN'}
                    </Btn>
                  </div>
                ) : null}

                {appsByHost[h.id]?.length ? (
                  <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                    {appsByHost[h.id].map((app) => (
                      <Btn key={app.id} small onClick={() => void onLaunch(h, app)}>
                        Play {app.title}
                      </Btn>
                    ))}
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        ) : (
          <span>No PC or PlayStation hosts added yet. Click Scan LAN or add an IP above.</span>
        )}
      </div>
    </Card>
  );
}
