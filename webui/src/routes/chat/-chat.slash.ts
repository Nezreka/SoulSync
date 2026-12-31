/**
 * slash commands (chat.js SLASH_COMMANDS / _runSlash): short glue over
 * features the page already has. a command only shows when the page can
 * run it right now (a room, sending allowed, the feature present), so the
 * list never offers one that would just say no.
 */

import { t as i18nT } from '@/i18n';

export interface SlashCommand {
  /** "/np" */
  c: string;
  /** what it takes, "<user>" required, "[query]" optional, "" none */
  a: string;
  d: string;
}

export const SLASH_COMMANDS: readonly SlashCommand[] = [
  {
    c: '/np',
    a: '',
    get d() {
      return i18nT('chat.slash.np', { defaultValue: 'share what you are playing right now' });
    },
  },
  {
    c: '/want',
    a: '[query]',
    get d() {
      return i18nT('chat.slash.want', {
        defaultValue: 'search & post an In Search Of (Wanted) card',
      });
    },
  },
  {
    c: '/iso',
    a: '[query]',
    get d() {
      return i18nT('chat.slash.iso', { defaultValue: 'alias for /want' });
    },
  },
  {
    c: '/friends',
    a: '',
    get d() {
      return i18nT('chat.slash.friends', { defaultValue: 'open your Friends list' });
    },
  },
  {
    c: '/blocklist',
    a: '',
    get d() {
      return i18nT('chat.slash.blocklist', { defaultValue: 'open your Blocklist' });
    },
  },
  {
    c: '/bookmarks',
    a: '',
    get d() {
      return i18nT('chat.slash.bookmarks', { defaultValue: 'open your Bookmarked Peers' });
    },
  },
  {
    c: '/browse',
    a: '<user>',
    get d() {
      return i18nT('chat.slash.browse', { defaultValue: "browse a peer's shared files" });
    },
  },
  {
    c: '/upload',
    a: '',
    get d() {
      return i18nT('chat.slash.upload', { defaultValue: 'upload & share a file via filepost.dev' });
    },
  },
  {
    c: '/play',
    a: '<song or link>',
    get d() {
      return i18nT('chat.slash.play', { defaultValue: 'queue it on the jukebox' });
    },
  },
  {
    c: '/skip',
    a: '',
    get d() {
      return i18nT('chat.slash.skip', { defaultValue: 'vote to skip the current track' });
    },
  },
  {
    c: '/tune',
    a: '',
    get d() {
      return i18nT('chat.slash.tune', { defaultValue: 'tune in or out of the jukebox' });
    },
  },
  {
    c: '/topic',
    a: '<text>',
    get d() {
      return i18nT('chat.slash.topic', { defaultValue: 'set the room topic' });
    },
  },
  {
    c: '/poll',
    a: '<question>',
    get d() {
      return i18nT('chat.slash.poll', { defaultValue: 'start a room poll' });
    },
  },
  {
    c: '/pin',
    a: '',
    get d() {
      return i18nT('chat.slash.pin', { defaultValue: 'pin the latest message' });
    },
  },
  {
    c: '/gif',
    a: '<search>',
    get d() {
      return i18nT('chat.slash.gif', { defaultValue: 'find a GIF' });
    },
  },
  {
    c: '/shrug',
    a: '[message]',
    get d() {
      return i18nT('chat.slash.shrug', { defaultValue: `appends ${SHRUG}` });
    },
  },
];

export const SHRUG = '¯\\_(ツ)_/¯';

/** "/topic hello there" → { cmd: 'topic', arg: 'hello there' }; anything else null */
export function parseSlash(text: string): { cmd: string; arg: string } | null {
  const m = /^\/([a-z]+)\s*([\s\S]*)$/.exec(text.trim());
  return m ? { cmd: m[1]!, arg: (m[2] ?? '').trim() } : null;
}

/** the list to offer while "/..." is being typed: a word, no space, up to 12 characters */
export function slashMatches(value: string, available: readonly SlashCommand[]): SlashCommand[] {
  if (!value.startsWith('/') || value.length > 12 || /\s/.test(value)) return [];
  return available.filter((sc) => sc.c.startsWith(value));
}

/** commands the page can run now, by name ("np", "want"...) */
export function availableCommands(names: ReadonlySet<string>): SlashCommand[] {
  return SLASH_COMMANDS.filter((sc) => names.has(sc.c.slice(1)));
}
