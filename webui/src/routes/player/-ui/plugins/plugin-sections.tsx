import { useMutation, useQuery } from '@tanstack/react-query';

import { apiClient } from '@/app/api-client';

import styles from './plugin-sections.module.css';

export interface DeclarativePluginItem {
  id?: string;
  title: string;
  subtitle?: string;
  action?: string;
  action_label?: string;
  payload?: Record<string, unknown>;
}

export interface DeclarativePluginSection {
  plugin_id: string;
  plugin_name: string;
  slot: string;
  title: string;
  items?: DeclarativePluginItem[];
}

export interface PluginSlotResponse {
  slot: string;
  safe_mode: boolean;
  sections: DeclarativePluginSection[];
}

/**
 * Declarative native renderer for server-side User Plugin UI slots.
 * Zero third-party JavaScript is ever executed in the browser.
 */
export function PluginSections({ slot }: { slot: string }) {
  const slotQuery = useQuery({
    queryKey: ['player', 'plugins', 'slot', slot],
    queryFn: () =>
      apiClient.get(`plugins/slots/${encodeURIComponent(slot)}`).json<PluginSlotResponse>(),
    staleTime: 2 * 60_000,
    retry: false,
  });

  const actionMutation = useMutation({
    mutationFn: ({
      pluginId,
      action,
      payload,
    }: {
      pluginId: string;
      action: string;
      payload?: Record<string, unknown>;
    }) =>
      apiClient
        .post(`plugins/${encodeURIComponent(pluginId)}/action`, {
          json: { action, payload: payload ?? {} },
        })
        .json(),
  });

  const sections = slotQuery.data?.sections ?? [];
  if (!sections.length) return null;

  return (
    <div className={styles.container} data-testid={`plugin-slot-${slot}`}>
      {sections.map((sec, idx) => (
        <section key={`${sec.plugin_id}-${idx}`} className={styles.section} aria-label={sec.title}>
          <div className={styles.header}>
            <h3 className={styles.title}>{sec.title}</h3>
            <span className={styles.pluginBadge}>{sec.plugin_name}</span>
          </div>
          {sec.items?.length ? (
            <div className={styles.itemsGrid}>
              {sec.items.map((item, itemIdx) => (
                <div key={item.id ?? `${item.title}-${itemIdx}`} className={styles.itemCard}>
                  <span className={styles.itemTitle}>{item.title}</span>
                  {item.subtitle ? (
                    <span className={styles.itemSubtitle}>{item.subtitle}</span>
                  ) : null}
                  {item.action ? (
                    <button
                      type="button"
                      className={styles.actionBtn}
                      disabled={actionMutation.isPending}
                      onClick={() =>
                        actionMutation.mutate({
                          pluginId: sec.plugin_id,
                          action: item.action!,
                          payload: item.payload,
                        })
                      }
                    >
                      {item.action_label ?? 'Run'}
                    </button>
                  ) : null}
                </div>
              ))}
            </div>
          ) : null}
        </section>
      ))}
    </div>
  );
}
