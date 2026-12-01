/**
 * "continue as guest" on the sign-in screen. it only shows when the admin
 * turned the Guest profile on. a click signs this browser in as the Guest
 * (no password, it watches and listens and saves nothing) and reloads.
 */

const WRAP_ID = 'login-guest';
const BUTTON_ID = 'login-guest-button';
const ERROR_ID = 'login-error';

function showError(message: string): void {
  const el = document.getElementById(ERROR_ID);
  if (!el) return;
  el.textContent = message;
  el.style.display = message ? 'block' : 'none';
}

/** sign in as the guest. true once signed in */
export async function continueAsGuest(
  reload: () => void = () => window.location.reload(),
): Promise<boolean> {
  try {
    const resp = await fetch('/api/auth/guest', {
      method: 'POST',
      headers: { Accept: 'application/json' },
    });
    const body = (await resp.json().catch(() => ({}))) as { success?: boolean; message?: string };
    if (resp.ok && body.success) {
      reload();
      return true;
    }
    showError(body.message || "Couldn't continue as guest. Try again.");
  } catch {
    showError("Couldn't reach the server. Try again.");
  }
  return false;
}

/** show the button when the guest is on, and wire it once */
export async function initGuestSignIn(): Promise<void> {
  const wrap = document.getElementById(WRAP_ID);
  const button = document.getElementById(BUTTON_ID) as HTMLButtonElement | null;
  if (!wrap || !button || button.dataset.wired === '1') return;
  button.dataset.wired = '1';
  try {
    const resp = await fetch('/api/auth/guest/available', {
      headers: { Accept: 'application/json' },
    });
    const data = resp.ok ? ((await resp.json()) as { enabled?: boolean }) : {};
    wrap.hidden = data.enabled !== true;
  } catch {
    wrap.hidden = true;
  }
  button.addEventListener('click', async () => {
    button.disabled = true;
    try {
      await continueAsGuest();
    } finally {
      button.disabled = false;
    }
  });
}
