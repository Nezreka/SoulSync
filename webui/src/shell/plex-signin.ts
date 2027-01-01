/**
 * "sign in with plex" on the login screen. the button only shows when the
 * admin turned it on. a click opens plex's own sign-in page in a popup
 * (soulsync never sees the password), then polls until plex says yes and
 * the server has signed this browser in, and reloads into the app.
 *
 * the popup is opened straight from the click, before any request, so a
 * popup blocker doesn't eat it; its address is filled in once the pin is
 * ready.
 */

import { t as i18nT } from '@/i18n';

const WRAP_ID = 'login-plex';
const BUTTON_ID = 'login-plex-button';
const ERROR_ID = 'login-error';
const POLL_MS = 1500;
const GIVE_UP_MS = 4 * 60_000;

function showError(message: string): void {
  const el = document.getElementById(ERROR_ID);
  if (!el) return;
  el.textContent = message;
  el.style.display = message ? 'block' : 'none';
}

/**
 * the popup was blocked. a second window.open now would be too (it isn't
 * in the click anymore), so offer a real link: a click on it always works
 */
function showOpenLink(url: string): void {
  const el = document.getElementById(ERROR_ID);
  if (!el) return;
  el.textContent = i18nT('shellWindows.auth.plex.blockedWindow', {
    defaultValue: 'Your browser blocked the Plex window. ',
  });
  const a = document.createElement('a');
  a.href = url;
  a.target = '_blank';
  a.rel = 'noopener';
  a.textContent = i18nT('shellWindows.auth.plex.openSignIn', {
    defaultValue: 'Open Plex sign-in',
  });
  el.appendChild(a);
  el.style.display = 'block';
}

async function post(
  url: string,
  json?: Record<string, unknown>,
): Promise<{ ok: boolean; body: Record<string, unknown> }> {
  const resp = await fetch(url, {
    method: 'POST',
    headers: json
      ? { Accept: 'application/json', 'Content-Type': 'application/json' }
      : { Accept: 'application/json' },
    body: json ? JSON.stringify(json) : undefined,
  });
  let body: Record<string, unknown> = {};
  try {
    body = (await resp.json()) as Record<string, unknown>;
  } catch {
    // keep the empty body; the status says enough
  }
  return { ok: resp.ok, body };
}

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

/** the server's error message, or the fallback when it sent none */
function errorText(body: Record<string, unknown> | undefined, fallback: string): string {
  return typeof body?.error === 'string' && body.error ? body.error : fallback;
}

/** a user of the signed-in account's plex home, as the server lists them */
export interface PlexHomeUser {
  id: string;
  title: string;
  thumb: string;
  protected: boolean;
}

const PICKER_ID = 'login-plex-home';

function homeUsers(body: Record<string, unknown>): PlexHomeUser[] {
  const raw = Array.isArray(body.users) ? body.users : [];
  return raw
    .filter((u): u is Record<string, unknown> => !!u && typeof u === 'object')
    .map((u) => ({
      id: String(u.id ?? ''),
      title: String(
        u.title ?? i18nT('shellWindows.auth.plex.homeUserFallback', { defaultValue: 'Plex user' }),
      ),
      thumb: typeof u.thumb === 'string' ? u.thumb : '',
      protected: u.protected === true,
    }))
    .filter((u) => u.id);
}

/**
 * #2612: the account is a plex home. show its users the way plex web does,
 * ask the picked one's pin when they have one, and sign in as them. resolves
 * true once signed in; false when the pick timed out on the server.
 */
export function pickPlexHomeUser(
  users: PlexHomeUser[],
  reload: () => void = () => window.location.reload(),
): Promise<boolean> {
  const wrap = document.getElementById(WRAP_ID);
  document.getElementById(PICKER_ID)?.remove();
  const panel = document.createElement('div');
  panel.id = PICKER_ID;
  panel.className = 'login-plex-home';
  const heading = document.createElement('p');
  heading.className = 'login-plex-home-title';
  heading.textContent = i18nT('shellWindows.auth.plex.whoSigningIn', {
    defaultValue: "Who's signing in?",
  });
  panel.appendChild(heading);
  const list = document.createElement('div');
  list.className = 'login-plex-home-list';
  panel.appendChild(list);
  const pinRow = document.createElement('form');
  pinRow.className = 'login-plex-home-pin';
  pinRow.hidden = true;
  const pinInput = document.createElement('input');
  pinInput.type = 'password';
  pinInput.inputMode = 'numeric';
  pinInput.autocomplete = 'off';
  pinInput.maxLength = 8;
  pinInput.placeholder = i18nT('shellWindows.auth.pin', { defaultValue: 'PIN' });
  pinInput.setAttribute(
    'aria-label',
    i18nT('shellWindows.auth.plex.homePinLabel', { defaultValue: 'Plex Home PIN' }),
  );
  const pinGo = document.createElement('button');
  pinGo.type = 'submit';
  pinGo.className = 'login-plex-button';
  pinGo.textContent = i18nT('shellWindows.auth.plex.signIn', { defaultValue: 'Sign in' });
  pinRow.append(pinInput, pinGo);
  panel.appendChild(pinRow);
  (wrap ?? document.body).appendChild(panel);

  return new Promise<boolean>((resolve) => {
    let chosen: PlexHomeUser | null = null;
    let busy = false;
    const finish = async (user: PlexHomeUser, pin: string) => {
      if (busy) return;
      busy = true;
      showError('');
      const res = await post('/api/auth/plex/home', { user_id: user.id, pin }).catch(() => null);
      busy = false;
      if (res?.ok && res.body.success) {
        panel.remove();
        reload();
        resolve(true);
        return;
      }
      showError(
        errorText(
          res?.body,
          i18nT('shellWindows.auth.plex.failed', {
            defaultValue: 'Plex sign-in failed. Try again.',
          }),
        ),
      );
      if (res && (res.body.expired === true || res.body.retry === false)) {
        panel.remove();
        resolve(false);
        return;
      }
      pinInput.value = '';
      if (chosen?.protected) pinInput.focus();
    };
    for (const user of users) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'login-plex-home-user';
      if (user.thumb) {
        const img = document.createElement('img');
        img.src = user.thumb;
        img.alt = '';
        img.referrerPolicy = 'no-referrer';
        img.onerror = () => img.remove();
        button.appendChild(img);
      }
      const name = document.createElement('span');
      name.textContent = user.protected ? `${user.title} (PIN)` : user.title;
      button.appendChild(name);
      button.addEventListener('click', () => {
        chosen = user;
        for (const b of list.querySelectorAll('button')) b.classList.remove('is-picked');
        button.classList.add('is-picked');
        if (user.protected) {
          pinRow.hidden = false;
          pinInput.value = '';
          pinInput.focus();
        } else {
          pinRow.hidden = true;
          void finish(user, '');
        }
      });
      list.appendChild(button);
    }
    pinRow.addEventListener('submit', (event) => {
      event.preventDefault();
      if (chosen && pinInput.value.trim()) void finish(chosen, pinInput.value.trim());
    });
  });
}

/** start, wait for plex, sign in. resolves true once signed in */
export async function runPlexSignIn(
  openPopup: () => Window | null = () =>
    window.open('', 'soulsync-plex-signin', 'width=520,height=720'),
  reload: () => void = () => window.location.reload(),
): Promise<boolean> {
  showError('');
  const popup = openPopup();
  const start = await post('/api/auth/plex/start').catch(() => null);
  if (!start || !start.ok || typeof start.body.url !== 'string') {
    popup?.close();
    showError(
      errorText(
        start?.body,
        i18nT('shellWindows.auth.plex.unreachable', {
          defaultValue: "Couldn't reach Plex. Try again in a moment.",
        }),
      ),
    );
    return false;
  }
  if (popup) popup.location.href = start.body.url;
  else showOpenLink(start.body.url);

  const until = Date.now() + GIVE_UP_MS;
  while (Date.now() < until) {
    await sleep(POLL_MS);
    const check = await post('/api/auth/plex/check').catch(() => null);
    if (!check) continue; // a blip; keep waiting
    if (!check.ok) {
      popup?.close();
      showError(
        errorText(
          check.body,
          i18nT('shellWindows.auth.plex.failed', {
            defaultValue: 'Plex sign-in failed. Try again.',
          }),
        ),
      );
      return false;
    }
    if (check.body.pending) {
      if (popup?.closed) {
        // they closed plex's page without approving: one last look, then stop
        const last = await post('/api/auth/plex/check').catch(() => null);
        if (last?.ok && last.body.pending === false) {
          if (last.body.choose === true) return pickPlexHomeUser(homeUsers(last.body), reload);
          reload();
          return true;
        }
        showError(
          i18nT('shellWindows.auth.plex.cancelled', {
            defaultValue: 'Plex sign-in was cancelled.',
          }),
        );
        return false;
      }
      continue;
    }
    popup?.close();
    if (check.body.choose === true) return pickPlexHomeUser(homeUsers(check.body), reload);
    reload();
    return true;
  }
  popup?.close();
  showError(
    i18nT('shellWindows.auth.plex.timedOut', {
      defaultValue: 'Plex sign-in timed out. Try again.',
    }),
  );
  return false;
}

/** show the button when the admin turned plex sign-in on, and wire it once */
export async function initPlexSignIn(): Promise<void> {
  const wrap = document.getElementById(WRAP_ID);
  const button = document.getElementById(BUTTON_ID) as HTMLButtonElement | null;
  if (!wrap || !button || button.dataset.wired === '1') return;
  button.dataset.wired = '1';
  try {
    const resp = await fetch('/api/auth/plex/available', {
      headers: { Accept: 'application/json' },
    });
    const data = resp.ok ? ((await resp.json()) as { enabled?: boolean }) : {};
    wrap.hidden = data.enabled !== true;
  } catch {
    wrap.hidden = true;
  }
  button.addEventListener('click', async () => {
    button.disabled = true;
    const label = button.textContent;
    button.textContent = i18nT('shellWindows.auth.plex.waiting', {
      defaultValue: 'Waiting for Plex...',
    });
    try {
      await runPlexSignIn();
    } finally {
      button.disabled = false;
      button.textContent = label;
    }
  });
}
