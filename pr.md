# soulsync 3.7.1: `dev` -> `main`

**live tv, hardware transcoding, ai subtitles, sonic analysis and a big player + app pass.** soulsync now tunes live tv from hdhomerun and m3u/iptv with a shared hls relay, timeshift buffer and dvr rules. video transcoding uses your actual gpu with segmented hls vod quality switching and hdr tonemapping, ai subtitles can generate, auto-sync and translate tracks, and music gets waveforms, bpm/key, sweet fades and sonic radio. the android and shield tv app has a matching release (**0.5.5**) that brings quality switching, trickplay scrub previews, live tv, in-app trailers, video playlists and tv focus restoration to the couch.

## live tv and dvr

- **hdhomerun, m3u/iptv and xmltv.** discover hdhomerun tuners on your network (or add by ip), connect m3u playlists and xmltv epg guides, and manage channel visibility, numbers and epg mapping.
- **shared hls relay and timeshift.** one tuner stream is shared across everyone watching the same channel (enforcing your tuner count), with a rolling timeshift buffer so you can pause and rewind live tv.
- **dvr rules.** schedule recordings by title or channel with new-only filtering, before/after padding, keep limits and scheduled epg refresh, landing straight in your tv or movie library.

## transcoding, hls vod and trickplay

- **hardware gpu transcoding.** probes the gpu that is actually present (nvenc, vaapi, qsv, videotoolbox), decodes and scales on the card, and falls back cleanly to cpu when a stream cannot be handled in hardware.
- **segmented hls vod and quality switching.** switch between direct play, original (hls), 1080p, 720p, 480p and 360p on the fly, with automatic hdr-to-sdr tonemapping on sdr displays.
- **trickplay seek thumbnails.** generates and serves jellyfin-compatible `.trickplay` sprite sheets beside movies and episodes so scrubbing shows real frame previews.
- **chapters and skip markers.** skip intro, recap, credits and commercial breaks, plus a picture for every chapter of a movie or episode.

## ai subtitles

- **dedicated ai subtitle queue.** generate missing subtitles locally with whisper, guarded by vad and line shaping, right from the player or manager.
- **auto-sync and translation.** auto-align out-of-sync `.srt` files with ffsubsync (preview before applying) and translate subtitle files to another language.

## music analysis and loudness

- **waveforms, bpm, key and sweet fades.** analyzes tracks for waveforms, tempo, camelot key and transition points, powering sonic similarity (track radio) and sonic adventure paths.
- **volume levelling everywhere.** replaygain loudness levelling across playback, writing new measurements into files as replaygain tags.
- **holiday music (#2332).** christmas and holiday tracks stay out of everyday mixes until they are in season, and holiday or rule-matched albums can route to a secondary folder.

## the player

- **auto-play next and video playlists.** finishing an episode or collection movie automatically queues what is next, and you can build and play your own video playlists.
- **two-way plex and jellyfin continue watching sync.** in-progress movies and episodes from plex or jellyfin merge straight into soulsync's continue watching rail (with season/show posters), items finished on plex drop out automatically, and resume offsets + watched marks from soulsync player push back to plex and jellyfin in the background.
- **in-app trailers.** server-side trailer stream proxy plays trailers straight inside the native player on web, mobile and tv without broken embeds.
- **better search and home defaults.** main search now includes live channels, video playlists and music playlists; home rows have cleaner default order and labels; and open player sits cleanly under dashboard on both music and video sidebars.
- **fast discover mixes.** for-you mixes and holiday mixes warm in the background with single-flight caching (~120-250 ms instead of blocking), and on repeat / repeat rewind populate even before the manager discover cache warms.

## the soulsync player app (0.5.5)

a new release of the android and android tv (shield) app is out to match 3.7.1:

- **release (0.5.5):** https://github.com/Nezreka/soulsync-mobile-app/releases/tag/v0.5.5
- **apk (always the newest):** https://github.com/Nezreka/soulsync-mobile-app/releases/latest
- **repo:** https://github.com/Nezreka/soulsync-mobile-app

what is new in 0.5.5:
- **hls vod quality picker and trickplay previews** right inside the video player on phone and tv.
- **real live tv channels** from `/api/live/channels` and `/api/live/programs` integrated directly into the guide.
- **in-app native trailers**, **auto-play next episode/collection movie**, and **video playlists**.
- **ai subtitles and saved subtitle delay**, plus **auto-delete watched offline videos after a delay (#2340)**.
- **music playlists hub overhaul** with hero spotlight, quick shortcuts, filter pills, compact card carousels and non-blocking streaming loads, plus **live channels and playlists in main search**.
- **tv d-pad polish:** remembers your exact shelf and card when backing out of a detail screen on home, movies and tv; stops the sidebar from stealing focus on page transitions; and scrolls movie, show, artist and album heroes cleanly back to the top.
- **pairing fixes (#2328):** clearer failure messages and direct home reachability past dns rebinding protection.
- needs 3.7.1 on the server for the new hls vod, trickplay, live tv and video playlist device endpoints.

## downloads, clients and library

- **multiple download client instances (#2336).** add multiple qbittorrent, sabnzbd, nzbget, transmission or deluge instances and route them per library.
- **whole-album quality upgrades.** per-profile option (off by default) to upgrade whole albums together.
- **hybrid priority mode (#2330).** runs every query on a source before moving to the next.
- **subsonic on-the-fly streaming (#2341).** stream unowned tracks through subsonic apps and promote them straight to the wishlist.
- **give back to musicbrainz and acoustid (#2335).** opt-in submission of verified fingerprints and metadata improvements.
- **native rating logos (#2327).** native rating logo badges in overlay studio.
- **clearer download history.** collapsed failed video download history rows now show the failure reason inline without expanding.

## performance and fixes

- **big-library db speedups.** added six covering and partial sqlite indexes on `lib2_track_files`, `lib2_media_server_mappings`, `lib2_artists`, `lib2_albums`, `lib2_tracks` and `metadata_cache_entities`, plus short ttl caches on `get_library_health`, `get_neglected_albums` and `get_genre_own_vs_play`.
- **multi-mbid sanitization (#2344).** comma/slash-separated multi-artist mbid tags now extract the first valid uuid instead of spamming musicbrainz with 400 bad request errors.
- **video acquisition and docker fixes.** search-all no longer replaces a file with equal quality, mode `000` import permissions are fixed without thread races on `/proc/self/status`, and docker ships a writable `yt-dlp` overlay.
- **matching and library fixes.** non-latin scripts (japanese, russian, etc.) are kept when comparing base titles (#2329), playlists match the album a track names (#2331), jellyfin playlists are never emptied by tracks the server does not know (#2334), bulk delete artist files (#2333) and bulk song delete (#2339), failed video download removal (#2337), scrollable/searchable profile menu (#2338), flac `artist.nfo` (#2343), and pairing checks whether a phone can reach the server before showing a code (#2328).
