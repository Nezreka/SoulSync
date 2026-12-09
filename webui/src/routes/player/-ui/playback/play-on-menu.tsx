/**
 * Wave 4: One-tap "Play on this device or another device" menu on Now Playing.
 * Queries GET /api/player/remote/targets and hands off playback via
 * POST /api/player/remote/<device_id>/command.
 */

import { useQuery } from '@tanstack/react-query';
import { useState } from 'react';

import { apiClient } from '@/app/api-client';

import type { PlayerState } from '../../-engine/engine';

import { PopMenu } from './menu';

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

export function PlayOnMenu({ state }: { state: PlayerState }) {
  const [handedTo, setHandedTo] = useState<string | null>(null);
  const targets = useQuery({
    queryKey: ['player', 'remote-targets'],
    queryFn: fetchTargets,
    staleTime: 15_000,
    refetchInterval: 30_000,
  });

  const item = state.item;
  const list = targets.data ?? [];

  const handoff = async (target: RemoteTarget) => {
    if (!item) return;
    try {
      await apiClient.post(`player/remote/${encodeURIComponent(target.device_id)}/command`, {
        json: {
          action: 'play',
          args: {
            item_type: item.type,
            item_id: item.id,
            position: Math.floor(state.position || 0),
          },
        },
        throwHttpErrors: false,
      });
      setHandedTo(target.name || 'Device');
    } catch {
      /* ignore transient remote failure */
    }
  };

  return (
    <PopMenu
      label={handedTo ? `Sent to ${handedTo}` : 'Devices'}
      title="Play on another device"
      icon={<DevicesIcon />}
      below
      options={[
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
      ]}
    />
  );
}
