import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { refreshSocialBadge, SOCIAL_UNREAD_EVENT, startSocialBadge } from './social-badge';

const HTML = '<a><span class="hidden" data-social-badge>0</span></a>'.repeat(3);
const shown = () =>
  [...document.querySelectorAll('[data-social-badge]')].map((b) =>
    b.classList.contains('hidden') ? null : b.textContent,
  );
const answers = (status: number, body: object) =>
  vi.fn(() => Promise.resolve(new Response(JSON.stringify(body), { status })));

beforeEach(() => {
  document.body.innerHTML = HTML;
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
  document.documentElement.classList.remove('ss-player-boot');
});

describe('the number at Social', () => {
  it('stands in all three menus, and goes away with the last unread one', async () => {
    vi.stubGlobal('fetch', answers(200, { on: true, unread: 4 }));
    await refreshSocialBadge();
    expect(shown()).toEqual(['4', '4', '4']);
    vi.stubGlobal('fetch', answers(200, { on: true, unread: 0 }));
    await refreshSocialBadge();
    expect(shown()).toEqual([null, null, null]);
  });

  it('a server that does not answer leaves it as it was', async () => {
    vi.stubGlobal('fetch', answers(200, { on: true, unread: 4 }));
    await refreshSocialBadge();
    vi.stubGlobal('fetch', answers(502, {}));
    await refreshSocialBadge();
    expect(shown()[0]).toBe('4');
  });

  it('asks once without messages, and not at all under the player', async () => {
    vi.useFakeTimers();
    const fetched = answers(200, { on: false, unread: 0 });
    vi.stubGlobal('fetch', fetched);
    startSocialBadge();
    document.documentElement.classList.add('ss-player-boot');
    await vi.advanceTimersByTimeAsync(130_000);
    expect(fetched).not.toHaveBeenCalled();
    document.documentElement.classList.remove('ss-player-boot');
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetched).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(300_000);
    expect(fetched).toHaveBeenCalledTimes(1);
    // the page says it first: turned on there, read there
    window.dispatchEvent(new CustomEvent(SOCIAL_UNREAD_EVENT, { detail: 2 }));
    expect(shown()).toEqual(['2', '2', '2']);
    await vi.advanceTimersByTimeAsync(60_000);
    expect(fetched).toHaveBeenCalledTimes(2);
  });
});
