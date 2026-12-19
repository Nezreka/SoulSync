import { describe, expect, it } from 'vitest';

import {
  avatarAllowed,
  avatarId,
  badgeProblem,
  cleanBadge,
  formFrom,
  saveBody,
} from './-chat.settings';

describe('chat settings rules', () => {
  it('keeps badges plain and off staff words and profanity, like the server', () => {
    expect(cleanBadge('  vinyl   nerd ')).toBe('vinyl nerd');
    expect(cleanBadge('LEAD DEV!')).toBe('');
    expect(cleanBadge('(admin)')).toBe('');
    expect(cleanBadge('f.u.c.k')).toBe('');
    expect(cleanBadge('device')).toBe('device');
    expect(cleanBadge('<b>hi</b>')).toBe('');
    expect(cleanBadge('x'.repeat(30))).toHaveLength(24);
    expect(badgeProblem('<b>')).toBe('Plain text only');
    expect(badgeProblem('soulsync staff')).toMatch(/aren't allowed/);
    expect(badgeProblem('vinyl nerd')).toBeNull();
  });

  it('only the owner may wear a reserved avatar', () => {
    expect(avatarId('7')).toBe(7);
    expect(avatarId('999')).toBe(0);
    expect(avatarAllowed(100, 'someone')).toBe(false);
    expect(avatarAllowed(100, 'BoulderBadgeDad')).toBe(true);
    expect(avatarAllowed(5, 'someone')).toBe(true);
  });

  it('a save never clears a key nobody typed, and clamps history', () => {
    const f = formFrom({ room: 'SoulSync', giphy_key_set: true, history_retention_days: 0 });
    expect(f.retention).toBe('0');
    const body = saveBody(f);
    expect(body).not.toHaveProperty('giphy_key');
    expect(body).not.toHaveProperty('filepost_key');
    expect(body.history_retention_days).toBe(0);
    expect(saveBody({ ...f, giphyKey: ' k ', retention: '9999' })).toMatchObject({
      giphy_key: 'k',
      history_retention_days: 3650,
    });
    expect(saveBody({ ...f, retention: '' }).history_retention_days).toBe(30);
    expect(saveBody({ ...f, badge: 'admin' }).badge).toBe('');
  });
});
