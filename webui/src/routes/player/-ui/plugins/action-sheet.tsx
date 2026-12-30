/**
 * pressing something a plugin added. one with a question or a form asks first,
 * in a sheet that lives in the shell; then the plugin does it, and what it
 * answers is said and opened.
 */

import { useQueryClient } from '@tanstack/react-query';
import { useNavigate } from '@tanstack/react-router';
import { useState, useSyncExternalStore } from 'react';

import { refusalText } from '@/app/api-client';

import {
  answerItems,
  type PluginAnswer,
  pluginHref,
  PLUGINS_KEY,
  type PluginButton,
  type PressedOn,
  runPluginAction,
} from '../../-lib/plugins';
import { styles as k } from '../kit';
import { notify } from '../notice';
import { getEngine, playItems } from '../playback/use-player';
import { Sheet } from '../sheet';
import { lacks, PluginFields, type Values } from './fields';
import s from './plugins.module.css';

type Asked = {
  plugin: string;
  what: Pick<PluginButton, 'action' | 'label' | 'confirm' | 'form'>;
  on: PressedOn;
};

let asked: Asked | null = null;
let runner: ((a: Asked, form: Values) => Promise<boolean>) | null = null;
const listeners = new Set<() => void>();

function set(next: Asked | null) {
  asked = next;
  listeners.forEach((l) => l());
}

/** run it, or ask first when it wants to know something */
export function pressPlugin(plugin: string, what: Asked['what'], on: PressedOn) {
  const next = { plugin, what, on };
  if (what.confirm || what.form.length) set(next);
  else void runner?.(next, {});
}

export function PluginActionHost() {
  const ask = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => asked,
    () => null,
  );
  const navigate = useNavigate();
  const queryClient = useQueryClient();

  const follow = async (plugin: string, r: PluginAnswer) => {
    const items = answerItems(r);
    if (items.length && r.play?.how === 'next') getEngine().playNext(items);
    else if (items.length && r.play?.how === 'last') getEngine().append(items);
    else if (items.length) playItems(items);
    const url = r.url
      ? {
          label: 'Open',
          run: () => void window.open(r.url, '_blank', 'noopener,noreferrer'),
        }
      : null;
    if (r.message || url) notify(r.message || 'Done', 'info', url);
    if (r.refresh || r.playlist)
      await queryClient.invalidateQueries({
        queryKey: r.playlist ? ['player'] : [...PLUGINS_KEY],
      });
    const to = r.playlist
      ? `/player/music/playlist/${r.playlist}`
      : r.page
        ? pluginHref(plugin, r.page)
        : null;
    if (to) void navigate({ to: to as '/player' });
  };

  runner = async (a, form) => {
    try {
      await follow(a.plugin, await runPluginAction(a.plugin, a.what.action, a.on, form));
      return true;
    } catch (e) {
      notify(await refusalText(e, "That didn't work. Try again."), 'error');
      return false;
    }
  };

  return ask ? <AskSheet key={`${ask.plugin}:${ask.what.action}`} ask={ask} /> : null;
}

function AskSheet({ ask }: { ask: Asked }) {
  const [form, setForm] = useState<Values>(() =>
    Object.fromEntries(
      ask.what.form.map((f) => [
        f.key,
        f.default ??
          (f.type === 'switch' ? false : f.type === 'choice' ? (f.choices?.[0] ?? '') : ''),
      ]),
    ),
  );
  const [busy, setBusy] = useState(false);
  const go = async () => {
    if (busy) return;
    setBusy(true);
    const ok = await runner?.(ask, form);
    setBusy(false);
    // the same one is still open: what was typed stays when it didn't work
    if (ok && asked === ask) set(null);
  };
  return (
    <Sheet
      title={ask.what.label}
      onClose={() => set(null)}
      footer={
        <>
          <button type="button" className={k.btn} onClick={() => set(null)} data-nav>
            Cancel
          </button>
          <button
            type="button"
            className={k.btnPrimary}
            disabled={busy || lacks(ask.what.form, form)}
            onClick={() => void go()}
            data-nav
          >
            {busy ? 'One moment…' : ask.what.label}
          </button>
        </>
      }
    >
      {ask.what.confirm ? <p className={s.text}>{ask.what.confirm}</p> : null}
      <PluginFields
        fields={ask.what.form}
        values={form}
        onChange={(key, value) => setForm((now) => ({ ...now, [key]: value }))}
      />
    </Sheet>
  );
}
