/**
 * Settings > Devices (PAIRING_SPEC.md 7): listen anywhere. Four pills, one
 * job each: Paired devices ("Add a device" with its code and QR, the code a
 * TV shows, what is still waiting, and the list), Reach from outside (whether devices get in,
 * the router, addresses, this server's technical details), Music apps, and
 * Friend servers. Inviting a person is People > Invites; a line under the
 * list goes there.
 *
 * Admins only: for anyone else, and when the API says no, nothing is drawn.
 * Each thing saves with its own button, so the page's save status hides here.
 */

import { type ReactNode, useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { QrImage } from '@/platform/qr/qr-image';

import type { SettingsTabProps } from '../../host';
import type { RemoteAccess } from './remote-access-api';

import { nav, useNav } from '../../nav';
import {
  Btn,
  Card,
  CopyValue,
  FieldLine,
  Item,
  itemClass,
  Items,
  More,
  Note,
  Row,
  Say,
  StatusWords,
  Switch,
  TextArea,
  TextField,
} from '../../ui';
import { Icon } from '../../ui/icons';
import s from '../../ui/settings.module.css';
import { ViewPanel } from '../downloads/downloads-page';
import { useViewer } from '../people/data';
import { openPeopleSettings } from '../people/people-tab';
import {
  type Address,
  cancelCode,
  checkReachability,
  type CheckResult,
  createCode,
  type Device,
  getCodes,
  getDevices,
  getProbe,
  getServer,
  type LiveCode,
  type NewCode,
  type PairingStatus,
  type Probe,
  saveAddresses,
  setUpnpEnabled,
  type ServerInfo,
  type UpnpStatus,
} from './api';
import { DeviceList, WaitingDevice } from './device-list';
import css from './devices.module.css';
import { FriendServersSection } from './friend-servers';
import { LinkByCode } from './link-by-code';
import { MusicAppsCard } from './music-apps';
import { type NextStep, reachSummary, ReachSummary } from './reach-summary';
import { RemoteAccessCard } from './remote-access';
import { groupFingerprint } from './server-fingerprint';
import { WorkersSection } from './workers';

export const DEVICES_TAB = 'devices';

/** its pills (nav.ts) */
type DevicesView = 'paired' | 'outside' | 'apps' | 'friends' | 'workers';

// where the player app is downloaded, for a phone that doesn't have it yet
const APP_RELEASES = 'https://github.com/Nezreka/soulsync-mobile-app/releases';

const toast = (message: string, type = 'info') =>
  (window as Window & { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);

/** seconds as "9:41" */
export function clock(seconds: number) {
  const n = Math.max(0, Math.floor(seconds));
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`;
}

function useTick(on: boolean) {
  const [, setTick] = useState(0);
  useEffect(() => {
    if (!on) return;
    const t = window.setInterval(() => setTick((n) => n + 1), 1000);
    return () => window.clearInterval(t);
  }, [on]);
}

/** a countdown that started at `seconds` when `since` was taken */
function left(seconds: number, since: number) {
  return seconds - (Date.now() - since) / 1000;
}

interface Data {
  devices: Device[];
  codes: LiveCode[];
  server: ServerInfo | null;
  at: number;
}

export function DevicesPage({ opened, active }: SettingsTabProps) {
  const { t } = useTranslation();
  const me = useViewer();
  const place = useNav();
  const here = place.tab === DEVICES_TAB;
  const [data, setData] = useState<Data | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [shown, setShown] = useState<{ code: NewCode; at: number } | null>(null);
  const [busy, setBusy] = useState(false);
  // reach from outside: read by its card, said at the top of the page
  const [ra, setRa] = useState<RemoteAccess | null>(null);
  const [fresh, setFresh] = useState(0);
  const [poke, setPoke] = useState(0);
  const [stepBusy, setStepBusy] = useState(false);
  const [checking, setChecking] = useState(false);

  const reload = useCallback(async () => {
    // the devices draw as soon as they're here; this server's details (the
    // slower read, addresses and pairing) fill in after, never holding the list
    const server = getServer();
    const [d, c] = await Promise.all([getDevices(), getCodes()]);
    if (!d.ok || !c.ok) {
      const bad = !d.ok ? d : !c.ok ? c : null;
      if (bad && bad.status === 403) setForbidden(true);
      setError(
        bad
          ? bad.message
          : t('settings.devices.tab.error.unknown', { defaultValue: "That didn't work." }),
      );
      return;
    }
    setError(null);
    setData((prev) => ({
      devices: d.data.devices || [],
      codes: c.data.codes || [],
      server: prev?.server ?? null,
      at: Date.now(),
    }));
    const sv = await server;
    if (sv.ok) setData((prev) => (prev ? { ...prev, server: sv.data } : prev));
  }, [t]);

  useEffect(() => {
    if (me.admin && opened > 0) void reload();
  }, [me.admin, opened, reload]);

  const waiting = !!data?.devices.some((d) => d.state === 'unprofiled');
  // while a code is up or a device is picking, and the tab is open, look
  // again now and then
  useEffect(() => {
    if (!active || (!shown && !waiting)) return;
    const timer = window.setInterval(() => void reload(), 5000);
    return () => window.clearInterval(timer);
  }, [active, shown, waiting, reload]);
  useTick(active && (!!shown || !!data?.codes.length || waiting));

  // the card's answer came back after a look again: the top stops spinning
  const gotRa = useCallback((next: RemoteAccess) => {
    setRa(next);
    setChecking(false);
  }, []);

  if (!me.admin || forbidden) return null;

  const add = async () => {
    setBusy(true);
    const r = await createCode('');
    setBusy(false);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    setShown({ code: r.data, at: Date.now() });
    void reload();
  };

  const cancel = async (id: number) => {
    const r = await cancelCode(id);
    if (!r.ok) toast(r.message, 'error');
    if (shown?.code.id === id) setShown(null);
    void reload();
  };

  /** look at everything again: the server, and the router afresh */
  const lookAgain = () => {
    setChecking(true);
    setFresh((n) => n + 1);
    void reload();
  };

  const step = async (next: NextStep) => {
    if (next === 'ways') {
      document.querySelector('[data-reach-ways]')?.scrollIntoView({ behavior: 'smooth' });
      return;
    }
    if (next === 'port') {
      document.getElementById('devices-upnp-toggle')?.scrollIntoView({ behavior: 'smooth' });
      return;
    }
    if (next !== 'upnp-on' && next !== 'upnp-retry') return;
    setStepBusy(true);
    const r = await setUpnpEnabled(true);
    setStepBusy(false);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    toast(...upnpWords(r.data.upnp, connectPort(data?.server)));
    lookAgain();
  };

  const server = data?.server ?? null;
  const upnp = server?.upnp ?? server?.connect?.upnp;
  const reach = reachSummary(server?.connect, upnp, ra);
  const paired = data?.devices.filter((d) => d.state !== 'unprofiled') ?? [];
  const picking = data?.devices.filter((d) => d.state === 'unprofiled') ?? [];
  const panel = (view: DevicesView, children: ReactNode) => (
    <ViewPanel tab={DEVICES_TAB} view={view} open={here && place.view === view}>
      <div className={s.cards}>{children}</div>
    </ViewPanel>
  );

  return (
    <div data-stg-new={DEVICES_TAB} hidden={!here}>
      {error ? <Note>{error}</Note> : null}
      {panel(
        'paired',
        <>
          {data ? (
            <button
              type="button"
              className={css.reach}
              data-testid="devices-reach-line"
              onClick={() => nav.view('outside')}
            >
              <StatusWords tone={reach.tone} className={s.stWrap}>
                {reach.title}
              </StatusWords>
              <span className={css.reachGo}>
                {t('settings.devices.tab.page.reachFromOutside', {
                  defaultValue: 'Reach from outside',
                })}{' '}
                <Icon name="chev" size={14} />
              </span>
            </button>
          ) : null}
          <Card
            title={t('settings.devices.tab.paired.title', { defaultValue: 'Paired devices' })}
            hint={t('settings.devices.tab.paired.hint', {
              defaultValue:
                'The SoulSync app on a phone, tablet, TV or car, and your music apps. Each plays as one profile, and can never touch settings, downloads or people.',
            })}
            actions={
              <Btn
                kind="primary"
                id="devices-add"
                icon="plus"
                busy={busy}
                onClick={() => void add()}
              >
                {t('settings.devices.tab.add.button', { defaultValue: 'Add a device' })}
              </Btn>
            }
          >
            {shown ? (
              <ShownCode
                code={shown.code}
                since={shown.at}
                connect={data?.server?.connect ?? shown.code.connect}
                onChanged={() => void reload()}
                onCancel={() => void cancel(shown.code.id)}
                onDone={() => setShown(null)}
              />
            ) : null}
            {data ? <LinkByCode opened={opened} onLinked={() => void reload()} /> : null}
            <div className={css.pad}>
              {!data && !error ? (
                <StatusWords tone="busy">
                  {t('settings.devices.tab.page.loading', { defaultValue: 'Loading devices…' })}
                </StatusWords>
              ) : null}
              {data && (picking.length || data.codes.length) ? (
                <Items
                  aria-label={t('settings.devices.tab.paired.waitingAria', {
                    defaultValue: 'Waiting to be paired',
                  })}
                >
                  {picking.map((d) => (
                    <Item key={d.id} data-device={d.id}>
                      <WaitingDevice
                        d={d}
                        left={clock(left(d.pick_seconds_left ?? 0, data.at))}
                        onChanged={() => void reload()}
                      />
                    </Item>
                  ))}
                  {data.codes.map((c) => (
                    <Item key={`code-${c.id}`}>
                      <span className={`${itemClass.main} ${css.deviceMain}`}>
                        {c.note ||
                          t('settings.devices.tab.code.waitingNote', {
                            defaultValue: 'A code waiting to be used',
                          })}{' '}
                        <span className={itemClass.dim}>
                          {t('settings.devices.tab.code.runsOut', {
                            time: clock(left(c.seconds_left, data.at)),
                            defaultValue: 'runs out in {{time}}',
                          })}
                          {c.wrong_tries
                            ? t('settings.devices.tab.code.wrongTries', {
                                count: c.wrong_tries,
                                defaultValue: ' · {{count}} wrong tries',
                              })
                            : ''}
                        </span>
                      </span>
                      <span className={itemClass.cells}>
                        <Btn small kind="ghost" onClick={() => void cancel(c.id)}>
                          {t('common.action.cancel', { defaultValue: 'Cancel' })}
                        </Btn>
                      </span>
                    </Item>
                  ))}
                </Items>
              ) : null}
              {data && paired.length ? (
                <DeviceList devices={paired} onChanged={() => void reload()} />
              ) : null}
              {data && !data.devices.length ? (
                <div className={css.empty}>
                  <b>
                    {t('settings.devices.tab.paired.emptyTitle', {
                      defaultValue: 'No devices paired yet.',
                    })}
                  </b>{' '}
                  {t('settings.devices.tab.paired.emptyBody', {
                    defaultValue:
                      'Press Add a device, then type the code into the app or scan the square.',
                  })}
                </div>
              ) : null}
            </div>
          </Card>
          <p className={css.people}>
            {t('settings.devices.tab.paired.peopleAsk', { defaultValue: 'Someone new?' })}{' '}
            <button type="button" onClick={() => openPeopleSettings('invites')}>
              {t('settings.devices.tab.paired.peopleInvite', {
                defaultValue: 'Send them an invite link',
              })}
            </button>{' '}
            {t('settings.devices.tab.paired.peopleRest', {
              defaultValue: 'and they make their own profile first.',
            })}
          </p>
        </>,
      )}

      {panel(
        'outside',
        data ? (
          <>
            <ReachSummary
              connect={server?.connect}
              upnp={upnp}
              ra={ra}
              busy={stepBusy}
              checking={checking}
              onStep={(next) => void step(next)}
              onCheck={lookAgain}
              onPhoneTest={(next) => {
                setRa(next);
                setPoke((n) => n + 1);
              }}
            />
            <RouterCard server={server} onSaved={lookAgain} />
            <RemoteAccessCard
              active={active}
              embedded
              refresh={fresh}
              poke={poke}
              onState={gotRa}
            />
            <AddressCard server={server} active={active} onSaved={() => void reload()} />
            <TechDetails server={server} ra={ra} />
          </>
        ) : null,
      )}

      {panel('apps', <MusicAppsCard opened={opened} onMade={() => void reload()} />)}
      {panel('friends', <FriendServersSection opened={opened} active={active && here} />)}
      {panel('workers', <WorkersSection opened={opened} active={active && here} />)}
    </div>
  );
}

/** "192.168.1.5:8443" */
function hostPort(t: { ip: string; port: number }) {
  return t.ip.includes(':') ? `[${t.ip}]:${t.port}` : `${t.ip}:${t.port}`;
}

/**
 * Whether a phone can find this server with a code right now, and where it
 * will connect after (#2328). Said before the code, so nobody scans a code
 * that can't work without knowing why.
 */
export function PairingReadiness({
  connect,
  onChanged,
}: {
  connect: PairingStatus;
  onChanged: () => void;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const home = connect.targets.filter((target) => target.home);
  const away = connect.targets.filter((target) => !target.home);
  const port = connect.tls_port ?? 8443;
  const upnpOff = connect.upnp ? !connect.upnp.enabled : false;

  const turnOnUpnp = async () => {
    setBusy(true);
    const r = await setUpnpEnabled(true);
    setBusy(false);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    toast(
      r.data.upnp?.active
        ? t('settings.devices.tab.toast.remoteOpen', {
            port: r.data.upnp.external_port,
            defaultValue: 'Remote access open on port {{port}}',
          })
        : r.data.upnp?.waiting_for_certificate
          ? t('settings.devices.tab.toast.upnpCert', {
              defaultValue:
                'Turned on. The router port opens once the public certificate is issued.',
            })
          : t('settings.devices.tab.toast.upnpNoRouter', {
              port,
              defaultValue: 'Turned on, but no router answered. Forward TCP {{port}} yourself.',
            }),
      r.data.upnp?.active || r.data.upnp?.waiting_for_certificate ? 'info' : 'error',
    );
    onChanged();
  };

  return (
    <div className={css.stack} data-testid="pairing-readiness">
      {connect.ready ? (
        <>
          <StatusWords tone="ok" live>
            {t('settings.devices.tab.outside.connectedForPairing', {
              defaultValue: 'Connected for pairing',
            })}
          </StatusWords>
          {connect.certificate === 'local' || connect.browser_ready === false ? (
            <div className={itemClass.dim}>
              {connect.words.replace(/^Connected to the pairing service\. ?/, '')}
            </div>
          ) : null}
        </>
      ) : connect.home_ready ? (
        <>
          <StatusWords tone="ok" live>
            {t('settings.devices.tab.outside.homeReady', { defaultValue: 'Home pairing ready' })}
          </StatusWords>
          <Note>
            {connect.words}
            {connect.error && !connect.public_wait_until
              ? t('settings.devices.tab.outside.lastError', {
                  error: connect.error,
                  defaultValue: ' Last error: {{error}}.',
                })
              : ''}
          </Note>
        </>
      ) : (
        <Note>
          <b>
            {t('settings.devices.tab.outside.appCantFind', {
              defaultValue: "The app can't find this server yet.",
            })}
          </b>{' '}
          {connect.words}
          {connect.error && !connect.public_wait_until
            ? t('settings.devices.tab.outside.lastError', {
                error: connect.error,
                defaultValue: ' Last error: {{error}}.',
              })
            : ''}
        </Note>
      )}
      {connect.ready && !connect.listening ? (
        <Note>
          {t('settings.devices.tab.outside.portClosed', {
            port,
            defaultValue: "The app connects on port {{port}}, and it isn't open on this server",
          })}
          {connect.listener_error ? `: ${connect.listener_error}` : ''}
          {'. '}
          {t('settings.devices.tab.outside.restartHint', {
            defaultValue: 'Restart SoulSync, or set another port.',
          })}
        </Note>
      ) : null}
      {home.length ? (
        <div className={itemClass.dim}>
          {t('settings.devices.tab.outside.afterCode', {
            defaultValue: 'After the code, the app connects to ',
          })}
          <span className={css.mono}>{home.map(hostPort).join(', ')}</span>
          {away.length ? (
            <>
              {t('settings.devices.tab.outside.atHomeOr', { defaultValue: ' at home, or ' })}
              <span className={css.mono}>{away.map(hostPort).join(', ')}</span>
              {t('settings.devices.tab.outside.away', { defaultValue: ' away' })}
            </>
          ) : null}
          {t('settings.devices.tab.outside.keepWifiHint', {
            port,
            defaultValue:
              '. Keep the phone on the same wifi as this server. In Docker, publish port {{port}} ({{port}}:{{port}}).',
          })}
        </div>
      ) : (
        <Note>
          {t('settings.devices.tab.outside.noHomeAddress', {
            defaultValue:
              "No home address found for this server, so a phone at home can't connect. Open this page at the server's home address (like http://192.168.1.20:8008) and make a new code.",
          })}
        </Note>
      )}
      {upnpOff ? (
        <FieldLine wrap>
          <span className={itemClass.dim}>
            {t('settings.devices.tab.outside.portNeeded', {
              port,
              defaultValue: 'Away from home, the app needs port {{port}} open on your router.',
            })}
          </span>
          <Btn small busy={busy} onClick={() => void turnOnUpnp()}>
            {t('settings.devices.tab.outside.turnOnAuto', {
              defaultValue: 'Turn on automatic remote access',
            })}
          </Btn>
        </FieldLine>
      ) : null}
    </div>
  );
}

function ShownCode({
  code,
  since,
  connect,
  onChanged,
  onCancel,
  onDone,
}: {
  code: NewCode;
  since: number;
  connect?: PairingStatus;
  onChanged: () => void;
  onCancel: () => void;
  onDone: () => void;
}) {
  const { t } = useTranslation();
  const secs = left(code.seconds_left, since);
  const fp = typeof code.payload.fingerprint === 'string' ? code.payload.fingerprint : '';
  return (
    <div className={css.pad}>
      {connect ? <PairingReadiness connect={connect} onChanged={onChanged} /> : null}
      <div
        className={css.shown}
        role="region"
        aria-label={t('settings.devices.tab.code.aria', { defaultValue: 'Pairing code' })}
      >
        <div className={css.stack}>
          <div>
            <div className={itemClass.dim} role="status">
              {secs > 0
                ? t('settings.devices.tab.code.enter', {
                    time: clock(secs),
                    defaultValue:
                      'Type this into the app, or scan the square. Works once, for {{time}} more.',
                  })
                : t('settings.devices.tab.code.expired', {
                    defaultValue: 'This code ran out. Make a new one.',
                  })}
            </div>
            <div className={css.code} data-testid="pairing-code">
              {code.code}
            </div>
            <div className={itemClass.dim}>
              {t('settings.devices.tab.page.serverFingerprint', {
                defaultValue: 'Server fingerprint',
              })}{' '}
              <span className={css.mono}>{groupFingerprint(fp)}</span>
              {t('settings.devices.tab.code.fingerprintNote', {
                defaultValue:
                  '. The app shows it after the code: only go on there if the two match.',
              })}
            </div>
          </div>
          <FieldLine>
            <Btn onClick={onDone}>
              {t('settings.devices.tab.code.done', { defaultValue: 'Done' })}
            </Btn>
            <Btn kind="ghost" onClick={onCancel}>
              {t('settings.devices.tab.cancel.thisCode', { defaultValue: 'Cancel this code' })}
            </Btn>
          </FieldLine>
        </div>
        <figure className={css.qrBox}>
          <QrImage
            className={css.qr}
            text={code.qr_text || code.payload_text}
            label={t('settings.devices.tab.code.qrLabel', { defaultValue: 'Pairing QR code' })}
          />
          <figcaption className={`${itemClass.dim} ${css.qrNote}`}>
            {t('settings.devices.tab.code.scanHint', {
              defaultValue:
                "Scan with your phone's camera to open the SoulSync Player app. No app yet? Get it at",
            })}{' '}
            <a href={APP_RELEASES} target="_blank" rel="noopener noreferrer">
              github.com/Nezreka/soulsync-mobile-app/releases
            </a>
          </figcaption>
        </figure>
      </div>
    </div>
  );
}

function AddressItem({ a }: { a: Address }) {
  const { t } = useTranslation();
  return (
    <Item>
      <span className={css.kind}>
        {a.kind === 'custom'
          ? t('settings.devices.tab.outside.addressExtra', { defaultValue: 'extra' })
          : a.kind}
      </span>
      <span className={`${itemClass.main} ${css.mono}`}>{a.url}</span>
    </Item>
  );
}

/** the https port the app connects to */
function connectPort(server: ServerInfo | null | undefined) {
  return server?.connect?.tls_port ?? server?.upnp?.internal_port ?? 8443;
}

/** what turning on automatic remote access did, as a toast */
function upnpWords(upnp: UpnpStatus | undefined, port: number): [string, string] {
  if (upnp?.active)
    return [
      i18nT('settings.devices.tab.toast.remoteOpen', {
        port: upnp.external_port,
        defaultValue: 'Remote access open on port {{port}}',
      }),
      'info',
    ];
  if (upnp?.waiting_for_certificate)
    return [
      i18nT('settings.devices.tab.toast.upnpCert', {
        defaultValue: 'Turned on. The router port opens once the public certificate is issued.',
      }),
      'info',
    ];
  return [
    i18nT('settings.devices.tab.toast.upnpNoRouter', {
      port,
      defaultValue: 'Turned on, but no router answered. Forward TCP {{port}} yourself.',
    }),
    'error',
  ];
}

/**
 * The router: automatic remote access (UPnP / NAT-PMP) with what it mapped,
 * and the manual forward for when it can't.
 */
function RouterCard({ server, onSaved }: { server: ServerInfo | null; onSaved: () => void }) {
  const { t } = useTranslation();
  const [upnpBusy, setUpnpBusy] = useState(false);
  if (!server) return null;
  const upnp = server.upnp ?? server.connect?.upnp;
  const port = connectPort(server);
  const home = server.connect?.targets.filter((target) => target.home) ?? [];

  const toggleUpnp = async (enabled: boolean) => {
    setUpnpBusy(true);
    const r = await setUpnpEnabled(enabled);
    setUpnpBusy(false);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    const noRouter = t('settings.devices.tab.toast.forwardingNoRouter', {
      defaultValue: 'Automatic port forwarding turned on, but no UPnP router answered',
    });
    const off = t('settings.devices.tab.toast.forwardingOff', {
      defaultValue: 'Automatic port forwarding turned off',
    });
    toast(
      enabled
        ? r.data.upnp?.active
          ? t('settings.devices.tab.toast.remoteOpen', {
              port: r.data.upnp.external_port,
              defaultValue: 'Remote access open on port {{port}}',
            })
          : noRouter
        : off,
      'info',
    );
    onSaved();
  };

  let status: React.ReactNode = (
    <span className={itemClass.dim}>
      {t('settings.devices.tab.outside.upnpOff', {
        defaultValue: 'Off. Only at home, unless you forward the port yourself',
      })}
    </span>
  );
  if (upnp?.enabled && upnp.active) {
    const address =
      upnp.external_ip ??
      t('settings.devices.tab.outside.yourInternetAddress', {
        defaultValue: 'your internet address',
      });
    status = (
      <StatusWords tone="ok" className={s.stWrap}>
        {t('settings.devices.tab.outside.upnpOpen', {
          address,
          port: upnp.external_port,
          internal: upnp.internal_port,
          method: upnp.method === 'natpmp' ? 'NAT-PMP' : 'UPnP',
          defaultValue: 'Open: {{address}}:{{port}} goes to port {{internal}} here ({{method}})',
        })}
      </StatusWords>
    );
  } else if (upnp?.enabled && upnp.waiting_for_certificate) {
    status = (
      <StatusWords tone="busy" className={s.stWrap}>
        {t('settings.devices.tab.outside.upnpWaiting', {
          defaultValue: 'On. The router port opens once the certificate is ready',
        })}
      </StatusWords>
    );
  } else if (upnp?.enabled) {
    status = (
      <StatusWords tone="bad" className={s.stWrap}>
        {t('settings.devices.tab.outside.upnpNotForwarding', {
          port: upnp.internal_port,
          defaultValue:
            "On, but your router isn't forwarding port {{port}}. Ask it again, or forward TCP {{port}} yourself.",
        })}
      </StatusWords>
    );
  }

  return (
    <Card
      title={t('settings.devices.tab.outside.routerTitle', { defaultValue: 'Your router' })}
      hint={t('settings.devices.tab.outside.routerHint', {
        defaultValue:
          'The app gets in from outside through one port on your router. SoulSync can ask the router to open it, or you can forward it yourself.',
      })}
    >
      <Row
        label={t('settings.devices.tab.outside.upnpLabel', {
          defaultValue: 'Automatic remote access (UPnP / NAT-PMP)',
        })}
        htmlFor="devices-upnp-toggle"
        help={t('settings.devices.tab.outside.upnpHelp', {
          defaultValue:
            'Asks your home router to open the port for the app, and keeps asking. Off by default. Leave it off if you forward the port yourself, or use Tailscale or a reverse proxy.',
        })}
      >
        <Switch
          id="devices-upnp-toggle"
          checked={!!upnp?.enabled}
          disabled={upnpBusy}
          onChange={(e) => void toggleUpnp(e.target.checked)}
        />
      </Row>
      <div className={css.pad}>
        <div className={css.portLine} data-testid="devices-router-status">
          {status}
          {upnp?.enabled && !upnp.active && !upnp.waiting_for_certificate ? (
            <Btn small busy={upnpBusy} onClick={() => void toggleUpnp(true)}>
              {t('settings.devices.tab.outside.askAgain', { defaultValue: 'Ask again' })}
            </Btn>
          ) : null}
        </div>
        <div className={css.forward}>
          <span className={css.forwardLabel}>
            {t('settings.devices.tab.outside.forwardYourself', {
              defaultValue: 'To forward it yourself',
            })}
          </span>
          <span>
            {t('settings.devices.tab.outside.forwardLead', {
              defaultValue: 'On your router, send ',
            })}
            <b className={css.mono}>{`TCP ${port}`}</b>
            {home.length ? (
              <>
                {t('settings.devices.tab.outside.forwardTo', { defaultValue: ' to ' })}
                <b className={css.mono}>{`${home[0].ip}:${port}`}</b>
              </>
            ) : (
              t('settings.devices.tab.outside.forwardToServer', {
                defaultValue: ' to this server, same port',
              })
            )}
            {t('settings.devices.tab.outside.forwardDocker', {
              defaultValue: '. In Docker, publish it too ',
            })}
            <span className={css.mono}>{`(${port}:${port})`}</span>.
          </span>
        </div>
      </div>
    </Card>
  );
}

/**
 * Your own address: a domain, a reverse proxy or a tunnel you run, and the
 * reachability check through it (a one-time link, from this server and
 * from a phone).
 */
function AddressCard({
  server,
  active,
  onSaved,
}: {
  server: ServerInfo | null;
  active: boolean;
  onSaved: () => void;
}) {
  const { t } = useTranslation();
  const [remote, setRemote] = useState('');
  const [extra, setExtra] = useState('');
  const [saving, setSaving] = useState(false);
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<CheckResult | null>(null);
  const [probe, setProbe] = useState<Probe | null>(null);

  // the saved addresses fill the fields when they change, not on every
  // reload (the page looks again every few seconds while a code is up)
  const savedRemote = server?.remote_url ?? '';
  const savedExtra = (server?.custom_urls ?? []).join('\n');
  useEffect(() => {
    setRemote(savedRemote);
    setExtra(savedExtra);
  }, [savedRemote, savedExtra]);
  const firstProbe = server?.probe ?? null;
  useEffect(() => {
    setProbe((p) => p ?? firstProbe);
  }, [firstProbe]);

  // a phone check: look for its visit while the one-time link lives
  const nonce = probe?.nonce;
  useEffect(() => {
    if (!nonce || !active) return;
    const timer = window.setInterval(() => {
      void getProbe().then((r) => {
        if (r.ok) setProbe(r.data.probe);
      });
    }, 4000);
    return () => window.clearInterval(timer);
  }, [nonce, active]);

  if (!server) return null;

  const save = async () => {
    setSaving(true);
    const r = await saveAddresses(
      remote.trim(),
      extra
        .split('\n')
        .map((v) => v.trim())
        .filter(Boolean),
    );
    setSaving(false);
    toast(
      r.ok
        ? t('settings.devices.tab.toast.addressesSaved', { defaultValue: 'Addresses saved' })
        : r.message,
      r.ok ? 'info' : 'error',
    );
    if (r.ok) onSaved();
  };

  const check = async () => {
    setChecking(true);
    setResult(null);
    const r = await checkReachability();
    setChecking(false);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    setResult(r.data.result);
    setProbe(r.data.probe);
  };

  const outside = probe?.hits.filter((h) => h.via === 'outside') ?? [];
  const last = outside[outside.length - 1];
  const reachedWhere = last
    ? last.from_home
      ? t('settings.devices.tab.outside.reachedHome', {
          defaultValue: ', inside your network: try it with wifi off.',
        })
      : t('settings.devices.tab.outside.reachedOutside', {
          defaultValue: ', outside your network. Devices can reach this server.',
        })
    : '';
  return (
    <Card
      title={t('settings.devices.tab.outside.addressTitle', { defaultValue: 'Your own address' })}
      hint={t('settings.devices.tab.outside.addressHint', {
        defaultValue:
          'Only if you run your own domain, reverse proxy or tunnel. Devices try home addresses first, then these.',
      })}
    >
      <Row
        field
        label={t('settings.devices.tab.outside.remoteAddress', { defaultValue: 'Remote address' })}
        htmlFor="devices-remote-url"
        help={t('settings.devices.tab.outside.remoteAddressHelp', {
          defaultValue: 'For outside your home: your own domain, a tunnel or a forwarded port.',
        })}
        warn={server.warnings.length ? server.warnings.join(' ') : undefined}
      >
        <TextField
          wide
          mono
          id="devices-remote-url"
          type="url"
          placeholder="https://music.example.com"
          value={remote}
          onChange={(e) => setRemote(e.target.value)}
        />
      </Row>
      <Row
        stack
        label={t('settings.devices.tab.outside.extraAddresses', {
          defaultValue: 'Extra addresses',
        })}
        htmlFor="devices-extra-urls"
        help={t('settings.devices.tab.outside.extraAddressesHelp', {
          defaultValue: 'One per line, a Tailscale name, say.',
        })}
      >
        <TextArea
          mono
          id="devices-extra-urls"
          rows={2}
          value={extra}
          onChange={(e) => setExtra(e.target.value)}
        />
      </Row>
      <Row
        stack
        label={t('settings.devices.tab.outside.reachability', { defaultValue: 'Reachability' })}
        help={t('settings.devices.tab.outside.reachabilityHelp', {
          defaultValue: 'This server fetches a one-time link through the remote address.',
        })}
      >
        <FieldLine>
          <Btn id="devices-save-addresses" busy={saving} onClick={() => void save()}>
            {t('settings.devices.tab.outside.saveAddresses', { defaultValue: 'Save addresses' })}
          </Btn>
          <Btn
            id="devices-check-reachability"
            icon="refresh"
            busy={checking}
            onClick={() => void check()}
          >
            {checking
              ? t('settings.devices.tab.outside.checking', { defaultValue: 'Checking…' })
              : t('settings.devices.tab.outside.check', { defaultValue: 'Check reachability' })}
          </Btn>
        </FieldLine>
      </Row>

      {result || probe?.url ? (
        <div className={css.pad}>
          {result ? (
            <Say tone={result.ok ? 'ok' : 'bad'}>
              <b>
                {result.ok
                  ? t('settings.devices.tab.outside.answered', { defaultValue: 'It answered.' })
                  : t('settings.devices.tab.outside.noAnswer', {
                      defaultValue: 'It did not answer.',
                    })}
              </b>{' '}
              {result.words}
              {result.ok
                ? t('settings.devices.tab.outside.answerNote', {
                    defaultValue:
                      " That check ran from this server, so it can't prove the internet gets in. Use the phone link below to be sure.",
                  })
                : null}
            </Say>
          ) : null}

          {probe?.url ? (
            <div className={css.phone}>
              <QrImage
                className={css.phoneQr}
                text={probe.url}
                label={t('settings.devices.tab.outside.checkLinkLabel', {
                  defaultValue: 'Reachability check link',
                })}
              />
              <div className={css.stack}>
                <div className={itemClass.dim}>
                  {t('settings.devices.tab.outside.phoneHint', {
                    defaultValue:
                      'Turn wifi off on your phone and open this link, or scan the square.',
                  })}
                </div>
                <CopyValue value={probe.url} />
                {last ? (
                  <StatusWords tone={last.from_home ? 'warn' : 'ok'} live>
                    {t('settings.devices.tab.outside.reached', {
                      ip: last.ip,
                      where: reachedWhere,
                      defaultValue: 'Reached from {{ip}}{{where}}',
                    })}
                  </StatusWords>
                ) : (
                  <StatusWords tone="busy">
                    {t('settings.devices.tab.outside.waitingPhone', {
                      time: clock(probe.seconds_left),
                      defaultValue: 'Waiting for the phone… the link works for {{time}}.',
                    })}
                  </StatusWords>
                )}
              </div>
            </div>
          ) : null}

          {result && !result.ok ? (
            <ul
              className={css.guide}
              aria-label={t('settings.devices.tab.outside.guideAria', {
                defaultValue: 'Ways in from outside',
              })}
            >
              {server.guidance.map((g) => (
                <li key={g.id}>
                  <b>{g.title}.</b> {g.body}
                </li>
              ))}
              <li>
                {t('settings.devices.tab.outside.docsMore', { defaultValue: 'More in the docs: ' })}
                <a href="#docs/devices-remote">
                  {t('settings.devices.tab.outside.docsLink', {
                    defaultValue: 'Reaching SoulSync from outside',
                  })}
                </a>
                .
              </li>
            </ul>
          ) : null}
        </div>
      ) : null}
    </Card>
  );
}

/**
 * The parts you only need when something is off, or for support: the
 * fingerprint, every address a device tries, the ports, and what the
 * pairing service said last. Closed until asked for.
 */
function TechDetails({ server, ra }: { server: ServerInfo | null; ra: RemoteAccess | null }) {
  const { t } = useTranslation();
  if (!server) return null;
  const c = server.connect;
  const port = connectPort(server);
  return (
    <>
      <Card
        title={t('settings.devices.tab.page.thisServer', { defaultValue: 'This server' })}
        hint={t('settings.devices.tab.page.thisServerHint', {
          defaultValue:
            'Its fingerprint, every address a device tries, and the ports. For checking by eye, or for support.',
        })}
      >
        <More
          label={t('settings.devices.tab.page.showDetails', { defaultValue: 'Show the details' })}
          names={t('settings.devices.tab.page.detailsNames', {
            defaultValue: 'fingerprint, addresses, ports, pairing service',
          })}
        >
          <Row
            label={t('settings.devices.tab.page.serverFingerprint', {
              defaultValue: 'Server fingerprint',
            })}
            help={t('settings.devices.tab.page.serverFingerprintHelp', {
              defaultValue:
                'A paired app shows the same 12 characters, so you can tell it found this server.',
            })}
          >
            <span
              className={css.mono}
              title={t('settings.devices.tab.page.lookupId', {
                id: server.lookup_id,
                defaultValue: 'Lookup ID {{id}}',
              })}
            >
              {groupFingerprint(server.fingerprint)}
            </span>
          </Row>
          <Row
            label={t('settings.devices.tab.page.addresses', { defaultValue: 'Addresses' })}
            stack
            help={t('settings.devices.tab.page.addressesHelp', {
              defaultValue: 'What a device tries, in this order.',
            })}
          >
            {server.addresses.length ? (
              <Items
                aria-label={t('settings.devices.tab.page.addresses', { defaultValue: 'Addresses' })}
              >
                {server.addresses.map((a) => (
                  <AddressItem key={a.url} a={a} />
                ))}
              </Items>
            ) : (
              <Note info>
                {t('settings.devices.tab.page.noAddresses', {
                  defaultValue: 'No addresses found yet. Add the remote address above.',
                })}
              </Note>
            )}
          </Row>
          <Row label={t('settings.devices.tab.page.ports', { defaultValue: 'Ports' })}>
            <span className={css.ports}>
              <span>
                <span className={itemClass.dim}>
                  {t('settings.devices.tab.page.portApp', { defaultValue: 'app ' })}
                </span>
                <span className={css.mono}>{port}</span>
              </span>
              {ra ? (
                <span>
                  <span className={itemClass.dim}>
                    {t('settings.devices.tab.page.portWeb', { defaultValue: 'web ' })}
                  </span>
                  <span className={css.mono}>{ra.web_port}</span>
                </span>
              ) : null}
              {server.upnp?.active && server.upnp.external_port ? (
                <span>
                  <span className={itemClass.dim}>
                    {t('settings.devices.tab.page.portRouter', { defaultValue: 'router ' })}
                  </span>
                  <span className={css.mono}>{server.upnp.external_port}</span>
                </span>
              ) : null}
            </span>
          </Row>
          {c ? (
            <Row
              label={t('settings.devices.tab.page.pairingService', {
                defaultValue: 'Pairing service',
              })}
              stack
            >
              <div className={css.stack}>
                <span className={itemClass.dim}>{c.words}</span>
                {c.error ? (
                  <span className={itemClass.dim}>
                    {t('settings.devices.tab.page.lastError', { defaultValue: 'Last error: ' })}
                    <span className={css.mono}>{c.error}</span>
                  </span>
                ) : null}
              </div>
            </Row>
          ) : null}
        </More>
      </Card>
    </>
  );
}

/** the Devices tab: one page (settings-bic layout) */
export function DevicesTab(props: SettingsTabProps) {
  if (props.part === 'page') return <DevicesPage {...props} />;
  return null;
}
