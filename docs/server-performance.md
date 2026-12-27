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
