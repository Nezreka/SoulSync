/**
 * The release modal: what the sidebar's version button opens. The vanilla
 * button keeps its click (downloads.js showVersionInfo: the update glow, the
 * seen version) and hands over to window.SoulSyncReleaseModal.open().
 *
 * Everything on it comes from release-notes.ts, the file What's new reads:
 * the headline and summary up top, each item as a highlight with Show me
 * where the viewer can go, every feature line behind Every change, the
 * release before in a line, and the full notes on GitHub.
 *
 * Its own root, made on first open (like the Ctrl K palette), so nothing
 * renders until someone asks.
 */

import { Dialog } from '@base-ui/react/dialog';
import { type CSSProperties, useId, useRef, useState } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { create } from 'zustand';

import { Icon } from './icons';
import s from './release-modal.module.css';
import {
  buildVersionFromPage,
  currentRelease,
  type Release,
  type ReleaseItem,
} from './release-notes';
import { showMeAction } from './whats-new';

export const RELEASES_URL = 'https://github.com/Nezreka/SoulSync/releases';

/** what /api/update-check said, when the button was glowing */
export interface ReleaseModalUpdate {
  update_available?: boolean;
  is_docker?: boolean;
  /** the desktop app runs this server */
  is_desktop?: boolean;
  severity?: string | null;
  current_version?: string | null;
  latest_version?: string | null;
  current_sha?: string | null;
  latest_sha?: string | null;
  release_url?: string | null;
}

export interface ReleaseModalOptions {
  /** the build the button shows, "3.7.2"; the page's button when left out */
  version?: string | null;
  update?: ReleaseModalUpdate | null;
}

interface ReleaseModalState {
  open: boolean;
  version: string | null;
  update: ReleaseModalUpdate | null;
  show: (options?: ReleaseModalOptions) => void;
  hide: () => void;
}

export const useReleaseModal = create<ReleaseModalState>((set) => ({
  open: false,
  version: null,
  update: null,
  show: (options) =>
    set({
      open: true,
      version: options?.version || buildVersionFromPage(),
      update: options?.update ?? null,
    }),
  hide: () => set({ open: false }),
}));

const ROOT_ID = 'soulsync-release-modal-root';

// the one root: a page that lost its element (a test clearing the body) gets
// a new one, and the old root is unmounted rather than left rendering
let mounted: Root | null = null;

function unmountRoot(): void {
  mounted?.unmount();
  mounted = null;
  document.getElementById(ROOT_ID)?.remove();
}

function ensureRoot(): void {
  if (typeof document === 'undefined' || document.getElementById(ROOT_ID)) return;
  if (mounted) unmountRoot();
  const el = document.createElement('div');
  el.id = ROOT_ID;
  document.body.appendChild(el);
  mounted = createRoot(el);
  mounted.render(<ReleaseModal />);
}

export function openReleaseModal(options?: ReleaseModalOptions): void {
  ensureRoot();
  useReleaseModal.getState().show(options);
}

export function closeReleaseModal(): void {
  useReleaseModal.getState().hide();
}

declare global {
  interface Window {
    SoulSyncReleaseModal?: {
      open: (options?: ReleaseModalOptions) => void;
      close: () => void;
      isOpen: () => boolean;
    };
  }
}

export function installReleaseModal(): void {
  if (typeof window === 'undefined') return;
  window.SoulSyncReleaseModal = {
    open: openReleaseModal,
    close: closeReleaseModal,
    isOpen: () => useReleaseModal.getState().open,
  };
}

// ── the modal ───────────────────────────────────────────────────────────

export function ReleaseModal() {
  const open = useReleaseModal((st) => st.open);
  const version = useReleaseModal((st) => st.version);
  const update = useReleaseModal((st) => st.update);
  const hide = useReleaseModal((st) => st.hide);
  const release = currentRelease(version);
  const titleId = useId();
  const scrollRef = useRef<HTMLDivElement>(null);

  return (
    <Dialog.Root open={open} onOpenChange={(next) => (next ? null : hide())}>
      <Dialog.Portal>
        <Dialog.Backdrop className={s.scrim} />
        <Dialog.Viewport className={s.viewport}>
          <Dialog.Popup
            className={s.popup}
            aria-labelledby={titleId}
            initialFocus={scrollRef}
            data-release-modal=""
          >
            <Dialog.Close className={s.x} aria-label="Close">
              <Icon name="x" size={16} />
            </Dialog.Close>
            {/* focus starts here: arrows and Page Down scroll the notes, no ring on the X */}
            <div className={s.scroll} ref={scrollRef} tabIndex={-1}>
              {release ? (
                <Notes release={release} titleId={titleId} update={update} onLeave={hide} />
              ) : (
                <Empty titleId={titleId} version={version} />
              )}
            </div>
            <footer className={s.foot}>
              <a
                className={s.github}
                href={update?.release_url || RELEASES_URL}
                target="_blank"
                rel="noopener noreferrer"
              >
                <Icon name="git" size={15} />
                Full notes on GitHub
                <Icon name="external" size={13} className={s.githubGo} />
              </a>
              <Dialog.Close className={s.done}>Got it</Dialog.Close>
            </footer>
          </Dialog.Popup>
        </Dialog.Viewport>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function Empty({ titleId, version }: { titleId: string; version: string | null }) {
  return (
    <header className={s.hero}>
      <p className={s.eyebrow}>{version ? `Version ${version}` : 'SoulSync'}</p>
      <Dialog.Title id={titleId} className={s.headline}>
        What's new
      </Dialog.Title>
      <p className={s.summary}>The notes for this version aren't here. GitHub has them all.</p>
    </header>
  );
}

function Notes({
  release,
  titleId,
  update,
  onLeave,
}: {
  release: Release;
  titleId: string;
  update: ReleaseModalUpdate | null;
  onLeave: () => void;
}) {
  const [everyOpen, setEveryOpen] = useState(false);
  const everyId = useId();
  const count = release.items.length;

  return (
    <>
      <header className={s.hero}>
        <div className={s.heroGlow} aria-hidden="true" />
        <span className={s.ghost} aria-hidden="true">
          {release.version}
        </span>
        <p className={s.eyebrow}>
          <span className={s.badge}>v{release.version}</span>
          <span>What's new</span>
          <span className={s.dot} aria-hidden="true" />
          <span>{release.month}</span>
        </p>
        <Dialog.Title id={titleId} className={s.headline}>
          {release.headline}
        </Dialog.Title>
        <Dialog.Description className={s.summary}>{release.summary}</Dialog.Description>
      </header>

      {update?.update_available ? <UpdateBanner update={update} /> : null}

      <section className={s.section} aria-labelledby={`${titleId}-hl`}>
        <h3 className={s.label} id={`${titleId}-hl`}>
          Highlights <span className={s.count}>{count}</span>
        </h3>
        <ul className={s.grid}>
          {release.items.map((item, i) => (
            <Highlight key={item.title} item={item} index={i} onLeave={onLeave} />
          ))}
        </ul>
      </section>

      {release.features.length ? (
        <section className={s.section}>
          <button
            type="button"
            className={s.every}
            aria-expanded={everyOpen}
            aria-controls={everyId}
            onClick={() => setEveryOpen((v) => !v)}
          >
            <Icon name="list" size={15} />
            <span>Every change in {release.version}</span>
            <span className={s.everyCount}>{release.features.length}</span>
            <Icon name="chev" size={14} className={s.everyChev} />
          </button>
          <div className={s.everyBody} id={everyId} hidden={!everyOpen}>
            <ul className={s.features}>
              {release.features.map((f) => (
                <li key={f}>{f}</li>
              ))}
            </ul>
            {release.usage_note ? <p className={s.usage}>{release.usage_note}</p> : null}
          </div>
        </section>
      ) : null}

      {release.earlier ? (
        <section className={s.earlier}>
          <span className={s.earlierTag}>Earlier in {release.earlier.version}</span>
          <p>{release.earlier.summary}</p>
        </section>
      ) : null}
    </>
  );
}

function Highlight({
  item,
  index,
  onLeave,
}: {
  item: ReleaseItem;
  index: number;
  onLeave: () => void;
}) {
  const action = showMeAction(item);
  return (
    <li className={s.card} style={{ '--i': Math.min(index, 12) } as CSSProperties}>
      <span className={s.glyph} aria-hidden="true">
        <Icon name={item.icon ?? 'spark'} size={18} />
      </span>
      <div className={s.cardText}>
        <h4 className={s.cardTitle}>{item.title}</h4>
        <p className={s.cardDesc}>{item.desc}</p>
        {action ? (
          <button
            type="button"
            className={s.showMe}
            aria-label={`Show me: ${item.title}`}
            onClick={() => {
              onLeave();
              action();
            }}
          >
            Show me
            <Icon name="chev" size={13} />
          </button>
        ) : null}
      </div>
    </li>
  );
}

function UpdateBanner({ update }: { update: ReleaseModalUpdate }) {
  const sev = update.severity;
  const heading =
    sev === 'critical'
      ? 'Critical update available'
      : sev === 'major'
        ? 'Major release available'
        : update.is_docker
          ? 'Update detected'
          : 'New update available';
  let detail: string;
  if (update.latest_version) {
    detail = `You're on v${update.current_version || '?'} and v${update.latest_version} is out.`;
    if (update.is_docker) detail += ' The Docker image updates shortly after each release.';
    if (update.is_desktop)
      detail += " The desktop app brings it: the player's Settings, This computer.";
  } else if (update.is_docker) {
    detail = 'A new update is in the repo. The Docker image follows soon, nothing to do yet.';
  } else {
    detail = `Yours: ${update.current_sha || 'unknown'}. Latest: ${update.latest_sha || 'unknown'}.`;
  }
  return (
    <div className={s.update} data-severity={sev || undefined} role="status">
      <span className={s.updateIcon} aria-hidden="true">
        <Icon name="up" size={16} />
      </span>
      <div>
        <strong>{heading}</strong>
        <span>{detail}</span>
      </div>
    </div>
  );
}

/** for tests: resets the store and unmounts the modal's own root, so no
 *  render is left queued after a test's page is torn down */
export function resetReleaseModal(): void {
  useReleaseModal.setState({ open: false, version: null, update: null });
  if (typeof document !== 'undefined') unmountRoot();
}
