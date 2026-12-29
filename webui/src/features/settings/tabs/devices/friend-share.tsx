/**
 * A linked friend's Sharing window (Settings > Devices > Friend servers):
 * what their server may browse and play here, and which of your people may
 * visit their place. Nothing is shared until something is ticked here.
 */

import { useEffect, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';

import { Btn, Note } from '../../ui';
import {
  type CopyLimits,
  type FriendCopying,
  type FriendMusic,
  type FriendServer,
  type FriendShare,
  getCopying,
  getCopyLimits,
  getFriendMusic,
  getShare,
  getVisitors,
  mergeFriendMusic,
  saveCopyLimits,
  saveShare,
  saveVisitors,
  searchFriend,
  type ShareOptions,
  type Visitors,
} from './friend-servers.api';
import s from './friend-share.module.css';

/** the speed limits offered, in kbps; 0 is none */
export const SPEEDS = [
  [3000, '3 Mbps (720p)'],
  [8000, '8 Mbps (1080p)'],
  [20000, '20 Mbps (high 1080p)'],
  [40000, '40 Mbps (4K)'],
  [0, 'No limit'],
] as const;

/** how fast every copy together may leave, in kbps; 0 is no limit */
export const COPY_SPEEDS = [
  [5000, '5 Mbps'],
  [10000, '10 Mbps'],
  [20000, '20 Mbps'],
  [40000, '40 Mbps'],
  [80000, '80 Mbps'],
  [0, 'No limit'],
] as const;

const PER_DAY = {
  movie: ['Movies a day', [1, 2, 3, 5, 10, 20]],
  episode: ['Episodes a day', [5, 10, 20, 50, 100]],
  track: ['Songs a day', [50, 100, 200, 500, 1000]],
} as const;

/** a list that always holds the value it has */
const withOwn = (list: readonly number[], own: number) =>
  own > 0 && !list.includes(own) ? [...list, own].sort((a, b) => a - b) : list;

/** the share in one line, for the friend's row */
export function shareLine(share: FriendShare, options: ShareOptions['libraries']) {
  const names = options.filter((l) => share.libraries.includes(l.id)).map((l) => l.name);
  if (share.music) names.push('Music');
  if (!names.length) return 'Nothing shared yet.';
  const age = share.max_rating === 'any' ? '' : `, up to ${share.max_rating}`;
  const copies =
    share.copies === 'ask'
      ? ' They can ask for copies.'
      : share.copies === 'auto'
        ? ' They can copy.'
        : '';
  return `Sharing ${names.join(', ')}${age}.${copies}`;
}

/** how far their music in our lists is, in one line */
export function musicLine(name: string, m: FriendMusic) {
  if (m.note === 'no_music') return `${name} doesn't share music with you right now.`;
  if (m.note === 'old') return `${name} needs to update SoulSync first.`;
  const songs = `${m.songs.toLocaleString()} song${m.songs === 1 ? '' : 's'}`;
  if (m.note === 'away')
    return m.songs
      ? `${songs}. ${name} isn't answering right now.`
      : `${name} isn't answering right now. Their songs show up once it does.`;
  if (m.checked_at === null) return 'Reading their songs. A big library takes a few minutes.';
  return `${songs} on their list.`;
}

export function FriendShareDialog({ f, onClose }: { f: FriendServer; onClose: () => void }) {
  const [opts, setOpts] = useState<ShareOptions | null>(null);
  const [share, setShare] = useState<FriendShare | null>(null);
  const [people, setPeople] = useState<Visitors | null>(null);
  const [limits, setLimits] = useState<CopyLimits | null>(null);
  // asked of the friend's server, which may be off: the rest doesn't wait
  const [copying, setCopying] = useState<FriendCopying | 'away' | null>(null);
  const [search, setSearch] = useState(false);
  const [music, setMusic] = useState<FriendMusic | null>(null);
  const [merge, setMerge] = useState(false);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void Promise.all([getShare(f.id), getVisitors(f.id), getCopyLimits()]).then(([a, b, c]) => {
      if (!a.ok || !b.ok) {
        setError(!a.ok ? a.message : !b.ok ? b.message : '');
        return;
      }
      if (c.ok) setLimits(c.data);
      setOpts(a.data);
      setShare(a.data.share);
      setPeople(b.data);
    });
    void getCopying(f.id).then((r) => {
      setCopying(r.ok ? r.data : 'away');
      if (r.ok) setSearch(r.data.auto);
    });
    void getFriendMusic(f.id).then((r) => {
      if (!r.ok) return;
      setMusic(r.data);
      setMerge(r.data.on);
    });
  }, [f.id]);

  const toggle = <T,>(list: T[], item: T) =>
    list.includes(item) ? list.filter((x) => x !== item) : [...list, item];

  const save = async () => {
    if (!share || !people) return;
    setBusy(true);
    setError('');
    const known = copying && copying !== 'away' ? copying : null;
    const said = await Promise.all([
      saveShare(f.id, share),
      saveVisitors(f.id, people.visitors, people.tell_names),
      ...(limits && share.copies !== 'off' ? [saveCopyLimits(limits)] : []),
      ...(known && known.auto !== search ? [searchFriend(f.id, search)] : []),
      ...(music && music.on !== merge ? [mergeFriendMusic(f.id, merge)] : []),
    ]);
    setBusy(false);
    const failed = said.find((r) => !r.ok);
    if (failed && !failed.ok) {
      setError(failed.message);
      return;
    }
    window.showToast?.(`Saved what ${f.name} gets.`, 'success');
    onClose();
  };

  return (
    <DialogFrame open onOpenChange={(o) => !o && onClose()} className={s.popup}>
      <DialogHeader title={`${f.name}: sharing`} />
      <DialogBody>
        {error ? <Note>{error}</Note> : null}
        {!opts || !share || !people ? (
          error ? null : (
            <p className={s.dim}>Loading…</p>
          )
        ) : (
          <div className={s.body}>
            <section className={s.block} aria-label="What they get">
              <h4 className={s.heading}>What {f.name} gets</h4>
              <p className={s.dim}>
                Their server sees only these. A library you add later isn&apos;t shared until you
                tick it here.
              </p>
              <div className={s.ticks}>
                {opts.libraries.map((lib) => (
                  <label key={lib.id} className={s.tick}>
                    <input
                      type="checkbox"
                      checked={share.libraries.includes(lib.id)}
                      onChange={() =>
                        setShare({ ...share, libraries: toggle(share.libraries, lib.id) })
                      }
                    />
                    {lib.name}
                    <span className={s.dim}>{lib.kind === 'movie' ? 'Movies' : 'TV'}</span>
                  </label>
                ))}
                <label className={s.tick}>
                  <input
                    type="checkbox"
                    checked={share.music}
                    onChange={() => setShare({ ...share, music: !share.music })}
                  />
                  Music
                  <span className={s.dim}>
                    Artists, albums and songs. No playlists, likes or history.
                  </span>
                </label>
              </div>
              <div className={s.fields}>
                <label className={s.field}>
                  Age limit
                  <select
                    value={share.max_rating}
                    onChange={(e) => setShare({ ...share, max_rating: e.target.value })}
                  >
                    {opts.ages.map((a) => (
                      <option key={a} value={a}>
                        {a === 'any' ? 'Everything' : `Up to ${a}`}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={s.field}>
                  Speed limit
                  <select
                    value={share.max_kbps}
                    onChange={(e) => setShare({ ...share, max_kbps: Number(e.target.value) })}
                  >
                    {SPEEDS.map(([k, label]) => (
                      <option key={k} value={k}>
                        {label}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={s.field}>
                  Streams at once
                  <select
                    value={share.streams}
                    onChange={(e) => setShare({ ...share, streams: Number(e.target.value) })}
                  >
                    {[1, 2, 3, 4, 6, 8].map((n) => (
                      <option key={n} value={n}>
                        {n}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <p className={s.dim}>
                An age limit under R hides explicit songs too. Video bigger than the speed limit is
                converted on this server first, so it uses your upload and this computer. Your own
                family always comes first.
              </p>
            </section>

            <section className={s.block} aria-label="Copies they keep">
              <h4 className={s.heading}>Copies they can keep</h4>
              <p className={s.dim}>
                Their server can ask for a copy of what you share and file it in its own library. A
                movie goes out no faster than it plays, a song at four times that, and people
                watching from here always come first.
              </p>
              <div className={s.ticks} role="radiogroup" aria-label="Copies">
                {(
                  [
                    ['off', 'Off', 'They can only watch and listen.'],
                    ['ask', 'Ask me each time', 'Each ask waits on your Requests page.'],
                    ['auto', 'Automatic', 'Up to the daily limits below.'],
                  ] as const
                ).map(([mode, label, hint]) => (
                  <label key={mode} className={s.tick}>
                    <input
                      type="radio"
                      name="friend-copies"
                      checked={share.copies === mode}
                      onChange={() => setShare({ ...share, copies: mode })}
                    />
                    {label}
                    <span className={s.dim}>{hint}</span>
                  </label>
                ))}
              </div>
              {share.copies === 'off' ? null : (
                <>
                  <div className={s.fields}>
                    {(['movie', 'episode', 'track'] as const).map((kind) => (
                      <label key={kind} className={s.field}>
                        {PER_DAY[kind][0]}
                        <select
                          value={share.copy_day[kind]}
                          onChange={(e) =>
                            setShare({
                              ...share,
                              copy_day: { ...share.copy_day, [kind]: Number(e.target.value) },
                            })
                          }
                        >
                          {withOwn(PER_DAY[kind][1], share.copy_day[kind]).map((n) => (
                            <option key={n} value={n}>
                              {n}
                            </option>
                          ))}
                          <option value={0}>No limit</option>
                        </select>
                      </label>
                    ))}
                  </div>
                  {limits ? (
                    <>
                      <p className={s.dim}>For all your friends together:</p>
                      <div className={s.fields}>
                        <label className={s.field}>
                          Upload speed for copies
                          <select
                            value={limits.total_kbps}
                            onChange={(e) =>
                              setLimits({ ...limits, total_kbps: Number(e.target.value) })
                            }
                          >
                            {COPY_SPEEDS.some(([k]) => k === limits.total_kbps) ? null : (
                              <option value={limits.total_kbps}>
                                {Math.round(limits.total_kbps / 1000)} Mbps
                              </option>
                            )}
                            {COPY_SPEEDS.map(([k, label]) => (
                              <option key={k} value={k}>
                                {label}
                              </option>
                            ))}
                          </select>
                        </label>
                        <label className={s.field}>
                          Copies at once
                          <select
                            value={limits.at_once}
                            onChange={(e) =>
                              setLimits({ ...limits, at_once: Number(e.target.value) })
                            }
                          >
                            {withOwn([1, 2, 3, 4, 6, 8], limits.at_once).map((n) => (
                              <option key={n} value={n}>
                                {n}
                              </option>
                            ))}
                          </select>
                        </label>
                      </div>
                    </>
                  ) : null}
                </>
              )}
            </section>

            <section className={s.block} aria-label="Copies you get">
              <h4 className={s.heading}>Copies from {f.name}</h4>
              {copying === null ? (
                <p className={s.dim}>Asking their server…</p>
              ) : copying === 'away' ? (
                <p className={s.dim}>
                  {f.name} isn&apos;t answering right now, so this can&apos;t be changed.
                </p>
              ) : copying.copies === 'off' && !search ? (
                <p className={s.dim}>
                  {f.name} doesn&apos;t let you keep copies. Their admin can turn it on.
                </p>
              ) : (
                <label className={s.tick}>
                  <input type="checkbox" checked={search} onChange={() => setSearch(!search)} />
                  Search {f.name} for what&apos;s on the wishlist
                  <span className={s.dim}>
                    Asked last, after your own sources.{' '}
                    {copying.copies === 'ask'
                      ? 'Their admin says yes to each one first. '
                      : copying.copies === 'off'
                        ? 'Their admin turned copies off, so it finds nothing for now. '
                        : ''}
                    They never see your wishlist, only what you ask for.
                  </span>
                </label>
              )}
            </section>

            {music ? (
              <section className={s.block} aria-label="Their music">
                <h4 className={s.heading}>{f.name}&apos;s music here</h4>
                <label className={s.tick}>
                  <input type="checkbox" checked={merge} onChange={() => setMerge(!merge)} />
                  Show their music in our library
                  <span className={s.dim}>
                    Artists, albums and songs you don&apos;t have, marked with their name. They play
                    from {f.name} and nothing is copied. Your own copy always comes first.
                  </span>
                </label>
                {music.on && merge ? <p className={s.dim}>{musicLine(f.name, music)}</p> : null}
              </section>
            ) : null}

            <section className={s.block} aria-label="Who visits">
              <h4 className={s.heading}>Who here can visit {f.name}</h4>
              <p className={s.dim}>
                Everyone here can, people you add later too. Untick anyone who shouldn&apos;t. Their
                own age limit still applies there.
              </p>
              <div className={s.ticks}>
                {people.profiles.map((p) => (
                  <label key={p.id} className={s.tick}>
                    <input
                      type="checkbox"
                      checked={people.visitors.includes(p.id)}
                      onChange={() =>
                        setPeople({ ...people, visitors: toggle(people.visitors, p.id) })
                      }
                    />
                    {p.name}
                  </label>
                ))}
              </div>
              <label className={s.tick}>
                <input
                  type="checkbox"
                  checked={people.tell_names}
                  onChange={() => setPeople({ ...people, tell_names: !people.tell_names })}
                />
                Tell friends who is watching
                <span className={s.dim}>
                  For every friend. Off, they see &ldquo;Someone&rdquo;.
                </span>
              </label>
            </section>
          </div>
        )}
      </DialogBody>
      <DialogFooter>
        <Btn kind="ghost" onClick={onClose}>
          Cancel
        </Btn>
        <Btn kind="primary" busy={busy} disabled={!share} onClick={() => void save()}>
          Save
        </Btn>
      </DialogFooter>
    </DialogFrame>
  );
}
