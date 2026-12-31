/**
 * Settings > Devices > Reach from anywhere: can the outside get to this
 * server, and if not, why, in plain words (CGNAT, a router in front, no
 * port open). When it can't, two free ways round it, each a short guide with
 * live checks: Tailscale (found on this machine, its address handed to the
 * app) and a Cloudflare Tunnel (its https address only saved once it answers
 * as this server). When the server is already reachable the guides fold
 * away behind one quiet button.
 */

import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { QrImage } from '@/platform/qr/qr-image';

import { Btn, Card, CopyValue, FieldLine, Mark, Note, Say, StatusWords, TextField } from '../../ui';
import { itemClass } from '../../ui';
import {
  checkTunnel,
  type CheckOutcome,
  forgetTunnel,
  getRemoteAccess,
  type PhoneProbe,
  type RemoteAccess,
  startPhoneTest,
  type Tailscale,
  type Verdict,
} from './remote-access-api';
import css from './remote-access.module.css';

type Way = 'tailscale' | 'tunnel';

const toast = (message: string, type = 'info') =>
  (window as Window & { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);

const VERDICT_TONE: Record<Verdict['state'], 'ok' | 'bad' | 'warn' | 'idle'> = {
  direct: 'ok',
  via: 'ok',
  blocked: 'bad',
  unknown: 'warn',
};

/** the way to open first: the one set up, else Tailscale (works for video too) */
export function firstWay(ra: RemoteAccess): Way {
  if (ra.verdict.via.includes('tunnel') && !ra.verdict.via.includes('tailscale')) return 'tunnel';
  return 'tailscale';
}

export function tailscaleLine(ts: Tailscale): { tone: 'ok' | 'warn' | 'idle'; words: string } {
  if (ts.state === 'running') {
    const where = [ts.dns_name, ts.ips.find((ip) => !ip.includes(':'))].filter(Boolean).join(' · ');
    return {
      tone: 'ok',
      words: where
        ? i18nT('settings.devices.remote.tailscale.runningAt', {
            defaultValue: 'Running on this server: {{address}}',
            address: where,
          })
        : i18nT('settings.devices.remote.tailscale.running', {
            defaultValue: 'Running on this server',
          }),
    };
  }
  if (ts.state === 'needs_login') {
    return {
      tone: 'warn',
      words: i18nT('settings.devices.remote.tailscale.needsLogin', {
        defaultValue: 'Installed, not signed in yet',
      }),
    };
  }
  if (ts.state === 'stopped') {
    return {
      tone: 'warn',
      words: i18nT('settings.devices.remote.tailscale.stopped', {
        defaultValue: 'Installed, but turned off',
      }),
    };
  }
  return {
    tone: 'idle',
    words: i18nT('settings.devices.remote.tailscale.missing', {
      defaultValue: 'Not on this server yet',
    }),
  };
}

export function RemoteAccessCard({
  active,
  embedded,
  refresh = 0,
  poke = 0,
  onState,
}: {
  active: boolean;
  /** on the Devices page: the answer is said at the top of the page
   *  (ReachSummary), so this card is only the ways in */
  embedded?: boolean;
  /** bumped by the page to look again, afresh */
  refresh?: number;
  /** bumped by the page to read it again (a phone test started up there) */
  poke?: number;
  /** every answer read, for the top of the page */
  onState?: (ra: RemoteAccess) => void;
}) {
  const { t } = useTranslation();
  const [ra, setRa] = useState<RemoteAccess | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [looking, setLooking] = useState(false);
  const [way, setWay] = useState<Way | null>(null);
  const [showWays, setShowWays] = useState(false);

  const load = useCallback(async (fresh = false) => {
    if (fresh) setLooking(true);
    const r = await getRemoteAccess(fresh);
    setLooking(false);
    if (!r.ok || !r.data.verdict) {
      setError(
        r.ok
          ? i18nT('settings.devices.remote.error.read', {
              defaultValue: "Couldn't read this server's connection.",
            })
          : r.message,
      );
      return;
    }
    setError(null);
    setRa(r.data);
  }, []);

  useEffect(() => {
    if (active) void load();
  }, [active, load]);

  useEffect(() => {
    if (refresh > 0) void load(true);
  }, [refresh, load]);

  useEffect(() => {
    if (poke > 0) void load();
  }, [poke, load]);

  useEffect(() => {
    if (ra) onState?.(ra);
  }, [ra, onState]);

  // a phone test is out: look for the phone's visit now and then
  const waiting = !!ra?.probe && !ra.probe.hits.some((h) => h.via === 'outside');
  useEffect(() => {
    if (!active || !waiting) return;
    const timer = window.setInterval(() => void load(), 4000);
    return () => window.clearInterval(timer);
  }, [active, waiting, load]);

  const title = embedded
    ? t('settings.devices.remote.card.titleEmbedded', {
        defaultValue: 'Ways in without opening a port',
      })
    : t('settings.devices.remote.card.title', { defaultValue: 'Reach from anywhere' });
  if (error && !ra) {
    return (
      <Card title={title}>
        <div className={css.pad}>
          <Note>{error}</Note>
        </div>
      </Card>
    );
  }
  if (!ra) {
    return (
      <Card title={title}>
        <div className={css.pad}>
          <StatusWords tone="busy">
            {t('settings.devices.remote.card.loading', {
              defaultValue: "Looking at this server's connection…",
            })}
          </StatusWords>
        </div>
      </Card>
    );
  }

  const v = ra.verdict;
  const open = way ?? firstWay(ra);
  // on the Devices page the guides open by themselves only when they are the
  // answer (CGNAT, a router in front); else the top of the page says what to
  // do and they wait behind one button
  const needsWays = embedded ? v.state === 'blocked' : v.state !== 'direct';
  const showGuides = needsWays || showWays;

  return (
    <Card
      title={title}
      hint={
        embedded
          ? t('settings.devices.remote.card.hintEmbedded', {
              defaultValue:
                'Tailscale or a Cloudflare Tunnel get your devices in with no port open on your router. Free, and nothing to sign up for with us.',
            })
          : t('settings.devices.remote.card.hint', {
              defaultValue:
                'Whether the app and your browser can get to this server away from home.',
            })
      }
      data-testid="remote-access"
      id="devices-ways-in"
      data-reach-ways=""
      actions={
        embedded ? undefined : (
          <Btn small kind="ghost" icon="refresh" busy={looking} onClick={() => void load(true)}>
            {t('settings.devices.remote.card.checkAgain', { defaultValue: 'Check again' })}
          </Btn>
        )
      }
    >
      <div className={css.pad}>
        {embedded ? null : (
          <div className={css.verdict} data-state={v.state}>
            <StatusWords tone={VERDICT_TONE[v.state]} live>
              {v.title}
            </StatusWords>
            {v.words ? <p className={css.words}>{v.words}</p> : null}
            {v.state === 'unknown' ? <PhoneTest ra={ra} kind="direct" onStarted={setRa} /> : null}
          </div>
        )}

        {showGuides ? (
          <>
            {needsWays && !embedded ? (
              <div className={css.waysHead}>
                <h5 className={css.waysTitle}>
                  {t('settings.devices.remote.card.twoWays', {
                    defaultValue: 'Two free ways around it',
                  })}
                </h5>
                <span className={itemClass.dim}>
                  {t('settings.devices.remote.card.noPort', {
                    defaultValue: 'No port to open, no account with us, nothing to pay.',
                  })}
                </span>
              </div>
            ) : null}
            <div
              className={css.ways}
              role="tablist"
              aria-label={t('settings.devices.remote.card.waysAria', {
                defaultValue: 'Ways in from outside',
              })}
            >
              <WayTile
                id="tailscale"
                on={open === 'tailscale'}
                title="Tailscale"
                say={t('settings.devices.remote.verdict.tailscaleSay', {
                  defaultValue:
                    'A private network between your own devices. Movies, shows and music.',
                })}
                status={tailscaleLine(ra.tailscale)}
                onPick={() => setWay('tailscale')}
              />
              <WayTile
                id="tunnel"
                on={open === 'tunnel'}
                title="Cloudflare Tunnel"
                say={t('settings.devices.remote.verdict.tunnelSay', {
                  defaultValue:
                    'A public https address through your own Cloudflare account. Music and browsing.',
                })}
                status={
                  ra.tunnel.check?.ok
                    ? {
                        tone: 'ok',
                        words: t('settings.devices.remote.verdict.working', {
                          defaultValue: 'Working: {{url}}',
                          url: ra.tunnel.url,
                        }),
                      }
                    : {
                        tone: 'idle',
                        words: t('settings.devices.remote.verdict.notSetUp', {
                          defaultValue: 'Not set up',
                        }),
                      }
                }
                onPick={() => setWay('tunnel')}
              />
            </div>
            <div role="tabpanel" id={`ra-panel-${open}`} aria-labelledby={`ra-tab-${open}`}>
              {open === 'tailscale' ? (
                <TailscaleGuide ra={ra} onLook={() => void load(true)} onChanged={setRa} />
              ) : (
                <TunnelGuide ra={ra} onChanged={setRa} />
              )}
            </div>
          </>
        ) : (
          <div>
            <Btn small kind="ghost" onClick={() => setShowWays(true)}>
              {embedded
                ? t('settings.devices.remote.card.setUpWays', {
                    defaultValue: 'Set up Tailscale or a Cloudflare Tunnel',
                  })
                : t('settings.devices.remote.card.otherWays', {
                    defaultValue: 'Other ways in (Tailscale, Cloudflare Tunnel)',
                  })}
            </Btn>
          </div>
        )}
      </div>
    </Card>
  );
}

function WayTile({
  id,
  on,
  title,
  say,
  status,
  onPick,
}: {
  id: Way;
  on: boolean;
  title: string;
  say: string;
  status: { tone: 'ok' | 'warn' | 'idle'; words: string };
  onPick: () => void;
}) {
  return (
    <button
      type="button"
      role="tab"
      id={`ra-tab-${id}`}
      aria-selected={on}
      aria-controls={`ra-panel-${id}`}
      data-way={id}
      className={css.way}
      data-on={on || undefined}
      onClick={onPick}
    >
      <Mark
        icon={id === 'tailscale' ? 'lock' : 'link'}
        brand={id === 'tailscale' ? '108, 118, 255' : '243, 128, 32'}
      />
      <span className={css.wayText}>
        <span className={css.wayName}>{title}</span>
        <span className={css.waySay}>{say}</span>
        <StatusWords tone={status.tone}>{status.words}</StatusWords>
      </span>
    </button>
  );
}

function Step({
  n,
  title,
  done,
  children,
}: {
  n: number;
  title: string;
  done?: boolean;
  children?: React.ReactNode;
}) {
  const { t } = useTranslation();
  return (
    <li className={css.step} data-done={done || undefined}>
      <span className={css.stepNum} aria-hidden="true">
        {done ? '✓' : n}
      </span>
      <div className={css.stepBody}>
        <div className={css.stepTitle}>
          {title}
          {done ? (
            <span className={css.srOnly}>
              {t('settings.devices.remote.card.done', { defaultValue: ' (done)' })}
            </span>
          ) : null}
        </div>
        {children}
      </div>
    </li>
  );
}

function Cmd({ children }: { children: string }) {
  return <CopyValue value={children} />;
}

function TailscaleGuide({
  ra,
  onLook,
  onChanged,
}: {
  ra: RemoteAccess;
  onLook: () => void;
  onChanged: (ra: RemoteAccess) => void;
}) {
  const { t } = useTranslation();
  const ts = ra.tailscale;
  const running = ts.state === 'running';
  const handhelds = ts.peers.filter((p) => p.handheld);
  const reached = ra.probe?.hits.filter((h) => h.tailnet) ?? [];
  const browserUrl = ts.urls[0];
  const line = tailscaleLine(ts);
  const offline = t('settings.devices.remote.tailscale.offline', { defaultValue: ' (offline)' });
  return (
    <ol
      className={css.steps}
      aria-label={t('settings.devices.remote.tailscale.aria', { defaultValue: 'Set up Tailscale' })}
    >
      <Step
        n={1}
        title={t('settings.devices.remote.tailscale.step1', {
          defaultValue: 'Put Tailscale on this server',
        })}
        done={running}
      >
        <FieldLine wrap>
          <StatusWords tone={line.tone} live>
            {line.words}
          </StatusWords>
          {!running ? (
            <Btn small kind="ghost" onClick={onLook}>
              {t('settings.devices.remote.tailscale.lookAgain', { defaultValue: 'Look again' })}
            </Btn>
          ) : null}
        </FieldLine>
        {ts.state === 'needs_login' || ts.state === 'stopped' ? (
          <div className={css.how}>
            <span className={itemClass.dim}>
              {t('settings.devices.remote.tailscale.signIn', {
                defaultValue: 'Sign it in on this machine:',
              })}
            </span>
            <Cmd>{ra.env.os === 'windows' ? 'tailscale up' : 'sudo tailscale up'}</Cmd>
          </div>
        ) : null}
        {ts.state === 'missing' ? <InstallTailscale ra={ra} /> : null}
      </Step>

      <Step
        n={2}
        title={t('settings.devices.remote.tailscale.step2', {
          defaultValue: 'Put Tailscale on your phone or TV, signed in to the same account',
        })}
        done={running && handhelds.length > 0}
      >
        <span className={itemClass.dim}>
          {t('settings.devices.remote.tailscale.step2Body', {
            defaultValue:
              'Get it from the Play Store or App Store (Android TV too) and sign in with the account you used on this server.',
          })}
        </span>
        {running && ts.cli ? (
          handhelds.length ? (
            <StatusWords tone="ok">
              {t('settings.devices.remote.tailscale.seen', {
                defaultValue: 'Seen on your tailnet: {{peers}}',
                peers: handhelds
                  .slice(0, 4)
                  .map((p) => `${p.name}${p.online ? '' : offline}`)
                  .join(', '),
              })}
            </StatusWords>
          ) : (
            <StatusWords tone="idle">
              {t('settings.devices.remote.tailscale.none', {
                defaultValue: 'No phone or TV on your tailnet yet',
              })}
            </StatusWords>
          )
        ) : null}
      </Step>

      <Step
        n={3}
        title={t('settings.devices.remote.probe.testFromPhone', {
          defaultValue: 'Test from your phone',
        })}
        done={reached.length > 0}
      >
        {running ? (
          reached.length ? (
            <StatusWords tone="ok" live>
              {t('settings.devices.remote.tailscale.reached', {
                defaultValue: 'Your phone reached this server through Tailscale ({{ip}}).',
                ip: reached[reached.length - 1].ip,
              })}
            </StatusWords>
          ) : (
            <PhoneTest ra={ra} kind="tailscale" onStarted={onChanged} />
          )
        ) : (
          <span className={itemClass.dim}>
            {t('settings.devices.remote.tailscale.once', {
              defaultValue: 'Once Tailscale runs on this server.',
            })}
          </span>
        )}
      </Step>

      <Step n={4} title={t('settings.devices.remote.tailscale.step4', { defaultValue: 'Use it' })}>
        <span className={itemClass.dim}>
          {t('settings.devices.remote.tailscale.step4Body', {
            defaultValue:
              "The SoulSync app tries this server's Tailscale address by itself when home doesn't answer, with the same locked-in certificate as at home. Keep Tailscale on when you leave the house.",
          })}
        </span>
        {browserUrl ? (
          <CopyValue
            label={t('settings.devices.remote.tailscale.browserLabel', {
              defaultValue: 'In a browser or a music app',
            })}
            value={browserUrl}
          />
        ) : null}
        {ra.env.docker ? (
          <span className={itemClass.dim}>
            {t('settings.devices.remote.tailscale.dockerPorts', {
              defaultValue:
                'In Docker, keep port {{tls}} published (the app streams from it) as well as {{web}}.',
              tls: ra.tls_port,
              web: ra.web_port,
            })}
          </span>
        ) : null}
      </Step>
    </ol>
  );
}

function InstallTailscale({ ra }: { ra: RemoteAccess }) {
  const { t } = useTranslation();
  if (ra.env.docker) {
    return (
      <div className={css.how}>
        <span className={itemClass.dim}>
          {t('settings.devices.remote.tailscale.dockerIntro', {
            defaultValue:
              'SoulSync runs in Docker. Easiest: install Tailscale on the machine that runs Docker (not in the container) and sign in. The published ports are then on your tailnet too.',
          })}
        </span>
        <span className={itemClass.dim}>
          {t('settings.devices.remote.tailscale.sidecar1', {
            defaultValue: 'Or run it as a sidecar: a ',
          })}
          <code>tailscale/tailscale</code>
          {t('settings.devices.remote.tailscale.sidecar2', { defaultValue: ' container with ' })}
          <code>TS_AUTHKEY</code>
          {t('settings.devices.remote.tailscale.sidecar3', { defaultValue: ', ' })}
          <code>/dev/net/tun</code>
          {t('settings.devices.remote.tailscale.sidecar4', { defaultValue: ' and ' })}
          <code>NET_ADMIN</code>
          {t('settings.devices.remote.tailscale.sidecar5', {
            defaultValue: ', and SoulSync on ',
          })}
          <code>network_mode: service:tailscale</code>
          {t('settings.devices.remote.tailscale.sidecar6', {
            defaultValue: '. Then click Look again.',
          })}
        </span>
      </div>
    );
  }
  if (ra.env.os === 'windows') {
    return (
      <div className={css.how}>
        <span className={itemClass.dim}>
          {t('settings.devices.remote.tailscale.winDownload', {
            defaultValue:
              'Download Tailscale for Windows from tailscale.com/download, install it and sign in. Then click Look again.',
          })}
        </span>
      </div>
    );
  }
  if (ra.env.os === 'mac') {
    return (
      <div className={css.how}>
        <span className={itemClass.dim}>
          {t('settings.devices.remote.tailscale.macDownload', {
            defaultValue:
              'Get Tailscale from the Mac App Store or tailscale.com/download and sign in. Then click Look again.',
          })}
        </span>
      </div>
    );
  }
  return (
    <div className={css.how}>
      <span className={itemClass.dim}>
        {t('settings.devices.remote.tailscale.installHere', {
          defaultValue: 'On this machine, install and sign in:',
        })}
      </span>
      <Cmd>curl -fsSL https://tailscale.com/install.sh | sh</Cmd>
      <Cmd>sudo tailscale up</Cmd>
    </div>
  );
}

function TunnelGuide({
  ra,
  onChanged,
}: {
  ra: RemoteAccess;
  onChanged: (ra: RemoteAccess) => void;
}) {
  const { t } = useTranslation();
  const [url, setUrl] = useState(ra.tunnel.url || '');
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<CheckOutcome | null>(null);
  const saved = ra.tunnel.check?.ok ? ra.tunnel.url : '';
  const service = ra.env.docker ? `soulsync:${ra.web_port}` : `localhost:${ra.web_port}`;
  const reached = ra.probe?.hits.filter((h) => h.via === 'outside' && !h.from_home) ?? [];

  const check = async () => {
    setChecking(true);
    setResult(null);
    const r = await checkTunnel(url.trim());
    setChecking(false);
    if (!r.ok) {
      setResult({ ok: false, code: 'error', words: r.message });
      return;
    }
    setResult(r.data.result);
    onChanged(r.data);
    if (r.data.saved) {
      toast(
        i18nT('settings.devices.remote.toast.tunnelSaved', {
          defaultValue: 'Tunnel address saved',
        }),
      );
    }
  };

  const forget = async () => {
    const r = await forgetTunnel();
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    setUrl('');
    setResult(null);
    onChanged(r.data);
  };

  return (
    <div className={css.stack}>
      <ol
        className={css.steps}
        aria-label={t('settings.devices.remote.tunnel.aria', {
          defaultValue: 'Set up a Cloudflare Tunnel',
        })}
      >
        <Step
          n={1}
          title={t('settings.devices.remote.tunnel.step1', {
            defaultValue: 'A free Cloudflare account with your domain on it',
          })}
          done={!!saved}
        >
          <span className={itemClass.dim}>
            {t('settings.devices.remote.tunnel.step1Body', {
              defaultValue:
                'Any domain you own works (a cheap one is fine). Sign up at dash.cloudflare.com and add the domain there.',
            })}
          </span>
        </Step>
        <Step
          n={2}
          title={t('settings.devices.remote.tunnel.step2', {
            defaultValue: 'Make a tunnel and run it next to SoulSync',
          })}
          done={!!saved}
        >
          <span className={itemClass.dim}>
            {t('settings.devices.remote.tunnel.step2Body', {
              defaultValue:
                'In Cloudflare: Zero Trust, Networks, Tunnels, Create a tunnel, Cloudflared. It shows a command with your token; run it on this machine.',
            })}
          </span>
          {ra.env.docker ? (
            <span className={itemClass.dim}>
              {t('settings.devices.remote.tunnel.docker1', {
                defaultValue: 'In Docker, add a ',
              })}
              <code>cloudflare/cloudflared</code>
              {t('settings.devices.remote.tunnel.docker2', {
                defaultValue: ' container on the same network as SoulSync, running ',
              })}
              <code>tunnel run --token «redacted-secret» token&gt;</code>
              {t('settings.devices.remote.tunnel.docker3', { defaultValue: '.' })}
            </span>
          ) : null}
        </Step>
        <Step
          n={3}
          title={t('settings.devices.remote.tunnel.step3', {
            defaultValue: 'Add a public hostname for SoulSync',
          })}
          done={!!saved}
        >
          <span className={itemClass.dim}>
            {t('settings.devices.remote.tunnel.step3Body', {
              defaultValue: 'Pick a name like music.yourdomain.com. Service type HTTP, URL:',
            })}
          </span>
          <CopyValue value={service} />
        </Step>
        <Step
          n={4}
          title={t('settings.devices.remote.tunnel.step4', {
            defaultValue: 'Paste the address and check it',
          })}
          done={!!saved}
        >
          <FieldLine wrap>
            <TextField
              wide
              mono
              id="remote-tunnel-url"
              type="url"
              aria-label={t('settings.devices.remote.tunnel.addressAria', {
                defaultValue: 'Tunnel address',
              })}
              placeholder="https://music.yourdomain.com"
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && url.trim()) void check();
              }}
            />
            <Btn
              id="remote-tunnel-check"
              kind="primary"
              busy={checking}
              disabled={!url.trim()}
              onClick={() => void check()}
            >
              {checking
                ? t('settings.devices.remote.tunnel.checking', { defaultValue: 'Checking…' })
                : t('settings.devices.remote.tunnel.checkAndSave', {
                    defaultValue: 'Check and save',
                  })}
            </Btn>
          </FieldLine>
          {result ? (
            <Say tone={result.ok ? 'ok' : 'bad'}>
              <b>
                {result.ok
                  ? t('settings.devices.remote.tunnel.answered', {
                      defaultValue: 'It answered as this server.',
                    })
                  : t('settings.devices.remote.tunnel.notSaved', { defaultValue: 'Not saved.' })}
              </b>{' '}
              {result.words}
              {result.ok
                ? t('settings.devices.remote.tunnel.savedAs', {
                    defaultValue:
                      ' Saved as the remote address: invites, pairing links and the app use it.',
                  })
                : null}
            </Say>
          ) : saved ? (
            <FieldLine wrap>
              <StatusWords tone="ok">
                {t('settings.devices.remote.verdict.working', {
                  defaultValue: 'Working: {{url}}',
                  url: saved,
                })}
              </StatusWords>
              <Btn small kind="ghost" onClick={() => void forget()}>
                {t('settings.devices.remote.tunnel.stopUsing', {
                  defaultValue: 'Stop using it',
                })}
              </Btn>
            </FieldLine>
          ) : null}
        </Step>
        {saved ? (
          <Step
            n={5}
            title={t('settings.devices.remote.probe.testFromPhone', {
              defaultValue: 'Test from your phone',
            })}
            done={reached.length > 0}
          >
            {reached.length ? (
              <StatusWords tone="ok" live>
                {t('settings.devices.remote.tunnel.reachedFrom', {
                  defaultValue: 'Reached from {{ip}}, outside your network.',
                  ip: reached[reached.length - 1].ip,
                })}
              </StatusWords>
            ) : (
              <PhoneTest ra={ra} kind="tunnel" onStarted={onChanged} />
            )}
          </Step>
        ) : null}
      </ol>

      <Note info>
        {t('settings.devices.remote.tunnel.terms', {
          defaultValue:
            "Cloudflare's terms don't allow streaming video through a free tunnel. Music, audiobooks and browsing are fine; for movies and shows away from home, use Tailscale. The app only uses the tunnel when nothing better answers.",
        })}
      </Note>
      {!ra.require_login ? (
        <Note>
          {t('settings.devices.remote.tunnel.loginOff', {
            defaultValue:
              'Require login is off, so a browser that comes in through the tunnel sees a short notice instead of SoulSync (the app and music apps still work). Turn on Require login to use SoulSync in a browser away from home.',
          })}
        </Note>
      ) : null}
      <span className={itemClass.dim}>
        {t('settings.devices.remote.tunnel.accessOff', {
          defaultValue:
            "Keep Cloudflare Access and bot checks off /api/ and /rest/: the app can't get through them.",
        })}
      </span>
    </div>
  );
}

/** a one-time link for the phone, with wifi off */
export function PhoneTest({
  ra,
  kind,
  onStarted,
}: {
  ra: RemoteAccess;
  kind: 'tailscale' | 'tunnel' | 'direct';
  onStarted: (ra: RemoteAccess) => void;
}) {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const link = ra.probe?.urls[kind];
  const start = async () => {
    setBusy(true);
    const r = await startPhoneTest();
    setBusy(false);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    onStarted({ ...ra, probe: r.data.probe as PhoneProbe });
  };
  if (!link) {
    if (kind === 'direct' && ra.probe) return null;
    return (
      <div>
        <Btn small busy={busy} onClick={() => void start()}>
          {t('settings.devices.remote.probe.testFromPhone', {
            defaultValue: 'Test from your phone',
          })}
        </Btn>
      </div>
    );
  }
  const how =
    kind === 'tailscale'
      ? t('settings.devices.remote.probe.howTailscale', {
          defaultValue:
            'On your phone, turn wifi off, open Tailscale, then open this link or scan the square.',
        })
      : t('settings.devices.remote.probe.how', {
          defaultValue: 'Turn wifi off on your phone and open this link, or scan the square.',
        });
  return (
    <div className={css.phone}>
      <QrImage
        className={css.phoneQr}
        text={link}
        label={t('settings.devices.remote.probe.linkLabel', {
          defaultValue: 'Test link for your phone',
        })}
      />
      <div className={css.stack}>
        <span className={itemClass.dim}>{how}</span>
        <CopyValue value={link} />
        <StatusWords tone="busy">
          {t('settings.devices.remote.probe.waiting', {
            defaultValue: 'Waiting for your phone…',
          })}
        </StatusWords>
      </div>
    </div>
  );
}
