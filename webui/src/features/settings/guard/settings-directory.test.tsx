/**
 * core/settings_directory.json: what each key of /api/settings is called on
 * this page and which values it takes. The server has the keys and no words
 * for them; an AI that is asked to change a setting (/api/v1/settings/areas)
 * finds it by the words a person reads here.
 *
 * It is GENERATED from the page, like manifest.json, which says which control
 * saves which key. To record it again after a setting was added or renamed
 * (record manifest.json first, see settings-guard.test.tsx):
 *
 *   SETTINGS_GUARD=write npx vitest run src/features/settings/guard/settings-directory.test.tsx
 */

import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { expect, it, vi } from 'vitest';

import type { Json } from './backend';
import type { ControlEntry, Scenario } from './engine';

import { SCENARIOS } from './scenarios';
import { WRITE, manifest } from './suite';

const PATH = join(
  dirname(fileURLToPath(import.meta.url)),
  '../../../../../core/settings_directory.json',
);

interface Entry {
  label?: string;
  help?: string;
  type: string;
  options?: string[];
  min?: number;
  max?: number;
}

/** choices that are this server's own (its profiles, its folders), not the page's */
const OWN_CHOICES = [
  'lidarr_compat.profile_id',
  'music_assistant.source_instance',
  'seerr_compat.profile_id',
];

const typeOf = (value: Json) =>
  Array.isArray(value) ? 'list' : value === null ? 'null' : typeof value;
const words = (el: Element | null | undefined) =>
  (el?.textContent ?? '').replace(/\s+/g, ' ').trim();

/** the keys a control saves, each with the value it sent */
function saved(entry: Pick<ControlEntry, 'saves'>): Array<[string, Json]> {
  return Object.entries(entry.saves?.settings ?? {}).flatMap(([section, values]) =>
    values && typeof values === 'object' && !Array.isArray(values)
      ? Object.entries(values).map(([key, value]) => [`${section}.${key}`, value] as [string, Json])
      : [[section, values as Json] as [string, Json]],
  );
}

/** what the page says about a control: its row's words, or its own */
function describe(el: HTMLElement): Omit<Entry, 'type'> {
  const row = el.closest('[data-row]');
  const own = el.id ? document.querySelector(`label[for="${el.id}"]`) : null;
  const label =
    words(own) ||
    el.getAttribute('aria-label') ||
    words(el.closest('label')) ||
    words(row?.querySelector('label, span'));
  const help = words(row?.querySelector('[class*="rowHelp"]'));
  const out: Omit<Entry, 'type'> = {};
  if (label) out.label = label;
  // "4 of 6 tags written" is how it stands, not what it does
  if (help && help !== label && !/\d+ (of|tags)/.test(help)) out.help = help;
  if (el instanceof HTMLSelectElement)
    out.options = [...el.options].filter((o) => !o.disabled).map((o) => o.value);
  for (const limit of ['min', 'max'] as const) {
    const value = el.getAttribute(limit);
    if (value && !Number.isNaN(Number(value))) out[limit] = Number(value);
  }
  return out;
}

async function onPage(scenario: Scenario) {
  vi.resetModules();
  const { backend } = await import('./backend');
  const { find } = await import('./driver');
  const { scenarioState } = await import('./engine');
  const { installWorld, mountPage, page, uninstallWorld } = await import('./harness');
  installWorld();
  try {
    backend.set(scenarioState(scenario));
    await mountPage(scenario.side);
    return Object.entries(manifest.controls)
      .filter(([, entry]) => entry.scenario === scenario.name && entry.saves?.settings)
      .map(([, entry]) => ({ entry, el: find(page(), entry) }))
      .map(({ entry, el }) => ({ entry, said: el ? describe(el) : {} }));
  } finally {
    uninstallWorld();
  }
}

it('core/settings_directory.json says what the page says', async () => {
  const found = new Map<string, Entry>();
  for (const scenario of SCENARIOS)
    for (const { entry, said } of await onPage(scenario)) {
      const keys = saved(entry);
      for (const [key, value] of keys) {
        // a control that saves other keys along with its own describes its own
        const own = keys.length === 1 || (entry.shows ?? []).includes(key);
        if (found.has(key) && !own) continue;
        const had = found.get(key);
        if (had?.label && keys.length > 1) continue;
        const next: Entry = { ...(own ? said : {}), type: typeOf(value) };
        // the choices are the control's own words where it saves a yes or no
        if (OWN_CHOICES.includes(key) || !['string', 'number'].includes(next.type))
          delete next.options;
        found.set(key, next);
      }
    }
  for (const composite of Object.values(manifest.composites))
    for (const step of composite.steps)
      for (const [key, value] of saved({ saves: step.sent }))
        if (!found.has(key)) found.set(key, { label: composite.what, type: typeOf(value) });
  const next = `${JSON.stringify(Object.fromEntries([...found].sort(([a], [b]) => (a < b ? -1 : 1))), null, 2)}\n`;
  if (WRITE) writeFileSync(PATH, next);
  expect(
    // git writes it with \r\n on windows
    existsSync(PATH) && readFileSync(PATH, 'utf8').replaceAll('\r\n', '\n') === next,
    'the page has a setting that core/settings_directory.json has not, or names one differently: record it again (see the head of this file)',
  ).toBe(true);
}, 300_000);
