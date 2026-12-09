/**
 * more libraries like the secondary one (#2332): classical, karaoke, the
 * obscure stuff no metadata source knows. each is a name, a folder and its
 * own rules, saved in order under library.extra_libraries. the secondary
 * library is asked first, then these top to bottom, and the first one whose
 * rules match takes the album (core/library_rules.py).
 *
 * each folder joins the additional music libraries the same way the
 * secondary one does (#2473), and owned albums move only from Preview, then
 * Move.
 */

import { useEffect, useRef, useState } from 'react';

import type { SettingsStore } from '../settings-store';

import { Btn, Card, Row, SectionLabel, Switch, TextField } from '../ui';
import s from '../ui/settings.module.css';
import {
  LibPath,
  checkAttrs,
  shell,
  toast,
  useLoadedDraft,
  useLoads,
  useSettings,
} from './library-card';
import {
  type Item,
  type MoveResult,
  moveAlbums,
  moveNotes,
  previewMove,
} from './library-secondary';
import { text } from './source-panels';

export const EXTRA_KEY = 'extra_libraries';

export type ExtraLibrary = {
  id: string;
  enabled: boolean;
  name: string;
  path: string;
  genres: string;
  keywords: string;
  unmatched: boolean;
  match_holiday: boolean;
};

type Check = { checked?: boolean; hidden?: boolean; server?: string; folder?: string };
type Status = { id: string; problem?: string };

/** as many as the server takes (core/library_rules.py MAX_EXTRA) */
export const MAX_EXTRA = 20;

/** the presets "Add" offers. holiday music is the secondary library's own
 *  rule, here for a second holiday folder */
export const PRESETS: Array<{ key: string; label: string; make: Partial<ExtraLibrary> }> = [
  { key: 'classical', label: 'Classical', make: { name: 'Classical', genres: 'classical' } },
  { key: 'karaoke', label: 'Karaoke', make: { name: 'Karaoke', keywords: 'karaoke' } },
  { key: 'underground', label: 'Underground', make: { name: 'Underground', unmatched: true } },
  { key: 'holiday', label: 'Holiday', make: { name: 'Holiday', match_holiday: true } },
  { key: 'library', label: 'Empty', make: { name: 'New library' } },
];

const WHY: Record<string, string> = {
  holiday: 'holiday music',
  genre: 'genre',
  keyword: 'word',
  unmatched: 'no metadata match',
};

/** an id as the server reads it (core/library_rules.py _slug) */
export function slug(value: string): string {
  return value
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 40);
}

/** the saved list as the card shows it; anything that isn't a library is left
 *  out, and a repeated id gets the same suffix the server gives it */
export function extraLibraries(library: Record<string, unknown>): ExtraLibrary[] {
  const raw = library[EXTRA_KEY];
  if (!Array.isArray(raw)) return [];
  const seen = new Set(['secondary']);
  return raw
    .filter((r): r is Record<string, unknown> => !!r && typeof r === 'object')
    .map((r, i) => {
      let id = slug(text(r.id)) || `library-${i + 2}`;
      while (seen.has(id)) id += '-x';
      seen.add(id);
      return { r, id };
    })
    .map(({ r, id }) => ({
      id,
      enabled: r.enabled === true,
      name: text(r.name),
      path: text(r.path),
      genres: text(r.genres),
      keywords: text(r.keywords),
      unmatched: r.unmatched === true,
      match_holiday: r.match_holiday === true,
    }));
}

/** a new library from a preset, with an id no other library has */
export function newLibrary(key: string, taken: string[]): ExtraLibrary {
  const preset = PRESETS.find((p) => p.key === key) ?? PRESETS[PRESETS.length - 1];
  let id = preset.key;
  for (let n = 2; taken.includes(id) || id === 'secondary'; n += 1) id = `${preset.key}-${n}`;
  return {
    id,
    enabled: true,
    name: '',
    path: '',
    genres: '',
    keywords: '',
    unmatched: false,
    match_holiday: false,
    ...preset.make,
  };
}

/** the list with one library moved by ``step`` places */
export function moved<T>(list: T[], index: number, step: number): T[] {
  const to = index + step;
  if (to < 0 || to >= list.length) return list;
  const next = [...list];
  [next[index], next[to]] = [next[to], next[index]];
  return next;
}

export function ExtraLibraries({
  store,
  onFolder,
}: {
  store: SettingsStore;
  /** a folder joins the additional music libraries in place of ``replaces``
   *  (#2473); true when it was added */
  onFolder?: (path: string, replaces: string | null) => boolean;
}) {
  const settings = useSettings(store);
  const loads = useLoads(store);
  const list = extraLibraries((settings.library || {}) as Record<string, unknown>);
  const [checks, setChecks] = useState<Record<string, Check>>({});
  const [problems, setProblems] = useState<Record<string, string>>({});
  const save = (next: ExtraLibrary[]) => store.set('library', EXTRA_KEY, next);
  const saved = JSON.stringify(list);

  // what the server makes of the saved list: each library's problem (a
  // folder another library or another part of SoulSync uses) and its last
  // check. asked again a moment after each change, once it is saved
  const asked = useRef(false);
  useEffect(() => {
    if (!loads) return;
    let live = true;
    // at once on a load, a moment after a change so typing is not chased
    const wait = asked.current ? 600 : 0;
    asked.current = true;
    const timer = setTimeout(() => {
      // with autosave on the change saves now, then is asked about. with it
      // off (or the page still filling) nothing saves until the save
      // button: the server says what it makes of the list as saved
      const w = shell() as ReturnType<typeof shell> & {
        _settingsAutosaveOff?: boolean;
        _settingsLoadFailed?: boolean;
        _suppressSettingsAutoSave?: boolean;
      };
      const autosaves = !(
        w._settingsAutosaveOff === true ||
        w._settingsLoadFailed ||
        w._suppressSettingsAutoSave
      );
      void (autosaves ? store.flush() : Promise.resolve(true))
        .then(() => fetch('/api/secondary-library'))
        .then((r) => r.json() as Promise<{ checks?: Record<string, Check>; libraries?: Status[] }>)
        .then((data) => {
          if (!live) return;
          setChecks(data.checks || {});
          setProblems(
            Object.fromEntries((data.libraries || []).map((l) => [l.id, l.problem || ''])),
          );
        })
        .catch(() => undefined);
    }, wait);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [loads, saved]); // eslint-disable-line react-hooks/exhaustive-deps

  // the latest list, for a row's change: two quick edits never undo each other
  const latest = () =>
    extraLibraries((store.getState().settings.library || {}) as Record<string, unknown>);
  const change = (id: string, patch: Partial<ExtraLibrary>) =>
    save(latest().map((lib) => (lib.id === id ? { ...lib, ...patch } : lib)));

  return (
    <>
      <SectionLabel
        title="More libraries"
        hint="Classical, karaoke, music no source knows: each in a folder of its own"
      />
      <Card id="extra-libraries">
        <p className={s.cardFoot}>
          Each album is checked against the secondary library first, then these from the top. The
          first one whose rules match takes it. An album you already have stays where its files are.
        </p>
        {list.map((lib, index) => (
          <ExtraLibraryRow
            key={lib.id}
            store={store}
            lib={lib}
            first={index === 0}
            last={index === list.length - 1}
            check={checks[lib.id]}
            problem={problems[lib.id]}
            onFolder={onFolder}
            onChange={(patch) => change(lib.id, patch)}
            onMove={(step) => {
              const now = latest();
              save(
                moved(
                  now,
                  now.findIndex((l) => l.id === lib.id),
                  step,
                ),
              );
            }}
            onRemove={() => save(latest().filter((l) => l.id !== lib.id))}
          />
        ))}
        <Row
          label="Add a library"
          help="Pick a starting point. You can change every rule after."
          id="extra-libraries-add"
          warn={
            list.length >= MAX_EXTRA ? `That is the most there can be: ${MAX_EXTRA}.` : undefined
          }
        >
          {PRESETS.map((preset) => (
            <Btn
              small
              key={preset.key}
              icon="plus"
              id={`extra-library-add-${preset.key}`}
              disabled={list.length >= MAX_EXTRA}
              onClick={() => {
                const now = latest();
                save([
                  ...now,
                  newLibrary(
                    preset.key,
                    now.map((l) => l.id),
                  ),
                ]);
              }}
            >
              {preset.label}
            </Btn>
          ))}
        </Row>
      </Card>
    </>
  );
}

function ExtraLibraryRow({
  store,
  lib,
  first,
  last,
  check,
  problem,
  onFolder,
  onChange,
  onMove,
  onRemove,
}: {
  store: SettingsStore;
  lib: ExtraLibrary;
  first: boolean;
  last: boolean;
  check?: Check;
  /** what the server says stops it working, as saved */
  problem?: string;
  onFolder?: (path: string, replaces: string | null) => boolean;
  onChange: (patch: Partial<ExtraLibrary>) => void;
  onMove: (step: number) => void;
  onRemove: () => void;
}) {
  const loads = useLoads(store);
  const at = (part: string) => `extra-library-${lib.id}-${part}`;
  const label = lib.name || 'This library';
  const name = useLoadedDraft(store, lib.name, (raw) => onChange({ name: raw.trim() }));
  const genres = useLoadedDraft(store, lib.genres, (raw) => onChange({ genres: raw }));
  const keywords = useLoadedDraft(store, lib.keywords, (raw) => onChange({ keywords: raw }));
  const [plan, setPlan] = useState<{ busy: boolean; items: Item[] | null; say: string }>({
    busy: false,
    items: null,
    say: '',
  });
  const noRule = !lib.genres.trim() && !lib.keywords.trim() && !lib.unmatched && !lib.match_holiday;

  // the folder joins the additional music libraries, one row per library
  // however it was typed (#2473)
  const added = useRef<string | null>(null);
  useEffect(() => {
    if (!loads || !lib.enabled || !onFolder) return;
    const path = lib.path.trim();
    const took = onFolder(path, added.current);
    added.current = took ? path : null;
  }, [loads, lib.enabled, lib.path]); // eslint-disable-line react-hooks/exhaustive-deps

  async function move(apply: boolean) {
    setPlan((p) => ({ ...p, busy: true }));
    try {
      let data: MoveResult;
      if (apply) {
        // only what the preview showed; the server refuses the rest
        const ids = (plan.items || []).filter((i) => i.action === 'move').map((i) => i.album_id);
        data = await moveAlbums({ album_ids: ids, library: lib.id }, (done, total) =>
          setPlan((p) => ({ ...p, say: `Moving: ${done} of ${total} done.` })),
        );
      } else {
        // the rules on screen are the rules previewed
        await store.flush();
        data = await previewMove({ library: lib.id });
      }
      const items = data.items || [];
      if (!apply) {
        const todo = data.to_move || 0;
        setPlan({
          busy: false,
          items,
          say: todo
            ? `${todo} album${todo === 1 ? '' : 's'} would move to ${label}.`
            : 'Nothing to move: no album in your main library matches.',
        });
        return;
      }
      const done = data.moved || 0;
      setPlan({
        busy: false,
        items,
        say:
          `Moved ${done} album${done === 1 ? '' : 's'}.` +
          (data.failed ? ` ${data.failed} failed, see below.` : '') +
          moveNotes(data) +
          ' Your media server was asked to rescan.',
      });
      toast(`Moved ${done} album${done === 1 ? '' : 's'} to ${label}`, 'success');
    } catch (error) {
      setPlan({
        busy: false,
        items: null,
        say: 'Could not move: ' + (error instanceof Error ? error.message : String(error)),
      });
    }
  }

  async function confirmMove() {
    const todo = (plan.items || []).filter((i) => i.action === 'move').length;
    const confirm = shell().showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: `Move ${todo} album${todo === 1 ? '' : 's'} to ${label}?`,
        message:
          'Each album folder moves to the same place inside this library folder. Nothing is overwritten, and your media server is asked to rescan.',
        confirmText: 'Move',
        cancelText: 'Not now',
      });
      if (!ok) return;
    }
    await move(true);
  }

  async function confirmRemove() {
    const confirm = shell().showConfirmDialog;
    if (confirm) {
      const ok = await confirm({
        title: `Remove ${label}?`,
        message:
          'New downloads stop going to its folder. Nothing on disk moves now, and the folder stays in your additional music libraries. From then on Reorganize files its albums like any other music folder: into your Music Library Folder. To keep them here, turn the library off instead.',
        confirmText: 'Remove',
        cancelText: 'Keep it',
      });
      if (!ok) return;
    }
    onRemove();
  }

  const toMove = (plan.items || []).filter((i) => i.action === 'move').length;

  return (
    <div data-extra-library={lib.id}>
      {check?.hidden ? (
        <div className={s.rowSay} data-tone="bad" role="alert" id={at('hidden')}>
          {`${(check.server || 'Your media server').replace(/^\w/, (c) => c.toUpperCase())} returned none of the music in ${check.folder}. Give SoulSync's account access to that library again.`}
        </div>
      ) : null}
      <Row
        label={label}
        htmlFor={at('enabled')}
        help="File the albums its rules match in its own folder."
      >
        <Btn
          small
          iconOnly
          icon="up"
          aria-label={`Ask ${label} sooner`}
          id={at('up')}
          disabled={first}
          onClick={() => onMove(-1)}
        />
        <Btn
          small
          iconOnly
          icon="down"
          aria-label={`Ask ${label} later`}
          id={at('down')}
          disabled={last}
          onClick={() => onMove(1)}
        />
        <Btn
          small
          kind="ghost"
          iconOnly
          icon="x"
          aria-label={`Remove ${label}`}
          id={at('remove')}
          onClick={() => void confirmRemove()}
        />
        <Switch
          id={at('enabled')}
          checked={lib.enabled}
          onChange={(event) => onChange({ enabled: event.target.checked })}
        />
      </Row>
      <Row
        wide
        sub
        off={!lib.enabled}
        label="Folder"
        htmlFor={at('path')}
        help="Outside your music library folder and the other library folders. Files keep your naming template."
      >
        <LibPath
          store={store}
          id={at('path')}
          check={checkAttrs('music', `${label} folder`)}
          placeholder={`/music-${lib.id}`}
          value={lib.path}
          onChange={(v) => onChange({ path: v })}
        />
      </Row>
      <Row sub field off={!lib.enabled} label="Name" htmlFor={at('name')}>
        <TextField
          id={at('name')}
          placeholder="Classical"
          value={name.value}
          onChange={(event) => name.onChange(event.target.value)}
        />
      </Row>
      <Row
        sub
        field
        off={!lib.enabled}
        label="Genre is"
        htmlFor={at('genres')}
        help="Words split by | or commas. Checks the album's genres and the artist's main genre, and their parent genres, so classical also takes baroque and opera."
      >
        <TextField
          id={at('genres')}
          wide
          placeholder="classical"
          value={genres.value}
          onChange={(event) => genres.onChange(event.target.value)}
        />
      </Row>
      <Row
        sub
        field
        off={!lib.enabled}
        label="Words"
        htmlFor={at('keywords')}
        help="Whole words in the album title, the album artist or a genre, like karaoke|instrumental."
      >
        <TextField
          id={at('keywords')}
          wide
          placeholder="karaoke|instrumental"
          value={keywords.value}
          onChange={(event) => keywords.onChange(event.target.value)}
        />
      </Row>
      <Row
        sub
        off={!lib.enabled}
        label="No metadata match"
        htmlFor={at('unmatched')}
        help="Albums no metadata source knows: no id on the album or its tracks, and both MusicBrainz and your primary metadata source have looked and found nothing. Albums enrichment has not reached yet wait. Also anything filed under Unknown Artist."
      >
        <Switch
          id={at('unmatched')}
          checked={lib.unmatched}
          onChange={(event) => onChange({ unmatched: event.target.checked })}
        />
      </Row>
      <Row
        sub
        off={!lib.enabled}
        label="Holiday music"
        htmlFor={at('holiday')}
        help="The same holiday rule as the secondary library."
        warn={
          lib.enabled && noRule
            ? 'No rule is on, so nothing goes to this folder.'
            : lib.enabled && !lib.path.trim()
              ? 'Set a folder first.'
              : lib.enabled && problem
                ? `Off until fixed: ${problem}.`
                : undefined
        }
      >
        <Switch
          id={at('holiday')}
          checked={lib.match_holiday}
          onChange={(event) => onChange({ match_holiday: event.target.checked })}
        />
      </Row>
      <Row
        sub
        off={!lib.enabled}
        label="Albums you already have"
        help="Move the albums in your music library folder that this library takes. You see the list first."
      >
        <Btn
          small
          id={at('preview')}
          busy={plan.busy}
          disabled={!lib.enabled}
          onClick={() => void move(false)}
        >
          Preview
        </Btn>
        {toMove ? (
          <Btn
            small
            kind="primary"
            id={at('move')}
            busy={plan.busy}
            onClick={() => void confirmMove()}
          >
            Move {toMove}
          </Btn>
        ) : null}
      </Row>
      <div className={s.rowSay} id={at('plan')} role="status" hidden={!plan.say}>
        {plan.say}
        {plan.items && plan.items.length ? (
          <ul>
            {plan.items.slice(0, 50).map((item) => (
              <li key={item.album_id}>
                {item.artist}: {item.title} ({WHY[item.why] || item.why})
                {item.action === 'move' || item.action === 'moved' ? '' : `: ${item.action}`}
              </li>
            ))}
            {plan.items.length > 50 ? <li>and {plan.items.length - 50} more</li> : null}
          </ul>
        ) : null}
      </div>
    </div>
  );
}
