/**
 * The download order, in words (settings-bic DESIGN.md 5.2, 5.3): the order
 * read aloud, what a row's place means, its status, and what a change did.
 * Pure functions over the sources model's state, so the copy is tested.
 */

import { t as i18nT } from '@/i18n';

import type { IconName, OrderChange, Tone } from '../../ui';
import type { ChainKind, SourceState, SourcesState } from '../sources-model';

export interface SourceLook {
  name: string;
  /** a logo under /static/img/brands */
  logo?: string;
  /** the logo is a glyph, drawn smaller in its square */
  pad?: boolean;
  /** a dark mark, drawn white */
  invert?: boolean;
  /** the line icon when there is no logo file */
  icon: IconName;
  /** its brand colour, "r, g, b" (style.css [data-src] --brand) */
  brand: string;
  /** what kind of source it is, for the "Not used" line */
  group: string;
}

const BRANDS = '/static/img/brands/';

export const SOURCE_LOOK: Record<string, SourceLook> = {
  soulseek: {
    name: 'Soulseek',
    logo: `${BRANDS}slskd.png`,
    icon: 'link',
    brand: '74, 158, 255',
    get group() {
      return i18nT('settings.downloads.words.groupP2p', { defaultValue: 'Peer-to-peer' });
    },
  },
  youtube: {
    name: 'YouTube',
    logo: `${BRANDS}youtube.svg`,
    pad: true,
    icon: 'link',
    brand: '255, 60, 50',
    get group() {
      return i18nT('settings.downloads.words.groupPublicVideo', { defaultValue: 'Public video' });
    },
  },
  tidal: {
    name: 'Tidal',
    logo: `${BRANDS}tidal.svg`,
    pad: true,
    invert: true,
    icon: 'wave',
    brand: '0, 208, 255',
    get group() {
      return i18nT('settings.downloads.words.groupStreaming', {
        defaultValue: 'Streaming service',
      });
    },
  },
  qobuz: {
    name: 'Qobuz',
    logo: `${BRANDS}qobuz.svg`,
    pad: true,
    invert: true,
    icon: 'wave',
    brand: '0, 122, 239',
    get group() {
      return i18nT('settings.downloads.words.groupStreaming', {
        defaultValue: 'Streaming service',
      });
    },
  },
  hifi: {
    name: 'HiFi',
    icon: 'wave',
    brand: '168, 120, 255',
    get group() {
      return i18nT('settings.downloads.words.groupStreaming', {
        defaultValue: 'Streaming service',
      });
    },
  },
  deezer_dl: {
    name: 'Deezer',
    logo: `${BRANDS}deezer.png`,
    icon: 'wave',
    brand: '162, 56, 255',
    get group() {
      return i18nT('settings.downloads.words.groupStreaming', {
        defaultValue: 'Streaming service',
      });
    },
  },
  lidarr: {
    name: 'Lidarr',
    icon: 'box',
    brand: '0, 200, 100',
    get group() {
      return i18nT('settings.downloads.words.groupLibraryManager', {
        defaultValue: 'Library manager',
      });
    },
  },
  soundcloud: {
    name: 'SoundCloud',
    logo: `${BRANDS}soundcloud.png`,
    pad: true,
    invert: true,
    icon: 'wave',
    brand: '255, 85, 0',
    get group() {
      return i18nT('settings.downloads.words.groupStreaming', {
        defaultValue: 'Streaming service',
      });
    },
  },
  torrent: {
    get name() {
      return i18nT('settings.downloads.words.nameTorrent', { defaultValue: 'Torrent' });
    },
    icon: 'magnet',
    brand: '255, 59, 107',
    get group() {
      return i18nT('settings.downloads.words.groupIndexersOwn', {
        defaultValue: 'Through your indexers',
      });
    },
  },
  usenet: {
    name: 'Usenet',
    icon: 'news',
    brand: '108, 140, 255',
    get group() {
      return i18nT('settings.downloads.words.groupIndexersOwn', {
        defaultValue: 'Through your indexers',
      });
    },
  },
  extto: {
    get name() {
      return i18nT('settings.downloads.words.nameExternal', { defaultValue: 'External' });
    },
    icon: 'link',
    brand: '155, 123, 255',
    get group() {
      return i18nT('settings.downloads.words.groupExternalSite', {
        defaultValue: 'External site',
      });
    },
  },
  // asked after every other source by itself, once a friend is searched
  // (Settings > Devices); in the order only to come sooner
  friend: {
    get name() {
      return i18nT('settings.downloads.words.nameFriendServers', {
        defaultValue: 'Friend servers',
      });
    },
    icon: 'link',
    brand: '120, 200, 160',
    get group() {
      return i18nT('settings.downloads.words.groupLinkedServers', {
        defaultValue: 'Linked servers',
      });
    },
  },
  // the same for plugins that download (Settings > Plugins)
  plugin: {
    get name() {
      return i18nT('settings.downloads.words.groupPlugins', { defaultValue: 'Plugins' });
    },
    icon: 'plug',
    brand: '170, 170, 190',
    get group() {
      return i18nT('settings.downloads.words.groupPlugins', { defaultValue: 'Plugins' });
    },
  },
  prowlarr: {
    name: 'Prowlarr',
    icon: 'search',
    brand: '255, 176, 32',
    get group() {
      return i18nT('settings.downloads.words.groupIndexers', { defaultValue: 'Indexers' });
    },
  },
};

export const lookOf = (id: string): SourceLook =>
  SOURCE_LOOK[id] ?? {
    name: id,
    icon: 'link',
    brand: '',
    get group() {
      return i18nT('settings.downloads.words.groupFallback', { defaultValue: 'Source' });
    },
  };
export const nameOf = (id: string) => lookOf(id).name;

/** what each kind is called in a sentence */
export const KIND_WORD: Record<ChainKind, string> = {
  get music() {
    return i18nT('settings.downloads.words.kindMusic', { defaultValue: 'music' });
  },
  get video() {
    return i18nT('settings.downloads.words.kindVideo', { defaultValue: 'video' });
  },
  get audiobooks() {
    return i18nT('settings.downloads.words.kindAudiobooks', { defaultValue: 'audiobooks' });
  },
  get games() {
    return i18nT('settings.downloads.words.kindGames', { defaultValue: 'games' });
  },
};

/** the same words after "for", which takes the genitive in Russian */
const KIND_FOR: Record<ChainKind, string> = {
  get music() {
    return i18nT('settings.downloads.words.kindForMusic', { defaultValue: 'music' });
  },
  get video() {
    return i18nT('settings.downloads.words.kindForVideo', { defaultValue: 'video' });
  },
  get audiobooks() {
    return i18nT('settings.downloads.words.kindForAudiobooks', { defaultValue: 'audiobooks' });
  },
  get games() {
    return i18nT('settings.downloads.words.kindForGames', { defaultValue: 'games' });
  },
};

export const ordinal = (index: number): string => {
  if (index === 0) {
    return i18nT('settings.downloads.words.ordinalFirst', { defaultValue: 'first' });
  }
  if (index === 1) {
    return i18nT('settings.downloads.words.ordinalSecond', { defaultValue: 'second' });
  }
  if (index === 2) {
    return i18nT('settings.downloads.words.ordinalThird', { defaultValue: 'third' });
  }
  if (index === 3) {
    return i18nT('settings.downloads.words.ordinalFourth', { defaultValue: 'fourth' });
  }
  if (index === 4) {
    return i18nT('settings.downloads.words.ordinalFifth', { defaultValue: 'fifth' });
  }
  if (index === 5) {
    return i18nT('settings.downloads.words.ordinalSixth', { defaultValue: 'sixth' });
  }
  if (index === 6) {
    return i18nT('settings.downloads.words.ordinalSeventh', { defaultValue: 'seventh' });
  }
  if (index === 7) {
    return i18nT('settings.downloads.words.ordinalEighth', { defaultValue: 'eighth' });
  }
  return i18nT('settings.downloads.words.ordinalFallback', {
    defaultValue: 'number {{n}}',
    n: index + 1,
  });
};

/** "A", "A and B", "A, B and C" */
function list(names: string[]): string {
  if (names.length <= 1) return names[0] ?? '';
  return i18nT('settings.downloads.words.listAnd', {
    defaultValue: '{{head}} and {{last}}',
    head: names.slice(0, -1).join(', '),
    last: names[names.length - 1],
  });
}

/** a piece of the order sentence: plain, a source's name, or the warning */
export type HeroPart = { text: string; kind?: 'name' | 'warn' };

function subjectOf(kind: ChainKind): [string, string] {
  if (kind === 'music') {
    return [
      i18nT('settings.downloads.words.subjectMusicTry', { defaultValue: 'Music tries' }),
      i18nT('settings.downloads.words.subjectMusicFrom', {
        defaultValue: 'Music downloads from',
      }),
    ];
  }
  if (kind === 'video') {
    return [
      i18nT('settings.downloads.words.subjectVideoTry', { defaultValue: 'Movies and TV try' }),
      i18nT('settings.downloads.words.subjectVideoFrom', {
        defaultValue: 'Movies and TV download from',
      }),
    ];
  }
  if (kind === 'games') {
    return [
      i18nT('settings.downloads.words.subjectGamesTry', { defaultValue: 'Games try' }),
      i18nT('settings.downloads.words.subjectGamesFrom', {
        defaultValue: 'Games download from',
      }),
    ];
  }
  return [
    i18nT('settings.downloads.words.subjectBooksAsk', { defaultValue: 'Books ask' }),
    i18nT('settings.downloads.words.subjectBooksFrom', { defaultValue: 'Books download from' }),
  ];
}

/**
 * The order read aloud, for the order list's live region after a change (the
 * page itself says what the pill is for, about.ts). Music and video are tried
 * in turn; audiobooks are fetched as a whole folder, so their order is who is
 * asked first.
 */
export function orderSentence(
  kind: ChainKind,
  order: string[],
  unready: Record<string, boolean> = {},
): HeroPart[] {
  const subject = subjectOf(kind);
  const name = (id: string): HeroPart => ({ text: nameOf(id), kind: 'name' });
  if (order.length === 0) {
    return [
      {
        text: i18nT('settings.downloads.words.orderEmpty', {
          defaultValue: 'No source is picked yet. Add one below.',
        }),
      },
    ];
  }
  const parts: HeroPart[] = [];
  if (order.length === 1) {
    parts.push({ text: `${subject[1]} ` }, name(order[0]), {
      text: i18nT('settings.downloads.words.orderOnly', { defaultValue: ' only.' }),
    });
  } else {
    parts.push({ text: `${subject[0]} ` }, name(order[0]), {
      text: i18nT('settings.downloads.words.orderFirst', { defaultValue: ' first' }),
    });
    for (const id of order.slice(1)) {
      parts.push(
        { text: i18nT('settings.downloads.words.orderThen', { defaultValue: ', then ' }) },
        name(id),
      );
    }
    parts.push({ text: '.' });
  }
  const skipped = order.filter((id) => unready[id]).map(nameOf);
  if (skipped.length) {
    parts.push(
      { text: ' ' },
      {
        text: i18nT('settings.downloads.words.notSetUp', {
          count: skipped.length,
          names: list(skipped),
          defaultValue_one: "{{names}} isn't set up yet",
          defaultValue_other: "{{names}} aren't set up yet",
        }),
        kind: 'warn',
      },
      {
        text: i18nT('settings.downloads.words.notSetUpSkipped', {
          count: skipped.length,
          defaultValue_one: ', so it is skipped for now.',
          defaultValue_other: ', so they are skipped for now.',
        }),
      },
    );
  }
  return parts;
}

/** the same sentence as plain text (the live region, the tests) */
export const orderText = (
  kind: ChainKind,
  order: string[],
  unready: Record<string, boolean> = {},
) =>
  orderSentence(kind, order, unready)
    .map((part) => part.text)
    .join('');

/** what a row's place means */
export function roleText(
  kind: ChainKind,
  id: string,
  index: number,
  order: string[],
  unready: Record<string, boolean> = {},
): string {
  if (unready[id]) {
    return i18nT('settings.downloads.words.roleSkipped', {
      defaultValue: 'Skipped until it is set up',
    });
  }
  if (order.length === 1) {
    return i18nT('settings.downloads.words.roleOnly', {
      defaultValue: 'The only source for {{what}}',
      what: KIND_FOR[kind],
    });
  }
  if (kind === 'audiobooks') {
    return index === 0
      ? i18nT('settings.downloads.words.roleAskedFirst', { defaultValue: 'Asked first' })
      : i18nT('settings.downloads.words.roleAskedAfter', {
          defaultValue: 'Asked after {{name}}',
          name: nameOf(order[index - 1]),
        });
  }
  return index === 0
    ? i18nT('settings.downloads.words.roleTriedFirst', { defaultValue: 'Tried first' })
    : i18nT('settings.downloads.words.roleTriedWhen', {
        defaultValue: 'Tried when {{name}} finds nothing',
        name: nameOf(order[index - 1]),
      });
}

/** what the slot says while a row is held over it */
export function dropText(kind: ChainKind, id: string, index: number): string {
  return kind === 'audiobooks'
    ? i18nT('settings.downloads.words.dropAsk', {
        defaultValue: 'Drop here: {{name}} is asked {{pos}}',
        name: nameOf(id),
        pos: ordinal(index),
      })
    : i18nT('settings.downloads.words.dropTry', {
        defaultValue: 'Drop here: {{name}} is tried {{pos}}',
        name: nameOf(id),
        pos: ordinal(index),
      });
}

const STATE_WORDS: Record<SourceState, string> = {
  get unknown() {
    return i18nT('settings.downloads.words.stateUnknown', { defaultValue: 'Not tested yet' });
  },
  get testing() {
    return i18nT('settings.downloads.words.stateTesting', { defaultValue: 'Testing…' });
  },
  get ok() {
    return i18nT('settings.downloads.words.stateOk', { defaultValue: 'Connected' });
  },
  get na() {
    return i18nT('settings.downloads.words.stateNa', {
      defaultValue: 'No test for this source',
    });
  },
  get warn() {
    return i18nT('settings.downloads.words.stateWarn', {
      defaultValue: 'Working, but needs a look',
    });
  },
  get fail() {
    return i18nT('settings.downloads.words.stateFail', { defaultValue: 'Connection failed' });
  },
};
const STATE_TONE: Record<SourceState, Tone> = {
  unknown: 'idle',
  testing: 'busy',
  ok: 'ok',
  na: 'idle',
  warn: 'warn',
  fail: 'bad',
};

/** the server's words without the sign it leads a warning with */
const clean = (said: string) => said.replace(/^(?:\s|\u26A0|\uFE0F)+/u, '').trim();

/** a source's health in words: what the last test said, or that it needs setup */
export function statusOf(
  id: string,
  state: Pick<SourcesState, 'status' | 'said' | 'unready'>,
  { inOrder = false }: { inOrder?: boolean } = {},
): { tone: Tone; text: string } {
  const dot = state.status[id] || 'unknown';
  if (dot === 'testing') return { tone: 'busy', text: STATE_WORDS.testing };
  // the server skips it at download time until it is set up
  if (inOrder && state.unready[id]) {
    return {
      tone: 'warn',
      text: i18nT('settings.downloads.words.needsSetup', { defaultValue: 'Needs setup' }),
    };
  }
  const said = clean(state.said[id] || '');
  if ((dot === 'warn' || dot === 'fail') && said) return { tone: STATE_TONE[dot], text: said };
  return { tone: STATE_TONE[dot], text: STATE_WORDS[dot] };
}

/** where else a source is used: "Video #1, Audiobooks #2" */
export function usedIn(uses: Array<{ label: string; pos: number }>): string {
  return uses.map((use) => `${use.label} #${use.pos}`).join(', ');
}

/** how each kind saves: music and audiobooks with the page, video at once */
export const SAVES: Record<ChainKind, string> = {
  get music() {
    return i18nT('settings.downloads.words.savesWithPage', {
      defaultValue: 'It saves with your other changes.',
    });
  },
  get video() {
    return i18nT('settings.downloads.words.savesVideoAtOnce', {
      defaultValue: 'The video order saves at once.',
    });
  },
  get audiobooks() {
    return i18nT('settings.downloads.words.savesWithPage', {
      defaultValue: 'It saves with your other changes.',
    });
  },
  get games() {
    return i18nT('settings.downloads.words.savesGamesAtOnce', {
      defaultValue: 'The games order saves at once.',
    });
  },
};

/** what a change to the order did, for the toast */
export function changeText(kind: ChainKind, change: OrderChange, next: string[]): string {
  const name = nameOf(change.id);
  const what = KIND_FOR[kind];
  const pos = ordinal(change.to);
  let said: string;
  if (change.type === 'remove') {
    said = i18nT('settings.downloads.words.changeRemoved', {
      defaultValue: '{{name}} is no longer used for {{what}}.',
      name,
      what,
    });
  } else if (next.length === 1) {
    said = i18nT('settings.downloads.words.changeOnly', {
      defaultValue: '{{name}} is now the only source for {{what}}.',
      name,
      what,
    });
  } else if (change.type === 'add') {
    said =
      kind === 'audiobooks'
        ? i18nT('settings.downloads.words.changeAddAsked', {
            defaultValue: '{{name}} is now used for {{what}}, asked {{pos}}.',
            name,
            what,
            pos,
          })
        : i18nT('settings.downloads.words.changeAddTried', {
            defaultValue: '{{name}} is now used for {{what}}, tried {{pos}}.',
            name,
            what,
            pos,
          });
  } else {
    said =
      kind === 'audiobooks'
        ? i18nT('settings.downloads.words.changeMovedAsked', {
            defaultValue: '{{name}} is now asked {{pos}} for {{what}}.',
            name,
            what,
            pos,
          })
        : i18nT('settings.downloads.words.changeMovedTried', {
            defaultValue: '{{name}} is now tried {{pos}} for {{what}}.',
            name,
            what,
            pos,
          });
  }
  return `${said} ${SAVES[kind]}`;
}
