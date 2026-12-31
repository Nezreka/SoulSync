/**
 * Wave 4: One-tap "Play on this device or another device" menu on Now Playing.
 * Queries GET /api/player/remote/targets and hands off playback via
 * POST /api/player/remote/<device_id>/command. your other browsers are in it
 * too, to drive them from here (other-browser.tsx).
 */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { apiClient, readJson } from '@/app/api-client';

import type { PlayerState } from '../../-engine/engine';

import { hasOthers } from '../../-engine/driven';
import { otherBrowsersQuery } from '../../-lib/other-browsers';
import { notify } from '../notice';
import { type MenuOption, PopMenu } from './menu';
import { openOtherBrowser } from './other-browser';
import { getEngine } from './use-player';

interface RemoteTarget {
  device_id: string;
  name: string;
  platform?: string | null;
  online: boolean;
  now?: { title?: string; playing?: boolean } | null;
}

async function fetchTargets(): Promise<RemoteTarget[]> {
  try {
    const res = await apiClient
      .get('player/remote/targets', { throwHttpErrors: false })
      .json<{ success?: boolean; targets?: RemoteTarget[] }>();
    return res.success && Array.isArray(res.targets) ? res.targets : [];
  } catch {
    return [];
  }
}

function DevicesIcon() {
  return (
    <svg
      viewBox="0 0 24 24"
      width="18"
      height="18"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
    >
      <rect x="4" y="3" width="16" height="18" rx="2.5" />
      <circle cx="12" cy="14" r="3.2" />
      <circle cx="12" cy="7.5" r="1.1" fill="currentColor" stroke="none" />
    </svg>
  );
}

/** every screen it could go on on. a skin with menus of its own shows the same ones */
export function usePlayOn(state: PlayerState, enabled = true) {
  const [handedTo, setHandedTo] = useState<string | null>(null);
  const targets = useQuery({
    queryKey: ['player', 'remote-targets'],
    queryFn: fetchTargets,
    staleTime: 15_000,
    refetchInterval: 30_000,
    enabled,
  });

  const browsers = useQuery({ ...otherBrowsersQuery(), enabled: enabled && hasOthers() });
  const item = state.item;
  const list = targets.data ?? [];

  const handoff = async (target: RemoteTarget) => {
    if (!item) return;
    const name = target.name || 'That screen';
    try {
      await readJson(
        apiClient.post(`player/remote/${encodeURIComponent(target.device_id)}/command`, {
          json: {
            action: 'play_item',
            args: {
              item_type: item.type,
              item_id: item.id,
              title: item.title,
              subtitle: item.subtitle,
              artwork: item.artwork ?? undefined,
              parent_id: item.parentId,
              position_ms: Math.floor((state.position || 0) * 1000),
            },
          },
        }),
      );
      setHandedTo(target.name || 'Device');
      getEngine().pause();
    } catch (e) {
      notify(e instanceof Error && e.message ? e.message : `${name} didn't answer`, 'error');
    }
  };

  const options: MenuOption[] = [
    {
      key: 'local',
      label: 'This browser',
      detail: 'Playing here now',
      selected: !handedTo,
      onSelect: () => setHandedTo(null),
    },
    ...list.map((t) => ({
      key: t.device_id,
      label: t.name || 'Paired device',
      detail: t.now?.title ? `Playing ${t.now.title}` : t.platform || 'Online',
      selected: handedTo === t.name,
      onSelect: () => void handoff(t),
    })),
    ...(browsers.data ?? []).map((b) => ({
      key: b.session,
      label: b.same_browser ? `${b.name}, another tab` : b.name,
      detail: `${b.now.playing ? 'Playing' : 'Paused on'} ${b.now.title ?? ''}`,
      selected: false,
      onSelect: () => openOtherBrowser(b.session),
    })),
  ];
  return { handedTo, options };
}

export function PlayOnMenu({ state }: { state: PlayerState }) {
  const { handedTo, options } = usePlayOn(state);
  return (
    <PopMenu
      label={handedTo ? `Sent to ${handedTo}` : 'Devices'}
      title="Play on another device"
      icon={<DevicesIcon />}
      below
      options={options}
    />
  );
}
