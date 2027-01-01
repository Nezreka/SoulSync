import { describe, expect, it, vi } from 'vitest';

import type { LiveChannel, LiveProgram } from './live';

import { tuneIn } from '../-ui/playback/tuner';
import { NO_GUIDE_DATA, liveChannelToGuideChannel, liveSchedule, stationLogo } from './live-guide';

const CH: LiveChannel = {
  id: 'c103',
  source_id: 's1',
  source_kind: 'm3u',
  guide_number: '103',
  name: 'BBC America',
  display_name: 'BBC America',
  stream_url: 'http://x/1',
  effective_epg_id: 'bbca.us',
  enabled: true,
};

const PROGS: LiveProgram[] = [
  { epg_channel_id: 'bbca.us', start_ts: 1000, end_ts: 4600, title: 'Doctor Who' } as LiveProgram,
  { epg_channel_id: 'bbca.us', start_ts: 4600, end_ts: 8200, title: 'Top Gear' } as LiveProgram,
];

describe('live tv on the guide timeline (#2672)', () => {
  it('is a guide channel with its real airings', () => {
    const ch = liveChannelToGuideChannel(CH, PROGS);
    expect(ch.id).toBe('live:c103');
    expect(ch.kind).toBe('live');
    expect(ch.number).toBe(103);
    // its number has its own column and "Live TV" says nothing (#2711 #2712)
    expect(ch.blurb).not.toContain('Live TV');
    expect(ch.blurb).not.toContain('103');
    const sched = liveSchedule(ch, PROGS);
    expect(sched.map((p) => [p.title, p.start, p.end])).toEqual([
      ['Doctor Who', 1_000_000, 4_600_000],
      ['Top Gear', 4_600_000, 8_200_000],
    ]);
  });

  it('a channel without listings says so', () => {
    const placeholder = { ...PROGS[0], title: 'BBC America', placeholder: true } as LiveProgram;
    const ch = liveChannelToGuideChannel(CH, [placeholder]);
    expect(ch.pool[0]?.title).toBe(NO_GUIDE_DATA);
  });

  it('tuning a live channel asks the guide to open its player', () => {
    const seen = vi.fn();
    document.addEventListener('soulsync:live-watch', (e) => seen((e as CustomEvent).detail));
    expect(tuneIn(liveChannelToGuideChannel(CH, PROGS))).toBe(true);
    expect(seen).toHaveBeenCalledWith({ id: 'c103' });
  });
});

describe('what the feed says reaches the guide (#2691 #2693 #2695)', () => {
  it('carries the logo, the groups and every mark', async () => {
    const { liveChannelToGuideChannel, liveFacts } = await import('./live-guide');
    const ch = {
      id: 'c1',
      source_id: 's',
      guide_number: '2.1',
      name: 'FOX 2',
      display_name: 'FOX 2',
      stream_url: 'x',
      effective_epg_id: 'fox2',
      enabled: true,
      logo: 'http://l/fox.png',
      logo_source: 'playlist' as const,
      groups: ['St. Louis locals'],
    };
    const prog = {
      epg_channel_id: 'fox2',
      start_ts: 0,
      end_ts: 3600,
      title: 'Game',
      is_live: 1,
      video_quality: 'HD' as const,
      rating: 'TV-PG',
      categories: ['Sports'],
      description: 'It is on.',
    };
    const channel = liveChannelToGuideChannel(ch, [prog]);
    expect(channel.logo).toBe('http://l/fox.png');
    expect(channel.groups).toEqual(['St. Louis locals']);
    expect(channel.pool[0].live).toMatchObject({
      live: true,
      quality: 'HD',
      rating: 'TV-PG',
      categories: ['Sports'],
      description: 'It is on.',
    });
    const blank = liveFacts({
      epg_channel_id: 'x',
      start_ts: 0,
      end_ts: 1,
      title: 'FOX 2',
      is_live: 1,
      placeholder: true,
    } as never);
    expect(blank).toMatchObject({ live: false, categories: [], placeholder: true });
  });
});

describe("a station's second line (#2712)", () => {
  const base = { ...CH, name: 'FOX 2', display_name: 'FOX 2', guide_number: '2.10' };

  it('is its call sign and its category, never its number or "Live TV"', async () => {
    const { liveChannelToGuideChannel } = await import('./live-guide');
    const ch = liveChannelToGuideChannel(
      { ...base, tvg_id: 'KTVI.us', groups: ['Live TV', 'News'] },
      PROGS,
    );
    expect(ch.blurb).toBe('KTVI • News');
    // the number as the station gives it, decimal and all
    expect(ch.numberLabel).toBe('2.10');
  });

  it('reads the call sign from a guide id with a broadcast suffix', async () => {
    const { callSign } = await import('./live-guide');
    expect(callSign('KTVIDT')).toBe('KTVI');
    expect(callSign('WABC-DT')).toBe('WABC');
    expect(callSign('KTVI.us')).toBe('KTVI');
    expect(callSign('bbca.us')).toBeNull();
    expect(callSign('I58646.json.schedulesdirect.org')).toBeNull();
  });

  it("leaves out what's missing, or already the name", async () => {
    const { liveChannelToGuideChannel } = await import('./live-guide');
    expect(liveChannelToGuideChannel({ ...base, effective_epg_id: 'x' }, PROGS).blurb).toBe('');
    const named = liveChannelToGuideChannel(
      { ...base, name: 'KTVI', display_name: 'KTVI', tvg_id: 'KTVI.us', groups: ['Local'] },
      PROGS,
    );
    expect(named.blurb).toBe('Local');
  });
});

describe('a station logo on an https page', () => {
  it('asks the server for a plain http one, which the browser would refuse', () => {
    expect(stationLogo('http://192.0.2.7:9191/logos/3?a=1&b=2', true)).toBe(
      '/api/image-proxy?url=http%3A%2F%2F192.0.2.7%3A9191%2Flogos%2F3%3Fa%3D1%26b%3D2',
    );
  });

  it('leaves the rest alone', () => {
    expect(stationLogo('https://l.test/fox.png', true)).toBe('https://l.test/fox.png');
    expect(stationLogo('/static/fox.png', true)).toBe('/static/fox.png');
    expect(stationLogo('http://l.test/fox.png', false)).toBe('http://l.test/fox.png');
    expect(stationLogo(null, true)).toBeNull();
    expect(stationLogo('', true)).toBeNull();
  });
});
