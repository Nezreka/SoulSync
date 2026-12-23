/**
 * a link into a side that's off for the whole server lands on a calm
 * "turned off" page (#2783), never an error: the section cards and the
 * player's section pages. an admin gets the way back on; a member doesn't.
 * with the side on, the old "not part of your profile" card is unchanged.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { NotPartOfProfile } from '@/components/not-part-of-profile/not-part-of-profile';
import { isVideoSidePath, SideTurnedOff } from '@/components/not-part-of-profile/side-turned-off';
import { NotPartOfProfile as PlayerNotPart } from '@/routes/player/-ui/not-part';

import { ADULT, BOOKS_OFF, clearPerms, stubPerms } from './perms';

afterEach(() => {
  cleanup();
  clearPerms();
  delete window.SOULSYNC_SIDES_OFF;
  delete (window as { openFeaturePicker?: unknown }).openFeaturePicker;
});

describe('a side turned off for the server', () => {
  it('an admin sees it is off and can turn it back on', () => {
    stubPerms(ADULT, { isAdmin: true });
    const open = vi.fn();
    window.openFeaturePicker = open;
    render(<SideTurnedOff side="games" />);
    expect(screen.getByRole('heading').textContent).toBe('Games is turned off on this server');
    fireEvent.click(screen.getByRole('button', { name: 'Turn it back on' }));
    expect(open).toHaveBeenCalledTimes(1);
  });

  it('a member sees it is off, with no button', () => {
    stubPerms(ADULT);
    render(<SideTurnedOff side="video" />);
    expect(screen.getByRole('heading').textContent).toBe(
      'Movies & TV is turned off on this server',
    );
    expect(screen.queryByRole('button')).toBeNull();
  });

  it('the calm card says off instead of "ask for it" while the side is off', () => {
    stubPerms(BOOKS_OFF);
    window.SOULSYNC_SIDES_OFF = ['audiobooks'];
    render(<NotPartOfProfile media="books" />);
    expect(screen.getByTestId('side-turned-off')).toBeTruthy();
    expect(screen.queryByTestId('not-part-of-profile')).toBeNull();
  });

  it('with the side on the calm card is as it was', () => {
    stubPerms(BOOKS_OFF);
    window.SOULSYNC_SIDES_OFF = ['games'];
    render(<NotPartOfProfile media="books" />);
    expect(screen.getByRole('heading').textContent).toBe('Audiobooks aren’t part of your profile');
    expect(screen.queryByTestId('side-turned-off')).toBeNull();
  });

  it('the player section pages say the side is off', () => {
    stubPerms(ADULT, { isAdmin: true });
    window.openFeaturePicker = vi.fn();
    window.SOULSYNC_SIDES_OFF = ['video', 'games'];
    render(<PlayerNotPart what="Movies and TV" />);
    expect(screen.getByText('Movies & TV is turned off on this server')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Turn it back on' })).toBeTruthy();
    cleanup();
    render(<PlayerNotPart what="Music" single />);
    expect(screen.getByText("Music isn't part of your profile")).toBeTruthy();
  });
});

describe('which links belong to the video side', () => {
  it('video pages, details and /video do; music pages do not', () => {
    for (const p of ['/video', '/video/', '/video-library', '/video-detail/tmdb/movie/603']) {
      expect(isVideoSidePath(p)).toBe(true);
    }
    for (const p of ['/', '/dashboard', '/videos', '/library', '/games', '/player/movies']) {
      expect(isVideoSidePath(p)).toBe(false);
    }
  });
});
