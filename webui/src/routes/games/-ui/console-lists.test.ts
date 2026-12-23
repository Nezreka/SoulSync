import { describe, expect, it } from 'vitest';

import { CONSOLE_BRAND_RGB, consoleLogoUrl } from './console-logos';
import { CONSOLES } from './console-review';

const NEW_CONSOLES = ['ps3', 'xbox', 'xbox360'];

describe('the ps3 and both xboxes are consoles like any other', () => {
  it('each has a logo and a brand colour', () => {
    for (const code of NEW_CONSOLES) {
      expect(consoleLogoUrl(code)).toContain(`/static/img/consoles/${code}.svg`);
      expect(CONSOLE_BRAND_RGB[code]).toMatch(/^\d+, \d+, \d+$/);
    }
    expect(consoleLogoUrl('x360')).toContain('/static/img/consoles/xbox360.svg');
    // the xbox one is still not a soulsync console
    expect(consoleLogoUrl('xbox-one')).toBeNull();
  });

  it('a collection folder can be set to any of them', () => {
    for (const code of NEW_CONSOLES) expect(CONSOLES).toContain(code);
    expect(CONSOLES).not.toContain('xbox-one');
  });
});
