import { http, HttpResponse, type JsonBodyType, type RequestHandler } from 'msw';

/**
 * Extra api data the theme shots need on top of tests/visual/fixtures.ts.
 * Everything is fixed: dates sit around 2025-01-10..13 (the clock is frozen at
 * 2025-01-13T10:00Z) and image fields are null so the harness fills them with
 * generated art.
 */

const json = (body: JsonBodyType) => () => HttpResponse.json(body);
/** 2025-01-13T10:00Z in unix seconds, minus a number of minutes */
const NOW_S = 1736762400;
const ago = (minutes: number) => NOW_S - minutes * 60;
const iso = (minutes: number) => new Date((NOW_S - minutes * 60) * 1000).toISOString();

// ── settings > devices ────────────────────────────────────────────────

const ADDRESSES = [
  { kind: 'local', url: 'http://192.168.1.20:8008' },
  { kind: 'remote', url: 'https://soulsync.tail4c2e1.ts.net' },
];

const CONNECT = {
  state: 'connected',
  ready: true,
  words: 'Phones can pair at home and away.',
  error: null,
  listening: true,
  listener_error: null,
  tls_port: 8443,
  home_ready: true,
  certificate: 'public',
  public_wait_until: null,
  browser_ready: true,
  targets: [
    { ip: '192.168.1.20', port: 8443, home: true },
    { ip: '100.84.12.7', port: 8443, home: false },
  ],
  upnp: {
    enabled: false,
    active: false,
    method: null,
    external_ip: null,
    external_port: null,
    internal_port: 8443,
  },
};

const IDENTITY = {
  lookup_id: 'ss-7f3a-91c2',
  fingerprint: 'B4:1E:7A:C9:03:5D:8F:22:6B:E1:94:0C:AD:37:F8:51',
  public_key: 'MCowBQYDK2VwAyEAq3m9Zt8xkV2pL0rN7cYwH4sJbEoU1fGiTaD6eRyQh5w=',
};

const devices = [
  http.get('*/api/devices/identity', json({ success: true, ...IDENTITY })),
  http.get(
    '*/api/devices/link',
    json({
      success: true,
      available: true,
      allowed: true,
      words: null,
      fingerprint: IDENTITY.fingerprint,
      own_devices: false,
    }),
  ),
  http.get('*/api/devices/server', () =>
    HttpResponse.json({
      success: true,
      ...IDENTITY,
      addresses: ADDRESSES,
      remote_url: 'https://soulsync.tail4c2e1.ts.net',
      custom_urls: [],
      warnings: [],
      probe: null,
      guidance: [],
      upnp: CONNECT.upnp,
      connect: CONNECT,
    }),
  ),
  http.get('*/api/devices/codes', () =>
    HttpResponse.json({
      success: true,
      codes: [
        {
          id: 31,
          note: "Sam's Pixel",
          created_at: iso(3),
          expires_at: ago(-7),
          seconds_left: 420,
          wrong_tries: 0,
        },
      ],
    }),
  ),
  http.get('*/api/devices/music-apps', () =>
    HttpResponse.json({
      success: true,
      profiles: [
        { id: 1, name: 'Admin' },
        { id: 2, name: 'Sam' },
      ],
      addresses: [{ kind: 'local', url: 'http://192.168.1.20:8008/rest' }],
      bridge: [
        { id: 'plex', name: 'Plex', on: true, active: true },
        { id: 'jellyfin', name: 'Jellyfin', on: false, active: false },
        { id: 'navidrome', name: 'Navidrome', on: false, active: false },
      ],
      transcode_format: 'opus',
      transcode_slots: 2,
      slots_range: [1, 8],
      formats: ['opus', 'mp3', 'aac', 'original'],
      ffmpeg: true,
      on_the_fly_enabled: true,
      on_the_fly_ttl_days: 14,
      on_the_fly_promote_wishlist: false,
      show_daily_mixes: true,
    }),
  ),
  http.get('*/api/devices/remote-access', () =>
    HttpResponse.json({
      success: true,
      verdict: {
        state: 'via',
        title: 'Reachable through Tailscale',
        words: 'Your phones and the TV app reach this server from anywhere on your tailnet.',
        reasons: [
          {
            id: 'cgnat',
            words:
              'Your internet provider shares one public address (CGNAT), so the router cannot open a port.',
          },
        ],
        via: ['tailscale'],
      },
      router: { ip: '192.168.1.1', method: null, kind: 'home' },
      public_ip: '100.64.18.203',
      upnp: { enabled: false, active: false, internal_port: 8443 },
      tailscale: {
        state: 'running',
        ips: ['100.84.12.7', 'fd7a:115c:a1e0::4b01:c07'],
        dns_name: 'soulsync.tail4c2e1.ts.net',
        source: 'cli',
        cli: true,
        peers: [
          { name: 'pixel-8', os: 'android', online: true, handheld: true },
          { name: 'ipad-air', os: 'iOS', online: false, handheld: true },
          { name: 'living-room-shield', os: 'android', online: true, handheld: false },
        ],
        peer_count: 3,
        urls: ['https://soulsync.tail4c2e1.ts.net', 'http://100.84.12.7:8008'],
      },
      tunnel: { url: '', check: null },
      require_login: true,
      env: { docker: true, os: 'linux' },
      web_port: 8008,
      tls_port: 8443,
      probe: null,
    }),
  ),
  http.get('*/api/devices/reachability', json({ success: true, probe: null })),
  http.get('*/api/devices', () =>
    HttpResponse.json({
      success: true,
      devices: [
        {
          id: 12,
          name: 'Pixel 8',
          platform: 'android',
          app: 'SoulSync for Android 0.5.0',
          kind: 'phone',
          profile_id: 1,
          profile_name: 'Admin',
          created_at: '2024-11-02T18:22:00Z',
          last_seen_at: iso(4),
          last_ip: '192.168.1.44',
          state: 'live',
          pick_seconds_left: null,
        },
        {
          id: 14,
          name: 'Living room Shield',
          platform: 'androidtv',
          app: 'SoulSync TV 0.5.0',
          kind: 'tv',
          profile_id: null,
          profile_name: null,
          created_at: '2024-12-20T20:05:00Z',
          last_seen_at: iso(38),
          last_ip: '192.168.1.23',
          state: 'live',
          pick_seconds_left: null,
        },
        {
          id: 15,
          name: "Sam's iPad",
          platform: 'ios',
          app: 'Amperfy 1.4',
          kind: 'tablet',
          profile_id: 2,
          profile_name: 'Sam',
          created_at: '2025-01-04T09:41:00Z',
          last_seen_at: iso(60 * 26),
          last_ip: '100.91.4.18',
          state: 'live',
          pick_seconds_left: null,
        },
        {
          id: 9,
          name: 'Galaxy Tab A',
          platform: 'android',
          app: 'SoulSync for Android 0.4.2',
          kind: 'tablet',
          profile_id: 2,
          profile_name: 'Sam',
          created_at: '2024-08-14T16:10:00Z',
          last_seen_at: '2024-10-01T12:00:00Z',
          last_ip: '192.168.1.51',
          state: 'expired',
          pick_seconds_left: null,
        },
      ],
    }),
  ),
];

// ── the player ───────────────────────────────────────────────────────

const GENRES: Record<string, string> = {
  '1': 'Science Fiction',
  '2': 'Action',
  '3': 'Drama',
  '4': 'Thriller',
  '5': 'Adventure',
  '6': 'Comedy',
  '7': 'Animation',
  '8': 'Mystery',
  '9': 'Crime',
  '10': 'Fantasy',
};

// [id, title, year, minutes, rating, content rating, genre ids, added (days ago), studio, tmdb]
const MOVIES: [number, string, number, number, number, string, number[], number, string, number][] =
  [
    [101, 'Dune: Part Two', 2024, 166, 8.2, 'PG-13', [1, 5], 1, 'Legendary', 693134],
    [102, 'Arrival', 2016, 116, 7.9, 'PG-13', [1, 3, 8], 2, 'Paramount', 329865],
    [103, 'Blade Runner 2049', 2017, 164, 8.0, 'R', [1, 3], 2, 'Alcon', 335984],
    [104, 'Past Lives', 2023, 106, 7.8, 'PG-13', [3], 3, 'A24', 666277],
    [105, 'Everything Everywhere All at Once', 2022, 139, 7.8, 'R', [2, 6, 1], 4, 'A24', 545611],
    [106, 'Spirited Away', 2001, 125, 8.5, 'PG', [7, 10], 5, 'Studio Ghibli', 129],
    [107, 'Knives Out', 2019, 130, 7.8, 'PG-13', [6, 9, 8], 6, 'Lionsgate', 546554],
    [108, 'Mad Max: Fury Road', 2015, 120, 7.6, 'R', [2, 5, 1], 7, 'Warner Bros.', 76341],
    [109, 'Parasite', 2019, 132, 8.5, 'R', [3, 4, 6], 8, 'CJ Entertainment', 496243],
    [110, 'Interstellar', 2014, 169, 8.4, 'PG-13', [1, 3, 5], 9, 'Paramount', 157336],
    [111, 'The Grand Budapest Hotel', 2014, 99, 8.0, 'R', [6, 3], 10, 'Fox Searchlight', 120467],
    [112, 'Oppenheimer', 2023, 180, 8.1, 'R', [3], 11, 'Universal', 872585],
    [113, 'Prisoners', 2013, 153, 8.1, 'R', [9, 3, 4], 12, 'Alcon', 146233],
    [114, 'Ex Machina', 2015, 108, 7.6, 'R', [1, 3, 4], 13, 'A24', 264660],
  ];

// [id, title, year, network, rating, genre ids, added (days ago), episodes]
const SHOWS: [number, string, number, string, number, number[], number, number][] = [
  [201, 'Severance', 2022, 'Apple TV+', 8.4, [1, 3, 8], 0, 19],
  [202, 'The Bear', 2022, 'FX', 8.3, [6, 3], 1, 28],
  [203, 'Shogun', 2024, 'FX', 8.6, [3, 5], 3, 10],
  [204, 'Andor', 2022, 'Disney+', 8.4, [1, 5, 3], 4, 12],
  [205, 'Arcane', 2021, 'Netflix', 8.7, [7, 10, 2], 6, 18],
  [206, 'Slow Horses', 2022, 'Apple TV+', 8.1, [4, 3], 8, 24],
  [207, 'Dark', 2017, 'Netflix', 8.4, [1, 8, 3], 10, 26],
  [208, 'Fargo', 2014, 'FX', 8.3, [9, 3], 12, 51],
];

const daysAgo = (days: number) => new Date((NOW_S - days * 86400 - 3600 * 5) * 1000).toISOString();

const videoCatalog = {
  fields: {
    movie: [
      'id',
      'title',
      'year',
      'runtime_seconds',
      'content_rating',
      'rating',
      'genre_ids',
      'added_at',
      'has_poster',
      'has_backdrop',
      'studio',
      'tmdb_id',
      'library_id',
    ],
    show: [
      'id',
      'title',
      'year',
      'network',
      'content_rating',
      'rating',
      'genre_ids',
      'added_at',
      'has_poster',
      'has_backdrop',
      'episode_count',
      'episodes',
      'tmdb_id',
      'library_id',
    ],
  },
  genres: GENRES,
  movies: MOVIES.map(([id, title, year, mins, rating, cr, genres, days, studio, tmdb]) => [
    id,
    title,
    year,
    mins * 60,
    cr,
    rating,
    genres,
    daysAgo(days),
    1,
    1,
    studio,
    tmdb,
    1,
  ]),
  shows: SHOWS.map(([id, title, year, network, rating, genres, days, eps]) => [
    id,
    title,
    year,
    network,
    'TV-MA',
    rating,
    genres,
    daysAgo(days),
    1,
    1,
    eps,
    [
      [id * 100 + 1, 1, 1, 3300, 'Pilot'],
      [id * 100 + 2, 1, 2, 3100, 'Second'],
    ],
    null,
    2,
  ]),
  recent_episodes: [
    [201, 'Severance', 2, 1, 'Hello, Ms. Cobel'],
    [202, 'The Bear', 3, 10, 'Forever'],
    [203, 'Shogun', 1, 10, 'A Dream of a Dream'],
    [206, 'Slow Horses', 4, 6, 'Hello Goodbye'],
    [204, 'Andor', 1, 12, 'Rix Road'],
    [205, 'Arcane', 2, 9, 'The Dirt Under Your Nails'],
    [207, 'Dark', 3, 8, 'The Paradise'],
  ].map(([show_id, show_title, season, ep, title], i) => ({
    id: 5000 + i,
    show_id,
    show_title,
    season_number: season,
    episode_number: ep,
    title,
    has_still: true,
    added_at: daysAgo(i * 0.4),
    runtime_seconds: 3000,
    season_id: null,
    has_season_poster: false,
  })),
  youtube: [],
  kinds: { movies: true, shows: true, youtube: false },
  libraries: [
    { id: 1, kind: 'movie', name: 'Movies', own_page: false, main: true, in_guide: true },
    { id: 2, kind: 'show', name: 'TV Shows', own_page: false, main: true, in_guide: true },
  ],
  watched: { movie: ['106', '110'], episode: [], youtube: [] },
};

// [album id, title, artist, year, artist id]
const ALBUMS: [number, string, string, number, number][] = [
  [7, 'Immunity', 'Jon Hopkins', 2013, 6],
  [11, 'Sixteen Oceans', 'Four Tet', 2020, 5],
  [12, 'Suddenly', 'Caribou', 2020, 4],
  [13, 'Untrue', 'Burial', 2007, 3],
  [14, 'Music Has the Right to Children', 'Boards of Canada', 1998, 2],
  [15, 'Selected Ambient Works 85-92', 'Aphex Twin', 1992, 1],
  [16, 'Mezzanine', 'Massive Attack', 1998, 7],
  [17, 'Dummy', 'Portishead', 1994, 8],
  [18, 'Kid A', 'Radiohead', 2000, 9],
  [19, 'Melody AM', 'Röyksopp', 2001, 10],
  [20, 'Singularity', 'Jon Hopkins', 2018, 6],
  [21, 'Our Love', 'Caribou', 2014, 4],
];

const recentAlbums = {
  success: true,
  albums: ALBUMS.map(([id, title, artist_name, year, artist_id], i) => ({
    id,
    title,
    album_type: 'album',
    year,
    image_url: null,
    added_at: daysAgo(i * 0.7),
    artist_id,
    artist_name,
    track_count: 10,
    tracks_present: 10,
  })),
};

const progress = (
  item_type: string,
  item_id: string,
  pos: number,
  dur: number,
  minutesAgo: number,
  meta: Record<string, unknown>,
) => ({
  item_type,
  item_id,
  position_seconds: pos,
  duration_seconds: dur,
  finished: false,
  meta,
  updated_at: iso(minutesAgo),
});

const continueItems = {
  items: [
    progress('movie', '103', 4200, 9840, 30, {
      title: 'Blade Runner 2049',
      subtitle: '2017 · 1h 10m left',
      backdrop: null,
      href: '/player/movies/103',
    }),
    progress('episode', '20102', 1500, 3100, 60 * 14, {
      title: 'Severance',
      subtitle: 'S1 E2 · Half Loop',
      artwork: null,
      href: '/player/tv/201',
    }),
    progress('movie', '104', 2900, 6360, 60 * 30, {
      title: 'Past Lives',
      subtitle: '2023',
      backdrop: null,
      href: '/player/movies/104',
    }),
    progress('episode', '20301', 900, 3500, 60 * 50, {
      title: 'Shogun',
      subtitle: 'S1 E1 · Anjin',
      artwork: null,
      href: '/player/tv/203',
    }),
    progress('audiobook', 'B0CX1', 14400, 52000, 90, {
      title: 'Project Hail Mary',
      subtitle: 'Andy Weir · Chapter 14',
      artwork: null,
      href: '/player/audiobooks',
    }),
    progress('podcast_episode', 'pod-77', 1300, 4100, 60 * 5, {
      title: 'Song Exploder',
      subtitle: 'Jon Hopkins · Emerald Rush',
      artwork: null,
      href: '/player/podcasts',
    }),
    progress('track', '7001', 120, 548, 60 * 8, {
      title: 'Open Eye Signal',
      subtitle: 'Jon Hopkins · Immunity',
      artwork: null,
      href: '/player/music/album/7',
    }),
  ],
};

const HOME_ROWS = [
  'continue',
  'recent-movies',
  'new-episodes',
  'recent-music',
  'recent-shows',
  'genre-picks',
  'top-movies',
];

const watchlist = {
  items: [
    {
      item_type: 'movie',
      item_id: '108',
      meta: { title: 'Mad Max: Fury Road', artwork: null },
      added_at: ago(600),
    },
    {
      item_type: 'show',
      item_id: '207',
      meta: { title: 'Dark', artwork: null },
      added_at: ago(900),
    },
    {
      item_type: 'movie',
      item_id: '112',
      meta: { title: 'Oppenheimer', artwork: null },
      added_at: ago(1500),
    },
  ],
};

const PLAYER_SETTINGS = {
  share_activity: true,
  autoplay_next: true,
  still_watching_after: 3,
  skip_intro: 'ask',
  skip_credits: 'ask',
  skip_recap: 'ask',
  next_at_credits: true,
  audio_language: 'en',
  subtitle_language: 'en',
  subtitles: 'auto',
  ask_resume: true,
  show_movie_ratings: true,
  show_tv_episode_count: true,
  show_year_on_cards: true,
  show_episode_badges: true,
  accent_color: 'emerald',
  commercials_enabled: false,
  commercials_era: 'mix',
  commercials_mode: 'short',
  sidebar_order: [],
  sidebar_hidden: [],
  loudness_mode: 'smart',
  loudness_target: -14,
  loudness_preamp: 0,
  loudness_prevent_clipping: true,
  video_loudness: false,
};

const playerShell = [
  http.get('*/api/player/settings', () =>
    HttpResponse.json({
      settings: PLAYER_SETTINGS,
      about: {},
      languages: [
        { code: 'en', name: 'English' },
        { code: 'de', name: 'German' },
        { code: 'ja', name: 'Japanese' },
      ],
      server: { name: 'SoulSync', sidebar_order: [], sidebar_hidden: [] },
    }),
  ),
  http.get('*/api/player/social', () =>
    HttpResponse.json({
      reactions: [],
      quick: ['❤️', '😂', '😮', '🔥'],
      attribution: '',
      enabled: true,
      capped: false,
      prefs: { see: 'everyone', tell_sender: true, rate_prompt: false },
      unseen: 0,
    }),
  ),
  http.get('*/api/player/notifications', json({ notifications: [], unread: 0, latest_id: 0 })),
  http.get('*/api/player/guide/reminders', json({ reminders: [] })),
  http.get('*/api/player/guide/premieres', json({ premieres: [] })),
  http.get(
    '*/api/games/player/catalog',
    json({ ready: true, games: [], systems: [], continue_playing: [], live_sessions: [] }),
  ),
  http.get('*/api/player/offline/settings', () =>
    HttpResponse.json({
      success: true,
      settings: {},
      is_admin: true,
      allow_downloads: true,
      can_convert: true,
      cache_used_bytes: 0,
    }),
  ),
  http.get('*/api/player/ratings/:kind/:id', () =>
    HttpResponse.json({
      rating: null,
      server: { average: 4.5, count: 3, distribution: { '4': 1, '4.5': 1, '5': 1 } },
      reviews: 0,
      can: { rate: true, review: true, words: true, moderate: true },
    }),
  ),
  http.get('*/api/player/reviews/:kind/:id', () =>
    HttpResponse.json({
      mine: null,
      reviews: [],
      total: 0,
      rating: null,
      server: { average: 4.5, count: 3, distribution: {} },
      can: { rate: true, review: true, words: true, moderate: true },
      sort: 'newest',
    }),
  ),
  http.get('*/api/player/notes/:kind/:id', json({ notes: [] })),
  http.get('*/api/player/social/moments/:kind/:id', () =>
    HttpResponse.json({
      see: 'everyone',
      reactions: [],
      heat: [],
      peaks: [],
      activity: { people: 0, reactions: 0, top: [] },
      line: '',
    }),
  ),
  http.get('*/api/player/playlists', json({ yours: [], mirrored: [] })),
  http.get(
    '*/api/video/requests/options',
    json({ modes: { movie: 'download', show: 'download', youtube: 'download' } }),
  ),
  http.get('*/api/player/presence', json({ sessions: [], sharing: false })),
  http.delete('*/api/player/presence', json({ success: true })),
  http.get('*/api/player/video-catalog', json(videoCatalog)),
  http.get('*/api/player/libraries', json({ libraries: videoCatalog.libraries })),
  http.get('*/api/player/continue', json(continueItems)),
  http.get('*/api/player/watchlist', json(watchlist)),
  http.get('*/api/library/v2/recent-albums', json(recentAlbums)),
  http.get('*/api/library/v2/enabled', json({ success: true, enabled: true, can_write: true })),
  http.get('*/api/player/home-layout', () =>
    HttpResponse.json({
      layout: {
        version: 1,
        billboard: true,
        rows: HOME_ROWS.map((id) => ({ id, style: 'standard', on: true })),
      },
      scope: 'all',
    }),
  ),
];

// ── a player album ───────────────────────────────────────────────────

const IMMUNITY = [
  ['We Disappear', 274],
  ['Open Eye Signal', 548],
  ['Breathe This Air', 341],
  ['Collider', 572],
  ['Abandon Window', 304],
  ['Form by Firelight', 404],
  ['Sun Harmonics', 744],
  ['Immunity', 567],
  ['Breathe This Air (Reprise)', 198],
  ['Light Through the Veins', 486],
] as const;

const album = {
  success: true,
  album: {
    id: 7,
    tracklist_sync: { status: 'done' },
    title: 'Immunity',
    album_type: 'album',
    year: 2013,
    release_date: '2013-06-03',
    image_url: null,
    genres: ['Electronic', 'Ambient', 'Techno'],
    label: 'Domino',
    primary_artist: { id: 6, name: 'Jon Hopkins' },
    track_count: IMMUNITY.length,
    tracks_present: IMMUNITY.length - 1,
    tracks: IMMUNITY.map(([title, secs], i) => ({
      id: i === 8 ? null : 7000 + i,
      title,
      track_number: i + 1,
      disc_number: 1,
      duration: secs * 1000,
      explicit: false,
      is_missing: i === 8,
      file_status: i === 8 ? 'missing' : 'active',
      file_count: i === 8 ? 0 : 1,
      artists: [{ id: 6, name: 'Jon Hopkins' }],
      file:
        i === 8
          ? null
          : {
              file_id: 9000 + i,
              format: 'FLAC',
              bitrate: 1010,
              sample_rate: 44100,
              bit_depth: 16,
              quality_tier: 'lossless',
            },
    })),
  },
};

// ── a title you don't own ────────────────────────────────────────────

const matrix = {
  kind: 'movie',
  id: 603,
  title: 'The Matrix',
  year: 1999,
  tagline: 'Welcome to the Real World.',
  overview:
    'Set in the 22nd century, The Matrix tells the story of a computer hacker who joins a group of underground insurgents fighting the vast and powerful computers who now rule the earth.',
  content_rating: 'R',
  rating: 8.2,
  imdb_rating: 8.7,
  rt_rating: 83,
  metacritic: 73,
  awards: 'Won 4 Oscars. 42 wins & 52 nominations total',
  status: 'Released',
  genres: ['Action', 'Science Fiction'],
  runtime_minutes: 136,
  release_date: '1999-03-31',
  studio: 'Warner Bros. Pictures',
  imdb_id: 'tt0133093',
  poster_url: null,
  backdrop_url: null,
  trailer: { key: 'vKQi3bBA1y8', name: 'The Matrix (1999) Official Trailer' },
  cast: [
    ['Keanu Reeves', 'Neo', 6384],
    ['Laurence Fishburne', 'Morpheus', 2975],
    ['Carrie-Anne Moss', 'Trinity', 530],
    ['Hugo Weaving', 'Agent Smith', 1331],
    ['Joe Pantoliano', 'Cypher', 532],
    ['Gloria Foster', 'Oracle', 9364],
    ['Marcus Chong', 'Tank', 9372],
    ['Julian Arahanga', 'Apoc', 7244],
  ].map(([name, character, tmdb_id]) => ({ name, character, tmdb_id, photo: null })),
  crew: [
    { name: 'Lana Wachowski', job: 'Director', tmdb_id: 9340, photo: null },
    { name: 'Lilly Wachowski', job: 'Director', tmdb_id: 9339, photo: null },
    { name: 'Bill Pope', job: 'Director of Photography', tmdb_id: 10011, photo: null },
  ],
  recommendations: [
    ['The Matrix Reloaded', 604, 2003],
    ['Inception', 27205, 2010],
    ['Blade Runner 2049', 335984, 2017],
    ['Ghost in the Shell', 9323, 1995],
    ['Equilibrium', 7299, 2002],
    ['Dark City', 2666, 1998],
    ['Minority Report', 180, 2002],
    ['Ex Machina', 264660, 2015],
  ].map(([title, tmdb_id, year]) => ({ title, tmdb_id, kind: 'movie', year, poster: null })),
};

const videoTitle = [http.get('*/api/video/tmdb/movie/603', json(matrix))];

// ── active downloads ─────────────────────────────────────────────────

const dl = (
  i: number,
  status: string,
  title: string,
  artist: string,
  album: string,
  extra: Record<string, unknown> = {},
) => ({
  task_id: `task-${i}`,
  title,
  artist,
  album,
  artwork: null,
  artist_image: null,
  status,
  progress: 0,
  error: null,
  verification_status: null,
  batch_id: i < 6 ? 'batch-a' : 'batch-b',
  batch_name: i < 6 ? 'Caribou: Honey' : 'Release Radar',
  batch_source: i < 6 ? 'artist' : 'playlist',
  playlist_id: i < 6 ? 'album-honey' : 'release-radar',
  track_index: i,
  batch_total: i < 6 ? 6 : 4,
  batch_position: i < 6 ? i + 1 : i - 5,
  timestamp: ago(20 - i),
  priority: 0,
  quality: '',
  is_persistent_history: false,
  download_source: 'Soulseek',
  ...extra,
});

const downloads = [
  http.get('*/api/downloads/all', () =>
    HttpResponse.json({
      success: true,
      total: 10,
      downloads: [
        dl(0, 'downloading', 'Honey', 'Caribou', 'Honey', {
          progress: 64,
          quality: 'FLAC',
          live_detail: {
            source: 'Soulseek',
            username: 'vinylhoarder',
            filename: '01 - Honey.flac',
            speed: 2_400_000,
            size: 31_000_000,
            bytes: 19_840_000,
            picked: { quality: 'flac', bitrate: 1011, confidence: 0.97 },
          },
        }),
        dl(1, 'downloading', 'Come Find Me', 'Caribou', 'Honey', {
          progress: 23,
          quality: 'FLAC',
          live_detail: {
            source: 'Soulseek',
            username: 'deepcuts_92',
            speed: 1_100_000,
            size: 28_000_000,
            bytes: 6_440_000,
          },
        }),
        dl(2, 'searching', 'Volume', 'Caribou', 'Honey', {
          download_source: '',
          live_detail: {
            query: 'Caribou Volume',
            query_index: 1,
            query_count: 3,
            responses: 14,
            results: 9,
          },
        }),
        dl(3, 'queued', 'Over Now', 'Caribou', 'Honey', { download_source: '' }),
        dl(4, 'completed', 'Broke My Heart', 'Caribou', 'Honey', {
          progress: 100,
          quality: 'FLAC 16/44.1',
          verification_status: 'verified',
        }),
        dl(5, 'completed', 'Campfire', 'Caribou', 'Honey', {
          progress: 100,
          quality: 'FLAC 24/48',
          verification_status: 'verified',
        }),
        dl(6, 'downloading', 'Glue', 'Bicep', 'Isles', {
          progress: 88,
          quality: 'MP3 320',
          download_source: 'Tidal',
          live_detail: { source: 'Tidal', speed: 5_800_000, size: 12_000_000, bytes: 10_560_000 },
        }),
        dl(7, 'completed', 'Atlas', 'Bicep', 'Isles', {
          progress: 100,
          quality: 'FLAC 16/44.1',
          download_source: 'Tidal',
        }),
        dl(8, 'completed', 'Kerala', 'Bonobo', 'Migration', {
          progress: 100,
          quality: 'FLAC 16/44.1',
          download_source: 'Qobuz',
        }),
        dl(9, 'failed', 'Cirrus (Live at KEXP)', 'Bonobo', 'Live Sessions', {
          error: 'No match found for "Bonobo - Cirrus (Live at KEXP)" after 3 searches',
          download_source: '',
        }),
      ],
      batches: [
        {
          batch_id: 'batch-a',
          playlist_id: 'album-honey',
          batch_name: 'Caribou: Honey',
          source_page: 'artist',
          batch_type: '',
          phase: 'downloading',
          total: 6,
          completed: 2,
          failed: 0,
          active: 3,
          queued: 1,
        },
        {
          batch_id: 'batch-b',
          playlist_id: 'release-radar',
          batch_name: 'Release Radar',
          source_page: 'sync',
          batch_type: '',
          phase: 'downloading',
          total: 4,
          completed: 2,
          failed: 1,
          active: 1,
          queued: 0,
        },
      ],
    }),
  ),
  http.get('*/api/downloads/batch-history', () =>
    HttpResponse.json({
      success: true,
      history: [
        ['Discover Weekly', 28, 2, 30, 60 * 3, 'sync'],
        ['Four Tet: Three', 10, 0, 10, 60 * 20, 'artist'],
        ['Wishlist', 7, 1, 8, 60 * 26, 'wishlist'],
        ['Jon Hopkins: Ritual', 7, 0, 7, 60 * 49, 'artist'],
        ['Late Night Electronic', 41, 3, 44, 60 * 70, 'sync'],
      ].map(([playlist_name, ok, bad, total, mins, source_page]) => ({
        playlist_name,
        tracks_downloaded: ok,
        tracks_failed: bad,
        total_tracks: total,
        completed_at: iso(mins as number),
        source_page,
      })),
    }),
  ),
  http.get('*/api/library/history', json({ success: true, total: 1284, entries: [] })),
  http.get('*/api/verification/config', json({ acoustid_enabled: true, require_verified: false })),
  http.get(
    '*/api/review-queue/summary',
    json({ success: true, quarantine: 2, unverified: 1, total: 3 }),
  ),
  http.get('*/api/video/downloads/active', json({ success: true, downloads: [] })),
];

// ── dashboard ────────────────────────────────────────────────────────

/** an art url the dashboard accepts (it wants http or /api/); the harness draws it */
const art = (name: string) => `/api/library/v2/artwork/${encodeURIComponent(name)}`;

const RECENT_ADDED: [string, string, number, string, string][] = [
  ['Caribou', 'Honey', 12, 'FLAC 24/48', 'soulseek'],
  ['Four Tet', 'Three', 10, 'FLAC 16/44.1', 'qobuz'],
  ['Jon Hopkins', 'Ritual', 7, 'FLAC 24/96', 'tidal'],
  ['Bicep', 'Isles', 12, 'FLAC 16/44.1', 'soulseek'],
  ['Floating Points', 'Cascade', 9, 'FLAC 24/44.1', 'qobuz'],
  ['Bonobo', 'Fragments', 12, 'FLAC 16/44.1', 'tidal'],
  ['Kiasmos', 'II', 10, 'FLAC 24/48', 'soulseek'],
  ['Burial', 'Dreamfear / Boy Sent From Above', 2, 'MP3 320', 'soulseek'],
  ['Moderat', 'More D4ta', 11, 'FLAC 16/44.1', 'qobuz'],
  ['Nils Frahm', 'Day', 6, 'FLAC 24/96', 'qobuz'],
];

const RELEASES: [string, string, string, number, boolean][] = [
  ['Four Tet', 'Three', '2024-03-22', 8, true],
  ['Caribou', 'Honey', '2024-10-04', 12, true],
  ['Floating Points', 'Cascade', '2024-09-13', 9, true],
  ['Jamie xx', 'In Waves', '2024-09-20', 12, false],
  ['Kelly Lee Owens', 'Dreamstate', '2024-10-18', 11, false],
  ['Fred again..', 'ten days', '2024-09-06', 13, false],
  ['Nala Sinephro', 'Endlessness', '2024-09-06', 10, false],
  ['Mount Kimbie', 'The Sunset Violent', '2024-04-05', 10, false],
];

const dashboard = [
  http.get('*/api/library/recently-added', () =>
    HttpResponse.json({
      success: true,
      albums: RECENT_ADDED.map(
        ([artist_name, album_name, track_count, quality, download_source], i) => ({
          artist_name,
          album_name,
          thumb_url: art(`${artist_name} ${album_name}`),
          artist_thumb_url: art(artist_name),
          added_at: iso(60 * 3 + i * 300),
          track_count,
          quality,
          download_source,
          play_title: null,
          play_file_path: null,
          album_id: 300 + i,
          artist_id: 40 + i,
        }),
      ),
    }),
  ),
  http.get('*/api/watchlist/recent-releases', () =>
    HttpResponse.json({
      success: true,
      releases: RELEASES.map(([artist_name, album_name, release_date, track_count, owned], i) => ({
        artist_name,
        album_name,
        release_date,
        album_cover_url: art(`${artist_name} ${album_name}`),
        track_count,
        source: 'spotify',
        album_spotify_id: `sp-album-${i}`,
        spotify_artist_id: `sp-artist-${i}`,
        owned,
      })),
    }),
  ),
  http.get('*/api/database/stats', () =>
    HttpResponse.json({
      artists: 1842,
      albums: 6315,
      tracks: 71408,
      database_size_mb: 1384.6,
      last_update: iso(60 * 7),
      server_source: 'plex',
    }),
  ),
  http.get('*/api/stats/weekly-digest', () =>
    HttpResponse.json({
      success: true,
      tracks_played: 412,
      time_ms: 26 * 3600_000 + 40 * 60_000,
      previous_time_ms: 22 * 3600_000 + 5 * 60_000,
      top_artist: 'Caribou',
      top_artist_image: art('Caribou'),
      discoveries: 17,
      streak_days: 12,
      start_date: '2025-01-06',
      end_date: '2025-01-12',
      daily: [
        ['2025-01-06', 'Mon', 3.2, 'Honey', 'Caribou Honey'],
        ['2025-01-07', 'Tue', 4.6, 'Three', 'Four Tet Three'],
        ['2025-01-08', 'Wed', 2.1, 'Ritual', 'Jon Hopkins Ritual'],
        ['2025-01-09', 'Thu', 5.4, 'Isles', 'Bicep Isles'],
        ['2025-01-10', 'Fri', 4.9, 'Honey', 'Caribou Honey'],
        ['2025-01-11', 'Sat', 3.8, 'Cascade', 'Floating Points Cascade'],
        ['2025-01-12', 'Sun', 2.7, 'Day', 'Nils Frahm Day'],
      ].map(([date, day, hours, album, seed]) => ({
        date,
        day,
        hours,
        tracks: Math.round((hours as number) * 15),
        album,
        cover: art(seed as string),
      })),
      on_repeat: [
        { name: 'Honey', artist: 'Caribou', play_count: 38, image_url: art('Caribou Honey') },
        { name: 'Three', artist: 'Four Tet', play_count: 24, image_url: art('Four Tet Three') },
        { name: 'Isles', artist: 'Bicep', play_count: 19, image_url: art('Bicep Isles') },
      ],
    }),
  ),
  http.get('*/api/dashboard/tile-pictures', () =>
    HttpResponse.json({
      faces: ['Caribou', 'Four Tet', 'Jon Hopkins', 'Bicep', 'Burial'].map((name) => ({
        name,
        image_url: art(name),
      })),
      sleeves: [
        'Jamie xx In Waves',
        'Kelly Lee Owens Dreamstate',
        'Fred again.. ten days',
        'Mount Kimbie',
        'Nala Sinephro',
      ].map((name) => ({ name, image_url: art(name) })),
      facts: {
        watchlist: {
          released_month: 3,
          releases_month: 9,
          added_week: 2,
          newest: {
            album: 'In Waves',
            artist: 'Jamie xx',
            date: '2025-01-10',
            image_url: art('Jamie xx In Waves'),
          },
        },
        wishlist: {
          albums: 14,
          artists: 9,
          kinds: { album: 9, single: 3, ep: 2 },
          newest: {
            name: 'Dreamstate',
            artist: 'Kelly Lee Owens',
            image_url: art('Kelly Lee Owens Dreamstate'),
          },
        },
      },
    }),
  ),
  http.get('*/api/mirrored-playlists', () =>
    HttpResponse.json(
      [
        ['spotify', 'Late Night Electronic', 44],
        ['spotify', 'Discover Weekly', 30],
        ['tidal', 'Warehouse Techno', 62],
        ['deezer', 'Ambient Mornings', 25],
        ['youtube', 'Boiler Room Favourites', 18],
      ].map(([source, name, track_count], i) => ({
        id: i + 1,
        source,
        source_playlist_id: `pl-${i}`,
        name,
        image_url: art(name as string),
        track_count,
      })),
    ),
  ),
  http.get('*/api/automations', json([])),
  http.get('*/api/playlist-pipeline/history', json({ success: true, history: [] })),
  http.get('*/api/sync/history', () =>
    HttpResponse.json({
      success: true,
      entries: [
        ['spotify', 'Late Night Electronic', 42, 44, 3, 0, 90],
        ['spotify', 'Discover Weekly', 26, 30, 4, 2, 60 * 9],
        ['tidal', 'Warehouse Techno', 51, 62, 8, 3, 60 * 22],
        ['deezer', 'Ambient Mornings', 25, 25, 0, 0, 60 * 30],
      ].map(([source, playlist_name, found, total, down, failed, mins], i) => ({
        id: i + 1,
        sync_type: 'playlist',
        source,
        playlist_name,
        playlist_id: `pl-${i}`,
        tracks_found: found,
        total_tracks: total,
        tracks_downloaded: down,
        tracks_failed: failed,
        started_at: iso(mins as number),
        thumb_url: art(playlist_name as string),
      })),
    }),
  ),
  http.get('*/api/stats/recent', () =>
    HttpResponse.json({
      success: true,
      tracks: [
        ['Honey', 'Caribou', 'Honey', 12],
        ['Baby', 'Four Tet', 'Three', 40],
        ['Emerald Rush', 'Jon Hopkins', 'Singularity', 75],
        ['Glue', 'Bicep', 'Bicep', 110],
        ['Archangel', 'Burial', 'Untrue', 160],
        ['Loopy', 'Kiasmos', 'II', 200],
        ['Says', 'Nils Frahm', 'Spaces', 260],
      ].map(([title, artist, album, mins]) => ({
        title,
        artist,
        album,
        played_at: iso(mins as number),
        server_source: 'plex',
        image_url: art(`${artist} ${album}`),
      })),
    }),
  ),
  http.get('*/api/wishlist/count', json({ success: true, count: 14 })),
  http.get('*/api/watchlist/count', json({ success: true, count: 38, next_run_in_seconds: 5400 })),
];

/** every page's service status: a plex server, soulseek and spotify connected */
const serviceStatus = http.get('*/status', () =>
  HttpResponse.json({
    metadata_source: { connected: true, source: 'spotify', name: 'Spotify' },
    spotify: { connected: true, authenticated: true, rate_limited: false },
    media_server: { connected: true, type: 'plex', name: 'Plex' },
    active_media_server: 'plex',
    soulseek: { connected: true, type: 'soulseek' },
    active_downloads: 4,
  }),
);

export const extraHandlers: Record<string, RequestHandler[]> = {
  // Boulder Purple: shows the light theme working out its accent ink
  'artist-purple': [
    http.get('*/api/settings', json({ ui_appearance: { accent_preset: '#8b5cf6' } })),
  ],
  downloads,
  dashboard,
  shell: [serviceStatus],
  'settings-devices': devices,
  'player-home': [...playerShell],
  'player-album': [http.get('*/api/library/v2/albums/7', json(album)), ...playerShell],
  'video-title': [...videoTitle, ...playerShell],
};
