import type { Page } from '@playwright/test';

/**
 * Low-contrast text finder: every visible text node's colour against the
 * first solid background behind it (alphas composited on the way up). Text
 * that sits on an image or gradient is reported apart, since its backdrop
 * can't be read from styles. Used to find what a theme left unreadable.
 */
export interface Offender {
  sel: string;
  text: string;
  ratio: number;
  fg: string;
  bg: string;
  onImage: boolean;
  size: number;
}

export async function findLowContrast(page: Page, min = 4.5): Promise<Offender[]> {
  return page.evaluate((min) => {
    const parse = (c: string): number[] | null => {
      const m = c.match(/rgba?\(([^)]+)\)/);
      if (!m) {
        const s = c.match(/color\(srgb ([\d.]+) ([\d.]+) ([\d.]+)(?: \/ ([\d.]+))?\)/);
        if (!s) return null;
        return [+s[1] * 255, +s[2] * 255, +s[3] * 255, s[4] === undefined ? 1 : +s[4]];
      }
      const p = m[1].split(/[\s,/]+/).filter(Boolean).map(Number);
      return [p[0], p[1], p[2], p[3] === undefined ? 1 : p[3]];
    };
    const lum = (c: number[]) => {
      const f = (v: number) => {
        v /= 255;
        return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4;
      };
      return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
    };
    const mix = (top: number[], under: number[]) => {
      const a = top[3];
      return [0, 1, 2].map((i) => top[i] * a + under[i] * (1 - a)).concat(1);
    };
    const sel = (el: Element) => {
      const parts: string[] = [];
      let e: Element | null = el;
      for (let i = 0; e && i < 3; i++, e = e.parentElement) {
        const cls = [...e.classList].slice(0, 2).join('.');
        parts.unshift(e.tagName.toLowerCase() + (e.id ? '#' + e.id : '') + (cls ? '.' + cls : ''));
      }
      return parts.join(' > ');
    };
    const out: Offender[] = [];
    const seen = new Set<string>();
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      const text = (n.textContent ?? '').trim();
      if (!text) continue;
      const el = n.parentElement!;
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2 || r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth)
        continue;
      const cs = getComputedStyle(el);
      if (cs.visibility === 'hidden' || +cs.opacity === 0) continue;
      let fg = parse(cs.color);
      if (!fg || fg[3] === 0) continue;
      // background: composite layers until opaque
      const layers: number[][] = [];
      let onImage = false;
      let opacity = 1;
      for (let e: Element | null = el; e; e = e.parentElement) {
        const s = getComputedStyle(e);
        opacity *= +s.opacity;
        if (s.backgroundImage !== 'none' && !s.backgroundImage.startsWith('url("data:image/svg')) onImage = true;
        const b = parse(s.backgroundColor);
        if (b && b[3] > 0) {
          layers.push(b);
          if (b[3] >= 1) break;
        }
        if (onImage) break;
      }
      let bg = [255, 255, 255, 1];
      if (!onImage || layers.length) {
        const base = layers.length && layers[layers.length - 1][3] >= 1 ? layers.pop()! : getComputedStyle(document.body).backgroundColor && parse(getComputedStyle(document.body).backgroundColor) || [12, 12, 12, 1];
        bg = base[3] >= 1 ? base : [12, 12, 12, 1];
        for (let i = layers.length - 1; i >= 0; i--) bg = mix(layers[i], bg);
      }
      fg = mix([fg[0], fg[1], fg[2], fg[3] * opacity], bg);
      const l1 = lum(fg);
      const l2 = lum(bg);
      const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
      const size = parseFloat(cs.fontSize);
      const need = size >= 24 || (size >= 18.66 && +cs.fontWeight >= 700) ? 3 : min;
      if (ratio >= need) continue;
      const key = sel(el);
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({
        sel: key,
        text: text.slice(0, 40),
        ratio: Math.round(ratio * 100) / 100,
        fg: fg.slice(0, 3).map(Math.round).join(','),
        bg: bg.slice(0, 3).map(Math.round).join(','),
        onImage,
        size,
      });
    }
    return out.sort((a, b) => a.ratio - b.ratio);
  }, min);
}
