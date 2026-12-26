import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

// #2936: "RSS Sync 100% Complete" stood under Running now. the bell asks again
// every 12 seconds and each answer started the finished card's 30 seconds over

const JS = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8');

function bell() {
  const tasks: Record<string, { status?: string }> = {};
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  const make = new Function(
    '_musicAutomationTasks',
    '_musicAutomationShown',
    '_updateOverlayBell',
    '_patchOverlayActive',
    `${extractFunction('updateMusicAutomationTask', JS)}\nreturn updateMusicAutomationTask;`,
  );
  const update = make(
    tasks,
    {},
    () => {},
    () => {},
  ) as (data: unknown) => void;
  return { tasks, update };
}

const done = { 7: { status: 'finished', finished_at: '2026-12-26T07:00:00Z' } };

describe('a finished automation in the bell', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it('leaves after 30 seconds, however often it is sent again', () => {
    const { tasks, update } = bell();
    update(done);
    for (let i = 0; i < 2; i++) {
      vi.advanceTimersByTime(12_000);
      update(done);
    }
    expect(tasks[7]).toBeDefined();
    vi.advanceTimersByTime(7_000);
    expect(tasks[7]).toBeUndefined();
    update(done);
    expect(tasks[7]).toBeUndefined();
  });

  it('comes back when it runs again', () => {
    const { tasks, update } = bell();
    update(done);
    vi.advanceTimersByTime(31_000);
    update({ 7: { status: 'running', progress: 10 } });
    expect(tasks[7]?.status).toBe('running');
    update({ 7: { status: 'finished', finished_at: '2026-12-26T07:15:00Z' } });
    expect(tasks[7]?.status).toBe('finished');
    vi.advanceTimersByTime(31_000);
    expect(tasks[7]).toBeUndefined();
  });
});
