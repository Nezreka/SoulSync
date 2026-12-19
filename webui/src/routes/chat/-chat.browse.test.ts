import { describe, expect, it } from 'vitest';

import {
  baseName,
  fileBadge,
  folderBadge,
  selectionTotals,
  visibleDirs,
  visibleFiles,
} from './-chat.browse';

const dirs = [
  { name: 'Music\\Sigur Ros - Takk (2005) [FLAC]', file_count: 11 },
  { name: 'Music\\Radiohead - OK Computer 320', file_count: 12 },
  { name: 'Music\\Bjork - Homogenic', file_count: 10 },
];

describe('browsing shares', () => {
  it('names a soulseek path by its last part', () => {
    expect(baseName('Music\\Bjork - Homogenic\\01 Hunter.flac')).toBe('01 Hunter.flac');
    expect(baseName('a/b/c.mp3')).toBe('c.mp3');
  });

  it('filters folders by name, or by a loaded file in them', () => {
    expect(visibleDirs(dirs, 'takk', 'all', {}).map((d) => d.file_count)).toEqual([11]);
    const cache = { [dirs[2]!.name]: [{ filename: 'x\\Joga.flac', size: 1 }] };
    expect(visibleDirs(dirs, 'joga', 'all', cache).map((d) => d.file_count)).toEqual([10]);
  });

  it('filters by format from the folder name, or its loaded files', () => {
    expect(visibleDirs(dirs, '', 'flac', {}).map((d) => d.file_count)).toEqual([11]);
    expect(visibleDirs(dirs, '', '320', {}).map((d) => d.file_count)).toEqual([12]);
    const cache = { [dirs[2]!.name]: [{ filename: 'x\\Joga.flac', size: 1 }] };
    expect(visibleDirs(dirs, '', 'flac', cache).map((d) => d.file_count)).toEqual([11, 10]);
  });

  it('shows every file of a folder whose name matches, else the files that do', () => {
    const files = [
      { filename: 'a\\Joga.flac', size: 1 },
      { filename: 'a\\Hunter.flac', size: 2 },
    ];
    expect(visibleFiles('Bjork', files, 'bjork')).toHaveLength(2);
    expect(visibleFiles('Bjork', files, 'hunter').map((f) => f.size)).toEqual([2]);
  });

  it('badges folders and files by what they say', () => {
    expect(folderBadge('Takk 24bit 96kHz')?.label).toBe('FLAC 24-bit');
    expect(folderBadge('Takk [FLAC]')?.label).toBe('FLAC');
    expect(folderBadge('OK Computer V0')?.label).toBe('V0 VBR');
    expect(folderBadge('Homogenic')).toBeNull();
    expect(fileBadge('x 320.mp3')?.label).toBe('320');
    expect(fileBadge('x.m4a')?.label).toBe('AAC');
    expect(fileBadge('cover.jpg')).toBeNull();
  });

  it('totals what is ticked', () => {
    expect(
      selectionTotals({ a: { filename: 'a', size: 10 }, b: { filename: 'b', size: 5 } }),
    ).toEqual({ count: 2, bytes: 15 });
  });
});
