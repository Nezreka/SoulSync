// @vitest-environment jsdom
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it } from 'vitest';

/** core.js's confirm dialog, on the page's own markup. */
const read = (file: string) => readFileSync(resolve(process.cwd(), file), 'utf8');
const CORE = read('static/core.js').replaceAll('\r', '');
const DIALOG = CORE.slice(
  CORE.indexOf('let _confirmResolver = null;'),
  CORE.indexOf('/**\n * Nuclear confirmation', CORE.indexOf('function resolveConfirmDialog') - 1),
);
const PAGE = read('index.html');

type Found = { message: string; confirmText?: string } | null;
type Dialog = { say: (message: string) => void; open: () => boolean };
let api: {
  showConfirmDialog: (options: Record<string, unknown>) => Promise<unknown>;
  showConfirmAfterCheck: (
    options: Record<string, unknown>,
    check: (dialog: Dialog) => Promise<Found>,
  ) => Promise<unknown>;
  resolveConfirmDialog: (result: unknown) => void;
};
const el = (id: string) => document.getElementById(`confirm-modal-${id}`) as HTMLButtonElement;
const settled = () => new Promise((done) => setTimeout(done, 0));

beforeEach(() => {
  const start = PAGE.indexOf('<div class="modal-overlay hidden" id="confirm-modal-overlay">');
  document.body.innerHTML = PAGE.slice(
    start,
    PAGE.indexOf('</button>', PAGE.indexOf('id="confirm-modal-confirm"')),
  );
  api = new Function(
    `${DIALOG}; return { showConfirmDialog, showConfirmAfterCheck, resolveConfirmDialog };`,
  )() as typeof api;
});

describe('a confirm that is still counting (#3104)', () => {
  const ask = { title: 'Delete all', message: 'Checking your quarantine…', confirmText: 'Delete' };

  it('is there at once, cannot be confirmed yet, and turns into the question', async () => {
    let finish: (found: Found) => void = () => {};
    let dialog: Dialog | null = null;
    const answer = api.showConfirmAfterCheck(ask, (given) => {
      dialog = given;
      return new Promise((done) => (finish = done));
    });
    expect(el('overlay').classList.contains('hidden')).toBe(false);
    expect(el('message').textContent).toBe('Checking your quarantine…');
    expect(el('message').classList.contains('is-checking')).toBe(true);
    expect(el('confirm').disabled).toBe(true);
    expect(el('cancel').disabled).toBe(false);

    await settled();
    dialog!.say('Checking your library: 100 of 300 files…');
    expect(el('message').textContent).toBe('Checking your library: 100 of 300 files…');

    finish({ message: 'This deletes 7 files.', confirmText: 'Delete 7' });
    await settled();
    expect(el('message').textContent).toBe('This deletes 7 files.');
    expect(el('message').classList.contains('is-checking')).toBe(false);
    expect(el('confirm').textContent).toBe('Delete 7');
    expect(el('confirm').disabled).toBe(false);
    api.resolveConfirmDialog(true);
    expect(await answer).toBe(true);
  });

  it('closes by itself when there is nothing to ask, or the check breaks', async () => {
    expect(await api.showConfirmAfterCheck(ask, async () => null)).toBe(false);
    expect(el('overlay').classList.contains('hidden')).toBe(true);
    expect(await api.showConfirmAfterCheck(ask, () => Promise.reject(new Error('no')))).toBe(false);
    expect(el('overlay').classList.contains('hidden')).toBe(true);
  });

  it('a cancelled check never touches the dialog that came after it', async () => {
    let finish: (found: Found) => void = () => {};
    let dialog: Dialog | null = null;
    const first = api.showConfirmAfterCheck(ask, (given) => {
      dialog = given;
      return new Promise((done) => (finish = done));
    });
    await settled();
    api.resolveConfirmDialog(false);
    expect(await first).toBe(false);
    expect(dialog!.open()).toBe(false);

    void api.showConfirmDialog({ title: 'Other', message: 'Something else?', confirmText: 'Yes' });
    expect(el('confirm').disabled).toBe(false);
    expect(el('message').classList.contains('is-checking')).toBe(false);
    dialog!.say('late');
    finish({ message: 'late', confirmText: 'late' });
    await settled();
    expect(el('message').textContent).toBe('Something else?');
    expect(el('confirm').textContent).toBe('Yes');
  });
});
