import { describe, expect, it } from 'vitest';

import { householdWords } from './-audiobooks.api';

// a book someone else already asked for or wants says so on its page, and
// leads to where it's being handled instead of a second acquisition (#2636)
describe('householdWords', () => {
  it('names the asker and the state', () => {
    expect(householdWords({ state: 'pending', profile_id: 3, name: 'Kid' })).toEqual({
      label: 'Requested by Kid',
      to: '/requests',
    });
    expect(householdWords({ state: 'awaiting_selection', profile_id: 3, name: 'Kid' }).label).toBe(
      'Approved for Kid, waiting for a release pick',
    );
    expect(householdWords({ state: 'grabbed', profile_id: 3, name: 'Kid' }).label).toBe(
      'Downloading for Kid',
    );
    expect(householdWords({ state: 'wanted', profile_id: 3, name: '' })).toEqual({
      label: "On someone's wishlist",
      to: '/wishlist',
    });
  });
});
