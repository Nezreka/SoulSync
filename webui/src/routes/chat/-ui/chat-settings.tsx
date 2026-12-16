/**
 * the chat settings cog (chat.js's tabbed settings modal, same classes):
 * Profile (flair badge, avatar), Notifications (mention sound, share what
 * I'm playing, auto-accept shares: this browser only), Room (name,
 * auto-join, who may send, auto-prove, history) and Integrations (GIPHY,
 * filepost). server settings are the admin's; a key field is only sent
 * when one is typed. the avatar saves the moment it's picked.
 */
import { useEffect, useState, type ReactNode } from 'react';

import { chatApi, type ChatApi } from '../-chat.api';
import {
  AVATAR_COUNT,
  avatarAllowed,
  avatarId,
  badgeProblem,
  cleanBadge,
  formFrom,
  saveBody,
  type ChatSettingsForm,
} from '../-chat.settings';
import { store } from '../-use-chat';

type Tab = 'profile' | 'alerts' | 'room' | 'integrations';

/** chat.js's tab icons */
const TAB_ICON: Record<Tab, ReactNode> = {
  profile: (
    <>
      <circle cx="12" cy="8" r="4" />
      <path d="M4 21c0-4 3.6-7 8-7s8 3 8 7" />
    </>
  ),
  alerts: (
    <>
      <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
      <path d="M13.7 21a2 2 0 0 1-3.4 0" />
    </>
  ),
  room: <path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z" />,
  integrations: (
    <>
      <path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7" />
      <path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7" />
    </>
  ),
};

function toast(message: string, type: 'success' | 'error' = 'success') {
  (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);
}

export function ChatSettings({
  selfName,
  api = chatApi,
  onClose,
  onSaved,
  onAvatar,
  onNowPlayingOff,
}: {
  selfName: string;
  api?: Pick<ChatApi, 'settings' | 'saveSettings'>;
  onClose: () => void;
  /** saved: the home room may have been renamed */
  onSaved: (room: string | undefined) => void;
  /** a new avatar: announce it to the room (hello) */
  onAvatar: (id: number) => void;
  /** sharing what's playing turned off: clear it from the room */
  onNowPlayingOff: () => void;
}) {
  const [tab, setTab] = useState<Tab>('profile');
  const [form, setForm] = useState<ChatSettingsForm | null>(null);
  const [keys, setKeys] = useState({ giphy: false, filepost: false });
  const [avatar, setAvatar] = useState(() => avatarId(store.get('chat_avatar')));
  const [ping, setPing] = useState(() => store.get('chat_ping') === '1');
  const [np, setNp] = useState(() => store.get('chat_np') === '1');
  const [autoshare, setAutoshare] = useState(() => store.get('chat_autoshare') === '1');
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    let alive = true;
    api
      .settings()
      .then((b) => {
        if (!alive) return;
        setForm(formFrom(b));
        setKeys({ giphy: !!b.giphy_key_set, filepost: !!b.filepost_key_set });
        // the server copy followed the account: it wins on open
        if (b.avatar !== undefined) {
          const id = avatarId(b.avatar);
          store.set('chat_avatar', String(id));
          setAvatar(id);
        }
        if (b.badge !== undefined) store.set('chat_badge', cleanBadge(b.badge ?? ''));
      })
      .catch((e: unknown) => {
        toast(e instanceof Error ? e.message : 'Could not load chat settings', 'error');
        onClose();
      });
    return () => {
      alive = false;
    };
  }, [api, onClose]);

  const set = <K extends keyof ChatSettingsForm>(k: K, v: ChatSettingsForm[K]) =>
    setForm((f) => (f ? { ...f, [k]: v } : f));

  const pick = (id: number) => {
    // the local copy every send reads first, then the account's
    setAvatar(id);
    store.set('chat_avatar', String(id));
    void api.saveSettings({ avatar: id }).catch(() => undefined);
    onAvatar(id);
  };

  const save = () => {
    if (!form) return;
    store.set('chat_ping', ping ? '1' : '0');
    const wasNp = store.get('chat_np') === '1';
    store.set('chat_np', np ? '1' : '0');
    if (wasNp && !np) onNowPlayingOff();
    store.set('chat_autoshare', autoshare ? '1' : '0');
    setSaving(true);
    api
      .saveSettings(saveBody(form))
      .then((res) => {
        if (res.badge !== undefined) store.set('chat_badge', cleanBadge(res.badge ?? ''));
        toast('Chat settings saved');
        onSaved(res.room);
        onClose();
      })
      .catch((e: unknown) => toast(e instanceof Error ? e.message : 'Settings not saved', 'error'))
      .finally(() => setSaving(false));
  };

  const tabs: [Tab, string][] = [
    ['profile', 'Profile'],
    ['alerts', 'Notifications'],
    ['room', 'Room'],
    ['integrations', 'Integrations'],
  ];
  const problem = form ? badgeProblem(form.badge) : null;

  return (
    <div
      className="chat-settings-overlay"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="chat-settings-modal chat-set--tabs"
        role="dialog"
        aria-modal="true"
        aria-label="Chat settings"
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <div className="chat-set-head">
          <h3 className="chat-set-title">Chat settings</h3>
          <button type="button" className="chat-set-x" aria-label="Close" onClick={onClose}>
            ×
          </button>
        </div>
        <div className="chat-set-shell">
          <nav className="chat-set-nav" role="tablist" aria-label="Chat settings sections">
            {tabs.map(([k, label]) => (
              <button
                key={k}
                type="button"
                role="tab"
                aria-selected={tab === k}
                className={`chat-set-tab${tab === k ? ' chat-set-tab--on' : ''}`}
                onClick={() => setTab(k)}
              >
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  {TAB_ICON[k]}
                </svg>
                {label}
              </button>
            ))}
          </nav>
          <div className="chat-set-body">
            {!form ? (
              <div className="chat-set-desc">Loading…</div>
            ) : tab === 'profile' ? (
              <section className="chat-set-panel">
                <div className="chat-set-me">
                  {/* chat.js's preview: the face inside .chat-av (it sizes the
                      image to the card; a bare img drew at its full size) */}
                  <span className="chat-set-me-av">
                    {avatar ? (
                      <span className="chat-av chat-av--xl chat-av--img">
                        <img src={`/static/avatar/${avatar}.png`} alt="" />
                      </span>
                    ) : (
                      <span className="chat-av chat-av--xl">
                        {(selfName || '?')
                          .replace(/[^A-Za-z0-9]/g, '')
                          .slice(0, 2)
                          .toUpperCase() || '?'}
                      </span>
                    )}
                  </span>
                  <div className="chat-set-me-text">
                    <div className="chat-set-me-name">{selfName || 'You'}</div>
                    <div className="chat-set-desc">
                      {selfName
                        ? `Soulseek: ${selfName}`
                        : 'Soulseek name not reported by slskd yet'}
                    </div>
                  </div>
                </div>
                <div className="chat-set-h">
                  Badge <span className="chat-set-h-note">shows next to your name in the room</span>
                </div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">Flair badge</span>
                  <input
                    className="chat-input"
                    type="text"
                    maxLength={24}
                    placeholder="e.g. vinyl nerd"
                    autoComplete="off"
                    value={form.badge}
                    onChange={(e) => set('badge', e.target.value)}
                  />
                  <span className="chat-set-desc">
                    {problem ?? 'A short tag shown next to your name.'}
                  </span>
                </label>
                <div className="chat-set-h">
                  Avatar <span className="chat-set-h-note">saves as soon as you pick one</span>
                </div>
                <div className="chat-avpicker">
                  <button
                    type="button"
                    className={`chat-avpick chat-avpick--none${avatar ? '' : ' chat-avpick--on'}`}
                    title="No avatar (use initials)"
                    onClick={() => pick(0)}
                  >
                    ×
                  </button>
                  {Array.from({ length: AVATAR_COUNT }, (_, i) => i + 1)
                    .filter((i) => avatarAllowed(i, selfName))
                    .map((i) => (
                      <button
                        key={i}
                        type="button"
                        className={`chat-avpick${i === avatar ? ' chat-avpick--on' : ''}`}
                        title={`Avatar ${i}`}
                        aria-pressed={i === avatar}
                        onClick={() => pick(i)}
                      >
                        <img src={`/static/avatar/${i}.png`} alt="" loading="lazy" />
                      </button>
                    ))}
                </div>
              </section>
            ) : tab === 'alerts' ? (
              <section className="chat-set-panel">
                <div className="chat-set-h">Notifications</div>
                <Switch
                  title="Mention sound"
                  desc="Play a sound when someone mentions or replies to you. This browser only."
                  on={ping}
                  set={setPing}
                />
                <div className="chat-set-h">Privacy</div>
                <Switch
                  title="Share what I'm playing"
                  desc="Everyone in the Soulseek room can see it. This browser only."
                  on={np}
                  set={setNp}
                />
                <div className="chat-set-h">P2P Transfers</div>
                <Switch
                  title="Auto-accept Wanted shares"
                  desc="Download files shared to you for your Wanted requests without asking first."
                  on={autoshare}
                  set={setAutoshare}
                />
              </section>
            ) : tab === 'room' ? (
              <section className="chat-set-panel">
                <div className="chat-set-h">Community room</div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">Room name</span>
                  <input
                    className="chat-input"
                    type="text"
                    maxLength={64}
                    placeholder="SoulSync"
                    autoComplete="off"
                    value={form.room}
                    onChange={(e) => set('room', e.target.value)}
                  />
                  <span className="chat-set-desc">Soulseek room names are case-sensitive.</span>
                </label>
                <Switch
                  title="Auto-join"
                  desc="Join the community room when SoulSync connects."
                  on={form.autoJoin}
                  set={(v) => set('autoJoin', v)}
                />
                <Switch
                  title="Let other profiles send"
                  desc="Other SoulSync profiles can post in the room as this Soulseek account."
                  on={form.memberSend}
                  set={(v) => set('memberSend', v)}
                />
                <div className="chat-set-h">Soulseek</div>
                <Switch
                  title={'Answer "prove you\'re human"'}
                  desc="Auto-answer the challenges some users send before a download."
                  on={form.autoProve}
                  set={(v) => set('autoProve', v)}
                />
                <div className="chat-set-h">History</div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">Keep chat history (days)</span>
                  <input
                    className="chat-input"
                    type="number"
                    min={0}
                    max={3650}
                    step={1}
                    placeholder="30"
                    value={form.retention}
                    onChange={(e) => set('retention', e.target.value)}
                  />
                  <span className="chat-set-desc">
                    Room messages older than this are pruned daily. 0 = keep everything (up to 5,000
                    messages per room).
                  </span>
                </label>
              </section>
            ) : (
              <section className="chat-set-panel">
                <div className="chat-set-h">GIFs</div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">GIPHY API key</span>
                  <input
                    className="chat-input"
                    type="password"
                    autoComplete="off"
                    placeholder={keys.giphy ? '••••••••  (configured)' : 'not set'}
                    value={form.giphyKey}
                    onChange={(e) => set('giphyKey', e.target.value)}
                  />
                  <span className="chat-set-desc">
                    Free at developers.giphy.com. Enables GIF search. Leave blank to keep the
                    current key.
                  </span>
                </label>
                <div className="chat-set-h">File sharing</div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">filepost.dev API key</span>
                  <input
                    className="chat-input"
                    type="password"
                    autoComplete="off"
                    placeholder={keys.filepost ? '••••••••  (configured)' : 'not set'}
                    value={form.filepostKey}
                    onChange={(e) => set('filepostKey', e.target.value)}
                  />
                  <span className="chat-set-desc">
                    Free at filepost.dev. Enables file sharing in chat. Leave blank to keep the
                    current key.
                  </span>
                </label>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">Shared files expire after</span>
                  <select
                    className="chat-input"
                    value={form.filepostExpiry}
                    onChange={(e) => set('filepostExpiry', e.target.value)}
                  >
                    <option value="">Never (permanent link)</option>
                    <option value="24h">24 hours</option>
                    <option value="7d">7 days</option>
                    <option value="30d">30 days</option>
                  </select>
                </label>
              </section>
            )}
          </div>
        </div>
        <div className="chat-set-foot">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className="modal-button modal-button--primary"
            disabled={!form || saving}
            onClick={save}
          >
            {saving ? 'Saving…' : 'Save'}
          </button>
        </div>
      </div>
    </div>
  );
}

function Switch({
  title,
  desc,
  on,
  set,
}: {
  title: string;
  desc: string;
  on: boolean;
  set: (v: boolean) => void;
}) {
  return (
    <label className="chat-set-row">
      <span className="chat-set-row-text">
        <span className="chat-set-row-title">{title}</span>
        <span className="chat-set-desc">{desc}</span>
      </span>
      <input
        type="checkbox"
        className="chat-set-switch"
        checked={on}
        onChange={(e) => set(e.target.checked)}
      />
    </label>
  );
}
