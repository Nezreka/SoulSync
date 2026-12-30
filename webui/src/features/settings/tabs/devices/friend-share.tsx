/**
 * A linked friend's Sharing window (Settings > Devices > Friend servers):
 * what their server may browse and play here, and which of your people may
 * visit their place. Nothing is shared until something is ticked here.
 */

import { useEffect, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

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

/** one speed row whose label resolves in the current language when read */
const speedRow = (kbps: number, key: string, defaultValue: string): readonly [number, string] => {
  const row: [number, string] = [kbps, ''];
  Object.defineProperty(row, 1, {
    enumerable: true,
    configurable: true,
    get: () => i18nT(key, { defaultValue }),
  });
  return row;
};

/** the speed limits offered, in kbps; 0 is none */
export const SPEEDS = [
  speedRow(3000, 'settings.devices.friendShare.limits.speed720', '3 Mbps (720p)'),
  speedRow(8000, 'settings.devices.friendShare.limits.speed1080', '8 Mbps (1080p)'),
  speedRow(20000, 'settings.devices.friendShare.limits.speedHigh1080', '20 Mbps (high 1080p)'),
  speedRow(40000, 'settings.devices.friendShare.limits.speed4k', '40 Mbps (4K)'),
  speedRow(0, 'settings.devices.friendShare.limits.noLimit', 'No limit'),
] as const;

/** how fast every copy together may leave, in kbps; 0 is no limit */
export const COPY_SPEEDS = [
  speedRow(5000, 'settings.devices.friendShare.limits.copy5', '5 Mbps'),
  speedRow(10000, 'settings.devices.friendShare.limits.copy10', '10 Mbps'),
  speedRow(20000, 'settings.devices.friendShare.limits.copy20', '20 Mbps'),
  speedRow(40000, 'settings.devices.friendShare.limits.copy40', '40 Mbps'),
  speedRow(80000, 'settings.devices.friendShare.limits.copy80', '80 Mbps'),
  speedRow(0, 'settings.devices.friendShare.limits.noLimit', 'No limit'),
] as const;

const PER_DAY = {
  movie: {
    get label() {
      return i18nT('settings.devices.friendShare.limits.moviesPerDay', {
        defaultValue: 'Movies a day',
      });
    },
    values: [1, 2, 3, 5, 10, 20],
  },
  episode: {
    get label() {
      return i18nT('settings.devices.friendShare.limits.episodesPerDay', {
        defaultValue: 'Episodes a day',
      });
    },
    values: [5, 10, 20, 50, 100],
  },
  track: {
    get label() {
      return i18nT('settings.devices.friendShare.limits.songsPerDay', {
        defaultValue: 'Songs a day',
      });
    },
    values: [50, 100, 200, 500, 1000],
  },
};

/** a list that always holds the value it has */
const withOwn = (list: readonly number[], own: number) =>
  own > 0 && !list.includes(own) ? [...list, own].sort((a, b) => a - b) : list;

/** the share in one line, for the friend's row */
export function shareLine(share: FriendShare, options: ShareOptions['libraries']) {
  const names = options.filter((l) => share.libraries.includes(l.id)).map((l) => l.name);
  if (share.music)
    names.push(i18nT('settings.devices.friendShare.music.libName', { defaultValue: 'Music' }));
  if (!names.length)
    return i18nT('settings.devices.friendShare.share.none', {
      defaultValue: 'Nothing shared yet.',
    });
  const age =
    share.max_rating === 'any'
      ? ''
      : i18nT('settings.devices.friendShare.share.age', {
          rating: share.max_rating,
          defaultValue: ', up to {{rating}}',
        });
  const copies =
    share.copies === 'ask'
      ? i18nT('settings.devices.friendShare.share.copiesAsk', {
          defaultValue: ' They can ask for copies.',
        })
      : share.copies === 'auto'
        ? i18nT('settings.devices.friendShare.share.copiesAuto', {
            defaultValue: ' They can copy.',
          })
        : '';
  return i18nT('settings.devices.friendShare.share.summary', {
    names: names.join(', '),
    age,
    copies,
    defaultValue: 'Sharing {{names}}{{age}}.{{copies}}',
  });
}

/** how far their music in our lists is, in one line */
export function musicLine(name: string, m: FriendMusic) {
  if (m.note === 'no_music')
    return i18nT('settings.devices.friendShare.music.lineNoMusic', {
      name,
      defaultValue: "{{name}} doesn't share music with you right now.",
    });
  if (m.note === 'old')
    return i18nT('settings.devices.friendShare.music.lineOld', {
      name,
      defaultValue: '{{name}} needs to update SoulSync first.',
    });
  const songs = i18nT('settings.devices.friendShare.music.songCount', {
    count: m.songs,
    formatted: m.songs.toLocaleString(),
    defaultValue_one: '{{formatted}} song',
    defaultValue_other: '{{formatted}} songs',
  });
  if (m.note === 'away')
    return m.songs
      ? i18nT('settings.devices.friendShare.music.lineAwayWithSongs', {
          songs,
          name,
          defaultValue: "{{songs}}. {{name}} isn't answering right now.",
        })
      : i18nT('settings.devices.friendShare.music.lineAwayNoSongs', {
          name,
          defaultValue: "{{name}} isn't answering right now. Their songs show up once it does.",
        });
  if (m.checked_at === null)
    return i18nT('settings.devices.friendShare.music.lineReading', {
      defaultValue: 'Reading their songs. A big library takes a few minutes.',
    });
  return i18nT('settings.devices.friendShare.music.lineOnList', {
    songs,
    defaultValue: '{{songs}} on their list.',
  });
}

export function FriendShareDialog({ f, onClose }: { f: FriendServer; onClose: () => void }) {
  const { t } = useTranslation();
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
    window.showToast?.(
      t('settings.devices.friendShare.toast.saved', {
        name: f.name,
        defaultValue: 'Saved what {{name}} gets.',
      }),
      'success',
    );
    onClose();
  };

  return (
    <DialogFrame open onOpenChange={(o) => !o && onClose()} className={s.popup}>
      <DialogHeader
        title={t('settings.devices.friendShare.share.dialogTitle', {
          name: f.name,
          defaultValue: '{{name}}: sharing',
        })}
      />
      <DialogBody>
        {error ? <Note>{error}</Note> : null}
        {!opts || !share || !people ? (
          error ? null : (
            <p className={s.dim}>
              {t('settings.devices.friendShare.share.loading', { defaultValue: 'Loading…' })}
            </p>
          )
        ) : (
          <div className={s.body}>
            <section
              className={s.block}
              aria-label={t('settings.devices.friendShare.share.whatTheyGetAria', {
                defaultValue: 'What they get',
              })}
            >
              <h4 className={s.heading}>
                {t('settings.devices.friendShare.share.whatTheyGet', {
                  name: f.name,
                  defaultValue: 'What {{name}} gets',
                })}
              </h4>
              <p className={s.dim}>
                {t('settings.devices.friendShare.share.whatTheyGetHint', {
                  defaultValue:
                    "Their server sees only these. A library you add later isn't shared until you tick it here.",
                })}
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
                    <span className={s.dim}>
                      {lib.kind === 'movie'
                        ? t('settings.devices.friendShare.share.kindMovies', {
                            defaultValue: 'Movies',
                          })
                        : t('settings.devices.friendShare.share.kindTv', { defaultValue: 'TV' })}
                    </span>
                  </label>
                ))}
                <label className={s.tick}>
                  <input
                    type="checkbox"
                    checked={share.music}
                    onChange={() => setShare({ ...share, music: !share.music })}
                  />
                  {t('settings.devices.friendShare.music.libName', { defaultValue: 'Music' })}
                  <span className={s.dim}>
                    {t('settings.devices.friendShare.share.musicHint', {
                      defaultValue: 'Artists, albums and songs. No playlists, likes or history.',
                    })}
                  </span>
                </label>
              </div>
              <div className={s.fields}>
                <label className={s.field}>
                  {t('settings.devices.friendShare.limits.ageLabel', {
                    defaultValue: 'Age limit',
                  })}
                  <select
                    value={share.max_rating}
                    onChange={(e) => setShare({ ...share, max_rating: e.target.value })}
                  >
                    {opts.ages.map((a) => (
                      <option key={a} value={a}>
                        {a === 'any'
                          ? t('settings.devices.friendShare.limits.ageAny', {
                              defaultValue: 'Everything',
                            })
                          : t('settings.devices.friendShare.limits.ageUpTo', {
                              rating: a,
                              defaultValue: 'Up to {{rating}}',
                            })}
                      </option>
                    ))}
                  </select>
                </label>
                <label className={s.field}>
                  {t('settings.devices.friendShare.limits.speedLabel', {
                    defaultValue: 'Speed limit',
                  })}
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
                  {t('settings.devices.friendShare.limits.streamsLabel', {
                    defaultValue: 'Streams at once',
                  })}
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
                {t('settings.devices.friendShare.limits.notes', {
                  defaultValue:
                    'An age limit under R hides explicit songs too. Video bigger than the speed limit is converted on this server first, so it uses your upload and this computer. Your own family always comes first.',
                })}
              </p>
            </section>

            <section
              className={s.block}
              aria-label={t('settings.devices.friendShare.copies.sectionAria', {
                defaultValue: 'Copies they keep',
              })}
            >
              <h4 className={s.heading}>
                {t('settings.devices.friendShare.copies.heading', {
                  defaultValue: 'Copies they can keep',
                })}
              </h4>
              <p className={s.dim}>
                {t('settings.devices.friendShare.copies.hint', {
                  defaultValue:
                    'Their server can ask for a copy of what you share and file it in its own library. A movie goes out no faster than it plays, a song at four times that, and people watching from here always come first.',
                })}
              </p>
              <div
                className={s.ticks}
                role="radiogroup"
                aria-label={t('settings.devices.friendShare.copies.groupAria', {
                  defaultValue: 'Copies',
                })}
              >
                {(
                  [
                    [
                      'off',
                      t('settings.devices.friendShare.copies.modeOff', { defaultValue: 'Off' }),
                      t('settings.devices.friendShare.copies.modeOffHint', {
                        defaultValue: 'They can only watch and listen.',
                      }),
                    ],
                    [
                      'ask',
                      t('settings.devices.friendShare.copies.modeAsk', {
                        defaultValue: 'Ask me each time',
                      }),
                      t('settings.devices.friendShare.copies.modeAskHint', {
                        defaultValue: 'Each ask waits on your Requests page.',
                      }),
                    ],
                    [
                      'auto',
                      t('settings.devices.friendShare.copies.modeAuto', {
                        defaultValue: 'Automatic',
                      }),
                      t('settings.devices.friendShare.copies.modeAutoHint', {
                        defaultValue: 'Up to the daily limits below.',
                      }),
                    ],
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
                        {PER_DAY[kind].label}
                        <select
                          value={share.copy_day[kind]}
                          onChange={(e) =>
                            setShare({
                              ...share,
                              copy_day: { ...share.copy_day, [kind]: Number(e.target.value) },
                            })
                          }
                        >
                          {withOwn(PER_DAY[kind].values, share.copy_day[kind]).map((n) => (
                            <option key={n} value={n}>
                              {n}
                            </option>
                          ))}
                          <option value={0}>
                            {t('settings.devices.friendShare.limits.noLimit', {
                              defaultValue: 'No limit',
                            })}
                          </option>
                        </select>
                      </label>
                    ))}
                  </div>
                  {limits ? (
                    <>
                      <p className={s.dim}>
                        {t('settings.devices.friendShare.limits.forAllFriends', {
                          defaultValue: 'For all your friends together:',
                        })}
                      </p>
                      <div className={s.fields}>
                        <label className={s.field}>
                          {t('settings.devices.friendShare.limits.uploadSpeed', {
                            defaultValue: 'Upload speed for copies',
                          })}
                          <select
                            value={limits.total_kbps}
                            onChange={(e) =>
                              setLimits({ ...limits, total_kbps: Number(e.target.value) })
                            }
                          >
                            {COPY_SPEEDS.some(([k]) => k === limits.total_kbps) ? null : (
                              <option value={limits.total_kbps}>
                                {t('settings.devices.friendShare.limits.mbps', {
                                  mbps: Math.round(limits.total_kbps / 1000),
                                  defaultValue: '{{mbps}} Mbps',
                                })}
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
                          {t('settings.devices.friendShare.limits.atOnce', {
                            defaultValue: 'Copies at once',
                          })}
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

            <section
              className={s.block}
              aria-label={t('settings.devices.friendShare.copies.getAria', {
                defaultValue: 'Copies you get',
              })}
            >
              <h4 className={s.heading}>
                {t('settings.devices.friendShare.copies.fromHeading', {
                  name: f.name,
                  defaultValue: 'Copies from {{name}}',
                })}
              </h4>
              {copying === null ? (
                <p className={s.dim}>
                  {t('settings.devices.friendShare.copies.asking', {
                    defaultValue: 'Asking their server…',
                  })}
                </p>
              ) : copying === 'away' ? (
                <p className={s.dim}>
                  {t('settings.devices.friendShare.copies.away', {
                    name: f.name,
                    defaultValue: "{{name}} isn't answering right now, so this can't be changed.",
                  })}
                </p>
              ) : copying.copies === 'off' && !search ? (
                <p className={s.dim}>
                  {t('settings.devices.friendShare.copies.notAllowed', {
                    name: f.name,
                    defaultValue:
                      "{{name}} doesn't let you keep copies. Their admin can turn it on.",
                  })}
                </p>
              ) : (
                <label className={s.tick}>
                  <input type="checkbox" checked={search} onChange={() => setSearch(!search)} />
                  {t('settings.devices.friendShare.copies.search', {
                    name: f.name,
                    defaultValue: "Search {{name}} for what's on the wishlist",
                  })}
                  <span className={s.dim}>
                    {t('settings.devices.friendShare.copies.searchNoteLead', {
                      defaultValue: 'Asked last, after your own sources.',
                    })}{' '}
                    {copying.copies === 'ask'
                      ? t('settings.devices.friendShare.copies.searchNoteAsk', {
                          defaultValue: 'Their admin says yes to each one first. ',
                        })
                      : copying.copies === 'off'
                        ? t('settings.devices.friendShare.copies.searchNoteOff', {
                            defaultValue:
                              'Their admin turned copies off, so it finds nothing for now. ',
                          })
                        : ''}
                    {t('settings.devices.friendShare.copies.searchNoteTail', {
                      defaultValue: 'They never see your wishlist, only what you ask for.',
                    })}
                  </span>
                </label>
              )}
            </section>

            {music ? (
              <section
                className={s.block}
                aria-label={t('settings.devices.friendShare.music.sectionAria', {
                  defaultValue: 'Their music',
                })}
              >
                <h4 className={s.heading}>
                  {t('settings.devices.friendShare.music.heading', {
                    name: f.name,
                    defaultValue: "{{name}}'s music here",
                  })}
                </h4>
                <label className={s.tick}>
                  <input type="checkbox" checked={merge} onChange={() => setMerge(!merge)} />
                  {t('settings.devices.friendShare.music.showInLibrary', {
                    defaultValue: 'Show their music in our library',
                  })}
                  <span className={s.dim}>
                    {t('settings.devices.friendShare.music.showHint', {
                      name: f.name,
                      defaultValue:
                        "Artists, albums and songs you don't have, marked with their name. They play from {{name}} and nothing is copied. Your own copy always comes first.",
                    })}
                  </span>
                </label>
                {music.on && merge ? <p className={s.dim}>{musicLine(f.name, music)}</p> : null}
              </section>
            ) : null}

            <section
              className={s.block}
              aria-label={t('settings.devices.friendShare.visitors.aria', {
                defaultValue: 'Who visits',
              })}
            >
              <h4 className={s.heading}>
                {t('settings.devices.friendShare.visitors.heading', {
                  name: f.name,
                  defaultValue: 'Who here can visit {{name}}',
                })}
              </h4>
              <p className={s.dim}>
                {t('settings.devices.friendShare.visitors.hint', {
                  defaultValue:
                    "Everyone here can, people you add later too. Untick anyone who shouldn't. Their own age limit still applies there.",
                })}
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
                {t('settings.devices.friendShare.visitors.tellNames', {
                  defaultValue: 'Tell friends who is watching',
                })}
                <span className={s.dim}>
                  {t('settings.devices.friendShare.visitors.tellNamesHint', {
                    defaultValue: 'For every friend. Off, they see “Someone”.',
                  })}
                </span>
              </label>
            </section>
          </div>
        )}
      </DialogBody>
      <DialogFooter>
        <Btn kind="ghost" onClick={onClose}>
          {t('common.action.cancel', { defaultValue: 'Cancel' })}
        </Btn>
        <Btn kind="primary" busy={busy} disabled={!share} onClick={() => void save()}>
          {t('common.action.save', { defaultValue: 'Save' })}
        </Btn>
      </DialogFooter>
    </DialogFrame>
  );
}
