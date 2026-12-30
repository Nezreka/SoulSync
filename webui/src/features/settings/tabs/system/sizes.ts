import { t as i18nT } from '@/i18n';

/** bytes in words: "1.25 GB", "3.4 MB", "12 KB" */
export function sizeOf(bytes: number): string {
  if (bytes >= 1024 ** 3)
    return i18nT('settings.system.sizes.gb', {
      defaultValue: '{{size}} GB',
      size: (bytes / 1024 ** 3).toFixed(2),
    });
  if (bytes >= 1024 ** 2)
    return i18nT('settings.system.sizes.mb', {
      defaultValue: '{{size}} MB',
      size: (bytes / 1024 ** 2).toFixed(1),
    });
  return i18nT('settings.system.sizes.kb', {
    defaultValue: '{{size}} KB',
    size: Math.max(1, Math.round(bytes / 1024)),
  });
}
