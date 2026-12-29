# Plugins

A plugin is a small program that adds something to SoulSync: rows on the player's pages, a page of its own, entries in menus, results in search, playlists out of links, songs for a radio, a source to download from, or something that happens by itself.

An admin installs one in **Settings > Plugins**, from a GitHub address or a zip file. SoulSync shows what the plugin wants to do first, and it only gets what the admin says yes to.

> **A plugin is a program that runs on your server.** SoulSync keeps it in a process of its own, away from its databases and keys, and switches it off when it keeps breaking. That protects against mistakes, not against bad intentions: a plugin can do what any program on that computer can do. Only install plugins from people you trust.

If something goes wrong, **Safe mode** at the top of the page switches all of them off at once. If you can't reach the page, start SoulSync with `SOULSYNC_SAFE_MODE=1`.

## Your first one

Two files in a folder:

`plugin.json`

```json
{
  "id": "night-owl",
  "name": "Night Owl",
  "version": "1.0.0",
  "description": "What you play the most at the moment",
  "author": "you",
  "can": ["sections"],
  "places": ["home"],
  "asks": ["plays", "library"]
}
```

`main.py`

```python
def section(ctx, place, about):
    top = ctx.ask("plays.top", of="songs", since="7d", limit=20)
    return {
        "title": "On repeat",
        "items": [{"song": {"title": s["name"], "artist": s["artist"]}} for s in top],
    }
```

Zip the folder and upload it, or put it on GitHub. From GitHub, SoulSync takes the newest release, or the newest commit of a repository without releases, and looks once a day whether there is a newer one. It never updates by itself.

## plugin.json

| Field | |
|---|---|
| `id` | 2 to 40 small letters, digits, `-` or `_`. It stays the same for good |
| `name`, `version` | the version looks like `1.0.0` |
| `can` | what it does, see the next table |
| `asks` | what it asks SoulSync for: `library`, `plays`, `playlists`, `wishlist` |
| `description`, `author`, `homepage` | shown to the admin. `homepage` starts with `https://` |
| `settings` | fields the admin fills in |
| `personal_settings` | fields everybody fills in for themselves |

Every capability needs its function in `main.py`:

| `can` | Function | Also in plugin.json |
|---|---|---|
| `sections` | `section(ctx, place, about)` | `places`: `home`, `explore`, `artist`, `album`, `playlist` |
| `page` | `page(ctx, path)` | |
| `search` | `search(ctx, words)` | |
| `actions` | `action(ctx, name, about, form)` | `actions`, see below |
| `playlists` | `playlist(ctx, url)` | `links`: `["example.com"]` |
| `radio` | `radio(ctx, songs)` | |
| `downloads` | `find(ctx, song)` and `download(ctx, song, folder)` | |
| `events` | `event(ctx, name, data)` | `events`: which ones |
| `schedule` | `tick(ctx)` | `every`: `15m`, `1h`, `6h` or `24h` |

A field in `settings`, `personal_settings` or a `form`:

```json
{"key": "token", "type": "secret", "label": "Your token", "help": "From your account page"}
```

`type` is `text`, `number`, `switch`, `secret` or `choice` (with `"choices": ["a", "b"]`). All but `secret` can have a `default`. A secret is stored encrypted, only the plugin ever gets it back.

## ctx

| | |
|---|---|
| `ctx.settings`, `ctx.mine` | the admin's settings, and those of the person this is for |
| `ctx.profile` | a number for that person. Always the same one |
| `ctx.folder` | a folder of its own for files. An update leaves it alone |
| `ctx.ask("...", ...)` | ask SoulSync, see below |
| `ctx.log("...")` | a line in the plugin's log. `print()` does the same |
| `raise ctx.Stop("...")` | say why it can't, in words for the person |

The process stays for a minute after its last job, so what you keep in a variable is there for a moment, not for good. It runs with the Python of the server and what that comes with (`requests` is one of them). Put anything else into a `lib` folder next to `main.py`.

## What it shows

A section is what `section` and `search` answer, and what a page is made of. Answer one, a list of them, or `None`.

```python
{
    "title": "Tonight",
    "subtitle": "Three shows near you",
    "text": "A paragraph",
    "style": "cards",             # or "list"
    "items": [...],               # up to 60
    "buttons": [{"action": "save", "label": "Save", "about": {"id": 5}}],
    "keep_s": 3600,               # how long the rows on a page may be kept. usually 10 minutes
}
```

An item has a `title`, a `subtitle` and an `image` (`https://`), and one of these:

| | |
|---|---|
| `"song": {"title": ..., "artist": ..., "album": ...}` | plays when it's in the library, can be requested when it isn't. A number is a song's id |
| `"album": 12`, `"artist": 5`, `"playlist": 3` | the page of that one, by its id. The title and cover come by themselves |
| `"page": "shows/5"` | a place on its own page: `page(ctx, "shows/5")` |
| `"url": "https://..."` | a link to the outside |
| `"action": "save", "about": {...}` | runs one of its actions |

`page(ctx, path)` answers `{"title": ..., "subtitle": ..., "sections": [...]}`. `path` is empty for the first page.

`section` gets `about`: `{}` on `home` and `explore`, otherwise the artist, album or playlist the page is about (`id`, `name` or `title`, `artist`...).

A page waits four seconds for all plugins together. Whoever needs longer shows up a moment later, so a slow one holds nobody up.

## Entries in menus

```json
"actions": [{
  "name": "save", "label": "Save to my list", "on": ["song", "album"],
  "confirm": "Really?",
  "form": [{"key": "note", "type": "text", "label": "Note"}]
}]
```

`on` takes `song`, `album`, `artist` and `playlist`. `action(ctx, name, about, form)` gets what it was pressed on (`about["kind"]` says what that is) and what was typed. It can answer:

```python
{"message": "Saved", "page": "list", "url": "https://...", "playlist": 12, "refresh": True}
```

All of it is optional: a few words, a page of the plugin, a link or a playlist to open, and `refresh` when its rows are different now.

## Playlists, radio, downloads

`playlist(ctx, url)` gets a link somebody pasted under **Playlist from a link**, when its address is one in `links`. It answers `{"name": ..., "songs": [{"title": ..., "artist": ..., "album": ..., "duration_ms": ...}]}` with up to 1000 songs.

`radio(ctx, songs)` gets the song a radio starts from and answers a list of songs, the best first. The ones in the library are mixed into the radio.

`find(ctx, song)` gets `title`, `artist`, `album`, `duration_ms` and `words`, and answers a list of what it found:

```python
{"id": "abc", "title": ..., "artist": ..., "album": ..., "duration_ms": 215000,
 "format": "flac", "size": 31000000, "bitrate": 900, "sample_rate": 44100, "bit_depth": 16}
```

`download(ctx, song, folder)` gets one of those back (`id`, `title`, `artist`) and puts the file into `folder`. SoulSync takes the one song that is in there, checks it like every other download, and files it. Plugins are asked after the download sources of your own. **Settings > Downloads** can put them anywhere in the order.

## By itself

`event(ctx, name, data)` hears about `track_downloaded`, `download_failed`, `import_completed`, `batch_complete`, `watchlist_new_release`, `wishlist_item_added`, `mirrored_playlist_created`, `playlist_synced`, `playlist_changed` and `library_scan_completed`. `data` has names and counts, never where a file is.

`tick(ctx)` runs as often as `every` says, for up to five minutes. A text it answers goes to its log.

## What it can ask

Every answer is what the person the plugin works for may see. For events and the schedule that is an admin.

| | Answers |
|---|---|
| `library.search`, `words`, `limit` | `{artists, albums, songs}` |
| `library.artist`, `id` | the artist with its albums |
| `library.album`, `id` | the album with its `tracks` |
| `library.has`, `songs` | the id of each song, or `None` when it isn't here |
| `plays.top`, `of`: `artists`, `albums`, `songs`, `since`: `7d`, `30d`, `12m`, `all` | names with a `play_count` |
| `plays.recent`, `limit` | the last songs played |
| `playlists.all`, `playlists.songs`, `id` | the person's playlists and their songs |
| `playlists.make`, `name`, `songs` | a new playlist: `{id, songs}` |
| `playlists.add`, `id`, `songs` | adds to one of theirs |
| `wishlist.add`, `songs` | asks for songs. Where this person's requests need a yes, they wait for it |

`songs` is always a list of `{"title": ..., "artist": ..., "album": ...}`, up to 500. A question SoulSync can't answer raises `ctx.Stop`, so you only catch it when you want to go on without it.

## Limits

| | |
|---|---|
| Answers | 4 MB |
| Memory | 256 MB for each process |
| Time | rows 10 s, a page 15 s, search and radio 6 s, an entry in a menu 30 s, a link 45 s, `find` 20 s, a download 30 min |
| Breaking | three times in a row and it's switched off. `ctx.Stop` doesn't count |

## With an AI assistant

**Settings > Plugins > Write one with AI** makes a key that is good for a day. It opens SoulSync's MCP address (`/mcp`) with six tools and nothing else: read this guide, see the plugins, read and write files of one that is switched off, try its functions, and read its log. A plugin written that way stays off until you switch it on.
