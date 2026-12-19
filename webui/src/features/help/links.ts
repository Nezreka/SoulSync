/** where the sheet sends people: in-app pages, docs articles, the community */

import { isVideoSide } from './page';
import { useHelpStore } from './store';

export const DISCORD_URL = 'https://discord.gg/wGvKqVQwmy';
export const GITHUB_ISSUES_URL = 'https://github.com/Nezreka/SoulSync/issues';

export function goToPage(pageId: string, options?: Record<string, unknown>): void {
  // video and games pages are their side's own; its nav button knows the way
  for (const side of ['video', 'games']) {
    if (pageId.startsWith(`${side}-`)) {
      const safe = pageId.replace(/[^\w-]/g, '');
      document.querySelector<HTMLElement>(`.nav-button[data-${side}-page="${safe}"]`)?.click();
      return;
    }
  }
  void window.navigateToPage?.(pageId, options);
}

/**
 * A docs article, read in the sheet: from Home's Read more, a Learn more, a
 * search result or the palette. Back returns to where it was opened.
 */
export function openArticleInSheet(id: string): void {
  const store = useHelpStore.getState();
  if (store.open) store.push({ view: 'article', params: { id } });
  else store.openSheet({ view: 'article', params: { id } });
}

/** the same article on the full Help & Docs page (the reader's way out) */
export function openArticleInDocs(id: string): void {
  if (typeof window.navigateToDocsSection === 'function') window.navigateToDocsSection(id);
  else goToPage(isVideoSide() ? 'video-help' : 'help');
}

export function openDocsHome(): void {
  goToPage(isVideoSide() ? 'video-help' : 'help');
}

export function openExternal(url: string): void {
  window.open(url, '_blank', 'noopener,noreferrer');
}

/** the full release notes live behind the version button (downloads.js) */
export function openReleaseNotes(): void {
  document.querySelector<HTMLElement>('.version-button')?.click();
}
