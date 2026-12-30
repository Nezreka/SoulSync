/**
 * what's on the map: the dots, the islands they stand on and who's linked to
 * whom. the server has worked all of it out (core/graph), this only puts the
 * answers into one shape, so there's one way to draw all six views.
 */

export type MapView = 'genre' | 'near' | 'new' | 'watchlist' | 'genres' | 'explore';
export type SizeBy = 'known' | 'shelf' | 'links' | 'bridges';

export interface Dot {
  key: string;
  name: string;
  /** their row in the library, null when it has no music of theirs */
  id: number | null;
  x: number;
  y: number;
  size: number;
  island: number;
  genre: string | null;
  /** nobody tagged them, it's the genre of the company they keep */
  guess: boolean;
  /** 'mine' and 'new' on the map of the library, the others on the smaller ones */
  role: 'mine' | 'new' | 'watched' | 'like' | 'center' | 'ring1' | 'ring2';
  watched: boolean;
  /** their place among everybody who's listened to, 0 is the best known, -1 is unknown */
  known: number;
  releases: number;
  /** undefined: not asked yet. null: there is none */
  pic: string | null | undefined;
  ids: Record<string, string>;
  tags: string[];
  /** who of yours leads to them: places in `dots` */
  by: number[];
}

export interface Island {
  x: number;
  y: number;
  r: number;
  hue: number;
  n: number;
  genre: string | null;
  /** half of them play something else */
  also?: string;
  /** the best known on it: places in `dots` */
  top: number[];
}

export interface Links {
  a: number[];
  b: number[];
  w: number[];
}

export interface Scene {
  view: MapView;
  dots: Dot[];
  islands: Island[];
  /** the island of those who fit nowhere, -1 when there's none */
  loose: number;
  links: Links;
  /** the genre or the artist it's about */
  name: string | null;
  /** everybody there is, when not all of them are shown */
  total: number;
}

// ── what the server says ────────────────────────────────────────────────────

interface Laid {
  group: number[];
  x: number[];
  y: number[];
  islands: Island[];
  loose: number;
}

export interface LibraryAnswer {
  state: 'ready';
  built: number;
  genres: string[];
  artists: {
    id: number[];
    name: string[];
    genre: number[];
    guess: number[];
    size: number[];
    releases: number[];
    known: number[];
  };
  near: Laid;
  genre: Laid;
  links: Links;
}

export interface NewArtist {
  key: string;
  name: string;
  x: number;
  y: number;
  island: number;
  genre: string | null;
  tags: string[];
  ids: Record<string, string>;
  by: number[];
  known: number;
  pic: string | null;
  watched: boolean;
}

export interface MissingAnswer {
  state: 'ready';
  built: number;
  size: number;
  islands: { x: number; y: number; r: number }[];
  artists: NewArtist[];
}

export interface SceneAnswer {
  state: 'ready';
  genres: string[];
  artists: {
    key: string;
    name: string;
    x: number;
    y: number;
    size: number;
    group: number;
    genre: number;
    role: Dot['role'];
    id: number | null;
    watched: boolean;
    known: number;
    pic: string | null;
    ids: Record<string, string>;
    tags: string[];
  }[];
  islands: Island[];
  loose: number;
  links: Links;
  name?: string;
  total?: number;
}

/** folded the way the server folds a name, near enough to find somebody again */
export const nameKey = (name: string): string =>
  name.normalize('NFKD').replaceAll(/\p{M}/gu, '').toLowerCase().replaceAll(/\s+/g, ' ').trim();

/** what stands in for a picture */
export const initial = (name: string): string => Array.from(name)[0]?.toUpperCase() ?? '?';

/** your library: by genre, or by who sounds like whom */
export function libraryScene(found: LibraryAnswer, view: 'genre' | 'near'): Scene {
  const { artists: a } = found;
  const laid = found[view];
  return {
    view,
    dots: a.id.map((id, i) => ({
      key: `lib:${id}`,
      name: a.name[i],
      id,
      x: laid.x[i],
      y: laid.y[i],
      size: a.size[i],
      island: laid.group[i],
      genre: a.genre[i] < 0 ? null : found.genres[a.genre[i]],
      guess: a.guess[i] === 1,
      role: 'mine',
      watched: false,
      known: a.known[i],
      releases: a.releases[i],
      pic: undefined,
      ids: {},
      tags: [],
      by: [],
    })),
    islands: laid.islands,
    loose: laid.loose,
    links: found.links,
    name: null,
    total: a.id.length,
  };
}

/** your library with who's missing from it standing around the islands */
export function missingScene(found: LibraryAnswer, missing: MissingAnswer): Scene {
  const mine = libraryScene(found, 'near');
  for (const dot of mine.dots) {
    const from = found.near.islands[dot.island];
    const to = missing.islands[dot.island];
    if (!from || !to) continue;
    dot.x += to.x - from.x;
    dot.y += to.y - from.y;
  }
  const links: Links = { a: [], b: [], w: [] };
  missing.artists.forEach((one, i) => {
    for (const by of one.by) {
      links.a.push(by);
      links.b.push(mine.dots.length + i);
      links.w.push(8);
    }
  });
  return {
    ...mine,
    view: 'new',
    dots: [
      ...mine.dots,
      ...missing.artists.map(
        (one): Dot => ({
          ...one,
          id: null,
          size: missing.size,
          guess: false,
          role: 'new',
          releases: 0,
          pic: one.pic ?? undefined,
        }),
      ),
    ],
    islands: mine.islands.map((island, g) => ({ ...island, ...missing.islands[g] })),
    links,
    total: missing.artists.length,
  };
}

/** the watchlist, a genre, or outward from one artist */
export function smallScene(found: SceneAnswer, view: 'watchlist' | 'genres' | 'explore'): Scene {
  return {
    view,
    dots: found.artists.map((one) => ({
      key: one.id === null ? one.key : `lib:${one.id}`,
      name: one.name,
      id: one.id,
      x: one.x,
      y: one.y,
      size: one.size,
      island: one.group,
      genre: one.genre < 0 ? null : found.genres[one.genre],
      guess: false,
      role: one.role,
      watched: one.watched,
      known: one.known,
      releases: 0,
      pic: one.pic ?? undefined,
      ids: one.ids,
      tags: one.tags,
      by: [],
    })),
    islands: found.islands,
    loose: found.loose,
    links: found.links,
    name: found.name ?? null,
    total: found.total ?? found.artists.length,
  };
}

// ── who's linked to whom ────────────────────────────────────────────────────

export interface Near {
  to: number;
  w: number;
}

const nearOf = new WeakMap<Links, Near[][]>();

/** everybody's neighbours, the closest first. worked out once for each scene */
export function neighbours(scene: Scene): Near[][] {
  const had = nearOf.get(scene.links);
  if (had) return had;
  const near: Near[][] = scene.dots.map(() => []);
  const { a, b, w } = scene.links;
  for (let i = 0; i < a.length; i++) {
    near[a[i]].push({ to: b[i], w: w[i] });
    near[b[i]].push({ to: a[i], w: w[i] });
  }
  for (const some of near) some.sort((p, q) => q.w - p.w || p.to - q.to);
  nearOf.set(scene.links, near);
  return near;
}

/**
 * the way from one artist to another through people who sound alike. close
 * neighbours are short steps, so it goes through who really connects the two
 */
export function pathBetween(scene: Scene, from: number, to: number): number[] | null {
  if (from === to) return [from];
  const near = neighbours(scene);
  const far = new Float64Array(scene.dots.length).fill(Infinity);
  const back = new Int32Array(scene.dots.length).fill(-1);
  const heap: [number, number][] = [[0, from]];
  far[from] = 0;
  while (heap.length) {
    const [cost, at] = takeLeast(heap);
    if (at === to) break;
    if (cost > far[at]) continue;
    for (const { to: next, w } of near[at]) {
      // a step costs something whoever it goes to, or the path wanders
      const there = cost + 1 + 6 / (w + 2);
      if (there < far[next]) {
        far[next] = there;
        back[next] = at;
        add(heap, [there, next]);
      }
    }
  }
  if (back[to] < 0) return null;
  const path = [to];
  while (path[0] !== from) path.unshift(back[path[0]]);
  return path;
}

function add(heap: [number, number][], one: [number, number]) {
  heap.push(one);
  let i = heap.length - 1;
  while (i) {
    const up = (i - 1) >> 1;
    if (heap[up][0] <= heap[i][0]) break;
    [heap[up], heap[i]] = [heap[i], heap[up]];
    i = up;
  }
}

function takeLeast(heap: [number, number][]): [number, number] {
  const least = heap[0];
  const last = heap.pop()!;
  if (heap.length) {
    heap[0] = last;
    for (let i = 0; ; ) {
      const l = i * 2 + 1;
      let best = i;
      if (l < heap.length && heap[l][0] < heap[best][0]) best = l;
      if (l + 1 < heap.length && heap[l + 1][0] < heap[best][0]) best = l + 1;
      if (best === i) break;
      [heap[best], heap[i]] = [heap[i], heap[best]];
      i = best;
    }
  }
  return least;
}

// ── how big somebody is drawn ───────────────────────────────────────────────

/**
 * sizes by something else than how known they are. whoever has the most gets
 * the size of the biggest dot there is, and nobody outgrows the room they
 * were given by more than a little
 */
export function sizesBy(scene: Scene, by: SizeBy): number[] {
  const own = scene.dots.map((d) => d.size);
  if (by === 'known') return own;
  const value = by === 'shelf' ? scene.dots.map((d) => d.releases) : linkValues(scene, by);
  const order = [...value].sort((p, q) => q - p);
  const most = Math.max(1, order[Math.min(4, Math.floor(order.length / 100))] ?? 1);
  const room = [...own].sort((p, q) => q - p);
  const biggest = room[Math.min(12, Math.floor(room.length / 100))] ?? 1;
  return value.map((v, i) =>
    scene.dots[i].role === 'new' ? own[i] : 0.24 + (biggest - 0.24) * Math.min(1, v / most) ** 0.7,
  );
}

function linkValues(scene: Scene, by: 'links' | 'bridges'): number[] {
  const near = neighbours(scene);
  return near.map((some, i) => {
    if (by === 'links') return some.length;
    // who ties islands together: links to other islands, the more islands the better
    const others = new Map<number, number>();
    for (const { to, w } of some) {
      const g = scene.dots[to].island;
      if (g !== scene.dots[i].island) others.set(g, (others.get(g) ?? 0) + w);
    }
    let sum = 0;
    for (const w of others.values()) sum += Math.sqrt(w);
    return sum;
  });
}

// ── finding somebody ────────────────────────────────────────────────────────

/** who's meant: the names that start like that, then the ones that have it, best known first */
export function findDots(scene: Scene, query: string, most = 8): number[] {
  const wanted = nameKey(query);
  if (!wanted) return [];
  const found: [number, number, number][] = [];
  scene.dots.forEach((dot, i) => {
    const name = nameKey(dot.name);
    const at = name.indexOf(wanted);
    if (at < 0) return;
    const rank = name === wanted ? 0 : at === 0 ? 1 : name[at - 1] === ' ' ? 2 : 3;
    found.push([rank, -dot.size, i]);
  });
  return found
    .sort((p, q) => p[0] - q[0] || p[1] - q[1] || p[2] - q[2])
    .slice(0, most)
    .map((f) => f[2]);
}

/** everybody on an island, the best known first */
export function onIsland(scene: Scene, island: number, most = 40): number[] {
  const out: number[] = [];
  scene.dots.forEach((dot, i) => {
    if (dot.island === island && dot.role !== 'new') out.push(i);
  });
  return out.sort((p, q) => scene.dots[q].size - scene.dots[p].size || p - q).slice(0, most);
}

/** the colour of an island: neighbours in number are far apart in colour */
export const hueOf = (hue: number): number => (hue * 137.508 + 238) % 360;
