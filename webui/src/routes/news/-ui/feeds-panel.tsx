/**
 * The feeds (admins only): news on or off for the server, each group and
 * each feed with how it's doing, checking now, and adding a feed of your own.
 * A built-in feed can be turned off; one you added can be removed.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { DialogBody, DialogFrame, DialogHeader } from '@/components/dialog';
import { Button, Switch } from '@/components/form/form';

import type { NewsFeed } from '../-news.api';

import {
  addFeed,
  ago,
  feedsQuery,
  NEWS_KEY,
  refreshNews,
  removeFeed,
  setFeedEnabled,
  setGroupEnabled,
  setNewsEnabled,
} from '../-news.api';
import s from './news.module.css';

function host(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
}

/** what a feed's row says about it */
export function feedHealth(f: NewsFeed): string {
  if (f.state === 'off') return 'Off';
  if (f.state === 'waiting') return 'Not checked yet';
  if (f.state === 'failing') {
    const times = f.fails === 1 ? 'once' : `${f.fails} times`;
    return `Didn't answer ${times}${f.error ? `: ${f.error}` : ''}`;
  }
  const stories = `${f.stories} ${f.stories === 1 ? 'story' : 'stories'}`;
  return f.ok_at ? `${stories} · answered ${ago(f.ok_at)}` : stories;
}

export function FeedsPanel({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const feeds = useQuery({ ...feedsQuery(), enabled: open });
  const data = feeds.data;
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [group, setGroup] = useState('custom');

  const settle = () => qc.invalidateQueries({ queryKey: NEWS_KEY });
  const fail = (what: string) => () => window.showToast?.(what, 'error');

  const master = useMutation({
    mutationFn: setNewsEnabled,
    onSuccess: settle,
    onError: fail("Couldn't change music news"),
  });
  const check = useMutation({
    mutationFn: refreshNews,
    onSuccess: () => {
      window.showToast?.('Checking every feed now', 'success');
      void settle();
    },
    onError: fail("Couldn't start a check"),
  });
  const toggleFeed = useMutation({
    mutationFn: ({ id, on }: { id: number; on: boolean }) => setFeedEnabled(id, on),
    onSuccess: settle,
    onError: fail("Couldn't change that feed"),
  });
  const toggleGroup = useMutation({
    mutationFn: ({ id, on }: { id: string; on: boolean }) => setGroupEnabled(id, on),
    onSuccess: settle,
    onError: fail("Couldn't change that group"),
  });
  const add = useMutation({
    mutationFn: () => addFeed({ url: url.trim(), name: name.trim(), group }),
    onSuccess: () => {
      setUrl('');
      setName('');
      window.showToast?.("Feed added. It's checked in a moment", 'success');
      void settle();
    },
    onError: async (e: unknown) => {
      const words = e instanceof Error && e.message ? e.message : "Couldn't add that feed";
      window.showToast?.(words, 'error');
    },
  });
  const remove = useMutation({
    mutationFn: (id: number) => removeFeed(id),
    onSuccess: settle,
    onError: fail("Couldn't remove that feed"),
  });

  const askRemove = async (f: NewsFeed) => {
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: `Remove ${f.name}?`,
          message: 'Its stories go too. You can add it again any time.',
          confirmText: 'Remove',
          destructive: true,
        })
      : true;
    if (ok) remove.mutate(f.id);
  };

  const byGroup = (data?.groups ?? []).map((g) => ({
    ...g,
    rows: (data?.feeds ?? []).filter((f) => f.group === g.id),
  }));

  return (
    <DialogFrame open={open} onOpenChange={(o) => !o && onClose()} className={s.panel}>
      <DialogHeader title="News feeds">
        {data ? `${data.feeds.filter((f) => f.enabled).length} of ${data.feeds.length} on` : null}
      </DialogHeader>
      <DialogBody>
        {!data ? (
          <p className={s.note}>{feeds.isError ? "Couldn't load the feeds." : 'Loading…'}</p>
        ) : (
          <div className={s.panelBody}>
            <div className={s.settingRow}>
              <div>
                <div className={s.settingTitle}>Fetch music news</div>
                <div className={s.note}>
                  Asks each site's feed about every 90 minutes. Off, no site is asked.
                </div>
              </div>
              <Switch
                aria-label="Fetch music news"
                checked={data.enabled}
                onCheckedChange={(on) => master.mutate(on)}
              />
            </div>
            <div className={s.settingRow}>
              <div className={s.note}>
                {data.refreshing
                  ? 'Checking the feeds…'
                  : data.last_run
                    ? `Last checked ${ago(data.last_run)}`
                    : 'Not checked since the server started'}
              </div>
              <Button
                size="sm"
                variant="secondary"
                disabled={!data.enabled || check.isPending || data.refreshing}
                onClick={() => check.mutate()}
              >
                Check now
              </Button>
            </div>

            {byGroup.map((g) => (
              <section key={g.id} className={s.group} aria-label={g.label}>
                <div className={s.groupHead}>
                  <span className={s.groupName}>{g.label}</span>
                  <span className={s.note}>
                    {g.enabled} of {g.feeds} on
                  </span>
                  <Switch
                    aria-label={`All ${g.label} feeds`}
                    checked={g.enabled > 0}
                    onCheckedChange={(on) => toggleGroup.mutate({ id: g.id, on })}
                  />
                </div>
                <ul className={s.feedList}>
                  {g.rows.map((f) => (
                    <li key={f.id} className={s.feedRow} data-state={f.state}>
                      <span className={s.dot} data-state={f.state} aria-hidden="true" />
                      <span className={s.feedText}>
                        <span className={s.feedName}>
                          {f.name}
                          <span className={s.feedHost}>{host(f.url)}</span>
                        </span>
                        <span className={s.feedHealth}>{feedHealth(f)}</span>
                      </span>
                      {f.builtin ? null : (
                        <button
                          type="button"
                          className={s.textButton}
                          onClick={() => void askRemove(f)}
                        >
                          Remove
                        </button>
                      )}
                      <Switch
                        aria-label={f.name}
                        checked={f.enabled}
                        onCheckedChange={(on) => toggleFeed.mutate({ id: f.id, on })}
                      />
                    </li>
                  ))}
                </ul>
              </section>
            ))}

            <form
              className={s.addForm}
              onSubmit={(e) => {
                e.preventDefault();
                if (url.trim()) add.mutate();
              }}
            >
              <div className={s.settingTitle}>Add a feed</div>
              <div className={s.addRow}>
                <input
                  className={s.input}
                  type="url"
                  required
                  placeholder="https://example.com/feed"
                  aria-label="Feed address"
                  value={url}
                  onChange={(e) => setUrl(e.target.value)}
                />
                <input
                  className={s.input}
                  placeholder="Name (optional)"
                  aria-label="Feed name"
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                />
                <select
                  className={s.input}
                  aria-label="Group"
                  value={group}
                  onChange={(e) => setGroup(e.target.value)}
                >
                  {(data.all_groups ?? []).map((g) => (
                    <option key={g.id} value={g.id}>
                      {g.label}
                    </option>
                  ))}
                </select>
                <Button type="submit" size="sm" variant="primary" disabled={add.isPending}>
                  Add feed
                </Button>
              </div>
              <p className={s.note}>
                An rss or atom feed. Stories link to the site; SoulSync keeps the headline, a short
                summary and the picture.
              </p>
            </form>
          </div>
        )}
      </DialogBody>
    </DialogFrame>
  );
}
