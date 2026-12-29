import { render } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  bucketMembers,
  CHAT_DEVS,
  devTitle,
  isDev,
  isLeadDev,
  LEAD_DEV,
} from '@/routes/chat/-chat.devs';
import { DevBadge } from '@/routes/chat/-ui/chat-messages';

/**
 * boulder is the lead dev, contributors can earn a plain dev tag. the badge
 * used to be one hardcoded name pasted into five places, so a second dev
 * would have come out as a second "creator & lead developer". chat.js's
 * helpers left with its page code; the React page's are held to the same.
 */

const badge = (name: string, mod?: 'inline' | 'lg') =>
  render(<DevBadge name={name} mod={mod} />).container.innerHTML;

describe('dev tags', () => {
  it('boulder gets lead dev', () => {
    expect(LEAD_DEV).toBe('boulderbadgedad');
    expect(isLeadDev('BoulderBadgeDad')).toBe(true);
    expect(badge('BoulderBadgeDad')).toContain('LEAD DEV');
    expect(devTitle('BoulderBadgeDad')).toBe('SoulSync Creator & Lead Developer');
  });

  it('ezra9 gets a plain dev tag, not lead', () => {
    expect(CHAT_DEVS).toContain('ezra9');
    expect(isDev('ezra9')).toBe(true);
    expect(isLeadDev('ezra9')).toBe(false);
    const b = badge('Ezra9');
    expect(b).toContain(' DEV</span>');
    expect(b).not.toContain('LEAD');
    expect(devTitle('ezra9')).toBe('SoulSync Developer');
  });

  it('everyone else gets nothing', () => {
    expect(isDev('randomuser')).toBe(false);
    expect(isDev('')).toBe(false);
    expect(badge('randomuser')).toBe('');
  });

  it('size modifiers ride along', () => {
    expect(badge('ezra9', 'inline')).toContain('chat-dev-badge chat-dev-badge--inline');
    expect(badge('ezra9', 'lg')).toContain('chat-dev-badge--lg');
  });

  it('the title lives in one helper, not pasted into markup', () => {
    const page = readFileSync(resolve(process.cwd(), 'src/routes/chat/-ui/chat-page.tsx'), 'utf8');
    expect(page).not.toContain("Lead Developer'");
    expect(page).not.toContain('LEAD DEV');
  });
});

describe('sidebar groups', () => {
  it('lead dev sits in its own group, apart from the other devs', () => {
    const b = bucketMembers(['ezra9', 'BoulderBadgeDad', 'me', 'pal', 'someone', 'old'], {
      self: 'me',
      friends: new Set(['pal']),
      vanilla: new Set(['old']),
    });
    expect(b.leads).toEqual(['BoulderBadgeDad']);
    expect(b.devs).toEqual(['ezra9']);
    expect(b.you).toEqual(['me']);
    expect(b.fr).toEqual(['pal']);
    expect(b.apps).toEqual(['someone']);
    expect(b.rest).toEqual(['old']);
  });

  it('the lead group renders first', () => {
    const page = readFileSync(resolve(process.cwd(), 'src/routes/chat/-ui/chat-page.tsx'), 'utf8');
    // the labels are catalog keys now; their English defaults carry the same words
    const leads = page.indexOf('chat.page.groupLeads');
    const devs = page.indexOf('chat.page.groupDevs');
    const you = page.indexOf('chat.page.you', devs);
    expect(leads).toBeGreaterThan(-1);
    expect(leads).toBeLessThan(devs);
    expect(devs).toBeLessThan(you);
    expect(page).toContain("defaultValue: '👑 Lead Developer · {{count}}'");
    expect(page).toContain("defaultValue: '🛠️ Developer · {{count}}'");
  });
});
