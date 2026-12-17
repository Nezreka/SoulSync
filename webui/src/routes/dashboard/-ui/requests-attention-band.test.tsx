import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { reportRequestsPending } from '@/shell/nav-badges';

import { RequestsAttentionBand, requestsAttentionLabel } from './requests-attention-band';

afterEach(() => {
  act(() => {
    reportRequestsPending('music', 0);
    reportRequestsPending('video', 0);
  });
  cleanup();
});

describe('requests need your attention (#2821)', () => {
  it('renders nothing while nothing waits, then follows the sidebar counts', () => {
    const { container } = render(<RequestsAttentionBand />);
    expect(container.innerHTML).toBe('');
    act(() => reportRequestsPending('music', 5));
    expect(screen.getByText('5 requests need your attention')).toBeTruthy();
    act(() => reportRequestsPending('music', 0));
    expect(container.innerHTML).toBe('');
  });

  it('opens the music Requests page', () => {
    window.navigateToPage = vi.fn() as never;
    act(() => reportRequestsPending('music', 1));
    render(<RequestsAttentionBand />);
    expect(screen.getByText('1 request needs your attention')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Review requests' }));
    expect(window.navigateToPage).toHaveBeenCalledWith('requests');
  });

  it('a video ask opens the video Requests page, and both sides get a button each', () => {
    const heard: unknown[] = [];
    const on = (e: Event) => heard.push((e as CustomEvent).detail);
    document.addEventListener('soulsync:video-navigate', on);
    act(() => reportRequestsPending('video', 2));
    render(<RequestsAttentionBand />);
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
