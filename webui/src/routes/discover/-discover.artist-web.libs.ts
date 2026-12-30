import { webLibsReady } from './-discover.artist-web.controller';

/**
 * what draws the artist web: graphology (the graph), its library (the layout)
 * and sigma (the picture). every page of the app used to fetch all three from
 * another server before anything could start, for one window of discover. ours
 * now, and only when that window opens.
 */
export const WEB_LIBS = [
  '/static/vendor/graph/graphology-0.25.4.min.js',
  '/static/vendor/graph/graphology-library-0.8.0.min.js',
  '/static/vendor/graph/sigma-2.4.0.min.js',
];

let coming: Promise<void> | null = null;

function one(src: string): Promise<void> {
  return new Promise((done, failed) => {
    const el = document.createElement('script');
    el.onload = () => done();
    el.onerror = () => {
      el.remove();
      failed(new Error(src));
    };
    el.src = src;
    document.head.append(el);
  });
}

/** false when they can't be had. whoever asks next tries again */
export async function loadWebLibs(): Promise<boolean> {
  if (webLibsReady()) return true;
  coming ??= WEB_LIBS.reduce((before, src) => before.then(() => one(src)), Promise.resolve());
  try {
    await coming;
  } catch {
    // asked again below
  }
  coming = null;
  return webLibsReady();
}
