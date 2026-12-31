/**
 * Mounts the Activity drawer (#2769) in its own root, so the bell opens it
 * from any page: window.SoulSyncJobs.open / close / toggle. Whether it was
 * open is kept for the tab (sessionStorage), so a refresh opens it again on
 * the same jobs, read back from the server by their ids; nothing is started.
 */

import { lazy, useEffect, useState } from 'react';
import { createRoot } from 'react-dom/client';

import { FirstShown } from '@/platform/first-shown';

import { TABS, type Tab } from './tabs';

const Drawer = lazy(() => import('./drawer').then((m) => ({ default: m.Drawer })));

const HOST_ID = 'soulsync-jobs-activity-root';
export const OPEN_KEY = 'ss.jobs.open';

type Command = { open: boolean; tab?: Tab };
let send: ((command: Command) => void) | null = null;
let pending: Command | null = null;
let state = { open: false, tab: 'running' as Tab };

function dispatch(command: Command) {
  if (send) send(command);
  else pending = command;
}

function asTab(value: unknown): Tab {
  return TABS.includes(value as Tab) ? (value as Tab) : 'running';
}

function remember(open: boolean, tab: Tab) {
  try {
    if (open) window.sessionStorage.setItem(OPEN_KEY, tab);
    else window.sessionStorage.removeItem(OPEN_KEY);
  } catch {
    // a private window keeps nothing
  }
}

/** the tab the drawer was open on before a refresh, if it was */
export function rememberedTab(): Tab | null {
  try {
    const tab = window.sessionStorage.getItem(OPEN_KEY);
    return tab ? asTab(tab) : null;
  } catch {
    return null;
  }
}

export function JobsActivityHost() {
  const [open, setOpen] = useState(false);
  const [tab, setTab] = useState<Tab>('running');

  useEffect(() => {
    send = (command) => {
      if (command.tab) setTab(command.tab);
      setOpen(command.open);
    };
    if (pending) {
      send(pending);
      pending = null;
    }
    return () => {
      send = null;
    };
  }, []);

  useEffect(() => {
    state = { open, tab };
    remember(open, tab);
  }, [open, tab]);

  return (
    <FirstShown when={open}>
      <Drawer open={open} tab={tab} onTab={setTab} onClose={() => setOpen(false)} />
    </FirstShown>
  );
}

export function installJobsApi(): void {
  window.SoulSyncJobs = {
    open: (tab?: string) => dispatch({ open: true, tab: tab ? asTab(tab) : undefined }),
    close: () => dispatch({ open: false }),
    toggle: () => dispatch({ open: !state.open }),
    isOpen: () => state.open,
  };
}

export function mountJobsActivityHost(): void {
  if (typeof document === 'undefined' || document.getElementById(HOST_ID)) return;
  const el = document.createElement('div');
  el.id = HOST_ID;
  document.body.appendChild(el);
  installJobsApi();
  createRoot(el).render(<JobsActivityHost />);
  // open again after a refresh, on the tab it was on
  const tab = rememberedTab();
  if (tab) window.SoulSyncJobs?.open(tab);
}
