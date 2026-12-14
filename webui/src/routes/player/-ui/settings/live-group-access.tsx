/**
 * Who sees which live tv channel groups (#2696): the lineup's own groups
 * (the playlist's group-title) down the side, the permission templates
 * across, and a column for any profile with its own rule. A cell is Allow,
 * Deny or not set; a column with any Allow shows only its allowed groups,
 * and Deny always wins. A profile with no rule anywhere sees every channel,
 * so an install that never sets this works as before. Applied on the server
 * to the guide, search, favorites, tuning and the stream itself. Each column
 * says how many channels it leaves.
 */

import { useEffect, useMemo, useState } from 'react';

import {
  fetchGroupAccess,
  saveGroupAccess,
  type GroupAccess,
  type GroupRule,
  type GroupRules,
} from '../../-lib/live';
import g from './live-group-access.module.css';
import p from './settings.module.css';

type Cell = 'allow' | 'deny' | null;

const NEXT: Record<string, Cell> = { none: 'allow', allow: 'deny', deny: null };

function cellOf(rule: GroupRule | undefined, group: string): Cell {
  const k = group.toLowerCase();
  if (rule?.deny.some((x) => x.toLowerCase() === k)) return 'deny';
  if (rule?.allow.some((x) => x.toLowerCase() === k)) return 'allow';
  return null;
}

function setCell(rule: GroupRule | undefined, group: string, to: Cell): GroupRule {
  const k = group.toLowerCase();
  const allow = (rule?.allow ?? []).filter((x) => x.toLowerCase() !== k);
  const deny = (rule?.deny ?? []).filter((x) => x.toLowerCase() !== k);
  if (to === 'allow') allow.push(group);
  if (to === 'deny') deny.push(group);
  return { allow, deny };
}

export function LiveGroupAccess() {
  const [data, setData] = useState<GroupAccess | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [find, setFind] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    void fetchGroupAccess()
      .then(setData)
      .catch((e: unknown) =>
        setError(e instanceof Error ? e.message : 'The rules could not be read.'),
      );
  }, []);

  const save = async (rules: GroupRules) => {
    setBusy(true);
    setError(null);
    try {
      setData(await saveGroupAccess(rules));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'That was not saved.');
    } finally {
      setBusy(false);
    }
  };

  const columns = useMemo(() => {
    if (!data) return [];
    const templates = data.templates.map((t) => ({
      kind: 'templates' as const,
      id: String(t.id),
      name: t.name,
      sees: t.sees,
      note: `${data.profiles.filter((p) => p.template_id === t.id).length} profiles`,
    }));
    const own = data.profiles
      .filter((p) => data.rules.profiles[String(p.id)])
      .map((p) => ({
        kind: 'profiles' as const,
        id: String(p.id),
        name: p.name,
        sees: p.sees,
        note: 'own rule',
      }));
    return [...templates, ...own];
  }, [data]);

  if (!data) {
    return (
      <div className={p.card}>
        <div className={p.liveBody}>
          <h3 className={p.liveTitle}>Who sees which groups</h3>
          <p className={p.quiet}>{error || 'Reading the lineup’s groups…'}</p>
        </div>
      </div>
    );
  }

  const groups = data.groups.filter(
    (gr) => gr.name && gr.name.toLowerCase().includes(find.trim().toLowerCase()),
  );
  const flip = (col: (typeof columns)[number], group: string) => {
    const rules: GroupRules = {
      templates: { ...data.rules.templates },
      profiles: { ...data.rules.profiles },
    };
    const now = cellOf(rules[col.kind][col.id], group) ?? 'none';
    rules[col.kind][col.id] = setCell(rules[col.kind][col.id], group, NEXT[now]);
    void save(rules);
  };
  const addProfile = (id: string) => {
    if (!id) return;
    void save({
      templates: data.rules.templates,
      profiles: { ...data.rules.profiles, [id]: { allow: [], deny: [] } },
    });
  };
  const dropProfile = (id: string) => {
    const profiles = { ...data.rules.profiles };
    delete profiles[id];
    void save({ templates: data.rules.templates, profiles });
  };
  const withoutOwn = data.profiles.filter((pr) => !data.rules.profiles[String(pr.id)]);

  return (
    <div className={p.card}>
      <div className={p.liveBody}>
        <h3 className={p.liveTitle}>Who sees which groups</h3>
        <p className={p.liveLead}>
          Give each permission template the lineup groups it may watch. A column with any Allow
          shows only those groups; Deny always wins, even for a channel in an allowed group too. A
          profile with no rule here sees every channel. Viewers&rsquo; own filters only narrow this.
        </p>
        {error ? <p className={p.liveError}>{error}</p> : null}
        {data.groups.some((gr) => gr.name) ? (
          <>
            <input
              type="search"
              className={p.field}
              placeholder="Find a group…"
              aria-label="Find a group"
              value={find}
              onChange={(e) => setFind(e.target.value)}
              data-nav
            />
            <div className={g.wrap}>
              <table className={g.table} aria-busy={busy}>
                <thead>
                  <tr>
                    <th scope="col">Group</th>
                    {columns.map((c) => (
                      <th key={`${c.kind}-${c.id}`} scope="col">
                        <span className={g.colName}>{c.name}</span>
                        <span className={g.colNote}>
                          {c.note} · sees {c.sees} of {data.channels}
                        </span>
                        {c.kind === 'profiles' ? (
                          <button
                            type="button"
                            className={g.drop}
                            onClick={() => dropProfile(c.id)}
                            aria-label={`Remove ${c.name}'s own rule`}
                            data-nav
                          >
                            ×
                          </button>
                        ) : null}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {groups.map((gr) => (
                    <tr key={gr.name}>
                      <th scope="row">
                        {gr.name} <span className={g.count}>{gr.channels}</span>
                      </th>
                      {columns.map((c) => {
                        const cell = cellOf(data.rules[c.kind][c.id], gr.name);
                        return (
                          <td key={`${c.kind}-${c.id}`}>
                            <button
                              type="button"
                              className={g.cell}
                              data-cell={cell ?? 'none'}
                              disabled={busy}
                              onClick={() => flip(c, gr.name)}
                              aria-label={`${c.name}, ${gr.name}: ${cell ?? 'not set'}`}
                              data-nav
                            >
                              {cell === 'allow' ? 'Allow' : cell === 'deny' ? 'Deny' : '—'}
                            </button>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {withoutOwn.length ? (
              <label className={g.add}>
                Give a profile its own rule
                <select
                  className={p.field}
                  value=""
                  onChange={(e) => addProfile(e.target.value)}
                  disabled={busy}
                  data-nav
                >
                  <option value="">Pick a profile…</option>
                  {withoutOwn.map((pr) => (
                    <option key={pr.id} value={String(pr.id)}>
                      {pr.name}
                    </option>
                  ))}
                </select>
              </label>
            ) : null}
          </>
        ) : (
          <p className={p.quiet}>
            The lineup has no groups: a playlist&rsquo;s group-title gives them.
          </p>
        )}
      </div>
    </div>
  );
}
