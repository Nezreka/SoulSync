import type { SceneAudio } from './scenes';

import scores from '../../../../../static/screensaver/scores.json';

export interface Arrangement {
  audio: SceneAudio;
  title: string;
  melody?: number[][];
  attack?: number;
  decay?: number;
}
export const frequency = (midi: number) => 440 * 2 ** ((midi - 69) / 12);

export function arrangements(id: string, original: SceneAudio): Arrangement[] {
  const options: Arrangement[] = [{ title: 'Original', audio: original }];
  if (id === 'toybox') {
    options[0].melody = [
      [76, 79, 83, 81],
      [76, 72, 69],
      [72, 76, 79, 76],
      [74, 71, 67],
    ];
    options[0].attack = 0.025;
    options[0].decay = 2.6;
    for (const [world, title, audio] of [
      [
        'sea',
        'Deep Sea',
        {
          chords: [
            [196, 246.94, 293.66, 392],
            [174.61, 220, 261.63, 349.23],
            [146.83, 220, 293.66, 440],
            [164.81, 246.94, 329.63, 392],
          ],
          volume: 0.6,
          wave: 'sine',
        },
      ],
      [
        'voyage',
        'Voyage',
        {
          chords: [
            [220, 329.63, 440, 554.37],
            [196, 293.66, 392, 493.88],
            [174.61, 261.63, 349.23, 440],
            [146.83, 220, 293.66, 369.99],
          ],
          volume: 0.5,
          wave: 'sine',
        },
      ],
    ] as [string, string, SceneAudio][]) {
      const [base, ...alternatives] = arrangements(world, audio);
      options.push({ ...base, title }, ...alternatives);
    }
    return options;
  }
  if (!Object.hasOwn(scores, id)) return options;
  for (const score of scores[id as keyof typeof scores]) {
    options.push({
      ...score,
      audio: {
        wave: score.wave === 'triangle' ? 'triangle' : 'sine',
        volume: score.volume,
        chords: score.chords.map((chord) => chord.map(frequency)),
      },
    });
  }
  return options;
}

const key = (id: string) => 'ss-player:screensaver-music:' + id;
export function readScore(id: string): string {
  try {
    return localStorage.getItem(key(id)) ?? 'Original';
  } catch {
    return 'Original';
  }
}
export function rememberScore(id: string, title: string) {
  try {
    localStorage.setItem(key(id), title);
  } catch {
    /* session only */
  }
}

// Four staggered attacks over each nine-second pad. The upper partial
// decays first so the struck notes melt back into the sustained chord.
export function playMotif(
  ctx: BaseAudioContext,
  output: AudioNode,
  score: Arrangement,
  at: number,
  now: number,
) {
  const notes = score.melody?.[at];
  if (!notes) return;
  const attack = score.attack ?? 0.08;
  const release = score.decay ?? 3;
  const spacing = notes.length === 2 ? 3.5 : notes.length === 3 ? 2.42 : 1.68;
  notes.forEach((note, i) => {
    const start = now + 0.6 + i * spacing + (at % 2 ? 0.22 : 0);
    for (const harmonic of [1, 2]) {
      const voice = ctx.createOscillator();
      voice.type = 'sine';
      voice.frequency.value = frequency(note) * harmonic;
      const envelope = ctx.createGain();
      const peak = (i === 0 ? 0.98 : 0.77) / harmonic ** 2;
      const end = start + attack + release / harmonic;
      envelope.gain.setValueAtTime(0, start);
      envelope.gain.linearRampToValueAtTime(peak, start + attack);
      envelope.gain.exponentialRampToValueAtTime(0.0001, end);
      voice.connect(envelope).connect(output);
      voice.onended = () => {
        voice.disconnect();
        envelope.disconnect();
      };
      voice.start(start);
      voice.stop(end + 0.02);
    }
  });
}
