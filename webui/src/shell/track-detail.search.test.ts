import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from '../test/vanilla-extract';
import { openTrackDetail } from './track-detail';

/**
 * #2751: the classic downloads modal's Search (a failed row's status cell,
 * and the track-detail's quarantined/failed actions) opens the one
 * Interactive Search in task mode, never a page of its own.
 */

function detail(statusKind: string) {
  return {
    success: true,
    detail: {
      status_kind: statusKind,
      title: 'Kiss the Girl',
      artist: 'Samuel E. Wright',
      album: 'The Little Mermaid',
      quarantine_entry_id: 'q1',
      reason: 'Duration mismatch',
    },
  };
}

async function openFor(statusKind: string) {
  document.body.innerHTML =
    '<div id="track-detail-overlay"><div id="td-actions"></div><div id="td-reason"></div></div>';
  vi.stubGlobal(
    'fetch',
    vi.fn(async () => new Response(JSON.stringify(detail(statusKind)))),
  );
  await openTrackDetail('task-9');
  return [...document.querySelectorAll<HTMLButtonElement>('#td-actions button')].map((b) => b);
}

afterEach(() => {
  vi.unstubAllGlobals();
  delete window.openDownloadTaskInspector;
  delete window.canSearchDownloadTask;
  document.body.innerHTML = '';
});

describe('track detail Search', () => {
  it.each(['quarantined', 'failed', 'not_found'])(
    'a %s track offers one Interactive Search, for this task and song',
    async (kind) => {
      const open = vi.fn();
      window.openDownloadTaskInspector = open;
      const buttons = await openFor(kind);
      const search = buttons.filter((b) => /search/i.test(b.textContent ?? ''));
      expect(search.map((b) => b.textContent)).toEqual(['🔍 Interactive Search']);
      search[0].click();
      expect(open).toHaveBeenCalledWith('task-9', {
        name: 'Kiss the Girl',
        artist: 'Samuel E. Wright',
        album: 'The Little Mermaid',
      });
    },
  );
});

describe('a member', () => {
  it.each(['quarantined', 'failed'])(
    'gets no Interactive Search on a %s track (retrying a task is an admin’s)',
    async (kind) => {
      window.openDownloadTaskInspector = vi.fn();
      window.canSearchDownloadTask = () => false;
      const buttons = await openFor(kind);
      expect(buttons.some((b) => /search/i.test(b.textContent ?? ''))).toBe(false);
    },
  );
});

describe("the classic downloads modal's search", () => {
  const source = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8');

  it('opens the one Interactive Search for the task, not a modal of its own', async () => {
    const showCandidatesModal = new Function(
      `${extractFunction('showCandidatesModal', source)};return showCandidatesModal;`,
    )() as (taskId: string, track?: object) => Promise<void>;
    const open = vi.fn();
    window.openDownloadTaskInspector = open;
    await showCandidatesModal('task-9');
    expect(open).toHaveBeenCalledWith('task-9', {});
    expect(document.getElementById('candidates-modal-overlay')).toBeNull();
  });

  it('keeps none of the old per-task search page', () => {
    expect(source).not.toContain('candidates-modal-overlay');
    expect(source).not.toContain('/manual-search');
  });
});
