/**
 * The release modal behind the version button: the release from
 * release-notes.ts, highlights with Show me only where the viewer can go,
 * every feature line on request, the release before, GitHub, and a way out.
 */
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  RELEASES_URL,
  ReleaseModal,
  closeReleaseModal,
  installReleaseModal,
  openReleaseModal,
  resetReleaseModal,
  useReleaseModal,
} from './release-modal';
import { RELEASES } from './release-notes';

const release = RELEASES[0];
const now = release.version;
const before = release.earlier!.version;

function show(options: Parameters<typeof openReleaseModal>[0] = { version: now }) {
  render(<ReleaseModal />);
  act(() => useReleaseModal.getState().show(options));
  return screen.getByRole('dialog');
}

beforeEach(() => {
  resetReleaseModal();
});

afterEach(() => {
  // the modal's own root too, before the page goes
  act(() => resetReleaseModal());
  cleanup();
  document.body.innerHTML = '';
  vi.restoreAllMocks();
  delete window.navigateToPage;
  delete window.SoulSyncWebShellBridge;
  delete window.SoulSyncReleaseModal;
});

describe('what it shows', () => {
  it('leads with the version, month, headline and summary', () => {
    const dialog = show();
    expect(dialog).toHaveAccessibleName(release.headline);
    expect(within(dialog).getByText(`v${release.version}`)).toBeInTheDocument();
    expect(within(dialog).getByText(release.month)).toBeInTheDocument();
    expect(within(dialog).getByText(release.summary)).toBeInTheDocument();
  });

  it('shows every item as a highlight, each with its glyph', () => {
    const dialog = show();
    const heading = within(dialog).getByRole('heading', { name: /Highlights/ });
    const list = heading.parentElement!.querySelector('ul')!;
    const cards = within(list).getAllByRole('listitem');
    expect(cards).toHaveLength(release.items.length);
    for (const item of release.items) {
      expect(within(list).getByRole('heading', { name: item.title })).toBeInTheDocument();
      expect(within(list).getByText(item.desc)).toBeInTheDocument();
    }
    expect(list.querySelectorAll('svg')).not.toHaveLength(0);
  });

  it('keeps every feature line one click away', () => {
    const dialog = show();
    const toggle = within(dialog).getByRole('button', {
      name: new RegExp(`Every change in ${release.version}`),
    });
    const region = document.getElementById(toggle.getAttribute('aria-controls')!)!;
    expect(toggle).toHaveAttribute('aria-expanded', 'false');
    expect(region).toHaveAttribute('hidden');
    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-expanded', 'true');
    expect(region).not.toHaveAttribute('hidden');
    for (const f of release.features) expect(within(region).getByText(f)).toBeInTheDocument();
  });

  it('ends with the release before and the full notes on GitHub', () => {
    const dialog = show();
    expect(within(dialog).getByText(`Earlier in ${release.earlier!.version}`)).toBeInTheDocument();
    expect(within(dialog).getByText(release.earlier!.summary)).toBeInTheDocument();
    const link = within(dialog).getByRole('link', { name: /Full notes on GitHub/ });
    expect(link).toHaveAttribute('href', RELEASES_URL);
    expect(link).toHaveAttribute('target', '_blank');
    expect(link.getAttribute('rel')).toContain('noopener');
  });

  it('has no em or en dashes in its own copy', () => {
    const dialog = show({
      version: now,
      update: {
        update_available: true,
        is_docker: true,
        current_version: before,
        latest_version: now,
      },
    });
    expect(dialog.textContent).not.toMatch(/[–—]/);
  });
});

describe('an update the button was glowing for', () => {
  it('says which version is out, and the GitHub link goes to that release', () => {
    const dialog = show({
      version: before,
      update: {
        update_available: true,
        severity: 'critical',
        current_version: before,
        latest_version: now,
        release_url: `https://github.com/Nezreka/SoulSync/releases/tag/v${now}`,
      },
    });
    const banner = within(dialog).getByRole('status');
    expect(banner).toHaveTextContent('Critical update available');
    expect(banner).toHaveTextContent(`You're on v${before} and v${now} is out.`);
    expect(within(dialog).getByRole('link', { name: /Full notes on GitHub/ })).toHaveAttribute(
      'href',
      `https://github.com/Nezreka/SoulSync/releases/tag/v${now}`,
    );
  });

  it('shows nothing when there was no update', () => {
    const dialog = show();
    expect(within(dialog).queryByRole('status')).toBeNull();
  });
});

describe('Show me', () => {
  it('only on pages the profile can open, and it closes the modal first', () => {
    const paged = release.items.filter((i) => i.page && !/^(video|games)-/.test(i.page));
    const closed = paged[0]!.page;
    window.SoulSyncWebShellBridge = { isPageAllowed: (id: string) => id !== closed } as never;
    const go = vi.fn();
    window.navigateToPage = go as never;
    const dialog = show();
    for (const item of paged.filter((i) => i.page === closed)) {
      expect(within(dialog).queryByRole('button', { name: `Show me: ${item.title}` })).toBeNull();
    }
    const open = paged.find((i) => i.page !== closed)!;
    fireEvent.click(within(dialog).getByRole('button', { name: `Show me: ${open.title}` }));
    expect(useReleaseModal.getState().open).toBe(false);
    expect(go).toHaveBeenCalledWith(open.page, undefined);
  });
});

describe('closing', () => {
  it('Esc, the X and Got it all close it', () => {
    for (const how of ['esc', 'x', 'done'] as const) {
      cleanup();
      resetReleaseModal();
      const dialog = show();
      if (how === 'esc') fireEvent.keyDown(dialog, { key: 'Escape' });
      if (how === 'x') fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }));
      if (how === 'done') fireEvent.click(within(dialog).getByRole('button', { name: 'Got it' }));
      expect(useReleaseModal.getState().open, how).toBe(false);
    }
  });

  it('starts with focus on the notes, so the keys scroll them', async () => {
    const dialog = show();
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));
  });
});

describe('the window bridge', () => {
  it('installReleaseModal lets the vanilla button open and close it', () => {
    installReleaseModal();
    act(() => window.SoulSyncReleaseModal!.open({ version: now }));
    expect(window.SoulSyncReleaseModal!.isOpen()).toBe(true);
    expect(document.getElementById('soulsync-release-modal-root')).not.toBeNull();
    act(() => closeReleaseModal());
    expect(window.SoulSyncReleaseModal!.isOpen()).toBe(false);
  });

  it('falls back to the page’s button for the version', () => {
    document.body.innerHTML = `<button class="version-button">v${now}</button>`;
    act(() => openReleaseModal());
    expect(useReleaseModal.getState().version).toBe(now);
  });
});
