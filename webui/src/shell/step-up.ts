/**
 * confirm it's you (core/security/step_up.py). the big actions (api keys,
 * backups, deleting a profile, security settings, invites) answer 403
 * reauth_required until this browser proves it with the password, pin or a
 * fresh oidc sign-in. this wraps window.fetch: such an answer opens a small
 * modal, and once it's confirmed the same call goes again. cancelling hands
 * the caller the 403, so its own error path runs.
 *
 * a download is a page navigation, which fetch never sees: those call
 * window.SoulSyncStepUp.ensure() first.
 */

import { t as i18nT } from '@/i18n';

const ERROR = 'reauth_required';
const UNAVAILABLE = 'reauth_unavailable';
const POLL_MS = 1500;
const POLL_CAP_MS = 4 * 60 * 1000;

type Method = 'password' | 'pin' | 'oidc';

interface ReauthBody {
  error?: string;
  message?: string;
  reauth?: { methods?: Method[]; minutes?: number };
}

interface Shell {
  showToast?: (message: string, type?: string) => void;
  SoulSyncURL?: { resolve: (path: string) => string };
  SoulSyncStepUp?: { ensure: () => Promise<boolean>; ask: (methods: Method[]) => Promise<boolean> };
}
const shell = () => window as unknown as Shell;
const url = (path: string) => shell().SoulSyncURL?.resolve(path) ?? path;

let open: Promise<boolean> | null = null;

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props: Partial<HTMLElementTagNameMap[K]> = {},
  ...kids: (Node | string)[]
): HTMLElementTagNameMap[K] {
  const node = Object.assign(document.createElement(tag), props);
  for (const kid of kids) node.append(kid);
  return node;
}

/** what the modal says for each method */
export function promptFor(methods: Method[]): { label: string; secret: Method | null } {
  if (methods.includes('password'))
    return {
      label: i18nT('shellWindows.auth.stepUp.password', { defaultValue: 'Password' }),
      secret: 'password',
    };
  if (methods.includes('pin'))
    return { label: i18nT('shellWindows.auth.stepUp.pin', { defaultValue: 'PIN' }), secret: 'pin' };
  return { label: '', secret: null };
}

/** the modal. resolves true once the server says this browser is fresh */
export function ask(methods: Method[], rawFetch: typeof fetch = window.fetch): Promise<boolean> {
  // one modal for every refusal that lands while it's up
  if (open && document.getElementById('step-up-overlay')) return open;
  open = new Promise<boolean>((resolve) => {
    const { label, secret } = promptFor(methods);
    const overlay = el('div', { className: 'modal-overlay', id: 'step-up-overlay' });
    const input = el('input', {
      className: 'launch-pin-input',
      id: 'step-up-secret',
      type: 'password',
      placeholder: label,
      autocomplete: secret === 'password' ? 'current-password' : 'off',
    });
    if (secret === 'pin') input.inputMode = 'numeric';
    const error = el('p', { className: 'launch-pin-error', id: 'step-up-error', hidden: true });
    const confirm = el('button', {
      className: 'modal-button modal-button--primary',
      type: 'button',
      textContent: i18nT('shellWindows.auth.stepUp.confirm', { defaultValue: 'Confirm' }),
    });
    const cancel = el('button', {
      className: 'modal-button modal-button--secondary',
      type: 'button',
      textContent: i18nT('shellWindows.auth.stepUp.cancel', { defaultValue: 'Cancel' }),
    });
    const oidc = el('button', {
      className: 'modal-button modal-button--secondary',
      type: 'button',
      id: 'step-up-oidc',
      textContent: i18nT('shellWindows.auth.stepUp.oidcAgain', {
        defaultValue: 'Sign in again with OIDC',
      }),
    });
    const content = el(
      'div',
      { className: 'confirm-modal-content' },
      el('p', {
        textContent: secret
          ? i18nT('shellWindows.auth.stepUp.enterSecret', {
              defaultValue: 'Enter your {{method}} to do this. It counts for a few minutes.',
              method: secret === 'pin' ? label : label.toLowerCase(),
            })
          : i18nT('shellWindows.auth.stepUp.enterProvider', {
              defaultValue:
                'Sign in again with your provider to do this. It counts for a few minutes.',
            }),
      }),
    );
    if (secret) content.append(input);
    if (methods.includes('oidc')) content.append(oidc);
    content.append(error);
    const box = el(
      'div',
      { className: 'confirm-modal', role: 'dialog' },
      el(
        'div',
        { className: 'confirm-modal-header' },
        el('h2', {
          textContent: i18nT('shellWindows.auth.stepUp.title', {
            defaultValue: "Confirm it's you",
          }),
        }),
      ),
      content,
      el('div', { className: 'confirm-modal-actions' }, cancel, ...(secret ? [confirm] : [])),
    );
    box.setAttribute('aria-modal', 'true');
    overlay.append(box);
    document.body.append(overlay);
    let poll: ReturnType<typeof setInterval> | null = null;
    let popup: Window | null = null;

    const done = (ok: boolean) => {
      if (poll) clearInterval(poll);
      try {
        popup?.close();
      } catch {
        /* another origin's window: leave it */
      }
      overlay.remove();
      document.removeEventListener('keydown', onKey);
      open = null;
      resolve(ok);
    };
    const say = (words: string) => {
      error.textContent = words;
      error.hidden = !words;
      error.style.display = words ? 'block' : 'none';
    };
    const submit = async () => {
      if (!secret || !input.value) return;
      confirm.disabled = true;
      try {
        const resp = await rawFetch(url('/api/auth/reauth'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
          body: JSON.stringify({ [secret]: input.value }),
        });
        const body = (await resp.json().catch(() => ({}))) as { success?: boolean; error?: string };
        if (resp.ok && body.success) return done(true);
        input.value = '';
        say(
          resp.status === 429
            ? i18nT('shellWindows.auth.stepUp.tooMany', {
                defaultValue: 'Too many tries. Wait a moment.',
              })
            : (body.error ??
                i18nT('shellWindows.auth.stepUp.wrong', { defaultValue: "That isn't right." })),
        );
      } catch {
        say(
          i18nT('shellWindows.auth.stepUp.unreachable', {
            defaultValue: "Couldn't reach the server. Try again.",
          }),
        );
      } finally {
        confirm.disabled = false;
      }
    };
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') done(false);
      if (event.key === 'Enter' && document.activeElement === input) void submit();
    };
    confirm.addEventListener('click', () => void submit());
    cancel.addEventListener('click', () => done(false));
    oidc.addEventListener('click', () => {
      popup = window.open(
        url('/api/auth/oidc/reauth/start'),
        'soulsync-reauth',
        'width=520,height=680',
      );
      const started = Date.now();
      if (poll) clearInterval(poll);
      poll = setInterval(async () => {
        if (Date.now() - started > POLL_CAP_MS) {
          if (poll) clearInterval(poll);
          say(
            i18nT('shellWindows.auth.stepUp.tooLong', {
              defaultValue: 'That took too long. Try again.',
            }),
          );
          return;
        }
        try {
          const resp = await rawFetch(url('/api/auth/reauth'), {
            headers: { Accept: 'application/json' },
          });
          const body = (await resp.json().catch(() => ({}))) as { fresh?: boolean };
          if (body.fresh) done(true);
        } catch {
          /* the next poll tries again */
        }
      }, POLL_MS);
    });
    document.addEventListener('keydown', onKey);
    requestAnimationFrame(() => (secret ? input : oidc).focus());
  });
  return open;
}

/** true once this browser may do a step-up action (asks when it has to) */
export async function ensure(rawFetch: typeof fetch = window.fetch): Promise<boolean> {
  try {
    const resp = await rawFetch(url('/api/auth/reauth'), {
      headers: { Accept: 'application/json' },
    });
    const body = (await resp.json().catch(() => ({}))) as {
      fresh?: boolean;
      methods?: Method[];
      needed?: boolean;
    };
    if (body.fresh) return true;
    if (!body.methods?.length) {
      shell().showToast?.(
        i18nT('shellWindows.auth.stepUp.blocked', {
          defaultValue: "You can't confirm it's you right now, so this is blocked.",
        }),
        'error',
      );
      return false;
    }
    return await ask(body.methods, rawFetch);
  } catch {
    return false;
  }
}

/** the body of a step-up refusal, or null for any other answer */
export async function reauthBody(resp: Response): Promise<ReauthBody | null> {
  if (resp.status !== 403) return null;
  try {
    const body = (await resp.clone().json()) as ReauthBody;
    return body && (body.error === ERROR || body.error === UNAVAILABLE) ? body : null;
  } catch {
    return null;
  }
}

/** wrap fetch: a step-up refusal asks, then sends the same call again */
export function installStepUp(): void {
  const w = window as unknown as Window & { __soulsyncStepUp?: boolean };
  if (w.__soulsyncStepUp || typeof window.fetch !== 'function') return;
  w.__soulsyncStepUp = true;
  const inner = window.fetch.bind(window);
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit) => {
    // a Request's body is read once: keep a copy for the second try
    const again = input instanceof Request ? input.clone() : input;
    const resp = await inner(input, init);
    const body = await reauthBody(resp);
    if (!body) return resp;
    if (body.error === UNAVAILABLE) {
      shell().showToast?.(
        body.message ??
          i18nT('shellWindows.auth.stepUp.blockedShort', {
            defaultValue: "You can't confirm it's you right now.",
          }),
        'error',
      );
      return resp;
    }
    const ok = await ask(body.reauth?.methods ?? [], inner);
    return ok ? inner(again, init) : resp;
  };
  shell().SoulSyncStepUp = { ensure: () => ensure(inner), ask: (m) => ask(m, inner) };
}
