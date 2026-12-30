# Optional Rust acceleration

Docker builds compile the extension in a separate stage for the target CPU. Only the shared library is copied into SoulSync's Python environment. A plain Python installation works without Rust or the extension.

For a native install, download the wheel artifact for your OS and CPU from a successful **Native acceleration** GitHub Actions run for the same SoulSync revision. Extract the archive and install the wheel file in the same Python environment as SoulSync.

```sh
python -m pip install /path/to/soulsync_native-0.4.0-cp311-abi3-win_amd64.whl
python -c "from core.acceleration import native; print(native and native.__file__)"
```

The filename above is the Windows x64 example. Wheels use the stable CPython ABI starting at 3.11. If no compatible wheel exists for your machine, keep using Python or build from source. Restart the server after installing or updating. Set `SOULSYNC_NATIVE=0` before startup to force the original Python code in the server and its children. A missing library, a load error or an incompatible API version also selects Python. A 0.1 wheel can still run its original operations. New operations fall back individually until the wheel is upgraded.

## Compatibility boundaries

- The native similarity score uses the same longest contiguous matches, tie order and code points as Python's `SequenceMatcher`. Strings of 200 characters or longer keep Python's popular-character heuristic. Surrogate-escaped paths stay in Python. Artist comparisons are submitted in order, at most 128 names at a time. Version, number, alias and duplicate safety rules still run in Python.
- The normalizer handles plain ASCII names individually or in groups of up to 128. Lists shorter than 16 stay on the individual path. Dotted abbreviations, transliteration and search-specific punctuation use the existing rules.
- Sample Studio can combine downmix and peak reduction for stereo 16-bit WAV and FLAC when there are at least 64 frames per bucket. libsndfile still decodes those files. Other layouts use NumPy. FFmpeg retains its format-specific fallback.
- The background analysis worker accelerates onset selection, tempo candidate ranking and key profile correlations. Sample Studio shares the tempo ranking and uses its own key profiles. NumPy still interpolates tempo peaks and resolves close scores and ambiguous rounding. The fingerprint format is unchanged.
- Incremental polling can read a directory and prepare its sorted signatures in Rust. Python schedules visits, applies folder exclusions, controls the rotating size and timestamp checks and protects against a disconnected share. A failed read, symlink, unusual filename or directory above 4,096 entries defers to the existing Python walk. The reader never writes files.
- Video intro and recap matching in 0.3 uses the original shift voting, tie order and bit thresholds. It releases the GIL and defers to NumPy for older wheels or more than 65,536 fingerprint items. Subtitle scoring uses the same filename similarity as Python. Existing fingerprints remain usable. When recalculating intros, both paths can trim weak matches on background noise when both soundtracks confirm the same cuts.
- `artist_name_key` in 0.4 builds the key of names that are ASCII once their quotes and hyphens are folded. Every other letter keeps Python's case folding. Changing the fold table in `core/text/normalize.py` means changing `native/src/names.rs` with it; a test compares the two over every character.
- The tag reader in 0.4 reads the comments, length and number of pictures of an ordinary FLAC file and steps over the image data. Broken lengths, text that isn't UTF-8, repeated blocks, cue sheets, an ID3 header in front and files without comments are read by Mutagen, which also keeps every other format and every write.
- Native batches, directory reads and audio block processing release the GIL. The extension starts no threads and opens no database connections. Governed song analysis stays in the same child process. Repeat library polls wait up to an hour while the server is busy. The night and idle settings do not hold them back. Initial snapshots, live events and import folders stay responsive.

## Build and verify from the repository root

Use Rust 1.87 or later, a C linker, Python 3.11+ and the project's development requirements. Run the checks in an isolated Python environment.

```sh
python -m pip install maturin==1.17.1
cargo fmt --manifest-path native/Cargo.toml --check
cargo clippy --manifest-path native/Cargo.toml --locked --all-targets -- -D warnings
cargo test --manifest-path native/Cargo.toml --locked
maturin build --manifest-path native/Cargo.toml --release --locked --out native/wheels
python -m pip install --no-index --find-links native/wheels --force-reinstall soulsync-native
python -c "from core.acceleration import native; assert native is not None"
python -m pytest tests/test_native_acceleration.py tests/matching tests/test_analysis_memory_2936.py tests/sample tests/library2/test_folder_watch.py
python -m scripts.benchmark_native
python -m scripts.benchmark_video
```

The benchmark checks output equality and reports median time across five runs on generated inputs. If RapidFuzz is installed in the benchmark environment, it also reports how often that alternative changes the decision at a score of 0.80. RapidFuzz is not a runtime dependency. CI compares outputs and records timings without imposing a host-specific speed threshold.
