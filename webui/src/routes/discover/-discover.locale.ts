/**
 * The locale tag the Discover page hands to Intl for dates.
 *
 * The interface language is a catalog folder name (docs/i18n.md): an
 * administrator may drop in a pack whose folder is not a valid BCP-47 tag, and
 * `toLocaleDateString` throws a RangeError on one — inside render. Fall back to
 * English rather than take the page down.
 */
import { getLanguage } from '@/i18n';

export function dateLocale(language?: string): string {
  const tag = language || getLanguage();
  if (!tag || tag === 'en') return 'en-US';
  try {
    new Intl.DateTimeFormat(tag);
    return tag;
  } catch {
    return 'en-US';
  }
}
