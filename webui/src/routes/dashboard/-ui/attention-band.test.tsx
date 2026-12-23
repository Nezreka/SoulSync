import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { reportRequestsPending } from '@/shell/nav-badges';

import { ATTENTION_POLL_MS, AttentionBand, requestsAttentionLabel } from './attention-band';

const fetchMock = vi.fn();

function answer(body: unknown) {
  fetchMock.mockImplementation(async () => ({ ok: true, json: async () => body }));
}

beforeEach(() => {
  fetchMock.mockReset();
  answer({ success: true });
  vi.stubGlobal('fetch', fetchMock);
});

afterEach(() => {
  act(() => {
    reportRequestsPending('music', 0);
    reportRequestsPending('video', 0);
  });
  cleanup();
  vi.unstubAllGlobals();
});

describe('requests need your attention (#2821)', () => {
  it('renders nothing while nothing waits, then follows the sidebar counts', () => {
    const { container } = render(<AttentionBand />);
    expect(container.innerHTML).toBe('');
    act(() => reportRequestsPending('music', 5));
    expect(screen.getByText('5 requests need your attention')).toBeTruthy();
    act(() => reportRequestsPending('music', 0));
    expect(container.innerHTML).toBe('');
  });

  it('opens the music Requests page', () => {
    window.navigateToPage = vi.fn() as never;
    act(() => reportRequestsPending('music', 1));
    render(<AttentionBand />);
    expect(screen.getByText('1 request needs your attention')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Review requests' }));
    expect(window.navigateToPage).toHaveBeenCalledWith('requests');
  });

  it('a video ask opens the video Requests page, and both sides get a button each', () => {
    const heard: unknown[] = [];
    const on = (e: Event) => heard.push((e as CustomEvent).detail);
    document.addEventListener('soulsync:video-navigate', on);
    act(() => reportRequestsPending('video', 2));
    render(<AttentionBand />);
    fireEvent.click(screen.getByRole('button', { name: 'Review requests' }));
    expect(heard).toEqual([{ page: 'video-requests' }]);

    act(() => reportRequestsPending('music', 3));
    expect(screen.getByText('5 requests need your attention')).toBeTruthy();
    expect(screen.getByText('3 music, 2 video')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Review music' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Review video' })).toBeTruthy();
    document.removeEventListener('soulsync:video-navigate', on);
  });

  it('says it plainly at any size', () => {
    expect(requestsAttentionLabel(18467)).toBe(
      `${(18467).toLocaleString()} requests need your attention`,
    );
  });
});

describe('everything else that waits on you', () => {
  const links = () =>
    screen.getAllByRole('link').map((a) => [a.textContent, a.getAttribute('href')]);

  it('lists each with its count and a way straight to it', async () => {
    answer({
      success: true,
      review: { quarantine: 72, unverified: 2 },
      imports: 1,
      issues: 3,
    });
    render(<AttentionBand />);
    expect(await screen.findByText('74 downloads to review')).toBeTruthy();
    expect(screen.getByText('72 in quarantine, 2 not confirmed')).toBeTruthy();
    expect(screen.getByText('1 import is stuck')).toBeTruthy();
    expect(screen.getByText('3 reported problems')).toBeTruthy();
    expect(links()).toEqual([
      ['Review downloads', '/active-downloads?media=music&open=review'],
      ['Open Import', '/import?filter=attention'],
      ['Open Issues', '/issues'],
    ]);
  });

  it('opens quarantine when that is all there is', async () => {
    answer({ success: true, review: { quarantine: 1, unverified: 0 } });
    render(<AttentionBand />);
    expect(await screen.findByText('1 download to review')).toBeTruthy();
    expect(links()[0][1]).toBe('/active-downloads?media=music&open=quarantine');
  });

  it("tells a member about answers to their own reports, not everyone's", async () => {
    answer({ success: true, imports: 0, replies: 1 });
    render(<AttentionBand />);
    expect(await screen.findByText('1 of your reports has news')).toBeTruthy();
    expect(links()).toHaveLength(1);
  });

  it('keeps the last rows when a later read fails, and drops what was dealt with', async () => {
    vi.useFakeTimers();
    try {
      answer({ success: true, issues: 1 });
      const { container } = render(<AttentionBand />);
      await act(async () => vi.advanceTimersByTimeAsync(0));
      expect(screen.getByText('1 reported problem')).toBeTruthy();
      fetchMock.mockRejectedValue(new Error('down'));
      await act(async () => vi.advanceTimersByTimeAsync(ATTENTION_POLL_MS));
      expect(screen.getByText('1 reported problem')).toBeTruthy();
      answer({ success: true, issues: 0 });
      await act(async () => vi.advanceTimersByTimeAsync(ATTENTION_POLL_MS));
      expect(container.innerHTML).toBe('');
    } finally {
      vi.useRealTimers();
    }
  });

  it('the video dashboard only has requests, and never asks', async () => {
    render(<AttentionBand requestsOnly />);
    await act(async () => {});
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
