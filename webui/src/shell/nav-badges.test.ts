import { afterEach, describe, expect, it } from 'vitest';

import {
  formatNavCount,
  installNavBadges,
  REQUESTS_ATTENTION_EVENT,
  reportRequestsPending,
  requestsAttention,
} from './nav-badges';

const flush = () => new Promise((r) => setTimeout(r, 0));

afterEach(() => {
  reportRequestsPending('music', 0);
  reportRequestsPending('video', 0);
  reportRequestsPending('games', 0);
  document.body.innerHTML = '';
});

describe('sidebar counts read at any size (#2822)', () => {
  it('groups thousands and shortens past five digits', () => {
    expect(formatNavCount(7)).toBe('7');
    expect(formatNavCount(18467)).toBe((18467).toLocaleString());
    expect(formatNavCount(99999)).toBe((99999).toLocaleString());
    expect(formatNavCount(250400)).toBe('250k');
    expect(formatNavCount(0)).toBe('0');
    expect(formatNavCount(Number.NaN)).toBe('0');
  });

  it("tidies whatever a writer sets, and leaves a writer's own words and title alone", async () => {
    document.body.innerHTML = `
      <a class="nav-button"><span class="dl-nav-badge" id="wl">0</span></a>
      <a class="nav-button"><span class="dl-nav-badge" id="dl" title="3 waiting in Review">0</span></a>`;
    const stop = installNavBadges();
    const wl = document.getElementById('wl')!;
    const dl = document.getElementById('dl')!;

    wl.textContent = '18467';
    await flush();
    expect(wl.textContent).toBe((18467).toLocaleString());

    wl.textContent = '250400';
    await flush();
    expect(wl.textContent).toBe('250k');
    expect(wl.getAttribute('title')).toBe((250400).toLocaleString());

    wl.textContent = '12';
    await flush();
    expect(wl.textContent).toBe('12');
    expect(wl.hasAttribute('title')).toBe(false);

    dl.textContent = '3';
    await flush();
    expect(dl.getAttribute('title')).toBe('3 waiting in Review');

    wl.textContent = '99+';
    await flush();
    expect(wl.textContent).toBe('99+');
    stop();
  });
});

describe('requests waiting on you go amber (#2821)', () => {
  it('marks the side that has them, and only while it does', () => {
    document.body.innerHTML = `
      <a class="nav-button"><span class="dl-nav-badge" id="requests-nav-badge">2</span></a>
      <a class="nav-button"><span class="dl-nav-badge" data-video-requests-badge>0</span></a>`;
    const music = document.getElementById('requests-nav-badge')!;
    const video = document.querySelector('[data-video-requests-badge]')!;
    let heard = 0;
    const on = () => (heard += 1);
    window.addEventListener(REQUESTS_ATTENTION_EVENT, on);

    reportRequestsPending('music', 2);
    expect(music.classList.contains('dl-nav-badge--attention')).toBe(true);
    expect(music.closest('.nav-button')!.classList.contains('nav-attention')).toBe(true);
    expect(video.classList.contains('dl-nav-badge--attention')).toBe(false);
    expect(requestsAttention()).toEqual({ music: 2, video: 0, total: 2 });

    reportRequestsPending('music', 0);
    expect(music.classList.contains('dl-nav-badge--attention')).toBe(false);
    expect(music.closest('.nav-button')!.classList.contains('nav-attention')).toBe(false);
    expect(heard).toBe(2);
    window.removeEventListener(REQUESTS_ATTENTION_EVENT, on);
  });

  it("games asks are inside music's count, so they don't count twice", () => {
    reportRequestsPending('music', 3);
    reportRequestsPending('video', 1);
    reportRequestsPending('games', 2);
    expect(requestsAttention()).toEqual({ music: 3, video: 1, total: 4 });
  });
});
