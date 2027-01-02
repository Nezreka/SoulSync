# SoulSync REST API

SoulSync includes a full REST API at `/api/v1/` that lets you control everything from external apps, scripts, Discord bots, Home Assistant, or anything that can make HTTP requests.

## Quick Start

### 1. Generate an API Key

Go to **Settings** in the SoulSync web UI and open **System › API**. Under **New API key**, give it a label and click **Generate key**, then copy the key immediately — it's only shown once.

Alternatively, if no keys exist yet, use the bootstrap endpoint. It needs no key, but only the admin may call it: on a single-profile install with no login or launch PIN that's any request, otherwise send your signed-in admin session cookie (or just use Settings).

```bash
curl -X POST http://localhost:8008/api/v1/api-keys/bootstrap \
  -H "Content-Type: application/json" \
  -d '{"label": "My First Key"}'
```

### 2. Make Requests

Pass your key via the `Authorization` header:

```bash
curl -H "Authorization: Bearer sk_your_key_here" \
  http://localhost:8008/api/v1/system/status
```

Or as a query parameter:

```
http://localhost:8008/api/v1/system/status?api_key=sk_your_key_here
```

### 3. Response Format

Every response follows this envelope:

```json
{
  "success": true,
  "data": { ... },
  "error": null,
  "pagination": null
}
```

Error responses:

```json
{
  "success": false,
  "data": null,
  "error": {
    "code": "NOT_FOUND",
    "message": "Artist 999 not found."
  },
  "pagination": null
}
```

Paginated responses include:

```json
{
  "pagination": {
    "page": 1,
    "limit": 50,
    "total": 347,
    "total_pages": 7,
    "has_next": true,
    "has_prev": false
  }
}
```

---

## Authentication

All `/api/v1/` endpoints require an API key (except the bootstrap endpoint).

| Method | Details |
|--------|---------|
| Header | `Authorization: Bearer sk_...` |
| Query  | `?api_key=sk_...` |

Keys are generated as `sk_` followed by a random token. Only the SHA-256 hash is stored — the raw key is shown once at creation.

### Error Codes

| Status | Code | Meaning |
|--------|------|---------|
| 401 | `AUTH_REQUIRED` | No API key provided |
| 403 | `INVALID_KEY` | API key is wrong or revoked |

### Your own API keys (per profile)

Any profile can have keys that act as that profile and never as more. They start with `spk_`, are shown once, and only their SHA-256 hash is stored. Send them in a header (`X-API-Key: spk_...` or `Authorization: Bearer spk_...`). A `spk_` key in `?api_key=` is refused with `400 api_key_in_url`, because addresses end up in logs.

| Scope | What it may do |
|-------|----------------|
| `read` | `GET` on the routes the paired apps use, as the profile. Under `/api/v1`: `GET /wishlist`, `GET /watchlist` and `POST /search/tracks`, `/search/albums`, `/search/artists` |
| `playback` | `read`, plus playing: progress, the queue, favorites, playlists |
| `requests` | `playback`, plus asking for things (`POST /api/video/requests`, `POST /api/player/music/request-track`, `POST /api/hear/wishlist`), with the profile's own request rights and limits. Under `/api/v1`: `POST /wishlist`, `DELETE /wishlist/<id>`, `POST /watchlist`, `PATCH` and `DELETE /watchlist/<id>` |
| `admin` | everything an admin session can, as that admin. Only an admin profile can have one |

- A key can never be more than its profile: the scope has to be one the profile may hold when it is made and on every request. A member made a non-admin, a profile turned off or deleted, or one that lost "use the apps" stops its keys at once (`401 api_key_invalid` or `403 api_key_above_profile`).
- Under `/api/v1` a member key gets those routes and no others. They always read and write the key's own lists, answer like they do for an admin key, and hold the member to what they may do on the web: no music requests means no adding (`403`), no Watchlist page means no changing it, hidden explicit music is left out of search and can't be added, and what needs an approval waits for one. `DELETE /wishlist/<id>` also keeps watchlist scans from adding the song back, like Remove on the page.
- An admin's `spk_` key acts for its own profile unless the request names another.
- A member key gets nothing under the rest of `/api/v1`, or `/mcp`, `/lidarr`, Seerr, `/rest` or `/api/devices`, and never acts for another profile: an `X-Profile-Id` or `?profile_id` that isn't its own is `403`.
- Members only make keys when the admin turns on **Let members make their own API keys** (`security.profile_api_keys`, off by default). Admins always can.
- Keys from Settings > API keys (`sk_`) are unchanged.

| Method | Path | Who | What |
|--------|------|-----|------|
| `GET` | `/api/profiles/me/api-keys` | signed in | `{keys, scopes, can_create, reason}`. Never the keys themselves |
| `POST` | `/api/profiles/me/api-keys` | signed in, confirmed | `{label, scope}` -> `201 {key, id, label, key_prefix, scope, created_at}`. The key is shown this once. `403 api_key_above_profile` for a scope the profile can't hold |
| `DELETE` | `/api/profiles/me/api-keys/<id>` | signed in | revoke one of your own |
| `GET` | `/api/profiles/<id>/api-keys` | admin | someone's keys |
| `DELETE` | `/api/profiles/<id>/api-keys/<key_id>` | admin | revoke someone's key |

### Confirm it's you (step-up)

Some actions ask the browser to prove again that it's you: making an API key (either kind), an invite, a pairing code or a music app, downloading or restoring a backup or the encryption key, deleting a profile, setting a PIN, password or recovery question, making someone an admin, linking a proxy username, connecting OIDC or Plex to your profile, and any change to `security.*` settings. Until the browser confirms, these answer:

```json
{"success": false, "error": "reauth_required", "message": "Confirm it's you to do this.",
 "reauth": {"methods": ["password", "oidc"], "minutes": 15}}
```

| Method | Path | What |
|--------|------|------|
| `GET` | `/api/auth/reauth` | `{needed, fresh, methods, minutes, expires_in}` for this browser |
| `POST` | `/api/auth/reauth` | `{password}` or `{pin}`. `401` when wrong, `429` after too many tries |
| `GET` | `/api/auth/oidc/reauth/start` | a fresh sign-in at the provider (`prompt=login`, `max_age=600`, room for a consent screen), opened in a small window. The provider has to send `auth_time` |

- A password beats a PIN: a profile with both can only confirm with the password. While sign-in is OIDC only, only OIDC counts.
- A profile with no password, PIN or OIDC link isn't asked. A profile with one but no way to use it right now gets `403 reauth_unavailable`.
- One confirm lasts `security.step_up_minutes` (15 by default, 1 to 60) for that profile in that browser. A sign-in or sign-out drops it.
- A sign-in lasts `security.session_days` (30 by default, 0 to 365) since the last visit: the session cookie gets an expiry and slides with each request. 0 is a browser-session cookie, gone when the browser closes. Signing out still ends it at once.
- A per-profile key always gets `403 reauth_unavailable` here. An admin key from Settings isn't asked.

### Sign in through an auth proxy

With **Auth proxy user header** set (and the request coming from a **Trusted proxy address**, never `X-Forwarded-For`):

| Method | Path | What |
|--------|------|------|
| `GET` | `/api/auth/proxy` | `{active, user, linked, linked_to_you, can_link, proof}` for this browser |
| `POST` | `/api/auth/proxy/link` | `{password}` or `{pin}`: link the proxy's username to the profile this browser is signed in as |
| `GET` / `PUT` | `/api/profiles/<id>/proxy-user` | admin: read or set (`{user}`, empty unlinks) the proxy username that signs in as that profile. `PUT` asks you to confirm it's you |

A linked username signs straight in as its profile. With `security.auth_proxy_auto_create` on, an unknown username gets a new profile on the sign-up template, or the template its first group maps to (`security.auth_proxy_group_templates`, from the `security.auth_proxy_groups_header` header). A group makes an admin only when it is in `security.auth_proxy_admin_groups`. A profile is never changed by a later header. A session the proxy signed in ends when the proxy stops sending the same username.

`POST /api/auth/logout` answers `logout_url` when the browser should go on to sign out somewhere else: `security.auth_proxy_logout_url` for a proxy session, or the OIDC provider's `end_session_endpoint` (with `id_token_hint`, `client_id` and `post_logout_redirect_uri`) for an OIDC session while `security.oidc_logout_at_provider` is on (the default).

---

## Rate Limiting

Requests with a valid API key are rate-limited to **600 per minute**, counted per key. Requests with no key or an invalid key are rate-limited to **60 per minute** per IP address.

Exceeding the limit returns `429 RATE_LIMITED`.

---

## Global Query Parameters

These optional parameters work on all endpoints that return entity data:

| Param | Type | Description |
|-------|------|-------------|
| `fields` | string | Comma-separated list of fields to return (e.g. `?fields=id,name,thumb_url`). Omit to return all fields. |

---

## Multi-Profile Support

SoulSync supports multiple user profiles. Profile-scoped endpoints (watchlist, wishlist, discovery) accept a profile identifier:

| Method | Details |
|--------|---------|
| Header | `X-Profile-Id: 2` |
| Query  | `?profile_id=2` |

If omitted, defaults to profile 1 (admin). Profile scoping applies to: watchlist, wishlist, and discovery endpoints.

### What a member's session gets (web UI routes)

What the server is doing is the admin's. A member's session is refused (`403`) these, and the web UI never asks:

- `GET /api/system/stats` (downloads across the server, speed, uptime, memory) and its push, `dashboard:stats`, which only the admins' sockets get
- `GET /api/repair/progress`, `GET /api/video/health`, `GET /api/video/bulk/status`
- the enrichment workers, music and video: every `/api/enrichment/*` and `/api/video/enrichment/*` route (status, breakdown, unmatched, priority, pause, resume, retry), `GET /api/soulid/status`, `GET /api/hydrabase-worker/status`, and the `enrichment:<worker>` pushes, which only the admins' sockets get (`enrichment:repair` stays everyone's, the Tools page reads it)
- the diagnostics: `GET /api/debug-info`, `GET /api/logs/tail`, `/api/settings/log-level`, `/api/help/health`, `/api/help/bundle`, `/api/help/logs*`, `/api/help/problems*`, `/api/help/events`, `/api/help/triage`
- the spotify ban and the api rates: `GET /api/spotify/rate-limit-status`, `GET /api/rate-monitor/history/<service>`, and the `rate-monitor:update` push, which only the admins' sockets get
- the background tasks and the outage pauses: `GET /api/system/tasks`, `POST /api/system/tasks/clear-stuck`, `GET /api/rate-monitor/outages`, `POST /api/rate-monitor/outages/<service>/resume`

Some answer a member with less instead of a `403`:

- `GET /status` and the `status:update` push: a member's copy has no spotify ban (`rate_limited` false, `rate_limit` null, `post_ban_cooldown` 0) and no `enrichment`. The admins' sockets get the whole push, every member socket the trimmed one
- `GET /api/database/stats` gives a member `artists`, `albums` and `tracks` of the library they browse, nothing else; the `dashboard:db_stats` push (size, path, scan times) only the admins' sockets get
- `GET /api/video/dashboard` leaves `library.size_bytes` out for a member

`GET /api/automations/progress` and the `automation:progress` push give a member the runs of their own automations only, never a system one.

Interactive Search for one song (#2751): `POST /api/search` with `lib2_track_id`, `download_task_id` (admins) or `wishlist_track_id` and no `query` asks every source what an automatic download would ask and judges each hit (`decision`). `name`/`artist` retype the song (a new title drops its length, a new artist its album); a Tidal, Qobuz, Deezer or SoundCloud link in `name` is searched on its own source instead, with the exact track it names first and marked `linked: true` (fetched by id where the source can, so a track a text search misses still shows, #932). The answer's `target` carries `duration_ms` when known, `edit` is the row's own `{name, artist}` (every credited artist joined; sending them back is no retype), `retype` says whether a retype applies (not for a library track, whose grab imports into it: there only a link counts), `linked_query` says a pasted link was searched, and a download task's search adds `note`, its error (why it failed or was quarantined). `artist: ""` with a `name` is a free search for the title alone. Hits you blacklisted are rejected as `blacklisted`, hits that failed import before as `quarantined` (picking one by hand tries it again and takes its block off).

In the music library, `POST /api/library/v2/<entity>/<id>/search` (Automatic Search) and `/enhance` (Enhance Quality, Upgrade) download right away, so a profile that asks first is refused them; its way in is the Wishlist. `GET /api/library/v2/enabled` says what the caller may do: `can_wish`, `can_download`, and `can_grab` (an Interactive Search pick for a library row).

Under a quality profile with `upgrade_whole_albums` on, Automatic Search and Enhance Quality never fetch one track of an album you own: the album is upgraded as one release in the background (the job result's `album_upgrades` counts them), or left as it is. `GET /api/quality-profile/album-upgrades?limit=` lists what those upgrades did, newest first: `{album_id, album_title, artist_name, outcome: upgraded|no_complete_release|skipped|failed, source, release, reason, tried, created_at}`.

### Mirrored playlists for another profile (web UI routes, #2379)

An admin session or an admin-scope API key can make and read mirrored playlists for any profile. A member always gets their own, whatever they send.

- `POST /api/mirror-playlist` takes `{source, source_playlist_id, name, tracks, description?, owner?, image_url?, quality_profile_id?, profile_id?}`. `profile_id` (or the `X-Profile-Id` header) says whose mirror it is; left out, it is the caller's (profile 1 for a key). The mirror then syncs with that profile's media-server login.
- `POST /api/import/playlist-files` (multipart, `file` once or up to 500 times: csv, tsv, txt, m3u, m3u8 or a zip of them) reads them and saves nothing: `{playlists: [{id, file, name, track_count, tracks}], unreadable: [{file, error}]}`. Hand each playlist to `POST /api/mirror-playlist` with `source: "file"` and its `id` as `source_playlist_id`. `newpipe: true` means the one zip is a NewPipe backup, for `POST /api/import/newpipe`.
- `GET /api/import/playlist-folder` (admins) is the watched folder for such files: `{on, path, folder, problem, waiting, done, failed: [{file, error, at}], now, last}`. `POST` `{on, path}` sets it, an empty `path` is SoulSync's own folder, and `POST /api/import/playlist-folder/look` looks into it right away.
- `POST /api/import/finished/look` (needs `music.import`) goes over the finished folders that are still in the import folder and answers `{job_id}`. Read it at `GET /api/import/jobs/<job_id>`: `{state, progress: {done, total}, result: {folders: [{name, path, artist, album, imported_at, files: [{file, name, size, clear, why, quality, library}]}]}}`. `clear` says the library has the song on the same release in a file at least as good. It changes nothing.
- `POST /api/import/finished/clear` `{files: [the picked files' full paths]}` checks each one again and deletes those that still pass, for good. A job too: `{cleared, bytes, folders, kept: [{folder, name, why}]}`.
- `POST /api/import/staging/remove` (needs `music.import`) `{files: [full paths from the inbox]}` takes music files out of the import folder, up to 5,000 at a time. They go to the deleted files, where an admin can put them back. A job: `{removed, kept: [{name, why}]}`, `why` is `gone`, `importing` or `failed`.
- `POST /api/import/singles/process` with `from_own_tags: true` on a file looks nothing up and takes it in by the tags it carries. For several files of one album also send `album_files: <how many>`, or they are filed as singles.
- `GET /api/mirrored-playlists` and `GET /api/mirrored-playlists/list` take `?profile_id=` or `X-Profile-Id` the same way.

A `profile_id` that isn't a whole number, the guest, or a turned-off profile answers `400`; a profile that doesn't exist answers `404`. A read key can't call these routes. An admin key counts as an admin even with Require login on.

### Where an approved movie or TV request stands (web UI routes)

- Approving a movie, show or episode request (by hand, a straight get, or a Seerr request taken right away) searches for it at once: the wishlist run, over just that title, with every gate it always has. Nothing runs for a held request or while that kind's wishlist automation is off. What isn't found stays on the wishlist.
- `GET /api/video/requests`: an approved row still on its way (or partly, or given up on) carries `search: {stage, searches, last_search_at, refusal}`. `stage` is `importing`, `downloading`, `not_released`, `refused` (a release was found and turned down, `refusal` says why), `not_found`, `waiting` (not searched yet) or `gave_up`. `searches` counts fruitless searches in a row; `last_search_at` is UTC.
- `POST /api/video/requests` for a show takes `follow` (true or false; `GET /api/video/requests/options` says `follow: true` where this works): whether new episodes come too. `false` gets the seasons asked for and nothing after them; left out, the show joins the asker's watchlist as it always did. `monitor: "future"` is nothing but new episodes, so it ignores `follow`. `POST /api/video/requests/<id>/approve` takes `follow` as well, for everyone who asked, and answers `following`. Request rows carry it (`null` when nothing was said).
- `POST /api/video/wishlist/add` for a show's episodes takes `watch: false`: they're searched for, and the show stays off the watchlist, also once they land (a running show you own is watched by default). A show already followed by hand stays followed.
- `POST /api/video/requests/<id>/search` (admins, moderators): clears the backoff and searches every source now, on the wishlist of everyone who asked for that title. `{success, queued, skipped, total}`; `409` unless the request is an approved movie, show or episode.

### Approved requests that wait for a release pick (web UI routes)

Each kind (music, movies, TV, anime, audiobooks) can be set to have an admin pick the release instead of grabbing the best match. Everything starts on automatic, and anime follows TV's setting until its own is saved. Music videos, YouTube videos and podcast episodes always download right away.

- `GET /api/requests/acquisition`: `{modes: {music, movie, tv, anime, audiobook}}`, each `auto` or `manual`, plus `may_change` and `anime_side` (the anime folder is set, so the dialog shows anime's row). An anime show's request, or its episode's, is held by `anime`. `PUT` (admin only) with `{modes: {movie: "manual"}}` changes the kinds it names; an unknown kind or mode is a `400`.
- Every approve route takes `{"acquisition": "auto" | "manual"}` for that one request: `POST /api/requests/music/approve`, `POST /api/requests/media/<id>/approve` (books only, an episode is never held), `POST /api/video/requests/<id>/approve`. Approve all always uses the settings.
- A held music request keeps its wishlist rows with `request_status = 'awaiting_selection'` and its history row in that status. A held book is a `media_requests` row in `awaiting_selection` and isn't on the wishlist yet. A held movie or episode is on the requester's wishlist with `awaiting_selection = 1`, its request row says `acquisition: "manual"`, and a held show doesn't join their watchlist. No automatic path takes a held row: the wishlist runs, retries, rss, search all and the download monitor's retries all leave it alone.
- `GET /api/requests/awaiting` (admins, moderators): `{music: [groups], media: [books]}`, what the caller may pick (a moderator never their own). `GET /api/video/requests/awaiting`: `{titles: [{id, kind, tmdb_id, title, requesters, approved_at, seasons, downloading, anime}]}`.
- Music picks: `POST /api/requests/music/pick/search` `{profile_id, track_id, source?, name?, artist?}` answers like `/api/search` for one held track, searched as the requester (the Interactive Search the app opens for a pick; `/pick/inspect` `{profile_id, track_id}` still streams the older per-source view), and `POST /api/requests/music/pick/download` `{profile_id, track_id, candidate, override?}` downloads that file into their library. The row stays held until the file lands, so a failed pick can be picked again.
- Books: the release picker grabs with `POST /api/audiobooks/grab`, then `POST /api/requests/media/<id>/picked` moves the request on. Movies and TV: the video release picker's own `POST /api/video/downloads/grab`.
- Download automatically instead: `POST /api/requests/music/awaiting/auto` `{profile_id, key}`, `POST /api/requests/media/<id>/auto`, `POST /api/video/requests/<id>/auto` (a show joins the watchlist then).
- The requester's list says it too: music and book rows in status `awaiting_selection`, video rows with `awaiting_selection: true` (nothing picked yet) or `picking: true` (a picked release is downloading).

### Anime requests (web UI routes)

While the anime folder is set, an anime show is asked for under the profile's anime rows: access, ask or get, rating, request limit and quality. It is still stored as a show or an episode.

- `POST /api/video/requests` takes `{kind: "anime", tmdb_id, title, season?, episode?, ...}`. With a season and episode it files that episode, otherwise the show. A show that isn't anime, or no anime folder, is a `400`.
- `GET /api/video/requests/options` has `modes.anime`. `?kind=anime`, or `?kind=show` with the `tmdb_id` of an anime show, answers from the anime rows with `anime: true` (`kind` stays `show`). The default quality is the profile's anime default, else the anime library's default quality profile.
- `GET /api/video/requests` rows and `GET /api/video/requests/awaiting` titles carry `anime` (an anime show's ask). `GET /api/video/requests/counts` adds `anime`: how many of `pending` are anime asks.
- `GET /api/video/detail/show/<id>` and `GET /api/video/tmdb/show/<tmdb_id>` carry `is_anime` when the caller's TV and anime switches or get modes differ, so the page's button follows the right one. Otherwise it is left out.
- A quality profile's `media_type` can be `anime`: `PUT /api/video/downloads/quality/profiles/<id>/media-type` `{media_type: "anime"}` (admin; `400` while no anime folder is set). Anime asks offer `anime`, `tv` and both (`null`) profiles, TV asks never an `anime` one. `GET /api/permissions/quality-options` lists the same under `anime`, and a member's `GET /api/video/downloads/quality/profiles` takes `?kind=anime` (with no `kind` it lists anime's too).
- A member's `GET /api/video/downloads/quality/for` for an anime show lists their anime qualities and starts on their anime default, else the anime library's. `POST /api/video/downloads/search` and the grabs check a picked quality against the anime rows. `POST /api/video/watch/grab` and `POST /api/video/calendar/wishlist-missing` give an anime show the profile's usual anime quality.

### One YouTube video, from the app's channel page

- `GET /api/player/youtube/channel/<channel_id>` lists every video the channel cache knows. `downloaded: false` is a missing video, like a show's missing episode. A missing video carries `wanted`: `"downloading"`, its wishlist status (any profile's), `"requested"` (waiting on approval), or `null` when nobody asked for it.
- `POST /api/video/requests` `{kind: "youtube", youtube_id, title, channel: {youtube_id, title}, get: true}` asks for one video. A profile that downloads right away (`modes.youtube` is `download` in `GET /api/video/requests/options`) gets `{success, got: true}` and the video goes on its YouTube wishlist now. Anyone else files a request (`{success, asked: true}`), the same as without `get`.

### What plays after a YouTube video

- `GET /api/player/up-next/youtube/<video_id>?limit=20` is what plays on after a video started on its own, the way `GET /api/player/up-next/<episode|movie>/<id>` gives the next episodes. only the video's own channel, only what's downloaded, never one this profile finished. catch-up order: the uploads newer than this one, oldest first, then the older ones, newest first. `{success, reason: "next_video" | "none", label: <channel>, items: [{item_type: "youtube", item_id, title, subtitle, artwork, duration_s, parent_id: <channel id>, parent_title, published_at}]}`. a profile with a rating cap gets no items (a video has no rating to hold it to). the player queues these after the video, and the profile's Autoplay next setting decides whether they start by themselves.

### The TV home's hero preview

- `GET /api/player/preview/<movie|show|episode>/<id>` is what the Android TV and Roku home play, muted, in the hero's art once focus rests on a title: `{success, preview: {mode, label, clip, trailer, play}}`. `mode` is `resume` (this profile is 30 s or more in: `clip` is the 30 s before the resume point), `previously` (a show on an unstarted episode, or one under 30 s in: `clip` is the last 30 s of the episode watched before it, ending where its credits start when they're marked; `label` is `"Previously"`), `trailer` (anything else with a TMDB trailer) or `none` (the art stays; never a guessed clip from something unwatched). `clip` is `{item_type, item_id, start, end}` in seconds; `trailer` is `{key, url, stream_url}`, where `stream_url` is a signed twin of `url` for a player that can't send headers. `play` is what Play starts, `{item_type, item_id, start}` (a show plays its next episode; `null` for a show with nothing to continue): `resume` carries on from the moment shown, the others start from the top. A show's episode before only counts when this profile watched it, so the end of an episode they skipped is never shown. The place is the newer of the player's own and the media server's, as Continue Watching reads it; the guest gets trailers only; a kids profile over the title's rating is refused like its detail page. Device tokens may call it.
- `GET /api/player/preview/youtube/<video id>` is the same for a downloaded YouTube video, which has no trailer: `resume` (30 s or more in, the 30 s before the place; `play.start` is the place) or `start` (`clip` is its first 30 s, or all of it when shorter; `play.start` is 0). The place is the player's own (a finished video starts over). A video that isn't downloaded is `none`. It follows the YouTube pages' rule (any video access; YouTube has no rating to cap); the guest gets `start`. Device tokens may call it.
- `GET /api/player/token-trailer/<key>/stream?ct=<token>` plays a trailer with the token from that `stream_url` as the credential (the Roku video node), the same relay as `/api/player/trailer/<key>/stream`. A token is bound to its trailer.
- The apps ask for a clip's file with `playable` (`q=original`) and play it as it is when it can. Its address carries `preview=1` (`/api/player/stream/...?preview=1`, `/api/player/token-stream/...&preview=1`), which keeps the preview out of Server Activity.
- A clip that would need converting is skipped (the art stays), except for a card in home's Continue Watching row: the apps ask `playable` again with `q=720p` and play its converter address with `preview=1` and `end=<clip end>` added (the Android app also sends `t=<clip start>` and its own `ps=`; Roku plays the `/index.m3u8` form from the clip's start). A preview conversion is 720p H.264 at most (`q` above 720p, and `vout=hevc`, are ignored), runs only to `end` (60 s at most; HLS segments past it answer 404), stays out of Server Activity, and answers `503 {error: "busy", preview: true}` while a game streams from the server or every converter slot is someone watching. It never takes a watcher's slot: someone starting a stream with every slot taken ends a preview first. A preview's HLS session is its own (`token-hls-preview:`), so the next card's preview ends the last one, and it stops 20 s after its last segment was asked for.

### Listening history and your plays (web UI routes)

Each works on the caller's own listening history: the admin's is the shared one, a member's is their own.

- Spotify streaming history, from Spotify's privacy export. The browser reads the export and sends only music plays; the file never comes to the server. All five need **Listening stats** (`music.stats`).
  - `GET /api/listening-import/spotify`: `{imported, include_in_stats, plays, first_played, last_played, artists, matched, linked, updated_at, max_batch}`. `plays` are the plays the import added, `linked` the ones already in the history from ListenBrainz or Last.fm, `matched` the added plays linked to a library track.
  - `POST /api/listening-import/spotify/batch` `{rows: [{ended_at, ms_played, track, artist, album?, uri?, coarse?}], include_in_stats?}`: at most `max_batch` (5000) rows. `ended_at` is the stream's end in utc (`2024-01-15T08:23:45Z`, or `2019-03-02 21:14` with `coarse: true` for account data). Plays under 30 seconds, podcast or audiobook rows and rows marked `incognito` or `episode` are dropped. Answers `{received, kept, added, merged, dropped: {short, podcast, private, invalid}}`. A member's first import makes their listening history their own.
  - `POST /api/listening-import/spotify/finish`: refreshes the stats and returns the summary.
  - `POST /api/listening-import/spotify/settings` `{include_in_stats}`: off keeps the import out of Stats, Your Year, the dashboard's week and the artist page; recommendations and mixes still use it. `404` when nothing is imported.
  - `DELETE /api/listening-import/spotify`: removes every play the import added (`{removed}`); plays from other sources stay.
- YouTube Music history, from a Google Takeout `watch-history.json`. The browser sends only entries whose `header` is `YouTube Music`. Same five routes under `/api/listening-import/youtube` (status, `batch`, `finish`, `settings`, `DELETE`), with the same answers. A batch row is `{time, title, channel, header, url?}`: takeout's own `time` (utc), `title` ("Watched ..."), the first subtitle's `name` as `channel`. Drops are `{not_music, invalid}`. Each play counts once (takeout has no play length); its stats switch is separate from Spotify's.
- `POST /api/library/v2/artists/<id>/link-alias` `{alias_of, move_music?}` (Library, admin): shows this artist and `alias_of` as one. With `move_music: true` its albums and credits move to `alias_of`, whatever comes in under its name later is filed there, and `moved_albums` is the number of albums moved (else `null`). No file is changed; retag and reorganize do that. `DELETE` the same path unlinks it and brings back what was moved. `GET /api/library/v2/artists/<id>/aliases` lists the names, each with `music_moved`.
- `GET /api/library/v2/artists/<id>/your-plays` (Library): `{listening: {play_count, first_played, last_played, plays_30d, rank, artists_played, months: [{month, plays}], top_tracks: [{title, album, play_count, last_played, track_id, album_id, thumb_url}]}}`, or `listening: null` when the caller never played them. A play counts when it names the artist or one of its aliases, or is linked to one of its library tracks.
- Album tracks (`GET /api/library/v2/albums/<id>`) carry `popular_source`, `lastfm` or `listenbrainz`, on the tracks marked `popular`.
- `GET /api/artist/<artist_id>/connections?mbid=` (or `?name=` when the MusicBrainz id isn't known): who is in the band and the bands someone is in, from MusicBrainz. `{success, mbid, members, member_of, related}`; members and bands are `{mbid, name, roles, years: [{from, to}], current, library_id}`, current ones first, `related` is `{mbid, name, how, library_id}`. `library_id` is the artist in the caller's library, or null. Artists the profile blocked are left out. Always 200: empty when there is nothing, `success: false` when MusicBrainz didn't answer. Kept for 90 days.
- `GET /api/library/v2/albums/<album_id>/credits`: who made the album. `{success, release, groups: [{group: "performers" | "writers" | "production" | "engineering" | "artwork", people: [{mbid, name, roles, tracks, library_id}]}]}`. `tracks` is the track numbers they're on (`2-5` for disc 2 on an album with several discs), or null for the whole album. `404` for an album this profile can't see.

### A new profile's Discover (web UI routes)

A profile with fewer than five taste seeds (artists played at least twice, watchlist artists, artists it picked) is new. Everything here is per profile.

- `GET /api/discover/starter`: `{seeds, threshold, needs_seeds, dismissed, show_banner, picked: [{name, deezer_id, image_url}], connections: {listenbrainz, lastfm}, spotify_import: {available, href}, build: {state, done, total, stored}}`. `build.state` is `idle`, `running`, `done` or `failed`.
- `POST /api/discover/starter/dismiss`: hide the banner for this profile.
- `GET /api/discover/starter/artists?genre=<deezer genre id>` or `?q=<search>`: `{artists: [{name, deezer_id, image_url, popularity}], genres: [{id, name}]}` for the picker. Blocked artists are left out.
- `POST /api/discover/starter/picks` `{artists: [{name, deezer_id, image_url}]}`: keep them as this profile's picked artists and fetch their similar artists in the background (`build` reports progress). An empty list is a `400`.
- While a profile is new and has no recommendations, `GET /api/discover/similar-artists` answers chart picks with `starter: true`, each with `explanation: {kind: "trending", seeds: [{name: "Deezer's Rock chart"}]}`, and the hero does the same. Recommendations from picked artists carry `explanation.kind: "picked"`.

### A page's first calls (web UI route)

A cold page load asks for its small first calls in one request instead of thirty: on the manager the sidebar badges, sign-in probes and worker status, on the player its settings, who you are and the rows of its home. The page starts it from `<head>` (`webui/static/early-data.js`).

- `GET /api/batch?u=<url>&u=<url>...`: for any signed-in profile. Answers `application/x-ndjson`, one line per url as soon as that url is ready: `{url, status, headers, body}`, where `body` is the url's own answer as text and `headers` its `content-type`, `cache-control`, `etag`, `last-modified` and `vary`. Each url runs as its own GET with your session, so it gets exactly the answer or refusal it would get on its own.
- Only the urls the page itself sends run, exactly as it writes them, query included, each once; any other url gets no line. The lists are in `api/early_batch.py`: `PLAYER_URLS` for everybody, `SHELL_URLS` for an admin. Six run at a time. A url that waited a second for its turn, or isn't done after 3 s, is answered `{url, status: 0, skipped: true}`: ask for it directly.
- `slow=1`: the player's rows that can take seconds (`SLOW_URLS`), three at a time and with 12 s. Only those run then.
- The answer is gzipped for a client that takes it, each line sent on its own, so you can read every answer the moment it's there.

### What this server can do (web UI route)

- `GET /api/health/bootstrap`: for a paired device and anybody signed in, `{ok, api: {version: 1, features: ["music.explore", "music.hear", ...]}, server: {version, sides: {music: true, games: false, ...}, key}}`. An app checks a name in `features` instead of the server's version. `key` is the server's public Ed25519 key (base64url): `GET /api/devices/whoami` answers are signed with it, so an app can tell this server at another address. A name is only listed when its route is on this server, and names are never renamed or taken away (`core/api_contract.py`).

### Library songs (web UI route)

- `GET /api/library/v2/songs?search=&page=&limit=&sort=&letter=&dupes=1&quality=lossless|upgradable`: the caller's songs with a live file, `{songs, pagination}`. Every song has `file_path`, `copies` and `wishlisted`.
- A friend's music in these lists: `GET /api/library/v2/artists`, `/albums` and `/songs` take `friends=1` (every friend whose music is switched on) or `friends=<id>` (only theirs). The answer is then `{artists|albums|songs, total, next}`: send `next` back as `after` for the next page. A row of a friend's has `friend {id, name, online}`, its `id` is the friend's own number, and nothing you have is listed twice. `quick-search` and `songs/shuffle` take `friends=1` too. `GET /api/library/v2/friends/<friend>/albums/<id>` and `/friends/<friend>/artists/<id>` open one of theirs, `GET /api/library/v2/artists/<id>/friends` lists the albums friends have by an artist of yours. Their songs play through `POST /api/player/music/missing`.
- `GET /api/library/v2/songs/shuffle?after=0&count=50&seed=&search=&letter=&dupes=1&quality=lossless|upgradable&artist=<id>`: everything that matches in a random order, a batch at a time (`count` up to 500). `{success, songs, seed, next}`: send `seed` and `next` (as `after`) back for the next batch. `next` is null when every song was handed out, so none repeats before that.
- `GET /api/library/v2/folders?path=&page=&search=`: the library by folder, the way the files lie on the disk. `{success, name, path, up: [{name, path}], folders: [{name, path, songs}], folder_count, page, pages, songs, song_count}`. No `path` is the top: your music folder, or a list of them when there are several. Send a `path` from an answer back to open that folder; it's a key and names, never where the folder is on the server. `songs` are the ones in the folder itself in file order ("2" before "10"), up to 500, and only on page 1. 200 folders a page. `404` when a folder is gone or the profile can hear nothing in it.
- `GET /api/library/v2/folders/songs?path=&after=0&count=200`: every song in a folder and in the folders in it, in file order. `{success, songs, next}`: send `next` back as `after`, null at the end. `shuffle=1` is a random `count` (up to 500) of all of them.
- `GET /api/library/radio?kind=album|artist|playlist&id=<id>&limit=25`: the sidebar player's radio from all of it (up to 100), the opening song first. `{success, tracks}`. With `track_id=` it's a song's radio, as before.
- `catalogue=1` (the library page sends it): a search also lists wishlisted and monitored tracks and the tracks of releases already in the library, owned ones first within a match. Those rows have `file_path: ""`, `copies: 0`, and `wishlisted: true` when they're on the Wishlist. Without it, and with `owned_only=1`, `dupes`, `quality`, a query under 3 characters or before the search index is built, only owned songs come back, so a player or app can play every row.

### Release calendar (web UI routes)

Your artists' releases around today: every artist with something in your library, plus your watchlist. Needs **Library** (`music.library`).

- `GET /api/library/v2/release-calendar?start=YYYY-MM-DD&days=7&scope=all|watchlist`: `{today, start, end, days, scope, total, counts: {owned, wanted, upcoming, missing}, releases: [{id, title, type, date, image_url, artist_id, artist_name, on_watchlist, state, musicbrainz_release_group_id?}], sweep: {swept_at, running, last_error}}`. `days` is 1 to 400. `type` is `album`, `ep` or `single`. `state`: `owned`, `wanted` (monitored: the wishlist gets it, on release day when it isn't out), `upcoming` or `missing` (out, not owned). A release the library doesn't list yet has an id like `mb-<release group id>`. Opening the calendar starts the day's check when the last one is a day old.
- `POST /api/library/v2/release-calendar/refresh`: look for your artists' releases now, 90 days either side of today: on ListenBrainz's list of everybody's releases (nothing about you is sent), and once a week from MusicBrainz artist by artist (only their MusicBrainz ids are sent). `{started}`, false when a check is already running.
- `POST /api/library/v2/release-calendar/want` `{release_group_mbid}`: want a release only MusicBrainz knows about yet. It joins the library as an upcoming one and the wishlist gets it on release day; for a profile that has to ask first it becomes a request. The answer has its new `album_id`.
- An artist for a player's page: `GET /api/library/v2/artists/<id>?resolve=1`. Adds `listing: {status}` and sorts out `albums`, `eps`, `singles` and `appears_on` for the listener. `ready` or `pending`: this profile plays songs that aren't in the library, so the artist's other releases are there too (`origin: "discography"`, `tracks_present: 0`); `pending` means the server is still fetching the full list in the background, ask again after 2 seconds. `off`: only what is in the library (the switch is off, a clean profile, a visitor). The list is fetched the first time and then at most once a week, and never for an artist on somebody's watchlist after the first time, whose new releases the watchlist finds. Looking wants, downloads and adds nothing.
- To want a release: `POST /api/library/v2/albums/<id>/monitor` `{monitored: true}`.
- To stop wanting the songs of a release you don't have (#2594): `POST /api/library/v2/albums/<id>/unwant-missing`. `{unwanted}`, how many. Each is saved as your own choice, so scans, new releases and the Watchlist leave it alone; `{monitored: true}` on the album wants them again. `404` for an unknown album.

### The artist map (web UI routes)

Who sounds like whom, ready to draw. Needs **Discover** (`music.discover`). Blocked artists are never on it. Every map answers `{state}`: `ready`, `building` with `done` (0 to 1; ask again in a second), `failed` with `error`, `empty` or `unknown`.

- `GET /api/graph/map`: every artist of your library: `{state, built, genres, artists: {id[], name[], genre[], guess[], size[], releases[], known[]}, near, genre, links: {a[], b[], w[]}}`. `near` (by who sounds like whom) and `genre` are two arrangements: `{group[], x[], y[], islands: [{x, y, r, hue, n, genre, also?, top[]}], loose}`. The arrays have one entry per artist, `genre` is a place in `genres` (-1: none), `known` a place among the best known artists (-1: not one of them). It's worked out in the background and kept, so it answers at once, and has an `ETag`.
- `GET /api/graph/map/new`: artists who belong on that map and aren't in the library, placed around its islands: `{state, built, size, islands, artists: [{key, name, x, y, island, genre, tags, ids, by[], known, pic, watched}]}`. `by` are the artists of yours they sound like.
- `GET /api/graph/map/watched`: `{ids}`, the library artists on your watchlist.
- `GET /api/graph/map/pictures?id=<library id>&name=<artist>`: both repeatable, 60 at most: `{ids: {id: url}, names: {name: url}}`.
- `GET /api/graph/map/artist?id=<library id>` or `?name=<artist>`: `{name, id, ids, tags, genre, known, songs, watched, pic, watch: {source, id} | null}`. `watch` is what the watchlist calls take. `404` when nobody knows them.
- `GET /api/graph/map/like?id=<library id>` or `?name=<artist>`: `{artists}`, who's like them, the closest first.
- `GET /api/graph/map/preview?deezer=<id>` or `?name=<artist>`: `{success, preview_url}`, thirty seconds from Deezer.
- `GET /api/graph/watchlist`: who you watch, with others like them.
- `GET /api/graph/explore?name=<artist>` or `?id=<library id>`: that artist in the middle, who's like them around, and who those lead on to.
- `GET /api/graph/genres`: `{state, genres: [{name, count}]}`, and `GET /api/graph/genre?name=<genre>&most=<n>`: everybody who plays it, yours and the best known first.

The last three maps have one shape: `{state, kind, genres, artists: [{key, name, x, y, size, group, genre, role, id, watched, known, pic, ids, tags}], islands, loose, links}`.

### Charts (web UI routes)

A country's most played songs (Deezer's own country charts, Apple Music's where Deezer has none) and albums (Apple Music). Needs **Discover** (`music.discover`).

- `GET /api/discover/charts?kind=songs|albums&region=<iso>|world&style=<id>&refresh=1`: `{region, country, style, kind, day, source: deezer|apple|itunes, fetched_at, refreshing, can_save, error, rows: [{rank, title, artist, album, image, deezer_id, apple_id, owned, file_path, move, peak, days_on_chart, days_at_1}]}`. `file_path` is the library file of an owned song. A chart never fetched before is fetched at once (its Deezer calls go ahead of background work) and the answer waits up to 4 s for it; `refresh=1` fetches now (try again). An empty `rows` with `error` and no `refreshing` means the fetch failed. `move` is places up (positive) or down since the day before, `"new"`, `"back"` or null on the first day. `days_at_1` counts the last 14 days. `region` defaults to the profile's; `world` is the whole world, from Deezer. `style` (optional, ids from `regions`) is one style of it: Deezer's genre chart for the world, iTunes' best sellers of that genre for a country. A chart older than 5 hours is fetched again in the background (`refreshing`). Blocked artists are left out.
- `GET /api/discover/charts/regions`: `{regions: [{code, name, deezer}], styles: [{id, name}], region}`.
- `PUT /api/discover/charts/region` `{region}`: the profile's chart country.
- `POST /api/discover/charts/save` `{region}`: keeps the song chart as a mirrored Deezer playlist of this profile's (`{playlist_id}`), blocked artists left out.

### Music news extras (web UI routes)

- `GET /api/discover/news/artist?name=<artist>&alias=<other name>`: `{stories: [{id, title, link, summary, image, published, source}]}`, the newest five about one artist from the last 30 days, any artist (an artist page asks). Empty while news is off. Needs **Use music** (`music.access`); blocked artists are left out.
- `GET` / `PUT /api/discover/news/notify` `{on}`: a notification when a new story is about an artist on this profile's watchlist (stories from the last two days, three per run at most, then one "N more"). Off by default.

### Upcoming concerts (web UI routes)

Concerts in the profile's area by artists it watches, owns, plays (3+ plays in the last year) or is recommended. One Ticketmaster area search (geoPoint + radius, 12 months ahead) per area every 12 h in the background (30 min after a failure, keeping the last good result). Needs **Discover** (`music.discover`) and a Ticketmaster key.

- `GET /api/discover/shows`: `{area: {label, lat, lon, radius_km, country_code} | null, configured, shows: [{id, date, datetime, title, venue, city, region, km, url, image, artist_name, reason, artists: [{name, reason}]}], fetched_at, error, refreshing, events_in_area}`. `reason` is `watchlist`, `library`, `listened` or `recommended` (the closest wins). Blocked artists are left out.
- `GET /api/discover/shows/places?q=<city or postal code>`: `{places: [{label, lat, lon, country_code}]}`. Only `q` is sent to the geocoder (Open-Meteo).
- `PUT /api/discover/shows/area` `{label, lat, lon, radius_km, country_code}` (radius 10 to 400 km), or `{area: null}` to clear. Answers `{area, configured, refreshing}`: `refreshing` is true when the area's search started or was already running. `400` for a point off the map. Saving also refreshes the inbox in the background.
- `POST /api/discover/shows/refresh`: search again now.
- `GET /api/discover/shows.ics?reason=watchlist,library`: the shows as a calendar file. `?id=<show id>` (repeatable) for just those shows.

With an area set, the inbox's `concert` items come from the area search (watchlist, library and listened artists), not the 25-artist lookup, and unread concerts that aren't in it are removed. The inbox waits for a search that's already running instead of starting a second one. The matched artists are read once per profile and kept for 30 minutes.

### Music news (web UI routes)

Stories from music sites' rss and atom feeds, and the ones about the profile's artists. A background worker asks each enabled feed about every 90 minutes (conditional GET; a feed that fails waits 3 h, doubling to 24 h), keeps the headline, a short plain summary, the picture and the link for 30 days, and matches them to each profile's Watchlist, most played artists and library artists (lib2, with aliases). These routes only read what it stored. Needs **Discover** (`music.discover`); the feed routes are admin only.

- `GET /api/discover/news?mode=for-you|top&group=<group>&limit=30&offset=0`: `{stories: [{id, title, link, summary, image, published, source: {id, name, group}, artists: [{name, artist_id, reason: watchlist|played|library, spotify_artist_id?, deezer_artist_id?, itunes_artist_id?}], saved}], has_more, groups: [{id, label, feeds}], failing: [feed names], enabled, refreshing, last_run, admin}`. `for-you` is the stories about this profile's artists, `top` everything; both newest first. `failing` names the enabled feeds whose last check failed (their stories still show). Blocked artists are left out, matched or named in a title. Images go through the image cache.
- `POST /api/discover/news/<id>/save`: keeps a story in the inbox's saved list.
- `GET /api/discover/news/feeds` (admin): `{feeds: [{id, url, name, group, group_label, enabled, builtin, state: ok|failing|off|waiting, fails, error, checked_at, ok_at, stories}], groups: [{id, label, feeds, enabled}], all_groups, enabled, refreshing, last_run}`.
- `POST /api/discover/news/feeds` `{url, name?, group?}` (admin): adds a feed, checked on the worker's next pass. 400 for a non-http(s) url or one already listed.
- `PUT /api/discover/news/feeds/<id>` `{enabled}` (admin). `DELETE /api/discover/news/feeds/<id>` (admin): an added feed and its stories; a built-in one can only be turned off (400).
- `PUT /api/discover/news/groups/<group>` `{enabled}` (admin): every feed in a group.
- `PUT /api/discover/news/settings` `{enabled}` (admin): music news on or off for the server (`news.enabled`). Off, no feed is asked.
- `POST /api/discover/news/refresh` (admin): asks every enabled feed now, past its wait (`{started}`).

Stories about a profile's Watchlist and most played artists also land in its inbox (`GET /api/discover/inbox`) as `artist_news` items, `payload: {url, site, summary, provider: "music-news"}`.

### One music queue (web UI routes)

The web player keeps its music queue where music apps keep theirs (one per profile and device; a browser is a device by its own key). Needs a signed-in profile or a paired device.

- `PUT /api/player/queue` `{device_key, device_name?, track_ids: [library track ids], current_id?, position_ms?}`: this browser's queue of songs. `400` without a `device_key` (8+ characters).
- `GET /api/player/queue/elsewhere?device_key=`: the newest queue another device of this profile left in the last three days: `{queue: {device, changed_at, index, position_ms, rows: [{track_id, track_title, artist_name, album_id, album_title, duration}]} | null}`. Only songs this profile may play.

Music apps also get `getPlayQueueByIndex` / `savePlayQueueByIndex` (`indexBasedQueue`): the queue answers `currentIndex`, so a song in it twice knows which copy plays.

### Original covers (web UI routes)

Before a picked cover or artist photo first replaces `cover.jpg` (each folder of the album) or `artist.jpg`, the file is copied into `art_originals/` beside the music database, once. Later picks never replace it.

- `GET /api/album/<id>/art/original` and `/api/artist/<id>/art/original`: `{kept, kept_at, had_file}`.
- `POST /api/album/<id>/art/revert` and `/api/artist/<id>/art/revert` (admin): put the originals back in their folders, push them to the media server, restore the library's earlier image address, and drop both locks (the art picker's and the library override). `{restored, failed: [{folder, error}], server_updated, image_url}`; `404` when nothing is kept.

### Further out (web UI routes)

Artists two steps from the profile's taste: who its strongest recommendations are like. Needs **Discover** (`music.discover`).

- `GET /api/discover/further-out`: `{artists: [{artist_name, artist_id, spotify_artist_id, deezer_artist_id, itunes_artist_id, musicbrainz_artist_id, image_url, genres, popularity, via: [names], occurrence_count, explanation: {kind: "via", seeds}}], source, refreshing, level}`. The adventurousness dial (`level`) sets the reach: below 0.35 only artists two or more recommendations point to (unless none are), more artists and the less popular first as it rises (8 to 24). Owned, watched, already recommended and blocked artists are left out. Fetched again weekly in the background (`refreshing`), paused while the Similar Artists worker is.

### Mix recipes (web UI routes)

Renewable mixes a profile describes once. Needs **Discover** (`music.discover`). A recipe is `{name, seeds, genres, tags, related_artists, exclude_tags, deep_cuts, year_from, year_to, sounds_like, bpm_from, bpm_to, mix, length, schedule, weekdays, weekday, hour}`:

- `mix`: shares of `library`, `discovery`, `trending`, `new_releases`, `recent`, `charts` (any scale, normalised). The first three are always kept; a newer source only when its share is above 0.
- `exclude_tags`: genres never in the mix, whole words (`metal` takes `black metal`), never loosened to fill it.
- `deep_cuts`: skip the artist's most played song (library), prefer the less popular (discovery).
- `sounds_like`: up to five library track ids. The library's share is then the songs that sound closest to them.
- `bpm_from`, `bpm_to` (30-300): only songs the analysis has a tempo for, so nothing from discovery.
- `schedule`: `daily`, `weekly` or `manual`. `hour` (0-23) applies to daily, and to weekly when `weekdays` (0 Monday to 6 Sunday, several if you like) is set; weekly on a day defaults to 06:00. Server clock. `weekday` is the first of them, and still accepted on its own.
- A recipe needs at least one of seeds, genres, tags, related artists, `sounds_like` or a tempo, or a `recent` or `charts` share.
- Every renewal rests the songs of the last four mixes and lets the artists of the last one wait.

Routes:

- `GET /api/discover/recipes`: `{mixes: [{key, recipe_id, name, recipe, explanation, tracks, counts, replaced, broadened, generated_at, building, playlist_id, sounds}]}`, each renewed when due. `building` is true while a mix you just saved is still being built; `tracks` is what it had until now. Each track's `why` is `{kind, to?}`: `seed`, `similar` or `further` (`to` names the seed), `sound`, `charts`, `new_releases`, `recent`, `library`, `discovery` or `trending`. `playlist_id` is the playlist that renews with it, `sounds` the `sounds_like` songs by name.
- `POST /api/discover/recipes/preview` (recipe body, plus `recipe_id?` and `seed?`): `{mix: {tracks, counts, broadened}}`, saving nothing. Send the same `seed` (up to 40 characters) when you save and the mix that's built is the one that was shown.
- `GET /api/discover/recipes/starters`: `{starters: [{key, line, recipe}]}`, ready-made recipes from the profile's own listening (`discover-weekly`, `release-radar`, `deep-cuts`, `recent-favourites`, `library-blend` once there's listening; `top-charts` always).
- `POST /api/discover/recipes` / `PUT /api/discover/recipes/<id>` (recipe body): save it; `400` with the reason when it isn't a recipe. Answers within a few seconds: `mix.tracks` when the build was quick, else `mix.building: true`, and the list has it when it's done.
- `DELETE /api/discover/recipes/<id>`.
- `POST /api/discover/recipes/<id>/refresh`: build it again now.
- `POST /api/discover/recipes/<id>/keep`: save the current mix as a normal playlist (`{playlist_id}`).
- `POST /api/discover/recipes/<id>/playlist`: keep it as one playlist that renews with it (`{playlist_id}`); again answers the same one, `400` when the mix is empty. `DELETE` stops that, and the playlist stays with the songs it has.

Automation action `refresh_mix_recipes` (`{profile_id?, recipe_id?}`) renews every recipe of the profile it runs as, or one; result `{renewed, failed}`.

### Sounds of your library (web UI routes)

- `GET /api/discover/sound-mixes?refresh=1`: this week's mixes of songs that belong together by sound and style, all from the library. Needs **Discover**. `{mixes: [{key, name, subtitle, about, styles, reason, yours, songs_in_group, tracks}], building, analysed, needed, week}`. Empty while fewer songs than `needed` are analysed, or while the first sorting runs (`building`). `refresh` draws them again.

The mixes for right now (time of the week, eras, best of, rediscover, never played) come with the other Made for you cards.

### Left out of recommendations (web UI routes)

What a profile keeps from shaping its mixes, radio and recommendations. Its plays still count in history, stats and scrobbles. Needs **Discover**.

- `GET /api/discover/left-out`: `{items: [{id, kind, key, name, artist, created_at}]}`, newest first.
- `POST /api/discover/left-out` `{kind: "track" | "artist" | "playlist" | "mix", name, artist?, key?}`: a track needs its `artist`, a playlist its id and a mix its key as `key`. `{id, plays}`: `plays` is how many past plays that leaves out. `404` for a playlist that isn't this profile's or shared with it.
- `DELETE /api/discover/left-out/<id>`: lets it count again, its old plays too.

A play knows where it was started from when `context` on `POST /api/library/log-play` is `{type: "playlist", id}` or `{type: "mix", id: <mix key>}`.

### Smart playlists (web UI routes)

Rules over the library that keep a playlist filled. A smart playlist is a mirrored playlist (`source: "soulsync_smart"`), so rename, delete, sync and cover are the mirrored playlist routes. Always the active profile's own.

- `GET /api/smart-playlists/options`: `{fields: [{id, label, kind, unit, ops}], sorts, limits, playlists, ready, ...}`: everything that can be asked, and what this library has to pick from (genres, decades, file types, how many songs have a tempo). `ready: false` with `progress` (0-1) while the library is read the first time.
- Rules are `{match: "all" | "any", rules: [{field, op, value} | {match, rules}], sounds_like: [track ids, up to 5], sort, reverse, flow, limit (1-1000, 100), per_artist, per_album, seed}`, one level of groups. `sort` picks the songs when more fit than `limit`; `flow` puts the picked ones in an order that flows.
- `POST /api/smart-playlists/preview` (rules): `{tracks (up to 60), total, total_ms}`, saving nothing. `waiting: <progress>` while the library is read. A rule that can't be run is `400` with the reason.
- `POST /api/smart-playlists` `{name, rules, live?}`: `{playlist_id, changed, count, added, removed}`.
- `GET /api/smart-playlists/<id>`: `{id, name, track_count, rules, live, checked_at, changed_at, problem, sounds_like}`.
- `PUT /api/smart-playlists/<id>` `{name?, rules?, live?}`. `live: false` leaves it as it is.
- `POST /api/smart-playlists/<id>/refresh`: check it now, even one that's off.

Automation action `refresh_smart_playlists` (`{all_profiles?}`, admins) checks them, and renews the mixes kept as playlists that are due. A built-in automation runs it hourly.

### Changing playlists (web UI routes)

Several songs of a playlist at once, and everything about a playlist that isn't its songs.

- `POST /api/user-playlists/<id>/tracks/batch` `{action: "remove" | "top" | "bottom" | "copy" | "move", songs: [{position, key}], to?, allow_duplicates?}`: up to 20,000 songs in one change. `key` is the song's own (`key` on `GET /api/player/playlists/<id>`), so a list that changed meanwhile never loses the wrong one. `copy` and `move` need `to`, the other playlist's id; a song that's already there is left out unless `allow_duplicates`. Answers `{songs: [{position, outcome}], counts: {<outcome>: n}, track_count, undo, to?: {id, name, track_count}}` with the outcomes `removed`, `moved`, `copied`, `already_there`, `gone` and `hidden`. Copying needs any role on the playlist, the rest needs `editor`.
- `POST /api/user-playlists/undo` `{undo: <token>}`: puts all of that change back, `{playlists: [ids]}`. A token works for half an hour, once, for the profile that made the change; `409` when the playlist changed since.
- `POST /api/player/playlists/<id>/pin` `{pinned: true | false}`: keep one at the top of this profile's lists. `{pinned, position}`.
- `PUT /api/player/playlists/order` `{ids: [...]}`: this profile's own order. Part of a list is fine, the others keep their places. `DELETE` (with `ids`, or without for all) goes back to the usual order and keeps the pins. Paired devices may use these three.
- Folders, each profile's own: `GET /api/player/playlists/folders` lists them (`{folders: [{id, name, parent_id}]}`), `POST /api/player/playlists/folders` `{name, parent_id?}` makes one (`{folder: {id, name, parent_id}}`), `PATCH /api/player/playlists/folders/<id>` renames or moves it, `DELETE` takes it away and leaves what was in it where the folder stood. `PUT /api/player/playlists/<id>/folder` `{folder_id: 3 | null}` puts a playlist in or takes it out. `GET /api/player/playlists` has `folders` next to the lists, and every playlist says its `folder_id`. Paired devices may use these too.
- `pinned` and `position` are on every playlist of `GET /api/mirrored-playlists` and `GET /api/player/playlists`; the order they arrive in doesn't change. To show a person's own order: `liked` first, then the pinned ones by `position`, then the ones without a `position` as they come, then the rest by `position`.
- `source_problem` on the same rows (and on one playlist) is `null`, or why its service won't hand it over: `{kind: "gone" | "private" | "hidden" | "refused" | "signed_out", text, detail, since, next_look}`.
- `POST /api/mirrored-playlists/delete-preview` `{ids: [...]}` (up to 500): what deleting these with their files would take. `{allowed: true, songs, bytes, kept, reasons: {other_playlist, liked, library, busy, unsure, likes_unknown}, checking, token}` for an admin, `{allowed: false}` for anyone else. `checking` means the media server is still being asked what people like: ask again.
- `DELETE /api/mirrored-playlists/<id>?files=<token>` and `files` on `POST /api/mirrored-playlists/batch-delete`: delete the files of that preview too, `files: {deleted, bytes, failed, running}` in the answer. `409` when the list is out of date, and nothing is deleted then. Without `files` they work as they always did.
- `POST /api/library/v2/playlists-holding` `{track_ids | album_ids | artist_ids: [...]}` (admins): which playlists would lose a song with these. `{playlists: [{id, name, songs}] (this profile's, up to 50), total, others, partial}`.
- `POST /api/library/track/<id>/redownload/start` with `auto: true` instead of a `candidate` finds another copy by itself, never one the song already came from. One at a time for a song (`409`), and replacing a file of the shared library is an admin's (`403`).

### Blocked genres (web UI routes)

Genres a profile never wants recommended. Discover's shelves, mixes, recipes, stations and generated playlists skip music of a blocked genre or its sub-genres (whole words: `metal` takes `black metal`, never `metalcore`). Music you own is never hidden, and playlists made from your own listening keep theirs. An artist's genres come from the library, else from the discovery pool and the similar-artist cache. Needs **Discover** (`music.discover`).

- `GET /api/discover/genre-blocks?suggest=1`: `{genres: [...], suggestions: [...]}`. `suggestions` (with `suggest`) are the genres your library uses most.
- `POST /api/discover/genre-blocks` `{genre}`: block it (case doesn't matter, a repeat is a no-op). `{genres}`. `400` without a genre.
- `DELETE /api/discover/genre-blocks?genre=<name>`: unblock it. `{removed, genres}`.

### Background work (web UI routes)

What SoulSync works out in the background (song analysis, loudness, intros and credits, video preview thumbnails, enrichment) and when. Admins only.
- `GET /api/background-work/live`: `{mode, pressure: {cpu, background_cpu, foreground_cpu, free_memory, playing, transcodes, cpu_transcodes, stalled_ago, stall_kind: player|game|null, games, holders}, lanes: [{key: music|video|enrichment, title, active, lead, jobs: [{key, label, state: working|waiting|paused|idle|off, why, done, total, eta_s, verb, item: {title, subtitle, art}}]}]}`. `foreground_cpu` is the machine's CPU minus this work. `why` says in plain words why a job waits (a stream converting on the CPU, a game streaming, a scan, the night window, files that can't be reached). `games` counts the game sessions emulating on the server: while one streams, heavy and medium work (analysis, intros, thumbnails, loudness, the library preparation's tag reads) waits in every mode but `always`, and enrichment keeps going. A game that reports emulating under 90% of its frame rate holds heavy work off for 2 more minutes, like a buffering player (`stall_kind: game`). `done` and `total` can be up to 45 seconds old: counting a whole library on every poll was too slow.
- `POST /api/background-work/<music|video>/pause` and `/resume`: every job in that lane. Enrichment keeps its own controls.
- `GET /api/background-work/settings`: `{mode, thumbs: {location, folder, fallback_path, reserve_pct, reserve_gb, cap_gb}, music: {enabled, write_tags}, libraries: [{id, name, kind, mode, videos, est_bytes, free_bytes}]}`. A YouTube row (`id: null`) comes first when there are YouTube videos.
- `PUT /api/background-work/settings` with any of `{mode: smart|idle|night|always, location: beside|data, folder: <full path or "">, youtube: off|new|played|all, music_enabled, music_write_tags: off|new|all}`. A bad value is refused (`400`) before anything is saved.
- A video library's previews: `PUT /api/video/libraries/folders/<id>` `{options: {preview_thumbs: off|new|played|all}}`. Switching a library (or the job) off ends a video that's being made: its ffmpeg is stopped, the keyframes-only retry isn't started, and it isn't counted as a failure.
- A player heartbeat (`POST /api/player/presence`) may carry `buffering: true` when the player ran dry (not on a seek): heavy work pauses for two minutes.
- Auto quality: `GET /api/player/playable/<type>/<id>?q=auto` with what the player can do: `max_h` (screen height in real pixels), `codecs` (comma list: h264, hevc, av1, vp9), `hdr` (1/0), `dec_h` (the tallest it decodes, a 1080p TV: 1080), `kbps` (measured speed to the server) and `cap` (`2160p`/`1080p`/`720p`/`480p` after stalling). With `hevc` in `codecs` and a GPU that makes HEVC, conversions are HEVC and the rungs start at 2160p (20 Mbps, so a measured 27 Mbps or more); otherwise they start at 1080p. The answer carries `auto: {file_id, item_id, height, quality, converts, why}`, plus `{codec, out_height, hdr, loses_quality}` when it converts, and plays the copy picked (possibly another library's row). When converting a 4K file would be needed and the admin's rule is never, or ask and the conversion loses something (a smaller picture, or its HDR gone; a 4K HEVC conversion with HDR kept loses nothing and isn't asked about), the answer is `{success: true, needs_choice: {message, reason, quality, height, item_id, options: [convert, original, get_copy], copy: {library_id, library}, never}}` with no url; ask again with `confirm4k=convert` or `confirm4k=original`. Under never, `confirm4k=convert` is refused too. The profile's access to the title is checked before anything about it is asked.
- `GET /api/player/speedtest?bytes=<n>`: `n` random bytes (at most 8 MB, never cached) for the player to time.
- The admin's 4K rule: `PUT /api/player/converting/settings` `{four_k: ask|allow|never}` (in its `GET` too). Under never a 4K picture is never converted: a fixed `q=1080p|720p|480p` on a 4K file, or one that can't play as it is, answers `403 {error: "no_4k_conversion"}` on playable and on `/api/player/transcode` alike. Only the sound may still be converted.
- `POST /api/analysis/track/<id>` (analyse one song now) runs at once, never paused by the background work governor. `GET /api/analysis/track/<id>` now also carries `bpm_source` and `key_source` (`tag`, `metadata` or `analysis`), `bpm_confidence`, `key_confidence`, and the analysis's own `analysis_bpm` / `analysis_key`.
- `GET /api/analysis/tracks?ids=1,2,3`: batch-fetch analysis rows (up to 200 tracks) with `duration_s`, `bpm`, `musical_key`, `camelot`, `peak_db`, `leading_silence_s`, `trailing_silence_s`, `mix_in_s`, `mix_out_s`, and `waveform` for the player seek bar and AutoMix.
- `GET /api/player/music/endless/<track_id>`: where a song can go on from itself, for the Endless repeat: `{ready: true, suited, why, beat, last, jumps}`. `jumps` are `[at, to, fade]` in seconds, `last` is the final way back (past it the song would end), `beat` the length of one. `{ready: false}` while it's worked out the first time: ask again in a moment. Not `suited`: `why` is `short` (under 40 s), `long` (over 10 minutes), `no_beat`, `nothing_alike` or `unreadable`. Needs `music.access`; a song this profile may not play is refused.
- `GET /api/player/music/blend/<from>/<to>?mode=dj|smart_fades&longest=12&from_db=0&to_db=0`: the sound between two songs, as a flac any player can put between the two. `{ready: true, kind: "beat"|"fade", why, id, url, stream_url, rate, seconds, out_s, lead_s, over_s, own_s, in_s, beats, tempo, from_bpm, to_bpm}`; `{ready: false}` while it's made (a few seconds): ask again in a moment. Leave the first song at `out_s`, play the piece, go on in the second at `in_s`: both joins are the same samples on either side. Its first `lead_s` are only the first song and everything after `own_s` is only the second, so a player that can't join exactly may cross over anywhere in there. `beat`: the second song's beats and bars lie on the first one's for `beats` beats (up to 6% of tempo is made up, the pitch stays), the bass changes hands halfway, and after that the second song eases back to its own tempo. `fade`: a plain one, with `why` for dj: `no_beat`, `tempo`, `loose` (drummers too far apart) or `short`. `{ready: true, kind: "none", why}`: nothing goes between them, the next song just starts (`album`: they run into each other on the record; `not_analysed`, `short`, `unreadable`). `longest` is the most seconds they overlap (1.5 to 16); `from_db` and `to_db` turn each song up or down, so an evened-out loudness stays even. Needs `music.access` and both songs playable for the profile, also when the piece itself is played (item type `blend`).
- `GET /api/player/beatmap/track/<track_id>`: the beats of a song, for a rhythm game: `{version, track_id, bpm, offset, duration, beats, sections, onsets, parts, separation, source}`. `bpm` and `offset` (seconds to the first beat) are the even grid that fits the whole song best and `beats` is that grid written out; a song whose tempo wanders has none that fits everywhere. `sections` are `{t, e}` with the energy `e` from 0 to 1, `onsets` the legacy 3-band hits in `low` (20 to 200 Hz), `mid` and `high` (from 2.5 kHz), in seconds. `parts` (version 2) are the instruments: `drums` (`kick`, `snare`, `hat` as `[t, strength]` pairs, `strength` from 0 to 1 next to the loud hits of that part) and `bass`, `vocals`, and `lead` (`[t, strength, pitch, hold_s]` tuples with the pitch from 0 to 1, an octave as wide as the next, and how long the note is held). `separation` says where the parts come from: `hpss` tells them apart by their sound in the whole song, `demucs` takes them from the really split one. The first answer is `hpss`, unless Sample Studio has split the song already. When the server has the song splitter's model (separating one song in Sample Studio gets it), songs up to 7 minutes are split in the background afterwards, one at a time and only while nobody needs the computer: ask again on the next play. Only `parts` and `separation` change then, the beats stay. `SOULSYNC_BEATMAP_DEMUCS=1` gets the model (166 MB) for this alone, `0` turns the splitting off. Worked out the first time it's asked for (a few seconds) from the first 10 minutes, then kept. `source: "bpm"` is a plain grid without onsets, for a song this server can't read right now: don't keep that one. Paired devices may ask, and a visitor of a listening party for the songs in it. Needs `music.access`.
- `POST /api/analysis/automix/plan` `{current_track_id, next_track_id, mode?: "off"|"smart_fades"|"dj", max_fade_s?}`: computes a transition plan (`{transition: {mode, kind, mix_out_s, mix_in_s, fade_s, tempo_ratio, tempo_matched, phrase_beats, camelot_score, reason}, current_analysis, next_analysis}`). Consecutive tracks from the same album or zero-silence live/concept album segues always return `kind: "gapless_album"` with `fade_s: 0`. In `dj` mode, tempo matching is capped at ±6% (including half-time and double-time) and phrase-aligned to 8 or 16 beats.
- `POST /api/analysis/automix/flow` `{track_ids: [...], seed_track_id?}`: reorders up to 200 queue tracks for smooth transitions using sonic embeddings, Camelot key compatibility, and BPM proximity, while pinning `seed_track_id` (or the first track) at index 0. Returns `{track_ids, metrics: {total_count, analyzed_count, avg_camelot, avg_bpm_delta}}`.

### Your Year extras (web UI routes)

Everything reads the same twelve-month window and listening pile as `GET /api/stats/year`.

- `GET /api/stats/year` now also has `days` (`[{date, plays, minutes}]`, every day with music), `streak` (`{days, start, end}`, the longest run), `top_genres` (`[{genre, plays, share}]`, from the library's artists) and `peak_day.minutes` / `peak_day.top_artist`. A year cached before these arrives without them until the worker rebuilds it.
- `POST /api/stats/year/playlist` `{size: 50 | 100}`: the year's most played songs into this profile's user playlist "Your <year>". Saving again updates the same playlist. `{id, name, track_count, created}`; `400` when nothing was played.
- `GET /api/stats/year/soundtrack`: `{tracks}`, up to three of the year's top songs that are in the library with a file, in the player's queue shape plus `start_ms` and `duration_ms`.
- `GET /api/stats/year/banner`: `{show, year}`, true from Dec 1 to Jan 15 when there is a year to show and this profile hasn't hidden it. The first time it shows, the profile gets one notification. `POST /api/stats/year/banner/dismiss` hides it until next season.

### Update file locations (web UI routes, admins only)

After the music library folder moves, these point the library's file records at where the files are now. Files are never touched, and the media server's own path for a file is never changed. One job runs at a time, in the background.

- `POST /api/library/file-locations/preview`: check every record, write nothing. The finished result (on `/status` as `preview`) has `counts` per outcome (`repoint`, `present`, `not_found`, `ambiguous`, `different_file`, `unverified`, `outside_library`, `partial_match`, `claimed`, `old_root_live`) and `groups`: `[{old_root, new_root, count, examples}]`.
- `POST /api/library/file-locations/apply` `{groups?: [{old_root, new_root}]}`: move the records, every one checked again; `groups` limits it to those folder pairs. An interrupted apply continues in the same run.
- `GET /api/library/file-locations/status`: `{status, action, checked, total, result, preview, error, runs}`. `runs` lists recent runs, manual, from library scans and from folder watching (`kind`: `manual`, `scan`, `watch`), with `id`, `kind`, `status`, `repointed` and `groups`.
- `POST /api/library/file-locations/runs/<id>/undo`: put a run's records back. A record changed since is left as it is. `POST /api/library/file-locations/stop` stops the running job.

### Removed library folders (web UI routes, admins only)

A music folder taken out of Settings on purpose (#2827). The scan never confirms files under a folder that isn't reachable, because that looks like a dropped mount; these let a person say the folder is gone. A folder still in Settings (or inside one) is refused with `409` and `configured: true`, and files under a folder still in Settings are never in scope. Nothing on disk is touched. One job at a time, in the background.

- `GET /api/library/removed-folders`: `{folders: [{root, files, tracks, example}]}`, folders the live records point into that aren't in Settings and aren't on disk (a folder whose files are all found elsewhere is a move, see Update file locations).
- `GET /api/library/removed-folders/count?root=`: `{root, files}`, live records under a folder, counted as if it were already out of Settings. No disk reads.
- `POST /api/library/removed-folders/preview` `{root}`: read only. The result (on `/status`) has `files`, `tracks`, `open_files`, `already_missing`, `still_there`, `unavailable_files`, `unavailable_tracks`, `copy_elsewhere_tracks`, `twins_to_fold`, `lost_tracks`, `reacquire_tracks`, `released_tracks`, `redownload_deleted` and `examples`.
- `POST /api/library/removed-folders/reconcile` `{root}`: every active or suspected file under the folder goes through the library rescan with the outage guards answered: a file that's there stays, a moved one is followed, one clear twin elsewhere is folded onto, the rest is confirmed missing. The wanted mirror then runs for the tracks that changed. Result: `{root, checked, confirmed, still_there, repointed, folded, released, tracks_changed, wishlist_updates, stopped}`.
- `GET /api/library/removed-folders/status`: `{status, action, root, checked, total, result, error}`. `POST /api/library/removed-folders/stop` stops a running job between batches.

### Live folder watching (web UI routes, admins only)

- `GET /api/library/folder-watch`: `{enabled, running, live_available, watching, last_change, last_change_folder, pending, poll_minutes, roots}`. Each root: `{path, kind: "library"|"import", setting: "auto"|"live"|"polling"|"off", mode: "live"|"polling"|"off", reason, note, reachable, poll_minutes, last_change, last_check, changes, pending}`. Times are Unix seconds. `live_available` is false when the `watchdog` package is missing (every folder is then polled).
- `POST /api/library/folder-watch/refresh`: read the settings again now (after a save), then the same answer.

Settings: `library.watch_folders` (default true), `library.watch_poll_minutes` (15), `library.watch_root_modes` (`{folder: mode}`), `library.watch_max_live_folders` (100000). A change reaches open pages as the `library:changed` socket event.

### Torrent hardlinks (web UI routes, admins only, #2763)

- `GET /api/video/organization/hardlinks`: `{success, last}`. `last` is what the last torrent import did, or null before one: `{ok, message, download_dir, library_dir, download_mount, library_mount, error, errno, at}`. A copy because the folders are on two mounts says `Hardlinks aren't possible here: <download path> and <library path> are on different mounts. Mount a common parent folder into the container.`
- `POST /api/video/organization/hardlinks/check` `{download_dir?}`: makes a real hardlink from each download folder (the one typed, the last torrent's, the path mappings) into each video library folder (main, 4K, additional and custom libraries) and removes only the files it made. When every pair links, that passing check becomes `last`, so the copied-not-linked health warning clears. `{success, ok, results: [{ok, message, download_dir, library_dir, download_mount, library_mount, error}]}`; `success: false` with `error` when there is no download folder to test.
- A video download row's `import_note` (JSON) says how its file went in, `{transfer: "hardlink"|"copy"|"move", transfer_note}`, and for a pack what went where (#2764): `pack: {episodes, specials, failed, movies: [{file, title, year, dest}], extras: [{file, dest}], needs_hand: [{file, why}], not_placed: [{file, why}]}`.

### Holiday music (web UI routes, #2332)

- `GET /api/library/v2/holiday/<artist|album|track>/<id>`: `{holiday, decided_by: "track"|"album"|"artist"|"auto", override: true|false|null, detected, scope, season: {mode, season_start, season_end, write_tag, in_season, allows_holiday, shows_holiday_mix}}`.
- `POST` the same `{holiday: true|false|null}` (admin): on, off, or automatic (null removes the hand flag). Flags are kept by artist, album and track names, so a rescan or a retag never undoes them.
- `GET /api/library/v2/holiday/overrides`: every hand flag, newest first.
- `GET /api/library/v2/albums?holiday=only|hide`: holiday albums only, or none (half or more of an album's owned tracks are holiday music).

Settings: `holiday_music.mode` (`season` default, `always`, `never`), `holiday_music.season_start` (`11-15`), `holiday_music.season_end` (`01-06`), `holiday_music.write_tag` (false). Out of season, every Discover track list, personalized playlist, radio, recipe mix, the player's rows and a Subsonic app's `getRandomSongs` leave holiday songs out; the personalized kind `holiday_mix` is the in-season Holiday mix.

Rotating personalized playlists (#2351): `PUT /api/personalized/playlist/<kind>[/<variant>]/rotating` with `{"rotating": true|false}` marks one of your personalized playlists rotating (answers `{success, rotating, cleaner_turned_on}`; turning it on turns the Expired Download Cleaner on). `GET /api/personalized/playlists` and `GET /api/personalized/playlist/<kind>[/<variant>]` say `rotating` per playlist. The Personalized playlist pipeline automation's `rotating` config sets it on every playlist the automation syncs, each run.

### Secondary library (web UI routes, #2332)

- `GET /api/secondary-library` (folders in `libraries` and `checks` are left out for anyone but an admin): `{rules: {enabled, path, name, match_holiday, genres, album_titles, active, problem}, check: {checked, hidden, server, folder, files_on_disk, server_sees}, libraries: [...], checks: {id: check}}`. `check` is the secondary library's last check, after a scan. `libraries` is every library in the order they are asked, the secondary one first (`id: "secondary"`); the others add `keywords` and `unmatched`. `checks` is each library's last check by id.
- `POST /api/secondary-library/check` (admin): check now whether the media server returns any of each folder. `{check, checks}`.
- `POST /api/secondary-library/move` (admin): `{apply: false}` (default) previews; optional `library` (an id from `libraries`, the secondary library by default). Lists only the albums that library takes: an album an earlier library matches is that one's. Returns `{id, name, folder, items: [{album_id, title, artist, why: "holiday"|"genre"|"album title"|"keyword"|"unmatched", action: "move"|"exists"|"shared folder", src, dst}], to_move}`. `{apply: true, album_ids: [...]}` moves: `album_ids` is required and every id must be one the preview lists as `move` right now, or nothing moves and it answers 409. The move runs in the background: `202 {job: {state: "running", library, done, total}}`, 409 while another move runs. A move asks the media server to rescan. An unknown or off library answers 409. Across drives each album is copied into `.<album>.soulsync-moving` beside its destination, checked file by file, renamed into place, repointed, then the source files that were copied are deleted (the folder is renamed to `.<album>.soulsync-old` first). Each step is kept in `lib2_library_moves`; at startup a move cut short is undone before the repoint and finished after it. A failed copy removes only what it wrote. While an album moves, a download of it is filed in the library it moves to. Files that arrived or changed in the old folder during the move stay there: `left` counts them, and each item lists them in `left`. Old files that could not be removed yet (open in another program, or a folder Windows would not rename) are counted in `pending` and listed per item; the journal stays at `deleting` and the removal is tried again at the next start, after each media server scan and before the next move, never while one runs (a lock held per album keeps recovery off a live move). A retry deletes exactly the files the catalogue was pointed at, saved in the journal, and never an old file an active `lib2_track_files` row names again (a scan took it back): that one is left.
- `GET /api/secondary-library/move` (admin): the last move job, `{job: {state: "idle"|"running"|"done"|"error", library, done, total, result: {items, moved, skipped, failed, left, pending, error}}}`.

Settings: `library.secondary_enabled` (false), `library.secondary_path`, `library.secondary_name` (`Holiday`), `library.secondary_match_holiday` (true), `library.secondary_genres`, `library.secondary_album_titles` (words split by `|` or commas). Matching downloads headed for the shared folder are filed under the secondary folder with the same naming template; an album already in the library stays where its files are. The folder is added to `library.music_paths` and counts as owned for the server-scoped ownership checks.

More libraries: `library.extra_libraries` (`[]`), a list asked after the secondary library, in order, the first match wins. Each entry: `{id, enabled, name, path, genres, keywords, unmatched, match_holiday}`. `genres` match a whole genre or one of its parents in the genre tree (#2373, `genre_whitelist.parents` included), never part of a word; `keywords` are whole words in the album title, album artist or a genre; `unmatched: true` takes downloads matched only from their file tags or filed under Unknown Artist, and owned albums with no provider id on the album or its tracks once the configured primary source (`metadata.fallback_source`) and MusicBrainz both recorded `not_found` in `lib2_provider_attempts`, with no `matched`, `manual` or `error` attempt from any source. A folder that is, holds or sits in the main library folder, a profile's own library, `library.audiobooks_path`, `lidarr_download.transfer_path`, `soulseek.download_path`, `import.staging_path` or an earlier library that is on leaves that library off (`problem`). `POST /api/settings` answers 400 when `extra_libraries` is not a list of up to 20 entries with those fields and types, or repeats an id (or uses `secondary`). Every folder that is on is routed, owned, swept, added to `library.music_paths` and checked after a scan the same way as the secondary one.

### Library coverage and folder overrides (web UI routes, admins only)

How much of the media server's music SoulSync can read directly, folder by folder. Each folder is sampled (up to 40 real files, opened and size-checked), never scanned whole.

- `GET /api/library/coverage`: the last check, or a new one when there is none. `?refresh=1` always runs a new one. `{server, folders_from: "server"|"inferred", relative_paths, total_tracks, outside_folders, reachable_tracks, reachable_pct, docker, folders}`. Each folder: `{library, server_folder, tracks, local_folder, found_by: "override"|"same"|"learned"|"suffix"|null, status: "covered"|"partly_covered"|"not_library"|"not_mounted", library_folder, library_parts, volume_example (Docker, not mounted), sampled, readable, readable_pct, reasons: {reason: count}, examples: [{server_path, local_path, reason, why}], reachable_tracks}`. Reasons: `ok`, `not_mounted`, `missing`, `permission`, `size`, `unreadable`, `not_a_file`, `not_library`. Navidrome doesn't say which folders it uses, so its folders are worked out from its track paths (`folders_from: "inferred"`); `relative_paths: true` means Report Real Path is off.
- `POST /api/library/coverage/folder` `{server_folder, local_folder?, library?}`: one folder, checked now. With `local_folder` it is checked as if SoulSync saw it there; nothing is saved.
- `POST /api/library/coverage/check-path` `{path}`: `{exists, is_dir, readable, entries, sample, library_folder}` for a typed folder.

### Games: requests, issues and managing a game

- `POST /api/games/title/wishlist` follows `games.get`: on Require approval it answers `{requested: true, already, request_id}` and files a `game` request (approve/decline through `/api/requests/media/<id>/...`; approving wishlists the game and searches now); on Requests off it's 403.
- `GET|POST /api/games/issues`, `GET|PUT|DELETE /api/games/issues/<id>`, `POST /api/games/issues/<id>/comments`, `POST /api/games/issues/bulk`, `GET /api/games/issues/counts`, `GET /api/games/issues/categories`: the music `/api/issues` contract for games. `entity_type` is `game`, `entity_id` the catalog game id; categories `wont_start`, `controls`, `performance`, `graphics`, `saves`, `wrong_game`, `discs`, `wrong_metadata`, `other`.
- `POST /api/games/library/<game_id>/remove` `{delete_files}` (admin): takes an owned game (every disc of a set) out of the library; with `delete_files` its files and a set's `.m3u` are deleted. Saves are kept. 409 while it's being played.
- `POST /api/games/library/<game_id>/redownload` (admin): deletes its files, wishlists it and searches now.

### Server comparison (web UI routes, admins only)

SoulSync next to the active media server (Tools → Server Comparison). Counts a server can't give are listed in `unavailable`, never sent as 0. Every comparison is kept (30), and a deep scan or full refresh keeps SoulSync's side before and after (`kind`: `manual`, `deep_before`, `deep_after`, `full_before`, `full_after`).

- `GET /api/library/reconcile`: `{server, latest, history, notes, census, job}`. A snapshot: `{at, server, kind, soulsync: {measured_at, artists, albums, tracks, tracks_with_file, tracks_linked, tracks_unlinked}, server_side: {measured_at, artists, albums, tracks, unavailable, error} | null}`.
- `POST /api/library/reconcile/compare`: both sides now; `{snapshot}`.
- `POST /api/library/reconcile/census` / `GET .../census`: read every track the server has (id, path, size, names) into `server_census.db` beside the library database, in the background. `{census: {finished_at, tracks} | null, job: {running, read, error}}`.
- `GET /api/library/reconcile/unlinked?offset=&limit=&q=&folder=`: SoulSync tracks with a live file and no link to the server. `{total, items: [{track_id, title, artist, album, path, size, file_state}]}`.
- `GET /api/library/reconcile/server-only?offset=&limit=&q=`: the server's tracks (per the census) SoulSync has no link to.
- `POST /api/library/reconcile/propose` `{track_ids}` (up to 500): what each is on the server. `status`: `confident` (the same file: artist folder, album folder and file name, or file name and byte size; or one track with the same artist, album and title), `ambiguous` (more than one could be it), `none`. 409 when the server hasn't been read yet.
- `POST /api/library/reconcile/link` `{pairs: [{track_id, server_id}]}`: writes the link for each pair a fresh proposal still calls confident for that very server track; the rest are skipped. Files, metadata and other servers' links are untouched, and a second run writes nothing. `{linked, skipped, unresolved, failed, errors}`.
- `GET /api/library/path-mappings` `?media_type=music|video`: folder overrides, `[{id, media_type, server_kind, server_prefix, local_prefix, enabled, verified_at, verify}]`.
- `POST /api/library/path-mappings` `{server_prefix, local_prefix, media_type?: "music", server_kind?: "", this_server?: bool}` adds one (the same server folder saves over itself); `PUT /api/library/path-mappings/<id>` changes one; `DELETE` removes it. `this_server: true` limits it to the active media server.
- `POST /api/library/path-mappings/<id>/verify`: samples the files under it and stores `verify` and `verified_at`.

An override renames a folder: "the server's `/data/music` is `/music` here". It never gives SoulSync access to a drive. Every server path SoulSync turns into its own asks the overrides first (the longest matching server folder wins, Windows paths compare without case), then the mounts it learned itself, then the trailing-folder match against its library folders. An override whose folder is missing is skipped, so it never hides a file.

### Use a file I have (web UI routes, admins only)

Fill a wanted or missing track from a file you already have instead of downloading it, or put one in place of the file a track has (`replace`). The file comes from the browser's computer (`upload`), from the library (another track's file) or from a configured folder: the library folder (`soulseek.transfer_path`), `library.music_paths`, the import folder (`import.staging_path`) and the downloads folder (`soulseek.download_path`). Nothing outside those folders is read: every path is resolved (symlinks too) and refused with 403 when it lands outside them.

- `GET /api/library/v2/use-file/browse` `?path=`: without `path`, the folders `{roots: [{key, label, path, name, read_only}]}`; with one, `{root, path, parent, read_only, dirs: [{name, path}], files: [{name, path, size}], truncated}` (audio files only, 400 entries at most).
- `GET /api/library/v2/use-file/search?q=`: audio files whose name or folder holds every word, `{files: [{name, path, folder, size}], truncated}` (60 at most, bounded in time on a big library).
- `POST /api/library/v2/use-file/upload` (multipart: `upload`, 16 to 64 hex characters you make up, `name`, `size` of the whole file, `offset` of this piece, `piece`): one piece of a file, in order. `{received, done}`. Sending a piece again writes over it. The file waits in the data folder (`own_files`) until it's linked, dropped, or six hours old. 1 GB at most; `507` when the disk has no room.
- `DELETE /api/library/v2/use-file/upload/<upload>`: throw it away.
- `POST /api/library/v2/tracks/<id>/use-file/check` `{path}`, `{source_track_id}` or `{upload}`, and `replace?: false`: changes nothing. Fingerprints the file with AcoustID against the track and says what linking would do: `{plan: "relink"|"import"|"link_in_place", read_only, folder, verdict: "match"|"unsure"|"mismatch"|"unchecked", heard: {title, artist, score}, message, needs_override, target, file: {path, name, format, bitrate, sample_rate, bit_depth, duration_ms, size, tags}, duration: {delta_s, close}, source_track_id?, move?}`. `move` is the slot-move preview (`/move-into/preview`) for a relink. A file the library already knows is always a relink. A track that has a file answers 409 `{code: "has_file"}` unless `replace: true`, which adds `replaces: {name, path, format, bitrate, sample_rate, bit_depth, duration_ms, size, better}` (`better`: the quality profile ranks the new one higher) and only works with a file that would be imported.
- `POST /api/library/v2/tracks/<id>/use-file` `{path | source_track_id | upload, use_anyway?: false, keep_original?: false, replace?: false}`: links it. A relink moves the library track's file into this slot (the slot move: tags rewritten, filed by the naming template, the old row folded in, no copy). An import runs the file through the normal import pipeline as this exact track (tags, template, catalogue row); the original is removed after the import lands unless `keep_original`. A file in a read-only folder (`library.read_only_paths`) is linked where it is: no tags, no move. A `mismatch` without `use_anyway: true` is refused with 409 `{code: "needs_override"}`. The wishlist entry is withdrawn and the media server is asked to rescan. With `replace: true` the old file goes to the deleted files like an upgrade's, whichever of the two is better. Answers `{plan, track_id, final_path, read_only, verdict, overridden, kept_original?, replaced?}`.
- `POST /api/library/v2/use-file/wishlist-target` `{wishlist_track_id}`: the library track behind a wishlist row, made the way a wishlist add makes one when the row has none. `{track_id}`.

### Files as the source of truth (web UI routes, admins only, #2794)

Nothing here writes to a file.

- `POST /api/repair/findings/<id>/fix` `{fix_action: "use_file_tags"}` on a `library_retag` finding: the Library takes the file's title, track and disc number, album, year and genre (saved as manual edits, reason `file tags`), the same as `POST /api/library/v2/<albums|artists>/<id>/use-file-tags` for one track. A track whose tag names another album is moved there in the library. `{success, action: "used_file_tags", message}`; `success: false` when the Library already says what the file says for those fields (artist names are not taken: dismiss the finding to keep the file as it is).
- `POST /api/repair/findings/<id>/fix` `{fix_action: "index"}` on an `orphan_file` finding: the file is added to the library where it is, its identity from its own tags (album artist, artist, album, title, numbers, MusicBrainz release id), through the library scan's writer. Only for a file in a music library folder (the library's own folders or `library.music_paths`); anything else answers `success: false` and stays an orphan. `{success, action: "indexed_in_place", message}`.

### YouTube on the files search and daily shows' scene names (#2795, #2797)

- `POST /api/search` (the files search) with `source: "youtube"`: YouTube Music catalog hits first, then plain YouTube videos the catalog doesn't list, each video once (#2795). The video search only runs when the catalog answered; an empty catalog already falls back to it.
- Video episode searches for a show whose series type is `daily` (#2797): the Prowlarr `tvsearch` sends newznab's daily form (`season` = the air year, `ep` = `MM/DD`) with `tvdbid` and `tmdbid`, and a text search per short scene name (`Jimmy Kimmel 2026.12.15` for Jimmy Kimmel Live!). A release under a short name is accepted only with the exact wanted air date and the whole short name as its title.

### A movie or episode file I have (web UI routes, admins only, #2793)

"I have this" on a title's page, for a file SoulSync hasn't indexed. **Locate** adds a file that sits in one of your video library folders (main, 4K, anime, additional, custom and mapped library folders) as this title where it is: nothing is renamed, moved or copied. **Import** runs a finished file from the video import folder or a download folder (`soulseek.download_path`, `usenet_client.completed_path`, `download_source.usenet_download_path`) through the download importer as this title: naming template, upgrade rules, subtitles, history. Every path is resolved (symlinks and `..` too) and refused with 400 when it lands outside those folders.

- `GET /api/video/import/locate/browse` `?kind=movie|show&purpose=locate|import&path=`: without `path`, the folders as `dirs: [{name, path, reachable}]`; with one, `{path, parent, roots, dirs: [{name, path}], files: [{name, path, size}], truncated}` (video files only, 500 entries at most).
- `POST /api/video/import/locate/preview` `{kind, purpose, tmdb_id, path, season?, episode?, library?}`: changes nothing. `{path, file: {size, quality, resolution, source, codec}, guess: {season, episode, title, year}, season, episode, copies: [{path, size, quality}], owner, warnings, blocked, plan?, libraries?}`. `blocked` says why it can't go ahead (the file belongs to another title, is already this one, or is being imported). For an import, `plan` is what the importer would do: `{action: import|upgrade|reject, reason, dest, replaces}`; a `reject` (not better than the copy you have) is blocked, an `upgrade` warns that it replaces your copy (it goes to the recycle folder).
- `POST /api/video/import/locate/register` `{kind, tmdb_id, path, title?, year?, season?, episode?}`: the file becomes this title's (or this episode's) copy where it is, beside any copy you have. A wishlist entry it satisfies is settled the way a download settles it. `{success, kind, id, show_id?, path, message}`, or `{success, already: true}` when it already is.
- `POST /api/video/import/locate/import` `{kind, tmdb_id, path, title?, year?, season?, episode?, library?, transfer: "keep"|"move"}`: starts the import in the background and answers `{success, status: "importing"}`; the row shows on the Downloads page. `keep` (the default) leaves the original where it is: hardlinked where the disk allows, else copied. `move` moves it. `library` picks one of your library folders, else your routing rules decide. The download row's `import_note` says how the file went in.

### Everything in one file: backup download and upload restore (web UI routes, admins only)

One zip with every database (music, video, player, audiobooks, games), the in-game saves (`saves/games_saves.zip`), the profile pictures and playlist covers, a `README.txt`, and `manifest.json` (written last): `format` (`soulsync-backup`), `format_version`, `app_version`, `created`, `artwork_sets`, `key` (`included`, `fingerprint`, `encrypted_settings`) and `members`, each with `path`, `kind` (`database`, `artwork`, `saves`, `key`), `name`, `size` and `sha256`, plus `schema_version` for a database. `format_version` is 2 with the games database or saves in it, else 1; a SoulSync that only knows 1 says to update first. The encryption key (`encryption_key`) is in it only when asked for.

Every write is a JSON `POST` or a `PUT`; a form post answers `415`.

- `GET /api/database/bundle`: `{export, upload, staged, last_restore, key_file, chunk_size}`. `export` is the download being made (`id`, `state`: `preparing`, `ready`, `sending`, `failed`, `stage`, `done`, `total`, `size`, `error`, and `note`: which in-game saves aren't in it, and why). `upload` is the file being put back (`id`, `state`: `uploading`, `uploaded`, `checking`, `ready`, `refused`, `applying`, `size`, `received`, `stage`, `done`, `total`, `error`, `plan`). `staged` is a full restore waiting for the next start (`created`, `app_version`, `staged_at`, `summary`). `last_restore` is what the last start did (`ok`, `at`, `created`, `restored`, `kept`, or `error` and `set_aside`).
- `POST /api/database/bundle/export` `{include_key?: bool}`: every database is snapshotted into the data folder (sqlite's backup API, checked before and after) in the background. `202`. `507` when the drive has no room for the snapshots, `409` while another backup or restore runs.
- `GET /api/database/bundle/export/<id>/download`: the zip, streamed (`application/zip`, `Cache-Control: no-store`). The snapshots go once it is sent; a download cut off can be fetched again. `DELETE /api/database/bundle/export` drops a prepared one.
- `POST /api/database/bundle/upload` `{size, filename}`: start an upload, `{upload: {id, chunk_size, ...}}`. `507` when the file won't fit. One upload at a time.
- `PUT /api/database/bundle/upload/<id>?offset=<n>`: one piece, raw, at most `chunk_size` bytes (8 MB). A piece at the wrong offset answers `409` with `received`, where to carry on from. A piece cut off on the way is dropped.
- `POST /api/database/bundle/upload/<id>/check` `{}`: check it in the background. Every file is unpacked and checked against its size and sha256 in the manifest, the zip may hold nothing the manifest doesn't list, each database runs `PRAGMA quick_check` and is refused when its schema is newer than this install's, and the key is tried on the saved logins (a key in the zip that doesn't open them is refused). A refused upload is deleted. `plan` says what would change: `kind` (`bundle`, or `single` for one database file), `created`, `app_version`, `databases` (`name`, `label`, `incoming` and `current` sizes and schema versions), `artwork` (file counts), `saves` (`incoming` and `current` file counts, the `target` folder and a `note`; null when the backup has none, and the ones here stay), `key` (`status`: `included`, `matches`, `missing`, `none`, `no_music`, with `message`) and `video_restore_pending`.
- `POST /api/database/bundle/upload/<id>/apply` `{confirm: true}`: a full backup is staged beside the music database and swapped in at the next start, before anything opens a database. What is there is kept as `<file>.pre-restore_<stamp>` (databases with their `-wal` and `-shm`, artwork folders, the key file when the backup has one; the newest three kept), in-game saves in `saves.pre-restore_<stamp>` in their own folder. All or nothing: a move that fails puts everything back. A music database on its own takes the restore that already exists (hot, `restored_from`, `safety_backup`); a video one is staged the video way. Restart SoulSync to finish: `restart_needed`.
- `DELETE /api/database/bundle/upload/<id>`: drop an upload. `DELETE /api/database/bundle/staged`: cancel a staged restore.

### Problems, structured logs and help links (web UI routes, admins only)

Next to `app.log` SoulSync writes `app.jsonl` (10 MB x 2 backups): one JSON object a line, `{ts, level, logger, msg, req, job, fp, err?, src?}`, redacted like `app.log`. `req` is the request id (also sent back as the `X-Request-ID` header; a sane `X-Request-ID` from a proxy is kept), `job` names the work it came from (`auto-<id>-…`, `dl-<task>`, `repair-<job>-…`, `<worker>-<type>.<id>-…`, `video-enrich-<service>-…`), `fp` is 12 hex chars of sha1 over the logger and the message with numbers, ids, quoted text, paths and urls taken out, `err` is the stack cut to 15 frames, `src` is `browser` for a browser error.

- `GET /api/help/problems`: warnings and errors grouped by `fp`, open first then newest. `{problems: [{fp, level, logger, src, count, first, last, msg, err, req, job, profile?, state: "open"|"back"|"reviewed", reviewed_at, hint: {id, why, doc?, health?: {id, title, severity}} | null}], open, reviewed, total, structured}`. `back` means it happened again after it was marked reviewed.
- `POST /api/help/problems/<fp>/review` marks one reviewed, `DELETE` takes the mark off. The marks live in `.problems-reviewed.json` in the log folder.
- `GET /api/help/events` `?fp= &req= &job= &level= (the lowest) &src=browser|server &q= &logger= (part of its name) &job_prefix= (every run of a job) &since= &until= &limit= (1000 at most)`: the matching lines, newest first. The times are written like the ones in the log.
- `POST /api/help/client-errors` (any signed-in profile) `{kind: "error"|"rejection"|"react", message, stack?, page, source?}`: a browser error into the log at ERROR with `src: "browser"` and the profile's name. Query strings and fragments are dropped, 20 a client and 120 in all every 5 minutes (`429` past that), the same error inside a minute is counted, not logged again (`202 {logged: false}`).
- `POST /api/help/triage`: a new help link token (the last one stops working) and `{text, expires_at, open}`, the prompt Copy prompt puts on the clipboard. `GET` says whether one is live, `DELETE` ends it now.

A help link's token rides as `?help_token=` (or `X-Help-Token`). It opens only `GET`/`HEAD` under `/api/help/`, never `/api/help/triage` or `/api/help/client-errors`, never `raw=1`, and never with an API key, a device token or an `Authorization` header (`400`). Anywhere else it gets `403 help_token_scope`; expired or replaced, `401 help_token_expired`. It lasts an hour, only its hash is kept in memory (a restart ends it), and the log redaction blanks it.

### AcoustID account linking (web UI routes, admins only)

From 1 January 2027 an AcoustID lookup needs the person's own AcoustID key with SoulSync's application key (error 21 without it). These link that key. No answer ever carries a key.

- `GET /api/acoustid/account`: `{has_user_key, source: ""|"linked"|"pasted", state: ""|"pending"|"approved"|"declined"|"expired"|"revoked"|"unknown", code, url, expires, has_app_key, builtin_app_key, can_link, link_unavailable_message, link_app: ""|"preferred"|"shared"|"missing", required_from, required_now, needs_link, message}`. `?check=1` first asks AcoustID about a pending link; a declined, expired, revoked or unknown key is discarded.
- `POST /api/acoustid/link` `{return_url?}`: asks AcoustID for a link (`/v2/user/request_link`), stores the user key at once and answers as above with `state: "pending"`, the `code` and the `url` to open. `return_url` (http or https) is where AcoustID sends the person after they approve or decline. The link is made with the application key lookups prefer (the `ACOUSTID_APP_KEY` env var, then `acoustid.api_key`, then SoulSync's built in one), as a linked key only works with the key that asked for it; if AcoustID turns an own key away it links with SoulSync's. `link_app` says which key a linked user key is bound to: `shared` (an own key was saved after linking) and `missing` (that key is gone) come with a link again `message`. Without any application key it answers `409` with "Linking with one click arrives in a coming update; paste your key from acoustid.org for now." and `can_link` is false.
- `POST /api/acoustid/unlink`: forgets the user key.

Settings: `acoustid.user_key` (a secret, redacted like the others), `acoustid.api_key` (an application key the install registered itself; SoulSync's own is used when it has one, or the `ACOUSTID_APP_KEY` env var). Every lookup sends the user key in the `Acoustid-User-Key` header.

### Give back to MusicBrainz and AcoustID (web UI routes, admins only)

Settings, Connections, Give back (#2335). Three switches, all off by default: `giveback.acoustid`, `giveback.isrc`, `giveback.releases`. No answer ever carries a token.

- `GET /api/giveback`: `{switches: {acoustid, isrc, releases}, acoustid: {ready, message}, musicbrainz: {available, connected, username, message}, counts: {acoustid: {submitted, present, skipped, rejected}, isrc: {...}}, running, last, last_at}`.
- `PUT /api/giveback/settings` `{acoustid?: bool, isrc?: bool, releases?: bool}`: saves the switches; answers as above. Anything but a bool is `400`.
- `POST /api/giveback/run`: runs a round now in the background (`409` while both sending switches are off).
- `POST /api/giveback/musicbrainz/connect`: `{url}` to open. OAuth2 with PKCE (S256), installed-application redirect `urn:ietf:wg:oauth:2.0:oob`, scopes `submit_isrc profile`. `409` while SoulSync has no registered MusicBrainz application.
- `POST /api/giveback/musicbrainz/code` `{code}`: trades the code MusicBrainz showed for tokens (kept in the encrypted `giveback.musicbrainz_auth`); a link older than an hour must be started again.
- `POST /api/giveback/musicbrainz/disconnect`: revokes the refresh token at MusicBrainz and forgets it.
- `GET /api/giveback/releases`: `{releases: [{id, title, artist, year, source, source_url}]}`, albums the MusicBrainz worker didn't find that have a Spotify, Deezer, Apple Music, Tidal, Qobuz or Bandcamp id. Empty while `giveback.releases` is off.
- `GET /api/giveback/releases/<album_id>/seed`: `{action: "https://musicbrainz.org/release/add", fields: [[name, value], ...], source}`, the release editor seeding fields (`name`, `artist_credit.names.0.*`, `type`, `status`, `events.0.date.*`, `labels.0.name`, `barcode`, `mediums.N.format`, `mediums.N.track.M.{name,number,length,artist_credit.names.0.name}`, `urls.0.{url,link_type}`, `edit_note`). The page POSTs them as a form; the person submits the edit. `404` without a source.

What is sent: AcoustID `POST /v2/submit` (gzipped; `client`, `clientversion`, `duration.N`, `fingerprint.N`, `mbid.N`, `fileformat.N`; the user key in the `Acoustid-User-Key` header), at most 20 per request. MusicBrainz `GET /ws/2/recording/<mbid>?inc=isrcs` then `POST /ws/2/recording/?client=soulsync-<version>` with the `mmd-2.0` `<recording-list>` / `<isrc-list>` XML and a Bearer token, one request a second, User-Agent `SoulSync/<version> ( https://github.com/Nezreka/SoulSync )`. Every outcome is kept in `giveback_submissions` (unique on kind, subject, recording), so nothing is sent twice.

A MusicBrainz application can be supplied with the `MUSICBRAINZ_OAUTH_CLIENT_ID` / `MUSICBRAINZ_OAUTH_CLIENT_SECRET` env vars or the `giveback.musicbrainz_client_id` / `giveback.musicbrainz_client_secret` settings until SoulSync ships its own.

### Notification outbox (web UI routes)

Every outgoing note, an automation's Then step (Discord, Pushbullet, Telegram, ntfy, Gotify, webhook) or a video Connection, is written to the outbox before it's sent. A note that fails for a reason that can clear up (no connection, a timeout, a 5xx, 408, 425 or 429) tries again 1, 2, 4, 8 and 16 minutes later, six tries in all. One that still fails, or fails for a reason that can't clear up (another 4xx, a missing URL or token, a member's step aimed at a private address), goes on the dead letter list. A lease keeps two senders off the same note, and a note whose sender died mid-send is picked up when its lease runs out (two minutes). A sent note keeps no copy of its config; sent notes are kept 7 days, dead ones 30.

- `GET /api/automations/outbox?side=music|video` answers `{notes, sent_24h, dead, retrying}`. Each note: `{id, channel, channel_label, source: automation|video, source_id, source_name, status: retrying|dead, attempts, max_attempts, next_attempt_at, reason, created_at, updated_at, replayable, profile_id}`. An admin sees everyone's notes, a member their own automations'.
- `POST /api/automations/outbox/<id>/replay` (admins only) puts a dead or waiting note back with fresh tries. `404` when it was already sent.
- A run's result says how its notes went when one didn't go out: `notify` is a sentence like `Discord queued, will retry (Discord webhook returned 503: ...)` or `Webhook failed: ...`. All sent adds nothing.
- A member's own automations still send only to public addresses (checked on every try, retries too), and redirects aren't followed.

Secrets in note configs (Discord `webhook_url`, Pushbullet `access_token`, Telegram `bot_token`, ntfy `token` and `password`, Gotify `token`, webhook `url` and `headers` values, a video Connection's `url` and `token`) are encrypted at rest and come back masked from `GET /api/automations`, `GET /api/automations/<id>` and `GET /api/video/notifications`: the scheme and host of a URL, then dots and the last four characters. Send a masked value back unchanged on `POST`/`PUT` and the saved secret is kept; a masked value that matches nothing saved is refused with a `400`. `POST /api/automations/test-notify` takes `automation_id` so a masked step tests with its saved secret; `POST /api/video/notifications/test` uses the connection's `id` the same way.

`GET /api/automations/blocks` and `GET /api/video/automations/blocks` carry `variable_help`, one `{variable: what it means}` catalogue for both sides. Every run has `{time}`, `{name}`, `{run_count}`, `{status}`, `{profile}` and `{profile_id}`. **Track Downloaded** adds `{path}`, `{album_path}`, `{lib2_track_id}`, `{lib2_album_id}`, `{lib2_artist_id}`, `{lib2_file_id}`, `{musicbrainz_track_id}`, `{musicbrainz_album_id}`, `{musicbrainz_artist_id}` and `{isrc}`; **Import Complete** and an import's **Batch Complete** add `{path}` and `{album_path}` (the album folder) and the album's and artist's ids; **Import Needs Attention** adds `{path}`; the video download events add `{path}`.

Video Connections (`/api/video/notifications`) take `type` `discord`, `webhook`, `telegram`, `ntfy` (`topic`, optional `server`, `token`, `priority` 1-5), `gotify` (`server`, `token`, `priority` 0-10) or `pushbullet` (`token`). `GET` also lists the `types`.

### Background tasks and outage pauses (web UI routes, admins only)

Settings > System > Tasks reads every background worker from one route, and the API monitor's outage pauses can be lifted by hand.

- `GET /api/system/tasks`: `{success, now, tasks, services, held_for}`. Each task is `{id, label, side (music|video), group, state (running|idle|paused|failed), detail, started_at, running_for, last_run, normal_seconds, stuck, stuck_why, waiting_on, controls, memory_bytes}`. `controls` are the worker's own endpoints, `{label, method, url}` (pause, resume, stop, clear stuck). `waiting_on` is the paused service a worker waits for. `held_for` names what has the background workers paused right now (a scan, a sync). Times are epoch seconds.
- `POST /api/system/tasks/clear-stuck`: resets a wishlist or watchlist flag that has shown no sign of life for 15 minutes. `{success, cleared}`.
- `GET /api/rate-monitor/outages`: `{services: [...]}`, one per outside service: `{service, label, state (ok|paused|probing), paused, paused_until, seconds_left, reason, failures_in_a_row, threshold, pauses, last_failure_at, last_ok_at}`.
- `POST /api/rate-monitor/outages/<service>/resume`: unpauses it now. `{success, resumed, service}`; an unknown service is `404`.

The `rate-monitor:update` push carries the same: an `outage` on each gauge's entry and `outages`, the whole list.

A service is paused after five failures in a row (can't connect, timed out, or a 5xx without `Retry-After`) spread over at least ten seconds. A 4xx, a 429 or a 5xx with `Retry-After` never counts, and MusicBrainz's and the Cover Art Archive's 503 ("slow down") neither. While paused, calls to it fail at once. The pause starts at 30 seconds, doubles each time the check call fails, and stops at 15 minutes (Amazon Music 30).

### Activity: running jobs and recent history (web UI routes, #2769)

Every job system's jobs in one shape: games indexing and catalog syncs, automations, library maintenance (repair), download batches, the media server scan, the library upgrade and the work it leaves for later, the video JobChannel jobs (collection sync, artwork, cleanup, bulk edits), poster overlays and the backup download. Any signed-in profile: a member gets their own jobs (their automations, their downloads) and the library upgrade, which holds everybody up; an admin every one.
- `GET /api/jobs?history=0|1&days=1-7&limit=1-50&system=0|1`: `{success, running, waiting, active: [job], history: [job], sources: [{key, label}], is_admin, days, system}`. `history=0` leaves the history out (the bell's count). `running` counts the jobs that go on by themselves (`running`, `queued`, `cancelling`): the bell glows and polls only for those. `waiting` counts the ones that wait for someone (`paused`, `interrupted`). A library upgrade that failed is `interrupted` with its `error`; `POST /api/library/v2/import` (admins) goes on from where it stopped, and the server tries again by itself after a while. A job is `{key, source, id, type, title, scope, state, phase, started_at, finished_at, elapsed_s, progress: {done, total, unit} | null, summary, error, link: {href, label} | null, owner, controls}`. `state` is `running|queued|paused|interrupted|cancelling` (active) or `done|failed|cancelled` (history). `owner` is the profile a job is for, `null` for the server's own. `controls` (`cancel`, `pause`, `resume`) are the ones this job can take now and this viewer may use; a finished job has none. Times are epoch seconds. The history is the last 7 days at most, newest first, and `limit` is per source: each source reads its own window, so a busy one never pushes the others out. Automations show the last run of each automation, never the repair-job automations (library maintenance has those runs), and the server's own system automations (Clean Completed Downloads and the like) only with `system=1`, which only an admin gets. Poster overlay runs, the backup download and the video jobs keep their finished runs in `activity_history` (7 days, 300 rows).
- `POST /api/jobs/<source>/<id>/<cancel|pause|resume>`: `{success, job}`. Checked twice: `403` when the viewer may see the job but not change it (the server's jobs are an admin's), `409` when the job can't take that action now, `404` for a job that isn't running or isn't the viewer's, `400` for an unknown action. Nothing here starts a job: a refresh reads the same job by its id.
- The socket sends `jobs:changed` (no payload) to the admins, and to the owner of a member's job, when a job starts, changes state or finishes. The library upgrade's goes to everybody.

### Server Activity: what's playing, and game streams (web UI routes, admins only)

Plex, Jellyfin, SoulSync's own player and live game streams in one list. Every route is an admin's or an admin-minted API key's (#2155), except the artwork proxy.
- `GET /api/server-activity`: `{ok, at, servers, summary, bandwidth, sessions}`. A session is `{id, server, session_key, kind, activity, state, title, subtitle, user, user_avatar, player, connection, bandwidth_kbps, playback, reason, transcoder, controls, link, started_at, ...}`. `summary` counts `streams`, `watching`, `listening`, `gaming`, `playing`, `paused`, `waiting`, transcoders and bandwidth.
- A live game is `kind: "game"`, `activity: "gaming"`, `server: "soulsync"`, `session_key: "game:<session id>"`. `title` is the game, `subtitle` its system (`PS2`), `thumb` its box art (`/api/games/art/<key>`) when the library has it, `player.device` the kind of device (`Web player`, `Android phone`, `Android TV`). `state` is `playing`, `paused`, or `waiting` (the game host waits for its player to connect). `game` is `{id, system, system_code, system_name, core, disc, players, watchers, native, slow, stats, line}`, with `stats` the host's own numbers: `{emu_fps, target_fps, sent_fps, encoder, gpu, bitrate_kbps, frame_ms, frame_budget_ms, frames_skipped}` and `line` them in one line (`59.9 of 60 fps · sending 59.9 · NVENC · NVIDIA GeForce RTX 3080`). `bandwidth_kbps` is the bitrate the host sends at. Game streams aren't in the play log, history or stats.
- `GET /api/games/service-status` (admin): what the games side runs on, read from what's saved and on disk (nothing outside is asked): `{metadata: {igdb, screenscraper}, host, bridge, download: [{id, ready}]}`. `host` is the game host and `bridge` the remote play bridge, each `{installed, outdated, can_install, ...}`; `download` holds the sources in the order they're tried, `ready` null when that can't be told. `POST /api/games/service-status/test` (admin) asks IGDB and ScreenScraper once each with the saved accounts: `{success, message}`.
- `GET /api/games/cores/<core_id>/versions` (admin, like the rest of these): the installed builds of one emulator core, `{versions: [{hash, label, source, installed_at, size_bytes, is_default, games: [{id, name}]}], job}`. `games` are the ones held to it; `job` is a release being fetched (`{state: running|done|failed, release, progress, error}`).
- `GET .../releases`: `{releases: ["1.22.2", ...]}`. `POST .../versions` `{release}`: `202`, fetches that RetroArch release's build beside the ones here. `POST .../versions/upload` (multipart `file`): a core of your own; asks for the admin's password again.
- `PUT .../versions/<hash>/default` makes it the one games run on. `DELETE .../versions/<hash>`: `409 in_use` while a game is held to it or being played on it.
- `GET /api/games/cores/<core_id>/settings` (`?version=<hash>`): `{settings: [{key, label, default, values}], auto, saved}`. `PUT` `{settings: {key: value}}` sets them for every game on the core; a key left out goes back to its default.
- `POST /api/games/overrides/<game_id>` also takes `core_version_hash` (null follows the default) and `core_settings` for that one game. Fields left out keep their value.
- `GET /api/games/<id>/addons` lists packages for a visible catalog game. Returns `title_id`, `can_manage`, installed `update_version`, library `dlc_count` and `items` with id, kind, name, version, size, installed and error. The library detail includes the two counts under `addons`. No file paths or license contents are returned.
- `POST /api/games/<id>/addons/install` accepts an empty object for all packages or `{"addon_id": 42}` to enable one. `DELETE /api/games/<id>/addons/<addon_id>` disables and removes an installed package while retaining its source. Both are administrator operations affecting all profiles. Changes take effect at next launch. A failed installation returns 409 and the game remains playable. A launch waits up to 20 seconds for a pending install; a longer one finishes in the background and the game starts with what is already installed.
- `POST /api/games/<id>/addons/search` searches configured sources for updates and DLC by catalog name and exact title ID (administrator, 400 if unavailable). Submit an accepted reference through the existing search/grab route with the same game ID. Invalid add-on downloads are marked failed and quarantined in place outside the library. A `.pkg` result is accepted only in this PS3 add-on search, never in a game search.
- `POST /api/games/sessions/<id>/save-state` returns 409 when the core produces no state. Save in game before exiting. The end response includes a session toast when Instant Resume was unavailable.
- `GET /api/games/sessions/<id>/ping` (signed in, paired devices too): lightweight no-DB RTT probe (`{"ok": true}`, `Cache-Control: no-store`) used by handoff preflight instead of timing `POST /preflight/start`. `POST /api/games/sessions/<id>/watch/rtc` also accepts `action: "ice"` (`{token, action: "ice", candidate, sdpMid}`) for WebRTC spectator ICE trickling. `POST /api/games/settings` accepts write-only `turn_secret` (reported as `play.turn_secret_configured`) to mint short-lived RFC 5766 HMAC-SHA1 coturn credentials across comma/newline-separated `turn_url` entries.
- **Remote Play bridges — PC/Steam (Moonlight/Sunshine) & PS5/PS4 (Chiaki)** (admins configure; admins and the profiles a host is shared with play; profiles with watch permission may spectate without co-op or handoff): `GET /api/games/remote/bridge` & `POST /api/games/remote/bridge/install` (one-click SHA-256 verified sidecar installer for Windows x64 and Linux x64/arm64); `GET|POST /api/games/remote/hosts`, `DELETE /api/games/remote/hosts/<id>`, `POST /api/games/remote/discover`, `POST /api/games/remote/hosts/<id>/pair` (4-digit Sunshine PIN or 8-digit PS5/PS4 PIN + PSN Account ID), `POST /api/games/remote/hosts/<id>/wake` (WoL or PS5/PS4 standby UDP wakeup), `GET /api/games/remote/hosts/<id>/apps`, `POST /api/games/remote/hosts/<id>/sessions` (honors `remote_play_quality` `auto`/`standard` 15 Mbps/`high` 30 Mbps/`max` 50 Mbps on LAN, capped at 1080p60 on PlayStation; a PC gets 1.5 times that at 1440p and 2.4 times at 4K; WAN never exceeds remote bandwidth caps. The body says what the caller's screen, speakers and network take, and the stream is the most of it the settings allow: `fps` (a PC up to `remote_play_fps` 60/90/120), `screen_height` in lines (a PC up to `remote_play_resolution`), `prefer_hevc`, `hdr` (`remote_play_hdr`, needs `prefer_hevc`), `audio_channels` 2/6/8 (`remote_play_surround`, a PC only), `max_kbps` and `pad_kind` (a PC only: what it should take the first controller for, 0 an Xbox one, 1 a PlayStation one, 3 one that also sends its motion). All of them can be left out. A PC's stream the player's network doesn't carry comes back smaller by itself: `height` and `bitrate_kbps` of the session change, and the data channel says `{type: "eased", n, was, height, kbps}` a few times, with the same `n`. A start from that device in the next two hours begins with what fit, unless it says `height` or `fresh: true`; `eased` on the session says whether it's smaller for that reason), `GET /api/games/remote/hosts/<id>/starting` (while that start is still going: `{stage, for_s}`, `stage` is `loading` while the bridge itself comes off a busy drive, `waking`, `connecting`, `letting_go` while a PlayStation lets go of the stream before this one, `opening`, or empty), `GET /api/games/remote/sessions/<id>`, `GET /api/games/remote/sessions/<id>/webrtc/ice-config`, `POST /api/games/remote/sessions/<id>/webrtc/offer`, `POST /api/games/remote/sessions/<id>/webrtc/ice`, `POST /api/games/remote/sessions/<id>/end` (`{quit_app}` closes the PC's game, `{rest: true}` puts a PlayStation in rest mode, for a session with `can_rest`). A session says what it became: `width`, `height`, `fps`, `bitrate_kbps`, `video_codec`, `hdr`, `pad_kinds` (the PC can be told what a controller is: byte 3 of each binary input packet, with the numbers of `pad_kind`, for that packet's player and at any time), and for surround `sound: {channels, streams, coupled, mapping}`, also in its `ice-config`: an offer has to have that as its first audio payload (`multiopus/48000/<channels>` with `channel_mapping`, `num_streams` and `coupled_streams`), and one without it gets the same sound mixed to stereo. `GET /api/games/remote/sessions` lists the streams running now; one that ended by itself (the PC slept, the console was turned off) leaves the list, and its own `GET` says why in `unavailable_reason` for ten minutes. A session's `stream` is the half of the way a player can't measure: `{video_codec, upstream_rtt_ms, host_latency_ms, upstream_frames_lost, sent_kbps}`. PS5/PS4 streams forward dual-rumble (`CHIAKI_EVENT_RUMBLE`), video-pointer 1920×942 touchpad & touchpad-click input, and opt-in Chrome WebHID DualSense motion (gyro/accel/orient) + adaptive triggers (`CHIAKI_EVENT_TRIGGER_EFFECTS`) over the unreliable WebRTC DataChannel. A PC's take the same for the first controller, once it's a PlayStation one there (kind 3): the player says `{type: "motion", gyro, accel, orient}` (rad/s and g) and `{type: "touchpad", action: down|move|up|cancel, pointer_id, x, y}` (0 to 1920 and 0 to 942, down and up in `presses`), and hears `{type: "light", r, g, b}`, the color a game gives the controller, once a second. See `Support/LATENCY-MEASUREMENT.md` for F9 HUD arrival-to-display metrics and 240 fps camera Latency Test measurement. `GET /api/games/remote/player` is what a player sees: `{hosts: [{id, kind, name, model, can_play, account, playing}], can_manage, hevc}`, never an address, and an empty list when nothing is shared with them. `account` is the PSN account they sign in as when there's more than one. `playing` is `{by, me, title, since, session_id}` while someone is on it (`session_id` for them and admins). `GET /api/games/remote/player/state` adds `{states: {<id>: {state: awake|standby|off, running}}}` and `GET /api/games/remote/hosts/<id>/apps/<app_id>/art` a PC game's own cover. Starting a host someone else is on answers `409` `{code: "in_use", by, can_take_over}`; an admin repeats it with `take_over: true`. Paired TVs and phones may call these, a PC's `apps`, and `sessions` with its signaling and `end`, unless `remote_play_devices` (`POST /api/games/settings`, on by default) is off. Admins share a host with `GET|PUT /api/games/remote/hosts/<id>/access` (`{players: [{profile_id, account_id}], accounts: [{id, name}]}`; the players list replaces the old one and ends the stream of anyone taken off), add a PSN account with `pair` and `{another: true, account_name}`, and remove one with `DELETE /api/games/remote/hosts/<id>/accounts/<account_id>`. Everything that sets up or removes a console stays closed to devices. Spectators use `GET /api/games/remote/sessions`, `POST /api/games/remote/sessions/<id>/watch/join` (`can_request_control: false`, `can_join_coop: false`), and media-only `POST /api/games/remote/sessions/<id>/watch/rtc`.
- `POST /api/server-activity/stop` `{session_key, message}`: ends a stream with a message the viewer sees. For a `game:` key it runs the player's own Exit (the same call as `POST /api/games/sessions/<id>/end`): Instant Resume is saved when supported and the game host stops through its own stop, which writes the memory card, then the session is `ended` and the web player shows **Session ended.** on its next poll (the phone and TV apps see the stream end). The message isn't shown on a game. `400` with `error` when the stream is gone.
- `POST /api/server-activity/message` `{session_key, message}`: Jellyfin and SoulSync's player. A game says it can't show one.

### Download pacing for streaming sources (web UI routes, #2414)

A streaming source (`qobuz`, `tidal`, `deezer`, `hifi`, `soundcloud`, `youtube`) can start at most one track every N minutes. The setting is `download_source.cooldown_minutes`, a map of source to minutes (`{"qobuz": 30}`), saved with the settings page; a source missing or `0` is off, the default. A search, or a download that fails before its stream starts, leaves the source free; once the stream starts the cooldown stands, even if the transfer then fails or is cancelled. Cooldowns and waiting tracks are kept in the database and survive a restart.

- `GET /api/downloads/cooldowns`: `{success, sources, waiting}`. One entry per source with a cooldown or a queue: `{source, label, minutes, cooling, cooling_until, seconds_left, last_start_at, waiting, running}`. `cooling_until` is epoch seconds, `null` when free. `running` counts a waiting track whose retry has started.
- `POST /api/downloads/waiting/<id>/cancel`: takes one waiting track out of its queue. `{success}`; `409` with `error` when it is gone or its retry already started (cancel that from its own row). Members cancel only their own.

A waiting track shows in `GET /api/downloads/all` as a row with `status: "waiting"`, `task_id: "wait-<id>"` and `waiting: {id, source, source_label, position, queue_length, starts_at, starts_in, since, pinned}`. The task it came from ends with status `waiting_source` and leaves its batch (counted in a batch summary's `waiting`). In best-quality search mode a track whose best file is on a cooling source waits for it unless another source has one as good. Retries run oldest first, one at a time per source, each as a one-track batch with the original batch's album, playlist, profile and library. Settings > System > Tasks lists each cooled source under **Downloads**.

### Paired devices: listen anywhere (web UI and app routes)

Settings > Devices pairs music apps with this server. A device gets its own token, never an API key. The admin routes are `@admin_only`; the device's own routes take the token in `X-Device-Token: sdt_...` (or `Authorization: Bearer sdt_...`) and no cookie. A request may carry a device token or an API key, not both (`400 device_one_credential`).

A device token reaches only routes that opt in. Everything else answers `403 device_not_allowed` before it runs; an unknown or unpaired token gets `401 device_token_invalid`, one that missed its pick window `401 device_pick_expired`, and an unprofiled one on anything but its pick `403 device_pick_first`. A device never acts as an admin, even when its profile is one.

Admin:

- `GET /api/devices/identity`: `{lookup_id, fingerprint, public_key}`. The server fingerprint is the lookup ID's first 12 characters.
- `GET /api/devices`: `{devices: [{id, name, platform, app, kind, profile_id, profile_name, scope, created_at, last_seen_at, last_ip, state, pick_seconds_left}]}`. `state` is `live` or `unprofiled` (waiting for its pick; `pick_seconds_left` says how long). Unpaired and expired ones are left off.
- `PATCH /api/devices/<id>` `{name}`: rename. `DELETE /api/devices/<id>`: unpair now.
- `POST /api/devices/unpair` `{ids}`: unpair several now (up to 2000), `{revoked}`. Ones already unpaired are left out of the count.
- `POST /api/devices/profiles/<profile_id>/revoke`: unpair every device of a profile, `{revoked}`. Sign out everywhere, a new password and turning a profile off do the same; deleting a profile removes its devices.
- `GET /api/devices/codes`: `{codes: [{id, note, created_at, expires_at, seconds_left, wrong_tries}]}`, the codes still waiting. Never the codes themselves.
- `POST /api/devices/codes` `{note?}`: `201 {id, code, code_hash, expires_at, seconds_left, payload, payload_text, warnings}`. `code` is shown this once, as `XXXX-XXXX-XXXX-XXXX` (16 characters of Crockford base32, about 80 bits). It works once, for 10 minutes. `code_hash` is the SHA-256 hex of the code's 16 characters (uppercase, no dashes). `payload` is `{v, lookup_id, fingerprint, addresses, code}` and `payload_text` its compact JSON, what the QR carries. `409` when 20 codes already wait.
- `DELETE /api/devices/codes/<id>`: cancel a waiting code.

Link a device by the code on its screen (a TV or phone shows `ABC-123`; the server has to be connected to connect.ssync.net and the service has to offer `device_codes`). Any signed-in profile may call these, and so may the SoulSync app on a paired phone (not a music app), as its profile; who may claim depends on the setting:

- `GET /api/devices/link`: `{available, allowed, words, proof, binds_profile, profile_name, own_devices, is_admin}`. `proof` is for a phone: what it has to send to approve, `pin`, `password`, `browser` (single sign-on: only a browser can) or null. `available` is false (with `words` saying why) when the service doesn't offer short codes. `allowed`: admins always; everyone with **Use music apps** only when `own_devices` is on. The guest never.
- `POST /api/devices/link/claim` `{code}`: `{claim: {claim_id, code, device_name, app, app_version, binds_profile, seconds_left}, profile_name}`, who is asking, to approve or deny. The code is 6 characters, dash and spaces optional, `I`/`L` read as `1` and `O` as `0`. Every code that doesn't work answers `404 claim_failed` the same way, and 5 of them in an hour lock that profile out (`429`, `Retry-After`). `403 not_allowed`, `503 unavailable`.
- `POST /api/devices/link/<claim_id>/approve` (confirm it's you first; a paired phone sends `{pin}` or `{password}` instead, `403 proof_required` or `proof_wrong` without the right one, `browser_only`, and `429` after 10 wrong ones in 5 minutes): mints a normal one-time device code and sends it to the device sealed to its own key, so the service never reads it. `{device_name, binds_profile}`. Only the profile that claimed it can approve it, once; `404 gone` after that or after 10 minutes. With `binds_profile`, the device joins as the approving profile and skips the profile pick.
- `POST /api/devices/link/<claim_id>/deny`: tells the device no.
- `PUT /api/devices/link/settings` `{own_devices}` (admin): **Let people link their own devices**, off by default. Off: only admins link, and the device picks its profile as with any code. On: everyone who may use the apps can link, and the device joins as them.
- `GET /api/devices/server`: `{lookup_id, fingerprint, public_key, addresses: [{kind, url}], remote_url, custom_urls, warnings, probe, guidance}`. `addresses` lists `local` ones first, then `remote`, then `custom`. `warnings` says so for a plain http address outside the home network.
- `PUT /api/devices/addresses` `{remote_url, custom_urls}`: save the remote address (blank clears it) and up to 5 extra ones. `400` with the reason for an address that won't work. Answers like `GET /api/devices/server`.
- `POST /api/devices/reachability`: a new one-time probe, and the server fetching its own remote address with it. `{result: {ok, code, words} | null, probe: {nonce, path, url, seconds_left, hits}, guidance}`. `result` is null with no remote address. `code` is `ok`, `not_this_server`, `blocked`, `certificate`, `timeout`, `dns` or `unreachable`.
- `GET /api/devices/reachability`: `{probe}`, the newest probe and its `hits: [{ip, at, via, from_home}]` (`via` is `self` for the server's own fetch, `outside` for anything else, like a phone on mobile data).
- `GET /api/friend-servers`: `{available, fingerprint, friends: [{id, name, fingerprint, state, online, last_seen, linked_at, we_reach, they_reach}], codes}`. `state` is `linked` or `ended` (the friend unlinked). `available` is whether the connect service offers server links right now. Admin only, like the rest here.
- `POST /api/friend-servers/codes`: `201 {id, code, seconds_left, fingerprint}`. A code that links one server, once. `DELETE /api/friend-servers/codes/<id>` cancels it.
- `POST /api/friend-servers/find` `{code}`: `{find_id, fingerprint, already, name}`: whose code it is, to compare first. Uses nothing up.
- `POST /api/friend-servers/link` `{find_id}`: `201 {friend}`.
- `POST /api/friend-servers/<id>/check`: say hello now, `{reached, friend}`. `DELETE /api/friend-servers/<id>`: unlink, or clear a link the friend ended.
- `GET|PUT /api/friend-servers/<id>/share`: what the friend gets, `{libraries: [ids], music, max_rating, max_kbps, streams, copies, copy_day: {movie, episode, track}}`. `copies` is `off`, `ask` or `auto`: may their server keep copies; `copy_day` is how many a day, 0 for no limit. `music` is the whole shared music library or none of it: artists, albums, songs, artwork and lyrics, never playlists, likes, plays or wishes. A `max_rating` under `R` hides explicit songs. Admin only.
- `GET|PUT /api/friend-servers/<id>/music` `{on}`: that friend's music in this library's own lists. `{on, songs, checked_at, note}`, `note` is `away`, `old` (their SoulSync can't list its songs yet), `no_music` (not shared) or null. The list is fetched in the background and looked at again every few hours. Off, or unlinked, forgets it. Admin only.
- `GET /api/player/shared/songs?after=0`: for a linked friend's server only: the shared songs it may list, by id, `{rows, next}`. Never another friend's.
- `GET /api/friends`: the friends' places this profile may visit. `in_library` says the friend's music is in the lists here. `/api/friends/<id>/api/...` is a friend's place: its shared routes, answered by the friend under this profile's own limits too. Progress and `POST /api/library/log-play` sent there are kept on this server. `GET /api/friends/<id>/api/player/shared`: `{movies, tv, music}`, what there is there for this profile. `502 friend_offline` when it doesn't answer, `502 friend_out_of_date` when its SoulSync is too old to hold a visitor's limits.
- `GET|PUT /api/friend-servers/copy-limits`: `{total_kbps, at_once}`, every friend's copies together. 0 `total_kbps` is no limit. Admin only, like every copy route here.
- `GET /api/friend-copies`: copies friends asked for, `{asked, going, past}`, each `{id, kind, title, subtitle, quality, size, state, sent, sending, kbps, friend, art}`. `POST /api/friend-copies/decide` `{ids, allow}` answers them, `POST /api/friend-copies/<id>/stop` ends one.
- `GET /api/friend-servers/<id>/copies` (`?fresh=1` asks again): may you copy from this friend, `{copies: off|ask|auto, kinds, auto}`. `auto` is whether your wishlist searches it, set with `PUT /api/friend-servers/<id>/search` `{auto}`. `502 friend_offline` when it doesn't answer.
- `POST /api/friend-servers/<id>/copies` `{kind: movie|episode|track|show|album, id, season?}`: copy it here, by the friend's id. What you have already is left out: `{asked, started, refused, have}`.
- `GET /api/friend-copies/in`: copies asked for here, `{waiting, going, past}`, each `{ref, friend_id, friend_name, kind, item_id, title, subtitle, size, got, kbps, state, note}`. `POST /api/friend-copies/in/<ref>/cancel` ends one.
- `/api/friend-servers/peer/*`: server to server, signed by the friend's key and answered on the connect port only.
- `GET /api/devices/remote-access` (`?fresh=1` asks the router and Tailscale again): the Reach from anywhere card. `{verdict: {state, title, words, reasons: [{id, words}], via}, router: {ip, method, kind}, public_ip, upnp, tailscale: {state, ips, dns_name, source, cli, peers, peer_count, urls}, tunnel: {url, check}, require_login, env: {docker, os}, web_port, tls_port, probe}`. `state` is `direct`, `via` (only through Tailscale or a tunnel), `blocked` or `unknown`; a reason `id` is `cgnat`, `double_nat`, `port_closed` or `upnp_off`. The router's internet address comes from UPnP `GetExternalIPAddress` or NAT-PMP, read only; Tailscale from this machine's interfaces and `tailscale status --json` when the CLI is there. No Tailscale or Cloudflare API is called.
- `POST /api/devices/remote-access/tunnel` `{url}`: fetch the address's `/api/devices/whoami` from the server and check this server signed the answer. `{result: {ok, code, words}, saved, ...the card}`. Only a good one is saved, as the remote address. `code` is `ok`, `bad_url`, `not_https`, `other_server`, `tunnel_down`, `tunnel_no_origin`, `challenge`, `blocked`, `not_soulsync`, `certificate`, `timeout`, `dns` or `unreachable`. `DELETE` clears the remote address.
- `POST /api/devices/remote-access/phone-test`: a new one-time probe, `{probe: {nonce, seconds_left, hits, urls: {tailscale?, tunnel?, direct?}}}`, the link as a phone opens it on the tailnet, through the tunnel, or at the public connect address. A hit carries `tailnet: true` when it came over Tailscale.

Open, no sign-in (these pass the login, launch PIN and profile gates):

- `POST /api/devices/redeem` `{code, name, platform?, app?}`: `201 {token, device_id, pick_seconds, server: {lookup_id, fingerprint, public_key}, profile?}`. Burns the code; the token is shown this once and starts unprofiled, unless the code came from **Link a device** with the setting on: then it starts as that profile, `profile` is `{id, name, ...}` and `pick_seconds` is 0. Every bad code answers `404 unknown_or_expired_code` the same way. Wrong codes from one address are held to 10 a minute (`429`, `Retry-After`), and 5 wrong tries on one code lock it. Plain http only works from this machine or the home network; anything else gets `403 https_required`.
- `GET /api/devices/local/hello`: `{soulsync: true, v, fingerprint, lookup_id, https_port}`. How an app on the same network finds this server to pair without connect.ssync.net. Home network only (`403 home_network_only` otherwise); `503 not_ready` until the server has its certificate.
- `POST /api/devices/local/lookup` `{selector, reply_key}`: `{sealed}`, the same sealed, signed answer connect.ssync.net would relay, so the app verifies it the same way and still redeems the code over the pinned https it sets up. `selector` is the first 32 hex of SHA-256(`soulsync-connect-local-selector-v1\n` + code_hash); neither the code nor its hash is sent. Home network only, 10 failed lookups a minute per address (`429`).
- `GET /api/devices/reachability/<nonce>`: the one-time probe URL. `{soulsync_probe: <nonce>}` (a small page for a browser) while the probe lives, else `404`.
- `GET /api/devices/whoami?c=<challenge>` (16 to 128 base64url characters): `{soulsync_whoami: 1, c, fingerprint, public_url, sig}`. `sig` is the server's Ed25519 signature (unpadded base64url, the key the app pinned at pairing) over `soulsync-whoami-v1\n<c>\n<public_url>`. The server checks a tunnel address with it before saving; the app checks it, and that `public_url` is the address it dialed, before it sends its token there. `400 bad_challenge` otherwise.

Requests that come in through Cloudflare (`Cf-Connecting-Ip` or `Cf-Ray`) are held to the remote port's rules: with Require login off, a request with no device token or API key only reaches pairing, `/rest`, cast streams, the probe and whoami (`403 remote_browser_needs_login` otherwise). Home pairing (`/api/devices/local/`) never answers through a tunnel.

The device itself:

- `GET /api/devices/me`: `{device, server, addresses, public_url}`: its name, `state`, profile and how long it has left to pick. `addresses` are the connect names the app races (home, Tailscale, public); `public_url` is the saved https remote address (a tunnel), or null.
- `GET /api/devices/me/profiles`: `{profiles: [{id, name, avatar_color, avatar_url, needs}], sign_in: {required, methods, guest}}`, the profiles it may pick. `needs` is `pin` for a profile with a PIN, else null. A music app only sees profiles with **Use music apps** (`music.apps`). In login mode (`sign_in.required`) the list names nobody but the Guest when it's on (#2846): the device signs in instead. `methods` is `["password"]`, or `[]` on a single sign-on only server. `409` once it has picked.
- `GET /api/devices/me/profiles/<id>/avatar`: the picture of a profile on that list, where its `avatar_url` points for a picture uploaded here. `404` for one with no picture or not on the list, `409` once it has picked (then `GET /api/profiles/<id>/avatar` works).
- `POST /api/devices/me/sign-in` `{username, password}` (#2846): the device signs in as that account, at its pick or, already on a profile, to switch to it. The web sign-in's lockout (`429` with `Retry-After`) and one `401` "Invalid username or password" for a wrong name, a wrong password or a turned-off account. Past the password, `403` `not_allowed` when the account can't use this kind of app, `403` `sso_only` when the server only allows single sign-on, `409` `device_pick_expired` when the pick window ran out. Answers `{profile: {id, name, avatar_color, avatar_url, guest}}`.
- `POST /api/devices/me/sign-out`: the device leaves its account and is back at its pick (sign-in) with `seconds_to_sign_in` (15 minutes) to sign in again before its pairing ends. In login mode `GET /api/devices/me/switch-profiles` lists only the account it's signed in as (and the Guest), with the same `sign_in`.
- `POST /api/devices/me/profile` `{profile_id, pin?, password?}`: the pick, once. The same checks as `POST /api/profiles/select` (wrong tries throttled the same way); a profile with a PIN always asks for it here. `404` for a profile that isn't on its list, `409` once picked or past its 15 minutes.

Sign in with Plex is `POST /api/auth/plex/start` (a Plex PIN for this browser and Plex's page to approve it), then `POST /api/auth/plex/check` until it answers. When the approved account is a Plex Home it answers `{choose: true, users: [{id, title, thumb, protected}]}` instead of signing in, and `POST /api/auth/plex/home` with `{user_id, pin?}` signs in as that person (#2612): Plex checks the PIN, five wrong ones end the attempt, the pick expires after five minutes and only works in the browser Plex approved. Who they are comes from their own Plex token, so a managed user is never the server owner's admin.

Import Plex users (#2319) is Settings > People > Import from Plex, admin only. `GET /api/profiles/plex-import` lists everyone the Plex server is shared with (friends and home users who can see this server): `{users: [{id, username, title, name, email, thumb, home, managed, profile, match}], signin_enabled, signup_template_id}`. `match` is `linked` for the profile already linked to that Plex account, `home` or `name` for one that only looks like them, else null. `POST /api/profiles/plex-import` takes `{users: [{id, profile_id?}], template_id?}`: each `id` gets a new profile linked to the Plex account on that template (the sign-up template when left out), or with `profile_id` that profile gets the link (never an admin, never one linked to another Plex account). Users are read from Plex again, so nothing but the ids is taken from the request. It answers `{results: [{plex_id, name, status, profile_id, message}]}`, `status` one of `created`, `linked`, `exists`, `skipped`, `failed`; importing again answers `exists`. `503` when Plex can't be reached, `404` for a missing template. Sign in with Plex then lands on that profile, and the Seerr API lists profiles linked to Plex with `userType` 1 and their `plexUsername`.

Person invites are the same as Settings > People > Invites: `GET/POST /api/profiles/invites` (admin, or an admin API key). `POST` takes `{preset: {template_id}, note?, expires_hours?}`; a new one lasts a week (168 hours, 1 to 720) unless `expires_hours` says otherwise, works once, and whoever opens it makes their own profile following that template.

### Workers: background work on another computer (`/api/workers`)

A worker is a program on another computer (Processync) that takes song analysis, loudness, intro marker, preview thumbnail and Hear fingerprint jobs. It has its own Ed25519 key, and pairing it is the owner's yes in Settings > Devices > Workers.

Every request but the first is signed. The signature is over `METHOD`, the path, a unix timestamp, a nonce and the lowercase hex SHA-256 of the raw body, one per line:

- `X-Worker-Id`: the SHA-256 hex of the public key. `X-Worker-Pubkey`: the key, base64url without padding.
- `X-Worker-Timestamp`, `X-Worker-Nonce`, `X-Worker-Signature` (base64url).

The clock may be 5 minutes off, a signed request counts once (`401 replayed_request`), and a body may be 1 MB (`413`), a result 4 MB, a thumbnail sheet 32 MB. A worker's key reaches the routes below and nothing else (`403 worker_not_allowed`).

Pairing:

- `POST /api/workers/claims` `{public_key, hostname, platform, worker_version}`, unsigned: `{claim_id, short_code, expires_in}`. Show the code and the first 12 characters of the ID. `429 too_many_claims` when too many are waiting.
- `GET /api/workers/claims/<claim_id>`: `{status}`, one of `pending`, `approved`, `denied`, `expired`. An approved worker starts switched off.

Work:

- `POST /api/workers/heartbeat` `{worker_version, capabilities}`: `{enabled, server_time}`. `enabled` is false while the owner has it or all workers switched off, or every kind of work it does. `capabilities` says what it can do: `job_types` (the kinds it takes, `["analysis"]` when missing), `ffmpeg`, `fpcalc`, and `video_codecs` `{hevc: false, ...}`, where `false` means it's given no films in that format.
- `POST /api/workers/jobs/claim` `{types: ["analysis", "loudness", "markers", "thumbnails", "hear"], max_jobs?}`: `{job_id, type, version, lease_seconds, item, input: {url, size_bytes}, params}`, the first of those types with something to do, or `204`. `item` is `{file_id, track_id}` for a song, `{media_file_id}` for a film or episode. The job is this worker's for 10 minutes, one at a time: asking again before it's done gives the same job. A fingerprint is a second or two of work, so with `max_jobs` over 1 a `hear` answer is `{jobs: [...]}`, up to 8 of them.
- `GET /api/workers/jobs/<job_id>/input`: the file, ranges work. Films are sent slower while somebody plays something.
- `POST /api/workers/jobs/<job_id>/heartbeat`: 10 more minutes.
- `POST /api/workers/jobs/<job_id>/result-file/<name>`: one thumbnail sheet, the raw jpeg, named `0.jpg`, `1.jpg` and so on. All of them go up before the result. `400 sheet_refused` for a bad name, `413` for one that's too big.
- `POST /api/workers/jobs/<job_id>/result`: `400 invalid_result` when it doesn't check out. Five of those or failed jobs in an hour, and the worker gets no jobs for an hour. By type:
  - analysis: `{analysis, embedding_b64}`.
  - loudness: `{loudness: {integrated_lufs, true_peak_db, analyzer_version}}`. The server works out the gain.
  - markers: `{markers: {duration, algo, prints: {head, tail, body}, visual}}`. A print is `{fp_b64, env_b64, offset}`, or left out when there's no sound. `body` only when `params.recaps` asks for it. A film has no prints, only `visual` `{start, end, confidence}` for its credits, or `null`.
  - thumbnails: `{thumbnails: {duration_s, total_bytes, sheets: [{name, size_bytes, sha256}]}}`.
  - hear: `{hear: {format_version, blob}}`, `blob` being the fingerprint in base64, of the kind `params.format_version` names. The server hands it to MetaSync.
- `POST /api/workers/jobs/<job_id>/fail` `{error}`: gives the file back. It isn't offered to that worker again for a week, the server and other workers still take it. An error that starts with `the worker's channel failed` or `the result couldn't be delivered` counts against nobody, and the file comes back to the same worker after an hour.

The owner (admin):

- `GET /api/workers`: `{enabled, analysis_on, loudness_enabled, markers_enabled, thumbnails_enabled, hear_enabled, workers: [{id, name, fingerprint, platform, worker_version, enabled, revoked, flagged, flagged_reason, flagged_until, jobs_completed, jobs_failed, last_seen_at, created_at}]}`. `analysis_on` is whether song analysis runs on this server at all.
- `PATCH /api/workers/<id>` `{enabled?, name?}`, `DELETE /api/workers/<id>`: revoke it, for good.
- `PATCH /api/workers/settings` `{enabled?, loudness_enabled?, markers_enabled?, thumbnails_enabled?, hear_enabled?}`: all workers on or off, or one kind of work.
- `GET /api/workers/claims`, `POST /api/workers/claims/<claim_id>/approve`, `POST /api/workers/claims/<claim_id>/deny`.

### Soul City for the TV apps (`/static/screensaver/roku/`)

The Roku app and the Shield's native screensaver draw the web player's Soul City themselves, from a *pack* of art baked from the web's own renderer (`scripts/screensaver_pack`). A paired device fetches it with its token (`@device_playback`); the urls pass the login, launch PIN and profile gates and never change between versions:

- `GET /static/screensaver/roku/city.json`: the index. `{format, version, tile, tiles, seed, frozen, plan, events, layers: [{i, layer, variant, file, x, y, w, h}], sprites: {key: {file, w, h, ...}}, audio}`. `file` paths are relative to a scale folder. A light mask (`emit-<parent>-N`) covers its parent's whole box and is nearly all empty, so it also has `lit: {file, x, y, w, h}`: the part with light in it, placed as fractions of that box. Draw that one; `w: 0` means there is nothing to draw.
- `GET /static/screensaver/roku/pack.json`: the manifest. `{version, files: {path: {sha256, size}}}`, every file but itself.
- `GET /static/screensaver/roku/fhd/<file>` and `/hd/<file>`: the art at 1:1 (1080p) and 2/3 (720p, and low-memory sticks): `tiles/world-night-NN.png`, `tiles/water-{night,day}-NN.png`, `sprites/<key>.png`.
- `GET /static/screensaver/roku/audio/city-pad.wav`: the city's mood, a 36 s loop.

`city.json` and `pack.json` are sent `Cache-Control: no-cache` (always revalidated); the art under them `max-age=3600`. An app asks for art with `?v=<version>`, the version its `city.json` said: when that isn't the pack being served, the file answers `409` `{status: "stale", version}` with `Cache-Control: no-store`, so art of one pack never lands in another pack's index; the app reads `city.json` again and asks for the new version's art. A request without `v` (older apps) is served as before; `city.json` and `pack.json` are never refused for a `v`. `version` is a hash of everything the pack is made from (the renderer, its art, the bake), so it changes only when the city does.

The Docker image has the pack built in. A server installed from source has none: the first request for any of these files answers `503` `{status: "downloading", error}` with `Retry-After: 30`, and starts a background download of the pack CI built for this server's own source (GitHub release `roku-city-<version>`: `soulsync-roku-city.zip` and its manifest `soulsync-roku-city.json`, which adds the zip's sha256). Every file is checked against its sha256 before the pack is swapped into `<data folder>/screensaver-roku` (the folder the music database is in); nothing is installed on a mismatch. A failed download answers `503` `{status: "failed", error}` in words and is tried again 10 minutes later. When the server is updated and the city changed, the old pack keeps being served (`X-Soul-City-Pack: updating`) while the new one comes down. An older server without the route answers `404`.

`format` (an integer, now `1`) is the layout of `city.json`. An app that reads another format says which side to update (an older pack: the server; a newer one: the app) instead of drawing it. A pack in `webui/static/screensaver/roku` (the Docker image's, or one baked by hand) is served only while its `version` is the server's own; after an update that changed the city it keeps being served (`updating`) while the matching pack downloads. The download streams to a file in the data folder, never memory. Leftovers of an install cut off by a restart are swept after an hour, and a swap that fails puts the previous pack back.

### Music apps: the Subsonic / OpenSubsonic API (`/rest`)

SoulSync answers the Subsonic API (version 1.16.1) with the OpenSubsonic additions at `/rest/<method>` and `/rest/<method>.view`, GET or POST (form fields count like query ones). `f=json`, `f=jsonp&callback=<name>` or XML (the default). Every answer is HTTP 200 with `subsonic-response`: `{status, version, type: "soulsync", serverVersion, openSubsonic: true}`, and on a refusal `error: {code, message}`.

Signing in is always a paired music app, never an API key and never a profile's own password:

- `apiKey=<device token>` (OpenSubsonic `apiKeyAuthentication`), on its own.
- `u=<profile name>` with `t=md5(app password + s)` and `s=<salt>`, or `p=<app password>` / `p=enc:<hex>`.

Error codes: `10` a required parameter is missing, `40` wrong username or password (also after 10 wrong tries a minute from one address), `43` an API key with a username or password, `44` an unknown or unpaired API key, `50` not allowed (no profile picked yet, the profile lost **Use music apps**, or something a music app may not do), `70` not found (also a song this profile can't play, or a file SoulSync can't read with the media server switch off), `0` anything else. A device token in `X-Device-Token` works on `/rest` too, with the device gate's JSON refusals. `getOpenSubsonicExtensions` answers without signing in: `apiKeyAuthentication`, `formPost`, `songLyrics`, `transcodeOffset`, `topSongsByArtistId`. `stream` converts to `format=mp3|opus|aac|flac`: aac goes out in ADTS (iOS apps play it), flac only from a lossless file that isn't flac already (a lossy file asked for as flac goes out as itself, and a flac stream has no size estimate). `getTopSongs` takes `id` (an artist id) or `artist` (a name): the songs this profile plays most first, then the artist's most popular from Last.fm or ListenBrainz, then the rest.

Ids are typed: `ar-<id>` artist, `al-<id>` album, `tr-<id>` song (a bare number is a song), `pl-<id>` playlist, `mx-<n>` a Daily Mix. One music folder, id `1`.

`playCount` and `played` are the profile's own when it has a listening history of its own, the server's otherwise. Songs carry `albumArtists` and `displayAlbumArtist` next to their own credits. `getScanStatus` is `scanning` while the library is being read, `count` its songs.

Songs carry OpenSubsonic `replayGain` (`trackGain`, `albumGain`, `trackPeak`, `albumPeak`, `baseGain`), from the file's ReplayGain or Opus R128 tags, or SoulSync's own measurement when the file has none.

Methods: `ping`, `getLicense`, `getOpenSubsonicExtensions`, `tokenInfo`, `getUser` (its own profile only), `getScanStatus`, `getMusicFolders`, `getIndexes`, `getArtists`, `getArtist`, `getAlbum`, `getSong`, `getMusicDirectory`, `getGenres`, `getAlbumList` / `getAlbumList2` (`random`, `newest`, `highest`, `frequent`, `recent`, `alphabeticalByName`, `alphabeticalByArtist`, `starred`, `byYear`, `byGenre`; `size` up to 500), `getRandomSongs`, `getSongsByGenre`, `search2` / `search3` (an empty query pages through the whole library), `getStarred` / `getStarred2`, `star` / `unstar` (`id`, `albumId`, `artistId`, each repeatable), `setRating`, `scrobble` (`submission=true` records the play, `false` is now playing), `getNowPlaying` (this profile's), `getPlaylists`, `getPlaylist`, `createPlaylist`, `updatePlaylist`, `deletePlaylist`, `getCoverArt` (`size`), `getLyrics`, `getLyricsBySongId`, `stream`, `download`, `getSimilarSongs` / `getSimilarSongs2`, `getTopSongs`, `getArtistInfo` / `getArtistInfo2`, `getAlbumInfo` / `getAlbumInfo2`, `getPlayQueue`, `savePlayQueue`. `getBookmarks`, `getPodcasts`, `getNewestPodcasts`, `getInternetRadioStations` and `getShares` answer empty; `startScan` answers `50`; `jukeboxControl` answers code `0`, "Jukebox isn't supported." (the way apps read a jukebox that's off, matching `jukeboxRole: false` in `getUser`). A song's `artistId` and `artists` are its own credits, so a compilation track is its performer's, not Various Artists'; `getArtist` on an artist with no album of their own answers with the albums they're on (`roles: ["artist"]`).

A friend whose music is in the lists here (`PUT /api/friend-servers/<id>/music`) is a music folder of its own in `getMusicFolders`: `musicFolderId` picks yours or theirs, without it an app gets both. Their ids start with `far-`, `fal-` and `frt-`. A song of theirs that is starred, queued or put in a playlist becomes an `otf-` song, known by its name, and plays from the friend as long as they have it. Their albums and artists can't be starred.

What a request sees is its profile's: its library (own-library rules), less explicit music when the profile hides it, its playlists, stars, ratings, play queue (one per app) and plays. A starred song is a Liked Song. Starring a song the profile has no file for adds it to the wishlist (may download) or makes a request (may only ask), else `50`. Mirrored playlists, Liked Songs and Daily Mixes are `readonly: true`. Daily Mixes are left out when **Show Daily Mixes as playlists** is off in Settings > Devices (`music_apps.show_daily_mixes`, `show_daily_mixes` on `PUT /api/devices/music-apps/settings`), and a mix is left out when the profile has a playlist of the same name.

`stream`: the file with `Range` / `206`, unless `format` (`mp3`, `opus`) or `maxBitRate` asks for less, then converted by ffmpeg on the fly (`timeOffset` seconds to start later, `estimateContentLength=true` for a `Content-Length`). `format=raw` always sends the file. At most 4 conversions run at once; past that, and without ffmpeg, the file goes out as it is. A song whose file SoulSync can't read is `70`, unless its media server's switch is on: then SoulSync proxies that server's stream, the response carries `soulsyncStreamVia: <server>` and the song in every list carries the field `soulsyncStreamVia`.

Admin (Settings > Devices > Set up a music app):

- `GET /api/devices/music-apps`: `{profiles: [{id, name}], addresses, bridge: [{id, name, on, active}], transcode_format, transcode_slots, slots_range: [min, max], formats, ffmpeg}`. `profiles` are the ones with Use music apps.
- `POST /api/devices/music-apps` `{profile_id, name?}`: `201 {device_id, name, server, addresses, username, password, api_key, qr_text}`. A paired device for that profile with its own app password (kept encrypted) and API key, both shown this once. Unpair it like any device; its password goes with it. `400` for a profile without Use music apps.
- `PUT /api/devices/music-apps/settings` `{bridge?: {plex|jellyfin|navidrome: bool}, transcode_format?: "mp3"|"opus"|"aac", transcode_slots?: 1-16}`: answers like the GET. `transcode_slots` is how many songs convert at once (4 by default); a stream past that waits up to 20 s for a slot, in arrival order, then gets Subsonic error 0 ("busy converting, try again"), never the original file. Each switch is "Stream files SoulSync can't read through <server>", off by default.

---

## MCP for AI clients

SoulSync can act as an MCP server, so an AI app like Claude can search for music, check what you already own, download things for you, help you look after the library, and change settings.

### Turn it on

Go to **Settings > System > API > MCP for AI clients** and tick **Answer MCP requests at /mcp**. While it's off, `/mcp` answers `404`.

### Connect a client

Add `http://<host>:8008/mcp` as a remote (streamable HTTP) MCP server and send a SoulSync API key as a Bearer token. For Claude Code:

```bash
claude mcp add --transport http soulsync http://localhost:8008/mcp --header "Authorization: Bearer sk_..."
```

Both protocol styles work: `2026-07-28` (no handshake) and `2025-03-26` through `2025-11-25` (initialize first). Requests from a browser page on another site are refused, so a key that leaks into a web page can't be used from there.

### What a key can do

Every tool call runs as the matching `/api/v1` request with your key, so the usual rules apply: the same scope checks, the same profile, and the same 60 requests a minute.

- An **admin** key gets all 70 tools.
- A **read** key only gets the tools that look things up. Maintenance, the metadata history, the logs and the settings are not among them, they name files on disk. A write tool still answers `403` if one is ever called with a read key.
- API keys and passwords can't be read or set, whatever the key: a client only sees whether one is stored. Making or deleting profiles, cancel-all, blocklist clears and fixing all findings are never tools.
- **No tool removes a file** until a person turns on **Let them delete files** next to the MCP switch in the settings. That holds for `delete_song_file`, for the answers of `fix_finding` that remove a file, and for running a job that is set to remove files by itself. While it is off, no setting that makes SoulSync delete files by itself can be turned on over MCP either, for music or for movies and shows. No tool and no API key can turn it on, `PATCH /api/v1/settings` refuses it too.

### Writing plugins with an AI app

**Settings > Plugins > Make your own** makes a key that works for a day, on `/mcp` alone, even while MCP requests are off. It gets six tools and no others: `plugin_docs`, `plugin_list`, `plugin_files`, `plugin_write`, `plugin_try` and `plugin_log`. What it writes is a plugin that stays off until an admin switches it on.

### Tools

| Group | Tools |
|-------|-------|
| Status | `get_server_status`, `get_library_stats` |
| Your library | `search_library_artists`, `get_library_artist`, `list_artist_albums`, `search_library_albums`, `get_album_tracks`, `search_library_tracks`, `recently_added`, `recently_played` |
| Queues | `list_wishlist`, `list_watchlist`, `list_downloads`, `list_playlists`, `get_request_status` |
| Discovery | `recent_releases`, `similar_artists` |
| Video | `video_search`, `video_library`, `video_wishlist`, `video_downloads`, `video_calendar` |
| Getting music | `search_music`, `find_album`, `request_album`, `request_track`, `interactive_search`, `download_result`, `process_wishlist`, `remove_from_wishlist`, `watch_artist`, `unwatch_artist`, `scan_watchlist`, `cancel_download` |
| Getting video | `video_wishlist_add`, `video_follow` |
| What happened | `get_recent_activity`, `download_history`, `metadata_history`, `list_tag_writes`, `get_tag_write`, `list_backups`, `read_log` |
| Taking it back | `revert_metadata`, `undo_tag_write`, `adopt_backup` |
| Library maintenance | `inspect_library_item`, `list_maintenance_jobs`, `get_maintenance_job`, `list_maintenance_runs`, `get_maintenance_run`, `run_maintenance_job`, `run_maintenance_checks`, `stop_maintenance_job` |
| Findings | `list_finding_groups`, `list_findings`, `get_finding`, `fix_findings`, `fix_finding`, `undo_finding_fix`, `dismiss_findings`, `reopen_findings` |
| Wrong files | `delete_song_file`, `list_deleted_files`, `restore_deleted_files` |
| Settings | `find_settings`, `get_settings`, `change_settings`, `add_settings_item`, `remove_settings_item` |

To get a whole album, the client calls `find_album` with "Artist - Album" and then `request_album` with the id it returns. Every track goes on the wishlist and tracks you already own are skipped. For one track, `request_track` takes "Artist - Title".

To choose the file yourself, ask for an interactive search. `interactive_search` asks one download source for a library song or album, a wishlist song, a failed download or any words, and shows the hits with quality, size and whether the automatic search would take them. `download_result` downloads exactly the one you chose. A hit the automatic search would skip needs your yes, and so does leaving out the quality or AcoustID check for it.

To find out why something is the way it is, name the artist, album or song. `inspect_library_item` answers with everything the library knows about it: its values and what each source said, every provider id with where it came from, who changed what, open and past findings, what happened to it, and its files with their tags. `metadata_history` goes back through every change ever written down, by artist, album or song, by field, writer, source and time. `get_maintenance_run` says what one job run did, `get_finding` what a fix changed, and `read_log` finds the lines behind it by level, logger, text, job and time. Passwords and tokens are blanked in the log.

To look one album or song over, ask for just that: `run_maintenance_checks` takes the id of an artist, an album or a song and runs the maintenance jobs on that alone, `list_findings` with the same id shows what they found. A single job runs on one with `run_maintenance_job`.

To look after the library, ask the client what the maintenance jobs found. `fix_findings` fixes up to 20 findings at a time, only of the types that write SoulSync's own data or tags. What moves or deletes files, starts downloads or needs a decision goes one at a time through `fix_finding`, which says what it would do until it is called with `confirmed`. The same holds for running a job that is set to change things by itself. `metadata_history` shows who changed what, and `revert_metadata` takes it back after a preview. There is no tool that fixes or dismisses everything at once.

To get rid of a wrong file, `delete_song_file` takes the id of one song. The first call deletes nothing, it says which file it is and gives a token; the second call sends the token once you said yes. If the file changed in between, the token is refused. The file goes to the deleted-files folder: `list_deleted_files` shows what is in there and `restore_deleted_files` puts it back on disk. The library counts it as deleted until the `orphan_file_detector` job finds it and its finding is fixed with `index`.

To change a setting, say what it's about. `find_settings` looks through the words on the settings page, `change_settings` saves the way the page does and answers with before and after. That covers the settings page, the maintenance jobs, automations, quality profiles and what members may do. Sign-in settings, folders, media servers and anything that makes SoulSync act by itself only say what would change until `confirmed`. Every change is written to the log.

---

## Lidarr compatible API

Some request apps only know how to talk to Lidarr. SoulSync can answer as Lidarr, so those apps send their album requests to SoulSync instead. Built for **Singarr** and **MusicSeerr 1.x**. MusicSeerr 2.0 and newer dropped Lidarr support, so it can't connect.

### Turn it on

Go to **Settings > System > API > Lidarr compatible API**:

1. Tick **Answer as Lidarr at /lidarr**. While it's off, every `/lidarr` route answers `404`.
2. Pick **Requests go to profile**. Requested albums land on that profile's wishlist.

### Connect the app

In the request app, set the Lidarr URL to `http://<host>:8008/lidarr` and paste a SoulSync **admin** API key as the Lidarr API key. A read key gets `401`. The app talks to `/lidarr/api/v1` like it would to a real Lidarr.

### What happens

- Artist and album lookups come from MusicBrainz.
- When the app asks for an album to be searched (on add, or with an album or artist search), every track of that album goes on the profile's wishlist and downloads like any other wishlist item. Tracks you already own are skipped.
- If the profile can't download on its own, every request waits for approval on the **Requests** page first.
- The app's "do we have it" view checks your SoulSync library.
- Deleting an artist or album in the app only removes it from SoulSync's Lidarr list. Files on disk are never touched.

### Supported routes

All under `/lidarr/api/v1`: `system/status`, `qualityprofile`, `metadataprofile`, `rootfolder`, `tag`, `artist` (list, lookup, add, edit, editor, delete), `album` (list, lookup, add, edit, monitor, delete), `track`, `trackfile`, `command` (`AlbumSearch`, `ArtistSearch`, `RefreshArtist`; other commands are accepted and do nothing), `queue`, `history` and `wanted/missing`.

### A playlist as a Lidarr list

The other way round: Lidarr can follow a playlist and add the artists on it. Open the playlist, **⋯ > Lidarr list > Make a link**, then in Lidarr add **Settings > Import Lists > Custom List** and paste the link as its **List URL**. It works whether the Lidarr compatible API above is on or off.

- `GET /api/playlist-feed/<secret>.json` is that link. No sign-in: the secret in it is the key, and it only reads this one list. `[{"MusicBrainzId": "<artist id>", "ArtistName": "..."}]`. Lidarr's Custom List reads artists only, never single albums or songs. A wrong or turned off link is `404`. A list that can't be worked out is `500` and never an empty list, so a Lidarr that cleans up after its lists doesn't drop artists over a busy database.
- `GET /api/mirrored-playlists/<id>/lidarr-feed` (the playlist's owner, or an admin): `{on: false}`, or `{on: true, path, songs, read_at, artists, waiting, unknown}`. `waiting` counts the credits MusicBrainz hasn't been asked about yet (one a second, in the background), `unknown` names the ones it can't place.
- `POST /api/mirrored-playlists/<id>/cover-art` `{style: "local"|"ai", design?, attempt?, show_name?}`: makes a cover to look at, nothing is changed yet: `{preview_url, style, design, show_name}`. `design` (with `local`): `collage`, `type`, `duotone`, `haze` or `poster`. `.../cover-art/name` redraws it with or without the name, `.../cover-art/apply` keeps it.
- `POST` the same address `{songs?: "missing" | "all", new_link?: true}` makes the link or changes it, `DELETE` turns it off. `missing` (the default) means the artists of songs nobody on the server has, so an artist leaves the list once you have their songs. If Lidarr's own **Clean library level** is on, use `all`.
- Artists you blocked stay off it. Deleting the playlist ends its link.

---

## Seerr compatible API

Apps built for Seerr (Jellyseerr, Overseerr) can use SoulSync's video side instead. They browse and search through SoulSync's TMDB data, see what's already in your library, and their movie and show requests land on SoulSync's video wishlist. Built for **Litefin** and its Jellyfin plugin.

### Turn it on

Go to **Settings > System > API > Seerr compatible API**:

1. Tick **Answer as Seerr at /seerr**. While it's off, every `/seerr` route answers `404`.
2. Pick **Jellyfin users with no profile request as**.

### Connect the app

In the app, set the Seerr URL to `http://<host>:8008/seerr` and paste a SoulSync **admin** API key as the Seerr API key. For Litefin that's the **Seerr Integration** on the Litefin plugin's page in your Jellyfin dashboard. A read key gets `403`. The app talks to `/seerr/api/v1` like it would to a real Seerr.

### Who asks

Each Jellyfin user requests as the SoulSync profile that picked that Jellyfin user under **Settings > Connections**, else the profile with the same name, else the profile picked above. A profile without the video side can't request, and a kids profile can't request a title over its rating cap.

### What happens

- A profile that can download gets it straight away: a movie goes on its video wishlist, and for a show every aired episode of the seasons asked for that isn't in the library yet. Asking for the newest season also follows the show, so its next episodes come too.
- A profile that can't download files a video request that waits on the **Requests** page. SoulSync requests pick a whole-show policy, so when the seasons asked for aren't all, the first or the newest, the request asks for every season and the note says which ones were picked. The admin can change it when approving.
- Request limits apply like they do in SoulSync.
- Cards show **Available** when it's in your library, **Partially available** for a show with episodes missing, **Processing** when it's on a wishlist, followed, approved or downloading, and **Pending** while a request waits. It's the same status the video pages show on their posters.
- Asking for something already on its way answers `409`, like Seerr does for a duplicate.
- Downloads use your normal quality profiles, and a 4K request uses the profile's 4K quality profile. There are no Radarr or Sonarr servers to pick.
- With the anime folder set, `service/sonarr` names anime's default as `activeAnimeProfileId` and lists anime's quality profiles beside TV's. Seerr apps send it for a series TMDB tags as anime. An anime show's request with no quality picked gets the profile's anime default, else the anime library's default quality profile.

### Seerr in front, SoulSync in place of Radarr and Sonarr

Keep Seerr as the place people ask, and let SoulSync fetch instead of Radarr and Sonarr (#2324). Seerr needs no Radarr or Sonarr for this.

1. In Seerr, go to **Settings > Notifications > Webhook**. Set the webhook URL to `http://<host>:8008/seerr/api/v1/webhook`, the authorization header to `Bearer <admin API key>` (a SoulSync admin key), keep the default JSON payload and tick the request events (pending, auto-approved, approved, declined).
2. Optional, for the full integration: in SoulSync, under **Settings > System > API > Seerr compatible API**, fill in **Your Seerr URL** (for example `http://seerr:5055`) and the **Seerr API key** (Seerr's Settings > General). **Test** checks both. The key is stored encrypted and never sent back to the browser.

What SoulSync does with each request:

- Each Seerr request id is handled once. The same webhook sent again, and the events Seerr sends because of what SoulSync told it, change nothing.
- With the Seerr URL set, SoulSync reads the full request from Seerr (`GET /api/v1/request/{id}`): who asked, the seasons asked for, and 4K. Without it, it uses what the webhook carries (the requester's name and the requested seasons).
- Who asked is matched to a profile by their Plex account (Sign in with Plex and profiles imported from Plex are linked to it), then their Jellyfin user, then their Plex name, then a profile with their name. Nobody matched acts as `X-Api-User`, then the fallback profile, or is refused when unknown users are.
- The request then follows that profile's rules, like any other: movies and TV separately, Download right away or Ask first, the rating limit, the request limit and the quality. A 4K request gets the profile's 4K quality profile, or is refused when it has none.
- With the Seerr URL set, Seerr hears back: a request SoulSync takes right away is approved in Seerr (`POST /api/v1/request/{id}/approve`), one its rules refuse is declined (`/decline`), and one waiting on SoulSync's **Requests** page is approved or declined there when you decide. A request declined in Seerr withdraws the one still waiting in SoulSync. When the files land, Seerr's media is marked available (`POST /api/v1/media/{id}/available`), or partially available while seasons asked for, or the rest of the show, are still missing. A movie is available once it has a file, not just a row left behind after one was deleted. 4K requests set Seerr's 4K status, once there's a 2160p file. Each of these is sent once, and every 20 minutes SoulSync sends anything an event missed. Seerr's own availability sync can mark a title unavailable again while the media server hasn't scanned a file SoulSync placed yet: for two weeks from the first time it told Seerr, SoulSync reads the request's media status back (newest first, each at most every 6 hours, remembered across restarts, stopping when Seerr doesn't answer) and says available again while it still has the file.

`POST /seerr/api/v1/request` takes the same Seerr fields when a webhook template posts there: `seerrRequestId` (or `request_id`), `notification_type` and `requestedBy` (`{plexId, plexUsername, username, jellyfinUserId}`). A body without them is a plain request, as before. Both answer `201` with the request when something was filed, `200` with `outcome` (`exists`, `refused`) or `duplicate` / `ignored` otherwise.

### Supported routes

All under `/seerr/api/v1`: `status`, `auth/me`, `user`, `discover/trending`, `discover/movies` (plus `upcoming`, `studio`, `genre`), `discover/tv` (plus `upcoming`, `network`, `genre`), `discover/genreslider`, `search`, `movie` and `tv` (details, `similar`, `recommendations`), `person` (with `combined_credits`), `collection`, `request` (list, create, cancel), `webhook` (Seerr's webhook agent) and `media`. Seerr's watch-later list, outside ratings and Radarr/Sonarr service lists answer empty, since SoulSync doesn't keep them.

---

## Audiobook search language

`GET /api/audiobooks/search?q=&type=&language=` searches the Audible catalogue (Apple when Audible has nothing). `language` is optional and takes any spelling of a language: an iso code (`de`, `deu`, `ger`, `pt-BR`), an english name (`german`, `brazilian_portuguese`, Audible's own values) or a native one (`Deutsch`, `Español`). It keeps only books whose own catalogue language matches; a regional edition counts as its language (`pt` takes Brazilian Portuguese, `pt-br` does not take European Portuguese). Variants fold together (`nb`, `nn` and `nynorsk` are `no`; `es-419` and `castilian_spanish` are `es`; `european_portuguese` is `pt`), and Cantonese (`cantonese`, `zh-HK`) is its own `yue`, never Chinese.

With a language, or with `facets=1`, each `page` reads a window of up to three catalogue pages of 50 (page 2 reads catalogue pages 4 to 6). The first page is asked like any search (another English store when this one won't answer, then Apple); once it comes back full, the rest of the window is read in parallel from the store that answered it, never another one, and stops where Audible's `total_results` or a short page says the catalogue ends. With a language every match in the window is returned, so `limit` does not apply. With `facets=1` and no language the results are the first `limit` of the window, and `languages` counts the whole window, so the counts are the same ones a language search would show.

Every answer carries:

- `language`: the key the filter used (`de`, `pt-br`, or a slug for an unmapped language), `""` for none.
- `languages`: `[{key, label, count}]`, the languages in everything read, most common first. The chosen language is counted the way the filter matches (Portuguese counts Brazilian Portuguese books too), and listed at `count: 0` when the results lack it. Books with no language are left out.
- `complete`: `false` when a catalogue page the window needed didn't answer, so an empty answer means "couldn't read it all", not "nothing in this language". `has_more`: the catalogue goes on past this window (`null` without a window).
- `language_applies`: `false` when Apple answered. Apple reports no language, so its results come back unfiltered.
- `storefront`, `storefront_language`: the store searched and its language key.
- `language_storefronts`: the stores that sell the chosen language (`["de"]` for German). Audible's catalogue API has no language parameter, so a language another store sells is found by switching `audiobooks.marketplace`.

Each result has `language_key` beside `language`. Apple results have `language: ""` (it was the store's country before); a one-time clean-up clears those stored country values from wishlist rows and from library books matched to an Apple result.

---

## ReadMeABook

SoulSync can fill audiobook requests made in [ReadMeABook](https://github.com/kikootwo/ReadMeABook) (#2592). It only reads ReadMeABook, through ReadMeABook's own API: `GET /api/requests?type=audiobook` with `Authorization: Bearer rmab_...` (an admin's API token). Approving a request there would start ReadMeABook's own download, so SoulSync never calls it.

Turn it on in **Settings → System → API**: the URL, the token, and how often to check (60 seconds unless changed, 30 at least). A request still waiting (`pending`, `awaiting_approval`, `awaiting_search`, `awaiting_release`, `failed`, `warn`) is matched by its Audible ASIN and filed for the asker's profile the way that profile asks in SoulSync. Each request is handled once, across restarts. ReadMeABook marks it available when its library scan finds the book.

Who asked (#2602, #2604): your mapping of that ReadMeABook user (kept by ReadMeABook's own user id, so a renamed Plex account still matches), then their Plex account, then a profile of exactly their name when only one profile has it. A disabled or Guest profile never matches. Someone unmatched is held until you map them (`readmeabook.unmatched: "hold"`, the default), then filed on the next check. Set it to `"profile"` to file them as `readmeabook.profile_id` with that profile's permissions instead.

Requests ReadMeABook is still `searching` are left to it. Turn on `readmeabook.take_searching` to take ones that have sat searching (by `updatedAt`) for `readmeabook.searching_stale_days` (7 unless changed), for when ReadMeABook has no indexers left (#2605).

The connection test reads every request with the same rule and says how many SoulSync would take, how many are held, handled, owned or still searching, beside ReadMeABook's own open count. It files nothing (#2606).

| Method | Path | What it does |
|---|---|---|
| `GET` | `/api/readmeabook/status` | The last check, any error, and the 20 requests handled most recently with what came of each (`wishlisted`, `requested`, `owned`, `refused`, `no_asin`, `failed`). Admin. |
| `POST` | `/api/readmeabook/check` | Check ReadMeABook now instead of waiting for the next round. Admin. |
| `GET` | `/api/readmeabook/users` | The ReadMeABook users seen: `rmab_user_id`, `name`, `mapped_profile_id`, the profile they file as now and how (`mapped`, `plex`, `name`, `unmatched`), and how many requests are `held` or `filed`. Admin. |
| `PUT` | `/api/readmeabook/users/<rmab_user_id>` | Map someone to a profile, `{"profile_id": 3}`, or `{"profile_id": null}` to take it off. Disabled and Guest profiles are refused. Admin. |
| `POST` | `/api/readmeabook/users/<rmab_user_id>/reconcile` | Their requests filed under another profile before they were mapped, moved to their profile by its own rules. `{"apply": true}` moves them; without it, it only says what would happen. A wishlist row comes off the old profile only when the request made it. Books owned, downloading, or waiting as a request are left. Admin. |

## Player home layout

The player's home page is laid out per profile and per screen, so a TV and a phone on one profile can each look different. Every player app (web, phone, TV) reads the same layout and draws it the same way. The contract lives in `core/player/home_layout.py`.

These routes use the signed-in session (the player's own), not an API key. Each profile only ever sees and changes its own.

### The layout

```json
{
  "version": 1,
  "billboard": true,
  "rows": [
    {"id": "continue", "style": "wide", "on": true},
    {"id": "top-movies", "style": "ranked", "on": true},
    {"id": "genre:movie:Horror", "style": "large", "on": true}
  ]
}
```

- `billboard`: the big rotating banner of what's new at the top.
- `rows`: drawn top to bottom. Skip a row that's `on: false`, one your app doesn't know, or one with nothing to show.
- `id`: a row from the catalog, or `genre:<movie|show>:<genre name>` for a genre row someone added.
- Collection rows: `collection:<collection id>`, one for each collection switched to show on home (see Player collections below). They come in on, together after `collections` (pinned first), titled with the catalog's `label` (the collection's name, with movies / shows added when two share one). A profile can turn one off or move it. One switched off home is dropped. Draw the members the profile can see, in order, and skip the row under `home_min` (3) titles.
- Library rows: `lib-recent:<library id>` ("Recently added in Movies 4K", posters, newest first, that library's titles only) and `lib-continue:<library id>` ("Continue in Movies 4K", what the profile started whose title is in that library) for each movie and TV library the profile can see, and `home-memories` ("On this day", the profile's home videos filmed on this day in earlier years, from `GET /api/player/home/memories`; skip it when there are none). A library's rows come at the end, off; "On this day" comes in on, after continue, once there is a home library. A row for a library that's gone or hidden from the profile is dropped. Titles use the library's name as it is now.
- One card per title: the rows built from every title (recently added, top 10, because you have, top rated, rediscover, genre rows) show a title once when it is in two libraries (same tmdb id, else same title and year). The card opens the copy in the main library and wears a small 4K chip when another copy is in a 4K library (`uhd` on the library). Library rows and library pages show their own copy.
- `style`: one of the four below. A row only takes the styles the catalog lists for it.

| Style | Draw it as |
|---|---|
| `standard` | the row's own cards: posters, squares or stills |
| `large` | the same cards, bigger |
| `wide` | 16:9 stills (a title's backdrop) |
| `ranked` | the first ten as posters, numbered 1 to 10 |

Every row on home is from the profile's own library.

### Routes

- `GET /api/player/home-layout?device=<id>`: `{layout, scope, catalog}`. `scope` is `device` when this screen has its own layout, `all` when it uses the profile's shared one, and `null` for the default. The layout is always clean: rows the server no longer has are dropped, a style a row can't take goes back to its default, and rows added since it was saved come back at the end, turned off. Except `favorite-channels`, which comes in switched on right after `live-guide` (it only has cards when the profile has favorite channels).
- `PUT /api/player/home-layout` with `{layout, device}`: saves it for this screen, or for every screen with `device: "*"`. Add `from_device: "<id>"` with `"*"` to make this screen follow the shared layout from then on. A layout that isn't this shape answers `400`.
- `DELETE /api/player/home-layout?device=<id>`: this screen goes back to the shared layout. Without `device`, every screen of the profile goes back to the default.

`device` is an id your app makes once and keeps: 8 to 64 letters, numbers, `-` or `_`.

### Player collections

- `GET /api/player/collections`: `{collections, pending, home_min, can_edit}`. Each collection is `{id, name, media_type, group, summary, poster, member_posters, pinned, members, missing, seasonal, home, guide, home_explicit, guide_explicit, home_default, guide_default, home_title}`. `members` are the library ids this profile can see, in the collection's own sort order. `home` and `guide` are the effective switches: an admin's choice (`*_explicit: true`) or the default for its kind (`*_default`). The default: pinned and in-season seasonal ones get both, the trending charts get home, franchises and studios get the guide, the rest neither. `home_title` is the home row's title. Guide channels are the collections with `guide: true`, in this order; an older server without the field means pinned ones only.
- `PUT /api/player/collections/<id>/placement` (admin) with `{home?, guide?}`, each `true`, `false` or `null` (back to the default). A key left out isn't touched. Answers the new `{home, guide, home_explicit, guide_explicit, home_default, guide_default}`; `403` for anyone else, `404` for no such collection.
- The Collection Studio API (`/api/video/collections`) takes and returns `show_on_home` and `show_in_guide` the same way (`null` = default) and adds the effective `home` / `guide` with `*_explicit` and `*_default` to each collection. Export and import carry them.
- Groups on the Collections page (#2942). `GET /api/video/collections` also answers `shelves` (`[{id, title}]`, the standard groups in page order), and each collection has `shelf` (the group it was put in by hand, or `null`), `auto_shelf` (the id of the one it's worked out to be in), `shelf_title` (the name to show), and `server_place`, `server_section`, `server_heading`, `server_sort_title` as last listed on the server (`null` when it isn't there). Create and update take `shelf`, `null` or `""` goes back to the worked out one; export and import carry it.
  - `POST /api/video/collections/bulk` with `{ids, shelf?, enabled?}` changes many at once and answers `{ok, updated}`, `400` with no ids or nothing to change.
  - `GET /api/video/collections/order` answers `{server, collections}`: the server's collections in its own order, each `{server_id, name, sort_title, section, media_type, count, smart, place, is_heading, heading, marked, seen_at}`. Empty separators (Kometa's, or a name drawn with lines) are headings. `POST /api/video/collections/order/refresh` lists the server again: `{ok, count}`, `502` when it can't be read.
  - `PUT /api/video/collections/headings` with `{server_id, heading}`: `true` or `false` says whether it's a heading, `null` goes by how it looks again.
- `POST /api/video/collections/kometa/folder` (admin) takes `{"path"}`, a folder on the server that holds `config.yml`, and returns its YAML as `{ok, files: [{path, text}]}` for the Kometa review. Connections and keys in `config.yml` are blanked, artwork folders are skipped, and links aren't followed.
- Collections that follow something, in place (#2966, Plex). A collection on the server is given a rule or a list and stays the same collection: same id, poster, title, text, order and place.
  - `GET /api/video/collections/server` rows have `follows`: `true` when SoulSync has a rule or a list for it, `false` when it's managed but holds the fixed list it was adopted with, or isn't managed.
  - `POST /api/video/collections/convert/plan` with `{items: [{server_id, name?, kind?, definition?}]}` looks at what each would follow and changes nothing. Without a `definition` it's told from what the collection holds: a franchise, genre, studio, network, director or decade. `kind` is `smart` or `list`, as for a collection.
  - `POST /api/video/collections/convert` with `{items: [{server_id, name?, kind, definition, full?, ranked?, by_hand?}]}` does it. By default nothing is ever taken out; `full` also removes what the rule or list doesn't have, `ranked` keeps the list's own order, `by_hand` leaves it out of the daily sync. What the collection was is stored first, and if the server doesn't take the change it's put back. Never wishlists anything.
  - Both run in the background and answer `{ok, total}`, `400` with nothing to do or no Plex, `409` while one runs. `GET /api/video/collections/convert/status?since=N` answers `{running, phase, what, done, total, checked, converted, undone, skipped, failed, name, error, results, next}`: `results` from number `N` on, `next` is the number to ask from. A plan's result: `{ok, server_id, name, section, media_type, definition_id, kind, definition, label, held, add, extra, missing, unknown, add_titles, extra_titles}`; one that can't be done: `{ok: false, server_id, name, skipped, error}`. A conversion's result adds `conversion_id, adopted, added, removed, total`.
  - `GET /api/video/collections/convert/history` answers `{ok, items: [{id, definition_id, server_id, name, at, held, adopted, edited}]}`, the last conversion of each collection. `POST /api/video/collections/convert/undo` with `{ids}` puts back what it held and followed; `adopted` ones are let go again. Its results have `lost`: titles that left the server since.
  - A definition can have `server_library` (only titles in that library of the server) and `rank_order` (the list's own order). A `PUT` without them keeps them; `server_library: ""` lets go of it.
- Collection artwork (#2790 #2791 #2792). Each collection takes and returns `art_source`: `follow` (the server's poster), `auto` (a chosen server poster, else the SoulSync collage), `generated`, `custom` (a hand-set poster url), or `null` / `"default"` for the default (adopted collections: the studio default; SoulSync-made: `generated`; a hand-set url: `custom`). Unknown values answer `400`. Each collection also comes with `art_source_effective`, `art_source_default`, `art_adopted`, `display_poster` (the url the card shows, or `null`) and `display_kind` (`server`, `composite`, `generated`, `custom` or `none`), plus `server_art_url`, `server_art_at` and `server_art_error` (tokens scrubbed); a single collection adds `linked` (it has a server collection). The player's collections answer uses the same display poster. A cached server poster is served at `GET /api/video/collections/<id>/poster?art=server` (and `/api/player/collections/<id>/poster?art=server`).
  - `custom_poster_url` holds the hand-set poster, apart from `poster_url`, which now only ever holds the SoulSync collage route. Create, update and duplicate take it; a plain url sent as `poster_url` still lands in `custom_poster_url`. Existing hand-set posters moved there on upgrade. `custom` shows and pushes `custom_poster_url`, `generated` only the collage, so switching between them loses neither.
  - Adopted collections: adopting reads the server's sort order and summary and records them as the baseline. A sync then sends only the sort, summary, pin or mode changed in SoulSync since; an untouched adopted collection is never written to (no meta, no reorder). Collections adopted before this record their current values as the baseline on their next sync and push nothing.
  - Deleting a collection also removes its cached server poster and its generated collage.
  - `GET /api/video/collections/artwork/default` answers `{default}`; `PUT` with `{default}` (`follow`, `auto` or `generated`) sets it, `400` otherwise. Display only, nothing is uploaded.
  - `POST /api/video/collections/artwork/server/preview` with `{ids?, filter?, media_type?, include_custom?}` (`filter`: `all`, `missing` or `generated`; `media_type`: `movie` or `show`; no `ids` means every collection) answers `{ok, server, items, counts, error}` from one listing of the server, with no downloads or writes. Each item is `{id, name, media_type, server_id, source, action, reason}`, `action` one of `update`, `unchanged`, `skip` or `fail`.
  - `POST /api/video/collections/artwork/server/refresh` with the same body starts the refresh in the background (`409` while one runs, `400` with no server). Progress comes over the `collections:server-art` socket event (`{running, phase, done, total, updated, unchanged, skipped, failed, name, error}`, about once a second); `GET /api/video/collections/artwork/server/status` is the fallback and adds `results` (`[{id, name, media_type, outcome, reason}]`) once it's done, or with `?results=1`. Never writes to the server; a failed download keeps the cached poster.
  - Adopting (`POST /api/video/collections/server/adopt`) with `{items: [{server_id, name?}]}` runs in the background: `{ok, total}` at once, `409` while one runs, `400` with no server or nothing to adopt. Progress comes over the `collections:adopt` socket event (`{running, phase, done, total, adopted, skipped, failed, name, error, left}`, about once a second) and at `GET /api/video/collections/server/adopt/status`. `left` is filled when it's done: `[{server_id, name, reason, failed?}]` for everything it didn't adopt, `failed` when it broke rather than having nothing to adopt. It then starts the same artwork refresh for what it adopted. The nightly sync re-caches follow and auto collections whose server poster moved.

The Movies, TV, Music and YouTube pages have the same contract, one layout per page:

- `GET /api/player/page-layout/<page>?device=<id>`: `{layout, scope, inherited, catalog}`. `<page>` is `movies`, `tv`, `music` or `youtube`, or one library's page `movies:lib:<id>` / `tv:lib:<id>`. `layout.rows` is `[{id, style, on}]` in order. `catalog.rows` lists every row the page can show with its `label`, `hint`, the `styles` it takes and whether it is `on` by default; the rows that are off by default are the extra ones a person can switch on. `catalog.genre_row` is the pattern for a genre row (`genre:movie:<name>`, `genre:show:<name>`), or `null` where the page has none. A library's page with no layout of its own follows its page's (`inherited: true`).
- `PUT /api/player/page-layout/<page>` with `{layout, device}` and `DELETE /api/player/page-layout/<page>?device=<id>`: as for home. A row that isn't the page's, or a style that isn't one, is `400`.
- Draw the rows that are on, in order, in their style. Skip a row you don't know or have nothing to show for.
- `GET /api/player/music/listening`: the Music page's listening rows, `{recent, heavy_rotation, top_albums, top_tracks, all_time_artists}`. Plays that matched a library track, as that library's albums (`album_id`), artists (`artist_id`) and tracks (`track_id`), each with `image_url`. Only what the profile may see.

Libraries:

- `GET /api/player/libraries`: the video libraries this profile can see, `[{id, kind, name, own_page, main, in_guide}]`. `kind` is `movie`, `show` or `home` (home videos). A library with `own_page` gets its own entry and page in the player; the rest are part of Movies / TV. Every home library has its own page. `in_guide` says whether the guide schedules its titles (home libraries start off). A library an admin hid from the profile is never sent, and its titles are refused everywhere the video API answers.
- `GET /api/player/video-catalog` also carries `libraries`, and every movie and show row ends with `library_id` (read it by name from `fields`). A title in no library folder is in its kind's main library.
- `GET /api/player/admin/libraries` (admin): `{libraries: [{id, kind, name, main, own_page, titles, hidden_from}], profiles}`.
- `PUT /api/player/admin/libraries/<id>` (admin) with `{own_page?: bool, hidden_from?: [profile id]}`. The main library can't have a second page, and an admin profile is dropped from `hidden_from` (admins see every library).

Home videos (clips from a camera or a phone, never looked up on TMDB; `scrap/HOME_VIDEOS_CONTRACT.md`). Every route takes the player session or a paired device's token, and answers only for home libraries the profile can see (a hidden one is `404`, like a clip that isn't there):

- `GET /api/player/home/overview?library=<id>`: `{library: {id, name, in_guide}, counts: {videos, first_year, last_year}, on_this_day: [Video], albums: [{key, name, path, count, first, last, covers: [video id]}], months: [{month: "2026-11", count}], sources, can_edit, scanning}`. No `library` is the first home library.
- `GET /api/player/home/memories?date=YYYY-MM-DD`: `{videos: [Video + library]}`, the clips filmed on this month and day in earlier years across every home library the profile can see, newest first, each with the home library it is in. `date` is the viewer's day (the server's when left out). No home library, or nothing that day: an empty list.
- `GET /api/player/home/videos?library=<id>&month=YYYY-MM | album=<key> | q=<text>&offset=&limit=`: `{videos: [Video], total}`. The timeline is newest first, an album oldest first; `limit` is at most 200. A missing clip stays in its album (`missing: true`) and leaves the timeline.
- `GET /api/player/home/video/<id>`: a Video plus `{frames: [{at_s, url}], file_name, auto_title, auto_filmed_at, filmed_source, notes, thumb_at_s, edited, library, can_edit}`.
- `PUT /api/player/home/video/<id>` with any of `{title, filmed_at, thumb_at_s, notes}`; `null` puts a field back to automatic. Admins, or everyone who can see the clip when player setup's `home_editors` is `everyone`. Edits survive every rescan.
- `GET /api/player/home/thumb/<id>`: the clip's picture (jpeg). `GET /api/player/home/frame/<id>?at=<seconds>`: a frame to pick from.
- Admin: `GET /api/player/home/sources` (`{server, libraries: [{title, count, on, root, videos}], folders: [{path, root, videos}], scan}`), `PUT /api/player/home/sources` with `{home_more?: [library name], folders?: [path]}` (saved, then what's new is read at once), `GET` / `POST /api/player/home/scan` (`{root?}`), `POST /api/player/home/folder-check` with `{path}`.
- A Video is `{id, title, filmed_at, duration_s, width, height, album, album_key, thumb_url, progress: {position_s, watched}, missing}`. It plays through the playback routes as item type `home`, and downloads as `home` or a whole album as `home_album`.

The sidebar's order is two of the profile's player settings (`GET` / `PUT /api/player/settings`): `sidebar_order` and `sidebar_hidden`, each a list of places, a page (`/player/movies`), a library with its own page (`lib:<id>`) or a plugin's page (`plug:<id>`). `sidebar_plugins` lists the plugins whose page is there at all. Places stay in their section; one the order doesn't name keeps its usual spot after the ones it does. Home can't be hidden.

### Playback

How the player, and paired apps, play something. Both routes take the signed-in session or a paired device's token (`X-Device-Token`), and both go through one check (`core/player/playable.py`):

1. A profile. Signed out, or a device that hasn't picked a profile, answers `401`.
2. The section: the profile's permission for that kind of item. A paired app only plays what its kind of app is for; a music app plays tracks.
3. The item: in the profile's library and inside its limits (a kids rating cap, hidden explicit music), with a file to play.

`item_type` is `track` (library v2 id), `movie` or `episode` (library id), `youtube` (a downloaded video's id) or `audiobook` (its library key). `?part=` picks a movie or episode file version (a media file id), or an audiobook's part (0 based).

- `GET /api/player/playable/<item_type>/<item_id>`: `{mode, url, mime, duration, parts, chapters, verdict}`, how to play it, never where the file is. `parts` and `chapters` are an audiobook's timeline, read from its files: each part's `start` and `duration` in seconds on the book's clock, and each chapter's `start` and `title`. `verdict` is a video file's direct-play verdict (`yes`, `maybe` or `no`, with `reasons`). For a player that can't send headers (Roku), the answer also carries signed twins of its addresses: `stream_url` (what `url` plays), `stream_fallback_url` and `stream_transcode_url`. Each is the same path on `/api/player/token-stream/...` or `/api/player/token-transcode/...` (with `/start` for a converted seek) and a `?ct=` token for this profile, this item and its file, good for six hours. A token made by a paired device stops working as soon as that device is revoked, removed, or moved to another profile. The converter also answers as VOD HLS: the same `stream_url` or `stream_transcode_url` with `/index.m3u8` before the query is a playlist of the whole item in 6-second MPEG-TS segments, each carrying the same token and picks (`q`, `audio`, `burn`, `delay`, `gain` and the declared codecs), for a player that can't play the converter's fragmented MP4 (Roku's video node). The answer says so with `token_transcode_hls: true`; a new pick starts a new conversion and stops the old one. A device that plays more than a browser (Roku) says so with `containers` (e.g. `mkv,mp4`) and `acodecs` (e.g. `aac,ac3,eac3`) beside `codecs`: the file is then judged for that device (`verdict.for` is `device`), plays as it is when the device decodes it, and when it can't, only the part it can't decode is converted (its converter links carry the same three, so seeking plans the same way). Without both, the browser rules apply.
- The volume, for a player that can't turn its own sound up or down (Roku's video node only mutes): `gain=0` to `gain=150`, in percent of the file's own (100), on `playable`, on the converter and on its signed HLS. The stream then comes at that volume: a film keeps its picture as it is and only its sound is made again (`transcode.reasons` says `sound at 130% volume`), and above 100 the loudest peaks are held back, so nothing distorts. `playable` says `gain_max: 150` when this server can do it (it needs ffmpeg); without it, leave `gain` away. A song and an audiobook answer `stream_transcode_url` too: with `/index.m3u8` before its query it is a playlist of the sound alone (AAC, 256 kbps; one part of a book at a time) at the `gain` you add, their only converted form. Its segments are 2 seconds long (6 for anything over an hour), so a player that has to go on at the start of one repeats next to nothing. Each volume is a stream of its own, so wait for the last press before you ask for one.
- A song's equalizer and even loudness, for the same players: on a song's signed HLS (`stream_transcode_url` with `/index.m3u8` before its query), beside `gain`. `eq=6,4,0,0,0` is five gains in dB (-12 to 12, decimals allowed) for 60, 230, 910, 3600 and 14000 Hz; a curve that lifts a band turns everything down by that much first, so nothing distorts. `level=1` plays the song at the profile's loudness (its volume levelling settings; every song at the same loudness when those are off). The playlist works the level out once and writes it into its segments, so a song measured while it plays doesn't change halfway. `playable` for a track says `eq_bands` (those frequencies) and `levels: true` when this server can do it; without them, leave both away. A flat curve is the same as none.
- A film's sound, for a living room: `even=on` holds loud scenes down and brings quiet ones up, `even=night` does it harder, `voices=1` brings speech up over music and effects, and `level=1` plays the film at the loudness of the profile's other films ("Level video loudness", whether that's on or not). They go on `playable`, on the converter and on its signed HLS, for films, episodes, YouTube videos and home videos; each makes the sound again and copies the picture (`transcode.reasons` says what was done). `playable` answers `film_sound: {channels}` when this server can do it (it needs ffmpeg): the speakers of the track that plays, null when nobody knows. For a player that shapes sound itself but has only two channels to work with (a browser) there's `voices=surround`: only when the track has more than two, because voices have a speaker of their own there. When the server did it, the address says `voices=1`. The HLS playlist works `level` out once and writes it into its segments as `level_db`. With `even` a film is moved to -24 LUFS first. A film nobody measured yet plays at its own level and is looked at right then (a few seconds of reading), so the next play has it. The rules and their numbers are in `core/player/film_sound.py`.
- `POST /api/player/cast-token` also takes `even` (`on` or `night`), `voices` and `level` (both `true`) for a film or an episode: the TV then gets it converted with that sound. `level` alone doesn't convert a film that plays as it is.
- `GET /api/audiobooks/library/<asin>/about`: one library book's page for a player, readable with a paired device's token. `{book, about, series, by_author}`. `book` is the book as the library lists it. `about` is the catalogue's `summary` (plain text, paragraphs split by a blank line), `subtitle`, `publisher`, `release_date`, `language`, `genres` and `rating` (`{average, count}`), or `{}` when the book has no settled match or the catalogue doesn't answer. `series` is every book of its series in your library in reading order, this one included (empty when it has no series). `by_author` is up to 12 more of the author's books in your library, newest first.
- `GET /api/player/stream/<item_type>/<item_id>`: the bytes, with `Range` support (`206`), so a player can seek. A file SoulSync can't reach is relayed from your media server.

#### Volume levelling

- `playable` for a track adds `loudness: {track_gain, track_peak, album_gain, album_peak, reference_lufs, source}` for the file `stream` sends: gains in dB to reach `reference_lufs` (-18 unless the library's ReplayGain target was changed), peaks linear (1.0 is full scale), `source` `tags` (the file's ReplayGain or Opus R128 tags) or `measured` (SoulSync measured a file with none, and wrote nothing into it). `null` when nothing is known yet; that song's album is then measured next, in the background.
- A track's `stream` fetched whole (no `Range`) carries the same numbers as `X-Loudness-Reference` and `X-ReplayGain-Track-Gain` / `-Track-Peak` / `-Album-Gain` / `-Album-Peak` headers, for a client that downloads songs ahead.
- `GET /api/player/loudness?ids=1,2,3` (up to 500 library track ids): `{reference_lufs, tracks: {"<id>": {...} or null}}`, a queue's worth at once.
- `playable` for a movie or episode adds `loudness: {integrated_lufs, true_peak_db, lra, audio_stream}` once the video Loudness maintenance job has measured its file (the first audio track), else `null`.
- `playable` for a movie, episode, YouTube or home video adds `quality`, the badges every player shows top right while its controls are up: `{resolution, hdr, audio: {codec, channels, atmos}, delivery, converted_to}`. `resolution` is `4K`, `1080p`, `720p`, `576p`, `480p` or `SD`; `hdr` is `Dolby Vision`, `HDR10+`, `HDR10`, `HLG` or `HDR`; `audio.codec` is the file's (`TrueHD`, `DTS-HD MA`, `EAC3`, `AAC`...), `audio.channels` `7.1`, `5.1`, `Stereo`..., `audio.atmos` true for an Atmos track (with `&audio=<n>` it's that track's, when the player has read the file's tracks). `delivery` is `direct` (the file as it is) or `converted`; a converted answer adds `converted_to`, what the viewer gets of what changed: the smaller picture (`1080p`), else `H.264`, then `SDR` when HDR is tone mapped and `AAC stereo` when the sound is converted, joined with ` · `. These are the file's facts from the library, never a guess: a fact nobody knows is left out (never `null` or empty), so a player shows only the badges it gets. `delivery` is always there.
- The profile's player settings hold `loudness_mode` (`off`, `track`, `album`, `smart`; smart is album gain while an album plays in order, track gain otherwise), `loudness_target` (LUFS, -24 to -10, default -18), `loudness_preamp` (dB, -12 to 12), `loudness_prevent_clipping` and `video_loudness`. The rule every player applies is in `core/loudness.level_db`.

#### Songs a browser can't play

A song whose codec no browser plays (ALAC, AIFF, WMA, APE, WavPack, TTA, DSD and the like) is converted once by ffmpeg into a file a browser plays, and kept. It's decided by the real codec, read once with ffprobe and remembered: an `.m4a` is ALAC or AAC. MP3, AAC, FLAC, Opus, Vorbis and WAV are never converted. Lossless becomes FLAC at the same sample rate and bit depth (32 bit and float become 24 bit, DSD becomes 88.2 kHz 24 bit), lossy a browser can't play becomes 256k AAC, and audio a browser plays in a box it doesn't open (Opus in `.mka`) is copied out untouched. The copy is a real file, so `Range` and seeking work.

A player on a slow or metered connection can ask for a smaller copy of any song: `?kbps=320`, `256` or `128` on `playable/track/<id>` or on `stream/track/<id>`. It's AAC in an `.m4a`, made once and kept with the others, with `Range`. A song that's about that small already comes as it is. `playable` then adds `smaller: {kbps, ready}` and starts making it. When it can't be made, `stream` answers with a redirect to the song itself (`kbps=0`), so a player that keeps parts of a file never mixes the two. `GET /api/player/settings` lists the sizes there are in `song_kbps`, empty without ffmpeg; a server without that key ignores `kbps`. A whole song fetched that way says its size in `X-Song-Kbps`.

An app that only plays MP3 (a game, say) asks with `?format=mp3` on `playable/track/<id>` or `stream/track/<id>`. An MP3 comes as it is, anything else as an MP3 made once and kept with the others, with `Range`: 192 kbps, or what `&kbps=320|256|128` says (that makes a big MP3 smaller too). When it can't be made `stream` answers `503 convert_failed` with a `message`, never the file in its own format. Only for songs this server reads from its own disk.

`playable/track/<id>` also says what the library's file is: `audio: {format, bitrate_kbps, sample_rate, bit_depth, size_bytes, quality_tier, lossless}`, null when that's not known. A whole `stream` (no `Range`) carries the same as JSON in `X-Song-Facts`.

The copies live in `player-cache/songs` beside the music database (`SOULSYNC_SONG_CACHE_DIR` moves it), never beside your music. Each is keyed by the file's path, size and modified time, so an edited file is converted again and its old copy goes. The same song asked for twice at once is converted once. The cache keeps under `player.song_cache.gb` (5 GB by default), songs played longest ago going first. Paired apps and music apps are unchanged: they get the file itself.

- `playable` for such a track says `converted: {from, to, ready}` (`ALAC`, `FLAC`), with `url` ending `?convert=1` and `mime` the copy's. `ready` is false while it's converting (it starts the moment `playable` is asked). Without ffmpeg there's no `converted`: `verdict` is `no` and `transcode_unavailable` says why.
- `GET /api/player/stream/track/<id>?convert=1`: the bytes a browser plays. A song that needs it comes from its converted copy, made first if it isn't yet (the request waits); anything else is the file. A `HEAD` gets a song ready without sending it. `503 convert_failed` when ffmpeg couldn't.
- Apple's browsers guess where a seek lands in a plain FLAC and get it wrong. A browser with the cookie `ss_flac=mp4` (the web app sets it there), or an app that adds `flac=mp4` to `playable` or to `?convert=1`, gets FLAC in an MP4 instead: the same audio copied out, not encoded, with its index in front. `url` then ends `?convert=1&flac=mp4`, `mime` is `audio/mp4`, and there's no `converted` for a file that was FLAC already. If it can't be made, the FLAC itself comes.
- `POST /api/player/cast-token` for such a track gives `content_type` of the copy, and `cast-stream` sends it.
- The converting settings below carry `song_cache: {bytes, songs, gb, gb_range}`; `PUT` takes `song_cache_gb` (1-500). `POST /api/player/converting/song-cache/clear` (admin) empties it and answers like the GET, plus `cleared`.

Refusals are `{error, message}`: `403 restricted` for something over the profile's limits, `404` for something not in the library or without a file. Podcast episodes don't come here: they stream from the feed's host through the podcast side's audio proxy. `GET /api/podcasts/show?url=<feed>` is a show with its episodes; a page that lists shows adds `limit=<n>` (the newest n, plus any this profile is part way through) and `brief=1` (no notes, descriptions as plain text up to 300 characters, an episode's picture only when it isn't the show's), since a whole feed can be several MB.

#### Converting video for a browser

A video a browser can't play as it is (an MKV, HEVC, AC3 or DTS sound) is converted by ffmpeg as it streams. Only what has to change is converted: a stream a browser already plays is copied untouched, so a common H.264 file with AC3 sound only has its sound converted. Video is converted to 8-bit H.264 at 1080p at most, and HDR is tone mapped so it doesn't come out washed out. A device that decodes HEVC gets HEVC instead, when the server's GPU makes it (checked with a real one-frame encode, NVIDIA, Intel, VA-API, Apple and AMD; never the CPU or a Pi): up to 4K, and HDR10 or HLG stays 10-bit HDR when the screen shows HDR and the encoder takes 10-bit (NVIDIA, AMD AMF, Apple). The HDR10 metadata (mastering display, light level) goes through. Dolby Vision alone, and HDR for an SDR screen, are tone mapped as before. Sound becomes stereo AAC. A copied picture is converted after all when it's 10-bit or 4:2:2 H.264 (browsers, phones and Chromecasts can't decode it), or when its bitrate is over the picked quality's ceiling (1080p 8 Mbps, 720p 4 Mbps, 480p 1.5 Mbps).

The GPU is the admin's choice (auto, off, or one of NVIDIA, Intel Quick Sync, VA-API, Apple VideoToolbox, AMD AMF, Raspberry Pi), checked with a real test encode. On a GPU the file is decoded and scaled on the card too, where it can be. A GPU job that fails before its first bytes runs again in the same stream. When the card couldn't decode the file (AV1 on a GTX 10 series, say), the retry decodes on the CPU and still encodes on the GPU, at the same size and codec (a 4K HEVC conversion stays 4K HEVC); when the encoder failed, or that retry fails too, the whole job runs on the CPU (H.264, 1080p at most). Once the retry works the GPU is marked: a decode the card refused is remembered for that codec and bit depth (`decode_cpu` in the converting settings), kept across restarts for that card (NVIDIA's name, or an Intel or AMD card's PCI ids, so a new card gets its own go). The card then gets a second look, as it does after a restart: a made-up clip of the same kind. When it decodes that, the mark goes, so one broken file doesn't send every film to the CPU. Three such failures within an hour and it stays until the restart. An encoder is tested again and marked off (with ffmpeg's reason) when that fails too. **Test GPU** and changing the GPU setting forget both. Cast HLS sessions and offline copies retry the same way.

- `playable` for a movie, episode or YouTube video adds, when it's converted, `transcode: {video, audio, reasons, quality, tonemap, encoder}` (`video` and `audio` are `copy` or what they become; `reasons` reads like "AC3 audio to AAC"), and `url` points at the converted stream. A file that may play (`verdict: maybe`) keeps its direct `url` and adds `fallback_url`, the converted stream to switch to if the browser can't play it. `?q=1080p|720p|480p` asks for a smaller picture, converted. `transcode_unavailable` says why a file that needs converting can't be (no ffmpeg).
- HEVC out: `playable` decides it from the device's `codecs` (its hardware decoders: `hevc` in the list) and `hdr`, and the converter address it hands out carries `vout=hevc` (and `hdr=1`; `vh=1080` for a device whose `dec_h` stops at 1080p, which gets no 4K conversion). The converter, its signed twin and its HLS segments make HEVC only with `vout=hevc`, and only for a device whose declared codecs include HEVC; an address without it is H.264, as always. `transcode` then says `video: "hevc"`, with `hdr` (kept as HDR) and `height` (the picture's height as it comes out). A 4K conversion is `q=original` (the source's own size, 20 Mbps at most) or `q=2160p` (20 Mbps, for a connection that carries it); H.264 stops at 1080p, so `q=2160p` without HEVC is 1080p. In MP4 the track is tagged `hvc1`.
- Keeping up: a 4K conversion is timed as it starts (ffmpeg's `-progress`). When it makes less than 1 second of video per second, 10 seconds after its first frame, the server remembers that kind of source for 14 days (the encoder, the source's codec, HDR or not, 4K), and every later one starts at 1080p HEVC. A Roku's HLS session starts again at 1080p from the segment asked for; the converted MP4 stream is stepped down by the player when its buffer runs thin. A stream the player holds back (paused, buffer full) isn't judged. **Test GPU** forgets every pace.
- `GET /api/player/transcode/<item_type>/<item_id>?q=&part=&t=`: the converted stream, fragmented MP4, from `t` seconds. It can't seek by `Range`: to seek, start a new one at the new `t`. A few run at once; past that it answers `503 busy`.
- `GET /api/player/transcode/<item_type>/<item_id>/start?t=`: where a stream asked to start at `t` really starts, `{start, seek}`. Copied video can only start at a keyframe, so request `t=seek` and count the stream's time from `start`.

- `GET /api/player/converting/settings` (admin): `{slots, gpu, device, four_k, remote_bitrate_mbps, wake_drives, using: {key, label, device}, tried: [{key, label, works, reason}], broken: [{key, label, reason}], decode_cpu: [{key, codec, bit_depth, reason}], hevc: {key, label, works, ten_bit, reason} | null, pace: [{key, slow, speed, at}], last_fallback, devices, in_use}`. `hevc` is the GPU in use converting to HEVC (null until a device that plays HEVC asked); `pace` is each kind of 4K source timed at 4K (`key` like `nvenc:av1:sdr:2160`) and how fast. `PUT` the same path with any of `slots` (1-16), `gpu` (`auto`, `off`, `nvenc`, `qsv`, `vaapi`, `videotoolbox`, `amf`, `v4l2m2m`), `device` (`auto` or a `/dev/dri/renderD*` path), `four_k` (`ask`, `allow`, `never`), `remote_bitrate_mbps` (`0`–`200`, `0` = unlimited cap for non-LAN video streams), and `wake_drives` (`true`, `false`: a title's page starts the drive it's on); the GPU is found again at once.
- `POST /api/player/converting/test` (admin): finds the GPU again (clearing anything marked off) and runs a real 1 second 1080p clip through it, decoded, scaled to 720p and encoded. The same answer as the GET, plus `test: {ok, label, hw_decode, seconds, reason, note}`.

#### Subtitles in the player

- `GET /api/player/tracks/<item_type>/<item_id>?part=`: `{audio, subtitles, chapters}`. Each subtitle is `s<n>` (inside the file) or `x<n>` (a file beside it) with `language`, `kind` (`text`, `image`), `forced`, `sdh`, `external`, `ai` (made by Whisper on this server: `Movie.ai.en.srt`), `low_confidence` (an AI one Whisper wasn't sure of) and `delay_ms`, this profile's saved delay for that subtitle file.
- `pick` in that answer is what to start with: `{audio, subtitle, burn, audio_language, subtitle_language, by_hand, audio_by_hand, forced, file_audio, audio_count}`. `audio` is a track's `index`, `subtitle` an id or null for none, `burn` its number when it's a picture the converter has to draw in (`&burn=`; null when it's text, or when this server doesn't convert the picture it would be drawn on). `file_audio` is what the file starts with on its own. It comes from the profile's `audio_language`, `subtitle_language` and `subtitles` settings, and from what the profile picked by hand for this film or show, which wins (`by_hand`: the subtitle was, `audio_by_hand`: the audio was). `null` when it couldn't be worked out: take the file's own default.
- `PUT /api/player/track-pick/<item_type>/<item_id>?part=` with `{"audio": 1}` and / or `{"subtitle": "s2"}` (`null` for off): remember a track somebody picked, for the film or the whole show. Kept by language, so the next episode finds it at another number. Answers the new `{pick}`; `404` for a track the file doesn't have.
- `GET /api/player/playable/<item_type>/<item_id>?pick=1` says it one step earlier, for a player that starts before it has the tracks. The same `pick`, plus `made` (true: `url` is a converted stream with that sound already in it; false: turn to the track yourself) and `burned` (that subtitle is drawn into it). `null`: nothing to turn to yet, the tracks answer says the rest. A cast (`POST /api/player/cast-token`) without `audio` starts in the profile's language too.
- `GET /api/player/subtitle/<item_type>/<item_id>?sub=x0`: a text subtitle as WebVTT. Kept by the file's path, size and modified time, so a replaced or re-timed subtitle shows at once; served with an `ETag` and `Cache-Control: no-cache`.
- `PUT /api/player/subtitle-delay/<item_type>/<item_id>?sub=x0` with `{delay_ms}`: save this profile's delay for that subtitle (positive shows it later, ±30000 at most, `0` clears it). A different file at the same name starts back at 0.

#### AI subtitles

Whisper runs on the server, on its own queue (one job at a time, never inside the subtitle worker's cycle). A job is a movie or episode and a language. Jobs someone asked for in the player come first, then the title page, the library manager, and last the automatic ones for gaps no provider filled after `ai_subs_wait_hours`. Background jobs on the CPU wait while someone is watching; a job someone asked for, or one on an NVIDIA card, doesn't. A restart resumes a job from its last 5 minute chunk.

- `POST /api/video/subtitles/ai/jobs` with `{kind: movie|episode, item_id, lang, origin: player|detail|library}`: `202 {job}`. The same title and language again returns the same job (moved up when the new ask is more urgent). `503 {error: "unavailable", message}` says in plain words why it can't run (no model installed, no engine, no ffmpeg). Needs the profile's get permission for movies or TV.
- `GET /api/video/subtitles/ai/jobs?kind=&item_id=&active=1`: `{jobs, available, why, watching}`. A job has `state` (`queued`, `running`, `paused`, `done`, `failed`, `cancelled`, `no_match` when the audio is another language and English isn't wanted, `discarded` when Whisper's output looked made up), `progress` (0 to 1), `eta_seconds`, `position` (1 is next), `spoken_language`, `task` (`transcribe`, or `translate` into English), `confidence` and `verdict` (`ok`, `low`).
- `POST /api/video/subtitles/ai/jobs/<id>/cancel`: stops it (the profile that asked, or an admin).
- `GET /api/video/subtitles/ai/hardware?refresh=1`: cores, memory, the NVIDIA card when CTranslate2 can use it (and why not when it can't), and the suggested model.
- `POST /api/video/subtitles/ai/bench` with `{model}` (admin): a 30 second quick test; its speed (times real time) shows in `whisper/status`.
- `GET /api/video/subtitles/whisper/status`: the models (`tiny`, `base`, `small`, `medium`, `large-v3-turbo`, `distil-large-v3`) with size, `installed`, disk use and quick test, the hardware line, the suggested model and the download's progress.
- `POST /api/video/subtitles/whisper/download` with `{model}`, `POST /api/video/subtitles/whisper/download/cancel` and `DELETE /api/video/subtitles/whisper/models/<name>` (admin): install, stop installing, remove. Several models can be installed; the one in the settings is used.

An AI subtitle counts as score 0 in the upgrade pass, so the first real subtitle that clears the minimum score replaces it (the AI file goes to the recycle bin). A real subtitle written any other way (an import, a manual pick) retires it too.

#### Downloads

Phones, tablets and the web player keep downloads; the TV app sends things to another of the profile's devices. Every route is under `/api/player/offline/`, takes the session or a paired device's token, and only ever sees the caller's own devices. A profile the admin switched downloads off for gets `403 downloads_disabled` for anything new (admins always may). The routes:

- `GET plan?type=&id=&device=`: a movie, episode, `season` (`<show_id>:<n>`), show, youtube video, track, album, artist, playlist (`user:<id>`, `mirror:<id>`, `discover:<key>`), audiobook or podcast (`count` newest, 5 by default) as `{kind, title, subtitle, artwork, items, qualities}`. Each quality has a `total_bytes` and `per_item_bytes`; original is the real size, the others an estimate. Never above the source.
- `POST prepare` with `{item_type, item_id, quality}`: `{id, status, progress, url, size_bytes, error, filename}`. The original is `ready` at once; a smaller copy is made by the server once per file and quality (`queued`, `converting`, `ready`), kept in the player cache. `GET prepare/<id>` polls it. `GET file/<id>` is the file with `Range`, `ETag` and a clean name.
- `POST devices/report` with the device's whole list; `GET devices` lists the profile's devices with their items, smart rules and pending adds/removes.
- `POST wishes` with `{device_id, action: add|remove, type, id, quality}` and `POST rules` with `{device_id, type: show|playlist|podcast, id, quality, keep_next, delete_watched, follow}` (`DELETE rules/<rule_id>`). `GET devices/<device_id>/wanted` is what that device should add and remove now.
- `POST sync` with `{device_id, events}`: positions, watched marks and plays made offline. A position only lands when it's newer than the server's; a play counts once.
- `GET album/<id>/zip`: the album's songs and its cover as one ZIP, written while it's sent. `?check=1` answers `{success, filename, size_bytes, songs, missing}` instead. `409 {error: "one_by_one"}` when its files are only on the media server: take them song by song.
- `GET settings` (anyone) and `PUT settings` (admin): `allow_conversion_for_members`, `max_conversions`, `cache_gb`.

#### Playlists (music)

- `GET /api/player/playlists`: this profile's playlists as `{yours, mirrored}`. Yours (Liked Songs first) are the ones made in SoulSync; mirrored ones follow Spotify, Deezer and the rest. Request lists stay out. `may_create: true`: this server lets a paired device make one. Each is `{id, name, description, kind, liked, source, owner, track_count, image_url, cover_tiles, updated_at}`.
- `GET /api/mirrored-playlists/<id>/flow-order`: the order its songs follow each other best in (sound, key, tempo), the first one staying first. `{order: [1-based positions], analysed, total, changed, too_long?}`. Saves nothing: send `order` to the order route for that. Up to 3000 songs.
- `GET /api/user-playlists/<id>/suggestions?page=0`: songs to add. `{tracks: [{track_name, artist_name, album_name, image_url, duration_ms, in_library, lib2_track_id | source + source_id, reason}], based_on, from_listening, more}`. `reason` is "Sounds like …", "Similar to …" or "More from …". Reads only what SoulSync already has.
- `GET /api/player/playlists/<id>`: one of them with `songs`, each `{position, title, artist, album, album_id, artist_id, duration_ms, image_url, added_at, track_id}`. `track_id` is the library track it plays (the match identify stamped, else the library's own match by name, the same one Subsonic apps get), or null when this profile can't play it (not in its library, or explicit on a profile that hides it). Also `duration_ms`, `playable_count` and `may: {songs, playlist}`: whether this profile may change its songs, and name or delete it.
- Changing your playlists uses the playlist routes the music side already has (`/api/user-playlists`, `/api/mirrored-playlists/<id>/custom-name`, `DELETE /api/mirrored-playlists/<id>`).
- `PATCH /api/user-playlists/<id>` `{name?, description?}` and `DELETE /api/user-playlists/<id>`: a new name or description for a playlist of yours, or it goes. No song's file is touched. Liked Songs keeps its name and stays (`400`).
- Paired devices may make a playlist, change it with the two above, send a new order, and use `/tracks`, `/tracks/remove`, `/tracks/batch` and `/api/user-playlists/undo`.

#### Discovery playlists

- `GET /api/player/discover-playlists`: what Discover made for this profile, as playlists in `sections`, each `{id, label, playlists}`, in this order (an empty one is left out): `made` "Made for you" (Flow, the daily mixes, On Repeat, Repeat Rewind and blends, the mixes for right now, the mood mixes), `sounds` "Sounds of your library", `fresh` "New for you" (Fresh Tape, The Archives, Your Listening Mix, the season's mix), `picks` "Picks" (Hidden Gems, Popular Picks, Discovery Shuffle and the other stored picks, like Time Machine decades), `explore` "Explore" (the cards of `/api/player/explore` that fit best), `people` "People here" (what other profiles play, when they turned on Show what I play: `person-<n>` their most played in 30 days, `person-<n>-lately` what they played last), `listenbrainz` "ListenBrainz" (its playlists and Last.fm radio, once cached). Each is `{key, name, blurb, section, owned, track_count, cover_tiles, updated_at}`; `owned` is true when every song is already in the library. The list only reads what's stored: nothing is built or fetched for it. Flow is made when it's opened, so its `track_count` is null. On Repeat and the blends show once Discover (or the player) has made them recently. Artists the profile blocked are left out, the same as on Discover. All three need Discover (`music.discover`), the same as the manager's Discover page: a profile with it off gets `403`.
- `GET /api/player/discover-playlists/<key>`: one of them with `songs`, each `{position, title, artist, album, duration_ms, image_url, track_id, album_id, artist_id, unplayable, wanted}`, plus `playable_count` and `hides_explicit`. Songs match the library the same way playlist songs do (the library track a mix carries, else by title and artist); `track_id` is the track it plays, or null with `unplayable` saying why (`missing` or `explicit`). `wanted` is true when the song is already on this profile's wishlist. An unknown key is `404 {error: "not_found"}`.
- `GET /api/player/explore`: the cards of the player's Explore tab, best first for this profile: `{day_part: "morning"|"afternoon"|"evening"|"night", weekend, knows_you, genres: [{id, name}], cards: [{id, key, title, blurb, kind, kind_label, ring, genres, artists, artist_count, have, tiles, suits_now}]}`. `ring` says how close a card is to what this profile plays: `near`, `step` or `new`. `have` counts the artists on it that have music in the library. `key` opens it at `/api/player/discover-playlists/<key>`, whose answer then has `artists` too: `[{name, artist_id, image_url, key}]` (`artist_id` null: not in the library; `key` is the card of the artists around them). `knows_you` is false until something was played.
- `POST /api/player/explore/seen` `{shown?: [id], opened?: id, hidden?: id, back?: id}`: what this profile did with the cards. One shown for days and never opened steps back for a while; `hidden` takes a card off for a month, `back` undoes that.
- `POST /api/player/discover-playlists/<key>/get` with `{positions?: [int]}`: puts the songs you don't have (`unplayable: "missing"`; all of them, or just those positions) on this profile's wishlist, through the same add as the download dialog's Add to Wishlist. Answers `{added, already, skipped}`: `already` were on the wishlist, `skipped` had nothing to key a wishlist row by or were refused. A profile that can't request music gets the usual `403`.

#### An artist's popular songs

- `GET /api/player/music/artist/<artist_id>/top?limit=10`: the artist's most played songs this profile can play (play count, then newest), their own albums and the songs they're credited on. A song on two releases shows once, its most played copy. `[{track_id, title, artist, duration_ms, album_id, album, plays, explicit}]`.
- `GET /api/player/music/radio/<track_id>?count=50&recent=1,2&exclude=3,4`: a radio from one song (up to 100). What sounds like it and artists like its own, weighed by what this profile plays, in an order that flows; a thin answer is topped up with the artist's own songs. To keep one going send `recent` (the songs just played, newest first, up to 5) and `exclude` (the ones in the queue, up to 500). Only songs this profile may play, nobody it blocked. `{kind: "sonic" | "artist" | "none", seed: {...} | null, tracks: [{track_id, title, artist, artist_id, duration_ms, album_id, album}]}`; the seed is never in `tracks`.
- `GET /api/player/music/radio/<album|artist|playlist>/<id>?count=50`: a radio from all of it (up to 100), started from a few of its songs. Same answer as the song's; `seed` is the song that opens it. Another kind is a `400`.
- Hear, for the app: `POST /api/hear/session` starts listening, `{session_id, state}`; a `409` says in `message` why it wouldn't work (no MetaSync, one that's too old, nothing fingerprinted yet). `POST /api/hear/session/<id>/chunk?seq=0&is_final=false` with a piece of sound as the body (or the field `audio`; each piece a file of its own, a few seconds, any format ffmpeg reads), and `GET /api/hear/session/<id>` for where it stands: `{state, duration_s, network_asked, result?}`. `state` is `listening`, `searching_wider`, `matched`, `no_match` or `couldnt_hear`. `result` is `{tier: "match"|"likely", source: "local"|"network", recording: {title, artist, album, recording_mbid}, in_library, track_id, album_id, artist_id, witnesses}`; the ids are there when this profile can play it. `liked` and `wanted` say whether it's in the profile's Liked Songs or on its wishlist already. `song_at_s` is where in the song the listening began, in seconds, and `duration_ms` how long it is; `song_at_s` is only there for your own copy, with a MetaSync that says it, and not for a loop that sounds the same all the time. Twelve seconds at most, the sound isn't kept, and a session is the profile's that opened it.
- `POST /api/hear/like` `{title, artist, album?, track_id?, on?}`: likes a song Hear found, `on: false` takes it back. `{success, liked, song}`. One from the library is liked by its library number. Any other is looked up first, so it goes in with its catalogue id, its album and every artist.
- `POST /api/hear/wishlist` `{title, artist, album?, track_id?}` (an API key needs the `requests` scope): puts a song Hear found on this profile's wishlist with everything the wishlist wants: catalogue id, album, track number, disc, date and cover, from the album's own track list. `{success, state: "added"|"already"|"owned", mode: "download"|"ask", song: {title, artist, album, track_number, year, image_url}}`; `mode` `ask` means an admin says yes first. Both answer `409` `not_sure` with the reason in `message` when it isn't certain which recording it is (a live cut or a cover never counts) or its album's details can't be read, and then nothing is added. That can take up to about ten seconds.
- `POST /api/player/music/missing` `{title, artist, album?, duration_ms?, friend?, kbps?}`: a song that isn't in the library, found online to play. `{success, key, url, stream_url, clip, seconds, mime, image_url, service?}`; `service` (`Qobuz`, `Tidal` or `Deezer`) is there when it plays from the server's own login at a music service, `clip` is true for a 30 second clip, and `stream_url` is the same sound with a token in it, for a player that can't send headers (it works for 6 hours, only for this song and profile, and ends when the device is unpaired). Can take up to 18 seconds. The answer is reused for a while, so asking ahead of its turn is cheap. `404` `not_found` when nobody has it, `409` `off` when the profile's **Play songs you don't have** is off (`play_missing_songs` in the player's settings), `403` for a profile that can't search music (it still gets clips where the server's stream source is Deezer previews). A profile that hides explicit songs only gets clips not marked explicit. Nothing is added to the library.
- A friend whose music is in the lists here is asked before anything online, also when playing songs you don't have is off. `friend {id, song}` names the one that was picked; `kbps` asks for a smaller one. Then `service` is the friend's name.
- A song that a playlist of this profile keeps out of the library plays the same way and is found first, also when playing songs you don't have is off. `apart` in the body is its number (a song of `GET /api/player/playlists/<id>` has it); a playlist with the switch on says `kept_apart: true`.
- `POST /api/player/music/apart/keep` `{songs: [number]}` or `{playlist_id}`: these songs, or all of that playlist's, come into the library in the background. `{success, coming}`. `403` for a profile that can't get music.
- `GET /api/player/music/missing/<key>`: its sound, with range support. Checked against the profile again, and for a song of the server's own login whether the profile may still use it.
- `GET /api/player/music/adventure?from=<track_id>&to=<track_id>&steps=12&avoid=1,2`: a sonic adventure, the path of songs from one to the other (3 to 30 steps), each the song nearest that point between them. `avoid` is the songs of an earlier try, for another way there. The path is planned with only the songs this profile may play. `{kind: "adventure" | "none", reason: null | "not_analysed" | "not_playable", tracks: [...]}`, both ends included, rows shaped like the radio's. A start or end song the background analysis hasn't reached is analysed on the spot (up to 12 s each); "not_analysed" means that failed. The radio route does the same for its seed.
- `GET /api/player/music/dj`: the modes of the DJ, in the order a player shows them: `{success, modes: [{id, name, holds, about}], queue_max}`. An older server answers `404`.
- `GET /api/player/music/dj/<mode>?queue=1,2,3&last=1&start=&recent=&exclude=&count=`: songs for a queue that's playing, where the player puts them and who keeps them is the player's own business. Two kinds of mode:
  - `bridge`, `twin`, `double` and `surprise` go between the songs. `queue` is the song playing and the ones after it (up to `queue_max`), `last=1` says that nothing comes after them, and each pick goes right after the song its `at` counts (0 is the first). `planned` is how many songs from the front are done, with or without a pick; the ones behind it wait because nobody has listened to them yet, so ask again when they're near.
  - `mood`, `artist` and `era` stay with one song (`holds: true`): send that song as `start`, the queue as it is, and how many you want as `count` (up to 20). `at` is always 0: they all go right after the song that's playing, or behind the ones of an earlier answer.
  - `recent` are the songs just played, `exclude` songs that must not come (taken out by hand, or picked before). `{success, mode, holds, picks: [{at, mode, track: {...}}], planned, reason, message}`; a pick of `surprise` says in `mode` what it was. With no picks `reason` is `not_playable`, `no_next`, `already`, `no_year` or `no_more`, and `message` the sentence to show. The `track` is shaped like the radio's. An unknown mode, or neither `queue` nor `start`, is a `400`.
- `GET /api/player/music/artist/<artist_id>/playlists`: this profile's playlists with songs the artist is on, the ones with most of them first, at most 12, for the "On your playlists" row of the artist's page. `{success, playlists: [{id, name, image_url, cover_tiles, track_count, matched_tracks}]}`.
- `GET /api/player/music/album/<album_id>/more?limit=12`: returns `{album_id, featured_on: [{id, name, image_url, track_count, matched_tracks}], similar_albums: [{id, title, artist_name, year, image_url, remote_image_url, score, reason: "sonic"|"genre"}]}` for the "Featured on your playlists" and "You might also like" rails under an album.
  - `editions` in the same answer: the album and its other editions, `[{id, title, label, year, songs, here, note?}]` (`here`: in the library), the standard one first, empty when it's the only one.
- `GET /api/player/music/albums/<album_id>/liner-notes`: an album's credits and samples from MusicBrainz. `{credits, relations}`; a person comes with their `mbid`, a song that's in the library with its `track_id` and `album_id`. Kept for a while, so only the first look waits.
- `GET /api/player/music/credits/<mbid>`: what one person worked on: `{mbid, name, about, country, artist_id, groups: [{group, total, songs, albums, more}]}`. `songs` and `albums` are the ones this profile can play, `more` the rest. `502` when MusicBrainz doesn't answer.
- `GET /api/player/music/critiquebrainz?album=<id>` (or `artist=<id>`): up to five reviews from CritiqueBrainz and the address to write one at.
- `POST /api/player/music/picard/open` (admin) `{album_id?, track_ids?, port?}`: opens them in a Picard running next to the server, or answers with links for one that runs elsewhere.
- Favorites, each profile's own and the same stars its music apps set: `GET /api/player/music/favorites` lists the albums and artists, `GET .../favorites/ids` is `{album: [ids], artist: [ids]}` for a page's buttons, `PUT /api/player/music/favorites` `{kind: "album"|"artist", id, on}` sets one (`catalogue: true` for one the library has never heard of). `GET .../favorites/catalogue/<id>` is such an album with its songs. Nothing is wished for by it.
- A playlist out of a SoundCloud playlist, setlist.fm or Google Maps link (signed in, not with a device token): `POST /api/player/music/playlists/from-link` `{url}` starts looking and answers `202 {id, kind: "soundcloud"|"setlist"|"trip", state: "working", step, error}`; `400` for any other link. Ask `GET .../from-link/<id>` until `state` is `ready` (then `found` is `{name, count, about, refreshes, duration_ms, songs: [{title, artist, why}]}`, the first 30 songs) or `failed` (`error` says why). `POST .../from-link/<id>/make` makes it: `201 {playlist_id, name}`. A look is kept for half an hour, and a new one replaces it.
- `GET /api/player/playable/track/<track_id>` now also includes `audio: {format, bitrate_kbps, sample_rate, bit_depth, size_bytes, quality_tier, lossless}` for the Now Playing quality chip and Stats for Nerds.

#### Lyrics

- `GET /api/player/lyrics/track/<track_id>`: a library track's lyrics, `{success, synced, enhanced, plain, source, sync_type}` (`sync_type` is `word`, `line`, `plain`, or `none`). Checks local `.elrc` / `.lrc` / `.txt` sidecars and embedded tags first, then walks enabled online sources (LRCLIB, Paxsenix, LyricsPlus, BetterLyrics, lrc.red, NetEase, Musixmatch; only LRCLIB is on by default), cached and rate-limited, within one overall time limit (a lookup that runs out answers as not known yet, so nothing is cached as a miss), matching by ISRC first then duration within 2s, preferring word-synced over line-synced over plain. Optional query params: `?source=<id>` and `?refresh=1`. Asked by track id: the server finds the file itself, so a client never sends a path. A track this profile can't play is refused the same way playback refuses it.
- `GET /api/player/lyrics/sources`: `{success, providers, order, enabled, prefer_word_synced, ai}` listing the configured online lyrics providers and safe AI translation status (never exposes API keys).
- `POST /api/player/lyrics/track/<track_id>/translate`: body `{mode?: "translate"|"romanise"|"both", target_language?, lines?, force?}`. Translates lyrics via the configured OpenAI-compatible or local Ollama endpoint (`lyrics_ai`) and/or romanises Korean Hangul, Japanese Kana, Cyrillic, or CJK lines. Cached per track, language, mode, and lyrics hash in `lib2_lyrics_translations`.
- `POST /api/player/lyrics/track/<track_id>/offset` (admin): body `{offset_ms, synced?, enhanced?}`. Shifts both line `[mm:ss.xx]` and word `<mm:ss.xx>` timestamps (positive shows lyrics earlier) and writes atomically to `.lrc`, `.elrc`, and embedded audio tags, respecting album locks.
- `PUT /api/player/lyrics/track/<track_id>` (admin): body `{synced?, enhanced?, plain?, offset_ms?}`. Full lyrics editor saving directly to sidecars and embedded audio tags.

#### Player settings

- `GET /api/player/settings`: this profile's player settings and what each does: `share_activity` (others see what you play on Watching now; default on), `autoplay_next` (the next episode plays on its own), `still_watching_after` (episodes in a row nobody touched before asking; 0 never asks), `ask_resume` (starting something partway through asks Resume or Start over instead of resuming; default off, the web player and the app both read it; when the next episode autoplays, an unanswered ask resumes on its own after 10 seconds), `audio_language` (a code like `en`, or `file` for whatever the file starts with), `subtitle_language` and `subtitles` (`auto`: on when it's spoken in another language; `always`; `off`). The answer names the languages a settings page can offer in `languages`: `[{code, name}]`. A language nobody chose is answered as the one that applies: the one this server prefers for its downloads, else `en`; `null` goes back to that. Kept in player.db, the same on every screen of the profile. `social` beside them says whether an app shows its Social page to this profile: MetaSync is connected and it may have friends.
- `PUT /api/player/settings` with `{key: value}`: all saved or none (an unknown key or a bad value is a 400). Turning `share_activity` off takes the profile off Watching now at once.

#### Equalizer curves

The profile's own equalizer curves, the same list on every device of theirs. Which one is on is each device's own.

- `GET /api/player/eq-curves`: `{curves: [{id, name, preampDb, filters}]}`, by name. A filter is `{on, kind, freq, gain, q}`: `kind` is `peak`, `lowshelf`, `highshelf`, `lowpass`, `highpass` or `notch`, `freq` 10 to 22000 Hz, `gain` -30 to 30 dB (0 for the last three), `q` 0.1 to 20. They are the Audio EQ Cookbook's filters, which AutoEq and Equalizer APO files mean too.
- `PUT /api/player/eq-curves/<id>` with `{name, preampDb, filters}`: a new curve, or a change to one. The id is the client's own: up to 40 letters, numbers, `-` and `_`. `preampDb` is -40 to 12. Up to 60 curves of 32 filters each; anything else is a 400 that says what.
- `DELETE /api/player/eq-curves/<id>`: `{deleted}`.
- `GET /api/player/headphones?q=hd 650`: `{headphones: [{id, name, by}]}`, up to 30 headphones AutoEq has a curve for, the closest name first; `by` is who measured them. `?id=<id>` answers `{id, name, by, text}`, `text` being its parametric EQ file. 404 when it isn't in the list, 502 when AutoEq's page can't be reached.
- `GET /api/player/skins`: `{skins: [{skin, yours, profile}]}`, the looks for Now Playing people here share, the newest first. `skin` is the app's own skin file: `{id, name, v, stage, back: {kind, colors, dim, grain}, ink, accent, seek, font, corner, parts}`, names and colours only. `profile` is who it's from.
- `PUT /api/player/skins/<id>` with the skin: share one of yours with everyone here, or change it. The id is up to 40 small letters, numbers and dashes. Up to 30 each; anything that isn't a skin is a 400 that says what.
- `DELETE /api/player/skins/<id>`: stop sharing it, `{deleted}`. Whoever took it keeps their copy.
- `GET /api/player/year`: this profile's year in listening, for whoever may see the stats page: `{year, story, soundtrack}`. `story` is what `GET /api/stats/year` sends, with covers from the library. `soundtrack` is up to three of the year's top songs you own, `[{track_id, title, artist, album, album_id, image_url, duration_ms, start_ms, bpm, plays}]`. `?ready=1` only says whether there is one: `{ready, year, season}`, where `season` is december 1 to january 15.
- `POST /api/player/year/playlist` `{size: 50 | 100}`: the year's most played songs as a playlist of this profile. Saving again updates the same one.

#### Notifications

What's new for this profile (new episodes of shows it watches, well-rated films, watchlist titles that arrived, requests, season premieres, invites, admin messages, new albums, memories). Made by the **Player Notifications** automation from what changed since its last run, and by event hooks (a request answered, a party scheduled, a Server Activity message). Hidden libraries and rating limits apply. A device token with playback scope may call all of these.

- `GET /api/player/notifications?since=<id>&limit=50`: `{notifications: [{id, kind, title, body, image, link, created_at, read, group_key}], unread, latest_id}`, newest first. `since` returns only ids above it: a device keeps `latest_id` and asks from there. `link` is a `/player/...` path; `group_key` is stable for one subject (a later "3 new episodes of X" replaces "New episode of X" under a new id, so a phone can replace its notification by that tag). `limit` up to 200.
- `POST /api/player/notifications/read` with `{ids: [..]}` or `{all: true}`: marks them read; `{marked}`.
- `DELETE /api/player/notifications/<id>`: dismisses one of yours (404 for anyone else's).
- `GET /api/player/notifications/prefs`: `{prefs, kinds}`. `prefs` is `{kinds: {<kind>: bool}, featured_not_in_library, memories_time, quiet_hours, quiet_start, quiet_end, digest, digest_time, timezone}` (times are `HH:MM` on the profile's clock; `timezone` an IANA name, empty for the server's). `kinds` is `[{id, label, help, default, locked?, device?}]`: `admin_message` is `locked` (always on), `download_ready` has `device: "phone"` (each phone can also turn it off for itself).
- `PUT /api/player/notifications/prefs` with any of those keys: `kinds` merges (`{kinds: {new_music: true}}` leaves the rest). An unknown key, a bad time, an unknown zone or turning off `admin_message` is a 400 and nothing is saved. Quiet hours hold a notification until they end; the digest holds them for one `digest` notification a day. A held one gets its id when it goes out, so `since` never skips it.
- `POST /api/player/notifications/test`: a test notification to the caller right away (quiet hours and the digest don't hold it). Once every 5 seconds; 429 sooner.

#### Watching now

- `POST /api/player/presence` with `{session, item_type, item_id, position, duration, playing, live, channel?, meta?}`: a screen is playing something. Sent every 15 seconds and on a start, pause or change; forgotten 75 seconds after the last one. Kept in memory only. A profile that doesn't share gets `{shared: false}`: only the admin's Server Activity sees that screen. `item_type` `live_tv` (a tuner's or a playlist's channel, `item_id` its id) shows in the admin's Server Activity only, never in the list below.
  A browser that takes orders from the profile's other browsers adds `remote: {key, volume, muted}` (volume 0 to 100; the same `key` for every tab of one browser), and is answered `remote: {orders: [{id, action, args}], watched, known}` too: what to do now, whether somebody looks at its queue, and whether the server has it. See [your other browsers](#play-on-your-other-browsers).
- `context` in a beat (`{type: "playlist", id}`): where the song came from. A song that has really started is sent to the profile's Last.fm / ListenBrainz as now playing, once; not in a private session, and not from a playlist that doesn't count plays.
- `DELETE /api/player/presence?session=`: the screen stopped.
- `GET /api/player/presence`: what's playing right now, `{sessions: [{profile, item_type, item_id, position, duration, playing, live, channel, meta, started, seen, you}], sharing}`. Your own screens come first with `you: true` (kept only while you share); then others, only profiles that share and only what this profile may see (its media access and its rating cap).
- Discord status, off until a profile turns it on:
  - `GET /api/player/discord`: `{on, ready, helper_connected}`. `ready` is false without an application ID (SoulSync has its own, so that's only a build without one). An admin also gets `{here, here_found, here_problem, application_id, built_in}`: `here` is the server's own Discord, `here_found` whether one runs there.
  - `PUT /api/player/discord` with any of `{on, here, new_link, application_id}`. `here` (one profile at a time) and `application_id` (17 to 20 digits, `""` for SoulSync's own) are an admin's: 403 for others. Turning it on without an application ID is a 409.
  - `GET /api/player/discord/helper.py?server=<this server's address>`: the file for the computer the profile's Discord runs on, filled in with a link of its own.
  - `GET /api/player/discord/link/<secret>.json`: what that file asks every 5 seconds, `{song: {title, artist, album, cover, duration, position} | null}` (seconds). No session: the secret says whose. 404 for one that was turned off or replaced. `cover` is a public address or null. `song` is null in a private session.
- `GET /api/player/presence/together`: titles you and others (that share) both started in the last two months, your place and theirs. A show counts as one title, whichever episode each of you is on.

#### Comments and marks

- `GET /api/player/notes/<item_type>/<item_id>`: a title's notes: comments (no time; newest first) then marks (a moment in seconds; in time order). Yours, and what others shared. `item_type` is movie, show, episode, track, album, audiobook, youtube or podcast_episode. A title this profile may not see (its media access, its rating cap) is a 404.
- `POST /api/player/notes/<item_type>/<item_id>` with `{body}` posts a comment (always shared, can't be empty), or with `{at, body?, shared?}` keeps a mark (a note is optional; yours alone unless `shared`). Up to 1000 characters.
- `POST /api/player/notes/<item_type>/<item_id>` with `{body, parent_id}` replies to a comment on the same title (one level: not to a reply, not to a mark). The comment's author hears it (`comment_reply`). Deleting a comment deletes its replies.
- `PATCH /api/player/note/<id>` with `{body?, shared?}`: your own note. `DELETE /api/player/note/<id>`: your own note, or for an admin anyone's shared one.
- `POST /api/player/note/<id>/react` with `{emoji}`: add or take back a reaction on a comment or a reply. Comments and replies in the list carry `reactions` (`{emoji id: count}`) and `my_reactions`.

#### Reactions, moments and send to

The reactions are a fixed set of 18 animated emoji (Noto Animated Emoji by Google, CC BY 4.0), by id: joy, heart, fire, scream, sob, mindblown (the quick six), clap, hearteyes, skull, wow, hundred, popcorn, thinking, starstruck, party, yawn, heartbreak, sparkles. Anywhere an `emoji` is taken, the id or the emoji itself works. The guest takes no part.

- `GET /api/player/social`: the reactions (`{id, codepoint, emoji, label}`), the `quick` six, the `attribution`, this profile's `prefs` (`see`: everyone, mine or off; `tell_sender`), `enabled` (false for the guest), `capped` (a profile with a rating cap sends no free text) and `unseen` (sent to you, not opened yet).
- `PUT /api/player/social/prefs` with `{see?, tell_sender?, rate_prompt?}`. `see` is whose reactions show while you watch; `tell_sender` is whether someone who sent you something hears that you watched it; `rate_prompt` is whether "rate it?" shows after you finish something.
- `POST /api/player/social/react/<item_type>/<item_id>` with `{at, emoji}`: a reaction at a moment (seconds). The same reaction within 2 seconds of one you already made is that one (`merged`). Take one back with `DELETE /api/player/note/<id>`.
- `GET /api/player/social/moments/<item_type>/<item_id>?duration=&buckets=`: the reactions you see (by `see`), each `{id, at, emoji, profile_id, name, mine}`; with a `duration`, `heat` (`buckets` slices, 20 to 400, 0 to 1) for the seek bar and `peaks` (up to 3 `{at, count, emoji}`: the moments people reacted to most). `activity` counts the people and reactions, `line` says it ("3 people reacted").
- `GET /api/player/social/people`: who you can send to (everyone else, not the guest), the people you sent to most recently first.
- `POST /api/player/social/send` with `{to: [profile ids], item: {item_type, item_id, title, subtitle?, artwork?, parent_id?}, at?, message?, emoji?}`: send a title, or a moment in it (`at`), with a note (up to 280 characters) and a reaction. Each person gets a `share` notification linking to `/player/shares/<id>`. Someone who can't see the title (a rating cap) is left out and named in `skipped`. 40 sends a day (8 for a capped profile). Sending the same title to the same person again replaces the one they haven't opened. `artwork` is a path on this server or an https picture.
- `GET /api/player/social/inbox` (`?all=1` with watched ones): what was sent to you and you haven't played through, newest first, each with `from`, `seen`, `opened`, `finished`, `reply_emoji`. `GET /api/player/social/sent`: what you sent.
- `GET /api/player/social/share/<id>`: one share, yours to or from (opening it marks it seen). `POST /api/player/social/seen` with `{ids?}` marks them seen.
- `POST /api/player/social/share/<id>/reply` with `{emoji}`: answer what was sent with a reaction (the same one again takes it back); the sender hears it (`share_reply`). `DELETE /api/player/social/share/<id>` takes it off your list.
- Playing something that was sent to you opens it; playing it through finishes it (an episode opens a show that was sent), and the sender hears it unless you turned `tell_sender` off.

#### One-time share links

A film, show, season, episode, album or song for someone with no account. Making them needs the `share.links` permission (off until an admin turns it on; admins have it).

- `GET /api/share-links`: `{links: [{id, kind, title, subtitle, count, state, created_at, open_by, opened_at, watch_until, art, playing, by?}]}`, newest first. `state` is `waiting` (not opened), `open` or `ended`; times are seconds since 1970. An admin gets everyone's, with `by`.
- `POST /api/share-links` with `{kind, id, season?}`: `kind` is `movie`, `show`, `season`, `episode`, `album` or `track`; a season is its show's `id` with the `season` number. `201 {link, url, path, reach, no_login}`. `url` is said once and never again: only its hash is kept. `reach` is `anywhere`, `maybe` (an outside address nobody has tried from outside) or `home` (this network only); `no_login` means the address leads to a server that asks nobody to sign in. `404 nothing_to_play` when there's no file you can see, `429 too_many` past the limit of links going at once.
- `DELETE /api/share-links/<id>`: end it. What is playing from it stops.

A playlist's link stands until it's ended. `POST /api/share-links` with `{kind: "playlist", id, mode}`: your own playlist's id, and `mode` `mirror` (the list only, the default) or `stream` (it plays from here). Making one where one stands ends the old one. In a link, `persistent` is true and `mode` set only for these; their `state` is `live`, `open` while someone's 24 hours run, or `ended`, and their `open_by` says nothing.

- `POST /api/share-links/<id>/rotate`: a new address for a playlist link, answered like a new link. It takes the old one's place with a new `id`; the old address, its visits, and every play and picture address handed out under it stop for good.

A listening party's link lasts as long as the party. `POST /api/share-links` with `{kind: "party", id}`: the id of a party you host. Asking again answers with the same link. In a link, `state` is `live` or `ended` and `count` is how many are listening by it now. `DELETE` ends it and takes everyone who came by it out of the room.

- `POST /api/share-links/<id>/pin` with `{on: true|false}`: guests of that party type a PIN too. `{link}` with `pin`, four digits, or null without one; the list has it as well, and saying `on` again makes another one. Who is in already stays.

For the page at `/share/<token>` (no sign-in):

- `GET /api/shared/<token>`: what it is, with `by` and `open_by`. Never uses the link up.
- `GET /api/shared/<token>/cover`: the picture its owner gave a shared playlist, small. `404` when it has none.
- `GET /api/shared/<token>/tracks`: a playlist link's songs as they are now, for either mode: `{name, count, mode, server, tracks: [{title, artist, album, duration_ms, ids, id?}]}`. `ids` is what the music services call the song, like `{spotify_id: "..."}`, only where it's known. On a `stream` link `id` is what `/api/player/playable/track/<id>` plays it by, null when it can't. `server` is this server's fingerprint. For a link one server claimed: `403 claimed` to everyone else, `403 clock` when that server's clock is off.
- `POST /api/shared/<token>/claim` with `{public_key}`, signed with a server's connect identity (`X-Server-Id`, `X-Server-Timestamp`, `X-Server-Nonce`, `X-Server-Signature`): from now on only that server may follow the playlist. `403 claimed` when another one has it, `403 signature` when it isn't signed right. The page and playing stay open to anyone with the link. `POST /api/share-links/<id>/clear-claim` (yours, or an admin) opens it to every server again.
- `POST /api/shared/<token>/open`: uses it up (a `stream` playlist link opens again and again, 24 hours each time; a `mirror` one is `400 view_only`). `{key, pictures, items, watch_until, ...}`, once. Send `key` as `X-Share-Key`.
- With that key, GET only, and only for the link's own titles: `/api/shared/visit` (the same titles again, after a refresh), `/api/player/playable`, `/api/player/tracks`, `/api/player/subtitle`, `/api/player/lyrics/track`, `/api/player/beatmap/track` and `/api/player/speedtest`. The addresses in the answers are signed for the link and stop with it. Every other route answers `404 not_shared`, whatever cookie came along. Pictures take `?share_pic=<pictures>`.

- A link's files, when its maker lets them be downloaded: `POST /api/share-links` takes `files: true` (`album`, `track`, or a `stream` playlist), and `POST /api/share-links/<id>/files` with `{on: true|false}` changes it. Both need the `share.files` permission (`403`). In a link `files` is true or false, null where there can't be any (a film, a list only playlist, one in the catalog).
- `GET /api/shared/files` with the key: `{busy, all: {url, name, size} | null, songs: [{id, title, artist, album, album_artist, disc, number, year, duration_ms, size, name, url}]}`. `403 no_files` when it gives none. `all` is a ZIP of everything, null for one song. The addresses are signed for this visit and need no header. A song takes ranges; the ZIP doesn't, but says its length. `503 busy` when the places for downloads are taken, `410 over` when the visit or the link has ended.

For someone in a listening party by its link: `POST /api/shared/<token>/open` with `{name}` (up to 24 letters; they show as "name (guest)") answers with `key` and `party`, the room like in *Listening together* but with no numbers of anyone in it: `yours` marks their own songs. `429 full` past 20 guests. A party with a PIN says `pin: true` and not its title before that, and `open` takes `pin` too: `403 pin` when it's missing or wrong, `429 slow_down` after five wrong ones in five minutes. With the key as `X-Share-Key`:

- `GET /api/shared/party?rev=N`: the room as it is now. `404 gone` when the party is over, `410 over` when they're not in it any more (the host asked them to go, or ended the link).
- `POST /api/shared/party/chat` with `{kind: "chat"|"reaction", body}`.
- `GET /api/shared/party/find?q=`: songs they could ask for, `403 host_only` where only the host adds. `POST /api/shared/party/songs` with `{tracks: [id]}`, one at a time, adds or suggests it by the host's rule. `GET /api/shared/party/browse?page=N`: the host's artists by name, 60 at a time (`{artists: [{id, name, artwork}], more}`); `?artist=<id>` answers with that artist's `albums`, `?album=<id>` with that album's `songs`, like `find`'s. `POST /api/shared/party/songs/<song_id>` with `{action: "remove"|"dismiss"}` takes back their own.
- `GET /api/shared/party/events`: the same as `/api/player/parties/<id>/events` below.
- `POST /api/shared/party/leave`.

A guest never steers, hosts or keeps a party going, and only the songs in its queue play for them. In a jukebox (`music.plays` is false) they only pick.

#### Playlists followed on another server

A playlist link from someone else's SoulSync, followed by a profile here. Needs `music.access`; one that plays from there also needs `music.search`, and a profile that hides explicit music can't have it (`403`).

- `GET /api/playlist-follows`: `{follows: [{id, name, mode, origin, origin_fingerprint, claimed, playlist_id, state, track_count, cover, last_synced_at, created_at}]}`, yours. `cover` is the playlist's picture (`/api/playlist-covers/<key>`), or null. `mode` is `mirror` (it's a playlist here, `playlist_id`, with source `shared`) or `stream`. `state` is how the last look at it went: `ok`, `unreachable`, `claimed` (another server took it), `clock` (yours is off), `gone` or `unreadable` (add the link again).
- `POST /api/playlist-follows/preview` with `{url}`: `{preview: {name, mode, count, source, origin, origin_fingerprint, cover, following, allowed}}`. Nothing is kept. `following` is the follow you already have, `allowed` whether you may.
- `POST /api/playlist-follows` with `{url, claim?, from_catalog?}`: `201 {follow}`. `from_catalog: true` for a link out of the catalog: it never leads to a server on your own network, not for an admin either. `claim: true` asks the other server to let only this one follow it. `400 bad_link`, `403 claimed`, `404 gone`, `502 unreachable`.
- `POST /api/playlist-follows/copy` with `{url, from_catalog?}`: `201 {playlist: {id, name, track_count}}`, a playlist of your own with the songs as they are there now, its picture too. Nothing is followed. The same errors as following.
- `GET /api/playlist-covers/<key>`: the picture of a playlist that's followed or in the catalog, fetched once from the server that shared it. The keys are in `cover` fields. Also with a paired player's token.
- `POST /api/playlist-follows/<id>/sync`: read it again now: `{follow, problem}`, `problem` null or why it couldn't be. The daily refresh does the same.
- `DELETE /api/playlist-follows/<id>`: stop. A copied playlist stays as one of your own. Deleting that playlist stops it too.
- A `stream` one, also with a paired player's token: `GET /api/playlist-follows/<id>/songs` is `{follow, description, songs: [{id, title, artist, album, duration_ms}]}` as it is over there now, `id` null for what can't play. `GET .../songs/<song>` is `{url, mime, duration, loudness, from}`, and `url` (`.../songs/<song>/sound`) is the sound, with ranges.

#### Copying the files behind a link

The music behind another SoulSync's link, fetched into this server's import folder in the background. Needs `music.import`, and a signed-in session: a paired device's token can't.

- `POST /api/link-imports/preview` with `{url}`: `{preview: {kind, title, subtitle, by, count, files, origin}}`. Never uses the link up. `files` false: it only plays.
- `POST /api/link-imports` with `{url}`: opens the link and starts. `201 {copy, auto}`; `auto` says whether auto-import files what arrives. `400 bad_link`, `404 gone`, `409 no_files`, `502 unreachable`.
- `GET /api/link-imports`: `{copies: [{id, title, origin, state, note, total, size, fetched, copied, owned, failed, created_at, finished_at}], auto}`, yours, newest first. `state` is `running`, `done` or `stopped`, and `note` says why it stopped. `fetched` songs are here and wait for the rest of their album, `copied` ones are in the import folder, `owned` ones were in the library already.
- `POST /api/link-imports/<id>/stop`. Whole albums that are here stay.

#### The playlist catalog

Playlists published to MetaSync, for anyone with a SoulSync server to find. A paired phone or TV can search it and keep one of its playlists (preview, follow, copy, sync and unfollow below, too); publishing is the web's.

- `POST /api/playlist-catalog/publish` with `{playlist_id, published}`: your own playlist, in or out. Needs `share.links`, and going in needs a live link. `{catalog: {published, last_error, user_tags}}`. `user_tags` (a list of up to 8, 24 characters each) sets the playlist's own tags, with `published` or alone, in the catalog or not; `400 bad_tags` for more or longer ones. `last_error` is what the last try ran into; it's tried again every day, and with `published` false it may still be listed until then. `409 no_live_link`, `409 legacy_link` (made before 3.8.0: rotate it once), `409 no_origin` (this server has no address outside), `400 metasync_not_configured`. Going in needs a yes to [the rules](#rules-blocking-and-reports) once: `409 rules` until then.
- `GET /api/playlist-catalog/search?q=&genre=&tag=&limit=&offset=`: `{configured, results: [{entry_key, catalog_id, publisher_fingerprint, name, description, owner_name, server_name, mode, genres, user_tags, track_count, tracks, share_url, published_at, updated_at, already_followed, from_here, key, cover, follow, playlist_id, artists, artists_here}], more, error?}`. An empty `q` is the newest first. `tracks` is the first six, `artists_here` how many of its `artists` are in your library, `follow` (`{id, mode, playlist_id}`) yours when you follow it, `playlist_id` your own playlist when it's you who published it. `more`: there's another page. `error: "no_catalog"`: this MetaSync is older than the catalog. Needs `music.access`. Follow or copy one with its `share_url` (above).
- `GET /api/playlist-catalog/entries/<key>`: one of those with all its songs: `{entry, have}`, `have` a true or false for each song, or null when your library couldn't be asked. `404` when this server has forgotten it: search again.
- `POST /api/playlist-catalog/report` with `{catalog_id, reason, note?}`: tells the people who run MetaSync about one. More under [the rules](#rules-blocking-and-reports).
- In `GET /api/share-links`, a playlist link has `catalog`, the same `{published, last_error, user_tags}`. Ending the link takes the playlist out for good; a new address (`rotate`) keeps it in.

#### Album order

`download_source.album_hybrid_order` (in `POST /api/settings`, the `download_source` section) is the order whole albums take the music sources in, in hybrid mode. It only rearranges `hybrid_order`'s sources: a name not in it is ignored, one it leaves out keeps its place after the named ones, and `[]` (the default) means albums use `hybrid_order`. Album downloads and album upgrades read it; singles never do.

#### Coming from Lidarr (admin)

- `POST /api/lidarr-import/preview` with `{url?, api_key?}` (default: Downloads > Lidarr): Lidarr's `roots` (`{lidarr_path, name, artists, free_bytes, visible, already_added}`), `artists` (`{total, monitored, with_mbid, sample}`) and `missing_albums`. Lidarr is only read.
- `POST /api/lidarr-import/apply` with `{folders: [{path, read_only}], artists: monitored|all|none, url?, api_key?}`: adds the folders to the music folders (read-only unless `read_only: false`; a folder SoulSync can't see, or a read-only one holding the library, download or staging folder, is refused with why), starts a scan, and adds the artists to the caller's watchlist by MusicBrainz id. Answers `{folders: {added, refused}, artists: {added, already, skipped}, scan}`.

#### Ratings and reviews

Your rating is half stars, 0.5 to 5, one per profile per title, on `movie`, `show`, `season`, `episode`, `album`, `track`, `audiobook`, `podcast_episode` and `youtube`. Songs and albums keep theirs in the music apps' table, so a rating set here and one set with `setRating` in a music app are the same rating (a music app shows 3.5 as 4). A review is your rating plus what you thought. Every route follows the comments' rules: a title this profile may not see (its media access, its rating cap and hidden libraries, explicit music when it hides explicit music) is a 404. The guest reads, never writes. A profile with a rating cap (a kid's) rates, and reviews with stars only, unless an admin turns on `kids_text`.

- `GET /api/player/ratings/<item_type>/<item_id>`: `{rating, server: {average, count, distribution}, reviews, can}`. `rating` is yours (null: not rated). `server` is everyone here who rated it (not the guest): `distribution` counts each half star, `"0.5"` to `"5"`. `can` is `{rate, review, words, moderate}`.
- `PUT /api/player/ratings/<item_type>/<item_id>` with `{rating, meta?}`: set or change your rating (0 or null clears it). `meta` is `{title, subtitle, artwork, href}` for titles this server can't name itself (podcast episodes, youtube); `artwork` is a path on this server or an https picture, `href` a `/player/` page. `DELETE` clears it. 600 ratings an hour.
- `POST /api/player/ratings/lookup` with `{item_type, item_ids}`: `{mine: {id: stars}, server: {id: {average, count}}}` for many titles of one kind (a library sorted by rating).
- `GET /api/player/ratings?kind=&sort=recent|rating|lowest&limit=&offset=`: everything you rated, each with `title`, `subtitle`, `artwork`, `href`, `rated_at` and your `review` if you wrote one, plus `total` and `counts` per kind. Only titles you may still see.
- `POST /api/player/ratings/prompt` with `{item_type, item_id, meta?, at_end?}`: something just finished; `{ask: true, title, artwork, href}` means show "rate it?". `at_end: true` is the player's own end screen asking at the credits or the end of a movie or episode: it counts when most of it was played (the credits' saves keep `finished` at 0 until the very end), and it shares the once-per-title rule with the card. Asks once per title, only for a movie, episode, audiobook or podcast episode the server has as played through (never a youtube video: there is no rating button for one) (an album: when the app says it was listened through), never when it's rated already, never for the guest, never when `rate_prompt` is off (`PUT /api/player/social/prefs`).
- `GET /api/player/reviews/<item_type>/<item_id>?sort=newest|helpful|friends`: `{mine, reviews, total, rating, server, can}`. `mine` is your review, apart from the list. Each review is `{id, note_id, profile, rating, body, spoiler, shared, created_at, edited_at, helpful, my_helpful, reactions, my_reactions, replies, friend}`. `friends` puts first the people you've sent something to or had something from, or watched a party with. A private review (`shared: false`) is only ever in its author's own list.
- `PUT /api/player/reviews/<item_type>/<item_id>` with `{rating?, body?, spoiler?, shared?, meta?}`: write your review or change it (only what's sent changes). A new one needs a rating (sent, or already given). `body` up to 5000 characters, paragraphs kept. `edited_at` moves only when the words change. `shared` defaults to true. A capped profile sending words gets 403 `stars_only`. 40 new or changed reviews a day. Someone who sent you the title hears about a new shared review (`review_of_share`).
- `GET /api/player/review/<id>`: one review with its replies and `title` (a notification opens it). `DELETE /api/player/review/<id>`: your own, or for an admin anyone's shared one; its replies, reactions and helpful taps go with it, the rating stays.
- `POST /api/player/review/<id>/helpful`: found it helpful, or take that back (not your own). `POST /api/player/review/<id>/react` with `{emoji}`: a reaction, from the comments' set. `POST /api/player/review/<id>/replies` with `{body}`: a reply, one level, up to 1000 characters, 100 a day (not for a capped profile). A reply is a note: react to one with `POST /api/player/note/<id>/react`, delete one with `DELETE /api/player/note/<id>`. The author hears replies, reactions and helpful taps (`review_reply`). Reviews and their replies never show in `GET /api/player/notes`.
- `GET /api/player/reviews/recent?limit=`: Home's "Reviewed on your server": other people's newest shared reviews of titles you may see, the last 30 days, one per title, each with `title` (`{title, subtitle, artwork, href}`); a spoiler's `body` is empty.
- `GET /api/player/reviews/settings`: `{settings: {kids_text}, admin}`. `PUT` with `{kids_text}` (admins only): whether capped profiles write words in reviews and replies.
- A link in a review notification is the title's page with `?review=<id>`.

#### Play on: a phone drives a TV

A paired screen that can be driven (the TV app) waits on its inbox while it's open; that wait is also how it reads as online. Commands not picked up within a minute are dropped.

- `GET /api/player/remote/targets`: the screens this profile may drive (its own; an admin, every one), online ones only, each `{device_id, name, platform, now}`. `now` is what it plays, from its presence beats: `{item_type, item_id, parent_id, title, subtitle, artwork, position, duration, playing}`, or null.
- `GET /api/player/remote/inbox?wait=25`: the screen's long poll (a paired device's own token): the commands waiting, or the ones that arrive within `wait` seconds (25 at most). Only so many screens wait at once; the rest are answered at once and ask again.
- `POST /api/player/remote/<device_id>/command` with `{action, args}`: `play_item` (`{item_type, item_id, title?, subtitle?, artwork?, parent_id?, part?, position_ms?}`), `enqueue` (the same, no position: up next after what it plays), `play`, `pause`, `toggle`, `seek` (`{ms}`), `seek_by` (`{ms}`), `next`, `prev`, `stop`. A screen this profile may not drive, or one that isn't online, is a 404.
- The phone app's "Watch on this phone" reads `now` and plays the same title from that position, then sends `stop`.

#### Play on: your other browsers

A profile sees and drives its own open browsers. Never another profile's, admins included, and never the guest's.

- `GET /api/player/remote/browsers?session=&key=`: `{browsers: [{session, name, same_browser, volume, muted, seen, now}]}`, without the one that asks (`session`). `now` is `{item_type, item_id, title, subtitle, artwork, href, position, duration, playing, live}`, `seen` how many seconds ago it last said so.
- `GET /api/player/remote/browsers/<session>?key=`: `{browser}`, the same with `queue`: `{items: [{item_type, item_id, duration, missing, meta}], index, first, total, fixed}`, or null until that browser has said it. `items` starts at place `first` of a queue `total` long; `fixed` can't be moved (a channel, a listening party).
- `POST /api/player/remote/browsers/<session>/command` `{action, args}`: `play`, `pause`, `toggle`, `next`, `prev`, `stop`, `seek` (`{ms}`), `volume` (`{percent}`), `jump` (`{index, item_id}`). `400 bad_command`, `404 not_found` once it stopped playing.
- `GET /api/player/remote/browsers/<session>/orders` and `PUT /api/player/remote/browsers/<session>/queue` are for the driven browser itself. It's nudged over the socket: `player:remote` `{session, what: "order"|"look"|"changed"}`.

#### Listening together

A listening party is a watch party with music in it, on the same routes.

- `GET /api/player/parties?music=1`: the parties, listening ones too. Without it they're left out.
- `POST /api/player/parties` with `{item_type: "track", tracks: [ids], index?, position?, title?, adds?: "host"|"suggest"|"everyone", sound?: "all"|"host", player?, control_mode?, invite?}` starts one. `adds` says who puts songs in the queue ("suggest" when left out: others suggest, the host takes them). 500 songs at most.
- `sound: "host"` makes it a jukebox: only the host's device plays, the others pick. `adds` is "everyone" then when left out. Songs people add come before the ones it began with, and take turns by person. It ends when the host leaves, or after ten minutes without them; nobody takes it over. `player` is a name the device that plays makes up for itself (8 to 64 letters, numbers, `-`, `_`): send it as `X-Room-Player` on every party request too, and the host's other devices are told they don't play. `POST .../state` with `{sound}` or `{player}` (the host) changes either later.
- `GET /api/player/parties/<id>/events`: an open answer (`text/event-stream`) that says `data: changed` when somebody came, left, wrote, or changed the song or the queue. Ask for the party then; it never says what changed. A line that starts with `:` comes every 20 seconds and means it's still there, and after ten minutes it ends: open the next one. Only so many are open at once, past that it's `503 busy`: ask for the party every two seconds then, as without it.
- `GET /api/player/parties/<id>?rev=N`: the party with `music`: `{song_id, adds, sound, plays, finished, rev, can_add: "yes"|"suggest"|"no", songs, suggestions}`. `plays: false` is a jukebox on another device: show it, play nothing. A song's `asked` is 1 when somebody added it, 0 when the party began with it. With the `rev` you have, an unchanged `songs` and `suggestions` are left out. A song this profile may not play has `may_play: false` and no name; it keeps its turn.
- `POST /api/player/parties/<id>/songs` `{tracks: [ids], where?: "end"|"next"|"now"}`: `{party, added: "queue"|"suggested"}`.
- `POST /api/player/parties/<id>/songs/<song_id>` `{action: "move"|"remove"|"accept"|"dismiss", before?}`: `{party}`.
- `POST /api/player/parties/<id>/invite` `{invite: [profile ids]}`: tells more people about it, from anyone in it. Watch parties too. `{invited: [ids]}` leaves out the ones there already.
- The host's answers have `guest_link`: `on`, `off`, or `no` when they may not share. Someone who came by that link (see *One-time share links*) is a member with `profile: {name, guest: true, guest_id}`. `DELETE /api/player/parties/<id>/guests/<guest_id>` (the host): out of the room, `{party}`.

#### Guide channels and your lineup

- `GET /api/player/guide/channels`: the channels people made: `{server: [...], mine: [...], can_edit_server}`. A server channel is an admin's, for everyone; a profile's own only it sees. Each is `{id, scope, spec}`.
- `POST /api/player/guide/channels` with `{scope: mine|server, spec}`: make one (a server one needs an admin). `PUT /api/player/guide/channels/<id>` with `{spec}` changes it, `DELETE` removes it: your own, or for an admin a server one.
- A spec: `{name, kinds: [movies, tv, youtube], genres, decades, studios, networks, youtube_channels, collection, min_score, kids, added_days, show, people: [{id, name}], order: shuffle|in_order, picks, exclude, air}`. `people` (up to five) makes a channel of their films and shows. Lists match any of their values; `show` makes a marathon (one show, start to finish). The guide schedules it from its catalog like the channels it makes itself. A spec needs `kinds`, `show` or `picks`.
- `picks` (up to 300): exactly what goes on it, `[{type: show|movie|youtube, id, seasons?, weight}]`. `id` is the show or movie id, or a YouTube channel id. `seasons` (shows only) keeps it to those seasons; a picked show airs every owned episode of them, not the catalog's sample. `weight` is how often: `1` less, `2` normal (the default), `3` more. Picks are added to whatever `kinds` and the rules match.
- `exclude`: `[{type, id}]` kept off whatever the rules or picks would add.
- `air`: how it airs, `{rotate, blocks, daypart}`. `rotate` (default true): every show, the films together and each YouTube channel take turns, more four turns a round, normal two, less one, never the same one twice running where it can help it. `blocks` (1-4): a show's episodes back to back. `daypart`: films only in the evening. A channel with no `air` and no `picks` airs by the guide's shared options, as channels always did.
- `POST /api/player/guide/channels/preview` with `{spec, channel_id?}`: what an unsaved spec would air, scheduled the way the guide will: `{count, hours, blurb, art, base_s, fields, programs}`, the next six hours in `/guide/schedule`'s row shape. `channel_id` (`made-<id>`) keeps a channel being changed on its own schedule. A bad spec is a `400`.
- `GET /api/player/guide/seasons`: the holiday channels on the guide today, from what this profile sees, kept for the day like the guide's pool: `{mode, channels: [{id, name, holiday, blurb, movies: [ids], episodes: [[id, season, episode, seconds, title, has_still, show_id]]}]}`. Each channel with films has a version for kids beside it (its id ends in `-kids`): the same titles, PG and under, unrated ones left out. A holiday's music comes from `/music-channels`. `/guide/schedule` already has them all, as kind `season`, first and numbered from 11.
- `GET /api/player/guide/seasons/config`: when they are on, for everyone: `{mode: season|always|off, on: [names on now], next: {key, name, from} or null, can_edit}`. `PUT` with `{mode}` changes it (an admin). Not for paired devices.
- `GET /api/player/guide/lineup`: this profile's arrangement, `[{channel_id, position, hidden, name}]`, for any channel (the guide's own too). `PUT` with `{entries: [{channel_id, hidden?, name?}]}` in order replaces it; an empty list puts the guide's order back. Kept in player.db, the same on every screen.
- `GET /api/player/guide/schedule?from=&to=&offset=&limit=&ids=`: the guide scheduled on the server for this profile, the web guide's own schedule (core/player/guide is a port of it, parity-tested), so a TV or phone app needn't build and schedule every channel itself. `from` / `to` are epoch ms (the half hour before now and four hours on by default, at most a day); `offset` and `limit` page the channels, `ids` picks some. Answers `{total, base_s, fields, channels: [{id, number, name, kind, blurb, music, ordered, art, programs}]}`, each program a row `[start, end, type, id, detail_id, title, subtitle, art, premiere]` with start and end in seconds after `base_s`. Built from the same routes the guide page reads, with the caller's own credentials, and kept five minutes; while the day's first schedule is still being made the answer is `202 {building: true}`: ask again. `500` means it could not be built (the catalog unreadable): schedule the guide yourself. A `503` is the server being busy for a moment: ask again.
- `GET /api/player/guide/favorites/now?hours=3`: home's **Favorite channels** row (layout id `favorite-channels`, right after `live-guide`): this profile's favorite guide channels in its own order, each drawn as `/guide/schedule` draws a channel (same `base_s`, `fields` and program rows, from now to `hours` on, 3 by default, at most 12), plus `now`, the index of the program airing now (`-1` when none). One read of the favorites and one window of the cached guide over the favorites only. A favorite the guide no longer has (gone, hidden in the lineup) is left out. No favorites, or the video side off, answers `{channels: []}` without building the guide: draw no row. `202 {building: true}` and `500` mean what they mean for `/guide/schedule`.

#### What the guide knows beyond its catalog

- `GET /api/player/guide/watched`: `{movies: [ids], episodes: [ids]}` this profile has seen (the library's watch state for whoever's it is, plus what the player saw played through). Channels air the unseen first; a marathon starts at the next unseen episode.
- `GET /api/player/guide/people?q=`: people in the library by name, the ones in most owned titles first: `[{id, name, photo_url, titles, job}]`. `GET /api/player/guide/people/<id>`: `{name, movies: [ids], shows: [ids]}`, their owned films and their shows.
- `GET /api/player/guide/reminders`: what this profile asked to be told about, still to come. `POST` with `{channel_id, starts_at (epoch seconds, within two weeks), program_key, title, subtitle?, channel_name?}` adds one; `DELETE ?channel_id=&starts_at=` takes it off. Gone an hour after the start. Whichever screen of the profile is open rings it.

#### Watched

- `GET /api/player/guide/premieres`: what is new and when it airs on the Live Guide, `{now, premieres: [{key, kind, id, show_id, title, subtitle, seconds, at, homes, has_poster}]}`. `kind` is `episode` or `movie`; `at` is the slot in epoch milliseconds; `homes` lists the channel ids it could air on, best first (`network-hbo`, `genre-drama`, ..., `type-tv`). A device airs it on the first of those it has, cutting whatever was on, so every device shows the same thing. The server gives each slot once and never moves it: 8pm for an episode and 9pm for a film on the day it arrived when that is at least half an hour away, else the next top of the hour that is (up to 11pm), else the next evening. A show's new episodes air three a night in order; an evening takes at most 12 shows and 6 films. A profile only gets the kinds and ratings it may see.
- `PUT /api/player/progress` with `{item_type, item_id, position_seconds, duration_seconds?, finished?, meta?}` saves this profile's place. The last 5% (5 minutes at most) always counts as finished, also when a player sends `finished: false`; `finished: true` can say so earlier. A movie or episode that gets there is marked watched, once.
- `POST /api/player/watched` with `{item_type, item_id}`: a movie or episode is into its credits (92% of the way): it counts as watched, in SoulSync's video library and on the media server account, for the profile whose watch state it is (the same rules as the detail page's watched toggle). Returns `{watched}`: false for anything else, or a profile that keeps no watch state of its own. `POST /api/player/progress/finish` does the same for a movie or episode played to the end.
- `POST /api/player/watched` with `{item_type, item_id | item_ids, watched}` is also the watched toggle, at every level: `movie`, `episode`, `season`, `show` (library ids; marked in the video library and on the media server like the detail page's toggle), `youtube`, `youtube_channel` (every video of the channel), `audiobook` (asin), `podcast_episode` (the episode key, `item_ids` for a whole podcast), `home`. `watched: false` marks it unwatched. Both ways the next play starts at 0: watched finishes the player's place (the end, finished), unwatched drops it, and the library's resume offset is cleared before the answer (a Plex title marked unplayed is also taken off Plex's Continue Watching). `POST /api/video/detail/<kind>/<id>/watched` does the same to the player's place.
- YouTube has the same tools: `{item_type: "youtube", item_ids: [...], watched}` marks videos watched or not (unwatched forgets where you were), all in one write. `{item_type: "youtube_channel", item_id: <channel_id>, watched}` marks every video of a channel, the ones past the channel page's 400 too, and returns `{count}`. Both are this profile's only, nothing goes to a media server.
- `GET /api/player/youtube` gives each channel `unwatched_count`: how many of its videos (catalog plus downloads) this profile hasn't finished. Every video on the YouTube pages carries `watched` and `position_seconds` (0 when not started or finished).
- `GET /api/player/video-catalog` carries this profile's place on its titles, the same three fields for a movie, an episode and a YouTube video: `position_seconds` (where it is, 0 when not started or finished), `duration_seconds` (its length in seconds, `null` when unknown) and `watched` (finished; false while a rewatch is part way). Each `recent_episodes` and `youtube` row carries them. Movie rows are positional, so they come in `progress`: `{movie: {<id>: {position_seconds, duration_seconds, watched: false}}, episode: {...}, youtube: {...}}`, only the titles part watched, keyed by id as a string. A finished title is in `watched` (`{movie, episode, youtube}` id lists, every watched movie, the episodes and videos among the rows). Draw a bar while `position_seconds > 0` and not `watched`, a check once `watched`. The place is the newer of the player's own and the media server's resume point, under the profile's watch scope, the same rules as Continue watching (a tap under 15 seconds in the player, or 10 on the server, isn't a place). The guest is shown nothing: empty lists and maps, every row at 0. An older server sends none of these.
- Card art by shape (#2819): a card picks its picture by its shape, the server picks the picture. `GET /api/player/continue` movie and episode rows, `GET /api/video/dashboard/continue-watching` rows, the video catalog's `recent_episodes` rows and `GET /api/player/guide/premieres` rows carry `landscape_url` (an episode's own still, else its show's backdrop; a movie's backdrop; `null` when there is none) and, except premieres, `poster_url` (the season's poster, else the show's; a movie's poster). Continue and resume rows also carry `still_url` for an episode with a still. A wide card draws `landscape_url`; with only a poster it shows the poster whole over a blur of itself, never stretched or cut. Each show's sampled `episodes` in the catalog are `[id, season, episode, seconds, title, has_still]` (`has_still` 1/0), and the guide's program rows carry a tenth field `wide` (the episode's still, else the show's backdrop; a movie's backdrop), so a live card shows what's airing. Paths are the cached `/api/video/poster|backdrop` routes with `?w=`; an episode still is sized as a landscape picture. An older server sends none of these.
- `GET /api/player/continue`: a show is one card, its episode played last (`meta.parent_id` is the show, filled in by the server). `DELETE /api/player/progress?item_type=&item_id=&dismiss=1` takes a card off and keeps the place in it: an episode takes its whole show along, until somebody plays that show again.
- `GET /api/player/continue?friends=1`: with the movies and episodes this profile is part way into at a friend's place. Those rows carry `friend: {id, name, online}` and `meta.href` is `/player?visit=<friend>&to=<their page>`; their `item_id` is the friend's. Without `friends=1` they are left out.
- `POST /api/player/playable` with `{movies: [ids], shows: [ids]}` (library ids, up to 200 of each): which of them this profile can play in the player, and which it is part way into. Returns `{movies: [ids], shows: [ids], resume: {movies: [ids], shows: [ids]}}`. A movie plays when it has a file, a show when any episode has one; the profile's movies/TV access, kids rating limits and the libraries the player hides from it apply. A title resumes by the same rules as Continue watching: the newer of the player's place and the media server's, under the profile's watch scope (a tap under 15 seconds in the player, or 10 on the server, isn't a place); a show resumes when any of its episodes has one. The guest resumes nothing. The manager draws its Play / Resume buttons from this. The player's movie, show and episode pages take `?play=1` and start the title once loaded (a show its next up, `?season=N&play=1` that season's first unwatched episode); the flag comes off the url (through the router) so back, reload and re-renders don't start it again.

#### Audio and subtitle tracks

- `GET /api/player/tracks/<item_type>/<item_id>?part=`: `{audio, subtitles, chapters, markers, file_id}` (skip markers: see Skip markers below; `file_id` is the copy they belong to: when `playable` answers with another `file_id`, ask again for `auto.item_id` with that file as `part`), read from the file (with ffprobe, its header only) and the subtitle files beside it (`Movie.en.srt`, `Movie.es.forced.srt`). An audio track is `{index, language, title, codec, channels, layout, default, plays}`; a subtitle is `{id, language, title, codec, kind, forced, sdh, default, external}`, where `id` is `s<n>` (in the file) or `x<n>` (a file beside it), and `kind` is `text` or `image` (PGS, VobSub).
- `GET /api/player/subtitle/<item_type>/<item_id>?sub=s0`: a text subtitle as WebVTT. Made once and cached: an embedded one means reading the whole file the first time.
- To play another audio track, ask `playable` (or `transcode`) with `&audio=<index>`; to draw an image subtitle into the picture, `&burn=<n>` (its number among the file's subtitles). Both go through the converter: a browser only plays a file's first audio track.

#### Chapters and chapter pictures

- `tracks` also returns `chapters: [{start, end, title, thumb}]` (seconds; a file with fewer than two chapters has none). `thumb` is the chapter's picture url, or null until it's made.
- `GET /api/player/chapters/<item_type>/<item_id>?part=`: `{chapters, file_id}`, for a detail page. Read from what's already known (the pictures' manifest, or the player's earlier probe), never from the file, so it's instant; `[]` when nothing is known yet.
- `GET /api/player/chapter-thumb/<item_type>/<item_id>/<n>?part=&v=`: chapter `n`'s picture, 320 px wide WebP (JPEG where WebP can't be written). The same play check as the video (profile, section, rating cap). 404 until it's made. With `v` (the urls above carry it) it may be cached forever: a remade picture gets a new `v`.
- The pictures are made by a background worker, never while you wait: one per chapter, a frame a couple of seconds in that isn't black, a fade or a blur (several moments are tried and scored). Newest and most watched titles first. It waits while a scan or sync runs and while anyone is watching, and runs ffmpeg at the lowest priority. They live in the image cache's `chapters/` folder, never beside your files. A library's `chapter_thumbs` option (Settings > Folders > Video, on by default) turns it off for that library.


### Watchlist

Each profile keeps a watchlist of things to watch later, shared by all its screens, in `player.db`.

- `GET /api/player/watchlist`: `{items: [{item_type, item_id, meta, added_at}]}`, newest first.
- `PUT /api/player/watchlist` with `{item_type, item_id, meta?}`: adds it, or keeps its place and refreshes `meta` if it's already there. `item_type` is `movie` or `show` (by library id) or `youtube` (by video id). `meta` takes `title`, `subtitle`, `artwork`, `backdrop` and `href`, mostly for YouTube; links from SoulSync's image cache aren't kept, since they expire.
- `DELETE /api/player/watchlist?item_type=&item_id=`: takes it off. Taking off a library id also takes off the same title saved by its TMDB id.
- A movie or show you don't own is saved by its TMDB id: `item_id` `"tmdb:<id>"`, with `meta` for its title, year (`subtitle`), poster (`artwork`) and `href`. Nothing is requested or downloaded. Once the library has it, `GET` returns it under its library id; every movie or show row saved by TMDB id carries `tmdb_id`.

Watchlist sync with each profile's own Plex watchlist or Jellyfin / Emby favorites (#2845). Everything is per profile; a device uses the playback token.

- `GET /api/player/watchlist/sync`: `{enabled, is_admin, services: [{service: plex|jellyfin, available, connected, account, direction: import|export|both, auto, last_run, last_ok, last_error, counts, synced_once, holds, can_use_server_account?, uses_server_account?, user_set?}]}`.
- `PUT /api/player/watchlist/sync/enabled` `{enabled}`: admins only, turns the feature on or off for everyone (`player.watchlist_sync_enabled`).
- `POST /api/player/watchlist/sync/plex/pin`: `{pin_id, url}`, open `url` to approve SoulSync on Plex. Then poll `POST /api/player/watchlist/sync/plex/pin/<pin_id>` until `{connected: true}`. A pin only answers the profile that started it; the account token is kept encrypted.
- `POST /api/player/watchlist/sync/<service>/connect`: `jellyfin` links the Jellyfin / Emby user the profile is set to; `plex` (admins) uses the server's own Plex account.
- `PUT /api/player/watchlist/sync/<service>` `{direction?, auto?}`. `DELETE` forgets the link and its token; the watchlist itself stays.
- `POST /api/player/watchlist/sync/<service>/run` `{preview?, force?}`: `preview` returns `{to_watchlist, off_watchlist, to_service, off_service, warnings, first_sync}` and changes nothing; otherwise `{status, counts, warnings, errors}`. Removals from a list that emptied at once are held (`counts.held`) until `force`. `409` with `code: busy` while one runs; `403` with `code: watchlist_sync_off` when the admin turned it off.

A watchlist holds up to 1000 titles. Draw only what your catalog has: a title that left the library, or one over a kids profile's rating cap, stays on the list but isn't shown. The home layout's `watchlist` row is this list.

### The catalog

`catalog` comes with every `GET`, so an app never has to hard-code the rows: `{version, styles: [{id, label}], rows: [{id, label, hint, styles, style, on}], genre_row, max_rows}`. Use `label` and `hint` in your editor, `styles` for the style picker, and `style` and `on` as each row's defaults.

---

## Friends on other servers

The player's Friends page (web `/player/social`). Every call needs the right **Friends on other servers** (`music.social`: on, off for children) and takes the caller's own `profile_id`; another profile's answers `403`. Friends on this server work without MetaSync, everybody else needs a MetaSync that has profiles. A refusal is `{ok: false, error, message}` with the same plain words in both.

A paired phone or TV may call `overview`, `view`, `search`, `profile/save`, `profile/rotate-code`, `profile/delete`, `friends/request`, `friends/respond`, `friends/remove`, `friends/block`, `report`, `rules`, `rules/accept` and `blend`, and everything under `messages`, always as the profile it picked: a `profile_id` in its request is ignored, an admin's too. Show your Social page only when `GET /api/player/settings` says `social: true`: MetaSync is connected and this profile may have friends. `profile/delete` answers `403` with `device_not_allowed` up to 3.8.0: send people to the web player there.

- `GET /api/social/overview?profile_id=`: the whole page: `profile` (your own, `null` before there is one: `handle`, `display_name`, `bio`, `avatar_data_url`, `avatar_color`, `template_id`, `accent`, `enabled`, `visibility`, `friend_code`, the three `show_*` switches), `household` and `friends` (cards with `presence`, `taste_match` 0 to 100 and `stats_snapshot`), `incoming`, `outgoing` and `blocked` (`{friendship_id, profile, created_at}`), `baselines_telemetry` (`genre_lift`, `obscurity_percentile`, either may be missing or `null`), `listening`, `configured` and `trouble` (why friends on other servers can't be shown, else `null`). `listening` says whose plays your top plays are: `own`, `household` (yours and those of profiles without an account of their own) or `shared` (not yours alone, so they are never sent).
- `GET /api/social/view/<handle>?profile_id=`: one page: `profile`, `taste_match`, `taste_breakdown` (fractions, 0 to 1), `shared` (up to 60 artists you both play: `{name, mine, theirs, artist_id?, image_url?, key?}`, `mine` and `theirs` are plays in 6 months), `shared_genres`, `since` (the month they joined, `2026-12`, or `null`), `in_their_rotation` (artists they play and you don't have) and `playlists` (the ones they published, as in the playlist catalog). `top_tracks` in `profile.stats_snapshot` are songs as a playlist has them (`track_id`, `album_id` and `artist_id` of your copy, else `unplayable: "missing"`) with `play_count`, `top_albums` carry your `album_id` or an `image_url`, and `presence` has your copy of the song under `song`. Your own handle answers with what your switches let others see, no match, and `own`: `{on_metasync, look_waits, visibility, show_top_plays, show_playlists}`; `on_metasync` is false when MetaSync didn't answer and your server says what it would send, `look_waits` is true when MetaSync has another template or accent than you picked. An artist has `artist_id` when it's in your library, else a `key` for `/api/player/discover/<key>`. `404` when it isn't there or isn't for you to see.
- `POST /api/social/profile/save` with the profile's fields and `enabled`. `template_id` is one of `midnight` (the default), `sunset_vinyl`, `clean_light`, `neon_nights`, `paper`, `mono`; `accent` one of `green`, `purple`, `blue`, `cyan`, `orange`, `pink`, `red`, `yellow`, `white`, or `null` for the template's own. Anything else is a `400`. `sent` says whether MetaSync has it too; if not, `code` and `message` say why, and it's tried again once a day. `look_waits: true`: it has everything but the template and accent, which it doesn't know yet. With `enabled: false` the page is emptied on MetaSync and only friends still see the name.
- `POST /api/social/profile/rotate-code`: a new `friend_code`. `POST /api/social/profile/delete`: gone here and on MetaSync, friends included.
- `POST /api/social/friends/request` with `{target_handle}` or `{target_code}`; `/respond` with `{friendship_id, action: accept | decline | block}`; `/remove` with `{friendship_id}` (takes a request back, lifts a block) or `{target_handle}` (lets a friend go). Asking yourself is a `400`.
- `GET /api/social/search?q=&profile_id=`: people who can be searched for, `you: true` on your own profile. `502` when MetaSync didn't answer.
- `POST /api/social/blend` with `{target_handle}`: a playlist from both your top plays: `{playlist_id, name, track_count, owned_count, missing_count}`. Asked again, the same playlist is made new.

### Rules, blocking and reports

The first time a profile puts something in front of other people it has to agree to a few rules: `profile/save` with the page switched on, `friends/request`, `messages/send`, and publishing a playlist. Until then they answer `409` with `code: "rules"`. Show the rules, accept them, and send the same request again.

- `GET /api/social/rules`: `{accepted, version, title, intro, rules, outro, terms_url, reasons, note_max, messages_max}`. `rules` is a list of sentences, `reasons` is `[{id, words}]`, what a report can be about.
- `POST /api/social/rules/accept` with `{version}`: that profile agreed. `409` when the rules have changed since you read them.
- `POST /api/social/friends/block` with `{target_handle}`: anybody, a friend or not. They can't see your page, ask to be friends or write to you, and nobody tells them. They're in `blocked` of the overview, and `friends/remove` lets them back. It needs a profile of your own that's switched on.
- `POST /api/social/report` with `{target_handle, reason, note?}` for a person, `POST /api/social/messages/report` with `{handle, ids, reason, note?}` for messages. Only the messages named go along, up to 10, with the texts this server has. A `note` has room for 500 characters.
- Reports go to the people who run MetaSync, who can take a profile or a playlist down. `502` with the reason when one didn't get there; an older MetaSync can't take any and the answer says so.

### Messages with friends

Always the signed-in profile's own, whatever else the request says. An API key gets `403`: nobody reads them with a key, an admin neither. The server seals and opens them and talks to MetaSync by itself, so ask it as often as you like: every few seconds in an open conversation, twice a minute for a number in a menu.

- `GET /api/social/messages`: `state` (`on`; `waits`: MetaSync doesn't have your key yet; `off`; `no_profile`, `no_metasync`, `no_library`), `words` (what to say about it, or `null`), `read_receipts`, `text_max` (4000), `unread`, `conversations` (a person with `unread` and `last`, the newest first) and `friends` (everybody you could write to). A person is `{profile_id, handle, display_name, avatar_data_url, avatar_color, can, why_not}`; `can` is `yes`, `off` (they haven't turned messages on) or `not_friends`, and `why_not` says it in words.
- `GET /api/social/messages/unread`: `{on, unread}`. With `on: false` there's no need to ask again until something changes.
- `GET /api/social/messages/with/<handle>?before=`: `person`, the last 50 `messages`, `more`, `safety_code` (twelve groups of five digits, the same on both sides) and `key_changed_at`. `before` is the `n` of the oldest one you have. A message is `{id, n, mine, kind, text, at, state, why_not, unread}`; `kind` is `text`, or `other` for something a newer version sent; the `state` of your own is `waiting`, `sent`, `delivered`, `read`, `failed` or `gone` (nobody picked it up in 30 days).
- `POST /api/social/messages/send` with `{handle, text, id?}`: `id` is a UUID you make up, so asking twice sends once. `400` with the reason when it can't go, `409` when your own messages are off.
- `POST /api/social/messages/again` with `{id}`: a `failed` one once more. `/read` with `{handle, n}`: read up to there. `/clear` with `{handle}`: your copy is gone, your friend's isn't.
- `POST /api/social/messages/settings` with any of `{on, read_receipts, new_key}`: answers like the list's first four fields. `new_key: true` makes a new pair of keys; what's under way still opens.

## Person pages

The player's actor and crew pages (web `/player/person/<tmdb_id>`, the phone and TV apps) read two routes. Both use the signed-in session or a paired device, and both keep a kids profile's rating cap: an over-cap title, and any still from one, never comes back.

- `GET /api/video/person/<tmdb_id>`: TMDB's half, cached six hours. `{tmdb_id, name, biography, known_for, birthday, deathday, place_of_birth, photo, photos, stills, links, also_known_as, credits, up_next}`.
  - `photos`: every profile photo TMDB has (up to 60), `{thumb, full}`.
  - `stills`: scenes they're tagged in (TMDB's tagged images, backdrops and stills only, up to 40), `{thumb, full, kind, tmdb_id, title}`.
  - `links`: `{site, label, url}` for the ids TMDB has: `imdb`, `wikipedia` (through Wikidata), `wikidata`, `instagram`, `x`, `tiktok`, `facebook`, and `homepage`.
  - `credits`: one per title, most popular first. `{kind, tmdb_id, title, year, date, department, role, jobs: [{department, role}], popularity, rating, votes, episodes, poster, backdrop, upcoming, library_id, watch}`. `jobs` is every job they had on it (an actor who also produced it has both); `department`/`role` is the first. `upcoming` is dated after today. An owned credit carries `watch`: `{state: "watched"|"started"|"new", progress, playable, episodes?, episodes_watched?}` for the calling profile.
  - `up_next`: their titles you own that this profile hasn't finished and can play, the ones it's in the middle of first (latest first), then the rest best rated first. `{kind, library_id, tmdb_id, title, year, rating, poster, roles, watch}`.
- `GET /api/video/person/<tmdb_id>/library`: the local half, no TMDB call, so a page can draw it first. `{name, photo, titles, up_next, collaborators, following, can_follow}`. `titles` are their library titles from the library's own credits, with `watch`. `collaborators` are the people on two or more of those titles with them, most shared first: `{tmdb_id, name, photo, shared, job}`. `following` says whether this profile follows them; `can_follow` whether it may.
- `POST /api/video/person/<tmdb_id>/follow` `{name, photo?}` follows them, `DELETE` stops. It's the video watchlist's person follow (the same rows as `/api/video/watchlist`), so it needs the same right to download. Answers `{success, following}`. `photo` is kept only when it's a TMDB image.

---

## Endpoints

### System

#### `GET /api/v1/system/status`

Server status, uptime, and service connectivity.

```json
{
  "data": {
    "uptime": "2h 15m 30s",
    "uptime_seconds": 8130,
    "services": {
      "spotify": true,
      "soulseek": true,
      "hydrabase": false
    }
  }
}
```

#### `GET /api/v1/system/activity`

Recent activity feed.

```json
{
  "data": {
    "activities": [
      { "type": "download", "message": "Downloaded Track Name", "timestamp": "..." },
      ...
    ]
  }
}
```

#### `GET /api/v1/system/stats`

Combined library and download statistics.

```json
{
  "data": {
    "library": {
      "artists": 1250,
      "albums": 4830,
      "tracks": 52100
    },
    "database": {
      "size_mb": 145.2,
      "last_update": "2026-03-04T09:00:00"
    },
    "downloads": {
      "active": 3
    }
  }
}
```

---

### Library — Artists

#### `GET /api/v1/library/artists`

List library artists with search, letter filtering, and pagination.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `search` | string | | Filter by name |
| `letter` | string | `all` | Filter by first letter (a-z, `#` for non-alpha) |
| `page` | int | 1 | Page number |
| `limit` | int | 50 | Items per page (max 200) |
| `watchlist` | string | `all` | `all`, `watched`, or `unwatched` |
| `fields` | string | | Comma-separated field list |

**Response:**

```json
{
  "data": {
    "artists": [
      {
        "id": "42",
        "name": "Radiohead",
        "thumb_url": null,
        "banner_url": null,
        "genres": ["alternative rock", "art rock"],
        "summary": null,
        "style": null,
        "mood": null,
        "label": null,
        "server_source": null,
        "created_at": null,
        "updated_at": null,
        "musicbrainz_id": "a74b1b7f-71a5-4011-9441-d0b5e4122711",
        "spotify_artist_id": "4Z8W4fKeB5YxbusRsdQVPb",
        "itunes_artist_id": "657515",
        "audiodb_id": "111239",
        "deezer_id": "399",
        "musicbrainz_match_status": null,
        "spotify_match_status": null,
        "itunes_match_status": null,
        "audiodb_match_status": null,
        "deezer_match_status": null,
        "musicbrainz_last_attempted": null,
        "spotify_last_attempted": null,
        "itunes_last_attempted": null,
        "audiodb_last_attempted": null,
        "deezer_last_attempted": null,
        "album_count": 9,
        "track_count": 101,
        "is_watched": true,
        "image_url": "https://..."
      }
    ]
  },
  "pagination": { "page": 1, "limit": 50, "total": 1250, "total_pages": 25, "has_next": true, "has_prev": false }
}
```

> **Note:** The list endpoint returns a subset of metadata fields. Some fields like `summary`, `style`, `mood`, `label`, `banner_url`, and most `*_match_status` / `*_last_attempted` timestamps may be `null` in list view (the Discogs, Amazon, and JioSaavn statuses and timestamps are included). Use the detail endpoint below for the complete record.

#### `GET /api/v1/library/artists/<artist_id>`

Get a single artist by ID with **all metadata** and their album list.

```json
{
  "data": {
    "artist": {
      "id": "42",
      "name": "Radiohead",
      "thumb_url": "https://i.scdn.co/image/abc123...",
      "banner_url": "https://www.theaudiodb.com/images/media/artist/fanart/...",
      "genres": ["alternative rock", "art rock", "experimental"],
      "summary": "Radiohead are an English rock band formed in Abingdon...",
      "style": "Alternative/Indie",
      "mood": "Melancholy",
      "label": "XL Recordings",
      "server_source": "plex",
      "created_at": "2025-12-01T14:30:00",
      "updated_at": "2026-02-15T09:12:00",
      "musicbrainz_id": "a74b1b7f-71a5-4011-9441-d0b5e4122711",
      "spotify_artist_id": "4Z8W4fKeB5YxbusRsdQVPb",
      "itunes_artist_id": "657515",
      "audiodb_id": "111239",
      "deezer_id": "399",
      "musicbrainz_match_status": "matched",
      "spotify_match_status": "matched",
      "itunes_match_status": "matched",
      "audiodb_match_status": "matched",
      "deezer_match_status": "matched",
      "musicbrainz_last_attempted": "2026-01-10T08:00:00",
      "spotify_last_attempted": "2026-01-10T08:00:00",
      "itunes_last_attempted": "2026-01-10T08:00:00",
      "audiodb_last_attempted": "2026-01-10T08:00:00",
      "deezer_last_attempted": "2026-01-10T08:00:00"
    },
    "albums": [
      {
        "id": "87",
        "artist_id": "42",
        "title": "OK Computer",
        "year": 1997,
        "...": "..."
      }
    ]
  }
}
```

**Artist fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Internal database ID (text; usually numeric, standalone libraries may use opaque IDs containing `::soulsync`) |
| `name` | string | Artist name |
| `thumb_url` | string? | Artist thumbnail/profile image URL |
| `banner_url` | string? | Artist banner/fanart image URL (from AudioDB) |
| `genres` | string[] | List of genre tags |
| `summary` | string? | Artist biography/description |
| `style` | string? | Musical style (from AudioDB) |
| `mood` | string? | Musical mood (from AudioDB) |
| `label` | string? | Record label (from AudioDB) |
| `server_source` | string? | Media server source (`plex`, `jellyfin`, `navidrome`) |
| `created_at` | string? | ISO 8601 timestamp when added to library |
| `updated_at` | string? | ISO 8601 timestamp of last update |
| `musicbrainz_id` | string? | MusicBrainz artist MBID |
| `spotify_artist_id` | string? | Spotify artist ID |
| `itunes_artist_id` | string? | Apple Music / iTunes artist ID |
| `audiodb_id` | string? | TheAudioDB artist ID |
| `deezer_id` | string? | Deezer artist ID |
| `musicbrainz_match_status` | string? | MusicBrainz enrichment status (`matched`, `not_found`, `error`) |
| `spotify_match_status` | string? | Spotify enrichment status |
| `itunes_match_status` | string? | iTunes enrichment status |
| `audiodb_match_status` | string? | AudioDB enrichment status |
| `deezer_match_status` | string? | Deezer enrichment status |
| `musicbrainz_last_attempted` | string? | ISO 8601 timestamp of last MusicBrainz lookup |
| `spotify_last_attempted` | string? | ISO 8601 timestamp of last Spotify lookup |
| `itunes_last_attempted` | string? | ISO 8601 timestamp of last iTunes lookup |
| `audiodb_last_attempted` | string? | ISO 8601 timestamp of last AudioDB lookup |
| `deezer_last_attempted` | string? | ISO 8601 timestamp of last Deezer lookup |
| `soul_id` | string? | Cross-install identity used by the MetaSync network |
| `soul_id_path` | string? | How the `soul_id` was derived (`canonical`, `album`, or `name`) |
| `aliases` | string[] | Alternate artist names (from MusicBrainz) |
| `discogs_id` | string? | Discogs artist ID |
| `discogs_bio` | string? | Artist biography (from Discogs) |
| `discogs_members` | string[] | Band member names (from Discogs) |
| `discogs_urls` | string[] | External links (from Discogs) |
| `discogs_match_status` | string? | Discogs enrichment status |
| `discogs_last_attempted` | string? | ISO 8601 timestamp of last Discogs lookup |
| `amazon_id` | string? | Amazon artist ID |
| `amazon_match_status` | string? | Amazon enrichment status |
| `amazon_last_attempted` | string? | ISO 8601 timestamp of last Amazon lookup |
| `jiosaavn_id` | string? | JioSaavn artist ID |
| `jiosaavn_match_status` | string? | JioSaavn enrichment status |
| `jiosaavn_last_attempted` | string? | ISO 8601 timestamp of last JioSaavn lookup |
| `art_locked` | bool? | Custom artwork lock: scans keep the current artwork |
| `genres_locked` | bool? | Genre lock: scans keep the current genres |

> Fields marked `?` may be `null` if the data hasn't been enriched from that provider yet.

#### `GET /api/v1/library/artists/<artist_id>/albums`

List all albums for a specific artist.

---

### Library — Albums

#### `GET /api/v1/library/albums`

List/search all albums with pagination and optional filters.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `search` | string | | Filter by album title |
| `artist_id` | string | | Filter by artist ID (text; may be opaque). An empty value means no filter |
| `year` | int | | Filter by release year |
| `page` | int | 1 | Page number |
| `limit` | int | 50 | Items per page (max 200) |
| `fields` | string | | Comma-separated field list |

#### `GET /api/v1/library/albums/<album_id>`

Get a single album by ID with **all metadata** and embedded track list.

```json
{
  "data": {
    "album": {
      "id": "87",
      "artist_id": "42",
      "title": "OK Computer",
      "year": 1997,
      "thumb_url": "https://i.scdn.co/image/...",
      "genres": ["alternative rock"],
      "track_count": 12,
      "duration": 3198000,
      "style": "Art Rock",
      "mood": "Anxious",
      "label": "Parlophone",
      "explicit": false,
      "record_type": "album",
      "server_source": "plex",
      "created_at": "2025-12-01T14:30:00",
      "updated_at": "2026-02-15T09:12:00",
      "musicbrainz_release_id": "a1c35a51-d102-4ce7-b7b0-8a4f68385bb2",
      "spotify_album_id": "6dVIqQ8qmQ5GBnJ9shOYGE",
      "itunes_album_id": "1097862703",
      "audiodb_id": "2110483",
      "deezer_id": "6575789",
      "musicbrainz_match_status": "matched",
      "spotify_match_status": "matched",
      "itunes_match_status": "matched",
      "audiodb_match_status": "matched",
      "deezer_match_status": "matched",
      "musicbrainz_last_attempted": "2026-01-10T08:00:00",
      "spotify_last_attempted": "2026-01-10T08:00:00",
      "itunes_last_attempted": "2026-01-10T08:00:00",
      "audiodb_last_attempted": "2026-01-10T08:00:00",
      "deezer_last_attempted": "2026-01-10T08:00:00"
    },
    "tracks": [
      {
        "id": "510",
        "title": "Airbag",
        "track_number": 1,
        "...": "..."
      }
    ]
  }
}
```

**Album fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Internal database ID (text; may be opaque) |
| `artist_id` | string | Parent artist ID |
| `title` | string | Album title |
| `year` | int? | Release year |
| `thumb_url` | string? | Album cover art URL |
| `genres` | string[] | Genre tags |
| `track_count` | int? | Number of tracks |
| `duration` | int? | Total duration in milliseconds |
| `style` | string? | Musical style (from AudioDB) |
| `mood` | string? | Musical mood (from AudioDB) |
| `label` | string? | Record label |
| `explicit` | bool? | Whether album contains explicit content |
| `record_type` | string? | Album type (`album`, `single`, `ep`, `compilation`) |
| `server_source` | string? | Media server source |
| `created_at` | string? | ISO 8601 timestamp |
| `updated_at` | string? | ISO 8601 timestamp |
| `musicbrainz_release_id` | string? | MusicBrainz release MBID |
| `spotify_album_id` | string? | Spotify album ID |
| `itunes_album_id` | string? | Apple Music / iTunes album ID |
| `audiodb_id` | string? | TheAudioDB album ID |
| `deezer_id` | string? | Deezer album ID |
| `musicbrainz_match_status` | string? | MusicBrainz enrichment status |
| `spotify_match_status` | string? | Spotify enrichment status |
| `itunes_match_status` | string? | iTunes enrichment status |
| `audiodb_match_status` | string? | AudioDB enrichment status |
| `deezer_match_status` | string? | Deezer enrichment status |
| `musicbrainz_last_attempted` | string? | ISO 8601 timestamp |
| `spotify_last_attempted` | string? | ISO 8601 timestamp |
| `itunes_last_attempted` | string? | ISO 8601 timestamp |
| `audiodb_last_attempted` | string? | ISO 8601 timestamp |
| `deezer_last_attempted` | string? | ISO 8601 timestamp |
| `release_date` | string? | Full release date when known (alongside the extracted `year`) |
| `soul_id` | string? | Cross-install identity used by the MetaSync network |
| `discogs_id` | string? | Discogs release ID |
| `discogs_genres` | string[] | Genres (from Discogs) |
| `discogs_styles` | string[] | Styles (from Discogs) |
| `discogs_label` | string? | Label (from Discogs) |
| `discogs_catno` | string? | Catalog number (from Discogs) |
| `discogs_country` | string? | Release country (from Discogs) |
| `discogs_rating` | float? | Community rating (from Discogs) |
| `discogs_rating_count` | int? | Number of community ratings (from Discogs) |
| `discogs_match_status` | string? | Discogs enrichment status |
| `discogs_last_attempted` | string? | ISO 8601 timestamp |
| `amazon_id` | string? | Amazon album ID |
| `amazon_match_status` | string? | Amazon enrichment status |
| `amazon_last_attempted` | string? | ISO 8601 timestamp |
| `jiosaavn_id` | string? | JioSaavn album ID |
| `jiosaavn_match_status` | string? | JioSaavn enrichment status |
| `jiosaavn_last_attempted` | string? | ISO 8601 timestamp |
| `bandcamp_id` | string? | Bandcamp release ID |
| `bandcamp_url` | string? | Bandcamp release URL |
| `bandcamp_tags` | string[] | Tags (from Bandcamp) |
| `bandcamp_label` | string? | Label (from Bandcamp) |
| `bandcamp_match_status` | string? | Bandcamp enrichment status |
| `bandcamp_last_attempted` | string? | ISO 8601 timestamp |
| `api_track_count` | int? | Track count of the canonical release, when resolved |
| `canonical_track_count` | int? | Track count fetched for the selected canonical release |
| `canonical_source` | string? | Provider that supplied the canonical release |
| `canonical_album_id` | string? | Provider ID of the canonical release |
| `canonical_score` | float? | Confidence score of the canonical match |
| `canonical_resolved_at` | string? | ISO 8601 timestamp of canonical resolution |
| `canonical_locked` | bool? | Canonical selection was locked by hand |
| `art_locked` | bool? | Custom artwork lock: scans keep the current artwork |
| `genres_locked` | bool? | Genre lock: scans keep the current genres |
| `metadata_locked` | bool? | Metadata lock: the row was hand-tagged and scans keep it |

#### `GET /api/v1/library/albums/<album_id>/tracks`

List all tracks in an album with full metadata.

---

### Library — Tracks

#### `GET /api/v1/library/tracks/<track_id>`

Get a single track by ID with **all metadata**.

```json
{
  "data": {
    "track": {
      "id": "512",
      "album_id": "87",
      "artist_id": "42",
      "title": "Paranoid Android",
      "artist_name": "Radiohead",
      "album_title": "OK Computer",
      "track_number": 2,
      "duration": 383000,
      "file_path": "/music/Radiohead/OK Computer/02 - Paranoid Android.flac",
      "bitrate": 1024,
      "bpm": 82.5,
      "explicit": false,
      "style": "Art Rock",
      "mood": "Anxious",
      "repair_status": null,
      "repair_last_checked": null,
      "server_source": "plex",
      "created_at": "2025-12-01T14:30:00",
      "updated_at": "2026-02-15T09:12:00",
      "musicbrainz_recording_id": "b3e2b7e0-a147-4b3c-8eab-fd90bfff7e74",
      "spotify_track_id": "6LgJvl0Xdtc73RJ1mN1a7Z",
      "itunes_track_id": "1097863011",
      "audiodb_id": null,
      "deezer_id": "119606528",
      "musicbrainz_match_status": "matched",
      "spotify_match_status": "matched",
      "itunes_match_status": "matched",
      "audiodb_match_status": null,
      "deezer_match_status": "matched",
      "musicbrainz_last_attempted": "2026-01-10T08:00:00",
      "spotify_last_attempted": "2026-01-10T08:00:00",
      "itunes_last_attempted": "2026-01-10T08:00:00",
      "audiodb_last_attempted": null,
      "deezer_last_attempted": "2026-01-10T08:00:00"
    }
  }
}
```

**Track fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Internal database ID (text; may be opaque) |
| `album_id` | string | Parent album ID |
| `artist_id` | string | Parent artist ID |
| `title` | string | Track title |
| `artist_name` | string? | Artist name (joined from artists table) |
| `album_title` | string? | Album title (joined from albums table) |
| `track_number` | int? | Track number on the album |
| `duration` | int? | Duration in milliseconds |
| `file_path` | string? | SoulSync's local file path for the track |
| `bitrate` | int? | Audio bitrate in kbps |
| `bpm` | float? | Beats per minute |
| `explicit` | bool? | Whether track contains explicit content |
| `style` | string? | Musical style (from AudioDB) |
| `mood` | string? | Musical mood (from AudioDB) |
| `repair_status` | string? | Track repair status |
| `repair_last_checked` | string? | ISO 8601 timestamp of last repair check |
| `server_source` | string? | Media server source |
| `created_at` | string? | ISO 8601 timestamp |
| `updated_at` | string? | ISO 8601 timestamp |
| `musicbrainz_recording_id` | string? | MusicBrainz recording MBID |
| `spotify_track_id` | string? | Spotify track ID |
| `itunes_track_id` | string? | Apple Music / iTunes track ID |
| `audiodb_id` | string? | TheAudioDB track ID |
| `deezer_id` | string? | Deezer track ID |
| `musicbrainz_match_status` | string? | MusicBrainz enrichment status |
| `spotify_match_status` | string? | Spotify enrichment status |
| `itunes_match_status` | string? | iTunes enrichment status |
| `audiodb_match_status` | string? | AudioDB enrichment status |
| `deezer_match_status` | string? | Deezer enrichment status |
| `musicbrainz_last_attempted` | string? | ISO 8601 timestamp |
| `spotify_last_attempted` | string? | ISO 8601 timestamp |
| `itunes_last_attempted` | string? | ISO 8601 timestamp |
| `audiodb_last_attempted` | string? | ISO 8601 timestamp |
| `deezer_last_attempted` | string? | ISO 8601 timestamp |
| `disc_number` | int? | Disc number for multi-disc releases |
| `year` | int? | Per-track release year from file tags |
| `track_artist` | string? | Track performer credit (e.g. on compilations) |
| `recording_disambiguation` | string? | MusicBrainz recording comment distinguishing versions (e.g. live, acoustic) |
| `server_path` | string? | File path as reported by the media server |
| `file_size` | int? | File size in bytes |
| `soul_id` | string? | Cross-install song identity used by the MetaSync network |
| `album_soul_id` | string? | Cross-install identity of this track's specific release |
| `amazon_id` | string? | Amazon track ID |
| `amazon_match_status` | string? | Amazon enrichment status |
| `amazon_last_attempted` | string? | ISO 8601 timestamp |
| `jiosaavn_id` | string? | JioSaavn track ID |
| `jiosaavn_match_status` | string? | JioSaavn enrichment status |
| `jiosaavn_last_attempted` | string? | ISO 8601 timestamp |
| `bandcamp_id` | string? | Bandcamp track ID |
| `bandcamp_url` | string? | Bandcamp track URL |
| `bandcamp_tags` | string[] | Tags (from Bandcamp) |
| `bandcamp_label` | string? | Label (from Bandcamp) |
| `bandcamp_match_status` | string? | Bandcamp enrichment status |
| `bandcamp_last_attempted` | string? | ISO 8601 timestamp |
| `metadata_locked` | bool? | Metadata lock: the row was hand-tagged and scans keep it |

#### `GET /api/v1/library/tracks`

Search tracks by title and/or artist. At least one of `title` or `artist` is required.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `title` | string | | Track title to search |
| `artist` | string | | Artist name to search |
| `limit` | int | 50 | Max results (max 200) |
| `fields` | string | | Comma-separated field list |

---

### Library — Genres

#### `GET /api/v1/library/genres`

List all genres in the library with occurrence counts.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `source` | string | `artists` | Table to aggregate from: `artists` or `albums` |

```json
{
  "data": {
    "genres": [
      { "name": "rock", "count": 234 },
      { "name": "alternative rock", "count": 189 },
      { "name": "indie rock", "count": 156 },
      { "name": "electronic", "count": 98 },
      { "name": "pop", "count": 87 }
    ],
    "source": "artists"
  }
}
```

---

### Library — Recently Added

#### `GET /api/v1/library/recently-added`

Get recently added content, ordered by creation date.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `type` | string | `albums` | Entity type: `albums`, `artists`, or `tracks` |
| `limit` | int | 50 | Max items (max 200) |
| `fields` | string | | Comma-separated field list |

```json
{
  "data": {
    "items": [
      {
        "id": "4831",
        "artist_id": "42",
        "title": "A Moon Shaped Pool",
        "year": 2016,
        "thumb_url": "https://...",
        "genres": ["art rock"],
        "...": "..."
      }
    ],
    "type": "albums"
  }
}
```

---

### Library — External ID Lookup

#### `GET /api/v1/library/lookup`

Look up a library entity by its external provider ID. Useful for cross-referencing with Spotify, MusicBrainz, iTunes, Deezer, AudioDB, Tidal, Qobuz, Genius, Discogs, Amazon, JioSaavn, or Bandcamp.

| Param | Type | Required | Description |
|-------|------|----------|-------------|
| `type` | string | Yes | `artist`, `album`, or `track` |
| `provider` | string | Yes | `spotify`, `musicbrainz`, `itunes`, `deezer`, `audiodb`, `tidal`, `qobuz`, `genius`, `discogs`, `amazon`, `jiosaavn`, or `bandcamp` |
| `id` | string | Yes | The external ID value |
| `fields` | string | No | Comma-separated field list |

Not every provider applies to every type: Genius IDs are not stored for albums, Bandcamp IDs are not stored for artists, and Discogs IDs are not stored for tracks. Those combinations return `400 BAD_REQUEST`.

**Example — find an artist by Spotify ID:**

```
GET /api/v1/library/lookup?type=artist&provider=spotify&id=4Z8W4fKeB5YxbusRsdQVPb
```

```json
{
  "data": {
    "artist": {
      "id": "42",
      "name": "Radiohead",
      "spotify_artist_id": "4Z8W4fKeB5YxbusRsdQVPb",
      "...": "..."
    }
  }
}
```

**Example — find a track by MusicBrainz recording ID:**

```
GET /api/v1/library/lookup?type=track&provider=musicbrainz&id=b3e2b7e0-a147-4b3c-8eab-fd90bfff7e74
```

Returns `404 NOT_FOUND` if no matching entity exists in the library.

---

### Library — Batch Artist Check

#### `POST /api/v1/library/check`

A page of artist names in one call: is each one in the library, its library id, and whether this profile watches it. Built for badge overlays (the SoulSync Companion browser extension) that would otherwise search once per artist. Exact matching only: the name as written, then the same name with case, accents and punctuation folded (`ACDC` finds `AC/DC`, `Bjork` finds `Björk`). A name that only appears inside a longer one never matches. Nothing is fetched from a metadata provider.

**Body:**
```json
{"artists": ["Low", {"name": "Radiohead", "provider_id": "4Z8W4fKeB5YxbusRsdQVPb", "albums": true}]}
```

| Field | Type | Description |
|-------|------|-------------|
| `artists` | array | Up to 200 names, each a string or `{name, provider_id?, albums?}`. Duplicates are answered once. |
| `provider_id` | string | A provider artist id the page knows; a watch stored under it counts. |
| `albums` | boolean | Also return the artist's albums (`[{id, title}]`). |

**Response** (`data.artists`, in the order asked):
```json
{"name": "Low", "in_library": true, "artist_id": "1", "library_name": "Low",
 "watching": true, "watch_id": "spotify-id-the-watch-was-stored-under",
 "albums": [{"id": "100", "title": "Things We Lost in the Fire"}]}
```

`in_library` follows the Library page: an artist with something of their own on disk, a watch, or a wanted release. `watching` matches the watchlist by the provider id given, the provider ids the library artist carries, or the watched name; `watch_id` is the id to pass to `POST /api/watchlist/remove`. `400 BAD_REQUEST` when `artists` is missing or empty.

---

### Library — Stats

#### `GET /api/v1/library/stats`

Library statistics (counts and database info).

```json
{
  "data": {
    "artists": 1250,
    "albums": 4830,
    "tracks": 52100,
    "database_size_mb": 145.2,
    "last_update": "2026-03-04T09:00:00"
  }
}
```

---

### Library — Download Activity

#### `GET /api/v1/library/download-activity`

Per-album completed-download aggregates, used by the MetaSync node to build its download-based signals. One row per library album that has at least one completed download, keyed by the album's MusicBrainz release ID (an opaque text identifier). Only IDs, counts, and timestamps are returned — no titles or file paths. Albums without a MusicBrainz release ID do not appear.

**Parameters:**
- `since` (optional): ISO-8601 timestamp. Each row's `completed_since` counts only downloads completed at or after this instant.
- `until` (optional): ISO-8601 timestamp. `completed_since` counts only downloads completed before this instant, so `since` + `until` count one closed window. Without either, `completed_since` equals `completed_downloads`.

```json
{
  "data": {
    "albums": [
      {
        "musicbrainz_release_id": "b1392450-e666-3926-a536-22c65f834433",
        "completed_downloads": 12,
        "completed_since": 3,
        "first_downloaded_at": "2026-08-02 14:03:11",
        "last_downloaded_at": "2026-10-21 09:30:00"
      }
    ]
  }
}
```

#### `GET /api/v1/library/listening-activity`

Per-album listening aggregates for one time window, used by the MetaSync node for its opt-in listening signal. One row per library album played in `[since, until)`, keyed by the album's MusicBrainz release ID: how many plays, how many distinct tracks, and on how many distinct (UTC) days. Only IDs and counts are returned — no titles, no individual play times, no profile or media-server details. Albums without a MusicBrainz release ID, and plays that matched no library track, do not appear.

Only the **shared** listening history is read — the plays the admin's own stats show. A profile with its own ListenBrainz, Last.fm, or media-server account keeps its own history, and that history is never included here.

**Parameters:**
- `since` (required): ISO-8601 timestamp, window start (inclusive).
- `until` (required): ISO-8601 timestamp, window end (exclusive). At most 31 days after `since`.

```json
{
  "data": {
    "albums": [
      {
        "musicbrainz_release_id": "b1392450-e666-3926-a536-22c65f834433",
        "plays": 14,
        "distinct_tracks": 9,
        "distinct_days": 3
      }
    ]
  }
}
```

#### `GET /api/v1/library/listening-track-activity`

The same for songs: one row per MusicBrainz recording ID played in `[since, until)`, with the number of plays and of distinct (UTC) days. A play counts by its own recording ID (ListenBrainz and Last.fm send one, SoulSync looks up the missing ones on MusicBrainz in the background), otherwise by the ID of the library song it belongs to. A song you don't own counts too when its play has its own ID. Only IDs and counts are returned.

The lookups only run while SoulSync is connected to MetaSync, or once something has asked this endpoint. Only the **shared** listening history is read, as above.

**Parameters:** `since` and `until`, both required, as above.

```json
{
  "data": {
    "tracks": [
      {
        "musicbrainz_recording_id": "8f3471b5-7e6a-48da-86a9-c1c07a0f47ae",
        "plays": 6,
        "distinct_days": 3
      }
    ]
  }
}
```

---

### Search

Search external music sources (Spotify, iTunes, Hydrabase). These endpoints search **external services**, not your local library (use `/library/tracks` or `/library/lookup` for that).

#### `POST /api/v1/links/resolve` (and web/app `POST /api/links/resolve`, `POST /api/links/action`)

Resolve any pasted music link (Spotify, Apple Music, Tidal, Qobuz, Deezer, YouTube / YouTube Music, SoundCloud, Bandcamp, MusicBrainz, Discogs, `song.link` / `album.link` / `odesli.co`, `spotify:` URIs, or bare MusicBrainz UUIDs) across tracks, albums, artists, and playlists.

```json
{
  "url": "https://tidal.com/browse/track/12345678"
}
```

Returns `{kind, source, input_service, resolved_via, catalog_chain, title, artist, album, image_url, duration_ms, release_date, total_tracks, isrc, mbid, tracks, library: {in_library, playable, track_id, album_id, artist_id, owned_tracks, total_tracks}, actions: {play_now, open_album, open_artist, wishlist, download_now, import_playlist}}`. When the link's own catalog is unconfigured or misses a track, SoulSync falls back across configured catalogs (Deezer, iTunes, MusicBrainz) and reports the path in `resolved_via` and `catalog_chain`. `POST /api/links/action` (`{action: "wishlist"|"download", item}`) queues a resolved track or album bundle from the player, share target, or TV app.

#### `POST /api/v1/search/tracks`

```json
{
  "query": "Daft Punk Around the World",
  "source": "auto",
  "limit": 20
}
```

| Field | Type | Default | Description |
|-------|------|---------|-------------|
| `query` | string | *required* | Search query |
| `source` | string | `auto` | `auto` (Hydrabase > Spotify > iTunes), `spotify`, or `itunes` |
| `limit` | int | 20 | Max results (max 50) |

**Response:**

```json
{
  "data": {
    "tracks": [
      {
        "id": "2cGxRwrMyEAp8dEbuZaVv6",
        "name": "Around the World",
        "artists": ["Daft Punk"],
        "album": "Homework",
        "duration_ms": 428000,
        "popularity": 78,
        "preview_url": "https://...",
        "image_url": "https://i.scdn.co/image/...",
        "release_date": "1997-01-17"
      }
    ],
    "source": "spotify"
  }
}
```

#### `POST /api/v1/search/albums`

```json
{
  "query": "Discovery",
  "limit": 10
}
```

**Response:**

```json
{
  "data": {
    "albums": [
      {
        "id": "2noRn2Aes5aoNVsU6iWThc",
        "name": "Discovery",
        "artists": ["Daft Punk"],
        "release_date": "2001-03-12",
        "total_tracks": 14,
        "album_type": "album",
        "image_url": "https://..."
      }
    ],
    "source": "spotify"
  }
}
```

#### `POST /api/v1/search/artists`

```json
{
  "query": "Daft Punk",
  "limit": 10
}
```

**Response:**

```json
{
  "data": {
    "artists": [
      {
        "id": "4tZwfgrHOc3mvqYlEYSvnL",
        "name": "Daft Punk",
        "popularity": 82,
        "genres": ["electro", "french house"],
        "followers": 21000000,
        "image_url": "https://..."
      }
    ],
    "source": "spotify"
  }
}
```

#### `POST /api/v1/search/files`

Ask one download source which files there are, like Interactive Search in the web UI. Admin keys only.

Body `{track_id? | album_id? | wishlist_track_id? | download_id?, query?, source?, limit?}`. For a library song or album, a wishlist song (its `track_id`) or a failed download it asks what an automatic download would ask, and each hit says whether that would take it: `fits`, else `why_not`. `query` alone just searches, together with one of the ids it replaces the words, and a pasted link of the song works too. One source per call, the first one unless `source` says which; `other_sources` names the rest. `limit` is 20 unless said, at most 50. A search can take a minute.

Returns `{searched, other_sources, target, queries, results: [{result_id, source, kind, title, artist, album, from, file, quality, bitrate, sample_rate, bit_depth, size, seconds, seeders, fits, why_not}], total, that_fit}`, what fits first.

#### `POST /api/v1/search/files/download`

Download exactly one of those hits, for what was searched. Body `{result_id, confirmed?, skip_checks?}`. A hit the automatic search would not take answers `needs_confirmation` with `because` until `confirmed` is true, and so does leaving out a check (`skip_checks`: `quality`, `acoustid`). Clips, files of the wrong length and files you blacklisted are refused. A `result_id` works for six hours and only for the profile that searched.

---

### Downloads

#### `GET /api/v1/downloads`

List active and recent download tasks.

```json
{
  "data": {
    "downloads": [
      {
        "id": "task_abc123",
        "status": "downloading",
        "track_name": "Paranoid Android",
        "artist_name": "Radiohead",
        "album_name": "OK Computer",
        "username": "soulseek_user_42",
        "filename": "02 - Paranoid Android.flac",
        "progress": 67,
        "size": 45000000,
        "error": null,
        "batch_id": "batch_xyz",
        "track_index": 2,
        "retry_count": 0,
        "metadata_enhanced": false,
        "status_change_time": 1709550000.123
      }
    ]
  }
}
```

**Download fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | string | Unique task identifier |
| `status` | string | `pending`, `searching`, `downloading`, `completed`, `failed` |
| `track_name` | string? | Track being downloaded |
| `artist_name` | string? | Artist name |
| `album_name` | string? | Album name |
| `username` | string? | Soulseek peer username |
| `filename` | string? | Remote filename |
| `progress` | int | Download progress percentage (0-100) |
| `size` | int? | File size in bytes |
| `error` | string? | Error message if failed |
| `batch_id` | string? | Batch download group ID |
| `track_index` | int? | Track position in batch |
| `retry_count` | int | Number of retry attempts |
| `metadata_enhanced` | bool | Whether metadata was enhanced post-download |
| `status_change_time` | float? | Unix timestamp of last status change |

#### `GET /api/v1/downloads/history`

What was downloaded and imported, newest first, in pages: `event_type`, `title`, `artist_name`, `album_name`, `quality`, `download_source`, what the source called it, `acoustid_result`, `verification_status`, `file_path`, `created_at`. Empty fields are left out. `?type` is `download`, `import` or `podcast`.

#### `POST /api/v1/downloads/<download_id>/cancel`

Cancel a specific download.

```json
{
  "username": "soulseek_username"
}
```

#### `POST /api/v1/downloads/cancel-all`

Cancel all active downloads and clear completed ones.

---

### Wishlist

Tracks that failed to download, queued for retry. Profile-scoped via `X-Profile-Id`.

The web page's own session routes for a big wishlist (#2689, #2690):

- `GET /api/wishlist/tracks` takes, beside `category` and `limit`: `offset` (paging in the stored order; `total` counts every match, `offset` and `returned` say which page this is), `q` (track, artist or album name, any case), `failing=1` (stuck tracks only), `artist` (a track's lead or its album's artist), `view=compact` (only what the page draws: the ids, retry state, upgrade marks, and the name, artists, album name, album artist and first two covers; the stored provider objects made 50 tracks 15 MB) and `images=0` (no artist photo map: ask for it separately). Without them the answer is as before, except that the rows leave out the provider's market lists and the album's whole tracklist (an album add stores the full provider album on each of its tracks; #2649). `view=full` sends the rows as stored.
- `POST /api/wishlist/artist-images` `{names: [...]}` (up to 300): `{artist_images, artist_images_fallback}` for those artists only, resolved as the tracks route does. The page asks for the biggest orbs first, a chunk at a time, while the list is already up.

#### `GET /api/v1/wishlist`

List wishlist tracks with standardized format.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `category` | string | | `singles` or `albums` |
| `page` | int | 1 | Page number |
| `limit` | int | 50 | Items per page (max 200) |
| `fields` | string | | Comma-separated field list |

```json
{
  "data": {
    "tracks": [
      {
        "id": 15,
        "spotify_track_id": "6LgJvl0Xdtc73RJ1mN1a7Z",
        "track_name": "Paranoid Android",
        "artist_name": "Radiohead",
        "album_name": "OK Computer",
        "spotify_data": { "...full Spotify track object..." },
        "failure_reason": "No sources found",
        "retry_count": 3,
        "last_attempted": "2026-03-03T15:30:00",
        "date_added": "2026-03-01T10:00:00",
        "source_type": "playlist",
        "source_info": { "playlist_name": "My Playlist", "playlist_id": "..." },
        "profile_id": 1
      }
    ]
  },
  "pagination": { "..." }
}
```

**Wishlist track fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Internal database ID |
| `spotify_track_id` | string | Spotify track ID |
| `track_name` | string | Extracted track name |
| `artist_name` | string | Extracted artist name(s) |
| `album_name` | string? | Extracted album name |
| `spotify_data` | object | Full Spotify track metadata object |
| `failure_reason` | string? | Why the download failed |
| `retry_count` | int | Number of retry attempts |
| `last_attempted` | string? | ISO 8601 timestamp of last attempt |
| `date_added` | string? | ISO 8601 timestamp when added |
| `source_type` | string? | How it was added: `playlist`, `album`, `manual`, `api` |
| `source_info` | object? | Context about the source (playlist name, etc.) |
| `profile_id` | int? | Profile this track belongs to |

#### `POST /api/v1/wishlist`

Add a track to the wishlist.

```json
{
  "spotify_track_data": {
    "id": "6LgJvl0Xdtc73RJ1mN1a7Z",
    "name": "Paranoid Android",
    "artists": [{ "name": "Radiohead" }],
    "album": { "name": "OK Computer", "album_type": "album" }
  },
  "failure_reason": "No sources found",
  "source_type": "api"
}
```

#### `DELETE /api/v1/wishlist/<spotify_track_id>`

Remove a track from the wishlist by its Spotify track ID.

#### `POST /api/v1/wishlist/process`

Trigger wishlist download processing (retries all failed tracks). `409 CONFLICT` while a run is already in progress.

Send `{"track_ids": [...], "profile_id": n}` (or `X-Profile-Id`) to download just those tracks of that profile's wishlist now, grouped by album where they form one, the same as the app's "download these" run, instead of waiting for the timer's next cycle. An admin-scope key may name any profile; a read key is refused (#2429).

The session routes a request front end uses take a profile the same way for an admin session or admin-scope key: `POST /api/wishlist/download_missing` (`profile_id` in the body or `X-Profile-Id`) and `POST /api/enhanced-search/library-check`, whose `in_wishlist` then follows that profile's wishlist (#2430). A member always gets their own.

---

### Watchlist

Artists being monitored for new releases. Profile-scoped via `X-Profile-Id`.

#### `GET /api/v1/watchlist`

List all watched artists for the current profile.

```json
{
  "data": {
    "artists": [
      {
        "id": 5,
        "spotify_artist_id": "4tZwfgrHOc3mvqYlEYSvnL",
        "itunes_artist_id": "5468295",
        "artist_name": "Daft Punk",
        "image_url": "https://i.scdn.co/image/...",
        "date_added": "2026-01-15T10:00:00",
        "last_scan_timestamp": "2026-03-04T06:00:00",
        "created_at": "2026-01-15T10:00:00",
        "updated_at": "2026-03-04T06:00:00",
        "profile_id": 1,
        "include_albums": true,
        "include_eps": true,
        "include_singles": true,
        "include_live": false,
        "include_remixes": false,
        "include_acoustic": false,
        "include_compilations": false,
        "follow_defaults": true
      }
    ]
  }
}
```

**Watchlist artist fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Internal database ID |
| `spotify_artist_id` | string? | Spotify artist ID |
| `itunes_artist_id` | string? | iTunes artist ID |
| `artist_name` | string | Artist name |
| `image_url` | string? | Artist image URL |
| `date_added` | string? | ISO 8601 timestamp |
| `last_scan_timestamp` | string? | ISO 8601 timestamp of last scan |
| `created_at` | string? | ISO 8601 timestamp |
| `updated_at` | string? | ISO 8601 timestamp |
| `profile_id` | int? | Profile this entry belongs to |
| `include_albums` | bool | Monitor for new albums |
| `include_eps` | bool | Monitor for new EPs |
| `include_singles` | bool | Monitor for new singles |
| `include_live` | bool | Include live albums (concert recordings, unplugged sets) |
| `include_live_tracks` | bool | Include a live version on any other release, like a live bonus track. Follows `include_live` until it is set once |
| `include_remixes` | bool | Include remixes |
| `include_acoustic` | bool | Include acoustic versions |
| `include_compilations` | bool | Include compilations |
| `follow_defaults` | bool | The artist uses the watchlist defaults. The `include_*` fields then show the defaults, which are the rules a scan applies |
| `release_statuses` | string[]? | The MusicBrainz release statuses this artist lets through (`official`, `promotion`, `bootleg`, `pseudo-release`, `withdrawn`, `expunged`, `cancelled`). `null` = the library-wide list from the watchlist defaults |

#### `POST /api/v1/watchlist`

Add an artist to the watchlist.

```json
{
  "artist_id": "4tZwfgrHOc3mvqYlEYSvnL",
  "artist_name": "Daft Punk"
}
```

#### `PATCH /api/v1/watchlist/<artist_id>`

Update content type filters for a watched artist without having to remove and re-add them. Only the fields you include in the body will be updated.

```json
{
  "include_live": true,
  "include_remixes": true,
  "include_compilations": false
}
```

Accepts any combination of: `include_albums`, `include_eps`, `include_singles`, `include_live`, `include_live_tracks`, `include_remixes`, `include_acoustic`, `include_compilations`, `follow_defaults`, `release_statuses`.

`release_statuses` is a list of MusicBrainz statuses the artist lets through, or `null` to follow the library-wide list. A release group passes when any of its releases has one of them; a release from another source, or with no status, always passes. An empty list or an unknown status is a 400.

Send `"follow_defaults": true` to put an artist back on the watchlist defaults. Sending release rules for an artist that follows the defaults gives it its own rules, starting from the defaults it was getting, so the fields you leave out keep the values a scan was already using.

**Response:**

```json
{
  "data": {
    "message": "Watchlist filters updated.",
    "updated": {
      "include_live": true,
      "include_remixes": true,
      "include_compilations": false
    }
  }
}
```

#### `DELETE /api/v1/watchlist/<artist_id>`

Remove an artist from the watchlist. `artist_id` can be a Spotify or iTunes artist ID.

#### `POST /api/v1/watchlist/scan`

Trigger a watchlist scan for new releases. Returns `409 CONFLICT` if a scan is already running.

---

### Discovery

Browse discovery pool, similar artists, and recent releases. Profile-scoped via `X-Profile-Id`.

#### `GET /api/v1/discover/pool`

List discovery pool tracks with pagination and optional filters.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `new_releases_only` | string | `false` | Set to `true` to filter to new releases only |
| `source` | string | | `spotify` or `itunes` (omit for all) |
| `page` | int | 1 | Page number |
| `limit` | int | 100 | Items per page (max 500) |
| `fields` | string | | Comma-separated field list |

```json
{
  "data": {
    "tracks": [
      {
        "id": 1024,
        "spotify_track_id": "3n3Ppam7vgaVa1iaRUc9Lp",
        "spotify_album_id": "2noRn2Aes5aoNVsU6iWThc",
        "spotify_artist_id": "4tZwfgrHOc3mvqYlEYSvnL",
        "itunes_track_id": null,
        "itunes_album_id": null,
        "itunes_artist_id": null,
        "source": "spotify",
        "track_name": "Something About Us",
        "artist_name": "Daft Punk",
        "album_name": "Discovery",
        "album_cover_url": "https://i.scdn.co/image/...",
        "duration_ms": 232000,
        "popularity": 76,
        "release_date": "2001-03-12",
        "is_new_release": false,
        "artist_genres": ["electro", "french house"],
        "added_date": "2026-03-01T12:00:00"
      }
    ]
  },
  "pagination": { "page": 1, "limit": 100, "total": 450, "..." }
}
```

#### `GET /api/v1/discover/similar-artists`

List top similar artists discovered from watchlist analysis.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `limit` | int | 50 | Max artists (max 200) |
| `fields` | string | | Comma-separated field list |

```json
{
  "data": {
    "artists": [
      {
        "id": 88,
        "source_artist_id": "4tZwfgrHOc3mvqYlEYSvnL",
        "similar_artist_spotify_id": "12Chz98pHFMPJEknJQMWvI",
        "similar_artist_itunes_id": null,
        "similar_artist_name": "Justice",
        "similarity_rank": 1,
        "occurrence_count": 5,
        "last_updated": "2026-03-01T12:00:00",
        "last_featured": "2026-03-03T08:00:00"
      }
    ]
  }
}
```

#### `GET /api/v1/discover/recent-releases`

List recent releases from watched artists.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `limit` | int | 50 | Max releases (max 200) |
| `fields` | string | | Comma-separated field list |

```json
{
  "data": {
    "releases": [
      {
        "id": 12,
        "watchlist_artist_id": 5,
        "album_spotify_id": "2noRn2Aes5aoNVsU6iWThc",
        "album_itunes_id": null,
        "source": "spotify",
        "album_name": "Random Access Memories (10th Anniversary Edition)",
        "release_date": "2023-05-12",
        "album_cover_url": "https://...",
        "track_count": 22,
        "added_date": "2026-03-01T06:00:00"
      }
    ]
  }
}
```

#### `GET /api/v1/discover/pool/metadata`

Get discovery pool metadata (when it was last populated, track count).

```json
{
  "data": {
    "last_populated": "2026-03-04T06:00:00",
    "track_count": 450,
    "updated_at": "2026-03-04T06:00:00"
  }
}
```

#### `GET /api/v1/discover/bubbles`

List all bubble snapshots for the current profile. Returns snapshots for three types: `artist_bubbles`, `search_bubbles`, `discover_downloads`. Each snapshot is `null` if it hasn't been created yet.

```json
{
  "data": {
    "snapshots": {
      "artist_bubbles": {
        "data": {
          "bubbles": [
            { "name": "Radiohead", "value": 45, "genre": "alternative rock" },
            { "name": "Daft Punk", "value": 32, "genre": "electronic" },
            { "name": "Portishead", "value": 18, "genre": "trip hop" }
          ],
          "total_artists": 3,
          "generated_at": "2026-03-04T06:00:00"
        },
        "timestamp": "2026-03-04T06:00:00"
      },
      "search_bubbles": {
        "data": {
          "bubbles": [
            { "query": "ambient electronic", "count": 12 },
            { "query": "shoegaze", "count": 8 }
          ],
          "generated_at": "2026-03-03T14:00:00"
        },
        "timestamp": "2026-03-03T14:00:00"
      },
      "discover_downloads": null
    }
  }
}
```

#### `GET /api/v1/discover/bubbles/<snapshot_type>`

Get a specific bubble snapshot by type.

| Param | Type | Description |
|-------|------|-------------|
| `snapshot_type` | path | `artist_bubbles`, `search_bubbles`, or `discover_downloads` |

```json
{
  "data": {
    "snapshot": {
      "data": {
        "bubbles": [
          { "name": "Radiohead", "value": 45, "genre": "alternative rock" },
          { "name": "Daft Punk", "value": 32, "genre": "electronic" },
          { "name": "Portishead", "value": 18, "genre": "trip hop" }
        ],
        "total_artists": 3,
        "generated_at": "2026-03-04T06:00:00"
      },
      "timestamp": "2026-03-04T06:00:00"
    }
  }
}
```

**Bubble snapshot fields:**

| Field | Type | Description |
|-------|------|-------------|
| `data` | object | Parsed snapshot data (structure varies by type — contains bubble arrays and metadata) |
| `timestamp` | string | ISO 8601 timestamp when the snapshot was created/updated |

> **Snapshot types:** `artist_bubbles` — artist listening weight visualization data. `search_bubbles` — search frequency visualization data. `discover_downloads` — discovery download activity visualization data. Returns `404` if the requested snapshot type doesn't exist for this profile.

---

### Playlists

#### `GET /api/v1/playlists`

List user playlists from Spotify or Tidal.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `source` | string | `spotify` | `spotify` or `tidal` |

```json
{
  "data": {
    "playlists": [
      {
        "id": "37i9dQZF1DXcBWIGoYBM5M",
        "name": "Today's Top Hits",
        "owner": "spotify",
        "track_count": 50,
        "image_url": "https://..."
      }
    ],
    "source": "spotify"
  }
}
```

#### `GET /api/v1/playlists/<playlist_id>`

Get playlist details with full track list.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `source` | string | `spotify` | Currently only `spotify` supported for detail view |

```json
{
  "data": {
    "playlist": {
      "id": "37i9dQZF1DXcBWIGoYBM5M",
      "name": "Today's Top Hits",
      "owner": "Spotify",
      "total_tracks": 50,
      "tracks": [
        {
          "id": "2cGxRwrMyEAp8dEbuZaVv6",
          "name": "Around the World",
          "artists": ["Daft Punk"],
          "album": "Homework",
          "duration_ms": 428000,
          "image_url": "https://..."
        }
      ]
    },
    "source": "spotify"
  }
}
```

#### `POST /api/v1/playlists/<playlist_id>/sync`

Trigger playlist sync/download.

```json
{
  "playlist_name": "My Playlist",
  "tracks": [
    {
      "id": "2cGxRwrMyEAp8dEbuZaVv6",
      "name": "Around the World",
      "artists": [{ "name": "Daft Punk" }]
    }
  ]
}
```

---

### Profiles

Manage user profiles. Profiles scope watchlist, wishlist, and discovery data.

#### `GET /api/v1/profiles`

List all profiles.

```json
{
  "data": {
    "profiles": [
      {
        "id": 1,
        "name": "Admin",
        "avatar_color": "#6366f1",
        "avatar_url": null,
        "is_admin": true,
        "has_pin": false,
        "created_at": "2026-01-15T10:00:00",
        "updated_at": "2026-02-20T14:30:00"
      },
      {
        "id": 2,
        "name": "Family",
        "avatar_color": "#10b981",
        "avatar_url": "https://example.com/avatar.jpg",
        "is_admin": false,
        "has_pin": true,
        "created_at": "2026-02-01T15:00:00",
        "updated_at": "2026-03-01T09:45:00"
      }
    ]
  }
}
```

#### `GET /api/v1/profiles/<profile_id>`

Get a single profile by ID.

```json
{
  "data": {
    "profile": {
      "id": 2,
      "name": "Family",
      "avatar_color": "#10b981",
      "avatar_url": "https://example.com/avatar.jpg",
      "is_admin": false,
      "has_pin": true,
      "created_at": "2026-02-01T15:00:00",
      "updated_at": "2026-03-01T09:45:00"
    }
  }
}
```

**Profile fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Profile ID (auto-increment) |
| `name` | string | Display name (unique) |
| `avatar_color` | string | Hex color for the default avatar circle (default `#6366f1`) |
| `avatar_url` | string? | Custom avatar image URL |
| `is_admin` | bool | Whether this profile has admin privileges |
| `has_pin` | bool | Whether a PIN is set (the PIN hash itself is never exposed) |
| `created_at` | string | ISO 8601 timestamp when profile was created |
| `updated_at` | string | ISO 8601 timestamp of last profile update |

> **Note:** The `pin_hash` column exists in the database but is never returned by the API. Only the computed `has_pin` boolean is exposed.

#### `POST /api/v1/profiles`

Create a new profile.

**Request body:**

```json
{
  "name": "Family",
  "avatar_color": "#10b981",
  "avatar_url": "https://example.com/avatar.jpg",
  "is_admin": false,
  "pin": "1234"
}
```

All fields except `name` are optional. The `pin` field accepts a raw PIN string — it is hashed with PBKDF2-SHA256 before storage.

**Response (201 Created):**

```json
{
  "data": {
    "profile": {
      "id": 3,
      "name": "Family",
      "avatar_color": "#10b981",
      "avatar_url": "https://example.com/avatar.jpg",
      "is_admin": false,
      "has_pin": true,
      "created_at": "2026-03-04T12:00:00",
      "updated_at": "2026-03-04T12:00:00"
    }
  }
}
```

Returns `409 CONFLICT` if the profile name already exists.

#### `PUT /api/v1/profiles/<profile_id>`

Update a profile. Only include the fields you want to change.

**Request body:**

```json
{
  "name": "New Name",
  "avatar_color": "#ef4444",
  "pin": "5678"
}
```

Set `"pin": ""` or `"pin": null` to remove a PIN.

**Response:**

```json
{
  "data": {
    "profile": {
      "id": 2,
      "name": "New Name",
      "avatar_color": "#ef4444",
      "avatar_url": "https://example.com/avatar.jpg",
      "is_admin": false,
      "has_pin": true,
      "created_at": "2026-02-01T15:00:00",
      "updated_at": "2026-03-04T12:05:00"
    }
  }
}
```

#### `DELETE /api/v1/profiles/<profile_id>`

Delete a profile and all its per-profile data (watchlist, wishlist, discovery pool, bubble snapshots). Cannot delete profile 1 (admin) — returns `403 FORBIDDEN`.

**Response:**

```json
{
  "data": {
    "message": "Profile 3 deleted."
  }
}
```

#### Own library on Navidrome: `GET /api/profiles/me/navidrome-libraries`

Session route (#2031). For the signed-in profile: `own_library` (the admin gave it a library of its own), `supported` (the active server can: Plex, Jellyfin, or Navidrome 0.58+), `message` (why not, or what is missing, e.g. no Navidrome login yet), `selected` (the picked library id) and `folders`: the Navidrome libraries the profile's own login sees (`getMusicFolders` as that user), each `{id, name, shared}`. `folders` is empty unless the profile has an own library on a supported server.

The pick is saved with `POST /api/profiles/me/server-library` and `{"server_type": "navidrome", "library_id": "2"}`. The id must be one the profile's own login sees and not the shared library's folder; otherwise `400`. For Jellyfin, `{"server_type": "jellyfin", "user_id": "..."}` must name a user the Jellyfin server lists (`400` otherwise, `503` when it can't be checked) that no other profile already is (`409`). `POST /api/profiles/me/plex-home-user` likewise answers `409` for a Plex home user another profile is linked to.

`GET /api/profiles` also returns `own_library_unsupported_reason` (null when own libraries work on the active server). Turning a profile to `library_mode: "own"` on Navidrome needs Navidrome 0.58+ and the shared library's music folder picked in Settings.

#### Who sees your listening: `GET` / `POST /api/profiles/me/listening-privacy`

Session route, the signed-in profile's own (an admin can't answer for anyone else). `GET` returns `share_listening` (blends may use your plays), `asked` (you've answered the one-time ask), `ask` (Discover should ask now: not answered yet and someone else is on the server), `share_plays` (Show what I play), `private_session` and `private_until` (UTC, when it turns itself off), and `own_pile`.

`POST` takes any of `{"share_listening": true|false}` (also counts as answered), `{"asked": true}` ("not now": stops the asking, changes nothing else), `{"share_plays": true|false}` (everyone here gets what you play as playlists in their player) and `{"private_session": true|false}` (on for 6 hours). It answers with the same object.

All of them are off for every profile until that profile turns them on. A blend only exists when both sides' listening is shared, and the shared history (owner 1) only counts as shared when every profile playing into it has `share_listening` on. During a private session `POST /api/library/log-play` answers `{"success": true, "skipped": true, "private": true}` and records nothing, so there is no play to scrobble.

#### Plays from a playlist: `context` on `POST /api/library/log-play` and `/api/library/now-playing`

Both take an optional `"context": {"type": "playlist", "id": <playlist id>}` (or `{"playlist_id": <id>}`): the playlist the song was started from. When that playlist has **Don't count plays from this playlist** on (`private_plays`, set with `PATCH /api/mirrored-playlists/<id>/preferences` and `{"private_plays": true}`), the play is kept out like a private session: log-play answers `{"success": true, "skipped": true, "private": true}` and records nothing, and now-playing queues nothing. Only a playlist the profile owns or is a member of counts; any other id is ignored. Works on user and mirrored playlists. The web player and the /player page send it for every song played from a playlist. Music apps (Subsonic `scrobble`) and the phone and TV app's progress reports carry no playlist, so their plays always count.

`POST /api/library/now-playing` answers `{success, queued, follow}`. With `follow` true (the profile has Discord status on) a player that doesn't send presence beats also posts when it pauses, goes on or jumps: `{going_on: true, playing, position_ms, track, duration_ms, context}`. Those never reach the scrobble accounts.

#### Shared playlists: `/api/user-playlists/<id>/members`

One of My Playlists can be shared with other profiles on the server. Roles: `owner` (the profile that made it: everything), `editor` (add, remove and reorder songs) and `viewer` (play it, copy it). Mirrored playlists, Liked Songs and request lists can't be shared (`400`).

- `GET /api/user-playlists/<id>/members`: anyone on it. Returns `me`, `role` (yours), `refusal` (why it can't be shared, or null), `private_plays`, `owner` and `members` (each `{id, name, avatar_color, avatar_url, role, joined_at}`) and `activity` (the latest few changes, each with `text` like "Sam added 3 songs", `actor`, `action`, `count`, `at`). The owner also gets `candidates` (profiles with music not on it yet) and `lists_profiles`: `false` when login is required and you're not an admin, where the profile list is private and people are added by name.
- `POST /api/user-playlists/<id>/members` with `{"profile_id": 5, "role": "editor"}` (or `{"name": "sam", ...}` where the list is private): owner only. Answers with the same object as `GET`.
- `PATCH /api/user-playlists/<id>/members/<profile_id>` with `{"role": "viewer"}`: owner only.
- `DELETE /api/user-playlists/<id>/members/<profile_id>`: the owner takes someone off; your own id leaves (`{"success": true, "left": true}`). The owner can't leave.

Every by-id user playlist route checks the role: tracks (`POST /tracks`, `POST /tracks/remove`, `DELETE /tracks/<pos>`, `PUT /order`) need editor, `PATCH` (description) and the cover routes need the owner, `POST /duplicate` works for anyone on it and the copy is yours. A profile not on the playlist gets `404`, a member without the role `403`. `GET /api/mirrored-playlists/<id>` opens for members with `my_role` and a `sharing` block, and every track carries `added_by_profile_id`. `GET /api/mirrored-playlists?include_shared=1` adds the playlists shared with you (with `my_role`, `owner_profile` and `my_profile_id`), and your own user playlists carry `member_count`. `GET /api/user-playlists` (the add-to-playlist picker) lists the shared ones you can edit with `shared` and `owner_name`. `/api/player/playlists` lists shared playlists among `yours` with `role` and `shared_by`. Rename, settings, sync, identify and delete stay on the owner's mirrored routes. When the owner's profile is deleted the playlist goes to the editor who joined first; with no editor it goes with the owner.

#### Curated mirrors (#2506)

`PATCH /api/mirrored-playlists/<id>/preferences` with `{"kept_apart": true}` keeps what the playlist downloads out of the library until a song is liked or added; `false` brings all of it in and answers with `coming_in`, how many. It's refused with a `400` for a request list, for Liked Songs and together with `organize_by_playlist`. `GET /api/mirrored-playlists/<id>/apart` answers `{on, refused, songs, bytes}`. A mix becomes such a playlist with `POST /api/discover/recipes/<id>/playlist` `{"kept_apart": true}`.

`PATCH /api/mirrored-playlists/<id>/preferences` with `{"curated": true}` makes a mirror yours to arrange, and `{"keep_removed": true}` keeps the songs its source drops (a playlist of your own answers `400`: it always is yours). A curated mirror's songs are edited with the user playlist track routes: `POST /api/user-playlists/<id>/tracks` (with an optional `"at": <1-based position>` to put them in there; a track with only `track_name` and `artist_name` is a placeholder, matched when it turns up), `DELETE /api/user-playlists/<id>/tracks/<pos>` and `PUT /api/user-playlists/<id>/order`. Every track carries `origin`: `null` (from the source), `"manual"` (you put it in) or `"kept"` (the source dropped it, kept by `keep_removed`). A refresh keeps your rows and your order and brings in what the source adds after the song before it in the source; a source song you removed stays out. After every sync, in any mode, the server playlist is put in this order in place (a curated mirror's `replace` runs as a reconcile, so the playlist keeps its id); with `append`, a track added only on the server stays right after the track it followed there. Turning `curated` off forgets the removed songs. `GET /api/mirrored-playlists[/<id>]` says `curated` and `keep_removed`.

#### What a profile shows: `GET` / `POST /api/profiles/me/features`

Session routes (the signed-in browser, not an API key) behind **Customize** in the sidebar. Each profile hides the parts of SoulSync it doesn't use. This is a preference, not access: hidden pages still open from a link and their background jobs keep running. Page access stays with `allowed_pages`.

`GET` returns `chosen` (false until this profile saves anything, which is when the sidebar offers the picker once), the list of features that can be hidden (`features`, each with `id`, `label`, `desc`, `group` and the page ids it owns), the `groups`, the `presets`, what is `off` for this profile, which `preset` that matches (`full`, `simple` or `custom`) and the resulting `hidden_pages`.

`POST` takes one of:

| Body | Effect |
|------|--------|
| `{"off": ["podcasts", "video"]}` | exactly these off, unknown ids dropped |
| `{"preset": "simple"}` | `simple` (music, Discover, playlist sync and import) or `full` (everything) |
| `{"purposes": ["music", "podcasts"]}` | what first-run setup asks; hides podcasts, audiobooks or video when they weren't picked |

and answers with the same shape as `GET`. Admins also get `background`: for `music`, `podcasts`, `audiobooks`, `video` and `games`, whether their jobs are `paused`, whether `everyone_hid` them, whether the side is `off` for the whole server, and how many `others` still use it.

`POST /api/profiles/me/features/background` (admin only) takes `{"side": "podcasts", "on": false}`: the side is off for the whole server, whoever still uses it, and `"on": true` brings it back with everyone's own choices as they were. One side always stays on: turning off the last one answers `409` with `"last": true`. The older `{"feature": "podcasts", "paused": true}` only takes hold once nobody uses it. Paused and hidden by every profile (a profile that can't open the page counts as hidden), the side is off for the whole server (#2783): none of its workers, monitors, watchers or automations run, and they aren't started at boot. Once off, only `{"on": true}` (or `{"paused": false}`) here turns it back on (within seconds, no restart); a profile showing it again in its own picker changes nothing. `{"music_only": true}` turns all four off at once, whoever still uses them (#2973), and `{"music_only": false}` puts back what was on before. Admins get `music_only` in the `GET` and in this answer: `on`, `fixed` (`SOULSYNC_MUSIC_ONLY=1` is set on the server; turning anything on then answers `409`) and `others`, how many other profiles still use a side that would go. `sides_off` in the `GET` lists the sides off for everyone, their pages are in `hidden_pages`. `audio_menu` is `false` when music is off for the server and this profile has no podcasts or audiobooks either, so there is no audio menu to show. While free up space or a restore runs, unpausing answers `409` busy. While a side is off, its routes (`/api/video`, `/seerr/api`, `/api/games`, `/api/audiobooks`, `/api/podcasts`) still answer reads; anything else gets `409` with `{"success": false, "side_off": "video", "error": "..."}`. Music has no address of its own, so with music off that goes for every route that asks only for a `music.*` permission, and for the music scans and jobs. What the other sides use still works: sign-in, profiles, settings, downloads, the player, and stopping or cancelling anything. Feature ids: `discover`, `playlists`, `explorer`, `import`, `stats`, `music_videos`, `sample_studio`, `podcasts`, `audiobooks`, `video`, `video_discover`, `video_calendar`, `chat`, `automations`, `tools`. Search, library, watchlist, wishlist, downloads and settings can't be hidden, on either side.

#### Which sides run: `GET /api/sides`

`{"success": true, "sides": {"music": {"label": "Music", "on": true}, "video": {"label": "Movies & TV", "on": false}, "audiobooks": {...}, "podcasts": {...}, "games": {...}}}`. At least one side is always on. Admins also get each side's `workers` (`name`, `running`), to see that nothing of an off side runs.

#### Free up space: `GET` / `POST /api/sides/<side>/space` (admin only)

Not for `music` (`404`): its database holds the profiles and settings of the whole server.

`GET` lists what a side takes up: `items` (`id`, `label`, `detail`, `bytes`, `kind` `cache` or `database`, and `default`, never true for a database), `total_bytes`, `note`, and whether the side is `off`. `POST {"items": ["chapter_pictures", "database"]}` removes them, only while the side is off (`409` otherwise). A database is backed up first (verified, in the backup folder) and stays if the backup fails. Answers `freed_bytes`, `removed`, `backups` (file names) and `errors`. Media files are never touched. Each such backup is pinned (a `<backup>.keep.json` beside it): rotation never removes it, and the video backups list (`GET /api/video/backups`) marks it `pinned` with a `label` like `before Free up space, Dec 15 2026`.

`GET /api/sides/<side>/backups` (admin) lists the kept backups of the games or audiobooks database (`name`, `label`, `size_bytes`, `created_at`). `POST /api/sides/<side>/backups/restore {"name": "..."}` swaps one in right away, only while the side is off (`409` otherwise); the current file is set aside as `<db>.pre-restore_<stamp>`, never deleted.

While a side is off its api answers from a stand-in and its code isn't loaded: a few shared reads (the video downloads list, job statuses, issue and request counts, wishlist and watchlist counts, automation blocks) give the usual shape, empty, with `side_off`; other reads get `404` and anything else `409`. The searches (`/api/video/search`, `/api/video/search/studios`, `/api/audiobooks/search`, `/api/podcasts/search`) answer no results. The public api's video routes (`/api/v1/video/...`) and the seerr api stay loaded, so while video is off they answer `404` for reads and `409` for work, and MCP stops listing the `video_*` tools. `GET /api/player/home-layout` leaves out an off side's rows (layout and catalog); a `PUT` while it's off keeps those rows as they were, so they come back in place. Items: video `chapter_pictures`, `preview_thumbnails` (only the ones in SoulSync's own folder), `database`; games `database` (with its box art); audiobooks `database`; podcasts none.

---

### Retag Queue

Browse and manage the retag queue — albums/tracks pending metadata corrections.
The queue is the Library Re-tag job's pending findings: a group is an album with
pending findings (`id` = the album's id), a track is one finding (`id` = the
finding's id), and deleting a group dismisses its findings.

#### `GET /api/v1/retag/groups`

List all retag groups with track counts. Groups are ordered by artist name (ascending) then creation date (descending).

```json
{
  "data": {
    "groups": [
      {
        "id": 1,
        "group_type": "album",
        "artist_name": "Radiohead",
        "album_name": "OK Computer",
        "image_url": "https://i.scdn.co/image/ab67616d0000b273c8b444df094c596ea9da41f6",
        "spotify_album_id": "6dVIqQ8qmQ5GBnJ9shOYGE",
        "itunes_album_id": "1097862703",
        "total_tracks": 12,
        "release_date": "1997-06-16",
        "created_at": "2026-03-04T10:00:00",
        "track_count": 12
      },
      {
        "id": 2,
        "group_type": "album",
        "artist_name": "Radiohead",
        "album_name": "In Rainbows",
        "image_url": "https://i.scdn.co/image/ab67616d0000b2737de1fcc2ebeab8b6e22a1b8a",
        "spotify_album_id": "7eyQXxuf2nGj9d2367Gi5f",
        "itunes_album_id": "1109731429",
        "total_tracks": 10,
        "release_date": "2007-10-10",
        "created_at": "2026-03-04T10:05:00",
        "track_count": 10
      }
    ]
  }
}
```

**Retag group fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Group ID (the album's id) |
| `group_type` | string | Type of retag group (currently always `album`) |
| `artist_name` | string | Artist name for this retag group |
| `album_name` | string | Album name for this retag group |
| `image_url` | string? | Album cover image URL |
| `spotify_album_id` | string? | Spotify album ID for metadata lookup |
| `itunes_album_id` | string? | iTunes/Apple Music album ID for metadata lookup |
| `total_tracks` | int | Expected total tracks for the album |
| `release_date` | string? | Album release date (YYYY-MM-DD) |
| `created_at` | string | ISO 8601 timestamp when group was created |
| `track_count` | int | Computed: number of tracks currently in this group |

#### `GET /api/v1/retag/groups/<group_id>`

Get a retag group with its full track list. Tracks are ordered by disc number then track number.

```json
{
  "data": {
    "group": {
      "id": 1,
      "group_type": "album",
      "artist_name": "Radiohead",
      "album_name": "OK Computer",
      "image_url": "https://i.scdn.co/image/ab67616d0000b273c8b444df094c596ea9da41f6",
      "spotify_album_id": "6dVIqQ8qmQ5GBnJ9shOYGE",
      "itunes_album_id": "1097862703",
      "total_tracks": 12,
      "release_date": "1997-06-16",
      "created_at": "2026-03-04T10:00:00",
      "track_count": 12
    },
    "tracks": [
      {
        "id": 1,
        "group_id": 1,
        "track_number": 1,
        "disc_number": 1,
        "title": "Airbag",
        "file_path": "/downloads/Radiohead/OK Computer/01 - Airbag.flac",
        "file_format": "flac",
        "spotify_track_id": "6LgJvl0Xdtc73RJ1mN1a7Z",
        "itunes_track_id": null,
        "created_at": "2026-03-04T10:00:00"
      },
      {
        "id": 2,
        "group_id": 1,
        "track_number": 2,
        "disc_number": 1,
        "title": "Paranoid Android",
        "file_path": "/downloads/Radiohead/OK Computer/02 - Paranoid Android.flac",
        "file_format": "flac",
        "spotify_track_id": "6LgJvl0Xdtc73RJ1mN1a7Z",
        "itunes_track_id": "1097863062",
        "created_at": "2026-03-04T10:00:00"
      },
      {
        "id": 3,
        "group_id": 1,
        "track_number": 3,
        "disc_number": 1,
        "title": "Subterranean Homesick Alien",
        "file_path": "/downloads/Radiohead/OK Computer/03 - Subterranean Homesick Alien.flac",
        "file_format": "flac",
        "spotify_track_id": "3sFhbVuZGMAsmFSIFGVPgS",
        "itunes_track_id": null,
        "created_at": "2026-03-04T10:00:00"
      }
    ]
  }
}
```

**Retag track fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Track ID (the Re-tag finding's id) |
| `group_id` | int | Parent retag group ID (foreign key) |
| `track_number` | int? | Track number on disc |
| `disc_number` | int | Disc number (default 1) |
| `title` | string | Track title |
| `file_path` | string | Full file path to the downloaded audio file |
| `file_format` | string? | Audio format (`flac`, `mp3`, `opus`, etc.) |
| `spotify_track_id` | string? | Spotify track ID for metadata lookup |
| `itunes_track_id` | string? | iTunes/Apple Music track ID for metadata lookup |
| `created_at` | string | When the Re-tag finding was raised |

#### `DELETE /api/v1/retag/groups/<group_id>`

Dismiss a retag group: every pending Re-tag finding of that album.

```json
{
  "data": {
    "message": "Retag group 1 deleted."
  }
}
```

#### `DELETE /api/v1/retag/groups`

Dismiss every pending Re-tag finding; the message counts the groups (albums) cleared.

```json
{
  "data": {
    "message": "Cleared 5 retag groups."
  }
}
```

#### `GET /api/v1/retag/stats`

Get retag queue statistics.

```json
{
  "data": {
    "groups": 5,
    "tracks": 47,
    "artists": 3
  }
}
```

| Field | Type | Description |
|-------|------|-------------|
| `groups` | int | Total number of retag groups in queue |
| `tracks` | int | Total number of tracks across all groups |
| `artists` | int | Number of distinct artists in the queue |

---


### Settings by their words

Every setting by the words it has on the settings page, for a script or an AI client. Admin keys only.

| Route | What it does |
|-------|--------------|
| `GET /api/v1/settings/areas` | The sections of the settings page and the other areas there are. `?q=verify downloads` finds settings by the words on the page, with how they stand and which choices they have |
| `GET /api/v1/settings/areas/<area>` | The settings of a section or area. An area with items (`automations`, `quality_profiles`, `maintenance_jobs`) lists them, `?item=` shows one |
| `PATCH /api/v1/settings/areas/<area>` | Change them. Body `{changes: {setting: value}, item?, confirmed?}`. Answers `changed` with before and after; what stayed as it was is in `as_before` |
| `POST /api/v1/settings/areas/<area>` | Add an item. Body `{values: {...}}` |
| `DELETE /api/v1/settings/areas/<area>` | Remove an item. Body `{item, confirmed?}` |

- A change goes through the route the page uses, so its checks and what follows a save are the same. A name that isn't there, a wrong type or a choice the page doesn't offer is refused with `400 SETTINGS_REFUSED` and what would work. One bad value and nothing is saved.
- An API key, a password or a sign-in only says `stored` or `not stored`, and one that is sent is refused.
- Sign-in settings, folders, media servers, permissions, a job or a fix that acts by itself, and removing an item change nothing without `confirmed: true`; the answer says what would change.
- An object or a list is replaced whole.

### Library maintenance and the metadata history

See what the maintenance jobs found, fix findings one by one or a few at a time, and see who changed what in the library, with the way back. For a script or an AI client that looks after a library.

Admin keys only, reading too: findings, the history and the logs name files on disk. No route fixes or dismisses "all". What is locked as reviewed stays as it is in a group fix and when changes are taken back.

| Route | What it does |
|-------|--------------|
| `GET /api/v1/maintenance/jobs` | Every maintenance job: on or off, last and next run, open findings |
| `GET /api/v1/maintenance/jobs/<job_id>` | One job with its help, settings, last ten runs and progress. `changes_without_asking` says what a run changes without filing findings first, as the job is set now |
| `POST /api/v1/maintenance/jobs/<job_id>/run` | Run it now. Body `{artist_id? | album_id? | track_id?, confirmed?}`: with an id on that artist, album or song only. A job that can't keep to one (`can_be_scoped` is false) is refused. A job that changes something by itself answers `needs_confirmation` with `would_change` until `confirmed` is true |
| `POST /api/v1/maintenance/check` | Look one artist, album or song over. Body `{artist_id | album_id | track_id, job_ids?}`. Runs every job that is switched on and can keep to it, or those in `job_ids`. A job that would change files, tags or the wishlist by itself is `left_out` with `why`, and `switched_off` names the jobs that could look too |
| `POST /api/v1/maintenance/jobs/<job_id>/stop` | Stop it, or take it out of the queue |
| `GET /api/v1/maintenance/inspect` | Everything about one artist, album or song: `?artist_id`, `?album_id` or `?track_id`. `values`, `said_by_source`, `set_by_hand`, `ids` (each with `origin`, `matched_at`, `last_try`, `also_on` when another one has the same id, `matched_id` when the match on record is another id's), `changes`, `id_changes`, `findings` (`open`, `past`), `events`, `tag_writes` and `files` with their `tags` as last read. The newest of each, `more_changes` and `files_total` say when there is more |
| `GET /api/v1/maintenance/runs` | The job runs, newest first. `?job_id`, `?page`, `?limit` (at most 100) |
| `GET /api/v1/maintenance/runs/<run_id>` | What one run did: its counts, `said` (its own last lines, kept for the newest 20 runs of a job), `raised` and `closed` findings, `changed` and `changed_ids` in the metadata history (`history_run_id`), and `server_log` |
| `GET /api/v1/maintenance/finding-groups` | The open findings counted by type, with what a fix of the type does. `?job_id`, `?severity` |
| `GET /api/v1/maintenance/findings` | Findings in pages. `?status` (`pending` unless said, or `all`), `?finding_type`, `?job_id`, `?severity`, `?search`, `?page`, `?limit` (at most 100). `?artist_id`, `?album_id` or `?track_id`: only what is about that one. `?raised_by_run` or `?closed_in_run`: what one run filed, or what of its job closed while it ran |
| `GET /api/v1/maintenance/findings/<id>` | One finding with all its details, what a fix does and which `fix_action` it takes. Once fixed, `fix_did` says what changed in the library and which files moved, and `details.applied` which tags |
| `POST /api/v1/maintenance/findings/fix` | Fix up to 20 findings. Body `{ids}`. Only types that write SoulSync's own data or tags; each of the others comes back `refused` with `why`. `history_run_id` is the run to look up or take back in the metadata history, null when nothing in there changed |
| `POST /api/v1/maintenance/findings/<id>/fix` | Fix one finding of any type. Body `{confirmed, fix_action?}`. Without `confirmed` nothing changes and the answer says what the fix would do |
| `POST /api/v1/maintenance/findings/<id>/undo` | Put the file tags a fix changed back and open the finding again |
| `POST /api/v1/maintenance/findings/dismiss`, `.../reopen` | Dismiss or reopen up to 100 findings. Body `{ids}` |
| `POST /api/v1/maintenance/delete-file` | Take one file of one song off the library, into the deleted files. Body `{track_id, file_id?, preview_token?, download_again?}`. Without `preview_token` nothing is deleted: the answer says which file it is and carries the token. A song with several files answers with the list until `file_id` says which. `download_again: false` stops SoulSync looking for the song again |
| `GET /api/v1/maintenance/deleted-files` | What was deleted and can be put back, newest first. `?search`, `?page`, `?limit` (at most 100) |
| `POST /api/v1/maintenance/deleted-files/restore` | Put up to 20 deleted files back. Body `{ids}`. Never over a file that is there now |
| `GET /api/v1/metadata-history` | Who changed which artist, album or track field, all of it in pages. Alone the runs, with `?run_id` or `?entity_type` (+ `?entity_id`) the changes, `?list=runs` or `changes` picks. `?fields=title,genres`, `?writer` (part of the name), `?source`, `?since` and `?until` (a date, an ISO time in UTC, or how long ago: `30m`, `24h`, `7d`). `?history=ids`: the provider ids that were set, replaced or taken off. `?page`, `?limit` (at most 200) |
| `POST /api/v1/metadata-history/revert` | Take changes back. Body `{run_id | change_ids | entity_type + entity_id, fields?, dry_run?}`. A dry run unless `dry_run` is false |
| `GET /api/v1/metadata-history/backups` | SoulSync's own database backups |
| `POST /api/v1/metadata-history/adopt-backup` | Read what changed since a backup into the history. Body `{filename}`. Changes no metadata |
| `GET /api/v1/metadata-history/tag-writes` | What was written into file tags, newest first |
| `GET /api/v1/metadata-history/tag-writes/<batch_id>` | Each tag of one write, before and after. `?page`, `?limit` |
| `POST /api/v1/metadata-history/tag-writes/<batch_id>/undo` | Put those tags back |
| `GET /api/v1/system/logs` | The server log, newest line first: `?level` (and above), `?logger` (part of its name), `?search`, `?job`, `?request`, `?since`, `?until`, `?lines` (at most 500). With `?source` (`acoustid`, `post_processing`, `source_reuse`) the end of that log, by `?level` and `?search`. Secrets are blanked |

### Filled tags (web UI routes)

With **Fill empty tags automatically** on (`metadata_enhancement.fill_empty_tags`: `off`, `fill` (the default while post-processing writes tags) or `update`), SoulSync writes what the library knows into the tags a file left blank. These routes back the Tools page's **Filled Tags** card. Reading needs `admin.tools`; the POST routes are admin only.

| Route | What it does |
|-------|--------------|
| `GET /api/repair/tag-fills?days=7&limit=20` | `{mode, days, files, fields, covers, runs: [{batch_id, source, at, files, fields, covers, undone}], undo}`: what was filled over `days`, and the latest runs. `undo` is the state of a run being undone |
| `GET /api/repair/tag-fills/files?run=<batch_id>` | Every file one run filled: `{id, file_id, path, mode, status, fields: [{key, label, before, after}], cover, filled_at, undone_at, undo}` |
| `POST /api/repair/tag-fills/<id>/undo` | Puts one file's filled tags back to blank (a tag changed since is kept and named in `kept`). Undone tags are never filled again |
| `POST /api/repair/tag-fills/undo-run` | `{"run": "<batch_id>"}`. Undoes a whole run in the background (`202`); progress shows in `undo` |
| `POST /api/repair/tag-fills/run` | Runs a fill pass on the repair worker's next idle moment (`202`); `400` when the setting is off |

A run's `source` is `queue` (filled on its own), `job` (the Library Re-tag job) or `edition` (an album's edition written into its files, below).

### Fix automatically (web UI routes)

Every fixable music finding type says what approving it does (`core/repair_fix_kinds.py`). `GET /api/repair/finding-types` sends it per type: `nature` (`data`, `tags`, `files`, `acquires`, `decision` or `destructive`), the flags `destructive`, `acquires`, `moves_files`, `writes_tags`, `needs_decision`, `safe` (data or tags only), `auto_fix` (it fixes itself), `auto_fix_default` and `auto_fix_switch` (a person may switch it). Video's catalog sends `safe` and `auto_fix` by the same rule, with no switch.

**Fix all safe** (`POST /api/repair/findings/bulk-fix-start` with `safe_only: true`) and the **Run Maintenance Job** automation's *apply fixes when the scan ends* both run the types with `auto_fix` on: data and tags unless switched off, downloads and file moves only when switched on, decisions and deletions never. Of those types it still leaves the open findings a person has to settle: a re-tag where no tag is blank, only different, and a guess (an artist photo found by name alone, a split release whose artist only most files name). `GET /api/repair/findings/groups` has them as `needs_you` per type, so a run takes `pending - needs_you`.

### Path Mismatch moves (#2829)

A Path Mismatch fix works the destination out again from today's settings right before it moves. A saved destination that no longer matches is stale: nothing moves, the finding resolves as `obsolete` and the next scan raises it again. A destination outside every library folder is refused (`needs_you: outside_library`). A file that would leave its library folder for another one (the music library, an own library, an extra library, the audiobook or Lidarr folder, or a Settings > Library music path) is held (`needs_you: cross_library`) unless the run sends `fix_action: "cross_library"`; a run that fixes by itself never moves one. Every move is recorded in `repair_file_moves`, one batch per bulk run.

- `POST /api/repair/path-mismatch/scope` `{job_id?, severity?, ids?}`: read only. `{total, same, cross, outside, unknown, groups: [{from, to, from_root, to_root, kind, count}]}` for the open findings, from their saved destinations.
- `GET /api/repair/path-moves`: `{batches: [{batch_id, kind, moves, undone, undo_failed, started, finished, roots}], job}`.
- `POST /api/repair/path-moves/<batch_id>/undo`: moves a batch back, newest first. A file that moved again, or whose old place is taken, stays. Poll `GET /api/repair/path-moves/status`.
- `GET /api/repair/path-moves/past`: read only. Files fixes from before the record moved out of a library folder, read from the fixed findings: `{moves, restorable, gone, occupied, no_root, groups}`.
- `POST /api/repair/path-moves/past/restore` `{from_roots?}`: moves the restorable ones back, each checked again, as one `restore` batch that can be undone.

| Route | What it does |
|-------|--------------|
| `POST /api/repair/auto-fix` | `{"finding_type": "quality_below_cutoff", "auto_fix": true}`. Switches one type's Fix automatically and answers `{success, type, auto_fix, types}` with the whole catalog. `400` for a decision or destructive type, a type with no fix, or an `auto_fix` that isn't a boolean. Stored as `repair.auto_fix_types`, only the types that differ from their default. `library_retag` (SoulSync's info into the files) and `file_tags_differ` (the files' tags into SoulSync, a decision a person may still switch on) go opposite ways: switching one on switches the other off, and the answer then carries `turned_off` (the other type) and `note` |

`library_retag` and `file_tags_differ` also carry `direction` (which way the fix goes, in words) and `auto_fix_opposite` in the catalog. A fix applied on one settles the other's open findings for the same files as `obsolete` (a track's re-tag settles its album's File Tags Differ finding; an album's Use File Tags settles its tracks' re-tag findings).

A `dead_file` finding's `details` carry `looked_at` (the absolute paths SoulSync tried) and, when the same song is on disk under another record, `live_twin: {kind, path, track_id, file_id}` (`kind` is `same_track`, a spare record of a file the track has, or `twin_track`, a second record of the song). Fixing it with `fix_action: "use_live_file"` points the record at the file a fallback finds, or folds the twin into the dead record's track (plays, ratings, playlists and ids kept; nothing on disk touched). It fails, changing nothing, when no other copy is on disk.

### Edition retag (web UI routes)

Writes an album's edition into its files' tags. Both routes are admin only.

| Route | What it does |
|-------|--------------|
| `POST /api/library/v2/albums/<id>/edition-retag/preview` | `{source, release_id}` for a version not pinned yet, `{}` for the album's pinned release. Writes nothing. Answers `{source, release_id, release_title, release_date, track_count, disc_count, release_token, files: [{file_id, track_id, name, title, matched_by, target: {title, track_number, disc_number}, changes: [{key, label, before, after}], token}], skipped: [{file_id, track_id, name, reason, why}], unmatched: [{track_id, title, files, reason}], unchanged, matched, owned, hand_tagged, tags_locked, notes}`. `matched_by` is `recording`, `isrc`, `position` (number and title together) or `title` (the only track with that name on each side); a file is never placed by number alone. An empty `after` means the tag comes out. `reason` is `read_only`, `outside_library`, `in_progress`, `recycled`, `hand_tagged`, `missing`, `unsupported`, `unreadable` or `changed`. `notes`: `musicbrainz_kept` (another source's edition while the album still links a MusicBrainz release: those tags stay), `hand_set_numbers`, `hand_set_year`. `400` with no pin, or when the tracklist can't be read |
| `POST /api/library/v2/albums/<id>/edition-retag` | `{release_token, tokens: [...], sync_to_server: true}` from the preview, after the album is pinned to that release. A background job of kind `retag` (`{job_id}`; `409` while another retag runs); poll `GET /api/library/v2/jobs/status?job_id=`. Only the files whose token still matches are written (a file changed since is skipped as `changed`), and a release that changed since writes nothing. The default edition takes the new positions, track count, disc count and date. `result`: `{written, fields, failed, errors, skipped, unmatched, track_ids, positions_moved, batch_id, server_sync}`. Undo the run with `POST /api/repair/tag-fills/undo-run {"run": batch_id}` |

### ListenBrainz

Browse cached ListenBrainz playlists and their tracks. Playlists are cached locally when SoulSync pulls recommendations from ListenBrainz.

#### `GET /api/v1/listenbrainz/playlists`

List cached ListenBrainz playlists with optional type filtering and pagination.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `type` | string | | Filter by playlist_type (e.g. `weekly-jams`, `weekly-exploration`) |
| `page` | int | 1 | Page number |
| `limit` | int | 50 | Items per page (max 200) |

```json
{
  "data": {
    "playlists": [
      {
        "id": 1,
        "playlist_mbid": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "title": "Weekly Jams for user123",
        "creator": "listenbrainz",
        "playlist_type": "weekly-jams",
        "track_count": 50,
        "annotation_data": {
          "algorithm": "collaborative-filtering",
          "source_patch": "weekly-jams"
        },
        "last_updated": "2026-03-03T06:00:00",
        "cached_date": "2026-03-03T06:05:00"
      },
      {
        "id": 2,
        "playlist_mbid": "f9e8d7c6-b5a4-3210-fedc-ba9876543210",
        "title": "Weekly Exploration for user123",
        "creator": "listenbrainz",
        "playlist_type": "weekly-exploration",
        "track_count": 50,
        "annotation_data": {
          "algorithm": "collaborative-filtering",
          "source_patch": "weekly-exploration"
        },
        "last_updated": "2026-03-03T06:00:00",
        "cached_date": "2026-03-03T06:08:00"
      }
    ]
  },
  "pagination": { "page": 1, "limit": 50, "total": 8, "total_pages": 1, "has_next": false, "has_prev": false }
}
```

**ListenBrainz playlist fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Internal database ID |
| `playlist_mbid` | string | MusicBrainz playlist MBID (unique) |
| `title` | string | Playlist title as given by ListenBrainz |
| `creator` | string? | Playlist creator (usually `listenbrainz`) |
| `playlist_type` | string | Type: `weekly-jams`, `weekly-exploration`, etc. |
| `track_count` | int | Number of tracks in the playlist |
| `annotation_data` | object? | Parsed JSON annotation metadata from ListenBrainz |
| `last_updated` | string | ISO 8601 timestamp of last update from ListenBrainz |
| `cached_date` | string | ISO 8601 timestamp when SoulSync cached this playlist |

#### `GET /api/v1/listenbrainz/playlists/<playlist_id>`

Get a ListenBrainz playlist with its full track list. `playlist_id` can be the internal database ID (integer) or the MusicBrainz playlist MBID (UUID string). Tracks are returned in playlist order (by position).

```json
{
  "data": {
    "playlist": {
      "id": 1,
      "playlist_mbid": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
      "title": "Weekly Jams for user123",
      "creator": "listenbrainz",
      "playlist_type": "weekly-jams",
      "track_count": 50,
      "annotation_data": {
        "algorithm": "collaborative-filtering",
        "source_patch": "weekly-jams"
      },
      "last_updated": "2026-03-03T06:00:00",
      "cached_date": "2026-03-03T06:05:00"
    },
    "tracks": [
      {
        "id": 1,
        "playlist_id": 1,
        "position": 1,
        "track_name": "Paranoid Android",
        "artist_name": "Radiohead",
        "album_name": "OK Computer",
        "duration_ms": 383000,
        "recording_mbid": "b3e2b7e0-a147-4b3c-8eab-fd90bfff7e74",
        "release_mbid": "a1c35a51-d102-4ce7-b7b0-8a4f68385bb2",
        "album_cover_url": "https://coverartarchive.org/release/a1c35a51-d102-4ce7-b7b0-8a4f68385bb2/front-250.jpg",
        "additional_metadata": {
          "artist_mbids": ["a74b1b7f-71a5-4011-9441-d0b5e4122711"],
          "caa_id": 12345678901,
          "caa_release_mbid": "a1c35a51-d102-4ce7-b7b0-8a4f68385bb2"
        }
      },
      {
        "id": 2,
        "playlist_id": 1,
        "position": 2,
        "track_name": "All I Need",
        "artist_name": "Radiohead",
        "album_name": "In Rainbows",
        "duration_ms": 226000,
        "recording_mbid": "c7d9e0f1-2345-6789-abcd-ef0123456789",
        "release_mbid": "d4e5f6a7-8901-2345-bcde-f67890123456",
        "album_cover_url": "https://coverartarchive.org/release/d4e5f6a7-8901-2345-bcde-f67890123456/front-250.jpg",
        "additional_metadata": {
          "artist_mbids": ["a74b1b7f-71a5-4011-9441-d0b5e4122711"],
          "caa_id": 23456789012,
          "caa_release_mbid": "d4e5f6a7-8901-2345-bcde-f67890123456"
        }
      },
      {
        "id": 3,
        "playlist_id": 1,
        "position": 3,
        "track_name": "Something About Us",
        "artist_name": "Daft Punk",
        "album_name": "Discovery",
        "duration_ms": 232000,
        "recording_mbid": "e8f9a0b1-c2d3-e4f5-6789-012345678901",
        "release_mbid": "f0a1b2c3-d4e5-f6a7-8901-234567890123",
        "album_cover_url": "https://coverartarchive.org/release/f0a1b2c3-d4e5-f6a7-8901-234567890123/front-250.jpg",
        "additional_metadata": {
          "artist_mbids": ["056e4f3e-d505-4dad-8ec1-d04f521cbb56"],
          "caa_id": 34567890123,
          "caa_release_mbid": "f0a1b2c3-d4e5-f6a7-8901-234567890123"
        }
      }
    ]
  }
}
```

**ListenBrainz track fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Internal track ID |
| `playlist_id` | int | Parent playlist ID (foreign key) |
| `position` | int | Position in the playlist (1-based) |
| `track_name` | string | Track title |
| `artist_name` | string | Artist name |
| `album_name` | string | Album name |
| `duration_ms` | int | Track duration in milliseconds |
| `recording_mbid` | string? | MusicBrainz recording MBID |
| `release_mbid` | string? | MusicBrainz release MBID |
| `album_cover_url` | string? | Album cover art URL (usually from Cover Art Archive) |
| `additional_metadata` | object? | Parsed JSON with extra MusicBrainz data (artist MBIDs, CAA info, etc.) |

---

### Cache

Browse internal enrichment caches. Useful for debugging enrichment issues, understanding match quality, or auditing what metadata has been resolved.

#### `GET /api/v1/cache/musicbrainz`

List cached MusicBrainz lookups with optional filtering and pagination. Results ordered by `last_updated` descending.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `entity_type` | string | | Filter by type: `artist`, `album`, `track` |
| `search` | string | | Filter by entity name (case-insensitive partial match) |
| `page` | int | 1 | Page number |
| `limit` | int | 50 | Items per page (max 200) |

```json
{
  "data": {
    "entries": [
      {
        "id": 42,
        "entity_type": "artist",
        "entity_name": "Radiohead",
        "artist_name": null,
        "musicbrainz_id": "a74b1b7f-71a5-4011-9441-d0b5e4122711",
        "spotify_id": "4Z8W4fKeB5YxbusRsdQVPb",
        "itunes_id": "657515",
        "metadata_json": {
          "name": "Radiohead",
          "type": "Group",
          "country": "GB",
          "disambiguation": "English rock band",
          "begin_date": "1985",
          "end_date": null,
          "tags": ["alternative rock", "art rock", "experimental"]
        },
        "match_confidence": 95,
        "last_updated": "2026-03-01T12:00:00"
      },
      {
        "id": 88,
        "entity_type": "album",
        "entity_name": "OK Computer",
        "artist_name": "Radiohead",
        "musicbrainz_id": "b1f5a82e-5cfa-36f8-b084-4a93d7e7e608",
        "spotify_id": "6dVIqQ8qmQ5GBnJ9shOYGE",
        "itunes_id": "1097862703",
        "metadata_json": {
          "title": "OK Computer",
          "date": "1997-06-16",
          "country": "XE",
          "status": "Official",
          "packaging": "Jewel Case",
          "barcode": "724385522925"
        },
        "match_confidence": 100,
        "last_updated": "2026-02-28T08:30:00"
      },
      {
        "id": 215,
        "entity_type": "track",
        "entity_name": "Paranoid Android",
        "artist_name": "Radiohead",
        "musicbrainz_id": "b3e2b7e0-a147-4b3c-8eab-fd90bfff7e74",
        "spotify_id": "6LgJvl0Xdtc73RJ1mN1a7Z",
        "itunes_id": "1097863062",
        "metadata_json": {
          "title": "Paranoid Android",
          "length": 383000,
          "isrcs": ["GBAYE9700074"]
        },
        "match_confidence": 98,
        "last_updated": "2026-02-28T08:35:00"
      }
    ]
  },
  "pagination": { "page": 1, "limit": 50, "total": 1250, "total_pages": 25, "has_next": true, "has_prev": false }
}
```

**MusicBrainz cache fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Cache entry ID |
| `entity_type` | string | Entity type: `artist`, `album`, or `track` |
| `entity_name` | string | Name that was looked up |
| `artist_name` | string? | Associated artist name (for album/track lookups) |
| `musicbrainz_id` | string? | Resolved MusicBrainz MBID (`null` if no match) |
| `spotify_id` | string? | Cross-referenced Spotify ID |
| `itunes_id` | string? | Cross-referenced iTunes/Apple Music ID |
| `metadata_json` | object? | Parsed JSON with full MusicBrainz metadata (tags, dates, ISRCs, etc.) |
| `match_confidence` | int? | Match confidence score (0-100) |
| `last_updated` | string | ISO 8601 timestamp of last cache update |

> **Unique constraint:** `(entity_type, entity_name, artist_name)` — each entity is cached once per type+name combination.

#### `GET /api/v1/cache/musicbrainz/stats`

Get MusicBrainz cache statistics — total entries, matched vs unmatched, and breakdown by entity type.

```json
{
  "data": {
    "total": 1250,
    "matched": 1100,
    "unmatched": 150,
    "by_type": {
      "artist": 500,
      "album": 450,
      "track": 300
    }
  }
}
```

| Field | Type | Description |
|-------|------|-------------|
| `total` | int | Total cache entries |
| `matched` | int | Entries with a resolved `musicbrainz_id` |
| `unmatched` | int | Entries where no MusicBrainz match was found |
| `by_type` | object | Entry counts keyed by `entity_type` |

#### `GET /api/v1/cache/discovery-matches`

List cached discovery provider matches. When SoulSync discovers tracks from external sources (Tidal playlists, YouTube Music, ListenBrainz recommendations, Beatport), it resolves them against Spotify or iTunes to get downloadable metadata. These resolved matches are cached here to avoid redundant API calls. Results ordered by `last_used_at` descending.

| Param | Type | Default | Description |
|-------|------|---------|-------------|
| `provider` | string | | Filter by target provider: `spotify` or `itunes` |
| `search` | string | | Filter by title or artist (case-insensitive partial match on both) |
| `page` | int | 1 | Page number |
| `limit` | int | 50 | Items per page (max 200) |

**Example — Spotify-resolved match** (e.g. a Tidal track matched to Spotify):

```json
{
  "data": {
    "entries": [
      {
        "id": 100,
        "normalized_title": "paranoid android",
        "normalized_artist": "radiohead",
        "provider": "spotify",
        "match_confidence": 0.95,
        "matched_data_json": {
          "id": "6LgJvl0Xdtc73RJ1mN1a7Z",
          "name": "Paranoid Android",
          "artists": ["Radiohead"],
          "album": {
            "id": "6dVIqQ8qmQ5GBnJ9shOYGE",
            "name": "OK Computer",
            "album_type": "album",
            "release_date": "1997-06-16",
            "total_tracks": 12,
            "images": [
              { "url": "https://i.scdn.co/image/ab67616d0000b273c8b444df094c596ea9da41f6", "height": 640, "width": 640 },
              { "url": "https://i.scdn.co/image/ab67616d00001e02c8b444df094c596ea9da41f6", "height": 300, "width": 300 },
              { "url": "https://i.scdn.co/image/ab67616d00004851c8b444df094c596ea9da41f6", "height": 64, "width": 64 }
            ]
          },
          "duration_ms": 383000,
          "external_urls": {
            "spotify": "https://open.spotify.com/track/6LgJvl0Xdtc73RJ1mN1a7Z"
          },
          "source": "spotify"
        },
        "original_title": "Paranoid Android",
        "original_artist": "Radiohead",
        "created_at": "2026-02-15T10:00:00",
        "last_used_at": "2026-03-04T09:00:00",
        "use_count": 12
      },
      {
        "id": 205,
        "normalized_title": "something about us",
        "normalized_artist": "daft punk",
        "provider": "itunes",
        "match_confidence": 0.92,
        "matched_data_json": {
          "id": "724633277",
          "name": "Something About Us",
          "artists": ["Daft Punk"],
          "album": {
            "name": "Discovery",
            "album_type": "album",
            "images": [
              { "url": "https://is1-ssl.mzstatic.com/image/thumb/Music125/v4/a1/b2/c3/disc-cover.jpg/300x300bb.jpg", "height": 300, "width": 300 }
            ]
          },
          "source": "itunes"
        },
        "original_title": "Something About Us",
        "original_artist": "Daft Punk",
        "created_at": "2026-02-20T14:30:00",
        "last_used_at": "2026-03-03T18:00:00",
        "use_count": 5
      }
    ]
  },
  "pagination": { "page": 1, "limit": 50, "total": 3200, "total_pages": 64, "has_next": true, "has_prev": false }
}
```

**Discovery match cache fields:**

| Field | Type | Description |
|-------|------|-------------|
| `id` | int | Cache entry ID |
| `normalized_title` | string | Lowercase normalized track title used for matching |
| `normalized_artist` | string | Lowercase normalized artist name used for matching |
| `provider` | string | Target provider the track was matched against (`spotify` or `itunes`) |
| `match_confidence` | float | Match confidence score (0.0-1.0). Only matches ≥ 0.70 are cached. |
| `matched_data_json` | object | Parsed JSON with full resolved track data (structure varies by provider — see below) |
| `original_title` | string? | Original (un-normalized) track title from the discovery source |
| `original_artist` | string? | Original (un-normalized) artist name from the discovery source |
| `created_at` | string | ISO 8601 timestamp when match was first cached |
| `last_used_at` | string | ISO 8601 timestamp when match was last reused |
| `use_count` | int | Number of times this cached match has been reused |

**`matched_data_json` structure by provider:**

| Field | Spotify | iTunes | Description |
|-------|---------|--------|-------------|
| `id` | string | string | Spotify track ID or iTunes track ID |
| `name` | string | string | Resolved track name |
| `artists` | string[] | string[] | Artist names (normalized to string array before caching) |
| `album` | object | object | Album data (see below) |
| `album.id` | string | — | Spotify album ID (not present for iTunes) |
| `album.name` | string | string | Album name |
| `album.album_type` | string | string | Album type (`album`, `single`, `compilation`) |
| `album.release_date` | string | — | Release date (Spotify only) |
| `album.total_tracks` | int | — | Track count (Spotify only) |
| `album.images` | array | array | Cover art: `[{url, height, width}]` (Spotify provides 3 sizes; iTunes provides 1) |
| `duration_ms` | int | — | Track duration in milliseconds (Spotify only) |
| `external_urls` | object | — | External URLs e.g. `{"spotify": "https://..."}` (Spotify only) |
| `source` | `"spotify"` | `"itunes"` | Which provider this match came from |

> **Unique constraint:** `(normalized_title, normalized_artist, provider)` — each title+artist+provider combination is cached once. Discovery sources (Tidal, YouTube, ListenBrainz, Beatport) are the input — the `provider` field records which catalog they were matched against.

#### `GET /api/v1/cache/discovery-matches/stats`

Get discovery match cache statistics — total entries, total reuses, average confidence, and breakdown by provider.

```json
{
  "data": {
    "total": 3200,
    "total_uses": 15000,
    "avg_confidence": 0.872,
    "by_provider": {
      "spotify": 2800,
      "itunes": 400
    }
  }
}
```

| Field | Type | Description |
|-------|------|-------------|
| `total` | int | Total cached match entries |
| `total_uses` | int | Sum of all `use_count` values across entries |
| `avg_confidence` | float? | Average match confidence (rounded to 3 decimals, `null` if empty) |
| `by_provider` | object | Entry counts keyed by provider name |

---

### Settings

#### `GET /api/v1/settings`

Get current settings. Sensitive values (passwords, tokens, secrets) are redacted.

#### `PATCH /api/v1/settings`

Update settings (partial update). Uses dot-notation keys.

```json
{
  "soulseek.search_timeout": 90,
  "logging.level": "DEBUG"
}
```

**Response:**

```json
{
  "data": {
    "message": "Settings updated.",
    "updated_keys": ["soulseek.search_timeout", "logging.level"]
  }
}
```

---

### Video

The movies and TV side. Every endpoint runs the same handler the web UI uses and wraps it in the v1 envelope. Returns `503 NOT_AVAILABLE` on a server with the video side disabled.

#### `GET /api/v1/video/library`

Titles in the video library. `kind=movies|shows|anime` (default `movies`; while the anime folder is set, `anime` is the shows on the library page's Anime tab and `shows` leaves them out), plus `search`, `letter`, `sort`, `status`, `genre`, `resolution`, `page`, `limit`. When `kind=shows`, the response also includes `total_episodes` — the global episode count across all shows.

#### `GET /api/v1/video/library/genres`

#### `GET /api/v1/video/<kind>/<id>/library`

What you own of one library movie or show (`kind=movie|show`, `id` is the library id). Every file with its resolution, quality, codecs, audio, size, runtime and path, whether SoulSync can reach it, the subtitles beside it and whether its name matches your naming template; the title's match (`tmdb_id`, `imdb_id`, `tvdb_id`, `fixed`); and the quality verdict against its profile. For a show, every season with `owned`, `missing`, `upcoming`, `size_bytes`, `res_mix` and `monitored`, plus the folders the show lives in (each with `root`, `name`, `files`, `size_bytes` and `main` on the fullest). `extra_copies` (`titles`, `files`, `size_bytes`) counts the copies beyond the best one of each movie or episode, a file SoulSync downloaded carries `source` (`release`, `via`, `indexer`, `at`), and `below_cutoff` marks a file under the profile's target. `?season=<n>` adds the disk checks (reachability, subtitles, naming) for that season's files; without it a show is a database read.

#### `POST /api/v1/video/<kind>/<id>/identify`

Fix match. Body: `{"tmdb_id": 841}`. Re-points the library title to that TMDB entry, fills the imdb / tvdb ids TMDB gives for it, takes TMDB's title and year when your server named it differently, and locks the ids so a scan can't switch it back. Returns the new `tmdb_id`, `title` and `year`. `409` (with nothing changed) when TMDB doesn't answer for that id.

#### `POST /api/v1/video/check`

Badge status for a page of titles by TMDB id, in one call. Body: `{"items": [{"kind": "movie", "tmdb_id": 603}, {"kind": "show", "tmdb_id": 95396, "season": 1, "episode": 2}]}` (up to 300). Answers `data.items` in the order asked, each `{kind, tmdb_id, in_library, on_wishlist, following}`; `following` is the show watchlist as the Watchlist page shows it (your follows plus airing library shows you haven't muted), `null` for a movie. An item with `season` and `episode` adds `episode_in_library` and `episode_on_wishlist`. A kids profile gets `null` for titles above its rating cap. No TMDB calls. `400 BAD_REQUEST` when no item is usable.

#### `GET /api/v1/video/search?q=`

TMDB multi-search over movies, shows and people.

#### `GET /api/v1/video/trending`

#### `GET /api/v1/video/wishlist`

`kind=movie|show|anime` for a page of items (`search`, `sort`, `page`, `limit`); no `kind` returns counts only. While the anime folder is set `anime` is the anime shows and `show` the rest, and the counts carry `anime` and `anime_episode` (`show` and `episode` leave anime out, `total` is every row).

`everyone=1` (admins, moderators and profiles with `requests.see_all`; anyone else gets their own) lists every profile's wishlist, each title once (a movie per library copy), with `wanted_by` (profile ids) and `wanted_by_names`; the answer says `everyone: true`. Every card, in either view, carries `requests`: the approved requests for it that haven't arrived yet (`id`, `requester`, `source` such as `seerr`, `held` when it waits for a release pick; a profile that can't see every request gets its own only). The list also says `can_see_everyone`, and movies and episodes carry `awaiting_selection`. `GET /api/v1/video/wishlist/counts?everyone=1` counts the same view.

#### `GET /api/v1/video/wishlist/counts`

#### `POST /api/v1/video/wishlist`

Add a movie, or a set of a show's episodes:

```json
{"movie": {"tmdb_id": 603, "title": "The Matrix", "year": 1999}}
```

```json
{"show": {"tmdb_id": 1396, "title": "Breaking Bad"},
 "episodes": [{"season_number": 1, "episode_number": 1}, {"season_number": 1, "episode_number": 2}]}
```

`"anime"` in place of `"show"` asks for a show on the anime side; a show that isn't anime is refused (`400`). It is stored as a show.

#### `DELETE /api/v1/video/wishlist`

Body: `{"scope": "movie|show|anime|season|episode", "tmdb_id": 603, "season_number"?: 1, "episode_number"?: 1}`. `anime` is a whole show on the anime side (`400` when it isn't).

#### `GET /api/v1/video/watchlist`

Followed shows, people and studios. `kind=show|anime|person|studio` for a page; while the anime folder is set `anime` is the anime shows and `show` the rest.

#### `POST /api/v1/video/watchlist`

Body: `{"kind": "show|anime|person|studio", "tmdb_id": 1396, "title": "Breaking Bad"}`. `anime` follows a show on the anime side (`400` when it isn't); it is stored as a show.

#### `DELETE /api/v1/video/watchlist`

Body: `{"kind": "show", "tmdb_id": 1396}`.

#### `POST /api/v1/video/scan`

Ask for a library scan. Body: `{"mode"?: "incremental|deep|full"}`. `409 CONFLICT` while one is running.

#### `GET /api/v1/video/scan/status`

#### `GET /api/v1/video/stats`

One call for a dashboard widget. `library` (`movies`, `shows`, `episodes` on disk, `episodes_missing` = monitored and aired with no file, `size_bytes`), scoped to the video server; `database` (`size_mb`, `last_update`, `last_scan`, ISO UTC); `downloads` (`active`, `failed`, `completed`, `cancelled`, `by_status`, `speed_bps`, `completed_all_time`); `wishlist` (`movies`, `episodes`, `videos`, `total`).

#### `GET /api/v1/video/downloads`

Video downloads, active rows first then newest (the latest 100). `status` filters by one status or a comma list: `queued`, `searching`, `downloading`, `importing`, `failed`, `import_failed`, `completed`, `cancelled`, plus `active` and `failed` as shorthand for their groups. A filtered answer adds `count`. An unknown status is `400 BAD_REQUEST`.

#### `GET /api/v1/video/downloads/status`

#### `GET /api/v1/video/downloads/history`

#### Who may do what on the video downloads (web UI session API)

- `GET /api/video/downloads/active`, `/downloads/history` and `/downloads/status?id=`: a member gets the grabs they started, an admin everyone's. Queue rows carry `can_cancel`.
- `POST /api/video/downloads/cancel`: an admin any download, a member only one they started (`403` otherwise). An automatic grab has no owner, so it's the admin's.
- `POST /downloads/clear`, `/downloads/remove`, `/downloads/recycle/restore`, `/downloads/recycle/purge`, `/downloads/history/clear`, `DELETE /downloads/history/{id}`, `POST /scan/request`, `/scan/stop`, `/scan/server`, and writes to `/discover/languages` and `/discover/providers-pref`: admin only.
- `POST /youtube/follow`, `/youtube/playlist/follow`, `/youtube/subscriptions/import` and `/youtube/channel/{id}/settings`: need download rights.
- `GET /youtube/library/{channel_id}`: a channel's downloaded files (size, folder, quality), totals, retention, and what needs attention. `POST /youtube/library/{channel_id}/delete` `{video_ids: [...] | all: true, forget?: bool}` deletes through the recycle bin (kept known, or forgotten so it downloads again) and returns undo items; `POST .../undo` `{undo: [...]}` puts them back; `POST .../clean` applies the channel's retention now. All admin only.
- A kids profile's rating cap holds on requests, wishlist and watchlist adds, manual search and grab, and the title reads (acquisition, history, title status, posters).
- The video request limit counts every ask made in its window, so withdrawing or clearing one doesn't hand it back.

#### Release ranking (web UI session API)

The video search the web UI runs (`POST /api/video/downloads/search`, `/downloads/search/start` and `GET /downloads/search/poll`) returns each result with:

- `breakdown`: every factor that scored it, `[{group, label, points}]`. `group` is `quality`, `formats` or `tiebreak`.
- `rank`: the values it's compared on, best first: `[accepted, quality, formats, tiebreak, size_fit, availability, size_bytes]`. Results come back sorted by it, and the wishlist, RSS sync, upgrades and download retries sort by the same values.
- `score` is still the total of the three groups, and `format_score` / `formats` are unchanged.

`GET /downloads/season-plan` answers what Grab season asks for first, `{plan: ["pack", "episodes"]}`, by the show's season pack preference, else its quality profile's: each step is tried when the one before found nothing. Send the show (`tmdb_id`, or `media_id` with `media_source=library`), `missing` (how many episodes) and `last_air` (the season's last air date, `YYYY-MM-DD`): a season that still airs, a daily show, or too few missing episodes gets `["episodes", "pack"]`.

A `query` in the search body (`/downloads/search/start`, `/downloads/search`) is run as typed on every source: one text search, no ids or structured search added. Leave it out for the usual search.

A search for a title SoulSync can name (a `tmdb_id`, sent or filled from the library) leaves out releases named for a different film or show and returns how many as `other_titles` (#2399). Words typed in `query` count as a name for the title, so a release named that way comes back.

A show's search (#2233) takes `scope` `series` (complete packs), `season` (with `season`) or `episode` (with `season` and `episode`):

- `with_episodes: true` on a `season` search (a `with_episodes=1` query parameter on the poll) judges that season's single episodes as themselves instead of rejecting them as not a season pack, so packs and episodes come back together.
- each result of a show in your library carries `cover: {have, total}`: the episodes it covers by the library's episode list and how many of them you already have. A Soulseek pack's `files` each get `have: true` for the ones you have.
- an `episode` search fills in the show's `series_type`, `air_date`, `absolute` and scene numbering (`alt_season`, `alt_episode`) from the library when the body doesn't send them, and searches and judges by them like the wishlist does.

The quality profile (`GET/POST /api/video/downloads/quality` and the named profiles) adds `preferred_movie_gb` and `preferred_episode_gb`: a tie-break, closer ranks higher, in tenths of a GB, `0` = off (the default), clamped to the max size.

#### Video libraries (web UI session API, admin)

Named movie and TV libraries, each with its own folder (#2029). The main and 4K folders are libraries too (`builtin` `main` / `4k`); their folders stay in the folder settings (`movies_path`, `movies_4k_path` + `movies_4k_enabled`, ...).

- `GET /api/video/libraries/folders`: `{libraries: [...], genres: [...]}`. Each library: `id`, `kind` (`movie` / `show`), `name`, `path`, `builtin` (`main`, `4k`, `anime`, `anime4k` or null), `enabled`, `usable` (on and has a folder), `is_default`, `rules` (`{genres: [], keywords: []}`) and `options`. `genres` are the genre names your library knows, for the rule picker.
- `POST /api/video/libraries/folders`: add one. Body: `{kind, name, path, rules?, enabled?, is_default?}`. `400` with a message for a missing name or folder, or a folder another library (or the anime / YouTube folder) already uses.
- `PUT /api/video/libraries/folders/<id>`: change `name`, `rules`, `options`, and for a custom library `path` and `enabled`. A builtin's folder is changed in its own setting (`400`). `is_default: true` makes it the default.
- `POST /api/video/libraries/folders/<id>/default`: the default for its kind (needs a folder and to be on).
- `DELETE /api/video/libraries/folders/<id>`: remove a custom library. Its files stay; titles picked for it go back to the rules and the default; a removed default hands the kind to the main library. The builtins can't be removed (`400`).

**The library manager** (admin, the web UI's own routes under `/api/video/manager`):

- `GET /titles?kind=movies|shows&page=&limit=&sort=&dir=` and `GET /files`: one page of rows. Filters: `search`, `needs` (comma list of `missing`, `below_cutoff`, `copies`, `unmatched`, `no_subtitles`, `unprobed`, `unmonitored`, `unwatched`, `not_owned`), `status`, `monitored`, `locked`, `resolution`, `codec`, `hdr`, `audio_language`, `subtitle_language`, `drive`, `genre`, `video_library`, `quality_profile`, `year_from`, `year_to`. `GET /ids` returns every id the filters match, `GET /facets` what there is to filter by.
- `GET /rename-preview`, `GET /delete-preview`, `GET /move-preview?kind=&ids=&library_id=`: what the operation would do. Nothing is changed.
- `GET /api/video/detail/show/<id>/pack-numbering` → `{current: {id, name} | null, groups: [{id, name, type, type_name, seasons, episodes, description}], note?}`: the other orders TMDB (episode groups) and TVDB (ids `tvdb:<order>`) keep for the show, and the one its season packs are numbered by (#2861). `note` says which of the two didn't answer. `PUT` (admin) body `{group_id}` picks one, read then and kept in `shows.pack_numbering`; `null` goes back to the library's own numbering. A pack's SxxEyy is then translated onto the library's numbers on import, by the day each episode aired when TMDB and the library cut the show differently; a file numbered outside the order is left unplaced.
- `GET /season-order/<show id>` → `{current: {id, name} | null, orders: [{id, name, seasons, episodes, usable, why, ...}], newer, running, phase, done, total, failed, waiting, cut_off, server, note?}`: the season order the show is kept in and the ones it could have (#3224). `why` says what keeps one from being used, `waiting` that the media server hasn't found the renamed files yet. `?state=1` leaves `orders` out, for asking while it runs.
- `POST /season-order/<show id>` body `{order_id}` (`null` is the usual order) answers with what would happen and changes nothing: `{can, problems, blocked, files, episodes, moves: [{filename, new_name, from, to, title}], seasons, not_listed, digest}`. With `{apply: true, digest}` it starts, `digest` being that answer's; `409` with a plain reason when it can't, or when the files changed since. It renames the files, sets the media server to the same order and renumbers the library, and puts everything back when a step fails. Season and episode numbers in the other video routes are the library's own, so they follow the order.
- `POST /api/video/bulk/start` body `{kind, ids, action, params}` runs one in the background; `GET /api/video/bulk/status` follows it. Actions: `monitored`, `watched`, `content_rating`, `genre_add`, `genre_remove`, `refresh_art`, `quality_profile`, `rename`, `wish` (`mode`: `missing` / `upgrade`), `subtitles`, `rematch`, `series_type`, `lock` (`value`: true / false), `move` (`library_id`), `delete` (`confirm`: the number of ids). The status carries `held` (padlocked titles left alone) and `batch` (the file changes of a rename or move, for undo).
- `GET /history?kind=&id=&limit=&offset=`: file changes, newest first, for one title or all. `POST /history/<id>/undo` puts one back; `POST /history/undo-batch` body `{batch}` puts back a whole run. `409` with a plain reason when it can't be (the file moved on, the old path is taken, the recycle folder was emptied).
- `GET /views` and `PUT /views` body `{views: [{name, state}]}`: the saved views.
- `GET /libraries?kind=`: each usable library with `folders: [{path, primary, free_bytes}]`. A library can sit on many drives: the main library is its own folder plus the additional folders and the mapped server folders of its kind, its own folder first. `GET /move-preview` and the `move` action take `folder` (one of that library's folders, `409` otherwise) to move to that drive; without it the library's own folder is used.
- `GET /move-preview` takes `by_hand=1`, and the `move` action takes `params.by_hand: true`, for one title moved from its own page: a padlock holds a sweep, not that.
- `GET /episodes/<show_id>`: seasons, episodes and the files under each. `POST /renumber/<show_id>` body `{file_ids, season, start_episode, apply?}`: files the chosen files under consecutive episodes of that season. Without `apply` it answers with the plan.

**Keeping a title current** (any profile that can see the title; `force` is admin only):

- `GET /api/video/libraries`: the server's `movies`, `tv` and `home` libraries (`[{title}]`; `home` are plex "other videos" / jellyfin "home videos" libraries, with `count`) and `selected`: `{movies, movies_more, tv, tv_more, anime, home_more}`. `movies` / `tv` are the main picks; `movies_more` / `tv_more` the other libraries every scan reads too; `anime` the TV libraries whose shows are anime; `home_more` the home video libraries read into the player's Home videos (never matched). `POST /api/video/libraries` saves the same shape; a list left out keeps what was saved.
- `GET /api/video/server`: `{server, plex, jellyfin}`. `server` is `plex`, `jellyfin`, `soulsync` (Standalone: SoulSync scans its own Movies and TV folders, no media server) or null. With no server configured, folders set and no server-built library in the database it is `soulsync` on its own. `POST /api/video/server` body `{server: plex|jellyfin|soulsync}` saves the pick.
- Rows SoulSync makes itself (a download that just landed, a Standalone scan) have a `server_id` starting `ss:`, made from the file's place on disk. A media server scan that reports the same title (by TMDB, TVDB or IMDb id) takes the row over, keeping its id. `POST .../sync` on such a row the server doesn't list yet answers `waiting: true` and removes nothing while its file is on disk. A title a Standalone scan couldn't identify for sure has `tmdb_match_status` `review`: it is never auto-matched. A library file carries `edition` (`"Director's Cut"`, read off the file name) when it states one. A `poster_url` starting `local:` is a poster file in the title's own folder; `/api/video/poster/...` serves it only when it is an image inside a video library folder.
- `GET /api/video/server/links`: Plex and Jellyfin as one library. `{enabled, server, other, movies, movies_total, shows, shows_total, last}`: `other` is the connected server that isn't the video server (null with one server), the counts are how much of the library that server has too, `last` is the last pass (`state` `idle|running|done|error`, with `movies`, `shows`, `episodes`, `unmatched` titles, `unmatched_count` and `watched: {to_library, to_other, failed}` when done). `POST /api/video/server/links` body `{enabled?, run?}` switches it and/or reads the other server now in the background (`started`). With linking on, `POST /api/video/server` answers `moved: {movies, shows, episodes, skipped}`: the linked titles that kept their rows under the new server. Whenever titles stay filed under the old one it answers `left: {server, movies, shows}`: they are kept and don't show until that server is picked again. A read of the old server that is running stops first (its status ends `cancelled`, with the reason in `error`).
- `GET /api/video/detail/<movie|show>/<id>/library` carries `extras`: the trailers, featurettes and other extras in the title's own folder, `[{key, kind, name, filename, size_bytes}]` (`kind` is `Trailer`, `Featurette`, `Behind the Scenes`, `Deleted Scene`, `Interview`, `Scene`, `Short` or `Other`). `GET /api/video/detail/<movie|show>/<id>/extras/<key>` streams one (Range requests answered, so it seeks). Only a key that listing gave is served; a kids profile over the title's rating cap is refused.
- `POST /api/video/detail/show/<id>/extras/<key>/special` (admin): file one of a show's extras as one of its specials, `{episode}` (a season 0 episode with no file yet). It goes in through the importer, named and placed as that special. A show's `extras` rows carry `special`, the special whose title the file's name matches, when one does (#2857).
- `POST /api/video/detail/<movie|show>/<id>/freshen` body `{force?}`: asks the sources whose answer has gone stale and returns `{changed, asked: [source...], notes: {source: reason}, gone, moved_to, sources: {server|metadata|ratings: {age_seconds, ttl_seconds, stale}}}`. `server` re-reads that one title from the media server (files, watch state), `metadata` asks the provider for what changes after a match, `ratings` asks for the scores. `changed` is true only when something the page shows moved. `gone` means the media server no longer has the title; nothing is removed (`POST .../sync` does that). `moved_to` is the title's new row when the server re-keyed it. A second call while one is running answers `running: true` and asks nothing.
- `GET` on the same path: `{sources}` only.
- Clocks: the server every 10 minutes; metadata daily and ratings every 3 days for a show that has not ended or a movie within 90 days of its release, otherwise 14 and 30 days. A source that could not answer waits out its clock, unless a library scan or a spent ratings quota was in the way.

**Managing files from a title's page** (admin):

- `GET /api/video/files/rename-preview?file_ids=1,2,3`: `{files, to_rename, already_named, unreachable, changes: [{file_id, current, expected}], more}`. Nothing is renamed.
- `GET /api/video/files/delete-preview?file_ids=1,2,3`: `{files, size_bytes, unreachable, emptied, recycle, items: [{file_id, label, filename, size_bytes, reachable}], more}`. `emptied` is how many episodes or movies would be left with no copy. A file SoulSync can't reach is listed and is not counted as going.
- `POST /api/video/files/bulk` body `{action: rename|delete, file_ids, kind, id?, stop_hunting?}`: answers with `batch` (what `POST /api/video/manager/history/undo-batch` puts back). With `stop_hunting` on a delete, the episodes left with no copy stop being monitored, and `unmonitored` says how many.
- `POST /api/video/files/<id>/rename`, `/delete` (body `{stop_hunting?}`) and `/reassign` answer with `batch` too, when something changed that can be put back.
- `POST /api/video/detail/show/<id>/episodes/monitor` body `{episode_ids, monitored}`: hunt, or stop hunting, a picked set of that show's episodes. `404` when none of them are that show's.
- `POST /api/video/detail/<movie|show>/<id>/padlock` body `{locked}`: the padlock on one title. `GET /api/video/detail/<kind>/<id>/library` carries `locked`.

Which library a new title files into: a library picked for the grab (`video_library_id` on `POST /api/video/downloads/grab` and the manual import), else one picked for the title, else the 4K library when its quality profile saves to 4K, else the first library whose rules match its genres or TMDB keywords (a keyword also matches inside its name), else the kind's default. The anime folder still takes anime shows unless a library was picked for the title.

- `GET /api/video/downloads/quality/for` adds `libraries` (`[{id, name, builtin}]`, the usable ones of the title's kind), `library` (`{id, name, why}`, where it files now; `why` is `picked`, `assigned`, `profile`, `rule: ...` or `default`) and `library_assigned` (the title's own pick, `0` = none).
- A library's `sources` (ordered, any of `soulseek`, `usenet`, `torrent`, `extto`; `[]` = the global order), `torrent_category` and `usenet_category` (`''` = the client's own; letters, digits, space, `.`, `_`, `-`, up to 64) set where its automatic searches look and the category its client jobs get.
- A library's `indexer_ids` (Prowlarr indexer ids, `[]` = every one) limit its searches: the wishlist, search now, retries, manual search and RSS sync.
- A library's `quality_profile_id` (on create / `PUT`, `0` = none) is the profile titles in it are judged by when they have none of their own, before the kind's default. The Anime and Anime 4K libraries' is what Settings > Quality shows as New anime use and New 4K anime use.
- `POST /api/video/downloads/quality/copies` (admin): want a second copy of a movie in another library. Body: `{media_id, media_source, tmdb_id, library_id, title, year?, poster_url?, quality_profile_id?}`. Adds its own wishlist row there, judged by that library's default profile. `400` for the library the title already files into. `DELETE` with `{media_id, media_source, tmdb_id, library_id}` stops wanting it (`404` when there's no such copy). `GET /downloads/quality/for` lists a movie's `copies` as `[{library_id, name, wished, owned}]`.
- Wishlist movie rows (`GET /api/video/wishlist?kind=movie`) carry `video_library_id` (null = the title's own row) and `video_library_name`. `POST /api/video/wishlist/remove`, `/wishlist/search` and `/wishlist/retry` take an optional `video_library_id` for a movie (`0` = the title's own row only); removing a copy's row stops wanting that copy. Left out, they act on every row as before.
- A library's `auto_search` (default `true`; `false` = the drain and RSS sync skip its titles) and `upgrades` (default `true`; `false` = owned titles there aren't upgraded).
- `GET /api/video/library/video-libraries`: `{libraries: [{id, name, kind, anime}]}` (`anime`: the Anime or Anime 4K library), the usable ones, readable by any profile with video access (for the filters). `GET /api/video/library?kind=movies|shows&video_library=<id>` lists only titles whose files sit in that library. `GET /api/video/wishlist?kind=movie|show&video_library=<id>` lists only wishes that file there (a copy's library, else the title's pick, else where its last search filed it). `GET /api/video/downloads/active` rows carry `video_library_id` / `video_library_name` (by target folder).
- `POST /api/video/downloads/quality/library` (admin): pick a title's library. Body: `{kind, media_id, media_source, tmdb_id, library_id}`, `library_id: 0` clears the pick. Answers with the same three fields.

**Shelf Life** (admin only, every route under `/api/video/repair` is):

- `POST /api/video/repair/shelf-life/plan` body `{target_gb?, ids?}`: the titles a cleanup would delete, lowest score first. With `target_gb` it stops once the total reaches it and never reaches over the line to make the number; with `ids` (finding ids) it plans exactly those. Every open finding is checked again as it plans (gathered and scored with the job's settings as they are now), and one that a gate holds or that no longer scores under today's threshold is left out. Answers `{items: [{id, kind, item_id, title, year, score, size_bytes}], total_bytes, target_bytes, short_bytes, candidates, skipped: [{id, title, year, reason}], threshold, enabled, recycling, keep_days, phrase}`. `score` is the fresh one and `size_bytes` is every copy the delete takes. While the job is switched off, `items` is empty and `error` says so. `400` for a `target_gb` that isn't a number over 0, or `ids` that isn't a list.
- `POST /api/video/repair/shelf-life/delete` body `{ids, phrase}`: delete a batch in the background, each title through Delete Title (to the recycle bin). `phrase` must be exactly `delete N titles` (`delete 1 title` for one) with N the number of ids. Every id must be an open Shelf Life finding, the job must be on, and every title is checked again first: if any no longer holds, nothing starts and the `400` names each one and why. Answers `{started, total}`; follow it on `GET /api/video/repair/bulk-fix/status`. Right before each delete the server is asked again whether anyone is playing it.
- `GET /api/video/repair/shelf-life/<movie|show>/<id>`: one title's stored result for its page: `{scored, score, gate, gate_text, reasons: [{signal, text}], scored_at, threshold, enabled, keep, can_keep}`. `404` when it isn't in the library.
- `POST /api/video/repair/shelf-life/<movie|show>/<id>/keep` body `{keep: true|false}`: mark the title Keep (held by its TMDB id, so it survives a rescan) or take it off. Keep retires its open finding at once. `400` when `keep` isn't a boolean or the title has no TMDB match yet.
- A single finding is approved with `POST /api/video/repair/findings/<id>/fix` body `{fix_action: "<the title, typed exactly>"}`. The generic bulk fix routes refuse a single `fix_action` for Shelf Life findings: one typed title never confirms more than one title.

#### `GET /api/v1/video/calendar`

Upcoming and recent episodes and releases. `start` and `end` as ISO dates.

For a calendar app, use the iCal feed instead: `GET /api/video/calendar/feed/<token>.ics`. The token is per profile and is the credential, so the feed needs no session or API key. Get the link from the calendar page (⋯ → Subscribe), or `GET /api/video/calendar/feed-url` from a signed-in session; `POST` to the same path makes a new token and retires the old one. The feed takes `days` (1–60, default 14), `scope=watchlist|all`, `movies=0` and `specials=1`, and applies that profile's video access and rating limits.

#### `GET /api/v1/video/requests`

#### `POST /api/v1/video/requests`

File a request for an admin to approve. Body: `{"kind": "movie|show", "tmdb_id": 27205, "title": "Inception", "year"?: 2010, "note"?: "..."}`.

`"anime"` in place of `"show"` asks for an anime show under the profile's anime rules (with `season` and `episode`, one of its episodes). It is filed as a show or an episode; a show that isn't anime is refused (`400`). In `GET /api/v1/video/requests` each row carries `anime`.

#### `POST /api/v1/video/requests/<id>/approve`

Optional body: `{"acquisition": "auto" | "manual"}` decides how this one gets its release. Left out, the kind's setting decides (see below). `manual` holds the request until someone picks a release. The answer says which way it went: `"acquisition": "auto" | "manual"`.

#### `POST /api/v1/video/requests/<id>/deny`

---

### API Key Management

#### `GET /api/v1/api-keys`

List all API keys (shows prefix and label only, never the full key).

```json
{
  "data": {
    "keys": [
      {
        "id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
        "label": "Discord Bot",
        "key_prefix": "sk_a3Bf9x2",
        "created_at": "2026-03-01T12:00:00",
        "last_used_at": "2026-03-04T09:15:00"
      }
    ]
  }
}
```

#### `POST /api/v1/api-keys`

Generate a new API key. The raw key is returned **once** — save it immediately.

```json
{
  "label": "Discord Bot"
}
```

**Response:**

```json
{
  "data": {
    "key": "sk_a3Bf9x2Kp7Qm4Rn8Yt6Wv0Xz1Cb5Dj9Fg",
    "id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
    "label": "Discord Bot",
    "key_prefix": "sk_a3Bf9x2",
    "created_at": "2026-03-04T10:00:00"
  }
}
```

#### `DELETE /api/v1/api-keys/<key_id>`

Revoke an API key by its UUID.

#### `POST /api/v1/api-keys/bootstrap`

Generate the first API key when none exist. No API key needed, but the caller must be the admin: a signed-in admin session, or any request on a single-profile install with no login or launch PIN. Returns `403` if keys already exist or the caller isn't the admin.

```json
{
  "label": "My First Key"
}
```

---

## Field Filtering

All library, watchlist, wishlist, and discovery endpoints support the `?fields=` parameter to request only specific fields. This reduces response size when you only need a few fields.

```
GET /api/v1/library/artists/42?fields=id,name,genres,spotify_artist_id
```

```json
{
  "data": {
    "artist": {
      "id": 42,
      "name": "Radiohead",
      "genres": ["alternative rock", "art rock"],
      "spotify_artist_id": "4Z8W4fKeB5YxbusRsdQVPb"
    }
  }
}
```

---

## Examples

### Python

```python
import requests

API_URL = "http://localhost:8008/api/v1"
API_KEY = "sk_your_key_here"

headers = {"Authorization": f"Bearer {API_KEY}"}

# Get full artist details with all enrichment metadata
artist = requests.get(f"{API_URL}/library/artists/42", headers=headers).json()
print(f"Artist: {artist['data']['artist']['name']}")
print(f"Spotify: {artist['data']['artist']['spotify_artist_id']}")
print(f"MusicBrainz: {artist['data']['artist']['musicbrainz_id']}")
print(f"Albums: {len(artist['data']['albums'])}")

# Get a specific album with tracks
album = requests.get(f"{API_URL}/library/albums/87", headers=headers).json()
for track in album["data"]["tracks"]:
    print(f"  {track['track_number']}. {track['title']} ({track['duration']}ms)")

# Look up by Spotify ID
result = requests.get(f"{API_URL}/library/lookup",
    headers=headers,
    params={"type": "artist", "provider": "spotify", "id": "4Z8W4fKeB5YxbusRsdQVPb"}
).json()

# Browse genres
genres = requests.get(f"{API_URL}/library/genres", headers=headers).json()
for g in genres["data"]["genres"][:10]:
    print(f"  {g['name']}: {g['count']} artists")

# Recently added albums
recent = requests.get(f"{API_URL}/library/recently-added?type=albums&limit=10",
    headers=headers).json()

# Search external sources
search = requests.post(f"{API_URL}/search/tracks",
    headers=headers,
    json={"query": "Daft Punk", "limit": 5})

# Add to watchlist (as profile 2)
requests.post(f"{API_URL}/watchlist",
    headers={**headers, "X-Profile-Id": "2"},
    json={"artist_id": "4tZwfgrHOc3mvqYlEYSvnL", "artist_name": "Daft Punk"})

# Update watchlist filters
requests.patch(f"{API_URL}/watchlist/4tZwfgrHOc3mvqYlEYSvnL",
    headers=headers,
    json={"include_live": True, "include_remixes": True})

# Get discovery pool
pool = requests.get(f"{API_URL}/discover/pool?limit=50", headers=headers).json()

# Get only specific fields to reduce payload
minimal = requests.get(
    f"{API_URL}/library/artists?fields=id,name,thumb_url&limit=100",
    headers=headers).json()
```

### JavaScript

```javascript
const API_URL = 'http://localhost:8008/api/v1';
const API_KEY = 'sk_your_key_here';

const headers = {
  'Authorization': `Bearer ${API_KEY}`,
  'Content-Type': 'application/json'
};

// Browse library artists
const artists = await fetch(`${API_URL}/library/artists?page=1&limit=25`, { headers })
  .then(r => r.json());

// Get album with full metadata and tracks
const album = await fetch(`${API_URL}/library/albums/87`, { headers })
  .then(r => r.json());

// Look up by external ID
const lookup = await fetch(
  `${API_URL}/library/lookup?type=track&provider=spotify&id=6LgJvl0Xdtc73RJ1mN1a7Z`,
  { headers }
).then(r => r.json());

// Trigger watchlist scan
await fetch(`${API_URL}/watchlist/scan`, { method: 'POST', headers });

// Get discovery similar artists for profile 2
const similar = await fetch(`${API_URL}/discover/similar-artists?limit=20`, {
  headers: { ...headers, 'X-Profile-Id': '2' }
}).then(r => r.json());
```

### curl

```bash
# System status
curl -H "Authorization: Bearer sk_..." http://localhost:8008/api/v1/system/status

# Get artist with full metadata
curl -H "Authorization: Bearer sk_..." \
  http://localhost:8008/api/v1/library/artists/42

# Get album with tracks
curl -H "Authorization: Bearer sk_..." \
  http://localhost:8008/api/v1/library/albums/87

# Get single track
curl -H "Authorization: Bearer sk_..." \
  http://localhost:8008/api/v1/library/tracks/512

# Look up by Spotify ID
curl -H "Authorization: Bearer sk_..." \
  "http://localhost:8008/api/v1/library/lookup?type=artist&provider=spotify&id=4Z8W4fKeB5YxbusRsdQVPb"

# Browse genres
curl -H "Authorization: Bearer sk_..." \
  http://localhost:8008/api/v1/library/genres

# Recently added albums
curl -H "Authorization: Bearer sk_..." \
  "http://localhost:8008/api/v1/library/recently-added?type=albums&limit=10"

# Search external tracks
curl -X POST http://localhost:8008/api/v1/search/tracks \
  -H "Authorization: Bearer sk_..." \
  -H "Content-Type: application/json" \
  -d '{"query": "Boards of Canada", "limit": 5}'

# Watchlist with profile
curl -H "Authorization: Bearer sk_..." \
  -H "X-Profile-Id: 2" \
  http://localhost:8008/api/v1/watchlist

# Update watchlist filters
curl -X PATCH http://localhost:8008/api/v1/watchlist/4tZwfgrHOc3mvqYlEYSvnL \
  -H "Authorization: Bearer sk_..." \
  -H "Content-Type: application/json" \
  -d '{"include_live": true, "include_remixes": true}'

# Discovery pool
curl -H "Authorization: Bearer sk_..." \
  "http://localhost:8008/api/v1/discover/pool?limit=50&new_releases_only=true"

# Field filtering — only get id, name, and Spotify ID
curl -H "Authorization: Bearer sk_..." \
  "http://localhost:8008/api/v1/library/artists?fields=id,name,spotify_artist_id&limit=100"
```

---

## Endpoint Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| **System** | | |
| GET | `/system/status` | Server status and service connectivity |
| GET | `/system/activity` | Recent activity feed |
| GET | `/system/stats` | Combined library + download stats |
| GET | `/system/logs` | Server log by level, logger, text and time (admin key) |
| **Library — Artists** | | |
| GET | `/library/artists` | List/search artists (paginated) |
| GET | `/library/artists/<id>` | Artist detail + albums |
| GET | `/library/artists/<id>/albums` | Albums for an artist |
| **Library — Albums** | | |
| GET | `/library/albums` | List/search albums (paginated) |
| GET | `/library/albums/<id>` | Album detail + tracks |
| GET | `/library/albums/<id>/tracks` | Tracks in an album |
| **Library — Tracks** | | |
| GET | `/library/tracks/<id>` | Track detail |
| GET | `/library/tracks` | Search tracks by title/artist |
| **Library — Browse** | | |
| GET | `/library/genres` | Genre listing with counts |
| GET | `/library/recently-added` | Recently added content |
| GET | `/library/lookup` | External ID lookup |
| GET | `/library/stats` | Library statistics |
| **Search** | | |
| POST | `/search/tracks` | Search external track sources |
| POST | `/search/albums` | Search external album sources |
| POST | `/search/artists` | Search external artist sources |
| POST | `/search/files` | Search one download source, with verdicts |
| POST | `/search/files/download` | Download one hit of that search |
| POST | `/links/resolve` | Resolve any music URL (Spotify, Apple, Tidal, Qobuz, Deezer, YouTube, SoundCloud, Bandcamp, song.link) |
| **Downloads** | | |
| GET | `/downloads` | List download tasks |
| GET | `/downloads/history` | What was downloaded and imported |
| POST | `/downloads/<id>/cancel` | Cancel a download |
| POST | `/downloads/cancel-all` | Cancel all downloads |
| **Wishlist** | | |
| GET | `/wishlist` | List wishlist tracks |
| POST | `/wishlist` | Add to wishlist |
| DELETE | `/wishlist/<track_id>` | Remove from wishlist |
| POST | `/wishlist/process` | Trigger processing |
| **Watchlist** | | |
| GET | `/watchlist` | List watched artists |
| POST | `/watchlist` | Add artist to watchlist |
| PATCH | `/watchlist/<artist_id>` | Update content filters |
| DELETE | `/watchlist/<artist_id>` | Remove from watchlist |
| POST | `/watchlist/scan` | Trigger scan |
| **Discovery** | | |
| GET | `/discover/pool` | Discovery pool tracks |
| GET | `/discover/similar-artists` | Similar artists |
| GET | `/discover/recent-releases` | Recent releases |
| GET | `/discover/pool/metadata` | Pool metadata |
| GET | `/discover/bubbles` | All bubble snapshots |
| GET | `/discover/bubbles/<type>` | Specific bubble snapshot |
| **Profiles** | | |
| GET | `/profiles` | List all profiles |
| GET | `/profiles/<id>` | Profile detail |
| POST | `/profiles` | Create profile |
| PUT | `/profiles/<id>` | Update profile |
| DELETE | `/profiles/<id>` | Delete profile |
| **Retag Queue** | | |
| GET | `/retag/groups` | List retag groups |
| GET | `/retag/groups/<id>` | Retag group detail + tracks |
| DELETE | `/retag/groups/<id>` | Delete retag group |
| DELETE | `/retag/groups` | Clear all retag groups |
| GET | `/retag/stats` | Retag queue statistics |
| **Library maintenance** (admin key) | | |
| GET | `/maintenance/jobs` | Maintenance jobs |
| GET | `/maintenance/jobs/<id>` | One job, its settings and runs |
| POST | `/maintenance/jobs/<id>/run` | Run a job now |
| POST | `/maintenance/jobs/<id>/stop` | Stop a job |
| GET | `/maintenance/inspect` | Everything about one artist, album or song |
| GET | `/maintenance/runs` | Job runs |
| GET | `/maintenance/runs/<id>` | What one run did |
| GET | `/maintenance/finding-groups` | Open findings by type |
| GET | `/maintenance/findings` | Findings (paginated) |
| GET | `/maintenance/findings/<id>` | One finding |
| POST | `/maintenance/findings/fix` | Fix a few harmless findings by id |
| POST | `/maintenance/findings/<id>/fix` | Fix one finding of any type |
| POST | `/maintenance/findings/<id>/undo` | Undo a fix's tag changes |
| POST | `/maintenance/findings/dismiss` | Dismiss findings by id |
| POST | `/maintenance/findings/reopen` | Reopen findings by id |
| POST | `/maintenance/delete-file` | Delete one file of one song, after a preview |
| GET | `/maintenance/deleted-files` | Deleted files that can be put back |
| POST | `/maintenance/deleted-files/restore` | Put deleted files back |
| **Metadata history** (admin key) | | |
| GET | `/metadata-history` | Runs, or changes by run, item, field, writer, source and time |
| POST | `/metadata-history/revert` | Take changes back (dry run first) |
| GET | `/metadata-history/backups` | Database backups |
| POST | `/metadata-history/adopt-backup` | Read a backup into the history |
| GET | `/metadata-history/tag-writes` | Writes into file tags |
| GET | `/metadata-history/tag-writes/<id>` | What one write changed |
| POST | `/metadata-history/tag-writes/<id>/undo` | Undo a tag write |
| **ListenBrainz** | | |
| GET | `/listenbrainz/playlists` | List cached playlists |
| GET | `/listenbrainz/playlists/<id>` | Playlist detail + tracks |
| **Cache** | | |
| GET | `/cache/musicbrainz` | Browse MusicBrainz cache |
| GET | `/cache/musicbrainz/stats` | MusicBrainz cache statistics |
| GET | `/cache/discovery-matches` | Browse discovery match cache |
| GET | `/cache/discovery-matches/stats` | Discovery match cache statistics |
| **Playlists** | | |
| GET | `/playlists` | List playlists |
| GET | `/playlists/<id>` | Playlist detail + tracks |
| POST | `/playlists/<id>/sync` | Trigger playlist sync |
| **Video** | | |
| GET | `/video/library` | Movies or shows in the library |
| GET | `/video/library/genres` | Video genres |
| GET | `/video/search` | TMDB multi-search |
| GET | `/video/trending` | Trending titles |
| GET | `/video/wishlist` | Wishlist page or counts |
| GET | `/video/wishlist/counts` | Wishlist counts |
| POST | `/video/wishlist` | Add a movie or episodes |
| DELETE | `/video/wishlist` | Remove at any scope |
| GET | `/video/watchlist` | Followed shows / people / studios |
| POST | `/video/watchlist` | Follow |
| DELETE | `/video/watchlist` | Unfollow |
| POST | `/video/scan` | Ask for a library scan |
| GET | `/video/scan/status` | Scan progress |
| GET | `/video/stats` | Library, database, download and wishlist counts |
| GET | `/video/downloads` | Downloads (`?status=` filter) |
| GET | `/video/downloads/status` | Download status |
| GET | `/video/downloads/history` | Download history |
| GET | `/video/calendar` | Upcoming / recent releases |
| GET | `/video/requests` | Requests |
| POST | `/video/requests` | File a request |
| POST | `/video/requests/<id>/approve` | Approve |
| POST | `/video/requests/<id>/deny` | Deny |
| **Settings** | | |
| GET | `/settings` | Get settings (redacted) |
| PATCH | `/settings` | Update settings |
| **API Keys** | | |
| GET | `/api-keys` | List API keys |
| POST | `/api-keys` | Generate new key |
| DELETE | `/api-keys/<id>` | Revoke key |
| POST | `/api-keys/bootstrap` | Bootstrap first key (no key, admin only) |

### Public playlist search

`GET /api/playlists/public-search?q=<name>&source=deezer|spotify&limit=15`

Public playlists by name, from the services that can be searched without anyone's account. `source` narrows it to one. Each result has `id`, `title`, `creator`, `track_count`, `image_url`, `source` and `link`; adding one is the same as pasting its `link` into Add Playlist. A service that fails or is not set up is left out. Needs the playlist sync permission.

`GET /api/playlists/public-preview?source=deezer|spotify&id=<id>` returns the first 50 songs of one of those playlists as `{songs: [{title, artist}], total}`, so you can look before adding it.

#### Library scan: removals held back

A Deep Scan that would remove more than half of a library over 100 titles does it only when the scan is trusted: the server's own count of the library matched what was read and no title failed. Otherwise the titles stay and the removal is held. `GET /api/video/scan/status` reports each library's `prune` (`stale`, `removed`, `kept`, `reason`) and a total `kept` after a scan.

- `GET /api/video/scan/held` (admin): each held removal, `{key, table, server_source, count, existing, reason, at, titles}` with the first 25 titles.
- `POST /api/video/scan/held/confirm` (admin), body `{table, server_source}`: removes the held titles still there, and their overlay records. Database rows only; no file is touched. Answers `{removed}`.
- `POST /api/video/scan/held/dismiss` (admin), same body: keeps them for good (later scans don't hold them again; one the server lists again leaves that list). Any scan that sees a held title on the server takes it off the hold first.

### Video chapters

`GET /api/player/tracks/<type>/<id>` also returns `chapters`: the file's own chapter marks as `[{start, end, title}]` in seconds (empty when the file has fewer than two). The web player lists them in its chapter menu.

### Skip markers (intro, recap, credits)

`GET /api/player/tracks/<type>/<id>` also returns `markers`: `[{kind, start, end, source, label, confidence?, post_credits?}]`, one per kind (`intro`, `recap`, `credits`, `preview`; `commercial` spans only from an .edl). `source` says who found it, and the best one wins: `user` (set by an admin), `sidecar` (a Kodi `.edl` beside the file), `detected` (SoulSync's own analysis), `plex`, `jellyfin`, then `chapter` (a chapter named Intro, Recap or Credits). `post_credits` on credits is a scene after them, `{start, end}`. `GET /api/player/markers/<type>/<id>` returns only `{markers}`.

Each profile's player settings (`GET/PUT /api/player/settings`) carry `skip_intro`, `skip_credits` and `skip_recap` (`ask`, `auto` or `never`) and `next_at_credits` (up next counts down from the credits).

SoulSync finds the markers itself in the background: intros by matching the audio of a season's episodes (one new episode is matched against the season before), credits by the shared end song and the picture, recaps when a library asks for them. It waits while a scan runs or anyone is watching. Each library has three switches (`markers`, `markers_recaps`, `markers_write` in its options): find them, find recaps too, and save them beside each video as an `.edl` (on for a new library, off for one from before). A user's own `.edl` is read and never overwritten.

Admin routes: `GET /api/video/markers/<movie|episode>/<id>` (every file's markers, each source's answer, what was removed, the analysis state), `PUT` the same path `{kind, start, end, file_id?, scope?: "file"|"season"}` to set one, `DELETE ?kind=&file_id=` to remove one for good, `POST .../reset {kind, file_id?}` to go back to automatic, `POST /api/video/markers/find {show_id, season?} | {movie_id} | {episode_id}` to look now, `GET /api/video/markers/status` and `POST /api/video/markers/settings {enabled?, when?: "idle"|"night"|"always"}`.

### Live TV (`api/live.py`)

Admin source/channel management and shared-tuner HLS playback for HDHomeRun tuners, M3U playlists, and XMLTV guides:

- `GET /api/live/sources` — list configured HDHomeRun, M3U, and XMLTV sources.
- `POST /api/live/sources` (admin) — add a source `{kind, name, url, tuner_count?, device_id?, device_auth?}`.
- `DELETE /api/live/sources/<source_id>` (admin) — remove a source and its channels.
- `POST /api/live/sources/<source_id>/refresh` (admin) — refresh a source's channels or EPG programs.
- `POST /api/live/hdhomerun/discover` (admin) — discover HDHomeRun tuners on the LAN via UDP 65001 (or probe an explicit `{host}`).
- `GET /api/live/channels` — list the live channels this profile may watch (`?all=1` includes hidden channels). Each has `logo` and `logo_source` (`custom`, `playlist` or `guide`: an admin's own logo, then the playlist's `tvg-logo`, then the XMLTV channel icon; `null` when there is none) and `groups` (the playlist's `group-title`, split on `;`). The answer also has `groups`, every group this profile sees with its channel count.
- `PATCH /api/live/channels/<channel_id>` (admin) — update `enabled`, `custom_name`, `guide_number`, `epg_id` or `custom_logo_url` (an `http(s)` address or a `data:image/…` one; `""` puts the playlist's or guide's logo back). A bad logo address is refused with 400.
- `GET /api/live/programs` — list EPG programs in a time window (`?start=&end=&channel_ids=`), filling gaps with 1-hour placeholders. Each airing carries what the guide feed says: `is_live`, `is_new`, `is_repeat` (marked previously-shown and not new), `is_premiere`, `video_quality` (`SD`, `HD`, `UHD` or null), `rating`, `categories` and `description`; a mark the feed leaves out is false or null, never guessed. Placeholders have no marks and no category.
- `GET /api/live/group-access` (admin) — which channel groups each permission template and profile may watch (#2696): `{rules: {templates: {id: {allow, deny}}, profiles: {...}}, groups, channels, templates, profiles}`, each template and profile with `sees` (how many channels it leaves) and each profile with `rule_from` (`profile`, `template` or null). A rule with any `allow` keeps only those groups; `deny` always wins; a profile's own rule replaces its template's; no rule at all sees every channel. Applied to channels, programs, tuning, the stream, heartbeat, time-shift and diagnostics: a channel outside the rule answers 403.
- `PUT /api/live/group-access` (admin) — save `{rules}`; answers as the GET does, so the counts update.
- `POST /api/live/tune/<channel_id>` — start or join the shared HLS relay for a channel (`{viewer_id?}`), enforcing per-source tuner limits.
- `POST /api/live/heartbeat/<channel_id>` — keep a viewer's lease active (`{viewer_id}`).
- `POST /api/live/leave/<channel_id>` — release a viewer's lease (`{viewer_id}`), tearing down the ffmpeg relay when the last viewer leaves.
- `POST /api/live/convert/<channel_id>` — the player got sound but no picture: convert the channel for everyone on it, once. `{converted, reason, ready}`; `reason` is `no_video` (radio), `already` (converting already), `always_copy` (the admin set Video to always copy) or `no_session`. In Auto each channel's video is read from ffmpeg's own report and kept: only 8-bit progressive H.264 is copied, MPEG-2, HEVC, 10-bit and interlaced video is converted; a channel not seen before is copied and switched to converting before its first playlist if it needs to be.
- `GET /api/live/sessions` (admin) — the relays running (viewers, mode, why, encoding speed, falling behind) and the last 20 stopped and why. A viewer is a paired device, a browser tab (the `X-SoulSync-Client-Id` header) or else an address; a viewer who tunes another channel leaves the last one, one not heard from for 45 s has gone, and a channel nobody is on stops 20 s later.
- `GET /api/live/stream/<channel_id>/<filename>` — serve the live HLS manifest and `.ts` segments.

### Multi-Client & Per-Library Download Routing (`api/download_clients.py`)

Manage multiple simultaneous torrent/usenet client instances and per-library routing overrides across Movies, TV Shows, Music, Audiobooks, and custom video libraries (#2336):

- `GET /api/download-clients/instances` — list configured torrent and usenet client instances (global default + named instances, secrets masked).
- `POST /api/download-clients/instances` — create or update a named torrent or usenet client instance (`{kind, id, name, type, url, username?, password?, api_key?, category?, save_path?, completed_path?, start_torrents?}`).
- `DELETE /api/download-clients/instances/<kind>/<client_id>` — remove a named client instance.
- `POST /api/download-clients/instances/<kind>/<client_id>/test` — test connectivity for a specific client instance.
- `GET /api/download-clients/routing` — list per-library download routing overrides and effective resolved values.
- `PUT /api/download-clients/routing/<library_key>` — save per-library overrides (`torrent_client_id`, `usenet_client_id`, `torrent_category`, `usenet_category`, `torrent_save_path`, `completed_path`, `prowlarr_indexer_ids`, `download_source_priority`).
- `DELETE /api/download-clients/routing/<library_key>` — reset a library back to global defaults.
- `GET /api/prowlarr/indexers` lists Prowlarr's indexers with their `priority` (1 to 50, 1 first), in Prowlarr's order. `POST /api/prowlarr/indexers/<id>/priority` (admin) sets one, `{priority}`, in Prowlarr itself. Between two otherwise equal releases the one from the lower priority number wins (#2858).
- Jackett (#2860): settings `jackett.url`, `jackett.api_key`, `jackett.priorities` (`{indexer slug: 1-50}`); `POST /api/test-connection {service: "jackett"}` tests it. `GET /api/prowlarr/indexers` lists Jackett's torrent indexers too, each with `source` (`prowlarr` or `jackett`). A Jackett indexer's `id` is a stable number at or above 1000000000 made from its slug, so it works in `prowlarr.indexer_ids` and a library's `indexer_ids` like a Prowlarr id; setting its priority stores it in `jackett.priorities`, since Jackett has none of its own. Torrent searches ask both managers when both are set up and keep one's results if the other fails.

### Video grab limits (`core/video/acq_guard.py`, #2838, admin only)

What stops a wished movie or episode grabbing forever. Every automatic grab (the wishlist runs, RSS sync, the next-release retry) goes through it; a search you start skips the waits and the breaker.
- Each wished movie or episode gets 5 downloads (`video_wish_attempts`, survives restarts). After a grab the next automatic one waits 2 hours, then 4, 8 ... up to a week. A wish out of downloads stops with a reason (`video_wish_stopped` rings the bell once) until you search it yourself or reset it. A season pack counts for each of its episodes. A download that lands clears its items.
- Every release grabbed for a wish is kept (`video_wish_blocklist`, by info hash and by release name) and never grabbed for that wish again.
- Breaker: 20 automatic grabs in 60 minutes pauses automatic video grabs for 12 hours or until resumed (`video_downloads_paused` rings the bell; stored in `video_settings` `video_acq_breaker`).
- A torrent or usenet download that finished but whose files weren't found or placed by the stall timeout is `import_failed` and parked (`video_import_parked`): its items aren't searched while it waits, and its import is tried again 1, 4 and 12 hours later before anything else is grabbed. Placing it by hand or removing the row lets go of it. An episode is also never searched while a season pack of its season downloads.
- `GET /api/video/downloads/guard`: `{paused: null | {paused_at, until, reason, count, window_min}, wishes: [{wish_key, attempts, budget, last_grab_at, next_try_at, stopped_reason, stopped_at, blocked_count}], parked: [{download_id, title, release_title, status, retries, max_retries, next_retry_at, last_error}], limits: {budget, breaker_max, breaker_window_min, breaker_pause_hours}}`. A `wish_key` is `movie:<tmdb>`, `movie:<tmdb>:<library>`, `episode:<show tmdb>:<season>:<episode>`.
- `POST /api/video/downloads/guard/resume` lifts the breaker. `GET /api/video/downloads/guard/blocklist?wish_key=` lists the releases grabbed for one wish (`{items: [{entry, release, reason, created_at}]}`). `POST /api/video/downloads/guard/reset` `{wish_key, clear_blocklist?: false}` gives a wish a fresh budget.
- The disk guard counts what's still downloading: the library drive's free space less the bytes the running downloads still have to write, less this release, against `min_free_disk_gb` (0 still turns the guard off).
- qBittorrent: an add it answers with `pending_count` (it is fetching the .torrent from the indexer URL itself) or doesn't answer at all is accepted, not refused. Each URL add carries its own tag (removed once the torrent is found); until the torrent exists the download's ref is `tag:<tag>` and it is tracked by that tag, so the next release is never added next to it.

### Games (`api/games/`, all under `/api/games`)

The games side keeps its own database (`games_library.db` in the data folder, `GAMES_DATABASE_PATH`). Play is server-hosted: each session runs one native game host (`services/emu_host`) that streams over WebRTC.

**Setup and library**
- `GET /setup`, `POST /settings` — what's configured, and the games settings (folders, region preference order, disc format, session limit, sources, and how a game plays: `stream_resolution` 720/1080/1440 with its bitrate 8/15/25 Mbps, `remote_play_quality` `auto`/`standard` 15 Mbps/`high` 30 Mbps/`max` 50 Mbps for LAN remote play, `remote_play_fps` 60/90/120 and `remote_play_resolution` 0 (what each screen has, up to 4K)/720/1080/1440/2160 (the most a gaming PC is asked for), `remote_play_hdr` and `remote_play_surround` (on by default, for a screen and speakers that take them), `enhanced_graphics` (3D cores render above native, matched to the stream), `console_intro` (the console's start-up intro, not fast boot)). The games db defaults beside the music db (`DATABASE_PATH`) when `GAMES_DATABASE_PATH` isn't set; the Docker image sets it to `/app/data/games_library.db`. So do the video, audiobook and player databases, the encryption key and every backup: one data folder, and files an older version left in the app folder's `database/` are moved into it at start (see the README, Where your data lives).
- `GET /library` (`?q=&system=&owned=&page=&per_page=`), `GET /library/<game_id>` — the catalog (DAT entries) and one game with its ROMs, ownership and art. A game shown before a metadata provider is set up is enriched once one is.
- `GET /search` (catalog + IGDB), `GET /browse`, `GET /console/<system>`, `GET /company/<ref>`, `GET /title/<system>/<title_id>`, `GET /player/catalog`.
- `POST /import` / `POST /import/scan` `{folder, system, background?, reuse?}` — file every DAT-verified dump from a folder, or preview it. With `background: true` the preview is a job (`202 {job_id, status, phase, processed, total, elapsed_s}`): follow it with `GET /import/scan/<job_id>` (the `preview` comes with `status: done`) and stop it with `POST /import/scan/<job_id>/cancel`. The same folder + system joins a running scan; `reuse` also returns one that finished in the last 10 minutes. A file's hashes are kept while its path, size and modified time are unchanged, so a rescan reads only what changed. Scans never open artwork, video, manual or NAS metadata files (`scan_exclusions` in settings adds folder names, path globs and extensions). `GET /import/unverified`. Fires the `games_rom_imported` trigger.
- `POST /platforms/detect` `{root}` — the platform folders of a Batocera / RomM / EmulationStation collection, each with the console it maps to (`mapped`, `ambiguous`, `unsupported`, `unknown`, `skipped`). `platform_folder_map` in settings holds the older global choices (`""` skips a folder); a saved collection keeps its own (below).
- `POST /library/index-in-place` `{root}` — record a collection's verified roms where they sit, read-only (inside zips and 7z too). The folder's saved collection is made if needed and indexed as a durable job (below). Those files are never written: delete only forgets them, redownload is refused, upgrades and CHD conversion skip them, a zipped rom is unpacked into SoulSync's own cache to play, and a multi-disc playlist is written there too. Indexing again drops records whose files are gone.
- `POST /dats/sync` `{system?}` or `{systems: [..] | "all", background: true, force?}` (a durable job, `GET /dats/sync/<job_id>` or `GET /jobs/<job_id>`, one row per console with `games` (DAT entries) and `titles` (the count the Import header adds up: a multi-disc game once); a failure never stops the others; one sync at a time), `POST /dats/readiness` `{systems}` (per console, once each: `ready`, `missing`, `outdated` (over 180 days since its last sync) or `unsupported`, with `titles`), `POST /enrich`, `POST /enrich/<game_id>`, `GET /enrichment/status-all`, `GET /art/<key>`.

**Collections and jobs** (admin)
- A collection is a folder indexed where it sits, saved with its own per-folder choices (one per folder; Windows paths compare case-insensitively): `GET /collections`, `POST /collections` `{root, name?}` (one per resolved folder; a new one starts from the global `platform_folder_map`), `GET|PATCH|DELETE /collections/<id>` (`PATCH {name?, root?, folder_map?: {folder: code | "" | null}}`, `root` and `folder_map` refused with `409` while it has a running, paused or interrupted job: a code maps a folder, `""` skips it, `null` returns it to the preset; `DELETE` forgets the saved choices only, never a record or a file, and is refused while it has an active job). Each collection comes with its `folders` (from the last look), `systems`, `available`, `active_job` and `last_job`.
- `POST /collections/<id>/detect` — look at its folders again without hashing, in the background: answered when done within 20 seconds, else `202 {looking: true}` and followed with `GET /collections/<id>/detect`; a look already running for that collection answers `409` (never a second walk). The look reports per folder `files` (game candidates) and `bytes`, `meta_files`, `content` (`games`, `metadata`: only gamelists / docs / artwork, `empty`, `error`: can't be read) and `errors` (unreadable sub-folders); NAS and OS metadata (`@eaDir`, `@SynoEAStream`, `.DS_Store`, ...) isn't counted at all. `change` is `new` or `missing` against the last look. A root that can't be reached answers `available: false` and keeps the saved folders and choices. Also `access` `{exists, readable, writable, read_only}`.
- `POST /collections/<id>/index` `{folders?}` — `202`, the job. One active job per collection: a running one is returned, a paused or interrupted one is resumed. `folders` limits it (a retry). Refused (`400`) while the folder can't be reached.
- `GET /jobs` (`?kind=index|dat_sync&collection_id=&active=1|0&limit=`), `GET /jobs/<job_id>` (with `report`), `POST /jobs/<job_id>/pause|resume|cancel`. Every job has `job_id, kind, title, collection_id, state (running, paused, interrupted, done, cancelled, failed), phase, started_at, finished_at, elapsed_s (paused time not counted), progress, summary, can_pause, can_resume, can_cancel`. An index job's `progress` has `files_total/done`, `bytes_total/done`, `current {folder, system, file, index, of}`, `eta_s` (null until a minute of steady work and 2% done) and a row per console (`state`, files and bytes, `verified`, `new`, `already`, `updated`, `unverified`, `failed`, `playlists`, `games`, `disc_sets`, `reused`); `summary` totals them with `skipped_folders`, `unsupported_folders` and `forgotten`; the `report` adds per console the reasons and up to 60 example files, and the folders left out with why. Jobs live in the games database: a restart leaves a running job `interrupted`, resumable. A batch's records, file hashes and checkpoint are one transaction. Resume, cancel and pause are compare-and-set, so a racing resume can't revive a cancelled job, and a cancel or resume that lands while a pause is being written is carried out. Records whose file is gone are forgotten only under a console folder that was fully read: a folder listing no files while records point into it, or more than half of its records gone at once, forgets nothing and reports `missing` with "is it mounted?"; a folder with unreadable sub-folders is `partial` (`walk_errors`) and forgets nothing; a file whose existence can't be checked (EACCES, EIO) is kept. Pause stops at the next file after writing the batch in flight; resume keeps finished consoles whose files and catalog haven't changed and carries on after the last checkpointed file (an earlier file that changed is checked again). The last 40 finished jobs are kept.

**Finding and downloading**
- `POST /search/files` `{query, system, sources?, game_id?}` — search Prowlarr (torrent/usenet) and Soulseek. Needs `games.get` on Auto-approve, as `/search/grab` does. With a catalog `game_id` the game's own system is searched whatever `system` says. Results are ranked: a file named like a DAT entry of the game first, then the region preference order, disc format, and source health. A numbered sequel must carry its number (2 or II), a disc system never takes a cartridge file, a No-Intro set or a file too small to be a disc image, and a file that already failed verification for the game is refused.
- `POST /search/grab` `{ref_key, system, title, game_id?}` — grab one result. A result found under another system than the game's is refused (`"Search again"`).
- `GET /downloads`, `POST /downloads/<id>/retry` `{delete_files?: false}` (try another release: an active download is stopped, its release blocklisted for the game and the next candidate grabbed, with no attempt cap; its data is kept unless `delete_files`; a failed one retries from the next untried candidate), `GET /downloads/blocklist` `?game_id=` (blocked releases, stalled or skipped by you, still listed after Clear failed: `{releases: [{id, game_id, game_name, release_title, source, reason, skipped_by_user, created_at}]}`), `POST /downloads/<id>/allow-again` (a release given up on may be grabbed again), `POST /downloads/blocklist/clear` `{game_id}` (every stalled release of a game; a failed checksum stays refused), `POST /downloads/<id>/keep-waiting` `{hours?: 6}` (not given up on as stalled until then; its clock starts again after), `POST /downloads/<id>/cancel` (stops the torrent or the slskd transfer too), `DELETE /downloads/<id>`, `POST /downloads/clear-failed`, `POST /downloads/poll`, `POST /downloads/seeding/sweep`. Each download carries `attempt`, `blocklisted` and `stall` (`null`, or `{kind, text, attempt, snoozed, can_snooze}`: `kind` is `no_metadata`, `no_peers`, `client_stalled`, `slow`, `too_long`, `peer_queue`, `no_progress`, `queued` or `paused` (held by the client), or `gave_up`; `text` is the plain words, like "No peers for 32 min, trying another release in 13 min" or "Stalled, tried 3 releases").
- Wish limits (`core/games/acq_guard.py`): each wish has `grab_count` against a budget of 8 downloads; past it the wish goes to `not_found` with `stopped_reason` and is skipped by the scheduled run until reset (`games_wish_stopped` rings the bell once). `game_wish_blocklist` keeps, per wish, every ref that failed (`ref:`), the checksum a failed file had (`sha1:`, a record of what it was), and a Soulseek peer after 3 failures (`peer:`); refs and peers are never grabbed for that wish again, across restarts. One download per wish at a time; a ref already downloading for any row isn't started twice. Breaker: 30 grabs in 10 minutes pauses every games grab (scheduled, retry, Search) and rings `games_downloads_paused`; stored in `game_settings` `acq_breaker`. A `not_found` wish waits `2^(misses-2)` hours after two empty searches (cap 168) on top of the age schedule, upgrades included; overlapping wishlist runs skip (`busy`). `GET /downloads` adds `guard` `{paused, reason, paused_at, limit, window_min, recent_grabs}` and `wishes` `[{wishlist_id, game_id, game_name, system, status, monitored, attempts, budget, search_misses, stopped_reason, stopped_at, last_result, last_searched_at, blocked_count, active_count}]`. `POST /downloads/resume` (lift the breaker), `GET /downloads/wishes/<id>/blocklist` (`{entries: [{id, kind: ref|sha1|peer, label, reason, created_at}]}`), `POST /downloads/wishes/<id>/reset` `{clear_blocklist?: false}` (a fresh budget; `not_found` goes back to `wanted`), `POST /downloads/wishes/<id>/loop-cleanup` `{cancel?: true}` (cancels the wish's queued and active downloads, then reports `{active, cancelled, downloads, rewritten: [{file, times}], duplicates: [{sha1, files}], slskd_leftovers: [{file, size}], slskd_leftover_bytes}`; it deletes nothing). A forced search (`Search now`) resets a stopped wish. All admin only.
- Every download is checked against the DAT before it's filed. A file that verifies as the same edition in another region the wish takes (its effective regions) is filed under that entry and fulfils the wish. Another edition (different revision or release tags) is filed only when that entry is itself wished (monitored, wanted, not owned, not stopped), and counts as a miss for this wish; otherwise it's refused, its ref and sha1 blocklisted for the wish and, for Soulseek, the file it downloaded removed from the slskd folder (only a file inside it, modified since the download started, that no other active row shares). Another game is refused. A copy identical (sha1 and size) to an owned file is recorded, never rewritten. Search rejects another edition of the wish's entry, PC releases for consoles (`PC game`, scene groups, `v1.0.7.0` versions, `.exe`), and PS3/PS4/PS5/Xbox 360/Xbox One releases without a platform marker or the DAT name. Soulseek `Completed, Rejected` and errored transfers count against the ref and the peer; a transfer left from an older request (its `requestedAt` before the row) is ignored. Stuck downloads (`core/games/stall.py`), on a clock stored with the row in wall-clock time (a restart doesn't reset it): a torrent with no metadata for `stall_metadata_minutes` (20), or with no seeds and no peers (the client's stalled state counts only then), or too slow, for `stall_dead_minutes` (45). Too slow is the average speed since its last good 10-minute stretch under `stall_min_kbps` (1), so a trickle can't reset the clock; a torrent with peers and bytes arriving above that floor is never too slow. `stall_max_eta_days` (0 = off, the default; never a set pack) adds an ETA limit. A torrent queued or paused in its client holds the clock. Soulseek: 30 min in a peer's queue, 15 min without progress; usenet: 2 h. Downtime never counts: `last_checked_at` is stored each look and a gap over 5 min moves the clock on by the gap; nothing is given up in the first 10 min after a start, nor in the hour after the upgrade that adds the columns (`stall_grace_until`), and at most 3 per poll. A row with no clock (from before, or switching between the byte and percent rules) starts it at that look; only a magnet with no metadata and no bytes since the client added it is judged from its added-on time. A stuck download is claimed once (a route and the monitor can't both act; the monitor's writes only touch rows still active), removed from the client, blocklisted for the game (`blocklisted`, kept when cleared from the list) and the next candidate tried. Its data is deleted only for a dead release (no metadata, no peers) that nothing else holds: not adopted (the grabber adopts a torrent the client already has), not another games download's `client_ref`, not a video download or a music seed grab; slow ones keep their data. After `stall_max_attempts` (5) stuck releases for a wish (counted since it last waited), or none left, the wish goes to `not_found` with "Waiting for a new release: ..." (the `games_download_failed` trigger fires once) and the scheduled search tries again. The five `stall_*` settings are in `GET /setup` `acquisition` and `POST /settings` (0 turns a rule off). Triggers: `games_download_verified`, `games_download_failed` (every source tried, or waiting for a new release).

**Wishlist and watchlist**
- `GET/POST /wishlist`, `PATCH/DELETE /wishlist/<id>`, `POST /wishlist/<id>/search` (now, always), `POST /wishlist/search-all` `{system?, background?}` (with `background: true` it answers `202 {started, busy, paused}` at once and the search goes on by itself, `busy` when one is running; else the summary when it's done), `POST /wishlist/cleanup`, `DELETE /wishlist/clear`. The scheduled pass backs off on a game it hasn't found: hourly its first day, every 6 hours its first week, then daily. Trigger: `games_wishlist_processed`.
- `GET/POST /watchlist`, `PATCH/DELETE /watchlist/<id>`, `POST /watchlist/scan`, `POST /watchlist/<id>/scan`, `GET/PUT /watchlist/config`, `POST /watchlist/config/reset`. A watch matches whole words (publisher "EA" isn't in "Team17"). Trigger: `games_watchlist_scan_completed`.

**Playing**
- `POST /sessions/start` `{game_id, client_kind?, instant_resume?}` — start (or Instant Resume) a session as the signed-in profile; `profile_id` in the body counts only for an admin. Starting a game this profile already has running returns that session, and resumes it when it was paused. At the session limit it answers `429` `{code: "concurrency_limit", sessions: [{id, game_name, started_at, mine, can_control}]}` so the page can offer Park or End. A missing core answers `{code: "core_missing", core_id}`. A game that didn't start answers `503` `{code: "no_host" | "no_core" | "needs_3d" | "host_failed", error}` with the game host's own words, and leaves no session behind: the next start tries again. It answers when the game is up: a second or two, a minute at most on a slow disk, three for a PS3 game, and longer for one that's unpacked from a zip or 7z first, so don't give up early. `resumed_from` says what it went on from: `instant_resume`, `sram` (its in-game save), `sram_after_core_update` or `cold_boot`, and `toast` what to tell the player about it, when there's something. An in-game save made after the last Instant Resume (the game crashed, or the server stopped, before it could keep its place again) wins over it, and a game that crashes twice going on from its Instant Resume starts without it: that state stays among the game's save states.
- Watching needs only `games.watch`, which every profile has unless the admin turns it off (it doesn't need `games.access`): `GET /sessions` lists the live games a profile may watch, leaving out any its age rating rules out, and `/watch/join` answers `403` `{code: "rating_restricted"}` for one. Paired devices (the app, the TV app, Roku) may call the catalog, art, favorites and every session route below as their profile.
- `GET /sessions`, `GET /sessions/<id>` (`stopped` is why the game stopped by itself, a crash, a "Quit" in the game or a restart of SoulSync, and `null` while it runs or however else it ended); `POST /sessions/<id>/end` and `/park` (its host or an admin; `{left_early: true}` on park is for a player who was gone before the start answered: the game stays when another press of Play came to it meanwhile), `/pause`, `/resume`, `/disc`, `/load-state`, `/insurance/restore` (also whoever is driving; `409` `{code: "not_running"}` from `/resume` and `/save-state` once the game has no host; `/load-state` takes `{state_id}`, or `{slot}` for the quick save in it: `404` when the slot is empty, `409` when the game didn't take it); `/input`, `/save-state`, `/telemetry`, `/help`, `/preflight/*`, `/idle-check`, `/coop/join|leave` (`{local: true}` on join is another controller on the host's own screen: it answers `{slot}`, 2 to 4, and that player's input goes over the host's data channel under that slot; `400` when the game has no seat for it; leave with `{slot}`; several devices or browsers on one profile are a player each, the seat in `slots` whose `here` is `true` is the one asking, and a device that asks again gets the seat it has; one whose connection dropped is back in its seat when it connects again, as long as nobody took it; with an API key a profile gets one seat, its clients can't be told apart), `/watch/join|leave`, `/chat`.
- The stream: input goes on the data channel the moment it changes (`{slot, buttons_mask, axes, seq, epoch}`, a 50 ms heartbeat for loss). Each frame that read new input answers `{type: "frame", slot, seq, rtp}` (its RTP timestamp), which is how the players measure press to screen. A client reports `{type: "net", loss_pct, rtt_ms}` once a second (`loss_pct`: packets lost after NACK, not NACK requests) and the host sends at a lower bitrate under heavy loss or a growing round trip, holds through light loss, climbs back quickly to the rate that last worked, never past the configured one or under 300 kbps. When a link shrinks at once (over a quarter lost, or a tenth with a high round trip) it goes straight to a little under what still arrives, and with one player on the stream it holds the picture until the queue is gone (half a second at most) and then sends a keyframe. NVENC, x264 and Quick Sync change the bitrate as they run; AMF, VA-API and VideoToolbox are opened again for it, so they do it in fewer, larger steps (`SOULSYNC_EMU_DYNAMIC_HW_REOPEN=0` keeps them on one bitrate). The host streams at two thirds of the height while the link stays under 1.5 Mbps (half the height at half the frame rate under 700 kbps). A new peer starts the controller fresh, and a high round trip with far less arriving than sent re-bases the round trip instead of cutting (a new path, not a queue). A spectator's HLS sound fills a stall with silence so it stays with the picture; past 10 s the playlist starts again after a discontinuity. Keyframes go out only for a new viewer or a receiver's PLI/FIR (intra refresh on NVENC and x264, a regular keyframe only while someone watches over HLS); the host sends RTCP sender reports and the playout-delay extension (0) so a receiver renders at once and can line sound up. `/telemetry` keeps only numbers it knows, clamped to a sane range (`rtt_ms`, `decode_ms`, `jitter_ms`, `packet_loss_pct`, `fps`, `bitrate_kbps`, `frames_dropped`, `freeze_count`, `input_latency_ms`, `input_latency_p90_ms`, `audio_buffer_ms`, `video_buffer_ms`), and its `host` answer adds `bitrate_kbps`, `bitrate_ceiling_kbps`, `bitrate_fixed` (this encoder can't change it), `keyframes_sent`, `keyframe_kb`, `intra_refresh`, `audio_gaps`.
- `GET /sessions/<id>/webrtc/ice-config`, `POST /sessions/<id>/webrtc/offer` `{sdp, type, audio_sync?}` (`audio_sync: false` puts the sound in a stream of its own so a receiver never holds the picture back for lip sync; the Android app asks for it; the answer's `input_version` is the newest input the host reads: `2` is the 26-byte packet with how far each trigger is pulled, `3` also takes keys, mouse buttons and touches as `{type: "presses", log: [{n, …}, …]}`, each the single message with a number, counted up from 1 on a connection. A client says the last ones again with each new one and a few times after it, and every number counts once, in order: a lost message loses no press. Version `4` also accepts one or two earlier 26-byte snapshots appended to the current v2 packet. Append recent digital transitions oldest first, with the same slot and epoch. Process missing sequence numbers before applying the current snapshot. The web player retains up to 40 ms of history. Players may send `{type: "video_refresh"}` to request a rate-limited keyframe. A host without the field reads only the first packet) (`503` `{simulated: true, reason: "no_host" | "no_core" | "needs_3d" | "host_failed", error}` when the session can't stream, with the host's own words; `ice-config` carries the same `reason` and `unavailable_reason` when `native_host` is false), `POST /sessions/<id>/webrtc/ice`; watchers: `GET /sessions/<id>/hls/index.m3u8`.
- Streaming through Docker's bridge network (#2852): the Games settings fields `stream_udp_ports` (`"50000-50019"`, ports 1024 to 65535, at most 1000 wide; blank or invalid saves `""`) and `stream_advertise_address` (an IPv4, else `""`), with the env vars `SOULSYNC_GAMES_UDP_PORTS` and `SOULSYNC_GAMES_ADVERTISE_ADDRESS` filling a blank setting. `play` in the setup answer carries both as saved plus `stream_udp_ports_effective` and `stream_advertise_address_effective`. With a range set the game host streams from those ports, and the answer from `webrtc/offer` (and a watcher's `watch/rtc` offer) gains a copy of each host candidate in the range on `stream_advertise_address`, or on the IPv4 the request reached SoulSync at. With no range, when every host candidate is a Docker bridge address (172.16.0.0/12) the device can't reach, the answer carries `network_hint`: the fix in plain words, which the player shows if the connection fails.
- When SoulSync stops or restarts (a docker stop or update, Ctrl+C, and on Windows its window closed or the PC shut down, which leave it about 5 s), every running game keeps its place first: its Instant Resume and its own save, all at once and in 7 s at most. The session ends with `stopped`: `"SoulSync was restarted while you were playing."`, and starting the game again goes on from there. A start that comes while SoulSync is stopping or still starting answers `503` with `Retry-After`: ask again then, the players do that by themselves. They also ask again when a proxy in front gives up on a long start (`504`, `524`): that joins it. A session whose server was killed without that ends when the next one starts, with the same words. While any session runs, a pass every 30 s keeps one with a connected stream alive, parks one nobody has been on for 3 minutes (Instant Resume saved), and ends one whose host stopped. A viewer who hasn't asked for the picture in 90 s stops counting. The game host writes battery saves to disk while the game runs (2 s after the game stops writing, at least every 30 s), and the scheduled backup copies each save that changed, keeping the newest 30.
- `GET /saves/<game_id>` (`{kind, note, sram, states, backups, …}`: `kind` is `"battery"`, a memory `"card"` of the game's own, or `"console"` when the console keeps all its games' saves in one place and there's no file of this game's to show; `note` says it in words), `POST /saves/<game_id>/backup`, `POST /saves/backups/<id>/restore` (`409` `{code: "save_in_use"}` while the game runs; the save it replaces is backed up first, and an Instant Resume state becomes a save state called `Before the restore`, so the next start plays the restored save), `DELETE /saves/states/<id>`, `GET /continue-playing`. Trigger: `games_save_backed_up`.

**Cores, BIOS and the game host (admin)**
- `GET /cores` (`?system=`), `POST /cores/<core_id>/install` (from the libretro buildbot, or the project's own release; an address in the body is ignored), `DELETE /cores/<core_id>` (`409` while a game runs on it). A core is `{core_id, display_name, systems, status (missing, installed, update_available), size_bytes, vulkan, host_vulkan, ...}`: `vulkan` is `required` (Xenia Edge), `preferred` (RPCS3, xemu: OpenGL otherwise) or null, and `host_vulkan` whether this server's game host renders through Vulkan (null for a core that doesn't ask). The PS3 (`ps3`), Xbox (`xbox`) and Xbox 360 (`xbox360`) are console codes like any other on every games route; `GET /bios`, `POST /bios/upload`, `POST /bios/organize`; `GET/POST /overrides/<game_id>`; `GET/POST /permissions/<profile_id>`; `GET/POST /controllers`; `GET /clients`.
- `GET /host` — the game host: `{installed, path, fingerprint, installed_fingerprint, outdated, can_install, download_url, vulkan}`, `vulkan` whether it renders through Vulkan (asked once per host build). `POST /host/install` (a Windows x64 server) downloads the host built for this server's own source (CI release `emu-host-<fingerprint>`, `.github/workflows/emu-host-windows.yml`), checks its sha256, and swaps it in (`502` with the reason on failure; a running game must end first). Docker images have the host built in.
- `GET /tools/audit` (`?verify=1` reads every owned file again; admins only), `POST /tools/file-check` (`?system=`, admin: the same check in the background), `GET /tools/file-check` (how far it is, then its result: `{status, done, total, result: {healthy, hash_drift, missing_on_disk, unreadable, ..._count}}`), `DELETE /tools/file-check` (stop it), `GET /tools/1g1r`, `GET /tools/duplicates`, `GET /tools/chdman`, `POST /tools/chdman/install`, `POST /tools/chd/<game_id>`, `POST /tools/migrate`; `GET /dashboard`; `GET /automations/blocks`.

**Existing metadata, sources and locks (admin, #2776-#2781)**
- `GET /metadata/migration` — overview: a migration saved for later, recent jobs, `gaps` `{owned, needs_online, complete}`, the source `priority`, media used in place, path remaps, RomM settings (no secrets).
- `POST /metadata/migration/discover` `{layout: "batocera"|"esde", root, gamelist_root?, media_root?, platform_map?}` — the gamelists a collection has, one row per console with the SoulSync console it maps to.
- `POST /metadata/migration/preview` — a background job (`202 {job_id, status, phase, processed, total, elapsed_s, result}`). Gamelists: `{source: "gamelist", layout, root, gamelist_root?, media_root?, media_roots?: [..], remaps?: [{from, to}], platform_map?}`. RomM: `{source: "romm", platforms: [{id, system?}], media_roots?, remaps?}` (uses the saved RomM settings). Every record is matched to a game SoulSync already owns by a verified file: by path (zips too), an `.m3u`'s discs, a folder, or a checksum of an owned game. Nothing is written, no game is created and a match never confers DAT verification. `result`: `counts` (`matched`, `duplicate`, `ambiguous`, `not_in_library`, `missing_path`, `inaccessible` (folder unreadable, an offline mount), `unsupported_system`), per-field and per-media actions (`fill`, `replace`, `same`, `keep_locked`, `keep_curated`, `keep_better`; media `add`, `replace`, `unresolved`), `media_status`, `unresolved_media`, `conflicts`, `needs_online` (games still missing something after the import), `complete`, `systems` (with per-console errors such as a RomM connection failure).
- `GET /metadata/migration/jobs/<id>` (progress), `POST .../cancel`, `GET .../rows?status=&conflicts=1&offset=&limit=` (≤500 a page: each record's path, match, game, candidates, field plans, media checks, `needs_online`).
- `POST /metadata/migration/jobs/<preview_id>/apply` `{mode: "fill_gaps"|"import_only"|"scrape"|"defer", fields?, media_kinds?, media_mode?: "reference"|"copy", replace?: true, overrides?: ["<game_id>:<field>"]}` — a job. `fill_gaps` imports, then asks IGDB / ScreenScraper only for what's still missing; `scrape` skips the import and scrapes the matched games; `defer` saves the setup and writes nothing. Locked and hand-edited values are kept unless listed in `overrides`. `replace: false` only fills empty fields. Reruns update the same games and media references (no duplicates); source files are never written.
- `GET /metadata/gaps?system=`, `POST /metadata/fill-gaps` `{system?}` (a job) — owned games still missing a description, genre, date, company, box art, screenshot or title screen, and asking online only for those. A field or art kind the sources were asked for and had nothing for is left out for 30 days.
- `GET/POST /metadata/priority` `{order: ["gamelist", "romm", "online"]}` — which source wins after hand edits (always first). A lower source only fills empty fields.
- `GET /metadata/<game_id>/fields` — each field and art kind with `value`, `source` (`user`, `gamelist`, `romm`, `igdb`, `screenscraper`, `libretro`), `locked`, and for media used in place `in_place` and `status`. `POST` `{field, value?, lock?}`: a `value` is a hand edit (source `user`), written even over a lock (the explicit override); `lock` sets or clears the lock. Fields: `name`, `summary`, `genres`, `release_date`, `developer`, `publisher`, `rating`, `age_rating`, `max_players_offline`, `art:<boxart|screenshot|title_screen|marquee|fanart|backcover|video|manual>`.
- `POST /metadata/locks` `{game_ids: [..] | scope: "imported"|"system", system?, fields: [..] | "all", locked}` — bulk protect. Locks hold on every write path (database triggers), so imports, re-indexing and online refreshes keep a locked value.
- `GET/POST /romm` `{url, username, password?, api_token?, library_path, resources_path, platform_map, clear_credentials?}` — RomM settings. The password and token are write-only and stored encrypted; a blank one keeps the saved one. `POST /romm/test` (the same fields, tried before saving) → `{ok, version, platforms, roms}` or `{ok: false, error}`. `GET /romm/platforms`. Requests go only to the saved RomM address, never follow redirects, and time out; RomM accepts a username and password (Basic) or an API token (`rmm_...`, needs `roms.read` and `platforms.read`).
- `GET /media/<key>` (signed in, paired devices too; videos and manuals need Games access, pictures follow the art rules) — a picture, video or manual used in place, served only while a game's art still points at it: resolved only inside a configured media folder (no `..`, no symlink out), `503` while its folder is offline (the reference is kept). Art used in place appears in every `boxart_url` / art `url` as `/api/games/media/<key>`. `GET /media/summary`, `POST /media/verify` (check every reference again: `ok` / `missing` / `offline`), `POST /media/roots` `{remaps?: [{from, to}], roots?: [{id, path}]}` (a folder's new mount point; its references follow).

## Plugins (`api/plugins.py`)

How to write one is in [PLUGINS.md](PLUGINS.md). These are web UI routes; the `/api/player/…` ones work with a paired device's token too.

For admins:

- `GET /api/plugins`: `{plugins, ready, safe_mode, safe_mode_forced, needs_pin, dev_key_until}`. Each plugin has `id`, `name`, `version`, `source`, `newer`, `is_on`, `running`, `error`, `test` and `wants` (`[{what, text, allowed}]`). `ready`: the ones that come with SoulSync and aren't in yet, `{id, name, description, source, wants}`.
- `POST /api/plugins/look` `{source: "github.com/name/plugin"}`, `{source: "soulsync:lights"}` for one that comes with SoulSync, or a zip as `file`: what it is and what it wants, nothing is installed. `{look, manifest, wants, installed, older, other_source, had}`.
- `POST /api/plugins/install` `{look, allow: ["can:page", "asks:library"]}`: installs exactly what was looked at. Asks for the PIN or password again; `409` with `needs_pin` when the profile has neither. One that comes with SoulSync needs neither.
- `PUT /api/plugins/<id>/on` `{on}`, `PUT /api/plugins/<id>/allow` `{allow}`, `GET/PUT /api/plugins/<id>/settings`, `GET /api/plugins/<id>/log`, `DELETE /api/plugins/<id>`.
- `POST /api/plugins/<id>/test`: runs the test a plugin brings, with the settings that are saved. `{message}`.
- `POST /api/plugins/<id>/look`: look at the newer version. `POST /api/plugins/newer`: is there a newer one of any?
- `PUT /api/plugins/safe-mode` `{on}`: no plugin runs at all. `SOULSYNC_SAFE_MODE=1` does the same from outside.
- `POST /api/plugins/dev-key`: the key for an AI app, shown once. `DELETE` ends it.

For everybody who may use plugins:

- `GET /api/player/plugins`: what the plugins that are on add: `{id, name, places, page, search, links, settings, actions, radio, groups, hears, off, spots}`. `hears`: a list, `events` when it's told of this profile's downloads and playlists, `playing` when it's told what this profile plays. `off`: this profile switched it off for itself, and nothing else of it is there. `spots`: every place it can turn up in (its `places`, `search`, `actions`, `radio`) and what it hears (`events`, `playing`), each with whether this profile wants that.
- `GET /api/player/plugins/rows?place=home|explore|artist|album|playlist|movies|movie|shows|show&id=`: `{sections, later}`. `later` names plugins that are still working: ask again.
- `GET /api/player/plugins/search?q=`: the same for a search.
- `GET /api/player/plugins/<id>/page?path=`: a plugin's page: `{title, subtitle, image, play, facts, buttons, sections}`.
- `GET /api/player/plugins/groups?id=`: an album's songs under headings: `{groups: [{title, subtitle, page, songs, plugin}]}`. Only worth asking when a plugin says `groups`.
- `GET /api/player/plugins/<id>/suggest?action=&field=&q=`: what may be meant in a field of a form that says `suggest`: `{suggestions}`.
- `POST /api/player/plugins/<id>/action` `{action, on: {kind, id}, form}`: press something. `{message, page, url, playlist, refresh, play}`. `kind` is `song`, `album`, `artist`, `playlist`, `movie`, `show` or `episode`, or `on` is `{kind: "songs", ids}`. `play` is `{how, items}`: what the player it was pressed in plays, `now`, `next` or `last`.
- `GET/PUT /api/player/plugins/<id>/settings`: what this profile set for itself. `PUT {"on": false}` switches the plugin off for this profile alone, `{"on": true}` on again. `PUT {"spots": {"home": false, "playing": false}}` leaves it out there, or stops telling it, for this profile.

## The other SoulSync projects (web UI route)

- `GET /api/support/projects`: the newest stable release of the player app and the browser companion, for the Support SoulSync sheet's download buttons. `{player, companion}`, each `{version, published_at, release_url, files}` where `files` maps a file ending (`.apk`, `-chrome.zip`, `-firefox.zip`) to its download URL, or `null` when GitHub can't be reached. Looked up at most once an hour.

## Sidebar weather

Each profile has its own weather (#2163): an admin's is the install's, anyone else's is the town they set for themselves.

- `GET /api/weather`: `{enabled, location, units, snapshot, scene, holidays, own}` for the asking profile, readable with a paired device's token. `scene` is `rain`, `snow`, `wind` or `clear`. An admin's answer also carries `share_household`. A member with no town of their own gets the install's weather with `household: true` when the admin shares it, else no location.
- `GET /api/weather/here?lat=&lon=`: the weather at a point, for a phone that follows where it is, readable with a paired device's token. The point is rounded to a tenth of a degree and saved nowhere; the profile's own switches (shown, holidays, units) apply. `location` is `{latitude, longitude, here: true, country_code}`, the home country for its holidays.
- `PUT /api/weather/location` `{location}`: a ZIP or a city for the asking profile; an empty string turns it off.
- `PUT /api/weather/display`, `PUT /api/weather/holidays` `{enabled}` and `PUT /api/weather/units` `{use_celsius}`: the asking profile's own switches.
- `PUT /api/weather/household` `{enabled}` (admin): members who haven't set a town see the install's weather. Off by default, for a server with people in other places.

### Music Tag Preview & Batch Undo (`api/library_v2.py`)

Side-by-side tag diffs, selective field writes, and one-click batch undo for library music files (admin for write/undo):

- `GET /api/library/v2/metadata-history` (admin): who changed which catalogue field, when, from what to what. `entity_type` (`artist`, `album`, `track`), one of them with `entity_id`, or `run_id`; `fields`, `writer`, `source`, `since` and `until` (UTC, `YYYY-MM-DD HH:MM:SS`) narrow it, `history=ids` reads the provider ids instead, `limit` (1 to 2000, default 200) and `offset` page it: `{success, changes: [{id, entity_type, entity_id, field, old_value, new_value, source, writer, run_id, by_profile, occurred_at, reverted}]}`. With neither, or with `list=runs`: `{success, runs}`, newest first. `list=changes` lists every change.
- `POST /api/library/v2/metadata-history/revert` (admin): put old values back. Body: `run_id`, or `change_ids`, or `entity_type` with `entity_id`; optional `fields`. `dry_run` is true unless you send `false`. A value somebody changed since stays and is listed in `changed_since`, a locked album in `locked`.
- `POST /api/library/v2/metadata-history/adopt-backup` (admin): `{filename}`, one of SoulSync's own backups. Reads what changed since that backup into the history, so it can be taken back too. Changes no metadata.
- `POST /api/library/v2/tag-history/preview`: preview before/after tag diffs without modifying files. Body: `{files: [{track_id, fields, clear?}]}` (library `track_id` only; raw `file_path` is rejected). Returns `{success, previews}` with per-field lock status and action (`add`, `replace`, `clear`, `locked`, `unchanged`).
- `POST /api/library/v2/tag-history/apply`: atomically apply all or selected tag fields across library tracks and record persistent undo history (`lib2_music_tag_batches`, `lib2_music_tag_changes`, `lib2_music_cover_backups`). Always respects per-field locks. Body: `{files: [{track_id, fields, clear?}], label?, selected_fields?}`. Returns `{success, batch_id, applied_files, changed_fields, skipped_locked, errors}`.
- `GET /api/library/v2/tag-history/batches?limit=20`: list recent music tag write batches (`batch_id`, `label`, `file_count`, `created_at`, `undone_at`), including batches recorded by Re-tag, Make it perfect, and UI metadata write-through. Cover backups are deduplicated by SHA-256 and automatically pruned (`metadata_enhancement.tag_history_max_batches`, `tag_history_max_days`).
- `POST /api/library/v2/tag-history/batches/<batch_id>/undo`: one-click idempotent undo of a recorded music tag batch, restoring prior tag values (including exact multi-value lists), removing newly added fields, and restoring or clearing embedded cover art (follows moved files via `track_id`).
- `GET /api/library/v2/metadata-overrides/write-jobs/<job_id>`: poll the status of a background UI metadata write-through job (`queued`, `running`, `completed`, `failed`) started when `PATCH`/`PUT /api/library/v2/metadata-overrides/...` opts in with `write_to_files: true` (both `write_to_files` and `auto_lock` default to `false`).
- `GET /api/library/v2/tracks/<track_id>/file-tags`: read live embedded tags from the track file alongside per-field consensus `provenance` (`{value, sources, confidence, summary}`) and `locked_fields`.
- `POST /api/library/v2/tracks/<track_id>/file-tags/edit`: edit an embedded tag (`{key, value, override_lock?, lock?}`) or lock/unlock a field (`{key, action: "lock"|"unlock"}`) so background writers and re-tags never overwrite it.
- `GET /api/library/v2/tag-health`: library-wide Tag Health score (`0..100`), letter grade, badge, and pending repair finding category counts (including `library_retag`) with plain-English summary. Cached per database for 30s.
- `GET /api/library/v2/albums/<album_id>/tag-health`: per-album Tag Health score, grade, badge (`perfect`, `good`, `needs_attention`, `incomplete`), missing fields, and pending album/track findings.
- `POST /api/library/v2/make-it-perfect`: paged preview (`dry_run: true`, default, with `limit` default 50 / max 200 and `after_track_id` cursor) or start/resume (`dry_run: false`, optional `run_id`) a background Make it perfect run for `{scope: "track"|"album"|"artist"|"library", entity_id?}`. Returns `409 Conflict` if an overlapping run is active. Background runs respect per-field locks, pause automatically for playback via the background governor and resume when clear, and record a unified undo `batch_id`.
- `GET /api/library/v2/make-it-perfect/runs/<run_id>`: poll the status and progress of a Make it perfect run (`status`, `total_tracks`, `processed_tracks`, `updated_files`, `skipped_locked`, `batch_id`).
- `POST /api/library/v2/make-it-perfect/runs/<run_id>/stop`: stop a queued, running, or paused Make it perfect run permanently (`status: "stopped"`, wakes an active worker immediately, and is never resumed on server restart).
- `GET /api/library/v2/presets/managed-library`: inspect the Managed library onboarding preset checklist with current config values.
- `POST /api/library/v2/presets/managed-library`: apply the Managed library preset (optional `{exclude_keys?, overrides?}`); every setting is written to its own config key and stays individually switchable.
