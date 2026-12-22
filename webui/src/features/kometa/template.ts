import { ReviewError } from './errors';

/** what a definition holds once Kometa has filled its templates in. the same
 *  steps as apply_template in Kometa's modules/meta.py: a variable that's
 *  optional and not given takes the setting it's in with it, so a template's
 *  spare builders aren't the definition's. what only a run can tell (a
 *  condition, today's date) is said to be unsure, never guessed. */

export type Fields = Map<string, unknown>;
export const fields = (value: unknown): Fields => (value instanceof Map ? value : new Map());
export const list = (value: unknown): unknown[] =>
  value == null ? [] : Array.isArray(value) ? value : [value];

/** about the template itself, never a setting of the collection */
const MACHINERY = new Set([
  'default',
  'optional',
  'conditionals',
  'move_prefix',
  'move_collection_prefix',
]);
const NEVER_FILLED = new Set(['name', 'name_format', 'summary_format']);
const MAX_TEXT = 4000;
const PASSES = 8;

export interface Template {
  body: Fields;
  /** template_variables given where its file is asked for */
  given: Fields;
}
export interface Filled {
  /** settings it has */
  set: Fields;
  /** settings a run decides, or decides the value of */
  unsure: Fields;
  /** template settings it doesn't use: their optional variable isn't given */
  unused: string[];
  /** a template isn't here, or a setting's own name isn't known: there can be more */
  blind: boolean;
  /** templates that weren't found once */
  missing: number;
}
type State = 'set' | 'gone' | 'unsure';
type Settled = [State, unknown];

/** shared by one review: every definition can use a big template */
export class Budget {
  private left = 1_000_000;
  spend(n = 1) {
    if ((this.left -= n) < 0)
      throw new ReviewError(
        'Too many template settings to work out. Select a smaller configuration.',
      );
  }
}

class Variables {
  readonly known: Fields = new Map();
  readonly optional = new Set<string>();
  readonly open = new Set<string>();
  constructor(
    private budget: Budget,
    private loose: boolean,
  ) {}

  text(raw: string, method: string): Settled {
    if (!raw.includes('<<')) return ['set', raw];
    if (raw.length > MAX_TEXT) return ['unsure', raw];
    let text = raw;
    for (let pass = 0; pass < PASSES; pass++) {
      this.budget.spend(1 + text.length / 100);
      let state = 'set' as State;
      let whole: Settled | undefined;
      const next = text.replace(/<<([^<>]+)>>/g, (all, ref: string) => {
        const [, stem, sign, by] = /^(.*?)(?:([+-])(\d+))?$/s.exec(ref)!;
        const name = this.known.has(stem) ? stem : stem.replace(/_encoded$/, '');
        const filled =
          !NEVER_FILLED.has(name) &&
          !(name === 'key_name' && (method === 'name' || method === 'summary'));
        if (this.optional.has(name) && !this.known.has(name)) state = 'gone';
        else if (!filled || this.open.has(name) || !this.known.has(name)) {
          if (state === 'set') state = 'unsure';
        } else {
          const value = this.known.get(name);
          if (sign) {
            const sum = Number(value) + Number(by) * (sign === '-' ? -1 : 1);
            if (Number.isInteger(sum)) return String(sum);
            if (state === 'set') state = 'unsure';
          } else if (all === text && typeof value !== 'string') whole = ['set', value];
          else if (value instanceof Map || Array.isArray(value)) {
            if (state === 'set') state = 'unsure';
          } else return stem === name ? String(value) : encodeURIComponent(String(value));
        }
        return all;
      });
      if (state === 'gone') return [this.loose ? 'unsure' : 'gone', raw];
      if (state === 'unsure') return ['unsure', raw];
      if (whole) return whole;
      if (next.length > MAX_TEXT) return ['unsure', raw];
      if (next === text) break;
      text = next;
    }
    return [text.includes('<<') ? 'unsure' : 'set', text];
  }

  settle(value: unknown, method: string): Settled {
    this.budget.spend();
    if (typeof value === 'string') return this.text(value, method);
    if (Array.isArray(value)) {
      const all = value.map((v) => this.settle(v, method));
      const kept = all.filter(([state]) => state !== 'gone');
      if (!kept.length && value.length) return ['gone', value];
      // one item that's sure is enough for the setting to be there
      const sure = !kept.length || kept.some(([state]) => state === 'set');
      return [sure ? 'set' : 'unsure', kept.map(([, v]) => v)];
    }
    if (value instanceof Map) {
      const out: Fields = new Map();
      let unsure = false;
      let gone = 0;
      for (const [key, v] of value as Map<unknown, unknown>) {
        const [keyState, name] = this.text(String(key), method);
        const [state, settled] = keyState === 'gone' ? [keyState, v] : this.settle(v, method);
        if (state === 'gone') gone++;
        else out.set(String(name), settled);
        unsure ||= keyState === 'unsure' || state === 'unsure';
      }
      if (gone && !out.size) return ['gone', value];
      // what it was asked for could be the part that went
      return [unsure || gone ? 'unsure' : 'set', out];
    }
    return ['set', value];
  }
}

/** the order Kometa takes them in: the config's win, then the call's, the
 *  template file's, the definition's own, and the template's defaults */
function variablesFor(
  template: Template,
  call: Fields,
  own: Fields,
  config: Fields,
  names: Fields,
  budget: Budget,
  loose: boolean,
) {
  const vars = new Variables(budget, loose);
  const defaults: Fields = new Map(fields(template.body.get('default')));
  const conditions = new Set(fields(template.body.get('conditionals')).keys());
  const late = new Set<string>();
  const inputs: [Fields, boolean][] = [
    [new Map([...call, ...names]), false],
    [template.given, false],
    [own, false],
    [config, true],
  ];
  for (const [input, wins] of inputs) {
    for (const [key, value] of input) {
      budget.spend();
      if (key === 'name' && input === inputs[0][0]) continue;
      if (key === 'conditionals') for (const k of fields(value).keys()) late.add(k);
      else if (key === 'default') for (const [k, v] of fields(value)) defaults.set(k, v);
      else if (value == null) {
        vars.optional.add(key);
        vars.known.delete(key);
      } else if (wins || !vars.known.has(key)) vars.known.set(key, value);
    }
  }
  for (const key of late) conditions.add(key);
  for (const key of conditions) if (!vars.known.has(key)) vars.open.add(key);
  for (const [key, value] of defaults)
    if (!vars.known.has(key) && !vars.optional.has(key) && !conditions.has(key))
      vars.known.set(key, value);
  for (const op of list(template.body.get('optional'))) {
    const key = String(op);
    if (!vars.known.has(key) && !conditions.has(key)) vars.optional.add(key);
  }
  // what a run fills in itself
  for (const key of [
    'current_year',
    'current_month',
    'current_day',
    'library_type',
    'library_typeU',
  ])
    vars.open.add(key);
  return vars;
}

export function fill(
  name: string,
  body: Fields,
  templates: Map<string, Template | null>,
  config: Fields,
  {
    library,
    budget,
    loose = false,
  }: {
    library: string;
    budget: Budget;
    /** a dynamic set gives its templates variables of its own for each title */
    loose?: boolean;
  },
): Filled {
  const out: Filled = {
    set: new Map(body),
    unsure: new Map(),
    unused: [],
    blind: false,
    missing: 0,
  };
  const unused = new Set<string>();
  for (const raw of list(body.get('template'))) {
    const call = typeof raw === 'string' ? new Map([['name', raw as unknown]]) : fields(raw);
    const template = templates.get(String(call.get('name')));
    if (!template) {
      out.missing++;
      out.blind = true;
      continue;
    }
    const title = body.get('name') ?? template.body.get('name') ?? name;
    const names: Fields = new Map<string, unknown>([
      ['collection_name', title],
      ['playlist_name', title],
      ['overlay_name', title],
      ['mapping_name', name],
      ...(library ? ([['library_name', library]] as [string, unknown][]) : []),
    ]);
    const vars = variablesFor(
      template,
      call,
      fields(body.get('variables')),
      config,
      names,
      budget,
      loose,
    );
    for (const [key, value] of template.body) {
      if (MACHINERY.has(key) || body.has(key)) continue;
      const [keyState, settledKey] = vars.text(key, key);
      const method = String(settledKey);
      if (keyState === 'unsure') {
        out.blind = true;
        continue;
      }
      if (keyState === 'gone' || body.has(method)) continue;
      // the first template that has it wins
      if (out.set.has(method) || out.unsure.has(method)) continue;
      const [state, settled] = vars.settle(value, method);
      if (state === 'gone') unused.add(method);
      else (state === 'set' ? out.set : out.unsure).set(method, settled);
    }
  }
  out.unused = [...unused].filter((k) => !out.set.has(k) && !out.unsure.has(k));
  return out;
}
