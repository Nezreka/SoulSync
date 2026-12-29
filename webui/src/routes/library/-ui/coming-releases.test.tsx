import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const wants = vi.hoisted(() => ({ known: vi.fn(), announced: vi.fn(), mode: 'download' }));
vi.mock('@/routes/releases/-releases.api', () => ({
  setReleaseWanted: wants.known,
  wantAnnounced: wants.announced,
}));
vi.mock('@/platform/shell/my-permissions', () => ({ usePermMode: () => wants.mode }));

import { type Coming, ComingReleases } from './coming-releases';

const inDays = (n: number) => {
  const d = new Date();
  d.setDate(d.getDate() + n);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
};
let coming: Coming[] = [];
const invalidated = vi.fn();
const show = (releases: Coming[] | undefined) => {
  const client = new QueryClient();
  client.invalidateQueries = invalidated;
  return render(
    <QueryClientProvider client={client}>
      <ComingReleases releases={releases} />
    </QueryClientProvider>,
  );
};

beforeEach(() => {
  wants.mode = 'download';
  wants.known.mockReset().mockResolvedValue({ success: true });
  wants.announced.mockReset().mockResolvedValue({ success: true });
  invalidated.mockReset().mockResolvedValue(undefined);
  window.showToast = vi.fn();
  coming = [
    { id: 4, title: 'Next', type: 'album', date: inDays(14), state: 'upcoming' },
    {
      id: 'mb-x',
      title: 'Later',
      type: 'ep',
      date: inDays(20),
      state: 'wanted',
      musicbrainz_release_group_id: 'x',
    },
  ];
});

describe('what an artist has coming', () => {
  it('says when, and gets it on the day', async () => {
    show(coming);
    expect(screen.getByText('Out in 14 days')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: "Get it when it's out" }));
    await waitFor(() => expect(invalidated).toHaveBeenCalled());
    expect(wants.known).toHaveBeenCalledWith(4, true);
    expect(window.showToast).toHaveBeenCalledWith(expect.stringContaining('Next'), 'success');
  });

  it('can be called off', async () => {
    show([{ ...coming[0], state: 'wanted' }]);
    fireEvent.click(screen.getByRole('button', { name: "Don't get it" }));
    await waitFor(() => expect(wants.known).toHaveBeenCalledWith(4, false));
  });

  it('files one only MusicBrainz has', async () => {
    show([{ ...coming[1], state: 'upcoming' }]);
    fireEvent.click(screen.getByRole('button'));
    await waitFor(() => expect(wants.announced).toHaveBeenCalledWith('x'));
  });

  it('says so when it could not be saved', async () => {
    wants.known.mockRejectedValue(new Error('no'));
    show(coming.slice(0, 1));
    fireEvent.click(screen.getByRole('button'));
    await waitFor(() =>
      expect(window.showToast).toHaveBeenCalledWith("Couldn't change it", 'error'),
    );
    expect(invalidated).not.toHaveBeenCalled();
  });

  it('has no button for who may not get music, and nothing when nothing is coming', () => {
    wants.mode = 'none';
    const { unmount } = show(coming);
    expect(screen.getByText('Next')).toBeInTheDocument();
    expect(screen.queryByRole('button')).toBeNull();
    unmount();
    expect(show([{ ...coming[0], date: inDays(0) }]).container.textContent).toBe('');
    expect(show(undefined).container.textContent).toBe('');
  });
});
