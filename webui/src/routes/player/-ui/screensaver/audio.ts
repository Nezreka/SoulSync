/**
 * the mood under a scene, synthesized: no audio files, just a slow pad
 * of chords from the scene's own frequencies through a lowpass, quiet
 * enough to sit under a room. off unless the device pref says on.
 *
 * a context made without a user gesture (the saver starting itself on
 * idle) begins suspended, and a suspended clock never advances: chords
 * scheduled into it would pile up silent and never sound even after a
 * later resume. so nothing is scheduled until the context is actually
 * running, and resume is retried — on a slow tick, on the tab coming
 * back, on focus — until it runs.
 */

import type { SceneAudio } from './scenes';

import { playMotif, type Arrangement } from './scores';

const CHORD_MS = 9_000;
const FADE_S = 2.5;
/** how long stop() takes to go quiet before the context closes */
const STOP_FADE_S = 0.35;
const RESUME_MS = 1_000;
/** the ceiling every scene's volume is scaled by: a pad, not a track */
const CEILING = 0.055;

const WAVES: readonly string[] = ['sine', 'triangle', 'sawtooth', 'square'];

interface Voice {
  oscs: OscillatorNode[];
  gain: GainNode;
}

/** a scene's audio, safe to schedule from; null when there is none */
export function cleanAudioInput(audio: SceneAudio | undefined): SceneAudio | null {
  if (!audio || typeof audio !== 'object') return null;
  const chords = Array.isArray(audio.chords)
    ? audio.chords.filter(
        (c): c is number[] =>
          Array.isArray(c) &&
          c.length > 0 &&
          c.every((f) => typeof f === 'number' && Number.isFinite(f)),
      )
    : [];
  if (!chords.length) return null;
  return {
    wave: WAVES.includes(audio.wave) ? audio.wave : 'sine',
    volume:
      typeof audio.volume === 'number' && Number.isFinite(audio.volume)
        ? Math.min(1, Math.max(0, audio.volume))
        : 0,
    chords,
  };
}

export class AmbientAudio {
  private ctx: AudioContext | null = null;
  private master: GainNode | null = null;
  private voice: Voice | null = null;
  private audio: SceneAudio | null = null;
  private timer = 0;
  private resumeTimer = 0;
  private chordAt = 0;
  private begun = false;

  private onWake = () => this.tryResume();

  private bridge = false;
  start(audio: SceneAudio, playlist: Arrangement[] = [], bridge = false) {
    this.stop();
    this.bridge = bridge;
    const clean = cleanAudioInput(audio);
    if (!clean) return;
    const AC: typeof AudioContext | undefined =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
    if (!AC) return;
    const ctx = new AC();
    this.ctx = ctx;
    this.audio = clean;
    this.playlist = playlist;
    this.track = 0;
    this.bars = 0;
    const master = ctx.createGain();
    master.gain.value = 0;
    const filter = ctx.createBiquadFilter();
    filter.type = 'lowpass';
    filter.frequency.value = 900;
    filter.Q.value = 0.4;
    master.connect(filter).connect(ctx.destination);
    this.master = master;
    this.chordAt = 0;
    this.begun = false;
    document.addEventListener('visibilitychange', this.onWake);
    window.addEventListener('focus', this.onWake);
    this.resumeTimer = window.setInterval(() => this.tryResume(), RESUME_MS);
    this.tryResume();
  }

  /** nudge the context awake; the first time it runs, the pad begins */
  private tryResume() {
    const ctx = this.ctx;
    if (!ctx) return;
    if (ctx.state === 'running') {
      this.begin();
      return;
    }
    void ctx
      .resume()
      .then(() => this.begin())
      .catch(() => {});
  }

  private playlist: Arrangement[] = [];
  private track = 0;
  private bars = 0;

  /** fade the master up and start the chord cycle, once the clock runs */
  private begin() {
    const ctx = this.ctx;
    const audio = this.audio;
    if (!ctx || !this.master || !audio || this.begun || ctx.state !== 'running') return;
    this.begun = true;
    window.clearInterval(this.resumeTimer);
    this.resumeTimer = 0;
    this.master.gain.linearRampToValueAtTime(CEILING * audio.volume, ctx.currentTime + FADE_S);
    this.playChord(0);
    this.timer = window.setInterval(() => {
      if (!this.audio || !this.master || ctx.state !== 'running') return;
      this.bars++;
      if (this.playlist.length > 1 && this.bars % 16 === 0) {
        this.track = (this.track + 1) % this.playlist.length;
        const next = cleanAudioInput(this.playlist[this.track].audio);
        if (!next) return;
        this.audio = next;
        this.chordAt = 0;
        this.master.gain.setValueAtTime(this.master.gain.value, ctx.currentTime);
        this.master.gain.linearRampToValueAtTime(
          CEILING * this.audio.volume,
          ctx.currentTime + FADE_S,
        );
      } else this.chordAt = (this.chordAt + 1) % this.audio.chords.length;
      this.playChord(this.chordAt);
    }, CHORD_MS);
  }

  private playChord(at: number) {
    const ctx = this.ctx;
    const audio = this.audio;
    if (!ctx || !this.master || !audio) return;
    const now = ctx.currentTime;
    // fade the old chord out under the new one, then let its nodes go:
    // a stopped oscillator's gain left connected is an orphan the graph
    // keeps for the whole run
    if (this.voice) {
      const old = this.voice;
      old.gain.gain.cancelScheduledValues(now);
      old.gain.gain.setValueAtTime(old.gain.gain.value, now);
      old.gain.gain.linearRampToValueAtTime(0, now + FADE_S);
      window.setTimeout(
        () => {
          old.oscs.forEach((o) => {
            try {
              o.stop();
            } catch {
              // already stopped
            }
            o.disconnect();
          });
          old.gain.disconnect();
        },
        (FADE_S + 0.5) * 1000,
      );
    }
    const gain = ctx.createGain();
    gain.gain.value = 0;
    gain.gain.linearRampToValueAtTime(1, now + FADE_S);
    gain.connect(this.master);
    const freqs = audio.chords[at] ?? audio.chords[0] ?? [];
    const oscs = freqs.flatMap((f) => {
      // two slightly detuned voices per note keep the pad breathing
      return [-4, 3].map((cents) => {
        const osc = ctx.createOscillator();
        osc.type = audio.wave;
        osc.frequency.value = f;
        osc.detune.value = cents;
        osc.connect(gain);
        osc.start();
        return osc;
      });
    });
    this.voice = { oscs, gain };
    const arrangement = this.playlist[this.track];
    if (arrangement) playMotif(ctx, gain, arrangement, at, now);
    if (this.bridge && at % 2 === 0) {
      // A quiet two-note acknowledgement through the same mute and fade path.
      for (const i of [0, 1]) {
        const tone = ctx.createOscillator(),
          envelope = ctx.createGain();
        const start = now + 3.2 + i * 0.17;
        tone.frequency.value = (freqs[0] ?? 110) * (i ? 4 : 3);
        envelope.gain.setValueAtTime(0, start);
        envelope.gain.linearRampToValueAtTime(0.095, start + 0.012);
        envelope.gain.exponentialRampToValueAtTime(0.0001, start + 0.15);
        tone.connect(envelope);
        envelope.connect(gain);
        tone.onended = () => {
          tone.disconnect();
          envelope.disconnect();
        };
        tone.start(start);
        tone.stop(start + 0.16);
      }
    }
  }

  stop() {
    window.clearInterval(this.timer);
    this.timer = 0;
    window.clearInterval(this.resumeTimer);
    this.resumeTimer = 0;
    document.removeEventListener('visibilitychange', this.onWake);
    window.removeEventListener('focus', this.onWake);
    const ctx = this.ctx;
    const master = this.master;
    const voice = this.voice;
    this.ctx = null;
    this.master = null;
    this.voice = null;
    this.audio = null;
    this.begun = false;
    if (!ctx) return;
    const silence = () => {
      voice?.oscs.forEach((o) => {
        try {
          o.stop();
        } catch {
          // already stopped
        }
        o.disconnect();
      });
      voice?.gain.disconnect();
      void ctx.close().catch(() => {});
    };
    if (master && ctx.state === 'running') {
      // a short fade out first: cutting a sounding pad mid-wave pops
      const now = ctx.currentTime;
      master.gain.cancelScheduledValues(now);
      master.gain.setValueAtTime(master.gain.value, now);
      master.gain.linearRampToValueAtTime(0, now + STOP_FADE_S);
      window.setTimeout(silence, (STOP_FADE_S + 0.1) * 1000);
    } else {
      // a suspended clock can't run a fade; it never sounded anyway
      silence();
    }
  }
}
