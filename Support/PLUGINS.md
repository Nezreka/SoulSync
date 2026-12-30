# Plugins

A plugin is a small program that adds something to SoulSync: rows on the player's pages, a page of its own, entries in menus, results in search, playlists out of links, songs for a radio, a source to download from, or something that happens by itself.

An admin adds one in **Settings > Plugins**. Some come with SoulSync and need one click, any other comes from a GitHub address or a zip file. SoulSync shows what the plugin wants to do first, and it only gets what the admin says yes to. Everybody can switch one off for themselves, or only in some places, under **Plugins** in the player's settings.

## The ones that come with SoulSync

| | |
|---|---|
| **Artist news** | what music magazines write about the artists you play, on Home and on an artist's page |
| **Film music** | the soundtrack on the page of a movie or show, and the movie on the page of its soundtrack. What isn't here can be asked for |
| **Lights and webhooks** | tells Home Assistant, or anything that takes a webhook, when something starts, pauses and ends |
| **Movie night** | picks a movie or show you haven't seen, by what you feel like and how long it may be |
| **Album birthdays** | albums that turn 10, 20, 25, 30, 40, 50 or 60 this year |

They are updated together with SoulSync, and none of them needs an account or a key. Their code is in [`core/plugins/ready`](../core/plugins/ready), and is a good place to start from.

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

Zip the folder and upload it, or put it on GitHub. From GitHub, SoulSync takes the newest release, or the newest commit of a repository without releases, and looks once a day whether there is a newer one. It never updates by itself. Give the repository the topic `soulsync-plugin`, so others [find it](https://github.com/topics/soulsync-plugin).

## plugin.json

| Field | |
|---|---|
| `id` | 2 to 40 small letters, digits, `-` or `_`. It stays the same for good |
| `name`, `version` | the version looks like `1.0.0` |
| `can` | what it does, see the next table |
| `asks` | what it asks SoulSync for: `library`, `videos`, `plays`, `playing`, `players`, `playlists`, `wishlist` |
| `description`, `author`, `homepage` | shown to the admin. `homepage` starts with `https://` |
| `settings` | fields the admin fills in |
| `personal_settings` | fields everybody fills in for themselves |
| `test` | `true`: the admin gets a **Test** button, which runs `test(ctx)`. A text it answers is shown |

Every capability needs its function in `main.py`:

| `can` | Function | Also in plugin.json |
|---|---|---|
| `sections` | `section(ctx, place, about)` | `places`: `home`, `explore`, `artist`, `album`, `playlist`, `movies`, `movie`, `shows`, `show` |
| `page` | `page(ctx, path)` | |
| `search` | `search(ctx, words)` | |
| `actions` | `action(ctx, name, about, form)` | `actions`, see below |
| `playlists` | `playlist(ctx, url)` | `links`: `["example.com"]` |
| `radio` | `radio(ctx, songs)` | |
| `groups` | `groups(ctx, album)` | |
| `downloads` | `find(ctx, song)` and `download(ctx, song, folder)` | |
| `albums` | `album(ctx, album, folder)` | |
| `events` | `event(ctx, name, data)` | `events`: which ones |
| `schedule` | `tick(ctx)` | `every`: `15m`, `1h`, `6h` or `24h` |

A field in `settings`, `personal_settings` or a `form`:

```json
{"key": "token", "type": "secret", "label": "Your token", "help": "From your account page"}
```

`type` is `text`, `number` (with `min` and `max` when you like), `switch`, `secret`, `choice` (with `"choices": ["a", "b"]`) or `tags`, a list of words. All but `secret` can have a `default`, `placeholder` is what an empty one shows, and a form doesn't go without the ones that are `"required": true`. A secret is stored encrypted, only the plugin ever gets it back.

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
    "facts": [{"label": "Written", "value": "1808"}],
    "form": {"action": "find", "values": {"town": "Graz"}},   # asked on the page itself, not in a window
    "keep_s": 3600,               # how long the rows on a page may be kept. usually 10 minutes
}
```

An item has a `title`, a `subtitle` and an `image` (`https://`), and one of these:

| | |
|---|---|
| `"song": {"title": ..., "artist": ..., "album": ...}` | plays when it's in the library, can be requested when it isn't. A number is a song's id |
| `"songs": [...]` with a `title` | up to 50 songs that are played together, like one recording of a work. Each is what `song` takes |
| `"album": 12`, `"artist": 5`, `"playlist": 3`, `"movie": 7`, `"show": 4`, `"episode": 61` | the page of that one, by its id. The title and picture come by themselves |
| `"page": "shows/5"` | a place on its own page: `page(ctx, "shows/5")` |
| `"link": "https://..."` | a playlist its `playlist` can read. The person sees the songs before it's one of theirs |
| `"url": "https://..."` | a link to the outside |
| `"action": "save", "about": {...}` | runs one of its actions |

`page(ctx, path)` answers `{"title": ..., "subtitle": ..., "sections": [...]}`. `path` is empty for the first page. The top of a page also takes an `image`, `facts`, `buttons`, and `"play": True` for a button that plays every song on it.

`section` gets `about`: `{}` on `home`, `explore`, `movies` and `shows`, otherwise what the page is about (`id`, `name` or `title`, `artist`, `year`...).

A page waits four seconds for all plugins together. Whoever needs longer shows up a moment later, so a slow one holds nobody up.

## Entries in menus

```json
"actions": [{
  "name": "save", "label": "Save to my list", "on": ["song", "album"],
  "confirm": "Really?",
  "form": [{"key": "note", "type": "text", "label": "Note"}]
}]
```

`on` takes `song`, `songs`, `album`, `artist`, `playlist`, `movie`, `show` and `episode`. `songs` are the ones somebody ticked in a list: `about["songs"]` has them. Leave it out for a button that is only in the plugin's own rows and pages. `action(ctx, name, about, form)` gets what it was pressed on (`about["kind"]` says what that is) and what was typed. It can answer:

```python
{"message": "Saved", "page": "list", "url": "https://...", "playlist": 12, "refresh": True,
 "play": {"items": [{"song": 12}, {"movie": 7}, {"episode": 61}], "how": "now"}}
```

All of it is optional: a few words, a page of the plugin, a link or a playlist to open, `refresh` when its rows are different now, and something to play in the player it was pressed in. `how` is `now`, `next` or `last`.

A `text` in a form with `"suggest": true` offers what may be meant while somebody types: `suggest(ctx, action, field, words)` answers up to 10 texts.

## Headings in an album

`groups(ctx, album)` gets an album with its `tracks` and answers what stands above them, like the works on a classical album. The first plugin that has any is taken.

```python
[{"title": "Symphony No. 5", "subtitle": "Op. 67", "page": "works/5", "songs": [101, 102, 103, 104]}]
```

`songs` are the ids of the tracks, `page` is a place on the plugin's own page.

## Playlists, radio, downloads

`playlist(ctx, url)` gets a link somebody pasted under **Playlists > Add by link** or into the search box, when its address is one in `links`. It answers `{"name": ..., "songs": [{"title": ..., "artist": ..., "album": ..., "duration_ms": ...}]}` with up to 1000 songs. The person sees them before there is a playlist, and it is asked again whenever their playlists refresh: songs you added are added, songs you took out go.

`radio(ctx, songs)` gets the song a radio starts from, or a few songs of the album, artist or playlist it starts from, and answers a list of songs, the best first. The ones in the library are mixed into the radio.

`find(ctx, song)` gets `title`, `artist`, `album`, `duration_ms` and `words`, and answers a list of what it found:

```python
{"id": "abc", "title": ..., "artist": ..., "album": ..., "duration_ms": 215000,
 "format": "flac", "size": 31000000, "bitrate": 900, "sample_rate": 44100, "bit_depth": 16}
```

`download(ctx, song, folder)` gets one of those back (`id`, `title`, `artist`) and puts the file into `folder`. SoulSync takes the one song that is in there, checks it like every other download, and files it. Plugins are asked after the download sources of your own. **Settings > Downloads** can put them anywhere in the order.

`album(ctx, album, folder)` gets a whole album (`title`, `artist`, `year` and its `songs`, each with `title`, `artist`, `track`, `disc` and `duration_ms`) and puts all of its files into `folder`. It answers nothing when the files' names or tags say which song is which, or a list that does:

```python
[{"file": "a1.flac", "title": "Night Shift", "track": 1, "disc": 1}]
```

An empty folder means it doesn't have the album, and the next source is asked. Songs that are missing at the end are looked for one by one. Whole albums are only asked for when plugins come before any source that goes song by song, like Tidal: move them up in **Settings > Downloads** when they don't.

## By itself

`event(ctx, name, data)` hears about `track_downloaded`, `download_failed`, `import_completed`, `batch_complete`, `watchlist_new_release`, `watchlist_artist_added`, `watchlist_artist_removed`, `wishlist_item_added`, `mirrored_playlist_created`, `playlist_synced`, `playlist_changed`, `playlist_removed`, `library_scan_completed` and `notification`, a note SoulSync has for a person (`message` and `kind`), like an answer to a request. `data` has names and counts, never where a file is.

With `playing` in `asks` it can also hear what people do at their players:

| | |
|---|---|
| `playback_changed` | something started, paused, went on or stopped, a second or two after it happens |
| `played` | a song was heard, or a movie, episode, book or podcast finished |

```python
{"state": "started",          # paused, resumed, stopped. not in "played"
 "kind": "episode", "id": 61, "title": "Pilot", "subtitle": "S1 E1", "of": "Harbor", "show_id": 4,
 "player": "Living Room TV", "position_s": 0, "duration_s": 1800, "playing": True}
```

`kind` is `song` (with `artist` and `album`), `movie`, `episode`, `video` (YouTube), `home_video`, `book` or `podcast`. `ctx.profile` is who plays it. A private session, a playlist somebody keeps out of their history, a guest and everybody who switched the plugin off are never told.

`tick(ctx)` runs as often as `every` says, for up to five minutes. A text it answers goes to its log.

## What it can ask

Every answer is what the person the plugin works for may see. For events and the schedule that is an admin.

| | Answers |
|---|---|
| `library.search`, `words`, `limit` | `{artists, albums, songs}` |
| `library.albums`, `year` or `genre`, `sort`: `new`, `random`, `title`, `artist`, `limit`, `skip` | up to 200 albums at a time |
| `library.artist`, `id` | the artist with its albums |
| `library.album`, `id` | the album with its `tracks` |
| `library.has`, `songs` | the id of each song, or `None` when it isn't here |
| `plays.top`, `of`: `artists`, `albums`, `songs`, `since`: `7d`, `30d`, `12m`, `all` | names with a `play_count` |
| `plays.recent`, `limit` | the last songs played |
| `plays.watched`, `limit` | the last movies and episodes watched to the end |
| `videos.search`, `words`, `limit` | `{movies, shows}` |
| `videos.list`, `kind`: `movie` or `show`, `genre`, `year`, `minutes` (at most), `rating` (at least), `unwatched`: `True`, `sort`: `added`, `title`, `year`, `rating`, `random`, `limit` | titles with `year`, `rating`, `minutes`, `genres` and `here`, whether there is a file |
| `videos.movie`, `videos.show`, `id` | one of them. A show has its `seasons` with their episodes |
| `playing.now` | what this person's players play |
| `players.all` | their players: `id`, `name`, `now`, `volume`, and what each `can` do |
| `players.do`, `do`, `player` | see below |
| `playlists.all`, `playlists.songs`, `id` | the person's playlists and their songs |
| `playlists.make`, `name`, `songs` | a new playlist: `{id, songs}` |
| `playlists.add`, `id`, `songs` | adds to one of theirs |
| `wishlist.add`, `songs` | asks for songs. Where this person's requests need a yes, they wait for it |

`songs` is always a list of `{"title": ..., "artist": ..., "album": ...}`, up to 500. A question SoulSync can't answer raises `ctx.Stop`, so you only catch it when you want to go on without it.

`players.do` tells one of the person's own players what to do, never somebody else's. `do` is `play`, `pause`, `toggle`, `next`, `prev`, `stop`, `seek` (with `seconds`), `volume` (with `percent`) or `put` (with `items` and `how`, as in the answer of an action). Without a `player` it's the one that plays. A TV that plays nothing takes `put`:

```python
tv = next(p for p in ctx.ask("players.all") if p["name"] == "Living Room TV")
ctx.ask("players.do", do="put", player=tv["id"], items=[{"movie": 7}])
```

## Limits

| | |
|---|---|
| Answers | 4 MB |
| Memory | 256 MB for each process |
| Time | rows 10 s, a page 15 s, search and radio 6 s, an entry in a menu 30 s, a link 45 s, `find` 20 s, a song 30 min, a whole album 4 h |
| Breaking | three times in a row and it's switched off. `ctx.Stop` doesn't count |

## With an AI assistant

**Settings > Plugins > Make your own** makes a key that is good for a day. It opens SoulSync's MCP address (`/mcp`) with six tools and nothing else: read this guide, see the plugins, read and write files of one that is switched off, try its functions, and read its log. A plugin written that way stays off until you switch it on.
