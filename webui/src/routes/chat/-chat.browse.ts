/**
 * browsing someone's shares (chat.js renderBrowseTree and friends): the
 * folder filter (text, and a format chip that reads the folder's name
 * and, once its files are loaded, the files), the folder and file
 * quality badges, and the selection's totals. pure, so the drawer is
 * only drawing.
 */

export interface ShareDir {
  name: string;
  file_count: number;
}

export interface ShareFile {
  filename: string;
  size: number;
}

export type FormatFilter = 'all' | 'flac' | '320' | 'vbr';

/** the last part of a soulseek path (they use \\ as often as /) */
export function baseName(path: string): string {
  const parts = String(path).split(/[\\/]/);
  return parts[parts.length - 1] || path;
}

function formatMatches(fmt: FormatFilter, dir: string, files: ShareFile[] | undefined): boolean {
  const s = dir.toLowerCase();
  if (fmt === 'flac') {
    return (
      /(flac|24bit|24-bit|lossless|alac|vinyl)/i.test(s) ||
      !!files?.some((x) => /\.flac$/i.test(x.filename))
    );
  }
  if (fmt === '320') {
    return /(320|320k|320kbps|cbr)/i.test(s) || !!files?.some((x) => /320/i.test(x.filename));
  }
  if (fmt === 'vbr') {
    return (
      (/(v0|v2|vbr|mp3)/i.test(s) && !/(320|flac|lossless)/i.test(s)) ||
      !!files?.some((x) => /\.(mp3|aac|m4a)$/i.test(x.filename) && !/320/i.test(x.filename))
    );
  }
  return true;
}

/** the folders to show: the format chip, then the text (a folder's own name, or a loaded file in it), 500 at most */
export function visibleDirs(
  dirs: readonly ShareDir[],
  filter: string,
  fmt: FormatFilter,
  cache: Readonly<Record<string, ShareFile[]>>,
): ShareDir[] {
  const f = filter.trim().toLowerCase();
  return dirs
    .filter((d) => formatMatches(fmt, d.name, cache[d.name]))
    .filter(
      (d) =>
        !f ||
        d.name.toLowerCase().includes(f) ||
        !!cache[d.name]?.some((x) => x.filename.toLowerCase().includes(f)),
    )
    .slice(0, 500);
}

/** the files to show in an open folder: all, or the ones the text names (the folder's name counts) */
export function visibleFiles(
  dir: string,
  files: readonly ShareFile[],
  filter: string,
): ShareFile[] {
  const f = filter.trim().toLowerCase();
  if (!f || dir.toLowerCase().includes(f)) return [...files];
  return files.filter((x) => x.filename.toLowerCase().includes(f));
}

/** the folder's badge: what its name says it holds */
export function folderBadge(dir: string): { label: string; kind: string } | null {
  const s = dir.toLowerCase();
  if (/(24[\s-]?bit|24\/96|24\/192|96khz|192khz|hi[\s-]?res)/i.test(s))
    return { label: 'FLAC 24-bit', kind: 'flac' };
  if (/(flac|lossless|alac)/i.test(s)) return { label: 'FLAC', kind: 'flac' };
  if (/(vinyl|lp[\s\-_]rip|vinylrip)/i.test(s)) return { label: 'VINYL', kind: 'vinyl' };
  if (/(\bwav\b|\.wav)/i.test(s)) return { label: 'WAV', kind: 'wav' };
  if (/(320|320k|320kbps|cbr)/i.test(s)) return { label: '320K', kind: '320' };
  if (/(v0|v2|vbr)/i.test(s)) return { label: 'V0 VBR', kind: 'vbr' };
  return null;
}

/** a file's badge: its format, an mp3's bitrate when the name says */
export function fileBadge(name: string): { label: string; kind: string } | null {
  const lower = name.toLowerCase();
  if (lower.endsWith('.flac')) return { label: 'FLAC', kind: 'flac' };
  if (lower.endsWith('.wav')) return { label: 'WAV', kind: 'wav' };
  if (lower.endsWith('.mp3')) {
    const m = /(320|256|192|v0|v2)/i.exec(lower);
    return { label: m ? m[1]!.toUpperCase() : 'MP3', kind: 'mp3' };
  }
  if (lower.endsWith('.m4a') || lower.endsWith('.aac')) return { label: 'AAC', kind: 'mp3' };
  return null;
}

export function selectionTotals(selected: Readonly<Record<string, ShareFile>>): {
  count: number;
  bytes: number;
} {
  const all = Object.values(selected);
  return { count: all.length, bytes: all.reduce((n, f) => n + (Number(f.size) || 0), 0) };
}
