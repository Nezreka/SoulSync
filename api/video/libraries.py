"""Video library mapping endpoints.

GET  /api/video/libraries -> discover the active server's Movies/TV libraries
                             + the user's current selection.
POST /api/video/libraries -> save {movies, movies_more?, tv, tv_more?, anime?, home_more?}
                             (library titles) for the active server. The scanner
                             then reads only those: each main pick plus its
                             ``*_more`` list. ``anime``
                             marks TV libraries whose shows are anime.
"""

from __future__ import annotations

from flask import jsonify, request

from utils.logging_config import get_logger

logger = get_logger("video_api.libraries")
_unread_checked = False
_asked: set = set()   # libraries queued this run, so a save never re-queues one


def _start_library_scans(db, server, before, *, manual: bool = False) -> list:
    """read each newly switched on movie / tv library in the background
    (core/video/library_scan.py). the names of those started."""
    from core.video import library_scan
    from core.video.sources import video_jellyfin_config, video_plex_config
    if server not in ("plex", "jellyfin"):
        return []
    after = db.get_library_selection(server)
    new = library_scan.added(before, after)
    # one switched on before it was read on switch-on: read it once this run
    new += [p for p in library_scan.unread_extras(db, after)
            if p not in new and p not in _asked]
    cfg = video_plex_config(db) if server == "plex" else video_jellyfin_config(db)
    if not cfg.get("base_url"):
        if new:
            logger.info("video libraries switched on but no %s address is set, so not read yet: %s",
                        server, ", ".join(t for _k, t in new))
        return []
    # never on the request: the scan runs on its own thread
    _asked.update(new)
    # ``manual``: an admin switched the library on just now, so it's read even
    # while the video side's background work is paused (#2523)
    library_scan.start(db, new, keep=library_scan.picks(after), manual=manual)
    if new:
        logger.info("video libraries switched on, reading now: %s", ", ".join(t for _k, t in new))
    return [t for _k, t in new]


def register_routes(bp):
    # one library being read after it was switched on (core/video/library_scan)
    @bp.route("/libraries/scan", methods=["GET"])
    def video_library_scans():
        from core.video import library_scan
        global _unread_checked
        # once per run: an extra library switched on before it was read when
        # switched on is read now, so nobody has to switch it off and on
        if not _unread_checked:
            _unread_checked = True
            try:
                from core.video.sources import resolve_video_server

                from . import get_video_db
                db = get_video_db()
                server = resolve_video_server()
                if server:
                    _start_library_scans(db, server, db.get_library_selection(server))
            except Exception:  # noqa: BLE001 - the status still answers
                logger.debug("unread library check failed", exc_info=True)
        return jsonify({"scans": library_scan.status()})

    # your library's folders (core/video/drive_map): every folder the server's
    # libraries read and where soulsync reaches it. under /libraries so the
    # admin-only guard covers it.
    @bp.route("/libraries/drives", methods=["GET"])
    def video_server_drives():
        from . import get_video_db
        from core.video import drive_map
        try:
            return jsonify({"folders": drive_map.server_folders(get_video_db())})
        except Exception:
            logger.exception("Failed to list the library's folders")
            return jsonify({"error": "Failed to list the library's folders"}), 500

    @bp.route("/libraries/drives", methods=["POST"])
    def video_save_drive_map():
        from . import get_video_db
        from core.video import drive_map
        data = request.get_json(silent=True) or {}
        try:
            saved = drive_map.save(get_video_db(), data.get("map"))
        except ValueError as e:
            return jsonify({"error": str(e)}), 400
        logger.info("video library folders saved: %d reached", len(saved))
        # a newly reached folder can put titles in a video library (#2029)
        from core.video.libraries import attribute_files
        attribute_files(get_video_db())
        return jsonify({"success": True, "map": saved,
                        "folders": drive_map.server_folders(get_video_db())})

    @bp.route("/libraries/drives/check", methods=["POST"])
    def video_check_drive():
        from . import get_video_db
        from core.video import drive_map
        data = request.get_json(silent=True) or {}
        try:
            return jsonify(drive_map.check(get_video_db(), data.get("server"), data.get("local")))
        except Exception:
            logger.exception("Drive check failed")
            return jsonify({"ok": False, "message": "The check failed"}), 500

    # ── video libraries (#2029): named movie / TV libraries with their own
    # folders. under /libraries so the admin-only guard covers them.
    @bp.route("/libraries/folders", methods=["GET"])
    def video_library_folders():
        from . import get_video_db
        from core.video.libraries import list_libraries
        db = get_video_db()
        try:
            conn = db.connect()
            try:
                genres = [r[0] for r in conn.execute(
                    "SELECT name FROM genres ORDER BY name COLLATE NOCASE").fetchall()]
            finally:
                conn.close()
            return jsonify({"libraries": list_libraries(db), "genres": genres})
        except Exception:
            logger.exception("Failed to list the video libraries")
            return jsonify({"error": "Failed to list the video libraries"}), 500

    @bp.route("/libraries/folders", methods=["POST"])
    def video_library_folder_create():
        from . import get_video_db
        from core.video.libraries import create_library
        try:
            lib = create_library(get_video_db(), request.get_json(silent=True) or {})
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400
        logger.info("video library added: %s (%s) at %s", lib["name"], lib["kind"], lib["path"])
        return jsonify({"success": True, "library": lib})

    @bp.route("/libraries/folders/<int:library_id>", methods=["PUT"])
    def video_library_folder_update(library_id):
        from . import get_video_db
        from core.video.libraries import update_library
        try:
            lib = update_library(get_video_db(), library_id, request.get_json(silent=True) or {})
        except LookupError as e:
            return jsonify({"success": False, "error": str(e)}), 404
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400
        return jsonify({"success": True, "library": lib})

    @bp.route("/libraries/folders/<int:library_id>", methods=["DELETE"])
    def video_library_folder_delete(library_id):
        from . import get_video_db
        from core.video.libraries import delete_library
        try:
            if not delete_library(get_video_db(), library_id):
                return jsonify({"success": False, "error": "No such library"}), 404
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400
        return jsonify({"success": True})

    @bp.route("/libraries/folders/<int:library_id>/default", methods=["POST"])
    def video_library_folder_default(library_id):
        from . import get_video_db
        from core.video.libraries import set_default
        try:
            lib = set_default(get_video_db(), library_id)
        except LookupError as e:
            return jsonify({"success": False, "error": str(e)}), 404
        except ValueError as e:
            return jsonify({"success": False, "error": str(e)}), 400
        return jsonify({"success": True, "library": lib})

    @bp.route("/libraries", methods=["GET"])
    def video_libraries():
        from . import get_video_db
        try:
            from core.video.sources import (_auto_pick_single_libraries, list_video_libraries,
                                             resolve_video_server)
            libs = list_video_libraries() or {"server": None, "movies": [], "tv": []}
            server = libs.get("server") or resolve_video_server()
            libs["selected"] = (_auto_pick_single_libraries(
                                    libs.get("server"), libs, get_video_db().get_library_selection(server),
                                    db=get_video_db())
                                if server else {"movies": None, "tv": None})
            from core.video import library_scan
            libs["scans"] = library_scan.status()
            return jsonify(libs)
        except Exception:
            logger.exception("Failed to list video libraries")
            return jsonify({"error": "Failed to list video libraries"}), 500

    @bp.route("/server", methods=["GET"])
    def video_server_status():
        """Which server the video side uses + which of Plex/Jellyfin are configured
        (so the UI can show a picker, or a 'connect a server' message)."""
        try:
            from core.video.sources import (resolve_video_server,
                                             video_plex_config, video_jellyfin_config)
            plex = bool(video_plex_config().get("base_url"))
            jelly = bool(video_jellyfin_config().get("base_url"))
            return jsonify({"server": resolve_video_server(), "plex": plex, "jellyfin": jelly})
        except Exception:
            logger.exception("video server status failed")
            return jsonify({"server": None, "plex": False, "jellyfin": False})

    @bp.route("/server", methods=["POST"])
    def video_server_set():
        """Set the explicit video-side server pick (only meaningful when both Plex
        and Jellyfin are configured)."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        choice = body.get("server")
        # soulsync: its own folder scan is the library (core/video/disk_source.py)
        if choice not in ("plex", "jellyfin", "soulsync"):
            return jsonify({"error": "bad server"}), 400
        db = get_video_db()
        said = {}
        try:
            from core.video.sources import resolve_video_server
            was = resolve_video_server(db)
        except Exception:
            logger.exception("video server switch: could not tell which one it was")
            was = None

        def move():
            try:
                # with the two servers linked, the library follows the pick: every
                # linked title keeps its row (core/video/server_links.py)
                from core.video import server_links
                if server_links.enabled(db) and was != choice:
                    said["moved"] = server_links.rekey_library(db, was, choice)
            except Exception:
                logger.exception("video server switch: the library could not follow the pick")
            db.set_setting("video_server", choice)
            if choice == was:
                return
            try:
                # the "changed since the last scan" mark was the OTHER library's:
                # kept, the new one's first quick scan would read only what changed
                # since then and leave the library mostly empty
                db.set_setting("video_last_scan_at", "")
            except Exception:
                logger.debug("video server switch: scan baseline not cleared", exc_info=True)
            try:
                # what stays filed under the old server isn't shown any more:
                # the page says so instead of a library that looks empty
                left = db.titles_on_server(was)
                if left["movies"] or left["shows"]:
                    said["left"] = {"server": was, **left}
            except Exception:
                logger.debug("video server switch: could not count what stayed", exc_info=True)

        # a read of the old server stops first, or it goes on filing titles
        # under it after they moved: a second copy of each (#3176)
        from core.video import library_scan
        from core.video.scanner import peek_video_scanner
        if choice != was:
            library_scan.server_changed()
        scanner = peek_video_scanner()
        if scanner is None:
            move()
        else:
            scanner.server_changed(choice, move)
        try:
            from core.video.sources import invalidate_video_source_cache
            invalidate_video_source_cache()
        except Exception:   # noqa: BLE001, S110 - a stale cached connection ages out by itself
            pass
        return jsonify({"status": "saved", "server": choice, **said})

    @bp.route("/server/links", methods=["GET"])
    def video_server_links():
        """plex and jellyfin as one library: whether it's on, how much of the
        library is on the other server too, and the last pass."""
        from . import get_video_db
        from core.video import server_links
        try:
            return jsonify({"success": True, **server_links.counts(get_video_db()),
                            "last": server_links.status()})
        except Exception:
            logger.exception("video server links status failed")
            return jsonify({"success": False, "error": "Couldn't read the link status"}), 500

    @bp.route("/server/links", methods=["POST"])
    def video_server_links_set():
        """body ``{enabled?: bool, run?: bool}``: switch linking on or off,
        and/or read the other server now (in the background)."""
        from . import get_video_db
        from core.video import server_links
        body = request.get_json(silent=True) or {}
        db = get_video_db()
        if isinstance(body.get("enabled"), bool):
            db.set_setting(server_links.SETTING, "1" if body["enabled"] else "0")
        started = False
        if body.get("run") or body.get("enabled") is True:
            if not server_links.other_server(db):
                if body.get("run"):
                    return jsonify({"success": False,
                                    "error": "Connect both Plex and Jellyfin first."}), 400
            else:
                started = server_links.run_async(db)
        return jsonify({"success": True, "started": started, **server_links.counts(db),
                        "last": server_links.status()})

    @bp.route("/service-status", methods=["GET"])
    def video_service_status():
        """Unified sidebar status for the video side: metadata (TMDB/TVDB keys), the active
        media server, and the download preference. Deliberately 'configured'-based (no live
        network probe) so the 5s sidebar poll stays cheap and never hammers Plex/TMDB."""
        from . import get_video_db
        try:
            from core.video import download_config
            from core.video.sources import (resolve_video_server, video_plex_config,
                                             video_jellyfin_config)
            db = get_video_db()
            tmdb = bool((db.get_setting("tmdb_api_key") or "").strip())
            tvdb = bool((db.get_setting("tvdb_api_key") or "").strip())
            server = resolve_video_server()
            plex_ok = bool(video_plex_config().get("base_url"))
            jelly_ok = bool(video_jellyfin_config().get("base_url"))
            dl = download_config.load(db)
            mode = dl.get("download_mode") or "soulseek"
            order = dl.get("hybrid_order") or []
            dl_name = (" → ".join(s.capitalize() for s in order)) if mode == "hybrid" \
                else str(mode).capitalize()
            return jsonify({
                "metadata": {"configured": bool(tmdb and tvdb), "tmdb": tmdb, "tvdb": tvdb,
                             "name": "TMDB / TVDB"},
                "server": {"active": server,
                           "configured": bool(plex_ok or jelly_ok or server == "soulsync"),
                           "plex": plex_ok, "jellyfin": jelly_ok,
                           "name": ("SoulSync" if server == "soulsync" else server.capitalize())
                           if server else "No server"},
                "download": {"configured": True, "mode": mode, "hybrid_order": order,
                             "name": dl_name},
            })
        except Exception:
            logger.exception("video service-status failed")
            return jsonify({
                "metadata": {"configured": False, "name": "TMDB / TVDB"},
                "server": {"active": None, "configured": False, "name": "No server"},
                "download": {"configured": True, "name": "Soulseek"},
            })

    @bp.route("/server-config", methods=["GET"])
    def video_server_config_get():
        """What the settings form shows: video's OWN stored creds when it has any,
        else the values INHERITED (read-only) from music. Deliberately the stored
        override and not the effective config - a half-filled override (url typed,
        key not yet) has to stay on screen, or the field the user just typed gets
        replaced by the inherited value and looks like it vanished. 'inherited'
        flags tell the UI a field is a placeholder it can override; tokens/keys
        are returned masked."""
        from . import get_video_db
        try:
            from core.video.sources import video_plex_config, video_jellyfin_config
            db = get_video_db()

            def own(key):
                try:
                    return (db.get_setting(key) or "").strip()
                except Exception:
                    return ""

            def view(url_key, secret_key, inherited):
                url, secret = own(url_key), own(secret_key)
                if url or secret:
                    return url, secret, False   # video's own, even half-filled
                return (inherited.get("base_url") or "",
                        inherited.get("token") or inherited.get("api_key") or "", True)

            def mask(v):
                v = v or ""
                return ("•" * 12) if v else ""

            p_eff, j_eff = video_plex_config(db), video_jellyfin_config(db)
            pu, pt, p_inh = view("video_plex_url", "video_plex_token", p_eff)
            ju, jk, j_inh = view("video_jellyfin_url", "video_jellyfin_key", j_eff)

            def in_use(eff):
                """the connection video really uses is whole (its own when both
                halves are saved, else music's). a half-filled own one is
                ignored by the connection, so the form can show a half while
                video still works through music's"""
                return {"ready": bool(eff.get("base_url") and (eff.get("token") or eff.get("api_key"))),
                        "source": eff.get("source") or "music"}
            return jsonify({
                "plex": {"base_url": pu, "token": mask(pt),
                         "has_token": bool(pt), "inherited": p_inh, "in_use": in_use(p_eff)},
                "jellyfin": {"base_url": ju, "api_key": mask(jk),
                             "has_key": bool(jk), "inherited": j_inh, "in_use": in_use(j_eff)},
            })
        except Exception:
            # not an empty 200: the page would show "not connected" (#3173)
            logger.exception("video server-config get failed")
            return jsonify({"error": "Couldn't read the video connection"}), 500

    @bp.route("/server-config", methods=["POST"])
    def video_server_config_set():
        """Save the video side's OWN Plex/Jellyfin creds to video.db (NEVER the music
        config). An empty/blank field clears that override → video falls back to
        inheriting music's value. A masked token (all •) is left untouched, and so
        is a field that isn't sent: send only what changed (#3173)."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        db = get_video_db()

        def is_mask(v):
            return bool(v) and set(str(v)) == {"•"}

        def put(key, val):
            if is_mask(val):
                return  # unchanged masked secret — keep what's stored
            db.set_setting(key, (val or "").strip())

        from core.video.sources import configured_video_servers, resolve_video_server
        was = resolve_video_server(db)
        plex = body.get("plex") or {}
        jelly = body.get("jellyfin") or {}
        if "base_url" in plex:
            put("video_plex_url", plex.get("base_url"))
        if "token" in plex:
            put("video_plex_token", plex.get("token"))
        if "base_url" in jelly:
            put("video_jellyfin_url", jelly.get("base_url"))
        if "api_key" in jelly:
            put("video_jellyfin_key", jelly.get("api_key"))
        if (not db.get_setting("video_server") and was in configured_video_servers(db)
                and resolve_video_server(db) != was):
            # nobody picked one, it was the only one: a second connection doesn't
            # make itself the video server (#3176)
            db.set_setting("video_server", was)
        return jsonify({"status": "saved"})

    @bp.route("/server-config/test", methods=["POST"])
    def video_server_config_test():
        """Test the video side's effective connection for one server, using its OWN
        stored/inherited creds (so it verifies exactly what the video scan will use)."""
        body = request.get_json(silent=True) or {}
        which = body.get("server")
        if which not in ("plex", "jellyfin"):
            return jsonify({"success": False, "error": "bad server"}), 400
        try:
            if which == "plex":
                from core.video.sources import video_plex_config, PLEX_CONNECT_TIMEOUT, invalidate_video_source_cache
                cfg = video_plex_config()
                if not cfg.get("base_url") or not cfg.get("token"):
                    return jsonify({"success": False, "error": "Plex URL/token not set"})
                from plexapi.server import PlexServer
                srv = PlexServer(cfg["base_url"], cfg["token"], timeout=PLEX_CONNECT_TIMEOUT)
                invalidate_video_source_cache()
                return jsonify({"success": True, "message": "Connected to " + (srv.friendlyName or "Plex")})
            from core.video.sources import video_jellyfin_config, video_jellyfin_test
            ok, message = video_jellyfin_test(video_jellyfin_config())
            if ok:
                return jsonify({"success": True, "message": message})
            return jsonify({"success": False, "error": message})
        except Exception as e:
            return jsonify({"success": False, "error": str(e) or "connection failed"})

    @bp.route("/jellyfin/users", methods=["GET"])
    def video_jellyfin_users():
        """List the Jellyfin server's users so the video side can pick one (its
        libraries are scoped to that user) — mirrors the music user picker. Uses
        video's own effective Jellyfin creds."""
        from . import get_video_db
        try:
            from core.video.sources import video_jellyfin_config
            cfg = video_jellyfin_config()
            base = (cfg.get("base_url") or "").rstrip("/")
            key = cfg.get("api_key") or ""
            if not base or not key:
                return jsonify({"success": False, "users": []})
            import requests
            from core.jellyfin_client import jellyfin_auth_headers
            r = requests.get(base + "/Users", headers=jellyfin_auth_headers(key), timeout=8)
            if r.status_code != 200:
                return jsonify({"success": False, "users": [], "error": "HTTP %d" % r.status_code})
            users = r.json() or []
            out = [{"id": u.get("Id"), "name": u.get("Name"),
                    "admin": bool((u.get("Policy") or {}).get("IsAdministrator"))}
                   for u in users if u.get("Id")]
            selected = get_video_db().get_setting("video_jellyfin_user") or ""
            return jsonify({"success": True, "users": out, "selected": selected})
        except Exception as e:
            return jsonify({"success": False, "users": [], "error": str(e)})

    @bp.route("/jellyfin/user", methods=["POST"])
    def video_jellyfin_user_set():
        """Persist the chosen Jellyfin user (its Id) for the video side."""
        from . import get_video_db
        body = request.get_json(silent=True) or {}
        get_video_db().set_setting("video_jellyfin_user", (body.get("user") or "").strip())
        return jsonify({"status": "saved"})

    @bp.route("/libraries", methods=["POST"])
    def save_video_libraries():
        from . import get_video_db
        try:
            from core.video.sources import resolve_video_server
            body = request.get_json(silent=True) or {}
            server = resolve_video_server()
            if not server:
                return jsonify({"error": "no video server"}), 400
            # movies_more / tv_more / anime are optional: an older client that
            # sends only movies + tv leaves them as they are
            def listed(key):
                return body.get(key) if isinstance(body.get(key), list) else None
            before = get_video_db().get_library_selection(server)
            get_video_db().set_library_selection(
                server, body.get("movies"), body.get("tv"),
                tv_more=listed("tv_more"), anime=listed("anime"),
                movies_more=listed("movies_more"), home_more=listed("home_more"))
            if listed("home_more") is not None:
                # a home video library switched on is read now, not at the next scan
                from core.video import home_videos
                home_videos.scan_async(get_video_db())
            # a movie or tv library switched on is read now, just that one,
            # not at the next scan. one switched off: nothing is deleted
            from core.video import library_scan
            started = _start_library_scans(get_video_db(), server, before, manual=True)
            # the folders list follows the picks at once, not in 10 minutes
            from core.video import drive_map
            drive_map.forget_server_folders()
            return jsonify({"status": "saved", "server": server, "started": started,
                            "scans": library_scan.status()})
        except Exception:
            logger.exception("Failed to save video library selection")
            return jsonify({"error": "Failed to save selection"}), 500
