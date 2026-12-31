import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * a new server has an admin and a guest. "Finish later" went on to "Who's
 * here?", picking one loaded the page again, and the setup was back.
 */
const INIT = readFileSync(resolve(process.cwd(), 'static/init.js'), 'utf8').replace(/\r\n/g, '\n');

const from = INIT.indexOf("const SETUP_PUT_OFF = 'ss-setup-put-off';");
const to = INIT.indexOf('\nfunction initApp() {', from);

function boot(profileReady: boolean) {
  const initApp = vi.fn();
  // oxlint-disable-next-line no-implied-eval
  const page = new Function(
    'initProfileSystem',
    'initApp',
    `${INIT.slice(from, to)}\nreturn { _continueAppInit, _setupPutOffJustNow };`,
  )(async () => profileReady, initApp) as {
    _continueAppInit: (afterSetup?: boolean) => Promise<void>;
    _setupPutOffJustNow: () => boolean;
  };
  return { ...page, initApp };
}

beforeEach(() => sessionStorage.clear());

describe('the setup, put off', () => {
  it('stays away for the load a picked profile makes, and asks again after that', async () => {
    const first = boot(false);
    await first._continueAppInit(true);
    expect(first.initApp).not.toHaveBeenCalled();
    const second = boot(true);
    expect(second._setupPutOffJustNow()).toBe(true);
    expect(second._setupPutOffJustNow()).toBe(false);
  });

  it('is not put off by a page that only waits for a profile, or by one that has it', async () => {
    await boot(false)._continueAppInit();
    expect(boot(true)._setupPutOffJustNow()).toBe(false);
    const alone = boot(true);
    await alone._continueAppInit(true);
    expect(alone.initApp).toHaveBeenCalledOnce();
    expect(alone._setupPutOffJustNow()).toBe(false);
  });

  it('is what decides whether the setup opens', () => {
    expect(INIT).toContain('showWizard = !_setupPutOffJustNow();');
    expect(INIT).toMatch(/_onSetupWizardComplete = function \(\) \{\s*_continueAppInit\(true\);/);
  });
});
