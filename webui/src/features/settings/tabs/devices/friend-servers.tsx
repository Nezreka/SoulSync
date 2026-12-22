/**
 * Friend servers, in Settings > Devices: link this server with a friend's.
 * One admin makes a code, the other types it, compares the fingerprint and
 * links. Linking shares nothing by itself.
 *
 * Hidden until the connect service offers server links, unless a link is
 * already here to be seen and ended.
 */

import { useCallback, useEffect, useState } from 'react';

import {
  Btn,
  Card,
  FieldLine,
  Item,
  itemClass,
  Items,
  Note,
  SectionLabel,
  StatusWords,
  TextField,
} from '../../ui';
import css from './devices.module.css';
import {
  cancelFriendCode,
  checkFriend,
  createFriendCode,
  findFriend,
  type FoundServer,
  type FriendCode,
  type FriendServer,
  type FriendServers,
  getFriends,
  linkFriend,
  unlinkFriend,
} from './friend-servers.api';
import { FriendShareDialog } from './friend-share';
import { groupFingerprint } from './server-fingerprint';

type Shell = Window & {
  showToast?: (message: string, type?: string) => void;
  showConfirmDialog?: (options: Record<string, unknown>) => Promise<boolean>;
};

const toast = (message: string, type = 'info') => (window as Shell).showToast?.(message, type);

/** seconds as "9:41" */
function clock(seconds: number) {
  const n = Math.max(0, Math.floor(seconds));
  return `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`;
}

function since(unixSeconds: number, now: number) {
  const minutes = Math.floor((now / 1000 - unixSeconds) / 60);
  if (minutes < 1) return 'just now';
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours} hour${hours === 1 ? '' : 's'} ago`;
  return `${Math.floor(hours / 24)} days ago`;
}

/** the one line under a friend's name */
export function friendLine(f: FriendServer, now = Date.now()) {
  if (f.state === 'ended') return 'They ended the link.';
  if (f.online) return 'Linked and online.';
  return f.last_seen
    ? `Last seen ${since(f.last_seen, now)}. SoulSync keeps looking for it.`
    : 'Not seen yet. SoulSync keeps looking for it.';
}

export function FriendServersSection({ opened, active }: { opened: number; active: boolean }) {
  const [data, setData] = useState<FriendServers | null>(null);
  const [code, setCode] = useState<{ code: FriendCode; at: number } | null>(null);
  const [joining, setJoining] = useState(false);
  const [busy, setBusy] = useState(false);

  const reload = useCallback(async () => {
    const r = await getFriends();
    // half an answer draws nothing, and never takes the Devices page with it
    if (r.ok && Array.isArray(r.data.friends) && Array.isArray(r.data.codes)) setData(r.data);
  }, []);

  useEffect(() => {
    if (opened > 0) void reload();
  }, [opened, reload]);

  // a code waiting to be typed is looked at often, friends now and then
  const waiting = !!code;
  useEffect(() => {
    if (!active) return;
    const t = window.setInterval(() => void reload(), waiting ? 4000 : 30000);
    return () => window.clearInterval(t);
  }, [active, waiting, reload]);

  // the code left the list before its time was up: a friend used it
  const used =
    !!code &&
    !!data &&
    Date.now() - code.at > 3000 &&
    code.code.seconds_left - (Date.now() - code.at) / 1000 > 0 &&
    !data.codes.some((c) => c.id === code.code.id);
  useEffect(() => {
    if (!used) return;
    setCode(null);
    toast('Your friend used the code. The two servers are linked.', 'success');
  }, [used]);

  if (!data || (!data.available && !data.friends.length)) return null;

  const make = async () => {
    setBusy(true);
    setJoining(false);
    const r = await createFriendCode();
    setBusy(false);
    if (!r.ok) {
      toast(r.message, 'error');
      return;
    }
    setCode({ code: r.data, at: Date.now() });
  };

  const cancel = async () => {
    if (!code) return;
    setCode(null);
    const r = await cancelFriendCode(code.code.id);
    if (!r.ok) toast(r.message, 'error');
    void reload();
  };

  return (
    <>
      <SectionLabel title="Friend servers" hint="Another person's SoulSync, linked with yours." />
      <Card
        title="Link a friend's server"
        hint="One of you makes a code and the other types it. The two servers then talk straight to each other. Linking shares nothing by itself, and either of you can end it at any time."
        actions={
          data.available ? (
            <FieldLine>
              <Btn id="friends-join" onClick={() => setJoining((v) => !v)}>
                I have a code
              </Btn>
              <Btn kind="primary" id="friends-make" busy={busy} onClick={() => void make()}>
                Make a code
              </Btn>
            </FieldLine>
          ) : undefined
        }
      >
        <div className={css.pad}>
          {!data.available ? (
            <Note>
              New links wait until this server is connected to connect.ssync.net. The ones below
              keep working.
            </Note>
          ) : null}
          {code ? <MadeCode made={code} onCancel={() => void cancel()} /> : null}
          {joining && data.available ? (
            <JoinForm
              onCancel={() => setJoining(false)}
              onLinked={(f) => {
                setJoining(false);
                toast(`Linked with ${f.name}`, 'success');
                void reload();
              }}
            />
          ) : null}
          {data.friends.length ? (
            <Items aria-label="Friend servers">
              {data.friends.map((f) => (
                <FriendItem key={f.id} f={f} onChanged={() => void reload()} />
              ))}
            </Items>
          ) : (
            <div className={css.empty}>
              <b>No friend servers yet.</b> Make a code and send it to your friend, or type the one
              they sent you.
            </div>
          )}
        </div>
      </Card>
    </>
  );
}

function MadeCode({
  made,
  onCancel,
}: {
  made: { code: FriendCode; at: number };
  onCancel: () => void;
}) {
  const [, tick] = useState(0);
  useEffect(() => {
    const t = window.setInterval(() => tick((n) => n + 1), 1000);
    return () => window.clearInterval(t);
  }, []);
  const secs = made.code.seconds_left - (Date.now() - made.at) / 1000;
  return (
    <div className={css.stack} role="region" aria-label="Friend code">
      <div className={itemClass.dim} role="status">
        {secs > 0
          ? `Send this to your friend. It links one server, once, for ${clock(secs)} more.`
          : 'This code ran out. Make a new one.'}
      </div>
      <div className={css.code} data-testid="friend-code">
        {made.code.code}
      </div>
      <div className={itemClass.dim}>
        They&apos;ll see this server&apos;s fingerprint,{' '}
        <span className={css.mono}>{groupFingerprint(made.code.fingerprint)}</span>. Tell them to
        link only if it matches.
      </div>
      <FieldLine>
        <Btn kind="ghost" onClick={onCancel}>
          {secs > 0 ? 'Cancel this code' : 'Close'}
        </Btn>
      </FieldLine>
    </div>
  );
}

function JoinForm({
  onCancel,
  onLinked,
}: {
  onCancel: () => void;
  onLinked: (f: FriendServer) => void;
}) {
  const [text, setText] = useState('');
  const [found, setFound] = useState<FoundServer | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const find = async () => {
    if (!text.trim()) return;
    setBusy(true);
    setError(null);
    const r = await findFriend(text.trim());
    setBusy(false);
    if (r.ok) setFound(r.data);
    else setError(r.message);
  };

  const link = async () => {
    if (!found) return;
    setBusy(true);
    setError(null);
    const r = await linkFriend(found.find_id);
    setBusy(false);
    if (r.ok) {
      onLinked(r.data.friend);
      return;
    }
    // what was found is spent either way: back to the code
    setFound(null);
    setError(r.message);
  };

  return (
    <div className={css.stack} role="region" aria-label="Type a friend's code">
      {found ? (
        <>
          <Note>
            {found.already
              ? `You're already linked with ${found.name}. Linking again renews it. `
              : ''}
            Found your friend&apos;s server. Ask them for their fingerprint: it should be{' '}
            <span className={css.mono} data-testid="found-fingerprint">
              {groupFingerprint(found.fingerprint)}
            </span>
            .
          </Note>
          <FieldLine wrap>
            <Btn kind="primary" busy={busy} onClick={() => void link()}>
              It matches, link them
            </Btn>
            <Btn kind="ghost" onClick={onCancel}>
              Cancel
            </Btn>
          </FieldLine>
        </>
      ) : (
        <FieldLine wrap>
          <TextField
            id="friends-code"
            aria-label="Friend code"
            placeholder="XXXX-XXXX-XXXX-XXXX"
            autoComplete="off"
            autoFocus
            maxLength={40}
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') void find();
            }}
          />
          <Btn kind="primary" busy={busy} disabled={!text.trim()} onClick={() => void find()}>
            Find
          </Btn>
          <Btn kind="ghost" onClick={onCancel}>
            Cancel
          </Btn>
        </FieldLine>
      )}
      {error ? <Note>{error}</Note> : null}
    </div>
  );
}

function FriendItem({ f, onChanged }: { f: FriendServer; onChanged: () => void }) {
  const [checking, setChecking] = useState(false);
  const ended = f.state === 'ended';

  const check = async () => {
    setChecking(true);
    const r = await checkFriend(f.id);
    setChecking(false);
    if (!r.ok) toast(r.message, 'error');
    else if (r.data.reached) toast(`${f.name} answered`, 'success');
    else if (r.data.friend?.state === 'ended') toast(`${f.name} ended the link`);
    else if (r.data.friend?.online)
      toast(`${f.name} is online. It connects to you, because its own port is closed.`);
    else toast(`${f.name} didn't answer`, 'error');
    onChanged();
  };

  const end = async () => {
    if (!ended) {
      const ok = await (window as Shell).showConfirmDialog?.({
        title: `Unlink ${f.name}?`,
        message: 'It ends for both of you right away. To link again, one of you makes a new code.',
        confirmText: 'Unlink',
        destructive: true,
      });
      if (ok === false) return;
    }
    const r = await unlinkFriend(f.id);
    toast(
      r.ok ? `${f.name} ${ended ? 'removed' : 'unlinked'}` : r.message,
      r.ok ? 'info' : 'error',
    );
    onChanged();
  };

  const [sharing, setSharing] = useState(false);

  return (
    <Item data-friend={f.id}>
      <span className={`${itemClass.main} ${css.deviceMain}`}>
        {f.name} <span className={itemClass.dim}>{friendLine(f)}</span>
      </span>
      <span className={itemClass.cells}>
        {ended ? null : (
          <StatusWords tone={f.online ? 'ok' : 'warn'}>
            {f.online ? 'Online' : 'Offline'}
          </StatusWords>
        )}
        {ended ? null : (
          <Btn small kind="ghost" onClick={() => setSharing(true)}>
            Sharing
          </Btn>
        )}
        {ended ? null : (
          <Btn small kind="ghost" busy={checking} onClick={() => void check()}>
            Check now
          </Btn>
        )}
        <Btn small kind={ended ? 'ghost' : 'danger'} onClick={() => void end()}>
          {ended ? 'Remove' : 'Unlink'}
        </Btn>
      </span>
      {sharing ? <FriendShareDialog f={f} onClose={() => setSharing(false)} /> : null}
    </Item>
  );
}
