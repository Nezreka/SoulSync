/**
 * the skins, beside the player they change: a click puts one on, and the
 * real player shows it with the song you're hearing. nothing to confirm.
 * what people here share is only copied to you when you leave with it on.
 */

import { useCallback, useEffect, useMemo, useRef, useState, type DragEvent } from 'react';

import { visiting } from '@/platform/share-visit';

import type { Cover } from '../../../-skins/cover';
import type { Scene } from '../../../-skins/scene';

import { paintCard } from '../../../-skins/card';
import { lookOf } from '../../../-skins/look';
import {
  offered,
  type SharedSkin,
  sharedSkins,
  shareSkin,
  unshareSkin,
} from '../../../-skins/shared';
import { SHELF } from '../../../-skins/shelf';
import { MOST_LETTERS, readSkin, type Skin, writeSkin } from '../../../-skins/skin';
import { drawable } from '../../../-skins/stages';
import { rename, same, skins, useSkins } from '../../../-skins/store';
import { CloseIcon } from '../icons';
import { SkinEditor } from './skin-editor';
import s from './skins.module.css';

const say = (line: string, kind: 'success' | 'info' | 'error' = 'success') =>
  window.showToast?.(line, kind);

/** the words of an error, or ours when it has none for a person */
const why = (e: unknown, otherwise: string) =>
  e instanceof Error && e.message && !/HTTP|fetch/i.test(e.message) ? e.message : otherwise;

/** cards are drawn a few at a time, so opening the list doesn't hold up the page */
const waiting: (() => void)[] = [];
let drawing = 0;
function later(job: () => void): () => void {
  waiting.push(job);
  const run = () => {
    for (const next of waiting.splice(0, 3)) next();
    drawing = waiting.length ? requestAnimationFrame(run) : 0;
  };
  drawing ||= requestAnimationFrame(run);
  return () => {
    const at = waiting.indexOf(job);
    if (at >= 0) waiting.splice(at, 1);
  };
}

export interface CardSong {
  title: string;
  artist: string;
  duration: number;
  wave: readonly number[];
  cover: Cover;
}

function Card({
  skin,
  song,
  line,
  on,
  onPick,
}: {
  skin: Skin;
  song: CardSong;
  /** whose it is, under the name */
  line?: string;
  on: boolean;
  onPick: () => void;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const { title, artist, duration, wave, cover } = song;
  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    return later(() => {
      const g = el.getContext('2d');
      const box = el.getBoundingClientRect();
      if (!g || !box.width) return;
      const scale = Math.min(2, window.devicePixelRatio || 1);
      el.width = Math.round(box.width * scale);
      el.height = Math.round(box.height * scale);
      g.setTransform(scale, 0, 0, scale, 0, 0);
      const scene: Scene = {
        look: lookOf(skin, cover.colors),
        title,
        artist,
        art: cover.img,
        playing: false,
        at: 0.38,
        off: false,
        held: false,
        duration,
        wave,
        live: false,
        lean: { x: 0, y: 0 },
      };
      paintCard(g, box.width, box.height, scale, scene);
    });
  }, [skin, title, artist, duration, wave, cover]);
  return (
    <button
      type="button"
      className={s.card}
      aria-pressed={on}
      title={skin.name}
      onClick={onPick}
      data-nav
    >
      <canvas ref={canvas} className={s.cardPicture} aria-hidden="true" />
      <span className={s.cardName}>{skin.name}</span>
      {line ? <span className={s.cardLine}>{line}</span> : null}
    </button>
  );
}

function save(skin: Skin) {
  const url = URL.createObjectURL(new Blob([writeSkin(skin)], { type: 'application/json' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = `${skin.id}.json`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** a skin somebody made, as one of your own */
function bring(text: string) {
  const got = readSkin(text);
  if (typeof got === 'string') return say(got, 'error');
  if (!drawable(got)) return say(`${got.name} only works in the app so far.`, 'info');
  say(`${skins.take(got).name} is added`);
}

export function SkinPicker({ song, onClose }: { song: CardSong; onClose: () => void }) {
  const { on, own } = useSkins();
  const [changing, setChanging] = useState(false);
  const [shared, setShared] = useState<SharedSkin[] | null>(null);
  const [trying, setTrying] = useState<SharedSkin | null>(null);
  const [busy, setBusy] = useState(false);
  const file = useRef<HTMLInputElement>(null);
  const root = useRef<HTMLElement>(null);
  const visitor = visiting();

  const load = useCallback(async (signal?: AbortSignal) => {
    try {
      const got = await sharedSkins(signal);
      if (!signal?.aborted) setShared(got);
    } catch {
      /* an older server, or none to reach: only your own and ours */
    }
  }, []);
  useEffect(() => {
    if (visitor) return;
    const stop = new AbortController();
    void load(stop.signal);
    return () => stop.abort();
  }, [load, visitor]);

  // somebody's look that's on when you leave is yours from then on
  const leaving = useRef(trying);
  leaving.current = trying;
  const keepIt = () => {
    const now = leaving.current;
    leaving.current = null;
    setTrying(null);
    if (now) skins.take(now.skin);
  };
  useEffect(
    () => () => {
      if (leaving.current) skins.take(leaving.current.skin);
    },
    [],
  );
  useEffect(() => {
    root.current?.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: 'center' });
  }, [changing]);

  const others = useMemo(
    () => offered(own, shared ?? []).filter((o) => drawable(o.skin)),
    [own, shared],
  );
  const mine = own.some((o) => o.id === on.id);
  const yours = trying
    ? trying.yours
      ? trying
      : null
    : (shared?.find((o) => o.yours && o.id === on.id) ?? null);

  const ask = async (what: () => Promise<string>, failed: string) => {
    if (busy) return;
    setBusy(true);
    try {
      say(await what());
      await load();
    } catch (e) {
      say(why(e, failed), 'error');
    } finally {
      setBusy(false);
    }
  };
  const share = () =>
    ask(async () => {
      if (yours) {
        await shareSkin(on);
        return `Everyone gets the new ${on.name} now`;
      }
      const taken = (shared ?? []).filter((o) => o.yours).map((o) => o.id);
      const [next, named] = rename(own, on, on.name, taken);
      await shareSkin(named);
      skins.set(named, next);
      return `Everyone on this server can use ${named.name} now`;
    }, "Couldn't share it. Try again in a moment.");
  const unshare = (one: SharedSkin) =>
    ask(async () => {
      await unshareSkin(one.id);
      return `${one.skin.name} isn't shared any more`;
    }, "Couldn't take it back. Try again in a moment.");
  const remove = async () => {
    const sure = await window.showConfirmDialog?.({
      title: `Delete ${on.name}?`,
      message: yours
        ? 'It goes from this browser and from what you share. Whoever took it keeps their copy.'
        : 'It goes from this browser.',
      confirmText: 'Delete',
      destructive: true,
    });
    if (!sure) return;
    const was = yours;
    skins.remove(on.id);
    if (was) void unshare(was);
    else say(`${on.name} is deleted`);
  };

  const pick = (skin: Skin, from: SharedSkin | null) => {
    setTrying(from);
    if (from) skins.tryOn(skin);
    else skins.set(skin);
  };
  const open = async (one: File | undefined) => {
    if (!one) return;
    if (one.size > MOST_LETTERS * 4) return say('That file is too big for a skin.', 'error');
    bring(await one.text());
  };
  const drop = (e: DragEvent) => {
    e.preventDefault();
    void open(e.dataTransfer.files[0]);
  };

  const group = (title: string, list: { skin: Skin; from: SharedSkin | null }[]) =>
    list.length ? (
      <section key={title} className={s.group}>
        <h3 className={s.groupName}>{title}</h3>
        <div className={s.cards}>
          {list.map(({ skin, from }) => (
            <Card
              key={skin.id}
              skin={skin}
              song={song}
              line={from ? (from.yours ? 'shared by you' : `from ${skin.by}`) : undefined}
              on={skin.id === on.id}
              onPick={() => pick(skin, from)}
            />
          ))}
        </div>
      </section>
    ) : null;

  return (
    <aside
      ref={root}
      className={s.picker}
      role="dialog"
      aria-label="Skins"
      onDragOver={(e) => e.preventDefault()}
      onDrop={drop}
    >
      <header className={s.pickerTop}>
        <h2 className={s.pickerName}>{changing ? `Change ${on.name}` : 'Skins'}</h2>
        <button
          type="button"
          className={s.word}
          onClick={() => {
            if (!changing) keepIt();
            setChanging((v) => !v);
          }}
          data-nav
        >
          {changing ? 'All skins' : 'Change this one'}
        </button>
        <button
          type="button"
          className={s.close}
          aria-label="Close the skins"
          onClick={onClose}
          data-nav
        >
          <CloseIcon />
        </button>
      </header>
      <div className={s.pickerBody}>
        {changing ? (
          <SkinEditor on={on} own={own} colors={song.cover.colors} />
        ) : (
          <>
            {group(
              'Yours',
              own.filter(drawable).map((skin) => ({ skin, from: null })),
            )}
            {group(
              'From people here',
              others.map((from) => ({ skin: from.skin, from })),
            )}
            {group(
              own.length || others.length ? 'From SoulSync' : 'All of them',
              SHELF.filter(drawable).map((skin) => ({ skin, from: null })),
            )}
          </>
        )}
      </div>
      <footer className={s.pickerFoot}>
        {!visitor && mine && !yours ? (
          <button type="button" className={s.pill} disabled={busy} onClick={share} data-nav>
            Share with everyone here
          </button>
        ) : null}
        {yours && mine && !same(yours.skin, on) ? (
          <button type="button" className={s.pill} disabled={busy} onClick={share} data-nav>
            Share the change
          </button>
        ) : null}
        {yours ? (
          <button
            type="button"
            className={s.pill}
            disabled={busy}
            onClick={() => unshare(yours)}
            data-nav
          >
            Stop sharing
          </button>
        ) : null}
        <button type="button" className={s.pill} onClick={() => save(on)} data-nav>
          Save as a file
        </button>
        <button type="button" className={s.pill} onClick={() => file.current?.click()} data-nav>
          Open a file
        </button>
        {mine ? (
          <button type="button" className={s.pill} disabled={busy} onClick={remove} data-nav>
            Delete
          </button>
        ) : null}
        <input
          ref={file}
          type="file"
          accept=".json,application/json"
          hidden
          onChange={(e) => {
            void open(e.target.files?.[0]);
            e.target.value = '';
          }}
        />
      </footer>
    </aside>
  );
}
