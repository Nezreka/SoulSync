/**
 * your own api keys in My Account (my-api-keys.ts): nothing shown when there
 * is nothing to do, labels are escaped, only the offered scopes are offered.
 */

import { describe, expect, it } from 'vitest';

import { myKeysSection } from './my-api-keys';

describe('myKeysSection', () => {
  it('is empty with no keys and no way to make one', () => {
    expect(myKeysSection(null, null)).toBe('');
    expect(myKeysSection({ keys: [], scopes: [], can_create: false }, null)).toBe('');
  });

  it('offers only the scopes the server said this profile may hold', () => {
    const html = myKeysSection({ keys: [], scopes: ['read', 'playback'], can_create: true }, null);
    const box = document.createElement('div');
    box.innerHTML = html;
    const options = [...box.querySelectorAll('#ma-key-scope option')].map(
      (o) => (o as HTMLOptionElement).value,
    );
    expect(options).toEqual(['read', 'playback']);
  });

  it('escapes what a person typed', () => {
    const html = myKeysSection(
      {
        keys: [
          { id: 'k1', label: '<img src=x onerror=alert(1)>', key_prefix: 'spk_abc', scope: 'read' },
        ],
        scopes: [],
        can_create: false,
      },
      null,
    );
    const box = document.createElement('div');
    box.innerHTML = html;
    expect(box.querySelector('img')).toBeNull();
    expect(box.textContent).toContain('<img src=x onerror=alert(1)>');
  });

  it('shows a new key once, in a read-only box', () => {
    const html = myKeysSection({ keys: [], scopes: ['read'], can_create: true }, 'spk_secret');
    const box = document.createElement('div');
    box.innerHTML = html;
    const made = box.querySelector<HTMLInputElement>('#ma-key-made');
    expect(made?.value).toBe('spk_secret');
    expect(made?.readOnly).toBe(true);
  });
});
