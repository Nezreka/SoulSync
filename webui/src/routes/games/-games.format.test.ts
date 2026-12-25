import { describe, expect, it } from 'vitest';

import type { GamesMetadata } from './-games.types';

import {
  completenessPct,
  formatBytes,
  initialsFor,
  ownedLabel,
  ownedState,
  parseGenres,
  playersLabel,
  saveName,
  saveText,
} from './-games.format';

describe('ownedState / ownedLabel', () => {
  it('owned only when the server says the full set is filed', () => {
    expect(ownedState({ owned: true, roms_owned: 2, roms_total: 2 })).toBe('owned');
    expect(ownedLabel({ owned: true, roms_owned: 2, roms_total: 2 })).toBe('Owned');
  });

  it('one of two discs is partial, never owned', () => {
    const partial = { owned: false, roms_owned: 1, roms_total: 2 };
    expect(ownedState(partial)).toBe('partial');
    expect(ownedLabel(partial)).toBe('1 of 2 roms');
  });

  it('nothing filed is missing', () => {
    const missing = { owned: false, roms_owned: 0, roms_total: 3 };
    expect(ownedState(missing)).toBe('missing');
    expect(ownedLabel(missing)).toBe('Missing');
  });

  it('a zero-rom game is missing, not partial', () => {
    expect(ownedState({ owned: false, roms_owned: 0, roms_total: 0 })).toBe('missing');
  });
});

describe('completenessPct', () => {
  it('rounds to a whole percent', () => {
    expect(completenessPct(0)).toBe('0%');
    expect(completenessPct(1)).toBe('100%');
    expect(completenessPct(0.666)).toBe('67%');
  });
});

describe('parseGenres', () => {
  it('reads the JSON array the server stores', () => {
    expect(parseGenres('["Role-playing (RPG)", "Adventure"]')).toEqual([
      'Role-playing (RPG)',
      'Adventure',
    ]);
  });

  it('tolerates a plain string and empties', () => {
    expect(parseGenres('Platform')).toEqual(['Platform']);
    expect(parseGenres(null)).toEqual([]);
    expect(parseGenres('')).toEqual([]);
    expect(parseGenres('[]')).toEqual([]);
  });
});

describe('playersLabel', () => {
  const meta = (patch: Partial<GamesMetadata>): GamesMetadata => ({
    igdb_id: 1,
    name: 'Game',
    slug: null,
    summary: null,
    genres: null,
    release_date: null,
    developer: null,
    publisher: null,
    rating: null,
    max_players_offline: null,
    max_players_online: null,
    coop: null,
    splitscreen: null,
    cover_url: null,
    enrichment_state: 'enriched',
    enrichment_error: null,
    enriched_at: null,
    ...patch,
  });

  it('is null without metadata or counts', () => {
    expect(playersLabel(null)).toBeNull();
    expect(playersLabel(meta({}))).toBeNull();
  });

  it('reads single and multiplayer counts', () => {
    expect(playersLabel(meta({ max_players_offline: 1 }))).toBe('1 player');
    expect(playersLabel(meta({ max_players_offline: 2, max_players_online: 4 }))).toBe(
      'Up to 4 players',
    );
  });

  it('adds the co-op and splitscreen flags', () => {
    expect(playersLabel(meta({ max_players_offline: 2, coop: 1, splitscreen: 1 }))).toBe(
      'Up to 2 players · Co-op · Splitscreen',
    );
  });
});

describe("a game's own save", () => {
  const sram = {
    id: 1,
    profile_id: 1,
    game_id: 7,
    size: 8192,
    sha256: null,
    updated_at: '2026-12-23 19:44:01',
  };

  it('is called what the console calls it', () => {
    expect(saveName({ kind: 'battery' })).toBe('Battery save');
    expect(saveName({ kind: 'card' })).toBe('Memory card');
    expect(saveName({ kind: 'console' })).toBe('In-game saves');
  });

  it('says when it was written, or how to get one', () => {
    expect(saveText({ kind: 'card', note: '', sram })).toMatch(/^Last saved .+ · 8(\.0)? KB$/);
    expect(saveText({ kind: 'battery', note: '', sram: null })).toMatch(/Save inside the game/);
  });

  it("never says there's nothing on a console that keeps them itself", () => {
    const note = "Kept on the console's memory card, with its other games'.";
    expect(saveText({ kind: 'console', note, sram: null })).toBe(note);
  });
});

describe('formatBytes', () => {
  it('formats the rom sizes', () => {
    expect(formatBytes(null)).toBe('—');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(4 * 1024 * 1024)).toBe('4.0 MB');
  });
});

describe('initialsFor', () => {
  it('takes them from the title, not from what a DAT adds to it', () => {
    expect(initialsFor('Super Mario World (USA)')).toBe('SM');
    expect(initialsFor('BioShock (World) (En,Fr,De,Es,It)')).toBe('BI');
    expect(initialsFor('BioShock 2 (USA, Europe)')).toBe('B2');
    expect(initialsFor('Castlevania - Aria of Sorrow (USA)')).toBe('CA');
    expect(initialsFor('!Clik! (World) (Proto 1)')).toBe('CL');
    expect(initialsFor('(untitled)')).toBe('(U');
    expect(initialsFor('')).toBe('?');
  });
});

describe('a multi-disc game counts discs', () => {
  it('says how many discs are filed, and how many it has', () => {
    expect(
      ownedLabel({ owned: false, roms_owned: 2, roms_total: 8, disc_count: 4, discs_owned: 1 }),
    ).toBe('1 of 4 discs');
    expect(
      ownedLabel({ owned: true, roms_owned: 8, roms_total: 8, disc_count: 4, discs_owned: 4 }),
    ).toBe('Owned · 4 discs');
    expect(ownedLabel({ owned: false, roms_owned: 1, roms_total: 2 })).toBe('1 of 2 roms');
  });
});
