/**
 * this server's converting, admins only: how many video conversions run at
 * once, the GPU (auto, off, or one named backend), what the server found and
 * why anything is off, a test that runs a real clip through the GPU, and how
 * big the cache of songs converted for browsers may get.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import {
  clearSongCache,
  convertingKey,
  convertingQuery,
  GPU_NAMES,
  saveConverting,
  testGpu,
  type ConvertingStatus,
  type GpuMode,
} from '../../-lib/converting';
import { notifyError } from '../notice';
import { Card, Choices, Row, Switch, useSaved } from './kit';
import p from './settings.module.css';

const SLOTS = [1, 2, 3, 4, 6, 8];
const REMOTE_MBPS = [0, 4, 8, 12, 20, 40];
const CACHE_GB = [1, 2, 5, 10, 20, 50];

/** "1.2 GB" / "340 MB" */
export function sizeWords(bytes: number): string {
  if (bytes >= 1024 ** 3) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  return `${Math.round(bytes / 1024 ** 2)} MB`;
}

/** "12 songs, 340 MB of 5 GB" */
export function songCacheWords(c: NonNullable<ConvertingStatus['song_cache']>): string {
  const n = `${c.songs} song${c.songs === 1 ? '' : 's'}`;
  return `${n}, ${sizeWords(c.bytes)} of ${c.gb} GB.`;
}
const withNow = (choices: number[], v: number) =>
  choices.includes(v) ? choices : [...choices, v].sort((a, b) => a - b);

/** "NVIDIA GPU on /dev/dri/renderD128" or "the CPU" */
export function usingWords(s: ConvertingStatus): string {
  if (!s.ffmpeg) return "Nothing: SoulSync can't find ffmpeg.";
  if (s.using.key === 'cpu')
    return s.gpu === 'off' ? 'The CPU (GPU off).' : 'The CPU. No GPU worked.';
  return `${s.using.label}${s.using.device ? ` (${s.using.device})` : ''}.`;
}

function testWords(t: NonNullable<ConvertingStatus['test']>): string {
  if (!t.ok) return `Test failed on ${t.label ?? 'the GPU'}: ${t.reason || 'no reason given'}`;
  const where = t.hw_decode ? 'decoded, scaled and encoded on the GPU' : 'encoded';
  return `Test passed: a 1080p clip ${where} by ${t.label} in ${t.seconds ?? '?'}s.${t.note ? ` ${t.note}` : ''}`;
}

export function ConvertingSection() {
  const queryClient = useQueryClient();
  const onSaved = useSaved();
  const q = useQuery(convertingQuery());
  const put = (next: ConvertingStatus) => queryClient.setQueryData(convertingKey, next);
  const save = useMutation({
    mutationFn: saveConverting,
    onSuccess: (next) => {
      put(next);
      onSaved();
    },
    onError: notifyError("Couldn't save that setting"),
  });
  const test = useMutation({
    mutationFn: testGpu,
    onSuccess: put,
    onError: notifyError("Couldn't run the test"),
  });
  const clear = useMutation({
    mutationFn: clearSongCache,
    onSuccess: (next) => {
      put(next);
      onSaved();
    },
    onError: notifyError("Couldn't empty the song cache"),
  });
  const s = test.data ?? q.data;
  if (q.isPending) return <p className={p.quiet}>Loading…</p>;
  if (q.isError || !s) return <p className={p.quiet}>Only an admin can change these.</p>;
  const modes = (s.modes.length ? s.modes : (['auto', 'off'] as GpuMode[])).filter(
    (m) => m === 'auto' || m === 'off' || m === s.gpu || s.tried.some((t) => t.key === m),
  );
  const problems = [
    ...s.broken.map((b) => `${b.label} is off until tested again: ${b.reason}`),
    ...s.decode_cpu.map(
      (d) => `${d.bit_depth}-bit ${d.codec.toUpperCase()} decodes on the CPU: ${d.reason}`,
    ),
  ];
  return (
    <Card>
      <Row
        label="Converting with"
        help="Video a screen can't play is converted as it streams. A GPU does it many times faster than the CPU, free."
      >
        <span className={p.tileValue}>{usingWords(s)}</span>
      </Row>
      <Row
        stacked
        label="GPU"
        help="Auto uses the first GPU that passes a test. Pick one to use only that, or turn it off."
      >
        <Choices
          label="GPU"
          options={modes.map((m) => ({ value: m, label: GPU_NAMES[m] ?? m }))}
          value={s.gpu}
          disabled={save.isPending}
          onPick={(gpu) => save.mutate({ gpu })}
        />
      </Row>
      {s.devices.length > 1 ? (
        <Row stacked label="Card" help="This server has more than one. Auto tries each.">
          <Choices
            label="Card"
            options={['auto', ...s.devices].map((d) => ({
              value: d,
              label: d === 'auto' ? 'Auto' : d.replace('/dev/dri/', ''),
            }))}
            value={s.device}
            disabled={save.isPending}
            onPick={(device) => save.mutate({ device })}
          />
        </Row>
      ) : null}
      <Row
        stacked
        label="Converting 4K"
        help="A 4K file a screen can't play is converted only when there's no smaller copy that plays. Ask lets the person choose (convert, play the original, or get a smaller copy); converting 4K works the server hard."
      >
        <Choices
          label="Converting 4K"
          options={[
            { value: 'ask', label: 'Ask first' },
            { value: 'allow', label: 'Just convert' },
            { value: 'never', label: 'Never' },
          ]}
          value={s.four_k ?? 'ask'}
          disabled={save.isPending}
          onPick={(four_k) => save.mutate({ four_k })}
        />
      </Row>
      <Row
        stacked
        label="Remote streaming cap"
        help="Maximum video bitrate for viewers outside your home network. Unlimited lets remote players pick based on their own connection speed."
      >
        <Choices
          label="Remote streaming cap"
          options={withNow(REMOTE_MBPS, s.remote_bitrate_mbps ?? 0).map((n) => ({
            value: n,
            label: n === 0 ? 'Unlimited' : `${n} Mbps`,
          }))}
          value={s.remote_bitrate_mbps ?? 0}
          disabled={save.isPending}
          onPick={(remote_bitrate_mbps) => save.mutate({ remote_bitrate_mbps })}
        />
      </Row>
      <Row
        stacked
        label="Conversions at once"
        help={`Players and casts. Past this a screen is told the server is busy.${
          s.in_use != null ? ` ${s.in_use} running now.` : ''
        }`}
      >
        <Choices
          label="Conversions at once"
          options={withNow(SLOTS, s.slots).map((n) => ({ value: n, label: String(n) }))}
          value={s.slots}
          disabled={save.isPending}
          onPick={(slots) => save.mutate({ slots })}
        />
      </Row>
      {s.wake_drives !== undefined ? (
        <Row
          label="Start sleeping drives early"
          help="When somebody opens a movie or show, the drive it's on starts right away. Off: it starts when they press Play, which can take 20 seconds."
        >
          <Switch
            label="Start sleeping drives early"
            on={s.wake_drives}
            busy={save.isPending}
            onChange={(wake_drives) => save.mutate({ wake_drives })}
          />
        </Row>
      ) : null}
      <Row
        label="Test the GPU"
        help={
          s.test
            ? testWords(s.test)
            : 'Finds the GPU again and runs a real clip through it. Anything marked off gets another go.'
        }
      >
        <div className={p.buttons}>
          <button
            type="button"
            className={p.pill}
            data-tone="go"
            disabled={test.isPending || !s.ffmpeg}
            onClick={() => test.mutate()}
            data-nav
          >
            {test.isPending ? 'Testing…' : 'Test GPU'}
          </button>
        </div>
      </Row>
      {s.song_cache ? (
        <Row
          stacked
          label="Songs converted for browsers"
          help={`ALAC, AIFF, WMA and other songs a browser can't play are converted once and kept, so they start at once next time. The songs played longest ago go first. ${songCacheWords(s.song_cache)}`}
        >
          <Choices
            label="Song cache size"
            options={withNow(CACHE_GB, s.song_cache.gb).map((n) => ({
              value: n,
              label: `${n} GB`,
            }))}
            value={s.song_cache.gb}
            disabled={save.isPending}
            onPick={(song_cache_gb) => save.mutate({ song_cache_gb })}
          />
        </Row>
      ) : null}
      {s.song_cache ? (
        <Row
          label="Empty the song cache"
          help="Every converted song goes. Each is converted again the next time it plays."
        >
          <div className={p.buttons}>
            <button
              type="button"
              className={p.pill}
              disabled={clear.isPending || !s.song_cache.songs}
              onClick={() => clear.mutate()}
              data-nav
            >
              {clear.isPending ? 'Emptying…' : 'Empty it'}
            </button>
          </div>
        </Row>
      ) : null}
      {s.tried.length ? (
        <Row
          stacked
          label="What was tried"
          help={s.tried
            .map((t) => `${t.label}: ${t.works ? 'works' : t.reason || "didn't work"}`)
            .join(' · ')}
        >
          <span />
        </Row>
      ) : null}
      {problems.length || s.last_fallback ? (
        <Row
          stacked
          label="Fell back to the CPU"
          help={[...problems, s.last_fallback?.what].filter(Boolean).join(' · ')}
        >
          <span />
        </Row>
      ) : null}
    </Card>
  );
}
