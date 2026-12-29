/**
 * the chat settings cog (chat.js's tabbed settings modal, same classes):
 * Profile (flair badge, avatar), Notifications (mention sound, share what
 * I'm playing, auto-accept shares: this browser only), Room (name,
 * auto-join, who may send, auto-prove, history) and Integrations (GIPHY,
 * filepost). server settings are the admin's; a key field is only sent
 * when one is typed. the avatar saves the moment it's picked.
 */
import { useEffect, useState, type ReactNode } from 'react';

import { useTranslation } from '@/i18n';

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
  const { t } = useTranslation();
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
        toast(
          e instanceof Error
            ? e.message
            : t('chat.settings.loadFailed', { defaultValue: 'Could not load chat settings' }),
          'error',
        );
        onClose();
      });
    return () => {
      alive = false;
    };
  }, [api, onClose, t]);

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
        toast(t('chat.settings.saved', { defaultValue: 'Chat settings saved' }));
        onSaved(res.room);
        onClose();
      })
      .catch((e: unknown) =>
        toast(
          e instanceof Error
            ? e.message
            : t('chat.settings.saveFailed', { defaultValue: 'Settings not saved' }),
          'error',
        ),
      )
      .finally(() => setSaving(false));
  };

  const tabs: [Tab, string][] = [
    ['profile', t('chat.settings.profile', { defaultValue: 'Profile' })],
    ['alerts', t('chat.settings.notifications', { defaultValue: 'Notifications' })],
    ['room', t('chat.settings.room', { defaultValue: 'Room' })],
    ['integrations', t('chat.settings.integrations', { defaultValue: 'Integrations' })],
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
        aria-label={t('chat.settings.title', { defaultValue: 'Chat settings' })}
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <div className="chat-set-head">
          <h3 className="chat-set-title">
            {t('chat.settings.title', { defaultValue: 'Chat settings' })}
          </h3>
          <button
            type="button"
            className="chat-set-x"
            aria-label={t('common.action.close', { defaultValue: 'Close' })}
            onClick={onClose}
          >
            ×
          </button>
        </div>
        <div className="chat-set-shell">
          <nav
            className="chat-set-nav"
            role="tablist"
            aria-label={t('chat.settings.sections', { defaultValue: 'Chat settings sections' })}
          >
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
              <div className="chat-set-desc">
                {t('chat.settings.loading', { defaultValue: 'Loading…' })}
              </div>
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
                    <div className="chat-set-me-name">
                      {selfName || t('chat.settings.you', { defaultValue: 'You' })}
                    </div>
                    <div className="chat-set-desc">
                      {selfName
                        ? t('chat.settings.soulseekName', {
                            defaultValue: 'Soulseek: {{name}}',
                            name: selfName,
                          })
                        : t('chat.settings.soulseekMissing', {
                            defaultValue: 'Soulseek name not reported by slskd yet',
                          })}
                    </div>
                  </div>
                </div>
                <div className="chat-set-h">
                  {t('chat.settings.badgeHeading', { defaultValue: 'Badge' })}{' '}
                  <span className="chat-set-h-note">
                    {t('chat.settings.badgeNote', {
                      defaultValue: 'shows next to your name in the room',
                    })}
                  </span>
                </div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">
                    {t('chat.settings.badgeLabel', { defaultValue: 'Flair badge' })}
                  </span>
                  <input
                    className="chat-input"
                    type="text"
                    maxLength={24}
                    placeholder={t('chat.settings.badgePlaceholder', {
                      defaultValue: 'e.g. vinyl nerd',
                    })}
                    autoComplete="off"
                    value={form.badge}
                    onChange={(e) => set('badge', e.target.value)}
                  />
                  <span className="chat-set-desc">
                    {problem ??
                      t('chat.settings.badgeHint', {
                        defaultValue: 'A short tag shown next to your name.',
                      })}
                  </span>
                </label>
                <div className="chat-set-h">
                  {t('chat.settings.avatarHeading', { defaultValue: 'Avatar' })}{' '}
                  <span className="chat-set-h-note">
                    {t('chat.settings.avatarNote', {
                      defaultValue: 'saves as soon as you pick one',
                    })}
                  </span>
                </div>
                <div className="chat-avpicker">
                  <button
                    type="button"
                    className={`chat-avpick chat-avpick--none${avatar ? '' : ' chat-avpick--on'}`}
                    title={t('chat.settings.noAvatar', {
                      defaultValue: 'No avatar (use initials)',
                    })}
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
                        title={t('chat.settings.avatarTitle', {
                          defaultValue: 'Avatar {{number}}',
                          number: i,
                        })}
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
                <div className="chat-set-h">
                  {t('chat.settings.notifications', { defaultValue: 'Notifications' })}
                </div>
                <Switch
                  title={t('chat.settings.mentionSound', { defaultValue: 'Mention sound' })}
                  desc={t('chat.settings.mentionSoundDesc', {
                    defaultValue:
                      'Play a sound when someone mentions or replies to you. This browser only.',
                  })}
                  on={ping}
                  set={setPing}
                />
                <div className="chat-set-h">
                  {t('chat.settings.privacy', { defaultValue: 'Privacy' })}
                </div>
                <Switch
                  title={t('chat.settings.sharePlaying', {
                    defaultValue: "Share what I'm playing",
                  })}
                  desc={t('chat.settings.sharePlayingDesc', {
                    defaultValue: 'Everyone in the Soulseek room can see it. This browser only.',
                  })}
                  on={np}
                  set={setNp}
                />
                <div className="chat-set-h">
                  {t('chat.settings.p2pTransfers', { defaultValue: 'P2P Transfers' })}
                </div>
                <Switch
                  title={t('chat.settings.autoAccept', {
                    defaultValue: 'Auto-accept Wanted shares',
                  })}
                  desc={t('chat.settings.autoAcceptDesc', {
                    defaultValue:
                      'Download files shared to you for your Wanted requests without asking first.',
                  })}
                  on={autoshare}
                  set={setAutoshare}
                />
              </section>
            ) : tab === 'room' ? (
              <section className="chat-set-panel">
                <div className="chat-set-h">
                  {t('chat.settings.communityRoom', { defaultValue: 'Community room' })}
                </div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">
                    {t('chat.settings.roomName', { defaultValue: 'Room name' })}
                  </span>
                  <input
                    className="chat-input"
                    type="text"
                    maxLength={64}
                    placeholder="SoulSync"
                    autoComplete="off"
                    value={form.room}
                    onChange={(e) => set('room', e.target.value)}
                  />
                  <span className="chat-set-desc">
                    {t('chat.settings.roomNameHint', {
                      defaultValue: 'Soulseek room names are case-sensitive.',
                    })}
                  </span>
                </label>
                <Switch
                  title={t('chat.settings.autoJoin', { defaultValue: 'Auto-join' })}
                  desc={t('chat.settings.autoJoinDesc', {
                    defaultValue: 'Join the community room when SoulSync connects.',
                  })}
                  on={form.autoJoin}
                  set={(v) => set('autoJoin', v)}
                />
                <Switch
                  title={t('chat.settings.memberSend', {
                    defaultValue: 'Let other profiles send',
                  })}
                  desc={t('chat.settings.memberSendDesc', {
                    defaultValue:
                      'Other SoulSync profiles can post in the room as this Soulseek account.',
                  })}
                  on={form.memberSend}
                  set={(v) => set('memberSend', v)}
                />
                <div className="chat-set-h">Soulseek</div>
                <Switch
                  title={t('chat.settings.autoProve', {
                    defaultValue: 'Answer "prove you\'re human"',
                  })}
                  desc={t('chat.settings.autoProveDesc', {
                    defaultValue: 'Auto-answer the challenges some users send before a download.',
                  })}
                  on={form.autoProve}
                  set={(v) => set('autoProve', v)}
                />
                <div className="chat-set-h">
                  {t('chat.settings.history', { defaultValue: 'History' })}
                </div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">
                    {t('chat.settings.retention', { defaultValue: 'Keep chat history (days)' })}
                  </span>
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
                    {t('chat.settings.retentionHint', {
                      defaultValue:
                        'Room messages older than this are pruned daily. 0 = keep everything (up to 5,000 messages per room).',
                    })}
                  </span>
                </label>
              </section>
            ) : (
              <section className="chat-set-panel">
                <div className="chat-set-h">
                  {t('chat.settings.gifs', { defaultValue: 'GIFs' })}
                </div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">
                    {t('chat.settings.giphyKey', { defaultValue: 'GIPHY API key' })}
                  </span>
                  <input
                    className="chat-input"
                    type="password"
                    autoComplete="off"
                    placeholder={
                      keys.giphy
                        ? t('chat.settings.keyConfigured', {
                            defaultValue: '••••••••  (configured)',
                          })
                        : t('chat.settings.keyNotSet', { defaultValue: 'not set' })
                    }
                    value={form.giphyKey}
                    onChange={(e) => set('giphyKey', e.target.value)}
                  />
                  <span className="chat-set-desc">
                    {t('chat.settings.giphyKeyHint', {
                      defaultValue:
                        'Free at developers.giphy.com. Enables GIF search. Leave blank to keep the current key.',
                    })}
                  </span>
                </label>
                <div className="chat-set-h">
                  {t('chat.settings.fileSharing', { defaultValue: 'File sharing' })}
                </div>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">
                    {t('chat.settings.filepostKey', { defaultValue: 'filepost.dev API key' })}
                  </span>
                  <input
                    className="chat-input"
                    type="password"
                    autoComplete="off"
                    placeholder={
                      keys.filepost
                        ? t('chat.settings.keyConfigured', {
                            defaultValue: '••••••••  (configured)',
                          })
                        : t('chat.settings.keyNotSet', { defaultValue: 'not set' })
                    }
                    value={form.filepostKey}
                    onChange={(e) => set('filepostKey', e.target.value)}
                  />
                  <span className="chat-set-desc">
                    {t('chat.settings.filepostKeyHint', {
                      defaultValue:
                        'Free at filepost.dev. Enables file sharing in chat. Leave blank to keep the current key.',
                    })}
                  </span>
                </label>
                <label className="chat-set-field">
                  <span className="chat-set-row-title">
                    {t('chat.settings.expiry', { defaultValue: 'Shared files expire after' })}
                  </span>
                  <select
                    className="chat-input"
                    value={form.filepostExpiry}
                    onChange={(e) => set('filepostExpiry', e.target.value)}
                  >
                    <option value="">
                      {t('chat.settings.expiryNever', { defaultValue: 'Never (permanent link)' })}
                    </option>
                    <option value="24h">
                      {t('chat.settings.expiry24h', { defaultValue: '24 hours' })}
                    </option>
                    <option value="7d">
                      {t('chat.settings.expiry7d', { defaultValue: '7 days' })}
                    </option>
                    <option value="30d">
                      {t('chat.settings.expiry30d', { defaultValue: '30 days' })}
                    </option>
                  </select>
                </label>
              </section>
            )}
          </div>
        </div>
        <div className="chat-set-foot">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            className="modal-button modal-button--primary"
            disabled={!form || saving}
            onClick={save}
          >
            {saving
              ? t('chat.settings.saving', { defaultValue: 'Saving…' })
              : t('common.action.save', { defaultValue: 'Save' })}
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
