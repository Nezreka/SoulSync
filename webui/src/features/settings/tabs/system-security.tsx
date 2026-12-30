/**
 * System > Security (settings-bic phase 6), on the parts: the hero says who
 * can get in, then three cards: Lock with a PIN, Sign-in (the admin
 * password, the recovery question, Require sign-in, Plex, OIDC with its
 * provider fields shown while it is on, who new people start as) and
 * Reverse proxy. Every control, id and key is the one it was.
 *
 * The PIN, the admin password and the recovery question are saved through
 * their own profile endpoints, as init.js did; the switches and fields below
 * them are security.* settings keys, saved through the store. The server
 * refuses to turn on login without an admin password, whichever save asks.
 *
 * Two boxes belong to the shell (src/shell/oidc-signin.ts, oidc-only.ts):
 * the admin's own OIDC connection and the OIDC-only status. The shell is its
 * own bundle and drew them at start, when they were in index.html; React
 * leaves their contents alone and asks the shell, through window, to draw
 * them once they are on the page.
 */

import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../settings-store';

import {
  Btn,
  Card,
  CopyValue,
  FieldLine,
  FieldNote,
  More,
  Note,
  Row,
  Say,
  SecretField,
  Select,
  Switch,
  Tag,
  TextArea,
  TextField,
  Value,
} from '../ui';
import s from '../ui/settings.module.css';
import { ServerFingerprint } from './devices/server-fingerprint';
import { useLoadedDraft } from './library-card';
import { openPeopleSettings } from './people/people-tab';
import { text } from './source-panels';

type Section_ = Record<string, unknown>;

type Shell = Window & {
  showToast?: (message: string, type?: string) => void;
  SoulSyncURL?: { resolve: (path: string) => string };
};
const shell = () => window as Shell;

function useSettings(store: SettingsStore) {
  return useSyncExternalStore(store.subscribe, () => store.getState().settings);
}
function useLoads(store: SettingsStore) {
  return useSyncExternalStore(store.subscribe, () => store.getState().loads);
}

/** profilePinError (init.js) */
export function pinError(pin: string) {
  if (!/^\d*$/.test(pin))
    return i18nT('settings.system.security.pin.errorDigits', { defaultValue: 'Use digits only' });
  if (pin.length < 4)
    return i18nT('settings.system.security.pin.errorMin', {
      defaultValue: 'Use at least 4 digits',
    });
  if (pin.length > 20)
    return i18nT('settings.system.security.pin.errorMax', {
      defaultValue: 'Use 20 digits at most',
    });
  return '';
}

/** the cors_origins check saveSettings toasted: entries that are not a bare
 *  scheme://host[:port] (or *) */
export function badOrigins(raw: string) {
  return raw
    .replace(/\n/g, ',')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
    .filter((e) => e !== '*' && !/^https?:\/\/[^\s/?#]+$/i.test(e));
}

export const RECOVERY_QUESTIONS = [
  'What was the name of your first pet?',
  'What city were you born in?',
  'What was your first concert?',
  'What is your all-time favorite album?',
  'What was the make of your first car?',
];

/** the built-in Guest profile (core/guest.py): on or off, never a password */
type GuestProfile = { id: number; name: string; disabled: boolean };

/** the house yes/no, or the browser's when the shell isn't there */
async function ask(opts: {
  title: string;
  message: string;
  confirmText: string;
  cancelText: string;
}) {
  const dialog = window.showConfirmDialog;
  if (typeof dialog === 'function') return dialog(opts);
  return window.confirm(`${opts.title}\n\n${opts.message}`);
}

type AdminProfile = {
  has_pin?: boolean;
  has_password?: boolean;
  has_recovery?: boolean;
  recovery_question?: string;
};
type Msg = { text: string; ok: boolean } | null;

/** what a save said, under its fields */
function Message({ id, msg }: { id: string; msg: Msg }) {
  return (
    <Say id={id} tone={msg ? (msg.ok ? 'ok' : 'bad') : undefined} hidden={!msg}>
      {msg?.text}
    </Say>
  );
}

const post = async (url: string, body: unknown) => {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return (await response.json()) as { success?: boolean; error?: string };
};

/** the admin's OIDC connect button, as the markup had it: the shell replaces
 *  it with the connection's status once it knows the admin (oidc-signin.ts) */
const connectHtml = (words: string) =>
  '<button type="button" class="auth-button" onclick="(window.SoulSyncStepUp ? window.SoulSyncStepUp.ensure() : Promise.resolve(true)).then(function (ok) { if (ok) window.location.assign(window.SoulSyncURL.resolve(\'/api/profiles/me/oidc-connect/start\')); })">' +
  words +
  '</button>';

/** a security.* text field: shows what is typed, saves it trimmed (_cfgStr
 *  with trim), empty before the settings load */
function useTrimmedField(store: SettingsStore, key: string) {
  const settings = useSettings(store);
  const loads = useLoads(store);
  const sec = (settings.security || {}) as Section_;
  const draft = useLoadedDraft(store, text(sec[key]), (raw) =>
    store.set('security', key, raw.trim()),
  );
  return {
    value: loads ? draft.value : '',
    onChange: (event: { target: { value: string } }) => draft.onChange(event.target.value),
  };
}

// one object each, for good: React compares dangerouslySetInnerHTML by
// identity, so a fresh object on every render would write these again over
// what the shell drew (the browser check caught it). the connect button's is
// made in the view, once its words are there
const EMPTY_BOX = { __html: '' };

type GroupRow = { group: string; template_id: number };

/** the saved group-to-template list, junk rows dropped */
export function groupRows(raw: unknown): GroupRow[] {
  if (!Array.isArray(raw)) return [];
  return raw
    .filter((r): r is GroupRow => !!r && typeof r === 'object')
    .map((r) => ({ group: String(r.group ?? ''), template_id: Number(r.template_id) }))
    .filter((r) => Number.isInteger(r.template_id));
}

/** a group name and the template a new proxy profile in it starts on */
function GroupTemplates({
  rows,
  templates,
  onChange,
}: {
  rows: GroupRow[];
  templates: Array<{ id: number; name: string }>;
  onChange: (rows: GroupRow[]) => void;
}) {
  const { t } = useTranslation();
  const put = (i: number, row: GroupRow) => onChange(rows.map((r, j) => (j === i ? row : r)));
  return (
    <div id="security-auth-proxy-group-templates">
      {rows.map((r, i) => (
        <FieldLine wrap key={i}>
          <TextField
            mono
            aria-label={t('settings.system.security.groups.group', { defaultValue: 'Group' })}
            placeholder={t('settings.system.security.groups.group', { defaultValue: 'Group' })}
            autoComplete="off"
            value={r.group}
            onChange={(event) => put(i, { ...r, group: event.target.value })}
          />
          <Select
            aria-label={t('settings.system.security.groups.template', { defaultValue: 'Template' })}
            value={String(r.template_id)}
            onChange={(event) => put(i, { ...r, template_id: Number(event.target.value) })}
          >
            {templates.map((tpl) => (
              <option key={tpl.id} value={String(tpl.id)}>
                {tpl.name}
              </option>
            ))}
          </Select>
          <Btn small kind="ghost" onClick={() => onChange(rows.filter((_, j) => j !== i))}>
            {t('settings.system.security.groups.remove', { defaultValue: 'Remove' })}
          </Btn>
        </FieldLine>
      ))}
      <Btn
        small
        disabled={!templates.length}
        onClick={() => onChange([...rows, { group: '', template_id: templates[0]?.id ?? 0 }])}
      >
        {t('settings.system.security.groups.add', { defaultValue: 'Add a group' })}
      </Btn>
    </div>
  );
}

export const STEP_UP_CHOICES = [5, 10, 15, 30, 60];

/** how long a sign-in lasts in the browser, in days (security.session_days,
 *  core/security/session_lifetime.py). 0 is until the browser closes */
export const SESSION_DAY_CHOICES = [0, 1, 7, 30, 90, 365];

/** the choices, plus a saved value that isn't one of them (set in the
 *  config file), so the select shows what is really saved */
export function sessionDayChoices(saved: unknown): number[] {
  if (typeof saved !== 'number' || SESSION_DAY_CHOICES.includes(saved)) {
    return SESSION_DAY_CHOICES;
  }
  return [...SESSION_DAY_CHOICES, saved].sort((a, b) => a - b);
}

export function sessionDaysLabel(days: number): string {
  if (days <= 0)
    return i18nT('settings.system.security.session.untilClose', {
      defaultValue: 'Until the browser closes',
    });
  if (days === 365)
    return i18nT('settings.system.security.session.year', { defaultValue: '1 year' });
  return i18nT('settings.system.security.session.days', {
    count: days,
    defaultValue_one: '{{count}} day',
    defaultValue_other: '{{count}} days',
  });
}

export function SecurityView({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const connectBox = useMemo(
    () => ({
      __html: connectHtml(
        t('settings.system.security.oidc.connectAdmin', {
          defaultValue: 'Connect my admin account',
        }),
      ),
    }),
    [t],
  );
  const settings = useSettings(store);
  const loads = useLoads(store);
  const sec = (settings.security || {}) as Section_;
  const on = (key: string) => loads > 0 && sec[key] === true;
  const set = (key: string, value: unknown) => store.set('security', key, value);

  // ── who new sign-ups start as (#2166): a template under People ──
  const [signupTemplate, setSignupTemplate] = useState<string | null>(null);
  const [templates, setTemplates] = useState<Array<{ id: number; name: string }>>([]);
  useEffect(() => {
    if (!loads) return;
    fetch('/api/permissions/templates')
      .then((r) => (r.ok ? r.json() : null))
      .then(
        (
          d: {
            signup_template_id?: number | null;
            templates?: Array<{ id: number; name: string }>;
          } | null,
        ) => {
          const chosen = (d?.templates || []).find((x) => x.id === d?.signup_template_id);
          setSignupTemplate(chosen ? chosen.name : null);
          setTemplates(d?.templates || []);
        },
      )
      .catch(() => {
        // the line still points at People without the name
      });
  }, [loads]);

  // ── the admin profile: PIN, password, recovery question ──
  const [admin, setAdmin] = useState<AdminProfile | null>(null);
  const [guest, setGuest] = useState<GuestProfile | null>(null);
  useEffect(() => {
    if (!loads) return;
    void (async () => {
      try {
        const data = (await (await fetch('/api/profiles')).json()) as {
          profiles?: Array<
            AdminProfile & {
              id?: number;
              name?: string;
              is_admin?: boolean;
              is_guest?: boolean;
              disabled?: boolean;
            }
          >;
        };
        const found = (data.profiles || []).find((p) => p.is_admin) || {};
        setAdmin(found);
        const g = (data.profiles || []).find((p) => p.is_guest && typeof p.id === 'number');
        setGuest(
          g ? { id: g.id as number, name: g.name || 'Guest', disabled: g.disabled === true } : null,
        );
        // the saved question shows in the picker, a custom one in its box
        const question = found.has_recovery ? found.recovery_question || '' : '';
        if (question) {
          if (RECOVERY_QUESTIONS.includes(question)) setRecovery({ pick: question, custom: '' });
          else setRecovery({ pick: '__custom__', custom: question });
        }
      } catch (error) {
        console.error('Error loading security settings:', error);
      }
    })();
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps
  const hasPin = admin?.has_pin === true;
  const hasPassword = admin?.has_password === true;

  // PIN
  const [pinOpen, setPinOpen] = useState(false);
  const [pin, setPin] = useState({ pin: '', confirm: '' });
  const [pinMsg, setPinMsg] = useState<Msg>(null);
  const pinInput = useRef<HTMLInputElement>(null);
  const setupShown = admin !== null && (!hasPin || pinOpen);
  const pinLocked = admin !== null && !hasPin;
  const openSetup = () => {
    setPinOpen(true);
    setTimeout(() => pinInput.current?.focus(), 0);
  };
  async function savePin() {
    const problem = pinError(pin.pin);
    if (problem) return setPinMsg({ text: problem, ok: false });
    if (pin.pin !== pin.confirm)
      return setPinMsg({
        text: t('settings.system.security.pin.errorMismatch', {
          defaultValue: 'PINs do not match',
        }),
        ok: false,
      });
    try {
      const data = await post('/api/profiles/1/set-pin', { pin: pin.pin });
      if (data.success) {
        setPinMsg({
          text: t('settings.system.security.pin.saved', {
            defaultValue: 'PIN saved! You can now enable the lock screen.',
          }),
          ok: true,
        });
        setAdmin({ ...admin, has_pin: true });
        setPinOpen(false);
        setPin({ pin: '', confirm: '' });
      } else {
        setPinMsg({
          text:
            data.error ||
            t('settings.system.security.pin.saveFailed', { defaultValue: 'Failed to save PIN' }),
          ok: false,
        });
      }
    } catch {
      setPinMsg({
        text: t('settings.system.security.error.connection', {
          defaultValue: 'Connection error',
        }),
        ok: false,
      });
    }
  }

  // the admin password
  const [password, setPassword] = useState({ password: '', confirm: '' });
  const [passwordMsg, setPasswordMsg] = useState<Msg>(null);
  async function savePassword() {
    if (!password.password || password.password.length < 6)
      return setPasswordMsg({
        text: t('settings.system.security.password.errorShort', {
          defaultValue: 'Password must be at least 6 characters',
        }),
        ok: false,
      });
    if (password.password !== password.confirm)
      return setPasswordMsg({
        text: t('settings.system.security.password.errorMismatch', {
          defaultValue: 'Passwords do not match',
        }),
        ok: false,
      });
    try {
      const data = await post('/api/profiles/1/set-password', { password: password.password });
      if (data.success) {
        setPasswordMsg({
          text: t('settings.system.security.password.saved', {
            defaultValue: 'Admin login password saved',
          }),
          ok: true,
        });
        setPassword({ password: '', confirm: '' });
        // Step 1 done: Step 3 unlocks
        setAdmin({ ...admin, has_password: true });
      } else {
        setPasswordMsg({
          text:
            data.error ||
            t('settings.system.security.password.saveFailed', {
              defaultValue: 'Failed to save password',
            }),
          ok: false,
        });
      }
    } catch {
      setPasswordMsg({
        text: t('settings.system.security.error.connection', {
          defaultValue: 'Connection error',
        }),
        ok: false,
      });
    }
  }

  // the recovery question
  const [recovery, setRecovery] = useState({ pick: '', custom: '' });
  const [answer, setAnswer] = useState('');
  const [recoveryMsg, setRecoveryMsg] = useState<Msg>(null);
  async function saveRecovery() {
    const question = recovery.pick === '__custom__' ? recovery.custom.trim() : recovery.pick;
    if (!question)
      return setRecoveryMsg({
        text: t('settings.system.security.recovery.errorPick', {
          defaultValue: 'Pick or type a question',
        }),
        ok: false,
      });
    if (!answer.trim())
      return setRecoveryMsg({
        text: t('settings.system.security.recovery.errorAnswer', {
          defaultValue: 'Enter an answer',
        }),
        ok: false,
      });
    try {
      const data = await post('/api/profiles/1/set-recovery', { question, answer });
      if (data.success) {
        setRecoveryMsg({
          text: t('settings.system.security.recovery.saved', {
            defaultValue: 'Recovery question saved',
          }),
          ok: true,
        });
        setAnswer('');
        setAdmin({ ...admin, has_recovery: true, recovery_question: question });
      } else {
        setRecoveryMsg({
          text:
            data.error ||
            t('settings.system.security.recovery.saveFailed', { defaultValue: 'Failed to save' }),
          ok: false,
        });
      }
    } catch {
      setRecoveryMsg({
        text: t('settings.system.security.error.connection', {
          defaultValue: 'Connection error',
        }),
        ok: false,
      });
    }
  }

  // ── OIDC ──
  const oidc = on('oidc_signin');
  const [callback, setCallback] = useState<{ url: string; warn: boolean }>({
    url: '/api/auth/oidc/callback',
    warn: false,
  });
  useEffect(() => {
    if (!loads) return;
    // the browser's own address first, then what the server will really send
    // the provider: behind a proxy that hides https they differ
    setCallback({
      url:
        window.location.origin +
        (shell().SoulSyncURL?.resolve('/api/auth/oidc/callback') ?? '/api/auth/oidc/callback'),
      warn: false,
    });
    fetch('/api/auth/oidc/available')
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { callback_url?: string } | null) => {
        if (!d || !d.callback_url) return;
        const sent = d.callback_url.split(':')[0];
        const page = window.location.protocol.replace(':', '');
        setCallback({ url: d.callback_url, warn: sent !== page });
      })
      .catch(() => {
        // keep the browser's guess
      });
  }, [loads]);
  // the shell's two boxes, drawn once they are on the page
  useEffect(() => {
    window.initOidcAdminStatus?.();
    void window.refreshOidcOnlySettingsStatus?.();
  }, []);

  const issuer = useTrimmedField(store, 'oidc_issuer');
  const clientId = useTrimmedField(store, 'oidc_client_id');
  const buttonLabel = useTrimmedField(store, 'oidc_button_label');
  const iconUrl = useTrimmedField(store, 'oidc_icon_url');
  const group = useTrimmedField(store, 'oidc_required_group');
  const claim = useTrimmedField(store, 'oidc_groups_claim');
  const scopes = useTrimmedField(store, 'oidc_scopes');
  const redirect = useTrimmedField(store, 'oidc_redirect_uri');
  const authHeader = useTrimmedField(store, 'auth_proxy_header');
  const proxyTrusted = useTrimmedField(store, 'auth_proxy_trusted');
  const proxyGroups = useTrimmedField(store, 'auth_proxy_groups_header');
  const proxyAdminGroups = useTrimmedField(store, 'auth_proxy_admin_groups');
  const proxyLogout = useTrimmedField(store, 'auth_proxy_logout_url');
  const oidcAdminGroups = useTrimmedField(store, 'oidc_admin_groups');
  const oidcPublic = on('oidc_public_client');
  const oidcAdminByGroup = on('oidc_admin_groups_enabled');
  // where the provider sends people back after signing out there
  const signOutReturn = window.location.origin + (shell().SoulSyncURL?.resolve('/') ?? '/');

  // cors: saved trimmed; a malformed entry gets saveSettings' warning once the
  // typing stops, as it did on the save that followed
  const corsTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const cors = useLoadedDraft(store, text(sec.cors_origins), (raw) => {
    set('cors_origins', raw.trim());
    clearTimeout(corsTimer.current);
    corsTimer.current = setTimeout(() => {
      const invalid = badOrigins(raw.trim());
      if (invalid.length)
        shell().showToast?.(
          t('settings.system.security.origins.toastMalformed', {
            count: invalid.length,
            defaultValue_one:
              "Allowed Origins: {{count}} entry looks malformed (need full URL like https://soulsync.example.com, no trailing slash). Saving anyway — they'll be ignored.",
            defaultValue_other:
              "Allowed Origins: {{count}} entries look malformed (need full URL like https://soulsync.example.com, no trailing slash). Saving anyway — they'll be ignored.",
          }),
          'warning',
        );
    }, 2000);
  });
  useEffect(() => () => clearTimeout(corsTimer.current), []);

  const pinOn = on('require_pin_on_launch') && !pinLocked;
  const loginLocked = admin !== null && !hasPassword;
  const loginOn = on('require_login') && !loginLocked;

  // the guest follows sign-in (core/guest.py follow_login_mode): the save
  // turns it off with sign-in on, so say so first. with sign-in off, offer it back
  async function toggleLogin(checked: boolean) {
    if (checked && guest && !guest.disabled) {
      const ok = await ask({
        title: t('settings.system.security.signIn.confirmTurnOnTitle', {
          defaultValue: 'Turn on sign-in?',
        }),
        message: t('settings.system.security.signIn.confirmTurnOnMessage', {
          guest: guest.name,
          defaultValue:
            '{{guest}} turns off too, so nobody gets in without signing in. You can turn {{guest}} back on in Manage Profiles if you want a "Continue as guest" button.',
        }),
        confirmText: t('settings.system.security.signIn.confirmTurnOnConfirm', {
          guest: guest.name,
          defaultValue: 'Turn off {{guest}} and require sign-in',
        }),
        cancelText: t('common.action.cancel', { defaultValue: 'Cancel' }),
      });
      if (!ok) return;
      set('require_login', true);
      setGuest({ ...guest, disabled: true });
      return;
    }
    set('require_login', checked);
    if (checked || !guest || !guest.disabled) return;
    const back = await ask({
      title: t('settings.system.security.signIn.confirmTurnOffTitle', {
        guest: guest.name,
        defaultValue: 'Turn {{guest}} back on?',
      }),
      message: t('settings.system.security.signIn.confirmTurnOffMessage', {
        guest: guest.name,
        defaultValue:
          'Sign-in is off, so people without a profile can come in as {{guest}}. They can watch and listen, and nothing they do is saved.',
      }),
      confirmText: t('settings.system.security.signIn.confirmTurnOffConfirm', {
        guest: guest.name,
        defaultValue: 'Turn on {{guest}}',
      }),
      cancelText: t('settings.system.security.signIn.leaveOff', { defaultValue: 'Leave it off' }),
    });
    // sign-in off lands first, so the guest never opens a door sign-in still guards
    if (!back || !(await store.flush())) return;
    try {
      const response = await fetch(`/api/profiles/${guest.id}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ disabled: false }),
      });
      const data = (await response.json()) as { success?: boolean; error?: string };
      if (!data.success) throw new Error(data.error || 'failed');
      setGuest({ ...guest, disabled: false });
      shell().showToast?.(
        t('settings.system.security.signIn.guestOn', {
          guest: guest.name,
          defaultValue: '{{guest}} is on',
        }),
        'success',
      );
    } catch {
      shell().showToast?.(
        t('settings.system.security.signIn.guestOnFailed', {
          guest: guest.name,
          defaultValue: "Couldn't turn {{guest}} on. Try it from Manage Profiles.",
        }),
        'error',
      );
    }
  }
  const plex = on('plex_signin');
  const oidcOnly = on('oidc_only');
  const proxy = on('trust_reverse_proxy');
  const corsBad = loads ? badOrigins(cors.value.trim()) : [];
  // no PIN and no sign-in: said on the page, where the locks are
  const open = !!loads && admin !== null && !pinOn && !loginOn;

  return (
    <>
      <div className={s.cards}>
        {open ? (
          <Note>
            <span id="security-open-note">
              {t('settings.system.security.message.openNote', {
                defaultValue:
                  'Anyone who can reach SoulSync can use it: there is no PIN and no sign-in. Turn on one of them below.',
              })}
            </span>
          </Note>
        ) : null}
        <Card
          title={t('settings.system.security.pin.cardTitle', { defaultValue: 'Lock with a PIN' })}
          hint={t('settings.system.security.pin.cardHint', {
            defaultValue: 'One shared PIN for the whole app. Simple, and fine on a home network.',
          })}
          actions={
            <span id="security-change-pin-section" hidden={!(admin !== null && hasPin)}>
              <Btn small onClick={openSetup}>
                {t('settings.system.security.pin.changeButton', { defaultValue: 'Change PIN' })}
              </Btn>
            </span>
          }
        >
          <Row
            off={pinLocked}
            label={t('settings.system.security.pin.requireLabel', {
              defaultValue: 'Require the PIN to open SoulSync',
            })}
            htmlFor="security-require-pin"
            help={
              pinLocked
                ? t('settings.system.security.pin.requireHelpLocked', {
                    defaultValue: 'Set a PIN below first.',
                  })
                : t('settings.system.security.pin.requireHelp', {
                    defaultValue:
                      'A lock screen on every page load, checked against the admin PIN.',
                  })
            }
            more={t('settings.system.security.pin.requireMore', {
              defaultValue: 'Closing the tab asks again.',
            })}
          >
            <Switch
              id="security-require-pin"
              checked={pinOn}
              disabled={pinLocked}
              onChange={(event) => {
                const checked = event.target.checked;
                // no PIN yet (or one being changed): set it first
                if (checked && (setupShown || pinLocked)) return openSetup();
                set('require_pin_on_launch', checked);
                // this one saved straight away (handleSecurityPinToggle)
                void store.flush();
              }}
            />
          </Row>
          <div id="security-pin-setup" hidden={!setupShown}>
            <Row
              stack
              label={
                hasPin
                  ? t('settings.system.security.pin.newLabel', { defaultValue: 'New admin PIN' })
                  : t('settings.system.security.pin.label', { defaultValue: 'Admin PIN' })
              }
              htmlFor="security-new-pin"
              help={t('settings.system.security.pin.help', {
                defaultValue: '4 to 20 digits. Set it before you turn the lock on.',
              })}
            >
              <FieldLine wrap>
                <TextField
                  ref={pinInput}
                  type="password"
                  id="security-new-pin"
                  placeholder={t('settings.system.security.pin.placeholder', {
                    defaultValue: '4 to 20 digits',
                  })}
                  inputMode="numeric"
                  maxLength={20}
                  autoComplete="off"
                  value={pin.pin}
                  onChange={(event) => setPin({ ...pin, pin: event.target.value })}
                />
                <TextField
                  type="password"
                  id="security-confirm-pin"
                  aria-label={t('settings.system.security.pin.confirm', {
                    defaultValue: 'Confirm PIN',
                  })}
                  inputMode="numeric"
                  placeholder={t('settings.system.security.pin.confirm', {
                    defaultValue: 'Confirm PIN',
                  })}
                  maxLength={20}
                  autoComplete="off"
                  value={pin.confirm}
                  onChange={(event) => setPin({ ...pin, confirm: event.target.value })}
                />
                <Btn small kind="primary" id="security-save-pin-btn" onClick={() => void savePin()}>
                  {t('settings.system.security.pin.saveButton', { defaultValue: 'Save PIN' })}
                </Btn>
              </FieldLine>
            </Row>
          </div>
          <div className={s.cardPad} hidden={!pinMsg}>
            <Message id="security-pin-msg" msg={pinMsg} />
          </div>
        </Card>

        <Card
          title={t('settings.page.headings.signIn', { defaultValue: 'Sign-in' })}
          hint={t('settings.system.security.signIn.cardHint', {
            defaultValue:
              "Everyone signs in with their own account. It replaces the PIN and the profile picker. Set other people's passwords in People.",
          })}
        >
          <Row
            stack
            label={
              <>
                {t('settings.system.security.password.adminLabel', {
                  defaultValue: 'Admin password',
                })}{' '}
                <span id="security-login-password-status" hidden={!hasPassword}>
                  <Tag accent>
                    {t('settings.system.security.password.statusSet', { defaultValue: 'Set' })}
                  </Tag>
                </span>
              </>
            }
            htmlFor="security-login-password"
            help={
              hasPassword
                ? t('settings.system.security.password.helpSet', {
                    defaultValue: 'A password is set. Type a new one to change it.',
                  })
                : t('settings.system.security.password.helpUnset', {
                    defaultValue: 'At least 6 characters. Sign-in can be turned on once it is set.',
                  })
            }
          >
            <FieldLine wrap>
              <TextField
                type="password"
                id="security-login-password"
                placeholder={
                  hasPassword
                    ? t('settings.system.security.password.placeholderSet', {
                        defaultValue: 'New password',
                      })
                    : t('settings.system.security.password.placeholderUnset', {
                        defaultValue: 'Password, 6 or more',
                      })
                }
                maxLength={200}
                autoComplete="new-password"
                value={password.password}
                onChange={(event) => setPassword({ ...password, password: event.target.value })}
              />
              <TextField
                type="password"
                id="security-login-password-confirm"
                aria-label={t('settings.system.security.password.confirmAria', {
                  defaultValue: 'Confirm password',
                })}
                placeholder={
                  hasPassword
                    ? t('settings.system.security.password.confirmPlaceholderSet', {
                        defaultValue: 'Confirm new password',
                      })
                    : t('settings.system.security.password.confirmPlaceholder', {
                        defaultValue: 'Confirm password',
                      })
                }
                maxLength={200}
                autoComplete="new-password"
                value={password.confirm}
                onChange={(event) => setPassword({ ...password, confirm: event.target.value })}
              />
              <Btn small kind="primary" onClick={() => void savePassword()}>
                {t('settings.system.security.password.saveButton', {
                  defaultValue: 'Save password',
                })}
              </Btn>
            </FieldLine>
            <Message id="security-login-password-msg" msg={passwordMsg} />
          </Row>

          <Row
            stack
            label={
              <>
                {t('settings.system.security.recovery.label', {
                  defaultValue: 'Recovery question',
                })}{' '}
                <Tag>
                  {t('settings.system.security.recovery.recommended', {
                    defaultValue: 'Recommended',
                  })}
                </Tag>
              </>
            }
            htmlFor="security-recovery-question"
            help={t('settings.system.security.recovery.help', {
              defaultValue:
                'So you can reset a forgotten password by answering it on the sign-in screen.',
            })}
          >
            <div id="security-recovery-status" hidden={!admin?.has_recovery}>
              <FieldNote>
                {admin?.has_recovery
                  ? admin.recovery_question
                    ? t('settings.system.security.recovery.savedWithQuestion', {
                        question: admin.recovery_question,
                        defaultValue: 'Saved: “{{question}}”. Answer a new one below to change it.',
                      })
                    : t('settings.system.security.recovery.savedPlain', {
                        defaultValue: 'Saved. Answer a new one below to change it.',
                      })
                  : ''}
              </FieldNote>
            </div>
            <FieldLine wrap>
              <Select
                id="security-recovery-question"
                value={recovery.pick}
                onChange={(event) => setRecovery({ ...recovery, pick: event.target.value })}
              >
                <option value="">
                  {t('settings.system.security.recovery.pickPlaceholder', {
                    defaultValue: 'Pick a question',
                  })}
                </option>
                <option value={RECOVERY_QUESTIONS[0]}>
                  {t('settings.system.security.recovery.qFirstPet', {
                    defaultValue: 'What was the name of your first pet?',
                  })}
                </option>
                <option value={RECOVERY_QUESTIONS[1]}>
                  {t('settings.system.security.recovery.qBirthCity', {
                    defaultValue: 'What city were you born in?',
                  })}
                </option>
                <option value={RECOVERY_QUESTIONS[2]}>
                  {t('settings.system.security.recovery.qFirstConcert', {
                    defaultValue: 'What was your first concert?',
                  })}
                </option>
                <option value={RECOVERY_QUESTIONS[3]}>
                  {t('settings.system.security.recovery.qFavoriteAlbum', {
                    defaultValue: 'What is your all-time favorite album?',
                  })}
                </option>
                <option value={RECOVERY_QUESTIONS[4]}>
                  {t('settings.system.security.recovery.qFirstCar', {
                    defaultValue: 'What was the make of your first car?',
                  })}
                </option>
                <option value="__custom__">
                  {t('settings.system.security.recovery.ownQuestion', {
                    defaultValue: 'My own question…',
                  })}
                </option>
              </Select>
              <span className={s.grow} hidden={recovery.pick !== '__custom__'}>
                <TextField
                  full
                  id="security-recovery-custom"
                  aria-label={t('settings.system.security.recovery.customAria', {
                    defaultValue: 'Your own question',
                  })}
                  placeholder={t('settings.system.security.recovery.customPlaceholder', {
                    defaultValue: 'Type your own question',
                  })}
                  maxLength={120}
                  value={recovery.custom}
                  onChange={(event) => setRecovery({ ...recovery, custom: event.target.value })}
                />
              </span>
            </FieldLine>
            <FieldLine wrap>
              <TextField
                id="security-recovery-answer"
                aria-label={t('settings.system.security.recovery.answerAria', {
                  defaultValue: 'Answer',
                })}
                placeholder={
                  admin?.has_recovery
                    ? t('settings.system.security.recovery.answerPlaceholderSet', {
                        defaultValue: 'A new answer, to change it',
                      })
                    : t('settings.system.security.recovery.answerPlaceholder', {
                        defaultValue: 'Your answer',
                      })
                }
                maxLength={120}
                autoComplete="off"
                value={answer}
                onChange={(event) => setAnswer(event.target.value)}
              />
              <Btn small kind="primary" onClick={() => void saveRecovery()}>
                {t('settings.system.security.recovery.saveButton', {
                  defaultValue: 'Save recovery question',
                })}
              </Btn>
            </FieldLine>
            <Message id="security-recovery-msg" msg={recoveryMsg} />
          </Row>

          {/* the switch is locked until the admin has a password (anti-lockout,
              made visible instead of a refused save) */}
          <Row
            id="security-login-toggle-wrap"
            off={loginLocked}
            label={t('settings.system.security.signIn.requireLabel', {
              defaultValue: 'Require sign-in',
            })}
            htmlFor="security-require-login"
            help={
              <span id="security-require-login-help">
                {loginLocked
                  ? t('settings.system.security.signIn.requireHelpLocked', {
                      defaultValue:
                        'Set the admin password above first, then you can turn this on.',
                    })
                  : t('settings.system.security.signIn.requireHelp', {
                      defaultValue:
                        'A sign-in screen in place of the profile picker and the PIN. Best when SoulSync is reachable from the internet.',
                    })}
              </span>
            }
          >
            <Switch
              id="security-require-login"
              checked={loginOn}
              disabled={loginLocked}
              onChange={(event) => void toggleLogin(event.target.checked)}
            />
          </Row>

          <Row
            label={t('settings.system.security.session.label', {
              defaultValue: 'Stay signed in for',
            })}
            htmlFor="security-session-days"
            help={t('settings.system.security.session.help', {
              defaultValue:
                "Since the last visit. Closing the browser doesn't sign you out until then.",
            })}
            more={t('settings.system.security.session.more', {
              defaultValue:
                'Until the browser closes is how it used to be. Signing out, or signing out everywhere, still ends it at once.',
            })}
          >
            <Select
              id="security-session-days"
              value={String(loads && typeof sec.session_days === 'number' ? sec.session_days : 30)}
              onChange={(event) => set('session_days', parseInt(event.target.value, 10))}
            >
              {sessionDayChoices(sec.session_days).map((d) => (
                <option key={d} value={String(d)}>
                  {sessionDaysLabel(d)}
                </option>
              ))}
            </Select>
          </Row>

          <Row
            label={t('settings.system.security.signIn.shareAccountsLabel', {
              defaultValue: 'Share my connected accounts',
            })}
            htmlFor="security-share-connected-accounts"
            help={t('settings.system.security.signIn.shareAccountsHelp', {
              defaultValue:
                "Off: someone who hasn't connected their own Spotify or Tidal is asked to, and never sees your playlists.",
            })}
            more={t('settings.system.security.signIn.shareAccountsMore', {
              defaultValue:
                "On: everyone can browse and import the playlists of the accounts connected to this server (Spotify, Tidal, Deezer, Qobuz, YouTube Music), liked songs included. Songs nobody here owns play for them from this server's Qobuz, Tidal or Deezer login. Playlists already imported keep syncing either way.",
            })}
          >
            <Switch
              id="security-share-connected-accounts"
              checked={on('share_connected_accounts')}
              onChange={(event) => set('share_connected_accounts', event.target.checked)}
            />
          </Row>
          <Row
            label={t('settings.system.security.plex.label', { defaultValue: 'Sign in with Plex' })}
            htmlFor="security-plex-signin"
            help={t('settings.system.security.plex.help', {
              defaultValue:
                'Adds a Sign in with Plex button. Anyone with access to your Plex server signs in with their Plex account.',
            })}
            more={t('settings.system.security.plex.more', {
              defaultValue:
                "SoulSync never sees their password, and their playlists sync to their own Plex account. The server's owner signs in as the admin. New Plex profiles start as the template below. Needs Plex as a media server and internet access to plex.tv.",
            })}
          >
            <Switch
              id="security-plex-signin"
              checked={plex}
              onChange={(event) => set('plex_signin', event.target.checked)}
            />
          </Row>
          <Row
            sub
            off={!plex}
            label={t('settings.system.security.plex.autoCreateLabel', {
              defaultValue: 'Let new Plex users sign up',
            })}
            htmlFor="security-plex-signin-auto-create"
            help={t('settings.system.security.plex.autoCreateHelp', {
              defaultValue: 'Off: only people who already have a Plex profile here can sign in.',
            })}
          >
            <Switch
              id="security-plex-signin-auto-create"
              checked={loads ? sec.plex_signin_auto_create !== false : true}
              onChange={(event) => set('plex_signin_auto_create', event.target.checked)}
            />
          </Row>

          <Row
            label={t('settings.system.security.oidc.label', { defaultValue: 'Sign in with OIDC' })}
            htmlFor="security-oidc-signin"
            help={t('settings.system.security.oidc.help', {
              defaultValue:
                'A sign-in button for your own identity provider: Pocket ID, Authentik, Authelia, Keycloak or any other OpenID Connect provider.',
            })}
            more={t('settings.system.security.oidc.more', {
              defaultValue:
                "SoulSync never sees passwords. Accounts are matched by the provider's account id, never by email, and nobody becomes an admin from a provider claim unless you turn on Admins by group: to sign in as the admin, save these settings, then connect your own account below. New OIDC profiles start as the template below.",
            })}
          >
            <Switch
              id="security-oidc-signin"
              checked={oidc}
              onChange={(event) => set('oidc_signin', event.target.checked)}
            />
          </Row>
          {/* the provider's settings, shown while the switch is on; hidden
              fields keep their values and still save */}
          <div id="security-oidc-provider" hidden={loads > 0 && !oidc}>
            <Row
              sub
              stack
              label={t('settings.system.security.oidc.callbackLabel', {
                defaultValue: 'Callback URL',
              })}
              help={t('settings.system.security.oidc.callbackHelp', {
                defaultValue: 'Create a client at your provider with this address.',
              })}
            >
              <CopyValue id="security-oidc-callback-url" value={callback.url} />
              <div id="security-oidc-callback-warn" role="status" hidden={!callback.warn}>
                <Note>
                  {t('settings.system.security.oidc.callbackWarn', {
                    defaultValue:
                      "SoulSync sees this connection as plain http, so that's the callback it sends your provider. Turn on Behind a reverse proxy below and restart, have your proxy send X-Forwarded-Proto, or set the callback URL override to your https address.",
                  })}
                </Note>
              </div>
            </Row>
            <Row
              sub
              field
              label={t('settings.system.security.oidc.issuerLabel', { defaultValue: 'Issuer URL' })}
              htmlFor="security-oidc-issuer"
            >
              <TextField
                wide
                mono
                id="security-oidc-issuer"
                placeholder="https://id.example.com"
                autoComplete="off"
                {...issuer}
              />
            </Row>
            <Row
              sub
              field
              label={t('settings.system.security.oidc.clientIdLabel', {
                defaultValue: 'Client ID',
              })}
              htmlFor="security-oidc-client-id"
            >
              <TextField wide mono id="security-oidc-client-id" autoComplete="off" {...clientId} />
            </Row>
            <Row
              sub
              label={t('settings.system.security.oidc.publicClientLabel', {
                defaultValue: 'No client secret',
              })}
              htmlFor="security-oidc-public-client"
              help={t('settings.system.security.oidc.publicClientHelp', {
                defaultValue:
                  'For a public client at your provider. SoulSync then relies on PKCE alone, so it only works with a provider that supports S256.',
              })}
            >
              <Switch
                id="security-oidc-public-client"
                checked={oidcPublic}
                onChange={(event) => set('oidc_public_client', event.target.checked)}
              />
            </Row>
            <Row
              sub
              field
              off={oidcPublic}
              label={t('settings.system.security.oidc.clientSecretLabel', {
                defaultValue: 'Client secret',
              })}
              htmlFor="security-oidc-client-secret"
            >
              <SecretField
                wide
                id="security-oidc-client-secret"
                autoComplete="new-password"
                value={loads ? text(sec.oidc_client_secret) : ''}
                onChange={(v) => set('oidc_client_secret', v)}
              />
            </Row>
            <Row
              sub
              field
              label={t('settings.system.security.oidc.buttonLabelLabel', {
                defaultValue: 'Button label',
              })}
              htmlFor="security-oidc-button-label"
              help={t('settings.system.security.oidc.buttonLabelHelp', {
                defaultValue: 'What the sign-in button says.',
              })}
            >
              <TextField
                wide
                id="security-oidc-button-label"
                placeholder={t('settings.system.security.oidc.buttonLabelPlaceholder', {
                  defaultValue: 'Sign in with OIDC',
                })}
                autoComplete="off"
                maxLength={40}
                {...buttonLabel}
              />
            </Row>
            <Row
              sub
              label={t('settings.system.security.oidc.autoCreateLabel', {
                defaultValue: 'Let new OIDC users sign up',
              })}
              htmlFor="security-oidc-signin-auto-create"
              help={t('settings.system.security.oidc.autoCreateHelp', {
                defaultValue: 'Off: only accounts already connected to a profile can sign in.',
              })}
            >
              <Switch
                id="security-oidc-signin-auto-create"
                checked={loads ? sec.oidc_signin_auto_create !== false : true}
                onChange={(event) => set('oidc_signin_auto_create', event.target.checked)}
              />
            </Row>
            <More
              count={8}
              names={t('settings.system.security.oidc.moreNames', {
                defaultValue:
                  'icon, required group, groups claim, scopes, callback override, admin groups, sign-out',
              })}
            >
              <Row
                sub
                field
                label={t('settings.system.security.oidc.iconUrlLabel', {
                  defaultValue: 'Icon URL',
                })}
                htmlFor="security-oidc-icon-url"
                help={t('settings.system.security.oidc.iconUrlHelp', {
                  defaultValue:
                    "Your provider's logo on the sign-in card in My Account, https only. Empty shows a plain key.",
                })}
              >
                <TextField
                  wide
                  mono
                  id="security-oidc-icon-url"
                  placeholder="https://..."
                  autoComplete="off"
                  {...iconUrl}
                />
              </Row>
              <Row
                sub
                field
                label={t('settings.system.security.oidc.requiredGroupLabel', {
                  defaultValue: 'Required group',
                })}
                htmlFor="security-oidc-required-group"
                help={t('settings.system.security.oidc.requiredGroupHelp', {
                  defaultValue:
                    "Only accounts in one of these groups get in (separate several with commas, case doesn't matter). Empty lets every account at the provider sign in.",
                })}
              >
                <TextField
                  wide
                  mono
                  id="security-oidc-required-group"
                  autoComplete="off"
                  {...group}
                />
              </Row>
              <Row
                sub
                field
                label={t('settings.system.security.oidc.groupsClaimLabel', {
                  defaultValue: 'Groups claim',
                })}
                htmlFor="security-oidc-groups-claim"
              >
                <TextField
                  wide
                  mono
                  id="security-oidc-groups-claim"
                  placeholder="groups"
                  autoComplete="off"
                  {...claim}
                />
              </Row>
              <Row
                sub
                field
                label={t('settings.system.security.oidc.scopesLabel', { defaultValue: 'Scopes' })}
                htmlFor="security-oidc-scopes"
                help={t('settings.system.security.oidc.scopesHelp', {
                  defaultValue:
                    'Add the scope your provider needs to send groups, if you set a required group.',
                })}
                more={
                  <>
                    {t('settings.system.security.oidc.scopesMoreLead', {
                      defaultValue: 'Pocket ID: ',
                    })}
                    <code>groups</code>
                    {t('settings.system.security.oidc.scopesMoreMid', { defaultValue: '. Add ' })}
                    <code>offline_access</code>
                    {t('settings.system.security.oidc.scopesMoreTail', {
                      defaultValue:
                        ' on Authentik or Authelia so signing someone out there signs them out here too.',
                    })}
                  </>
                }
              >
                <TextField
                  wide
                  mono
                  id="security-oidc-scopes"
                  placeholder="openid profile email"
                  autoComplete="off"
                  {...scopes}
                />
              </Row>
              <Row
                sub
                field
                label={t('settings.system.security.oidc.callbackOverrideLabel', {
                  defaultValue: 'Callback URL override',
                })}
                htmlFor="security-oidc-redirect-uri"
                help={t('settings.system.security.oidc.callbackOverrideHelp', {
                  defaultValue:
                    "Only if your reverse proxy doesn't pass the public address through.",
                })}
              >
                <TextField
                  wide
                  mono
                  id="security-oidc-redirect-uri"
                  autoComplete="off"
                  {...redirect}
                />
              </Row>
              <Row
                sub
                label={t('settings.system.security.oidc.adminGroupsToggleLabel', {
                  defaultValue: 'Admins by group',
                })}
                htmlFor="security-oidc-admin-groups-enabled"
                help={t('settings.system.security.oidc.adminGroupsToggleHelp', {
                  defaultValue:
                    'Off: nobody becomes an admin from the provider. On: someone in an admin group is made an admin when they sign in.',
                })}
                more={t('settings.system.security.oidc.adminGroupsToggleMore', {
                  defaultValue:
                    "Checked at every sign-in, so someone added to the group later becomes an admin the next time they sign in. Whoever manages the group at your provider can make admins here. Leaving the group doesn't remove admin: do that in People.",
                })}
              >
                <Switch
                  id="security-oidc-admin-groups-enabled"
                  checked={oidcAdminByGroup}
                  onChange={(event) => set('oidc_admin_groups_enabled', event.target.checked)}
                />
              </Row>
              <Row
                sub
                field
                off={!oidcAdminByGroup}
                label={t('settings.system.security.oidc.adminGroupsLabel', {
                  defaultValue: 'Admin groups',
                })}
                htmlFor="security-oidc-admin-groups"
                help={t('settings.system.security.oidc.adminGroupsHelp', {
                  defaultValue: 'Comma separated, exactly as the groups claim says them.',
                })}
              >
                <TextField
                  wide
                  mono
                  id="security-oidc-admin-groups"
                  autoComplete="off"
                  disabled={!oidcAdminByGroup}
                  {...oidcAdminGroups}
                />
              </Row>
              <Row
                sub
                label={t('settings.system.security.oidc.logoutAtProviderLabel', {
                  defaultValue: 'Sign out at the provider too',
                })}
                htmlFor="security-oidc-logout-at-provider"
                help={t('settings.system.security.oidc.logoutAtProviderHelp', {
                  defaultValue:
                    "Signing out of SoulSync also ends your session at the provider, so the sign-in button doesn't let you straight back in.",
                })}
              >
                <Switch
                  id="security-oidc-logout-at-provider"
                  checked={loads ? sec.oidc_logout_at_provider !== false : true}
                  onChange={(event) => set('oidc_logout_at_provider', event.target.checked)}
                />
              </Row>
              <Row
                sub
                stack
                label={t('settings.system.security.oidc.logoutReturnLabel', {
                  defaultValue: 'Sign-out return address',
                })}
                help={t('settings.system.security.oidc.logoutReturnHelp', {
                  defaultValue:
                    'Some providers want this registered as a post-logout redirect URI.',
                })}
              >
                <CopyValue id="security-oidc-logout-return" value={signOutReturn} />
              </Row>
            </More>
            {/* the admin's own connection: the shell draws it (oidc-signin.ts) */}
            <Row
              sub
              stack
              label={t('settings.system.security.oidc.adminAccountLabel', {
                defaultValue: 'Your admin account',
              })}
              help={t('settings.system.security.oidc.adminAccountHelp', {
                defaultValue: 'Connect it to sign in as the admin with OIDC.',
              })}
            >
              <div
                className="security-oidc-admin"
                id="security-oidc-admin"
                dangerouslySetInnerHTML={connectBox}
              />
            </Row>
            {/* sign in with OIDC only (#1839; oidc-only.ts draws the status) */}
            <Row
              sub
              id="security-oidc-only-wrap"
              label={t('settings.system.security.oidc.onlyLabel', { defaultValue: 'OIDC only' })}
              htmlFor="security-oidc-only"
              help={t('settings.system.security.oidc.onlyHelp', {
                defaultValue:
                  'Turns off every other way to sign in. Needs sign-in on, and you signed in with OIDC yourself.',
              })}
              more={
                <>
                  {t('settings.system.security.oidc.onlyMoreLead', {
                    defaultValue:
                      'Password sign-in, the recovery question, Sign in with Plex and switching profiles with a password stop working, and anyone signed in some other way is signed out. Invites send people to your provider instead of asking for a password. Every profile needs an OIDC connection first. Passwords are kept and work again if you turn this off. If the provider is ever down, set ',
                  })}
                  <code>SOULSYNC_OIDC_ONLY_OVERRIDE=off</code>
                  {t('settings.system.security.oidc.onlyMoreTail', {
                    defaultValue:
                      ' on the container and restart, then sign in with the admin password.',
                  })}
                </>
              }
            >
              <Switch
                id="security-oidc-only"
                checked={oidcOnly}
                onChange={(event) => set('oidc_only', event.target.checked)}
              />
            </Row>
            <div
              className={`setting-help-text ${s.oidcStatus}`}
              id="security-oidc-only-status"
              hidden
              dangerouslySetInnerHTML={EMPTY_BOX}
            />
          </div>

          <Row
            field
            id="security-signup-template"
            label={t('settings.system.security.signIn.signupTemplateLabel', {
              defaultValue: 'New people start as',
            })}
            help={t('settings.system.security.signIn.signupTemplateHelp', {
              defaultValue:
                'Everyone who signs in with Plex or OIDC for the first time follows this template: the sides, pages and downloads they get, and any request limit.',
            })}
          >
            <Value>
              {signupTemplate ??
                t('settings.system.security.signIn.signupTemplateFallback', {
                  defaultValue: 'A template',
                })}
            </Value>
            <Btn
              small
              id="security-signup-template-open"
              onClick={() => openPeopleSettings('templates')}
            >
              {t('settings.system.security.signIn.changeInPeople', {
                defaultValue: 'Change in People',
              })}
            </Btn>
          </Row>
        </Card>

        <Card
          title={t('settings.system.security.proxy.cardTitle', { defaultValue: 'Reverse proxy' })}
          hint={
            <>
              {t('settings.system.security.proxy.cardHintLead', {
                defaultValue:
                  'Only for SoulSync on the internet behind nginx, Caddy or Traefik. See ',
              })}
              <code>Support/REVERSE-PROXY.md</code>
              {t('settings.system.security.proxy.cardHintTail', { defaultValue: '.' })}
            </>
          }
        >
          <Row
            label={
              <>
                {t('settings.system.security.proxy.behindLabel', {
                  defaultValue: 'Behind a reverse proxy',
                })}{' '}
                <Tag>
                  {t('settings.system.security.proxy.restartTag', { defaultValue: 'Restart' })}
                </Tag>
              </>
            }
            htmlFor="security-trust-proxy"
            help={t('settings.system.security.proxy.behindHelp', {
              defaultValue:
                "Trusts the proxy's X-Forwarded headers, makes the session cookie HTTPS only and adds security headers. Takes effect after a restart.",
            })}
            more={t('settings.system.security.proxy.behindMore', {
              defaultValue:
                'Leave it off for direct or home network access over http://: it would break plain-HTTP sign-in.',
            })}
          >
            <Switch
              id="security-trust-proxy"
              checked={proxy}
              onChange={(event) => set('trust_reverse_proxy', event.target.checked)}
            />
          </Row>
          <Row
            sub
            field
            label={t('settings.system.security.proxy.userHeaderLabel', {
              defaultValue: 'Auth proxy user header',
            })}
            htmlFor="security-auth-proxy-header"
            help={t('settings.system.security.proxy.userHeaderHelp', {
              defaultValue:
                'If an auth proxy (Authelia, Authentik, oauth2-proxy) signs people in in front of SoulSync, the header it sets. SoulSync trusts it from the addresses below. Empty is off.',
            })}
            more={t('settings.system.security.proxy.userHeaderMore', {
              defaultValue:
                'Only set this behind a proxy that strips any copy of the header a client sends, or anyone could sign in as anyone.',
            })}
          >
            <TextField
              wide
              mono
              id="security-auth-proxy-header"
              placeholder="Remote-User"
              autoComplete="off"
              {...authHeader}
            />
          </Row>
          <Row
            sub
            stack
            label={t('settings.system.security.proxy.trustedLabel', {
              defaultValue: 'Trusted proxy addresses',
            })}
            htmlFor="security-auth-proxy-trusted"
            help={t('settings.system.security.proxy.trustedHelp', {
              defaultValue:
                "Your proxy's IP or range, one per line or comma separated. Empty means the header is ignored.",
            })}
            more={t('settings.system.security.proxy.trustedMore', {
              defaultValue:
                'The header only counts on requests that really come from one of these, never from a forwarded address.',
            })}
            error={
              authHeader.value && !proxyTrusted.value ? (
                <span id="security-auth-proxy-untrusted">
                  {t('settings.system.security.proxy.untrustedError', {
                    defaultValue:
                      "The header is being ignored until you add your proxy's address here, so people get the PIN screen instead.",
                  })}
                </span>
              ) : null
            }
          >
            <TextArea
              mono
              id="security-auth-proxy-trusted"
              rows={2}
              invalid={!!authHeader.value && !proxyTrusted.value}
              placeholder={'172.18.0.2\n172.18.0.0/16'}
              value={proxyTrusted.value}
              onChange={proxyTrusted.onChange}
            />
          </Row>
          <div id="security-auth-proxy-profiles" hidden={!authHeader.value}>
            <Note>
              {t('settings.system.security.proxy.note', {
                defaultValue:
                  'The proxy signs people straight in once their proxy username is linked to a profile. Link one in People, or people link their own: after they sign in once, SoulSync asks for their password or PIN.',
              })}
            </Note>
            <Row
              sub
              label={t('settings.system.security.proxy.autoCreateLabel', {
                defaultValue: 'Make profiles for new proxy users',
              })}
              htmlFor="security-auth-proxy-auto-create"
              help={t('settings.system.security.proxy.autoCreateHelp', {
                defaultValue:
                  "Off: someone the proxy lets in who isn't linked yet signs in like anyone else. On: they get a new profile on the sign-up template.",
              })}
            >
              <Switch
                id="security-auth-proxy-auto-create"
                checked={on('auth_proxy_auto_create')}
                onChange={(event) => set('auth_proxy_auto_create', event.target.checked)}
              />
            </Row>
            <Row
              sub
              field
              label={t('settings.system.security.proxy.groupsHeaderLabel', {
                defaultValue: 'Groups header',
              })}
              htmlFor="security-auth-proxy-groups-header"
              help={t('settings.system.security.proxy.groupsHeaderHelp', {
                defaultValue:
                  "The header your proxy puts the person's groups in, comma separated. Only read for new profiles.",
              })}
            >
              <TextField
                wide
                mono
                id="security-auth-proxy-groups-header"
                placeholder="Remote-Groups"
                autoComplete="off"
                {...proxyGroups}
              />
            </Row>
            <Row
              sub
              stack
              label={t('settings.system.security.proxy.templatesByGroupLabel', {
                defaultValue: 'Templates by group',
              })}
              help={t('settings.system.security.proxy.templatesByGroupHelp', {
                defaultValue:
                  'A new profile starts on the first template whose group the person is in. Anyone else gets the sign-up template.',
              })}
            >
              <GroupTemplates
                rows={groupRows(sec.auth_proxy_group_templates)}
                templates={templates}
                onChange={(rows) => set('auth_proxy_group_templates', rows)}
              />
            </Row>
            <Row
              sub
              field
              label={t('settings.system.security.proxy.adminGroupsLabel', {
                defaultValue: 'Admin groups',
              })}
              htmlFor="security-auth-proxy-admin-groups"
              help={t('settings.system.security.proxy.adminGroupsHelp', {
                defaultValue:
                  "Empty: nobody becomes an admin from a group. Someone in one of these gets an admin profile when it's made.",
              })}
              more={t('settings.system.security.proxy.adminGroupsMore', {
                defaultValue:
                  'A profile is never changed by a later header. To make someone an admin later, or take it away, use People.',
              })}
            >
              <TextField
                wide
                mono
                id="security-auth-proxy-admin-groups"
                autoComplete="off"
                {...proxyAdminGroups}
              />
            </Row>
            <Row
              sub
              field
              label={t('settings.system.security.proxy.logoutLabel', {
                defaultValue: 'Sign-out address',
              })}
              htmlFor="security-auth-proxy-logout-url"
              help={t('settings.system.security.proxy.logoutHelp', {
                defaultValue:
                  "Your proxy's sign-out page. Without it, signing out of SoulSync signs you straight back in through the proxy.",
              })}
            >
              <TextField
                wide
                mono
                id="security-auth-proxy-logout-url"
                placeholder="https://auth.example.com/logout"
                autoComplete="off"
                {...proxyLogout}
              />
            </Row>
          </div>
          <Row
            stack
            label={t('settings.system.security.origins.label', {
              defaultValue: 'Allowed WebSocket origins',
            })}
            htmlFor="security-cors-origins"
            help={t('settings.system.security.origins.help', {
              defaultValue:
                'Addresses allowed to open live-update connections, one per line or comma-separated. Empty is same-origin only, the safe default.',
            })}
            more={
              <>
                {t('settings.system.security.origins.moreLead', {
                  defaultValue:
                    'A full address with no trailing slash. Add your public domain if live updates fail behind a proxy. ',
                })}
                <code>*</code>
                {t('settings.system.security.origins.moreTail', {
                  defaultValue: ' on its own line allows any origin, which is not safe.',
                })}
              </>
            }
            error={
              corsBad.length
                ? t('settings.system.security.origins.errorMalformed', {
                    count: corsBad.length,
                    origin: corsBad[0],
                    defaultValue_one:
                      '"{{origin}}" is not a full address like https://soulsync.example.com, so it is ignored.',
                    defaultValue_other:
                      '{{count}} entries are not a full address like https://soulsync.example.com, so they are ignored.',
                  })
                : null
            }
          >
            <TextArea
              mono
              id="security-cors-origins"
              rows={3}
              invalid={corsBad.length > 0}
              placeholder={'https://soulsync.example.com\nhttp://192.168.1.5:8888'}
              value={loads ? cors.value : ''}
              onChange={(event) => cors.onChange(event.target.value)}
            />
          </Row>
        </Card>

        <Card
          title={t('settings.system.security.stepUp.cardTitle', {
            defaultValue: "Confirm it's you",
          })}
          hint={t('settings.system.security.stepUp.cardHint', {
            defaultValue:
              'Before API keys, invites, backup downloads and restores, deleting a profile or changing these settings, SoulSync asks for your password or PIN again (or a fresh OIDC sign-in).',
          })}
        >
          <Row
            label={t('settings.system.security.stepUp.label', {
              defaultValue: 'One confirm lasts',
            })}
            htmlFor="security-step-up-minutes"
            help={t('settings.system.security.stepUp.help', {
              defaultValue: 'After this, the next big change asks again.',
            })}
          >
            <Select
              id="security-step-up-minutes"
              value={String(
                loads && typeof sec.step_up_minutes === 'number' ? sec.step_up_minutes : 15,
              )}
              onChange={(event) => set('step_up_minutes', parseInt(event.target.value, 10))}
            >
              {STEP_UP_CHOICES.map((m) => (
                <option key={m} value={String(m)}>
                  {t('settings.system.security.stepUp.minutes', {
                    count: m,
                    defaultValue: '{{count}} minutes',
                  })}
                </option>
              ))}
            </Select>
          </Row>
        </Card>

        {/* this server's own identity (PAIRING_SPEC.md 1) */}
        <ServerFingerprint />
      </div>
    </>
  );
}
