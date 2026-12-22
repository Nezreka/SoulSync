/**
 * A linked friend's Sharing window (Settings > Devices > Friend servers):
 * what their server may browse and play here, and which of your people may
 * visit their place. Nothing is shared until something is ticked here.
 */

import { useEffect, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';

import { Btn, Note } from '../../ui';
import {
  type FriendServer,
  type FriendShare,
  getShare,
  getVisitors,
  saveShare,
  saveVisitors,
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

/** the share in one line, for the friend's row */
export function shareLine(share: FriendShare, options: ShareOptions['libraries']) {
  const names = options.filter((l) => share.libraries.includes(l.id)).map((l) => l.name);
  if (share.music) names.push('Music');
  if (!names.length) return 'Nothing shared yet.';
  const age = share.max_rating === 'any' ? '' : `, up to ${share.max_rating}`;
  return `Sharing ${names.join(', ')}${age}.`;
}

export function FriendShareDialog({ f, onClose }: { f: FriendServer; onClose: () => void }) {
  const [opts, setOpts] = useState<ShareOptions | null>(null);
  const [share, setShare] = useState<FriendShare | null>(null);
  const [people, setPeople] = useState<Visitors | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    void Promise.all([getShare(f.id), getVisitors(f.id)]).then(([a, b]) => {
      if (!a.ok || !b.ok) {
        setError(!a.ok ? a.message : !b.ok ? b.message : '');
        return;
      }
      setOpts(a.data);
      setShare(a.data.share);
      setPeople(b.data);
    });
  }, [f.id]);

  const toggle = <T,>(list: T[], item: T) =>
    list.includes(item) ? list.filter((x) => x !== item) : [...list, item];

  const save = async () => {
    if (!share || !people) return;
    setBusy(true);
    setError('');
    const [a, b] = await Promise.all([
      saveShare(f.id, share),
      saveVisitors(f.id, people.visitors, people.tell_names),
    ]);
    setBusy(false);
    if (!a.ok || !b.ok) {
      setError(!a.ok ? a.message : !b.ok ? b.message : '');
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
