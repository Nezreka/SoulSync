import { useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { appURL } from '@/platform/url-base';

import type { ChatFileMeta } from '../-chat.logic';

import { chatMediaApi, type ChatMediaApi, type ChatUploaded } from '../-chat.api';

// the composer's tools, as chat.js has them: the format bar, the emoji
// picker, GIF search, and sharing a file (upload, or a track from your
// library). each wears chat.js's classes.

/** wrap the selection (or the caret) in a markdown pair, as chat.js does */
export const FORMATS: readonly {
  kind: string;
  pair: [string, string];
  label: string;
  title: string;
}[] = [
  {
    kind: 'bold',
    pair: ['**', '**'],
    label: 'B',
    get title() {
      return i18nT('chat.tools.formatBold', { defaultValue: 'Bold, **text**' });
    },
  },
  {
    kind: 'italic',
    pair: ['*', '*'],
    label: 'I',
    get title() {
      return i18nT('chat.tools.formatItalic', { defaultValue: 'Italic, *text*' });
    },
  },
  {
    kind: 'strike',
    pair: ['~~', '~~'],
    label: 'S',
    get title() {
      return i18nT('chat.tools.formatStrike', { defaultValue: 'Strikethrough, ~~text~~' });
    },
  },
  {
    kind: 'code',
    pair: ['`', '`'],
    label: '<>',
    get title() {
      return i18nT('chat.tools.formatCode', { defaultValue: 'Code, `text`' });
    },
  },
  {
    kind: 'codeblock',
    pair: ['```\n', '\n```'],
    label: '{ }',
    get title() {
      return i18nT('chat.tools.formatCodeBlock', { defaultValue: 'Code block, ```' });
    },
  },
  {
    kind: 'quote',
    pair: ['> ', ''],
    label: '❝',
    get title() {
      return i18nT('chat.tools.formatQuote', { defaultValue: 'Quote, > text' });
    },
  },
  {
    kind: 'spoiler',
    pair: ['||', '||'],
    label: '👁',
    get title() {
      return i18nT('chat.tools.formatSpoiler', { defaultValue: 'Spoiler, ||text||' });
    },
  },
];

/** the new value and caret after wrapping [start, end) in a pair */
export function wrapSelection(
  value: string,
  start: number,
  end: number,
  pair: readonly [string, string],
): { value: string; caret: number } {
  const next =
    value.slice(0, start) + pair[0] + value.slice(start, end) + pair[1] + value.slice(end);
  const caret = start === end ? start + pair[0].length : end + pair[0].length + pair[1].length;
  return { value: next, caret };
}

export function insertAt(
  value: string,
  start: number,
  end: number,
  text: string,
): { value: string; caret: number } {
  return { value: value.slice(0, start) + text + value.slice(end), caret: start + text.length };
}

export function FormatToolbar({
  onFormat,
}: {
  onFormat: (pair: readonly [string, string]) => void;
}) {
  const { t } = useTranslation();
  return (
    <div
      className="chat-toolbar"
      role="toolbar"
      aria-label={t('chat.tools.formatting', { defaultValue: 'Formatting' })}
    >
      {FORMATS.map((f) => (
        <button
          key={f.kind}
          type="button"
          className="chat-tbtn"
          title={f.title}
          aria-label={f.title}
          // keep the selection in the box: a mousedown would blur it first
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => onFormat(f.pair)}
        >
          {f.label}
        </button>
      ))}
      <span className="chat-toolbar-hint">**bold** · *italic* · `code` · ||spoiler||</span>
    </div>
  );
}

interface EmojiData {
  map: Record<string, string>;
  cats: { slug: string; icon: string; title: string; names: string[] }[];
  animated: Record<string, { cp: string; u: string; name: string }>;
  search: (q: string) => string[];
  recent: () => string[];
  pushRecent: (em: string) => void;
  staticUrl: (key: string) => string;
}

/** chat.js holds the emoji set (names, categories, the animated ones, search) */
export function emojiData(): EmojiData | null {
  const page = (globalThis as { ChatPage?: { emoji?: EmojiData } }).ChatPage;
  return page?.emoji && page.emoji.map ? page.emoji : null;
}

/** what picking a name puts in the box: the glyph, or :shortcode: for an animated one */
export function emojiInsert(data: EmojiData, name: string): string {
  if (data.animated[name]) return `:${name}: `;
  return data.map[name] ?? name;
}

function EmojiButton({
  data,
  name,
  onPick,
}: {
  data: EmojiData;
  name: string;
  onPick: (n: string) => void;
}) {
  const anim = data.animated[name];
  const glyph = anim ? null : (data.map[name] ?? (/^[a-z0-9_+-]+$/.test(name) ? null : name));
  if (!anim && !glyph) return null;
  return (
    <button
      type="button"
      className={`chat-emoji${anim ? ' chat-emoji--anim' : ''}`}
      title={`:${name}:`}
      aria-label={anim ? anim.name : `:${name}:`}
      onMouseDown={(e) => e.preventDefault()}
      onClick={() => onPick(name)}
    >
      {anim ? (
        <img className="chat-anim-preview" src={data.staticUrl(name)} alt={anim.u} loading="lazy" />
      ) : (
        glyph
      )}
    </button>
  );
}

export function EmojiPicker({
  onPick,
  onClose,
}: {
  onPick: (text: string) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const data = emojiData();
  const [q, setQ] = useState('');
  const scroll = useRef<HTMLDivElement>(null);
  const recent = useMemo(() => data?.recent() ?? [], [data]);
  if (!data) return null;
  const pick = (name: string) => {
    const text = emojiInsert(data, name);
    data.pushRecent(text);
    onPick(text);
  };
  const results = q.trim() ? data.search(q) : null;
  return (
    <div
      className="chat-emoji-pop chat-emoji-picker"
      role="dialog"
      aria-label={t('chat.tools.emoji', { defaultValue: 'Emoji' })}
      onKeyDown={(e) => {
        if (e.key === 'Escape') {
          e.stopPropagation();
          onClose();
        }
      }}
    >
      <div className="chat-emoji-header">
        <div className="chat-emoji-search-wrap">
          <span className="chat-emoji-search-icon">🔍</span>
          <input
            type="search"
            className="chat-emoji-search"
            placeholder={t('chat.tools.emojiSearchPlaceholder', {
              defaultValue: 'Search emoji (try fire, party, love)…',
            })}
            aria-label={t('chat.tools.emojiSearch', { defaultValue: 'Search emoji' })}
            autoComplete="off"
            autoFocus
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
        </div>
      </div>
      {results ? null : (
        <div className="chat-emoji-tabs">
          {data.cats.map((c) => (
            <button
              key={c.slug}
              type="button"
              className="chat-emoji-tab"
              title={c.title}
              aria-label={c.title}
              onClick={() =>
                scroll.current
                  ?.querySelector(`[data-emoji-section="${c.slug}"]`)
                  ?.scrollIntoView({ block: 'start' })
              }
            >
              {c.icon}
            </button>
          ))}
        </div>
      )}
      <div className="chat-emoji-scroll" ref={scroll}>
        {results ? (
          <div className="chat-emoji-section">
            <div className="chat-emoji-cat-header">
              {results.length
                ? t('chat.tools.results', { defaultValue: 'Results' })
                : t('chat.tools.emojiNoMatch', { defaultValue: 'No emoji match that' })}
            </div>
            <div className="chat-emoji-grid">
              {results.map((n) => (
                <EmojiButton key={n} data={data} name={n} onPick={pick} />
              ))}
            </div>
          </div>
        ) : (
          <>
            {recent.length ? (
              <div className="chat-emoji-section" data-emoji-section="recent">
                <div className="chat-emoji-cat-header">
                  {t('chat.tools.emojiFrequentlyUsed', { defaultValue: 'Frequently Used' })}
                </div>
                <div className="chat-emoji-grid">
                  {recent.map((n) => (
                    <EmojiButton key={n} data={data} name={n} onPick={pick} />
                  ))}
                </div>
              </div>
            ) : null}
            {data.cats.map((c) => (
              <div key={c.slug} className="chat-emoji-section" data-emoji-section={c.slug}>
                <div className="chat-emoji-cat-header">{c.title}</div>
                <div className="chat-emoji-grid">
                  {c.names.map((n) => (
                    <EmojiButton key={n} data={data} name={n} onPick={pick} />
                  ))}
                </div>
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );
}

export function GifPicker({
  api = chatMediaApi,
  onSend,
  initial = '',
}: {
  api?: ChatMediaApi;
  onSend: (url: string) => void;
  /** a search already typed (/gif <search>) */
  initial?: string;
}) {
  const { t } = useTranslation();
  const [q, setQ] = useState(initial);
  const [state, setState] = useState<{
    q: string;
    gifs: { url: string; preview: string }[] | null;
    error?: string;
  }>({
    q: '',
    gifs: null,
  });
  // search as you type, after a short pause; a late answer for older words is dropped
  useEffect(() => {
    const text = q.trim();
    if (!text) {
      setState({ q: '', gifs: null });
      return;
    }
    let alive = true;
    const t = setTimeout(() => {
      setState({ q: text, gifs: null });
      api
        .gifs(text)
        .then((r) => alive && setState({ q: text, gifs: r.gifs ?? [] }))
        .catch(
          (e: unknown) =>
            alive &&
            setState({
              q: text,
              gifs: [],
              error:
                e instanceof Error
                  ? e.message
                  : i18nT('chat.tools.gifSearchUnavailable', {
                      defaultValue: 'GIF search unavailable',
                    }),
            }),
        );
    }, 300);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [q, api]);
  return (
    <div
      className="chat-gif-pop"
      role="dialog"
      aria-label={t('chat.tools.gifs', { defaultValue: 'GIFs' })}
    >
      <input
        className="chat-input chat-gif-search"
        type="search"
        placeholder={t('chat.tools.gifSearchPlaceholder', { defaultValue: 'Search GIPHY…' })}
        aria-label={t('chat.tools.gifSearch', { defaultValue: 'Search GIFs' })}
        autoComplete="off"
        autoFocus
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <div className="chat-gif-grid">
        {!q.trim() ? (
          <div className="chat-gif-hint">
            {t('chat.tools.gifHint', { defaultValue: 'Type to search GIPHY' })}
          </div>
        ) : state.error ? (
          <div className="chat-gif-hint">{state.error}</div>
        ) : state.gifs === null ? (
          <div className="chat-gif-hint">
            {t('chat.tools.searching', { defaultValue: 'Searching…' })}
          </div>
        ) : !state.gifs.length ? (
          <div className="chat-gif-hint">
            {t('chat.tools.noResults', { defaultValue: 'No results' })}
          </div>
        ) : (
          state.gifs.map((g) => (
            <button
              key={g.url}
              type="button"
              className="chat-gif-cell"
              aria-label={t('chat.tools.sendGif', { defaultValue: 'Send this GIF' })}
              onClick={() => onSend(g.url)}
            >
              <img src={g.preview} loading="lazy" referrerPolicy="no-referrer" alt="" />
            </button>
          ))
        )}
      </div>
    </div>
  );
}

export function fmtBytes(n: number): string {
  const v = Number(n) || 0;
  if (v >= 1024 ** 3) return `${(v / 1024 ** 3).toFixed(1)} GB`;
  if (v >= 1024 ** 2) return `${(v / 1024 ** 2).toFixed(1)} MB`;
  if (v >= 1024) return `${(v / 1024).toFixed(0)} KB`;
  return `${v} B`;
}

export function fileKind(name: string, mime: string): 'audio' | 'video' | 'image' | 'file' {
  if (mime.startsWith('audio/') || /\.(mp3|flac|m4a|aac|ogg|opus|wav|aiff?|alac|wma)$/i.test(name))
    return 'audio';
  if (mime.startsWith('video/') || /\.(mp4|mkv|webm|mov|avi|m4v)$/i.test(name)) return 'video';
  if (mime.startsWith('image/') || /\.(png|jpe?g|gif|webp|avif|bmp)$/i.test(name)) return 'image';
  return 'file';
}

/** the card facts a finished upload sends with its link */
export function uploadedMeta(
  up: Pick<ChatUploaded, 'name' | 'size' | 'mime'>,
  caption: string,
): ChatFileMeta {
  const meta: ChatFileMeta = { n: up.name || 'file', s: up.size || 0, m: up.mime || '' };
  if (caption.trim()) meta.textLead = caption.trim();
  return meta;
}

/** the upload preview: what's going, a caption, the bar, then send */
export function UploadModal({
  file,
  target,
  api = chatMediaApi,
  onDone,
  onClose,
}: {
  file: File;
  target: string;
  api?: ChatMediaApi;
  onDone: (up: ChatUploaded, caption: string) => void;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const [caption, setCaption] = useState('');
  const [pct, setPct] = useState<number | null>(null);
  const [error, setError] = useState('');
  const kind = fileKind(file.name, file.type);
  const preview = useMemo(
    () =>
      kind === 'image' && typeof URL.createObjectURL === 'function'
        ? URL.createObjectURL(file)
        : '',
    [file, kind],
  );
  useEffect(() => () => void (preview && URL.revokeObjectURL(preview)), [preview]);
  const busy = pct !== null && !error;
  const go = () => {
    setError('');
    setPct(0);
    api
      .upload(file, setPct)
      .then((up) => {
        setPct(100);
        onDone(up, caption);
      })
      .catch((e: unknown) => {
        setError(
          e instanceof Error
            ? e.message
            : t('chat.tools.uploadFailed', { defaultValue: 'Upload failed' }),
        );
      });
  };
  return (
    <div
      className="chat-upload-modal-overlay"
      role="dialog"
      aria-modal="true"
      aria-label={t('chat.tools.uploadAria', { defaultValue: 'Upload and share a file' })}
      onKeyDown={(e) => e.key === 'Escape' && !busy && onClose()}
    >
      <div className="chat-upload-modal">
        <div className="chat-upload-modal-head">
          <div className="chat-upload-modal-title">
            <span className="chat-upload-modal-icon">📁</span>
            <div>
              <h3 className="chat-upload-modal-heading">
                {t('chat.tools.uploadHeading', { defaultValue: 'Upload & Share File' })}
              </h3>
              <p className="chat-upload-modal-sub">
                {t('chat.tools.uploadShareTo', {
                  defaultValue: 'Share to {{target}} via filepost.dev',
                  target,
                })}
              </p>
            </div>
          </div>
          <button
            type="button"
            className="chat-peer-close"
            aria-label={t('common.action.cancel', { defaultValue: 'Cancel' })}
            disabled={busy}
            onClick={onClose}
          >
            ×
          </button>
        </div>
        <div className="chat-upload-modal-body">
          {preview ? (
            <div className="chat-upload-preview-chassis">
              <img src={preview} alt="" />
            </div>
          ) : null}
          <div className="chat-upload-meta-strip">
            <div className="chat-upload-meta-info">
              <span className="chat-upload-filename">{file.name}</span>
              <span className="chat-upload-filesize">{fmtBytes(file.size)}</span>
            </div>
            <span className="chat-upload-type-badge">{kind.toUpperCase()}</span>
          </div>
          <div className="chat-upload-caption-wrap">
            <label className="chat-upload-caption-label">
              {t('chat.tools.uploadComment', { defaultValue: 'Add a comment (optional):' })}
              <textarea
                className="chat-upload-caption"
                rows={2}
                maxLength={300}
                autoFocus
                value={caption}
                disabled={busy}
                onChange={(e) => setCaption(e.target.value)}
              />
            </label>
          </div>
          {pct !== null ? (
            <div className="chat-upload-progress-wrap">
              <div
                className="chat-upload-progress-bar"
                role="progressbar"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={pct}
              >
                <div className="chat-upload-progress-fill" style={{ width: `${pct}%` }} />
              </div>
              <div className="chat-upload-progress-text">
                {pct >= 100
                  ? t('chat.tools.uploadShared', { defaultValue: 'Shared to chat!' })
                  : t('chat.tools.uploadProgress', {
                      defaultValue: 'Uploading… {{pct}}%',
                      pct,
                    })}
              </div>
            </div>
          ) : null}
          {error ? (
            <div className="chat-upload-error" role="alert">
              {error}
            </div>
          ) : null}
        </div>
        <div className="chat-upload-modal-actions">
          <button
            type="button"
            className="modal-button modal-button--secondary"
            disabled={busy}
            onClick={onClose}
          >
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            className="modal-button modal-button--primary chat-upload-send-btn"
            disabled={busy}
            onClick={go}
          >
            {error
              ? t('chat.tools.tryAgain', { defaultValue: 'Try again' })
              : t('chat.tools.uploadShare', { defaultValue: 'Upload & share' })}
          </button>
        </div>
      </div>
    </div>
  );
}

/** the attach panel: upload a file, or share a track from your library */
export function AttachPanel({
  api = chatMediaApi,
  onPickFile,
  onShared,
  onShareOverlay,
}: {
  api?: ChatMediaApi;
  onPickFile: (f: File) => void;
  onShared: (up: ChatUploaded) => void;
  /** open the overlay picker (rooms in SoulSync format only, as chat.js) */
  onShareOverlay?: () => void;
}) {
  const { t } = useTranslation();
  const input = useRef<HTMLInputElement>(null);
  const [q, setQ] = useState('');
  const [tracks, setTracks] = useState<
    { id: number | string; title: string; artist?: string; size?: number }[]
  >([]);
  const [status, setStatus] = useState<{ text: string; error?: boolean } | null>(null);
  useEffect(() => {
    const text = q.trim();
    if (text.length < 2) {
      setTracks([]);
      return;
    }
    let alive = true;
    const t = setTimeout(() => {
      api
        .librarySearch(text)
        .then((r) => alive && setTracks(r.tracks ?? []))
        .catch(() => alive && setTracks([]));
    }, 250);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [q, api]);
  const share = (id: number | string, label: string) => {
    setStatus({
      text: t('chat.tools.uploadingTrack', {
        defaultValue: 'Uploading {{label}}…',
        label,
      }),
    });
    api
      .uploadTrack(id)
      .then((up) => {
        if (!up?.ok)
          throw new Error(t('chat.tools.uploadFailed', { defaultValue: 'Upload failed' }));
        setStatus(null);
        onShared(up);
      })
      .catch((e: unknown) =>
        setStatus({
          text:
            e instanceof Error
              ? e.message
              : t('chat.tools.uploadFailed', { defaultValue: 'Upload failed' }),
          error: true,
        }),
      );
  };
  return (
    <div
      className="chat-gif-pop chat-attach-pop"
      role="dialog"
      aria-label={t('chat.tools.shareAria', { defaultValue: 'Share a file' })}
    >
      <div className="chat-attach-tabs">
        <button type="button" className="chat-fmt-btn" onClick={() => input.current?.click()}>
          {t('chat.tools.uploadFile', { defaultValue: 'Upload a file' })}
        </button>
        {/* a template is a card, not a link, so the reader adopts it in one click */}
        {onShareOverlay ? (
          <button type="button" className="chat-fmt-btn" onClick={onShareOverlay}>
            {t('chat.tools.shareOverlay', { defaultValue: 'Share an overlay' })}
          </button>
        ) : null}
        <span className="chat-attach-or">
          {t('chat.tools.orShareLibrary', { defaultValue: 'or share from your library:' })}
        </span>
      </div>
      <input
        ref={input}
        type="file"
        hidden
        aria-label={t('chat.tools.pickFile', { defaultValue: 'Pick a file to share' })}
        onChange={(e) => {
          const f = e.target.files?.[0];
          e.target.value = '';
          if (f) onPickFile(f);
        }}
      />
      <input
        className="chat-input chat-gif-search"
        type="search"
        placeholder={t('chat.tools.libraryPlaceholder', { defaultValue: 'Search your library…' })}
        aria-label={t('chat.tools.librarySearch', { defaultValue: 'Search your library' })}
        autoComplete="off"
        value={q}
        onChange={(e) => setQ(e.target.value)}
      />
      <div className="chat-attach-results">
        {q.trim().length >= 2 && !tracks.length ? (
          <div className="chat-side-none">
            {t('chat.tools.libraryNoMatches', { defaultValue: 'No matches with files on disk' })}
          </div>
        ) : null}
        {tracks.map((trk) => {
          const label = `${trk.artist ? `${trk.artist} · ` : ''}${trk.title}`;
          return (
            <button
              key={trk.id}
              type="button"
              className="chat-browse-row"
              onClick={() => share(trk.id, label)}
            >
              <span className="chat-browse-icon">🎵</span>
              <span className="chat-browse-name">{label}</span>
              {trk.size ? <span className="chat-browse-meta">{fmtBytes(trk.size)}</span> : null}
            </button>
          );
        })}
      </div>
      {status ? (
        <div className="chat-attach-status" role={status.error ? 'alert' : 'status'}>
          {status.text}
        </div>
      ) : null}
    </div>
  );
}

type OverlayRow = { id: number | string; name?: string; layer_count?: number; kind?: string };

/**
 * pick one of your Overlay Studio templates to post in the room (chat.js
 * _pickOverlayToShare). a grid of rendered previews, not a list of names: a
 * template is a visual thing, and choosing one by name is choosing blind. the
 * row is a summary, so the pick fetches the definition before it is sent.
 */
export function OverlayPicker({
  api = chatMediaApi,
  onClose,
  onPick,
}: {
  api?: ChatMediaApi;
  onClose: () => void;
  onPick: (name: string, definition: unknown) => void;
}) {
  const { t } = useTranslation();
  const [rows, setRows] = useState<OverlayRow[] | null>(null);
  const [note, setNote] = useState('');
  const [noShot, setNoShot] = useState<Record<string, true>>({});
  useEffect(() => {
    let alive = true;
    api
      .overlayTemplates()
      .then((d) => alive && setRows(d.templates ?? []))
      .catch(
        () =>
          alive &&
          setNote(
            t('chat.tools.overlayLoadFailed', { defaultValue: 'Could not load your templates.' }),
          ),
      );
    return () => {
      alive = false;
    };
  }, [api, t]);
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);
  const pick = (row: OverlayRow) => {
    api
      .overlayTemplate(row.id)
      .then((full) => {
        const defn = full.definition;
        if (!defn?.layers?.length) {
          setNote(
            t('chat.tools.overlayNoLayers', {
              defaultValue: 'That template has no layers to share.',
            }),
          );
          return;
        }
        // a name posted into the room's card stays English when the template has none
        onPick(row.name || full.name || 'Overlay template', defn);
      })
      .catch(() =>
        setNote(
          t('chat.tools.overlayReadFailed', { defaultValue: 'Could not read that template.' }),
        ),
      );
  };
  return (
    <div
      className="chat-settings-overlay"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="chat-settings-modal chat-ovl-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('chat.tools.shareOverlay', { defaultValue: 'Share an overlay' })}
      >
        <h3 className="chat-settings-title">
          &#9720; {t('chat.tools.shareOverlay', { defaultValue: 'Share an overlay' })}
        </h3>
        <p className="chat-ovl-sub">
          {t('chat.tools.overlaySub', {
            defaultValue:
              'Pick a template to post in the room. Anyone reading can add it to their own Overlay Studio in one click.',
          })}
        </p>
        <div className="chat-ovl-grid">
          {note ? (
            <div className="chat-ovl-empty" role="alert">
              {note}
            </div>
          ) : rows === null ? (
            <div className="chat-ovl-empty">
              {t('chat.tools.overlayLoading', { defaultValue: 'Loading your templates…' })}
            </div>
          ) : !rows.length ? (
            <div className="chat-ovl-empty">
              {t('chat.tools.overlayEmpty', {
                defaultValue:
                  'You have no overlay templates yet. Design one in the Overlay Studio and it will show up here.',
              })}
            </div>
          ) : (
            rows.map((row) => {
              const layers = Number(row.layer_count || 0);
              const key = String(row.id);
              return (
                <button
                  key={key}
                  type="button"
                  className="chat-ovl-card"
                  title={t('chat.tools.overlayShareTitle', {
                    defaultValue: 'Share {{name}}',
                    name:
                      row.name ||
                      t('chat.tools.overlayThisTemplate', { defaultValue: 'this template' }),
                  })}
                  onClick={() => pick(row)}
                >
                  {/* the studio gallery's own preview: what you pick is what they get */}
                  <span className={`chat-ovl-shot${noShot[key] ? ' is-noshot' : ''}`}>
                    {noShot[key] ? null : (
                      <img
                        src={appURL(
                          `/api/video/overlays/templates/${encodeURIComponent(key)}/thumb`,
                        )}
                        alt=""
                        loading="lazy"
                        onError={() => setNoShot((m) => ({ ...m, [key]: true }))}
                      />
                    )}
                  </span>
                  <span className="chat-ovl-meta">
                    <span className="chat-ovl-cardname">
                      {row.name || t('chat.tools.overlayUntitled', { defaultValue: 'Untitled' })}
                    </span>
                    <span className="chat-ovl-cardsub">
                      {t('chat.tools.layers', {
                        count: layers,
                        defaultValue_one: '{{count}} layer',
                        defaultValue_other: '{{count}} layers',
                      })}
                      {row.kind && row.kind !== 'poster' ? ` · ${row.kind}` : ''}
                    </span>
                  </span>
                </button>
              );
            })
          )}
        </div>
        <div className="chat-settings-actions">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            {t('common.action.close', { defaultValue: 'Close' })}
          </button>
        </div>
      </div>
    </div>
  );
}
