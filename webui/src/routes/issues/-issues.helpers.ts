import { dateLocale, t as i18nT } from '@/i18n';

import {
  type IssueCategory,
  type IssueRecord,
  type IssueSnapshot,
  type IssuePriority,
  type IssueStatus,
} from './-issues.types';

type Applies = Array<'track' | 'album' | 'artist' | 'game'>;

export interface IssueCategoryMeta {
  label: string;
  icon: string;
  description: string;
  applies: Applies;
}

/** the category table, with the words read at the moment they are shown: a
 *  label or a description fits the interface language the page was opened in */
export const ISSUE_CATEGORY_META: Record<IssueCategory, IssueCategoryMeta> = {
  wrong_track: {
    get label() {
      return i18nT('issues.categories.wrongTrack.label', { defaultValue: 'Wrong Track' });
    },
    icon: '❌',
    get description() {
      return i18nT('issues.categories.wrongTrack.description', {
        defaultValue: 'This file plays a different song than expected',
      });
    },
    applies: ['track'],
  },
  wrong_metadata: {
    get label() {
      return i18nT('issues.categories.wrongMetadata.label', { defaultValue: 'Wrong Metadata' });
    },
    icon: '✎',
    get description() {
      return i18nT('issues.categories.wrongMetadata.description', {
        defaultValue: 'Title, artist, year, or other tags are incorrect',
      });
    },
    applies: ['track', 'album', 'artist', 'game'],
  },
  wrong_cover: {
    get label() {
      return i18nT('issues.categories.wrongCover.label', { defaultValue: 'Wrong Cover Art' });
    },
    icon: '📷',
    get description() {
      return i18nT('issues.categories.wrongCover.description', {
        defaultValue: 'The artwork or photo is wrong or missing',
      });
    },
    applies: ['album', 'artist'],
  },
  wrong_artist: {
    get label() {
      return i18nT('issues.categories.wrongArtist.label', { defaultValue: 'Wrong Artist' });
    },
    icon: '👤',
    get description() {
      return i18nT('issues.categories.wrongArtist.description', {
        defaultValue: 'This track is filed under the wrong artist',
      });
    },
    applies: ['track'],
  },
  duplicate_tracks: {
    get label() {
      return i18nT('issues.categories.duplicateTracks.label', { defaultValue: 'Duplicate Tracks' });
    },
    icon: '🔁',
    get description() {
      return i18nT('issues.categories.duplicateTracks.description', {
        defaultValue: 'The same track appears more than once in this album',
      });
    },
    applies: ['album'],
  },
  missing_tracks: {
    get label() {
      return i18nT('issues.categories.missingTracks.label', { defaultValue: 'Missing Tracks' });
    },
    icon: '❓',
    get description() {
      return i18nT('issues.categories.missingTracks.description', {
        defaultValue: 'Tracks that should be here are missing',
      });
    },
    applies: ['album'],
  },
  audio_quality: {
    get label() {
      return i18nT('issues.categories.audioQuality.label', { defaultValue: 'Audio Quality' });
    },
    icon: '🎵',
    get description() {
      return i18nT('issues.categories.audioQuality.description', {
        defaultValue: 'Audio has quality issues like clipping or low bitrate',
      });
    },
    applies: ['track'],
  },
  wrong_album: {
    get label() {
      return i18nT('issues.categories.wrongAlbum.label', { defaultValue: 'Wrong Album' });
    },
    icon: '💿',
    get description() {
      return i18nT('issues.categories.wrongAlbum.description', {
        defaultValue: 'This track belongs to a different album',
      });
    },
    applies: ['track'],
  },
  incomplete_album: {
    get label() {
      return i18nT('issues.categories.incompleteAlbum.label', {
        defaultValue: 'Incomplete Album',
      });
    },
    icon: '⚠',
    get description() {
      return i18nT('issues.categories.incompleteAlbum.description', {
        defaultValue: 'Album is partially downloaded',
      });
    },
    applies: ['album'],
  },
  wont_start: {
    get label() {
      return i18nT('issues.categories.wontStart.label', { defaultValue: "Won't Start" });
    },
    icon: '⏻',
    get description() {
      return i18nT('issues.categories.wontStart.description', {
        defaultValue: "The game won't start, or shows a black screen",
      });
    },
    applies: ['game'],
  },
  controls: {
    get label() {
      return i18nT('issues.categories.controls.label', { defaultValue: 'Controls' });
    },
    icon: '🎮',
    get description() {
      return i18nT('issues.categories.controls.description', {
        defaultValue: "The controller or buttons don't work",
      });
    },
    applies: ['game'],
  },
  performance: {
    get label() {
      return i18nT('issues.categories.performance.label', {
        defaultValue: 'Slow or Out of Sync',
      });
    },
    icon: '⏱',
    get description() {
      return i18nT('issues.categories.performance.description', {
        defaultValue: 'It runs slow, stutters, or the sound lags the picture',
      });
    },
    applies: ['game'],
  },
  graphics: {
    get label() {
      return i18nT('issues.categories.graphics.label', { defaultValue: 'Graphics' });
    },
    icon: '▦',
    get description() {
      return i18nT('issues.categories.graphics.description', {
        defaultValue: 'Glitches, missing or broken graphics',
      });
    },
    applies: ['game'],
  },
  saves: {
    get label() {
      return i18nT('issues.categories.saves.label', { defaultValue: 'Saves' });
    },
    icon: '💾',
    get description() {
      return i18nT('issues.categories.saves.description', {
        defaultValue: "Saves or Instant Resume don't work",
      });
    },
    applies: ['game'],
  },
  wrong_game: {
    get label() {
      return i18nT('issues.categories.wrongGame.label', {
        defaultValue: 'Wrong Game or Version',
      });
    },
    icon: '❌',
    get description() {
      return i18nT('issues.categories.wrongGame.description', {
        defaultValue: 'A different game, region or version than expected',
      });
    },
    applies: ['game'],
  },
  discs: {
    get label() {
      return i18nT('issues.categories.discs.label', { defaultValue: 'Discs' });
    },
    icon: '💿',
    get description() {
      return i18nT('issues.categories.discs.description', {
        defaultValue: 'A disc is missing or the wrong one loads',
      });
    },
    applies: ['game'],
  },
  other: {
    get label() {
      return i18nT('issues.categories.other.label', { defaultValue: 'Other' });
    },
    icon: '💬',
    get description() {
      return i18nT('issues.categories.other.description', {
        defaultValue: 'Any other issue not listed above',
      });
    },
    applies: ['track', 'album', 'artist', 'game'],
  },
};

export const ISSUE_STATUS_META: Record<IssueStatus, { label: string; className: string }> = {
  open: {
    get label() {
      return i18nT('issues.statuses.open', { defaultValue: 'Open' });
    },
    className: 'is-open',
  },
  in_progress: {
    get label() {
      return i18nT('issues.statuses.inProgress', { defaultValue: 'In Progress' });
    },
    className: 'is-progress',
  },
  resolved: {
    get label() {
      return i18nT('issues.statuses.resolved', { defaultValue: 'Resolved' });
    },
    className: 'is-resolved',
  },
  dismissed: {
    get label() {
      return i18nT('issues.statuses.dismissed', { defaultValue: 'Dismissed' });
    },
    className: 'is-dismissed',
  },
};

/** the priority words, for the buttons and the menu */
export const ISSUE_PRIORITY_META: Record<IssuePriority, { label: string }> = {
  low: {
    get label() {
      return i18nT('issues.priorities.low', { defaultValue: 'Low' });
    },
  },
  normal: {
    get label() {
      return i18nT('issues.priorities.normal', { defaultValue: 'Normal' });
    },
  },
  high: {
    get label() {
      return i18nT('issues.priorities.high', { defaultValue: 'High' });
    },
  },
};

/** "high priority", as a tag and a dot's tooltip print it */
export const ISSUE_PRIORITY_TITLES: Record<IssuePriority, { label: string }> = {
  low: {
    get label() {
      return i18nT('issues.priorityTitles.low', { defaultValue: 'low priority' });
    },
  },
  normal: {
    get label() {
      return i18nT('issues.priorityTitles.normal', { defaultValue: 'normal priority' });
    },
  },
  high: {
    get label() {
      return i18nT('issues.priorityTitles.high', { defaultValue: 'high priority' });
    },
  },
};

export function getIssueCategoriesForEntity(entityType: IssueRecord['entity_type']) {
  return Object.entries(ISSUE_CATEGORY_META).filter(([, category]) =>
    category.applies.includes(entityType),
  );
}

export function createDefaultIssueTitle(category: string, entityName: string): string {
  const label =
    getIssueCategoryMeta(category)?.label ||
    i18nT('issues.helpers.issueWord', { defaultValue: 'Issue' });
  return i18nT('issues.helpers.defaultTitle', {
    defaultValue: '{{label}}: {{name}}',
    label,
    name: entityName || i18nT('issues.helpers.unknown', { defaultValue: 'Unknown' }),
  });
}

export function getIssueCategoryMeta(category: string) {
  return ISSUE_CATEGORY_META[category as IssueCategory];
}

export function getIssueStatusMeta(status: string) {
  return ISSUE_STATUS_META[status as IssueStatus];
}

export function parseSnapshot(snapshot: IssueRecord['snapshot_data']): IssueSnapshot {
  if (!snapshot) {
    return {};
  }
  if (typeof snapshot === 'string') {
    try {
      return JSON.parse(snapshot) as IssueSnapshot;
    } catch {
      return {};
    }
  }
  return snapshot;
}

export function getEntityLabel(entityType: IssueRecord['entity_type']): string {
  if (entityType === 'game') return i18nT('issues.entities.game', { defaultValue: 'Game' });
  if (entityType === 'track') return i18nT('issues.entities.track', { defaultValue: 'Track' });
  if (entityType === 'album') return i18nT('issues.entities.album', { defaultValue: 'Album' });
  return i18nT('issues.entities.artist', { defaultValue: 'Artist' });
}

export function getEntityName(issue: IssueRecord, snapshot: IssueSnapshot): string {
  const entityLabel = getEntityLabel(issue.entity_type);
  return String(
    snapshot.title ||
      snapshot.name ||
      i18nT('issues.helpers.entityFallback', {
        defaultValue: '{{entity}} #{{id}}',
        entity: entityLabel,
        id: issue.entity_id,
      }),
  );
}

/** what the item is called, or '' when the snapshot never caught a name: the
 *  Duplicate Detector is asked about this, never about "Track #12" */
export function getIssueItemName(issue: IssueRecord, snapshot: IssueSnapshot): string {
  return String(snapshot.title || snapshot.name || '');
}

export function getEntityDetails(issue: IssueRecord, snapshot: IssueSnapshot): string[] {
  const details: string[] = [];
  if (issue.entity_type === 'track') {
    if (snapshot.artist_name) details.push(String(snapshot.artist_name));
    if (snapshot.album_title) details.push(String(snapshot.album_title));
  } else if (issue.entity_type === 'album') {
    if (snapshot.artist_name) details.push(String(snapshot.artist_name));
  } else if (issue.entity_type === 'artist' && snapshot.name) {
    details.push(String(snapshot.name));
  } else if (issue.entity_type === 'game') {
    if (snapshot.system_name || snapshot.system) {
      details.push(String(snapshot.system_name || String(snapshot.system).toUpperCase()));
    }
    if (snapshot.region) details.push(String(snapshot.region));
  }
  return details;
}

export function getIssueArtwork(snapshot: IssueSnapshot): string {
  return String(
    snapshot.thumb_url || snapshot.album_thumb || snapshot.artist_thumb || snapshot.cover_url || '',
  );
}

/**
 * sqlite hands back 'YYYY-MM-DD HH:MM:SS' in utc with no zone. new Date()
 * reads that shape as LOCAL time, so every stamp was off by the utc offset.
 * a string that already carries a zone (or a bare date) is left alone.
 */
export function parseIssueDate(value?: string | null): Date | null {
  if (!value) return null;
  const text = String(value).trim();
  const naive = /^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)$/.exec(text);
  const date = naive ? new Date(`${naive[1]}T${naive[2]}Z`) : new Date(text);
  return Number.isNaN(date.getTime()) ? null : date;
}

export function formatIssueDate(value?: string | null): string {
  const date = parseIssueDate(value);
  if (!date) return '';
  return date.toLocaleString(dateLocale(), {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

/** "just now", "5m ago", "3h ago", "2d ago", then the date */
export function formatIssueAgo(value?: string | null, now: number = Date.now()): string {
  const date = parseIssueDate(value);
  if (!date) return '';
  const seconds = Math.max(0, Math.round((now - date.getTime()) / 1000));
  if (seconds < 60) {
    return i18nT('issues.helpers.justNow', { defaultValue: 'just now' });
  }
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) {
    return i18nT('issues.helpers.minutesAgo', {
      defaultValue: '{{count}}m ago',
      count: minutes,
    });
  }
  const hours = Math.round(minutes / 60);
  if (hours < 24) {
    return i18nT('issues.helpers.hoursAgo', { defaultValue: '{{count}}h ago', count: hours });
  }
  const days = Math.round(hours / 24);
  if (days < 7) {
    return i18nT('issues.helpers.daysAgo', { defaultValue: '{{count}}d ago', count: days });
  }
  return date.toLocaleDateString(dateLocale(), { month: 'short', day: 'numeric', year: 'numeric' });
}

/** "Kim hit this too", "Kim and 2 others hit this too" */
export function formatFollowers(names: string[]): string {
  const clean = names.map((name) => name.trim()).filter(Boolean);
  if (!clean.length) return '';
  if (clean.length === 1) {
    return i18nT('issues.helpers.followersSingle', {
      defaultValue: '{{name}} hit this too',
      name: clean[0],
    });
  }
  return i18nT('issues.helpers.followersMany', {
    defaultValue: '{{name}} and {{count}} others hit this too',
    defaultValue_one: '{{name}} and {{count}} other hit this too',
    name: clean[0],
    count: clean.length - 1,
  });
}

/** the artist page an issue's item lives on, or null when the snapshot never caught one */
export function getIssueArtistLink(
  issue: IssueRecord,
  snapshot: IssueSnapshot,
): { artistId: string; artistName: string } | null {
  if (issue.entity_type === 'game') return null;
  const artistId = issue.entity_type === 'artist' ? issue.entity_id : snapshot.artist_id;
  if (artistId == null || artistId === '') return null;
  const artistName = String(
    (issue.entity_type === 'artist' ? snapshot.name : snapshot.artist_name) || '',
  );
  return { artistId: String(artistId), artistName };
}

/** a case-insensitive match over what a person would type to find an issue */
export function issueMatchesText(issue: IssueRecord, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  const snapshot = parseSnapshot(issue.snapshot_data);
  const hay = [
    issue.title,
    issue.description,
    issue.reporter_name,
    snapshot.title,
    snapshot.name,
    snapshot.artist_name,
    snapshot.album_title,
    getIssueCategoryMeta(issue.category)?.label,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase();
  return hay.includes(needle);
}

export function formatStatusLabel(status: string): string {
  return getIssueStatusMeta(status)?.label || status.replace(/_/g, ' ');
}

export function getPriorityClassName(priority: string): IssuePriority {
  if (priority === 'high') return 'high';
  if (priority === 'low') return 'low';
  return 'normal';
}
