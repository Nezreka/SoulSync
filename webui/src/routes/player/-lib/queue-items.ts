/** a title the way the server passes queues around, and the way this player plays it */

import type { ItemType, PlayItem } from '../-engine/types';

export interface QueueItem {
  item_type: ItemType;
  item_id: string;
  duration: number | null;
  missing?: boolean;
  meta: Record<string, string | undefined>;
}

export const toPlayItem = (x: QueueItem): PlayItem => ({
  type: x.item_type,
  id: x.item_id,
  title: x.meta.title ?? '',
  subtitle: x.meta.subtitle,
  artwork: x.meta.artwork ?? null,
  href: x.meta.href,
  parentId: x.meta.parent_id,
  parentTitle: x.meta.parent_title,
  duration: x.duration,
  ...(x.missing ? { missing: true } : {}),
});
