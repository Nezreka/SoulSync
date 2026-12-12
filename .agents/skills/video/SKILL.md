---
name: video
description: Use when changing movies, TV, YouTube video, library scans/imports, metadata, playback, requests, subtitles, markers, or acquisition.
---

# Video

Video API routes are grouped in `api/video/`; domain logic in `core/video/` covers scans/imports, matching, discovery, downloads, playback, subtitles, markers, collections, and repair. Persistence is `database/video_database.py` and `database/video_schema.sql`. UI spans `webui/src/`; backend tests are mainly `tests/video/`.

Preserve title/episode identity, numbering, profile/library visibility, watched state, media-server compatibility, and quality/availability. Validate matches before publishing imports; a bad episode must not corrupt a season. Respect disk guards, quality profiles, client state, recycle/retention. Playback changes must preserve range/seek, subtitle/chapter/marker, and direct-play/transcode behavior. Keep external providers behind existing interfaces.

Test the reported shape plus hostile near-matches, import safety, and permissions using fixtures, fakes, and temporary libraries. For UI changes, run relevant frontend checks.
