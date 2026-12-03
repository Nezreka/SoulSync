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
  if (left >= 5400) return `about ${Math.round(left / 3600)} hours`;
  if (left >= 90) return `about ${Math.round(left / 60)} minutes`;
  return 'a minute';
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
    const more = 'The app works now. A browser away from home waits for the public certificate.';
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
      title: 'Pairing is off on this server',
      words: connect.words,
      next: null,
    };
  }
  if (connect?.state === 'displaced') {
    return {
      tone: 'bad',
      title: 'Another copy of this server took over',
      words: connect.words,
      next: null,
    };
  }
  if (connect && connect.listener_error && !connect.listening) {
    const port = connect.tls_port ?? 8443;
    return {
      tone: 'bad',
      title: `The app's port isn't open on this server`,
      words: `Port ${port}: ${connect.listener_error}. Restart SoulSync, or set another port.`,
      next: null,
    };
  }
  if (!ra) {
    return {
      tone: 'busy',
      title: 'Checking how your devices reach this server…',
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
      title: 'Your devices can reach this server from anywhere',
      words: v.words,
      next: null,
    };
  }
  if (v.state === 'via') {
    const names = v.via.map((w) => (w === 'tailscale' ? 'Tailscale' : 'your Cloudflare Tunnel'));
    return {
      tone: 'ok',
      title: `Your devices reach this server through ${names.join(' and ')}`,
      words: v.words,
      next: null,
    };
  }
  if (v.state === 'blocked') {
    const front = hasReason(ra, 'double_nat');
    return {
      tone: 'bad',
      title: front
        ? 'Only at home right now: a second router sits in front of yours'
        : 'Only at home right now: your internet provider shares its address',
      words: v.words,
      next: 'ways',
    };
  }
  // unknown: nothing has proven it either way
  if (hasReason(ra, 'port_closed')) {
    if (up.waiting_for_certificate) {
      return {
        tone: 'warn',
        title: 'Only at home for now: the router port opens once the certificate is ready',
        words:
          'Automatic remote access is on. SoulSync asks your router for the port by itself as soon as it has a certificate to serve.',
        next: null,
      };
    }
    return {
      tone: 'bad',
      title: "Only at home right now: your router isn't forwarding the port",
      words: `Automatic remote access is on, but your router didn't open port ${port}. Routers drop these after a restart or a while. Ask it again, forward port ${port} yourself, or use one of the free ways below.`,
      next: 'upnp-retry',
    };
  }
  if (hasReason(ra, 'upnp_off')) {
    return {
      tone: 'warn',
      title: 'Only at home right now: nothing opens a way in yet',
      words: `Automatic remote access is off and no remote address is saved. Turn it on so your router opens port ${port}, forward it yourself, or use one of the free ways below.`,
      next: 'upnp-on',
    };
  }
  if (up.active) {
    const ext = up.external_port ?? port;
    return {
      tone: 'ok',
      title: `Probably from anywhere: your router forwards port ${ext}`,
      words: 'Open the test link on your phone with wifi off to be sure.',
      next: 'phone-test',
    };
  }
  return {
    tone: 'warn',
    title: 'Not checked yet',
    words: v.words || 'Open the test link on your phone with wifi off and this says for sure.',
    next: 'phone-test',
  };
}

/** "81.2.69.160:8444" */
const at = (ip: string | null | undefined, port: number | null | undefined) =>
  ip ? `${ip}:${port ?? ''}` : `port ${port ?? ''}`;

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
      connected: ['ok', 'Connected. The app finds this server wherever it is'],
      connecting: [
        'warn',
        connect.home_ready
          ? 'Not connected right now. At home the app still finds it; SoulSync keeps trying'
          : 'Not connected right now. SoulSync keeps trying',
      ],
      setting_up: [
        connect.home_ready ? 'warn' : 'busy',
        connect.home_ready ? 'Home pairing works. The rest is still starting' : 'Still starting up',
      ],
      displaced: ['bad', 'Another copy of this server took over'],
      off: ['bad', 'Off on this server'],
    };
    const [tone, words] = pairing[connect.state] ?? ['idle', connect.words];
    facts.push({ id: 'pairing', label: 'Pairing service', tone, words });
  }

  const u: UpnpStatus | null =
    upnp ?? (ra ? { method: null, external_ip: null, external_port: null, ...ra.upnp } : null);
  if (u) {
    let tone: Tone = 'idle';
    let words = 'Automatic forwarding is off. Fine if you forward the port yourself';
    if (u.enabled && u.active) {
      tone = 'ok';
      const how = u.method === 'natpmp' ? 'NAT-PMP' : 'UPnP';
      words = `Open: ${at(u.external_ip, u.external_port)} goes to this server's port ${u.internal_port} (${how})`;
    } else if (u.enabled && u.waiting_for_certificate) {
      tone = 'busy';
      words = 'On. The port opens once the certificate is ready';
    } else if (u.enabled) {
      tone = 'bad';
      words = `On, but your router isn't forwarding port ${u.internal_port}`;
    }
    facts.push({ id: 'router-port', label: 'Router port', tone, words });
  }

  if (ra) {
    const kinds: Record<string, [Tone, string]> = {
      public: ['ok', `A public address of your own${ra.public_ip ? ` (${ra.public_ip})` : ''}`],
      cgnat: [
        'bad',
        'Shared with other homes by your provider (CGNAT). A port forward cannot help',
      ],
      private: ['bad', 'Behind a second router. A port opened on yours stops at that one'],
    };
    const [tone, words] = kinds[ra.router.kind] ?? [
      'idle',
      ra.public_ip
        ? `Seen as ${ra.public_ip}. Your router didn't say more`
        : "Your router didn't say",
    ];
    facts.push({ id: 'connection', label: 'Internet connection', tone, words });
  }

  if (connect && connect.certificate !== undefined) {
    let tone: Tone = 'idle';
    let words = 'None yet';
    if (connect.certificate === 'public') {
      tone = 'ok';
      words = 'Public. Browsers trust it';
    } else if (connect.certificate === 'local') {
      tone = 'warn';
      words = connect.public_wait_until
        ? `Local for now. SoulSync asks for the public one again in ${untilWords(connect.public_wait_until, now)}`
        : 'Local for now, while the public one is issued. The app is fine with it';
    } else if (connect.public_wait_until) {
      tone = 'busy';
      words = `Waiting. SoulSync asks again in ${untilWords(connect.public_wait_until, now)}`;
    }
    facts.push({ id: 'certificate', label: 'Certificate', tone, words });
  }

  if (connect && connect.browser_ready !== undefined) {
    facts.push({
      id: 'browser',
      label: 'Browser away from home',
      tone: connect.browser_ready ? 'ok' : 'idle',
      words: connect.browser_ready
        ? 'Works: sign-in is on and the certificate is public'
        : ra && !ra.require_login
          ? 'Needs Require sign-in on, in Settings > Security'
          : 'Waits for the public certificate',
    });
  }

  if (ra && ra.verdict.via.length) {
    const ways = ra.verdict.via.map((w) => (w === 'tailscale' ? 'Tailscale' : 'Cloudflare Tunnel'));
    facts.push({
      id: 'ways',
      label: 'Other ways in',
      tone: 'ok',
      words: `${ways.join(' and ')} set up`,
    });
  }
  return facts;
}

const NEXT_WORDS: Record<Exclude<NextStep, null | 'phone-test'>, string> = {
  'upnp-on': 'Turn on automatic remote access',
  'upnp-retry': 'Ask the router again',
  ways: 'See the free ways around it',
  port: 'Router settings',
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
      aria-label="Can your devices reach this server"
    >
      <div className={css.head}>
        <span className={css.glyph} aria-hidden="true" />
        <div className={css.headText}>
          <div className={css.eyebrow}>Away from home</div>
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
          Check again
        </Btn>
      </div>
      {facts.length ? (
        <dl className={css.facts} aria-label="What this is based on">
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
