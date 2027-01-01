import { t as i18nT } from '@/i18n';

export type Tab = 'running' | 'recent';
export const TABS: Tab[] = ['running', 'recent'];

/** the tab labels, read at render time so the language can change */
export const TAB_LABEL: Record<Tab, string> = {
  get running() {
    return i18nT('activity.tabs.running', { defaultValue: 'Running' });
  },
  get recent() {
    return i18nT('activity.tabs.recent', { defaultValue: 'Recent' });
  },
};
