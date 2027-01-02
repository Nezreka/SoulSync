import { describe, expect, it } from 'vitest';

import { legacySheets, moduleSheets, read, readCss } from './css-files';

/**
 * The raised colours (--elev-aNN) are white in the light themes: right for a
 * card, but a thin bar, a dot, a divider or a switch's track drawn with them is
 * white on white there. --line-aNN is the same colour in the dark themes and
 * can be seen in the light ones.
 */

/** these lie on a picture, or are the white knob of a switch */
const ON_A_PICTURE =
  /hero|carousel|vdsc|vcw-bar|seasonBar|stripBar|vd-ep-prog|vd-rcard|vd-meta|bandCollection|dash-sync-cover|voe-(place|anchor)|player-top/i;
const KNOB = /toggle-slider::before|knob|checkbox-label/;
const NOT_A_BAR = /scrollbar|thumb|skeleton|folderIcon/i;
/** the picked one of a few tabs */
const PICKED =
  /(?<![a-z])(is-)?(active|selected|current|on)\b|[a-z](On|Active|Selected|Current)\b|aria-(selected|pressed|checked|current)|data-(on|active|state)/;

const px = (body: string, side: 'width' | 'height') => {
  const m = new RegExp(`(?<![-\\w])${side}:\\s*(\\d+)(?:\\.\\d+)?px`).exec(body);
  return m ? Number(m[1]) : Infinity;
};

function whiteOnWhite(css: string): string[] {
  const out: string[] = [];
  for (const [, rawSel, body] of css.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
    const raised = /background(?:-color)?:\s*var\(--elev-a(\d\d)\)/.exec(body);
    if (!raised || Number(raised[1]) < 5 || /\bborder:\s*1/.test(body)) continue;
    const sel = rawSel.trim().replace(/\s+/g, ' ');
    // (with a line or a shadow around it, white can be seen)
    const picked =
      PICKED.test(sel) &&
      Number(raised[1]) >= 8 &&
      !sel.includes('hover') &&
      !/\bborder(-color)?:|box-shadow/.test(body);
    if (!picked && px(body, 'height') > 12 && px(body, 'width') > 4) continue;
    if (ON_A_PICTURE.test(sel) || KNOB.test(sel) || NOT_A_BAR.test(sel)) continue;
    out.push(sel);
  }
  return out;
}

describe('light themes: small things can be seen', () => {
  it('finds a bar drawn in the raised colour', () => {
    expect(whiteOnWhite('.a .bar { height: 4px; background: var(--elev-a08); }')).toEqual([
      '.a .bar',
    ]);
    expect(whiteOnWhite('.bar { height: 4px; background: var(--line-a08); }')).toEqual([]);
    expect(whiteOnWhite('.card { height: 90px; background: var(--elev-a08); }')).toEqual([]);
    expect(whiteOnWhite(".tab[aria-selected='true'] { background: var(--elev-a10); }")).toEqual([
      ".tab[aria-selected='true']",
    ]);
  });

  it('the big player fades into the page, not into black', () => {
    const view = readCss('src/routes/player/-ui/playback/music-view.module.css');
    const shade = /\.bg::after\s*\{([^}]*)\}/.exec(view)![1];
    expect(shade).toContain('var(--pl-ink-rgb)');
    expect(shade).not.toContain('--black');
    // a skin's words are its own, so its shade is too
    const skins = readCss('src/routes/player/-ui/playback/skins/skins.module.css');
    expect(/\.skinned\s*\{([^}]*)\}/.exec(skins)![1]).toContain('--pl-ink-rgb: var(--sk-ground)');
  });

  it('a film keeps the dark colours, every one its controls use', () => {
    const tokens = read('static/tokens.css').replace(/\/\*[\s\S]*?\*\//g, '');
    const values = (root: RegExp) =>
      new Map(
        [...tokens.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
          .filter(([, sel]) => root.test(sel.trim()))
          .flatMap(([, , body]) => [...body.matchAll(/(--[\w-]+):\s*([^;]+);/g)])
          .map(([, name, value]) => [name, value.trim()]),
      );
    const dark = values(/^:root(,|$)/);
    const light = values(/data-theme="light"/);
    expect(light.size).toBeGreaterThan(300);

    const sheet = readCss('src/routes/player/-ui/playback/playback.module.css');
    const night = /:is\(\.full, \.mini,[^{]*\{([^}]*)\}/.exec(sheet)![1];
    const used = new Set([...sheet.matchAll(/var\((--[\w-]+)/g)].map((m) => m[1]));
    const left = [...used].filter(
      (name) =>
        light.has(name) && light.get(name) !== dark.get(name) && !night.includes(`${name}:`),
    );
    expect(left).toEqual([]);
  });

  it('no title starts in white', () => {
    const found: string[] = [];
    for (const sheet of [...legacySheets(), ...moduleSheets()]) {
      if (sheet.includes('year-story')) continue;
      for (const [, sel, body] of readCss(sheet).matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
        if (!/background-clip:\s*text/.test(body) || !/gradient\([^;]*#fff/i.test(body)) continue;
        // (the app's name has its own light colours; that shelf is dark)
        if (/\.app-name|deezer-editorial/.test(sel)) continue;
        found.push(`${sheet} ${sel.trim()}`);
      }
    }
    expect(found).toEqual([]);
  });

  it('no bar, dot, divider or picked tab is white on white', () => {
    const found: Record<string, string[]> = {};
    for (const sheet of [...legacySheets(), ...moduleSheets()]) {
      // (the year in review is dark in every theme)
      if (sheet.includes('year-story')) continue;
      const bad = whiteOnWhite(readCss(sheet));
      if (bad.length) found[sheet] = bad;
    }
    expect(found).toEqual({});
  });
});
