/**
 * This computer: the desktop app around this page. it's only there in the
 * app, and everything in here is saved on this computer, not on the server.
 */

import { useEffect, useState } from 'react';

import { putOnClipboard } from '@/platform/copy-text';
import { desktop, HERE, type DesktopServer, type DesktopState } from '@/platform/desktop';

import { styles as k } from '../kit';
import { notify } from '../notice';
import { Card, Row, Switch, useSaved } from './kit';
import p from './settings.module.css';

/** what the app says about itself, and again whenever it changes */
export function useDesktop(): DesktopState | null {
  const [state, setState] = useState<DesktopState | null>(null);
  useEffect(() => {
    const app = desktop();
    if (!app) return;
    let gone = false;
    void app.call('state').then((now) => {
      if (!gone && now) setState(now as DesktopState);
    });
    const off = app.onState(setState);
    return () => {
      gone = true;
      off();
    };
  }, []);
  return state;
}

const tell = (name: string, value?: unknown) => desktop()?.call(name, value);

export function DesktopSection() {
  const state = useDesktop();
  const onSaved = useSaved();
  if (!state) return null;
  const set = (change: Record<string, boolean>) => {
    void tell('set', change);
    onSaved();
  };
  const here = state.current === HERE;
  return (
    <>
      <Card label="Your server">
        <Row
          label={here ? 'SoulSync runs on this computer' : 'Your server'}
          help={
            here
              ? 'It starts with this app and ends with it. Your library and settings are in its folder.'
              : 'The app opens the SoulSync you picked. It can go to another one, or run one on this computer.'
          }
        >
          <button type="button" className={k.btn} onClick={() => void tell('choose')} data-nav>
            Change server
          </button>
        </Row>
        {here ? (
          <>
            <Row
              label="Open it to your other devices"
              help={
                state.here.share && state.here.address ? (
                  <>
                    Phones, TVs and browsers at home find it at{' '}
                    <strong>{state.here.address}</strong>
                  </>
                ) : (
                  'Phones, TVs and browsers at home can use it while this app runs. SoulSync starts again for this.'
                )
              }
            >
              {state.here.share && state.here.address ? (
                <button
                  type="button"
                  className={k.btn}
                  onClick={() =>
                    void putOnClipboard(state.here.address ?? '').then(
                      (done) => done && notify('Copied', 'info'),
                    )
                  }
                  data-nav
                >
                  Copy
                </button>
              ) : null}
              <Switch
                label="Open it to your other devices"
                on={state.here.share}
                onChange={(share) => set({ share })}
              />
            </Row>
            <Row label="Its folder" help={state.here.data}>
              <button
                type="button"
                className={k.btn}
                onClick={() => void tell('folder', 'data')}
                data-nav
              >
                Open
              </button>
              <button
                type="button"
                className={k.btn}
                onClick={() => void tell('folder', 'log')}
                data-nav
              >
                Logs
              </button>
            </Row>
          </>
        ) : null}
      </Card>

      {state.servers
        .filter((x) => x.id === state.current)
        .map((x) => (
          <Addresses key={x.id} server={x} onSaved={onSaved} />
        ))}

      <Card label="The app">
        <Row
          label="Play on when the window is closed"
          help="SoulSync stays beside the clock, with a small player of its own. Quit it from its icon there."
        >
          <Switch
            label="Play on when the window is closed"
            on={state.closeToTray}
            onChange={(closeToTray) => set({ closeToTray })}
          />
        </Row>
        <Row
          label="Start with this computer"
          help="It starts beside the clock, without its window."
        >
          <Switch
            label="Start with this computer"
            on={state.openAtLogin}
            onChange={(openAtLogin) => set({ openAtLogin })}
          />
        </Row>
        <UpdateRow state={state} />
      </Card>
    </>
  );
}

/** one server, at home and away: the app takes whichever answers */
function Addresses({ server, onSaved }: { server: DesktopServer; onSaved: () => void }) {
  const [name, setName] = useState(server.name);
  const [home, setHome] = useState(server.home);
  const [away, setAway] = useState(server.away);
  const web = (text: string) => /^https?:\/\/[^\s/]+/.test(text.trim());
  const fine = web(home) && (!away.trim() || web(away));
  const same = name === server.name && home === server.home && away === server.away;
  const field = (label: string, value: string, set: (v: string) => void, hint: string) => (
    <input
      className={`${p.field} ${p.fieldWide}`}
      aria-label={label}
      placeholder={hint}
      autoComplete="off"
      spellCheck={false}
      value={value}
      onChange={(e) => set(e.target.value)}
      data-nav
    />
  );
  return (
    <Card label="Its addresses">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (!fine || same) return;
          void tell('address', { id: server.id, name, home: home.trim(), away: away.trim() });
          onSaved();
        }}
      >
        <Row stacked label="Name">
          {field('Name', name, setName, 'Home')}
        </Row>
        <Row stacked label="Address at home">
          {field('Address at home', home, setHome, 'http://192.168.1.20:8008')}
        </Row>
        <Row
          stacked
          label="Address away from home"
          help="Taken when the one at home doesn't answer, and only if the same server is there. Leave it empty if you have none."
        >
          <div className={p.buttons}>
            {field('Address away from home', away, setAway, 'https://music.example.com')}
            <button type="submit" className={k.btn} disabled={!fine || same} data-nav>
              Save
            </button>
          </div>
        </Row>
      </form>
    </Card>
  );
}

function UpdateRow({ state }: { state: DesktopState }) {
  const { update } = state;
  const help = {
    none: update.words || `This is ${state.version}.`,
    looking: 'Looking…',
    there: `${update.version} is out. This is ${state.version}.`,
    fetching: `Fetching ${update.version}, ${Math.round(update.share * 100)}%`,
    ready: `${update.version} is here. It's put in when the app starts again.`,
    failed: update.words,
  }[update.state];
  const act = {
    none: ['look', 'Look for updates'],
    looking: ['look', 'Look for updates'],
    there: ['update', 'Get it'],
    fetching: ['update', 'Get it'],
    ready: ['install', 'Start again'],
    failed: [update.version ? 'update' : 'look', 'Try again'],
  }[update.state];
  return (
    <Row label="Updates" help={<span role="status">{help}</span>}>
      <button
        type="button"
        className={update.state === 'there' || update.state === 'ready' ? k.btnPrimary : k.btn}
        disabled={update.state === 'looking' || update.state === 'fetching'}
        onClick={() => void tell(act[0])}
        data-nav
      >
        {act[1]}
      </button>
    </Row>
  );
}

/** the app tells discord by itself: no file to run beside it */
export function DesktopDiscordRow({ state }: { state: DesktopState }) {
  const help = !state.discord.on
    ? 'Off on this computer. The file below does it on another one.'
    : state.discord.there
      ? 'Connected to the Discord on this computer.'
      : 'Open Discord on this computer and your song shows up there.';
  return (
    <Row label="Discord on this computer" help={<span role="status">{help}</span>}>
      <Switch
        label="Discord on this computer"
        on={state.discord.on}
        onChange={(discord) => void tell('set', { discord })}
      />
    </Row>
  );
}
