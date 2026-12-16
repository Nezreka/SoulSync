import { createContext, memo, useContext } from 'react';

import { splitText } from '../-chat.logic';

// message text. the vanilla page's renderer (chat.js renderRich/renderPlain)
// is the XSS-tested one: it escapes first and only ever adds its own tags,
// with the markdown subset, emoji shortcodes, links and embeds people already
// write in. when it's loaded the React page uses it, so a message reads the
// same on both pages; without it (tests, a broken script) the text is split
// into plain nodes with mentions and links, never html.

type Renderer = (text: string) => string;

/** queue a YouTube id on the room jukebox (the 🎵 chip renderRich draws) */
export const JukeboxAdd = createContext<((id: string) => void) | null>(null);

type EmbedAction = (target: Element, onJukebox?: (id: string) => void) => boolean;

/**
 * the chips renderRich draws (▶ play, 🎵 jukebox, spotify, deezer,
 * soundcloud, image) run chat.js's own handler, so both pages swap in the
 * same players
 */
function embedAction(): EmbedAction | null {
  const fn = (globalThis as { ChatPage?: { embedAction?: EmbedAction } }).ChatPage?.embedAction;
  return typeof fn === 'function' ? fn : null;
}

function vanillaRenderer(rich: boolean): Renderer | null {
  const page = (globalThis as { ChatPage?: { renderRich?: Renderer; renderPlain?: Renderer } })
    .ChatPage;
  const fn = rich ? page?.renderRich : page?.renderPlain;
  return typeof fn === 'function' ? fn : null;
}

export const ChatText = memo(function ChatText({
  text,
  rich,
  selfName,
}: {
  text: string;
  rich: boolean;
  selfName: string;
}) {
  const render = vanillaRenderer(rich);
  const onJukebox = useContext(JukeboxAdd);
  if (render) {
    let html: string | null = null;
    try {
      html = render(text);
    } catch {
      html = null;
    }
    if (html !== null) {
      return (
        <span
          className="chat-text"
          // the chips inside are buttons: a key press on one clicks it, and the click lands here
          onClick={(e) => {
            const act = embedAction();
            if (act && act(e.target as Element, onJukebox ?? undefined)) e.stopPropagation();
          }}
          // eslint-disable-next-line react/no-danger -- chat.js's escaped renderer (see above)
          dangerouslySetInnerHTML={{ __html: html }}
        />
      );
    }
  }
  return (
    <span className="chat-text">
      {splitText(text, selfName).map((p, i) => {
        if (p.kind === 'mention') {
          return (
            <span key={i} className={p.self ? 'chat-mention chat-mention--self' : 'chat-mention'}>
              @{p.name}
            </span>
          );
        }
        if (p.kind === 'link') {
          return (
            <a
              key={i}
              className="chat-link"
              href={p.href}
              target="_blank"
              rel="noopener noreferrer"
            >
              {p.text}
            </a>
          );
        }
        return <span key={i}>{p.text}</span>;
      })}
    </span>
  );
});
