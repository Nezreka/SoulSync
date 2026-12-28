# Checking server performance

## Reproduce the offline measurements

Run `python -m scripts.benchmark_server` from the checkout with the server dependencies installed. It builds a disposable SQLite library and segment cache in a temporary directory. It does not need a running server.

* The ownership test times five queries per scope and reports the median before and after creating the partial index. It checks that each count stays the same. Index creation takes a write lock once during the library backfill. Cost depends on library size and storage.
* The cache test fills two 1,000-file directories with tiny segments, then writes 25 more to each. The first run discards eviction candidates before each write. The second reuses them. Both must keep the same segments. This isolates filesystem overhead and excludes transcoding.

## Check a running server

After the library backfill finishes, compare the same songs and episodes on the same client, quality and network. Try a first play, repeat play and seek both with and without background repair running. Record time until audible audio or the first visible frame and any stalls on the client.

The JSON returned by `GET /api/debug-info` includes `playback_timings`. Each stage reports the latest 256 observations at most, with a sample count, median, 95th percentile and maximum in milliseconds. Empty stages are omitted. Each process starts fresh after a restart. The counters store no paths, titles or user identifiers.

| Stage | What it measures |
| --- | --- |
| `track_resolve` | Track request checks and source resolution |
| `song_probe` | Probing an uncached source |
| `song_slot` | Waiting for an available conversion worker |
| `song_ffmpeg` | Running the audio conversion |
| `song_hit`, `song_wait` | Serving a ready conversion or preparing one, including waiting on an existing job |
| `hls_hit`, `hls_miss` | Preparing the playback plan and looking up a segment |
| `hls_session` | Starting or reusing a transcoding session |
| `hls_wait` | Waiting for a segment to become available |
| `hls_store` | Successfully saving a segment, including any eviction |

Stages overlap and can have different sample counts. Avoid adding their percentiles or using capped counts to calculate hit rates. Failed or interrupted operations may have no sample. Network transfer, decoder startup and client buffering need client measurements. In the server log, slow internal Discover requests use the label `Slow warmup`.

## Music guide and playlist measurements

In `playback_timings`, `guide_inputs` covers reads for the guide, `guide_fingerprint` covers change detection, and `guide_schedule` covers rebuilding the schedule when needed. `guide_build` covers the overall build. `channel_build` measures the channel reader and `channel_timeout` measures a caller reaching its wait limit. A build can finish after that caller leaves. `playback_cache_counts` reports counts for the guide and playlist caches. Compare counts with process memory over several refreshes to investigate growth.

For repeatable comparisons, use the same read-only database, profile, explicit filter, playlist order and shuffle seeds. Compare track IDs and their order before comparing timings. Measure fetching guide rows separately from selecting the shuffle.

## Rolling backups

The web client requests a background job with `Prefer: respond-async` on `POST /api/database/backup` or `POST /api/video/backups`. Clients that omit the header still receive the completed result. On HTTP 202, append `/status/<job_id>` to the same path and poll with an authenticated admin GET. While `pending` is true, `stage` identifies the step. When available, `done` and `total` measure progress within that step. Read `result.success` at completion.

The server keeps the latest eight jobs in memory across both libraries. Poll the same process that accepted the job. After a restart or missing status, check the backup list before starting another backup. The shared lock covers copying, verification, rotation and music companion backups. Scheduled and background copies can pause briefly under playback pressure in WAL mode. The extra pauses are capped at ten seconds per main database copy. The server log records stage durations, pause count and source WAL size after publication.
