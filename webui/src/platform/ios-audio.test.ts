import { describe, expect, it } from 'vitest';

import { configureIOSAudioSession, letTheMicrophoneIn } from './ios-audio';

describe('iOS audio session', () => {
  it('requests playback on iPhone', () => {
    const nav = {
      userAgent: 'iPhone',
      platform: 'iPhone',
      maxTouchPoints: 5,
      audioSession: { type: 'auto' },
    };
    expect(configureIOSAudioSession(nav)).toBe(true);
    expect(nav.audioSession.type).toBe('playback');
  });

  it('recognizes iPad desktop mode', () => {
    const nav = { userAgent: 'Macintosh', platform: 'MacIntel', maxTouchPoints: 5 };
    expect(configureIOSAudioSession(nav)).toBe(true);
  });

  it('does not change other platforms', () => {
    const nav = {
      userAgent: 'Macintosh',
      platform: 'MacIntel',
      maxTouchPoints: 0,
      audioSession: { type: 'auto' },
    };
    expect(configureIOSAudioSession(nav)).toBe(false);
    expect(nav.audioSession.type).toBe('auto');
  });

  it('gives the microphone back what it needs, until something plays again', () => {
    const nav = {
      userAgent: 'iPhone',
      platform: 'iPhone',
      maxTouchPoints: 5,
      audioSession: { type: 'auto' },
    };
    configureIOSAudioSession(nav);
    letTheMicrophoneIn(nav as unknown as Navigator);
    expect(nav.audioSession.type).toBe('auto');
    configureIOSAudioSession(nav);
    expect(nav.audioSession.type).toBe('playback');
    // a browser without it, and a page that said something else
    expect(() => letTheMicrophoneIn({} as Navigator)).not.toThrow();
    const recording = { audioSession: { type: 'play-and-record' } };
    letTheMicrophoneIn(recording as unknown as Navigator);
    expect(recording.audioSession.type).toBe('play-and-record');
  });

  it('tolerates a rejected audio session type', () => {
    const nav = {
      userAgent: 'iPhone',
      platform: 'iPhone',
      maxTouchPoints: 5,
      audioSession: {
        get type() {
          return 'auto';
        },
        set type(_value: string) {
          throw new Error('unsupported');
        },
      },
    };
    expect(configureIOSAudioSession(nav)).toBe(true);
  });
});
