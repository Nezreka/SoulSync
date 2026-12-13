import { describe, expect, it, vi } from 'vitest';

import { tuneIn } from '../-ui/playback/tuner';

import type { LiveChannel, LiveProgram } from './live';
import { NO_GUIDE_DATA, liveChannelToGuideChannel, liveSchedule } from './live-guide';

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
    expect(ch.blurb).toContain('Live TV');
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
