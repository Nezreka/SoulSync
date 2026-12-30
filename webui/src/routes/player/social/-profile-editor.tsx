/**
 * your own profile: what it says, how it looks (a template and an accent),
 * who sees it. everything shows in the preview at once and is only kept with
 * "Save changes".
 */

import { useMutation, useQueryClient } from '@tanstack/react-query';
import { useRef, useState, type ReactNode } from 'react';

import { refusalText } from '@/app/api-client';
import { putOnClipboard } from '@/platform/copy-text';
import { QrImage } from '@/platform/qr/qr-image';

import type {
  OwnProfile,
  ProfileSaveBody,
  SaveResult,
  SocialOverview,
  SocialVisibility,
} from './-social.types';

import { CheckIcon, PencilIcon } from '../-ui/icons';
import { PlayerLink, styles as k } from '../-ui/kit';
import { notify } from '../-ui/notice';
import {
  ACCENT_KEYS,
  accentName,
  accentOf,
  ACCENTS,
  dressOf,
  LOOKS,
  TEMPLATE_IDS,
  templateOf,
  type LookChoice,
} from './-looks';
import e from './-profile-editor.module.css';
import { Banner, Panel } from './-profile-parts';
import { avatarDataUrlFromFile } from './-social-avatar';
import { SocialAvatar } from './-social-ui';
import {
  deleteSocialProfile,
  rotateFriendCode,
  saveSocialProfile,
  socialOverviewQuery,
} from './-social.api';
import s from './-social.module.css';
import { YouAndEverybody } from './-you-and-everybody';

type Listening = SocialOverview['listening'];
export type Draft = Omit<ProfileSaveBody, 'profile_id'>;

const AVATAR_COLORS = [
  '#e5484d',
  '#f76b15',
  '#ffc53d',
  '#46a758',
  '#12a594',
  '#0090ff',
  '#6e56cf',
  '#d6409f',
  '#8b8d98',
  '#5d6b7a',
];

const NAME_MAX = 64;
const BIO_MAX = 280;

const TOP_PLAYS_HELP: Record<Listening, string> = {
  own: 'Your most played artists, albums and songs of the last 30 days and 6 months. It’s what a match is worked out from.',
  household:
    'Your most played artists, albums and songs of the last 30 days and 6 months. On this server they count in what profiles without a Last.fm or ListenBrainz of their own play too.',
  shared:
    'What you play is counted together with the rest of the house, so it isn’t sent as yours. Connect your own Last.fm or ListenBrainz in Settings to keep it apart.',
};

/** what's kept now, as the form has it */
function kept(profile: OwnProfile | null): Draft {
  return {
    enabled: profile?.enabled ?? false,
    handle: profile?.handle ?? '',
    display_name: profile?.display_name ?? '',
    bio: profile?.bio ?? '',
    avatar_data_url: profile?.avatar_data_url ?? '',
    avatar_color: profile?.avatar_color || AVATAR_COLORS[5],
    template_id: templateOf(profile?.template_id),
    accent: accentOf(profile?.accent),
    visibility: profile?.visibility ?? 'code_only',
    show_now_playing: profile?.show_now_playing ?? false,
    show_top_plays: profile?.show_top_plays ?? true,
    show_playlists: profile?.show_playlists ?? true,
  };
}

const same = (a: Draft, b: Draft) =>
  (Object.keys(a) as (keyof Draft)[]).every((key) => a[key] === b[key]);

function Toggle({
  label,
  help,
  on,
  onChange,
  disabled,
}: {
  label: string;
  help: ReactNode;
  on: boolean;
  onChange: (next: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <div className={s.toggleRow}>
      <span className={s.toggleText}>
        <span className={s.fieldLabel}>{label}</span>
        <span className={s.fieldHelp}>{help}</span>
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-label={label}
        className={s.switch}
        disabled={disabled}
        onClick={() => onChange(!on)}
        data-nav
      />
    </div>
  );
}

/** a profile page in small: the banner, a face, a name, cards */
function Miniature({ choice, name }: { choice: LookChoice; name: string }) {
  const look = LOOKS[templateOf(choice.template_id)];
  return (
    <span className={e.mini} style={dressOf(choice)} data-template={look.id} aria-hidden="true">
      <span className={e.miniBanner}>
        <img src={look.small} alt="" loading="lazy" decoding="async" />
      </span>
      <span className={e.miniWho}>
        <span className={e.miniFace} />
        <span className={e.miniName}>{name}</span>
      </span>
      <span className={e.miniCards}>
        {[0.8, 0.55, 0.35].map((part) => (
          <span key={part} className={e.miniCard}>
            <span className={e.miniHead}>Aa</span>
            <span className={e.miniLine}>
              <span style={{ width: `${part * 100}%` }} />
            </span>
          </span>
        ))}
      </span>
    </span>
  );
}

function LookPicker({
  choice,
  name,
  onPick,
}: {
  choice: LookChoice;
  name: string;
  onPick: (next: LookChoice) => void;
}) {
  const picked = templateOf(choice.template_id);
  const accent = accentOf(choice.accent);
  const light = LOOKS[picked].light;
  const own = dressOf({ template_id: picked });
  return (
    <>
      <Panel title="Profile template">
        <div className={e.looks} role="radiogroup" aria-label="Profile template">
          {TEMPLATE_IDS.map((id) => (
            <button
              key={id}
              type="button"
              role="radio"
              aria-checked={id === picked}
              aria-label={LOOKS[id].name}
              className={e.look}
              onClick={() => onPick({ template_id: id, accent })}
              data-nav
            >
              <Miniature choice={{ template_id: id, accent }} name={name} />
              <span className={e.lookText}>
                <span className={s.fieldLabel}>{LOOKS[id].name}</span>
                <span className={s.fieldHelp}>{LOOKS[id].about}</span>
              </span>
              {id === picked ? (
                <span className={e.check}>
                  <CheckIcon />
                </span>
              ) : null}
            </button>
          ))}
        </div>
      </Panel>

      <Panel title="Accent colour">
        <div className={e.accents} role="radiogroup" aria-label="Accent colour">
          <button
            type="button"
            role="radio"
            aria-checked={accent === null}
            aria-label="The template's own colour"
            title="The template's own colour"
            className={`${e.accent} ${e.accentOwn}`}
            style={own}
            onClick={() => onPick({ template_id: picked, accent: null })}
            data-nav
          >
            <span className={e.dot} />
            Template default
          </button>
          {ACCENT_KEYS.map((key) => (
            <button
              key={key}
              type="button"
              role="radio"
              aria-checked={accent === key}
              aria-label={accentName(key, light)}
              title={accentName(key, light)}
              className={e.accent}
              disabled={picked === 'mono'}
              onClick={() => onPick({ template_id: picked, accent: key })}
              data-nav
            >
              <span
                className={e.dot}
                style={{ background: `rgb(${ACCENTS[key][light ? 'light' : 'dark'].join(' ')})` }}
              />
            </button>
          ))}
        </div>
        <span className={s.fieldHelp}>
          {picked === 'mono'
            ? 'Mono stays black and white.'
            : 'Buttons, bars and small details take it.'}
        </span>
      </Panel>
    </>
  );
}

function FriendCode({ code, busy, onNew }: { code: string; busy: boolean; onNew: () => void }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    if (!(await putOnClipboard(code))) return;
    setCopied(true);
    window.setTimeout(() => setCopied(false), 2000);
  };
  return (
    <Panel title="Your friend code">
      <div className={e.codeRow}>
        <span className={e.codeSide}>
          <span className={s.code}>{code}</span>
          <span className={s.fieldHelp}>
            Give it to somebody, or let them scan it, and they can ask to be your friend.
          </span>
          <span className={k.fieldRow}>
            <button type="button" className={k.btn} onClick={() => void copy()} data-nav>
              {copied ? 'Copied' : 'Copy'}
            </button>
            <button type="button" className={k.btn} onClick={onNew} disabled={busy} data-nav>
              New code
            </button>
          </span>
          <span className={s.fieldHelp}>
            A new code makes the old one useless. Your friends stay.
          </span>
        </span>
        <QrImage text={code} label={`QR code of ${code}`} className={e.qr} />
      </div>
    </Panel>
  );
}

/** what the save came to, said plainly */
function outcome(r: SaveResult, enabled: boolean): { kind: 'ok' | 'error'; text: string } {
  if (r.sent) {
    if (!enabled) return { kind: 'ok', text: 'Saved. Nothing is shared any more.' };
    return {
      kind: 'ok',
      text: r.look_waits
        ? 'Saved. MetaSync doesn’t know page looks yet, so people on other servers see the default one until it does.'
        : 'Saved.',
    };
  }
  if (r.code === 'metasync_not_configured')
    return {
      kind: 'ok',
      text: 'Saved for this house. MetaSync isn’t set up on this server, so nobody else sees it.',
    };
  return {
    kind: 'error',
    text: `Saved here, but not on MetaSync yet: ${r.message ?? 'it didn’t answer'}. SoulSync tries again once a day.`,
  };
}

export function ProfileEditor({
  profileId,
  profile,
  listening,
  draft,
  onDraft,
}: {
  profileId: number;
  profile: OwnProfile | null;
  listening: Listening;
  /** what's changed and not saved. the page holds it, so another tab doesn't lose it */
  draft: Draft | null;
  onDraft: (next: Draft | null) => void;
}) {
  const qc = useQueryClient();
  const base = kept(profile);
  const now = draft ?? base;
  const dirty = !same(now, base);
  const set = (more: Partial<Draft>) => onDraft({ ...now, ...more });
  const [feedback, setFeedback] = useState<{ kind: 'ok' | 'error'; text: string } | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);
  const refresh = () => qc.invalidateQueries({ queryKey: ['player', 'social'] });

  const save = useMutation({
    mutationFn: (body: Draft) => saveSocialProfile({ profile_id: profileId, ...body }),
    onSuccess: (r, body) => {
      setFeedback(outcome(r, body.enabled));
      // what was sent is what's kept now: no waiting for the page to load again
      qc.setQueryData(socialOverviewQuery(profileId).queryKey, (old) =>
        old
          ? {
              ...old,
              profile: {
                profile_id: '',
                friend_code: '',
                ...old.profile,
                ...body,
              },
            }
          : old,
      );
      onDraft(null);
      void refresh();
    },
    onError: async (err) =>
      setFeedback({
        kind: 'error',
        text: await refusalText(err, "Couldn't save your profile. Try again in a moment."),
      }),
  });

  const rotate = useMutation({
    mutationFn: () => rotateFriendCode(profileId),
    onSuccess: () => {
      setFeedback({ kind: 'ok', text: 'New friend code. The old one no longer finds you.' });
      void refresh();
    },
    onError: async (err) =>
      setFeedback({ kind: 'error', text: await refusalText(err, "Couldn't change your code.") }),
  });

  const remove = useMutation({
    mutationFn: () => deleteSocialProfile(profileId),
    onSuccess: () => {
      notify('Your profile is deleted.');
      setConfirmDelete(false);
      onDraft(null);
      void refresh();
    },
    onError: async (err) =>
      setFeedback({ kind: 'error', text: await refusalText(err, "Couldn't delete your profile.") }),
  });

  const pickAvatar = async (file: File | undefined) => {
    if (!file) return;
    try {
      set({ avatar_data_url: await avatarDataUrlFromFile(file) });
      setFeedback(null);
    } catch (err) {
      setFeedback({
        kind: 'error',
        text: err instanceof Error ? err.message : 'That picture failed.',
      });
    }
  };

  const tidyHandle = now.handle.trim().replace(/^@/, '').toLowerCase();
  const name = now.display_name.trim() || (tidyHandle ? `@${tidyHandle}` : 'Your name');
  const look = LOOKS[templateOf(now.template_id)];

  return (
    <form
      className={e.editor}
      onSubmit={(event) => {
        event.preventDefault();
        save.mutate({
          ...now,
          handle: tidyHandle,
          display_name: now.display_name.trim(),
          bio: now.bio.trim(),
        });
      }}
    >
      <div className={e.panes}>
        <div className={e.left}>
          <div
            className={e.preview}
            style={dressOf(now)}
            data-template={look.id}
            role="group"
            aria-label="Preview of your page"
          >
            <span className={e.previewBanner}>
              <Banner src={look.banner} />
            </span>
            <span className={e.previewWho}>
              <button
                type="button"
                className={e.previewFace}
                onClick={() => fileRef.current?.click()}
                aria-label="Change your picture"
                title="Change your picture"
                data-nav
              >
                <SocialAvatar card={{ ...now, display_name: name.replace(/^@/, '') }} />
                <span className={e.pencil}>
                  <PencilIcon />
                </span>
              </button>
              <span className={e.previewText}>
                <span className={e.previewName}>{name}</span>
                <span className={e.previewHandle}>@{tidyHandle || 'yourname'}</span>
                {now.bio.trim() ? <span className={e.previewBio}>{now.bio.trim()}</span> : null}
              </span>
            </span>
          </div>

          <Panel title="About you">
            <div className={e.fields}>
              <Toggle
                label="Show my profile"
                help="Off, nobody finds you and nothing is shared. Friends you have keep your name."
                on={now.enabled}
                onChange={(enabled) => set({ enabled })}
              />
              <div className={e.pair}>
                <div className={s.field}>
                  <label className={s.fieldLabel} htmlFor="social-name">
                    Display name
                  </label>
                  <input
                    id="social-name"
                    className={k.fieldInput}
                    value={now.display_name}
                    onChange={(event) => set({ display_name: event.target.value })}
                    maxLength={NAME_MAX}
                  />
                </div>
                <div className={s.field}>
                  <label className={s.fieldLabel} htmlFor="social-handle">
                    @handle
                  </label>
                  <input
                    id="social-handle"
                    className={k.fieldInput}
                    value={now.handle}
                    onChange={(event) => set({ handle: event.target.value })}
                    placeholder="yourname"
                    autoComplete="off"
                    aria-describedby="social-handle-help"
                  />
                </div>
              </div>
              <span className={s.fieldHelp} id="social-handle-help">
                A handle is 3 to 24 lowercase letters or numbers. A dot, dash or underscore can go
                in between.
              </span>
              <div className={s.field}>
                <span className={e.labelRow}>
                  <label className={s.fieldLabel} htmlFor="social-bio">
                    Bio
                  </label>
                  <span className={s.fieldHelp}>
                    {now.bio.length} / {BIO_MAX}
                  </span>
                </span>
                <textarea
                  id="social-bio"
                  className={s.textarea}
                  value={now.bio}
                  onChange={(event) => set({ bio: event.target.value })}
                  maxLength={BIO_MAX}
                />
              </div>

              <div className={s.field}>
                <span className={s.fieldLabel}>Picture</span>
                <span className={k.fieldRow}>
                  <button
                    type="button"
                    className={k.btn}
                    onClick={() => fileRef.current?.click()}
                    data-nav
                  >
                    Choose a picture
                  </button>
                  {now.avatar_data_url ? (
                    <button
                      type="button"
                      className={k.btn}
                      onClick={() => set({ avatar_data_url: '' })}
                      data-nav
                    >
                      Remove picture
                    </button>
                  ) : null}
                  <input
                    ref={fileRef}
                    type="file"
                    accept="image/*"
                    hidden
                    onChange={(event) => {
                      void pickAvatar(event.target.files?.[0]);
                      event.target.value = '';
                    }}
                  />
                </span>
                <span className={s.fieldHelp}>It’s cut to a square and made small.</span>
              </div>

              <div className={s.field}>
                <span className={s.fieldLabel}>Colour without a picture</span>
                <span className={s.swatches}>
                  {AVATAR_COLORS.map((c) => (
                    <button
                      key={c}
                      type="button"
                      className={s.swatch}
                      style={{ background: c }}
                      aria-pressed={now.avatar_color === c}
                      aria-label={`Avatar colour ${c}`}
                      onClick={() => set({ avatar_color: c })}
                      data-nav
                    />
                  ))}
                  <input
                    type="color"
                    value={/^#[0-9a-f]{6}$/i.test(now.avatar_color) ? now.avatar_color : '#0090ff'}
                    onChange={(event) => set({ avatar_color: event.target.value })}
                    aria-label="Custom avatar colour"
                  />
                </span>
              </div>
            </div>
          </Panel>

          <Panel title="What people see">
            <div className={e.fields}>
              <div className={s.field}>
                <label className={s.fieldLabel} htmlFor="social-visibility">
                  Who can find this profile
                </label>
                <select
                  id="social-visibility"
                  className={s.select}
                  value={now.visibility}
                  onChange={(event) => set({ visibility: event.target.value as SocialVisibility })}
                >
                  <option value="public">
                    Everybody: they can search for you and see your page
                  </option>
                  <option value="code_only">People with your friend code</option>
                  <option value="friends_only">Only friends see your page</option>
                </select>
              </div>
              <Toggle
                label="Show what I'm playing"
                help="Live, as you play it here. A private session is never shown."
                on={now.show_now_playing}
                onChange={(show_now_playing) => set({ show_now_playing })}
              />
              <Toggle
                label="Show what I play most"
                help={TOP_PLAYS_HELP[listening]}
                on={now.show_top_plays && listening !== 'shared'}
                disabled={listening === 'shared'}
                onChange={(show_top_plays) => set({ show_top_plays })}
              />
              <Toggle
                label="Show my playlists"
                help="The ones you published to the catalog. Friends can follow them from your page."
                on={now.show_playlists}
                onChange={(show_playlists) => set({ show_playlists })}
              />
            </div>
          </Panel>
        </div>

        <div className={e.right}>
          <LookPicker
            choice={now}
            name={name}
            onPick={(next) =>
              set({ template_id: templateOf(next.template_id), accent: accentOf(next.accent) })
            }
          />
          {profile?.friend_code ? (
            <FriendCode
              code={profile.friend_code}
              busy={rotate.isPending}
              onNew={() => rotate.mutate()}
            />
          ) : null}
          <YouAndEverybody profileId={profileId} />
          {profile ? (
            <Panel title="Delete your profile">
              <p className={e.warn}>
                Your page and your friends are gone for good. Nobody else gets your @handle for 90
                days.
              </p>
              <span className={k.fieldRow}>
                {confirmDelete ? (
                  <>
                    <button
                      type="button"
                      className={s.dangerBtn}
                      onClick={() => remove.mutate()}
                      disabled={remove.isPending}
                      data-nav
                    >
                      Really delete it
                    </button>
                    <button
                      type="button"
                      className={k.btn}
                      onClick={() => setConfirmDelete(false)}
                      data-nav
                    >
                      Keep it
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    className={s.dangerBtn}
                    onClick={() => setConfirmDelete(true)}
                    data-nav
                  >
                    Delete profile
                  </button>
                )}
              </span>
            </Panel>
          ) : null}
        </div>
      </div>

      <div className={e.bar}>
        {feedback && !dirty ? (
          <p
            className={s.feedback}
            data-kind={feedback.kind}
            role={feedback.kind === 'error' ? 'alert' : 'status'}
          >
            {feedback.text}
          </p>
        ) : feedback?.kind === 'error' ? (
          <p className={s.feedback} data-kind="error" role="alert">
            {feedback.text}
          </p>
        ) : (
          <p className={e.state}>{dirty ? 'You have changes that aren’t saved.' : ''}</p>
        )}
        <span className={e.barButtons}>
          {profile?.enabled && profile.handle ? (
            <PlayerLink
              href={`/player/social/${encodeURIComponent(profile.handle)}`}
              className={k.btn}
              data-nav
            >
              View public profile
            </PlayerLink>
          ) : null}
          {dirty ? (
            <button
              type="button"
              className={k.btn}
              onClick={() => {
                onDraft(null);
                setFeedback(null);
              }}
              disabled={save.isPending}
              data-nav
            >
              Discard
            </button>
          ) : null}
          <button type="submit" className={k.btnPrimary} disabled={save.isPending} data-nav>
            {save.isPending ? 'Saving…' : 'Save changes'}
          </button>
        </span>
      </div>
    </form>
  );
}
