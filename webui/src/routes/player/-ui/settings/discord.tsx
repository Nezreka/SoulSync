/**
 * Discord status: the song you're playing, on your Discord profile. Discord
 * only listens to programs on its own computer, so it's either the server's
 * own Discord (an admin's to pick) or a small file that runs next to yours
 * (core/playback/discord_status.py). off until turned on.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { useState } from 'react';

import { desktop } from '@/platform/desktop';
import { appURL } from '@/platform/url-base';

import { discordStatusQuery, saveDiscordStatus } from '../../-player.api';
import { styles as k } from '../kit';
import { notifyError } from '../notice';
import { DesktopDiscordRow, useDesktop } from './desktop';
import { Card, Row, Switch, useSaved } from './kit';
import p from './settings.module.css';

const PORTAL = 'https://discord.com/developers/applications';

/** where this browser has the server, for the file to ask */
function helperURL() {
  const base = appURL('/').replace(/\/+$/, '');
  return appURL(
    `/api/player/discord/helper.py?server=${encodeURIComponent(window.location.origin + base)}`,
  );
}

export function DiscordCard() {
  const query = useQuery(discordStatusQuery());
  const queryClient = useQueryClient();
  const onSaved = useSaved();
  const app = useDesktop();
  const save = useMutation({
    mutationFn: saveDiscordStatus,
    onSuccess: (next) => {
      // the desktop app asks the server for its link again
      void desktop()?.call('discord');
      queryClient.setQueryData(discordStatusQuery().queryKey, next);
      onSaved();
    },
    onError: notifyError("Couldn't save that setting"),
  });
  const data = query.data;
  // the Guest has none, and a server from before this doesn't know it
  if (!data) return null;
  const admin = data.application_id !== undefined;
  // nothing a member can do about a missing ID
  if (!data.ready && !admin) return null;

  const newLink = async () => {
    const ok = await window.showConfirmDialog?.({
      title: 'Make a new file?',
      message: 'The one you downloaded before stops working.',
      confirmText: 'New file',
      destructive: true,
    });
    if (ok) save.mutate({ new_link: true });
  };

  return (
    <Card label="Discord status">
      <Row
        label="Discord status"
        help="Show the song you're playing on your Discord profile. Nothing shows in a private session."
      >
        <Switch
          label="Discord status"
          on={data.on}
          busy={save.isPending || !data.ready}
          onChange={(on) => save.mutate({ on })}
        />
      </Row>
      {data.on && admin && (data.here_found || data.here) ? (
        <Row
          label="Use Discord on SoulSync's own computer"
          help={
            data.here_problem ? (
              <span role="status">{data.here_problem}. It keeps trying.</span>
            ) : (
              'For when you sit at the computer SoulSync runs on. Shows one profile, this one.'
            )
          }
        >
          <Switch
            label="Use Discord on SoulSync's own computer"
            on={data.here ?? false}
            busy={save.isPending}
            onChange={(here) => save.mutate({ here })}
          />
        </Row>
      ) : null}
      {data.on && !data.here && app ? <DesktopDiscordRow state={app} /> : null}
      {data.on && !data.here && !app?.discord.on ? (
        <Row
          stacked
          label="On the computer your Discord is on"
          help={
            <>
              Download this file and run it there with <code>python soulsync_discord.py</code>. It
              needs Python and nothing else. Keep it to yourself, it can see what you play.{' '}
              <strong role="status">
                {data.helper_connected ? 'Connected.' : 'Not connected yet.'}
              </strong>
            </>
          }
        >
          <div className={p.buttons}>
            <a className={k.btnPrimary} href={helperURL()} download="soulsync_discord.py" data-nav>
              Download the file
            </a>
            <button
              type="button"
              className={k.btn}
              disabled={save.isPending}
              onClick={() => void newLink()}
              data-nav
            >
              New file
            </button>
          </div>
        </Row>
      ) : null}
      {admin && (data.on || !data.ready) ? (
        <ApplicationId
          key={data.application_id}
          value={data.application_id ?? ''}
          builtIn={data.built_in ?? false}
          busy={save.isPending}
          onSave={(application_id) => save.mutate({ application_id })}
        />
      ) : null}
    </Card>
  );
}

function ApplicationId({
  value,
  builtIn,
  busy,
  onSave,
}: {
  value: string;
  builtIn: boolean;
  busy: boolean;
  onSave: (id: string) => void;
}) {
  const [text, setText] = useState(value);
  const id = text.trim();
  const fine = /^\d{17,20}$/.test(id) || (builtIn && id === '');
  return (
    <Row
      stacked
      label="Discord application ID"
      help={
        <>
          {builtIn
            ? 'SoulSync has its own, so leave this empty. For another name on everyone’s profile, make'
            : 'Discord wants one before it shows anything. Make'}{' '}
          an application in{' '}
          <a href={PORTAL} target="_blank" rel="noreferrer">
            Discord&apos;s developer portal
          </a>{' '}
          and paste its Application ID.
        </>
      }
    >
      <form
        className={p.buttons}
        onSubmit={(e) => {
          e.preventDefault();
          if (fine && id !== value) onSave(id);
        }}
      >
        <input
          className={p.field}
          aria-label="Discord application ID"
          inputMode="numeric"
          autoComplete="off"
          value={text}
          onChange={(e) => setText(e.target.value)}
          data-nav
        />
        <button type="submit" className={k.btn} disabled={busy || !fine || id === value} data-nav>
          Save
        </button>
      </form>
    </Row>
  );
}
