import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import { continueAsGuest, initGuestSignIn } from './guest-signin';

/** the sign-in screen's "continue as guest": shown when on, signs in, reloads */
function dom() {
  document.body.innerHTML = `
    <div id="login-guest" hidden>
      <button id="login-guest-button" type="button">Continue as guest</button>
    </div>
    <p id="login-error" style="display:none"></p>`;
}

beforeEach(dom);
afterEach(() => {
  server.resetHandlers();
  document.body.innerHTML = '';
});

describe('continue as guest', () => {
  it('shows only when the guest is on', async () => {
    server.use(
      http.get('*/api/auth/guest/available', () =>
        HttpResponse.json({ success: true, enabled: false }),
      ),
    );
    await initGuestSignIn();
    expect(document.getElementById('login-guest')!.hidden).toBe(true);

    dom();
    server.use(
      http.get('*/api/auth/guest/available', () =>
        HttpResponse.json({ success: true, enabled: true }),
      ),
    );
    await initGuestSignIn();
    expect(document.getElementById('login-guest')!.hidden).toBe(false);
  });

  it('signs in and reloads', async () => {
    server.use(
      http.post('*/api/auth/guest', () => HttpResponse.json({ success: true, profile: { id: 9 } })),
    );
    const reload = vi.fn();
    expect(await continueAsGuest(reload)).toBe(true);
    expect(reload).toHaveBeenCalledOnce();
  });

  it('says so when the guest was turned off meanwhile', async () => {
    server.use(
      http.post('*/api/auth/guest', () =>
        HttpResponse.json(
          { success: false, message: 'Guest is turned off on this server.' },
          { status: 403 },
        ),
      ),
    );
    const reload = vi.fn();
    expect(await continueAsGuest(reload)).toBe(false);
    expect(reload).not.toHaveBeenCalled();
    expect(document.getElementById('login-error')!.textContent).toBe(
      'Guest is turned off on this server.',
    );
  });
});
