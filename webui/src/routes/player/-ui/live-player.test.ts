import { describe, expect, it } from 'vitest';

import { liveErrorText } from './live-player';

describe('the live overlay error (#2668)', () => {
  it('never shows an html error page', () => {
    const page =
      '<!doctype html><html><title>500 Internal Server Error</title><h1>Internal</h1></html>';
    expect(liveErrorText(page)).toBe(
      'The channel could not be started. Try again, or check the server log.',
    );
  });

  it('says what the server said in words', () => {
    expect(liveErrorText('All 2 tuners are busy (BBC, CNN).')).toBe(
      'All 2 tuners are busy (BBC, CNN).',
    );
    expect(liveErrorText('relay_failed')).toMatch(/couldn’t start on the server/);
    expect(liveErrorText('')).toMatch(/could not be started/);
  });
});
