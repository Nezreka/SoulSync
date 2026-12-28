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

## Sustained load

Run `python -m scripts.benchmark_sustained --cycles 24 --days 31 --idle-seconds 2` in a fresh process. The script builds a temporary WAL database and verifies six snapshots while a second connection commits writes. It alternates the original pacing with a simulated idle governor and uses smaller steps to exercise the pauses. Compare the two sets of elapsed milliseconds on the same drive. Verification and write latency can dominate on slow storage.

Each cycle then advances twelve synthetic channels through the requested number of calendar days, fills Discover with distinct responses, waits, and prints a JSON sample. Check the trend after the first cycle. The guide keeps at most eight days per channel. Discover keeps at most 256 shelf answers and 32 MiB of payloads across profiles. Process memory also includes allocator overhead, database mappings and other caches. This test exercises retention over simulated dates. It does not replicate months of real playback.

The ownership benchmark in `scripts.benchmark_server` also compares mood grouping with and without the partial index for tagged tracks. On existing libraries the background backfill builds the index once. A library with more tagged tracks will have a larger index.

## Investigating memory and playback

Compare `track_resolve` with `track_response` on the normal stream route. The second timer includes preparing the response, conversion waits and opening the upstream request for a relay. It ends before the client plays the bytes. Measure time to first audio and stalls on the client with the same media, network and quality during both idle and busy periods.

For a short investigation, use the admin memory endpoints in order. Start tracing with `GET /api/debug/memory/start`, exercise playback and refreshes, then sample `GET /api/debug/memory/report` after a busy period and again after an idle period. Finish with `GET /api/debug/memory/stop`. Tracing adds CPU and memory overhead. It stays off by default.

Compare `process_start` and `process_now` for RSS, private memory where available, direct child processes, threads, cache counts and TCP totals including CLOSE_WAIT. Restricted systems can omit some fields. `tracer_mb` measures the tracer's own bookkeeping. A rise in RSS alone cannot identify a Python allocation or prove a leak.

## Backup space and pacing

A recent idle governor sample allows shorter pauses after fast WAL steps. The full pause remains on a busy or slow drive and when no sample is available. Music and video scans yield briefly between batches during playback pressure. A scan never waits on its own background hold.

For rolling copies, compare sampled peak WAL bytes with the initial size. Free SQLite pages are space the database can reuse internally. They still count toward ordinary backup size. Cross-drive transfers can skip aligned zero runs in the destination file. Actual space savings depend on the filesystem and the data. The full logical size is still required by the preflight check, and verification reads back the entire file. No live database is vacuumed or rewritten to reclaim space.

## Concurrent library work

Run `python -m scripts.benchmark_concurrent` in a checkout with the server dependencies installed. The benchmark creates temporary databases. It compares four separate heatmap queries with one grouped query and checks both totals and peak cells. It also compares a full show with a guide read, including the order and IDs of playable episodes. The fingerprint comparison starts with an existing response body and excludes response generation and decoding.

The mixed run starts five tasks together. They read recent listens, prepare show marathons, aggregate listening history, update progress with passive checkpoints and read a cached synthetic HLS segment. The run checks data integrity and propagates worker errors. Playback startup and network latency still need client measurements.

In the admin debug report, `database_timings` contains up to 256 samples per stage in milliseconds, aggregated across databases in the process. `checkout` covers pooled acquisition, including the open gate and any new connection. `open_gate` only measures waits on a pool miss. `open` covers the actual open. `transaction` measures tracked transactions from the initial statement through commit or rollback, including any intervening application work. Explicit housekeeping and library checkpoints appear under `checkpoint_passive`, `checkpoint_truncate` or `checkpoint_other`. Automatic SQLite checkpoints are not separately timed.

A guide refresh still reads each permitted source to detect changes to permissions and media availability. The reader fingerprints the authorized response bytes during `guide_inputs`. The final comparison uses the ordered route revisions and the date. Disabling music removes playlist and music channel requests from that pass. Under playback pressure the server defers new remote analysis leases and delays the start of a background Discover sweep by up to a minute. Existing transfers and active leases continue.
