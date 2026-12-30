/**
 * The page assembly. These tests cover the wiring the JSX decides — which is
 * where a page component can be wrong while every panel it mounts is right.
 *
 * AutoSyncModal and useAutoSync are stubbed on purpose. The real modal needs
 * loaded schedule state and a rendered board before an unschedule button
 * exists, and none of that would make the assertion sharper: the question is
 * only which function each action group's `onUnschedule` is bound to.
 */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { askForAddPlaylist } from '@/features/onboarding/handoff';

import type { AutoSyncModalProps } from './autosync-modal';
import type { SyncModalsProps } from './sync-modals';

let modalProps: AutoSyncModalProps | null = null;
/** Which link each link tab was handed — the wiring a mutant can swap. */
const pendingSeen: Record<string, string | undefined> = {};

/**
 * The four URL tabs and the two LB tabs are stubbed so the panel WIRING is
 * observable. Rendering the real ones would fetch and prove nothing about
 * which link or which card field the page passed. The Deezer stub also
 * reaches the page's import landing, the way a real import does.
 */
vi.mock('./url-import-tab', async () => {
  const { useImporter } = await import('./use-importer');
  return {
    DeezerLinkTab: ({ pendingUrl }: { pendingUrl?: string }) => {
      pendingSeen.deezerLink = pendingUrl;
      const { landing } = useImporter();
      return (
        <button type="button" onClick={() => landing.land(5, 'Dz Mix', false)}>
          land-it
        </button>
      );
    },
    YouTubeTab: ({ pendingUrl }: { pendingUrl?: string }) => {
      pendingSeen.youtube = pendingUrl;
      return <div />;
    },
    SpotifyPublicTab: () => <div />,
    ITunesLinkTab: () => <div />,
  };
});

vi.mock('./lb-sync-tab', () => ({
  ListenBrainzSyncTab: () => <div>lb-tab</div>,
  LbImportList: () => <div />,
}));

vi.mock('./sync-modals', () => ({
  SyncModals: (_props: SyncModalsProps) => <div />,
}));

vi.mock('./autosync-modal', () => ({
  AutoSyncModal: (props: AutoSyncModalProps) => {
    modalProps = props;
    return <div data-testid="auto-sync-modal" />;
  },
}));

const autoSyncStub = {
  state: { playlists: [], playlistSchedules: {}, weeklySchedules: {}, runHistory: [] },
  loading: false,
  loadError: null,
  now: 0,
  historyFilter: 'all',
  setHistoryFilter: vi.fn(),
  loadMoreHistory: vi.fn(),
  refresh: vi.fn(),
  saveHourly: vi.fn(),
  saveWeekly: vi.fn(),
  unscheduleHourly: vi.fn(),
  unscheduleWeekly: vi.fn(),
  runNow: vi.fn(),
  setOrganize: vi.fn(),
  bulkSchedule: vi.fn(),
  bulkUnschedule: vi.fn(),
  setDragging: vi.fn(),
};

// the stub stands in for the data hook only. useAutoSyncActions is the real
// one, so these tests still pin the unschedule wiring the page gets from it.
vi.mock('../-sync.use-autosync', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../-sync.use-autosync')>()),
  useAutoSync: () => autoSyncStub,
}));

import { SyncPage } from './sync-page';

beforeEach(() => {
  modalProps = null;
  for (const fn of Object.values(autoSyncStub)) {
    if (typeof fn === 'function' && 'mockClear' in fn) fn.mockClear();
  }
  vi.stubGlobal('fetch', vi.fn().mockReturnValue(new Promise(() => {})));
  window.showToast = vi.fn();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.showToast;
  delete window.openMirroredPlaylistModal;
});

function openAutoSync() {
  // Bulk schedule lives in the header's More menu (#1909)
  fireEvent.click(screen.getByRole('button', { name: 'Playlist tools' }));
  fireEvent.click(screen.getByText('Bulk schedule'));
}

describe('the Auto-Sync action groups', () => {
  it('binds onUnschedule to DIFFERENT functions per group', () => {
    // The recorded trap. Three of the four members are identical between the
    // groups, so a copy-paste leaves both unschedules pointing at the hourly
    // one — and a weekly playlist then keeps refreshing while the UI says its
    // schedule is gone.
    render(<SyncPage />);
    openAutoSync();

    modalProps?.boardActions.onUnschedule(7);
    expect(autoSyncStub.unscheduleHourly).toHaveBeenCalledWith(7);
    expect(autoSyncStub.unscheduleWeekly).not.toHaveBeenCalled();

    modalProps?.weeklyActions.onUnschedule(9);
    expect(autoSyncStub.unscheduleWeekly).toHaveBeenCalledWith(9);
    // ...and the hourly one did not fire a second time.
    expect(autoSyncStub.unscheduleHourly).toHaveBeenCalledTimes(1);
  });

  it('sends each group its own extra member', () => {
    render(<SyncPage />);
    openAutoSync();

    modalProps?.boardActions.onDrop(3, 6);
    expect(autoSyncStub.saveHourly).toHaveBeenCalledWith(3, 6);

    const draft = { playlistId: 4, day: 1, hour: 2 };
    modalProps?.weeklyActions.onSave(draft as never);
    expect(autoSyncStub.saveWeekly).toHaveBeenCalledWith(draft);
    // The weekly path must not have gone through the hourly save.
    expect(autoSyncStub.saveHourly).toHaveBeenCalledTimes(1);
  });

  it('adapts onRunAgain, which carries a name runNow does not take', () => {
    render(<SyncPage />);
    openAutoSync();
    modalProps?.onRunAgain(12, 'Chill Mix');
    expect(autoSyncStub.runNow).toHaveBeenCalledWith(12);
  });

  it('opens the page\u2019s OWN mirrored modal for Details, not the legacy one', () => {
    // The React modal and the legacy openMirroredPlaylistModal are two
    // implementations over the same endpoint with different visuals, so the
    // same playlist looked different depending on which button you pressed.
    // The vanilla function stays alive for other PAGES; this page stops
    // calling it.
    const legacy = vi.fn();
    window.openMirroredPlaylistModal = legacy;
    render(<SyncPage />);
    openAutoSync();
    modalProps?.onOpenDetails(31);
    expect(legacy).not.toHaveBeenCalled();
  });
});

describe('a playlist another page asked for', () => {
  it.each([
    [{ openMirrored: 44 }, '/api/mirrored-playlists/44'],
    [{ openMine: 7 }, '/api/mirrored-playlists/7'],
  ])('%o opens its window, once', async (ask, path) => {
    const onOpened = vi.fn();
    const { rerender } = render(<SyncPage {...ask} onOpened={onOpened} />);
    const asked = () =>
      vi
        .mocked(fetch)
        .mock.calls.map(
          ([x]) => new URL(typeof x === 'string' ? x : (x as Request).url, 'http://x'),
        )
        .filter((u) => u.pathname === path);
    await vi.waitFor(() => expect(asked()).toHaveLength(1));
    expect(onOpened).toHaveBeenCalledOnce();
    // the address is clean again: nothing opens a second time
    rerender(<SyncPage onOpened={onOpened} />);
    expect(onOpened).toHaveBeenCalledOnce();
    expect(asked()).toHaveLength(1);
  });
});

describe('the modal mount', () => {
  it('is absent until the header button is pressed, and closes back', () => {
    render(<SyncPage />);
    expect(screen.queryByTestId('auto-sync-modal')).toBeNull();
    openAutoSync();
    expect(screen.getByTestId('auto-sync-modal')).toBeTruthy();
    // onClose sets page state, so it needs act() — unlike the action-group
    // calls above, which land on stubs and change nothing React renders.
    act(() => modalProps?.onClose());
    expect(screen.queryByTestId('auto-sync-modal')).toBeNull();
  });
});

/**
 * Open Add playlist, paste a link, submit — the page's new way to reach a
 * paste-a-link tab now that the strip carries three chips instead of fifteen.
 */
function routeViaAddPlaylist(url: string): void {
  fireEvent.click(screen.getByText('Add playlist'));
  fireEvent.change(screen.getByLabelText('Paste a link or search by name'), {
    target: { value: url },
  });
  fireEvent.click(screen.getByRole('button', { name: 'Add' }));
}

describe('the panel map', () => {
  it('mounts under #sync-page with the server tab open', () => {
    // The id is load-bearing: the legacy chrome resolves a page by
    // `${pageId}-page`, and S4 deletes the vanilla node that owns it today.
    // (The list->compare swap needs a loaded list to emit onOpenCompare; it
    // belongs with the server tab's own tests, not here.)
    render(<SyncPage />);
    expect(document.querySelector('#sync-page')).toBeTruthy();
    expect(screen.getByText('Server Playlists')).toBeTruthy();
  });

  it('hands each routed link to the tab that owns its service', () => {
    // A swapped pendingFor key is invisible in every panel's own tests: the
    // Deezer tab would sit empty while YouTube tried to parse a Deezer link.
    render(<SyncPage />);
    // These tabs are no longer chips in the strip — they are reached by
    // routing a link through Add playlist, which is the real path now.
    routeViaAddPlaylist('https://www.deezer.com/playlist/1');
    expect(pendingSeen.deezerLink).toBe('https://www.deezer.com/playlist/1');
    routeViaAddPlaylist('https://www.youtube.com/playlist?list=P1');
    expect(pendingSeen.youtube).toBe('https://www.youtube.com/playlist?list=P1');
  });

  it('an import lands on the Mirrored tab and says it is identifying', () => {
    const toast = vi.fn();
    window.showToast = toast as typeof window.showToast;
    render(<SyncPage />);
    routeViaAddPlaylist('https://www.deezer.com/playlist/1');
    fireEvent.click(screen.getByText('land-it'));
    expect(toast).toHaveBeenCalledWith(
      "Imported Dz Mix. It's identifying in the background",
      'success',
    );
    expect(document.querySelector('#mirrored-tab-content')?.className ?? '').toMatch(/active/);
  });

  it("opens the window when the first day's card asked for it, and only then", () => {
    askForAddPlaylist();
    const { unmount } = render(<SyncPage />);
    expect(screen.getByLabelText('Paste a link or search by name')).toBeInTheDocument();
    unmount();
    render(<SyncPage />);
    expect(screen.queryByLabelText('Paste a link or search by name')).toBeNull();
  });

  it('the ListenBrainz panel opens from Add playlist', () => {
    render(<SyncPage />);
    fireEvent.click(screen.getByText('Add playlist'));
    fireEvent.click(screen.getByRole('button', { name: /ListenBrainz/ }));
    expect(screen.getByText('lb-tab')).toBeInTheDocument();
  });

  it('mounts the Beatport pane', () => {
    // This was "leaves Beatport unmounted — the sub-shell is not built yet",
    // whose stated purpose was that filling the panel in would be a test change
    // rather than a silent one. It was not: it probed `.beatport-tab-content`,
    // a class the port did not emit at all, so it kept passing for two commits
    // after BeatportTab was wired in and only fired once that class was added.
    //
    // A negative assertion against a selector nothing renders passes for BOTH
    // reasons — the thing is absent, or the probe is wrong — and cannot tell
    // you which. So this asserts the pane by its ID, which the component has
    // always had.
    render(<SyncPage />);
    // Beatport opens from Add now, as a panel over the page
    fireEvent.click(screen.getByText('Add playlist'));
    fireEvent.click(screen.getByRole('button', { name: /Beatport/ }));
    expect(document.getElementById('beatport-rebuild-content')).not.toBeNull();
  });
});
