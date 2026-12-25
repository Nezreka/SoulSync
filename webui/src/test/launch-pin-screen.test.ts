import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/** the PIN lock screen of static/init.js, run as the page runs it */
const INIT = readFileSync(resolve(process.cwd(), 'static/init.js'), 'utf8').replace(/\r\n/g, '\n');
const at = INIT.indexOf('function showLaunchPinScreen() {');
const SOURCE = INIT.slice(at, INIT.indexOf('\n}\n', at) + 3);

function lockScreen(answer: object) {
  const reload = vi.fn();
  const initApp = vi.fn();
  const fetchStub = vi.fn(async () => ({ json: async () => answer }));
  const show = new Function(
    'window',
    'document',
    'fetch',
    'initApp',
    `${SOURCE}; return showLaunchPinScreen;`,
  )({ location: { reload } }, document, fetchStub, initApp) as () => void;
  show();
  return { reload, initApp, fetchStub };
}

async function unlock(pin = '4321') {
  (document.getElementById('launch-pin-input') as HTMLInputElement).value = pin;
  document.getElementById('launch-pin-submit')!.click();
  await vi.advanceTimersByTimeAsync(0);
}

const shown = () => document.getElementById('launch-pin-overlay')!.style.display !== 'none';

describe('the PIN lock screen', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    document.body.innerHTML = `
      <div id="launch-pin-overlay" style="display: none">
        <div class="launch-pin-container">
          <input id="launch-pin-input" type="password">
          <button id="launch-pin-submit">Unlock</button>
          <p id="launch-pin-error" style="display: none"></p>
        </div>
      </div>`;
  });

  afterEach(() => {
    vi.useRealTimers();
    document.body.className = '';
    document.body.innerHTML = '';
  });

  it('opens the app when the PIN is right', async () => {
    const { reload, initApp, fetchStub } = lockScreen({ success: true, profile_required: false });
    expect(shown()).toBe(true);
    expect(document.body).toHaveClass('app-locked');
    await unlock();
    expect(fetchStub).toHaveBeenCalledWith(
      '/api/profiles/verify-launch-pin',
      expect.objectContaining({ body: JSON.stringify({ pin: '4321' }) }),
    );
    expect(initApp).toHaveBeenCalledTimes(1);
    expect(reload).not.toHaveBeenCalled();
    expect(shown()).toBe(false);
  });

  it('picks a profile again when this browser was signed out elsewhere', async () => {
    const { reload, initApp } = lockScreen({ success: true, profile_required: true });
    await unlock();
    expect(reload).toHaveBeenCalledTimes(1);
    expect(initApp).not.toHaveBeenCalled();
  });

  it('stays locked on a wrong PIN and says so', async () => {
    const { reload, initApp } = lockScreen({ success: false, error: 'Invalid PIN' });
    await unlock('1111');
    expect(initApp).not.toHaveBeenCalled();
    expect(reload).not.toHaveBeenCalled();
    expect(shown()).toBe(true);
    expect(document.getElementById('launch-pin-error')).toHaveTextContent('Invalid PIN');
    expect((document.getElementById('launch-pin-input') as HTMLInputElement).value).toBe('');
  });
});
