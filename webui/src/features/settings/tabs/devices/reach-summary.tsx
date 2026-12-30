/**
 * Settings > Devices, the top of the page: can my devices reach this server
 * from outside, and if not, why and what do i do. One sentence, the one
 * next step, then a short list of the parts it was worked out from (the
 * pairing service, the router port, the internet connection, the
 * certificate, a browser away from home). Everything here comes from
 * /api/devices/server (its `connect` and `upnp`) and
 * /api/devices/remote-access (the verdict); nothing new is asked.
 */

import type { ReactNode } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { PairingStatus, UpnpStatus } from './api';
import type { RemoteAccess } from './remote-access-api';

import { Btn, StatusWords, type Tone } from '../../ui';
import s from '../../ui/settings.module.css';
import css from './reach-summary.module.css';
import { PhoneTest } from './remote-access';

/** what the one button under the headline does */
export type NextStep =
  | 'upnp-on' // turn on automatic remote access
  | 'upnp-retry' // ask the router for the port again
  | 'phone-test' // prove it from a phone on mobile data
  | 'ways' // jump to tailscale / cloudflare tunnel
  | 'port' // jump to the router and port settings
  | null;

export interface Summary {
  tone: Tone;
  title: string;
  words: string;
  next: NextStep;
}

export interface Fact {
  id: string;
  label: string;
  tone: Tone;
  words: string;
}

const hasReason = (ra: RemoteAccess, id: string) => ra.verdict.reasons.some((r) => r.id === id);

/** "about 5 hours", "about 20 minutes", "a minute" */
export function untilWords(at: number, now = Date.now()) {
  const left = Math.max(0, at * 1000 - now) / 1000;
  if (left >= 5400) {
    return i18nT('settings.devices.reach.aboutHours', {
      count: Math.round(left / 3600),
      defaultValue: 'about {{count}} hours',
    });
  }
  if (left >= 90) {
    return i18nT('settings.devices.reach.aboutMinutes', {
      count: Math.round(left / 60),
      defaultValue: 'about {{count}} minutes',
    });
  }
  return i18nT('settings.devices.reach.aMinute', { defaultValue: 'a minute' });
}

/**
 * the headline. pairing problems on this machine come first (nothing else
 * works without them), then what the verdict says about getting in from
 * outside, with the cause said in the title
 */
export function reachSummary(
  connect: PairingStatus | undefined,
  upnp: UpnpStatus | undefined,
  ra: RemoteAccess | null,
): Summary {
  const sum = headline(connect, upnp, ra);
  // the app pins, so it works on the local certificate; a browser does not
  if (sum.tone === 'ok' && connect?.certificate === 'local') {
    const more = i18nT('settings.devices.reach.appWorksNote', {
      defaultValue: 'The app works now. A browser away from home waits for the public certificate.',
    });
    return { ...sum, words: sum.words ? `${sum.words} ${more}` : more };
  }
  return sum;
}

function headline(
  connect: PairingStatus | undefined,
  upnp: UpnpStatus | undefined,
  ra: RemoteAccess | null,
): Summary {
  if (connect?.state === 'off') {
    return {
      tone: 'bad',
      title: i18nT('settings.devices.reach.titlePairingOff', {
        defaultValue: 'Pairing is off on this server',
      }),
      words: connect.words,
      next: null,
    };
  }
  if (connect?.state === 'displaced') {
    return {
      tone: 'bad',
      title: i18nT('settings.devices.reach.titleTakenOver', {
        defaultValue: 'Another copy of this server took over',
      }),
      words: connect.words,
      next: null,
    };
  }
  if (connect && connect.listener_error && !connect.listening) {
    const port = connect.tls_port ?? 8443;
    return {
      tone: 'bad',
      title: i18nT('settings.devices.reach.titleAppPortClosed', {
        defaultValue: "The app's port isn't open on this server",
      }),
      words: i18nT('settings.devices.reach.wordsAppPortClosed', {
        defaultValue: 'Port {{port}}: {{error}}. Restart SoulSync, or set another port.',
        port,
        error: connect.listener_error,
      }),
      next: null,
    };
  }
  if (!ra) {
    return {
      tone: 'busy',
      title: i18nT('settings.devices.reach.titleChecking', {
        defaultValue: 'Checking how your devices reach this server…',
      }),
      words: '',
      next: null,
    };
  }
  const v = ra.verdict;
  // the server's own upnp answer wins; older servers only have the verdict's
  const up = { ...ra.upnp, ...upnp };
  const port = up.internal_port ?? ra.tls_port;
  if (v.state === 'direct') {
    return {
      tone: 'ok',
      title: i18nT('settings.devices.reach.titleReachable', {
        defaultValue: 'Your devices can reach this server from anywhere',
      }),
      words: v.words,
      next: null,
    };
  }
  if (v.state === 'via') {
    const and = i18nT('settings.devices.reach.and', { defaultValue: ' and ' });
    const names = v.via.map((w) =>
      w === 'tailscale'
        ? 'Tailscale'
        : i18nT('settings.devices.reach.yourTunnel', { defaultValue: 'your Cloudflare Tunnel' }),
    );
    return {
      tone: 'ok',
      title: i18nT('settings.devices.reach.titleVia', {
        defaultValue: 'Your devices reach this server through {{ways}}',
        ways: names.join(and),
      }),
      words: v.words,
      next: null,
    };
  }
  if (v.state === 'blocked') {
    const front = hasReason(ra, 'double_nat');
    return {
      tone: 'bad',
      title: front
        ? i18nT('settings.devices.reach.titleDoubleNat', {
            defaultValue: 'Only at home right now: a second router sits in front of yours',
          })
        : i18nT('settings.devices.reach.titleCgnat', {
            defaultValue: 'Only at home right now: your internet provider shares its address',
          }),
      words: v.words,
      next: 'ways',
    };
  }
  // unknown: nothing has proven it either way
  if (hasReason(ra, 'port_closed')) {
    if (up.waiting_for_certificate) {
      return {
        tone: 'warn',
        title: i18nT('settings.devices.reach.titleWaitingCert', {
          defaultValue: 'Only at home for now: the router port opens once the certificate is ready',
        }),
        words: i18nT('settings.devices.reach.wordsWaitingCert', {
          defaultValue:
            'Automatic remote access is on. SoulSync asks your router for the port by itself as soon as it has a certificate to serve.',
        }),
        next: null,
      };
    }
    return {
      tone: 'bad',
      title: i18nT('settings.devices.reach.titleRouterNotForwarding', {
        defaultValue: "Only at home right now: your router isn't forwarding the port",
      }),
      words: i18nT('settings.devices.reach.wordsRouterNotForwarding', {
        defaultValue:
          "Automatic remote access is on, but your router didn't open port {{port}}. Routers drop these after a restart or a while. Ask it again, forward port {{port}} yourself, or use one of the free ways below.",
        port,
      }),
      next: 'upnp-retry',
    };
  }
  if (hasReason(ra, 'upnp_off')) {
    return {
      tone: 'warn',
      title: i18nT('settings.devices.reach.titleNoWayIn', {
        defaultValue: 'Only at home right now: nothing opens a way in yet',
      }),
      words: i18nT('settings.devices.reach.wordsNoWayIn', {
        defaultValue:
          'Automatic remote access is off and no remote address is saved. Turn it on so your router opens port {{port}}, forward it yourself, or use one of the free ways below.',
        port,
      }),
      next: 'upnp-on',
    };
  }
  if (up.active) {
    const ext = up.external_port ?? port;
    return {
      tone: 'ok',
      title: i18nT('settings.devices.reach.titleRouterForwards', {
        defaultValue: 'Probably from anywhere: your router forwards port {{port}}',
        port: ext,
      }),
      words: i18nT('settings.devices.reach.wordsPhoneTestSure', {
        defaultValue: 'Open the test link on your phone with wifi off to be sure.',
      }),
      next: 'phone-test',
    };
  }
  return {
    tone: 'warn',
    title: i18nT('settings.devices.reach.titleNotChecked', { defaultValue: 'Not checked yet' }),
    words:
      v.words ||
      i18nT('settings.devices.reach.wordsPhoneTestSureAlt', {
        defaultValue: 'Open the test link on your phone with wifi off and this says for sure.',
      }),
    next: 'phone-test',
  };
}

/** "81.2.69.160:8444" */
const at = (ip: string | null | undefined, port: number | null | undefined) =>
  ip
    ? `${ip}:${port ?? ''}`
    : i18nT('settings.devices.reach.portAt', { defaultValue: 'port {{port}}', port: port ?? '' });

/** the parts the headline was worked out from, each in a few words */
export function reachFacts(
  connect: PairingStatus | undefined,
  upnp: UpnpStatus | undefined,
  ra: RemoteAccess | null,
  now = Date.now(),
): Fact[] {
  const facts: Fact[] = [];
  if (connect) {
    const pairing: Record<PairingStatus['state'], [Tone, string]> = {
      connected: [
        'ok',
        i18nT('settings.devices.reach.factPairingConnected', {
          defaultValue: 'Connected. The app finds this server wherever it is',
        }),
      ],
      connecting: [
        'warn',
        connect.home_ready
          ? i18nT('settings.devices.reach.factPairingConnectingHome', {
              defaultValue:
                'Not connected right now. At home the app still finds it; SoulSync keeps trying',
            })
          : i18nT('settings.devices.reach.factPairingConnecting', {
              defaultValue: 'Not connected right now. SoulSync keeps trying',
            }),
      ],
      setting_up: [
        connect.home_ready ? 'warn' : 'busy',
        connect.home_ready
          ? i18nT('settings.devices.reach.factPairingSettingUpHome', {
              defaultValue: 'Home pairing works. The rest is still starting',
            })
          : i18nT('settings.devices.reach.factPairingSettingUp', {
              defaultValue: 'Still starting up',
            }),
      ],
      displaced: [
        'bad',
        i18nT('settings.devices.reach.titleTakenOver', {
          defaultValue: 'Another copy of this server took over',
        }),
      ],
      off: [
        'bad',
        i18nT('settings.devices.reach.factPairingOff', { defaultValue: 'Off on this server' }),
      ],
    };
    const [tone, words] = pairing[connect.state] ?? ['idle', connect.words];
    facts.push({
      id: 'pairing',
      label: i18nT('settings.devices.reach.labelPairingService', {
        defaultValue: 'Pairing service',
      }),
      tone,
      words,
    });
  }

  const u: UpnpStatus | null =
    upnp ?? (ra ? { method: null, external_ip: null, external_port: null, ...ra.upnp } : null);
  if (u) {
    let tone: Tone = 'idle';
    let words = i18nT('settings.devices.reach.factUpnpOff', {
      defaultValue: 'Automatic forwarding is off. Fine if you forward the port yourself',
    });
    if (u.enabled && u.active) {
      tone = 'ok';
      const how = u.method === 'natpmp' ? 'NAT-PMP' : 'UPnP';
      words = i18nT('settings.devices.reach.factUpnpOpen', {
        defaultValue: "Open: {{address}} goes to this server's port {{port}} ({{how}})",
        address: at(u.external_ip, u.external_port),
        port: u.internal_port,
        how,
      });
    } else if (u.enabled && u.waiting_for_certificate) {
      tone = 'busy';
      words = i18nT('settings.devices.reach.factUpnpWaiting', {
        defaultValue: 'On. The port opens once the certificate is ready',
      });
    } else if (u.enabled) {
      tone = 'bad';
      words = i18nT('settings.devices.reach.factUpnpNotForwarding', {
        defaultValue: "On, but your router isn't forwarding port {{port}}",
        port: u.internal_port,
      });
    }
    facts.push({
      id: 'router-port',
      label: i18nT('settings.devices.reach.labelRouterPort', { defaultValue: 'Router port' }),
      tone,
      words,
    });
  }

  if (ra) {
    const kinds: Record<string, [Tone, string]> = {
      public: [
        'ok',
        i18nT('settings.devices.reach.factPublicAddr', {
          defaultValue: 'A public address of your own',
        }) + (ra.public_ip ? ` (${ra.public_ip})` : ''),
      ],
      cgnat: [
        'bad',
        i18nT('settings.devices.reach.factCgnat', {
          defaultValue:
            'Shared with other homes by your provider (CGNAT). A port forward cannot help',
        }),
      ],
      private: [
        'bad',
        i18nT('settings.devices.reach.factDoubleRouter', {
          defaultValue: 'Behind a second router. A port opened on yours stops at that one',
        }),
      ],
    };
    const [tone, words] = kinds[ra.router.kind] ?? [
      'idle',
      ra.public_ip
        ? i18nT('settings.devices.reach.factSeenAs', {
            defaultValue: "Seen as {{ip}}. Your router didn't say more",
            ip: ra.public_ip,
          })
        : i18nT('settings.devices.reach.factRouterSilent', {
            defaultValue: "Your router didn't say",
          }),
    ];
    facts.push({
      id: 'connection',
      label: i18nT('settings.devices.reach.labelInternet', { defaultValue: 'Internet connection' }),
      tone,
      words,
    });
  }

  if (connect && connect.certificate !== undefined) {
    let tone: Tone = 'idle';
    let words = i18nT('settings.devices.reach.factCertNone', { defaultValue: 'None yet' });
    if (connect.certificate === 'public') {
      tone = 'ok';
      words = i18nT('settings.devices.reach.factCertPublic', {
        defaultValue: 'Public. Browsers trust it',
      });
    } else if (connect.certificate === 'local') {
      tone = 'warn';
      words = connect.public_wait_until
        ? i18nT('settings.devices.reach.factCertLocalRetry', {
            defaultValue: 'Local for now. SoulSync asks for the public one again in {{delay}}',
            delay: untilWords(connect.public_wait_until, now),
          })
        : i18nT('settings.devices.reach.factCertLocal', {
            defaultValue: 'Local for now, while the public one is issued. The app is fine with it',
          });
    } else if (connect.public_wait_until) {
      tone = 'busy';
      words = i18nT('settings.devices.reach.factCertWaiting', {
        defaultValue: 'Waiting. SoulSync asks again in {{delay}}',
        delay: untilWords(connect.public_wait_until, now),
      });
    }
    facts.push({
      id: 'certificate',
      label: i18nT('settings.devices.reach.labelCertificate', { defaultValue: 'Certificate' }),
      tone,
      words,
    });
  }

  if (connect && connect.browser_ready !== undefined) {
    facts.push({
      id: 'browser',
      label: i18nT('settings.devices.reach.labelBrowserAway', {
        defaultValue: 'Browser away from home',
      }),
      tone: connect.browser_ready ? 'ok' : 'idle',
      words: connect.browser_ready
        ? i18nT('settings.devices.reach.factBrowserWorks', {
            defaultValue: 'Works: sign-in is on and the certificate is public',
          })
        : ra && !ra.require_login
          ? i18nT('settings.devices.reach.factBrowserNeedsLogin', {
              defaultValue: 'Needs Require sign-in on, in Settings > Security',
            })
          : i18nT('settings.devices.reach.factBrowserWaits', {
              defaultValue: 'Waits for the public certificate',
            }),
    });
  }

  if (ra && ra.verdict.via.length) {
    const and = i18nT('settings.devices.reach.and', { defaultValue: ' and ' });
    const ways = ra.verdict.via.map((w) => (w === 'tailscale' ? 'Tailscale' : 'Cloudflare Tunnel'));
    facts.push({
      id: 'ways',
      label: i18nT('settings.devices.reach.labelOtherWays', { defaultValue: 'Other ways in' }),
      tone: 'ok',
      words: i18nT('settings.devices.reach.factWaysSetUp', {
        defaultValue: '{{ways}} set up',
        ways: ways.join(and),
      }),
    });
  }
  return facts;
}

const NEXT_WORDS: Record<Exclude<NextStep, null | 'phone-test'>, string> = {
  get 'upnp-on'() {
    return i18nT('settings.devices.reach.nextUpnpOn', {
      defaultValue: 'Turn on automatic remote access',
    });
  },
  get 'upnp-retry'() {
    return i18nT('settings.devices.reach.nextUpnpRetry', { defaultValue: 'Ask the router again' });
  },
  get ways() {
    return i18nT('settings.devices.reach.nextWays', {
      defaultValue: 'See the free ways around it',
    });
  },
  get port() {
    return i18nT('settings.devices.reach.nextPort', { defaultValue: 'Router settings' });
  },
};

export function ReachSummary({
  connect,
  upnp,
  ra,
  busy,
  checking,
  onStep,
  onCheck,
  onPhoneTest,
}: {
  connect?: PairingStatus;
  upnp?: UpnpStatus;
  ra: RemoteAccess | null;
  /** the step's button is working */
  busy: boolean;
  /** looking again */
  checking: boolean;
  onStep: (step: NextStep) => void;
  onCheck: () => void;
  /** a phone test was started: read the page again */
  onPhoneTest: (ra: RemoteAccess) => void;
}) {
  const { t } = useTranslation();
  const sum = reachSummary(connect, upnp, ra);
  const facts = reachFacts(connect, upnp, ra);
  let step: ReactNode = null;
  if (sum.next === 'phone-test' && ra) {
    step = <PhoneTest ra={ra} kind="direct" onStarted={onPhoneTest} />;
  } else if (sum.next && sum.next !== 'phone-test') {
    step = (
      <div>
        <Btn
          kind={sum.next === 'ways' ? undefined : 'primary'}
          busy={busy}
          data-step={sum.next}
          onClick={() => onStep(sum.next)}
        >
          {NEXT_WORDS[sum.next]}
        </Btn>
      </div>
    );
  }
  return (
    <section
      className={css.hero}
      data-tone={sum.tone}
      data-testid="devices-reach-summary"
      aria-label={t('settings.devices.reach.aria', {
        defaultValue: 'Can your devices reach this server',
      })}
    >
      <div className={css.head}>
        <span className={css.glyph} aria-hidden="true" />
        <div className={css.headText}>
          <div className={css.eyebrow}>
            {t('settings.devices.reach.aside', { defaultValue: 'Away from home' })}
          </div>
          <h3 className={css.title} role="status" aria-live="polite">
            {sum.title}
          </h3>
          {sum.words ? <p className={css.words}>{sum.words}</p> : null}
        </div>
      </div>
      {/* the step first, the quiet look again beside it (top right on a wide screen) */}
      <div className={css.actions}>
        {step ? <div className={css.step}>{step}</div> : null}
        <Btn
          small
          kind="ghost"
          icon="refresh"
          className={css.check}
          busy={checking}
          onClick={onCheck}
        >
          {t('settings.devices.reach.checkAgain', { defaultValue: 'Check again' })}
        </Btn>
      </div>
      {facts.length ? (
        <dl
          className={css.facts}
          aria-label={t('settings.devices.reach.factsAria', {
            defaultValue: 'What this is based on',
          })}
        >
          {facts.map((f) => (
            <div key={f.id} className={css.fact} data-fact={f.id}>
              <dt className={css.factLabel}>{f.label}</dt>
              <dd className={css.factValue}>
                <StatusWords tone={f.tone} className={s.stWrap}>
                  {f.words}
                </StatusWords>
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
    </section>
  );
}
