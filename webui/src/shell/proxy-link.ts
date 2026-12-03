/**
 * link your auth proxy sign-in to your profile (core/security/proxy_signin.py).
 * when the proxy in front of soulsync says who you are and that name isn't
 * linked yet, this asks once per browser session: enter this profile's
 * password or pin and the proxy signs you straight in from then on.
 * "not now" waits for the next session.
 */

const SEEN_KEY = 'ss_proxy_link_asked';

interface ProxyStatus {
  active?: boolean;
  user?: string;
  linked?: boolean;
  can_link?: boolean;
  proof?: 'password' | 'pin' | null;
}

interface Shell {
  showToast?: (message: string, type?: string) => void;
  SoulSyncURL?: { resolve: (path: string) => string };
}
const shell = () => window as unknown as Shell;
const url = (path: string) => shell().SoulSyncURL?.resolve(path) ?? path;

function asked(): boolean {
  try {
    return sessionStorage.getItem(SEEN_KEY) === '1';
  } catch {
    return false;
  }
}

function markAsked(): void {
  try {
    sessionStorage.setItem(SEEN_KEY, '1');
  } catch {
    /* private window: it may ask again, that's all */
  }
}

/** should this browser be asked */
export function shouldAsk(status: ProxyStatus | null): boolean {
  return !!status && status.active === true && status.linked !== true && status.can_link === true;
}

function modal(user: string, needs: 'password' | 'pin'): void {
  const overlay = document.createElement('div');
  overlay.className = 'modal-overlay';
  overlay.id = 'proxy-link-overlay';
  overlay.innerHTML = `
    <div class="confirm-modal" role="dialog" aria-modal="true">
      <div class="confirm-modal-header"><h2>Link your sign-in</h2></div>
      <div class="confirm-modal-content">
        <p id="proxy-link-words"></p>
        <input class="launch-pin-input" id="proxy-link-secret" type="password" autocomplete="off">
        <p class="launch-pin-error" id="proxy-link-error" style="display:none"></p>
      </div>
      <div class="confirm-modal-actions">
        <button type="button" class="modal-button modal-button--secondary" id="proxy-link-later">Not now</button>
        <button type="button" class="modal-button modal-button--primary" id="proxy-link-go">Link</button>
      </div>
    </div>`;
  document.body.append(overlay);
  const words = overlay.querySelector<HTMLElement>('#proxy-link-words');
  const input = overlay.querySelector<HTMLInputElement>('#proxy-link-secret');
  const error = overlay.querySelector<HTMLElement>('#proxy-link-error');
  const go = overlay.querySelector<HTMLButtonElement>('#proxy-link-go');
  if (!words || !input || !error || !go) return;
  // textContent, never innerHTML: the name comes from a header
  words.textContent =
    `Your sign-in proxy says you're ${user}. Enter this profile's ${needs === 'pin' ? 'PIN' : 'password'} ` +
    'to link them, and next time you go straight in.';
  input.placeholder = needs === 'pin' ? 'PIN' : 'Password';
  if (needs === 'pin') input.inputMode = 'numeric';
  const close = () => {
    markAsked();
    overlay.remove();
  };
  overlay.querySelector('#proxy-link-later')?.addEventListener('click', close);
  const submit = async () => {
    if (!input.value) return;
    go.disabled = true;
    try {
      const resp = await fetch(url('/api/auth/proxy/link'), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ [needs]: input.value }),
      });
      const body = (await resp.json().catch(() => ({}))) as { success?: boolean; error?: string };
      if (resp.ok && body.success) {
        close();
        shell().showToast?.('Linked. Your proxy signs you in from now on.', 'success');
        return;
      }
      input.value = '';
      error.textContent = body.error ?? "That isn't right.";
      error.style.display = 'block';
    } catch {
      error.textContent = "Couldn't reach the server. Try again.";
      error.style.display = 'block';
    } finally {
      go.disabled = false;
    }
  };
  go.addEventListener('click', () => void submit());
  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter') void submit();
  });
  requestAnimationFrame(() => input.focus());
}

/** ask once per session when the proxy's name isn't linked yet */
export async function initProxyLink(): Promise<void> {
  if (asked() || document.getElementById('proxy-link-overlay')) return;
  try {
    const resp = await fetch(url('/api/auth/proxy'), { headers: { Accept: 'application/json' } });
    if (!resp.ok) return;
    const status = (await resp.json()) as ProxyStatus;
    if (!shouldAsk(status) || !status.user || !status.proof) return;
    modal(status.user, status.proof);
  } catch {
    /* no proxy, nothing to ask */
  }
}
