"""the tools an ai gets. each is a /api/v1 call, or a small custom handler.

left out on purpose: api keys, passwords, making or deleting profiles,
cancel-all, clearing the blocklist, retag deletes, and fixing or clearing
findings by "all". an ai that gets those wrong costs a library, an ai that gets
a search wrong costs nothing. what can move or delete files (one finding's fix,
a job that acts by itself) or lock somebody out (a sign-in setting, a library
folder) only says what it would do until it is told that a person agreed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

STR = {"type": "string"}
INT = {"type": "integer", "minimum": 1}
BOOL = {"type": "boolean"}


def _obj(props: Dict[str, Any], required: Tuple[str, ...] = ()) -> Dict[str, Any]:
    out = {"type": "object", "properties": props, "additionalProperties": False}
    if required:
        out["required"] = list(required)
    return out


def _desc(schema, text):
    return {**schema, "description": text}


def _ids(text, most):
    return _desc({"type": "array", "items": INT, "minItems": 1, "maxItems": most}, text)


PAGE = _desc(INT, "page number, starts at 1")
LIMIT = _desc({**INT, "maximum": 200}, "how many to return")
SINCE = _desc(STR, "a date, an ISO time (utc), or how long ago: 30m, 24h, 7d")
UNTIL = _desc(STR, "the same, a date means the end of that day")
CONFIRMED = _desc(BOOL, "true only after the person said yes to exactly this")
AREA = _desc(STR, "a section or area from find_settings")
ITEM = _desc(STR, "which item of an area that has items")
ENTITY = {"type": "string", "enum": ["artist", "album", "track"]}
ABOUT = {"artist_id": _desc(STR, "only this library artist"), "album_id": _desc(STR, "only this library album"),
         "track_id": _desc(STR, "only this library song")}
FIELDS = _desc({"type": "array", "items": STR}, "only these fields, e.g. title, genres, image_url")


@dataclass(frozen=True)
class Tool:
    name: str
    title: str
    description: str
    schema: Dict[str, Any]
    # an /api/v1 call: method + path with {placeholders} filled from args
    method: str = "GET"
    path: str = ""
    # custom tools run this instead of an api call: handler(args, ctx) -> data
    handler: Optional[Callable[[Dict[str, Any], Any], Any]] = None
    # custom tools say up front whether a read key may use them
    read_ok: bool = False
    read_only: bool = True
    destructive: bool = False
    open_world: bool = False
    path_args: Tuple[str, ...] = field(default=())

    def annotations(self) -> Dict[str, Any]:
        return {"title": self.title, "readOnlyHint": self.read_only,
                "destructiveHint": self.destructive, "idempotentHint": self.read_only,
                "openWorldHint": self.open_world}

    def listing(self) -> Dict[str, Any]:
        return {"name": self.name, "title": self.title, "description": self.description,
                "inputSchema": self.schema, "annotations": self.annotations()}

    def sample_path(self) -> str:
        """the path with placeholders filled, for the read-key check."""
        path = self.path
        for arg in self.path_args:
            number = self.schema["properties"][arg].get("type") == "integer"
            path = path.replace("{" + arg + "}", "1" if number else "x")
        return "/api/v1" + path


def _api(name, title, description, method, path, props=None, required=(), *, read_only=None,
         destructive=False, open_world=False):
    path_args = tuple(p.strip("{}") for p in path.split("/") if p.startswith("{"))
    return Tool(name=name, title=title, description=description, schema=_obj(props or {}, required),
                method=method, path=path, path_args=path_args,
                read_only=(method == "GET") if read_only is None else read_only,
                destructive=destructive, open_world=open_world)


API_TOOLS: List[Tool] = [
    # status
    _api("get_server_status", "Server status", "Uptime, connected services and version.",
         "GET", "/system/status"),
    _api("get_recent_activity", "Recent activity", "The recent activity feed: downloads, scans, syncs.",
         "GET", "/system/activity"),
    _api("get_library_stats", "Library stats", "Counts of artists, albums and tracks in the music library.",
         "GET", "/library/stats"),

    # the music library (what's already owned)
    _api("search_library_artists", "Search library artists",
         "Artists already in the music library. Leave search empty to list them.",
         "GET", "/library/artists", {"search": STR, "page": PAGE, "limit": LIMIT}),
    _api("get_library_artist", "Library artist", "One library artist by its library id.",
         "GET", "/library/artists/{artist_id}", {"artist_id": STR}, ("artist_id",)),
    _api("list_artist_albums", "Artist's library albums", "The albums of a library artist.",
         "GET", "/library/artists/{artist_id}/albums", {"artist_id": STR}, ("artist_id",)),
    _api("search_library_albums", "Search library albums", "Albums already in the music library.",
         "GET", "/library/albums", {"search": STR, "artist_id": STR, "year": STR, "page": PAGE, "limit": LIMIT}),
    _api("get_album_tracks", "Library album tracks", "Tracks of a library album by its library id.",
         "GET", "/library/albums/{album_id}/tracks", {"album_id": STR}, ("album_id",)),
    _api("search_library_tracks", "Search library tracks", "Owned tracks matching a title and/or artist.",
         "GET", "/library/tracks", {"title": STR, "artist": STR, "limit": LIMIT}),
    _api("recently_added", "Recently added", "What was added to the library most recently.",
         "GET", "/library/recently-added",
         {"type": {"type": "string", "enum": ["albums", "artists", "tracks"]}, "limit": LIMIT}),
    _api("recently_played", "Recently played", "What was played most recently.",
         "GET", "/library/recently-played", {"limit": LIMIT}),

    # queues
    _api("list_wishlist", "Wishlist", "Tracks waiting to be downloaded.",
         "GET", "/wishlist", {"category": {"type": "string", "enum": ["singles", "albums"]},
                              "page": PAGE, "limit": LIMIT}),
    _api("list_watchlist", "Watchlist", "Artists watched for new releases.", "GET", "/watchlist"),
    _api("list_downloads", "Downloads", "Active and recent downloads.",
         "GET", "/downloads", {"status": _desc(STR, "comma separated, e.g. downloading,queued"),
                               "limit": LIMIT, "offset": {"type": "integer", "minimum": 0}}),
    _api("list_playlists", "Playlists", "Playlists from a connected source.",
         "GET", "/playlists", {"source": _desc(STR, "e.g. spotify, tidal, deezer")}),
    _api("get_request_status", "Request status", "Where a request_track request is at.",
         "GET", "/request/{request_id}", {"request_id": STR}, ("request_id",)),

    # discovery
    _api("recent_releases", "Recent releases", "New releases from artists in the library.",
         "GET", "/discover/recent-releases", {"limit": LIMIT}),
    _api("similar_artists", "Similar artists", "Artists similar to the ones in the library.",
         "GET", "/discover/similar-artists", {"limit": LIMIT}),

    # video
    _api("video_search", "Search movies and shows", "TMDB search for movies, shows and people.",
         "GET", "/video/search", {"q": STR}, ("q",), open_world=True),
    _api("video_library", "Video library",
         "Movies and shows already in the library. With an anime library set up, shows leaves "
         "anime out and anime lists it.",
         "GET", "/video/library", {"kind": {"type": "string", "enum": ["movies", "shows", "anime"]},
                                   "search": STR, "page": PAGE, "limit": LIMIT}),
    _api("video_wishlist", "Video wishlist",
         "Movies and episodes waiting to be downloaded. With an anime library set up, show leaves "
         "anime out and anime lists it.",
         "GET", "/video/wishlist", {"kind": {"type": "string", "enum": ["movie", "show", "anime"]},
                                    "search": STR, "page": PAGE, "limit": LIMIT}),
    _api("video_downloads", "Video downloads", "Active video downloads.",
         "GET", "/video/downloads", {"status": STR}),
    _api("video_calendar", "Video calendar", "Upcoming and recent episodes and releases.",
         "GET", "/video/calendar", {"start": _desc(STR, "ISO date"), "end": _desc(STR, "ISO date")}),

    # doing things
    _api("search_music", "Search for music",
         "Search the metadata sources for music that isn't owned yet. kind is tracks, albums or artists.",
         "POST", "/search/{kind}", {"kind": {"type": "string", "enum": ["tracks", "albums", "artists"]},
                                    "query": STR, "limit": {**INT, "maximum": 50}}, ("kind", "query"),
         read_only=True, open_world=True),
    _api("request_track", "Download a track",
         "Find and download one track from text like \"Artist - Title\". Returns a request_id.",
         "POST", "/request", {"query": STR}, ("query",), open_world=True),
    _api("interactive_search", "Search one download source by hand",
         "Ask a download source what files there are, so the person can choose instead of the automatic search. For "
         "one library song or album, one wishlist song or one failed download it asks what an automatic download "
         "would, and each hit says whether that would take it (fits) or why not. With query alone it just searches. "
         "One source per call, other_sources names the rest. It can take a minute.",
         "POST", "/search/files",
         {"track_id": _desc(STR, "a library song"), "album_id": _desc(STR, "a library album"),
          "wishlist_track_id": _desc(STR, "a song of list_wishlist, by its track_id"),
          "download_id": _desc(STR, "a failed download of list_downloads, by its id"),
          "query": _desc(STR, "other words to search with, or a pasted link of the song"),
          "source": _desc(STR, "which source, e.g. soulseek. Otherwise the first one"),
          "limit": {**LIMIT, "maximum": 50}}, read_only=True, open_world=True),
    _api("download_result", "Download the hit somebody chose",
         "Download exactly one hit of interactive_search, for what was searched. Show the person the hits and let them "
         "choose. A hit that doesn't fit, or a check left out, says so first and needs confirmed. The file still goes "
         "through SoulSync's own checks before it is in the library.",
         "POST", "/search/files/download",
         {"result_id": _desc(STR, "from interactive_search"), "confirmed": CONFIRMED,
          "skip_checks": _desc({"type": "array", "items": {"type": "string", "enum": ["quality", "acoustid"]}},
                               "checks to leave out for this one file, only when the person asked for it")},
         ("result_id",), open_world=True),
    _api("process_wishlist", "Run the wishlist", "Start downloading what's on the wishlist now.",
         "POST", "/wishlist/process"),
    _api("remove_from_wishlist", "Remove from wishlist", "Take one track off the wishlist by its track id.",
         "DELETE", "/wishlist/{track_id}", {"track_id": STR}, ("track_id",), destructive=True),
    _api("watch_artist", "Watch an artist",
         "Watch an artist for new releases. artist_id and source come from search_music (kind artists).",
         "POST", "/watchlist", {"artist_id": STR, "artist_name": STR, "source": STR},
         ("artist_id", "artist_name")),
    _api("unwatch_artist", "Stop watching an artist", "Remove an artist from the watchlist.",
         "DELETE", "/watchlist/{artist_id}", {"artist_id": STR}, ("artist_id",), destructive=True),
    _api("scan_watchlist", "Scan the watchlist", "Check watched artists for new releases now.",
         "POST", "/watchlist/scan"),
    _api("cancel_download", "Cancel a download", "Cancel one download. Both values come from list_downloads.",
         "POST", "/downloads/{download_id}/cancel", {"download_id": STR, "username": STR},
         ("download_id", "username"), destructive=True),
    _api("video_wishlist_add", "Want a movie or show",
         "Put a movie, or episodes of a show, on the video wishlist. tmdb ids come from video_search. "
         "Body is {movie: {tmdb_id, title, year}} or {show: {tmdb_id, title}, episodes: [{season_number, "
         "episode_number}]}.",
         "POST", "/video/wishlist", {"movie": {"type": "object"}, "show": {"type": "object"},
                                     "episodes": {"type": "array", "items": {"type": "object"}}}),
    _api("video_follow", "Follow a show, person or studio",
         "Add to the video watchlist. kind anime follows a show on the anime side (refused when it isn't).",
         "POST", "/video/watchlist", {"kind": {"type": "string", "enum": ["show", "anime", "person", "studio"]},
                                      "tmdb_id": {"type": "integer"}, "title": STR},
         ("kind", "tmdb_id", "title")),

    # what happened
    _api("download_history", "Download history",
         "What was downloaded and imported, newest first, with its source, quality and how sure the match is.",
         "GET", "/downloads/history", {"type": {"type": "string", "enum": ["download", "import", "podcast"]},
                                       "page": PAGE, "limit": LIMIT}),
    _api("read_log", "Server log",
         "The server log, newest line first, for finding out why something failed. For older lines send the time of "
         "the last one as until. With source: the end of the log of one part, by level and search only.",
         "GET", "/system/logs",
         {"source": {"type": "string", "enum": ["app", "acoustid", "post_processing", "source_reuse"]},
          "level": _desc({"type": "string", "enum": ["DEBUG", "INFO", "WARNING", "ERROR"]}, "and above"),
          "logger": _desc(STR, "part of the logger's name, e.g. repair_worker"), "search": STR,
          "job": _desc(STR, "a job id from a line: everything that one download, job or item logged"),
          "request": _desc(STR, "the req of a line"), "since": SINCE, "until": UNTIL,
          "lines": _desc({**INT, "maximum": 500}, "how many, 100 unless said")}),
    _api("metadata_history", "Metadata history",
         "Who changed which artist, album or track field, when, from what to what: all of it, page by page. Alone it "
         "lists the runs (a job's, a fix's, a person's), with list changes every single change, those of the "
         "background workers too, which belong to no run. With run_id: the "
         "changes of that run. With entity_type and entity_id: everything about that artist, album or track. The "
         "other filters go with each of them.",
         "GET", "/metadata-history",
         {"run_id": STR, "entity_type": ENTITY, "entity_id": _desc(STR, "an id from the library, a finding or here"),
          "fields": _desc(STR, "comma separated, e.g. title,genres"),
          "writer": _desc(STR, "part of who wrote it: repair:library_retag, api, a worker's module"),
          "source": _desc(STR, "the provider the value came from, e.g. deezer"), "since": SINCE, "until": UNTIL,
          "list": {"type": "string", "enum": ["runs", "changes"]},
          "history": _desc({"type": "string", "enum": ["values", "ids"]},
                           "ids: which provider ids were set, replaced and taken off, instead of the fields"),
          "page": PAGE, "limit": LIMIT}),
    _api("list_tag_writes", "Tag writes", "What was written into the tags of music files, newest first.",
         "GET", "/metadata-history/tag-writes", {"limit": LIMIT}),
    _api("get_tag_write", "Tag write", "What one of list_tag_writes changed: each tag before and after, by file.",
         "GET", "/metadata-history/tag-writes/{batch_id}", {"batch_id": STR, "page": PAGE, "limit": LIMIT},
         ("batch_id",)),
    _api("list_backups", "Database backups", "SoulSync's own database backups, for adopt_backup.",
         "GET", "/metadata-history/backups"),
    _api("revert_metadata", "Take metadata changes back",
         "Put back what metadata changes replaced: of a run (run_id), of some changes (change_ids) or all about one "
         "artist, album or track. Without dry_run false it only says what would happen: show that first. Locked "
         "albums and values that changed again since stay as they are.",
         "POST", "/metadata-history/revert",
         {"run_id": STR, "change_ids": _ids("ids from metadata_history", 500), "entity_type": ENTITY,
          "entity_id": STR, "fields": FIELDS, "dry_run": _desc(BOOL, "true unless said")}, destructive=True),
    _api("undo_tag_write", "Undo a tag write", "Put the tags of one write from list_tag_writes back into the files.",
         "POST", "/metadata-history/tag-writes/{batch_id}/undo", {"batch_id": STR}, ("batch_id",), destructive=True),
    _api("adopt_backup", "Read a backup into the history",
         "Write what changed since one of list_backups into the metadata history, so it can be read and taken back. "
         "Changes no metadata.",
         "POST", "/metadata-history/adopt-backup", {"filename": STR}, ("filename",)),

    # library maintenance: jobs, and the findings they file
    _api("inspect_library_item", "Everything about one artist, album or song",
         "All the library knows about one artist, album or song: its values and what each source said, every provider "
         "id with where it came from and who else has it, who changed what, open and past findings, what happened to "
         "it, and its files with their tags. Start here when something about it is wrong.",
         "GET", "/maintenance/inspect", ABOUT),
    _api("list_maintenance_jobs", "Maintenance jobs",
         "The jobs that look after the library: on or off, last and next run, and how much they found.",
         "GET", "/maintenance/jobs"),
    _api("get_maintenance_job", "Maintenance job",
         "One job: what it does, its settings, its last runs, and how far it is if it's running. "
         "change_settings with the area maintenance_jobs and the job as item changes them.",
         "GET", "/maintenance/jobs/{job_id}", {"job_id": STR}, ("job_id",)),
    _api("list_maintenance_runs", "Maintenance runs", "The job runs, newest first, with how much they scanned and found.",
         "GET", "/maintenance/runs", {"job_id": STR, "page": PAGE, "limit": LIMIT}),
    _api("get_maintenance_run", "What a job run did",
         "One job run: what it said while it ran, the findings it raised and the ones that closed, what it changed in "
         "the catalogue, and its lines in the server log.",
         "GET", "/maintenance/runs/{run_id}", {"run_id": _desc(STR, "from list_maintenance_runs")}, ("run_id",)),
    _api("list_finding_groups", "Findings by type",
         "The open findings counted by type, with what fixing each type does and whether fix_findings takes it. "
         "Start here.",
         "GET", "/maintenance/finding-groups", {"job_id": STR, "severity": STR}),
    _api("list_findings", "Findings",
         "Findings of the maintenance jobs, newest first. Open ones unless said. With an artist, album or song id: "
         "only what is about that one.",
         "GET", "/maintenance/findings",
         {**ABOUT, "finding_type": STR, "job_id": STR, "severity": STR, "search": STR, "page": PAGE, "limit": LIMIT,
          "raised_by_run": _desc(STR, "a run of list_maintenance_runs: what it filed"),
          "closed_in_run": _desc(STR, "a run: what of its job closed while it ran"),
          "status": {"type": "string", "enum": ["pending", "resolved", "dismissed", "auto_fixed", "all"]}}),
    _api("get_finding", "Finding",
         "One finding with everything known about it, what a fix would do, and what its fix did when it had one.",
         "GET", "/maintenance/findings/{finding_id}", {"finding_id": INT}, ("finding_id",)),
    _api("run_maintenance_job", "Run a maintenance job",
         "Start a job now, on the whole library or on one artist, album or song. A job that can't keep to one "
         "(can_be_scoped in list_maintenance_jobs) is refused, not widened. A job that would change files, tags or "
         "the wishlist by itself says so first and needs confirmed.",
         "POST", "/maintenance/jobs/{job_id}/run",
         {"job_id": STR, **ABOUT, "confirmed": CONFIRMED}, ("job_id",), destructive=True),
    _api("run_maintenance_checks", "Check one artist, album or song",
         "Look one artist, album or song over with every maintenance job that is switched on and can keep to it, or "
         "with the jobs in job_ids (switched_off in the answer names more). It files findings and changes no file, "
         "tag or wish: a job that would is left out and named. list_maintenance_jobs says when they are done, "
         "list_findings with the same id what they found.",
         "POST", "/maintenance/check",
         {**ABOUT, "job_ids": _desc({"type": "array", "items": STR}, "only these jobs")}),
    _api("stop_maintenance_job", "Stop a maintenance job", "Stop a running job, or take a waiting one off the queue.",
         "POST", "/maintenance/jobs/{job_id}/stop", {"job_id": STR}, ("job_id",)),
    _api("fix_findings", "Fix findings",
         "Fix up to 20 findings by id. Only types that write SoulSync's own data or tags into files; one that moves "
         "or deletes files, starts downloads or needs a decision comes back refused with why.",
         "POST", "/maintenance/findings/fix", {"ids": _ids("finding ids", 20)}, ("ids",), destructive=True),
    _api("fix_finding", "Fix one finding of any type",
         "For what fix_findings refuses: it can move or delete files or start downloads. Without confirmed it "
         "changes nothing and says what the fix does and which fix_action it can take. Show that first.",
         "POST", "/maintenance/findings/{finding_id}/fix",
         {"finding_id": INT, "fix_action": _desc(STR, "one of the finding's choices"), "confirmed": CONFIRMED},
         ("finding_id",), destructive=True),
    _api("undo_finding_fix", "Undo a fix",
         "Put the file tags a fix changed back and open the finding again. What a fix changed in the library's own "
         "data goes back with revert_metadata and the history_run_id.",
         "POST", "/maintenance/findings/{finding_id}/undo", {"finding_id": INT}, ("finding_id",), destructive=True),
    _api("dismiss_findings", "Dismiss findings", "Close findings nobody wants fixed. They aren't raised again.",
         "POST", "/maintenance/findings/dismiss", {"ids": _ids("finding ids", 100)}, ("ids",)),
    _api("reopen_findings", "Reopen findings", "Open dismissed or fixed findings again.",
         "POST", "/maintenance/findings/reopen", {"ids": _ids("finding ids", 100)}, ("ids",)),

    # one wrong file. off until a person turns it on in settings (mcp.allow_delete)
    _api("delete_song_file", "Delete one wrong file",
         "Take one file of one library song off the library, for a file that is wrong or broken. Off until a person "
         "allows it in SoulSync's settings. The first call deletes nothing: it says which file it is and gives a "
         "preview_token. Show the person the song and the path, and only send the token when they said yes to that "
         "file. It goes to the deleted files, restore_deleted_files puts it back.",
         "POST", "/maintenance/delete-file",
         {"track_id": _desc(STR, "the library song"), "file_id": _desc(INT, "which file, when the song has several"),
          "preview_token": _desc(STR, "from the first call, once the person said yes to exactly this file"),
          "download_again": _desc(BOOL, "false: don't look for this song again. Otherwise a wanted song is searched "
                                        "for again, and the same wrong file may come back")},
         ("track_id",), destructive=True),
    _api("list_deleted_files", "Deleted files", "What was deleted from the library and can be put back, newest first.",
         "GET", "/maintenance/deleted-files",
         {"search": _desc(STR, "part of the path"), "page": PAGE, "limit": {**LIMIT, "maximum": 100}}),
    _api("restore_deleted_files", "Put deleted files back",
         "Move deleted files back to where they were, by their ids from list_deleted_files. Never over a file that is "
         "there now. The library still counts them as deleted until run_maintenance_job orphan_file_detector finds them "
         "and fix_finding with fix_action index takes them back, by their own tags.",
         "POST", "/maintenance/deleted-files/restore",
         {"ids": _desc({"type": "array", "items": STR, "minItems": 1, "maxItems": 20}, "ids of deleted files")},
         ("ids",)),

    # settings
    _api("find_settings", "Find settings",
         "Find settings by the words on the settings page (\"verify downloads\", \"flac\", \"retry\"), with how they "
         "stand and which choices they have. Without q: the sections and areas there are. Keys and passwords only say "
         "whether one is stored.", "GET", "/settings/areas", {"q": STR}),
    _api("get_settings", "Get settings",
         "All settings of a section (soulseek, library, security) or an area (automations, quality_profiles, "
         "maintenance_jobs, video_downloads). An area with items lists them, with item it shows that one.",
         "GET", "/settings/areas/{area}", {"area": AREA, "item": ITEM}, ("area",)),
    _api("change_settings", "Change settings",
         "Set one or more settings of a section or area, or of one item in it. Answers with before and after. An object "
         "or a list is replaced whole. Sign-in, folders, servers and what acts by itself only say what would change "
         "until confirmed. Keys, passwords and the switch that lets you delete files can't be set.",
         "PATCH", "/settings/areas/{area}",
         {"area": AREA, "changes": _desc({"type": "object"}, "{setting: new value}, names as get_settings shows them"),
          "item": ITEM, "confirmed": CONFIRMED}, ("area", "changes"), destructive=True),
    _api("add_settings_item", "Add to the settings",
         "Add an automation, a quality profile, a news feed, a video library or another item to an area that has them. "
         "get_settings on an item that is there shows what one looks like. One that removes files by itself says so "
         "first and needs confirmed.",
         "POST", "/settings/areas/{area}",
         {"area": AREA, "values": _desc({"type": "object"}, "{setting: value} of the new item"),
          "confirmed": CONFIRMED}, ("area", "values")),
    _api("remove_settings_item", "Remove from the settings",
         "Take an item out of an area. Without confirmed it only shows what would go. It doesn't come back.",
         "DELETE", "/settings/areas/{area}", {"area": AREA, "item": ITEM, "confirmed": CONFIRMED}, ("area", "item"),
         destructive=True),
]


def custom_tools(find_album, request_album) -> List[Tool]:
    return [
        Tool(name="find_album", title="Find an album",
             description="Look an album up on MusicBrainz. Use \"Artist - Album\" for the best match. "
                         "Returns ids for request_album, with track counts so you can pick the right one.",
             schema=_obj({"query": STR, "limit": {**INT, "maximum": 25}}, ("query",)),
             handler=find_album, read_ok=True, open_world=True),
        Tool(name="request_album", title="Download an album",
             description="Put every track of an album on the wishlist so it downloads. album_id comes "
                         "from find_album. Tracks already owned are skipped.",
             schema=_obj({"album_id": STR}, ("album_id",)),
             handler=request_album, read_ok=False, read_only=False, open_world=True),
    ]


def build_request(tool: Tool, args: Dict[str, Any]) -> Tuple[str, str, Dict[str, Any], Optional[Dict[str, Any]]]:
    """(method, path, query, body) for an api tool. path args are taken out of
    the rest. GET sends the rest as query, everything else as a json body."""
    from urllib.parse import quote

    rest = dict(args or {})
    path = tool.path
    for arg in tool.path_args:
        value = str(rest.pop(arg, "") or "")
        path = path.replace("{" + arg + "}", quote(value, safe=""))
    path = "/api/v1" + path
    if tool.method == "GET":
        query = {k: v for k, v in rest.items() if v is not None and v != ""}
        return tool.method, path, query, None
    return tool.method, path, {}, rest


def check_args(tool: Tool, args: Dict[str, Any]) -> Optional[str]:
    """the obvious mistakes, said plainly. the api checks the rest."""
    if not isinstance(args, dict):
        return "arguments must be an object"
    props = tool.schema.get("properties", {})
    for key in tool.schema.get("required", []):
        if args.get(key) in (None, ""):
            return f"{key} is required"
    for key in tool.path_args:
        # an id is one path segment. "../settings" must not walk to another route
        value = str(args.get(key, ""))
        if "/" in value or "\\" in value or value in (".", ".."):
            return f"{key} is not a valid id"
    for key, value in args.items():
        if key not in props:
            return f"unknown argument {key}"
        spec = props[key]
        problem = _wrong(spec, value)
        if problem:
            return f"{key} {problem}"
    return None


def _wrong(spec: Dict[str, Any], value: Any) -> Optional[str]:
    """what this value isn't, None when it fits"""
    if "enum" in spec and value not in spec["enum"]:
        return f"must be one of {', '.join(spec['enum'])}"
    kind = spec.get("type")
    if kind == "integer" and (isinstance(value, bool) or not isinstance(value, int)):
        return "must be a whole number"
    if kind == "string" and not isinstance(value, (str, int)):
        return "must be text"
    if kind == "boolean" and not isinstance(value, bool):
        return "must be true or false"
    if kind == "object" and not isinstance(value, dict):
        return "must be an object"
    if kind == "array":
        if not isinstance(value, list):
            return "must be a list"
        if not spec.get("minItems", 0) <= len(value) <= spec.get("maxItems", len(value)):
            return f"takes {spec.get('minItems', 0)} to {spec['maxItems']} at a time" if "maxItems" in spec \
                else f"needs at least {spec['minItems']}"
        for item in value:
            problem = _wrong(spec["items"], item)
            if problem:
                return f"has an entry that {problem}"
    return None
