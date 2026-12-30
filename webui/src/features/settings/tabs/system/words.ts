import { t as i18nT } from '@/i18n';

/**
 * The System tab's words (settings-bic phase 6): the log levels, as the
 * level picker and the log viewer say them.
 */

/** the four log levels, as the server names them, in words */
export const LOG_LEVEL_WORDS: Record<string, { label: string; shows: string }> = {
  DEBUG: {
    get label() {
      return i18nT('settings.system.level.debug', { defaultValue: 'Debug' });
    },
    get shows() {
      return i18nT('settings.system.level.debugShows', {
        defaultValue: 'every detail, for chasing a problem',
      });
    },
  },
  INFO: {
    get label() {
      return i18nT('settings.system.level.info', { defaultValue: 'Info' });
    },
    get shows() {
      return i18nT('settings.system.level.infoShows', {
        defaultValue: 'what SoulSync does and every problem',
      });
    },
  },
  WARNING: {
    get label() {
      return i18nT('settings.system.level.warning', { defaultValue: 'Warning' });
    },
    get shows() {
      return i18nT('settings.system.level.warningShows', {
        defaultValue: 'warnings and errors only',
      });
    },
  },
  ERROR: {
    get label() {
      return i18nT('settings.system.level.error', { defaultValue: 'Error' });
    },
    get shows() {
      return i18nT('settings.system.level.errorShows', { defaultValue: 'errors only' });
    },
  },
};
