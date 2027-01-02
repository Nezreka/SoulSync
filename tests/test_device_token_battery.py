"""the authorization battery (PAIRING_SPEC.md 4, 8): every rule of the real
app, every method, called with a device token. a route a device may use has
to opt in (@device_pick / @device_playback, core/connect/device_access.py);
every other one refuses before its view runs.

the opted-in routes are pinned below. opting a route in is a decision, so
it changes this list in the same change, where a reviewer sees it.
"""

from __future__ import annotations

import json
import re
from uuid import uuid4

import pytest

web_server = pytest.importorskip("web_server")

from core.connect import device_access as A  # noqa: E402
from core.connect import device_tokens as T  # noqa: E402

# endpoint -> mark. the whole allow-list: add here only with the route
OPTED_IN = {
    # a friend's place, visited from the app (api/friend_place.py): the list
    # of places this profile may visit, and the visit itself, which only reaches
    # what the friend shares and this profile was let in to
    # between two servers: 404 to everyone but a linked friend's (api/friend_copies.py)
    "friend_copies.copy_shelf": A.PLAYBACK,
    "friend_copies.copy_file": A.PLAYBACK,
    # an admin's phone or tv copies a friend's title here (admin checked inside)
    "friend_copies.friend_copying": A.PLAYBACK,
    "friend_copies.friend_copy": A.PLAYBACK,
    # the social page on a phone or a tv: always the profile the device picked,
    # an admin's too. deleting your own page stays on the web
    "social.overview": A.PLAYBACK,
    "social.view": A.PLAYBACK,
    "social.search": A.PLAYBACK,
    "social.friends_request": A.PLAYBACK,
    "social.friends_respond": A.PLAYBACK,
    "social.friends_remove": A.PLAYBACK,
    "social.friends_block": A.PLAYBACK,
    # the rules, once, and telling metasync about somebody. google wants both in the app
    "social.rules_shown": A.PLAYBACK,
    "social.rules_accept": A.PLAYBACK,
    "social.report": A.PLAYBACK,
    "social.blend": A.PLAYBACK,
    "social.profile_save": A.PLAYBACK,
    "social.profile_rotate_code": A.PLAYBACK,
    # whoever can make a page in the app can take it back there. google wants that too
    "social.profile_delete": A.PLAYBACK,
    # messages with friends: the picked profile's own, whoever's phone it is
    "social_messages.conversations": A.PLAYBACK,
    "social_messages.unread": A.PLAYBACK,
    "social_messages.conversation": A.PLAYBACK,
    "social_messages.send": A.PLAYBACK,
    "social_messages.again": A.PLAYBACK,
    "social_messages.read": A.PLAYBACK,
    "social_messages.clear": A.PLAYBACK,
    "social_messages.settings": A.PLAYBACK,
    "social_messages.report": A.PLAYBACK,
    # public playlists: looking, and keeping one here. publishing is the web's
    "playlist_catalog.search": A.PLAYBACK,
    "playlist_catalog.entry_songs": A.PLAYBACK,
    "playlist_catalog.report": A.PLAYBACK,
    "playlist_follows.preview_follow": A.PLAYBACK,
    "playlist_follows.create_follow": A.PLAYBACK,
    "playlist_follows.copy_list": A.PLAYBACK,
    "playlist_follows.sync_follow": A.PLAYBACK,
    "playlist_follows.remove_follow": A.PLAYBACK,
    "friend_place.my_friends": A.PLAYBACK,
    "friend_place.visit": A.PLAYBACK,
    "friend_place.shared_here": A.PLAYBACK,
    "friend_place.shared_songs": A.PLAYBACK,
    "lib2_friend_album": A.PLAYBACK,
    # what plugins add to the player, for the person the device is signed in as (api/plugins.py)
    "plugins.my_plugins": A.PLAYBACK,
    "plugins.plugin_rows": A.PLAYBACK,
    "plugins.plugin_search": A.PLAYBACK,
    "plugins.plugin_page": A.PLAYBACK,
    "plugins.plugin_groups": A.PLAYBACK,
    "plugins.plugin_suggest": A.PLAYBACK,
    "plugins.plugin_action": A.PLAYBACK,
    "plugins.my_plugin_settings": A.PLAYBACK,
    "lib2_friend_artist": A.PLAYBACK,
    "lib2_artist_at_friends": A.PLAYBACK,
    # the apps' screensaver web view (its static files: /static/dist and
    # /static/screensaver only, see test_the_screensaver_page_loads_whole)
    "screensaver_embed": A.PLAYBACK,
    # soul city's pack for the tv apps (/static/screensaver/roku/<file>)
    "screensaver_roku_pack": A.PLAYBACK,
    "devices.device_me": A.PICK,
    "devices.device_pick_list": A.PICK,
    "devices.device_pick_avatar": A.PICK,
    "devices.device_pick_profile": A.PICK,
    # login mode: the device signs in as an account, at its pick or to switch (#2846)
    "devices.device_sign_in": A.PICK,
    # music apps: every Subsonic method is one route; the methods themselves
    # are pinned in tests/subsonic/test_methods.py
    "subsonic.rest": A.PLAYBACK,
    # the player's playback (core/player/playable.py): a music app plays
    # tracks through these, as its profile
    "player_stream.playable": A.PLAYBACK,
    # what this server can do, by name (api/bootstrap.py)
    "bootstrap_contract.get_health_bootstrap": A.PLAYBACK,
    # the tv home's hero preview: which clip a resting card plays
    "player_video_playlists_api.player_hero_preview": A.PLAYBACK,
    "player_video_playlists_api.player_hero_preview_youtube": A.PLAYBACK,
    "player_stream.stream": A.PLAYBACK,
    "player_stream.track_beatmap": A.PLAYBACK,
    "player_stream.transcode": A.PLAYBACK,
    "player_stream.transcode_start": A.PLAYBACK,
    "player_stream.speedtest": A.PLAYBACK,
    "player_tracks.tracks": A.PLAYBACK,
    "player_tracks.markers": A.PLAYBACK,
    "player_tracks.subtitle": A.PLAYBACK,
    "player_tracks.lyrics": A.PLAYBACK,
    "player_tracks.chapters": A.PLAYBACK,
    "player_tracks.chapter_thumb": A.PLAYBACK,
    "player_tracks.loudness": A.PLAYBACK,
    # the info sheet (api/player_info.py): what the app shows under "Info"
    "player_info.item_info": A.PLAYBACK,
    # the panel under the picture: where an episode sits
    "player_info.episode_context": A.PLAYBACK,
    # "Play version": every copy of a title
    "player_info.title_versions": A.PLAYBACK,
    # full /player app routes (caller profile playback/browse state only)
    "player.get_progress": A.PLAYBACK,
    "player.put_progress": A.PLAYBACK,
    "player.lookup_progress": A.PLAYBACK,
    "player.finish_progress": A.PLAYBACK,
    "player.get_watched_ids": A.PLAYBACK,
    "player.mark_watched": A.PLAYBACK,
    "player.delete_progress": A.PLAYBACK,
    "player.continue_rail": A.PLAYBACK,
    "player.video_catalog": A.PLAYBACK,
    "player.youtube_poster": A.PLAYBACK,
    "video_api.video_discover_morelike": A.PLAYBACK,
    # the apps' search asks tmdb for what the library doesn't have; refused,
    # the app's Request tab never showed
    "video_api.video_search": A.PLAYBACK,
    "player.collections": A.PLAYBACK,
    "player.youtube_home": A.PLAYBACK,
    "player.youtube_channel": A.PLAYBACK,
    "player.music_channels": A.PLAYBACK,
    "player.get_favorites": A.PLAYBACK,
    "player.put_favorites": A.PLAYBACK,
    "player.get_watchlist": A.PLAYBACK,
    "player.add_to_watchlist": A.PLAYBACK,
    "player.remove_from_watchlist": A.PLAYBACK,
    # the watchlist kept in step with the profile's own plex / jellyfin / emby (#2845)
    "player.watchlist_sync_status": A.PLAYBACK,
    "player.watchlist_sync_enabled": A.PLAYBACK,
    "player.watchlist_sync_plex_pin": A.PLAYBACK,
    "player.watchlist_sync_plex_check": A.PLAYBACK,
    "player.watchlist_sync_connect": A.PLAYBACK,
    "player.watchlist_sync_update": A.PLAYBACK,
    "player.watchlist_sync_disconnect": A.PLAYBACK,
    "player.watchlist_sync_run": A.PLAYBACK,
    "player.get_home_layout": A.PLAYBACK,
    "player.put_home_layout": A.PLAYBACK,
    "player.reset_home_layout": A.PLAYBACK,
    # the rows of the movies, tv, music and youtube pages, and the libraries
    # (the app draws the same pages the web player does)
    "player.get_page_layout": A.PLAYBACK,
    "player.put_page_layout": A.PLAYBACK,
    "player.reset_page_layout": A.PLAYBACK,
    "player.music_listening": A.PLAYBACK,
    "player.player_libraries_list": A.PLAYBACK,
    "player.player_setup_get": A.PLAYBACK,
    "player.player_setup_put": A.PLAYBACK,
    # home videos (api/player_home.py): the app's home videos page, and
    # setup's home video sources for an admin's phone
    "player_home.home_overview": A.PLAYBACK,
    "player_home.home_memories": A.PLAYBACK,
    "player_home.home_videos_page": A.PLAYBACK,
    "player_home.home_video_get": A.PLAYBACK,
    "player_home.home_video_put": A.PLAYBACK,
    "player_home.home_thumb": A.PLAYBACK,
    "player_home.home_frame": A.PLAYBACK,
    "player_home.home_sources_get": A.PLAYBACK,
    "player_home.home_sources_put": A.PLAYBACK,
    "player_home.home_scan_status": A.PLAYBACK,
    "player_home.home_scan_start": A.PLAYBACK,
    "player_home.home_folder_check": A.PLAYBACK,
    # the app's music rows read the profile's own listening stats (5914aef37
    # opted these in; this list was not told)
    "stats.stats_cached": A.PLAYBACK,
    "stats.stats_top_artists": A.PLAYBACK,
    "stats.stats_top_albums": A.PLAYBACK,
    "stats.stats_top_tracks": A.PLAYBACK,
    "stats.stats_genres": A.PLAYBACK,
    "stats.stats_recent": A.PLAYBACK,
    "stats.stats_resolve_track": A.PLAYBACK,
    "lib2_artist_your_plays": A.PLAYBACK,
    # the player's search box: names you own, in one quick read
    "lib2_quick_search": A.PLAYBACK,
    # home's Recently Added Music
    "lib2_recent_albums": A.PLAYBACK,
    "player.maker_titles": A.PLAYBACK,
    "player.title_logos": A.PLAYBACK,
    "player.keyword_titles": A.PLAYBACK,
    "player.player_playlists": A.PLAYBACK,
    "player.player_playlist": A.PLAYBACK,
    # pinned playlists and the profile's own order of them
    "player.player_pin_playlist": A.PLAYBACK,
    "player.player_order_playlists": A.PLAYBACK,
    "player.player_music_favorite_ids": A.PLAYBACK,
    "player.player_music_favorite_songs": A.PLAYBACK,
    "player.player_music_favorites": A.PLAYBACK,
    "player.player_playlist_folders": A.PLAYBACK,
    "player.player_playlist_into_folder": A.PLAYBACK,
    "user_playlists.add_user_playlist_tracks": A.PLAYBACK,
    "user_playlists.remove_matching_user_playlist_tracks": A.PLAYBACK,
    "user_playlists.like_songs": A.PLAYBACK,
    # its own playlists: made, renamed, put in another order, songs moved or taken out (and put back), gone
    "user_playlists.create_user_playlist": A.PLAYBACK,
    "user_playlists.update_user_playlist": A.PLAYBACK,
    "user_playlists.delete_user_playlist": A.PLAYBACK,
    "user_playlists.reorder_user_playlist": A.PLAYBACK,
    "user_playlists.edit_user_playlist_songs": A.PLAYBACK,
    "user_playlists.undo_user_playlist_edit": A.PLAYBACK,
    # read only: songs that would fit in a playlist of yours, and the order its songs flow in
    "user_playlists.user_playlist_suggestions": A.PLAYBACK,
    "mirrored_playlists.mirrored_playlist_flow_order": A.PLAYBACK,
    "user_playlists.get_user_playlist_cover": A.PLAYBACK,
    "sidebar_weather.get_weather": A.PLAYBACK,
    "sidebar_weather.get_weather_here": A.PLAYBACK,
    "user_playlists.unlike_songs": A.PLAYBACK,
    "player.player_discover_playlists": A.PLAYBACK,
    "player.player_discover_playlist": A.PLAYBACK,
    "player.player_explore": A.PLAYBACK,
    "player.player_explore_seen": A.PLAYBACK,
    "player.artist_top_tracks": A.PLAYBACK,
    "player.artist_on_playlists": A.PLAYBACK,
    # the DJ button (core/player/dj.py): songs worked into what's playing
    "player.music_dj_modes": A.PLAYBACK,
    "player.music_dj_picks": A.PLAYBACK,
    # radio from a song (core/player/radio.py): the app's Start radio
    "player.music_track_radio": A.PLAYBACK,
    # and from an album, an artist or a playlist
    "player.music_set_radio": A.PLAYBACK,
    # a sonic adventure between two songs (the app's Sonic adventure)
    "player.music_sonic_adventure": A.PLAYBACK,
    # a song played on a tv or phone is a play, like one in the browser: its
    # own history, and its own scrobbles once it has counted
    "library_log_play": A.PLAYBACK,
    "library_log_play_eligible": A.PLAYBACK,
    # songs of a queue that aren't in the library (api/player_missing.py)
    "player_missing.find_missing_song": A.PLAYBACK,
    "player_missing.missing_song_audio": A.PLAYBACK,
    # one a playlist keeps out of the library goes into it, by its own profile
    "player.player_keep_apart": A.PLAYBACK,
    # don't learn my taste from this: the profile's own list
    "discover_routes.list_left_out": A.PLAYBACK,
    "discover_routes.add_left_out": A.PLAYBACK,
    "discover_routes.remove_left_out": A.PLAYBACK,
    "player.get_player_settings": A.PLAYBACK,
    "player.put_player_settings": A.PLAYBACK,
    # its own equalizer curves
    "player.list_eq_curves": A.PLAYBACK,
    "player.change_eq_curve": A.PLAYBACK,
    "player.find_headphones": A.PLAYBACK,
    # looks for Now Playing people here share: everyone's to see, one's own to share
    "player.list_shared_skins": A.PLAYBACK,
    "player.change_shared_skin": A.PLAYBACK,
    # its own year in listening, and the playlist made of it
    "player.year_in_listening": A.PLAYBACK,
    "player.save_year_playlist": A.PLAYBACK,
    "player.presence_beat": A.PLAYBACK,
    "player.presence_stop": A.PLAYBACK,
    "player.presence_list": A.PLAYBACK,
    "player.presence_together": A.PLAYBACK,
    "player.list_notes": A.PLAYBACK,
    "player.add_note": A.PLAYBACK,
    "player.edit_note": A.PLAYBACK,
    "player.delete_note": A.PLAYBACK,
    # the profile's own notifications and how it wants them
    "player.list_notifications": A.PLAYBACK,
    "player.read_notifications": A.PLAYBACK,
    "player.delete_notification": A.PLAYBACK,
    "player.get_notification_prefs": A.PLAYBACK,
    "player.put_notification_prefs": A.PLAYBACK,
    "player.test_notification": A.PLAYBACK,
    "player.guide_channels": A.PLAYBACK,
    "player.add_guide_channel": A.PLAYBACK,
    # what a channel being made would air: saves nothing (the tv apps' editor)
    "player.preview_guide_channel": A.PLAYBACK,
    "player.edit_guide_channel": A.PLAYBACK,
    "player.remove_guide_channel": A.PLAYBACK,
    "player.get_guide_lineup": A.PLAYBACK,
    "player.guide_schedule": A.PLAYBACK,
    # home's Favorite channels row: what's on the profile's favorites now
    "player.guide_favorites_now": A.PLAYBACK,
    "player.put_guide_lineup": A.PLAYBACK,
    "player.guide_watched": A.PLAYBACK,
    # the evening's premieres: server-decided, every device shows the same
    "player.guide_premieres": A.PLAYBACK,
    # the holiday channels, from what this profile sees. when they're on
    # (/guide/seasons/config) is a setting and stays the web's
    "player.guide_seasons": A.PLAYBACK,
    # the phone's Share a one-time link: behind the "share.links" permission,
    # and only a profile's own links (an admin's list has everyone's, titles only)
    "share_links.list_links": A.PLAYBACK,
    "share_links.create_link": A.PLAYBACK,
    "share_links.end_link": A.PLAYBACK,
    # a standing playlist link's turn: a new address, the old one dead
    "share_links.rotate_link": A.PLAYBACK,
    "share_links.link_pin": A.PLAYBACK,
    # letting a link give its files, or not any more: on the one who shares it
    "share_links.link_files": A.PLAYBACK,
    # letting a server's claim on a playlist link go: the owner's own list
    "share_links.clear_claim": A.PLAYBACK,
    # playlists followed on another server: a device lists and plays them.
    # following and letting go stay off this list: a playback token doesn't
    # get to send this server to an address, or sign anything as it
    "playlist_follows.list_follows": A.PLAYBACK,
    "playlist_follows.follow_songs": A.PLAYBACK,
    "playlist_follows.follow_song": A.PLAYBACK,
    "playlist_follows.follow_sound": A.PLAYBACK,
    "playlist_follows.cover": A.PLAYBACK,
    # the same for your own playlist in the catalog. anybody may see it
    "share_links.link_cover": A.PLAYBACK,
    "player.guide_people": A.PLAYBACK,
    "player.guide_person": A.PLAYBACK,
    "player.guide_reminders": A.PLAYBACK,
    "player.add_guide_reminder": A.PLAYBACK,
    "player.remove_guide_reminder": A.PLAYBACK,
    "player.player_downloads_list": A.PLAYBACK,
    "player.player_downloads_log": A.PLAYBACK,
    "player.player_downloads_removed": A.PLAYBACK,
    # player downloads (api/player_offline.py): the app's quality sheet,
    # its downloads, its device report, wanted list and offline sync
    "player_offline.offline_plan": A.PLAYBACK,
    "player_offline.offline_prepare": A.PLAYBACK,
    "player_offline.offline_prepare_status": A.PLAYBACK,
    "player_offline.offline_file": A.PLAYBACK,
    "player_offline.offline_report": A.PLAYBACK,
    "player_offline.offline_devices": A.PLAYBACK,
    "player_offline.offline_wishes": A.PLAYBACK,
    "player_offline.offline_rule_put": A.PLAYBACK,
    "player_offline.offline_rule_delete": A.PLAYBACK,
    "player_offline.offline_wanted": A.PLAYBACK,
    "player_offline.offline_sync": A.PLAYBACK,
    "player_offline.offline_settings_get": A.PLAYBACK,
    "player_offline.offline_settings_put": A.PLAYBACK,
    "player.player_admin_users": A.PLAYBACK,
    "player.player_admin_user_downloads": A.PLAYBACK,
    # read-only browse, detail, and artwork GET routes used by /player
    "video_api.video_poster": A.PLAYBACK,
    "video_api.video_backdrop": A.PLAYBACK,
    "video_api.video_show_banner": A.PLAYBACK,
    "video_api.video_show_detail": A.PLAYBACK,
    "video_api.video_movie_detail": A.PLAYBACK,
    # a title not in the library, opened from the apps: the page you request
    # it from, like plex's
    "video_api.video_tmdb_detail": A.PLAYBACK,
    "video_api.video_tmdb_season": A.PLAYBACK,
    "video_api.video_person_detail": A.PLAYBACK,
    # the person page's local half, and following them from it (the video
    # gate still holds the follow to the profile's download right)
    "video_api.video_person_library": A.PLAYBACK,
    "video_api.video_person_follow": A.PLAYBACK,
    "video_api.video_detail_extras": A.PLAYBACK,
    "video_api.video_episode_extra": A.PLAYBACK,
    "video_api.video_calendar": A.PLAYBACK,
    "video_api.video_calendar_followed": A.PLAYBACK,
    "video_api.video_issues_list": A.PLAYBACK,
    "video_api.video_issues_create": A.PLAYBACK,
    "lib2_list_albums": A.PLAYBACK,
    "lib2_list_songs": A.PLAYBACK,
    "lib2_shuffle_songs": A.PLAYBACK,
    "lib2_folders": A.PLAYBACK,
    "lib2_folder_songs": A.PLAYBACK,
    "player_remote.remote_targets": A.PLAYBACK,
    "player_remote.remote_inbox": A.PLAYBACK,
    "player_remote.remote_command": A.PLAYBACK,
    # its own profile's browsers, nobody else's (core/player/browsers.py)
    "player_remote.remote_browsers": A.PLAYBACK,
    "player_remote.remote_browser": A.PLAYBACK,
    "player_remote.remote_browser_command": A.PLAYBACK,
    # one music queue across devices (api/player_queue.py): the app continues from here
    "player_queue.save_queue": A.PLAYBACK,
    "player_queue.queue_elsewhere": A.PLAYBACK,
    "player_social.social_home": A.PLAYBACK,
    "player_social.social_prefs": A.PLAYBACK,
    "player_social.social_moments": A.PLAYBACK,
    "player_social.social_react": A.PLAYBACK,
    "player_social.social_react_note": A.PLAYBACK,
    "player_social.social_people": A.PLAYBACK,
    "player_social.social_send": A.PLAYBACK,
    "player_social.social_inbox": A.PLAYBACK,
    "player_social.social_sent": A.PLAYBACK,
    "player_social.social_share": A.PLAYBACK,
    "player_social.social_seen": A.PLAYBACK,
    "player_social.social_reply": A.PLAYBACK,
    "player_social.social_hide": A.PLAYBACK,
    # ratings and reviews (api/player_reviews.py): the caller's own stars and words
    "player_reviews.rating_get": A.PLAYBACK,
    "player_reviews.rating_put": A.PLAYBACK,
    "player_reviews.rating_clear": A.PLAYBACK,
    "player_reviews.rating_lookup": A.PLAYBACK,
    "player_reviews.ratings_mine": A.PLAYBACK,
    "player_reviews.rating_prompt": A.PLAYBACK,
    "player_reviews.reviews_list": A.PLAYBACK,
    "player_reviews.review_put": A.PLAYBACK,
    "player_reviews.review_get": A.PLAYBACK,
    "player_reviews.review_delete": A.PLAYBACK,
    "player_reviews.review_helpful": A.PLAYBACK,
    "player_reviews.review_reply": A.PLAYBACK,
    "player_reviews.review_react": A.PLAYBACK,
    "player_reviews.reviews_recent": A.PLAYBACK,
    "player_reviews.review_settings_get": A.PLAYBACK,
    "player_reviews.review_settings_put": A.PLAYBACK,
    "lib2_list_artists": A.PLAYBACK,
    "lib2_get_artist": A.PLAYBACK,
    "lib2_get_album": A.PLAYBACK,
    "lib2_artwork": A.PLAYBACK,
    "discover_routes.image_proxy": A.PLAYBACK,
    "discover_routes.serve_cached_image": A.PLAYBACK,
    "podcasts_api.show_detail": A.PLAYBACK,
    "podcasts_api.audio_proxy": A.PLAYBACK,
    "podcasts_api.podcasts_watchlist_list": A.PLAYBACK,
    # games (the android apps): the library, art and favorites, playing a
    # game over webrtc, and watching one (watching needs no Games access)
    "games_api.games_favorite": A.PLAYBACK,
    "games_api.games_player_catalog": A.PLAYBACK,
    "games_api.games_art": A.PLAYBACK,
    # art and media used in place on a collection's own folders (#2779)
    "games_api.games_media_file": A.PLAYBACK,
    "games_api.games_sessions_list": A.PLAYBACK,
    "games_api.games_session_start": A.PLAYBACK,
    "games_api.games_session_get": A.PLAYBACK,
    "games_api.games_session_pause": A.PLAYBACK,
    "games_api.games_session_resume": A.PLAYBACK,  # behind the same check as pause
    "games_api.games_session_park": A.PLAYBACK,
    "games_api.games_session_end": A.PLAYBACK,
    "games_api.games_session_swap_disc": A.PLAYBACK,
    "games_api.games_session_save_state": A.PLAYBACK,
    "games_api.games_session_load_state": A.PLAYBACK,
    "games_api.games_session_telemetry": A.PLAYBACK,
    "games_api.games_session_ping": A.PLAYBACK,  # the app's latency ping, behind stream access
    "games_api.games_session_preflight_start": A.PLAYBACK,
    "games_api.games_session_return_control": A.PLAYBACK,
    "games_api.games_session_coop_join": A.PLAYBACK,
    "games_api.games_session_coop_leave": A.PLAYBACK,
    "games_api.games_session_watch_join": A.PLAYBACK,
    "games_api.games_session_watch_rtc": A.PLAYBACK,
    "games_api.games_session_watch_leave": A.PLAYBACK,
    "games_api.games_session_webrtc_config": A.PLAYBACK,
    "games_api.games_session_webrtc_offer": A.PLAYBACK,
    "games_api.games_session_webrtc_ice": A.PLAYBACK,
    "games_api.games_session_hls_manifest": A.PLAYBACK,
    "games_api.games_session_hls_segment": A.PLAYBACK,
    "games_api.games_session_ping": A.PLAYBACK,
    # playing a paired console: refused inside the route unless it's shared with
    # the device's profile (or that's an admin's) and the server allows it
    # (remote_driver)
    "games_api.games_remote_player": A.PLAYBACK,
    "games_api.games_remote_player_state": A.PLAYBACK,
    "games_api.games_remote_app_art": A.PLAYBACK,
    "games_api.games_remote_host_apps": A.PLAYBACK,
    "games_api.games_remote_session_start": A.PLAYBACK,
    "games_api.games_remote_starting": A.PLAYBACK,
    "games_api.games_remote_session_detail": A.PLAYBACK,
    "games_api.games_remote_session_ice_config": A.PLAYBACK,
    "games_api.games_remote_session_offer": A.PLAYBACK,
    "games_api.games_remote_session_ice": A.PLAYBACK,
    "games_api.games_remote_session_end": A.PLAYBACK,
    "games_api.games_remote_session_watch_join": A.PLAYBACK,
    "games_api.games_remote_session_watch_rtc": A.PLAYBACK,
    "audiobooks_api.library": A.PLAYBACK,
    "audiobooks_api.library_cover": A.PLAYBACK,
    "audiobooks_api.library_about": A.PLAYBACK,
    "video_api.subtitles_search": A.PLAYBACK,
    "video_api.subtitles_manual_download": A.PLAYBACK,
    "profile_admin.get_avatar": A.PLAYBACK,
    "video_api.video_request_create": A.PLAYBACK,
    "video_api.video_request_options": A.PLAYBACK,
    "player.request_music_track": A.PLAYBACK,
    # the app's side of the gemini waves (scrap/APP_BIC_AUDIT.md "Gemini app edits"):
    # what's under an album, lyrics sources + translate, automix, pasted links
    "player.music_album_more": A.PLAYBACK,
    "player_tracks.lyrics_sources_status": A.PLAYBACK,
    "player_tracks.lyrics_translate_route": A.PLAYBACK,
    "links.resolve_link_web": A.PLAYBACK,
    "links.link_action_web": A.PLAYBACK,
    "devices.device_switch_profiles": A.PLAYBACK,
    "devices.device_switch_profile": A.PLAYBACK,
    "devices.device_sign_out": A.PLAYBACK,
    # linking a tv by the code on its screen, from the phone in your hand. what
    # it links can do no more than the phone itself, and approving asks for the
    # profile's pin or password. the setting for everybody stays with admins
    "devices.link_view": A.PLAYBACK,
    "devices.link_claim": A.PLAYBACK,
    "devices.link_approve": A.PLAYBACK,
    "devices.link_deny": A.PLAYBACK,
    "player_stream.create_cast_token": A.PLAYBACK,
    "player.list_watch_parties": A.PLAYBACK,
    "player.invite_to_watch_party": A.PLAYBACK,
    "player.create_watch_party": A.PLAYBACK,
    "player.get_watch_party": A.PLAYBACK,
    "player.join_watch_party": A.PLAYBACK,
    "player.watch_party_events": A.PLAYBACK,
    "player.leave_watch_party": A.PLAYBACK,
    "player.update_watch_party_state": A.PLAYBACK,
    "player.post_watch_party_chat": A.PLAYBACK,
    "player.delete_watch_party": A.PLAYBACK,
    "player_listening.add_party_songs": A.PLAYBACK,
    "player_listening.change_party_song": A.PLAYBACK,
    # a phone's host asks someone who came by their link to go
    "player_listening.put_party_guest_out": A.PLAYBACK,
    "player.collection_poster": A.PLAYBACK,
    # an admin's phone or tv switches a collection's home row and channel (admin checked inside)
    "player.collection_placement": A.PLAYBACK,
    "player.get_commercials_config": A.PLAYBACK,
    "player.put_commercials_config": A.PLAYBACK,
    "player.get_commercials_status": A.PLAYBACK,
    "player.warm_commercials": A.PLAYBACK,
    "player.get_commercial_break": A.PLAYBACK,
    "player.schedule_commercial_breaks": A.PLAYBACK,
    "player.clear_commercials_cache": A.PLAYBACK,
    "player.player_issues_list": A.PLAYBACK,
    "player.player_issues_create": A.PLAYBACK,
    "player.player_issues_update": A.PLAYBACK,
    "player.player_issues_delete": A.PLAYBACK,
    "video_api.video_img_proxy": A.PLAYBACK,
    "player_tracks.subtitle_delay": A.PLAYBACK,
    "player_tracks.track_pick": A.PLAYBACK,
    "lib2_list_song_ids": A.PLAYBACK,
    "video_api.subtitles_ai_jobs": A.PLAYBACK,
    "video_api.subtitles_ai_enqueue": A.PLAYBACK,
    "video_api.subtitles_ai_cancel": A.PLAYBACK,
    "player_video_playlists_api.player_up_next": A.PLAYBACK,
    "player_video_playlists_api.player_up_next_youtube": A.PLAYBACK,
    "player_video_playlists_api.video_playlists_list": A.PLAYBACK,
    "player_video_playlists_api.video_playlists_create": A.PLAYBACK,
    "player_video_playlists_api.video_playlists_get": A.PLAYBACK,
    "player_video_playlists_api.video_playlists_update": A.PLAYBACK,
    "player_video_playlists_api.video_playlists_delete": A.PLAYBACK,
    "player_video_playlists_api.video_playlists_add_item": A.PLAYBACK,
    "player_video_playlists_api.video_playlists_remove_item": A.PLAYBACK,
    "player_video_playlists_api.player_trailer_stream": A.PLAYBACK,
    "hls_vod_api.hls_capabilities": A.PLAYBACK,
    "hls_vod_api.hls_start": A.PLAYBACK,
    "hls_vod_api.hls_serve_file": A.PLAYBACK,
    "hls_vod_api.hls_stop": A.PLAYBACK,
    # Hear: the app streams a capture to its own server to be identified
    "hear_routes.start_session": A.PLAYBACK,
    "hear_routes.add_chunk": A.PLAYBACK,
    "hear_routes.get_session": A.PLAYBACK,
    "hear_routes.like_heard": A.PLAYBACK,
    "hear_routes.wish_for_heard": A.PLAYBACK,
    "media_analysis_api.get_track_analysis": A.PLAYBACK,
    "media_analysis_api.get_similar_tracks": A.PLAYBACK,
    "media_analysis_api.get_sonic_adventure": A.PLAYBACK,
    "media_analysis_api.get_trickplay": A.PLAYBACK,
    "media_analysis_api.get_trickplay_sprite": A.PLAYBACK,
    "media_analysis_api.get_tracks_analysis_batch_route": A.PLAYBACK,
    "media_analysis_api.automix_plan_route": A.PLAYBACK,
    "media_analysis_api.automix_flow_route": A.PLAYBACK,
    "media_analysis_api.song_blend": A.PLAYBACK,
    "subtitle_tools_api.subtitle_capabilities": A.PLAYBACK,
    "live_tv.live_channels_list": A.PLAYBACK,
    "live_tv.live_programs_window": A.PLAYBACK,
    "live_tv.live_tune": A.PLAYBACK,
    # sound but no picture: the player asks for a conversion (#2697)
    "live_tv.live_convert": A.PLAYBACK,
    "live_tv.live_leave": A.PLAYBACK,
    "live_tv.live_stream_file": A.PLAYBACK,
    "live_tv.live_heartbeat": A.PLAYBACK,
    "live_tv.live_timeshift": A.PLAYBACK,
    # the stats panel and the guide's source pick (#2674, #2673)
    "live_tv.live_diagnostics": A.PLAYBACK,
    "live_tv.live_guide_sources": A.PLAYBACK,
    "live_tv.live_dvr_recordings_list": A.PLAYBACK,
    # which sides run: the apps hide an off side's tabs (#2783)
    "sides_api.sides_state": A.PLAYBACK,
}

IGNORED = {"HEAD", "OPTIONS"}
_ARG = re.compile(r"<(?:(\w+)(?:\([^)]*\))?:)?(\w+)>")


def _sample_path(rule) -> str:
    def sub(m):
        conv = m.group(1) or "string"
        return "1" if conv in ("int", "float") else "x"
    return _ARG.sub(sub, rule.rule)


def _calls(app):
    """(method, path, the endpoint that path really reaches) for every rule."""
    adapter = app.url_map.bind("localhost")
    out = []
    for rule in app.url_map.iter_rules():
        path = _sample_path(rule)
        for method in sorted((rule.methods or set()) - IGNORED):
            try:
                endpoint, _ = adapter.match(path, method=method)
            except Exception:  # noqa: BLE001 - a redirect or no match: still must refuse
                endpoint = None
            out.append((method, path, endpoint))
    return out


def _marks(app):
    return {ep: A.device_access(fn) for ep, fn in app.view_functions.items() if A.device_access(fn)}


@pytest.fixture(scope="module")
def tokens():
    db = web_server.get_database()
    pid = db.create_profile("battery_%s" % uuid4().hex[:6], "#123456", None, is_admin=False)
    live, live_id = T.create(db, name="battery live")
    assert T.pick_profile(db, live_id, pid)
    admin_dev, admin_id = T.create(db, name="battery admin")
    assert T.pick_profile(db, admin_id, 1)
    unprofiled, _ = T.create(db, name="battery waiting")
    revoked, revoked_id = T.create(db, name="battery revoked")
    T.revoke(db, revoked_id)
    yield {"live": live, "admin": admin_dev, "unprofiled": unprofiled, "revoked": revoked}
    db.delete_profile(pid)
    T.revoke(db, admin_id)


def test_the_allow_list_is_exactly_the_marked_routes():
    assert _marks(web_server.app) == OPTED_IN


# a paired PS5 or PC played from the tv: open to any profile it's shared with,
# so none is an admin route. each asks api/games/remote.remote_driver first
# (tests/games/test_remote_play_on_devices.py, test_remote_play_sharing.py)
def test_no_admin_route_opts_in():
    from core.permissions import declared_access
    assert not {ep for ep in OPTED_IN if declared_access(web_server.app.view_functions[ep]) == ("admin", None)}


def test_remote_play_turns_devices_away_with_the_switch_off(tokens, monkeypatch):
    """the real app, the real gate: the admin's own device token"""
    from core.games.settings import GamesSettings
    monkeypatch.setattr(GamesSettings, "remote_play_devices", property(lambda self: False))
    client = web_server.app.test_client()
    for method, path in (("GET", "/api/games/remote/hosts/x/apps"), ("POST", "/api/games/remote/hosts/x/sessions"),
                         ("GET", "/api/games/remote/hosts/x/apps/1/art"),
                         ("GET", "/api/games/remote/sessions/remote-x"), ("POST", "/api/games/remote/sessions/remote-x/end")):
        r = client.open(path, method=method, headers={"X-Device-Token": tokens["admin"]}, json={})
        assert r.status_code == 403, (path, r.get_data(as_text=True))


def _refused(client, token, method, path):
    r = client.open(path, method=method, headers={"X-Device-Token": token}, json={})
    # read the body whatever its content type: a .js path is relabelled as
    # javascript on the way out (_force_module_script_mimetype)
    try:
        body = json.loads(r.get_data(as_text=True) or "{}")
    except ValueError:
        body = {}
    return r.status_code, (body if isinstance(body, dict) else {}).get("error")


@pytest.mark.parametrize("who", ["live", "admin"])
def test_a_picked_device_is_refused_everywhere_it_has_not_opted_in(tokens, who):
    client = web_server.app.test_client()
    calls = _calls(web_server.app)
    assert len(calls) > 500  # the whole app, not a stub
    leaks = []
    for method, path, endpoint in calls:
        if endpoint in OPTED_IN:
            continue
        status, code = _refused(client, tokens[who], method, path)
        if (status, code) != (403, "device_not_allowed"):
            leaks.append((method, path, endpoint, status, code))
    assert not leaks, "a device reached routes that never opted in:\n" + "\n".join(map(str, leaks[:40]))


def test_an_unprofiled_device_reaches_only_pick_routes(tokens):
    client = web_server.app.test_client()
    leaks = []
    for method, path, endpoint in _calls(web_server.app):
        if OPTED_IN.get(endpoint) == A.PICK:
            continue
        status, code = _refused(client, tokens["unprofiled"], method, path)
        if status != 403 or code not in ("device_pick_first", "device_not_allowed"):
            leaks.append((method, path, endpoint, status, code))
    assert not leaks, "\n".join(map(str, leaks[:40]))


def test_a_revoked_device_reaches_nothing(tokens):
    client = web_server.app.test_client()
    leaks = []
    for method, path, endpoint in _calls(web_server.app):
        status, code = _refused(client, tokens["revoked"], method, path)
        if (status, code) != (401, "device_token_invalid"):
            leaks.append((method, path, endpoint, status, code))
    assert not leaks, "\n".join(map(str, leaks[:40]))


def test_an_unknown_path_is_refused_too(tokens):
    client = web_server.app.test_client()
    assert _refused(client, tokens["live"], "GET", "/api/no/such/route") == (403, "device_not_allowed")
    assert _refused(client, tokens["live"], "GET", "/static/style.css") == (403, "device_not_allowed")


def test_a_device_can_search_tmdb_for_what_the_library_lacks(tokens, monkeypatch):
    """the app's 'Not in your library' row and Request tab read /api/video/search
    with the device token; the route didn't opt in, so it was refused and the
    row never showed on a phone or a tv"""
    from core.video.enrichment import engine as E

    class _Engine:
        def search(self, q):
            return [{"kind": "movie", "tmdb_id": 1401586, "title": "Sonic the Hedgehog 4",
                     "library_id": None}]

    monkeypatch.setattr(E, "get_video_enrichment_engine", lambda: _Engine())
    client = web_server.app.test_client()
    r = client.get("/api/video/search?q=sonic", headers={"X-Device-Token": tokens["admin"]})
    assert r.status_code == 200, r.get_data(as_text=True)[:200]
    assert r.get_json()["results"][0]["title"] == "Sonic the Hedgehog 4"
