/**
 * One release notes file, two readers: What's new and the version modal.
 * These run the real helper.js and the real showVersionInfo from
 * downloads.js against it, so a reader that drifts back to its own copy
 * fails here.
 */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from '@/test/vanilla-extract';

import './pages/register';
import { registeredPageIds } from './pages';
import {
  RELEASES,
  RELEASE_NOTES_READY,
  type ReleaseNotesBridge,
  compareVersions,
  currentRelease,
  installReleaseNotes,
  releasedNotes,
  type Release,
} from './release-notes';
import { ANCHORS } from './tours/anchors';

const DOWNLOADS = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8');

afterEach(() => {
  document.body.innerHTML = '';
  localStorage.removeItem('soulsync_helper_version_seen');
  installReleaseNotes();
});

const release = RELEASES[0];
const now = release.version;

function allCopy(r: Release): string[] {
  return [
    r.headline,
    r.summary,
    ...r.features,
    r.usage_note ?? '',
    ...r.items.flatMap((i) => [i.title, i.desc]),
    r.earlier?.desc ?? '',
    r.earlier?.summary ?? '',
  ];
}

describe('the notes themselves', () => {
  it('keep the current release only, with the ones before it in a line (the What’s New convention)', () => {
    expect(RELEASES).toHaveLength(1);
    expect(release.items.length).toBeGreaterThan(3);
    expect(release.earlier?.desc).toBeTruthy();
    expect(release.earlier?.version).toMatch(/^\d+\.\d+\.\d+$/);
    expect(compareVersions(release.earlier!.version, release.version)).toBeLessThan(0);
  });

  it('have no em or en dashes anywhere', () => {
    for (const r of RELEASES) {
      for (const text of allCopy(r)) expect(text, text).not.toMatch(/[–—]/);
    }
  });

  it('only send Show me to pages that exist and anchors a tour test checks', () => {
    const pages = new Set(registeredPageIds());
    for (const item of release.items) {
      if (item.page) expect(pages.has(item.page), item.page).toBe(true);
      if (item.anchor) expect(item.anchor in ANCHORS, item.anchor).toBe(true);
    }
  });

  it('give every item a glyph for the release modal', () => {
    for (const item of release.items) expect(item.icon, item.title).toBeTruthy();
  });

  it('hide a release still above the running build', () => {
    RELEASES.push({ ...release, version: '99.0.0', items: [] });
    try {
      expect(currentRelease(now)?.version).toBe(now);
      expect(releasedNotes(now).map((r) => r.version)).not.toContain('99.0.0');
      expect(currentRelease('99.0.0')?.version).toBe('99.0.0');
    } finally {
      RELEASES.pop();
    }
  });

  it('compare versions by number, not by string', () => {
    expect(compareVersions('3.6.10', '3.6.9')).toBeGreaterThan(0);
    expect(compareVersions('v3.7.5', '3.7.5+abc')).toBe(0);
    expect(compareVersions('2.4', '2.4.0')).toBe(0);
    expect(compareVersions(null, '0.0.1')).toBeLessThan(0);
  });
});

describe('the version button', () => {
  function runShowVersionInfo(open: (options?: unknown) => void, toast = vi.fn()) {
    window.SoulSyncReleaseModal = { open, close: vi.fn(), isOpen: () => false };
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    const fn = new Function(
      'showToast',
      `${extractFunction('showVersionInfo', DOWNLOADS)}\nreturn showVersionInfo;`,
    )(toast) as () => Promise<void>;
    return fn();
  }

  afterEach(() => {
    delete window.SoulSyncReleaseModal;
  });

  it('showVersionInfo opens the React release modal at the button’s version and marks it seen', async () => {
    document.body.innerHTML = `<button class="version-button">v${now}</button>`;
    const open = vi.fn();
    await runShowVersionInfo(open);
    expect(open).toHaveBeenCalledTimes(1);
    expect(open).toHaveBeenCalledWith({ version: now, update: null });
    expect(localStorage.getItem('soulsync_helper_version_seen')).toBe(now);
  });

  it('showVersionInfo says so when the bundle never loaded', async () => {
    document.body.innerHTML = `<button class="version-button">v${now}</button>`;
    const toast = vi.fn();
    const spy = vi.spyOn(console, 'error').mockImplementation(() => {});
    window.SoulSyncReleaseModal = undefined;
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    const fn = new Function(
      'showToast',
      `${extractFunction('showVersionInfo', DOWNLOADS)}\nreturn showVersionInfo;`,
    )(toast) as () => Promise<void>;
    await fn();
    spy.mockRestore();
    expect(toast).toHaveBeenCalledWith('Failed to load version information', 'error');
  });

  it('showVersionInfo has no notes or markup of its own', () => {
    const body = extractFunction('showVersionInfo', DOWNLOADS);
    expect(body).toContain('window.SoulSyncReleaseModal');
    expect(body).not.toContain('VERSION_MODAL_SECTIONS');
    expect(body).not.toContain('populateVersionModal');
    expect(DOWNLOADS).not.toMatch(/function (populateVersionModal|closeVersionModal)\b/);
    const html = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8');
    expect(html).not.toContain('version-modal-overlay');
  });
});

describe('the window bridge', () => {
  it('installReleaseNotes publishes the notes and says so', () => {
    delete window.SoulSyncReleaseNotes;
    document.body.innerHTML = `<button class="version-button">v${now}</button>`;
    const ready = vi.fn();
    window.addEventListener(RELEASE_NOTES_READY, ready, { once: true });
    installReleaseNotes();
    expect(ready).toHaveBeenCalledTimes(1);
    // typed again: tsc narrows the property to never after the delete
    const bridge = window.SoulSyncReleaseNotes as ReleaseNotesBridge | undefined;
    expect(bridge?.latestVersion()).toBe(now);
  });

  it('importing the module publishes nothing: the big part of help installs it and the modal', () => {
    const src = readFileSync(resolve(process.cwd(), 'src/features/help/release-notes.ts'), 'utf8');
    expect(src).not.toMatch(/^installReleaseNotes\(\);/m);
    const rest = readFileSync(resolve(process.cwd(), 'src/features/help/rest.ts'), 'utf8');
    const install = rest.slice(rest.indexOf('export function installRest'));
    expect(install).toContain('installReleaseNotes();');
    expect(install).toContain('installReleaseModal();');
    expect(install).toContain('installTours();');
  });
});
